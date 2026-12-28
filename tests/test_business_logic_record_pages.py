import hashlib
import json
import os
import subprocess
from collections import Counter

import pytest

from local_ai_hub import business_inventory_pages, repo_knowledge
from local_ai_hub.business_logic_record_pages import business_record_page_target
from local_ai_hub.evidence import EvidenceStore
from local_ai_hub.repo_knowledge import RepoKnowledgeStore, query_repository_knowledge


@pytest.fixture
def reviewed_observation(tmp_path):
    from local_ai_hub.repo_knowledge_management import manage_repository_knowledge

    root = tmp_path / "returns"
    (root / ".local-ai-hub").mkdir(parents=True)
    project_id = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": project_id, "mode": "shared",
    }), encoding="utf-8")
    source = b"assert can_refund(10)\n"
    (root / "test_order.py").write_bytes(source)
    config = {"security": {"allowed_roots": [str(root)]}}
    observation = {
        "schema_version": 1, "project_id": project_id, "kind": "observation", "id": "note-refund",
        "payload": {"layer": "interpretation", "domain": "business_logic", "title": "Refund",
                    "statement": "The test checks a 10-day refund."},
        "provenance": {"origin_kind": "manual"}, "relations": [],
        "evidence": [{"schema_version": 1, "path": "test_order.py", "start_line": 1, "end_line": 1,
                      "content_digest": hashlib.sha256(source).hexdigest()}],
    }
    note = {**observation, "id": "note-other", "payload": {
        "layer": "interpretation", "title": "Notes", "statement": "Other project observations."}}

    def manage(action, records, **kwargs):
        return manage_repository_knowledge(config, {
            "root": str(root), "action": action, **kwargs,
            "records": [{"record": record, "expected_revision": ""} for record in records],
        }, authorize_operator_write=lambda: True)

    invalid = {**observation, "payload": {**observation["payload"], "domain": "other"}}
    assert not manage("preview_batch", [invalid])["success"]
    records = [observation, note]
    preview = manage("preview_batch", records)
    assert preview["success"], preview
    result = manage("save_batch", records, apply=True, preview_digest=preview["preview_digest"],
                    operation_id="desktop-knowledge-refund")
    assert result["success"], result
    return root, config, observation


def test_reviewed_business_observation_survives_batch_save_and_browsing(reviewed_observation):
    root, config, observation = reviewed_observation
    for query in ("business logic", "business logic records page 0"):
        page = query_repository_knowledge(config, {"root": str(root), "query": query})
        assert [row["record"] for row in page["records"]] == [observation]


def test_business_overview_and_record_pages_include_declared_requirements(reviewed_observation):
    root, config, observation = reviewed_observation
    requirement = {
        **observation, "kind": "requirement", "id": "requirement-refund",
        "payload": {"layer": "intended", "title": "Refund window",
                    "statement": "Refunds are allowed within 10 days."},
    }
    result = RepoKnowledgeStore(root).save(
        requirement, expected_revision="", owner="test", idempotency_key="requirement-refund",
        authorize_write=lambda: True,
    )
    assert result["success"]
    for query in ("business logic", "business logic records page 0"):
        page = query_repository_knowledge(config, {"root": str(root), "query": query})
        assert {row["record"]["id"] for row in page["records"]} == {observation["id"], requirement["id"]}


