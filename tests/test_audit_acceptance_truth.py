"""Static audit claims are never sufficient to approve a release."""
from __future__ import annotations

import json
import subprocess

import pytest

from tools import generate_audit_acceptance as audit


def test_git_head_is_resolved_in_candidate_root(monkeypatch, tmp_path):
    monkeypatch.setattr(audit, "ROOT", tmp_path)
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs))
        return subprocess.CompletedProcess(command, 0, stdout="a" * 40 + "\n")

    monkeypatch.setattr(audit.subprocess, "run", run)
    assert audit.get_git_head() == "a" * 40
    assert calls[0][1]["cwd"] == tmp_path
    assert calls[0][1]["timeout"] > 0


def test_git_head_timeout_fails_closed(monkeypatch):
    def run(command, **kwargs):
        raise subprocess.TimeoutExpired(command, kwargs["timeout"])

    monkeypatch.setattr(audit.subprocess, "run", run)
    assert audit.get_git_head() == "unknown"


@pytest.fixture(autouse=True)
def candidate_identity(monkeypatch):
    monkeypatch.setattr(audit, "get_candidate_sha256", lambda: "b" * 64)


@pytest.mark.parametrize("counts", [
    {}, {"passed_assertions": 1}, {"assertion_count": 1},
    {"passed_assertions": 0, "assertion_count": 1},
    {"passed_assertions": True, "assertion_count": 1},
    {"passed_assertions": "1", "assertion_count": 1},
    {"passed_assertions": 2, "assertion_count": 1},
    {"passed_assertions": 1, "assertion_count": 2},
])
def test_assertion_evidence_requires_explicit_consistent_integer_counts(counts):
    assert audit._has_assertion_evidence(counts) is False


@pytest.mark.parametrize("identities,expected", [
    (["b" * 64, "b" * 64], "LOCAL_TESTED"),
    (["c" * 64], "UNVERIFIED"),
    (["b" * 64, "c" * 64], "UNVERIFIED"),
    ([None], "UNVERIFIED"),
])
def test_receipt_requires_stable_physical_candidate(tmp_path, monkeypatch, identities, expected):
    monkeypatch.setattr(audit, "get_git_head", lambda: "a" * 40)
    values = iter(identities)
    monkeypatch.setattr(audit, "get_candidate_sha256", lambda: next(values))
    receipts = tmp_path / "receipts"
    receipts.mkdir()
    item = next(x for x in audit.AUDIT_ITEMS if x["status"] == "SOURCE_VERIFIED")
    receipt = {"item_id": item["id"], "source_sha": "a" * 40, "candidate_sha256": "b" * 64,
               "command": item["verification_command"], "exit_code": 0,
               "passed_assertions": 1, "assertion_count": 1, "timestamp_utc": "2026-11-15T12:00:00Z"}
    (receipts / (item["id"] + ".json")).write_text(json.dumps(receipt), encoding="utf-8")
    report = audit.generate_acceptance(tmp_path / "report.json", receipts_dir=receipts)
    assert next(x for x in report["items"] if x["id"] == item["id"])["verification_status"] == expected


def test_bound_report_cannot_change_its_own_candidate(tmp_path, monkeypatch):
    root = tmp_path / "checkout"
    root.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    (root / ".gitignore").write_text("ignored.json\n", encoding="utf-8")
    tracked = root / "tracked.json"
    tracked.write_text("original", encoding="utf-8")
    subprocess.run(["git", "add", "--", "tracked.json"], cwd=root, check=True)
    monkeypatch.setattr(audit, "ROOT", root)
    monkeypatch.setattr(audit, "get_git_head", lambda: "a" * 40)
    receipts = tmp_path / "receipts"
    receipts.mkdir()
    item = next(x for x in audit.AUDIT_ITEMS if x["status"] == "SOURCE_VERIFIED")
    (receipts / (item["id"] + ".json")).write_text(json.dumps({
        "item_id": item["id"], "source_sha": "a" * 40, "candidate_sha256": "b" * 64,
        "command": item["verification_command"], "exit_code": 0, "passed_assertions": 1,
        "assertion_count": 1, "timestamp_utc": "2026-11-15T12:00:00Z",
    }), encoding="utf-8")
    for target in (tracked, root / "new.json"):
        with pytest.raises(ValueError, match="Candidate-bound reports"):
            audit.generate_acceptance(target, receipts_dir=receipts)
    assert tracked.read_text(encoding="utf-8") == "original"
    for target in (root / "ignored.json", tmp_path / "external.json"):
        report = audit.generate_acceptance(target, receipts_dir=receipts)
        assert report["summary"]["locally_tested_count"] == 1
    audit.generate_acceptance(tracked)
    assert json.loads(tracked.read_text(encoding="utf-8"))["summary"]["locally_tested_count"] == 0


def test_no_receipts_never_produces_a_ready_release(tmp_path, monkeypatch):
    monkeypatch.setattr(audit, "get_git_head", lambda: "a" * 40)
    result = audit.generate_acceptance(tmp_path / "audit.json")
    assert result["summary"]["verified_count"] == 0
    assert result["summary"]["unverified_count"] > 0
    assert result["summary"]["regressions_count"] is None
    assert result["release_gate"]["approved"] is False
    assert result["summary"]["overall_status"] == "BLOCKED"
    assert not any(x.get("verification_status") == "CI_GREEN" for x in result["items"])


