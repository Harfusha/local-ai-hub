from __future__ import annotations

import base64
import json
import subprocess
import threading
import tomllib
from pathlib import Path

import pytest

import local_ai_hub.browser_bridge as browser_bridge_module
from local_ai_hub.browser_bridge import (
    CaptureProtocolError,
    abandon_staged_capture,
    capture_failure,
    capture_to_artifacts,
    commit_staged_capture,
    issue_capture_capability,
    origin_allowed,
    stage_capture,
    validate_capture_payload,
    validate_capture_request,
)
from local_ai_hub.config import ConfigError, validate_config


PNG_DATA = base64.b64encode(b"png-fixture").decode("ascii")


def config() -> dict:
    return {
        "local_ai_hub": {"config_schema_version": 1},
        "browser_bridge": {
            "enabled": True,
            "allowed_origins": ["chrome-extension://fixture"],
            "capability_ttl_seconds": 60,
            "max_payload_bytes": 200_000,
            "max_dom_chars": 20_000,
            "max_elements": 16,
        }
    }


def capture_payload(*, tab_id: int = 7, window_id: int = 3) -> dict:
    return {
        "origin": "chrome-extension://fixture",
        "privacy_mode": "full_local_capture",
        "privacy_notice_acknowledged": True,
        "full_capture_acknowledged": True,
        "screenshot_redaction": "none",
        "redaction_manifest": {},
        "tab_id": tab_id,
        "window_id": window_id,
        "url": "https://fixture.test/checkout?secret=not-persisted",
        "target_origin": "https://fixture.test",
        "captured_at": "2026-09-18T10:20:30.123Z",
        "capture_identity": {
            "initial": {
                "url": "https://fixture.test/checkout?secret=not-persisted",
                "target_origin": "https://fixture.test",
                "document_token": "document:fixture:1",
                "document_state_token": "state:fixture:1",
                "relevant_state_token": "sha256:" + "a" * 64,
                "relevant_state_complete": True,
                "history_state_token": "b" * 64,
                "viewport_token": "1280x720@1",
                "interaction_observed": True,
                "content_revision": "0",
                "interaction_revision": "0",
            },
            "final": {
                "url": "https://fixture.test/checkout?secret=not-persisted",
                "target_origin": "https://fixture.test",
                "document_token": "document:fixture:1",
                "document_state_token": "state:fixture:1",
                "relevant_state_token": "sha256:" + "a" * 64,
                "relevant_state_complete": True,
                "history_state_token": "b" * 64,
                "viewport_token": "1280x720@1",
                "interaction_observed": True,
                "content_revision": "0",
                "interaction_revision": "0",
            },
        },
        "title": "Checkout",
        "screenshot": f"data:image/png;base64,{PNG_DATA}",
        "dom": {
            "redaction": "none",
            "html": '<main data-state="logged-in"><button id="pay">Pay</button></main>',
            "elements": [{"element_id": "e0", "tag": "main"}, {"element_id": "e1", "tag": "button"}],
        },
        "accessibility": {"snapshot": [{"element_id": "e1", "role": "button", "name": "Pay"}]},
        "computed_styles": {"e1": {"display": "inline-block", "color": "rgb(0, 0, 0)"}},
        "runtime": {"console_refs": ["console:1"], "network_refs": [{"request_id": "req:1", "method": "GET", "status": 200}]},
        "viewport": {"width": 1280, "height": 720, "device_scale_factor": 1},
    }


class ArtifactSink:
    def __init__(self) -> None:
        self.calls: list[tuple[str, object, str, str | None]] = []

    def batch(self, *, cancel_check=None):
        return _ArtifactSinkBatch(self)

    def put_bytes(self, value: bytes, *, kind: str, mime_type: str) -> str:
        self.calls.append(("bytes", value, kind, mime_type))
        return f"{kind}:artifact"

    def put_json(self, value: dict, *, kind: str) -> str:
        self.calls.append((kind, value, kind, None))
        return f"{kind}:artifact"


class _ArtifactSinkBatch:
    def __init__(self, sink: ArtifactSink):
        self._sink = sink

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False

    def put_json(self, value: dict, kind: str) -> str:
        return self._sink.put_json(value, kind=kind)

    def put_bytes(self, value: bytes, kind: str, mime_type: str) -> str:
        return self._sink.put_bytes(value, kind=kind, mime_type=mime_type)