def test_business_observation_in_clean_clone_rechecks_local_sources(tmp_path, reviewed_observation):
    root, _, observation = reviewed_observation
    clone = tmp_path / "second checkout"
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)

    def git(*args):
        subprocess.run(["git", "-c", "core.autocrlf=false", "-c", "user.name=Fixture",
                        "-c", "user.email=fixture@example.invalid", *args],
                       cwd=root, env=env, timeout=15, check=True, capture_output=True)

    git("init", "--quiet")
    git("add", "--", "test_order.py", ".local-ai-hub/project.json",
        ".local-ai-hub/knowledge/observations/note-refund.json",
        ".local-ai-hub/knowledge/observations/note-other.json")
    git("commit", "--quiet", "-m", "Reviewed refund observations")
    git("clone", "--quiet", "--no-local", ".", str(clone))
    config = {"security": {"allowed_roots": [str(clone)]}}
    for freshness in ("matching_sources", "stale"):
        for query in ("business logic", "business logic records page 0"):
            result = query_repository_knowledge(config, {"root": str(clone), "query": query})
            assert result["success"], result
            row, = result["records"]
            assert row["record"] == observation
            assert row["freshness"] == freshness
        if freshness == "matching_sources":
            (clone / "test_order.py").write_bytes(b"assert can_refund(45)\n")
    assert (root / "test_order.py").read_bytes() == b"assert can_refund(10)\n"


def test_record_pages_bind_catalog_and_do_not_skip_records(tmp_path):
    root = tmp_path / "project"
    (root / ".local-ai-hub").mkdir(parents=True)
    project_id = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
    (root / ".local-ai-hub" / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": project_id, "mode": "shared",
    }), encoding="utf-8")
    (root / "source.py").write_bytes(b"paid = True\n")
    digest = hashlib.sha256((root / "source.py").read_bytes()).hexdigest()
    store = RepoKnowledgeStore(root)

    def save(index):
        record = {"schema_version": 1, "project_id": project_id, "kind": "business_rule",
                  "id": f"rule-{index}", "payload": {"title": f"Rule {index}", "statement": "Paid orders",
                  "layer": "intended"}, "provenance": {"origin_kind": "manual"}, "relations": [],
                  "evidence": [{"schema_version": 1, "path": "source.py", "content_digest": digest,
                                "start_line": 1, "end_line": 1}]}
        assert store.save(record, expected_revision="", owner="operator",
                          idempotency_key=f"create-{index}", authorize_write=lambda: True)["success"]

    def query(text):
        return query_repository_knowledge({}, {"root": str(root), "query": text, "limit": 2})

    for index in range(5):
        save(index)
    page = query("business logic records page 0")
    assert page["success"]
    first = page["business_logic_record_page"]
    assert first["total"] == 5
    ids = [row["record"]["id"] for row in page["records"]]
    while page["business_logic_record_page"]["next_query"]:
        page = query(page["business_logic_record_page"]["next_query"])
        ids.extend(row["record"]["id"] for row in page["records"])
    assert len(ids) == len(set(ids)) == 5
    assert query(page["business_logic_record_page"]["previous_query"])["records"]
    save(5)
    stale = query(first["next_query"])
    assert stale["business_logic_record_page"]["status"] == "catalog_changed"
    assert stale["records"] == []
    assert query(stale["business_logic_record_page"]["restart_query"])["business_logic_record_page"]["total"] == 6
    assert query("business logic records page 2")["status_code"] == 400


@pytest.mark.parametrize("query", ["business logic records page -1", "business logic records page 1 bad"])
def test_invalid_record_page_is_rejected(query):
    with pytest.raises(ValueError):
        business_record_page_target(query)


def test_incomplete_inventory_cannot_certify_a_business_record_page():
    from local_ai_hub.business_logic_record_pages import business_record_page

    records = [{"record": {"kind": "business_rule", "id": str(index), "provenance": {}, "payload": {}},
                "revision": str(index)} for index in range(2)]
    catalog = {"project_id": "project", "complete": False, "records": records,
               "issues": [{"kind": "business_rule", "code": "inventory_limit"}]}
    result = business_record_page(catalog, 0, None, 1)
    page = result["business_logic_record_page"]
    assert page["status"] == "inventory_incomplete"
    assert page["total_is_complete"] is False
    assert result["complete"] is False and result["truncated"] is True
    assert result["records"] == records[:1] and page["next_query"]
    last = business_record_page(catalog, 1, page["catalog_revision"], 1)
    assert last["records"] == records[1:] and last["truncated"] is True
    assert last["business_logic_record_page"]["next_query"] is None
    assert result["issues"] == catalog["issues"]


