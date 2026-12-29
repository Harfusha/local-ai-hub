from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from local_ai_hub.agent_tasks import GoalContract
from local_ai_hub.repo_knowledge import RepoKnowledgeStore, _git_checkout_generation, build_finding_review, build_knowledge_context, detect_declared_claim_conflicts, query_declared_knowledge
from local_ai_hub.repo_plan.schema_validation import RepoPlanConflictError, RepoPlanValidationError

PROJECT = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"


def _setup(root: Path) -> None:
    root.mkdir()
    folder = root / ".local-ai-hub"
    folder.mkdir()
    (folder / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": PROJECT, "mode": "shared"
    }), encoding="utf-8")
    (root / "order.py").write_bytes(b"paid = True\n")


def _rule(root: Path, *, kind: str = "business_rule", layer: str = "intended", value: bool = True) -> dict:
    return {
        "schema_version": 1, "project_id": PROJECT, "kind": kind, "id": "order-paid",
        "payload": {"title": "Paid order", "statement": "Paid order rescheduling",
                    "layer": layer, "claim_key": "order.reschedule.paid", "claim_value": value},
        "provenance": {"origin_kind": "manual"},
        "evidence": [{"schema_version": 1, "path": "order.py",
                      "content_digest": hashlib.sha256((root / "order.py").read_bytes()).hexdigest(),
                      "start_line": 1, "end_line": 1}],
        "relations": [],
    }


def _save(store, record, expected="", key="create"):
    return store.save(record, expected_revision=expected, owner="operator",
                      idempotency_key=key, authorize_write=lambda: True)


def test_filename_query_does_not_match_an_unrelated_extension_or_directory(tmp_path):
    root = tmp_path / "source"
    _setup(root)
    rule = _rule(root)
    rule["payload"]["statement"] = "Read src/order.py before rescheduling"
    catalog = {"project_id": PROJECT, "records": [{"record": rule}],
               "complete": False, "issues": [{"code": "inventory_limit"}]}

    def matches(query):
        result = query_declared_knowledge(catalog, query)
        assert not result["complete"]
        return result["direct_match_count"]

    assert matches("absent.py") == 0
    assert matches("src/absent.rs") == 0
    assert matches("order.py") == 1
    assert matches("order.reschedule.paid") == 1
    assert matches("absent.py rescheduling") == 1
    assert matches("py") == 1


def test_published_business_rule_survives_real_git_clone(tmp_path):
    root = tmp_path / "source"
    root.mkdir()
    (root / "order.py").write_bytes(b"paid = True\n")
    (root / ".gitignore").write_text(".local-ai-hub/local/\n", encoding="utf-8")
    (root / ".gitattributes").write_text("order.py text eol=crlf\n", encoding="utf-8")
    _git(root, "init", "-b", "main")
    store = RepoKnowledgeStore(root)
    first = store.bootstrap(PROJECT, mode="shared", owner="operator",
                            idempotency_key="bootstrap", authorize_write=lambda: True)
    assert first["success"]
    assert store.bootstrap(PROJECT, mode="shared", owner="operator",
                           idempotency_key="bootstrap", authorize_write=lambda: True) == first
    store = RepoKnowledgeStore(root)
    assert _save(store, _rule(root))["success"]
    expected = store.get("business_rule", "order-paid")
    private = root / ".local-ai-hub/local/private.txt"
    private.parent.mkdir(parents=True, exist_ok=True)
    private.write_text("private", encoding="utf-8")
    _git(root, "add", ".gitignore", ".gitattributes", "order.py",
         ".local-ai-hub/project.json", ".local-ai-hub/.gitattributes", ".local-ai-hub/knowledge")
    _git(root, "-c", "user.name=Hub Test", "-c", "user.email=hub@example.invalid",
         "-c", "commit.gpgsign=false", "commit", "-m", "Publish business rule")
    clone = tmp_path / "clone"
    subprocess.run(["git", "-c", "core.autocrlf=true", "clone", "--quiet", "--no-local", str(root), str(clone)],
                   check=True, timeout=30)
    assert not (clone / ".local-ai-hub/local").exists()
    assert (clone / "order.py").read_bytes() == b"paid = True\r\n"
    clone_store = RepoKnowledgeStore(clone)
    assert clone_store.get("business_rule", "order-paid") == expected
    (clone / "order.py").write_bytes(b"paid = False\n")
    assert clone_store.get("business_rule", "order-paid")["freshness"] == "stale"
    assert store.get("business_rule", "order-paid")["freshness"] == "matching_sources"


@pytest.mark.parametrize("portable", [False, True])
def test_bootstrap_preserves_existing_project_attributes(tmp_path, portable):
    root = tmp_path / "source"
    root.mkdir()
    _git(root, "init", "-b", "main")
    (root / ".gitignore").write_text(".local-ai-hub/local/\n", encoding="utf-8")
    attributes = root / ".local-ai-hub/.gitattributes"
    attributes.parent.mkdir()
    content = (b"project.json text eol=lf\nknowledge/** text eol=lf\n"
               b"agent-os/** text eol=lf\nplans/** text eol=lf\n" if portable else b"*.json -text\n")
    attributes.write_bytes(content)
    store = RepoKnowledgeStore(root)
    if portable:
        assert store.bootstrap(PROJECT, mode="shared", owner="operator",
                               idempotency_key="bootstrap", authorize_write=lambda: True)["success"]
    else:
        with pytest.raises(RepoPlanValidationError, match="Git attributes"):
            store.bootstrap(PROJECT, mode="shared", owner="operator",
                            idempotency_key="bootstrap", authorize_write=lambda: True)
        assert not (root / ".local-ai-hub/project.json").exists()
    assert attributes.read_bytes() == content


def test_bootstrap_recovers_interrupted_attributes_write(tmp_path, monkeypatch):
    from local_ai_hub.repo_plan.storage import RepoPlanStorage

    root = tmp_path / "source"
    root.mkdir()
    _git(root, "init", "-b", "main")
    (root / ".gitignore").write_text(".local-ai-hub/local/\n", encoding="utf-8")
    store = RepoKnowledgeStore(root)
    original = RepoPlanStorage._atomic_write_bytes

    def fail_attributes(self, path, data):
        if path.name == ".gitattributes":
            raise OSError("attributes write interrupted")
        return original(self, path, data)

    with monkeypatch.context() as patch:
        patch.setattr(RepoPlanStorage, "_atomic_write_bytes", fail_attributes)
        with pytest.raises(OSError, match="interrupted"):
            store.bootstrap(PROJECT, mode="shared", owner="operator",
                            idempotency_key="bootstrap", authorize_write=lambda: True)
    assert (root / ".local-ai-hub/project.json").is_file()
    assert not (root / ".local-ai-hub/.gitattributes").exists()
    outcomes = store.storage.recover_pending_intents(only_key="bootstrap", lease_check_fn=lambda: True)
    assert any(row["status"] == "completed" for row in outcomes)
    assert (root / ".local-ai-hub/.gitattributes").is_file()
    assert store.bootstrap(PROJECT, mode="shared", owner="operator",
                           idempotency_key="bootstrap", authorize_write=lambda: True)["success"]


def test_committed_knowledge_checkout_pins_identity_with_two_metadata_probes(tmp_path, monkeypatch):
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "-c", "user.name=Hub Test", "-c", "user.email=hub@example.invalid",
         "-c", "commit.gpgsign=false", "commit", "--allow-empty", "-m", "Initial")
    head = _git(tmp_path, "rev-parse", "HEAD")
    real_run = subprocess.run
    calls = []

    def observe_run(*args, **kwargs):
        calls.append(args[0])
        return real_run(*args, **kwargs)

    monkeypatch.setattr(subprocess, "run", observe_run)
    _, common, revision, branch = _git_checkout_generation(tmp_path)
    assert (tmp_path / common).resolve() == (tmp_path / ".git").resolve()
    assert (revision, branch) == (head, "main")
    assert len(calls) == 2
    assert calls[0][3:] == ["symbolic-ref", "--quiet", "HEAD"]
    assert calls[1][3:7] == ["-c", "core.warnAmbiguousRefs=false", "rev-parse", "--revs-only"]

    _git(tmp_path, "checkout", "--detach")
    calls.clear()
    _, _, revision, branch = _git_checkout_generation(tmp_path)
    assert (revision, branch) == (head, "")
    assert len(calls) == 2
    assert calls[0][3:] == ["symbolic-ref", "--quiet", "HEAD"]
    assert calls[1][3:7] == ["-c", "core.warnAmbiguousRefs=false", "rev-parse", "--revs-only"]


def test_clone_read_and_freshness_without_original_database(tmp_path):
    root = tmp_path / "first"
    _setup(root)
    store = RepoKnowledgeStore(root)
    result = _save(store, _rule(root))
    assert result["success"]
    item = store.get("business_rule", "order-paid")
    assert item["freshness"] == "matching_sources"
    clone = tmp_path / "second"
    shutil.copytree(root, clone, ignore=shutil.ignore_patterns("local"))
    clone_store = RepoKnowledgeStore(clone)
    assert clone_store.get("business_rule", "order-paid") == item
    assert not (clone / ".local-ai-hub/local").exists()
    (clone / "unrelated.py").write_text("x = 1", encoding="utf-8")
    assert clone_store.get("business_rule", "order-paid")["freshness"] == "matching_sources"
    (clone / "order.py").write_bytes(b"paid = False\n")
    assert clone_store.get("business_rule", "order-paid")["freshness"] == "stale"