def test_capture_capability_is_single_use_and_tab_bound() -> None:
    capability = issue_capture_capability(
        config(), origin="chrome-extension://fixture", tab_id=7, window_id=3
    )

    first = validate_capture_request(
        capability,
        {"origin": "chrome-extension://fixture", "tab_id": 7, "window_id": 3},
    )
    second = validate_capture_request(
        capability,
        {"origin": "chrome-extension://fixture", "tab_id": 7, "window_id": 3},
    )
    wrong_tab = validate_capture_request(
        issue_capture_capability(
            config(), origin="chrome-extension://fixture", tab_id=7, window_id=3
        ),
        {"origin": "chrome-extension://fixture", "tab_id": 8, "window_id": 3},
    )

    assert first["success"] is True
    assert second["success"] is False
    assert second["error_code"] == "capability_replayed"
    assert wrong_tab["error_code"] == "tab_mismatch"


@pytest.mark.parametrize("enabled", [False, "false", "true", 1, None])
def test_capture_capability_requires_boolean_enable(enabled):
    settings = config()
    settings["browser_bridge"]["enabled"] = enabled
    with pytest.raises(CaptureProtocolError) as error:
        issue_capture_capability(settings, origin="chrome-extension://fixture", tab_id=7, window_id=3)
    assert error.value.status == 501
    assert not origin_allowed(settings, "chrome-extension://fixture")


def test_disabled_bridge_rejects_previously_issued_capture():
    settings = config()
    token = issue_capture_capability(settings, origin="chrome-extension://fixture", tab_id=7, window_id=3)
    settings["browser_bridge"]["enabled"] = False
    payload = {**capture_payload(), "request_id": "fixture-disabled"}
    staged = browser_bridge_module.stage_capture(token, payload, config=settings)
    committed = browser_bridge_module.commit_staged_capture(token, payload, artifacts=None, config=settings)
    assert staged["error_code"] == committed["error_code"] == "unsupported"
    assert staged["status_code"] == committed["status_code"] == 501


@pytest.mark.parametrize("section", [None, "false", 1, []])
def test_malformed_bridge_section_cannot_reuse_capture(section):
    settings = config()
    token = issue_capture_capability(settings, origin="chrome-extension://fixture", tab_id=7, window_id=3)
    settings["browser_bridge"] = section
    payload = {**capture_payload(), "request_id": "fixture-malformed"}
    assert not origin_allowed(settings, "chrome-extension://fixture")
    assert browser_bridge_module.stage_capture(token, payload, config=settings)["error_code"] == "unsupported"
    assert browser_bridge_module.commit_staged_capture(token, payload, artifacts=None, config=settings)["error_code"] == "unsupported"


def test_capability_requires_explicit_tab_id_at_issue_and_validation() -> None:
    with pytest.raises(CaptureProtocolError, match="tab_id"):
        issue_capture_capability(config(), origin="chrome-extension://fixture")

    capability = issue_capture_capability(
        config(), origin="chrome-extension://fixture", tab_id=7, window_id=3
    )
    missing = validate_capture_request(
        capability,
        {"origin": "chrome-extension://fixture", "window_id": 3},
    )
    assert missing["error_code"] == "missing_tab_id"
    assert missing["terminal"] is True


def test_capability_requires_exact_window_id_at_issue_and_validation() -> None:
    with pytest.raises(CaptureProtocolError, match="window_id"):
        issue_capture_capability(config(), origin="chrome-extension://fixture", tab_id=7)

    capability = issue_capture_capability(
        config(), origin="chrome-extension://fixture", tab_id=7, window_id=3
    )
    missing = validate_capture_request(
        capability,
        {"origin": "chrome-extension://fixture", "tab_id": 7},
    )
    assert missing["error_code"] == "missing_window_id"
    assert missing["terminal"] is True


def test_capture_request_rejects_retired_tenant_field() -> None:
    capability = issue_capture_capability(
        config(), origin="chrome-extension://fixture", tab_id=7, window_id=3
    )
    result = validate_capture_request(
        capability,
        {"origin": "chrome-extension://fixture", "tenant": "retired", "tab_id": 7, "window_id": 3},
    )
    assert result["success"] is False
    assert result["error_code"] == "invalid_request"


