from types import SimpleNamespace

import pytest

from tools import candidate_check


def _successful_receipt_result():
    identity = {"head": "a" * 40, "sha256": "b" * 64}
    return {
        "success": True,
        "candidate": {**identity, "unchanged": True, "scope": "git-index-and-physical-visible-content"},
        "candidate_after": identity,
        "changed_path_count": 0, "changed_paths": [], "changed_paths_truncated": False,
        "evidence_scope": "local_focused_checks",
        "checks": [{"check": "knowledge", "status": "passed", "exit_code": 0,
                    "output_sha256": "c" * 64, "output_bytes": 10}],
    }


def test_local_receipt_requires_unchanged_candidate_and_new_external_file(tmp_path, monkeypatch):
    root = tmp_path / "checkout"
    root.mkdir()
    receipt = tmp_path / "receipt.json"
    result = _successful_receipt_result()
    with pytest.raises(ValueError, match="outside"):
        candidate_check.write_candidate_receipt(root / "receipt.json", root, result)
    candidate_check.write_candidate_receipt(receipt, root, result)
    original = receipt.read_bytes()
    with pytest.raises(FileExistsError):
        candidate_check.write_candidate_receipt(receipt, root, result)
    assert receipt.read_bytes() == original
    monkeypatch.setattr(candidate_check, "candidate_identity", lambda _: result["candidate_after"])
    verified = candidate_check.verify_candidate_receipt(receipt, root)
    assert verified["success"] and verified["authenticated"] is False
    missing = candidate_check.verify_candidate_receipt(receipt, root, ("knowledge", "migration"))
    assert missing["success"] is False and missing["missing_checks"] == ["migration"]
    monkeypatch.setattr(candidate_check, "candidate_identity", lambda _: {"head": "a" * 40, "sha256": "d" * 64})
    assert candidate_check.verify_candidate_receipt(receipt, root)["success"] is False


@pytest.mark.parametrize("change", ["failed", "changed", "duplicate", "unknown", "bad_hash"])
def test_local_receipt_rejects_invalid_evidence(tmp_path, change):
    result = _successful_receipt_result()
    if change == "failed":
        result["checks"][0]["exit_code"] = 1
    elif change == "changed":
        result["candidate"]["unchanged"] = False
    elif change == "duplicate":
        result["checks"].append(result["checks"][0])
    elif change == "unknown":
        result["checks"][0]["check"] = []
    else:
        result["candidate_after"]["sha256"] = "invalid"
    with pytest.raises(ValueError):
        candidate_check.validate_candidate_receipt({"schema_version": 1, "result": result})


def test_candidate_checks_include_current_budget_and_laya_regressions():
    assert "tests/test_request_budget.py" in candidate_check.CHECKS["execution_budget"]
    assert "tests/test_generation_execution_policy.py" in candidate_check.CHECKS["execution_budget"]
    assert "tests/test_review_claim_grounding.py" in candidate_check.CHECKS["execution_budget"]
    assert "tests/test_laya_evaluation_policy.py" in candidate_check.CHECKS["laya"]
    assert "tests/test_business_logic_export.py" in candidate_check.CHECKS["knowledge"]
    assert "tests/test_desktop_diagnostics_roundtrip.py" in candidate_check.CHECKS["diagnostics"]
    assert "tests/test_diagnostics_http_roundtrip.py" in candidate_check.CHECKS["diagnostics"]


def test_candidate_check_rejects_changed_candidate(tmp_path, monkeypatch):
    identities = iter([
        {"head": "a", "sha256": "first", "file_fingerprints": {"docs/before.md": "1"}, "index_entries": {}},
        {"head": "a", "sha256": "second", "file_fingerprints": {"docs/after.md": "2"}, "index_entries": {}},
    ])
    monkeypatch.setattr(candidate_check, "candidate_identity", lambda _root, **_kwargs: next(identities))

    def run(command, *, cwd, stdout, stderr, timeout):
        assert cwd == tmp_path.resolve() and timeout == 600
        assert command[1:4] == ["-m", "pytest", "-q"]
        stdout.write(b"passed")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(candidate_check.subprocess, "run", run)
    result = candidate_check.run_candidate_checks(tmp_path, ["knowledge"])
    assert result["success"] is False and result["candidate"]["unchanged"] is False
    assert result["candidate"]["sha256"] == "first"
    assert result["candidate_after"] == {"head": "a", "sha256": "second"}
    assert result["changed_path_count"] == 2
    assert result["changed_paths"] == ["docs/after.md", "docs/before.md"]
    assert result["checks"][0]["status"] == "passed"
    assert result["checks"][0]["output_bytes"] == 6