def test_large_repository_catalog_reports_partial_pages(tmp_path, monkeypatch):
    root = tmp_path / "project"
    metadata = root / ".local-ai-hub"
    metadata.mkdir(parents=True)
    project_id = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
    (metadata / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": project_id, "mode": "shared",
    }), encoding="utf-8")
    source = b"paid = True\n"
    (root / "source.py").write_bytes(source)
    record = {"schema_version": 1, "project_id": project_id, "kind": "business_rule",
              "id": "rule-0", "payload": {"title": "Paid", "statement": "Paid orders", "layer": "intended"},
              "provenance": {"origin_kind": "manual"}, "relations": [],
              "evidence": [{"schema_version": 1, "path": "source.py", "content_digest": hashlib.sha256(source).hexdigest(),
                            "start_line": 1, "end_line": 1}]}
    store = RepoKnowledgeStore(root)
    assert store.save(record, expected_revision="", owner="operator", idempotency_key="seed",
                      authorize_write=lambda: True)["success"]
    directory = metadata / "knowledge" / "rules"
    for index in range(1, 129):
        (directory / f"rule-{index}.json").write_text(json.dumps({**record, "id": f"rule-{index}"}), encoding="utf-8")
    def reject_full_catalog(*args, **kwargs):
        raise AssertionError("Paged browsing must not parse the full catalog")

    monkeypatch.setattr(RepoKnowledgeStore, "catalog", reject_full_catalog)
    result = query_repository_knowledge({}, {"root": str(root), "query": "business logic records page 0", "limit": 2})
    assert result["success"] and not result["complete"] and result["truncated"]
    page = result["business_logic_record_page"]
    assert page["status"] == "inventory_incomplete" and not page["total_is_complete"]
    assert len(result["records"]) == 2 and page["next_query"]
    revision = page["catalog_revision"]
    last = query_repository_knowledge({}, {"root": str(root),
        "query": f"business logic records page 128 {revision}", "limit": 2})
    assert last["success"] and len(last["records"]) == 1
    assert last["records"][0]["dependency_status"] == "not_applicable"
    assert last["records"][0]["freshness"] == "matching_sources"
    assert last["business_logic_record_page"]["next_query"] is None
    assert last["business_logic_record_page"]["total"] == 129
    (directory / "rule-1.json").write_text(json.dumps({**record, "id": "rule-1",
        "payload": {**record["payload"], "statement": "Changed paid orders"}}), encoding="utf-8")
    changed = query_repository_knowledge({}, {"root": str(root),
        "query": page["next_query"], "limit": 2})
    assert changed["business_logic_record_page"]["status"] == "catalog_changed"
    assert not changed["records"]


def test_mcp_record_page_is_complete_or_rejected():
    from local_ai_hub import mcp_server
    from local_ai_hub.mcp_response_compact import _compact

    raw = {"success": True, "query_mode": "business_logic_record_page",
           "business_logic_record_page": {"offset": 0, "total": 2, "next_query": None},
           "records": [{"record": {"id": str(i), "payload": {"statement": "x" * 800}}} for i in range(2)]}
    token = mcp_server._CURRENT_RESPONSE_OPTIONS.set({"max_response_tokens": 256})
    try:
        result = _compact(raw, "architecture", extra_fields=["records", "business_logic_record_page", "query_mode"])
    finally:
        mcp_server._CURRENT_RESPONSE_OPTIONS.reset(token)
    assert result["status_code"] == 413


