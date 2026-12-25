"""Synthetic local review through the named desktop bridge; no live Hub."""
import json
from pathlib import Path
import os
import pytest
from tools.desktop import HubControl, dispatch
from test_retrieval_candidates import fixture, capture


def configured(tmp_path, *, mode="personal", state_enabled=True, roots=True):
    root, state, policy, store, docs, rows = fixture(tmp_path)
    config = tmp_path / "review.toml"
    config.write_text("\n".join(("[local_ai_hub]", "config_schema_version = 1", "[server]",
        f"state_dir = {json.dumps(str(state))}", "[agent_state]", f"enabled = {str(state_enabled).lower()}",
        "[training_capture]", "enabled = false", f"mode = {json.dumps(mode)}",
        f"personal_roots = {json.dumps([str(root)] if roots else [])}",
        f"personal_code_roots = {json.dumps([str(root / 'src')] if roots else [])}")), encoding="utf-8")
    control = HubControl(str(config))
    def call(action, **args):
        return dispatch(control, {"op": "retrieval_review", "args": {"action": action, **args}})
    return root, state, policy, store, docs, rows, call


def test_scoped_review_lifecycle_without_content_in_metadata(tmp_path):
    root, state, policy, store, docs, rows, call = configured(tmp_path)
    try:
        for query in ("Synthetic match one?", "Synthetic match two?", "Synthetic match three?"):
            assert capture(policy, root, docs, rows, query) and policy.flush()
        scope = os.path.normcase(str(root.resolve()))
        scopes = call("scopes")
        assert scopes == {"state": "ready", "capture_enabled": False, "roots": [scope]}
        p1 = call("page", root=scope, status="pending", limit=2)
        assert p1["counts"] == {"pending": 3, "reviewed": 0, "rejected": 0, "exports": 0}
        assert len(p1["items"]) == 2 and p1["next_cursor"]
        p2 = call("page", root=scope, status="pending", limit=2, cursor=p1["next_cursor"])
        assert len(p2["items"]) == 1 and p2["next_cursor"] is None
        combined = p1["items"] + p2["items"]
        assert len({x["candidate_id"] for x in combined}) == 3
        assert all(set(x) == {"candidate_id", "status", "created_at", "updated_at", "revision"} for x in combined)
        assert "Synthetic match" not in json.dumps([p1, p2]) and "def reserve" not in json.dumps([p1, p2])
        row = combined[0]
        key = {"root": scope, "candidate_id": row["candidate_id"], "revision": row["revision"]}
        opened = call("open", **key)["candidate"]
        assert opened["query"].startswith("Synthetic match") and len(opened["documents"]) == 3
        assert opened["revision"] == row["revision"] and opened["review"] is None
        assert all(set(d) == {"document_id", "path", "text"} for d in opened["documents"])
        labels = {d["document_id"]: ("relevant" if d["path"].endswith("0.py") else "nonrelevant") for d in opened["documents"]}
        labeled = call("label", **key, judgments=labels, query_override="Corrected synthetic query?")
        assert labeled == {"state": "ok"}
        assert call("reject", **key) == {"state": "stale"}
        assert call("delete", **key) == {"state": "stale"}
        assert call("label", **key, judgments=labels) == {"state": "stale"}
        assert call("open", **key) == {"state": "stale"}
        reviewed = call("page", root=scope, status="reviewed", limit=2)
        assert reviewed["counts"] == {"pending": 2, "reviewed": 1, "rejected": 0, "exports": 0}
        current = reviewed["items"][0]
        current_key = {"root": scope, "candidate_id": current["candidate_id"], "revision": current["revision"]}
        assert current["revision"] != row["revision"]
        assert call("open", **current_key)["candidate"]["review"]["query"] == "Corrected synthetic query?"
        exported = call("export", root=scope)
        assert exported == {"state": "ok", "rows": 2, "stale_candidates": 0}
        assert call("page", root=scope, status="reviewed", limit=2)["counts"]["exports"] == 1
        assert call("reject", **current_key) == {"state": "ok"}
        rejected = call("page", root=scope, status="rejected", limit=2)
        assert rejected["counts"] == {"pending": 2, "reviewed": 0, "rejected": 1, "exports": 0}
        rejected_key = {"root": scope, "candidate_id": rejected["items"][0]["candidate_id"], "revision": rejected["items"][0]["revision"]}
        assert call("delete", **rejected_key) == {"state": "ok"}
        assert call("page", root=scope, status="rejected", limit=2)["items"] == []
    finally:
        policy.close()


