"""Batch replacement prewrite receipts never dispatch a target file mutation."""
import pathlib
import subprocess
from types import SimpleNamespace

import pytest

from local_ai_hub import deterministic_search, service_repository
from local_ai_hub.http_server import _api_result_http_response


class SyntheticPath:
    def __init__(self, value):
        self.path = value.path if isinstance(value, SyntheticPath) else pathlib.PurePosixPath(value)

    def __truediv__(self, value):
        return SyntheticPath(self.path / value)

    def resolve(self):
        return self

    def expanduser(self):
        return self

    def is_relative_to(self, other):
        return self.path.is_relative_to(SyntheticPath(other).path)

    def relative_to(self, other):
        return self.path.relative_to(SyntheticPath(other).path)

    def is_file(self):
        return True

    @property
    def suffix(self):
        return self.path.suffix

    def __str__(self):
        return str(self.path)

    def __hash__(self):
        return hash(self.path)

    def __eq__(self, other):
        return isinstance(other, SyntheticPath) and self.path == other.path

    def read_bytes(self):
        return b"old\n"

    def write_bytes(self, _value):
        pytest.fail("prewrite failure dispatched a target write")


def _git_result(code=0, out=b"", err=b"", truncated=False):
    return SimpleNamespace(
        returncode=code, stdout=out, stderr=err,
        stdout_truncated=truncated, stderr_truncated=False,
    )


def _dirty():
    return _git_result(out=b" M f.txt\n")


def _wire(result, status, code):
    actual, body = _api_result_http_response(result)
    assert actual == status and body["status_code"] == status
    assert body["error_code"] == code
    assert body["applied"] is False and body["operation_not_started"] is True
    assert body["terminal"] is True and body["retryable"] is False
    assert "request_not_sent" not in body and "outcome_unknown" not in body
    assert "private-sentinel" not in body["error"]
    return body


@pytest.mark.parametrize(("git", "read_error", "status", "code"), [
    ({"status": subprocess.TimeoutExpired("private-sentinel", 5)}, None, 504, "git_status_timeout"),
    ({"status": OSError("private-sentinel")}, None, 503, "git_status_unavailable"),
    ({"status": _git_result(truncated=True)}, None, 422, "git_status_incomplete"),
    ({"status": _git_result(128, err=b"private-sentinel")}, None, 503, "git_status_failed"),
    ({"status": _dirty(), "diff": subprocess.TimeoutExpired("private-sentinel", 5)}, None, 504, "git_diff_timeout"),
    ({"status": _dirty(), "diff": OSError("private-sentinel")}, None, 503, "git_diff_unavailable"),
    ({"status": _dirty(), "diff": _git_result(1, err=b"private-sentinel")}, None, 503, "git_diff_failed"),
    ({"status": _dirty(), "diff": _git_result(truncated=True)}, None, 422, "git_diff_incomplete"),
    ({}, PermissionError("private-sentinel"), 403, "source_read_denied"),
    ({}, FileNotFoundError("private-sentinel"), 409, "source_disappeared"),
    ({}, OSError("private-sentinel"), 503, "source_read_failed"),
    ({}, UnicodeDecodeError("utf-8", b"\xff", 0, 1, "private-sentinel"), 422, "source_encoding_invalid"),
])
def test_prewrite_git_and_source_failures_are_typed_without_writes(
        monkeypatch, git, read_error, status, code):
    calls, reads = [], []

    def run(argv, **_kwargs):
        calls.append(argv[3])
        result = git.get(argv[3], _git_result())
        if isinstance(result, Exception):
            raise result
        return result

    def read(_path):
        reads.append(1)
        if read_error is not None:
            raise read_error
        return b"old\n"

    monkeypatch.setattr(deterministic_search, "Path", SyntheticPath)
    monkeypatch.setattr(deterministic_search, "run_hidden", run)
    monkeypatch.setattr(deterministic_search, "hidden_run_kwargs", lambda: {})
    monkeypatch.setattr(SyntheticPath, "read_bytes", read)
    result = deterministic_search.DeterministicSearchMixin.batch_replace(
        SimpleNamespace(_root=lambda root: root), "/synthetic",
        [{"path": "f.txt", "old": "old", "new": "new"}],
    )
    body = _wire(result, status, "batch_replace_" + code)
    assert body["path"] == "f.txt"
    assert reads == ([1] if read_error is not None else [])
    assert calls == (["status", "diff"] if "diff" in git else ["status"])


@pytest.mark.parametrize("non_git", [True, False])
def test_clean_or_non_git_dry_run_retains_existing_behavior(monkeypatch, non_git):
    monkeypatch.setattr(deterministic_search, "Path", SyntheticPath)
    monkeypatch.setattr(deterministic_search, "hidden_run_kwargs", lambda: {})
    monkeypatch.setattr(
        deterministic_search, "run_hidden",
        lambda *_a, **_kw: _git_result(128, err=b"not a git repository") if non_git else _git_result(),
    )
    result = deterministic_search.DeterministicSearchMixin.batch_replace(
        SimpleNamespace(_root=lambda root: root), "/synthetic",
        [{"path": "f.txt", "old": "old", "new": "new"}], dry_run=True,
    )
    assert result == {"success": True, "applied": False, "dry_run": True,
                      "edits_count": 1, "modified_files": ["f.txt"]}