def test_large_business_pages_through_mcp(reviewed_observation, monkeypatch):
    import asyncio
    from local_ai_hub import mcp_server

    root, config, _ = reviewed_observation
    directory = root / ".local-ai-hub" / "knowledge" / "observations"
    original = json.loads((directory / "note-refund.json").read_text(encoding="utf-8"))
    for index in range(129):
        record = {**original, "id": f"note-extra-{index}"}
        (directory / f"note-extra-{index}.json").write_text(json.dumps(record), encoding="utf-8")

    class QueryClient:
        def post(self, path, payload, **kwargs):
            assert path == "/api/repo/knowledge/query"
            return query_repository_knowledge(config, payload)

    monkeypatch.setattr(mcp_server, "CLIENT", QueryClient())
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda *a, **k: None)

    async def call(query, budget=4096):
        _, result = await mcp_server.mcp.call_tool("local_ai_repo", {
            "action": "knowledge_query", "root": str(root), "query": query,
            "limit": 1, "max_response_tokens": budget,
        })
        return result

    first = asyncio.run(call("business logic records page 0"))
    assert first["success"] and len(first["records"]) == 1
    page = first["business_logic_record_page"]
    assert page["total"] == 131 and not page["total_is_complete"]
    following = asyncio.run(call(page["next_query"]))
    assert following["success"] and len(following["records"]) == 1
    assert following["records"][0]["record"]["id"] != first["records"][0]["record"]["id"]
    small = asyncio.run(call("business logic records page 0", 256))
    if small.get("success"):
        assert small["records"] == first["records"]
        assert small["business_logic_record_page"] == page
    else:
        assert small["status_code"] == 413


def test_paged_dependency_verification_uses_real_record_revisions(reviewed_observation):
    from local_ai_hub.business_inventory_pages import _verify_page_dependencies

    root, _, _ = reviewed_observation
    store = RepoKnowledgeStore(root)
    target = store.get("observation", "note-other", verify_sources=False)
    directory = root / ".local-ai-hub" / "knowledge" / "observations"
    source_path = directory / "note-refund.json"
    source = json.loads(source_path.read_text(encoding="utf-8"))
    source["relations"] = [{"type": "depends_on", "target_kind": "observation",
                            "target_id": "note-other", "target_revision": target["revision"]}]
    source_path.write_text(json.dumps(source), encoding="utf-8")
    row = store.get("observation", "note-refund", verify_sources=False)
    projected, _ = _verify_page_dependencies(store, [row])
    assert projected[0]["dependency_status"] == "matching_sources"
    target_path = directory / "note-other.json"
    changed = json.loads(target_path.read_text(encoding="utf-8"))
    changed["payload"]["statement"] = "Updated observation."
    target_path.write_text(json.dumps(changed), encoding="utf-8")
    projected, issues = _verify_page_dependencies(store, [row])
    assert projected[0]["dependency_status"] == "stale"
    assert issues[0]["code"] == "dependency_revision_changed"


@pytest.fixture
def linked_page(tmp_path, monkeypatch):
    root = tmp_path / "linked"
    (root / ".local-ai-hub").mkdir(parents=True)
    project_id = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": project_id, "mode": "shared",
    }), encoding="utf-8")
    store = RepoKnowledgeStore(root)

    def save(name, relations=()):
        source = f"{name.replace('-', '_')} = True\n".encode()
        source_path = f"{name}.py"
        (root / source_path).write_bytes(source)
        record = {"schema_version": 1, "project_id": project_id, "kind": "business_rule",
                  "id": name, "payload": {"title": name, "statement": "Synthetic rule",
                  "layer": "intended"}, "provenance": {"origin_kind": "manual"}, "relations": list(relations),
                  "evidence": [{"schema_version": 1, "path": source_path, "content_digest": hashlib.sha256(source).hexdigest(),
                                "start_line": 1, "end_line": 1}]}
        assert store.save(record, expected_revision="", owner="operator",
                          idempotency_key=f"create-{name}", authorize_write=lambda: True)["success"]
        return store.get("business_rule", name, verify_sources=False)["revision"]

    target_rev = save("z-target")
    save("a-source", [{"type": "depends_on", "target_kind": "business_rule",
                       "target_id": "z-target", "target_revision": target_rev}])
    calls = Counter()
    hash_source = EvidenceStore._hash_source_file

    def counted(path):
        calls[path.name] += 1
        return hash_source(path)

    monkeypatch.setattr(EvidenceStore, "_hash_source_file", staticmethod(counted))
    def query(limit=1):
        calls.clear()
        result = query_repository_knowledge({}, {"root": str(root), "query": "business logic records page 0",
                                                  "limit": limit})
        assert result["success"], result
        return result

    return root, query, calls, save