def test_capture_requires_sanitized_timestamp_and_target_origin_provenance() -> None:
    sink = ArtifactSink()
    result = capture_to_artifacts(capture_payload(), artifacts=sink, config=config())

    bundle = next(call[1] for call in sink.calls if call[0] == "frontend-review-bundle")
    assert result["success"] is True
    assert bundle["provenance"] == {
        "captured_at": "2026-09-18T10:20:30.123Z",
        "target_origin": "https://fixture.test",
        "document_id": "document:fixture:1",
        "document_token": "document:fixture:1",
        "content_revision": "0",
        "interaction_revision": "0",
        "document_state_token": "state:fixture:1",
        "capture_consistency": "unchanged",
    }

    oversized = capture_payload()
    oversized["captured_at"] = "x" * 65
    assert validate_capture_payload(oversized, config=config())["error_code"] == "invalid_capture_timestamp"

    oversized = capture_payload()
    oversized["target_origin"] = "https://" + ("a" * 260) + ".test"
    assert validate_capture_payload(oversized, config=config())["error_code"] == "target_origin_mismatch"


def test_capture_aborts_same_tab_navigation_before_artifact_commit() -> None:
    payload = capture_payload()
    payload["capture_identity"]["final"]["url"] = "https://fixture.test/other"
    result = validate_capture_payload(payload, config=config())

    assert result["success"] is False
    assert result["error_code"] == "target_changed"
    assert result["status_code"] == 409
    assert "status" not in result


def test_capture_accepts_safe_content_revision_but_rejects_target_or_incomplete_state() -> None:
    safe = capture_payload()
    safe["capture_identity"]["final"]["content_revision"] = "1"
    safe["capture_identity"]["final"]["document_state_token"] = "state:fixture:2"
    checked = validate_capture_payload(safe, config=config())
    assert checked["success"] is True
    assert checked["payload"]["capture_identity"]["consistency"] == "changed_but_safe"

    changed = capture_payload()
    changed["capture_identity"]["final"]["relevant_state_token"] = "sha256:" + "c" * 64
    assert validate_capture_payload(changed, config=config())["error_code"] == "target_changed"

    incomplete = capture_payload()
    incomplete["capture_identity"]["final"]["relevant_state_complete"] = False
    assert validate_capture_payload(incomplete, config=config())["error_code"] == "unverifiable"
    assert capture_failure("unverifiable")["status_code"] == 409


def test_staged_capture_requires_explicit_commit_and_abandon_is_terminal() -> None:
    sink = ArtifactSink()
    capability = issue_capture_capability(
        config(), origin="chrome-extension://fixture", tab_id=7, window_id=3
    )
    payload = capture_payload()
    payload["request_id"] = "capture-request-1"

    staged = stage_capture(capability, payload, config=config())
    assert staged == {"success": True, "staged": True, "request_id": "capture-request-1"}
    assert sink.calls == []

    duplicate = stage_capture(capability, payload, config=config())
    assert duplicate == staged
    committed = commit_staged_capture(
        capability,
        {"origin": "chrome-extension://fixture", "tab_id": 7, "window_id": 3, "request_id": "capture-request-1", "capture_consistency": "changed_but_safe"},
        artifacts=sink,
        config=config(),
    )
    assert committed["success"] is True
    bundle = next(call[1] for call in sink.calls if call[0] == "frontend-review-bundle")
    assert bundle["provenance"]["capture_consistency"] == "changed_but_safe"
    late_commit = commit_staged_capture(
        capability,
        {"origin": "chrome-extension://fixture", "tab_id": 7, "window_id": 3, "request_id": "capture-request-1"},
        artifacts=sink,
        config=config(),
    )
    assert late_commit == committed
    assert len([call for call in sink.calls if call[0] == "frontend-review-bundle"]) == 1

    abandoned_sink = ArtifactSink()
    abandoned_capability = issue_capture_capability(
        config(), origin="chrome-extension://fixture", tab_id=7, window_id=3
    )
    abandoned_payload = capture_payload()
    abandoned_payload["request_id"] = "capture-request-abandoned"
    assert stage_capture(abandoned_capability, abandoned_payload, config=config())["success"] is True
    abandoned = abandon_staged_capture(
        abandoned_capability,
        {"origin": "chrome-extension://fixture", "tab_id": 7, "window_id": 3, "request_id": "capture-request-abandoned"},
        )
    assert abandoned["success"] is True
    assert abandoned_sink.calls == []
    late_commit = commit_staged_capture(
        abandoned_capability,
        {"origin": "chrome-extension://fixture", "tab_id": 7, "window_id": 3, "request_id": "capture-request-abandoned"},
        artifacts=abandoned_sink,
        config=config(),
    )
    assert late_commit == abandoned
    assert abandoned_sink.calls == []


