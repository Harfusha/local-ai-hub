import json

import pytest

from src.local_ai_hub.training_capture import CaptureAuthorization, TrainingCaptureStore


def _record(store, authorization, *, text="short request"):
    return store.record(
        authorization=authorization, task_type="route", relevant_input={"request": text},
        allowed_options=["fast", "balanced"], result="fast", repair=None, feedback=None,
        contract_version="route.v1", model_version="rules.v1", source_id="source-1",
        source_sha256="a" * 64, group_id="group-1", provenance={"event_id": "opaque-1"},
    )


def test_capture_requires_enabled_authorized_scope_and_rejects_sensitive_text(tmp_path):
    auth = CaptureAuthorization("scope-1", frozenset({"route"}), frozenset({"source-1"}))
    store = TrainingCaptureStore(tmp_path / "capture.jsonl", enabled=True)
    assert _record(store, None) is None
    assert _record(store, CaptureAuthorization("scope-1", frozenset(), frozenset({"source-1"}))) is None
    assert _record(store, auth, text="password=secretvalue") is None
    assert not store.path.exists()
    assert _record(TrainingCaptureStore(store.path, enabled=False), auth) is None


def test_capture_rejects_common_provider_credential_shapes(tmp_path):
    auth = CaptureAuthorization("scope-1", frozenset({"route"}), frozenset({"source-1"}))
    examples = (
        "AKIAIOSFODNN7EXAMPLE",
        "xoxb-123456789012-1234567890123-fakeFAKEFAKE",
        "glpat-0123456789abcdefghij_fakeEXAMPLE",
        "AIza0123456789abcdefghijklmnopqrstuvwxy",
        "aws_secret_access_key=synthetic-placeholder-value",
    )
    for index, credential in enumerate(examples):
        path = tmp_path / f"capture-{index}.jsonl"
        store = TrainingCaptureStore(path, enabled=True)
        assert _record(store, auth, text=f"sample contains {credential}") is None
        assert not path.exists()


def test_capture_deduplicates_and_appends_validated_state_transitions(tmp_path):
    path = tmp_path / "state" / "capture.jsonl"
    store = TrainingCaptureStore(path, enabled=True)
    auth = CaptureAuthorization("scope-1", frozenset({"route"}), frozenset({"source-1"}))
    sample_id = _record(store, auth)
    assert sample_id and _record(store, auth) is None
    assert not store.set_status(sample_id, "approved", reviewer="operator")
    assert store.set_status(sample_id, "normalized", reviewer="operator")
    assert store.set_status(sample_id, "candidate", reviewer="operator")
    assert store.set_status(sample_id, "approved", reviewer="operator")
    assert store.set_status(sample_id, "train", reviewer="operator")
    assert not store.set_status(sample_id, "rejected", reviewer="operator")
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert [row["status"] for row in rows] == ["raw", "normalized", "candidate", "approved", "train"]
    assert rows[0]["source_sha256"] == "a" * 64
    assert rows[0]["group_id"] == "group-1"


def test_capture_fails_closed_for_invalid_hash_and_status_injection(tmp_path):
    store = TrainingCaptureStore(tmp_path / "capture.jsonl", enabled=True)
    auth = CaptureAuthorization("scope-1", frozenset({"route"}), frozenset({"source-1"}))
    assert store.record(
        authorization=auth, task_type="route", relevant_input={"request": "ok"},
        allowed_options=[], result="ok", contract_version="v1", model_version="m1",
        source_id="source-1", source_sha256="bad", group_id="g",
    ) is None
    assert store.set_status("not-a-hash", "approved", reviewer="operator") is False


def test_delete_removes_example_and_events_and_keeps_training_tombstone(tmp_path):
    path = tmp_path / "capture.jsonl"
    store = TrainingCaptureStore(path, enabled=True)
    auth = CaptureAuthorization("scope-1", frozenset({"route"}), frozenset({"source-1"}))
    sample_id = _record(store, auth)
    assert sample_id and store.set_status(sample_id, "normalized", reviewer="operator")
    assert store.delete(sample_id)
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert rows == [{"event": "deleted", "sample_id": sample_id, "timestamp": rows[0]["timestamp"]}]
    assert _record(store, auth) is None
    assert not store.set_status(sample_id, "candidate", reviewer="operator")
    assert not store.delete(sample_id)


def test_store_fails_closed_on_non_object_jsonl_records(tmp_path):
    path = tmp_path / "capture.jsonl"
    store = TrainingCaptureStore(path, enabled=True)
    auth = CaptureAuthorization("scope-1", frozenset({"route"}), frozenset({"source-1"}))
    sample_id = _record(store, auth)
    path.write_text(path.read_text(encoding="utf-8") + "[]\\n", encoding="utf-8")
    assert _record(store, auth, text="different request") is None
    assert not store.set_status(sample_id, "normalized", reviewer="operator")
    assert not store.delete(sample_id)


def test_store_rejects_symlink_path(tmp_path):
    target = tmp_path / "real.jsonl"
    link = tmp_path / "linked.jsonl"
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlink creation unavailable: {exc}")
    store = TrainingCaptureStore(link, enabled=True)
    auth = CaptureAuthorization("scope-1", frozenset({"route"}), frozenset({"source-1"}))
    assert _record(store, auth) is None
    assert not target.exists()