@pytest.mark.parametrize(("case", "status", "code"), [
    ("disabled_feature", 403, "batch_replace_disabled"),
    ("disabled_engine", 503, "deterministic_engine_disabled"),
    ("owner_half_pair", 400, "batch_replace_invalid_lease"),
    ("invalid_owner", 400, "batch_replace_invalid_lease"),
    ("missing_store", 503, "lease_store_unavailable"),
    ("lease_list_failure", 503, "lease_verification_failed"),
    ("missing_exact_lease", 409, "batch_replace_lease_not_found"),
])
def test_service_preflight_reports_no_mutation_and_no_automatic_retry(monkeypatch, case, status, code):
    def forbidden(*_args, **_kwargs):
        pytest.fail("preflight failure dispatched deterministic replacement")

    def bad_list(_root):
        raise OSError("private-sentinel")

    engine = None if case == "disabled_engine" else SimpleNamespace(batch_replace=forbidden)
    service = SimpleNamespace(config={}, deterministic=engine)
    monkeypatch.setattr(service_repository, "feature_allowed", lambda *_a: case != "disabled_feature")
    monkeypatch.setattr(service_repository, "Path", SyntheticPath)
    kwargs = {}
    if case == "owner_half_pair":
        kwargs = {"owner": "fixture"}
    elif case == "invalid_owner":
        kwargs = {"owner": "", "lease_id": "fixture"}
    elif case in {"missing_store", "lease_list_failure", "missing_exact_lease"}:
        kwargs = {"owner": "fixture", "lease_id": "fixture"}
        if case == "lease_list_failure":
            kwargs["lease_store"] = SimpleNamespace(list=bad_list)
        elif case == "missing_exact_lease":
            kwargs["lease_store"] = SimpleNamespace(list=lambda _root: [])
    result = service_repository.ServiceRepositoryMixin.batch_replace(
        service, "/synthetic", [{"path": "f.txt", "old": "old", "new": "new"}], **kwargs,
    )
    _wire(result, status, code)


def test_service_exact_verified_lease_still_dispatches_unchanged(monkeypatch):
    calls = []
    service = SimpleNamespace(
        config={}, deterministic=SimpleNamespace(
            batch_replace=lambda *args, **kwargs: calls.append((args, kwargs)) or {"success": True}
        )
    )
    monkeypatch.setattr(service_repository, "feature_allowed", lambda *_a: True)
    monkeypatch.setattr(service_repository, "Path", SyntheticPath)
    edits = [{"path": "f.txt", "old": "old", "new": "new"}]
    result = service_repository.ServiceRepositoryMixin.batch_replace(
        service, "/synthetic", edits, dry_run=True, owner="fixture", lease_id="fixture-id",
        lease_store=SimpleNamespace(list=lambda _root: [
            {"root": "/synthetic", "owner": "fixture", "lease_id": "fixture-id", "path": "f.txt"}
        ]),
    )
    assert result == {"success": True}
    assert calls == [(("/synthetic", edits), {"dry_run": True, "owned_paths": ["f.txt"]})]


@pytest.mark.parametrize(("stage", "timeout", "flags", "expected"), [
    ("status", True, {"cleanup_unconfirmed": True}, {"cleanup_unconfirmed": True}),
    ("diff", False, {"output_capture_unconfirmed": True}, {"output_capture_unconfirmed": True}),
    ("diff", True, {"cleanup_unconfirmed": True, "output_capture_unconfirmed": True},
     {"cleanup_unconfirmed": True, "output_capture_unconfirmed": True}),
    ("status", False, {"cleanup_unconfirmed": 1, "output_capture_unconfirmed": "true"}, {}),
])
def test_prewrite_does_not_invent_inspection_cleanup_confirmation(
        monkeypatch, stage, timeout, flags, expected):
    error = subprocess.TimeoutExpired("private-sentinel", 5) if timeout else OSError("private-sentinel")
    for flag, value in flags.items():
        setattr(error, flag, value)
    def run(argv, **_kwargs):
        if argv[3] == stage:
            raise error
        return _dirty()
    monkeypatch.setattr(deterministic_search, "Path", SyntheticPath)
    monkeypatch.setattr(deterministic_search, "run_hidden", run)
    monkeypatch.setattr(deterministic_search, "hidden_run_kwargs", lambda: {})
    result = deterministic_search.DeterministicSearchMixin.batch_replace(
        SimpleNamespace(_root=lambda root: root), "/synthetic",
        [{"path": "f.txt", "old": "old", "new": "new"}],
    )
    body = _wire(result, 504 if timeout else 503,
                 f"batch_replace_git_{stage}_" + ("timeout" if timeout else "unavailable"))
    assert {flag: body[flag] for flag in flags if flag in body} == expected
