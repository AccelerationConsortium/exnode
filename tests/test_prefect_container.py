"""
Prefect Container Startup Tests
> ExNodeFactory

The container's job is to keep every ExNode flow served, and to become visibly
unhealthy the moment one stops being served. A container lives or dies with its
FOREGROUND process, and ``set -e`` does not apply to background jobs, so a
script that backgrounds a flow can leave the container healthy while that
flow's deployments go silently unserved.

These tests run the real start.sh against stand-in flow files (APP_DIR), so they
check what the container will actually do rather than what the script says.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
START_SH = REPO_ROOT / "docker" / "adapters" / "prefect" / "start.sh"
DOCKERFILE = REPO_ROOT / "docker" / "adapters" / "prefect" / "Dockerfile"

# Every flow file that defines deployments and must therefore be served.
ALL_FLOWS = ("centrifuge_spin_flow",)

BASH = shutil.which("bash") or "/bin/bash"


def _stub_flows(tmp_path: Path, dying: str | None = None, die_after: float = 0.3) -> Path:
    """Build an APP_DIR of fake flows: all sleep, except ``dying`` which exits."""
    flows = tmp_path / "flows"
    flows.mkdir()
    for name in ALL_FLOWS:
        if name == dying:
            body = f"import time, sys\ntime.sleep({die_after})\nsys.exit(3)\n"
        else:
            body = "import time\ntime.sleep(30)\n"
        (flows / f"{name}.py").write_text(body)
    return tmp_path


def _run(app_dir: Path, timeout: float = 20.0) -> subprocess.CompletedProcess:
    # Fixed arguments, no shell, resolved interpreter: the only variable is a
    # pytest tmp_path.
    return subprocess.run(  # noqa: S603
        [BASH, str(START_SH)],
        env={"PATH": os.environ["PATH"], "APP_DIR": str(app_dir)},
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


class TestEveryFlowIsServed:
    def test_the_script_launches_every_flow(self, tmp_path):
        """A flow missing from the script has no deployments at all."""
        result = _run(_stub_flows(tmp_path, dying="centrifuge_spin_flow"))
        for name in ALL_FLOWS:
            assert f"Starting {name}" in result.stdout, (
                f"{name} is never started, so nothing serves its deployments. "
                f"stdout={result.stdout!r}"
            )

    def test_no_flow_file_is_left_out_of_the_script(self):
        """Adding a flow file without adding it here would silently unserve it."""
        served = START_SH.read_text()
        for path in (REPO_ROOT / "flows").glob("*.py"):
            if path.stem.startswith("_"):
                continue  # private modules are helpers, not served flows
            assert (
                path.stem in served
            ), f"flows/{path.name} defines flows but start.sh never launches it"


class TestADeadFlowTakesTheContainerDown:
    """The core fix: a crashed flow must be loud, not silent."""

    @pytest.mark.parametrize("dying", ALL_FLOWS)
    def test_any_flow_dying_ends_the_script(self, tmp_path, dying):
        result = _run(_stub_flows(tmp_path, dying=dying))
        assert result.returncode != 0, (
            f"{dying} died but the script exited cleanly; the container would stay "
            "healthy with that flow unserved"
        )

    def test_the_surviving_flows_are_torn_down(self, tmp_path):
        """No orphans: the other flows must not outlive the script."""
        result = _run(_stub_flows(tmp_path, dying="centrifuge_spin_flow"))
        assert result.returncode != 0
        assert "Shutting down the rest" in result.stdout

    def test_a_clean_exit_still_reports_failure(self, tmp_path):
        """A serving process returning 0 is still abnormal -- it stopped serving."""
        flows = tmp_path / "flows"
        flows.mkdir()
        for name in ALL_FLOWS:
            body = "import time\ntime.sleep(30)\n"
            if name == "centrifuge_spin_flow":
                body = "import sys\nsys.exit(0)\n"
            (flows / f"{name}.py").write_text(body)

        result = _run(tmp_path)
        assert result.returncode != 0, (
            "a flow exiting 0 looked like a clean shutdown; the container would "
            "not be restarted even though nothing is being served"
        )


class TestTheDockerfileUsesTheScript:
    def test_the_script_is_copied_not_inlined(self):
        """It lived as a printf heredoc, which could not be read, linted or tested."""
        text = DOCKERFILE.read_text()
        assert "COPY docker/adapters/prefect/start.sh" in text
        # Match the inlining pattern itself, not the word "printf" -- the COPY
        # line's own comment mentions it.
        assert "printf '#!" not in text, "the startup script is inlined again"

    def test_the_entrypoint_runs_it(self):
        assert 'ENTRYPOINT ["/app/start.sh"]' in DOCKERFILE.read_text()


class TestOneDeploymentMechanism:
    """M-DOC3: four things defined deployments and only serve() ran.

    Two prefect.yaml files (one of them unusable -- its entrypoints resolve from
    neither directory) and a _deploy.py that covered only the centrifuge, none of
    which the container uses, and all naming deployments differently from the
    ones serve() actually creates. Dead config that still looks authoritative is
    worse than none: a fix written into it silently reaches nobody, which is
    exactly what happened to the M-CF4 precondition note.
    """

    def test_no_prefect_yaml_has_reappeared(self):
        strays = [
            str(p.relative_to(REPO_ROOT))
            for p in REPO_ROOT.glob("**/prefect.yaml")
            if ".venv" not in p.parts and "node_modules" not in p.parts
        ]
        assert not strays, (
            f"prefect.yaml is back at {strays}. Deployments are defined by serve() "
            "in the flow files; a second mechanism means two sets of deployment "
            "names and a config nobody's edits take effect in. If work pools are "
            "genuinely needed, migrate serve() over rather than running both."
        )

    def test_the_precondition_reaches_the_prefect_ui(self):
        """@flow(description=...) is what Prefect shows -- not the docstring.

        The M-CF4 warning was written into the docstring and a prefect.yaml, so a
        Prefect user never saw either.
        """
        import sys

        flows_dir = str(REPO_ROOT / "flows")
        if flows_dir not in sys.path:
            sys.path.insert(0, flows_dir)
        import centrifuge_spin_flow

        description = centrifuge_spin_flow.spin_flow.description or ""
        assert "transfer station" in description
        assert "resources/occupy" in description


# -----------------------------------------------------------------------------
# The container installs the Prefect the project locked
# -----------------------------------------------------------------------------
REQUIREMENTS = REPO_ROOT / "docker" / "adapters" / "prefect" / "requirements.txt"
UV_LOCK = REPO_ROOT / "uv.lock"


def _pinned_prefect() -> str:
    pins = re.findall(r"^prefect==(\S+)$", REQUIREMENTS.read_text(), flags=re.MULTILINE)
    assert len(pins) == 1, "requirements.txt must pin prefect exactly once"
    return pins[0]


def _locked_prefect() -> str:
    found = re.search(r'^name = "prefect"\nversion = "([^"]+)"$', UV_LOCK.read_text(), re.MULTILINE)
    assert found, "uv.lock has no prefect package -- has the prefect extra moved?"
    return found.group(1)


def test_the_container_pins_the_locked_prefect():
    """The image's pin must be the version uv.lock resolves.

    Prefect was upgraded in pyproject.toml and uv.lock to clear published CVEs
    while this file still pinned 3.4.3, so every test passed against the fixed
    version and the container went on running the vulnerable one. The Dockerfile
    now installs with uv.lock as constraints, so a pin that disagrees with the
    lock fails the image build; this catches it before anyone builds.
    """
    assert _pinned_prefect() == _locked_prefect()