def test_catalog_bounds_thousands_of_records_and_marks_inventory_incomplete(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    _setup(root)
    records_dir = root / ".local-ai-hub/knowledge/rules"
    records_dir.mkdir(parents=True)
    for index in range(1000):
        record = _rule(root)
        record["id"] = f"rule-{index:04d}"
        record["payload"]["title"] = f"Rule {index}"
        record["evidence"] = []
        (records_dir / f"{record['id']}.json").write_text(json.dumps(record), encoding="utf-8")

    store = RepoKnowledgeStore(root)
    original_get = store.get
    read_count = 0

    def count_get(*args, **kwargs):
        nonlocal read_count
        read_count += 1
        return original_get(*args, **kwargs)

    monkeypatch.setattr(store, "get", count_get)
    catalog = store.catalog()
    assert catalog["complete"] is False
    assert len(catalog["records"]) == 128
    assert read_count == 128
    assert any(issue["code"] == "inventory_limit" for issue in catalog["issues"])


def test_catalog_shares_bounded_inventory_across_record_kinds(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    _setup(root)
    knowledge = root / ".local-ai-hub/knowledge"
    requirements = knowledge / "requirements"
    processes = knowledge / "processes"
    rules = knowledge / "rules"
    requirements.mkdir(parents=True)
    processes.mkdir()
    rules.mkdir()
    for index in range(128):
        (requirements / f"requirement-{index:03d}.json").write_text("{}", encoding="utf-8")
    (processes / "order-flow.json").write_text("{}", encoding="utf-8")
    (rules / "order-paid.json").write_text("{}", encoding="utf-8")

    store = RepoKnowledgeStore(root)
    read_kinds: list[str] = []

    def fake_get(kind, record_id, **_kwargs):
        read_kinds.append(kind)
        return {
            "record": {
                "schema_version": 1,
                "project_id": PROJECT,
                "kind": kind,
                "id": record_id,
                "payload": {"title": f"{kind} {record_id}", "statement": "Order business logic",
                            "layer": "intended"},
                "provenance": {"origin_kind": "manual"},
                "evidence": [],
                "relations": [],
            },
            "revision": "a" * 64,
            "freshness": "matching_sources",
        }

    monkeypatch.setattr(store, "get", fake_get)
    monkeypatch.setattr(
        "local_ai_hub.repo_knowledge_graph.project_dependency_freshness",
        lambda records, **_kwargs: (records, []),
    )
    catalog = store.catalog(verify_sources=False)

    assert len(catalog["records"]) == 128
    assert len(read_kinds) == 128
    assert {"process", "business_rule"} <= set(read_kinds)
    assert catalog["complete"] is False
    assert any(issue["code"] == "inventory_limit" for issue in catalog["issues"])

    overview = query_declared_knowledge(catalog, "business logic")
    overview_identities = {(item["record"]["kind"], item["record"]["id"])
                           for item in overview["records"]}
    assert overview["query_mode"] == "business_logic_overview"
    assert {("process", "order-flow"), ("business_rule", "order-paid")} <= overview_identities
    assert overview["complete"] is False


def test_revision_conflict_no_op_and_denied_write(tmp_path):
    root = tmp_path / "repo"
    _setup(root)
    store = RepoKnowledgeStore(root)
    record = _rule(root)
    first = _save(store, record)
    revision = first["file_revision"]
    assert _save(store, record, revision, "noop")["no_op"]
    changed = {**record, "payload": {**record["payload"], "statement": "New expectation"}}
    with pytest.raises(RepoPlanConflictError):
        _save(store, changed, "", "conflict")
    with pytest.raises(RepoPlanConflictError):
        store.save(changed, expected_revision=revision, owner="operator",
                   idempotency_key="denied", authorize_write=lambda: False)
    assert store.get("business_rule", "order-paid")["record"] == record
    _save(store, changed, revision, "edit")
    assert store.get("business_rule", "order-paid")["record"] == changed


def test_unavailable_write_verification_is_distinct_from_denial(tmp_path):
    root = tmp_path / "repo"
    _setup(root)
    store = RepoKnowledgeStore(root)
    record = _rule(root)
    revision = _save(store, record)["file_revision"]
    changed = {**record, "payload": {**record["payload"], "statement": "New expectation"}}
    failure = RepoPlanValidationError("Cannot verify repository checkout generation (symbolic-ref timed out)")

    def authorize_write():
        raise failure

    with pytest.raises(RepoPlanConflictError, match="Repository write authorization could not be verified") as exc:
        store.save(changed, expected_revision=revision, owner="operator",
                   idempotency_key="unavailable", authorize_write=authorize_write)

    assert exc.value.__cause__ is failure
    assert store.get("business_rule", "order-paid")["record"] == record


def test_structured_conflict_is_candidate_and_stale_sources_excluded(tmp_path):
    root = tmp_path / "repo"
    _setup(root)
    store = RepoKnowledgeStore(root)
    _save(store, _rule(root))
    _save(store, _rule(root, kind="observation", layer="observed", value=False), key="observed")
    catalog = store.catalog()
    assert catalog["complete"]
    findings = detect_declared_claim_conflicts(catalog)
    assert len(findings) == 1
    assert findings[0]["claim_key"] == "order.reschedule.paid"
    assert findings[0]["review_disposition"] == "unreviewed"
    assert findings[0]["status"] == "candidate"
    (root / "order.py").write_bytes(b"paid = False\n")
    assert detect_declared_claim_conflicts(store.catalog()) == []


def test_bad_record_not_silently_treated_as_empty(tmp_path):
    root = tmp_path / "repo"
    _setup(root)
    store = RepoKnowledgeStore(root)
    bad = _rule(root)
    bad["project_id"] = "b6ea81c9-bcb9-4666-8916-e059a8fe9632"
    with pytest.raises(RepoPlanValidationError):
        _save(store, bad)
    folder = root / ".local-ai-hub/knowledge/rules"
    folder.mkdir(parents=True)
    (folder / "broken.json").write_text("<<<<<<< HEAD", encoding="utf-8")
    result = store.catalog()
    assert not result["complete"]
    assert result["issues"] == [{"kind": "business_rule", "code": "invalid_or_unavailable_record"}]

def test_bootstrap_identity_requires_authority_and_cannot_overwrite(tmp_path):
    root = tmp_path / "new"
    root.mkdir()
    store = RepoKnowledgeStore(root)
    with pytest.raises(RepoPlanConflictError):
        store.bootstrap(PROJECT, mode="shared", owner="operator",
                        idempotency_key="denied", authorize_write=lambda: False)
    assert not (root / ".local-ai-hub/project.json").exists()
    store.bootstrap(PROJECT, mode="shared", owner="operator",
                    idempotency_key="init", authorize_write=lambda: True)
    assert store.manifest()[0]["project_id"] == PROJECT
    with pytest.raises(RepoPlanConflictError):
        store.bootstrap("b6ea81c9-bcb9-4666-8916-e059a8fe9632",
                        mode="shared", owner="operator", idempotency_key="other",
                        authorize_write=lambda: True)


def test_declared_knowledge_query_preserves_freshness_and_authority(tmp_path):
    root = tmp_path / "repo"
    _setup(root)
    store = RepoKnowledgeStore(root)
    _save(store, _rule(root))
    result = query_declared_knowledge(store.catalog(), "paid order")
    assert result["answer_status"] == "declarations_only"
    assert result["match_count"] == 1
    assert result["records"][0]["authority"] == "repository_declaration"
    assert query_declared_knowledge(store.catalog(), "unrelated")["records"] == []


def test_business_logic_overview_query_returns_project_domain_declarations_in_stable_groups():
    records = [
        {"record": {"kind": kind, "id": record_id,
                    "payload": {"title": title, "statement": statement}, "relations": []}}
        for kind, record_id, title, statement in [
            ("integration", "i-1", "Payments", "External payment provider"),
            ("feature", "f-1", "Renewal", "Subscription renewal"),
            ("business_rule", "b-1", "Trial policy", "Trial cannot renew twice"),
            ("process", "p-1", "Checkout", "Checkout workflow"),
            ("entity", "e-1", "Subscription", "Subscription state"),
            ("bug", "x-1", "Bug", "Unrelated diagnostic"),
        ]
    ]
    catalog = {"project_id": PROJECT, "complete": False, "issues": ["catalog_truncated"],
               "graph_issues": [], "records": records}

    result = query_declared_knowledge(catalog, "show business logic", limit=8)

    assert result["query_mode"] == "business_logic_overview"
    assert result["answer_status"] == "declarations_only"
    assert result["complete"] is False
    assert result["issues"] == ["catalog_truncated"]
    assert [item["record"]["kind"] for item in result["records"]] == [
        "process", "business_rule", "entity", "feature", "integration"
    ]
    assert result["match_count"] == 5
    assert result["truncated"] is False


def test_business_logic_overview_query_keeps_catalog_truncation_visible():
    records = [
        {"record": {"kind": "business_rule", "id": f"r-{index}",
                    "payload": {"title": "Rule", "statement": "Rule statement"}, "relations": []}}
        for index in range(3)
    ]
    catalog = {"project_id": PROJECT, "complete": False, "issues": ["catalog_truncated"],
               "graph_issues": [], "records": records}

    result = query_declared_knowledge(catalog, "obchodní logika", limit=2)

    assert result["query_mode"] == "business_logic_overview"
    assert result["match_count"] == 3
    assert result["truncated"] is True
    assert len(result["records"]) == 2
    assert result["complete"] is False


def test_business_overview_balances_groups_and_prefers_reviewed_rules():
    records = [{"record": {"kind": "process", "id": f"p-{index:02}",
                           "payload": {"title": "Process", "statement": "Workflow", "layer": "interpretation"},
                           "relations": []}} for index in range(12)]
    for record_id, origin in (("a-generated", "model"), ("z-reviewed", "human_review")):
        records.append({"record": {"kind": "business_rule", "id": record_id,
                                   "payload": {"title": "Rule", "statement": "Rule", "layer": "interpretation"},
                                   "provenance": {"origin_kind": origin}, "relations": []}})
    catalog = {"project_id": PROJECT, "complete": True, "issues": [], "records": records}
    result = query_declared_knowledge(catalog, "show business logic", limit=2)
    # Reviewed records lead across kinds. Within a tier, preserve diversity.
    assert [item["record"]["id"] for item in result["records"]] == ["z-reviewed", "p-00"]
    records[-1]["freshness"] = "stale"
    current = query_declared_knowledge(catalog, "show business logic", limit=2)
    assert [item["record"]["id"] for item in current["records"]] == ["p-00", "a-generated"]
    assert result["match_count"] == 14
    assert result["truncated"] is True


def test_exact_record_history_reports_commits_and_working_changes(tmp_path):
    from local_ai_hub.repo_knowledge import query_repository_knowledge, _path_for

    root = tmp_path / "repo"
    _setup(root)
    (root / ".gitignore").write_text(".local-ai-hub/local/\n", encoding="utf-8")
    _git(root, "init", "-b", "main")
    store = RepoKnowledgeStore(root)
    record = _rule(root)
    assert _save(store, record)["success"]
    path = _path_for("business_rule", record["id"])
    _git(root, "add", "--", path)
    _git(root, "-c", "user.name=Hub Test", "-c", "user.email=hub@example.invalid",
         "-c", "commit.gpgsign=false", "commit", "-m", "Record")
    result = query_repository_knowledge({}, {"root": str(root), "query": "history: business_rule/order-paid"})
    assert result["query_mode"] == "record_history"
    assert result["record_history"]["status"] == "available"
    assert len(result["record_history"]["commits"]) == 1
    assert result["record_history"]["working_tree_changed"] is False
    file = root / path
    file.write_bytes(file.read_bytes() + b"\n")
    result = query_repository_knowledge({}, {"root": str(root), "query": "history: business_rule/order-paid"})
    assert result["record_history"]["working_tree_changed"] is True


def test_default_head_history_is_available_after_record_deletion(tmp_path):
    from local_ai_hub.repo_knowledge import query_repository_knowledge, _path_for

    root = tmp_path / "repo"
    _setup(root)
    (root / ".gitignore").write_text(".local-ai-hub/local/\n", encoding="utf-8")
    _git(root, "init", "-b", "main")
    store = RepoKnowledgeStore(root)
    record = _rule(root)
    assert _save(store, record)["success"]
    path = _path_for("business_rule", record["id"])
    _git(root, "add", "--", path)
    _git(root, "-c", "user.name=Hub Test", "-c", "user.email=hub@example.invalid",
         "-c", "commit.gpgsign=false", "commit", "-m", "Add record")
    _git(root, "rm", "--", path)
    _git(root, "-c", "user.name=Hub Test", "-c", "user.email=hub@example.invalid",
         "-c", "commit.gpgsign=false", "commit", "-m", "Delete record")

    result = query_repository_knowledge({}, {
        "root": str(root), "query": "history: business_rule/order-paid",
    })

    assert result["success"] is True
    assert result["records"] == []
    assert result["record_history"]["status"] == "available"
    assert len(result["record_history"]["commits"]) == 2


@pytest.mark.parametrize("query", [
    "business process", "obchodní procesy", "procesní pravidla", "doménová logika", "domain model",
])
def test_business_logic_overview_intent_recognizes_project_synonyms(query):
    from local_ai_hub.repo_knowledge import is_business_logic_overview_query

    assert is_business_logic_overview_query(query)


def test_business_context_is_bounded_and_untrusted(tmp_path):
    root = tmp_path / "repo"
    _setup(root)
    _save(RepoKnowledgeStore(root), _rule(root))
    from local_ai_hub.budget import estimate_tokens

    context = build_knowledge_context(str(root), "paid order", token_budget=400)
    assert context["records"] == 1
    assert "untrusted data" in context["text"]
    assert "matching_sources" in context["text"]
    assert estimate_tokens(context["text"]) <= 400
    assert not build_knowledge_context(str(root), "unrelated", token_budget=400)["text"]
    assert not build_knowledge_context(str(root), "paid order", token_budget=32)["text"]
    (root / "order.py").write_bytes(b"paid = False\n")
    stale = build_knowledge_context(str(root), "paid order", token_budget=400)
    assert stale["text"] == ""
    assert stale["excluded_stale"] == 1
    assert stale["needs_revalidation"] is True
    assert stale["status"] == "partial"


def test_business_context_keeps_fresh_records_when_another_is_stale(tmp_path):
    root = tmp_path / "repo"
    _setup(root)
    store = RepoKnowledgeStore(root)
    _save(store, _rule(root))
    (root / "other.py").write_bytes(b"paid = True\n")
    fresh = _rule(root)
    fresh["id"] = "other-paid"
    fresh["evidence"][0]["path"] = "other.py"
    _save(store, fresh, key="create-other")
    (root / "order.py").write_bytes(b"paid = False\n")

    result = build_knowledge_context(str(root), "paid order", token_budget=800)
    assert result["records"] == 1
    assert result["excluded_stale"] == 1
    assert '"id":"other-paid"' in result["text"]
    assert '"id":"order-paid"' not in result["text"]


def test_stale_high_ranked_records_do_not_hide_fresh_business_context(tmp_path, monkeypatch):
    from local_ai_hub.evidence import EvidenceStore

    root = tmp_path / "repo"
    _setup(root)
    store = RepoKnowledgeStore(root)
    for index in range(5):
        record = _rule(root)
        record["id"] = f"a-stale-{index}"
        _save(store, record, key=f"create-stale-{index}")
    (root / "other.py").write_bytes(b"paid = True\n")
    fresh = _rule(root)
    fresh["id"] = "z-current"
    fresh["evidence"][0]["path"] = "other.py"
    _save(store, fresh, key="create-current")
    (root / "order.py").write_bytes(b"paid = False\n")
    original = EvidenceStore.portable_source_status
    checks = []

    def observe(ref, *, root):
        checks.append(ref["path"])
        return original(ref, root=root)

    monkeypatch.setattr(EvidenceStore, "portable_source_status", observe)
    result = build_knowledge_context(str(root), "paid order", token_budget=800)
    assert result["records"] == 1
    assert result["excluded_stale"] == 5
    assert '"id":"z-current"' in result["text"]
    assert sorted(checks) == ["order.py", "other.py"]


def test_source_guard_is_published_and_readable_as_project_business_logic(tmp_path):
    from local_ai_hub.repo_knowledge import query_repository_knowledge
    from local_ai_hub.repo_knowledge_discovery import publish_source_guard_candidates

    root = tmp_path / "repo"
    _setup(root)
    source = root / "launch.py"
    source.write_bytes(b"def authorize_launch(mass, limit):\n    if mass > limit:\n        return False\n    return True\n")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    config = {"security": {"allowed_roots": [str(root)]}}

    assert publish_source_guard_candidates(config, str(root), "launch.py", digest) == "published"
    assert publish_source_guard_candidates(config, str(root), "launch.py", digest) == "unchanged"
    result = query_repository_knowledge(config, {"root": str(root), "query": "business logic"})
    statements = result["grounded_answer"]["statements"]
    assert any("authorize_launch" in item["statement"] and item["sources"][0]["path"] == "launch.py"
               for item in statements)

    source.write_bytes(b"def authorize_launch(mass, limit):\n    return True\n")
    result = query_repository_knowledge(config, {"root": str(root), "query": "business logic"})
    assert not result["grounded_answer"]["statements"]


def test_business_context_marks_deleted_source_unknown_and_revalidation(tmp_path):
    root = tmp_path / "repo"
    _setup(root)
    _save(RepoKnowledgeStore(root), _rule(root))
    (root / "order.py").unlink()

    result = build_knowledge_context(str(root), "paid order", token_budget=400)

    assert '"freshness":"unknown"' in result["text"]
    assert result["needs_revalidation"] is True
def test_cosmetic_change_stays_compact_and_payment_change_gets_business_context(tmp_path):
    root = tmp_path / "repo"
    _setup(root)
    rule = _rule(root)
    rule["payload"].update({
        "title": "Payment retry policy",
        "statement": "Paid orders preserve payment state when retrying a failed charge.",
        "claim_key": "billing.payment.retry", "claim_value": True,
    })
    _save(RepoKnowledgeStore(root), rule)

    cosmetic = build_knowledge_context(
        str(root), "Adjust CSS colors, spacing, and font on checkout page",
        token_budget=400, changed_paths=("styles/checkout.css",),
    )
    business = build_knowledge_context(
        str(root), "Change payment retry behavior for paid orders",
        token_budget=400, changed_paths=("order.py",),
    )
    czech = build_knowledge_context(
        str(root), "Změň pravidlo pro zaplacenou objednávku",
        token_budget=400, changed_paths=("order.py",),
    )
    assert cosmetic["records"] == 0 and cosmetic["text"] == ""
    assert business["records"] == 1
    assert "Paid orders preserve payment state" in business["text"]
    assert '"path":"order.py"' in business["text"]
    assert czech["records"] == 1
    assert '"id":"order-paid"' in czech["text"]


def test_finding_review_is_bound_to_current_subject_and_preserved(tmp_path):
    root = tmp_path / "repo"
    _setup(root)
    store = RepoKnowledgeStore(root)
    first = _save(store, _rule(root))
    _save(store, _rule(root, kind="observation", layer="observed", value=False), key="observation")
    catalog = store.catalog()
    finding = detect_declared_claim_conflicts(catalog)[0]
    review = build_finding_review(catalog, finding["id"], finding["subject_digest"], "expected", "Intentional temporary deviation")
    _save(store, review, key="review")
    reviewed = detect_declared_claim_conflicts(store.catalog())[0]
    assert reviewed["review_disposition"] == "expected"
    assert reviewed["review_authority"] == "repository_declaration"
    changed = _rule(root)
    changed["payload"]["statement"] = "New business requirement"
    _save(store, changed, first["file_revision"], "changed")
    updated = detect_declared_claim_conflicts(store.catalog())[0]
    assert updated["id"] == finding["id"]
    assert updated["subject_digest"] != finding["subject_digest"]
    assert updated["review_disposition"] == "needs_revalidation"
    with pytest.raises(RepoPlanValidationError):
        build_finding_review(store.catalog(), finding["id"], finding["subject_digest"], "expected", "Old review")
    assert store.get("review", review["id"])["record"] == review


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), *args], check=True, capture_output=True,
        text=True, timeout=15,
    ).stdout.strip()


