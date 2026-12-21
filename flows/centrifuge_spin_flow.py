"""
Centrifuge Spin Flow — Prefect 3 Deployment
> ExNodeFactory / flows

Flows call the ExNode REST API over HTTP (never import service layer directly).
The device is the one centrifuge GET /db/devices lists for this PC, or the
device_id a run passes; its id, name and location are added as Prefect tags.
A run that would connect real hardware with no device is refused.

Running this file registers the deployments with the Prefect server and starts
serving (polling for runs). This is the Docker entrypoint.

    python centrifuge_spin_flow.py

Requirements:
    pip install -r docker/adapters/prefect/requirements.txt
    Env: EXNODE_API_URL, PREFECT_API_URL, PREFECT_API_AUTH_STRING
"""

from __future__ import annotations

import logging
import os

from prefect import flow, get_run_logger, serve, tags

from execution_node.adapters.prefect import ExNodeAPIClient
from execution_node.core.database import categories_for
from execution_node.ex_node_types.centrifuge.adapters.prefect import (
    centrifuge_connect,
    centrifuge_disconnect,
    centrifuge_get_resources,
    centrifuge_home,
    centrifuge_load_plate,
    centrifuge_spin_cycle,
    centrifuge_status,
    centrifuge_stop_spin,
)
from execution_node.ex_node_types.centrifuge.constants import (
    DEVICE_CATEGORY,
    PLATE_1,
    PLATE_2,
    TRANSFER_STATION,
)

_log = logging.getLogger(__name__)


def _require_plate_on_transfer_station(client: ExNodeAPIClient, simulator: bool) -> None:
    """Fail before touching the device if there is no plate to load.

    ``load_plate`` moves a plate FROM the transfer station INTO a bucket -- it
    does not create one. The centrifuge has no sensor on that shelf, so it goes
    by its resource records, which are read from ``storage_locations`` when
    ``connect`` builds the resource manager. Whoever places the plate (robot arm
    or operator) must record it via ``POST /centrifuge/resources/occupy``.

    Without this check the run still fails, but four steps later inside
    ``load_plate`` -- after connecting, homing and opening the door -- with a
    resource-conflict message that does not say what to do about it.

    Skipped in simulator mode, where no plate exists to begin with.
    """
    if simulator:
        return
    # Keyed by the resource manager's own name for the shelf; any other
    # spelling finds nothing and would refuse every real run.
    resources = centrifuge_get_resources(client).get("resources", {})
    station = resources.get(TRANSFER_STATION) or {}
    if not station.get("is_occupied"):
        raise RuntimeError(
            "Cannot run the spin flow: the centrifuge transfer station is empty, so "
            "there is no plate to load. Place a plate on the transfer station and "
            "record it with POST /centrifuge/resources/occupy "
            f'{{"resource_name": "{TRANSFER_STATION}"}} before starting this flow, or run '
            "with simulator=True to rehearse it."
        )


def _require_a_balanced_rotor(client: ExNodeAPIClient, simulator: bool) -> None:
    """Fail before touching the device if the cycle would spin one plate.

    ``spin_cycle`` loads the transfer-station plate into bucket 1, spins and
    returns it, so bucket 1 must be empty and bucket 2 must already hold the
    counterweight. The service refuses anything else (``validate_spin``), but
    only after the flow has connected and homed. Skipped in simulator mode.
    """
    if simulator:
        return
    resources = centrifuge_get_resources(client).get("resources", {})
    if (resources.get(PLATE_1) or {}).get("is_occupied"):
        raise RuntimeError(
            f"Cannot run the spin flow: {PLATE_1} already holds a plate, and the cycle "
            "loads the transfer-station plate into it. Unload bucket 1 first."
        )
    if not (resources.get(PLATE_2) or {}).get("is_occupied"):
        raise RuntimeError(
            f"Cannot run the spin flow: {PLATE_2} is empty, so the cycle would spin a "
            "single plate and unbalance the rotor. Load a counterweight into bucket 2 "
            "first (the centrifuge-load-plate deployment with bucket_number=2), or run "
            "with simulator=True to rehearse it."
        )


def _unique_ci(tags_in: list[str]) -> list[str]:
    """Return tags with case-insensitive de-duplication, preserving order."""
    out: list[str] = []
    seen = set()
    for tag in tags_in:
        if not tag:
            continue
        key = tag.casefold()
        if key in seen:
            continue
        seen.add(key)
        out.append(tag)
    return out


