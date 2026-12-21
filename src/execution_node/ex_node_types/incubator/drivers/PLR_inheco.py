"""
Real Driver for Inheco Scila via pylabrobot
> ExNodeFactory

Wraps ``pylabrobot.storage.inheco.scila.SCILABackend`` — the library's async
TCP client — behind the sync interface required by the executor thread.

API mapping (ExNode primitive → pylabrobot method):
    initialize          → backend.setup()
    disconnect          → backend.stop()              # closes the TCP connection
    set_temperature(C)  → backend.start_temperature_control(C)
    open_drawer(n)      → backend.open(n)             # raises if another drawer is open
    close_drawer(n)     → confirm drawer n is open (GetDoorStatus), then backend.close(n)
    read_environment    → backend.measure_temperature() + request_target_temperature()
    read_door_positions → backend.request_drawer_statuses()  # SiLA GetDoorStatus
    get_status          → aggregates request_status / request_drawer_statuses / temps
    emergency_stop      → backend.stop_temperature_control()   # disable heating, keep conn
    maintenance         → SiLA "Maintenance"           # opens all drawers, then powers off

Hard constraint documented upstream: only one drawer can be open at a time; the
pylabrobot backend raises if this is violated.

Additional pylabrobot primitives not yet surfaced as ExNode UOs (available for
future extension): ``request_liquid_level``, ``request_valve_status``,
``request_co2_flow_status``, ``is_temperature_control_enabled``.

Async bridging
--------------
pylabrobot's backend is async and maintains a TCP connection whose reader/writer
are bound to the event loop that created them. Using ``asyncio.run`` per call
would tear down that loop and invalidate the connection. So the driver owns a
private event loop on a dedicated thread and dispatches every backend call via
``asyncio.run_coroutine_threadsafe(...).result(...)``. The calling (executor)
thread blocks synchronously on each result, which is what the ``@unit_operation``
contract expects.

Config
------
The SCILA device IP must be supplied via the driver ``scila_ip`` kwarg (set
by the service from ``devices.configuration``, ``SCILA_IP`` env, etc.).
pylabrobot 0.2+ requires ``SCILABackend(scila_ip=...)``. The ``profile`` string is currently unused;
it's kept for
parity with other ExNode drivers and can become a named-IP lookup if the lab
has multiple Scilas.
"""

from __future__ import annotations

import logging
import os
import random
import urllib.request
from typing import TYPE_CHECKING, Any, ClassVar

from ..atmosphere import evaluate_atmosphere
from ..constants import (
    STATE_DISCONNECTED,
    STATE_E_STOP,
    STATE_NAMES,
    STATE_READY,
    STATE_RUNNING,
)
from ..errors import IncubatorOperationalError
from ..primitives import IncubatorDriverBase
from . import register_driver
from ._async_bridge import AsyncLoopBridge

if TYPE_CHECKING:  # annotation-only after the bridge took over the loop lifecycle
    import asyncio

_log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# P0 abort (H-IN1)
# ---------------------------------------------------------------------------
#: SiLA 1.x standard device-control command. Every compliant device implements
#: Reset / Abort / Pause / DoContinue / GetStatus / LockDevice. pylabrobot wraps
#: about a dozen Scila-specific commands plus Reset and GetStatus; Abort is simply
#: not wrapped, which is not the same as not supported.
_SILA_ABORT = "Abort"
#: The Scila's SOAP endpoint. Same host as every other command, fixed port.
_SILA_SOAP_PORT = 8080
#: A P0 must not sit on the network. Short enough that a dead device costs the
#: operator ~3s, long enough for a LAN round trip to a busy controller.
_P0_ABORT_TIMEOUT_S = 3.0
#: SiLA returnCode 1 == accepted synchronously, 2 == accepted, completion follows
#: asynchronously. Both mean the device took the command.
_SILA_ACCEPTED = frozenset({1, 2})


def _walk_values(node: Any) -> list[Any]:
    """Every nested value in a decoded SOAP body, so returnCode can be found
    wherever the device chose to nest it."""
    found: list[Any] = [node]
    if isinstance(node, dict):
        for value in node.values():
            found.extend(_walk_values(value))
    elif isinstance(node, list):
        for value in node:
            found.extend(_walk_values(value))
    return found