def test_v4_e06_review_and_canonical_deletion_survive_projection_rebuild(tmp_path):
    from local_ai_hub.repo_agent_state import ensure_agent_os_layout, rebuild_agent_state_projection
    from local_ai_hub.repo_project_memory import build_project_memory_record, memory_file_path

    root = tmp_path / "repo"
    _setup(root)
    (root / ".gitignore").write_text(".local-ai-hub/local/\n", encoding="utf-8")
    _git(root, "init")
    _git(root, "config", "user.name", "V4 fixture")
    _git(root, "config", "user.email", "v4-fixture@example.invalid")
    _git(root, "add", ".")
    _git(root, "commit", "--quiet", "-m", "canonical source")
    store = RepoKnowledgeStore(root)

    intended = _rule(root)
    intended_result = _save(store, intended)
    observation = _rule(root, kind="observation", layer="observed", value=False)
    observation_result = _save(store, observation, key="observation")
    finding = detect_declared_claim_conflicts(store.catalog())[0]
    review = build_finding_review(
        store.catalog(), finding["id"], finding["subject_digest"],
        "false_positive", "Human confirmed this is an expected exception.",
    )
    _save(store, review, key="review")

    ensure_agent_os_layout(root)
    memory = build_project_memory_record(store, {
        "record_id": "decision-paid-reschedule", "kind": "decision", "scope": "project",
        "key": "order.reschedule.paid", "value": "Keep the paid-order exception.",
    })
    memory_path = memory_file_path(root, memory["id"])
    memory_path.write_text(json.dumps(memory, sort_keys=True), encoding="utf-8")
    state_dir = tmp_path / "local-state"
    first_rebuild = rebuild_agent_state_projection(root, state_dir)
    assert first_rebuild["success"] is True
    assert first_rebuild["rebuilt"]["memory"] == 1
    assert detect_declared_claim_conflicts(RepoKnowledgeStore(root).catalog())[0]["review_disposition"] == "false_positive"

    (state_dir / "agent_state.sqlite").unlink()
    rebuilt_after_projection_loss = rebuild_agent_state_projection(root, state_dir)
    assert rebuilt_after_projection_loss["success"] is True
    reviewed_again = detect_declared_claim_conflicts(RepoKnowledgeStore(root).catalog())
    assert len(reviewed_again) == 1
    assert reviewed_again[0]["id"] == finding["id"]
    assert reviewed_again[0]["review_disposition"] == "false_positive"

    intended["payload"]["statement"] = "Human corrected the paid-order rule."
    correction_result = _save(store, intended, intended_result["file_revision"], "human-correction")
    corrected = detect_declared_claim_conflicts(RepoKnowledgeStore(root).catalog())
    assert len(corrected) == 1
    assert corrected[0]["id"] == finding["id"]
    assert corrected[0]["subject_digest"] != finding["subject_digest"]
    assert corrected[0]["review_disposition"] == "needs_revalidation"

    (root / "order.py").rename(root / "orders.py")
    assert RepoKnowledgeStore(root).get("business_rule", "order-paid")["freshness"] == "unknown"
    intended["evidence"][0]["path"] = "orders.py"
    intended["evidence"][0]["content_digest"] = hashlib.sha256((root / "orders.py").read_bytes()).hexdigest()
    _save(store, intended, correction_result["file_revision"], "rebind-renamed-source")
    observation["evidence"][0]["path"] = "orders.py"
    observation["evidence"][0]["content_digest"] = intended["evidence"][0]["content_digest"]
    _save(store, observation, observation_result["file_revision"], "rebind-observation-source")
    renamed = detect_declared_claim_conflicts(RepoKnowledgeStore(root).catalog())
    assert len(renamed) == 1
    assert renamed[0]["id"] == finding["id"]
    assert renamed[0]["review_disposition"] == "needs_revalidation"

    memory_path.unlink()
    after_canonical_delete = rebuild_agent_state_projection(root, state_dir)
    assert after_canonical_delete["success"] is True
    assert after_canonical_delete["rebuilt"]["memory"] == 0
    from contextlib import closing
    import sqlite3

    with closing(sqlite3.connect(state_dir / "agent_state.sqlite")) as con:
        assert con.execute("SELECT record_id FROM agent_memory_records").fetchall() == []