def _require_a_real_target(device_id: int | None, simulator: bool) -> None:
    """Refuse to connect real hardware without naming the device.

    With no ``device_id`` the connect falls back to discovery, and a device row
    that names no driver resolves to ``mock``, with a warning nobody reads in a
    flow log. The flow would then report a SUCCESSFUL spin in which nothing
    moved. ``simulator=True`` with no device is allowed: that is someone asking
    for a dry run on purpose.
    """
    if device_id is None and not simulator:
        raise ValueError(
            "device_id is required to run this flow against real hardware. Without it "
            "the ExNode can fall back to the mock driver and NOTHING SPINS, while the "
            "flow reports success. Pass device_id (the centrifuge's devices row, see "
            "db/03_centrifuge_seed.sql), or simulator=True if a dry run is what you meant."
        )


def _centrifuge_devices(client: ExNodeAPIClient) -> list[dict] | None:
    """This PC's centrifuge rows from GET /db/devices, or None when unreadable.

    Not /db/discovery: that returns one device for the whole PC, whatever its
    type, so on a PC that also hosts another instrument it can name the wrong
    device. The category goes through ``categories_for``, the vocabulary
    discovery uses, so a lab's alias for "centrifuge" is honoured here too.
    """
    try:
        devices = client.get("/db/devices").get("devices", [])
    except Exception as exc:
        _log.warning("Could not list this PC's devices (%s); device_id left unset.", exc)
        return None
    ours = categories_for(DEVICE_CATEGORY)
    return [d for d in devices if str(d.get("category") or "").strip().lower() in ours]


def _default_device_id(client: ExNodeAPIClient) -> int | None:
    """The id of the one centrifuge on this PC, or None.

    None when the lookup fails or when there is no centrifuge or more than one:
    guessing between two would spin whichever came first. A run that connects
    is then refused by ``_require_a_real_target``, which is the safe outcome.
    """
    rows = _centrifuge_devices(client)
    if rows is None:
        return None
    if len(rows) != 1:
        _log.warning(
            "Expected one %s device on this PC, found %d; device_id left unset.",
            DEVICE_CATEGORY,
            len(rows),
        )
        return None
    return rows[0].get("id")


def _device_tags(client: ExNodeAPIClient, device_id: int | None) -> list[str]:
    """Prefect tags for one device.

    ``device_tag:<id>`` is mandatory on every deployment (``device_tag:xx`` when
    the id is unknown), and ``device_id:<id>`` is the form the dashboard filters
    runs on. ``device-<id>``, the name and the location are extra identity.
    """
    if device_id is None:
        return ["device_tag:xx"]
    tags_out = [f"device_tag:{device_id}", f"device_id:{device_id}", f"device-{device_id}"]
    row = next((d for d in _centrifuge_devices(client) or [] if d.get("id") == device_id), None)
    if row:
        tags_out += [str(row[k]) for k in ("name", "location") if row.get(k)]
    return _unique_ci(tags_out)