def test_candidate_check_bounds_changed_paths_and_omits_file_fingerprints(tmp_path, monkeypatch):
    before_files = {f"before/{i:02}.md": str(i) for i in range(25)}
    after_files = {f"after/{i:02}.md": str(i) for i in range(25)}
    identities = iter([
        {"head": "a", "sha256": "first", "file_fingerprints": before_files, "index_entries": {}},
        {"head": "a", "sha256": "second", "file_fingerprints": after_files, "index_entries": {}},
    ])
    monkeypatch.setattr(candidate_check, "candidate_identity", lambda _root, **_kwargs: next(identities))
    monkeypatch.setattr(candidate_check.subprocess, "run", lambda *_args, **_kwargs: SimpleNamespace(returncode=0))

    result = candidate_check.run_candidate_checks(tmp_path, ["knowledge"])

    assert result["changed_path_count"] == 50
    assert len(result["changed_paths"]) == candidate_check.MAX_CHANGED_PATHS
    assert result["changed_paths_truncated"] is True
    assert "file_fingerprints" not in result["candidate"]
    assert "file_fingerprints" not in result["candidate_after"]


def test_candidate_check_reports_bounded_identity_failure(tmp_path, monkeypatch):
    calls = 0

    def identity(root, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            return {"head": "a", "sha256": "first"}
        raise FileNotFoundError(2, "missing", str(root / "src" / "changed.py"))

    monkeypatch.setattr(candidate_check, "candidate_identity", identity)
    monkeypatch.setattr(candidate_check.subprocess, "run", lambda *_args, **_kwargs: SimpleNamespace(returncode=0))
    result = candidate_check.run_candidate_checks(tmp_path, ["knowledge"])
    assert result["success"] is False
    assert result["candidate_after"] is None
    assert result["candidate_after_error"] == {"type": "FileNotFoundError", "path": "src/changed.py"}
    assert candidate_check._identity_error(ValueError("candidate file link is unsupported: private/path"), tmp_path) == {
        "type": "ValueError", "reason": "candidate file link is unsupported",
    }
    assert candidate_check._identity_error(ValueError("candidate file changed during hashing"), tmp_path) == {
        "type": "ValueError", "reason": "candidate file changed during hashing",
    }
    assert candidate_check._identity_error(FileNotFoundError(2, "missing", str(tmp_path.parent / "private")), tmp_path) == {
        "type": "FileNotFoundError",
    }


def test_failed_check_reports_only_selected_test_names(tmp_path, monkeypatch):
    monkeypatch.setattr(candidate_check, "candidate_identity", lambda *_args, **_kwargs: {"sha256": "same"})

    def run(*args, stdout, **kwargs):
        stdout.write(b"FAILED tests/other.py::test_other\n")
        stdout.write(b"FAILED tests\\test_preprocessing_enrichment.py::test_rule[private value] - detail\r\n")
        stdout.write(b"FAILED tests/test_preprocessing_enrichment.py::test_rule[another]\n")
        stdout.write(b"ERROR tests/test_business_logic_acceptance.py - private detail\n")
        return SimpleNamespace(returncode=1)

    monkeypatch.setattr(candidate_check.subprocess, "run", run)
    result = candidate_check.run_candidate_checks(tmp_path, ["knowledge"])
    assert result["success"] is False
    assert result["checks"][0]["failure_locations"] == [
        "tests/test_preprocessing_enrichment.py::test_rule", "tests/test_business_logic_acceptance.py",
    ]
    assert "private" not in str(result)


@pytest.mark.parametrize("names", [[], ["unknown"], ["laya", "laya"]])
def test_candidate_check_requires_distinct_named_checks(tmp_path, names):
    with pytest.raises(ValueError):
        candidate_check.run_candidate_checks(tmp_path, names)