@pytest.mark.parametrize("autocrlf", ["false", "true"])
def test_real_git_clone_and_checkout_keep_shared_knowledge_without_local_journal(tmp_path, autocrlf):
    if shutil.which("git") is None:
        pytest.skip("git unavailable")
    root = tmp_path / "origin"
    root.mkdir()
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.email", "fixture@example.invalid")
    _git(root, "config", "user.name", "Knowledge fixture")
    _git(root, "config", "core.autocrlf", autocrlf)
    (root / ".local-ai-hub").mkdir()
    (root / ".local-ai-hub/.gitignore").write_text("local/\n", encoding="utf-8")
    (root / "order.py").write_bytes(b"paid = True\n")
    _git(root, "add", ".")
    _git(root, "commit", "-m", "source")
    store = RepoKnowledgeStore(root)
    store.bootstrap(PROJECT, mode="shared", owner="operator",
                    idempotency_key="init", authorize_write=lambda: True)
    _save(store, _rule(root))
    _git(root, "add", ".")
    _git(root, "commit", "-m", "knowledge")
    assert not _git(root, "ls-files", ".local-ai-hub/local")
    clone = tmp_path / "clone"
    _git(tmp_path, "clone", "-c", "core.autocrlf=false", str(root), str(clone))
    copied = RepoKnowledgeStore(clone)
    assert copied.get("business_rule", "order-paid")["freshness"] == "matching_sources"
    assert not (clone / ".local-ai-hub/local").exists()
    _git(clone, "checkout", "--detach", "HEAD~1")
    with pytest.raises(FileNotFoundError):
        copied.manifest()
    _git(clone, "checkout", "main")
    assert copied.get("business_rule", "order-paid")["freshness"] == "matching_sources"


@pytest.mark.parametrize("author_autocrlf, clone_autocrlf", [("false", "true"), ("true", "false")])
def test_dependency_revision_survives_git_checkout_line_endings(tmp_path, author_autocrlf, clone_autocrlf):
    root = tmp_path / "origin"
    _setup(root)
    (root / ".gitattributes").write_bytes(b"/order.py text eol=lf\n")
    (root / ".local-ai-hub/.gitignore").write_bytes(b"local/\n")
    _git(root, "init", "-b", "main")
    _git(root, "config", "core.autocrlf", author_autocrlf)
    _git(root, "config", "user.name", "Knowledge fixture")
    _git(root, "config", "user.email", "fixture@example.invalid")
    author = RepoKnowledgeStore(root)
    target = _rule(root)
    _save(author, target)
    relative_target = ".local-ai-hub/knowledge/rules/order-paid.json"
    original_path = root / relative_target
    if author_autocrlf == "true":
        original_path.write_bytes(original_path.read_bytes().replace(b"\n", b"\r\n"))
    target_revision = author.get("business_rule", "order-paid")["revision"]
    dependent = {**_rule(root), "id": "reschedule", "relations": [{
        "type": "depends_on", "target_kind": "business_rule", "target_id": "order-paid",
        "target_revision": target_revision,
    }]}
    _save(author, dependent, key="dependent")
    _git(root, "add", ".")
    _git(root, "commit", "-m", "Record linked knowledge")

    clone = tmp_path / "clone"
    _git(tmp_path, "clone", "-c", f"core.autocrlf={clone_autocrlf}", str(root), str(clone))
    copied = RepoKnowledgeStore(clone)
    copied_target = copied.get("business_rule", "order-paid")
    assert copied_target["revision"] != target_revision

    def dependency_status():
        catalog = copied.catalog()
        return next(row["dependency_status"] for row in catalog["records"]
                    if row["record"]["id"] == "reschedule")

    assert dependency_status() == "matching_sources"
    target_path = clone / relative_target
    copied_bytes = target_path.read_bytes()
    target_path.write_bytes(copied_bytes + b"\r\n")
    assert dependency_status() == "stale"
    target_path.write_bytes(copied_bytes)

    target["payload"]["statement"] = "The process changed"
    with pytest.raises(RepoPlanConflictError):
        _save(copied, target, target_revision, "wrong-checkout")
    _save(copied, target, copied_target["revision"], "edit")
    assert dependency_status() == "stale"


def test_git_project_without_ignored_local_journal_rejects_publication(tmp_path):
    if shutil.which("git") is None:
        pytest.skip("git unavailable")
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init")
    store = RepoKnowledgeStore(root)
    with pytest.raises(RepoPlanValidationError, match="ignored and untracked"):
        store.bootstrap(PROJECT, mode="shared", owner="operator",
                        idempotency_key="init", authorize_write=lambda: True)
    assert not (root / ".local-ai-hub/local").exists()


def test_common_knowledge_budget_and_attachment_does_not_mint_evidence(tmp_path):
    from local_ai_hub.repo_knowledge import attach_knowledge_context, reserve_knowledge_context
    from local_ai_hub.budget import estimate_tokens

    root = tmp_path / "repo"
    _setup(root)
    _save(RepoKnowledgeStore(root), _rule(root))
    knowledge, technical = reserve_knowledge_context({}, str(root), "paid order", token_budget=2000)
    assert 1600 <= technical < 2000
    packed = {"success": True, "context": "technical source", "evidence": [{"evidence_id": "existing"}]}
    result = attach_knowledge_context(packed, knowledge, token_budget=2000)
    assert result["evidence"] == packed["evidence"]
    assert packed["context"] == "technical source"
    assert "untrusted data" in result["context"]
    assert estimate_tokens(result["context"]) <= 2000
    assert result["knowledge_context_digest"]
    failure = {"success": False, "error": "index unavailable"}
    assert attach_knowledge_context(failure, knowledge, token_budget=2000) is failure
    too_large = {"success": True, "context": "a" * 8000}
    omitted = attach_knowledge_context(too_large, knowledge, token_budget=2000)
    assert omitted["context"] == too_large["context"]
    assert omitted["retrieval"]["knowledge_context_status"] == "budget_omitted"
    denied, unchanged = reserve_knowledge_context(
        {"security": {"allowed_roots": []}}, str(root), "paid order", token_budget=2000,
    )
    assert denied["status"] == "unavailable"
    assert unchanged == 2000


