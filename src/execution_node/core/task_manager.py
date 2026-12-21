"""
Task Manager
> ExNodeFactory Core

ExecNode-scoped task tracking helper that persists task lifecycle records
to the database through DatabaseManager.
"""

from __future__ import annotations

import json
import logging
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

from sqlalchemy import text

from .database import get_database_manager

if TYPE_CHECKING:
    from collections.abc import Generator

_log = logging.getLogger(__name__)


class TaskManager:
    """Persist task lifecycle state (pending -> running -> completed/failed)."""

    def __init__(
        self,
        *,
        device_category: str,
        source_name: str,
        default_source: str = "api",
    ) -> None:
        self.device_category = device_category
        self.source_name = source_name
        self.default_source = default_source

    def _db(self):
        return get_database_manager(
            device_category=self.device_category,
            source_name=self.source_name,
        )

    def create_task(
        self,
        *,
        name: str,
        task_type: str,
        parameters: dict[str, Any] | None = None,
        source: str | None = None,
        created_by: str | None = None,
        device_id: int | None = None,
    ) -> int | None:
        db = self._db()
        if not db.is_available:
            return None
        return db.create_task(
            name=name,
            task_type=task_type,
            source=source or self.default_source,
            parameters=parameters,
            created_by=created_by,
            device_id=device_id,
        )

    def mark_running(self, task_id: int | None) -> bool:
        return self._update_status(task_id, status="running", clear_error=True)

    def mark_completed(self, task_id: int | None) -> bool:
        return self._update_status(
            task_id, status="completed", set_completed=True, clear_error=True
        )

    def mark_failed(self, task_id: int | None, error_message: str) -> bool:
        return self._update_status(
            task_id, status="failed", set_completed=True, error_message=error_message
        )

    def record_result(self, task_id: int | None, result: dict[str, Any]) -> bool:
        """Store what an operation produced in the task row's ``result`` column.

        A separate statement from the status update on purpose: if this write
        fails (a database without the column, an unserialisable value), the
        task must still be marked completed, not left showing 'running'.

        Record a small summary (where the output went), not a whole response:
        some operations return payloads far too large for every task row.
        """
        if task_id is None:
            return False

        db = self._db()
        if not db.is_available:
            return False

        try:
            with db.engine.connect() as conn:
                conn.execute(
                    text("""
                    UPDATE tasks
                    SET result = CAST(:result AS jsonb),
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = :task_id
                """),
                    {
                        "task_id": task_id,
                        "result": json.dumps(result, default=str, ensure_ascii=False),
                    },
                )
                conn.commit()
            return True
        except Exception as exc:
            _log.warning("record_result failed (task_id=%s): %s", task_id, exc)
            return False

    def fail_running_tasks(self, error_message: str = "Interrupted by emergency stop") -> int:
        """Mark all 'running' tasks for this device as 'failed'.

        Safety net for P0 operations (E_STOP, abort) that interrupt an
        in-flight UO on the executor thread.  The interrupted UO will
        normally mark itself failed when the RuntimeError propagates,
        but if the driver is disconnected before that happens, this
        ensures no task stays stuck as 'running' in the DB.

        Returns:
            Number of tasks updated.
        """
        db = self._db()
        if not db.is_available or db.device_id is None:
            return 0
        try:
            with db.engine.connect() as conn:
                result = conn.execute(
                    text("""
                    UPDATE tasks
                    SET status = 'failed',
                        error_message = :error_message,
                        completed_at = CURRENT_TIMESTAMP,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE status = 'running'
                      AND device_id = :device_id
                """),
                    {
                        "error_message": error_message[:2000],
                        "device_id": db.device_id,
                    },
                )
                conn.commit()
                count = result.rowcount
            if count > 0:
                _log.info("fail_running_tasks: marked %d task(s) as failed", count)
            return count
        except Exception as exc:
            _log.warning("fail_running_tasks failed: %s", exc)
            return 0

    def _update_status(
        self,
        task_id: int | None,
        *,
        status: str,
        set_completed: bool = False,
        clear_error: bool = False,
        error_message: str | None = None,
    ) -> bool:
        if task_id is None:
            return False

        db = self._db()
        if not db.is_available:
            return False

        try:
            update_fields = ["status = :status", "updated_at = CURRENT_TIMESTAMP"]
            params: dict[str, Any] = {"task_id": task_id, "status": status}

            if status == "running":
                update_fields.append("started_at = COALESCE(started_at, CURRENT_TIMESTAMP)")
            if set_completed:
                update_fields.append("completed_at = CURRENT_TIMESTAMP")
            if clear_error:
                update_fields.append("error_message = NULL")
            if error_message is not None:
                update_fields.append("error_message = :error_message")
                params["error_message"] = error_message[:2000]

            sql = f"UPDATE tasks SET {', '.join(update_fields)} WHERE id = :task_id"
            with db.engine.connect() as conn:
                conn.execute(text(sql), params)
                conn.commit()
            return True
        except Exception as exc:
            _log.warning("mark_%s failed (task_id=%s): %s", status, task_id, exc)
            return False

    @contextmanager
    def track(
        self,
        *,
        name: str,
        task_type: str,
        parameters: dict[str, Any] | None = None,
        source: str | None = None,
        created_by: str | None = None,
    ) -> Generator[int | None, None, None]:
        """
        Context manager for best-effort lifecycle tracking.

        Yields:
            task_id (or None when DB/task creation unavailable)
        """
        task_id = self.create_task(
            name=name,
            task_type=task_type,
            parameters=parameters,
            source=source,
            created_by=created_by,
        )
        self.mark_running(task_id)
        try:
            yield task_id
            self.mark_completed(task_id)
        except Exception as exc:
            self.mark_failed(task_id, str(exc))
            raise
