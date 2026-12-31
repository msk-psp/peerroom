"""Keep the optional Blood integration suite separate from Peer Room's build."""

from pathlib import Path

import pytest


BINARIES = {
    "test_bridge": ("peer_core",),
    "test_workday": ("peer_day", "peer_settle"),
    "test_project": ("peer_project",),
    "test_initiative": ("peer_project", "peer_initiative"),
    "test_growth": ("peer_initiative", "peer_growth"),
}


@pytest.fixture(autouse=True)
def blood_executables(request):
    """Report missing native prerequisites when pytest discovers this subproject."""
    if request.node.name in {
        "test_bad_outputs_are_never_applied",
        "test_paths_never_become_model_text",
    }:
        return
    core = Path(__file__).parent / "core"
    for name in BINARIES.get(request.node.path.stem, ()):
        if not (core / name).is_file():
            pytest.skip(f"Build {name} first (peer-core/README.md)")