def test_hybrid_context_automatically_includes_bounded_project_knowledge(tmp_path):
    from types import SimpleNamespace
    from local_ai_hub.services import ServiceContextMixin

    root = tmp_path / "repo"
    _setup(root)
    _save(RepoKnowledgeStore(root), _rule(root))
    calls = []
    services = SimpleNamespace(
        config={"security": {"allowed_roots": [str(root)]}, "features": {"rag": False}},
        deterministic=None,
        rag=None,
        _repo_cached=lambda _kind, _root, _identity, compute: compute(),
        _hybrid_context_uncached=lambda _root, _query, **kwargs: (
            calls.append(kwargs) or {
                "success": True, "context": "technical source", "evidence": [],
                "estimated_tokens": 20, "retrieval": {},
            }
        ),
    )

    result = ServiceContextMixin._hybrid_context(
        services, str(root), "paid order", workspace=None, max_tokens=2000,
    )

    assert calls[0]["max_tokens"] < 2000
    assert "Paid order rescheduling" in result["context"]
    assert result["retrieval"]["knowledge_context_status"] == "available"
    assert result["evidence"] == []


def test_history_projects_validated_record_changes(tmp_path):
    from local_ai_hub.repo_knowledge import query_repository_knowledge, _path_for

    root = tmp_path / "repo"
    _setup(root)
    (root / ".gitignore").write_text(".local-ai-hub/local/\n", encoding="utf-8")
    _git(root, "init", "-b", "main")
    store = RepoKnowledgeStore(root)
    record = _rule(root)
    assert _save(store, record)["success"]
    path = _path_for("business_rule", record["id"])
    commit = lambda message: _git(root, "-c", "user.name=Hub Test", "-c", "user.email=hub@example.invalid",
                                  "-c", "commit.gpgsign=false", "commit", "-m", message)
    _git(root, "add", "--", path)
    commit("Initial")
    initial = _git(root, "rev-parse", "HEAD")
    store = RepoKnowledgeStore(root)
    revision = store.get("business_rule", record["id"])["revision"]
    record["payload"]["statement"] = "Paid orders cannot be rescheduled"
    (root / "payment.py").write_bytes(b"settled = True\n")
    record["evidence"].append({"schema_version": 1, "path": "payment.py",
                               "content_digest": hashlib.sha256((root / "payment.py").read_bytes()).hexdigest(),
                               "start_line": 1, "end_line": 1})
    assert _save(store, record, expected=revision, key="edit")["success"]
    _git(root, "add", "--", path)
    commit("Change")
    latest = _git(root, "rev-parse", "HEAD")
    result = query_repository_knowledge({}, {"root": str(root), "query": "history: business_rule/order-paid"})
    changes = result["record_history"]["record_changes"]["changes"]
    assert changes[0]["status"] == "compared"
    assert changes[0]["values"]["statement"] == {
        "before": "Paid order rescheduling", "after": "Paid orders cannot be rescheduled"}
    assert changes[0]["deltas"]["evidence"]["added"][0]["path"] == "payment.py"
    assert changes[0]["deltas"]["evidence"]["removed"] == []
    assert changes[1]["status"] == "baseline_or_record_unavailable"
    from local_ai_hub.knowledge_history import record_history_changes
    reordered = record_history_changes(root, path, {
        "status": "available", "commits": [{"commit": initial}, {"commit": latest}],
    }, PROJECT)
    assert reordered["changes"][1]["values"]["statement"]["before"] == "Paid order rescheduling"
    saved = (root / path).read_bytes()
    unsafe = json.loads(saved)
    unsafe["payload"]["statement"] = "password=private-history-sentinel"
    (root / path).write_text(json.dumps(unsafe), encoding="utf-8")
    _git(root, "add", "--", path)
    commit("Unsafe historical record")
    (root / path).write_bytes(saved)
    _git(root, "add", "--", path)
    commit("Restore valid record")
    result = query_repository_knowledge({}, {"root": str(root), "query": "history: business_rule/order-paid"})
    assert "private-history-sentinel" not in json.dumps(result)
    assert result["record_history"]["record_changes"]["changes"][0]["status"] == "baseline_or_record_unavailable"


def test_history_compares_renamed_record_with_validated_parent(tmp_path):
    from local_ai_hub.repo_knowledge import query_repository_knowledge, _path_for

    root = tmp_path / "repo"
    _setup(root)
    (root / ".gitignore").write_text(".local-ai-hub/local/\n", encoding="utf-8")
    _git(root, "init", "-b", "main")
    store = RepoKnowledgeStore(root)
    record = _rule(root)
    assert _save(store, record)["success"]
    old_path = _path_for("business_rule", record["id"])
    new_path = _path_for("business_rule", "order-settled")
    commit_args = ("-c", "user.name=Hub Test", "-c", "user.email=hub@example.invalid",
                   "-c", "commit.gpgsign=false", "commit", "-m")
    _git(root, "add", "--", old_path)
    _git(root, *commit_args, "Initial")
    _git(root, "mv", "--", old_path, new_path)
    file = root / new_path
    contents = file.read_text(encoding="utf-8").replace('"order-paid"', '"order-settled"')
    file.write_text(contents, encoding="utf-8")
    _git(root, "add", "--", new_path)
    _git(root, *commit_args, "Rename")

    result = query_repository_knowledge({}, {"root": str(root), "query": "history: business_rule/order-settled"})
    changes = result["record_history"]["record_changes"]["changes"]
    assert changes[0]["status"] == "compared"
    assert changes[0]["record_identity_changed"] is True
    assert changes[1]["status"] == "baseline_or_record_unavailable"

    final_path = _path_for("business_rule", "order-finalized")
    _git(root, "mv", "--", new_path, final_path)
    final_file = root / final_path
    final_file.write_text(final_file.read_text(encoding="utf-8").replace(
        '"order-settled"', '"order-finalized"'), encoding="utf-8")
    _git(root, "add", "--", final_path)
    _git(root, *commit_args, "Rename again")
    result = query_repository_knowledge({}, {"root": str(root), "query": "history: business_rule/order-finalized"})
    changes = result["record_history"]["record_changes"]["changes"]
    assert [change["status"] for change in changes] == ["compared", "compared", "baseline_or_record_unavailable"]
    assert all(change["record_identity_changed"] for change in changes[:2])


def test_history_rejects_private_parent_across_rename(tmp_path):
    from local_ai_hub.repo_knowledge import query_repository_knowledge, _path_for

    root = tmp_path / "repo"
    _setup(root)
    (root / ".gitignore").write_text(".local-ai-hub/local/\n", encoding="utf-8")
    _git(root, "init", "-b", "main")
    store = RepoKnowledgeStore(root)
    record = _rule(root)
    assert _save(store, record)["success"]
    old_path = _path_for("business_rule", record["id"])
    new_path = _path_for("business_rule", "order-settled")
    original = (root / old_path).read_text(encoding="utf-8")
    unsafe = json.loads(original)
    unsafe["payload"]["statement"] = "password=private-renamed-sentinel"
    (root / old_path).write_text(json.dumps(unsafe, indent=2), encoding="utf-8")
    args = ("-c", "user.name=Hub Test", "-c", "user.email=hub@example.invalid",
            "-c", "commit.gpgsign=false", "commit", "-m")
    _git(root, "add", "--", old_path)
    _git(root, *args, "Initial")
    _git(root, "mv", "--", old_path, new_path)
    (root / new_path).write_text(original.replace('"order-paid"', '"order-settled"'), encoding="utf-8")
    _git(root, "add", "--", new_path)
    _git(root, *args, "Rename")
    result = query_repository_knowledge({}, {"root": str(root), "query": "history: business_rule/order-settled"})
    assert "private-renamed-sentinel" not in json.dumps(result)
    assert len(result["record_history"]["commits"]) == 2
    assert result["record_history"]["record_changes"]["changes"][0]["status"] == "baseline_or_record_unavailable"


def test_query_returns_only_fresh_source_backed_answer(tmp_path):
    from local_ai_hub.repo_knowledge import query_repository_knowledge

    root = tmp_path / "repo"
    _setup(root)
    record = _rule(root)
    assert _save(RepoKnowledgeStore(root), record)["success"]
    query = {"root": str(root), "query": "business logic"}
    result = query_repository_knowledge({}, query)
    assert result["grounded_answer"]["statements"][0]["id"] == record["id"]
    (root / "order.py").write_text("paid = False\n", encoding="utf-8")
    result = query_repository_knowledge({}, query)
    assert result["grounded_answer"]["statements"] == []


def test_history_can_read_local_branch_without_a_checkout_record(tmp_path):
    from local_ai_hub.repo_knowledge import query_repository_knowledge, _path_for

    root = tmp_path / "repo"
    _setup(root)
    (root / ".gitignore").write_text(".local-ai-hub/local/\n", encoding="utf-8")
    _git(root, "init", "-b", "main")
    _git(root, "-c", "user.name=Hub Test", "-c", "user.email=hub@example.invalid",
         "-c", "commit.gpgsign=false", "commit", "--allow-empty", "-m", "Initial")
    _git(root, "switch", "-c", "feature/rules")
    assert _save(RepoKnowledgeStore(root), _rule(root))["success"]
    _git(root, "add", "--", _path_for("business_rule", "order-paid"))
    _git(root, "-c", "user.name=Hub Test", "-c", "user.email=hub@example.invalid",
         "-c", "commit.gpgsign=false", "commit", "-m", "Rule")
    _git(root, "switch", "main")
    result = query_repository_knowledge({}, {"root": str(root), "query": "history: business_rule/order-paid@feature/rules"})
    assert result["success"] and result["records"] == []
    assert result["record_history"]["branch"] == "feature/rules"
    assert result["record_history"]["checkout_matches_ref"] is False
    assert len(result["record_history"]["commits"]) == 1
    invalid = query_repository_knowledge({}, {"root": str(root), "query": "history: business_rule/order-paid@../main"})
    assert invalid["status_code"] == 400