def test_request_id_conflict_does_not_poison_losing_capability() -> None:
    payload = capture_payload()
    payload["request_id"] = "shared-request"
    first = issue_capture_capability(config(), origin="chrome-extension://fixture", tab_id=7, window_id=3)
    second = issue_capture_capability(config(), origin="chrome-extension://fixture", tab_id=7, window_id=3)

    assert stage_capture(first, payload, config=config())["success"] is True
    assert stage_capture(second, payload, config=config())["error_code"] == "request_id_conflict"

    replacement = dict(payload)
    replacement["request_id"] = "second-request"
    assert stage_capture(second, replacement, config=config())["success"] is True


def test_terminal_request_id_is_idempotent_and_conflicts_across_capabilities() -> None:
    sink = ArtifactSink()
    first = issue_capture_capability(config(), origin="chrome-extension://fixture", tab_id=7, window_id=3)
    payload = capture_payload()
    payload["request_id"] = "terminal-request"
    assert stage_capture(first, payload, config=config())["success"] is True
    request = {"origin": "chrome-extension://fixture", "tab_id": 7, "window_id": 3, "request_id": "terminal-request"}

    committed = commit_staged_capture(first, request, artifacts=sink, config=config())
    replay = commit_staged_capture(first, request, artifacts=sink, config=config())
    assert replay == committed
    assert len([call for call in sink.calls if call[0] == "frontend-review-bundle"]) == 1

    other = issue_capture_capability(config(), origin="chrome-extension://fixture", tab_id=7, window_id=3)
    conflict = commit_staged_capture(other, request, artifacts=ArtifactSink(), config=config())
    assert conflict["error_code"] == "request_id_conflict"


def test_abandon_cancels_inflight_commit_before_artifact_write(monkeypatch: pytest.MonkeyPatch) -> None:
    started = threading.Event()
    release = threading.Event()
    sink = ArtifactSink()
    capability = issue_capture_capability(config(), origin="chrome-extension://fixture", tab_id=7, window_id=3)
    payload = capture_payload()
    payload["request_id"] = "cancel-inflight"
    assert stage_capture(capability, payload, config=config())["success"] is True

    def delayed_capture(*_args, cancel_check=None, **_kwargs):
        started.set()
        release.wait(2)
        assert cancel_check is not None
        if cancel_check():
            return {"success": False, "terminal": True, "retryable": False, "error_code": "capture_cancelled", "error": "cancelled"}
        raise AssertionError("cancel check did not observe abandon")

    monkeypatch.setattr(browser_bridge_module, "capture_to_artifacts", delayed_capture)
    result: list[dict] = []
    worker = threading.Thread(
        target=lambda: result.append(
            commit_staged_capture(
                capability,
                {"origin": "chrome-extension://fixture", "tab_id": 7, "window_id": 3, "request_id": "cancel-inflight"},
                artifacts=sink,
                config=config(),
            )
        )
    )
    worker.start()
    assert started.wait(2)
    cancelled = abandon_staged_capture(
        capability,
        {"origin": "chrome-extension://fixture", "tab_id": 7, "window_id": 3, "request_id": "cancel-inflight"},
        )
    assert cancelled["success"] is True
    release.set()
    worker.join(2)
    assert result == [{"success": False, "terminal": True, "retryable": False, "error_code": "capture_cancelled", "error": "cancelled", "request_id": "cancel-inflight"}]
    assert sink.calls == []


