from threading import RLock

import pytest

from local_ai_hub.service_repository import ServiceRepositoryMixin
from local_ai_hub.operational_mode import set_operational_mode


@pytest.mark.parametrize("state,expected", [
    ({"kind": "preprocessed-watcher", "status": "complete", "phase": "complete", "changed_files": 0}, True),
    ({"kind": "preprocessed-watcher", "status": "complete", "phase": "complete", "changed_files": 1}, False),
    ({"kind": "preprocessed-watcher", "status": "queued", "phase": "inventory", "changed_files": 0}, False),
    ({"kind": "git", "truncated": True, "changed_paths": []}, False),
    ({"kind": "git", "degraded": True, "changed_paths": []}, False),
])
def test_refresh_does_not_claim_unreconciled_index_current(state, expected, tmp_path):
    service = object.__new__(ServiceRepositoryMixin)
    service._repo_cache_state = lambda _: state
    assert service._refresh_changed_intelligence(str(tmp_path)) is expected


def test_foreground_refresh_never_marks_a_bounded_prefix_complete(tmp_path):
    service = object.__new__(ServiceRepositoryMixin)
    service._index_refresh_lock = RLock()
    service._index_refresh_state = {}
    state = {"changed_paths": [f"file{i}.py" for i in range(256)], "changed_files": 257}
    assert not service._refresh_index_paths(tmp_path, "fingerprint", state)
    assert not service._index_refresh_state
    state["changed_paths"].append("extra.py")
    assert not service._refresh_index_paths(tmp_path, "fingerprint", state)


@pytest.mark.parametrize("mode,expected", [("active", True), ("gaming", False), ("preprocessing", False)])
def test_restricted_lookup_does_not_start_foreground_index_refresh(tmp_path, mode, expected):
    state_dir = tmp_path / "state"
    set_operational_mode(state_dir, mode)
    service = object.__new__(ServiceRepositoryMixin)
    service.config = {"server": {"state_dir": str(state_dir)}}
    service._repo_cache_state = lambda _: {"changed_paths": ["changed.py"]}
    calls = []
    service._refresh_index_paths = lambda *args: calls.append(args) or True
    assert service._refresh_changed_intelligence(str(tmp_path)) is expected
    assert bool(calls) is expected