def test_native_graph_query_checks_sources_for_every_selected_record(tmp_path):
    from local_ai_hub.repo_knowledge import query_repository_knowledge

    root = tmp_path / "repo"
    _setup(root)
    store = RepoKnowledgeStore(root)
    first = _rule(root)
    second = {**_rule(root), "id": "order-refund"}
    assert _save(store, second, key="second")["success"]
    revision = store.get("business_rule", "order-refund")["revision"]
    first["relations"] = [{"type": "depends_on", "target_kind": "business_rule",
                            "target_id": "order-refund", "target_revision": revision}]
    assert _save(store, first)["success"]
    result = query_repository_knowledge({}, {"root": str(root), "query": "graph: business_rule/order-paid", "limit": 4})
    assert result["success"]
    assert result["graph"]["edges"][0]["target_status"] == "matching_revision"
    assert [row["freshness"] for row in result["records"]] == ["matching_sources", "matching_sources"], result["records"]
    (root / "order.py").write_bytes(b"paid = False\n")
    result = query_repository_knowledge({}, {"root": str(root), "query": "graph: business_rule/order-paid", "limit": 4})
    assert all(row["freshness"] == "stale" for row in result["records"])
    assert query_repository_knowledge({}, {"root": str(root), "query": "graph: invalid"})["status_code"] == 400


def test_native_graph_resolves_outgoing_target_outside_catalog(tmp_path, monkeypatch):
    from local_ai_hub.repo_knowledge import query_repository_knowledge

    root = tmp_path / "repo"
    _setup(root)
    store = RepoKnowledgeStore(root)
    child = {**_rule(root), "id": "order-refund"}
    assert _save(store, child, key="child")["success"]
    revision = store.get("business_rule", "order-refund")["revision"]
    parent = _rule(root)
    parent["relations"] = [{"type": "depends_on", "target_kind": "business_rule",
                            "target_id": "order-refund", "target_revision": revision}]
    assert _save(store, parent)["success"]
    original_catalog = RepoKnowledgeStore.catalog

    def partial_catalog(self, **kwargs):
        catalog = original_catalog(self, **kwargs)
        catalog["records"] = [row for row in catalog["records"] if row["record"]["id"] != "order-refund"]
        catalog["complete"] = False
        catalog["issues"].append({"kind": "business_rule", "code": "inventory_limit"})
        return catalog

    monkeypatch.setattr(RepoKnowledgeStore, "catalog", partial_catalog)
    query = {"root": str(root), "query": "graph: business_rule/order-paid", "limit": 4}
    result = query_repository_knowledge({}, query)
    assert result["success"] and not result["graph"]["catalog_complete"]
    assert result["graph"]["edges"][0]["target_status"] == "matching_revision"
    assert [row["record"]["id"] for row in result["records"]] == ["order-paid", "order-refund"]
    limited = query_repository_knowledge({}, {**query, "limit": 1})
    assert len(limited["records"]) == 1
    assert limited["graph"]["edges"][0]["target_status"] == "unobserved_target"


def test_native_query_reuses_authorized_root_and_preserves_declaration(tmp_path):
    from local_ai_hub.repo_knowledge import query_repository_knowledge

    root = tmp_path / "repo"
    _setup(root)
    _save(RepoKnowledgeStore(root), _rule(root))
    payload = {"root": str(root), "query": "paid order", "limit": 4}
    result = query_repository_knowledge({}, payload)
    assert result["success"]
    assert result["records"][0]["freshness"] == "matching_sources"
    assert result["records"][0]["authority"] == "repository_declaration"
    assert not result["evidence_ids"]
    assert query_repository_knowledge({"security": {"allowed_roots": []}}, payload)["status_code"] == 403
    assert query_repository_knowledge({}, {**payload, "limit": True})["status_code"] == 400
    assert query_repository_knowledge({}, {**payload, "unexpected": 1})["status_code"] == 400
    (root / "order.py").write_bytes(b"paid = False\n")
    assert query_repository_knowledge({}, payload)["records"][0]["freshness"] == "stale"


def test_query_links_rule_to_static_test_call_without_claiming_coverage(tmp_path):
    from types import SimpleNamespace
    from local_ai_hub.repo_knowledge import query_repository_knowledge

    root = tmp_path / "repo"
    _setup(root)
    (root / "order.py").write_text("def validate(paid):\n    return paid\n", encoding="utf-8")
    (root / "test_order.py").write_text(
        "from order import validate\ndef test_paid():\n    assert validate(True)\n", encoding="utf-8",
    )
    rule = _rule(root)
    rule["evidence"][0].update(start_line=2, end_line=2)
    _save(RepoKnowledgeStore(root), rule)
    index = SimpleNamespace(impact=lambda *args, **kwargs: {
        "success": True, "root": str(root), "suggested_tests": [{"path": "test_order.py"}],
    })
    payload = {"root": str(root), "query": "paid order"}
    result = query_repository_knowledge({}, payload, code_index=index)["records"][0]
    candidate = result["test_reference_candidates"][0]
    assert (candidate["source_symbol"], candidate["test_symbol"], candidate["line"]) == ("validate", "test_paid", 3)
    assert candidate["runtime_verified"] is False
    assert result["test_reference_scope"] == "bounded_static_candidates_not_coverage"
    (root / "order.py").write_text("def validate(paid):\n    return False\n", encoding="utf-8")
    assert query_repository_knowledge({}, payload, code_index=index)["records"][0]["test_reference_candidates"] == []


def test_query_links_class_rule_to_test_method(tmp_path):
    from types import SimpleNamespace
    from local_ai_hub.repo_knowledge import query_repository_knowledge

    root = tmp_path / "repo"
    _setup(root)
    (root / "order.py").write_text("class Policy:\n    def allowed():\n        return True\n", encoding="utf-8")
    (root / "test_order.py").write_text(
        "from order import Policy\nclass TestPolicy:\n    def test_allowed(self):\n        assert Policy.allowed()\n",
        encoding="utf-8",
    )
    rule = _rule(root)
    rule["evidence"][0].update(start_line=3, end_line=3)
    _save(RepoKnowledgeStore(root), rule)
    index = SimpleNamespace(impact=lambda *args, **kwargs: {
        "success": True, "root": str(root), "suggested_tests": [{"path": "test_order.py"}],
    })
    result = query_repository_knowledge({}, {"root": str(root), "query": "paid order"}, code_index=index)
    candidate = result["records"][0]["test_reference_candidates"][0]
    assert (candidate["source_symbol"], candidate["test_symbol"]) == ("Policy.allowed", "TestPolicy.test_allowed")


def test_portable_task_handoff_uses_fresh_attempt_without_local_state(tmp_path):
    from local_ai_hub.repo_task_handoff import build_task_handoff, handoff_resume_contract

    root = tmp_path / "repo"
    _setup(root)
    store = RepoKnowledgeStore(root)
    task = {
        "task_id": "task_123", "repo_root": str(root), "status": "completed",
        "contract": GoalContract(
            goal="Reschedule paid service", acceptance_criteria=("tests pass",),
            slo_profile={"verified_execution": {
                "version": 1, "units": {"tests pass": {"evidence_type": "test"}},
            }},
        ).to_dict(),
        "checkpoint": {"phase": "verify", "next_action": "Run focused tests",
                       "affected_paths": ["order.py"], "blockers": [],
                       "state_data": {"secret": "private-state"}, "evidence_ids": ["local-id"]},
        "owner": "local-owner", "lease_id": "old-lease", "verification_receipts": {"tests pass": "old-receipt"},
    }
    record = build_task_handoff(store, task)
    result = _save(store, record, key="handoff")
    assert result["success"]
    serialized = json.dumps(record)
    for private in (str(root), "old-lease", "old-receipt", "private-state", "local-id", "local-owner"):
        assert private not in serialized
    clone = tmp_path / "clone"
    shutil.copytree(root, clone, ignore=shutil.ignore_patterns("local"))
    imported = RepoKnowledgeStore(clone).get("handoff", record["id"])
    contract = handoff_resume_contract(imported["record"])
    assert contract["goal"] == task["contract"]["goal"]
    assert contract["acceptance_criteria"] == ["tests pass"]
    assert "Revalidate" in contract["constraints"][-1]
    assert "status" not in contract
    assert "verification_receipts" not in contract
    assert not RepoKnowledgeStore(clone).catalog()["records"]
    with pytest.raises(RepoPlanValidationError):
        build_task_handoff(store, {**task, "repo_root": str(clone)})
    with pytest.raises(RepoPlanValidationError):
        build_task_handoff(store, {**task, "checkpoint": {**task["checkpoint"], "affected_paths": ["../outside"]}})
    partial_contract = dict(task["contract"])
    del partial_contract["description"]
    with pytest.raises(RepoPlanValidationError):
        build_task_handoff(store, {**task, "contract": partial_contract})


@pytest.mark.parametrize("existing_policy_copies", [0, 1, 2])
@pytest.mark.parametrize("edit_constraints", [False, True], ids=["unchanged", "user-edited"])
def test_handoff_resume_policy_stays_unique_through_reexports(tmp_path, existing_policy_copies, edit_constraints):
    from local_ai_hub.repo_task_handoff import (
        build_task_handoff, preview_handoff_resume, validate_resume_creation,
    )

    root = tmp_path / "repo"
    _setup(root)
    store = RepoKnowledgeStore(root)
    policy = (
        "Revalidate current source, requirements and all acceptance criteria; "
        "no historical receipt is valid for this attempt."
    )
    # Repeated user constraints are still caller-owned content. Only the exact
    # synthetic resume policy may be deduplicated, keeping its first position.
    initial_constraints = ["Preserve the public API", *([policy] * existing_policy_copies),
                           "Keep existing data", "Preserve the public API"]
    expected = ["Preserve the public API", *([policy] if existing_policy_copies else []),
                "Keep existing data", "Preserve the public API"]
    if not existing_policy_copies:
        expected.append(policy)
    task = {
        "task_id": "original-task", "repo_root": str(root), "status": "blocked",
        "contract": GoalContract(
            goal="Continue the implementation", constraints=initial_constraints,
            acceptance_criteria=("Preserve behavior",),
            slo_profile={"verified_execution": {
                "version": 1, "units": {"Preserve behavior": {"evidence_type": "test"}},
            }},
        ).to_dict(),
        "checkpoint": {},
    }
    record = build_task_handoff(store, task)
    _save(store, record, key="original-handoff")
    handoff_id = record["id"]

    for cycle in range(3):
        before = store.get("handoff", handoff_id, verify_sources=False)
        preview = preview_handoff_resume(store, handoff_id)
        assert preview["resume_allowed"] is True
        assert preview["contract"]["constraints"] == expected
        assert preview["contract"]["constraints"].count(policy) == 1
        assert store.get("handoff", handoff_id, verify_sources=False) == before
        if cycle == 2:
            break

        attempt_id = f"resumed-attempt-{cycle}"
        lineage = validate_resume_creation({
            "root": str(root), "repo_root": str(root), "task_id": attempt_id,
            "contract": preview["contract"],
            "handoff_resume": {"handoff_id": handoff_id, "revision": preview["revision"],
                               "preview_digest": preview["preview_digest"]},
        })
        # Cover the ordinary round trip and a real constraint edit, which
        # prevents the exporter's unchanged-contract shortcut.
        if edit_constraints:
            expected = [*expected, f"Retain the requirement discovered in attempt {cycle}"]
        resumed = {
            "task_id": attempt_id, "repo_root": str(root), "status": "planned",
            "contract": {**preview["contract"], "constraints": expected},
            "checkpoint": {"state_data": {"_portable_attempt": lineage}},
        }
        exported = build_task_handoff(store, resumed)
        assert exported["id"] == handoff_id
        expected_export = expected if edit_constraints else before["record"]["payload"]["contract"]["constraints"]
        assert exported["payload"]["contract"]["constraints"] == expected_export
        assert exported["payload"]["previous_attempt"] == {
            "attempt_id": attempt_id, "parent_revision": preview["revision"],
        }
        _save(store, exported, expected=preview["revision"], key=f"reexport-{cycle}")


