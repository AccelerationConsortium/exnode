"""Repo-wide contracts every ExNode Type must satisfy.

These are the classes of defect that were found once per ExNode Type because
nothing checked them across the repo. Each was fixed in the type it was found
in, documented in ``docs/MANAGERS.md`` / ``docs/DB_AND_PERSISTENCE.md`` /
``cursor.rules``, and taught to the scaffold skill -- and then reappeared in the
next ExNode built. A sweep is what makes the rule hold for the ExNode nobody has
written yet.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
EX_NODE_TYPES = REPO_ROOT / "src" / "execution_node" / "ex_node_types"
#: The starter package a new ExNode Type is copied from. Held to the same
#: per-type contracts as the real packages, so a fresh copy starts out passing
#: them instead of failing the first time someone scaffolds from it.
TEMPLATE_PACKAGE = REPO_ROOT / "templates" / "exnode_type"
DB_DIR = REPO_ROOT / "db"


def _resource_managers() -> list[tuple[str, Path]]:
    found = [
        (p.parent.name, p)
        for p in sorted(EX_NODE_TYPES.glob("*/resource_manager.py"))
        if p.parent.name != "__pycache__"
    ]
    assert found, "no resource managers discovered — has the layout moved?"
    return found


def _hydrating_resource_managers() -> list[tuple[str, Path]]:
    """Managers that READ their state back out of ``storage_locations``.

    The refresh contract applies to these and only these. A write-only manager
    (one that only mirrors in-memory state out to the database) never SELECTs,
    so there is nothing for it to refresh FROM and this filter excludes it. If
    it ever gains a real read path, this filter picks it up automatically and
    the contract starts applying.
    """
    hydrating = [
        (name, path)
        for name, path in _resource_managers()
        if "SELECT" in path.read_text(encoding="utf-8").upper()
    ]
    assert hydrating, "no hydrating resource managers found — has the read path moved?"
    return hydrating


# =============================================================================
# M-CF-RESOURCE-STALE. A resource manager that hydrates only in __init__ reads
# the database once per connect, so a plate ANOTHER ExNode placed and recorded
# mid-session is invisible until the next connect.
# =============================================================================


class TestResourceManagersRefreshBeforeGatingValidation:
    @pytest.mark.parametrize(
        "name,path", _hydrating_resource_managers(), ids=lambda v: getattr(v, "name", v)
    )
    def test_it_can_refresh_from_the_database(self, name: str, path: Path):
        src = path.read_text(encoding="utf-8")
        assert "def refresh_from_db" in src, (
            f"{name}/resource_manager.py has no refresh_from_db(). In-memory state is "
            "authoritative for reads, but hydrating only in __init__ hides a plate a "
            "peer ExNode recorded mid-session. See docs/MANAGERS.md -> Persistence contract."
        )

    @pytest.mark.parametrize(
        "name,path", _hydrating_resource_managers(), ids=lambda v: getattr(v, "name", v)
    )
    def test_every_gating_validator_refreshes_first(self, name: str, path: Path):
        """Walks the AST: a ``validate_*`` that can raise gates something.

        A validator that only ever returns (nothing to check) is exempt -- it
        must not pay for a round-trip it cannot use.
        """
        tree = ast.parse(path.read_text(encoding="utf-8"))
        offenders = []
        for node in ast.walk(tree):
            if not isinstance(node, ast.FunctionDef) or not node.name.startswith("validate_"):
                continue
            raises = any(isinstance(n, ast.Raise) for n in ast.walk(node))
            if not raises:
                continue  # nothing to validate, nothing to refresh for
            calls = {
                n.func.attr
                for n in ast.walk(node)
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
            }
            if "refresh_from_db" not in calls:
                offenders.append(f"{name}.{node.name}")
        assert not offenders, (
            f"these validators gate a physical action but judge it against a possibly "
            f"session-old copy of occupancy: {offenders}. Call self.refresh_from_db() "
            "before taking the lock."
        )

    @pytest.mark.parametrize(
        "name,path", _hydrating_resource_managers(), ids=lambda v: getattr(v, "name", v)
    )
    def test_the_refresh_query_runs_outside_the_lock(self, name: str, path: Path):
        """Holding _lock across a round-trip blocks every other reader."""
        src = path.read_text(encoding="utf-8")
        tree = ast.parse(src)
        fn = next(
            (
                n
                for n in ast.walk(tree)
                if isinstance(n, ast.FunctionDef) and n.name == "refresh_from_db"
            ),
            None,
        )
        assert fn is not None
        body = ast.get_source_segment(src, fn) or ""
        assert "_fetch_rows" in body, f"{name}: refresh_from_db should fetch via _fetch_rows()"
        assert body.index("_fetch_rows") < body.index(
            "with self._lock"
        ), f"{name}: the database read must complete BEFORE _lock is taken"

    @pytest.mark.parametrize(
        "name,path", _hydrating_resource_managers(), ids=lambda v: getattr(v, "name", v)
    )
    def test_the_refresh_never_raises(self, name: str, path: Path):
        """A database blip must not block an operation the last known state can judge."""
        src = path.read_text(encoding="utf-8")
        tree = ast.parse(src)
        fn = next(
            (
                n
                for n in ast.walk(tree)
                if isinstance(n, ast.FunctionDef) and n.name == "refresh_from_db"
            ),
            None,
        )
        assert fn is not None
        assert any(
            isinstance(n, ast.ExceptHandler) for n in ast.walk(fn)
        ), f"{name}: refresh_from_db must catch its own failure and report it, not raise"


# =============================================================================
# Seed placeholders. Discovery resolves device_id by matching local IPs against
# device_ip_addresses, so a placeholder that can match some OTHER machine
# resolves the wrong device -- and nothing raises, because the task/log/status
# managers are best-effort. It looks like it is working.
# =============================================================================

# RFC 5737 documentation blocks, plus the CGNAT network address. None can be a
# real host, so an unedited seed fails loudly instead of matching a neighbour.
_ALLOWED_PLACEHOLDER_PREFIXES = ("192.0.2.", "198.51.100.", "203.0.113.")
# The S104 suppression below is on a string in an allowlist of acceptable
# PLACEHOLDERS, not on a bind address: "0.0.0.0" in a seed cannot match a real
# host, which is exactly the property this test is checking for.
_ALLOWED_PLACEHOLDER_EXACT = {
    "100.64.0.0",
    "0.0.0.0",  # noqa: S104
    "127.0.0.1",
    "255.255.255.255",
}
_IP_IN_SQL = re.compile(r"'(\d{1,3}(?:\.\d{1,3}){3})'(?:::inet)?")


def _seed_files() -> list[Path]:
    found = sorted(p for p in DB_DIR.glob("*.sql"))
    assert found, "no seed files discovered — has db/ moved?"
    return found


def _pc_ip_literals(sql: str) -> list[tuple[int, str]]:
    """IP literals inside a ``device_ip_addresses`` insert for a ``'pc'`` row.

    Scoped to PC rows on purpose. Those are what discovery matches local
    addresses against to resolve ``device_id``, so a placeholder that can belong
    to another machine resolves the WRONG device and nothing raises. A DEVICE
    address (``device_type = 'device'``, or a ``configuration.host``) is a
    different thing: in a deployment seed it is legitimately the real address of
    real hardware, and getting it wrong fails loudly on connect. Several seeds
    also derive their ``WHERE NOT EXISTS`` guard from the IP literal, so a blind
    rewrite would desynchronise the guard from its own insert.
    """
    lines = sql.splitlines()
    found: list[tuple[int, str]] = []
    in_pc_insert = False
    for lineno, line in enumerate(lines, start=1):
        stripped = line.strip()
        if "INSERT INTO device_ip_addresses" in line:
            in_pc_insert = False
        if stripped.startswith("--"):
            continue  # prose may quote the bad address it replaced
        if re.search(r"""\bdevice_type\s*=\s*'pc'|^\s*'pc'\s*,""", line):
            in_pc_insert = True
        if ";" in line:
            in_pc_insert = in_pc_insert and "SELECT 'pc'" in line
        if not in_pc_insert:
            continue
        found.extend((lineno, ip) for ip in _IP_IN_SQL.findall(line))
    # Also catch the single-line form: SELECT 'pc', (...), '1.2.3.4'::inet
    for lineno, line in enumerate(lines, start=1):
        if line.strip().startswith("--"):
            continue
        if "'pc'" in line:
            found.extend((lineno, ip) for ip in _IP_IN_SQL.findall(line))
    return sorted(set(found))


class TestSeedPlaceholderAddressesCannotMatchARealHost:
    @pytest.mark.parametrize("path", _seed_files(), ids=lambda p: p.name)
    def test_pc_discovery_rows_ship_only_unmatchable_placeholders(self, path: Path):
        offenders = []
        for lineno, ip in _pc_ip_literals(path.read_text(encoding="utf-8")):
            if ip in _ALLOWED_PLACEHOLDER_EXACT:
                continue
            if any(ip.startswith(prefix) for prefix in _ALLOWED_PLACEHOLDER_PREFIXES):
                continue
            offenders.append(f"{path.name}:{lineno} {ip}")
        assert not offenders, (
            "a PC row in device_ip_addresses must ship an address that cannot belong to a "
            f"real host (see docs/DB_AND_PERSISTENCE.md): {offenders}. Use 192.0.2.x "
            "(RFC 5737 TEST-NET-1) for LAN and 100.64.0.0 for Tailscale, so an unedited "
            "seed fails loudly instead of resolving some other machine's device_id."
        )


# =============================================================================
# The guide doc the scaffold skill must produce as its final step.
# =============================================================================


class TestTheExNodeGuideTemplateExists:
    def test_the_template_is_present_and_referenced(self):
        template = REPO_ROOT / "templates" / "docs" / "EXNODE_GUIDE_TEMPLATE.md"
        assert template.exists(), (
            "templates/docs/EXNODE_GUIDE_TEMPLATE.md is missing; the scaffold skill's "
            "final step copies it to docs/<DEVICE>_EXNODE_GUIDE.md"
        )
        body = template.read_text(encoding="utf-8")
        # The sections a deployer cannot get from the source code.
        for required in ("Structure", "Next steps", "Known gaps", "When it breaks"):
            assert required in body, f"guide template lost its '{required}' section"

    def test_the_skill_and_rules_both_require_it(self):
        skill = (REPO_ROOT / ".claude" / "skills" / "scaffold-exnode" / "SKILL.md").read_text(
            encoding="utf-8"
        )
        rules = (REPO_ROOT / "cursor.rules").read_text(encoding="utf-8")
        assert "EXNODE_GUIDE_TEMPLATE.md" in skill, "SKILL.md no longer points at the template"
        assert "EXNODE_GUIDE_TEMPLATE.md" in rules, "cursor.rules no longer requires the guide"


# =============================================================================
# Documentation indexes. Two lists of the same documents drift -- the README's
# table had silently grown to omit the database guide and every hardware
# runbook. Deleting one list is not the fix (the README is the front door, and
# dropping the safety and state-machine docs from it makes it less useful);
# checking them is.
# =============================================================================

DOCS_DIR = REPO_ROOT / "docs"


def _doc_files() -> list[Path]:
    found = sorted(p for p in DOCS_DIR.glob("*.md") if p.name != "README.md")
    assert found, "no docs discovered — has docs/ moved?"
    return found


class TestEveryDocIsReachableFromAnIndex:
    @pytest.mark.parametrize("path", _doc_files(), ids=lambda p: p.name)
    def test_the_docs_index_links_it(self, path: Path):
        index = (DOCS_DIR / "README.md").read_text(encoding="utf-8")
        assert f"({path.name})" in index, (
            f"docs/{path.name} is not linked from docs/README.md, so a reader browsing "
            "the index cannot find it. Add it to the group it belongs to."
        )

    @pytest.mark.parametrize("path", _doc_files(), ids=lambda p: p.name)
    def test_the_root_readme_links_it(self, path: Path):
        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        assert f"docs/{path.name}" in readme, (
            f"docs/{path.name} is not linked from README.md. The README is the front "
            "door — a document missing from it is effectively invisible."
        )

    def test_no_index_link_is_dead(self):
        """A link to a doc that was deleted or renamed."""
        broken = []
        for index in (REPO_ROOT / "README.md", DOCS_DIR / "README.md"):
            base = index.parent
            for target in re.findall(r"\]\(([^)#]+)[^)]*\)", index.read_text(encoding="utf-8")):
                if target.startswith(("http", "#")):
                    continue
                if not (base / target).exists():
                    broken.append(f"{index.name} -> {target}")
        assert not broken, f"index links pointing at nothing: {broken}"


# =============================================================================
# GET /status resolves whichever ExNode Type holds the live driver and calls a
# small set of functions on its service module. A type missing one of them does
# not fail loudly: the handler catches the AttributeError, logs "Could not read
# <type> state" and serves a fallback payload, so the endpoint keeps answering
# 200 while reporting nothing true about the node.
# =============================================================================

#: Every ``service.<fn>()`` api.py calls on the live module. Extracted from
#: api.py rather than listed here, so a call added there starts being enforced
#: without anyone remembering to come back and update this test.
_SERVICE_CALL_RE = re.compile(r"\bservice\.(\w+)\(")


def _service_modules() -> list[tuple[str, Path]]:
    found = [
        (p.parent.name, p)
        for p in sorted(EX_NODE_TYPES.glob("*/service.py"))
        if p.parent.name != "__pycache__"
    ]
    assert found, "no ExNode Type service modules discovered — has the layout moved?"
    return [*found, ("template", TEMPLATE_PACKAGE / "service.py")]


def _live_service_interface() -> list[str]:
    src = (REPO_ROOT / "src" / "execution_node" / "api.py").read_text(encoding="utf-8")
    names = sorted(set(_SERVICE_CALL_RE.findall(src)))
    assert names, "no service.<fn>() calls found in api.py — has _live_exnode_service moved?"
    return names


class TestEveryExNodeTypeAnswersWhatTheStatusEndpointAsks:
    @pytest.mark.parametrize("name,path", _service_modules(), ids=lambda v: getattr(v, "name", v))
    def test_it_defines_every_function_api_py_calls_on_a_live_service(self, name: str, path: Path):
        defined = {
            node.name
            for node in ast.parse(path.read_text(encoding="utf-8")).body
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        }
        missing = [fn for fn in _live_service_interface() if fn not in defined]
        assert not missing, (
            f"{name}/service.py does not define {missing}, which api.py calls on whichever "
            "service holds the live driver. The AttributeError is swallowed, so GET /status "
            "still returns 200 — with a fallback payload instead of this node's real state."
        )


# =============================================================================
# A REST adapter calls service functions by name. Delete or rename one and
# nothing fails until somebody hits that route: the import succeeds, the app
# starts, and the endpoint raises AttributeError on first use. Found when
# `list_labware_types` was removed by an unrelated edit and
# GET /incubator/labware_types -- the plate-type dropdown -- broke silently,
# with every unit test still green because none of them route.
# =============================================================================

#: ``service.<name>`` as the adapters call it.
_ADAPTER_SERVICE_CALL_RE = re.compile(r"\bservice\.([a-zA-Z_][a-zA-Z0-9_]*)")


def _rest_adapters() -> list[tuple[str, Path]]:
    found = [
        (p.parent.parent.name, p)
        for p in sorted(EX_NODE_TYPES.glob("*/adapters/rest.py"))
        if p.parent.parent.name != "__pycache__"
    ]
    assert found, "no REST adapters discovered — has the layout moved?"
    return [*found, ("template", TEMPLATE_PACKAGE / "adapters" / "rest.py")]


class TestEveryRestRouteCallsSomethingThatExists:
    @pytest.mark.parametrize("name,path", _rest_adapters(), ids=lambda v: getattr(v, "name", v))
    def test_its_service_functions_are_all_defined(self, name: str, path: Path):
        service_path = path.parent.parent / "service.py"
        if not service_path.exists():  # pragma: no cover - a type without one
            pytest.skip(f"{name} has no service module")

        tree = ast.parse(service_path.read_text(encoding="utf-8"))
        defined = {
            node.name
            for node in tree.body
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        } | {
            target.id
            for node in tree.body
            if isinstance(node, ast.Assign)
            for target in node.targets
            if isinstance(target, ast.Name)
        }

        called = set(_ADAPTER_SERVICE_CALL_RE.findall(path.read_text(encoding="utf-8")))
        missing = sorted(n for n in called if n not in defined)
        assert not missing, (
            f"{name}/adapters/rest.py references service.{{{', '.join(missing)}}}, which "
            f"{name}/service.py does not define. The import still succeeds, so the app "
            "starts and the route fails only when somebody calls it."
        )


# -----------------------------------------------------------------------------
# The shared code names no ExNode Type
# -----------------------------------------------------------------------------
SHARED_CODE = [
    REPO_ROOT / "src" / "execution_node" / "api.py",
    *sorted((REPO_ROOT / "src" / "execution_node" / "core").rglob("*.py")),
    *sorted((REPO_ROOT / "src" / "execution_node" / "adapters").rglob("*.py")),
]


def _named_ex_node_type_imports(path: Path) -> list[tuple[int, str]]:
    """Imports of one specific package under ``ex_node_types``.

    Importing ``execution_node.ex_node_types`` itself (the registry) is fine, as
    is ``importlib.import_module(f"...ex_node_types.{name}...")``: neither names
    a type. ``from execution_node.ex_node_types.centrifuge... import ...`` does.
    """
    found = []
    for node in ast.walk(ast.parse(path.read_text(), filename=str(path))):
        if isinstance(node, ast.ImportFrom):
            names = [node.module or ""]
        elif isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        else:
            continue
        found += [
            (node.lineno, name)
            for name in names
            if name.startswith("execution_node.ex_node_types.")
        ]
    return found


class TestTheSharedCodeNamesNoExNodeType:
    """The core, the adapter base classes and the API serve every ExNode Type.

    When one of them imports a specific type, every other type silently lacks
    what that type gets (the device list once reported a driver for centrifuges
    and for nothing else), and deleting or renaming that type breaks code that
    is supposed to be shared. Type-specific behaviour belongs in the type's own
    package, reached through the registry.
    """

    def test_the_sweep_finds_the_shared_code(self):
        assert SHARED_CODE[0].exists()
        assert len(SHARED_CODE) > 10, "shared modules not found — has the layout moved?"

    @pytest.mark.parametrize(
        "path", SHARED_CODE, ids=lambda p: str(p.relative_to(REPO_ROOT / "src"))
    )
    def test_no_shared_module_imports_a_named_type(self, path):
        assert _named_ex_node_type_imports(path) == []


# -----------------------------------------------------------------------------
# Every ExNode that can be stopped can be released
# -----------------------------------------------------------------------------
def _mounted_paths_and_types() -> tuple[set[str], list[str]]:
    """The routes the real app serves, and every ExNode Type with adapters."""
    from execution_node.api import app
    from execution_node.ex_node_types import registry

    paths = {getattr(route, "path", "") for route in app.routes}
    types = sorted(name for name, info in registry.get_all().items() if info.has_adapters)
    return paths, types


def _stops_without_release(paths: set[str], types: list[str]) -> list[str]:
    return [
        name
        for name in types
        if f"/{name}/stop" in paths and f"/{name}/release_e_stop" not in paths
    ]


class TestEveryStoppableExNodeCanBeReleased:
    """POST /<type>/stop latches E_STOP; POST /<type>/release_e_stop clears it.

    The shared header shows RELEASE for every node it can stop, so a type that
    mounts /stop without /release_e_stop leaves an operator who pressed STOP
    with a 404 and no way back short of restarting the node. This reads the
    routes the real app mounts, so it covers a type nobody has written yet.
    """

    def test_every_type_with_adapters_is_mounted(self):
        """mount_exnode_routers() logs and skips an adapter that fails to import.
        A skipped type has no routes at all, and the check below would pass it."""
        paths, types = _mounted_paths_and_types()

        assert types, "no ExNode Types discovered -- has the layout moved?"
        unmounted = [name for name in types if not any(p.startswith(f"/{name}/") for p in paths)]
        assert unmounted == [], f"adapters not mounted: {unmounted}"

    def test_the_sweep_sees_a_stop_route(self):
        paths, types = _mounted_paths_and_types()

        assert any(f"/{name}/stop" in paths for name in types)

    def test_a_missing_release_route_is_reported(self):
        assert _stops_without_release({"/demo/stop"}, ["demo"]) == ["demo"]
        assert _stops_without_release({"/demo/stop", "/demo/release_e_stop"}, ["demo"]) == []

    def test_every_type_with_a_stop_route_has_a_release_route(self):
        paths, types = _mounted_paths_and_types()

        assert _stops_without_release(paths, types) == []