@pytest.mark.parametrize("large", [False, True])
def test_linked_source_page_verifies_current_dependency_once(linked_page, monkeypatch, large):
    _, query, calls, _ = linked_page
    if large:
        monkeypatch.setattr(repo_knowledge, "_MAX_RECORDS", 1)
    result = query()
    row, = result["records"]
    assert row["record"]["id"] == "a-source"
    assert row["freshness"] == row["dependency_status"] == "matching_sources"
    assert row["evidence_statuses"] == ["matching_file"]
    assert calls == {"a-source.py": 1, "z-target.py": 1}


@pytest.mark.parametrize("large", [False, True])
@pytest.mark.parametrize("change,expected", [("edited_source", "stale"), ("missing_source", "unknown"),
    ("changed_revision", "stale"), ("missing_record", "unknown"), ("unpinned", "unknown")])
def test_linked_source_page_does_not_certify_invalid_dependency(linked_page, monkeypatch, large, change, expected):
    root, query, calls, _ = linked_page
    if large:
        monkeypatch.setattr(repo_knowledge, "_MAX_RECORDS", 0)
    directory = root / ".local-ai-hub/knowledge/rules"
    if change == "edited_source":
        (root / "z-target.py").write_bytes(b"changed = True\n")
    elif change == "missing_source":
        (root / "z-target.py").unlink()
    elif change == "missing_record":
        (directory / "z-target.json").unlink()
    elif change == "changed_revision":
        path = directory / "z-target.json"
        record = json.loads(path.read_text(encoding="utf-8"))
        record["payload"]["statement"] = "Changed dependency declaration."
        path.write_text(json.dumps(record), encoding="utf-8")
    else:
        path = directory / "a-source.json"
        record = json.loads(path.read_text(encoding="utf-8"))
        record["relations"][0].pop("target_revision")
        path.write_text(json.dumps(record), encoding="utf-8")
    row, = query()["records"]
    assert row["freshness"] == row["dependency_status"] == expected
    assert row["evidence_statuses"] == ["matching_file"]
    assert calls["a-source.py"] == 1
    assert calls["z-target.py"] <= 1


@pytest.mark.parametrize("large", [False, True])
def test_linked_source_page_limit_stays_unknown(linked_page, monkeypatch, large):
    _, query, calls, _ = linked_page
    if large:
        monkeypatch.setattr(repo_knowledge, "_MAX_RECORDS", 1)
    monkeypatch.setattr(business_inventory_pages, "_MAX_DEPENDENCY_NODES", 1)
    result = query()
    row, = result["records"]
    assert row["freshness"] == row["dependency_status"] == "unknown"
    assert calls == {"a-source.py": 1}
    assert [issue["code"] for issue in result["graph_issues"]] == ["dependency_verification_limit"]


@pytest.mark.parametrize("large", [False, True])
def test_unrelated_selected_rows_do_not_consume_dependency_budget(linked_page, monkeypatch, large):
    _, query, calls, save = linked_page
    save("b-unrelated")
    if large:
        monkeypatch.setattr(repo_knowledge, "_MAX_RECORDS", 1)
    monkeypatch.setattr(business_inventory_pages, "_MAX_DEPENDENCY_NODES", 2)
    result = query(limit=2)
    source, unrelated = result["records"]
    assert source["freshness"] == source["dependency_status"] == "matching_sources"
    assert unrelated["record"]["id"] == "b-unrelated"
    assert unrelated["freshness"] == "matching_sources" and unrelated["dependency_status"] == "not_applicable"
    assert calls == {"a-source.py": 1, "b-unrelated.py": 1, "z-target.py": 1}