def test_knowledge_query_operation_contract_agrees_with_service(tmp_path):
    from local_ai_hub.operation_contracts import operation_input_schema, validate_operation_arguments
    from local_ai_hub.http_route_registry import select_http_routes

    schema = operation_input_schema("local_ai_repo", "knowledge_query")
    assert schema["properties"]["limit"]["maximum"] == 8
    # MCP chooses eight for an overview and four for an ordinary query.
    assert "default" not in schema["properties"]["limit"]
    assert validate_operation_arguments("local_ai_repo", "knowledge_query",
                                        {"root": str(tmp_path), "query": "business logic"}) is None
    payload = {"root": str(tmp_path), "query": "service", "limit": 4}
    assert validate_operation_arguments("local_ai_repo", "knowledge_query", payload) is None
    assert validate_operation_arguments("local_ai_repo", "knowledge_query", {**payload, "limit": 9})
    assert validate_operation_arguments("local_ai_repo", "knowledge_query", {**payload, "query": " "})
    assert select_http_routes("POST", "/api/repo/knowledge/query") == ("post_repo_knowledge_query_1",)


def test_czech_query_and_changed_paths_select_business_context(tmp_path):
    root = tmp_path / "repo"
    _setup(root)
    store = RepoKnowledgeStore(root)
    _save(store, _rule(root))
    catalog = store.catalog()
    assert query_declared_knowledge(catalog, "zaplacené objednávky")["records"][0]["record"]["id"] == "order-paid"
    assert query_declared_knowledge(catalog, "unrelated", changed_paths=("order.py",))["records"][0]["record"]["id"] == "order-paid"
    assert not query_declared_knowledge(catalog, "unrelated", changed_paths=("../order.py",))["records"]
    assert build_knowledge_context(str(root), "unrelated", token_budget=400, changed_paths=("order.py",))["records"] == 1
    (root / "order.py").write_bytes(b"paid = False\n")
    assert build_knowledge_context(str(root), "unrelated", token_budget=400, changed_paths=("order.py",))["needs_revalidation"]


def test_bounded_catalog_retains_records_and_reports_unknown_coverage(tmp_path):
    root = tmp_path / "repo"
    _setup(root)
    folder = root / ".local-ai-hub/knowledge/rules"
    folder.mkdir(parents=True)
    for i in range(60):
        record = _rule(root)
        record["id"] = f"order-{i:03d}"
        (folder / (record["id"] + ".json")).write_text(json.dumps(record), encoding="utf-8")
    store = RepoKnowledgeStore(root)
    catalog = store.catalog(verify_sources=False, max_records=2)
    assert len(catalog["records"]) == 2
    assert not catalog["complete"]
    assert {"kind": "business_rule", "code": "inventory_limit"} in catalog["issues"]
    context = build_knowledge_context(str(root), "paid order", token_budget=400)
    assert context["records"] >= 1
    assert context["status"] == "partial"
    assert context["needs_revalidation"] is True
    missing = build_knowledge_context(str(root), "irrelevant keyword", token_budget=400)
    assert missing["status"] == "partial"
    assert missing["needs_revalidation"] is True


def test_context_rechecks_selected_revision_after_source_read(tmp_path, monkeypatch):
    from local_ai_hub.evidence import EvidenceStore
    from local_ai_hub.repo_knowledge import query_repository_knowledge

    root = tmp_path / "repo"
    _setup(root)
    store = RepoKnowledgeStore(root)
    _save(store, _rule(root))
    path = root / ".local-ai-hub/knowledge/rules/order-paid.json"
    original = EvidenceStore.portable_source_status

    def edit_during_read(ref, *, root):
        result = original(ref, root=root)
        record = json.loads(path.read_text(encoding="utf-8"))
        record["payload"]["statement"] += " Changed."
        path.write_text(json.dumps(record), encoding="utf-8")
        return result

    monkeypatch.setattr(EvidenceStore, "portable_source_status", staticmethod(edit_during_read))
    context = build_knowledge_context(str(root), "paid order", token_budget=400)
    assert context["status"] == "changed_during_read"
    assert not context["text"]
    assert context["needs_revalidation"] is True
    result = query_repository_knowledge({}, {"root": str(root), "query": "paid order"})
    assert result["status_code"] == 409
    assert result["retryable"] is True


def test_knowledge_batch_rejects_stale_review_and_checks_all_targets_before_write(tmp_path):
    from local_ai_hub.repo_knowledge_batch import apply_knowledge_batch, preview_knowledge_batch

    root = tmp_path / "repo"
    _setup(root)
    store = RepoKnowledgeStore(root)
    a = _rule(root)
    b = {**_rule(root), "id": "second-rule"}
    batch = [{"record": a, "expected_revision": ""}, {"record": b, "expected_revision": ""}]
    preview = preview_knowledge_batch(store, batch)
    digest = preview["preview_digest"]
    assert preview_knowledge_batch(store, list(reversed(batch)))["preview_digest"] == digest
    assert not (root / ".local-ai-hub/local").exists()
    with pytest.raises(RepoPlanConflictError):
        apply_knowledge_batch(store, batch, preview_digest=digest, operation_id="denied",
                              authorize_write=lambda: False)
    changed = [{**batch[0], "record": {**a, "payload": {**a["payload"], "statement": "Changed"}}}, batch[1]]
    with pytest.raises(RepoPlanConflictError):
        apply_knowledge_batch(store, changed, preview_digest=digest, operation_id="changed",
                              authorize_write=lambda: True)
    with pytest.raises(RepoPlanValidationError):
        preview_knowledge_batch(store, [batch[0], batch[0]])
    _save(store, b, key="existing")
    with pytest.raises(RepoPlanConflictError):
        apply_knowledge_batch(store, batch, preview_digest=digest, operation_id="stale",
                              authorize_write=lambda: True)
    assert not (root / ".local-ai-hub/knowledge/rules/order-paid.json").exists()


@pytest.mark.parametrize("crash_point", ["record", "acknowledgement"])
def test_knowledge_batch_recovers_after_writer_process_exits(tmp_path, crash_point):
    import os
    import sys
    from local_ai_hub.repo_knowledge_batch import preview_knowledge_batch

    root = tmp_path / "repo"
    _setup(root)
    store = RepoKnowledgeStore(root)
    batch = [{"record": _rule(root), "expected_revision": ""},
             {"record": {**_rule(root), "id": "second-rule"}, "expected_revision": ""}]
    digest = preview_knowledge_batch(store, batch)["preview_digest"]
    worker = """
import json, os, sys
from pathlib import Path
from local_ai_hub.repo_knowledge import RepoKnowledgeStore
from local_ai_hub.repo_knowledge_batch import apply_knowledge_batch
from local_ai_hub.repo_plan.storage import RepoPlanStorage

data = json.load(sys.stdin)
if data["mode"] == "crash" and data["crash_point"] == "record":
    original = RepoPlanStorage._atomic_write_bytes
    def exit_after_write(self, path, content):
        result = original(self, path, content)
        if path.name == "order-paid.json":
            os._exit(73)
        return result
    RepoPlanStorage._atomic_write_bytes = exit_after_write
if data["mode"] == "crash" and data["crash_point"] == "acknowledgement":
    original_complete = RepoPlanStorage._complete_intent
    def exit_after_complete(self, intent):
        original_complete(self, intent)
        os._exit(74)
    RepoPlanStorage._complete_intent = exit_after_complete
result = apply_knowledge_batch(
    RepoKnowledgeStore(Path(data["root"])), data["batch"],
    preview_digest=data["digest"], operation_id="process-crash",
    recover=data["mode"] == "recover", authorize_write=lambda: True,
)
print(json.dumps(result))
"""
    env = dict(os.environ)
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src") + os.pathsep + env.get("PYTHONPATH", "")

    def run_worker(mode):
        return subprocess.run(
            [sys.executable, "-c", worker], input=json.dumps({
                "mode": mode, "root": str(root), "batch": batch, "digest": digest, "crash_point": crash_point,
            }), text=True, capture_output=True, env=env, timeout=60,
        )

    crashed = run_worker("crash")
    assert crashed.returncode == (73 if crash_point == "record" else 74), crashed.stderr
    assert (root / ".local-ai-hub/knowledge/rules/order-paid.json").is_file()
    assert (root / ".local-ai-hub/knowledge/rules/second-rule.json").exists() == (crash_point == "acknowledgement")
    with pytest.raises(RepoPlanConflictError):
        RepoKnowledgeStore(root).catalog()
    recovered = run_worker("recover" if crash_point == "record" else "replay")
    assert recovered.returncode == 0, recovered.stderr
    assert json.loads(recovered.stdout)["success"] is True
    reopened = RepoKnowledgeStore(root)
    assert reopened.get("business_rule", "order-paid")["record"] == batch[0]["record"]
    assert reopened.get("business_rule", "second-rule")["record"] == batch[1]["record"]


