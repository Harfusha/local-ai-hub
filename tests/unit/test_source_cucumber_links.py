import hashlib
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from local_ai_hub.http_routes_post import attach_project_business_logic_draft
from local_ai_hub.business_logic_commands import business_logic_command
from local_ai_hub.preprocess_storage import PreprocessStorageMixin
from local_ai_hub.preprocess_storage import _business_catalog_page
from local_ai_hub.source_cucumber_links import cucumber_expression_matches, cucumber_expression_supported
from local_ai_hub.source_scenario_links import scenario_link_file_batch, scenario_step_links


@pytest.mark.parametrize(("expression", "phrase", "matches"), [
    ("a user", "a user", True),
    ("a user {word} has {int} items", "a user Ada has 12 items", True),
    ("a user {word} has {int} items", "a user Ada Lovelace has 12 items", False),
    ("a price of {float}", "a price of -1.25", True),
    ("a name {string}", 'a name "Ada Lovelace"', True),
    ("a user {int}", "a user many", False),
    ("a user {unknown}", "a user anything", False),
    ("{word}{word}", "ab", False),
    ("a/an account", "an account", False),
])
def test_supported_cucumber_expressions(expression, phrase, matches):
    assert cucumber_expression_matches(expression, phrase) is matches


def test_expression_rejects_unsupported_forms():
    assert not cucumber_expression_supported("a(n) account")
    assert not cucumber_expression_supported("a {custom} account")


def test_typescript_definitions_link_to_scenarios_without_executing_project(tmp_path: Path):
    pytest.importorskip("tree_sitter_language_pack")
    path = tmp_path / "steps.ts"
    source = """import { Given as Setup, When, Then } from '@cucumber/cucumber';
// Setup('a fake user', () => {});
Setup('a user {word}', () => { throw new Error('never execute'); });
When('they buy {int} items', () => {});
Then('the name is {string}', () => {});
"""
    path.write_text(source, encoding="utf-8")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    evidence = [{"id": "scenario-1", "source_kind": "scenario_expectation",
                 "source": {"path": "order.feature", "start_line": 1,
                            "quote": 'Given a user Ada\nWhen they buy 3 items\nThen the name is "Ada"'}}]
    result = scenario_step_links(str(tmp_path), evidence, [("steps.ts", digest)])
    assert len(result["links"]) == 3
    assert [link["definition"]["line"] for link in result["links"]] == [3, 4, 5]
    assert all(link["runtime_verified"] is False for link in result["links"])
    assert all(link["definition"]["content_digest"] == digest for link in result["links"])
    path.write_text(source + "// changed", encoding="utf-8")
    assert scenario_step_links(str(tmp_path), evidence, [("steps.ts", digest)])["unavailable_files"] == 1


def test_untrusted_or_type_only_imports_do_not_link(tmp_path: Path):
    pytest.importorskip("tree_sitter_language_pack")
    source = """import type { Given } from '@cucumber/cucumber';
import { When } from 'other-package';
Given('a user', () => {});
When('they buy', () => {});
"""
    (tmp_path / "steps.ts").write_text(source, encoding="utf-8")
    digest = hashlib.sha256((tmp_path / "steps.ts").read_bytes()).hexdigest()
    evidence = [{"id": "scenario-1", "source_kind": "scenario_expectation",
                 "source": {"path": "order.feature", "start_line": 1,
                            "quote": "Given a user\nWhen they buy"}}]
    assert scenario_step_links(str(tmp_path), evidence, [("steps.ts", digest)])["links"] == []


def test_javascript_only_links_top_level_calls_and_keeps_python_links(tmp_path: Path):
    pytest.importorskip("tree_sitter_language_pack")
    sources = {
        "steps.js": """import { Given } from '@cucumber/cucumber';
function unrelated(Given) { Given('a user', () => {}); }
Given('a user', () => {});
""",
        "steps.py": """from pytest_bdd import given
@given("a user")
def user():
    pass
""",
    }
    files = []
    for name, source in sources.items():
        path = tmp_path / name
        path.write_text(source, encoding="utf-8")
        files.append((name, hashlib.sha256(path.read_bytes()).hexdigest()))
    evidence = [{"id": "scenario-1", "source_kind": "scenario_expectation",
                 "source": {"path": "order.feature", "start_line": 1, "quote": "Given a user"}}]
    result = scenario_step_links(str(tmp_path), evidence, files)
    assert [(link["definition"]["path"], link["definition"]["line"]) for link in result["links"]] == [
        ("steps.js", 3), ("steps.py", 2),
    ]