@pytest.mark.parametrize("mode,state_enabled,roots,expected", [("metadata", True, True, "metadata"), ("personal", True, False, "no_scope"), ("personal", False, True, "state_disabled")])
def test_scopes_distinguish_unavailable_without_opening_db(tmp_path, mode, state_enabled, roots, expected):
    root, state, policy, store, docs, rows, call = configured(tmp_path, mode=mode, state_enabled=state_enabled, roots=roots)
    try:
        assert call("scopes")["state"] == expected
        assert not (state / "agent_state.sqlite").exists()
        assert call("page", root=str(root), status="pending") == {"state": expected}
    finally:
        policy.close()


def test_stale_source_and_outside_scope_are_not_revealed(tmp_path):
    root, state, policy, store, docs, rows, call = configured(tmp_path)
    try:
        assert capture(policy, root, docs, rows) and policy.flush()
        scope = os.path.normcase(str(root.resolve()))
        row = call("page", root=scope, status="pending")["items"][0]
        key = {"root": scope, "candidate_id": row["candidate_id"], "revision": row["revision"]}
        assert call("open", **{**key, "root": str(tmp_path)}) == {"state": "scope_unavailable"}
        path = root / "src/file0.py"
        path.write_text("private-new-source-marker", encoding="utf-8")
        assert call("open", **key) == {"state": "source_changed"}
        assert call("reject", **key) == {"state": "ok"}
        assert call("page", root=scope, status="rejected")["counts"]["rejected"] == 1
    finally:
        policy.close()


def test_bridge_rejects_malformed_or_extra_fields_without_echo(tmp_path):
    root, state, policy, store, docs, rows, call = configured(tmp_path)
    try:
        for action,args in [("scopes", {"query": "private-marker"}), ("page", {"root": str(root), "status": "unexpected"}),
                            ("page", {"root": str(root), "status": "pending", "limit": True}),
                            ("open", {"root": str(root), "candidate_id": "path-like", "revision": "x"}),
                            ("export", {"root": str(root), "output": "private-marker"}), ("train", {})]:
            assert call(action, **args) == {"state": "invalid_request"}
    finally:
        policy.close()


def test_keyset_same_timestamp_and_conflicting_review_export(tmp_path):
    import sqlite3
    from contextlib import closing
    root, state, policy, store, docs, rows, call = configured(tmp_path)
    try:
        for query in ("Same synthetic search?", "  Same synthetic search? "):
            assert capture(policy, root, docs, rows, query) and policy.flush()
        # Equal creation timestamps must not skip the second candidate.
        with closing(sqlite3.connect(state / "agent_state.sqlite")) as con:
            con.execute("UPDATE retrieval_candidates SET created_at=100.0")
            con.commit()
        scope = os.path.normcase(str(root.resolve()))
        a = call("page", root=scope, status="pending", limit=1)
        b = call("page", root=scope, status="pending", limit=1, cursor=a["next_cursor"])
        assert a["items"][0]["candidate_id"] != b["items"][0]["candidate_id"] and b["next_cursor"] is None
        for i, row in enumerate(a["items"] + b["items"]):
            key = {"root": scope, "candidate_id": row["candidate_id"], "revision": row["revision"]}
            docs = call("open", **key)["candidate"]["documents"]
            labels = {d["document_id"]: ("relevant" if (d["path"].endswith("0.py")) != bool(i) else "nonrelevant") for d in docs}
            assert call("label", **key, judgments=labels) == {"state": "ok"}
        assert call("export", root=scope) == {"state": "conflicting_labels"}
        assert call("page", root=scope, status="reviewed")["counts"]["exports"] == 0
    finally:
        policy.close()
