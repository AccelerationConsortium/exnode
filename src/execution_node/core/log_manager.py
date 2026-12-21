"""
Log Manager
> ExNodeFactory Core

ExecNode-scoped event logging helper that persists structured log events
to the database through DatabaseManager.
"""

from __future__ import annotations

from .database import get_database_manager


class LogManager:
    """Persist execution log events via DatabaseManager.log_event()."""

    def __init__(
        self,
        *,
        device_category: str,
        source_name: str,
    ) -> None:
        self.device_category = device_category
        self.source_name = source_name

    def _db(self):
        return get_database_manager(
            device_category=self.device_category,
            source_name=self.source_name,
        )

    def log(
        self,
        *,
        level: str,
        message: str,
        details: str | None = None,
        task_id: int | None = None,
        device_id: int | None = None,
    ) -> bool:
        db = self._db()
        if not db.is_available:
            return False
        return db.log_event(
            level=level,
            message=message,
            details=details,
            task_id=task_id,
            device_id=device_id,
        )

    def info(
        self,
        message: str,
        *,
        details: str | None = None,
        task_id: int | None = None,
        device_id: int | None = None,
    ) -> bool:
        return self.log(
            level="INFO",
            message=message,
            details=details,
            task_id=task_id,
            device_id=device_id,
        )

    def warning(
        self,
        message: str,
        *,
        details: str | None = None,
        task_id: int | None = None,
        device_id: int | None = None,
    ) -> bool:
        return self.log(
            level="WARNING",
            message=message,
            details=details,
            task_id=task_id,
            device_id=device_id,
        )

    def error(
        self,
        message: str,
        *,
        details: str | None = None,
        task_id: int | None = None,
        device_id: int | None = None,
    ) -> bool:
        return self.log(
            level="ERROR",
            message=message,
            details=details,
            task_id=task_id,
            device_id=device_id,
        )