def test_catalog_batch_includes_supported_languages_and_is_root_scoped():
    with closing(sqlite3.connect(":memory:")) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute("CREATE TABLE file_refs(root, path, content_hash)")
        names = [f"{i:02}.{suffix}" for i, suffix in enumerate(
            ("py", "js", "jsx", "ts", "tsx", "PY", "js", "ts", "py", "tsx", "txt")
        )]
        connection.executemany("INSERT INTO file_refs VALUES (?, ?, ?)", [
            *(("project", name, name) for name in names),
            ("other", "00.ts", "other"),
        ])
        first = scenario_link_file_batch(connection, "project", 0)
        second = scenario_link_file_batch(connection, "project", 1)
        assert [row["path"] for row in first] == names[:9]
        assert [row["path"] for row in second] == names[8:10]
        assert scenario_link_file_batch(connection, "project", 2) == []
        with pytest.raises(ValueError):
            scenario_link_file_batch(connection, "project", -1)


def test_catalog_batch_can_supply_cucumber_links(tmp_path: Path):
    pytest.importorskip("tree_sitter_language_pack")
    source = b"import { Then } from '@cucumber/cucumber';\nThen('an order exists', () => {});\n"
    (tmp_path / "steps.ts").write_bytes(source)
    digest = hashlib.sha256(source).hexdigest()
    with closing(sqlite3.connect(":memory:")) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute("CREATE TABLE file_refs(root, path, content_hash)")
        connection.execute("INSERT INTO file_refs VALUES (?, ?, ?)", (str(tmp_path), "steps.ts", digest))
        rows = scenario_link_file_batch(connection, str(tmp_path), 0)
    evidence = [{"id": "e", "source_kind": "scenario_expectation",
                 "source": {"path": "order.feature", "start_line": 1, "quote": "Then an order exists"}}]
    links = scenario_step_links(str(tmp_path), evidence, [(row["path"], row["content_hash"]) for row in rows])["links"]
    assert len(links) == 1
    assert links[0]["definition"]["path"] == "steps.ts"


def test_preprocessor_exposes_cucumber_links_for_current_scenario(tmp_path: Path):
    pytest.importorskip("tree_sitter_language_pack")
    feature = tmp_path / "order.feature"
    feature.write_text("Scenario: order\nThen an order exists\n", encoding="utf-8")
    steps = tmp_path / "steps.ts"
    steps.write_text("import { Then } from '@cucumber/cucumber';\nThen('an order exists', () => {});\n",
                     encoding="utf-8")
    database = tmp_path / "index.sqlite"
    source_page_revisions = []
    link_revisions = []
    with closing(sqlite3.connect(database)) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute("CREATE TABLE file_refs(root, path, content_hash, card_key, generation)")
        connection.executemany("INSERT INTO file_refs VALUES (?, ?, ?, ?, ?)", [
            (str(tmp_path), path, digest, f"card-{index}", 1)
            for index, (path, digest) in enumerate([
                ("steps.ts", hashlib.sha256(steps.read_bytes()).hexdigest()),
                *((f"z{index}.py", f"digest-{index}") for index in range(8)),
            ])
        ])
        connection.commit()
        catalog_revision = _business_catalog_page(
            connection, str(tmp_path), -1, 9999999999.0,
        )[0]

    class Storage(PreprocessStorageMixin):
        def _root(self, root):
            return root

        def _read_connection(self, *, deadline):
            connection = sqlite3.connect(database)
            connection.row_factory = sqlite3.Row
            connection.execute("BEGIN")
            return connection

        def project_business_logic_source_page(self, root, page, revision=None):
            source_page_revisions.append(revision)
            return {**context, "status": "source_page", "page": page, "path": "order.feature"}

        def project_business_scenario_links(self, root, context, batch=0, offset=0, expected_revision=None):
            link_revisions.append(expected_revision)
            return super().project_business_scenario_links(root, context, batch, offset, expected_revision)

    evidence = [{"id": "scenario-1", "source_kind": "scenario_expectation", "source": {
        "path": "order.feature", "start_line": 2, "quote": "Then an order exists",
        "content_digest": hashlib.sha256(feature.read_bytes()).hexdigest(),
    }}]
    context = {"catalog_revision": catalog_revision, "business_logic": {"epistemic_class": "llm_draft", "status": "source_candidates",
                                  "evidence": evidence}}
    result = Storage().project_business_scenario_links(str(tmp_path), context)
    assert result["status"] == "available"
    assert result["scanned_files"] == 8
    assert result["links"][0]["definition"]["path"] == "steps.ts"
    response = attach_project_business_logic_draft(
        str(tmp_path), "business logic scenario links 0 0 0",
        {"success": True, "query_mode": "business_logic_overview"}, Storage(),
    )
    links = response["business_logic_source_page"]["scenario_links"]["links"]
    assert links[0]["definition"]["path"] == "steps.ts"
    assert links[0]["runtime_verified"] is False
    continuation = response["business_logic_source_page"]["scenario_links"]["next_query"]
    assert continuation == f"business logic scenario links 0 1 0 {catalog_revision}"
    next_page = attach_project_business_logic_draft(
        str(tmp_path), continuation,
        {"success": True, "query_mode": "business_logic_overview"}, Storage(),
    )
    assert next_page["business_logic_source_page"]["scenario_links"]["status"] == "available"
    assert source_page_revisions == [None, catalog_revision]
    assert link_revisions == [None, None, catalog_revision]