@pytest.mark.parametrize("large", [False, True])
def test_dependency_also_selected_uses_one_direct_check_and_no_cross_request_cache(linked_page, monkeypatch, large):
    root, query, calls, _ = linked_page
    if large:
        monkeypatch.setattr(repo_knowledge, "_MAX_RECORDS", 1)
    source, target = query(limit=2)["records"]
    assert source["freshness"] == source["dependency_status"] == target["freshness"] == "matching_sources"
    assert calls == {"a-source.py": 1, "z-target.py": 1}
    # The next explicit request must observe changed source bytes, not a cached receipt.
    (root / "z-target.py").write_bytes(b"fresh_edit = True\n")
    source, target = query(limit=2)["records"]
    assert source["freshness"] == source["dependency_status"] == target["freshness"] == "stale"
    assert calls == {"a-source.py": 1, "z-target.py": 1}


@pytest.mark.parametrize("large", [False, True])
def test_dependency_revision_drift_discards_checks(linked_page, monkeypatch, large):
    root, query, calls, _ = linked_page
    if large:
        monkeypatch.setattr(repo_knowledge, "_MAX_RECORDS", 1)
    original = EvidenceStore._hash_source_file
    path = root / ".local-ai-hub/knowledge/rules/z-target.json"

    def mutate(path_to_hash):
        digest = original(path_to_hash)
        if path_to_hash.name == "z-target.py":
            record = json.loads(path.read_text(encoding="utf-8"))
            record["payload"]["statement"] = "Changed during closure."
            path.write_text(json.dumps(record), encoding="utf-8")
        return digest

    monkeypatch.setattr(EvidenceStore, "_hash_source_file", staticmethod(mutate))
    row, = query()["records"]
    assert row["freshness"] == row["dependency_status"] == "unknown"
    # Reusing a conflicted closure's root observation would be unsafe.
    assert calls == {"a-source.py": 2, "z-target.py": 1}


def test_small_catalog_does_not_downgrade_known_stale_revision_when_source_budget_exhausted(linked_page, monkeypatch):
    root, query, calls, _ = linked_page
    path = root / ".local-ai-hub/knowledge/rules/z-target.json"
    record = json.loads(path.read_text(encoding="utf-8"))
    record["payload"]["statement"] = "Changed dependency declaration."
    path.write_text(json.dumps(record), encoding="utf-8")
    monkeypatch.setattr(business_inventory_pages, "_MAX_DEPENDENCY_NODES", 1)
    row, = query()["records"]
    assert row["freshness"] == row["dependency_status"] == "stale"
    assert calls == {"a-source.py": 1}


def test_explicit_page_preserves_two_source_receipt_limit(linked_page):
    root, query, calls, _ = linked_page
    path = root / ".local-ai-hub/knowledge/rules/a-source.json"
    record = json.loads(path.read_text(encoding="utf-8"))
    for index in range(2):
        name = f"additional-{index}.py"
        content = f"additional_{index} = True\n".encode()
        (root / name).write_bytes(content)
        record["evidence"].append({**record["evidence"][0], "path": name,
                                   "content_digest": hashlib.sha256(content).hexdigest()})
    path.write_text(json.dumps(record), encoding="utf-8")
    row, = query()["records"]
    assert row["freshness"] == "unknown" and row["dependency_status"] == "matching_sources"
    assert not row["source_checks_complete"] and row["evidence_statuses"] == ["matching_file", "matching_file"]
    assert calls == {"a-source.py": 1, "additional-0.py": 1, "additional-1.py": 1, "z-target.py": 1}


def test_no_dependency_page_keeps_direct_check_and_does_not_hash_unselected_rows(linked_page):
    root, query, calls, _ = linked_page
    path = root / ".local-ai-hub/knowledge/rules/a-source.json"
    record = json.loads(path.read_text(encoding="utf-8"))
    record["relations"] = []
    path.write_text(json.dumps(record), encoding="utf-8")
    row, = query()["records"]
    assert row["freshness"] == "matching_sources" and row["dependency_status"] == "not_applicable"
    assert calls == {"a-source.py": 1}
