"""Synthetic cache-only Git metadata; no actual repository or Git invocation."""
from __future__ import annotations

from types import SimpleNamespace as N

import pytest

from local_ai_hub.repo_state import RepoStateTracker
from local_ai_hub.process_utils import canonical_path
from tools.desktop_dispatch import dispatch
from tools import desktop_dispatch_observability


def test_last_git_observation_never_probes_or_claims_current(tmp_path, monkeypatch):
    root = str(tmp_path.resolve())
    tracker = RepoStateTracker({})
    def forbidden(*args, **kwargs):
        raise AssertionError("cache-only metadata must never probe Git or refresh the fingerprint")
    monkeypatch.setattr(tracker, "_probe", forbidden)
    monkeypatch.setattr(tracker, "fingerprint", forbidden)
    assert tracker.last_git_observation(root)["state"] == "unknown"
    record = {"success":True,"root":root,"kind":"git","head":"a"*40,"dirty":True,
              "changed_files":3,"created_at":100.0,"degraded":False,"stale":False,
              "truncated":False,"changed_paths":["synthetic private path"],"fingerprint":"synthetic"}
    tracker._last_good[canonical_path(root)] = dict(record)
    preview = tracker.last_git_observation(root)
    assert preview["observed_at"] == 100.0 and preview["changed_paths"] == 3
    assert preview["head"] == "a"*40 and preview["current_state_checked"] is False
    assert "fingerprint" not in preview and tracker._last_good[canonical_path(root)] == record
    tracker._last_good[canonical_path(root)] = {**record,"dirty":True,"changed_files":0}
    assert tracker.last_git_observation(root)["changed_paths"] is None
    tracker._last_good[canonical_path(root)] = {**record,"dirty":False,"changed_files":0,"head":""}
    preview = tracker.last_git_observation(root)
    assert preview["dirty"] is False and preview["changed_paths"] == 0 and preview["head_state"] == "initial"
    tracker._last_good[canonical_path(root)] = {**record,"stale":True}
    assert tracker.last_git_observation(root)["state"] == "unknown"


def test_changes_metadata_read_does_not_invoke_current_git_operation(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    receipt = {"success":True,"scope":"recorded_root_git_observation","root":root,
               "state":"unknown","observed_at":None,"head":None,"head_state":"unknown",
               "dirty":None,"changed_paths":None,"fingerprint_truncated":None,"current_state_checked":False}
    calls = []
    def checked_get(control, path):
        calls.append(path)
        return receipt
    monkeypatch.setattr(desktop_dispatch_observability,"checked_get",checked_get)
    bridge = N(explicit_root=lambda value:value,text_field=lambda args,key,limit:args[key])
    assert dispatch(bridge,None,{"op":"read","args":{"root":root,"view":"Changes & commits",
        "cached_git_metadata":True}}) == receipt
    assert len(calls) == 1 and calls[0].startswith("/api/repo/state?")
    assert "cached_git_metadata=true" in calls[0]
    with pytest.raises(ValueError):
        dispatch(bridge,None,{"op":"read","args":{"root":root,"view":"Changes & commits","cached_git_metadata":True,"force":True}})