def test_expiry_cancels_inflight_commit_before_artifact_write(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = {"now": 100.0}
    monkeypatch.setattr(browser_bridge_module.time, "monotonic", lambda: clock["now"])
    started = threading.Event()
    release = threading.Event()
    short_config = config()
    short_config["browser_bridge"]["capability_ttl_seconds"] = 1
    sink = ArtifactSink()
    capability = issue_capture_capability(
        short_config, origin="chrome-extension://fixture", tab_id=7, window_id=3
    )
    payload = capture_payload()
    payload["request_id"] = "expire-inflight"
    assert stage_capture(capability, payload, config=short_config)["success"] is True

    def delayed_capture(*_args, cancel_check=None, **_kwargs):
        started.set()
        release.wait(2)
        assert cancel_check is not None
        if cancel_check():
            return {"success": False, "terminal": True, "retryable": False, "error_code": "capture_cancelled", "error": "expired"}
        raise AssertionError("expiry was not observed before artifact write")

    monkeypatch.setattr(browser_bridge_module, "capture_to_artifacts", delayed_capture)
    result: list[dict] = []
    worker = threading.Thread(
        target=lambda: result.append(
            commit_staged_capture(
                capability,
                {"origin": "chrome-extension://fixture", "tab_id": 7, "window_id": 3, "request_id": "expire-inflight"},
                artifacts=sink,
                config=short_config,
            )
        )
    )
    worker.start()
    assert started.wait(2)
    clock["now"] = 102.0
    replacement = issue_capture_capability(
        short_config, origin="chrome-extension://fixture", tab_id=7, window_id=3
    )
    assert replacement
    release.set()
    worker.join(2)
    assert not worker.is_alive()
    assert result == [{"success": False, "terminal": True, "retryable": False, "error_code": "capture_cancelled", "error": "expired", "request_id": "expire-inflight"}]
    assert sink.calls == []
def test_expired_staged_capture_is_cleaned_without_artifact_commit(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = {"now": 100.0}
    monkeypatch.setattr(browser_bridge_module.time, "monotonic", lambda: clock["now"])
    short_config = config()
    short_config["browser_bridge"]["capability_ttl_seconds"] = 1
    sink = ArtifactSink()
    capability = issue_capture_capability(
        short_config, origin="chrome-extension://fixture", tab_id=7, window_id=3
    )
    payload = capture_payload()
    payload["request_id"] = "capture-request-expired"
    assert stage_capture(capability, payload, config=short_config)["success"] is True

    clock["now"] = 102.0
    replacement = issue_capture_capability(
        short_config, origin="chrome-extension://fixture", tab_id=7, window_id=3
    )
    assert replacement
    late_commit = commit_staged_capture(
        capability,
        {"origin": "chrome-extension://fixture", "tab_id": 7, "window_id": 3, "request_id": "capture-request-expired"},
        artifacts=sink,
        config=short_config,
    )
    assert late_commit["success"] is False
    assert sink.calls == []


def test_partial_artifact_failure_is_terminal_and_not_reported_as_success() -> None:
    class FailingSink(ArtifactSink):
        def put_json(self, value: dict, *, kind: str) -> str:
            if kind == "browser-computed-styles":
                self.calls.append((kind, value, kind, None))
                raise OSError("fixture artifact failure")
            return super().put_json(value, kind=kind)

    sink = FailingSink()
    capability = issue_capture_capability(
        config(), origin="chrome-extension://fixture", tab_id=7, window_id=3
    )
    payload = capture_payload()
    payload["request_id"] = "partial-artifact-failure"
    assert stage_capture(capability, payload, config=config())["success"] is True
    request = {
        "origin": "chrome-extension://fixture",
        "tab_id": 7,
        "window_id": 3,
        "request_id": "partial-artifact-failure",
    }

    failed = commit_staged_capture(capability, request, artifacts=sink, config=config())
    writes_after_failure = len(sink.calls)
    replay = commit_staged_capture(capability, request, artifacts=sink, config=config())

    assert failed["success"] is False
    assert failed["error_code"] == "artifact_store_error"
    assert replay == failed
    assert len(sink.calls) == writes_after_failure
    assert not any(call[0] == "frontend-review-bundle" for call in sink.calls)


def run_browser_background_case(case: str) -> dict:
    root = Path(__file__).parents[1]
    result = subprocess.run(
        [
            "node",
            str(root / "tests/test_browser_bridge_background.js"),
            str(root / "browser_bridge/background.js"),
            case,
        ],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=15,
    )

    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_extension_abandons_stage_when_tab_or_document_changes_before_commit() -> None:
    for change_kind in ("navigation",):
        assert run_browser_background_case(change_kind) == {
            "success": True,
            "case": f"{change_kind}-after-stage-abandons",
        }
    assert run_browser_background_case("same-url-state") == {
        "success": True,
        "case": "same-url-state-after-stage-commits-safe",
    }


def test_extension_reports_and_abandons_partial_artifact_commit_failure() -> None:
    assert run_browser_background_case("artifact-failure") == {
        "success": True,
        "case": "artifact-failure-reported-and-abandoned",
    }


def test_extension_reconciles_commit_when_response_is_lost() -> None:
    assert run_browser_background_case("lost-commit-response") == {
        "success": True,
        "case": "lost-commit-response-reconciled",
    }


def test_extension_reconciles_commit_after_http_5xx_response() -> None:
    assert run_browser_background_case("commit-5xx-response") == {
        "success": True,
        "case": "commit-5xx-reconciled",
    }


def test_extension_does_not_cancel_commit_with_ambiguous_in_progress_result() -> None:
    assert run_browser_background_case("commit-in-progress") == {
        "success": True,
        "case": "in-progress-commit-not-cancelled",
    }


def test_extension_preserves_timed_out_commit_outcome() -> None:
    assert run_browser_background_case("commit-timeout-response") == {
        "success": True,
        "case": "timed-out-commit-not-cancelled",
    }


def test_extension_does_not_cancel_commit_when_both_responses_are_lost() -> None:
    assert run_browser_background_case("commit-response-lost-twice") == {
        "success": True,
        "case": "ambiguous-commit-left-uncancelled",
    }


@pytest.mark.parametrize(("case", "expected"), [
    ("purge", "purge-uses-fresh-capability-and-exact-bundle"),
    ("purge-invalid-id", "purge-rejects-invalid-id-before-network"),
])
def test_extension_capture_purge_is_capability_gated(case: str, expected: str) -> None:
    assert run_browser_background_case(case) == {"success": True, "case": expected}


@pytest.mark.parametrize("response_case", ["commit-request-id-mismatch", "commit-invalid-shape", "commit-missing-artifact-id", "commit-missing-request-id", "commit-mismatched-request-id", "commit-mismatched-error-request-id"])
def test_extension_treats_malformed_commit_response_as_unknown(response_case: str) -> None:
    assert run_browser_background_case(response_case) == {
        "success": True,
        "case": "malformed-commit-remains-unknown",
    }


def test_packaged_browser_bridge_defaults_match_source_defaults() -> None:
    root = Path(__file__).parents[1]
    source = tomllib.loads((root / "src/local_ai_hub/defaults.toml").read_text(encoding="utf-8"))
    packaged = tomllib.loads((root / "defaults.toml").read_text(encoding="utf-8"))
    assert packaged["browser_bridge"] == source["browser_bridge"]


def test_default_browser_origin_policy_is_fail_closed() -> None:
    assert origin_allowed({"browser_bridge": {"enabled": True, "allowed_origins": []}}, "chrome-extension://x") is False
    assert origin_allowed({"browser_bridge": {"enabled": True, "allowed_origins": ["chrome-extension://fixture*"]}}, "chrome-extension://fixture-extra") is False
    defaults = Path(__file__).parents[1] / "src/local_ai_hub/defaults.toml"
    assert 'allowed_origins = ["chrome-extension://*"]' not in defaults.read_text(encoding="utf-8")


def test_retired_hub_token_cannot_replace_browser_origin_allow_list() -> None:
    token_config = {"browser_bridge": {"enabled": True, "allowed_origins": []}}
    with pytest.raises(CaptureProtocolError, match="origin is not permitted"):
        issue_capture_capability(
            token_config,
            origin="chrome-extension://configured-by-token",
            tab_id=7,
            window_id=3,
        )


def test_capture_payload_preserves_full_dom_and_requires_none_attestation() -> None:
    result = validate_capture_payload(capture_payload())

    assert result["success"] is True
    assert result["payload"]["dom"]["redaction"] == "none"
    assert "logged-in" in result["payload"]["dom"]["html"]

    missing = capture_payload()
    del missing["dom"]["redaction"]
    assert validate_capture_payload(missing)["error_code"] == "missing_dom_redaction"


def test_capture_rejects_credentials_and_network_bodies() -> None:
    payload = capture_payload()
    payload.update({"cookies": [], "authorization": "Bearer secret", "request_bodies": [{}]})

    result = validate_capture_payload(payload)

    assert result["success"] is False
    assert result["error"] == "credential-bearing capture fields are not allowed"

    payload = capture_payload()
    payload["runtime"] = {"network": [{"request_id": "req:1", "body": "must-not-persist"}]}
    assert validate_capture_payload(payload)["error_code"] == "credential_bearing_capture_fields"


@pytest.mark.parametrize(
    ("error_code", "status"),
    [("unsupported", 501), ("permission_denied", 403), ("closed_tab", 410), ("timeout", 408), ("target_changed", 409)],
)
def test_capture_failure_codes_are_explicit(error_code: str, status: int) -> None:
    from local_ai_hub.browser_bridge import capture_failure

    result = capture_failure(error_code)

    assert result["success"] is False
    assert result["error_code"] == error_code
    assert result["status_code"] == status
    assert "status" not in result
    assert result["fallback"] is False


def test_capture_bounds_reject_oversized_dom_and_element_list() -> None:
    payload = capture_payload()
    payload["dom"]["html"] = "x" * 20_001
    assert validate_capture_payload(payload, config=config())["error_code"] == "dom_too_large"

    payload = capture_payload()
    payload["dom"]["elements"] = [{"element_id": str(i)} for i in range(17)]
    assert validate_capture_payload(payload, config=config())["error_code"] == "too_many_elements"


def test_capture_artifacts_are_bundled_and_network_is_metadata_only() -> None:
    sink = ArtifactSink()
    result = capture_to_artifacts(capture_payload(), artifacts=sink, config=config())

    assert result["success"] is True
    assert result["bundle_artifact_id"] == "frontend-review-bundle:artifact"
    assert {call[0] for call in sink.calls} >= {"browser-runtime", "frontend-review-bundle", "bytes"}
    runtime = next(call[1] for call in sink.calls if call[0] == "browser-runtime")
    assert runtime["network_refs"][0] == {"request_id": "req:1", "method": "GET", "status": 200}
    assert "secret" not in json.dumps(runtime)
    assert not any("authorization" in json.dumps(call[1]).lower() for call in sink.calls if isinstance(call[1], dict))


def test_browser_bridge_config_validates_bounds_without_becoming_required() -> None:
    validate_config({"local_ai_hub": {"config_schema_version": 1}, "server": {"port": 11435}})
    validate_config({"server": {"port": 11435}, **config()})
    with pytest.raises(ConfigError, match="allowed_origins"):
        validate_config({"local_ai_hub": {"config_schema_version": 1}, "server": {"port": 11435}, "browser_bridge": {"allowed_origins": "not-a-list"}})
    with pytest.raises(ConfigError, match="exact origins"):
        validate_config({"local_ai_hub": {"config_schema_version": 1}, "server": {"port": 11435}, "browser_bridge": {"allowed_origins": ["chrome-extension://*"]}})


def test_extension_is_explicit_current_tab_only_and_does_not_mutate_pages() -> None:
    root = Path(__file__).parents[1] / "browser_bridge"
    background = (root / "background.js").read_text(encoding="utf-8")
    capture = (root / "capture.js").read_text(encoding="utf-8")

    assert "LOCAL_AI_START_CAPTURE" in background
    assert "sender.id !== chrome.runtime.id" in background
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["action"]["default_popup"] == "popup.html"
    assert "chrome.action.onClicked" not in background
    assert "tabs.get" in background
    assert "tabs.query" in background
    assert "tabs.update" not in background
    assert "windows.create" not in background
    assert "document.cookie" not in capture
    assert "input.value" not in capture
    assert "document.documentElement.setAttribute(" not in capture
    assert "location.href =" not in capture
