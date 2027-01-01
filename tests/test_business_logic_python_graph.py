import ast
from contextlib import closing
import hashlib
import json
import os
import sqlite3
import time
from types import SimpleNamespace

from local_ai_hub.business_logic_python_graph import project_python_graph
from local_ai_hub.business_logic_sql_graph import project_sql_graph
from local_ai_hub.business_logic_export import iter_business_logic_report
from local_ai_hub.http_routes_post import attach_project_business_logic_draft
from local_ai_hub.preprocess_card_store import path_file_card_key
from local_ai_hub.preprocess_cards import (
    PreprocessCardsMixin,
    _include_verified_source_links,
    _merge_project_source_links,
    _project_generation_prompt,
    _refresh_project_business_logic_freshness,
    _validated_project_business_logic,
)
from local_ai_hub.repo_knowledge import query_repository_knowledge


def test_project_links_share_budget_without_splitting_groups():
    def graph(prefix, sizes):
        evidence, relationships = [], []
        for index, size in enumerate(sizes):
            refs = []
            for part in range(size):
                ident = f"{prefix}{index}-{part}"
                refs.append(ident)
                evidence.append({"id": ident, "source": {"path": f"{ident}.txt", "quote": ident}})
            relationships.append({"source_entity": f"{prefix}{index}", "target_entity": "target",
                                  "statement": "direct relationship", "evidence_ids": refs})
        return {"status": "available", "evidence": evidence, "relationships": relationships}

    graphs = [("python", graph("p", [4, 4, 4])), ("sql", graph("s", [3, 3, 3]))]
    original = {"coverage": {}, "evidence": [
        {"id": "ordinary", "source": {"path": "README.md", "quote": "requirement"}}]}
    merged = _merge_project_source_links(original, graphs, 24)
    assert {item.get("retrieval_hint") for item in merged["evidence"]} >= {"direct_python_link", "direct_sql_link"}
    assert len(merged["evidence"]) <= 24
    assert merged["evidence"][-1]["id"] == "ordinary"
    groups = {}
    for item in merged["evidence"]:
        if "source_relation_id" in item:
            groups.setdefault(item["source_relation_id"], []).append(item)
    assert sorted(map(len, groups.values())) == [3, 4]
    for limit in range(1, 25):
        result = _merge_project_source_links(original, graphs, limit)
        assert len(result["evidence"]) <= limit
    assert len(_include_verified_source_links(original, graphs[0][1], 3, kind="python")["evidence"]) <= 3


def graph_store(tmp_path, sources):
    root = tmp_path / "project"
    root.mkdir()
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    con.executescript("""
        CREATE TABLE projects(root TEXT PRIMARY KEY);
        CREATE TABLE file_refs(root TEXT,path TEXT,content_hash TEXT,card_key TEXT);
        CREATE TABLE content_cards(card_key TEXT,model TEXT,card_json TEXT);
        CREATE TABLE project_business_logic_pages(root TEXT,path TEXT,input_digest TEXT,draft_json TEXT);
    """)
    con.execute("INSERT INTO projects VALUES(?)", (str(root),))
    for path, content in sources.items():
        file = root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content, encoding="utf-8")
        digest = hashlib.sha256(file.read_bytes()).hexdigest()
        key = path_file_card_key(digest, "deterministic", str(root), path)
        con.execute("INSERT INTO file_refs VALUES(?,?,?,?)", (str(root), path, digest, key))
        con.execute("INSERT INTO content_cards VALUES(?,?,?)", (key, "deterministic", "{}"))
    return root, con


