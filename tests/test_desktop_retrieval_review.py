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
        assert scopes == {"state": "ready", "capture_enabled": False, "roots": [scope],
                          "pending_counts": {"total": 3, "by_root": {scope: 3}}}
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
        opened_payload = call("open", **key)
        opened = opened_payload["candidate"]
        assert set(opened) == {"candidate_id", "revision", "status", "query", "documents", "review"}
        assert opened_payload["collection_scope"] == {"kind": "complete", "teacher_documents": 3,
            "source_verified_documents": 3, "reviewable_documents": 3, "retained_documents": 3,
            "full_rank_verified": True}
        assert "teacher" not in opened and "score" not in json.dumps(opened_payload)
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


def test_partial_review_envelope_keeps_old_nested_contract_and_only_neutral_counts(tmp_path):
    root, state, policy, store, docs, rows, call = configured(tmp_path)
    try:
        # Exact two verified current synthetic chunks in a complete original
        # three-document teacher slate; the third one was not authorized.
        ranking = [{"index": 2, "score": .9}, {"index": 0, "score": .8}, {"index": 1, "score": .1}]
        assert policy.record_retrieval_candidate(root, "Synthetic partial query", docs, rows[:2], ranking,
            {"model": "fixture", "backend": "fixture", "device": "cpu"}, verified_indices=(0, 1))
        assert policy.flush()
        scope = os.path.normcase(str(root.resolve()))
        row = call("page", root=scope, status="pending")["items"][0]
        key = {"root": scope, "candidate_id": row["candidate_id"], "revision": row["revision"]}
        value = call("open", **key)
        candidate = value["candidate"]
        assert set(candidate) == {"candidate_id", "revision", "status", "query", "documents", "review"}
        assert all(set(doc) == {"document_id", "path", "text"} for doc in candidate["documents"])
        assert value["collection_scope"] == {"kind": "partial", "teacher_documents": 3,
            "source_verified_documents": 2, "reviewable_documents": 2, "retained_documents": 2,
            "full_rank_verified": True}
        assert "score" not in json.dumps(value) and docs[2]["text"] not in json.dumps(value)
        labels = {d["document_id"]: ("relevant" if d["path"].endswith("0.py") else "nonrelevant")
                  for d in candidate["documents"]}
        assert call("label", **key, judgments=labels) == {"state": "ok"}
        assert call("export", root=scope) == {"state": "ok", "rows": 1, "stale_candidates": 0}
    finally:
        policy.close()


def test_pending_scope_counts_one_read_only_group_excludes_foreign_and_raw_columns(tmp_path, monkeypatch):
    import sqlite3
    from contextlib import closing
    from local_ai_hub import retrieval_candidates

    root, _, policy, store, docs, rows, call = configured(tmp_path)
    second = tmp_path / "empty_personal"
    (second / "src").mkdir(parents=True)
    foreign = str(tmp_path / "foreign-private")
    config = tmp_path / "review.toml"
    content = config.read_text(encoding="utf-8")
    content = content.replace(f"personal_roots = {json.dumps([str(root)])}",
                              f"personal_roots = {json.dumps([str(root), str(second)])}")
    content = content.replace(f"personal_code_roots = {json.dumps([str(root / 'src')])}",
                              f"personal_code_roots = {json.dumps([str(root / 'src'), str(second / 'src')])}")
    config.write_text(content, encoding="utf-8")
    canonical = os.path.normcase(str(root.resolve()))
    empty = os.path.normcase(str(second.resolve()))
    try:
        assert capture(policy, root, docs, rows) and policy.flush()
        with closing(store._connect()) as con:
            con.executemany("INSERT INTO retrieval_candidates VALUES(?,?,?,NULL,?,1,1)", [
                ("f"*64, foreign, "FOREIGN_PRIVATE_EXCERPT", "pending"),
                ("e"*64, canonical, "REVIEWED_PRIVATE_EXCERPT", "reviewed"),
                ("d"*64, empty, "REJECTED_PRIVATE_EXCERPT", "rejected"),
            ])
        real_connect = retrieval_candidates.connect_sqlite
        traces = []

        def readonly(*args, **kwargs):
            assert kwargs.get("read_only") is True
            con = real_connect(*args, **kwargs)
            con.set_authorizer(lambda action, table, column, *_:
                sqlite3.SQLITE_DENY if action == sqlite3.SQLITE_READ and table == "retrieval_candidates"
                    and column in {"observation_json", "labels_json"} else sqlite3.SQLITE_OK)
            con.set_trace_callback(traces.append)
            return con

        monkeypatch.setattr(retrieval_candidates, "connect_sqlite", readonly)
        result = call("scopes")
        assert result["state"] == "ready" and set(result["roots"]) == {canonical, empty}
        assert result["pending_counts"] == {"total": 1, "by_root": {canonical: 1, empty: 0}}
        serialized = json.dumps(result)
        assert "FOREIGN_PRIVATE_EXCERPT" not in serialized and "foreign-private" not in serialized
        assert "REVIEWED_PRIVATE_EXCERPT" not in serialized and "REJECTED_PRIVATE_EXCERPT" not in serialized
        assert sum("GROUP BY repository_scope" in sql for sql in traces) == 1
        assert not any("observation_json" in sql or "labels_json" in sql for sql in traces)
    finally:
        policy.close()


def test_pending_scope_counts_missing_database_or_table_is_zero_without_creation(tmp_path):
    import sqlite3
    from contextlib import closing
    root, state, policy, _, _, _, call = configured(tmp_path)
    database = state / "agent_state.sqlite"
    scope = os.path.normcase(str(root.resolve()))
    try:
        assert not database.exists()
        assert call("scopes")["pending_counts"] == {"total": 0, "by_root": {scope: 0}}
        assert not database.exists()
        state.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(database)) as con:
            con.execute("CREATE TABLE unrelated_metadata (id INTEGER)")
            con.commit()
        assert call("scopes")["pending_counts"] == {"total": 0, "by_root": {scope: 0}}
        with closing(sqlite3.connect(database)) as con:
            assert con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall() == [
                ("unrelated_metadata",)]
            con.execute("CREATE VIEW retrieval_candidates AS SELECT id FROM unrelated_metadata")
            con.commit()
        # A conflicting schema object is unavailable, not proof of no data.
        assert call("scopes")["pending_counts"] is None
    finally:
        policy.close()


def test_pending_scope_counts_unavailable_not_fake_zero(tmp_path):
    root, state, policy, _, _, _, call = configured(tmp_path)
    database = state / "agent_state.sqlite"
    try:
        state.mkdir(parents=True, exist_ok=True)
        original = b"synthetic unreadable SQLite database"
        database.write_bytes(original)
        result = call("scopes")
        assert result["state"] == "ready"
        assert result["roots"] == [os.path.normcase(str(root.resolve()))]
        assert result["pending_counts"] is None
        assert database.read_bytes() == original
        assert "synthetic unreadable" not in json.dumps(result)
    finally:
        policy.close()


@pytest.mark.parametrize("mode,state_enabled,roots,expected", [("metadata", True, True, "metadata"), ("personal", True, False, "no_scope"), ("personal", False, True, "state_disabled")])
def test_scopes_distinguish_unavailable_without_opening_db(tmp_path, mode, state_enabled, roots, expected):
    root, state, policy, store, docs, rows, call = configured(tmp_path, mode=mode, state_enabled=state_enabled, roots=roots)
    try:
        result = call("scopes")
        assert result["state"] == expected and result["pending_counts"] is None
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