@flow(
    name="centrifuge-spin-cycle",
    description=(
        "Full centrifugation cycle: connect, home, spin cycle, disconnect. The "
        "spin cycle loads the plate on the transfer station into bucket 1, spins "
        "and returns it to the shelf. REQUIRES that plate recorded via POST "
        "/centrifuge/resources/occupy and a counterweight already in bucket 2. "
        "Checked up front; run with simulator=True to rehearse without hardware."
    ),
)
def spin_flow(
    device_id: int | None = None,
    velocity_percent: int = 50,
    time_seconds: int = 60,
    accel_percent: int = 50,
    decel_percent: int = 50,
    profile: str = "default",
    simulator: bool = False,
    exnode_api_url: str = "",
) -> dict:
    """
    Full centrifuge spin cycle: load a plate, spin it, unload it.

    PRECONDITION: a plate must already be sitting on the centrifuge transfer
    station AND recorded as occupied (POST /centrifuge/resources/occupy), and
    bucket 2 must already hold a counterweight with bucket 1 empty. The cycle
    loads the shelf plate into bucket 1, spins both and returns it to the shelf;
    it cannot place a plate there itself. Whoever places the plates records them.
    The flow checks this up front and fails with instructions if it is unmet.

    Args:
        device_id:        The centrifuge's devices row. Required unless simulator.
        velocity_percent: Spin speed 0-100%.
        time_seconds:     Spin duration in seconds.
        accel_percent:    Acceleration ramp 0-100%.
        decel_percent:    Deceleration ramp 0-100%.
        profile:          Driver profile name.
        simulator:        Dry run: the ExNode acknowledges each step but sends no
                          physical command. Skips the plate checks.
        exnode_api_url:   Override for EXNODE_API_URL env var.
    """
    _require_a_real_target(device_id, simulator)
    logger = get_run_logger()
    url = exnode_api_url or os.getenv("EXNODE_API_URL", "http://host.docker.internal:8881")
    client = ExNodeAPIClient(base_url=url, timeout=max(120.0, time_seconds + 60.0))

    device_tags = _device_tags(client, device_id)
    logger.info("ExNode API : %s", url)
    logger.info("Device tags: %s", device_tags)
    logger.info("Spin params: %d%% for %ds", velocity_percent, time_seconds)

    with tags(*device_tags):
        centrifuge_connect(client, profile=profile, simulator=simulator, device_id=device_id)
        # After connect: the resource manager has just hydrated from
        # storage_locations, so these read the same state spin_cycle will check.
        _require_plate_on_transfer_station(client, simulator)
        _require_a_balanced_rotor(client, simulator)
        centrifuge_home(client, simulator=simulator)
        # One compound operation: load the shelf plate into bucket 1, spin, unload.
        centrifuge_spin_cycle(
            client,
            velocity_percent=velocity_percent,
            time_seconds=time_seconds,
            accel_percent=accel_percent,
            decel_percent=decel_percent,
            timeout_s=time_seconds + 120.0,
            simulator=simulator,
        )
        centrifuge_disconnect(client, simulator=simulator)

    status = centrifuge_status(client)
    logger.info("Final status: %s", status.get("state"))
    return {"success": True, "device_tags": device_tags, "final_status": status}


@flow(
    name="centrifuge-quick-spin",
    description="Spin only — assumes the centrifuge is already connected and plate is loaded.",
)
def quick_spin_flow(
    velocity_percent: int = 50,
    time_seconds: int = 60,
    accel_percent: int = 50,
    decel_percent: int = 50,
    simulator: bool = False,
    exnode_api_url: str = "",
) -> dict:
    """
    Spin only (no connect / load / unload).

    Args:
        velocity_percent: Spin speed 0-100%.
        time_seconds:     Spin duration in seconds.
        accel_percent:    Acceleration ramp 0-100%.
        decel_percent:    Deceleration ramp 0-100%.
        exnode_api_url:   Override for EXNODE_API_URL env var.
    """
    url = exnode_api_url or os.getenv("EXNODE_API_URL", "http://host.docker.internal:8881")
    client = ExNodeAPIClient(base_url=url, timeout=time_seconds + 120.0)
    device_tags = _device_tags(client, _default_device_id(client))

    with tags(*device_tags):
        result = centrifuge_spin_cycle(
            client,
            velocity_percent=velocity_percent,
            time_seconds=time_seconds,
            accel_percent=accel_percent,
            decel_percent=decel_percent,
            timeout_s=time_seconds + 120.0,
            simulator=simulator,
        )
    return {**result, "device_tags": device_tags}


@flow(
    name="centrifuge-connect",
    description="Connect/init the centrifuge over ExNode REST API.",
)
def connect_flow(
    device_id: int | None = None,
    profile: str = "default",
    simulator: bool = False,
    exnode_api_url: str = "",
) -> dict:
    """Connect/init device only. device_id is required unless simulator."""
    _require_a_real_target(device_id, simulator)
    url = exnode_api_url or os.getenv("EXNODE_API_URL", "http://host.docker.internal:8881")
    client = ExNodeAPIClient(base_url=url, timeout=120.0)
    device_tags = _device_tags(client, device_id)

    with tags(*device_tags):
        result = centrifuge_connect(
            client, profile=profile, simulator=simulator, device_id=device_id
        )
    return {**result, "device_tags": device_tags}


