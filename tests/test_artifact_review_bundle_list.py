import json
import time
from contextlib import closing

import pytest

from local_ai_hub.artifacts import ArtifactStore


def _bundle(title="Selected page", *, ready=True, completeness="complete", privacy_mode="privacy_redacted"):
    return {
        "version": 1,
        "source": "current-tab",
        "capture_id": "capture-1",
        "capture_success": True,
        "page": {"title": title, "url": "https://private.example/path?secret=1"},
        "provenance": {"captured_at": "2026-12-03T10:00:00Z"},
        "review_ready": ready,
        "review_completeness": completeness,
        "privacy": {"mode": privacy_mode},
        "screenshot": {"artifact_id": "art_000000000000000000000001"},
    }


def _set_created_at(store, artifact_id, created_at):
    with closing(store._connect()) as con:
        con.execute("UPDATE artifacts SET created_at=? WHERE artifact_id=?", (created_at, artifact_id))
        con.commit()


def test_review_bundle_listing_filters_kind_and_projects_bounded_metadata(tmp_path):
    store = ArtifactStore(tmp_path)
    bundle_id = store.put_json(_bundle("P" * 700), kind="frontend-review-bundle")
    store.put("unrelated", kind="report")

    result = store.list_review_bundles(limit=20)

    row = result["artifacts"][0]
    assert row == {
        "artifact_id": bundle_id,
        "kind": "frontend-review-bundle",
        "size_bytes": 0,
        "created_at": row["created_at"],
        "mime_type": "",
        "title": "P" * 512,
        "captured_at": "2026-12-03T10:00:00Z",
        "review_ready": True,
        "review_completeness": "complete",
        "privacy_mode": "privacy_redacted",
    }
    assert "private.example" not in json.dumps(result)
    assert "screenshot" not in json.dumps(result)
    assert result["next_cursor"] is None


def test_review_bundle_listing_uses_stable_cursor_order_and_excludes_expired(tmp_path):
    store = ArtifactStore(tmp_path)
    ids = [store.put_json(_bundle(f"page-{i}"), kind="frontend-review-bundle") for i in range(3)]
    now = time.time()
    for artifact_id in ids:
        _set_created_at(store, artifact_id, now - 20)
    expired = store.put_json(_bundle("expired"), kind="frontend-review-bundle")
    _set_created_at(store, expired, now - store.ttl_seconds - 1)

    first = store.list_review_bundles(limit=1)
    second = store.list_review_bundles(limit=1, cursor=first["next_cursor"])
    third = store.list_review_bundles(limit=1, cursor=second["next_cursor"])

    assert [first["artifacts"][0]["artifact_id"], second["artifacts"][0]["artifact_id"], third["artifacts"][0]["artifact_id"]] == sorted(ids, reverse=True)
    assert first["next_cursor"] == {
        "created_at": first["artifacts"][0]["created_at"],
        "artifact_id": first["artifacts"][0]["artifact_id"],
    }
    assert third["next_cursor"] is None
    assert expired not in {row["artifact_id"] for page in (first, second, third) for row in page["artifacts"]}


def test_review_bundle_listing_bounds_metadata_reads_and_reports_unknowns(tmp_path):
    store = ArtifactStore(tmp_path)
    bundle = _bundle()
    bundle["extra"] = "x" * (64 * 1024 + 1)
    store.put_json(bundle, kind="frontend-review-bundle")

    result = store.list_review_bundles()

    assert len(result["artifacts"]) == 1
    assert result["artifacts"][0]["title"] is None
    assert result["artifacts"][0]["captured_at"] is None
    assert result["artifacts"][0]["review_ready"] is None
    assert result["artifacts"][0]["review_completeness"] is None
    assert result["artifacts"][0]["privacy_mode"] is None


@pytest.mark.parametrize("kwargs", [
    {"limit": 0},
    {"limit": 101},
    {"cursor": {"created_at": True, "artifact_id": "art_000000000000000000000001"}},
    {"cursor": {"created_at": "1", "artifact_id": "art_000000000000000000000001"}},
    {"cursor": {"created_at": 1, "artifact_id": "bad"}},
    {"cursor": {"created_at": 1, "artifact_id": "art_000000000000000000000001", "extra": 1}},
])
def test_review_bundle_listing_rejects_malformed_arguments(tmp_path, kwargs):
    with pytest.raises(ValueError):
        ArtifactStore(tmp_path).list_review_bundles(**kwargs)


def test_artifact_list_handler_dispatches_targeted_review_list_and_keeps_legacy_shape(tmp_path, monkeypatch):
    pytest.importorskip("jsonschema")
    from types import SimpleNamespace

    from local_ai_hub import http_server_proxy
    from local_ai_hub.http_api_post import HttpPostHelpersMixin

    store = ArtifactStore(tmp_path)
    bundle_id = store.put_json(_bundle(), kind="frontend-review-bundle")
    monkeypatch.setattr(http_server_proxy.services_module, "APP", SimpleNamespace(artifacts=store))

    class Handler(HttpPostHelpersMixin):
        def __init__(self):
            self.response = None

        def _send(self, status, payload):
            self.response = (status, payload)

    handler = Handler()
    handler._handle_post_artifact_list({"kind": "frontend-review-bundle", "limit": 1})
    targeted = handler.response
    handler._handle_post_artifact_list({"limit": 1})
    legacy = handler.response

    assert targeted[0] == 200 and targeted[1]["success"] is True
    assert targeted[1]["artifacts"][0]["artifact_id"] == bundle_id
    assert targeted[1]["next_cursor"] is None
    assert legacy[0] == 200 and "next_cursor" not in legacy[1]
    assert set(legacy[1]["artifacts"][0]) == {"artifact_id", "kind", "size_bytes", "created_at", "mime_type"}


@pytest.mark.parametrize("payload", [
    {"kind": "report"},
    {"kind": "frontend-review-bundle", "limit": 101},
    {"kind": "frontend-review-bundle", "cursor": {"created_at": True, "artifact_id": "art_000000000000000000000001"}},
    {"kind": "frontend-review-bundle", "cursor": {"created_at": 1, "artifact_id": "bad"}},
    {"kind": "frontend-review-bundle", "unexpected": True},
])
def test_artifact_list_handler_rejects_unsupported_targeted_inputs(tmp_path, monkeypatch, payload):
    pytest.importorskip("jsonschema")
    from types import SimpleNamespace

    from local_ai_hub import http_server_proxy
    from local_ai_hub.http_api_post import HttpPostHelpersMixin

    monkeypatch.setattr(http_server_proxy.services_module, "APP", SimpleNamespace(artifacts=ArtifactStore(tmp_path)))

    class Handler(HttpPostHelpersMixin):
        def _send(self, status, response):
            self.response = (status, response)

    handler = Handler()
    handler._handle_post_artifact_list(payload)
    assert handler.response[0] == 400
    assert handler.response[1]["success"] is False