def test_scenario_link_continuation_binds_catalog_revision():
    revision = "a" * 64
    assert business_logic_command("business logic scenario links 2 3 16") == (
        "scenario_links", (2, 3, 16, None),
    )
    assert business_logic_command(f"business logic scenario links 2 3 16 {revision}") == (
        "scenario_links", (2, 3, 16, revision),
    )


def test_source_page_without_catalog_revision_fails_closed(tmp_path, monkeypatch):
    monkeypatch.setattr("local_ai_hub.preprocess_cards._refresh_project_business_logic_freshness",
                        lambda _root, draft: draft)

    class Storage:
        def project_business_logic_source_page(self, root, page, revision=None):
            return {"status": "source_page", "page": page, "path": "order.py",
                    "business_logic": {"epistemic_class": "llm_draft"}}

    response = attach_project_business_logic_draft(
        str(tmp_path), "business logic source page 0", {"success": True, "query_mode": "business_logic_overview"}, Storage(),
    )
    assert response["business_logic_source_page"]["status"] == "catalog_unavailable"
    assert "business_logic" not in response["business_logic_source_page"]


def test_scenario_link_page_fails_closed_when_catalog_revision_changes(tmp_path: Path):
    database = tmp_path / "index.sqlite"
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("CREATE TABLE file_refs(root, path, content_hash, card_key, generation)")
        connection.execute("INSERT INTO file_refs VALUES (?, ?, ?, ?, ?)",
                           (str(tmp_path), "steps.py", "content", "card-1", 1))
        connection.commit()

    class Storage(PreprocessStorageMixin):
        def _root(self, root):
            return root

        def _read_connection(self, *, deadline):
            connection = sqlite3.connect(database)
            connection.row_factory = sqlite3.Row
            connection.execute("BEGIN")
            return connection

    context = {"business_logic": {"epistemic_class": "llm_draft", "evidence": [
        {"source_kind": "scenario_expectation", "id": "e1", "source": {
            "path": "order.feature", "start_line": 1, "quote": "Then order exists",
        }},
    ]}}
    result = Storage().project_business_scenario_links(
        str(tmp_path), context, batch=1, expected_revision="0" * 64,
    )
    assert result == {
        "status": "catalog_changed", "links": [], "restart_query": "business logic source page 0",
    }


def test_scenario_link_revision_and_batch_share_one_sqlite_snapshot(tmp_path: Path, monkeypatch):
    import local_ai_hub.source_scenario_links as links_module

    database = tmp_path / "index.sqlite"
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("CREATE TABLE file_refs(root, path, content_hash, card_key, generation)")
        connection.execute("INSERT INTO file_refs VALUES (?, ?, ?, ?, ?)",
                           (str(tmp_path), "a.py", "content-a", "card-a", 1))
        connection.commit()
        connection.row_factory = sqlite3.Row
        revision = _business_catalog_page(connection, str(tmp_path), -1, 9999999999.0)[0]

    original_batch = links_module.scenario_link_file_batch
    inserted = False

    def insert_during_read(connection, root, batch):
        nonlocal inserted
        if not inserted:
            inserted = True
            with closing(sqlite3.connect(database)) as writer:
                writer.execute("INSERT INTO file_refs VALUES (?, ?, ?, ?, ?)",
                               (str(tmp_path), "b.py", "content-b", "card-b", 1))
                writer.commit()
        return original_batch(connection, root, batch)

    monkeypatch.setattr(links_module, "scenario_link_file_batch", insert_during_read)
    monkeypatch.setattr("local_ai_hub.preprocess_cards._refresh_project_business_logic_freshness",
                        lambda _root, draft: draft)

    class Storage(PreprocessStorageMixin):
        def _root(self, root):
            return root

        def _read_connection(self, *, deadline):
            connection = sqlite3.connect(database)
            connection.row_factory = sqlite3.Row
            connection.execute("BEGIN")
            return connection

    context = {"catalog_revision": revision, "business_logic": {
        "epistemic_class": "llm_draft", "evidence": [
            {"source_kind": "scenario_expectation", "id": "e1", "source": {
                "path": "order.feature", "start_line": 1, "quote": "Then order exists",
            }},
        ],
    }}
    result = Storage().project_business_scenario_links(str(tmp_path), context)
    assert result["status"] == "available"
    assert result["scanned_files"] == 1
    result = Storage().project_business_scenario_links(
        str(tmp_path), {**context, "catalog_revision": "0" * 64}, batch=0,
    )
    assert result == {
        "status": "catalog_changed", "links": [], "restart_query": "business logic source page 0",
    }
