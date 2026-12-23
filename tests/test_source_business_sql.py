import hashlib
import json

import pytest

from local_ai_hub.repo_knowledge import RepoKnowledgeStore
from local_ai_hub.repo_knowledge_discovery import publish_source_business_candidates
from local_ai_hub.source_business_sql import sql_constraint_evidence


def _source(tmp_path, text):
    source = tmp_path / "schema.sql"
    source.write_bytes(text.encode("utf-8"))
    return source, hashlib.sha256(source.read_bytes()).hexdigest()


def test_sql_constraints_are_exact_source_observations(tmp_path):
    source, digest = _source(tmp_path, """-- CREATE TABLE fake (id int UNIQUE);
CREATE TABLE IF NOT EXISTS sales.orders (
    id integer PRIMARY KEY,
    amount numeric NOT NULL CHECK (amount >= 0),
    note text DEFAULT 'CHECK (x), UNIQUE',
    CONSTRAINT customer_fk FOREIGN KEY (id) REFERENCES customers(id),
    UNIQUE (id, amount)
);
/* CHECK (ignored) */
""")
    rows = sql_constraint_evidence(source, digest, 16)
    assert len(rows) == 4
    assert [row["line_start"] for row in rows] == [3, 4, 6, 7]
    assert "NOT NULL, CHECK" in rows[1]["value"]
    assert "FOREIGN KEY, REFERENCES" in rows[2]["value"]
    assert all(row["quote"] in source.read_text(encoding="utf-8") for row in rows)
    assert len(sql_constraint_evidence(source, digest, 2)) == 2
    assert sql_constraint_evidence(source, "0" * 64, 16) is None


def test_sql_unsupported_or_incomplete_input_does_not_invent_constraints(tmp_path):
    source, digest = _source(tmp_path, "CREATE TABLE orders (id int CHECK (id > 0)")
    assert sql_constraint_evidence(source, digest, 16) == []
    source, digest = _source(tmp_path, "DO $$ CREATE TABLE orders (id int UNIQUE); $$;")
    assert sql_constraint_evidence(source, digest, 16) is None
    source, digest = _source(tmp_path, "SELECT 'CREATE TABLE orders (id int UNIQUE)';")
    assert sql_constraint_evidence(source, digest, 16) == []


def test_sql_alter_constraints_keep_table_and_exact_statement(tmp_path):
    source, digest = _source(tmp_path, '''-- ALTER TABLE fake ADD CHECK (x);
ALTER TABLE IF EXISTS ONLY sales.orders
  ADD CONSTRAINT positive CHECK (amount >= 0) NOT VALID;
ALTER TABLE sales.orders ADD FOREIGN KEY (customer_id) REFERENCES sales.customers(id);
ALTER TABLE sales.orders ADD UNIQUE (id, amount);
''')
    rows = sql_constraint_evidence(source, digest, 16)
    assert [row["line_start"] for row in rows] == [2, 4, 5]
    assert [row["value"].split(". Verify")[0] for row in rows] == [
        "Table sales.orders adds CHECK", "Table sales.orders adds FOREIGN KEY", "Table sales.orders adds UNIQUE",
    ]
    assert all(row["quote"] in source.read_text(encoding="utf-8") for row in rows)


def test_sql_alter_skips_partial_multiple_or_unsupported_operations(tmp_path):
    source, digest = _source(tmp_path, '''ALTER TABLE orders ADD CHECK (x > 0), DROP COLUMN x;
ALTER TABLE orders ADD FOREIGN KEY (x);
ALTER TABLE orders ADD CHECK (x > 0;
ALTER TABLE orders ADD UNIQUE (x) USING INDEX idx;
SELECT 'ALTER TABLE orders ADD CHECK (x > 0);';
''')
    assert sql_constraint_evidence(source, digest, 16) == []