@flow(
    name="centrifuge-disconnect",
    description="Disconnect the centrifuge over ExNode REST API.",
)
def disconnect_flow(simulator: bool = False, exnode_api_url: str = "") -> dict:
    """Disconnect device only."""
    url = exnode_api_url or os.getenv("EXNODE_API_URL", "http://host.docker.internal:8881")
    client = ExNodeAPIClient(base_url=url, timeout=120.0)
    device_tags = _device_tags(client, _default_device_id(client))

    with tags(*device_tags):
        result = centrifuge_disconnect(client, simulator=simulator)
    return {**result, "device_tags": device_tags}


@flow(
    name="centrifuge-load-plate",
    description="Load plate into the centrifuge (assumes device is connected and door is open).",
)
def load_plate_flow(
    bucket_number: int = 1,
    simulator: bool = False,
    exnode_api_url: str = "",
) -> dict:
    """Load plate primitive only."""
    url = exnode_api_url or os.getenv("EXNODE_API_URL", "http://host.docker.internal:8881")
    client = ExNodeAPIClient(base_url=url, timeout=120.0)
    device_tags = _device_tags(client, _default_device_id(client))

    with tags(*device_tags):
        result = centrifuge_load_plate(client, bucket_number=bucket_number, simulator=simulator)
    return {**result, "device_tags": device_tags}


@flow(
    name="centrifuge-abort",
    description="Stop the spin immediately (controlled stop, device stays connected).",
)
def abort_flow(exnode_api_url: str = "") -> dict:
    """
    Controlled stop of a running spin. Device stays initialised.

    For hardware emergency stop use the ExNode UI directly (P0 priority).
    """
    logger = get_run_logger()
    url = exnode_api_url or os.getenv("EXNODE_API_URL", "http://host.docker.internal:8881")
    client = ExNodeAPIClient(base_url=url, timeout=30.0)

    device_tags = _device_tags(client, _default_device_id(client))
    logger.warning("Centrifuge abort requested | tags=%s", device_tags)

    with tags(*device_tags):
        result = centrifuge_stop_spin(client)

    logger.info("Abort complete: %s", result)
    return {**result, "device_tags": device_tags}


# ─── Deployment entry point ─────────────────────────────────────────────
# Running this file registers both flows with the Prefect server and starts
# serving (polling for scheduled runs). This is what the Docker container runs.

if __name__ == "__main__":
    print("Starting centrifuge Prefect deployments...")
    startup_client = ExNodeAPIClient(
        base_url=os.getenv("EXNODE_API_URL", "http://host.docker.internal:8881"),
        timeout=15.0,
    )

    # The one centrifuge on this PC, looked up once when the deployments are
    # served. It is the default device_id of every flow that connects; when it
    # is unknown those flows refuse a real run until a run passes one.
    device_id = _default_device_id(startup_client)
    print(f"Deployment device_id: {device_id}")
    # Always tag "centrifuge"; append the device's identity when known.
    startup_tags = _device_tags(startup_client, device_id)

    def centrifuge_tags(base_tags: list[str]) -> list[str]:
        return _unique_ci(list(base_tags) + startup_tags)

    print(f"Deployment tags: {centrifuge_tags(['centrifuge'])}")

    serve(
        spin_flow.to_deployment(
            name="centrifuge-spin-cycle",
            tags=centrifuge_tags(["centrifuge"]),
            parameters={"device_id": device_id, "simulator": False},
        ),
        quick_spin_flow.to_deployment(
            name="centrifuge-quick-spin",
            tags=centrifuge_tags(["centrifuge"]),
            parameters={"simulator": False},
        ),
        connect_flow.to_deployment(
            name="centrifuge-connect",
            tags=centrifuge_tags(["centrifuge", "connect"]),
            parameters={"device_id": device_id, "simulator": False},
        ),
        disconnect_flow.to_deployment(
            name="centrifuge-disconnect",
            tags=centrifuge_tags(["centrifuge", "disconnect"]),
            parameters={"simulator": False},
        ),
        load_plate_flow.to_deployment(
            name="centrifuge-load-plate",
            tags=centrifuge_tags(["centrifuge", "load-plate"]),
            parameters={"simulator": False},
        ),
        abort_flow.to_deployment(
            name="centrifuge-abort",
            tags=centrifuge_tags(["centrifuge", "abort"]),
        ),
    )
