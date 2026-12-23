from __future__ import annotations

import json
import runpy
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize("operation", ["sequence-apply", "sequence-status", "sequence-verify"])
def test_local_sequence_accepts_no_verification_file(tmp_path, monkeypatch, capsys, operation):
    import local_ai_hub.change_commit_execution as execution

    script = Path(__file__).parents[1] / "tools" / "hubctl.py"
    main = runpy.run_path(str(script))["main"]
    monkeypatch.setitem(main.__globals__, "load_config", lambda *_: {"server": {"state_dir": str(tmp_path / "state")}})
    calls = []

    def execute(_config, _engine, _leases, **kwargs):
        calls.append(kwargs)
        return {"success": True, "preview_digest": "preview", "steps": []}

    monkeypatch.setattr(execution, "execute_staged_commit", execute)
    import local_ai_hub.change_tree_verification as verification
    monkeypatch.setattr(verification, "verify_sequence", lambda _root, result, manifest, _journal, **_kw: result)
    record = tmp_path / "sequence.json"
    record.write_text(json.dumps([{"paths": ["a"], "message": "fix: local"}]), encoding="utf8")
    argv = ["hubctl", "changes", operation, "--root", str(tmp_path), "--expected-revision", "rev",
            "--expected-tree", "tree", "--changed-path", "a", "--record-file", str(record),
            ]
    if operation != "sequence-verify":
        argv.extend(["--preview-digest", "preview"])
    if operation == "sequence-apply":
        argv.append("--apply")
    monkeypatch.setattr(sys, "argv", argv)
    assert main() == 0
    assert len(calls) == 1
    assert calls[0]["verification_manifest"] is None
    assert calls[0]["approved"] is (operation == "sequence-apply")