@pytest.mark.parametrize("sql", [
    "CREATE TABLE orders (amount int CHECK (amount >= 0));\n",
    "ALTER TABLE orders\n  ADD CONSTRAINT positive CHECK (amount >= 0);\n",
])
def test_sql_rule_publication_is_authorized_and_source_bound(tmp_path, sql):
    root = tmp_path / "repo"
    (root / ".local-ai-hub").mkdir(parents=True)
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }))
    source, digest = _source(root, sql)
    config = {"security": {"allowed_roots": [str(tmp_path)]}}
    assert publish_source_business_candidates(config, str(root), source.name, "0" * 64) == "source_changed"
    assert publish_source_business_candidates(config, str(root), source.name, digest) == "published"
    records = RepoKnowledgeStore(root).catalog()["records"]
    assert len(records) == 1
    assert records[0]["freshness"] == "matching_sources"
    assert "CHECK" in records[0]["record"]["payload"]["statement"]


def test_project_overview_includes_sql_and_labels_test_observations(tmp_path, monkeypatch):
    from local_ai_hub.preprocess_cards import _project_business_logic_evidence, _source_business_logic_candidates
    from local_ai_hub import preprocess_card_store

    source, digest = _source(tmp_path, "CREATE TABLE orders (amount int CHECK (amount >= 0));\n")
    (tmp_path / "tests").mkdir()
    test_source = tmp_path / "tests/test_orders.py"
    test_source.write_text("def test_order():\n    assert order.paid\n", encoding="utf-8")
    monkeypatch.setattr(preprocess_card_store, "path_file_card_identity_matches", lambda *args: True)
    rows = [
        {"path": source.name, "content_hash": digest, "card_key": "", "model": "deterministic", "card_json": "{}"},
        {"path": "tests/test_orders.py", "content_hash": hashlib.sha256(test_source.read_bytes()).hexdigest(),
         "card_key": "", "model": "deterministic", "card_json": "{}"},
    ]
    result = _project_business_logic_evidence(str(tmp_path), rows, total_files=2)
    assert result["coverage"]["files_with_business_evidence"] == 2
    assert result["evidence"][0]["source_kind"] == "sql_constraint"
    assert result["evidence"][0]["source"]["path"] == "schema.sql"
    assert result["evidence"][1]["source_kind"] == "sql_table"
    assert result["evidence"][1]["title"] == "orders"
    assert result["evidence"][2]["source_kind"] == "test_observation"
    assert result["evidence"][2]["source"]["path"] == "tests/test_orders.py"
    candidates = _source_business_logic_candidates(result)
    assert len(candidates["rules"]) == 1
    assert candidates["rules"][0]["evidence_ids"] == [result["evidence"][0]["id"]]
    assert candidates["entities"][0]["title"] == "orders"
    assert candidates["entities"][0]["evidence_ids"] == [result["evidence"][1]["id"]]
    test_only = _project_business_logic_evidence(str(tmp_path), rows[1:], total_files=1)
    fallback = _source_business_logic_candidates(test_only)
    assert not fallback.get("rules")
    assert fallback["evidence"][0]["source_kind"] == "test_observation"


def test_sql_tables_without_constraints_are_source_candidates(tmp_path, monkeypatch):
    from local_ai_hub.preprocess_cards import _project_business_logic_evidence, _source_business_logic_candidates
    from local_ai_hub import preprocess_card_store

    source, digest = _source(tmp_path, "CREATE TABLE sales.orders (id int);\nSELECT 'CREATE TABLE fake (id int)';\n")
    monkeypatch.setattr(preprocess_card_store, "path_file_card_identity_matches", lambda *args: True)
    rows = [{"path": source.name, "content_hash": digest, "card_key": "", "model": "deterministic", "card_json": "{}"}]
    result = _project_business_logic_evidence(str(tmp_path), rows, total_files=1)
    assert len(result["evidence"]) == 1
    entity = _source_business_logic_candidates(result)["entities"][0]
    assert entity["title"] == "sales.orders"
    assert entity["evidence_ids"] == [result["evidence"][0]["id"]]
    assert result["evidence"][0]["source"]["quote"] == "CREATE TABLE sales.orders ("