def test_receipts_reject_stale_sha_and_failed_or_wrong_commands(tmp_path, monkeypatch):
    monkeypatch.setattr(audit, "get_git_head", lambda: "a" * 40)
    receipts = tmp_path / "receipts"
    receipts.mkdir()
    item = next(x for x in audit.AUDIT_ITEMS if x["status"] == "SOURCE_VERIFIED")
    receipt = {
        "item_id": item["id"], "source_sha": "b" * 40,
        "command": item["verification_command"], "exit_code": 0,
        "timestamp_utc": "2026-11-15T12:00:00Z",
    }
    path = receipts / (item["id"] + ".json")
    path.write_text(json.dumps(receipt), encoding="utf-8")
    report = audit.generate_acceptance(tmp_path / "report.json", receipts_dir=receipts)
    assert next(x for x in report["items"] if x["id"] == item["id"])["verification_status"] == "UNVERIFIED"
    receipt["source_sha"] = "a" * 40
    receipt["exit_code"] = 1
    path.write_text(json.dumps(receipt), encoding="utf-8")
    report = audit.generate_acceptance(tmp_path / "report.json", receipts_dir=receipts)
    assert next(x for x in report["items"] if x["id"] == item["id"])["verification_status"] == "UNVERIFIED"
    receipt["exit_code"] = 0
    receipt["command"] = "echo fake pass"
    path.write_text(json.dumps(receipt), encoding="utf-8")
    report = audit.generate_acceptance(tmp_path / "report.json", receipts_dir=receipts)
    assert next(x for x in report["items"] if x["id"] == item["id"])["verification_status"] == "UNVERIFIED"


@pytest.mark.parametrize(("passed", "expected"), [(1, "UNVERIFIED"), (2, "LOCAL_TESTED")])
def test_current_local_receipt_does_not_imply_ci_or_live_acceptance(tmp_path, monkeypatch, passed, expected):
    monkeypatch.setattr(audit, "get_git_head", lambda: "a" * 40)
    receipts = tmp_path / "receipts"
    receipts.mkdir()
    item = next(x for x in audit.AUDIT_ITEMS if x["status"] == "SOURCE_VERIFIED")
    (receipts / (item["id"] + ".json")).write_text(json.dumps({
        "item_id": item["id"], "source_sha": "a" * 40, "candidate_sha256": "b" * 64,
        "passed_assertions": passed, "assertion_count": 2,
        "command": item["verification_command"], "exit_code": 0,
        "timestamp_utc": "2026-11-15T12:00:00Z",
    }), encoding="utf-8")
    result = audit.generate_acceptance(tmp_path / "report.json", receipts_dir=receipts)
    entry = next(x for x in result["items"] if x["id"] == item["id"])
    assert entry["verification_status"] == expected
    assert (entry["verification_receipt"] is not None) == (expected == "LOCAL_TESTED")
    assert result["release_gate"]["approved"] is False
    assert result["summary"]["verified_count"] == 0
    assert result["summary"]["regressions_count"] is None


def test_receipts_reject_mock_skipped_and_assertionless_records(tmp_path, monkeypatch):
    monkeypatch.setattr(audit, "get_git_head", lambda: "a" * 40)
    receipts = tmp_path / "receipts"
    receipts.mkdir()
    item = next(x for x in audit.AUDIT_ITEMS if x["status"] == "SOURCE_VERIFIED")
    receipt_file = receipts / f"{item['id']}.json"

    # 1. Mock receipt rejected
    receipt_file.write_text(json.dumps({
        "item_id": item["id"], "source_sha": "a" * 40,
        "command": item["verification_command"], "exit_code": 0,
        "timestamp_utc": "2026-11-24T12:00:00Z", "mock": True,
    }), encoding="utf-8")
    report = audit.generate_acceptance(tmp_path / "report.json", receipts_dir=receipts)
    assert next(x for x in report["items"] if x["id"] == item["id"])["verification_status"] == "UNVERIFIED"

    # 2. Skipped receipt rejected
    receipt_file.write_text(json.dumps({
        "item_id": item["id"], "source_sha": "a" * 40,
        "command": item["verification_command"], "exit_code": 0,
        "timestamp_utc": "2026-11-24T12:00:00Z", "skipped": True,
    }), encoding="utf-8")
    report = audit.generate_acceptance(tmp_path / "report.json", receipts_dir=receipts)
    assert next(x for x in report["items"] if x["id"] == item["id"])["verification_status"] == "UNVERIFIED"

    # 3. Assertionless receipt rejected (passed_assertions == 0)
    receipt_file.write_text(json.dumps({
        "item_id": item["id"], "source_sha": "a" * 40,
        "command": item["verification_command"], "exit_code": 0,
        "timestamp_utc": "2026-11-24T12:00:00Z", "passed_assertions": 0,
    }), encoding="utf-8")
    report = audit.generate_acceptance(tmp_path / "report.json", receipts_dir=receipts)
    assert next(x for x in report["items"] if x["id"] == item["id"])["verification_status"] == "UNVERIFIED"


def test_receipts_support_finding_id_alias_and_flag_stale_commit_drift(tmp_path, monkeypatch):
    monkeypatch.setattr(audit, "get_git_head", lambda: "c" * 40)
    receipts = tmp_path / "receipts"
    receipts.mkdir()
    item = next(x for x in audit.AUDIT_ITEMS if x["status"] == "SOURCE_VERIFIED")
    receipt_file = receipts / f"{item['id']}.json"

    receipt_file.write_text(json.dumps({
        "finding_id": item["id"],
        "commit_sha": "d" * 40,  # drifted from head "c" * 40
        "verification_command": item["verification_command"],
        "exit_code": 0,
        "timestamp_utc": "2026-11-24T12:00:00Z",
    }), encoding="utf-8")
    report = audit.generate_acceptance(tmp_path / "report.json", receipts_dir=receipts)
    res_item = next(x for x in report["items"] if x["id"] == item["id"])
    assert res_item["verification_status"] == "UNVERIFIED"
    assert res_item["stale"] is True
    assert "commit drift" in res_item["stale_reason"]

