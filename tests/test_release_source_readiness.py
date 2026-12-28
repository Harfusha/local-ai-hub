from copy import deepcopy
import json

import pytest

from tools.release_source_check import source_checks_except_release_status_pass


def candidate_report():
    return {
        "success": False,
        "errors": ["RELEASE.json status must be production-ready"],
        "checks": [
            {"name": "version-consistency", "ok": True},
            {"name": "release-status", "ok": False, "status": "release-candidate", "strict": True},
        ],
    }


def test_candidate_readiness_keeps_production_failure_distinct():
    report = candidate_report()
    assert source_checks_except_release_status_pass(report, release_exit=1, unchanged=True)
    assert report["success"] is False
    assert not source_checks_except_release_status_pass(report, release_exit=1, unchanged=False)
    assert not source_checks_except_release_status_pass(report, release_exit=2, unchanged=True)


@pytest.mark.parametrize("change", ["other_error", "other_check", "wrong_status", "missing_checks", "malformed"])
def test_candidate_readiness_rejects_other_failures(change):
    report = deepcopy(candidate_report())
    if change == "other_error":
        report["errors"].append("missing source")
    elif change == "other_check":
        report["checks"].append({"name": "version", "ok": False})
    elif change == "wrong_status":
        report["checks"][1]["status"] = "draft"
    elif change == "missing_checks":
        report.pop("checks")
    else:
        report["checks"][0]["ok"] = 1
    assert not source_checks_except_release_status_pass(report, release_exit=1, unchanged=True)


def test_snapshot_change_returns_structured_failure(tmp_path, monkeypatch, capsys):
    from tools import release_source_check as checker

    monkeypatch.setattr(checker, "candidate_identity", lambda *a, **k: {"sha256": "a" * 64})

    def changed(*args):
        raise ValueError("Source changed while copying: tests/example.py")

    monkeypatch.setattr(checker, "copy_snapshot", changed)
    assert checker.main(["--root", str(tmp_path)]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["success"] is False and result["classification"] == "source_snapshot_failed"
    assert result["candidate"] == "a" * 64 and result["unchanged"] is None


@pytest.mark.parametrize("case", ["timeout", "invalid_json", "malformed", "false_success", "success"])
def test_snapshot_executes_its_own_checker_and_validates_report(tmp_path, monkeypatch, capsys, case):
    from pathlib import Path
    from types import SimpleNamespace
    from tools import release_source_check as checker

    monkeypatch.setattr(checker, "candidate_identity", lambda *a, **k: {"sha256": "a" * 64})
    monkeypatch.setattr(checker, "copy_snapshot", lambda *a: 1)
    monkeypatch.setattr(checker, "_changed_paths", lambda *a: [])

    def run(command, **kwargs):
        snapshot = Path(command[command.index("--root") + 1])
        assert Path(command[2]) == snapshot / "tools" / "release_check.py"
        if case == "timeout":
            raise checker.subprocess.TimeoutExpired(command, 120)
        output = {
            "invalid_json": "{",
            "malformed": '{"success": true, "checks": [], "errors": []}',
            "false_success": '{"success": false, "checks": [{"name": "x", "ok": false}], "errors": ["x"]}',
            "success": '{"success": true, "checks": [{"name": "x", "ok": true}], "errors": []}',
        }[case]
        return SimpleNamespace(returncode=0, stdout=output)

    monkeypatch.setattr(checker.subprocess, "run", run)
    assert checker.main(["--root", str(tmp_path)]) == (0 if case == "success" else 1)
    result = json.loads(capsys.readouterr().out)
    assert result["success"] is (case == "success")
    if case in {"timeout", "invalid_json", "malformed"}:
        assert result["classification"] == "release_check_failed"