def test_sql_foreign_keys_link_only_exact_declared_entities(tmp_path, monkeypatch):
    from local_ai_hub.preprocess_cards import _project_business_logic_evidence, _source_business_logic_candidates
    from local_ai_hub import preprocess_card_store

    source, digest = _source(tmp_path, '''CREATE TABLE sales.customers (id int PRIMARY KEY);
CREATE TABLE sales.orders (id int, customer_id int, billing_id int,
  FOREIGN KEY (customer_id) REFERENCES sales.customers(id),
  FOREIGN KEY (billing_id) REFERENCES sales.customers(id));
ALTER TABLE sales.orders ADD CONSTRAINT shipping_fk FOREIGN KEY (shipping_id) REFERENCES customers(id);
''')
    relations = sql_constraint_evidence(source, digest, 16, relationships_only=True)
    assert len(relations) == 3
    assert "customer_id" in relations[0]["value"]
    assert "billing_id" in relations[1]["value"]
    assert relations[2]["target_entity"] == "customers"
    monkeypatch.setattr(preprocess_card_store, "path_file_card_identity_matches", lambda *args: True)
    rows = [{"path": source.name, "content_hash": digest, "card_key": "", "model": "deterministic", "card_json": "{}"}]
    inventory = _project_business_logic_evidence(str(tmp_path), rows, total_files=1, max_evidence=64)
    candidates = _source_business_logic_candidates(inventory)
    assert {entity["title"] for entity in candidates["entities"]} == {"sales.customers", "sales.orders"}
    assert len(candidates["relationships"]) == 2
    assert all(r["source_entity"] == "sales.orders" and r["target_entity"] == "sales.customers"
               for r in candidates["relationships"])
    assert candidates["relationships"][0]["evidence_ids"] != candidates["relationships"][1]["evidence_ids"]
    assert all(len(r["evidence_ids"]) == 3 for r in candidates["relationships"])
    first = candidates["relationships"][0]
    mixed = {**inventory, "entities": [candidates["entities"][0]], "rules": candidates["rules"],
             "processes": [{"title": "Existing process", "statement": "Existing process", "evidence_ids": []}],
             "relationships": [first]}
    merged = _source_business_logic_candidates(mixed)
    assert len(merged["entities"]) == 2
    assert len(merged["relationships"]) == 2
    assert merged["relationships"][0] == first


def test_sql_foreign_key_observations_skip_nonkeys_and_malformed_columns(tmp_path):
    source, digest = _source(tmp_path, '''CREATE TABLE orders (id int, note text DEFAULT 'FOREIGN KEY (id) REFERENCES x');
ALTER TABLE orders ADD FOREIGN KEY (id,) REFERENCES customers(id);
ALTER TABLE orders ADD FOREIGN KEY (id) REFERENCES customers(id), DROP COLUMN id;
''')
    assert sql_constraint_evidence(source, digest, 16, relationships_only=True) == []


def test_sql_foreign_key_in_large_table_uses_bounded_constraint_quote(tmp_path):
    columns = ", ".join(f"attribute_{index} integer" for index in range(60))
    source, digest = _source(tmp_path, f"CREATE TABLE orders ({columns}, FOREIGN KEY (customer_id) REFERENCES customers(id));")
    relation, = sql_constraint_evidence(source, digest, 16, relationships_only=True)
    assert relation["quote"] == "FOREIGN KEY (customer_id) REFERENCES customers(id)"
    assert relation["source_entity"] == "orders" and relation["target_entity"] == "customers"


def test_sql_inline_references_are_distinct_from_nested_expressions(tmp_path):
    source, digest = _source(tmp_path, '''CREATE TABLE orders (
      customer_id int REFERENCES sales.customers(id),
      billing_id int CONSTRAINT billing_fk REFERENCES sales.customers(id),
      note text DEFAULT 'REFERENCES fake(id)',
      value int CHECK (value > 0 AND value < 100)
    );''')
    rows = sql_constraint_evidence(source, digest, 16, relationships_only=True)
    assert len(rows) == 2
    assert [row["target_entity"] for row in rows] == ["sales.customers", "sales.customers"]
    assert "customer_id" in rows[0]["value"] and "billing_id" in rows[1]["value"]
    assert all(row["quote"] in source.read_text(encoding="utf-8") for row in rows)