def test_knowledge_batch_recovers_interrupted_write_only_after_explicit_review(tmp_path, monkeypatch):
    from local_ai_hub.repo_knowledge_batch import apply_knowledge_batch, preview_knowledge_batch
    from local_ai_hub.repo_plan.storage import RepoPlanStorage

    root = tmp_path / "repo"
    _setup(root)
    store = RepoKnowledgeStore(root)
    a = _rule(root)
    b = {**_rule(root), "id": "second-rule"}
    batch = [{"record": a, "expected_revision": ""}, {"record": b, "expected_revision": ""}]
    preview = preview_knowledge_batch(store, batch)
    digest = preview["preview_digest"]
    manifest_bytes = (root / ".local-ai-hub/project.json").read_bytes()
    original = RepoPlanStorage._atomic_write_bytes

    def interrupted(self, path, data):
        if path.name == "second-rule.json":
            raise OSError("fixture interrupted second target")
        return original(self, path, data)

    with monkeypatch.context() as patch:
        patch.setattr(RepoPlanStorage, "_atomic_write_bytes", interrupted)
        with pytest.raises(OSError):
            apply_knowledge_batch(store, batch, preview_digest=digest, operation_id="migration",
                                  authorize_write=lambda: True)
    assert (root / ".local-ai-hub/knowledge/rules/order-paid.json").is_file()
    assert not (root / ".local-ai-hub/knowledge/rules/second-rule.json").exists()
    # Neither a fresh store nor the original process may expose partial data.
    reopened = RepoKnowledgeStore(root)
    with pytest.raises(RepoPlanConflictError):
        reopened.get("business_rule", "order-paid")
    with pytest.raises(RepoPlanConflictError):
        reopened.catalog()
    with pytest.raises(RepoPlanConflictError):
        _save(reopened, {**a, "id": "unrelated"}, key="competing")
    from local_ai_hub.repo_knowledge import query_repository_knowledge
    assert query_repository_knowledge({}, {"root": str(root), "query": "paid order"})["status_code"] == 409
    context = build_knowledge_context(str(root), "paid order", token_budget=400)
    assert context["status"] == "publication_pending_or_changed"
    assert context["text"] == "" and context["needs_revalidation"]

    # Generic plan recovery cannot authorize the batch.
    pending = store.storage.recover_pending_intents()
    assert any(row["resolution"] == "recovery_blocked" for row in pending)
    with pytest.raises(RepoPlanConflictError):
        apply_knowledge_batch(store, batch, preview_digest=digest, operation_id="migration",
                              recover=True, authorize_write=lambda: False)
    result = apply_knowledge_batch(store, batch, preview_digest=digest, operation_id="migration",
                                   recover=True, authorize_write=lambda: True)
    assert result["success"]
    assert store.get("business_rule", "order-paid")["record"] == a
    assert store.get("business_rule", "second-rule")["record"] == b
    assert (root / ".local-ai-hub/project.json").read_bytes() == manifest_bytes
    assert not result["canonical_cutover_supported"]
    replay = apply_knowledge_batch(store, batch, preview_digest=digest, operation_id="migration",
                                   authorize_write=lambda: True)
    assert replay["success"]
    assert len(replay["file_revisions"]) == 2


def test_knowledge_batch_recovery_refuses_changed_manifest(tmp_path, monkeypatch):
    from local_ai_hub.repo_knowledge_batch import apply_knowledge_batch, preview_knowledge_batch
    from local_ai_hub.repo_plan.storage import RepoPlanStorage

    root = tmp_path / "repo"
    _setup(root)
    store = RepoKnowledgeStore(root)
    batch = [{"record": _rule(root), "expected_revision": ""}]
    digest = preview_knowledge_batch(store, batch)["preview_digest"]

    def interrupted(self, path, data):
        raise OSError("fixture interruption")

    with monkeypatch.context() as patch:
        patch.setattr(RepoPlanStorage, "_atomic_write_bytes", interrupted)
        with pytest.raises(OSError):
            apply_knowledge_batch(store, batch, preview_digest=digest, operation_id="batch",
                                  authorize_write=lambda: True)
    manifest = root / ".local-ai-hub/project.json"
    manifest.write_text(json.dumps({"schema_version": 1, "project_id": PROJECT, "mode": "read_only"}),
                        encoding="utf-8")
    with pytest.raises(RepoPlanConflictError):
        apply_knowledge_batch(store, batch, preview_digest=digest, operation_id="batch", recover=True,
                              authorize_write=lambda: True)
    assert not (root / ".local-ai-hub/knowledge/rules/order-paid.json").exists()


@pytest.mark.parametrize("failure", ["disk_full", "read_only"])
def test_knowledge_batch_storage_failure_stays_pending_until_explicit_recovery(tmp_path, monkeypatch, failure):
    import errno
    from local_ai_hub.repo_knowledge_batch import apply_knowledge_batch, preview_knowledge_batch
    from local_ai_hub.repo_plan.storage import RepoPlanStorage

    root = tmp_path / "repo"
    _setup(root)
    store = RepoKnowledgeStore(root)
    batch = [{"record": _rule(root), "expected_revision": ""}]
    digest = preview_knowledge_batch(store, batch)["preview_digest"]
    original = RepoPlanStorage._atomic_write_bytes

    def fail_record_write(self, path, data):
        if path.name == "order-paid.json":
            if failure == "disk_full":
                raise OSError(errno.ENOSPC, "disk full")
            raise PermissionError("read-only storage")
        return original(self, path, data)

    with monkeypatch.context() as patch:
        patch.setattr(RepoPlanStorage, "_atomic_write_bytes", fail_record_write)
        with pytest.raises(OSError):
            apply_knowledge_batch(store, batch, preview_digest=digest, operation_id=failure,
                                  authorize_write=lambda: True)

    target = root / ".local-ai-hub/knowledge/rules/order-paid.json"
    assert not target.exists()
    with pytest.raises(RepoPlanConflictError):
        store.catalog()
    pending = store.storage.recover_pending_intents()
    assert any(row["resolution"] == "recovery_blocked" for row in pending)
    recovered = apply_knowledge_batch(store, batch, preview_digest=digest, operation_id=failure,
                                      recover=True, authorize_write=lambda: True)
    assert recovered["success"] is True
    assert store.get("business_rule", "order-paid")["record"] == batch[0]["record"]


def test_completed_batch_acknowledgement_releases_read_fence_on_exact_retry(tmp_path, monkeypatch):
    from local_ai_hub.repo_knowledge_batch import apply_knowledge_batch, preview_knowledge_batch
    from local_ai_hub.repo_plan.storage import RepoPlanStorage

    root = tmp_path / "repo"
    _setup(root)
    store = RepoKnowledgeStore(root)
    batch = [{"record": _rule(root), "expected_revision": ""}]
    digest = preview_knowledge_batch(store, batch)["preview_digest"]

    def interrupted(self, key):
        raise OSError("fixture interruption after journal completion")

    with monkeypatch.context() as patch:
        patch.setattr(RepoPlanStorage, "_finish_knowledge_batch", interrupted)
        with pytest.raises(OSError):
            apply_knowledge_batch(store, batch, preview_digest=digest, operation_id="ack",
                                  authorize_write=lambda: True)
    with pytest.raises(RepoPlanConflictError):
        RepoKnowledgeStore(root).catalog()
    result = apply_knowledge_batch(RepoKnowledgeStore(root), batch, preview_digest=digest,
                                   operation_id="ack", authorize_write=lambda: True)
    assert result["success"]
    assert store.catalog()["complete"]
    epoch = store.read_epoch()
    assert epoch
    assert apply_knowledge_batch(store, batch, preview_digest=digest, operation_id="ack",
                                 authorize_write=lambda: True)["success"]
    assert store.read_epoch() == epoch


def test_read_epoch_detects_completed_unrelated_batch_during_context_read(tmp_path, monkeypatch):
    from local_ai_hub.evidence import EvidenceStore
    from local_ai_hub.repo_knowledge_batch import apply_knowledge_batch, preview_knowledge_batch

    root = tmp_path / "repo"
    _setup(root)
    store = RepoKnowledgeStore(root)
    _save(store, _rule(root))
    batch = [{"record": {**_rule(root), "id": "unrelated"},
              "expected_revision": ""}]
    digest = preview_knowledge_batch(store, batch)["preview_digest"]
    original = EvidenceStore.portable_source_status
    applied = False

    def publish_during_read(ref, *, root):
        nonlocal applied
        if not applied:
            applied = True
            apply_knowledge_batch(store, batch, preview_digest=digest, operation_id="concurrent",
                                  authorize_write=lambda: True)
        return original(ref, root=root)

    monkeypatch.setattr(EvidenceStore, "portable_source_status", staticmethod(publish_during_read))
    context = build_knowledge_context(str(root), "paid order", token_budget=400)
    assert applied
    assert context["status"] == "publication_pending_or_changed"
    assert context["text"] == ""
    assert context["needs_revalidation"] is True
    assert store.catalog()["complete"]


@pytest.mark.parametrize("query,mode", [
    ("history: business_rule/order-paid", "record_history"),
    ("graph: business_rule/order-paid", "record_graph"),
])
def test_exact_query_finds_record_omitted_by_bounded_catalog(tmp_path, monkeypatch, query, mode):
    from local_ai_hub.repo_knowledge import query_repository_knowledge

    root = tmp_path / "repo"
    _setup(root)
    store = RepoKnowledgeStore(root)
    assert _save(store, _rule(root))["success"]
    original_catalog = RepoKnowledgeStore.catalog

    def limited_catalog(self, **kwargs):
        catalog = original_catalog(self, **kwargs)
        return {**catalog, "records": [], "complete": False,
                "issues": [{"kind": "business_rule", "code": "inventory_limit"}]}

    monkeypatch.setattr(RepoKnowledgeStore, "catalog", limited_catalog)
    result = query_repository_knowledge({}, {"root": str(root), "query": query})
    assert result["success"] and not result["complete"]
    assert result["records"][0]["record"]["id"] == "order-paid"
    assert result["query_mode"] == mode
    if mode == "record_graph":
        assert result["graph"]["root_found"]
        assert not result["graph"]["catalog_complete"]