class InhecoDriver(IncubatorDriverBase):
    """Real Scila driver via ``pylabrobot.storage.inheco.scila.SCILABackend``."""

    # open_drawer/close_drawer probe request_drawer_status and confirm the result
    # with _verify_drawer_status, so this driver reports what the Scila says
    # rather than what it last asked for. (M-IN7)
    VERIFIES_DRAWER_STATE: ClassVar[bool] = True

    def __init__(
        self,
        default_timeout_s: float = 30.0,
        scila_ip: str | None = None,
        client_ip: str | None = None,
    ):
        super().__init__(default_timeout_s)
        self._scila_ip = scila_ip or os.environ.get("SCILA_IP")
        self._client_ip = client_ip or os.environ.get("SCILA_CLIENT_IP")
        self._backend: Any = None  # pylabrobot SCILABackend instance
        self._bridge = AsyncLoopBridge("scila", "scila-asyncio-loop")

    # -------------------------------------------------------------------------
    # Asyncio bridge
    # -------------------------------------------------------------------------

    @property
    def _loop(self) -> asyncio.AbstractEventLoop | None:
        """The bridge's loop; lifecycle belongs to the bridge (see _async_bridge)."""
        return self._bridge.loop

    @_loop.setter
    def _loop(self, value: asyncio.AbstractEventLoop | None) -> None:
        self._bridge.loop = value

    def _start_loop(self) -> None:
        self._bridge.start()

    def _stop_loop(self) -> None:
        self._bridge.stop()

    def _run_coro(self, coro: Any, timeout_s: float | None = None) -> Any:
        return self._bridge.run(
            coro, timeout_s if timeout_s is not None else self.default_timeout_s
        )

    # -------------------------------------------------------------------------
    # Lifecycle
    # -------------------------------------------------------------------------

    def initialize(self, profile: str = "default", timeout_s: float | None = None) -> None:
        _log.info(
            "[Scila/pylabrobot] initialize (profile=%s, scila_ip=%s, client_ip=%s)",
            profile,
            self._scila_ip,
            self._client_ip,
        )
        self.state = STATE_RUNNING
        try:
            # Lazy import so the module loads on boxes without pylabrobot installed
            # (CI, dev laptops) — only the real driver's initialize() requires it.
            try:
                from pylabrobot.storage.inheco.scila import SCILABackend  # type: ignore
            except ModuleNotFoundError as exc:
                raise ModuleNotFoundError(
                    "pylabrobot is not installed. Install with: "
                    "pip install 'pylabrobot[sila]>=0.2.0' "
                    'or pip install -e ".[api,db,incubator]"'
                ) from exc

            if not self._scila_ip:
                raise ValueError(
                    "scila_ip is required for the inheco driver. Set "
                    "devices.configuration.scila_ip (or host/ip), SCILA_IP in .env, "
                    "or ensure the device row is passed on connect (device_id)."
                )

            self._start_loop()
            self._backend = SCILABackend(scila_ip=self._scila_ip, client_ip=self._client_ip)

            self._run_coro(self._backend.setup(), timeout_s=timeout_s)
        except Exception as exc:
            self.state = STATE_DISCONNECTED
            self.last_error = f"Scila initialize failed: {exc}"
            # Tear down the loop so a subsequent retry starts clean.
            self._stop_loop()
            self._backend = None
            raise

        self.profile = profile
        self.state = STATE_READY
        self.last_error = None

        try:
            statuses = self._run_coro(self._backend.request_drawer_statuses(), timeout_s=timeout_s)
            open_drawers = [did for did, st in statuses.items() if st == "Opened"]
            if open_drawers:
                _log.warning(
                    "[Scila/pylabrobot] connect: hardware reports open drawer(s) %s — "
                    "close them before running drawer operations",
                    open_drawers,
                )
        except Exception as exc:
            _log.debug("[Scila/pylabrobot] drawer status query at connect failed: %s", exc)

    def disconnect(self) -> None:
        _log.info("[Scila/pylabrobot] disconnect")
        try:
            if self._backend is not None:
                try:
                    self._run_coro(self._backend.stop(), timeout_s=10.0)
                except Exception as exc:
                    _log.warning("Scila backend.stop() raised during disconnect: %s", exc)
        finally:
            self._backend = None
            self._stop_loop()
            self.state = STATE_DISCONNECTED
            self.profile = None

    # -------------------------------------------------------------------------
    # SDK primitives
    # -------------------------------------------------------------------------

    def get_status(self) -> dict[str, Any]:
        # In-memory only — NO live device I/O. get_status runs off the executor
        # thread (the /status handler calls it via asyncio.to_thread), so issuing
        # SiLA commands here would contend with a unit operation running on the
        # executor over the same connection/asyncio loop and trip the interface's
        # single-command lock. Live temperature/setpoint reach the status payload
        # via the service-layer climate cache, refreshed on the executor during
        # connect/set_temperature/read_environment.
        return {
            "state": self.state,
            "state_text": STATE_NAMES.get(self.state, "UNKNOWN"),
            "profile": self.profile,
            "last_error": self.last_error,
            "driver": "inheco",
            "scila_ip": self._scila_ip,
        }

    def set_temperature(self, celsius: float, timeout_s: float | None = None) -> None:
        self._require_ready()
        # pylabrobot's start_temperature_control both sets the setpoint and
        # enables heating/cooling — the natural fit for set_temperature.
        self._run_coro(
            self._backend.start_temperature_control(float(celsius)),
            timeout_s=timeout_s,
        )

    def _verify_drawer_status(
        self, drawer_id: int, expected: str, *, timeout_s: float = 5.0
    ) -> None:
        status = self._run_coro(
            self._backend.request_drawer_status(int(drawer_id)),
            timeout_s=timeout_s,
        )
        if status != expected:
            raise RuntimeError(
                f"Drawer {drawer_id} is '{status}' on the Scila (expected '{expected}'). "
                "Make sure no other client is controlling the Scila at the same time."
            )

    def read_door_positions(self, timeout_s: float | None = None) -> dict[int, bool]:
        """Door position of every drawer, from SiLA ``GetDoorStatus``.

        pylabrobot wraps that command as ``request_drawer_statuses``, which
        returns ``Opened`` or ``Closed`` for drawers 1–4. True means open.
        """
        self._require_ready()
        statuses = self._run_coro(
            self._backend.request_drawer_statuses(),
            timeout_s=float(timeout_s or 5.0),
        )
        return {int(did): st == "Opened" for did, st in statuses.items()}

    def find_open_drawer(self, timeout_s: float | None = None) -> int | None:
        self._require_ready()
        for did, is_open in self.read_door_positions(timeout_s=timeout_s).items():
            if is_open:
                return int(did)
        return None

    def open_drawer(self, drawer_id: int, timeout_s: float | None = None) -> None:
        self._require_ready()
        probe_timeout = timeout_s or 5.0
        current = self._run_coro(
            self._backend.request_drawer_status(int(drawer_id)),
            timeout_s=probe_timeout,
        )
        if current == "Opened":
            return
        other_open = self.find_open_drawer(timeout_s=probe_timeout)
        if other_open is not None and other_open != drawer_id:
            raise IncubatorOperationalError(
                f"Drawer {other_open} is already open. "
                f"Close it before opening drawer {drawer_id}."
            )
        try:
            self._run_coro(self._backend.open(int(drawer_id)), timeout_s=timeout_s)
        except IncubatorOperationalError:
            raise
        except Exception as exc:
            err = str(exc)
            lower = err.lower()
            if "drawer" in lower or "already" in lower or "open" in lower:
                raise IncubatorOperationalError(err) from exc
            raise
        self._verify_drawer_status(drawer_id, "Opened", timeout_s=probe_timeout)

    def close_drawer(self, drawer_id: int, timeout_s: float | None = None) -> int | None:
        self._require_ready()
        probe_timeout = float(timeout_s or 5.0)
        # Judge the requested drawer by the whole door map, not the lowest open
        # one: after Maintenance all four are open and any may be closed first.
        positions = self.read_door_positions(timeout_s=probe_timeout)
        if not positions.get(int(drawer_id)):
            others = sorted(did for did, is_open in positions.items() if is_open)
            if others:
                raise IncubatorOperationalError(f"Drawer {drawer_id} is not open (open: {others}).")
            return None
        _log.info("[Scila/pylabrobot] close_drawer(closing drawer %s)", drawer_id)
        self._run_coro(self._backend.close(int(drawer_id)), timeout_s=timeout_s)
        self._verify_drawer_status(drawer_id, "Closed", timeout_s=probe_timeout)
        return drawer_id

    def stop_temperature_control(self, timeout_s: float | None = None) -> None:
        self._require_ready()
        self._run_coro(self._backend.stop_temperature_control(), timeout_s=timeout_s)

    def maintenance(self, timeout_s: float | None = None) -> None:
        """Send SiLA ``Maintenance``: the Scila opens every drawer, then powers off.

        pylabrobot does not wrap this command, so it goes through the backend's
        SiLA interface the same way the library sends Reset and Initialize. No
        Reset/Initialize is needed first: ``backend.setup()`` already ran both at
        connect. After this returns the device is off; the caller must treat the
        session as over.
        """
        self._require_ready()
        _log.warning("[Scila/pylabrobot] maintenance: opening all drawers, then powering off")
        self._run_coro(
            self._backend._sila_interface.send_command("Maintenance"),
            timeout_s=timeout_s,
        )

    def read_environment(self, timeout_s: float | None = None) -> dict[str, Any]:
        self._require_ready()
        temperature_c = self._run_coro(self._backend.measure_temperature(), timeout_s=timeout_s)
        setpoint_c = self._run_coro(self._backend.request_target_temperature(), timeout_s=timeout_s)
        temperature_control_enabled = self._run_coro(
            self._backend.is_temperature_control_enabled(), timeout_s=timeout_s
        )
        return {
            "temperature_c": float(temperature_c),
            "setpoint_c": float(setpoint_c),
            "temperature_control_enabled": bool(temperature_control_enabled),
        }

    def read_atmosphere(self, timeout_s: float | None = None) -> dict[str, Any]:
        """Read the gas/water subsystem and classify it (H-IN2).

        Separate from ``read_environment`` on purpose. These are three further
        asynchronous round trips, each waiting on a SiLA callback, against the
        same executor drawer operations need -- and gas supply and reservoir
        level change over hours, not seconds. The service polls this on a slower
        cadence (ATMOSPHERE_POLL_EVERY).

        A Scila can report CO2FlowStatus="NOK" and LiquidLevel="Empty" with both
        supply valves open, i.e. calling for gas and water that are not
        arriving. Surfacing that is the whole point of this method.

        Requires an initialized session: before Reset+Initialize the device
        refuses all three with returnCode 9, "Command not allowed in this state".
        """
        self._require_ready()
        co2_flow = self._run_coro(self._backend.request_co2_flow_status(), timeout_s=timeout_s)
        liquid_level = self._run_coro(self._backend.request_liquid_level(), timeout_s=timeout_s)
        valves = self._run_coro(self._backend.request_valve_status(), timeout_s=timeout_s)
        return evaluate_atmosphere(
            co2_flow=co2_flow,
            liquid_level=liquid_level,
            valves=valves,
        )

    # -------------------------------------------------------------------------
    # Safety
    # -------------------------------------------------------------------------

    def _send_p0_abort(self) -> bool:
        """Issue the SiLA standard ``Abort`` out of band. Returns True if accepted.

        Sent as its own HTTP POST, deliberately bypassing pylabrobot's
        ``InhecoSiLAInterface.send_command``. That method refuses outright while
        ``_making_request`` is held::

            if self._making_request.locked():
                raise RuntimeError("can't send multiple commands at the same time")

        and an observable command -- open, close, load -- holds that lock parked on
        ``await fut`` for the *entire* drawer travel, waiting on the device's
        completion callback. So the one command that exists to interrupt a moving
        drawer is the one command that cannot be sent while the drawer is moving.
        Stepping around that lock is necessary but, on this hardware, not
        sufficient: the device accepts the abort and still finishes a drawer move
        already under way (bench, 2026-08-09). What this buys is a definite end to
        the operation, not a mid-travel stop. See emergency_stop.

        Going around it is sound rather than merely expedient: SOAP is a stateless
        HTTP POST, the device already signals concurrent commands with returnCode 2,
        and interrupting a running operation is precisely what SiLA defines Abort
        for. The reply cannot desync the interface either -- ``_on_http`` matches
        ResponseEvents by requestId, so this command's callback is ignored by the
        pending drawer command, and the drawer's own callback then fails it, which
        is correct: its motion was just aborted.

        Runs on the calling thread, touching neither the executor queue nor the
        asyncio loop, so it holds even if either is wedged.
        """
        iface = getattr(self._backend, "_sila_interface", None)
        machine_ip = getattr(iface, "_machine_ip", None)
        if machine_ip is None:
            _log.error(
                "[Scila] P0 abort unavailable: no SiLA interface on the backend "
                "(pylabrobot internals may have changed). The drawer was NOT halted."
            )
            return False

        try:
            from pylabrobot.storage.inheco.scila.soap import XSI, soap_encode
        except ImportError as exc:
            _log.error("[Scila] P0 abort unavailable: %s. The drawer was NOT halted.", exc)
            return False

        try:
            body = soap_encode(
                _SILA_ABORT,
                # A SiLA requestId only has to be unique among this client's
                # in-flight commands; it is not a secret, and pylabrobot generates
                # its own the same way -- hence the S311 suppression.
                {"requestId": random.randint(1, 2**31 - 1)},  # noqa: S311
                method_ns="http://sila.coop",
                extra_method_xmlns={"i": XSI},
            ).encode("utf-8")
            request = urllib.request.Request(
                url=f"http://{machine_ip}:{_SILA_SOAP_PORT}/",
                data=body,
                method="POST",
                headers={
                    "Content-Type": "text/xml; charset=utf-8",
                    "Content-Length": str(len(body)),
                    "SOAPAction": f"http://sila.coop/{_SILA_ABORT}",
                },
            )
            # The scheme is the literal "http" above, not caller-supplied, so the
            # file:/custom-scheme hazard S310 guards against cannot arise here.
            with urllib.request.urlopen(  # noqa: S310
                request, timeout=_P0_ABORT_TIMEOUT_S
            ) as response:
                raw = response.read()
        except Exception as exc:
            _log.error("[Scila] SiLA Abort failed: %s. The drawer was NOT halted.", exc)
            return False

        return self._abort_was_accepted(raw)

    @staticmethod
    def _abort_was_accepted(raw: bytes) -> bool:
        """Read the returnCode out of an Abort reply, defaulting to 'not accepted'.

        An unparseable reply is reported as a failure on purpose. Claiming a P0
        stop landed when it may not have is the one error worth biasing against.
        """
        try:
            from pylabrobot.storage.inheco.scila.soap import soap_decode

            decoded = soap_decode(raw.decode("utf-8"))
        except Exception as exc:
            _log.error("[Scila] could not read the Abort reply (%s); assuming it failed", exc)
            return False

        for value in _walk_values(decoded):
            if isinstance(value, dict) and "returnCode" in value:
                try:
                    code = int(value["returnCode"])
                except (TypeError, ValueError):
                    continue
                if code in _SILA_ACCEPTED:
                    return True
                _log.error(
                    "[Scila] the device REJECTED SiLA Abort (returnCode=%s, message=%r). "
                    "The running operation was NOT ended.",
                    code,
                    value.get("message"),
                )
                return False
        _log.error("[Scila] no returnCode in the Abort reply; assuming it failed")
        return False

    def emergency_stop(self) -> None:
        """P0: end the running operation via SiLA ``Abort``, then disable heating.

        It does NOT stop a moving drawer. Measured on the bench 2026-08-09: with a
        drawer mid-travel the device accepted ``Abort`` (returnCode 2) and the
        drawer still completed its opening travel before stopping. So the abort
        ends the operation at the next boundary rather than interrupting motion
        already under way, and nothing in software changes that -- the limit is the
        Scila's firmware, not the transport. A drawer that must stop mid-travel needs
        a hardware interlock.

        Sending it is still worth doing: it is the difference between ending the
        operation and merely dropping the connection, which is all this used to do.

        Order matters. The abort goes first, over a path no running command can
        block; temperature control follows, best-effort, since it goes through
        pylabrobot's locked path and may legitimately fail while a drawer command
        holds the lock.
        """
        _log.critical("[Scila/pylabrobot] EMERGENCY STOP")
        aborted = self._send_p0_abort()

        if self._backend is not None and self._loop is not None:
            try:
                self._run_coro(self._backend.stop_temperature_control(), timeout_s=5.0)
            except Exception as exc:
                _log.warning("Scila stop_temperature_control raised during e-stop: %s", exc)

        self.state = STATE_E_STOP
        # Say which of the two actually happened. An operator who is told the stop
        # succeeded when the drawer is still travelling is worse off than one told
        # plainly that it is not.
        # Say what actually happened. "Abort accepted" would read as "the drawer
        # stopped", and it does not: a drawer already travelling finishes its move.
        self.last_error = (
            "Emergency stop engaged (SiLA Abort accepted; a drawer already moving "
            "completes its current travel — it is not halted mid-motion)"
            if aborted
            else "Emergency stop engaged — SiLA Abort NOT accepted; the operation may "
            "still be running"
        )


register_driver("PLR_inheco", InhecoDriver)