def test_sql_foreign_key_freshness_includes_both_table_declarations(tmp_path, monkeypatch):
    from local_ai_hub.preprocess_cards import (
        _project_business_logic_evidence, _refresh_project_business_logic_freshness, _source_business_logic_candidates,
    )
    from local_ai_hub import preprocess_card_store

    sources = {
        "customers.sql": "CREATE TABLE customers (id int PRIMARY KEY);",
        "orders.sql": "CREATE TABLE orders (id int, customer_id int, FOREIGN KEY (customer_id) REFERENCES customers(id));",
    }
    rows = []
    for path, text in sources.items():
        (tmp_path / path).write_text(text, encoding="utf-8")
        rows.append({"path": path, "content_hash": hashlib.sha256(text.encode()).hexdigest(),
                     "card_key": "", "model": "deterministic", "card_json": "{}"})
    monkeypatch.setattr(preprocess_card_store, "path_file_card_identity_matches", lambda *args: True)
    draft = _source_business_logic_candidates(_project_business_logic_evidence(str(tmp_path), rows, total_files=2))
    assert len(draft["relationships"]) == 1
    (tmp_path / "customers.sql").write_text("CREATE TABLE buyers (id int PRIMARY KEY);", encoding="utf-8")
    refreshed = _refresh_project_business_logic_freshness(str(tmp_path), draft)
    assert not refreshed["relationships"]


def test_sql_project_overview_survives_deferred_synthesis(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from local_ai_hub.preprocess import ProjectPreprocessor
    from local_ai_hub.repo_tools import RepositoryTools

    class Noop:
        def __getattr__(self, _name):
            return lambda *args, **kwargs: None

    root = tmp_path / "shop"
    root.mkdir()
    (root / "schema.sql").write_text(
        "CREATE TABLE customers (id int PRIMARY KEY);\n"
        "CREATE TABLE orders (id int, customer_id int, FOREIGN KEY (customer_id) REFERENCES customers(id));\n",
        encoding="utf-8",
    )
    cfg = {"server": {"state_dir": str(tmp_path / "state")},
           "preprocessing": {"enabled": False, "model": "unused", "reject_temp_projects": False}}
    services = SimpleNamespace(repo_profile=lambda _root: {}, repo_map=lambda *_args: {})
    prep = ProjectPreprocessor(cfg, services, SimpleNamespace(index_reset=False, workspace_id=lambda _: "fixture"),
                               Noop(), Noop(), RepositoryTools(cfg))
    try:
        prep.enabled = True
        monkeypatch.setattr(prep, "_yield", lambda: False)
        monkeypatch.setattr(prep, "_gpu_yield", lambda: True)
        key = str(root)
        assert prep.register(key)["success"]
        assert prep._step_inventory(dict(prep._project_row(key)))
        for _ in range(16):
            row = dict(prep._project_row(key))
            if row["phase"] != "hash":
                break
            assert prep._step_hash(row)
        row = dict(prep._project_row(key))
        row.update(phase="project", structural_hash="fixture")
        assert prep._step_project(row)
        draft = prep.project_business_logic_draft(key)["business_logic"]
        assert draft["generation_method"] == "source_candidates"
        assert draft["synthesis_pending"] is True
        assert {entity["title"] for entity in draft["entities"]} == {"customers", "orders"}
        assert draft["relationships"][0]["target_entity"] == "customers"
        assert len(draft["relationships"][0]["evidence_ids"]) == 3
        from local_ai_hub.preprocess_cards import _refresh_project_business_logic_freshness

        expired = _refresh_project_business_logic_freshness(key, draft, deadline=0)
        assert not expired["relationships"] and expired["freshness"] == "stale_or_unavailable"
        visible = prep.lookup(key, "business logic")["project"]["business_logic"]
        assert visible["relationships"] == draft["relationships"]
        (root / "schema.sql").write_text("CREATE TABLE buyers (id int PRIMARY KEY);\n", encoding="utf-8")
        refreshed = prep.lookup(key, "business logic")["project"]["business_logic"]
        assert not refreshed["relationships"]
    finally:
        prep.close()