def test_python_graph_rejects_same_stamp_rewrite_after_parse(tmp_path, monkeypatch):
    root, con = graph_store(tmp_path, {
        "rules.py": "def eligible(value):\n    return value > 0\n",
        "orders.py": "from rules import eligible\ndef create(value):\n    return eligible(value)\n",
    })
    source = root / "orders.py"
    original = source.read_bytes()
    replacement = original.replace(b"return eligible(value)", b"return disabled(value)")
    assert replacement != original and len(replacement) == len(original)
    parse = ast.parse

    def parse_then_replace(data, filename="<unknown>", *args, **kwargs):
        tree = parse(data, filename, *args, **kwargs)
        if filename == "orders.py":
            stamp = source.stat()
            source.write_bytes(replacement)
            os.utime(source, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
            assert source.stat().st_mtime_ns == stamp.st_mtime_ns
        return tree

    with closing(con):
        current = project_python_graph(con, str(root), deadline=time.monotonic() + 5)
        assert current["relationships"][0]["target_entity"] == "rules.py:eligible"
        with monkeypatch.context() as patch:
            patch.setattr(ast, "parse", parse_then_replace)
            changed = project_python_graph(con, str(root), deadline=time.monotonic() + 5)
        assert source.read_bytes() == replacement
        assert changed == {"status": "source_unavailable", "relationships": [], "evidence": []}


def test_python_calls_are_cited_paged_and_invalidated(tmp_path):
    root, con = graph_store(tmp_path, {
        "src/shop/__init__.py": "",
        "src/shop/rules.py": "def eligible(value):\n    return value > 0\n",
        "src/shop/orders.py": (
            "from .rules import eligible as check\n"
            "import shop.rules as rules\n"
            "def create(value):\n    return check(value)\n"
            "def validate(value):\n    return rules.eligible(value)\n"
            "def shadow(check):\n    return check(1)\n"
        ),
    })
    with closing(con):
        class Preprocessor:
            def project_business_logic_python_graph(self, requested_root):
                return project_python_graph(con, requested_root, deadline=time.monotonic() + 5)

        def query(text):
            overview = query_repository_knowledge({}, {"root": str(root), "query": text})
            return attach_project_business_logic_draft(
                str(root), text, overview, Preprocessor(), limit=1,
            )["business_logic_draft"]

        first = query("business logic python calls")
        assert query("Python volání obchodní logiky")["claim_page"] == first["claim_page"]
        assert first["claim_page"]["total"] == 2
        assert first["python_graph"]["scanned_files"] == 3
        assert all(item["source"]["content_digest"] for item in first["evidence"])
        second = query(first["next_query"])
        assert second["relationships"][0]["source_entity"] != first["relationships"][0]["source_entity"]
        assert "next_query" not in second
        (root / "src/shop/rules.py").write_text("def eligible(value):\n    return False\n", encoding="utf-8")
        assert query("business logic python calls")["status"] == "source_unavailable"


def test_python_calls_exclude_shadowed_and_ambiguous_modules(tmp_path):
    root, con = graph_store(tmp_path, {
        "src/shop/rules.py": "def eligible(value):\n    return True\n",
        "shop/rules.py": "def eligible(value):\n    return False\n",
        "src/shop/orders.py": "from shop.rules import eligible\ndef create():\n    return eligible(1)\n",
    })
    with closing(con):
        graph = project_python_graph(con, str(root), deadline=time.monotonic() + 5)
        assert graph["status"] == "available"
        assert graph["relationships"] == []
        assert project_python_graph(con, str(root), deadline=time.monotonic() - 1)["status"] == "scan_limit"
        assert project_python_graph(con, str(root / "absent"), deadline=time.monotonic() + 5)["status"] == "project_unavailable"


def test_python_calls_are_in_markdown_export(tmp_path):
    root, con = graph_store(tmp_path, {
        "shop/rules.py": "def eligible(value):\n    return value > 0\n",
        "shop/orders.py": "from .rules import eligible\ndef create(value):\n    return eligible(value)\n",
    })
    with closing(con):
        report = "".join(iter_business_logic_report(con, str(root)))
        assert "## Cross-file Python calls" in report
        assert "shop/orders.py:create" in report
        assert "shop/rules.py:eligible" in report
        assert "shop/orders.py:L1" in report


def test_python_calls_exclude_rebindings_wildcards_and_test_sources(tmp_path):
    root, con = graph_store(tmp_path, {
        "shop/rules.py": "def eligible(value):\n    return value > 0\n",
        "shop/orders.py": (
            "from .rules import eligible\n"
            "def create(value):\n    return eligible(value)\n"
            "def shadow(value):\n    eligible = value\n    return eligible(1)\n"
            "def nested(value):\n    def inner():\n        return eligible(value)\n    return inner()\n"
        ),
        "shop/wild.py": "from .rules import *\ndef create():\n    return eligible(1)\n",
        "tests/test_orders.py": "from shop.rules import eligible\ndef test_create():\n    return eligible(1)\n",
    })
    with closing(con):
        graph = project_python_graph(con, str(root), deadline=time.monotonic() + 5)
        assert graph["status"] == "available"
        assert graph["scanned_files"] == 3
        assert graph["unparsed_files"] == 1  # wildcard-import module was skipped
        assert [(r["source_entity"], r["target_entity"]) for r in graph["relationships"]] == [
            ("shop/orders.py:create", "shop/rules.py:eligible")
        ]


def test_python_calls_report_syntax_errors_without_resolving_ambiguous_modules(tmp_path):
    root, con = graph_store(tmp_path, {
        "src/shop/rules.py": "def eligible(value):\n    return True\n",
        "shop/rules.py": "def broken(\n",
        "src/shop/orders.py": "from shop.rules import eligible\ndef create():\n    return eligible(1)\n",
    })
    with closing(con):
        graph = project_python_graph(con, str(root), deadline=time.monotonic() + 5)
        assert graph["status"] == "available"
        assert graph["unparsed_files"] == 1
        assert graph["relationships"] == []


def test_project_synthesis_receives_complete_verified_call_groups(tmp_path):
    root, con = graph_store(tmp_path, {
        "shop/rules.py": "def eligible(value):\n    return value > 0\n",
        "shop/orders.py": "from .rules import eligible\ndef create(value):\n    return eligible(value)\n",
    })
    with closing(con):
        graph = project_python_graph(con, str(root), deadline=time.monotonic() + 5)
    inventory = _include_verified_source_links({"coverage": {}, "evidence": []}, graph, 24, kind="python")
    assert len(inventory["evidence"]) == 4
    assert inventory["coverage"]["python_link_scan"] == "available"
    assert len({item["source_relation_id"] for item in inventory["evidence"]}) == 1
    from local_ai_hub.preprocess_cards import _source_business_logic_candidates

    candidates = _source_business_logic_candidates(inventory)
    assert candidates["status"] == "source_candidates"
    relation = candidates["relationships"][0]
    assert relation["source_entity"] == "shop/orders.py:create"
    assert relation["target_entity"] == "shop/rules.py:eligible"
    assert relation["source_candidate"] is True
    assert set(relation["evidence_ids"]) == {item["id"] for item in inventory["evidence"]}
    assert {entity["title"] for entity in candidates["entities"]} == {
        relation["source_entity"], relation["target_entity"],
    }
    limited = _source_business_logic_candidates(inventory, per_kind_limit=1)
    assert not limited.get("relationships") and not limited.get("entities")
    malformed = {**inventory, "evidence": [dict(item) for item in inventory["evidence"]]}
    malformed["evidence"][0]["source_relation"] = {"source_entity": "different", "target_entity": "target"}
    assert not _source_business_logic_candidates(malformed).get("relationships")
    prompt, ids = _project_generation_prompt({}, {}, [], inventory)
    assert len(ids) == 4
    assert '"source_relation"' in prompt
    _, limited = _project_generation_prompt({}, {}, [], inventory, limit=500)
    assert not limited
    partial = _validated_project_business_logic({"summary": "create calls eligible",
        "summary_evidence_ids": ["E1"]}, inventory)
    assert not partial["summary"]
    complete = _validated_project_business_logic({"summary": "create calls eligible",
        "summary_evidence_ids": ["E1", "E2", "E3", "E4"]}, inventory)
    assert complete["summary"] == "create calls eligible"
    fresh = _refresh_project_business_logic_freshness(str(root), complete)
    assert fresh["freshness"] == "matching_sources"
    (root / "shop/rules.py").write_text("def eligible(value):\n    return False\n", encoding="utf-8")
    stale = _refresh_project_business_logic_freshness(str(root), complete)
    assert stale["freshness"] == "stale_or_unavailable"
    assert not stale["summary"]
    assert not stale["evidence"]
    assert not _source_business_logic_candidates(stale).get("relationships")
    order_excerpt = next(item for item in complete["evidence"] if item["source"]["path"] == "shop/orders.py")
    independent = {"id": "independent", "source": order_excerpt["source"]}
    mixed = {**complete, "evidence": [*complete["evidence"], independent]}
    refreshed = _refresh_project_business_logic_freshness(str(root), mixed)
    assert [item["id"] for item in refreshed["evidence"]] == ["independent"]


def test_project_inventory_rechecks_source_before_persistence(tmp_path):
    root, con = graph_store(tmp_path, {
        "shop/rules.py": "def eligible(value):\n    return value > 0\n",
        "shop/orders.py": "from .rules import eligible\ndef create(value):\n    return eligible(value)\n",
    })
    database = tmp_path / "index.sqlite"
    with closing(con), closing(sqlite3.connect(database)) as saved:
        con.commit()
        con.backup(saved)
        rows = con.execute(
            """SELECT f.path,f.content_hash,f.card_key,c.card_json,c.model FROM file_refs f
               LEFT JOIN content_cards c ON c.card_key=f.card_key WHERE f.root=? ORDER BY f.path""",
            (str(root),),
        ).fetchall()

        class Preprocessor(PreprocessCardsMixin):
            def _read_connection(self, *, deadline):
                connection = sqlite3.connect(database)
                connection.row_factory = sqlite3.Row
                return connection

        pre = Preprocessor()
        before = pre._project_business_inventory_with_links(str(root), rows, 2, 24)
        assert any(item.get("retrieval_hint") == "direct_python_link" for item in before["evidence"])
        (root / "shop/rules.py").write_text("def eligible(value):\n    return False\n", encoding="utf-8")
        after = pre._project_business_inventory_with_links(str(root), rows, 2, 24)
        assert after["coverage"]["python_link_scan"] == "source_unavailable"
        assert not any(item.get("retrieval_hint") == "direct_python_link" for item in after["evidence"])


def test_project_synthesis_preserves_python_and_sql_citation_groups(tmp_path):
    root, con = graph_store(tmp_path, {
        "shop/rules.py": "def eligible(value):\n    return value > 0\n",
        "shop/orders.py": "from .rules import eligible\ndef create(value):\n    return eligible(value)\n",
        "customers.sql": "CREATE TABLE customers (id INTEGER PRIMARY KEY);",
        "orders.sql": "CREATE TABLE orders (customer_id INTEGER REFERENCES customers(id));",
    })
    with closing(con):
        py = project_python_graph(con, str(root), deadline=time.monotonic() + 5)
        sql = project_sql_graph(con, str(root), deadline=time.monotonic() + 5)
    inventory = _include_verified_source_links({"coverage": {}, "evidence": []}, py, 24, kind="python")
    inventory = _include_verified_source_links(inventory, sql, 24, kind="sql")
    assert inventory["coverage"]["python_link_scan"] == "available"
    assert inventory["coverage"]["sql_link_scan"] == "available"
    assert {item["retrieval_hint"] for item in inventory["evidence"]} == {
        "direct_python_link", "direct_sql_link"
    }
    _, supplied = _project_generation_prompt({}, {}, [], inventory)
    assert supplied == {item["id"] for item in inventory["evidence"]}
    for group in {item["source_relation_id"] for item in inventory["evidence"]}:
        assert sum(item["source_relation_id"] == group for item in inventory["evidence"]) >= 3


def test_project_card_persists_cross_file_synthesis(tmp_path, monkeypatch):
    from local_ai_hub.preprocess import PREPROCESS_ANALYZER_VERSION, ProjectPreprocessor
    from local_ai_hub.repo_tools import RepositoryTools

    class Noop:
        def __getattr__(self, _name):
            return lambda *args, **kwargs: None

    root = tmp_path / "project"
    root.mkdir()
    sources = {
        "shop/rules.py": "def eligible(value):\n    return value > 0\n",
        "shop/orders.py": "from .rules import eligible\ndef create(value):\n    return eligible(value)\n",
        "tables.sql": "CREATE TABLE orders (id INTEGER);",
        "views.sql": "CREATE VIEW order_summary AS SELECT id FROM orders;",
    }
    cfg = {"server": {"state_dir": str(tmp_path / "state")},
           "preprocessing": {"enabled": False, "model": "business-model", "reject_temp_projects": False}}
    services = SimpleNamespace(repo_profile=lambda _: {}, repo_map=lambda *_: {})
    prep = ProjectPreprocessor(cfg, services, SimpleNamespace(index_reset=False, workspace_id=lambda _: "workspace"),
                               Noop(), Noop(), RepositoryTools(cfg), background_gpu=SimpleNamespace(ready=lambda: True))
    try:
        key = str(root)
        prep.enabled = True
        assert prep.register(key)["success"]
        with closing(prep._connect()) as con:
            for path, content in sources.items():
                file = root / path
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_text(content, encoding="utf-8")
                digest = hashlib.sha256(file.read_bytes()).hexdigest()
                card_key = path_file_card_key(digest, "deterministic", key, path)
                con.execute(
                    "INSERT INTO content_cards(card_key,content_hash,model,analyzer_version,card_json,created_at,accessed_at,hits) VALUES(?,?,?,?,?,?,?,0)",
                    (card_key, digest, "deterministic", PREPROCESS_ANALYZER_VERSION, "{}", time.time(), time.time()),
                )
                con.execute(
                    "INSERT INTO file_refs(root,path,content_hash,size,generation,card_key,updated_at) VALUES(?,?,?,?,?,?,?)",
                    (key, path, digest, file.stat().st_size, 1, card_key, time.time()),
                )
            con.commit()
        prep.deterministic = SimpleNamespace(project_card=lambda *_: {
            "success": True, "confidence": 1, "card": {"summary": "Project"},
        })
        monkeypatch.setattr(prep, "_gpu_yield", lambda: False)
        monkeypatch.setattr(prep, "_finish_project_card_step", lambda _: None)
        prompts = []

        def generate(_model, prompt, *_args):
            items = [item for item in json.loads(prompt)["business_logic_evidence"]
                     if item.get("retrieval_hint") in {"direct_python_link", "direct_sql_link"}]
            prompts.append(items)
            python_items = [item for item in items if item["retrieval_hint"] == "direct_python_link"]
            return {"success": True, "data": {"business_logic": {
                "summary": "create calls eligible", "summary_evidence_ids": [item["id"] for item in python_items],
                "rules": [], "processes": [], "entities": [], "relationships": [],
            }}}

        monkeypatch.setattr(prep, "_run_background_generate", generate)
        assert prep._step_project({"root": key, "phase": "project", "structural_hash": "fixture"})
        with closing(prep._connect()) as con:
            card = json.loads(con.execute("SELECT card_json FROM project_cards WHERE root=?", (key,)).fetchone()[0])
        assert len(prompts) == 1 and len(prompts[0]) == 7
        assert any("order_summary references orders" in item["statement"] for item in prompts[0])
        assert card["business_logic"]["summary"] == "create calls eligible"
        assert len(card["business_logic"]["summary_evidence_ids"]) == 4
    finally:
        prep.close()
