from contextlib import closing
import hashlib
import json
import sqlite3
import subprocess
import tomllib
import time
from pathlib import Path
from types import SimpleNamespace
import sys
import threading

import pytest

from local_ai_hub.background_gpu import IdleGPUWorker
from local_ai_hub.operational_mode import publish_preprocessing_ready, set_operational_mode
from local_ai_hub.preprocess import CARD_SCHEMA, FILE_CARD_GENERATION_SCHEMA, PREPROCESS_ANALYZER_VERSION, ProjectPreprocessor, _RetryablePreprocessingError
from local_ai_hub.preprocess_cards import (
    _finalize_project_business_logic_page,
    _record_business_logic_validation_diagnostics,
    _project_generation_prompt,
    _project_business_logic_evidence, _refresh_project_business_logic_freshness,
    _validated_project_business_logic,
)
from local_ai_hub.preprocess_contract import FILE_CARD_PROMPT_VERSION, FILE_CARD_SYSTEM
from local_ai_hub.preprocess_card_store import path_file_card_key
from local_ai_hub.config import load_config
from local_ai_hub.hardware import PROFILE_OVERRIDES
from local_ai_hub.repo_tools import RepositoryTools
from local_ai_hub.repo_knowledge import RepoKnowledgeStore
from local_ai_hub.scheduler import QueueFullError


@pytest.mark.parametrize(
    ("claims", "expected_status", "uncited_count"),
    [
        ({"summary": "Paid orders can ship.", "summary_evidence_ids": ["E1"]}, "partial_evidence", 1),
        ({"summary": "", "summary_evidence_ids": []}, "evidence_only", 2),
    ],
)
def test_business_logic_page_exhausted_citation_retries_remain_partial(claims, expected_status, uncited_count):
    draft = {
        **claims,
        "citation_retry_round": 2,
        "_processed_ids": ["E1"],
        "rules": [], "processes": [], "entities": [], "relationships": [],
    }
    evidence = [{"id": "E1"}, {"id": "E2"}]

    result = _finalize_project_business_logic_page(
        draft, evidence, failed=0, stop_reason=None,
    )

    assert result["status"] == expected_status
    assert result["uncited_evidence_count"] == uncited_count
    assert result["synthesis_error"] == "citation_coverage_incomplete"
    assert result["synthesis_stop_reason"] == "citation_retry_limit"
    assert "_processed_ids" not in result


def test_business_logic_page_uncited_evidence_resumes_before_retry_limit():
    draft = {
        "summary": "Paid orders can ship.", "summary_evidence_ids": ["E1"],
        "citation_retry_round": 1,
        "rules": [], "processes": [], "entities": [], "relationships": [],
    }

    result = _finalize_project_business_logic_page(
        draft, [{"id": "E1"}, {"id": "E2"}], failed=0, stop_reason=None,
    )

    assert result["status"] == "in_progress"
    assert result["citation_retry_round"] == 2
    assert result["_processed_ids"] == ["E1"]
    assert result["uncited_evidence_count"] == 1


def test_file_card_output_rejects_unbounded_model_fields():
    card = {
        "purpose": "p",
        "symbols": [],
        "dependencies": [],
        "side_effects": [],
        "risks": [],
        "tests": [],
        "keywords": [],
    }
    valid = ProjectPreprocessor._valid_enriched_file_card
    assert valid(card)
    purpose_limit = CARD_SCHEMA["properties"]["purpose"]["maxLength"]
    assert valid({**card, "purpose": "ž" * purpose_limit})
    assert not valid({**card, "purpose": "ž" * purpose_limit + " "})
    assert not valid({**card, "purpose": " "})
    for field, rule in CARD_SCHEMA["properties"].items():
        if rule["type"] == "array" and field != "evidence":
            items_limit = rule["maxItems"]
            item_limit = rule["items"]["maxLength"]
            assert valid({**card, field: ["ž" * item_limit] * items_limit})
            assert not valid({**card, field: ["ž" * (item_limit + 1)]})
            assert not valid({**card, field: ["x"] * (items_limit + 1)})


def test_file_card_rejects_repeated_model_claims_but_not_quoted_source():
    card = {
        "purpose": "Reserve a slot after checking capacity",
        "symbols": ["reserve_slot"], "dependencies": [], "side_effects": [],
        "risks": [], "tests": [], "keywords": [],
    }
    valid = ProjectPreprocessor._valid_enriched_file_card
    assert valid(card)
    assert not valid({**card, "purpose": "as as as as as"})
    assert not valid({**card, "business_rules": ["as from as from as from as from"]})
    assert valid({**card, "evidence": [{"field": "purpose", "value": card["purpose"],
                  "quote": "as as as as as"}]})


def test_file_card_output_schema_does_not_require_model_generated_evidence():
    assert "evidence" not in CARD_SCHEMA["required"]
    assert "epistemic_class" not in FILE_CARD_GENERATION_SCHEMA["properties"]
    assert "confidence" not in FILE_CARD_GENERATION_SCHEMA["properties"]


def test_file_card_prompt_requests_source_grounded_rules_and_contiguous_process_flows():
    assert FILE_CARD_PROMPT_VERSION == "file-card-v13"
    assert "process_flow" in CARD_SCHEMA["properties"]
    assert "business_rules" in CARD_SCHEMA["properties"]
    assert "explicit business_rules" in FILE_CARD_SYSTEM
    assert "exact source quote" in FILE_CARD_SYSTEM
    assert "contiguous control-flow slice" in FILE_CARD_SYSTEM
    assert "complete slice" in FILE_CARD_SYSTEM
    assert "Do not invent missing transitions" in FILE_CARD_SYSTEM
    assert "omit process_flow" in FILE_CARD_SYSTEM


def test_file_card_generation_schema_disallows_empty_claim_strings():
    properties = CARD_SCHEMA["properties"]
    assert properties["purpose"]["minLength"] == 1
    for field in ("symbols", "dependencies", "side_effects", "risks", "tests", "keywords"):
        assert properties[field]["items"]["minLength"] == 1
    for field in ("quote", "value"):
        assert properties["evidence"]["items"]["properties"][field]["minLength"] == 1


def test_file_card_accepts_only_valid_structured_process_candidates():
    card = {
        "purpose": "Order rescheduling",
        "symbols": [], "dependencies": [], "side_effects": [], "risks": [],
        "tests": [], "keywords": [],
        "evidence": [{"field": "process_flow", "value": "Paid orders are checked",
                      "quote": "if not order.paid:"}],
    }
    flow = {
        "entry": "payment",
        "steps": [
            {"id": "payment", "title": "Check payment", "kind": "decision"},
            {"id": "reschedule", "title": "Reschedule order", "kind": "action"},
            {"id": "reject", "title": "Reject unpaid order", "kind": "terminal"},
        ],
        "transitions": [
            {"from": "payment", "to": "reschedule", "condition": "paid"},
            {"from": "payment", "to": "reject", "condition": "unpaid"},
        ],
    }
    valid = ProjectPreprocessor._valid_enriched_file_card
    assert valid({**card, "process_flow": flow})
    assert not valid({**card, "process_flow": {**flow, "entry": "missing"}})
    assert not valid({**card, "unexpected": True})


class _Noop:
    def _battery_context_budget_factor(self):
        return 1.0

    def __getattr__(self, name):
        return lambda *args, **kwargs: None


def test_background_worker_fails_closed_when_mode_module_is_unavailable(monkeypatch):
    monkeypatch.setattr("local_ai_hub.background_gpu._host_memory_admission", lambda: None)
    worker = object.__new__(IdleGPUWorker)
    worker.config = {"server": {"state_dir": "unused"}}
    worker.idle_seconds = 30.0
    monkeypatch.setitem(sys.modules, "local_ai_hub.operational_mode", SimpleNamespace())
    assert worker.ready() is False
    assert worker._configure_parallel_for_mode() is False
    assert worker._idle_grace() == 30.0
    worker._setup_lock = threading.RLock()
    worker._configure_parallel_for_mode = lambda: True
    result = worker.generate_many([{}], preprocessing=True)
    assert result[0]["success"] is False
    assert result[0]["error_code"] == "operational_mode_paused"


def test_file_card_enrichment_claim_and_finish_use_single_writer(tmp_path, monkeypatch):
    cfg = {
        "server": {"state_dir": str(tmp_path / "state")},
        "preprocessing": {"model": "configured-model"},
    }
    prep = ProjectPreprocessor(cfg, _Noop(), SimpleNamespace(index_reset=False, workspace_id=lambda path: "workspace"), _Noop(), _Noop(), RepositoryTools(cfg))
    try:
        def fail_connect():
            raise sqlite3.OperationalError("database is locked")

        with monkeypatch.context() as patch:
            patch.setattr(prep, "_connect", fail_connect)
            claim = prep._claim_file_card_enrichment("source-hash", "configured-model")
            assert claim is not None
            assert prep._finish_file_card_enrichment(claim, success=True)

        with closing(prep._connect()) as con:
            row = con.execute(
                "SELECT status, attempts FROM file_card_enrichment WHERE content_hash=?",
                ("source-hash",),
            ).fetchone()
        assert tuple(row) == ("complete", 1)
    finally:
        prep.close()


def test_file_card_store_uses_single_writer(tmp_path, monkeypatch):
    import sqlite3

    root = tmp_path / "project"
    root.mkdir()
    (root / "notes.md").write_text("A useful explanation of a project component.\n", encoding="utf-8")
    cfg = {
        "server": {"state_dir": str(tmp_path / "state")},
        "preprocessing": {
            "enabled": False, "model": "configured-model", "reject_temp_projects": False,
        },
    }
    prep = ProjectPreprocessor(cfg, _Noop(), SimpleNamespace(index_reset=False, workspace_id=lambda path: "workspace"), _Noop(), _Noop(), RepositoryTools(cfg))
    try:
        prep.enabled = True
        assert prep.register(str(root))["success"] is True
        assert prep._step_inventory(dict(prep._project_row(str(root)))) is True
        assert prep._step_hash(dict(prep._project_row(str(root)))) is True
        item = prep._find_next_files(str(root), 1)[0]
        assert item is not None
        source_hash = str(item["content_hash"])

        def fail_connect():
            raise sqlite3.OperationalError("database is locked")

        with monkeypatch.context() as patch:
            patch.setattr(prep, "_connect", fail_connect)
            assert prep._store_file_card(
                str(root), item, "card-key", {"purpose": "test"}, "deterministic-stub", source_hash,
            ) is True

        with closing(prep._connect()) as con:
            row = con.execute("SELECT card_key FROM file_refs WHERE root=? AND path=?", (str(root), item["path"])).fetchone()
            card = con.execute("SELECT content_hash FROM content_cards WHERE card_key=?", ("card-key",)).fetchone()
        assert row[0] == "card-key"
        assert card[0] == source_hash
    finally:
        prep.close()


def test_file_card_cache_updates_use_single_writer(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    (root / "notes.md").write_text("A useful explanation of a project component.\n", encoding="utf-8")
    cfg = {
        "server": {"state_dir": str(tmp_path / "state")},
        "preprocessing": {
            "enabled": False, "model": "configured-model", "reject_temp_projects": False,
            "exclusive": {"enrich_stub_cards": True},
        },
    }
    prep = ProjectPreprocessor(cfg, _Noop(), SimpleNamespace(index_reset=False, workspace_id=lambda path: "workspace"), _Noop(), _Noop(), RepositoryTools(cfg))
    try:
        prep.enabled = True
        assert prep.register(str(root))["success"] is True
        assert prep._step_inventory(dict(prep._project_row(str(root)))) is True
        assert prep._step_hash(dict(prep._project_row(str(root)))) is True
        item = prep._find_next_files(str(root), 1)[0]
        assert item is not None
        card_key = prep._content_card_key(str(item["content_hash"]))
        assert prep._store_file_card(
            str(root), item, card_key, {"purpose": "cached"}, prep._configured_preprocessing_model(), str(item["content_hash"]),
        ) is True

        monkeypatch.setattr(prep, "_valid_enriched_file_card", lambda _data: True)
        write_calls = []
        write_retry = prep._write_retry
        monkeypatch.setattr(prep, "_write_retry", lambda callback, **kwargs: (write_calls.append(callback), write_retry(callback, **kwargs))[1])
        with closing(prep._connect()) as con:
            cached_item = con.execute("SELECT * FROM file_refs WHERE root=? AND path=?", (str(root), item["path"])).fetchone()
        monkeypatch.setattr(prep, "_find_next_files", lambda _root, _limit, **_kwargs: [cached_item])
        prep._set_project(str(root), phase="files", force_refresh=0)
        row = dict(prep._project_row(str(root)))
        prep._step_file_card(row)
        assert any(callback.__name__ == "update_cache" for callback in write_calls), [
            callback.__name__ for callback in write_calls
        ]
    finally:
        prep.close()


def test_oversized_file_card_uses_single_writer(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    (root / "large.txt").write_text("x" * 100, encoding="utf-8")
    cfg = {
        "server": {"state_dir": str(tmp_path / "state")},
        "preprocessing": {
            "enabled": False, "model": "configured-model", "reject_temp_projects": False,
            "file_card_max_bytes": 50,
        },
    }
    prep = ProjectPreprocessor(cfg, _Noop(), SimpleNamespace(index_reset=False, workspace_id=lambda path: "workspace"), _Noop(), _Noop(), RepositoryTools(cfg))
    try:
        prep.enabled = True
        assert prep.register(str(root))["success"] is True
        assert prep._step_inventory(dict(prep._project_row(str(root)))) is True
        assert prep._step_hash(dict(prep._project_row(str(root)))) is True
        with closing(prep._connect()) as con:
            con.execute("UPDATE file_refs SET size=51 WHERE root=?", (str(root),))
            con.commit()
        monkeypatch.setattr(prep, "_find_next_files", lambda _root, _limit, **_kwargs: [])
        write_calls = []
        write_retry = prep._write_retry
        monkeypatch.setattr(prep, "_write_retry", lambda callback, **kwargs: (write_calls.append(callback), write_retry(callback, **kwargs))[1])
        prep._set_project(str(root), phase="files")
        row = dict(prep._project_row(str(root)))
        assert prep._step_file_card(row) is True
        assert any(callback.__name__ == "store_oversized" for callback in write_calls)
        with closing(prep._connect()) as con:
            assert con.execute("SELECT card_key FROM file_refs WHERE root=?", (str(root),)).fetchone()[0]
    finally:
        prep.close()


def test_file_selection_skips_blocked_enrichment_claims(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    (root / "failed.py").write_text("def failed(): return 1\n", encoding="utf-8")
    (root / "running.py").write_text("def running(): return 2\n", encoding="utf-8")
    (root / "complete.py").write_text("def complete(): return 4\n", encoding="utf-8")
    (root / "available.py").write_text("def available(): return 3\n", encoding="utf-8")
    cfg = {
        "server": {"state_dir": str(tmp_path / "state")},
        "preprocessing": {
            "enabled": False, "model": "configured-model", "reject_temp_projects": False,
            "exclusive": {"enrich_stub_cards": True},
        },
    }
    prep = ProjectPreprocessor(cfg, _Noop(), SimpleNamespace(index_reset=False, workspace_id=lambda path: "workspace"), _Noop(), _Noop(), RepositoryTools(cfg))
    try:
        prep.enabled = True
        assert prep.register(str(root))["success"] is True
        assert prep._step_inventory(dict(prep._project_row(str(root)))) is True
        assert prep._step_hash(dict(prep._project_row(str(root)))) is True
        model = prep._configured_preprocessing_model()
        pipeline = prep._file_card_pipeline_version()
        now = time.time()
        with closing(prep._connect()) as con:
            rows = {Path(row["path"]).name: row for row in con.execute("SELECT * FROM file_refs WHERE root=?", (str(root),))}
            for name in ("failed.py", "running.py", "complete.py", "available.py"):
                con.execute("UPDATE file_refs SET content_hash=? WHERE root=? AND path=?", (name, str(root), rows[name]["path"]))
            con.executemany(
                "INSERT INTO file_card_enrichment(content_hash,model,pipeline_version,status,attempts,retry_after,lease_until,last_error,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                [
                    ("failed.py", model, pipeline, "failed", 3, now + 900, 0, "retry limit", now),
                    ("running.py", model, pipeline, "running", 1, 0, now + 900, None, now),
                    ("complete.py", model, pipeline, "complete", 1, 0, 0, None, now),
                ],
            )
            con.commit()

        selected = {Path(row["path"]).name for row in prep._find_next_files(str(root), 64)}
        assert selected == {"available.py", "complete.py"}
        with closing(prep._connect()) as con:
            con.execute("UPDATE file_refs SET size=200000 WHERE path IN ('available.py', 'complete.py')")
            con.commit()
        # The deterministic pass handles oversized files before deferred enrichment.
        monkeypatch.setattr(prep, "_find_next_files", lambda *_args, **_kwargs: [])
        assert prep._step_file_card({"root": str(root), "phase": "files"}) is True
        with closing(prep._connect()) as con:
            attached_models = dict(con.execute(
                "SELECT f.path,c.model FROM file_refs f LEFT JOIN content_cards c ON f.card_key=c.card_key"
            ).fetchall())
        assert attached_models == {
            "failed.py": None, "running.py": None,
            "available.py": "deterministic-oversized", "complete.py": "deterministic-oversized",
        }
    finally:
        prep.close()


def test_metadata_only_worktree_waits_without_indexing_or_unregistering(tmp_path, monkeypatch):
    alias = tmp_path / ".codex" / "worktrees" / "old" / "project"
    (alias / ".serena").mkdir(parents=True)
    empty = tmp_path / ".codex" / "worktrees" / "new" / "project"
    empty.mkdir(parents=True)
    cfg = {"server": {"state_dir": str(tmp_path / "state")},
           "preprocessing": {"enabled": False, "reject_temp_projects": False}}
    prep = ProjectPreprocessor(cfg, _Noop(), SimpleNamespace(index_reset=False, workspace_id=lambda _: "workspace"),
                               _Noop(), _Noop(), RepositoryTools(cfg))
    try:
        prep.enabled = True
        assert prep.register(str(alias))["success"]
        assert prep.register(str(empty))["success"]
        inventory = prep.repo_tools.file_inventory
        calls = []
        def capture(root, **kwargs):
            calls.append(root)
            return inventory(root, **kwargs)
        monkeypatch.setattr(prep.repo_tools, "file_inventory", capture)
        monkeypatch.setattr(prep, "_background_work_allowed", lambda: True)
        monkeypatch.setattr(prep, "_yield", lambda: False)
        selected = prep._next_cpu_project()
        assert selected is not None and selected["root"] == str(empty)
        deferred = prep._project_row(str(alias))
        assert deferred is not None and deferred["phase"] == "inventory" and deferred["status"] == "waiting"
        assert calls == []
        assert prep._run_project_step(dict(deferred)) is None
        assert prep._step_inventory(dict(prep._project_row(str(empty))))
        assert calls == [str(empty)]
        prep._set_project(str(empty), status="complete", phase="complete")
        (alias / "main.py").write_text("value = 1\n", encoding="utf-8")
        selected = prep._next_cpu_project()
        assert selected is not None and selected["root"] == str(alias)
        assert prep._run_project_step(dict(selected))
        assert calls == [str(empty), str(alias)]
        assert prep._project_row(str(alias)) is not None
    finally:
        prep.close()


@pytest.mark.parametrize("scan_status,version_offset", [("complete", -1), ("authorization_unavailable", 0)])
def test_completed_watched_project_requeues_old_business_scan(tmp_path, monkeypatch, scan_status, version_offset):
    from local_ai_hub.preprocess_cards import BUSINESS_SOURCE_SCAN_VERSION, PROJECT_PROMPT_VERSION

    root = tmp_path / "project"
    root.mkdir()
    cfg = {"server": {"state_dir": str(tmp_path / "state")},
           "preprocessing": {"enabled": False, "reject_temp_projects": False}}
    prep = ProjectPreprocessor(cfg, _Noop(), SimpleNamespace(index_reset=False, workspace_id=lambda _: "workspace"),
                               _Noop(), _Noop(), RepositoryTools(cfg))
    try:
        prep.enabled = True
        assert prep.register(str(root))["success"]
        assert prep._step_inventory(dict(prep._project_row(str(root))))
        card = {"project_prompt_version": PROJECT_PROMPT_VERSION,
                "business_source_scan": {"version": BUSINESS_SOURCE_SCAN_VERSION + version_offset, "status": scan_status}}
        with closing(prep._connect()) as con:
            con.execute("INSERT OR REPLACE INTO project_cards(root,revision_hash,card_json,updated_at) VALUES(?,?,?,?)",
                        (str(root), "old", json.dumps(card), 0))
            con.execute("UPDATE projects SET status='complete',phase='complete',last_complete_at=1,"
                        "next_check_at=9999999999,retry_after=0 WHERE root=?", (str(root),))
            con.commit()
        prep._watcher_active = True
        prep._watched_roots = frozenset({str(root)})
        monkeypatch.setattr("local_ai_hub.repo_knowledge_discovery.source_business_scan_enabled", lambda *_: False)
        assert prep._next_cpu_project(rebalance=False) is None
        assert prep._project_row(str(root))["status"] == "complete"
        monkeypatch.setattr("local_ai_hub.repo_knowledge_discovery.source_business_scan_enabled", lambda *_: True)
        prep._business_scan_denied_until[str(root)] = 0
        assert prep._next_cpu_project(rebalance=False) is None
        scheduled = prep._project_row(str(root))
        assert (scheduled["status"], scheduled["phase"]) == ("queued", "project")
        # Periodic inventory also detects the version change without a file edit.
        monkeypatch.setattr("local_ai_hub.repo_knowledge_discovery.source_business_scan_enabled", lambda *_: False)
        assert prep._step_inventory(dict(scheduled, phase="inventory"))
        assert prep._project_row(str(root))["status"] == "complete"
        monkeypatch.setattr("local_ai_hub.repo_knowledge_discovery.source_business_scan_enabled", lambda *_: True)
        assert prep._step_inventory(dict(prep._project_row(str(root)), phase="inventory"))
        scheduled = prep._project_row(str(root))
        assert (scheduled["status"], scheduled["phase"]) == ("queued", "project")
    finally:
        prep.close()


def test_business_scan_reconciliation_advances_past_unauthorized_batch(tmp_path, monkeypatch):
    from local_ai_hub.preprocess_cards import BUSINESS_SOURCE_SCAN_VERSION

    cfg = {"server": {"state_dir": str(tmp_path / "state")},
           "preprocessing": {"enabled": False, "reject_temp_projects": False}}
    prep = ProjectPreprocessor(cfg, _Noop(), SimpleNamespace(index_reset=False, workspace_id=lambda _: "workspace"),
                               _Noop(), _Noop(), RepositoryTools(cfg))
    roots = [str(tmp_path / f"project-{index:02}") for index in range(33)]
    for root in roots:
        Path(root).mkdir()
    try:
        with closing(prep._connect()) as con:
            con.executemany("INSERT INTO projects(root,workspace,status,phase,registered_at,updated_at,next_check_at) "
                            "VALUES(?,'workspace','complete','complete',0,0,9999999999)", [(root,) for root in roots])
            con.executemany("INSERT INTO project_cards(root,revision_hash,card_json,updated_at) VALUES(?,'old',?,0)",
                            [(root, json.dumps({"business_source_scan": {"version": BUSINESS_SOURCE_SCAN_VERSION - 1}}))
                             for root in roots])
            con.commit()
        prep._watcher_active = True
        prep._watched_roots = frozenset(roots)
        monkeypatch.setattr("local_ai_hub.repo_knowledge_discovery.source_business_scan_enabled",
                            lambda _config, root: root == roots[-1])
        assert prep._next_cpu_project(rebalance=False) is None
        assert prep._project_row(roots[-1])["status"] == "complete"
        assert prep._next_cpu_project(rebalance=False) is None
        assert prep._project_row(roots[-1])["status"] == "queued"
        assert all(prep._project_row(root)["status"] == "complete" for root in roots[:-1])
    finally:
        prep.close()


@pytest.mark.parametrize("scan_status,version_offset", [("complete", -1), ("authorization_unavailable", 0)])
def test_old_business_scan_version_requeues_source_scan(tmp_path, monkeypatch, scan_status, version_offset):
    from local_ai_hub.preprocess_cards import BUSINESS_SOURCE_SCAN_VERSION, PROJECT_PROMPT_VERSION

    root = tmp_path / "project"
    root.mkdir()
    cfg = {"server": {"state_dir": str(tmp_path / "state")},
           "preprocessing": {"enabled": False, "reject_temp_projects": False}}
    prep = ProjectPreprocessor(cfg, _Noop(), SimpleNamespace(index_reset=False, workspace_id=lambda _: "workspace"),
                               _Noop(), _Noop(), RepositoryTools(cfg))
    try:
        card = {"project_prompt_version": PROJECT_PROMPT_VERSION,
                "business_source_scan": {"version": BUSINESS_SOURCE_SCAN_VERSION + version_offset,
                                         "status": scan_status, "after_path": "old.md", "scanned_files": 4}}
        with closing(prep._connect()) as con:
            con.execute("INSERT OR REPLACE INTO project_cards(root,revision_hash,card_json,updated_at) VALUES(?,?,?,?)",
                        (str(root), "old", json.dumps(card), 0))
            con.commit()
        monkeypatch.setattr("local_ai_hub.repo_knowledge_discovery.source_business_scan_enabled", lambda *_: True)
        captured = {}
        def capture_scan(_root, _existing, updated):
            captured.update(updated["business_source_scan"])
            return True
        monkeypatch.setattr(prep, "_step_business_source_scan", capture_scan)
        assert prep._step_project({"root": str(root), "phase": "project", "inventory_hash": "current"})
        assert captured == {"version": BUSINESS_SOURCE_SCAN_VERSION, "status": "pending",
                            "inventory_hash": "current", "after_path": "", "scanned_files": 0}
    finally:
        prep.close()


def test_unchanged_inventory_requeues_old_project_prompt(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    cfg = {"server": {"state_dir": str(tmp_path / "state")},
           "preprocessing": {"enabled": False, "reject_temp_projects": False}}
    prep = ProjectPreprocessor(cfg, _Noop(), SimpleNamespace(index_reset=False, workspace_id=lambda _: "workspace"),
                               _Noop(), _Noop(), RepositoryTools(cfg))
    try:
        prep.enabled = True
        assert prep.register(str(root))["success"]
        assert prep._step_inventory(dict(prep._project_row(str(root))))
        with closing(prep._connect()) as con:
            con.execute("INSERT OR REPLACE INTO project_cards(root,revision_hash,card_json,updated_at) VALUES(?,?,?,?)",
                        (str(root), "old", '{}', 0))
            con.execute("UPDATE projects SET status='complete',phase='inventory',last_complete_at=1 WHERE root=?", (str(root),))
            con.commit()
        assert prep._step_inventory(dict(prep._project_row(str(root))))
        assert prep._project_row(str(root))["phase"] == "project"
        from local_ai_hub.preprocess_cards import PROJECT_PROMPT_VERSION
        with closing(prep._connect()) as con:
            con.execute("UPDATE project_cards SET card_json=? WHERE root=?", (
                json.dumps({"project_prompt_version": PROJECT_PROMPT_VERSION, "synthesis_pending": True}), str(root)))
            con.execute("UPDATE projects SET status='complete',phase='inventory' WHERE root=?", (str(root),))
            con.commit()
        monkeypatch.setattr(prep, "_gpu_yield", lambda: True)
        assert prep._step_inventory(dict(prep._project_row(str(root))))
        assert prep._project_row(str(root))["phase"] == "complete"
        with closing(prep._connect()) as con:
            con.execute("UPDATE projects SET phase='inventory' WHERE root=?", (str(root),))
            con.commit()
        monkeypatch.setattr(prep, "_gpu_yield", lambda: False)
        assert prep._step_inventory(dict(prep._project_row(str(root))))
        assert prep._project_row(str(root))["phase"] == "project"
        # A healthy watcher normally skips periodic inventory. Deferred
        # synthesis must still wake when GPU admission changes.
        prep._watcher_active = True
        with closing(prep._connect()) as con:
            con.execute("UPDATE projects SET status='complete',phase='complete',next_check_at=0,retry_after=0 WHERE root=?", (str(root),))
            con.commit()
        monkeypatch.setattr(prep, "_gpu_yield", lambda: True)
        assert prep._next_cpu_project(rebalance=False) is None
        with closing(prep._connect()) as con:
            con.execute("UPDATE projects SET next_check_at=0 WHERE root=?", (str(root),))
            con.commit()
        monkeypatch.setattr(prep, "_gpu_yield", lambda: False)
        assert prep._next_cpu_project(rebalance=False) is None
        scheduled = prep._project_row(str(root))
        assert scheduled["status"] == "queued"
        assert scheduled["phase"] == "project"
        assert prep._next_gpu_project()["root"] == str(root)
    finally:
        prep.close()


def test_unchanged_inventory_does_not_skip_pending_stub_enrichment(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    (root / "notes.md").write_text("A useful explanation of a project component.\n", encoding="utf-8")
    cfg = {"server": {"state_dir": str(tmp_path / "state")},
               "preprocessing": {"enabled": False, "model": "configured-model", "reject_temp_projects": False,
                             "exclusive": {"enrich_stub_cards": True}}}
    rag = SimpleNamespace(index_reset=False, workspace_id=lambda path: "workspace")
    prep = ProjectPreprocessor(cfg, _Noop(), rag, _Noop(), _Noop(), RepositoryTools(cfg))
    try:
        prep.enabled = True
        assert prep.register(str(root))["success"] is True
        project = dict(prep._project_row(str(root)))
        assert prep._step_inventory(project) is True
        stub_key = path_file_card_key("hash", "deterministic-stub", str(root), "notes.md")
        with closing(prep._connect()) as con:
            con.execute("INSERT INTO content_cards(card_key,content_hash,model,analyzer_version,card_json,created_at,accessed_at,hits) VALUES(?,?,?,?,?,?,?,?)",
                        (stub_key, "hash", "deterministic-stub", PREPROCESS_ANALYZER_VERSION,
                         '{"epistemic_class":"deterministic_fact"}', 0, 0, 0))
            con.execute("UPDATE file_refs SET content_hash='hash',rag_hash='hash',needs_hash=0,card_key=? WHERE root=?", (stub_key, str(root)))
            con.execute("UPDATE projects SET status='complete',phase='inventory',last_complete_at=1 WHERE root=?", (str(root),))
            con.commit()
        row = dict(prep._project_row(str(root)))
        assert prep._step_inventory(row) is True
        assert prep._project_row(str(root))["phase"] != "complete"
        with closing(prep._connect()) as con:
            con.execute("UPDATE projects SET status='complete',phase='complete' WHERE root=?", (str(root),))
            con.commit()
        complete_status = prep.status(str(root))["projects"][0]
        assert complete_status["pending_stub_cards"] == 1
        assert "Index complete" in complete_status["active_detail"]
        assert "awaiting enrichment" in complete_status["active_detail"]
        assert "card enrichments remain" in complete_status["waiting_reason"]
        assert "100% ready" not in complete_status["active_detail"]
        snapshot = set_operational_mode(tmp_path / "state", "preprocessing")
        publish_preprocessing_ready(tmp_path / "state", snapshot)
        prep._consume_dirty_paths = lambda _root: {"notes.md"}
        prep._step_incremental_inventory = lambda *_args: (_ for _ in ()).throw(AssertionError("stub enrichment was skipped"))
        prep._set_project(str(root), phase="inventory")
        row = dict(prep._project_row(str(root)))
        assert prep._step_inventory(row) is True
        assert prep._project_row(str(root))["phase"] != "complete"
        with closing(prep._connect()) as con:
            con.execute("UPDATE projects SET status='running',phase='files' WHERE root=?", (str(root),))
            con.commit()
        prep.background_gpu = SimpleNamespace(ready=lambda: False)
        status = prep.status(str(root))["projects"][0]
        assert status["pending_stub_cards"] == 1
        assert status["phase_progress_pct"] == 0
        assert "Waiting" in status["waiting_reason"]
        assert "100% ready" not in status["active_detail"]
    finally:
        prep.close()


def test_exclusive_enriches_stub_without_removing_it_on_model_failure(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    (root / "notes.md").write_text("A useful explanation of a project component.\n", encoding="utf-8")
    cfg = {
        "server": {"state_dir": str(tmp_path / "state")},
        "preprocessing": {"enabled": False, "model": "configured-model", "disable_llm_card_synthesis": False,
                          "prefer_deterministic_cards": False, "exclusive": {"enrich_stub_cards": True}},
        "background_gpu": {"file_batch_size": 1},
    }
    result = [{"success": False, "error": "model unavailable"}]
    calls = []
    digest = hashlib.sha256((root / "notes.md").read_bytes()).hexdigest()
    stub_key = path_file_card_key(digest, "deterministic-stub", str(root), "notes.md")
    gpu = SimpleNamespace(ready=lambda: True, generate_many=lambda tasks, **kw: calls.append(kw) or result)
    prep = ProjectPreprocessor(cfg, _Noop(), SimpleNamespace(index_reset=False), _Noop(), _Noop(), RepositoryTools(cfg), background_gpu=gpu)
    try:
        with closing(prep._connect()) as con:
            con.execute("INSERT INTO content_cards(card_key,content_hash,model,analyzer_version,card_json,created_at,accessed_at,hits) VALUES(?,?,?,?,?,?,?,?)",
                            (stub_key, digest, "deterministic-stub", PREPROCESS_ANALYZER_VERSION,
                             '{"epistemic_class":"deterministic_fact"}', 0, 0, 0))
            con.execute("INSERT INTO content_cards(card_key,content_hash,model,analyzer_version,card_json,created_at,accessed_at,hits) VALUES(?,?,?,?,?,?,?,?)",
                            ("bad", digest, "configured-model", PREPROCESS_ANALYZER_VERSION, "{}", 0, 0, 10))
            con.execute("INSERT INTO file_refs(root,path,content_hash,size,needs_hash,generation,card_key,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                            (str(root), "notes.md", digest, 45, 0, 1, stub_key, 0))
            con.commit()
        assert len(prep._find_next_files(str(root), 1)) == 1
        assert prep._pending_stub_cards(str(root)) == 1
        snapshot = set_operational_mode(tmp_path / "state", "preprocessing")
        publish_preprocessing_ready(tmp_path / "state", snapshot)
        prep.cfg["exclusive"]["enrich_stub_cards"] = False
        assert prep._find_next_files(str(root), 1) == []
        assert prep._pending_stub_cards(str(root)) == 0
        prep.cfg["exclusive"]["enrich_stub_cards"] = True
        assert prep._pending_stub_cards(str(root)) == 1
        assert len(prep._find_next_files(str(root), 1)) == 1
        read_file = prep.repo_tools.file_slice
        monkeypatch.setattr(prep.repo_tools, "file_slice", lambda *args, **kwargs: {"success": False})
        assert prep._step_file_card({"root": str(root), "phase": "file_card_enrichment"}) is False
        with closing(prep._connect()) as con:
            assert con.execute("SELECT card_key FROM file_refs WHERE root=?", (str(root),)).fetchone()[0] == stub_key
        monkeypatch.setattr(prep.repo_tools, "file_slice", read_file)
        assert prep._step_file_card({"root": str(root), "phase": "file_card_enrichment"}) is False
        with closing(prep._connect()) as con:
            assert con.execute("SELECT card_key FROM file_refs WHERE root=?", (str(root),)).fetchone()[0] == stub_key
            enrichment = con.execute(
                "SELECT status,attempts,last_error FROM file_card_enrichment WHERE content_hash=?",
                (digest,),
            ).fetchone()
            assert tuple(enrichment) == ("failed", 1, "model unavailable")
            assert con.execute("SELECT COUNT(*) FROM content_cards WHERE card_key=?", (stub_key,)).fetchone()[0] == 1
            con.execute("UPDATE file_card_enrichment SET status='pending',attempts=0,retry_after=0 WHERE content_hash=?", (digest,))
            con.commit()
        result[:] = [{"success": True, "data": {"purpose": "malformed"}}]
        assert prep._step_file_card({"root": str(root), "phase": "file_card_enrichment"}) is False
        with closing(prep._connect()) as con:
            assert con.execute("SELECT card_key FROM file_refs WHERE root=?", (str(root),)).fetchone()[0] == stub_key
            con.execute("UPDATE file_card_enrichment SET status='pending',attempts=0,retry_after=0 WHERE content_hash=?", (digest,))
            con.execute("UPDATE file_refs SET card_key=NULL WHERE root=?", (str(root),))
            con.commit()
        assert prep._step_file_card({"root": str(root), "phase": "file_card_enrichment"}) is True
        with closing(prep._connect()) as con:
            fallback_key = con.execute("SELECT card_key FROM file_refs WHERE root=?", (str(root),)).fetchone()[0]
            assert con.execute("SELECT model FROM content_cards WHERE card_key=?", (fallback_key,)).fetchone()[0] == "deterministic-stub"
            con.execute("UPDATE file_card_enrichment SET status='pending',attempts=0,retry_after=0 WHERE content_hash=?", (digest,))
            con.commit()
        result[:] = [{"success": True, "model": "wrong-model", "data": {"purpose": "documented component", "symbols": [], "dependencies": [],
                                                                           "side_effects": [], "risks": [], "tests": [], "keywords": []}}]
        assert prep._step_file_card({"root": str(root), "phase": "file_card_enrichment"}) is False
        with closing(prep._connect()) as con:
            assert con.execute("SELECT card_key FROM file_refs WHERE root=?", (str(root),)).fetchone()[0] == fallback_key
            con.execute("UPDATE file_card_enrichment SET status='pending',attempts=0,retry_after=0 WHERE content_hash=?", (digest,))
            con.commit()
        result[0]["model"] = "configured-model"
        result[0]["data"]["evidence"] = [{
            "field": "purpose", "value": "documented component",
            "quote": "A useful explanation of a project component.",
        }]
        assert prep._step_file_card({"root": str(root), "phase": "file_card_enrichment"}) is True
        with closing(prep._connect()) as con:
            attached = con.execute("SELECT card_key FROM file_refs WHERE root=?", (str(root),)).fetchone()[0]
            assert attached != stub_key
            assert con.execute("SELECT COUNT(*) FROM content_cards WHERE card_key=?", (fallback_key,)).fetchone()[0] == 1
        assert prep._pending_stub_cards(str(root)) == 0
        assert calls == [{"preprocessing": True}] * 5
    finally:
        prep.close()


@pytest.mark.parametrize(
    "schema_fallback",
    [None, "deferred", "preempted", "cached", "model-fallback", "model-circuit-open", "backend-repeat-limit", "disabled", "malformed-disabled", "malformed-count", "outcome-unknown", "truncated", "bounded"],
)
def test_disabled_background_gpu_uses_scheduler_for_stub_enrichment(tmp_path, schema_fallback, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    source = b"A useful explanation of a project component.\n"
    (root / "notes.md").write_bytes(source)
    cfg = {
        "server": {"state_dir": str(tmp_path / "state")},
        "preprocessing": {"enabled": False, "model": "configured-model", "disable_llm_card_synthesis": False,
                          "prefer_deterministic_cards": False, "refiner_model": "schema-model", "draft_model": "preprocess-alt", "cascade_enabled": True, "exclusive": {"enrich_stub_cards": True}},
        "models": {"fast_code": "forbidden-fast", "heavy_code": "forbidden-heavy"},
        "background_gpu": {"enabled": False, "file_batch_size": 1},
    }
    if schema_fallback == "disabled":
        cfg["resilience"] = {"model_fallback_enabled": False}
    elif schema_fallback == "malformed-disabled":
        cfg["resilience"] = {"model_fallback_enabled": "false"}
    elif schema_fallback == "malformed-count":
        cfg["resilience"] = {"max_model_fallbacks": "2"}
    elif schema_fallback == "bounded":
        cfg["resilience"] = {"max_model_fallbacks": 1}
    digest = hashlib.sha256(source).hexdigest()
    stub_key = path_file_card_key(digest, "deterministic-stub", str(root), "notes.md")
    fallback_calls = []
    gpu = SimpleNamespace(
        enabled=False,
        ready=lambda: False,
        generate_many=lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("disabled GPU worker used")),
    )
    prep = ProjectPreprocessor(cfg, _Noop(), SimpleNamespace(index_reset=False), _Noop(), _Noop(),
                               RepositoryTools(cfg), background_gpu=gpu)
    # Keep configured draft model in the fallback graph but isolate this test to
    # the scheduled enrichment attempt and its explicit fallback behavior.
    prep._configured_preprocessing_draft_model = lambda: ""
    try:
        with closing(prep._connect()) as con:
            con.execute(
            "INSERT INTO content_cards(card_key,content_hash,model,analyzer_version,card_json,created_at,accessed_at,hits) VALUES(?,?,?,?,?,?,?,?)",
                (stub_key, digest, "deterministic-stub", PREPROCESS_ANALYZER_VERSION,
                 '{"epistemic_class":"deterministic_fact"}', 0, 0, 0),
            )
            con.execute(
                "INSERT INTO file_refs(root,path,content_hash,size,needs_hash,generation,card_key,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                (str(root), "notes.md", digest, len(source), 0, 1, stub_key, 0),
            )
            con.commit()
        snapshot = set_operational_mode(tmp_path / "state", "preprocessing")
        publish_preprocessing_ready(tmp_path / "state", snapshot)

        def successful(model):
            return {"success": True, "model": model, "data": _enriched_card(source.decode().strip())}

        def fallback(*args, **kwargs):
            fallback_calls.append(args)
            assert args[3] == FILE_CARD_GENERATION_SCHEMA
            assert kwargs.get("allow_model_fallback", False) is False
            if schema_fallback in {"outcome-unknown", "truncated", "bounded", "malformed-disabled", "malformed-count"}:
                return {
                    "success": False, "model": args[0], "error_code": "invalid_preprocess_json",
                    "outcome_unknown": schema_fallback == "outcome-unknown",
                    "output_truncated": schema_fallback == "truncated",
                    "stop_reason": "length" if schema_fallback == "truncated" else "stop",
                }
            if schema_fallback:
                if schema_fallback == "model-fallback":
                    if args[0] == "configured-model":
                        return {"success": False, "model": "schema-model", "error_code": "invalid_preprocess_json"}
                    assert args[0] == "preprocess-alt"
                    return successful("preprocess-alt")
                if schema_fallback == "model-circuit-open":
                    if args[0] == "configured-model":
                        return {"success": False, "model": "configured-model", "error_code": "invalid_preprocess_json"}
                    if args[0] == "schema-model":
                        raise _RetryablePreprocessingError(
                            "preprocessing model circuit is open: schema-model",
                            retry_after_seconds=60,
                            error_code="model_circuit_open",
                        )
                    assert args[0] == "preprocess-alt"
                    return successful("preprocess-alt")
                if schema_fallback == "backend-repeat-limit":
                    if args[0] == "configured-model":
                        return {"success": False, "model": "configured-model", "error_code": "invalid_preprocess_json"}
                    if args[0] == "schema-model":
                        return {
                            "success": False,
                            "model": "schema-model",
                            "error": "HTTP 500: prediction aborted, token repeat limit reached",
                            "retryable": True,
                        }
                    assert args[0] == "preprocess-alt"
                    return successful("preprocess-alt")
                if args[0] == "configured-model":
                    card = _enriched_card(source.decode().strip())
                    card["purpose"] = "x" * (CARD_SCHEMA["properties"]["purpose"]["maxLength"] + 1)
                    return {"success": True, "model": "configured-model", "data": card}
                assert args[0] == "schema-model"
                if schema_fallback == "deferred":
                    raise _RetryablePreprocessingError("schema fallback deferred", retry_after_seconds=5)
                if schema_fallback == "cached":
                    return successful("schema-model")
                return {"success": False, "preempted": True}
            return successful("configured-model")

        prep._run_background_generate = fallback
        if schema_fallback:
            prep.services = SimpleNamespace(
                _battery_context_budget_factor=lambda: 1.0,
                _fallback_models=lambda _model: ["forbidden-fast", "forbidden-heavy"],
            )
        if schema_fallback in {"disabled", "malformed-disabled", "malformed-count", "outcome-unknown", "truncated", "bounded"}:
            prep._step_file_card({"root": str(root), "phase": "file_card_enrichment"})
            expected = ["configured-model", "schema-model"] if schema_fallback == "bounded" else ["configured-model"]
            assert [call[0] for call in fallback_calls] == expected
            with closing(prep._connect()) as con:
                assert con.execute("SELECT card_key FROM file_refs WHERE root=?", (str(root),)).fetchone()[0] == stub_key
            return
        if schema_fallback == "cached":
            assert prep._claim_file_card_enrichment(digest, "configured-model")
            with closing(prep._connect()) as con:
                con.execute("UPDATE file_card_enrichment SET status='pending', attempts=2")
                con.commit()
            assert prep._step_file_card({"root": str(root), "phase": "file_card_enrichment"}) is True
            second = tmp_path / "other-worktree"
            second.mkdir()
            (second / "notes.md").write_bytes(source)
            _card_ref(prep, second, "notes.md", source)
            write = prep._write_retry

            def rollback_then_retry(operation, **kwargs):
                with closing(prep._connect()) as con:
                    con.execute("BEGIN")
                    operation(con)
                    con.rollback()
                return write(operation, **kwargs)

            with monkeypatch.context() as patch:
                patch.setattr(prep, "_write_retry", rollback_then_retry)
                assert prep._step_file_card({"root": str(second), "phase": "file_card_enrichment"}) is True
            with closing(prep._connect()) as con:
                rows = con.execute(
                    "SELECT f.card_key,c.model,c.hits FROM file_refs f JOIN content_cards c ON c.card_key=f.card_key"
                ).fetchall()
                assert [tuple(row) for row in rows] == [(prep._content_card_key(digest), "schema-model", 1)] * 2
            assert [call[0] for call in fallback_calls] == ["configured-model", "schema-model"]

            (second / "stale.md").write_bytes(source)
            _card_ref(prep, second, "stale.md", source)
            select = prep._find_next_files

            def select_then_change(root_key, limit, **kwargs):
                selected = select(root_key, limit, **kwargs)
                updated_source = b"A new revision.\n"
                (second / "stale.md").write_bytes(updated_source)
                with closing(prep._connect()) as con:
                    con.execute("UPDATE file_refs SET content_hash=? WHERE root=? AND path='stale.md'",
                                (hashlib.sha256(updated_source).hexdigest(), root_key))
                    con.commit()
                return selected

            with monkeypatch.context() as patch:
                patch.setattr(prep, "_find_next_files", select_then_change)
                assert prep._step_file_card({"root": str(second), "phase": "file_card_enrichment"}) is False
            with closing(prep._connect()) as con:
                assert con.execute("SELECT card_key FROM file_refs WHERE path='stale.md'").fetchone()[0] is None

            prep.cfg.update(refiner_model="", draft_model="")
            prep._run_background_generate = lambda model, *_args, **_kwargs: successful(model)
            (second / "copy.md").write_bytes(source)
            _card_ref(prep, second, "copy.md", source)
            assert prep._step_file_card({"root": str(second), "phase": "file_card_enrichment"}) is True
            with closing(prep._connect()) as con:
                assert con.execute(
                    "SELECT c.model FROM file_refs f JOIN content_cards c ON c.card_key=f.card_key WHERE f.path='copy.md'"
                ).fetchone()[0] == "configured-model"
            return
        if schema_fallback in {"model-fallback", "model-circuit-open", "backend-repeat-limit"}:
            assert prep._step_file_card({"root": str(root), "phase": "file_card_enrichment"}) is True
            expected = (
                ["configured-model", "schema-model", "preprocess-alt"]
                if schema_fallback in {"model-circuit-open", "backend-repeat-limit"}
                else ["configured-model", "preprocess-alt"]
            )
            assert [call[0] for call in fallback_calls] == expected
            with closing(prep._connect()) as con:
                row = con.execute(
                    "SELECT c.model FROM file_refs f JOIN content_cards c ON c.card_key=f.card_key WHERE f.root=?",
                    (str(root),),
                ).fetchone()
            assert row[0] == "preprocess-alt"
            return
        if schema_fallback:
            before = time.time()
            if schema_fallback == "deferred":
                with pytest.raises(_RetryablePreprocessingError, match="schema fallback deferred"):
                    prep._step_file_card({"root": str(root), "phase": "file_card_enrichment"})
            else:
                prep._step_file_card({"root": str(root), "phase": "file_card_enrichment"})
            assert len(fallback_calls) == 2
            with closing(prep._connect()) as con:
                row = con.execute(
                    "SELECT status, attempts, lease_until, retry_after FROM file_card_enrichment WHERE content_hash=?",
                    (digest,),
                ).fetchone()
            assert tuple(row[:3]) == ("pending", 0, 0)
            delay = 5 if schema_fallback == "deferred" else 0
            assert before + delay <= row["retry_after"] <= time.time() + delay
            return
        assert prep._step_file_card({"root": str(root), "phase": "file_card_enrichment"}) is True
        assert len(fallback_calls) == 1
        with closing(prep._connect()) as con:
            row = con.execute(
                "SELECT c.model,c.card_json FROM file_refs f JOIN content_cards c ON c.card_key=f.card_key WHERE f.root=?",
                (str(root),),
            ).fetchone()
        assert row[0] == "configured-model"
        assert "Verified source summary" in row[1]
    finally:
        prep.close()


@pytest.mark.parametrize("stop_reason", ["stop", "length", "rejected"])
def test_disabled_background_gpu_generation_uses_foreground_scheduler(tmp_path, monkeypatch, stop_reason):
    cfg = {
        "_execution_manifest": {},
        "server": {"state_dir": str(tmp_path / "state")},
        "preprocessing": {"model": "configured-model"},
        "background_gpu": {"enabled": False},
    }
    submitted = []

    class Scheduler:
        def foreground_busy(self):
            return False

        def submit(self, model, *, execute, **kwargs):
            submitted.append((model, kwargs))
            return execute()

    class Policy:
        def profile(self, *_args, **_kwargs):
            return SimpleNamespace(prompt_budget_tokens=4096)

        def apply_payload(self, _model, payload, **_kwargs):
            return payload, SimpleNamespace(prompt_budget_tokens=4096)

    class Runtime:
        def request_interruptible(self, endpoint, payload, *_args, **_kwargs):
            from local_ai_hub.execution_admission import admit_transport
            assert admit_transport(self, endpoint, payload, provider="ollama") is None
            if stop_reason == "rejected":
                return {"success": False, "error": "context rejected", "error_code": "context_budget_exceeded",
                        "terminal": True, "retryable": False, "operation_not_started": True}
            return {
                "response": json.dumps(_enriched_card()), "done": True, "done_reason": stop_reason,
            }

    gpu = SimpleNamespace(
        enabled=False,
        generate=lambda **_kwargs: (_ for _ in ()).throw(AssertionError("disabled GPU worker used")),
    )
    services = SimpleNamespace(model_policy=Policy(), _battery_context_budget_factor=lambda: 1.0)
    prep = ProjectPreprocessor(cfg, services, _Noop(), Scheduler(), Runtime(), RepositoryTools(cfg), background_gpu=gpu)
    try:
        prep._gpu_yield = lambda: False
        import local_ai_hub.operational_mode as operational_mode
        monkeypatch.setattr(
            operational_mode,
            "load_operational_mode",
            lambda _state_dir: SimpleNamespace(mode="active", degraded=False),
        )
        monkeypatch.setattr(operational_mode, "preprocessing_mode_ready", lambda *_args: True)
        monkeypatch.setattr(operational_mode, "operational_mode_gate_error", lambda *_args: None)
        from local_ai_hub.request_budget import ExecutionBudget, execution_budget_scope
        budget = ExecutionBudget.from_request(cfg)
        with execution_budget_scope(budget):
            result = prep._run_background_generate("configured-model", "prompt", "system", {"type": "object"}, 32, "preprocess:file-card")
        assert budget.snapshot()["usage"]["physical_calls"] == 1
        assert result["success"] is (stop_reason == "stop"), result
        assert result["model"] == "configured-model"
        if stop_reason == "length":
            assert result["error_code"] == "model_output_truncated"
            assert result["terminal"] is True
        if stop_reason == "rejected":
            assert result["error_code"] == "context_budget_exceeded"
            assert result["terminal"] and result["retryable"] is False
            assert result["operation_not_started"]
        assert len(submitted) == 1
        assert submitted[0][0] == "configured-model"
        assert submitted[0][1]["background"] is True
    finally:
        prep.close()


def test_disabled_background_gpu_can_still_use_ready_cpu_fallback():
    calls = []
    gpu = SimpleNamespace(
        enabled=False,
        ready=lambda: True,
        generate=lambda **kwargs: calls.append(kwargs) or {"success": True, "model": "cpu-model"},
    )
    prep = object.__new__(ProjectPreprocessor)
    prep.config = {"server": {}}
    prep.cfg = {}
    prep.background_gpu = gpu
    prep._gpu_yield = lambda: False
    result = prep._run_background_generate("cpu-model", "prompt", "system", {}, 16, "preprocess:file-card")
    assert result["success"] is True
    assert len(calls) == 1
    assert calls[0]["preprocessing"] is True


@pytest.mark.parametrize("source", ["preprocess:file-card", "preprocess:module", "preprocess:project"])
def test_cpu_only_cooldown_does_not_dispatch_generic_generation(source):
    def forbidden(*_args, **_kwargs):
        pytest.fail("CPU-only cooldown must not dispatch any generation")
    prep = object.__new__(ProjectPreprocessor)
    prep.config = {"server": {}}
    prep.cfg = {}
    prep.background_gpu = SimpleNamespace(enabled=False, cpu_fallback_enabled=True,
        model="cpu-model", ready=lambda: False, generate=forbidden)
    prep.services = SimpleNamespace(_generate=forbidden)
    prep._gpu_yield = lambda: False
    result = prep._run_background_generate("cpu-model", "prompt", "system", {}, 16, source)
    assert result["success"] is False and result["preempted"] is True
    assert result["operation_not_started"] is True and result["request_not_sent"] is True
    assert result["retryable"] is True


def test_module_preprocessing_uses_deterministic_card_without_model_qualification():
    calls = []
    stored = []
    prep = object.__new__(ProjectPreprocessor)
    prep.config = {"_execution_manifest": {}}
    prep.cfg = {"module_max_files": 80}
    prep.background_gpu = SimpleNamespace(
        ready=lambda: True,
        generate_many=lambda *_args, **_kwargs: calls.append("generate_many"),
    )
    prep.deterministic = SimpleNamespace(module_card=lambda *_args: {
        "success": True,
        "confidence": 1,
        "card": {"purpose": "module docs; 1 files"},
    })
    prep._stats_lock = threading.Lock()
    prep._stats = {"deterministic_module_hits": 0}
    prep._modules_needing_card = lambda _root, *, prefix_limit=None, needed_limit=None: [("docs", "revision", [{
        "path": "README.md", "card": {"purpose": "project overview", "epistemic_class": "deterministic_fact"},
    }])]
    prep._derived_epistemic_class = lambda _cards: "deterministic_fact"
    prep._store_module_card = lambda *args: stored.append(args)
    assert prep._step_module({"root": "project", "phase": "modules"}) is True

    assert calls == []
    assert len(stored) == 1
    assert stored[0][3]["epistemic_class"] == "deterministic_fact"
    assert stored[0][3]["purpose"] == "module docs; 1 files"


def _card_ref(prep, root, path, source, card_key=None):
    digest = hashlib.sha256(source).hexdigest()
    with closing(prep._connect()) as con:
        con.execute(
            "INSERT INTO file_refs(root,path,content_hash,size,generation,card_key,updated_at) VALUES(?,?,?,?,?,?,?)",
            (str(root), path, digest, len(source), 1, card_key, 0),
        )
        con.commit()
    return digest


def _business_logic_card_row(root, path, source, card, *, model="business-model"):
    digest = hashlib.sha256(source).hexdigest()
    return {
        "path": path,
        "content_hash": digest,
        "card_key": path_file_card_key(digest, model, str(root), path),
        "model": model,
        "card_json": json.dumps(card),
    }


def test_project_business_inventory_includes_source_guards_without_model(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    source = b"def export(member):\n    if not member.active:\n        raise PermissionError()\n    return member.data\n"
    (root / "export.py").write_bytes(source)
    row = _business_logic_card_row(root, "export.py", source, {}, model="deterministic")
    result = _project_business_logic_evidence(str(root), [row], total_files=1)
    guard, process = result["evidence"]
    assert guard["source_kind"] == "python_guard"
    assert "member.active" in guard["statement"]
    assert process["source_kind"] == "python_call_sequence"
    assert "raise PermissionError()" in process["statement"]
    assert "return member.data" in process["statement"]
    (root / "export.py").write_bytes(source.replace(b"active", b"verified"))
    assert _refresh_project_business_logic_freshness(str(root), result)["evidence"] == []


def test_project_business_inventory_includes_documented_requirements(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    source = b"# Shipping\n\n- Orders must be paid before shipping.\n"
    (root / "shipping.md").write_bytes(source)
    row = _business_logic_card_row(root, "shipping.md", source, {}, model="deterministic")
    result = _project_business_logic_evidence(str(root), [row], total_files=1)
    evidence, = result["evidence"]
    assert evidence["source_kind"] == "document_requirement"
    assert "Orders must be paid" in evidence["statement"]
    assert "verify runtime behavior" in evidence["statement"]
    (root / "shipping.md").write_bytes(source.replace(b"paid", b"approved"))
    assert _refresh_project_business_logic_freshness(str(root), result)["evidence"] == []


def test_project_business_inventory_includes_scenario_expectations(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    source = ("Feature: Shipping\r\n"
              "  Scenario: Paid order ships\r\n"
              "    Given an order is paid\r\n"
              "    When shipping starts\r\n"
              "    Then a label is issued\r\n"
              "\r\n"
              "  Scenario Outline: Reject unpaid orders\r\n"
              "    When <status> is submitted\r\n"
              "    Then shipping is rejected\r\n"
              "    Examples:\r\n"
              "      | status |\r\n"
              "      | unpaid |\r\n").encode()
    (root / "shipping.feature").write_bytes(source)
    row = _business_logic_card_row(root, "shipping.feature", source, {}, model="deterministic")
    result = _project_business_logic_evidence(str(root), [row], total_files=1)
    evidence = result["evidence"]
    assert len(evidence) == 2
    assert all(item["source_kind"] == "scenario_expectation" for item in evidence)
    assert "Then a label is issued" in evidence[0]["source"]["quote"]
    assert all("| unpaid |" not in item["source"]["quote"] for item in evidence)
    assert "execution unverified" in evidence[0]["statement"]
    (root / "shipping.feature").write_bytes(source.replace(b"label", b"receipt"))
    assert _refresh_project_business_logic_freshness(str(root), result)["evidence"] == []


def test_scenario_expectations_reject_unverified_and_non_scenario_text(tmp_path):
    from local_ai_hub.source_business_scenarios import scenario_expectation_evidence

    source = (b'Feature: Example\n  Scenario: No outcome\n    Given a customer\n'
              b'  \"\"\"\n  Scenario: Embedded\n    Then fake\n  \"\"\"\n'
              b'  Scenario: Real\n    Then the order is accepted\n')
    path = tmp_path / "example.feature"
    path.write_bytes(source)
    digest = hashlib.sha256(source).hexdigest()
    found = scenario_expectation_evidence(path, digest, 16)
    assert len(found) == 1 and "Scenario: Real" in found[0]["quote"]
    assert scenario_expectation_evidence(path, "0" * 64, 16) is None


def test_czech_scenario_expectations_are_bounded(tmp_path):
    from local_ai_hub.source_business_scenarios import scenario_expectation_evidence

    source = ("Funkce: Doprava\n  Scénář: Zaplacená objednávka\n"
              "    Pokud je objednávka zaplacená\n    Pak se odešle\n"
              "  Scénář: Druhá\n    Pak se zobrazí stav\n").encode("utf-8")
    path = tmp_path / "shipping.feature"
    path.write_bytes(source)
    found = scenario_expectation_evidence(path, hashlib.sha256(source).hexdigest(), 1)
    assert len(found) == 1 and "Pak se odešle" in found[0]["quote"]


def test_scenario_step_links_are_exposed_through_knowledge_query(tmp_path):
    from local_ai_hub.http_routes_post import attach_project_business_logic_draft
    from local_ai_hub.repo_knowledge import query_repository_knowledge

    root = tmp_path / "project"
    root.mkdir()
    sources = {"shipping.feature": b"Feature: Shipping\n Scenario: Ship\n Then a label is issued\n",
               "steps.py": b"from pytest_bdd import then\n@then('a label is issued')\ndef label(): pass\n"}
    sources.update({f"z{i}.py": b"pass\n" for i in range(8)})
    cfg = {"server": {"state_dir": str(tmp_path / "state")},
           "preprocessing": {"enabled": False, "model": "business-model", "reject_temp_projects": False},
           "security": {"allowed_roots": [str(root)]}}
    services = SimpleNamespace(repo_profile=lambda _root: {}, repo_map=lambda *_args: {})
    prep = ProjectPreprocessor(cfg, services, SimpleNamespace(index_reset=False, workspace_id=lambda _root: "workspace"),
                               _Noop(), _Noop(), RepositoryTools(cfg), background_gpu=SimpleNamespace(ready=lambda: True))
    try:
        key = str(root)
        prep.enabled = True
        assert prep.register(key)["success"]
        for path, data in sources.items():
            (root / path).write_bytes(data)
            _card_ref(prep, root, path, data)
        command = "business logic source page 0"
        result = query_repository_knowledge(cfg, {"root": key, "query": command})
        projected = attach_project_business_logic_draft(key, command, result, prep)
        links = projected["business_logic_source_page"]["scenario_links"]
        assert links["links"], links
        assert links["links"][0]["definition"]["symbol"] == "label"
        assert links["links"][0]["runtime_verified"] is False
        command = links["next_query"]
        result = query_repository_knowledge(cfg, {"root": key, "query": command})
        assert attach_project_business_logic_draft(key, command, result, prep)["business_logic_source_page"]["scenario_links"]["links"] == []
        (root / "shipping.feature").write_bytes(b"changed")
        assert prep.project_business_scenario_links(key, {"business_logic": {
            "epistemic_class": "llm_draft", "evidence": [{"source_kind": "scenario_expectation", "id": "x", "source": {
                "path": "shipping.feature", "content_digest": hashlib.sha256(sources["shipping.feature"]).hexdigest(),
                "quote": "Scenario: Ship"}}]}})["status"] == "source_changed"
    finally:
        prep.close()


def test_project_business_inventory_preserves_return_decision_kind(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    source = b"def allowed(balance):\n    return balance >= 0\n"
    (root / "policy.py").write_bytes(source)
    row = _business_logic_card_row(root, "policy.py", source, {}, model="deterministic")
    evidence, = _project_business_logic_evidence(str(root), [row], total_files=1)["evidence"]
    assert evidence["source_kind"] == "python_return_decision"


def test_project_business_inventory_includes_arithmetic_return(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    source = b"def total(quantity, unit_price):\n    return quantity * unit_price\n"
    path = root / "pricing.py"
    path.write_bytes(source)
    row = _business_logic_card_row(root, "pricing.py", source, {}, model="deterministic")
    evidence, = _project_business_logic_evidence(str(root), [row], total_files=1)["evidence"]
    assert evidence["source_kind"] == "python_return_expression"
    assert evidence["source"]["quote"] == "return quantity * unit_price"
    assert "Verify its domain meaning" in evidence["statement"]
    path.write_bytes(source.replace(b"*", b"+"))
    assert _project_business_logic_evidence(str(root), [row], total_files=1)["evidence"] == []


def test_project_business_inventory_includes_returned_local_calculation(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    source = (
        b"def total(qty, price):\n"
        b"    amount: float = qty * price\n"
        b"    return amount\n"
        b"def changed(qty, price):\n"
        b"    amount = qty * price\n"
        b"    amount = 0\n"
        b"    return amount\n"
    )
    path = root / "pricing.py"
    path.write_bytes(source)
    row = _business_logic_card_row(root, "pricing.py", source, {}, model="deterministic")
    evidence, = _project_business_logic_evidence(str(root), [row], total_files=1)["evidence"]
    assert evidence["source_kind"] == "python_return_expression"
    assert evidence["source"]["quote"] == "amount: float = qty * price\n    return amount"
    assert evidence["source"]["start_line"] == 2
    assert "then returned" in evidence["statement"]
    path.write_bytes(source.replace(b"qty * price", b"qty + price"))
    assert _project_business_logic_evidence(str(root), [row], total_files=1)["evidence"] == []


@pytest.mark.parametrize("filename,source", [
    ("price.js", "function total(qty, price) { return qty * price; }"),
    ("price.ts", "function total(qty: number, price: number) { return qty * price; }"),
    ("Price.java", "class Price { int total(int qty, int price) { return qty * price; } }"),
    ("Price.cs", "class Price { int Total(int qty, int price) { return qty * price; } }"),
    ("price.go", "package price\nfunc total(qty int, price int) int { return qty * price }"),
    ("price.rs", "fn total(qty: i32, price: i32) -> i32 { qty * price }"),
])
def test_project_business_inventory_includes_parsed_arithmetic(tmp_path, filename, source):
    pytest.importorskip("tree_sitter_language_pack")
    data = source.encode("utf-8")
    (tmp_path / filename).write_bytes(data)
    row = _business_logic_card_row(tmp_path, filename, data, {}, model="deterministic")
    result = _project_business_logic_evidence(str(tmp_path), [row], total_files=1)
    evidence = [item for item in result["evidence"] if item.get("source_kind") == "parsed_return_expression"]
    assert len(evidence) == 1
    assert "qty * price" in evidence[0]["source"]["quote"]


def test_documented_requirements_with_repeated_quotes_keep_line_evidence(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    source = b"- Orders must be paid.\r\n\r\n- Orders must be paid.\r\n"
    (root / "rules.md").write_bytes(source)
    row = _business_logic_card_row(root, "rules.md", source, {}, model="deterministic")
    result = _project_business_logic_evidence(str(root), [row], total_files=1)
    evidence, = result["evidence"]
    assert evidence["source"]["start_line"] == 1
    assert evidence["source_kind"] == "document_requirement"


def test_project_business_inventory_keeps_source_and_model_provenance_separate(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    source = b'def pay(order):\n    if order.status == "pending":\n        order.status = "paid"\n'
    (root / "orders.py").write_bytes(source)
    card = {"business_rules": ["Model interpretation"], "evidence": [{
        "field": "business_rules", "value": "Model interpretation", "quote": 'order.status = "paid"',
        "source_kind": "deterministic_fact",
    }]}
    row = _business_logic_card_row(root, "orders.py", source, card)
    inventory = _project_business_logic_evidence(str(root), [row], total_files=1)
    assert any(item["kind"] == "process" for item in inventory["evidence"])
    model_claim = next(item for item in inventory["evidence"] if item["statement"] == "Model interpretation")
    assert "source_kind" not in model_claim


def test_project_parsed_guard_scan_is_bounded_and_reports_sampling(tmp_path, monkeypatch):
    from local_ai_hub import source_business_guards

    root = tmp_path / "project"
    root.mkdir()
    rows = []
    for index in range(70):
        path = f"rule_{index:02}.ts"
        content = b"function rule() {}"
        (root / path).write_bytes(content)
        rows.append(_business_logic_card_row(root, path, content, {}, model="deterministic"))
    scanned = []
    monkeypatch.setattr(source_business_guards, "source_business_rule_evidence",
                        lambda path, _digest: scanned.append(path.name) or [])
    result = _project_business_logic_evidence(str(root), rows, total_files=len(rows))
    assert len(scanned) == 64
    assert scanned[0] == "rule_00.ts"
    assert scanned[-1] == "rule_69.ts"
    assert result["coverage"]["parsed_guard_scan_truncated"] is True


def test_project_business_inventory_includes_script_guards_without_model(tmp_path):
    from local_ai_hub.treesitter_parser import is_treesitter_available

    if not is_treesitter_available("typescript"):
        pytest.skip("optional TypeScript grammar unavailable")
    root = tmp_path / "project"
    root.mkdir()
    source = b"function exportData(active: boolean) { if (!active) throw new Error('denied'); return 1; }"
    (root / "export.ts").write_bytes(source)
    row = _business_logic_card_row(root, "export.ts", source, {}, model="deterministic")
    result = _project_business_logic_evidence(str(root), [row], total_files=1)
    assert result["evidence"][0]["source_kind"] == "parsed_guard"
    assert result["evidence"][0]["source"]["quote"] == "if (!active) throw new Error('denied');"


def test_project_business_inventory_includes_php_without_model(tmp_path):
    from local_ai_hub.treesitter_parser import is_treesitter_available

    if not is_treesitter_available("php"):
        pytest.skip("optional PHP grammar unavailable")
    root = tmp_path / "project"
    root.mkdir()
    source = b'<?php function eligible($n) { if ($n < 0) { return false; } return $n >= 18; }'
    (root / "rules.php").write_bytes(source)
    row = _business_logic_card_row(root, "rules.php", source, {}, model="deterministic")
    result = _project_business_logic_evidence(str(root), [row], total_files=1)
    quotes = {item["source"]["quote"] for item in result["evidence"]}
    assert "if ($n < 0) { return false; }" in quotes
    assert "return $n >= 18;" in quotes


def test_project_business_inventory_includes_explicit_python_state_transition(tmp_path):
    from local_ai_hub.source_business_guards import python_state_transition_evidence
    import hashlib

    root = tmp_path / "project"
    root.mkdir()
    source = (b"def ship(order):\n"
              b"    if order.status == 'paid':\n"
              b"        order.status = 'shipped'\n"
              b"    if other.status == 'paid':\n"
              b"        order.status = 'lost'\n")
    path = root / "order.py"
    path.write_bytes(source)
    digest = hashlib.sha256(source).hexdigest()
    observations = python_state_transition_evidence(path, digest)
    assert len(observations) == 1
    assert python_state_transition_evidence(path, "0" * 64) == []
    row = _business_logic_card_row(root, "order.py", source, {}, model="deterministic")
    result = _project_business_logic_evidence(str(root), [row], total_files=1)
    assert result["evidence"][0]["source_kind"] == "python_state_transition"
    assert result["evidence"][0]["source"]["quote"] == "if order.status == 'paid':\n        order.status = 'shipped'"


def test_python_state_transition_supports_literal_mapping_keys(tmp_path):
    import hashlib
    from local_ai_hub.source_business_guards import python_state_transition_evidence, source_state_transition_processes

    source = b"""def ship(order):
    if order["status"] == "paid":
        order["status"] = "shipped"
    if order["phase"] == "ready":
        other["phase"] = "done"
    if load_order()["status"] == "paid":
        load_order()["status"] = "shipped"
"""
    path = tmp_path / "order.py"
    path.write_bytes(source)
    digest = hashlib.sha256(source).hexdigest()
    observations = python_state_transition_evidence(path, digest)
    assert len(observations) == 1
    assert observations[0]["source_kind"] == "python_state_transition"
    assert 'order["status"]' in observations[0]["quote"]
    processes = source_state_transition_processes(path, digest)
    assert len(processes) == 1
    assert "status" in processes[0]["process_flow"]["steps"][1]["title"]
    assert python_state_transition_evidence(path, "0" * 64) == []


def test_generated_entity_grounding_handles_camel_case_identifiers():
    inventory = {"evidence": [{"id": "e1", "source": {"quote": "return orderStatus"}}]}
    generated = _validated_project_business_logic({
        "entities": [{"title": "Order", "statement": "Order status is returned.", "evidence_ids": ["E1"]}],
    }, inventory)
    assert generated["entities"][0]["title"] == "Order"


def test_generated_business_relationships_require_grounded_entities_and_current_sources(tmp_path):
    import hashlib

    source = b"def ship(order, shipment):\n    shipment.order = order\n"
    (tmp_path / "ship.py").write_bytes(source)
    inventory = {"evidence": [{"id": "e1", "source": {
        "path": "ship.py", "content_digest": hashlib.sha256(source).hexdigest(),
        "start_line": 2, "end_line": 2, "quote": "shipment.order = order",
    }}]}
    generated = _validated_project_business_logic({
        "entities": [
            {"title": "Order", "statement": "Order belongs to a shipment.", "evidence_ids": ["E1"]},
            {"title": "Shipment", "statement": "Shipment contains an order.", "evidence_ids": ["E1"]},
        ],
        "relationships": [
            {"source_entity": "Order", "target_entity": "Shipment", "statement": "Shipment references order.", "evidence_ids": ["E1"]},
            {"source_entity": "Order", "target_entity": "Customer", "statement": "Customer references order.", "evidence_ids": ["E1"]},
            {"source_entity": "Order", "target_entity": "Shipment", "statement": "Shipment references order.", "evidence_ids": ["missing"]},
        ],
    }, inventory)
    assert len(generated["relationships"]) == 1
    assert len(_refresh_project_business_logic_freshness(str(tmp_path), generated)["relationships"]) == 1
    (tmp_path / "ship.py").write_bytes(source + b"# changed\n")
    assert _refresh_project_business_logic_freshness(str(tmp_path), generated)["relationships"] == []


def test_business_relationship_rejects_disconnected_mentions():
    inventory = {"evidence": [
        {"id": "e1", "source": {"quote": "order = Order()"}},
        {"id": "e2", "source": {"quote": "shipment = Shipment()"}},
    ]}
    generated = _validated_project_business_logic({
        "entities": [
            {"title": "Order", "statement": "Order is created.", "evidence_ids": ["E1"]},
            {"title": "Shipment", "statement": "Shipment is created.", "evidence_ids": ["E2"]},
        ],
        "relationships": [{"source_entity": "Order", "target_entity": "Shipment",
                           "statement": "Order creates shipment.", "evidence_ids": ["E1", "E2"]}],
    }, inventory)
    assert len(generated["entities"]) == 2
    assert generated["relationships"] == []


def test_business_prompt_respects_background_context_without_cutting_evidence():
    import json
    from types import SimpleNamespace

    from local_ai_hub.budget import estimate_tokens
    from local_ai_hub.preprocess_cards import _fit_project_business_prompt

    policy = SimpleNamespace(profile=lambda *args, **kwargs: SimpleNamespace(prompt_budget_tokens=600))
    evidence = [{"id": f"id{i}", "source": {"quote": "order shipment " * 35}} for i in range(8)]
    schema_for_count = lambda n, _largest_group: {"citations": [f"E{i}" for i in range(1, n + 1)]}
    fitted = _fit_project_business_prompt({}, {}, [], {"evidence": evidence, "coverage": {}},
                                         schema_for_count, policy, "model", "system", 100)
    assert fitted is not None
    prompt, ids, schema = fitted
    assert 0 < len(ids) < len(evidence)
    assert len(json.loads(prompt)["business_logic_evidence"]) == len(ids)
    assert len(schema["citations"]) == len(ids)
    assert estimate_tokens(prompt) + estimate_tokens("system") + estimate_tokens(
        json.dumps(schema, ensure_ascii=False, separators=(",", ":"))) <= 600
    impossible = SimpleNamespace(profile=lambda *args, **kwargs: SimpleNamespace(prompt_budget_tokens=1))
    assert _fit_project_business_prompt({}, {}, [], {"evidence": evidence, "coverage": {}},
                                        schema_for_count, impossible, "model", "system", 100) is None
    mixed = [{"id": "oversized", "source": {"quote": "large " * 2000}},
             {"id": "small", "source": {"quote": "order shipment"}}]
    fitted = _fit_project_business_prompt({}, {}, [], {"evidence": mixed, "coverage": {}},
                                          schema_for_count, policy, "model", "system", 100)
    assert fitted is not None and fitted[1] == {"small"}


def test_generated_business_entities_require_citations_and_survive_only_while_current(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    source = b"def ship(order):\n    if order.status == 'paid':\n        order.status = 'shipped'\n"
    path = root / "order.py"
    path.write_bytes(source)
    row = _business_logic_card_row(root, "order.py", source, {}, model="deterministic")
    inventory = _project_business_logic_evidence(str(root), [row], total_files=1)
    generated = _validated_project_business_logic({
        "entities": [
            {"title": "Order", "statement": "An order has a shipping status.", "evidence_ids": ["E1"]},
            {"title": "Customer", "statement": "An order has a shipping status.", "evidence_ids": ["E1"]},
            {"title": "Order", "statement": "An order has a shipping status.", "evidence_ids": ["missing"]},
        ],
    }, inventory)
    assert generated["status"] == "generated_draft"
    assert [item["title"] for item in generated["entities"]] == ["Order"]
    assert len(_refresh_project_business_logic_freshness(str(root), generated)["entities"]) == 1
    path.write_bytes(source + b"# changed\n")
    assert _refresh_project_business_logic_freshness(str(root), generated)["entities"] == []


def test_business_inventory_preserves_transition_process_under_file_budget(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    guards = "".join(f"def guard_{i}(value):\n    if not value:\n        raise ValueError()\n" for i in range(20))
    source = (guards + 'def ship(order):\n    if order["status"] == "paid":\n        order["status"] = "shipped"\n').encode()
    (root / "order.py").write_bytes(source)
    row = _business_logic_card_row(root, "order.py", source, {}, model="deterministic")
    result = _project_business_logic_evidence(str(root), [row], total_files=1, per_file_limit=2)
    assert [item["kind"] for item in result["evidence"]] == ["business_rule", "process"]
    assert all(item["source_kind"] == "python_state_transition" for item in result["evidence"])


def test_business_overview_reserves_process_evidence_across_files(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    sources = {
        "a.py": b"def check(value):\n    if not value:\n        raise ValueError()\n",
        "z.py": b"def ship(order):\n    if order.status == 'paid':\n        order.status = 'shipped'\n",
    }
    rows = []
    for path, source in sources.items():
        (root / path).write_bytes(source)
        rows.append(_business_logic_card_row(root, path, source, {}, model="deterministic"))
    result = _project_business_logic_evidence(str(root), rows, total_files=2, max_evidence=2)
    assert [item["kind"] for item in result["evidence"]] == ["business_rule", "process"]
    assert result["evidence"][1]["source"]["path"] == "z.py"


def test_business_overview_prefers_implementation_but_retains_test_only_evidence(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    sources = {
        "test_order.py": b"def check(value):\n    if not value:\n        raise ValueError()\n",
        "z_order.py": b"def ship(order):\n    if order.status == 'paid':\n        order.status = 'shipped'\n",
    }
    rows = []
    for path, source in sources.items():
        (root / path).write_bytes(source)
        rows.append(_business_logic_card_row(root, path, source, {}, model="deterministic"))
    result = _project_business_logic_evidence(str(root), rows, total_files=2, max_evidence=2)
    assert all(item["source"]["path"] == "z_order.py" for item in result["evidence"])
    test_only = _project_business_logic_evidence(str(root), rows[:1], total_files=1)
    assert test_only["evidence"][0]["source"]["path"] == "test_order.py"


def test_model_business_claim_is_not_hidden_by_guard_inventory_limit(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    guards = "".join(f"def guard_{i}(value):\n    if not value:\n        raise ValueError()\n" for i in range(20))
    quote = "if order.paid:\n        ship(order)"
    source = (guards + "def fulfill(order):\n    " + quote + "\n").encode()
    (root / "order.py").write_bytes(source)
    statement = "Paid orders are eligible for shipping."
    row = _business_logic_card_row(root, "order.py", source, {
        "business_rules": [statement],
        "evidence": [{"field": "business_rules", "value": statement, "quote": quote}],
    })
    result = _project_business_logic_evidence(str(root), [row], total_files=1, max_evidence=1)
    assert result["evidence"][0]["statement"] == statement

    both = _project_business_logic_evidence(str(root), [row], total_files=1, max_evidence=2, per_file_limit=2)
    rule, process = both["evidence"]
    assert rule["statement"] == statement and rule["source"]["quote"] == quote
    assert process["source_kind"] == "python_call_sequence"
    assert "if order.paid [ship(order)]" in process["statement"]


@pytest.mark.parametrize(("body", "description"), [
    ("if order.ready:\n        order.ship()\n    else:\n        order.reject()",
     "if order.ready [order.ship()] else [order.reject()]"),
    ("if order.ready:\n        if order.stock:\n            order.ship()\n        else:\n            order.defer()",
     "if order.ready [if order.stock [order.ship()] else [order.defer()]]"),
    ("while order.pending:\n        order.advance()", "if order.pending [order.advance(), then repeat]"),
    ("for item in order.items:\n        item.ship()", "for item in order.items [item.ship(), then repeat]"),
    ("match order.status:\n        case 'paid':\n            order.ship()\n        case _:\n            order.hold()",
     "if order.status matches 'paid' [order.ship()] else [order.hold()]"),
    ("order.validate()\n    order.ship()", "order.validate(), then order.ship()"),
])
def test_business_process_summary_respects_control_flow(tmp_path, body, description):
    source = f"def fulfill(order):\n    {body}\n".encode()
    (tmp_path / "order.py").write_bytes(source)
    row = _business_logic_card_row(tmp_path, "order.py", source, {}, model="deterministic")
    inventory = _project_business_logic_evidence(str(tmp_path), [row], total_files=1)
    process = next(item for item in inventory["evidence"] if item["kind"] == "process")
    assert description in process["statement"]
    assert process["source"]["quote"] == body


def test_project_business_logic_evidence_requires_current_exact_quotes(tmp_path):
    root = tmp_path / "project"
    (root / "src").mkdir(parents=True)
    source = b"if order.paid:\n    ship(order)\n"
    (root / "src" / "order.py").write_bytes(source)
    rule = "Paid orders can be shipped."
    quote = "if order.paid:\n    ship(order)"
    row = _business_logic_card_row(root, "src/order.py", source, {
        "business_rules": [rule],
        "evidence": [{"field": "business_rules", "value": rule, "quote": quote}],
    })

    result = _project_business_logic_evidence(str(root), [row], total_files=1)

    assert result["status"] == "evidence_only"
    assert result["coverage"] == {
        "complete": False, "source_files": 1, "files_with_current_cards": 1,
        "files_with_business_evidence": 1, "candidate_count": 1,
        "included_count": 1, "truncated": False,
    }
    source_ref = result["evidence"][0]
    assert source_ref["kind"] == "business_rule"
    assert source_ref["statement"] == rule
    assert source_ref["source"]["path"] == "src/order.py"
    assert source_ref["source"]["content_digest"] == hashlib.sha256(source).hexdigest()
    assert (source_ref["source"]["start_line"], source_ref["source"]["end_line"]) == (1, 2)
    assert source_ref["source"]["quote"] == quote

    generated = _validated_project_business_logic({
        "summary": "Paid orders can be shipped.",
        "summary_evidence_ids": [source_ref["id"]],
        "processes": [],
        "rules": [{"statement": rule, "evidence_ids": [source_ref["id"]]}],
    }, result)
    current = _refresh_project_business_logic_freshness(str(root), generated)
    assert current["freshness"] == "matching_sources"
    assert current["rules"] == generated["rules"]

    (root / "src" / "order.py").write_bytes(b"if order.paid:\n    archive(order)\n")
    stale = _project_business_logic_evidence(str(root), [row], total_files=1)
    assert stale["status"] == "no_source_evidence"
    assert stale["evidence"] == []
    assert stale["coverage"]["truncated"] is False
    stale_draft = _refresh_project_business_logic_freshness(str(root), generated)
    assert stale_draft["freshness"] == "stale_or_unavailable"
    assert stale_draft["status"] == "stale_evidence"
    assert stale_draft["summary"] == ""
    assert stale_draft["rules"] == []


def test_project_business_logic_evidence_spreads_budget_across_paths(tmp_path):
    root = tmp_path / "project"
    rows = []
    for index in range(10):
        path = f"src/module-{index:02d}/rules.py"
        source = f"if feature_{index:02d}:\n    activate_{index:02d}()\n".encode()
        source_path = root / path
        source_path.parent.mkdir(parents=True, exist_ok=True)
        source_path.write_bytes(source)
        rule = f"Feature {index:02d} enables activation."
        quote = f"if feature_{index:02d}:\n    activate_{index:02d}()"
        rows.append(_business_logic_card_row(root, path, source, {
            "business_rules": [rule],
            "evidence": [{"field": "business_rules", "value": rule, "quote": quote}],
        }))

    result = _project_business_logic_evidence(
        str(root), list(reversed(rows)), total_files=10, max_evidence=3,
    )

    assert [item["source"]["path"] for item in result["evidence"]] == [
        "src/module-00/rules.py", "src/module-04/rules.py", "src/module-09/rules.py",
    ]
    assert result["coverage"]["files_with_business_evidence"] == 3
    assert result["coverage"]["candidate_count"] == 10
    assert result["coverage"]["included_count"] == 3
    assert result["coverage"]["truncated"] is True


def test_source_candidates_preserve_evidence_and_pending_state():
    from local_ai_hub.preprocess_cards import _source_business_logic_candidates

    inventory = {
        "status": "evidence_only", "epistemic_class": "llm_draft", "synthesis_pending": True,
        "evidence": [
            {"id": "rule-1", "kind": "business_rule", "statement": "Payment is required."},
            {"id": "rule-2", "kind": "business_rule", "statement": "Payment is required."},
            {"id": "flow-1", "kind": "process", "statement": "Approve the order."},
            {"id": "", "kind": "business_rule", "statement": "Unsupported."},
        ],
    }
    candidates = _source_business_logic_candidates(inventory)
    assert candidates["status"] == "source_candidates"
    assert candidates["generation_method"] == "source_candidates"
    assert candidates["synthesis_pending"] is True
    assert candidates["rules"] == [{"statement": "Payment is required.", "evidence_ids": ["rule-1"], "source_candidate": True}]
    assert candidates["processes"][0]["evidence_ids"] == ["flow-1"]
    assert candidates["summary"] == ""
    generated = {**inventory, "summary": "Reviewed by the model", "status": "generated_draft"}
    supplemented = _source_business_logic_candidates(generated)
    assert supplemented["summary"] == generated["summary"]
    assert supplemented["status"] == "generated_draft"
    assert supplemented["rules"][0]["source_candidate"] is True
    assert supplemented["processes"][0]["source_candidate"] is True
    assert _source_business_logic_candidates(supplemented) is supplemented


def test_project_business_inventory_bounds_stale_source_checks(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    rows = []
    for index in range(100):
        source = b"if allowed: proceed()"
        rule = f"Rule {index} requires permission."
        rows.append(_business_logic_card_row(root, f"module_{index:03}.py", source, {
            "business_rules": [rule],
            "evidence": [{"field": "business_rules", "value": rule, "quote": source.decode()}],
        }))
    checks = []

    def stale_source(_root, path, *_args, **_kwargs):
        checks.append(path)
        return {"success": False}

    monkeypatch.setattr("local_ai_hub.source_slice.locate_source_quotes", stale_source)
    result = _project_business_logic_evidence(str(root), rows, total_files=100, max_evidence=3)
    assert len(checks) == 64
    assert result["evidence"] == []
    assert result["coverage"]["truncated"] is True
    assert result["coverage"]["source_check_limit_reached"] is True


def test_project_generation_prompt_preserves_evidence_and_valid_json_with_large_context():
    inventory = {"coverage": {"complete": False}, "evidence": [
        {"id": "evidence-one", "statement": "Order must be paid"},
        {"id": "evidence-too-large", "statement": "x" * 5000},
    ]}
    prompt, ids = _project_generation_prompt({"large": "x" * 5000}, {},
                                              [{"large": "x" * 5000}], inventory, limit=500)
    assert len(prompt) <= 500
    assert ids == {"evidence-one"}
    assert json.loads(prompt)["business_logic_evidence"] == [{**inventory["evidence"][0], "id": "E1"}]


def test_project_business_logic_synthesis_drops_claims_with_unknown_evidence_ids():
    inventory = {
        "status": "evidence_only", "epistemic_class": "llm_draft",
        "coverage": {"complete": False, "included_count": 1},
        "evidence": [{"id": "evidence-current", "kind": "business_rule", "statement": "Rule",
                      "source": {"path": "src/order.py", "start_line": 1, "end_line": 2,
                                 "quote": "if order.paid: ship(order)"}}],
    }
    generated = {
        "summary": "Paid orders may be shipped.",
        "summary_evidence_ids": ["evidence-current"],
        "processes": [{"title": "Shipping", "statement": "Ship paid orders.",
                       "evidence_ids": ["invented-id"]}],
        "rules": [{"statement": "Paid orders may be shipped.",
                   "evidence_ids": ["evidence-current"]}],
    }

    result = _validated_project_business_logic(generated, inventory)

    assert result["status"] == "generated_draft"
    assert result["summary_evidence_ids"] == ["evidence-current"]
    assert result["processes"] == []
    assert result["rules"] == [{"statement": "Paid orders may be shipped.",
                                 "evidence_ids": ["evidence-current"]}]


def test_scheduled_project_generation_uses_bounded_background_budget(tmp_path):
    from local_ai_hub.request_budget import current_execution_budget, ExecutionBudget, execution_budget_scope

    cfg = {"server": {"state_dir": str(tmp_path)}, "preprocessing": {},
           "execution_budget": {"limits": {"max_output_tokens": 1600}}}
    prep = ProjectPreprocessor.__new__(ProjectPreprocessor)
    prep.config, prep.cfg, prep.state_dir = cfg, cfg["preprocessing"], tmp_path
    prep._gpu_yield = lambda: False
    observed = []

    def generate(**_kwargs):
        observed.append(current_execution_budget())
        return {"success": True, "model": "model", "data": {}}

    prep.background_gpu = SimpleNamespace(model="model", enabled=True, ready=lambda: True, generate=generate)
    prep._run_background_generate("model", "prompt", "system", {}, 1400, "preprocess:project")
    assert observed[0].limits["max_output_tokens"] == 1400
    assert observed[0].limits["max_model_calls"] == 1
    assert current_execution_budget() is None

    parent = ExecutionBudget.from_request(cfg, {"execution_budget": {"max_output_tokens": 512}})
    with execution_budget_scope(parent):
        prep._run_background_generate("model", "prompt", "system", {}, 1400, "preprocess:project")
    assert observed[1] is parent
    assert parent.limits["max_output_tokens"] == 512


def test_project_business_logic_rejects_malformed_model_prose():
    inventory = {"evidence": [{"id": "e1", "source": {"quote": "paid orders can ship"}}], "coverage": {"complete": False}}
    generated = {
        "summary": "Only paid orders can can ship.", "summary_evidence_ids": ["e1"],
        "processes": [{"title": "Shipping", "statement": r"Check order.\nReturn false.},",
                       "evidence_ids": ["e1"]}],
        "rules": [{"statement": "Only paid orders can ship.", "evidence_ids": ["e1"]}],
    }
    result = _validated_project_business_logic(generated, inventory)
    assert result["summary"] == "" and result["summary_evidence_ids"] == []
    assert result["processes"] == []
    assert result["rules"] == generated["rules"]


def test_project_business_logic_resolves_only_supplied_short_citations():
    inventory = {"evidence": [{"id": "evidence-current", "source": {"quote": "paid orders can ship"}},
                              {"id": "evidence-other", "source": {"quote": "reject unpaid orders"}}], "coverage": {}}
    result = _validated_project_business_logic({
        "summary": "Paid orders can ship.", "summary_evidence_ids": ["E1"],
        "rules": [{"statement": "Reject unpaid orders.", "evidence_ids": ["E2"]},
                  {"statement": "Ship immediately.", "evidence_ids": ["E3"]}],
    }, inventory)
    assert result["summary_evidence_ids"] == ["evidence-current"]
    assert result["rules"] == [{"statement": "Reject unpaid orders.", "evidence_ids": ["evidence-other"]}]


def test_project_business_logic_reports_only_bounded_validation_rejection_counts():
    inventory = {"evidence": [{"id": "evidence-current", "source": {"quote": "paid orders may ship"}}],
                 "coverage": {}}
    generated = {"rules": [
        {"statement": "Refund orders immediately.", "evidence_ids": ["E2"]},
        {"statement": "Archive all failed claims.", "evidence_ids": ["E1"]},
    ]}

    result = _validated_project_business_logic(generated, inventory, include_diagnostics=True)
    ordinary = _validated_project_business_logic(generated, inventory)

    assert result["status"] == "evidence_only"
    assert result["rules"] == []
    assert result["validation_rejection_counts"] == {
        "invalid_claim_citation": 1,
        "unsupported_claim": 1,
    }
    assert "validation_rejection_counts" not in ordinary
    assert all(not isinstance(value, str) for value in result["validation_rejection_counts"].values())


def test_business_logic_validation_diagnostics_surface_only_bounded_counts():
    progress = {"validation_rejected_claims": 999998}
    _record_business_logic_validation_diagnostics(progress, {
        "validation_failure_code": "no_supported_claims",
        "validation_rejection_counts": {"unsupported_claim": 7, "invalid_claim_citation": 3,
                                         "ignored": "not-a-count"},
    })

    assert progress == {
        "last_validation_failure_code": "no_supported_claims",
        "validation_rejected_claims": 999999,
    }

    empty = {}
    _record_business_logic_validation_diagnostics(empty, {
        "validation_failure_code": "empty_model_output",
        "validation_rejection_counts": {},
    })
    assert empty == {"last_validation_failure_code": "empty_model_output"}


@pytest.mark.parametrize(
    ("with_evidence", "deterministic_navigation", "output_config", "expected_tokens", "truncated"),
    [
        (True, False, {}, 2050, False),
        (True, True, {}, 1400, False),
        (False, False, {}, 650, False),
        (True, False, {"project_output_tokens": 800, "project_business_logic_output_tokens": 1600}, 2400, False),
        (True, False, {}, 2050, True),
    ],
    ids=["combined", "business-only", "navigation-only", "configured-combined", "combined-length-stop"],
)
def test_project_generation_output_budget_covers_requested_schema(
    tmp_path, monkeypatch, with_evidence, deterministic_navigation, output_config, expected_tokens, truncated,
):
    from jsonschema import Draft202012Validator
    from local_ai_hub.llama_cpp import LlamaCppRouter
    from local_ai_hub.preprocess import _NonRetryablePreprocessingError, PROJECT_SCHEMA
    from local_ai_hub.request_budget import current_execution_budget

    root = tmp_path / "project"
    (root / "src").mkdir(parents=True)
    source = b"if order.paid:\n    ship(order)\n"
    cfg = {
        "server": {"state_dir": str(tmp_path / "state")},
        "preprocessing": {"enabled": False, "model": "business-model", "reject_temp_projects": False,
                          **output_config},
    }
    services = SimpleNamespace(repo_profile=lambda _root: {}, repo_map=lambda *_args: {})
    worker = SimpleNamespace(model="business-model", enabled=True, ready=lambda: True)
    prep = ProjectPreprocessor(
        cfg, services, SimpleNamespace(index_reset=False, workspace_id=lambda _root: "workspace"),
        _Noop(), _Noop(), RepositoryTools(cfg), background_gpu=worker,
    )
    try:
        key = str(root)
        prep.enabled = True
        assert prep.register(key)["success"] is True
        rule = "Paid orders can be shipped."
        quote = "if order.paid:\n    ship(order)"
        if with_evidence:
            card = {"business_rules": [rule], "evidence": [
                {"field": "business_rules", "value": rule, "quote": quote},
            ]}
            digest = hashlib.sha256(source).hexdigest()
            with closing(prep._connect()) as con:
                for path in ("src/order.py", "src/other_order.py"):
                    (root / path).write_bytes(source)
                    card_key = path_file_card_key(digest, "business-model", key, path)
                    con.execute(
                        "INSERT INTO content_cards(card_key,content_hash,model,analyzer_version,card_json,created_at,accessed_at,hits) VALUES(?,?,?,?,?,?,?,0)",
                        (card_key, digest, "business-model", PREPROCESS_ANALYZER_VERSION,
                         json.dumps(card), time.time(), time.time()),
                    )
                    con.execute(
                        "INSERT INTO file_refs(root,path,content_hash,size,generation,card_key,updated_at) VALUES(?,?,?,?,?,?,?)",
                        (key, path, digest, len(source), 1, card_key, time.time()),
                    )
                con.commit()
        prep.deterministic = (SimpleNamespace(project_card=lambda *_: {
            "success": True, "confidence": 1, "card": {"summary": "deterministic overview"},
        }) if deterministic_navigation else None)
        monkeypatch.setattr(prep, "_gpu_yield", lambda: False)
        calls = []

        def generate(**request):
            calls.append(request)
            assert request["source"] == "preprocess:project"
            budget = current_execution_budget()
            request["budget_output_tokens"] = budget.limits["max_output_tokens"]
            assert budget.limits["max_model_calls"] == 1
            fields = request["schema"]["properties"]
            assert set(fields) == ({"business_logic"} if deterministic_navigation
                                   else set(PROJECT_SCHEMA["properties"]))
            payload = json.loads(request["prompt"])
            evidence = payload.get("business_logic_evidence", [])
            data = {} if deterministic_navigation else {
                "architecture": "order processing", **{field: [] for field in (
                    "entry_points", "hot_paths", "testing", "configuration", "data_flow",
                    "security", "concurrency", "risks",
                )},
            }
            if with_evidence:
                assert len(evidence) == 2
                ids = [item["id"] for item in evidence]
                data["business_logic"] = {"summary": rule, "summary_evidence_ids": ids,
                                          "rules": [{"statement": rule, "evidence_ids": ids}],
                                          "processes": [], "entities": [], "relationships": []}
            else:
                assert not evidence
            request["generated_data"] = data
            if truncated:
                return {"success": True, "output_truncated": True, "data": data}
            return {"success": True, "data": data}

        worker.generate = generate
        project_row = dict(prep._project_row(key))
        project_row.update(phase="project", structural_hash="test-structure")
        if truncated:
            with pytest.raises(_NonRetryablePreprocessingError) as failure:
                prep._step_project(project_row)
            assert failure.value.error_code == "backend_output_truncated"
            with closing(prep._connect()) as con:
                assert con.execute("SELECT COUNT(*) FROM project_cards WHERE root=?", (key,)).fetchone()[0] == 0
        else:
            assert prep._step_project(project_row)
            project = prep.lookup(key, "business logic")["project"]
            if deterministic_navigation:
                assert project["summary"] == "deterministic overview"
            else:
                assert project["architecture"] == "order processing"
            if with_evidence:
                assert project["business_logic"]["status"] == "generated_draft"
                assert len(project["business_logic"]["summary_evidence_ids"]) == 2
        assert len(calls) == 1
        assert calls[0]["max_tokens"] == expected_tokens
        assert calls[0]["budget_output_tokens"] == expected_tokens
        # Exercise the actual native structured-output wrapper. The former
        # combined schema legally omitted the entire requested business object.
        native = LlamaCppRouter._openai_payload("/api/generate", {
            "model": "business-model", "prompt": calls[0]["prompt"], "system": calls[0]["system"],
            "format": calls[0]["schema"], "think": False,
        }, {"served_model": "hub-e2b"})
        schema = native["response_format"]["json_schema"]["schema"]
        validator = Draft202012Validator(schema)
        assert validator.is_valid(calls[0]["generated_data"])
        without_business = {key: value for key, value in calls[0]["generated_data"].items()
                            if key != "business_logic"}
        assert validator.is_valid(without_business) is not with_evidence
        if with_evidence:
            assert not validator.is_valid({**without_business, "business_logic": None})
            assert not validator.is_valid({**without_business, "business_logic": {}})
        assert "business_logic" not in PROJECT_SCHEMA["required"]
    finally:
        prep.close()


def test_project_card_generates_source_cited_business_logic_draft(tmp_path, monkeypatch):
    root = tmp_path / "project"
    (root / "src").mkdir(parents=True)
    source = b"if order.paid:\n    ship(order)\n"
    (root / "src" / "order.py").write_bytes(source)
    cfg = {
        "server": {"state_dir": str(tmp_path / "state")},
        "preprocessing": {"enabled": False, "model": "business-model", "reject_temp_projects": False},
    }
    services = SimpleNamespace(repo_profile=lambda _root: {}, repo_map=lambda *_args: {})
    prep = ProjectPreprocessor(
        cfg, services, SimpleNamespace(index_reset=False, workspace_id=lambda _root: "workspace"),
        _Noop(), _Noop(), RepositoryTools(cfg),
        background_gpu=SimpleNamespace(ready=lambda: True),
    )
    try:
        key = str(root)
        prep.enabled = True
        assert prep.register(key)["success"] is True
        rule = "Paid orders can be shipped."
        quote = "if order.paid:\n    ship(order)"
        card = {
            "business_rules": [rule],
            "evidence": [{"field": "business_rules", "value": rule, "quote": quote}],
        }
        digest = hashlib.sha256(source).hexdigest()
        card_key = path_file_card_key(digest, "business-model", key, "src/order.py")
        with closing(prep._connect()) as con:
            con.execute(
                "INSERT INTO content_cards(card_key,content_hash,model,analyzer_version,card_json,created_at,accessed_at,hits) VALUES(?,?,?,?,?,?,?,0)",
                (card_key, digest, "business-model", PREPROCESS_ANALYZER_VERSION,
                 json.dumps(card), time.time(), time.time()),
            )
            con.execute(
                "INSERT INTO file_refs(root,path,content_hash,size,generation,card_key,updated_at) VALUES(?,?,?,?,?,?,?)",
                (key, "src/order.py", digest, len(source), 1, card_key, time.time()),
            )
            con.commit()
        source_page = prep.project_business_logic_source_page(key, 0)
        assert isinstance(source_page.get("catalog_revision"), str)
        assert len(source_page["catalog_revision"]) == 64
        assert source_page["path"] == "src/order.py"
        assert source_page["total_files"] == 1
        assert source_page["next_page"] is None
        initial_revision = source_page["catalog_revision"]
        assert len(initial_revision) == 64
        assert source_page["business_logic"]["rules"][0]["statement"] == rule
        assert prep.project_business_logic_source_page(key, 1)["status"] == "no_page"
        assert prep.project_business_logic_source_page(key, -1)["status"] == "invalid_page"
        (root / "src" / "z_order.py").write_bytes(source)
        second_key = path_file_card_key(digest, "business-model", key, "src/z_order.py")
        with closing(prep._connect()) as con:
            con.execute(
                "INSERT INTO content_cards(card_key,content_hash,model,analyzer_version,card_json,created_at,accessed_at,hits) VALUES(?,?,?,?,?,?,?,0)",
                (second_key, digest, "business-model", PREPROCESS_ANALYZER_VERSION,
                 json.dumps(card), time.time(), time.time()),
            )
            con.execute(
                "INSERT INTO file_refs(root,path,content_hash,size,generation,card_key,updated_at) VALUES(?,?,?,?,?,?,?)",
                (key, "src/z_order.py", digest, len(source), 1, second_key, time.time()),
            )
            con.commit()
        stale = prep.project_business_logic_source_page(key, 1, initial_revision)
        assert stale["status"] == "catalog_changed"
        assert stale["restart_query"] == "business logic source page 0"
        current_page = prep.project_business_logic_source_page(key, 0)
        assert current_page["next_page"] == 1
        assert current_page["next_query"] == f"business logic source page 1 {current_page['catalog_revision']}"
        assert prep.project_business_logic_source_page(key, 1, current_page["catalog_revision"])["path"] == "src/z_order.py"
        with closing(prep._connect()) as con:
            con.execute("DELETE FROM file_refs WHERE root=? AND path=?", (key, "src/z_order.py"))
            con.execute("DELETE FROM content_cards WHERE card_key=?", (second_key,))
            con.commit()
        (root / "src" / "z_order.py").unlink()
        prep.deterministic = SimpleNamespace(project_card=lambda *_args: {
            "success": True, "confidence": 1, "card": {"summary": "deterministic project overview"},
        })
        monkeypatch.setattr(prep, "_gpu_yield", lambda: False)
        captured = {}

        def generate(_model, prompt, _system, _schema, _max_tokens, _source):
            payload = json.loads(prompt)
            assert set(_schema["properties"]) == {"business_logic"}
            assert _max_tokens == 1400
            captured["evidence"] = payload["business_logic_evidence"]
            evidence_id = payload["business_logic_evidence"][0]["id"]
            return {"success": True, "data": {
                "architecture": "order processing", "entry_points": [], "hot_paths": [],
                "testing": [], "configuration": [], "data_flow": [], "security": [],
                "concurrency": [], "risks": [],
                "business_logic": {
                    "summary": "Paid orders can be shipped.",
                    "summary_evidence_ids": [evidence_id],
                    "processes": [],
                    "rules": [{"statement": "Paid orders can be shipped.",
                               "evidence_ids": [evidence_id]}],
                },
            }}

        monkeypatch.setattr(prep, "_run_background_generate", generate)
        project_row = dict(prep._project_row(key))
        project_row.update(phase="project", structural_hash="test-structure")
        deterministic = prep.deterministic
        prep.deterministic = None
        monkeypatch.setattr(prep, "_gpu_yield", lambda: True)
        monkeypatch.setattr(prep, "_run_background_generate", lambda *_: pytest.fail("GPU work must be deferred"))
        assert prep._step_project(project_row)
        pending = prep.lookup(key, "business logic")["project"]
        assert pending["synthesis_pending"] is True
        assert pending["business_logic"]["status"] == "source_candidates"
        assert pending["business_logic"]["rules"]
        assert pending["business_logic"]["rules"][0]["evidence_ids"] == [
            pending["business_logic"]["evidence"][0]["id"]
        ]
        assert pending["business_logic"]["synthesis_pending"] is True
        assert pending["business_logic"]["evidence"][0]["source"]["content_digest"] == digest
        prep.deterministic = deterministic
        monkeypatch.setattr(prep, "_gpu_yield", lambda: False)
        from local_ai_hub.preprocess import _NonRetryablePreprocessingError, _RetryablePreprocessingError
        monkeypatch.setattr(prep, "_run_background_generate", lambda *_: {
            "success": True, "outcome_unknown": True,
        })
        with pytest.raises(_NonRetryablePreprocessingError) as unknown:
            prep._step_project(project_row)
        monkeypatch.setattr(prep, "_run_background_generate", lambda *_: {
            "success": False, "terminal": True, "retryable": False,
            "operation_not_started": True, "last_admission_state": "rejected",
            "last_admission_reason": "system_memory_pressure",
        })
        with pytest.raises(_RetryablePreprocessingError) as pressure:
            prep._step_project(project_row)
        assert pressure.value.retry_after_seconds == 60
        assert prep.lookup(key, "business logic")["project"]["synthesis_pending"] is True
        assert unknown.value.error_code == "backend_outcome_unknown"
        prep.deterministic = None
        monkeypatch.setattr(prep, "_run_background_generate", lambda *_: {
            "success": False, "error_code": "invalid_preprocess_json",
        })
        with pytest.raises(_NonRetryablePreprocessingError) as failed:
            prep._step_project(project_row)
        assert failed.value.error_code == "backend_generation_failed"
        monkeypatch.setattr(prep, "_run_background_generate", lambda *_: {"success": True, "data": {}})
        with pytest.raises(_NonRetryablePreprocessingError) as empty:
            prep._step_project(project_row)
        assert empty.value.error_code == "backend_generation_failed"

        prep.deterministic = deterministic
        assert prep.lookup(key, "business logic")["project"]["synthesis_pending"] is True

        monkeypatch.setattr(prep, "_run_background_generate", lambda *_: {
            "success": True, "output_truncated": True, "data": {"summary": "incomplete"},
        })
        with pytest.raises(_NonRetryablePreprocessingError) as truncated:
            prep._step_project(project_row)
        assert truncated.value.error_code == "backend_output_truncated"

        assert prep.lookup(key, "business logic")["project"]["synthesis_pending"] is True
        monkeypatch.setattr(prep, "_run_background_generate", lambda *_: {
            "success": False, "retryable": True, "retry_after_seconds": 30,
        })
        with pytest.raises(_RetryablePreprocessingError):
            prep._step_project(project_row)
        monkeypatch.setattr(prep, "_run_background_generate", generate)
        assert prep._step_project(project_row)
        assert not prep.lookup(key, "business logic")["project"].get("synthesis_pending")
        generated = prep.lookup(key, "business logic")["project"]["business_logic"]
        assert prep.lookup(key, "business logic")["project"]["summary"] == "deterministic project overview"
        assert generated["status"] == "generated_draft"
        assert generated["epistemic_class"] == "llm_draft"
        assert generated["coverage"]["complete"] is False
        assert generated["summary"] == "Paid orders can be shipped."
        assert captured["evidence"][0]["id"] == "E1"
        assert generated["summary_evidence_ids"] == [generated["evidence"][0]["id"]]
        assert generated["rules"][0]["evidence_ids"] == generated["summary_evidence_ids"]
        assert generated["evidence"][0]["source"]["content_digest"] == digest
        assert generated["evidence"][0]["source"]["quote"] == quote
        stored = prep.project_business_logic_draft(key)["business_logic"]
        assert _refresh_project_business_logic_freshness(key, stored) == generated
        from local_ai_hub.http_routes_post import attach_project_business_logic_draft
        monkeypatch.setattr(prep, "lookup", lambda *_a, **_kw: pytest.fail("unrelated context lookup"))
        projected = attach_project_business_logic_draft(
            key, "business logic", {"success": True, "query_mode": "business_logic_overview"}, prep,
        )["business_logic_draft"]
        assert projected["freshness"] == "matching_sources"
        assert projected["rules"] == generated["rules"]
        monkeypatch.setattr(prep, "_gpu_yield", lambda: True)
        assert prep._step_project(project_row) is False
        monkeypatch.setattr(prep, "_gpu_yield", lambda: False)
        monkeypatch.setattr(prep, "_run_background_generate", generate)

        from local_ai_hub import preprocess_cards
        write_state = threading.local()
        original_write_retry = prep._write_retry
        original_inventory = preprocess_cards._project_business_logic_evidence

        def guarded_write_retry(operation, **kwargs):
            def guarded_operation(con):
                write_state.active = True
                try:
                    return operation(con)
                finally:
                    write_state.active = False
            return original_write_retry(guarded_operation, **kwargs)

        def inventory_outside_write(*args, **kwargs):
            assert not getattr(write_state, "active", False), (
                "business-logic source reads must stay outside the single-writer transaction"
            )
            return original_inventory(*args, **kwargs)

        monkeypatch.setattr(prep, "_write_retry", guarded_write_retry)
        monkeypatch.setattr(preprocess_cards, "_project_business_logic_evidence", inventory_outside_write)
        assert prep._step_project(project_row)
        page = prep.project_business_logic_source_page(key, 0)
        assert page["business_logic"]["generation_method"] == "project_page_synthesis"
        assert page["business_logic"]["rules"][0]["statement"] == rule
        found = prep.search_project_business_logic(key, "paid orders", 4)
        assert found["status"] == "available" and found["matches"][0]["path"] == "src/order.py"
        assert found["matches"][0]["business_logic"]["rules"][0]["statement"] == rule
        assert found["source_navigation"] == "available"
        source_query = found["matches"][0]["source_query"]
        from local_ai_hub.repo_knowledge import query_repository_knowledge
        search_config = {"security": {"allowed_roots": [key]}}
        source_result = query_repository_knowledge(search_config, {"root": key, "query": source_query})
        source_result = attach_project_business_logic_draft(key, source_query, source_result, prep)
        assert source_result["business_logic_source_page"]["path"] == "src/order.py"
        assert source_result["business_logic_source_page"]["business_logic"]["rules"][0]["statement"] == rule
        with monkeypatch.context() as scoped:
            def unavailable_catalog(*args, **kwargs):
                raise TimeoutError("catalog budget exceeded")
            scoped.setattr("local_ai_hub.preprocess_storage._business_catalog_page", unavailable_catalog)
            partial = prep.search_project_business_logic(key, "paid orders", 4)
            assert partial["status"] == "available" and partial["matches"][0]["path"] == "src/order.py"
            assert partial["source_navigation"] == "unavailable"
            assert "source_query" not in partial["matches"][0]
        for command in ("business logic search how do paid orders work",
                        "hledat obchodní logiku jak funguje paid orders",
                        "hledat obchodni logiku paid orders"):
            result = query_repository_knowledge(search_config, {"root": key, "query": command})
            projected = attach_project_business_logic_draft(key, command, result, prep)
            assert projected["business_logic_search"]["matches"][0]["path"] == "src/order.py"
        command = "stránka zdrojů obchodní logiky 0"
        result = query_repository_knowledge(search_config, {"root": key, "query": command})
        projected = attach_project_business_logic_draft(key, command, result, prep)
        assert projected["business_logic_source_page"]["path"] == "src/order.py"
        assert projected["business_logic_source_page"]["business_logic"]["rules"][0]["statement"] == rule
        (root / "src" / "order.py").write_bytes(b"changed source")
        stale = prep.search_project_business_logic(key, "paid orders", 4)
        assert stale["matches"] == [] and stale["stale_candidates"] == 1
        (root / "src" / "order.py").write_bytes(source)
        assert prep._step_project(project_row)
        scan = prep.project_business_logic_draft(key)["business_logic"]["page_scan"]
        assert scan["status"] == "complete" and scan["generated_pages"] == 1
        # A new scan reuses source-bound successful drafts.
        with closing(prep._connect()) as con, con:
            row = con.execute("SELECT card_json FROM project_cards WHERE root=?", (key,)).fetchone()
            stored = json.loads(row["card_json"])
            stored["business_logic_page_scan"]["status"] = "pending"
            stored["business_logic_page_scan"]["after_path"] = ""
            con.execute("UPDATE project_cards SET card_json=? WHERE root=?", (json.dumps(stored), key))
        monkeypatch.setattr(prep, "_run_background_generate", lambda *_: pytest.fail("cached page must be reused"))
        assert prep._step_project(project_row)
        with closing(prep._connect()) as con, con:
            con.execute("DELETE FROM project_business_logic_pages WHERE root=?", (key,))
            row = con.execute("SELECT card_json FROM project_cards WHERE root=?", (key,)).fetchone()
            stored = json.loads(row["card_json"])
            stored["business_logic_page_scan"]["after_path"] = ""
            con.execute("UPDATE project_cards SET card_json=? WHERE root=?", (json.dumps(stored), key))
        def change_during_page_generation(*args):
            (root / "src" / "order.py").write_bytes(b"if order.cancelled:\n    reject(order)\n")
            return generate(*args)
        monkeypatch.setattr(prep, "_run_background_generate", change_during_page_generation)
        assert prep._step_project(project_row) is False
        with closing(prep._connect()) as con:
            assert con.execute("SELECT COUNT(*) FROM project_business_logic_pages WHERE root=?", (key,)).fetchone()[0] == 0
        (root / "src" / "order.py").write_bytes(source)
        prep.cfg["disable_llm_card_synthesis"] = True
        monkeypatch.setattr(prep, "_run_background_generate", lambda *_: pytest.fail("disabled synthesis must not run"))
        assert prep._step_project(project_row)
        assert prep.project_business_logic_draft(key)["business_logic"]["page_scan"]["status"] == "disabled"
        prep.cfg["disable_llm_card_synthesis"] = False
        # Re-enabling synthesis must schedule a new scan without a manual
        # database edit, even when the file inventory has not changed.
        monkeypatch.setattr(prep, "_run_background_generate", generate)
        assert prep._step_project(project_row)
        assert prep.project_business_logic_draft(key)["business_logic"]["page_scan"]["status"] == "pending"
        many_rules = [f"Paid order rule {index}." for index in range(17)]
        many_card = {**card, "business_rules": many_rules, "evidence": [
            {"field": "business_rules", "value": value, "quote": quote} for value in many_rules
        ]}
        with closing(prep._connect()) as con, con:
            con.execute("UPDATE content_cards SET card_json=? WHERE card_key=?", (json.dumps(many_card), card_key))
        page_calls = []
        def generate_batch(*args):
            page_calls.append([item["statement"] for item in json.loads(args[1])["business_logic_evidence"]])
            return generate(*args)
        monkeypatch.setattr(prep, "_run_background_generate", generate_batch)
        assert prep._step_project(project_row)
        monkeypatch.setattr(prep, "_gpu_yield", lambda: True)
        assert prep._step_project(project_row) is False
        monkeypatch.setattr(prep, "_gpu_yield", lambda: False)
        assert prep._step_project(project_row)
        assert len(page_calls) == 2
        assert prep._step_project(project_row)
        assert prep._step_project(project_row)
        assert len(page_calls) == 4
        assert len(page_calls[0]) == 16 and len(page_calls[1]) == 1
        assert len(page_calls[2]) == 8 and len(page_calls[3]) == 7
        assert many_rules[0] not in page_calls[2] and many_rules[16] not in page_calls[2]
        for _ in range(12):
            many_page = prep.project_business_logic_source_page(key, 0)["business_logic"]
            if many_page["status"] != "source_candidates":
                break
            assert prep._step_project(project_row)
        final_call_count = len(page_calls)
        assert many_page["status"] == "partial_evidence"
        assert many_page["uncited_evidence_count"] == 9
        assert many_page["synthesis_error"] == "citation_coverage_incomplete"
        assert many_page["synthesis_stop_reason"] == "citation_retry_limit"
        assert many_page["citation_retry_round"] == 2 and len(many_page["rules"]) == 1
        def resume_page_scan():
            with closing(prep._connect()) as con, con:
                stored = json.loads(con.execute("SELECT card_json FROM project_cards WHERE root=?", (key,)).fetchone()[0])
                stored["business_logic_page_scan"].update(status="pending", after_path="")
                con.execute("UPDATE project_cards SET card_json=? WHERE root=?", (json.dumps(stored), key))
            assert prep._step_project(project_row)
            return prep.project_business_logic_source_page(key, 0)["business_logic"]

        resume_page_scan()
        assert len(page_calls) == final_call_count
        with closing(prep._connect()) as con, con:
            con.execute("DELETE FROM project_business_logic_pages WHERE root=?", (key,))
            stored = json.loads(con.execute("SELECT card_json FROM project_cards WHERE root=?", (key,)).fetchone()[0])
            stored["business_logic_page_scan"].update(status="pending", after_path="")
            con.execute("UPDATE project_cards SET card_json=? WHERE root=?", (json.dumps(stored), key))
        monkeypatch.setattr(prep, "_run_background_generate", lambda *_: {"success": False, "outcome_unknown": True})
        assert prep._step_project(project_row)
        scan = prep.project_business_logic_draft(key)["business_logic"]["page_scan"]
        assert scan["status"] == "partial" and scan["stop_reason"] == "backend_outcome_unknown"
        monkeypatch.setattr(prep, "_run_background_generate", lambda *_: pytest.fail("unknown outcome must not be replayed"))
        resume_page_scan()
        with closing(prep._connect()) as con, con:
            con.execute("DELETE FROM project_business_logic_pages WHERE root=?", (key,))
            stored = json.loads(con.execute("SELECT card_json FROM project_cards WHERE root=?", (key,)).fetchone()[0])
            stored["business_logic_page_scan"].update(status="pending", after_path="")
            con.execute("UPDATE project_cards SET card_json=? WHERE root=?", (json.dumps(stored), key))
        monkeypatch.setattr(prep, "_run_background_generate", lambda *_: {
            "success": False, "error_code": "invalid_preprocess_json",
        })
        assert prep._step_project(project_row)
        scan = prep.project_business_logic_draft(key)["business_logic"]["page_scan"]
        assert scan["status"] == "partial"
        assert scan["last_generation_failure_code"] == "invalid_preprocess_json"
        with prep._db_lock, closing(prep._connect()) as con, con:
            con.execute("UPDATE project_cards SET card_json=? WHERE root=?",
                        (json.dumps({"business_logic": {"padding": "x" * 1_048_576}}), key))
        oversized = prep.project_business_logic_draft(key)
        assert oversized["business_logic"] is None and oversized["status"] == "card_too_large"
        with prep._db_lock, closing(prep._connect()) as con, con:
            con.execute("UPDATE project_cards SET card_json=? WHERE root=?", ("{invalid", key))
        invalid = prep.project_business_logic_draft(key)
        assert invalid["success"] is False and invalid["status"] == "invalid_card"
        unavailable = attach_project_business_logic_draft(
            key, "business logic", {"success": True, "query_mode": "business_logic_overview"}, prep,
        )
        assert unavailable["business_logic_status"] == "invalid_card"
        assert "business_logic_draft" not in unavailable
    finally:
        prep.close()


def test_project_business_logic_is_not_persisted_if_source_changes_during_synthesis(tmp_path, monkeypatch):
    root = tmp_path / "project"
    (root / "src").mkdir(parents=True)
    source_path = root / "src" / "order.py"
    source = b"if order.paid:\n    ship(order)\n"
    source_path.write_bytes(source)
    cfg = {
        "server": {"state_dir": str(tmp_path / "state")},
        "preprocessing": {"enabled": False, "model": "business-model", "reject_temp_projects": False},
    }
    services = SimpleNamespace(repo_profile=lambda _root: {}, repo_map=lambda *_args: {})
    prep = ProjectPreprocessor(
        cfg, services, SimpleNamespace(index_reset=False, workspace_id=lambda _root: "workspace"),
        _Noop(), _Noop(), RepositoryTools(cfg),
        background_gpu=SimpleNamespace(ready=lambda: True),
    )
    try:
        key = str(root)
        prep.enabled = True
        assert prep.register(key)["success"] is True
        rule = "Paid orders can be shipped."
        digest = hashlib.sha256(source).hexdigest()
        card = {"business_rules": [rule], "evidence": [{
            "field": "business_rules", "value": rule, "quote": "if order.paid:\n    ship(order)",
        }]}
        card_key = path_file_card_key(digest, "business-model", key, "src/order.py")
        with closing(prep._connect()) as con:
            con.execute(
                "INSERT INTO content_cards(card_key,content_hash,model,analyzer_version,card_json,created_at,accessed_at,hits) VALUES(?,?,?,?,?,?,?,0)",
                (card_key, digest, "business-model", PREPROCESS_ANALYZER_VERSION,
                 json.dumps(card), time.time(), time.time()),
            )
            con.execute(
                "INSERT INTO file_refs(root,path,content_hash,size,generation,card_key,updated_at) VALUES(?,?,?,?,?,?,?)",
                (key, "src/order.py", digest, len(source), 1, card_key, time.time()),
            )
            con.commit()
        prep.deterministic = SimpleNamespace(project_card=lambda *_args: {
            "success": True, "confidence": 1, "card": {"summary": "deterministic overview"},
        })
        monkeypatch.setattr(prep, "_gpu_yield", lambda: False)

        def generate(*_args):
            source_path.write_bytes(b"if order.paid:\n    archive(order)\n")
            return {"success": True, "data": {"business_logic": {
                "summary": "Paid orders can be shipped.",
                "summary_evidence_ids": ["evidence-from-stale-source"],
                "processes": [], "rules": [],
            }}}

        monkeypatch.setattr(prep, "_run_background_generate", generate)
        project_row = dict(prep._project_row(key))
        project_row.update(phase="project", structural_hash="test-structure")

        assert prep._step_project(project_row) is False
        with closing(prep._connect()) as con:
            assert con.execute("SELECT 1 FROM project_cards WHERE root=?", (key,)).fetchone() is None
    finally:
        prep.close()


def _enriched_card(quote=None):
    card = {
        "purpose": "Verified source summary",
        "symbols": ["Thing"],
        "dependencies": [],
        "side_effects": [],
        "risks": [],
        "tests": [],
        "keywords": ["thing"],
    }
    if quote:
        card["evidence"] = [{"field": "purpose", "value": card["purpose"], "quote": quote}]
    return card


def test_pre_upgrade_stub_is_exposed_as_unknown_without_mutating_cache(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    cfg = {
        "server": {"state_dir": str(tmp_path / "state")},
        "preprocessing": {"enabled": False, "model": "configured-model", "reject_temp_projects": False},
    }
    prep = ProjectPreprocessor(
        cfg, _Noop(), SimpleNamespace(index_reset=False, workspace_id=lambda _root: "workspace"),
        _Noop(), _Noop(), RepositoryTools(cfg),
    )
    payload = {
        "purpose": "preserve this legacy claim", "symbols": [], "dependencies": [],
        "side_effects": [], "risks": [], "tests": [], "keywords": [],
        "epistemic_class": "deterministic_fact",
    }
    legacy_key = path_file_card_key("legacy-hash", "deterministic-stub", str(root), "legacy.py")
    try:
        prep.enabled = True
        assert prep.register(str(root))["success"] is True
        with closing(prep._connect()) as con:
            con.execute(
                "INSERT INTO content_cards(card_key,content_hash,model,analyzer_version,card_json,created_at,accessed_at) "
                "VALUES(?, 'legacy-hash','deterministic-stub','7.1.1',?,0,0)",
                (legacy_key, json.dumps(payload)),
            )
            con.execute(
                "INSERT OR REPLACE INTO file_refs(root,path,content_hash,size,generation,card_key,updated_at) "
                "VALUES(?, 'legacy.py','legacy-hash',20,1,?,0)",
                (str(root), legacy_key),
            )
            con.commit()

        result = prep.lookup(str(root), "")
        assert result["files"][0]["epistemic_class"] == "unknown"
        needed = prep._modules_needing_card(str(root))
        assert needed[0][2][0]["card"]["epistemic_class"] == "unknown"
        with closing(prep._connect()) as con:
            raw = json.loads(con.execute(
                "SELECT card_json FROM content_cards WHERE card_key=?",
                (legacy_key,),
            ).fetchone()[0])
        assert raw == payload
    finally:
        prep.close()


def test_preprocessing_publishes_source_grounded_business_observation(tmp_path):
    root = tmp_path / "billing"
    root.mkdir()
    source = (
        "def retry_payment(order_id, idempotency_key):\n"
        "    # payment retries preserve request identity\n"
        "    return gateway.charge(order_id, idempotency_key=idempotency_key)\n"
    )
    (root / "billing.py").write_text(source, encoding="utf-8")
    (root / ".gitignore").write_text(".local-ai-hub/local/\n", encoding="utf-8")
    (root / ".gitattributes").write_text("*.py text eol=crlf\n", encoding="utf-8")
    git_args = ["git", "-C", str(root)]
    subprocess.run(git_args + ["init", "--quiet"], check=True, capture_output=True)
    subprocess.run(git_args + ["-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                              "add", "billing.py", ".gitignore", ".gitattributes"], check=True, capture_output=True)
    subprocess.run(git_args + ["-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                              "commit", "--quiet", "-m", "billing source"], check=True, capture_output=True)
    control = root / ".local-ai-hub"
    control.mkdir()
    (control / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    card = {
        **_enriched_card(),
        "purpose": "Payment retry identity",
        "side_effects": ["Payment retries reuse the same idempotency key."],
        "business_rules": ["Payment retries must reuse the same idempotency key."],
        "process_flow": {
            "entry": "payment_check",
            "steps": [
                {"id": "payment_check", "title": "Check payment retry", "kind": "decision"},
                {"id": "charge", "title": "Charge with same request identity", "kind": "action"},
            ],
            "transitions": [{"from": "payment_check", "to": "charge", "condition": "retry is allowed"}],
        },
        "evidence": [{
            "field": "purpose",
            "value": "Payment retry identity",
            "quote": "return gateway.charge(order_id, idempotency_key=idempotency_key)",
        }, {
            "field": "side_effects",
            "value": "Payment retries reuse the same idempotency key.",
            "quote": "idempotency_key=idempotency_key",
        }, {
            "field": "business_rules",
            "value": "Payment retries must reuse the same idempotency key.",
            "quote": "idempotency_key=idempotency_key",
        }, {
            "field": "process_flow",
            "value": "Payment retry passes the same request identity to the gateway.",
            "quote": "return gateway.charge(order_id, idempotency_key=idempotency_key)",
        }],
    }
    config = {
        "server": {"state_dir": str(tmp_path / "state")},
        "preprocessing": {"model": "configured-model", "disable_llm_card_synthesis": False},
        "security": {"allowed_roots": [str(root)]},
    }
    gpu_calls = []
    gpu = SimpleNamespace(
        ready=lambda: True,
        generate_many=lambda tasks, **_kwargs: gpu_calls.extend(tasks) or [
            {"success": True, "model": "configured-model", "data": card} for _ in tasks
        ],
    )
    prep = ProjectPreprocessor(config, _Noop(), SimpleNamespace(index_reset=False, workspace_id=lambda _path: "workspace"), _Noop(), _Noop(),
                               RepositoryTools(config), background_gpu=gpu)
    prep._gpu_yield = lambda: False
    prep._scheduler_background_allowed = lambda: True
    try:
        prep.enabled = True
        assert prep.register(str(root))["success"] is True
        head_before = subprocess.run(git_args + ["rev-parse", "HEAD"], check=True,
                                     capture_output=True, text=True).stdout.strip()
        index_before = (root / ".git" / "index").read_bytes()
        digest = _card_ref(prep, root, "billing.py", (root / "billing.py").read_bytes())
        assert prep._file_card_enrichment_enabled()
        with closing(prep._connect()) as con:
            item = con.execute("SELECT * FROM file_refs WHERE root=? AND path='billing.py'", (str(root),)).fetchone()
        prep._find_next_files = lambda _root, _limit, **_kwargs: [item]
        progressed = prep._step_file_card({"root": str(root), "phase": "file_card_enrichment"})
        with closing(prep._connect()) as con:
            enrichment = con.execute(
                "SELECT status,attempts,last_error FROM file_card_enrichment WHERE content_hash=?", (digest,),
            ).fetchone()
        assert progressed is True, (prep._stats, len(gpu_calls), tuple(enrichment) if enrichment else None)
        records = RepoKnowledgeStore(root).catalog()["records"]
        observations = [row for row in records if row["record"]["kind"] == "observation"]
        assert len(observations) == 1
        processes = [row for row in records if row["record"]["kind"] == "process"]
        assert len(processes) == 1
        rules = [row for row in records if row["record"]["kind"] == "business_rule"]
        assert len(rules) == 1
        assert processes[0]["record"]["payload"]["flow"] == card["process_flow"]
        assert processes[0]["record"]["payload"]["layer"] == "interpretation"
        assert subprocess.run(git_args + ["rev-parse", "HEAD"], check=True,
                              capture_output=True, text=True).stdout.strip() == head_before
        assert (root / ".git" / "index").read_bytes() == index_before
        observation = observations[0]["record"]
        assert observation["payload"]["layer"] == "interpretation"
        assert observation["evidence"][0]["content_digest"] == digest
        assert observation["provenance"]["origin_kind"] == "model"
        from local_ai_hub.agent_context import ContextCompiler, ContextRequest
        from local_ai_hub.agent_events import AgentStateStore

        context = ContextCompiler(AgentStateStore(tmp_path / "context.sqlite")).compile(ContextRequest(
            task_id="payment-retry", root=str(root), changed_paths=("billing.py",),
        ))
        business_context = context.get_elements_by_kind("business_observation")
        assert len(business_context) == 1
        assert "unreviewed" in business_context[0].content.casefold()
        assert "idempotency key" in business_context[0].content.casefold()
        rule_context = context.get_elements_by_kind("business_rule")
        assert len(rule_context) == 1
        assert "unreviewed" in rule_context[0].content.casefold()
        assert "reuse the same idempotency key" in rule_context[0].content.casefold()
        assert rule_context[0].provenance["source_freshness"] == "matching_sources"
        process_context = context.get_elements_by_kind("business_process")
        assert len(process_context) == 1
        assert "interpretation" in process_context[0].content.casefold()
        assert "Check payment retry" in process_context[0].content
        assert process_context[0].element_id == f"business_process_{processes[0]['record']['id']}"
        unrelated_context = ContextCompiler(AgentStateStore(tmp_path / "context-unrelated.sqlite")).compile(
            ContextRequest(task_id="css-only", root=str(root), changed_paths=("styles.css",)),
        )
        assert not unrelated_context.get_elements_by_kind("business_observation")
        assert not unrelated_context.get_elements_by_kind("business_rule")
        assert not unrelated_context.get_elements_by_kind("business_process")
        (root / "billing.py").write_text(source.replace("idempotency_key=idempotency_key", "idempotency_key=other_key"),
                                          encoding="utf-8")
        stale_context = ContextCompiler(AgentStateStore(tmp_path / "context-stale.sqlite")).compile(ContextRequest(
            task_id="payment-retry-stale", root=str(root), changed_paths=("billing.py",),
        ))
        assert not stale_context.get_elements_by_kind("business_observation")
        assert not stale_context.get_elements_by_kind("business_rule")
        assert not stale_context.get_elements_by_kind("business_process")
        (root / "billing.py").write_text(source, encoding="utf-8")
        publish_files = subprocess.run(git_args + ["add", "-f", ".local-ai-hub/project.json",
                                                   ".local-ai-hub/knowledge"], capture_output=True)
        assert publish_files.returncode == 0, publish_files.stderr.decode(errors="replace")
        subprocess.run(git_args + ["-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                                  "commit", "--quiet", "-m", "publish business observation"],
                       check=True, capture_output=True)
        clone = tmp_path / "clone"
        subprocess.run(["git", "clone", "--quiet", str(root), str(clone)], check=True, capture_output=True)
        clone_context = ContextCompiler(AgentStateStore(tmp_path / "context-clone.sqlite")).compile(ContextRequest(
            task_id="payment-retry-clone", root=str(clone), changed_paths=("billing.py",),
        ))
        clone_observations = clone_context.get_elements_by_kind("business_observation")
        assert len(clone_observations) == 1, (clone_context.warnings, RepoKnowledgeStore(clone).catalog(),
                                              hashlib.sha256((clone / "billing.py").read_bytes()).hexdigest(), digest)
        assert clone_observations[0].element_id == business_context[0].element_id
        clone_rules = clone_context.get_elements_by_kind("business_rule")
        assert len(clone_rules) == 1
        assert clone_rules[0].element_id == rule_context[0].element_id
        assert clone_rules[0].provenance["source_freshness"] == "matching_sources"
        clone_processes = [row for row in RepoKnowledgeStore(clone).catalog()["records"]
                           if row["record"]["kind"] == "process"]
        assert len(clone_processes) == 1
        assert clone_processes[0]["record"]["id"] == processes[0]["record"]["id"]
        clone_process_context = clone_context.get_elements_by_kind("business_process")
        assert len(clone_process_context) == 1
        assert clone_process_context[0].element_id == process_context[0].element_id
    finally:
        prep.close()


def test_source_business_scan_continues_after_analysis_limited_file(tmp_path, monkeypatch):
    from local_ai_hub import repo_knowledge_discovery

    root = tmp_path / "source-scan"
    root.mkdir()
    config = {
        "server": {"state_dir": str(tmp_path / "state")},
        "preprocessing": {"model": "configured-model"},
        "security": {"allowed_roots": [str(root)]},
    }
    prep = ProjectPreprocessor(
        config, _Noop(), SimpleNamespace(index_reset=False, workspace_id=lambda _path: "workspace"),
        _Noop(), _Noop(), RepositoryTools(config), background_gpu=SimpleNamespace(ready=lambda: True),
    )
    try:
        prep.enabled = True
        assert prep.register(str(root))["success"] is True
        monkeypatch.setattr(repo_knowledge_discovery, "source_business_scan_enabled", lambda *_: True)
        outcomes = iter(("analysis_limited", "published"))
        published = []

        def publish(_config, _root, path, _digest, *, offset):
            assert offset == 0
            published.append(path)
            return {"status": next(outcomes), "next_offset": None}

        monkeypatch.setattr(repo_knowledge_discovery, "publish_source_business_page", publish)
        scan = {"version": 1, "status": "pending", "after_path": "", "scanned_files": 0}
        card = {"business_source_scan": scan, "business_logic": {"source_scan": {"status": "pending"}}}
        with closing(prep._connect()) as con, con:
            con.execute(
                "INSERT OR REPLACE INTO project_cards(root,revision_hash,card_json,updated_at) VALUES(?,?,?,?)",
                (str(root), "scan-revision", json.dumps(card), time.time()),
            )
            for path in ("a.py", "b.py"):
                con.execute(
                    """INSERT OR REPLACE INTO file_refs(root,path,content_hash,size,generation,updated_at)
                       VALUES(?,?,?,?,?,?)""",
                    (str(root), path, path, 10, 1, time.time()),
                )
            current = con.execute(
                "SELECT revision_hash,card_json FROM project_cards WHERE root=?", (str(root),),
            ).fetchone()

        assert prep._step_business_source_scan(str(root), current, card)

        with closing(prep._connect()) as con:
            stored = json.loads(con.execute(
                "SELECT card_json FROM project_cards WHERE root=?", (str(root),),
            ).fetchone()[0])
        result = stored["business_source_scan"]
        assert published == ["a.py", "b.py"]
        assert result["limited_files"] == 1
        assert result["scanned_files"] == 2
        assert result["after_path"] == "b.py"
        assert result["status"] == "pending"
        with closing(prep._connect()) as con:
            current = con.execute(
                "SELECT revision_hash,card_json FROM project_cards WHERE root=?", (str(root),),
            ).fetchone()
        assert prep._step_business_source_scan(
            str(root), current, {**stored, "business_source_scan": result},
        )
        with closing(prep._connect()) as con:
            stored = json.loads(con.execute(
                "SELECT card_json FROM project_cards WHERE root=?", (str(root),),
            ).fetchone()[0])
        result = stored["business_source_scan"]
        assert result["status"] == "partial"
        assert stored["business_logic"]["source_scan"]["status"] == "partial"

        failing_card = {
            "business_source_scan": {"version": 1, "status": "pending", "after_path": "", "scanned_files": 0},
            "business_logic": {"source_scan": {"status": "pending"}},
        }
        with closing(prep._connect()) as con, con:
            con.execute("UPDATE project_cards SET card_json=? WHERE root=?", (json.dumps(failing_card), str(root)))
            current = con.execute(
                "SELECT revision_hash,card_json FROM project_cards WHERE root=?", (str(root),),
            ).fetchone()
        monkeypatch.setattr(
            repo_knowledge_discovery, "publish_source_business_page",
            lambda *_args, **_kwargs: {"status": "changed", "next_offset": None},
        )
        assert prep._step_business_source_scan(str(root), current, failing_card)
        with closing(prep._connect()) as con:
            stored = json.loads(con.execute(
                "SELECT card_json FROM project_cards WHERE root=?", (str(root),),
            ).fetchone()[0])
        assert stored["business_source_scan"]["status"] == "publication_unavailable"
        assert stored["business_logic"]["source_scan"]["last_failure_code"] == "changed"
    finally:
        prep.close()


@pytest.mark.parametrize("phase", ["inventory", "hash"])
@pytest.mark.parametrize("damage", ["pruned", "malformed", "wrong-shape", "wrong-model", "valid"])
def test_completed_enrichment_recovers_unusable_cached_card(tmp_path, monkeypatch, damage, phase):
    root = tmp_path / "project"
    root.mkdir()
    source = b"class Thing:\n    pass\n"
    (root / "thing.py").write_bytes(source)
    model = "configured-model"
    cfg = {"server": {"state_dir": str(tmp_path / "state")}, "preprocessing": {"model": model}}
    calls = []

    def generate(tasks, **_kwargs):
        calls.extend(tasks)
        assert not prep._claim_file_card_enrichment(digest, model)
        return [{"success": True, "model": model, "data": _enriched_card(source.decode().splitlines()[0])}]

    gpu = SimpleNamespace(ready=lambda: True, generate_many=generate)
    prep = ProjectPreprocessor(cfg, _Noop(), SimpleNamespace(index_reset=False), _Noop(), _Noop(),
                               RepositoryTools(cfg), background_gpu=gpu)
    try:
        digest = _card_ref(prep, root, "thing.py", source)
        assert prep._step_file_card({"root": str(root), "phase": "file_card_enrichment"}) is True
        card_key = prep._content_card_key(digest)
        with closing(prep._connect()) as con:
            attached = con.execute("SELECT card_key FROM file_refs WHERE root=?", (str(root),)).fetchone()[0]
            assert attached == card_key
        assert not prep._claim_file_card_enrichment(digest, model)
        with closing(prep._connect()) as con:
            con.execute("UPDATE file_card_enrichment SET attempts=3 WHERE content_hash=?", (digest,))
            con.execute("DELETE FROM file_refs WHERE root=?", (str(root),))
            if damage == "pruned":
                con.execute("UPDATE content_cards SET accessed_at=0 WHERE card_key=?", (card_key,))
            elif damage == "malformed":
                con.execute("UPDATE content_cards SET card_json='{' WHERE card_key=?", (card_key,))
            elif damage == "wrong-shape":
                con.execute("UPDATE content_cards SET card_json='{}' WHERE card_key=?", (card_key,))
            elif damage == "wrong-model":
                con.execute("UPDATE content_cards SET model='unapproved-model' WHERE card_key=?", (card_key,))
            if damage in {"malformed", "wrong-shape", "wrong-model"}:
                con.execute("DELETE FROM content_cards WHERE model='deterministic-stub'")
            con.commit()
        if damage == "pruned":
            prep._last_db_maintenance = 0
            monkeypatch.setattr(prep, "_yield", lambda: False)
            monkeypatch.setattr(prep, "cleanup_deleted_projects", lambda: None)
            monkeypatch.setattr(prep, "cleanup_orphaned_indexes", lambda: None)
            assert prep._run_idle_database_maintenance()
            with closing(prep._connect()) as con:
                assert con.execute("SELECT 1 FROM content_cards WHERE card_key=?", (card_key,)).fetchone() is None

        _card_ref(prep, root, "thing.py", source)
        if damage == "valid":
            prep.cfg["disable_llm_card_synthesis"] = True
        if phase == "inventory":
            prep._link_content_reuse(str(root))
        else:
            with closing(prep._connect()) as con:
                con.execute(
                    "INSERT INTO projects(root,workspace,status,phase,generation,registered_at,updated_at) "
                    "VALUES(?,?,'queued','hash',1,1,1)", (str(root), 'fixture-workspace'),
                )
                con.execute("UPDATE file_refs SET content_hash='',needs_hash=1 WHERE root=?", (str(root),))
                con.commit()
            assert prep._step_hash({"root": str(root)}) is True
        with closing(prep._connect()) as con:
            early = con.execute("SELECT card_key FROM file_refs WHERE root=?", (str(root),)).fetchone()[0]
        if damage == "valid":
            assert early == card_key
        else:
            assert early != card_key
            assert prep._step_file_card({"root": str(root), "phase": "file_card_enrichment"}) is True
        assert len(calls) == (1 if damage == "valid" else 2)
        with closing(prep._connect()) as con:
            attached = con.execute("SELECT card_key FROM file_refs WHERE root=?", (str(root),)).fetchone()[0]
            state = con.execute("SELECT status,attempts FROM file_card_enrichment WHERE content_hash=?", (digest,)).fetchone()
        assert attached == card_key
        assert tuple(state) == ("complete", 3 if damage == "valid" else 1)
    finally:
        prep.close()


def test_idle_maintenance_recovers_attached_corrupt_cards(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    model = "configured-model"
    cfg = {
        "server": {"state_dir": str(tmp_path / "state")},
        "preprocessing": {
            "model": model,
            "reject_temp_projects": False,
            # Fixture writes must keep the project complete until maintenance runs.
            "fs_watcher_enabled": False,
        },
    }
    calls = []

    def generate(tasks, **_kwargs):
        calls.extend(tasks)
        return [{"success": True, "model": model, "data": _enriched_card("NAME =")} for _ in tasks]

    gpu = SimpleNamespace(ready=lambda: True, generate_many=generate)
    rag = SimpleNamespace(index_reset=False, workspace_id=lambda _root: "workspace")
    prep = ProjectPreprocessor(cfg, _Noop(), rag, _Noop(), _Noop(),
                               RepositoryTools(cfg), background_gpu=gpu)
    try:
        assert prep.register(str(root))["success"] is True
        prep._set_project(str(root), phase="complete", status="complete")
        attached = {}
        valid = json.dumps(_enriched_card())
        records = {
            "malformed": "{", "non-object": "[]", "wrong-shape": "{}",
            "dangling": None, "wrong-content": valid, "current": valid,
            "legacy": json.dumps({"purpose": "Older card still readable", "symbols": ["x" * 180]}),
        }
        for name, payload in records.items():
            path = f"{name}.py"
            source = f"NAME = {name!r}\n".encode()
            (root / path).write_bytes(source)
            digest = hashlib.sha256(source).hexdigest()
            key = prep._content_card_key(digest) if name in {"current", "wrong-shape"} else name
            attached[path] = key
            _card_ref(prep, root, path, source, key)
            if payload is not None:
                with closing(prep._connect()) as con:
                    con.execute(
                        "INSERT INTO content_cards(card_key,content_hash,model,analyzer_version,card_json,created_at,accessed_at) VALUES(?,?,?,?,?,0,?)",
                        (key, "other-content" if name == "wrong-content" else digest,
                         model, PREPROCESS_ANALYZER_VERSION, payload, time.time()),
                    )
                    con.commit()
            if name == "wrong-shape":
                claim = prep._claim_file_card_enrichment(digest, model)
                assert claim is not None
                assert prep._finish_file_card_enrichment(claim, success=True)

        prep._last_db_maintenance = 0
        monkeypatch.setattr(prep, "_yield", lambda: False)
        monkeypatch.setattr(prep, "cleanup_deleted_projects", lambda: None)
        monkeypatch.setattr(prep, "cleanup_orphaned_indexes", lambda: None)
        assert prep._run_idle_database_maintenance()
        with closing(prep._connect()) as con:
            linked = dict(con.execute("SELECT path,card_key FROM file_refs WHERE root=?", (str(root),)))
        # A current-version but incomplete legacy model card is no longer linked
        # into preprocessing context; keep its cached payload for non-destructive recovery.
        kept = {path: key for path, key in attached.items() if path == "current.py"}
        assert {path: key for path, key in linked.items() if key is not None} == kept
        assert linked["legacy.py"] is None
        state = prep._project_row(str(root))
        assert (state["phase"], state["status"]) == ("files", "queued")
        assert prep._step_file_card(dict(state)) is True
        assert prep._step_file_card({"root": str(root), "phase": "file_card_enrichment"}) is True
        assert len(calls) == 6
        with closing(prep._connect()) as con:
            infos = dict(con.execute("SELECT path,card_key FROM file_refs WHERE root=?", (str(root),)))
            assert con.execute("SELECT card_json FROM content_cards WHERE card_key='legacy'").fetchone()[0]
        assert all(infos.values())
        assert {path: infos[path] for path in kept} == kept

        prep._set_project(str(root), phase="complete", status="complete", paused=1)
        with closing(prep._connect()) as con:
            con.execute("UPDATE file_refs SET card_key='missing' WHERE root=? AND path='dangling.py'", (str(root),))
            con.commit()
        prep._last_db_maintenance = 0
        assert prep._run_idle_database_maintenance()
        with closing(prep._connect()) as con:
            assert con.execute("SELECT card_key FROM file_refs WHERE root=? AND path='dangling.py'", (str(root),)).fetchone()[0] == "missing"
        assert prep._project_row(str(root))["paused"] == 1
    finally:
        prep.close()


@pytest.mark.parametrize("mode", ["normal", "deferred", "deferred-disabled"])
def test_file_card_enrichment_refreshes_module_and_project_cards(tmp_path, monkeypatch, mode):
    root = tmp_path / "project"
    (root / "src").mkdir(parents=True)
    source = b"class Example:\n    pass\n"
    (root / "src" / "example.py").write_bytes(source)
    model = "configured-model"
    cfg = {"server": {"state_dir": str(tmp_path / "state")}, "preprocessing": {
        "enabled": False, "model": model, "reject_temp_projects": False, "disable_llm_card_synthesis": True,
    }}
    calls = []

    def generate(tasks, **_kwargs):
        calls.extend(tasks)
        return [{"success": True, "model": model, "data": _enriched_card(source.decode().splitlines()[0])} for _ in tasks]

    gpu = SimpleNamespace(ready=lambda: True, generate_many=generate)
    services = SimpleNamespace(repo_profile=lambda _root: {}, repo_map=lambda *_args: {})
    module_inputs, project_inputs = [], []

    def module_card(_root, _module, cards):
        module_inputs.append(cards[0]["card"].get("epistemic_class"))
        return {"success": True, "confidence": 1, "card": {"purpose": cards[0]["card"]["purpose"]}}

    def project_card(_root, _profile, _map, modules):
        project_inputs.append(modules[0].get("epistemic_class"))
        return {"success": True, "confidence": 1, "card": {"summary": modules[0]["purpose"]}}

    deterministic = SimpleNamespace(
        module_card=module_card,
        project_card=project_card,
    )
    rag = SimpleNamespace(index_reset=False, workspace_id=lambda _root: "workspace")
    prep = ProjectPreprocessor(cfg, services, rag, _Noop(), _Noop(), RepositoryTools(cfg),
                               background_gpu=gpu)
    try:
        key = str(root)
        prep.enabled = True
        assert prep.register(key)["success"] is True
        prep.deterministic = deterministic
        monkeypatch.setattr(prep, "_yield", lambda: False)
        digest = _card_ref(prep, root, "src/example.py", source)
        assert prep._step_file_card({"root": key, "phase": "files"})
        assert prep._step_module({"root": key, "phase": "modules"})
        assert prep._step_project({"root": key, "phase": "project"})
        assert module_inputs[-1] == "deterministic_fact"
        assert project_inputs[-1] == "deterministic_fact"
        with closing(prep._connect()) as con:
            old_project = con.execute("SELECT revision_hash,card_json FROM project_cards WHERE root=?", (key,)).fetchone()
        assert json.loads(old_project["card_json"])["summary"] == "source file (.py)"
        assert prep.lookup(key, "example")["project"]["summary"] == "source file (.py)"

        prep.cfg["disable_llm_card_synthesis"] = False
        phase = "files" if mode == "normal" else "file_card_enrichment"
        prep._set_project(key, phase=phase, status="queued")
        assert prep._step(dict(prep._project_row(key)))
        if mode == "deferred-disabled":
            prep.cfg["disable_llm_card_synthesis"] = True
        visited = []
        for _ in range(16):
            row = dict(prep._project_row(key))
            visited.append(row["phase"])
            if row["phase"] in {"hot_queries", "complete"}:
                break
            assert prep._step(row)
        assert visited[-1] == ("hot_queries" if mode == "normal" else "complete"), visited
        assert "diagnostics" not in visited
        if mode == "normal":
            assert calls == []
            prep._set_project(key, phase="file_card_enrichment", status="queued")
            assert prep._step(dict(prep._project_row(key)))
            for _ in range(8):
                row = dict(prep._project_row(key))
                if row["phase"] == "complete":
                    break
                assert prep._step(row)
        assert len(calls) == 1
        assert prep.lookup(key, "example")["project"]["summary"] == _enriched_card()["purpose"]
        assert module_inputs[-1] == "llm_draft"
        assert project_inputs[-1] == "llm_draft"
        assert prep.lookup(key, "example")["project"]["epistemic_class"] == "llm_draft"
        with closing(prep._connect()) as con:
            project = con.execute("SELECT revision_hash,card_json FROM project_cards WHERE root=?", (key,)).fetchone()
            assert json.loads(project["card_json"])["summary"] == _enriched_card()["purpose"]
            assert project["revision_hash"] != old_project["revision_hash"]
            card_key = prep._content_card_key(digest)
            current_card_json = con.execute("SELECT card_json FROM content_cards WHERE card_key=?", (card_key,)).fetchone()[0]
            current_card = json.loads(current_card_json)
            con.execute("UPDATE content_cards SET card_json=? WHERE card_key=?",
                        (json.dumps(current_card, indent=2, sort_keys=True), card_key))
            con.commit()
        assert prep._modules_needing_card(key) == []
        with closing(prep._connect()) as con:
            changed_card = {**_enriched_card(), "purpose": "Corrected source summary"}
            con.execute("UPDATE content_cards SET card_json=? WHERE card_key=?", (json.dumps(changed_card), card_key))
            con.commit()
        assert [module for module, _, _ in prep._modules_needing_card(key)] == ["src"]
    finally:
        prep.close()


def test_hot_query_capsule_uses_current_module_summaries(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    key = str(root)
    cfg = {"server": {"state_dir": str(tmp_path / "state")},
           "preprocessing": {"enabled": False, "hot_queries": ["navigation"]}}
    revision = ["unchanged-rag"]
    rag = SimpleNamespace(index_reset=False, revision=lambda **_kwargs: revision[0])
    prep = ProjectPreprocessor(cfg, None, rag, None, None, RepositoryTools(cfg))
    generated = []

    def deterministic_query(_root, query, **_kwargs):
        generated.append(query)
        return {"direct_answer": True, "confidence": 1}

    prep.deterministic = SimpleNamespace(query=deterministic_query, related_paths=lambda *_args: ["src/example.py"])
    monkeypatch.setattr(prep, "_yield", lambda: False)
    old_module = {"module": "src", "purpose": "old navigation"}
    capsule = {"intent": "navigation", "paths": ["src/example.py"], "modules": [old_module]}
    try:
        with closing(prep._connect()) as con:
            con.execute(
                "INSERT INTO projects(root,workspace,status,phase,registered_at,updated_at) VALUES(?,?,'running','hot_queries',1,1)",
                (key, "workspace"),
            )
            con.execute("INSERT INTO hot_query_state(root,query,revision_hash,updated_at) VALUES(?,'navigation',?,1)",
                        (key, revision[0]))
            con.execute(
                "INSERT INTO task_capsules(root,query,revision_hash,capsule_json,updated_at) VALUES(?,'navigation',?,?,1)",
                (key, revision[0], json.dumps(capsule)),
            )
            con.commit()
        prep._store_module_card(key, "src", "old-module", {"purpose": old_module["purpose"]})
        before = prep.lookup(key, "navigation")
        assert before["capsules"][0]["modules"] == [old_module]

        prep._store_module_card(key, "src", "new-module", {"purpose": "unrelated implementation"})
        prep._store_module_card(key, "docs", "new-docs", {"purpose": "new navigation"})
        after = prep.lookup(key, "navigation")
        assert after["context_revision"] != before["context_revision"]
        assert after["capsules"][0]["paths"] == capsule["paths"]
        assert after["capsules"][0]["modules"] == [{"module": "docs", "purpose": "new navigation"}]
        assert prep._step_hot_query(dict(prep._project_row(key))) is True
        assert generated == []

        revision[0] = "new-rag"
        assert prep._step_hot_query(dict(prep._project_row(key))) is True
        assert generated == ["navigation"]
        with closing(prep._connect()) as con:
            persisted = con.execute("SELECT capsule_json FROM task_capsules WHERE root=?", (key,)).fetchone()[0]
        assert "modules" not in json.loads(persisted)
        assert prep.lookup(key, "navigation")["capsules"][0]["modules"] == after["capsules"][0]["modules"]
    finally:
        prep.close()


@pytest.mark.parametrize("modules_allowed", [True, False])
def test_removed_module_disappears_from_project_and_capsule(tmp_path, monkeypatch, modules_allowed):
    root = tmp_path / "project"
    key = str(root)
    cfg = {"server": {"state_dir": str(tmp_path / "state")},
           "preprocessing": {"enabled": False, "reject_temp_projects": False, "model": "configured-model"}}
    services = SimpleNamespace(repo_profile=lambda _root: {}, repo_map=lambda *_args: {})
    rag = SimpleNamespace(index_reset=False, workspace_id=lambda _root: "workspace")
    prep = ProjectPreprocessor(cfg, services, rag, _Noop(), _Noop(), RepositoryTools(cfg))
    try:
        source = b"value = 1\n"
        for module in ("gone", "pending"):
            path = root / module / "source.py"
            path.parent.mkdir(parents=True)
            path.write_bytes(source)
        prep.enabled = True
        assert prep.register(key)["success"] is True
        monkeypatch.setattr(prep, "_yield", lambda: False)
        gone_summary = {"module": "gone", "purpose": "navigation for removed source"}
        for module in ("gone", "pending"):
            _card_ref(prep, root, f"{module}/source.py", source)
            prep._store_module_card(key, module, f"rev-{module}", {"purpose": f"navigation for {module}"})
        other_root = str(tmp_path / "other-worktree")
        prep._store_module_card(other_root, "gone", "other-rev", {"purpose": "other navigation"})
        with closing(prep._connect()) as con:
            con.execute(
                "INSERT INTO project_cards(root,revision_hash,card_json,updated_at) VALUES(?,'old-project',?,1)",
                (key, json.dumps({"summary": "gone, pending"})),
            )
            con.execute(
                "INSERT INTO task_capsules(root,query,revision_hash,capsule_json,updated_at) VALUES(?,'navigation','rag',?,1)",
                (key, json.dumps({"intent": "navigation", "modules": [gone_summary]})),
            )
            con.commit()
        before = prep.lookup(key, "navigation")
        assert {item["module"] for item in before["capsules"][0]["modules"]} == {"gone", "pending"}

        (root / "gone" / "source.py").unlink()
        assert prep._step_inventory(dict(prep._project_row(key)))
        prep._set_project(key, phase="modules", status="running")
        prep.deterministic = SimpleNamespace(project_card=lambda _root, _profile, _map, modules: {
            "success": True, "confidence": 1,
            "card": {"summary": ", ".join(item["module"] for item in modules)},
        })
        monkeypatch.setattr(prep, "_project_phase_allowed", lambda _root, phase: phase != "modules" or modules_allowed)
        assert prep._step(dict(prep._project_row(key)))
        assert prep._project_row(key)["phase"] == "project"

        with monkeypatch.context() as patch:
            patch.setattr(prep, "deterministic", None)
            patch.setattr(prep, "_gpu_yield", lambda: False)
            patch.setattr(prep, "_run_background_generate", lambda *_args: {"preempted": True})
            assert prep._step(dict(prep._project_row(key))) is False
        assert prep.lookup(key, "navigation")["project"]["summary"] == "gone, pending"
        assert {item["module"] for item in prep.lookup(key, "navigation")["modules"]} == {"gone", "pending"}

        render = prep.deterministic.project_card

        def restore_before_publish(*args):
            _card_ref(prep, root, "gone/source.py", source)
            return render(*args)

        with monkeypatch.context() as patch:
            patch.setattr(prep.deterministic, "project_card", restore_before_publish)
            assert prep._step(dict(prep._project_row(key))) is False
        assert prep.lookup(key, "navigation")["project"]["summary"] == "gone, pending"
        with closing(prep._connect()) as con:
            con.execute("DELETE FROM file_refs WHERE root=? AND path='gone/source.py'", (key,))
            con.commit()

        assert prep._step(dict(prep._project_row(key)))
        after = prep.lookup(key, "navigation")
        assert [item["module"] for item in after["modules"]] == ["pending"]
        assert [item["module"] for item in after["capsules"][0]["modules"]] == ["pending"]
        assert after["project"]["summary"] == "pending"
        with closing(prep._connect()) as con:
            assert con.execute("SELECT revision_hash FROM module_cards WHERE root=? AND module='gone'", (other_root,)).fetchone()[0] == "other-rev"
    finally:
        prep.close()


@pytest.mark.parametrize("evidence_mode", ["matching", "missing", "wrong_quote", "wrong_value", "wrong_case"])
def test_deterministic_card_is_saved_before_source_enrichment(tmp_path, evidence_mode):
    root = tmp_path / "project"
    root.mkdir()
    source = b"class Thing:\n    pass\n"
    (root / "thing.py").write_bytes(source)
    cfg = {"server": {"state_dir": str(tmp_path / "state")},
           "preprocessing": {"model": "qwen3.5:4b-q4_K_M", "disable_llm_card_synthesis": False}}
    calls = []

    class _Deterministic:
        def file_card(self, _root, _path):
            return {"success": True, "card": {"purpose": "provisional Thing", "symbols": ["Thing"]}}

    def generate(tasks, **_kwargs):
        with closing(prep._connect()) as con:
            row = con.execute(
                "SELECT c.model FROM file_refs f JOIN content_cards c ON c.card_key=f.card_key WHERE f.root=?",
                (str(root),),
            ).fetchone()
        assert row[0] == "deterministic"
        calls.extend(tasks)
        card = _enriched_card()
        quote = {"wrong_quote": "invented source", "wrong_case": "CLASS THING:"}.get(evidence_mode, "class Thing:")
        value = "Unrelated purpose" if evidence_mode == "wrong_value" else card["purpose"]
        card["evidence"] = [] if evidence_mode == "missing" else [{"field": "purpose", "value": value, "quote": quote}]
        return [{"success": True, "model": "qwen3.5:4b-q4_K_M", "data": card}]

    gpu = SimpleNamespace(ready=lambda: True, generate_many=generate)
    prep = ProjectPreprocessor(cfg, _Noop(), SimpleNamespace(index_reset=False), _Noop(), _Noop(),
                               RepositoryTools(cfg), deterministic=_Deterministic(), background_gpu=gpu)
    try:
        digest = _card_ref(prep, root, "thing.py", source)
        assert prep._step_file_card({"root": str(root), "phase": "file_card_enrichment"}) is True
        assert len(calls) == 1
        assert calls[0]["source"] == "preprocess:file-card"
        assert "provisional Thing" in calls[0]["prompt"]
        assert "class Thing" in calls[0]["prompt"]
        assert prep._content_card_key(digest)
        with closing(prep._connect()) as con:
            row = con.execute(
                "SELECT c.model,c.card_json FROM file_refs f JOIN content_cards c ON c.card_key=f.card_key WHERE f.root=?",
                (str(root),),
            ).fetchone()
        if evidence_mode == "matching":
            assert row[0] == "qwen3.5:4b-q4_K_M"
            card = json.loads(row[1])
            assert card["purpose"] == "Verified source summary"
            assert card["epistemic_class"] == "llm_draft"
        else:
            assert row[0] == "deterministic"
            assert "Verified source summary" not in row[1]
            with closing(prep._connect()) as con:
                status = con.execute("SELECT status,last_error FROM file_card_enrichment WHERE content_hash=?", (digest,)).fetchone()
            assert status[0] != "complete"
            assert "source-grounded evidence" in status[1]
    finally:
        prep.close()


def test_old_deterministic_cache_hit_does_not_skip_enrichment(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    source = b"# old cached source\n"
    (root / "notes.md").write_bytes(source)
    cfg = {"server": {"state_dir": str(tmp_path / "state")},
           "preprocessing": {"model": "configured-model", "disable_llm_card_synthesis": False}}
    calls = []
    gpu = SimpleNamespace(ready=lambda: True,
                          generate_many=lambda tasks, **_kw: calls.extend(tasks) or [
                              {"success": True, "model": "configured-model", "data": _enriched_card("# old cached source")}])
    prep = ProjectPreprocessor(cfg, _Noop(), SimpleNamespace(index_reset=False), _Noop(), _Noop(),
                               RepositoryTools(cfg), background_gpu=gpu)
    try:
        digest = hashlib.sha256(source).hexdigest()
        legacy_key = path_file_card_key(digest, "deterministic", str(root), "notes.md")
        with closing(prep._connect()) as con:
            con.execute(
                "INSERT INTO content_cards(card_key,content_hash,model,analyzer_version,card_json,created_at,accessed_at,hits) VALUES(?,?,?,?,?,?,?,?)",
                (legacy_key, digest, "deterministic", PREPROCESS_ANALYZER_VERSION,
                 '{"purpose":"old provisional","symbols":[],"dependencies":[],"side_effects":[],"risks":[],"tests":[],"keywords":[]}', 0, 0, 1),
            )
            con.execute(
                "INSERT INTO file_refs(root,path,content_hash,size,generation,card_key,updated_at) VALUES(?,?,?,?,?,?,?)",
                (str(root), "notes.md", digest, len(source), 1, legacy_key, 0),
            )
            con.commit()
        assert prep._step_file_card({"root": str(root), "phase": "file_card_enrichment"}) is True
        assert len(calls) == 1
        assert "old provisional" in calls[0]["prompt"]
    finally:
        prep.close()


def test_same_source_across_projects_is_enriched_once_per_pipeline(tmp_path):
    cfg = {"server": {"state_dir": str(tmp_path / "state")},
           "preprocessing": {"model": "configured-model", "disable_llm_card_synthesis": False}}
    calls = []
    gpu = SimpleNamespace(ready=lambda: True,
                          generate_many=lambda tasks, **_kw: calls.extend(tasks) or [
                              {"success": True, "model": "configured-model", "data": _enriched_card("shared source")}])
    prep = ProjectPreprocessor(cfg, _Noop(), SimpleNamespace(index_reset=False), _Noop(), _Noop(),
                               RepositoryTools(cfg), background_gpu=gpu)
    source = b"shared source\n"
    try:
        digest = hashlib.sha256(source).hexdigest()
        roots = [tmp_path / "one", tmp_path / "two"]
        for root in roots:
            root.mkdir()
            (root / "same.txt").write_bytes(source)
        provisional_keys = {
            str(root): path_file_card_key(digest, "deterministic-stub", str(root), "same.txt")
            for root in roots
        }
        with closing(prep._connect()) as con:
            for root, card_key in provisional_keys.items():
                con.execute(
                    "INSERT INTO content_cards(card_key,content_hash,model,analyzer_version,card_json,created_at,accessed_at,hits) VALUES(?,?,?,?,?,?,?,?)",
                    (card_key, digest, "deterministic-stub", PREPROCESS_ANALYZER_VERSION,
                     '{"purpose":"provisional","symbols":[],"dependencies":[],"side_effects":[],"risks":[],"tests":[],"keywords":[],"epistemic_class":"deterministic_fact"}', 0, 0, 1),
                )
            for root in roots:
                con.execute(
                    "INSERT INTO file_refs(root,path,content_hash,size,generation,card_key,updated_at) VALUES(?,?,?,?,?,?,?)",
                    (str(root), "same.txt", digest, len(source), 1, provisional_keys[str(root)], 0),
                )
            con.commit()
        for root in roots:
            assert prep._step_file_card({"root": str(root), "phase": "file_card_enrichment"}) is True
        assert len(calls) == 1
        with closing(prep._connect()) as con:
            linked = con.execute("SELECT COUNT(*) FROM file_refs WHERE card_key=?", (prep._content_card_key(digest),)).fetchone()[0]
        assert linked == 2
    finally:
        prep.close()


def test_changed_source_rejects_late_model_result(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    source = b"class Thing:\n    pass\n"
    path = root / "thing.py"
    path.write_bytes(source)
    cfg = {"server": {"state_dir": str(tmp_path / "state")},
           "preprocessing": {"model": "configured-model", "disable_llm_card_synthesis": False}}
    prep = None

    class _Deterministic:
        def file_card(self, _root, _path):
            return {"success": True, "card": {"purpose": "provisional", "symbols": []}}

    def generate(_tasks, **_kwargs):
        path.write_text("class Changed:\n    pass\n", encoding="utf-8")
        return [{"success": True, "model": "configured-model", "data": _enriched_card()}]

    gpu = SimpleNamespace(ready=lambda: True, generate_many=generate)
    prep = ProjectPreprocessor(cfg, _Noop(), SimpleNamespace(index_reset=False), _Noop(), _Noop(),
                               RepositoryTools(cfg), deterministic=_Deterministic(), background_gpu=gpu)
    try:
        digest = _card_ref(prep, root, "thing.py", source)
        assert prep._step_file_card({"root": str(root), "phase": "file_card_enrichment"}) is True
        with closing(prep._connect()) as con:
            assert con.execute(
                "SELECT COUNT(*) FROM content_cards WHERE content_hash=? AND model='configured-model'",
                (digest,),
            ).fetchone()[0] == 0
            linked = con.execute("SELECT card_key FROM file_refs WHERE root=?", (str(root),)).fetchone()[0]
            assert con.execute("SELECT model FROM content_cards WHERE card_key=?", (linked,)).fetchone()[0] == "deterministic"
    finally:
        prep.close()


def test_default_file_card_synthesis_enabled_and_background_gpu_profile_defaults(tmp_path):
    root = Path(__file__).resolve().parents[1]
    for defaults_path in (root / "defaults.toml", root / "src/local_ai_hub/defaults.toml"):
        with defaults_path.open("rb") as handle:
            defaults = tomllib.load(handle)
        assert defaults["preprocessing"]["disable_llm_card_synthesis"] is False
        assert defaults["background_gpu"]["enabled"] is True
    assert PROFILE_OVERRIDES["cpu"]["background_gpu"]["enabled"] is False
    assert PROFILE_OVERRIDES["cpu"]["background_gpu"]["cpu_fallback_enabled"] is True
    assert PROFILE_OVERRIDES["integrated"]["background_gpu"].get("enabled", True) is False

    config_path = tmp_path / "config.toml"
    config_path.write_text("[local_ai_hub]\nconfig_schema_version = 1\n", encoding="utf-8")
    effective = load_config(config_path, probe_hardware=False)
    assert effective["preprocessing"]["disable_llm_card_synthesis"] is False
    assert effective["background_gpu"]["enabled"] is True
    config_path.write_text("[local_ai_hub]\nconfig_schema_version = 1\n[preprocessing]\ndisable_llm_card_synthesis = true\n[background_gpu]\nenabled = false\n", encoding="utf-8")
    override = load_config(config_path, probe_hardware=False)
    assert override["preprocessing"]["disable_llm_card_synthesis"] is True
    assert override["background_gpu"]["enabled"] is False


def _provisional_enrichment_fixture(tmp_path, gpu):
    root = tmp_path / "project"
    root.mkdir()
    source = b"class Existing:\n    pass\n"
    (root / "existing.py").write_bytes(source)
    cfg = {"server": {"state_dir": str(tmp_path / "state")},
           "preprocessing": {"enabled": False, "fs_watcher_enabled": False,
                            "model": "configured-model", "disable_llm_card_synthesis": False}}
    prep = ProjectPreprocessor(cfg, _Noop(), SimpleNamespace(index_reset=False), _Noop(), _Noop(),
                               RepositoryTools(cfg), background_gpu=gpu)
    # Keep registration enabled for direct fixture steps, but avoid starting
    # unrelated background workers that race the selector state under test.
    prep.enabled = True
    digest = hashlib.sha256(source).hexdigest()
    card_key = path_file_card_key(digest, "deterministic-stub", str(root), "existing.py")
    with closing(prep._connect()) as con:
        con.execute(
            "INSERT INTO content_cards(card_key,content_hash,model,analyzer_version,card_json,created_at,accessed_at,hits) VALUES(?,?,?,?,?,?,?,?)",
            (card_key, digest, "deterministic-stub", PREPROCESS_ANALYZER_VERSION,
             '{"purpose":"provisional","symbols":[],"dependencies":[],"side_effects":[],"risks":[],"tests":[],"keywords":[],"epistemic_class":"deterministic_fact"}', 0, 0, 0),
        )
        con.execute(
            "INSERT INTO file_refs(root,path,content_hash,size,generation,card_key,updated_at) VALUES(?,?,?,?,?,?,?)",
            (str(root), "existing.py", digest, len(source), 1, card_key, 0),
        )
        con.commit()
    return prep, root, digest, card_key


def test_tiny_card_failure_never_uses_foreground_model_fallbacks(tmp_path):
    prep, root, digest, provisional_key = _provisional_enrichment_fixture(tmp_path, None)
    calls = []
    prep.config["models"] = {"fast_code": "foreground-7b", "heavy_code": "foreground-9b"}
    prep.services = SimpleNamespace(_fallback_models=lambda _: ["foreground-7b", "foreground-9b"])

    def generate(model, *_args, **_kwargs):
        calls.append(model)
        return {"success": False, "model": model, "error_code": "invalid_preprocess_json"}

    prep._run_background_generate = generate
    try:
        assert prep._file_card_enrichment_enabled()
        assert prep._role_graph().fallback_models == ()
        prep._step_file_card({"root": str(root), "phase": "file_card_enrichment"})
        assert calls == ["configured-model"]
        with closing(prep._connect()) as con:
            assert con.execute("SELECT card_key FROM file_refs WHERE root=?", (str(root),)).fetchone()[0] == provisional_key
            assert con.execute("SELECT status FROM file_card_enrichment WHERE content_hash=?", (digest,)).fetchone()[0] == "failed"
    finally:
        prep.close()


def test_preprocessing_fallback_shares_primary_call_budget(tmp_path):
    from local_ai_hub.request_budget import current_execution_budget
    prep, root, _digest, provisional_key = _provisional_enrichment_fixture(tmp_path, None)
    prep.cfg["refiner_model"] = "bounded-prep-alternative"
    prep.config["execution_budget"] = {"limits": {"max_model_calls": 1}}
    calls = []

    def generate(model, *_args, **_kwargs):
        ledger = current_execution_budget()
        assert ledger is not None
        ledger.reserve(model, 20, 10)
        calls.append(model)
        return {"success": False, "model": model, "error_code": "invalid_preprocess_json"}

    prep._run_background_generate = generate
    try:
        prep._step_file_card({"root": str(root), "phase": "file_card_enrichment"})
        assert calls == ["configured-model"]
        assert current_execution_budget() is None
        with closing(prep._connect()) as con:
            assert con.execute("SELECT card_key FROM file_refs WHERE root=?", (str(root),)).fetchone()[0] == provisional_key
    finally:
        prep.close()


@pytest.mark.parametrize("operator_call_limit", [None, 2])
def test_scheduled_hierarchical_preprocessing_accounts_for_refiner_and_target(tmp_path, operator_call_limit):
    from local_ai_hub.request_budget import current_execution_budget

    prep, root, digest, provisional_key = _provisional_enrichment_fixture(tmp_path, None)
    prep.cfg.update(cascade_enabled=True, hierarchical_semantic_enabled=True,
                    draft_model="draft-fixture", refiner_model="refiner-fixture",
                    file_card_output_tokens=3072)
    if operator_call_limit is not None:
        prep.config["execution_budget"] = {"limits": {"max_model_calls": operator_call_limit}}
    calls = []

    def generate(model, prompt, system, schema, max_tokens, source, **kwargs):
        ledger = current_execution_budget()
        assert ledger is not None
        ticket = ledger.reserve(model, 20, max_tokens)
        ticket.complete(input_tokens=20, output_tokens=max_tokens, confirmed=True)
        calls.append((model, source, max_tokens))
        if source != "preprocess:file-card":
            # Advisory stages need not produce a usable hint. Their physical
            # attempt is still charged and must not consume the target's slot.
            return {"success": False, "model": model, "error_code": "invalid_preprocess_json"}
        card = _enriched_card("class Existing:")
        card["symbols"] = ["Existing"]
        return {"success": True, "model": model, "data": card}

    prep._run_background_generate = generate
    try:
        assert prep._role_graph().hierarchical
        assert prep._role_graph().fallback_models == ()
        prep._step_file_card({"root": str(root), "phase": "file_card_enrichment"})
        expected = [("draft-fixture", "preprocess:draft-card", 384),
                    ("refiner-fixture", "preprocess:refiner-card", 512)]
        if operator_call_limit is None:
            expected.append(("configured-model", "preprocess:file-card", 3072))
        assert calls == expected
        assert current_execution_budget() is None
        with closing(prep._connect()) as con:
            row = con.execute(
                "SELECT f.card_key,c.model FROM file_refs f JOIN content_cards c ON c.card_key=f.card_key WHERE f.root=?",
                (str(root),),
            ).fetchone()
            status = con.execute(
                "SELECT status FROM file_card_enrichment WHERE content_hash=?", (digest,),
            ).fetchone()[0]
        if operator_call_limit is None:
            assert row[1] == "configured-model" and status == "complete"
        else:
            assert row[0] == provisional_key and status != "complete"
    finally:
        prep.close()


def test_foreground_arrival_yields_remaining_cards_and_resumes_without_repeating_prefix(tmp_path):
    prep, root, _digest, _provisional_key = _provisional_enrichment_fixture(tmp_path, None)
    source = b"class Second:\n    pass\n"
    (root / "second.py").write_bytes(source)
    _card_ref(prep, root, "second.py", source)
    busy = [False]
    prep.scheduler = SimpleNamespace(foreground_busy=lambda: busy[0])
    calls = []

    def generate(model, prompt, *_args, **_kwargs):
        calls.append(prompt.splitlines()[0])
        busy[0] = True
        path = prompt.splitlines()[0].removeprefix("FILE: ")
        quote = (root / path).read_text(encoding="utf-8").splitlines()[0]
        return {"success": True, "model": model, "data": _enriched_card(quote)}

    prep._run_background_generate = generate
    try:
        assert prep._step_file_card({"root": str(root), "phase": "file_card_enrichment"}) is True
        assert len(calls) == 1
        with closing(prep._connect()) as con:
            states = [tuple(row) for row in con.execute("SELECT status,attempts,lease_until FROM file_card_enrichment ORDER BY status")]
        assert states == [("complete", 1, 0), ("pending", 0, 0)]
        busy[0] = False
        assert prep._step_file_card({"root": str(root), "phase": "file_card_enrichment"}) is True
        assert len(calls) == len(set(calls)) == 2
    finally:
        prep.close()


def test_semantic_card_cache_ignores_evaluation_receipts_but_tracks_pipeline_config(tmp_path):
    prep, _root, digest, _provisional_key = _provisional_enrichment_fixture(tmp_path, None)
    try:
        before = prep._content_card_key(digest)
        prep.config["_execution_manifest"] = {
            "schema_version": 1,
            "tasks": {"preprocess": {"state": "red", "routes": []}},
        }
        assert prep._content_card_key(digest) == before
        prep.cfg["file_card_output_tokens"] = 3073
        assert prep._content_card_key(digest) != before
    finally:
        prep.close()


def test_file_card_enrichment_does_not_require_installed_evaluation_receipt():
    prep = object.__new__(ProjectPreprocessor)
    prep.config = {"_execution_manifest": {}}
    prep.cfg = {}
    prep._configured_preprocessing_model = lambda: "custom-prep-model"
    prep._file_card_fallbacks = lambda _model: ()
    prep._exclusive_mode_active = lambda: False
    prep._background_work_allowed = lambda: True

    assert prep._file_card_enrichment_enabled()


def _cpu_capacity_worker(tmp_path, *, admitted=True, model_present=True):
    worker = object.__new__(IdleGPUWorker)
    worker.config = {"server": {"state_dir": str(tmp_path)}, "preprocessing": {}}
    worker._cpu_config = {"model_execution": {"background": {"context_tokens": 8192}}}
    worker.model = "configured-cpu-model"
    worker._closed = False
    worker.cpu_fallback_enabled = True
    worker.cpu_endpoint = "http://127.0.0.1:11438"
    worker._setup_lock, worker._lock = threading.RLock(), threading.RLock()
    worker._cpu_lease, worker._cpu_stop_unconfirmed = False, False
    worker._cpu_capacity_lease = None
    worker._cpu_capacity_owner = "cpu-test-owner"
    worker._cpu_threads = 2
    worker._cpu_retry_after, worker._cpu_retry_interval = 0.0, 60.0
    worker._cpu_pending_task = {"prompt": "source", "system": "qualified card contract", "max_tokens": 32}
    loaded, released, reservations, events = [], [], [], []
    stopped = [False]

    def request(endpoint, _payload=None, **_kwargs):
        events.append(endpoint)
        if endpoint == "/api/tags":
            return {"models": ([{"name": worker.model, "size": 4000}] if model_present else [])}
        if endpoint == "/api/show":
            return {"model_info": {
                "general.architecture": "qwen2", "qwen2.block_count": 2,
                "qwen2.embedding_length": 4, "qwen2.attention.head_count": 2,
                "qwen2.attention.head_count_kv": 1,
            }}
        if endpoint == "/api/ps":
            return {"models": []}
        return {"error": "unexpected endpoint"}

    worker.cpu_runtime = SimpleNamespace(
        is_online=lambda: False, ensure_running=lambda: loaded.append("start") or True,
        managed_profile_status=lambda: {"managed": True},
        request=request,
        prepare_model=lambda *args, **kwargs: (events.append("load"), loaded.append("load")),
        loaded_model_details=lambda: [{"name": worker.model, "vram_bytes": 0}],
        stop_managed_server=lambda: events.append("stop") or stopped[0],
    )

    def acquire(owner, required_memory_bytes, **kwargs):
        events.append("reserve")
        reservations.append((owner, required_memory_bytes, kwargs))
        return {"state": "accepted", "lease_id": "cpu-lease-1"} if admitted else {"state": "rejected", "reason": "memory_pressure"}

    worker.scheduler = SimpleNamespace(
        acquire_background_cpu=acquire,
        release_background_cpu=lambda lease, owner: released.append((lease, owner)) or True,
    )

    return worker, loaded, released, reservations, stopped, events


def test_cpu_background_session_reserves_measured_ram_without_qualification_and_retains_until_stop(tmp_path):
    worker, loaded, released, reservations, stopped, events = _cpu_capacity_worker(tmp_path)
    assert worker._acquire_cpu_session() is True
    assert loaded == ["start", "load"]
    expected_memory = 4000 * 1.25 + 8192 * 2 * 4 * 4 * 0.5 + 256 * 1024**2
    assert reservations == [("cpu-test-owner", int(expected_memory), {
        "cpu_threads": 2, "allow_during_foreground": False,
    })]
    assert events.index("reserve") < events.index("load")
    assert "load" in loaded
    worker._defer_cpu_session("known failure")
    assert worker._cpu_capacity_lease == "cpu-lease-1"
    assert worker._cpu_stop_unconfirmed is True
    assert released == []
    stopped[0] = True
    assert worker._stop_and_release_cpu() is True
    assert released == [("cpu-lease-1", "cpu-test-owner")]
    assert worker._cpu_capacity_lease is None
    assert worker._cpu_lease is False


@pytest.mark.parametrize("model", ["qwen3.5:4b-q4_K_M", "QWEN3.5:4B"])
def test_gpu_only_qwen4b_never_admits_cpu_background_session(tmp_path, model):
    worker, loaded, released, reservations, _stopped, events = _cpu_capacity_worker(tmp_path)
    worker.model = model

    assert worker._acquire_cpu_session() is False
    assert loaded == released == reservations == events == []
    assert worker._cpu_capacity_lease is None


def test_cpu_capacity_denial_prevents_model_load(tmp_path):
    worker, loaded, released, reservations, stopped, events = _cpu_capacity_worker(tmp_path, admitted=False)
    stopped[0] = True
    assert worker._acquire_cpu_session() is False
    assert loaded == ["start"]
    assert "load" not in loaded
    assert len(reservations) == 1
    assert "memory_pressure" in worker._cpu_last_error
    assert events[-1] == "stop"
    assert released == []


def test_cpu_background_missing_local_model_metadata_never_loads_model(tmp_path):
    worker, loaded, released, reservations, stopped, events = _cpu_capacity_worker(
        tmp_path, model_present=False,
    )
    stopped[0] = True
    assert worker._acquire_cpu_session() is False
    assert loaded == ["start"]
    assert reservations == released == []
    assert "not present in the local Ollama inventory" in worker._cpu_last_error
    assert events[-1] == "stop"


@pytest.mark.parametrize("extra", [{}, {"preempted": True, "outcome_unknown": True}])
def test_timeout_keeps_provisional_and_records_bounded_retry_state(tmp_path, extra):
    responses = [{"success": False, "error_code": "timeout", "error": "generation timed out", **extra}]
    calls = []
    gpu = SimpleNamespace(ready=lambda: True,
                          generate_many=lambda tasks, **_kw: calls.extend(tasks) or list(responses))
    prep, root, digest, provisional_key = _provisional_enrichment_fixture(tmp_path, gpu)
    # This test covers file claims. Summary refresh is tested separately.
    prep._refresh_deferred_card_summaries = lambda _row: True
    try:
        assert prep._step_file_card({"root": str(root), "phase": "file_card_enrichment"}) is False
        with closing(prep._connect()) as con:
            card_key = con.execute("SELECT card_key FROM file_refs WHERE root=?", (str(root),)).fetchone()[0]
            state = con.execute(
                "SELECT status,attempts,retry_after,last_error FROM file_card_enrichment WHERE content_hash=?",
                (digest,),
            ).fetchone()
        assert card_key == provisional_key
        if extra.get("outcome_unknown"):
            assert state["status"] == "outcome_unknown"
            assert state["retry_after"] == 0
            assert state["attempts"] == 1
            assert len(calls) == 1
            responses[:] = [{"success": True, "model": "configured-model", "data": _enriched_card()}]
            prep._step_file_card({"root": str(root), "phase": "file_card_enrichment"})
            assert len(calls) == 1
            assert prep._claim_file_card_enrichment(digest, prep._configured_preprocessing_model()) is None
            return
        assert state["status"] == "failed"
        assert state["attempts"] == 1
        assert state["retry_after"] > time.time()
        assert state["last_error"] == "generation timed out"
        assert len(calls) == 1

        with closing(prep._connect()) as con:
            con.execute("UPDATE file_card_enrichment SET retry_after=0 WHERE content_hash=?", (digest,))
            con.commit()
        responses[:] = [{"success": True, "model": "configured-model", "data": _enriched_card("class Existing:")}]
        assert prep._step_file_card({"root": str(root), "phase": "file_card_enrichment"}) is True
        with closing(prep._connect()) as con:
            state = con.execute(
                "SELECT status,attempts FROM file_card_enrichment WHERE content_hash=?", (digest,)
            ).fetchone()
            linked = con.execute("SELECT card_key FROM file_refs WHERE root=?", (str(root),)).fetchone()[0]
        assert linked != provisional_key
        assert tuple(state) == ("complete", 2)
    finally:
        prep.close()


@pytest.mark.parametrize("late_result", [
    {"success": False, "preempted": True},
    {"success": False, "error": "late model failure"},
    {"success": True, "model": "configured-model", "data": _enriched_card()},
])
def test_expired_enrichment_result_cannot_overwrite_successor(tmp_path, late_result):
    gpu = SimpleNamespace(ready=lambda: True)
    prep, root, digest, provisional_key = _provisional_enrichment_fixture(tmp_path, gpu)
    successor = None
    try:
        def generate_late(_tasks, **_kwargs):
            nonlocal successor
            with closing(prep._connect()) as con, con:
                con.execute("UPDATE file_card_enrichment SET lease_until=0 WHERE content_hash=?", (digest,))
            successor = prep._claim_file_card_enrichment(digest, "configured-model")
            assert successor is not None
            return [late_result]

        gpu.generate_many = generate_late
        prep._step_file_card({"root": str(root), "phase": "file_card_enrichment"})

        with closing(prep._connect()) as con:
            state = con.execute(
                "SELECT status,attempts,lease_until,claim_id FROM file_card_enrichment WHERE content_hash=?", (digest,),
            ).fetchone()
            assert tuple(state[:2]) == ("running", 2)
            assert state["lease_until"] > time.time()
            assert state["claim_id"] == successor.claim_id
            assert con.execute("SELECT card_key FROM file_refs WHERE root=?", (str(root),)).fetchone()[0] == provisional_key
            assert con.execute("SELECT COUNT(*) FROM content_cards").fetchone()[0] == 1
    finally:
        prep.close()


def test_card_publication_and_claim_completion_roll_back_together(tmp_path):
    prep, root, digest, provisional_key = _provisional_enrichment_fixture(tmp_path, None)
    try:
        claim = prep._claim_file_card_enrichment(digest, "configured-model")
        assert claim is not None
        key = prep._content_card_key(digest)
        with closing(prep._connect()) as con, con:
            item = con.execute("SELECT * FROM file_refs WHERE root=?", (str(root),)).fetchone()
            con.execute("""CREATE TRIGGER fail_card_publication BEFORE INSERT ON content_cards
                BEGIN SELECT RAISE(ABORT,'blocked card publication'); END""")

        with pytest.raises(sqlite3.IntegrityError, match="blocked card publication"):
            prep._store_file_card(str(root), item, key, _enriched_card(), "configured-model", enrichment_claim=claim)
        with closing(prep._connect()) as con, con:
            assert tuple(con.execute(
                "SELECT status,claim_id FROM file_card_enrichment WHERE content_hash=?", (digest,),
            ).fetchone()) == ("running", claim.claim_id)
            assert con.execute("SELECT card_key FROM file_refs WHERE root=?", (str(root),)).fetchone()[0] == provisional_key
            con.execute("DROP TRIGGER fail_card_publication")
            con.execute("UPDATE file_card_enrichment SET lease_until=0 WHERE content_hash=?", (digest,))

        assert prep._store_file_card(str(root), item, key, _enriched_card(), "configured-model", enrichment_claim=claim)
        assert not prep._finish_file_card_enrichment(claim, success=False, preempted=True)
        with closing(prep._connect()) as con:
            assert tuple(con.execute(
                "SELECT status,lease_until,claim_id FROM file_card_enrichment WHERE content_hash=?", (digest,),
            ).fetchone()) == ("complete", 0, None)
            assert con.execute("SELECT card_key FROM file_refs WHERE root=?", (str(root),)).fetchone()[0] == key
    finally:
        prep.close()


def test_legacy_enrichment_rows_keep_existing_attempts_and_retry(tmp_path, monkeypatch):
    from tools.state_migrations import _migrate_preprocess_schema_6_to_7

    state = tmp_path / "state"
    state.mkdir()
    config = {"server": {"state_dir": str(state)}, "preprocessing": {"enabled": False}}
    fresh = ProjectPreprocessor(config, None, None, None, None, RepositoryTools(config))
    fresh.close()
    with closing(sqlite3.connect(state / "preprocess.sqlite3")) as con, con:
        con.execute("DROP TABLE file_card_enrichment")
        con.execute("""CREATE TABLE file_card_enrichment (
            content_hash TEXT NOT NULL, model TEXT NOT NULL, pipeline_version TEXT NOT NULL,
            status TEXT NOT NULL, attempts INTEGER NOT NULL, retry_after REAL NOT NULL,
            lease_until REAL NOT NULL, last_error TEXT, updated_at REAL NOT NULL,
            PRIMARY KEY(content_hash,model,pipeline_version)
        )""")
        con.execute("""INSERT INTO file_card_enrichment VALUES
            ('running-hash','configured-model','legacy-test','running',1,0,?,NULL,0),
            ('failed-hash','configured-model','legacy-test','failed',2,?,0,'timeout',0)""",
            (time.time() + 120, time.time() + 120),
        )
    # The installer owns schema upgrades; runtime only opens the current layout.
    _migrate_preprocess_schema_6_to_7(state)
    prep = ProjectPreprocessor(config, None, None, None, None, RepositoryTools(config))
    try:
        monkeypatch.setattr(prep, "_file_card_pipeline_version", lambda: "legacy-test")
        assert prep._claim_file_card_enrichment("running-hash", "configured-model") is None
        assert prep._claim_file_card_enrichment("failed-hash", "configured-model") is None
        with closing(prep._connect()) as con, con:
            assert tuple(con.execute("""SELECT status,attempts,last_error,claim_id FROM file_card_enrichment
                WHERE content_hash='failed-hash'""").fetchone()) == ("failed", 2, "timeout", None)
            con.execute("UPDATE file_card_enrichment SET lease_until=0 WHERE content_hash='running-hash'")
        claim = prep._claim_file_card_enrichment("running-hash", "configured-model")
        assert claim is not None
        with closing(prep._connect()) as con:
            assert tuple(con.execute("""SELECT status,attempts,claim_id FROM file_card_enrichment
                WHERE content_hash='running-hash'""").fetchone()) == ("running", 2, claim.claim_id)
    finally:
        prep.close()


@pytest.mark.parametrize(("response", "delay"), [
    ({"preempted": True, "error": "foreground work pending"}, 0),
    ({"preempted": True, "retry_after_seconds": 12}, 12),
    ({"retryable": True, "last_admission_state": "rejected"}, 60),
    ({"last_admission_state": "rejected", "last_admission_reason": "target_vram_estimate_unavailable"}, 300),
])
def test_preemption_preserves_provisional_and_next_run_resumes(tmp_path, response, delay):
    responses = [{"success": False, **response}]
    calls = []
    gpu = SimpleNamespace(ready=lambda: True,
                          generate_many=lambda tasks, **_kw: calls.extend(tasks) or list(responses))
    prep, root, digest, provisional_key = _provisional_enrichment_fixture(tmp_path, gpu)
    prep._refresh_deferred_card_summaries = lambda _row: True
    try:
        before = time.time()
        assert prep._step_file_card({"root": str(root), "phase": "file_card_enrichment"}) is False
        with closing(prep._connect()) as con:
            card_key = con.execute("SELECT card_key FROM file_refs WHERE root=?", (str(root),)).fetchone()[0]
            state = con.execute(
                "SELECT status,attempts,retry_after,last_error FROM file_card_enrichment WHERE content_hash=?",
                (digest,),
            ).fetchone()
        assert card_key == provisional_key
        assert state["status"] == "pending"
        assert state["attempts"] == 0
        assert state["last_error"] is None
        assert before + delay <= state["retry_after"] <= time.time() + delay

        responses[:] = [{"success": True, "model": "configured-model", "data": _enriched_card("class Existing:")}]
        if delay:
            assert prep._step_file_card({"root": str(root), "phase": "file_card_enrichment"}) is True
            assert len(calls) == 1
            with closing(prep._connect()) as con, con:
                con.execute("UPDATE file_card_enrichment SET retry_after=0 WHERE content_hash=?", (digest,))
        assert prep._step_file_card({"root": str(root), "phase": "file_card_enrichment"}) is True
        with closing(prep._connect()) as con:
            state = con.execute(
                "SELECT status,attempts FROM file_card_enrichment WHERE content_hash=?", (digest,)
            ).fetchone()
            linked = con.execute("SELECT card_key FROM file_refs WHERE root=?", (str(root),)).fetchone()[0]
        assert linked != provisional_key
        assert tuple(state) == ("complete", 1)
        assert len(calls) == 2
    finally:
        prep.close()


def test_scheduler_deferral_preserves_completed_prefix_of_card_batch(tmp_path):
    prep, root, _, _ = _provisional_enrichment_fixture(tmp_path, None)
    calls = []
    try:
        for stem in ("Second", "Third"):
            path = stem.lower() + ".py"
            source = f"class {stem}:\n    pass\n".encode()
            (root / path).write_bytes(source)
            _card_ref(prep, root, path, source)

        def generate(model, prompt, *_args):
            calls.append(prompt.splitlines()[0].removeprefix("FILE: "))
            if len(calls) == 2:
                raise _RetryablePreprocessingError("scheduler busy", retry_after_seconds=30)
            path = prompt.splitlines()[0].removeprefix("FILE: ")
            quote = (root / path).read_text(encoding="utf-8").splitlines()[0]
            return {"success": True, "model": model, "data": _enriched_card(quote)}

        prep._run_background_generate = generate
        before = time.time()
        with pytest.raises(_RetryablePreprocessingError, match="scheduler busy"):
            prep._step_file_card({"root": str(root), "phase": "file_card_enrichment"})
        with closing(prep._connect()) as con, con:
            rows = {row[0]: tuple(row[1:]) for row in con.execute(
                """SELECT f.path,e.status,e.attempts,e.retry_after,c.model
                   FROM file_refs f JOIN file_card_enrichment e ON e.content_hash=f.content_hash
                   JOIN content_cards c ON c.card_key=f.card_key WHERE f.root=?""", (str(root),),
            )}
            assert rows.pop(calls[0]) == ("complete", 1, 0, "configured-model")
            assert len(rows) == 2
            for status, attempts, retry_after, model in rows.values():
                assert (status, attempts, model) == ("pending", 0, "deterministic-stub")
                assert before + 30 <= retry_after <= time.time() + 30
            con.execute("UPDATE file_card_enrichment SET retry_after=0 WHERE status='pending'")

        assert prep._step_file_card({"root": str(root), "phase": "file_card_enrichment"}) is True
        assert len(calls) == 4
        assert set(calls[2:]) == set(rows)
    finally:
        prep.close()


def test_completed_project_with_legacy_card_is_scheduled_before_periodic_recheck(tmp_path):
    calls = []
    gpu = SimpleNamespace(
        ready=lambda: True,
        generate_many=lambda tasks, **_kw: calls.extend(tasks) or [
            {"success": True, "model": "configured-model", "data": _enriched_card("class Existing:")}
        ],
    )
    prep, root, _digest, _card_key = _provisional_enrichment_fixture(tmp_path, gpu)
    try:
        snapshot = set_operational_mode(tmp_path / "state", "preprocessing")
        publish_preprocessing_ready(tmp_path / "state", snapshot)
        now = time.time()
        second_root = tmp_path / "second-project"
        second_root.mkdir()
        (second_root / "existing.py").write_bytes((root / "existing.py").read_bytes())
        with closing(prep._connect()) as con:
            con.execute(
                "INSERT INTO projects(root,workspace,status,phase,generation,force_refresh,registered_at,updated_at,"
                "next_check_at,paused,last_requested_at,registration_source) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (str(root), "workspace", "complete", "complete", 1, 0, now, now, now + 1800, 0, now, "test"),
            )
            con.execute(
                "INSERT INTO projects(root,workspace,status,phase,generation,force_refresh,registered_at,updated_at,"
                "next_check_at,paused,last_requested_at,registration_source) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (str(second_root), "workspace-2", "complete", "complete", 1, 0, now, now, now + 3600, 0, now, "test"),
            )
            con.execute(
                "INSERT INTO file_refs(root,path,content_hash,size,generation,card_key,updated_at) "
                "SELECT ?,path,content_hash,size,generation,card_key,updated_at FROM file_refs WHERE root=?",
                (str(second_root), str(root)),
            )
            con.commit()

        scheduled = prep._next_gpu_project()

        assert scheduled is not None
        assert str(scheduled["root"]) == str(root)
        assert scheduled["phase"] == "file_card_enrichment"
        assert scheduled["status"] == "queued"
        assert scheduled["next_check_at"] == 0

        assert prep._run_project_step(dict(scheduled)) is True
        assert len(calls) == 1
        with closing(prep._connect()) as con:
            model = con.execute(
                "SELECT c.model FROM file_refs f JOIN content_cards c ON c.card_key=f.card_key WHERE f.root=?",
                (str(root),),
            ).fetchone()[0]
        assert model == "configured-model"

        prep.deterministic = SimpleNamespace(
            module_card=lambda *_args: {"success": True, "confidence": 1, "card": {}},
            project_card=lambda *_args: {"success": True, "confidence": 1, "card": {}},
        )
        resumed = dict(prep._project_row(str(root)))
        assert prep._run_project_step(resumed) is True
        assert prep._project_row(str(root))["phase"] == "file_card_enrichment"
        assert prep._run_project_step(dict(prep._project_row(str(root)))) is True
        for _ in range(32):
            if prep._project_row(str(root))["status"] == "complete":
                break
            assert prep._run_project_step(dict(prep._project_row(str(root)))) is True
        assert prep._project_row(str(root))["status"] == "complete", dict(prep._project_row(str(root)))

        shared_content = prep._next_gpu_project()
        assert shared_content is not None
        assert str(shared_content["root"]) == str(second_root)
        assert prep._run_project_step(dict(shared_content)) is True
        assert len(calls) == 1  # The second root reuses the content-addressed model card.
        with closing(prep._connect()) as con:
            second_model = con.execute(
                "SELECT c.model FROM file_refs f JOIN content_cards c ON c.card_key=f.card_key WHERE f.root=?",
                (str(second_root),),
            ).fetchone()[0]
        assert second_model == "configured-model"
    finally:
        prep.close()


def test_completed_project_card_enrichment_respects_project_slot_limit(tmp_path):
    gpu = SimpleNamespace(ready=lambda: True, generate_many=lambda tasks, **_kw: [])
    prep, root, _digest, _card_key = _provisional_enrichment_fixture(tmp_path, gpu)
    try:
        prep.max_preprocessing_projects = 1
        now = time.time()
        with closing(prep._connect()) as con:
            con.execute(
                "INSERT INTO projects(root,workspace,status,phase,generation,force_refresh,registered_at,updated_at,"
                "next_check_at,paused,last_requested_at,registration_source) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (str(root), "workspace", "complete", "complete", 1, 0, now, now, now + 3600, 0, now, "test"),
            )
            con.execute(
                "INSERT INTO projects(root,workspace,status,phase,generation,force_refresh,registered_at,updated_at,"
                "next_check_at,paused,last_requested_at,registration_source) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (str(tmp_path / "occupied"), "occupied", "running", "inventory", 1, 0,
                 now - 1, now - 1, now, 0, now - 1, "test"),
            )
            con.commit()

        assert prep._next_gpu_project() is None
        assert prep._project_row(str(root))["phase"] == "complete"
    finally:
        prep.close()



@pytest.mark.parametrize("case", ["spare", "full", "rag_only", "other_phase", "root_backoff", "card_backoff", "locked_candidate", "locked_running", "warm_spare", "warm_unhashed", "warm_barrel"])
def test_completed_provisional_root_gets_spare_enrichment_slot(tmp_path, case):
    import threading
    gpu = SimpleNamespace(ready=lambda: True, generate_many=lambda tasks, **_kw: pytest.fail("selector must not dispatch inference"))
    prep, root, digest, card_key = _provisional_enrichment_fixture(tmp_path, gpu)
    occupied = str(tmp_path / "occupied")
    Path(occupied).mkdir()
    lock = None
    try:
        prep.max_preprocessing_projects = 1 if case == "full" else 2
        now = time.time()
        phase = "files" if case == "other_phase" else "file_card_enrichment"
        with closing(prep._connect()) as con:
            con.execute(
                "INSERT INTO projects(root,workspace,status,phase,generation,force_refresh,registered_at,updated_at,"
                "next_check_at,paused,last_requested_at,registration_source,retry_after) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (str(root), "workspace", "complete", "complete", 1, 0, now - 1000, now - 1, now + 3600,
                 0, now - 1000, "test", now + 300 if case == "root_backoff" else 0),
            )
            con.execute(
                "INSERT INTO projects(root,workspace,status,phase,generation,force_refresh,registered_at,updated_at,"
                "next_check_at,paused,last_requested_at,registration_source) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (occupied, "occupied", "running", phase, 1, 0, now - 1000, now - 10, now,
                 0, now - 1000, "test"),
            )
            if case == "card_backoff":
                con.execute("INSERT INTO file_card_enrichment(content_hash,model,pipeline_version,status,attempts,"
                            "retry_after,lease_until,last_error,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                    (digest, prep._configured_preprocessing_model(), prep._file_card_pipeline_version(),
                     "pending", 1, now + 300, 0, None, now))
            if case.startswith("warm_"):
                con.execute("INSERT INTO file_refs(root,path,content_hash,size,generation,card_key,updated_at) "
                            "SELECT ?,path,content_hash,size,generation,card_key,updated_at FROM file_refs WHERE root=?",
                            (occupied, str(root)))
                if case == "warm_unhashed":
                    con.execute("UPDATE file_refs SET needs_hash=1 WHERE root=?", (str(root),))
                elif case == "warm_barrel":
                    barrel_key = "synthetic-barrel"
                    con.execute("INSERT INTO content_cards(card_key,content_hash,model,analyzer_version,card_json,created_at,accessed_at,hits) "
                                "SELECT ?,content_hash,'deterministic-barrel',analyzer_version,card_json,created_at,accessed_at,hits FROM content_cards WHERE card_key=?",
                                (barrel_key, card_key))
                    con.execute("UPDATE file_refs SET card_key=? WHERE root=?", (barrel_key, str(root)))
            con.commit()
        if case in ("locked_candidate", "locked_running"):
            lock = threading.Lock(); lock.acquire()
            prep._step_locks[str(root) if case == "locked_candidate" else occupied] = lock
        selected = prep._next_gpu_project(rag_only=case == "rag_only", warm_cards_only=case.startswith("warm_"))
        candidate = prep._project_row(str(root))
        existing = prep._project_row(occupied)
        assert existing["status"] == "running" and existing["phase"] == phase
        if case in ("spare", "locked_running", "warm_spare"):
            assert candidate["status"] == "queued" and candidate["phase"] == "file_card_enrichment"
            assert candidate["next_check_at"] == 0
            assert selected is not None and selected["root"] == (str(root) if case == "locked_running" else occupied)
            if case == "spare":
                # Existing scheduler age order should eventually select the newly
                # queued root once the other project finishes its current step.
                with closing(prep._connect()) as con:
                    con.execute("UPDATE projects SET updated_at=? WHERE root=?", (float(candidate["updated_at"]) + 1, occupied))
                    con.commit()
                assert prep._next_gpu_project()["root"] == str(root)
        else:
            assert candidate["status"] == "complete" and candidate["phase"] == "complete"
            assert selected is None if case == "rag_only" else selected is not None and selected["root"] == occupied
    finally:
        if lock is not None and lock.locked():
            lock.release()
        prep.close()



@pytest.mark.parametrize("peer", ["missing", "metadata", "root_recovery", "ready", "scheduled_inventory", "parked_inventory"])
def test_spare_enrichment_respects_only_runnable_waiters(tmp_path, peer):
    gpu = SimpleNamespace(ready=lambda: True, generate_many=lambda *_a, **_kw: pytest.fail("unexpected inference"))
    prep, root, _digest, _key = _provisional_enrichment_fixture(tmp_path, gpu)
    try:
        prep.max_preprocessing_projects = 1
        other = tmp_path / ".codex" / "worktrees" / "peer"
        if peer != "missing":
            other.mkdir(parents=True)
        if peer == "metadata":
            (other / ".serena").mkdir()
        now = time.time()
        reason = "project_root_missing" if peer == "root_recovery" else None
        if peer.endswith("_inventory"):
            reason = "inventory_incomplete:time_limit"
        with closing(prep._connect()) as con, con:
            con.executemany(
                "INSERT INTO projects(root,workspace,status,phase,generation,force_refresh,registered_at,updated_at,"
                "next_check_at,paused,last_requested_at,registration_source,last_error) VALUES(?,?,?,?,1,0,?,?,?,0,?,'test',?)",
                [(str(root), "cards", "complete", "complete", now, now, now + 60, now, None),
                 (str(other), "peer", "waiting", "inventory", now, now,
                  now - 1 if peer == "scheduled_inventory" else 0, now, reason)],
            )
        selected = prep._next_gpu_project()
        checkpoint = prep._project_row(str(other))
        if peer in {"ready", "scheduled_inventory"}:
            assert selected is None
            assert checkpoint["status"] == "queued"
            assert prep._project_row(str(root))["status"] == "complete"
        else:
            assert selected is not None and selected["root"] == str(root)
            assert selected["phase"] == "file_card_enrichment"
            assert checkpoint["status"] == "waiting" and checkpoint["last_error"] == reason
    finally:
        prep.close()


def test_spare_enrichment_skips_unavailable_completed_roots_beyond_first_page(tmp_path):
    gpu = SimpleNamespace(ready=lambda: True, generate_many=lambda *_a, **_kw: pytest.fail("unexpected inference"))
    prep, root, _digest, _key = _provisional_enrichment_fixture(tmp_path, gpu)
    try:
        prep.max_preprocessing_projects = 1
        now = time.time()
        missing = [str(tmp_path / f"missing-{i}") for i in range(3)]
        with closing(prep._connect()) as con, con:
            for index, path in enumerate([*missing, str(root)]):
                con.execute("INSERT INTO projects(root,workspace,status,phase,generation,force_refresh,registered_at,"
                            "updated_at,next_check_at,paused,last_requested_at,registration_source) "
                            "VALUES(?,?,'complete','complete',1,0,?,?,?,0,?,'test')",
                            (path, path, now, now, now + index, now))
                if path in missing:
                    con.execute("INSERT INTO file_refs(root,path,content_hash,size,generation,card_key,updated_at) "
                                "SELECT ?,path,content_hash,size,generation,card_key,updated_at FROM file_refs WHERE root=?",
                                (path, str(root)))
        selected = prep._next_gpu_project()
        assert selected is not None and selected["root"] == str(root)
        assert all(prep._project_row(path)["status"] == "complete" for path in missing)
    finally:
        prep.close()


def test_spare_enrichment_slots_promote_at_most_one_unowned_root_per_selection(tmp_path):
    import threading
    gpu = SimpleNamespace(ready=lambda: True, generate_many=lambda tasks, **_kw: pytest.fail("selector must not dispatch inference"))
    prep, root, _digest, _key = _provisional_enrichment_fixture(tmp_path, gpu)
    other = str(tmp_path / "other")
    Path(other).mkdir()
    lock = threading.Lock()
    try:
        prep.max_preprocessing_projects = 3
        now = time.time()
        with closing(prep._connect()) as con:
            for path, delay in ((str(root), 600), (other, 1200)):
                con.execute("INSERT INTO projects(root,workspace,status,phase,generation,force_refresh,registered_at,updated_at,"
                            "next_check_at,paused,last_requested_at,registration_source) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    (path, path, "complete", "complete", 1, 0, now, now - 1, now + delay, 0, now - 1000, "test"))
            con.execute("INSERT INTO file_refs(root,path,content_hash,size,generation,card_key,updated_at) "
                        "SELECT ?,path,content_hash,size,generation,card_key,updated_at FROM file_refs WHERE root=?", (other, str(root)))
            con.commit()
        lock.acquire(); prep._step_locks[str(root)] = lock
        # First candidate is locked even though capacity exists; the second
        # may be promoted once, without returning the locked completed root.
        assert prep._next_gpu_project()["root"] == other
        assert prep._project_row(str(root))["status"] == "complete"
        assert prep._project_row(other)["phase"] == "file_card_enrichment"
        lock.release()
        prep._next_gpu_project()
        assert prep._project_row(str(root))["phase"] == "file_card_enrichment"
    finally:
        if lock.locked():
            lock.release()
        prep.close()


@pytest.mark.parametrize("race", [
    "another_root_claims_slot", "card_becomes_blocked", "retry_due", "retry_deferred",
    "retry_expires", "new_waiter", "restored_checkout",
])
def test_completed_enrichment_promotion_rechecks_capacity_and_card_at_write(tmp_path, race, monkeypatch):
    gpu = SimpleNamespace(ready=lambda: True, generate_many=lambda tasks, **_kw: pytest.fail("selector must not dispatch inference"))
    prep, root, digest, _key = _provisional_enrichment_fixture(tmp_path, gpu)
    occupied = str(tmp_path / "occupied")
    new_root = str(tmp_path / "new-root")
    Path(occupied).mkdir()
    if race != "restored_checkout":
        Path(new_root).mkdir()
    try:
        prep.max_preprocessing_projects = 2
        now = time.time()
        def add(con, path, status, phase):
            con.execute("INSERT INTO projects(root,workspace,status,phase,generation,force_refresh,registered_at,updated_at,"
                        "next_check_at,paused,last_requested_at,registration_source) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                        (path, path, status, phase, 1, 0, now, now - 1, now + 3600, 0, now - 1000, "test"))
        with closing(prep._connect()) as con:
            add(con, str(root), "complete", "complete")
            add(con, occupied, "running", "file_card_enrichment")
            if race == "restored_checkout":
                add(con, new_root, "waiting", "files")
            con.commit()
        choose = prep._first_unowned_project
        raced = []
        def choose_with_other_writer(rows):
            result = choose(rows)
            if rows and rows[0].keys() == ["root"] and not raced:
                raced.append(True)
                with closing(prep._connect()) as con:
                    if race == "another_root_claims_slot":
                        add(con, new_root, "queued", "files")
                    elif race == "new_waiter":
                        add(con, new_root, "waiting", "files")
                    elif race == "restored_checkout":
                        Path(new_root).mkdir()
                    elif race in {"retry_due", "retry_deferred", "retry_expires"}:
                        add(con, new_root, "error", "files")
                        deadline = now - 1 if race == "retry_due" else now + 300
                        if race == "retry_expires":
                            monkeypatch.setattr("local_ai_hub.preprocess.time.time", lambda: deadline)
                        con.execute("UPDATE projects SET retry_after=? WHERE root=?", (deadline, new_root))
                    else:
                        con.execute("INSERT INTO file_card_enrichment(content_hash,model,pipeline_version,status,attempts,"
                            "retry_after,lease_until,last_error,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                            (digest, prep._configured_preprocessing_model(), prep._file_card_pipeline_version(),
                             "pending", 1, now + 300, 0, None, now))
                    con.commit()
            return result
        prep._first_unowned_project = choose_with_other_writer
        selected = prep._next_gpu_project()
        assert raced == [True]
        candidate = prep._project_row(str(root))
        if race == "retry_deferred":
            assert (candidate["status"], candidate["phase"]) == ("queued", "file_card_enrichment")
            deferred = prep._project_row(new_root)
            assert (deferred["status"], deferred["retry_after"]) == ("error", now + 300)
        else:
            assert candidate["status"] == "complete"
        if race in {"new_waiter", "restored_checkout"}:
            assert prep._project_row(new_root)["status"] == "queued"
        assert prep._project_row(occupied)["status"] == "running"
        assert selected["root"] in {occupied, new_root} and selected["root"] != str(root)
    finally:
        prep.close()

@pytest.mark.parametrize(
    ("status", "attempts", "retry_delay", "lease_delay", "error", "eligible"),
    [
        ("failed", 3, 300, 0, "no_qualified_route_within_envelope", True),
        ("terminal_failure", 3, 300, 0, "model_task_not_qualified", True),
        ("outcome_unknown", 3, 0, 0, "model_task_not_qualified", False),
        ("failed", 3, 900, 0, "invalid model output", False),
        ("failed", 3, 0, 0, "invalid model output", True),
        ("pending", 1, 300, 0, None, False),
        ("running", 1, 0, 300, "no_qualified_route_within_envelope", False),
    ],
)
def test_completed_project_scheduler_agrees_with_file_enrichment_eligibility(
    tmp_path, status, attempts, retry_delay, lease_delay, error, eligible,
):
    gpu = SimpleNamespace(ready=lambda: True, generate_many=lambda tasks, **_kw: [])
    prep, root, digest, _card_key = _provisional_enrichment_fixture(tmp_path, gpu)
    try:
        now = time.time()
        model = prep._configured_preprocessing_model()
        assert prep._file_card_enrichment_enabled()
        with closing(prep._connect()) as con:
            con.execute(
                "INSERT INTO projects(root,workspace,status,phase,generation,force_refresh,registered_at,updated_at,"
                "next_check_at,paused,last_requested_at,registration_source) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (str(root), "workspace", "complete", "complete", 1, 0, now, now, now + 3600, 0, now, "test"),
            )
            con.execute(
                "INSERT INTO file_card_enrichment(content_hash,model,pipeline_version,status,attempts,"
                "retry_after,lease_until,last_error,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (digest, model, prep._file_card_pipeline_version(), status, attempts,
                 now + retry_delay, now + lease_delay, error, now),
            )
            con.commit()

        assert bool(prep._find_next_files(str(root), 1)) is eligible
        project = prep._next_gpu_project()
        assert (project is not None) is eligible
        if project is not None:
            assert project["phase"] == "file_card_enrichment"
        assert (prep._claim_file_card_enrichment(digest, model) is not None) is eligible
    finally:
        prep.close()


def test_legacy_qualification_denial_defers_without_spending_an_attempt(tmp_path):
    gpu = SimpleNamespace(ready=lambda: True, generate_many=lambda tasks, **_kw: [])
    prep, root, digest, _card_key = _provisional_enrichment_fixture(tmp_path, gpu)
    try:
        model = prep._configured_preprocessing_model()
        now = time.time()
        with closing(prep._connect()) as con, con:
            con.execute(
                "INSERT INTO file_card_enrichment(content_hash,model,pipeline_version,status,attempts,"
                "retry_after,lease_until,last_error,updated_at) VALUES(?,?,?,'failed',3,?,0,?,?)",
                (digest, model, prep._file_card_pipeline_version(), now + 3600,
                 "no_qualified_route_within_envelope", now),
            )

        prep._init_db()
        with closing(prep._connect()) as con:
            stored = con.execute(
                "SELECT status,attempts,retry_after,last_error FROM file_card_enrichment WHERE content_hash=?",
                (digest,),
            ).fetchone()
        assert stored["status"] == "failed"
        assert stored["attempts"] == 3 and stored["retry_after"] > time.time()
        assert stored["last_error"] == "no_qualified_route_within_envelope"

        claim = prep._claim_file_card_enrichment(digest, model)
        assert claim is not None
        assert prep._finish_file_card_enrichment(claim, success=False, error="no_qualified_route_within_envelope")
        with closing(prep._connect()) as con:
            retried = con.execute(
                "SELECT attempts,retry_after,last_error FROM file_card_enrichment WHERE content_hash=?",
                (digest,),
            ).fetchone()
        assert retried["attempts"] == 0
        assert retried["retry_after"] > time.time()
        assert retried["last_error"] == "runtime_route_unavailable"
        assert prep._claim_file_card_enrichment(digest, model) is None
    finally:
        prep.close()


def test_retryable_background_scheduler_rejection_yields_without_failing():
    def make_preprocessor(error):
        prep = object.__new__(ProjectPreprocessor)
        prep.state_dir = None
        prep.config = {"server": {}}
        prep.cfg = {"background_scheduler_timeout_seconds": 1}
        prep._gpu_yield = lambda: False
        prep.background_gpu = None

        def reject(*_args, **_kwargs):
            raise error

        prep.scheduler = SimpleNamespace(submit=reject)
        return prep

    retryable_error = QueueFullError("scheduler queue limit reached", retryable=True)
    try:
        make_preprocessor(retryable_error)._run_background_generate(
            "configured-model", "prompt", "system", {}, 32, "preprocess:file-card"
        )
    except _RetryablePreprocessingError as exc:
        assert "scheduler queue limit reached" in str(exc)
        assert exc.retry_after_seconds == 30
    else:
        raise AssertionError("retryable scheduler admission must defer preprocessing")

    terminal_error = QueueFullError("GPU admission outcome unknown", retryable=False)
    try:
        make_preprocessor(terminal_error)._run_background_generate(
            "configured-model", "prompt", "system", {}, 32, "preprocess:file-card"
        )
    except QueueFullError as exc:
        assert exc is terminal_error
    else:
        raise AssertionError("terminal GPU admission must remain fail closed")


def test_retryable_preprocessing_error_keeps_structured_error_code():
    error = _RetryablePreprocessingError(
        "GPU admission is unavailable", error_code="gpu_reserved",
    )

    assert str(error) == "GPU admission is unavailable"
    assert error.error_code == "gpu_reserved"
    assert error.retryable is True

@pytest.mark.parametrize("state,unknown", [("pending", False), ("dispatching", True), ("running", True)])
def test_background_timeout_distinguishes_dispatched_work(state, unknown):
    from local_ai_hub.scheduler import SchedulerTimeoutError

    prep = object.__new__(ProjectPreprocessor)
    prep.state_dir = None
    prep.config = {"server": {}}
    prep.cfg = {"background_scheduler_timeout_seconds": 1}
    prep._gpu_yield = lambda: False
    prep.background_gpu = None

    def timeout(*_args, **_kwargs):
        raise SchedulerTimeoutError(SimpleNamespace(id=1), state, 1)

    prep.scheduler = SimpleNamespace(submit=timeout)
    result = prep._run_background_generate("configured-model", "prompt", "system", {}, 32, "preprocess:file-card")
    assert bool(result.get("outcome_unknown")) is unknown
    assert bool(result.get("preempted")) is not unknown
    if unknown:
        assert result["terminal"] and result["retryable"] is False

def test_complete_index_with_unknown_card_projects_attention(tmp_path, monkeypatch):
    prep, root, digest, _ = _provisional_enrichment_fixture(tmp_path, None)
    try:
        # Stop only this fixture's workers before setting the exact snapshot.
        prep.close()
        monkeypatch.setattr(prep, "_wake_all", lambda: None)
        prep.rag.workspace_id = lambda _root: "workspace"
        assert prep.register(str(root))["success"]
        model = prep._configured_preprocessing_model()
        claim = prep._claim_file_card_enrichment(digest, model)
        assert claim is not None
        assert prep._finish_file_card_enrichment(claim, success=False, outcome_unknown=True)
        with closing(prep._connect()) as con:
            con.execute("UPDATE file_refs SET needs_hash=0 WHERE root=?", (str(root),))
            con.execute("UPDATE projects SET status='complete',phase='complete',paused=0 WHERE root=?", (str(root),))
            con.commit()
        prep._invalidate_status_cache()
        project = prep.status(str(root))["projects"][0]
        assert project["index_status"] == "complete"
        assert project["status"] == "error"
        assert project["file_card_enrichment_state"] == "outcome_unknown"
        assert project["overall_progress_pct"] is None
        assert project["index_progress_pct"] == 100
        assert project["recovery_action"] == "inspect_unknown_outcome"
    finally:
        prep.close()


def test_unknown_card_result_prevents_reclaim(tmp_path):
    gpu = SimpleNamespace(ready=lambda: True, generate_many=lambda tasks, **_kw: [])
    prep, root, digest, _card_key = _provisional_enrichment_fixture(tmp_path, gpu)
    try:
        model = prep._configured_preprocessing_model()
        claim = prep._claim_file_card_enrichment(digest, model)
        assert claim is not None
        assert prep._finish_file_card_enrichment(claim, success=False, outcome_unknown=True,
                                                 error="scheduler_caller_timeout")
        assert prep._claim_file_card_enrichment(digest, model) is None
        with closing(prep._connect()) as con:
            row = con.execute("SELECT status,retry_after FROM file_card_enrichment WHERE content_hash=?",
                              (digest,)).fetchone()
        assert row["status"] == "outcome_unknown" and row["retry_after"] == 0
        from local_ai_hub.preprocess_status import fetch_file_and_external_counts

        with closing(prep._connect()) as con:
            _, _, pending, failed, unknown, terminal_counts = fetch_file_and_external_counts(
                con, [str(root)], True, model, prep._file_card_pipeline_version(), 180000
            )
        assert pending.get(str(root), 0) == 0
        assert failed.get(str(root), 0) == 0
        assert unknown[str(root)] == 1
        assert terminal_counts.get(str(root), 0) == 0
        assert prep._pending_stub_cards(str(root)) == 0
        prep.rag.workspace_id = lambda _root: "workspace"
        assert prep.register(str(root))["success"]
        with closing(prep._connect()) as con:
            con.execute("UPDATE projects SET status='complete',phase='complete' WHERE root=?", (str(root),))
            con.commit()
        project = prep.status(str(root))["projects"][0]
        assert project["pending_file_card_enrichment"] == 0
        assert project["unknown_file_card_enrichment"] == 1
        assert project["file_card_enrichment_state"] == "outcome_unknown"
        if project["index_status"] == "complete":
            assert project["status"] == "error" and project["overall_progress_pct"] is None
        assert "outcomes unknown" in project["active_detail"]
        assert "up to date" not in project["waiting_reason"]

    finally:
        prep.close()

@pytest.mark.parametrize("uncertainty", [None, "outcome_unknown", "cleanup_unconfirmed", "in_progress", "_lah_partial_response"])
def test_card_deferral_accepts_confirmed_preemption_only(uncertainty):
    from local_ai_hub.preprocess_card_store import PreprocessCardStoreMixin

    result = {"preempted": True, "terminal": True, "retryable": False, "retry_after_seconds": 10}
    if uncertainty:
        result[uncertainty] = True
    assert PreprocessCardStoreMixin._file_card_deferral_delay(result) == (None if uncertainty else 10)
def test_project_business_generation_schema_prioritizes_bounded_claims():
    from local_ai_hub.preprocess import PROJECT_SCHEMA
    from local_ai_hub.preprocess_cards import _project_business_generation_schema

    original = PROJECT_SCHEMA["properties"]["business_logic"]["properties"]
    schema = _project_business_generation_schema(PROJECT_SCHEMA, 2)
    fields = schema["properties"]["business_logic"]["properties"]
    assert list(fields) == ["rules", "processes", "entities", "relationships", "summary", "summary_evidence_ids"]
    assert fields["rules"]["maxItems"] == 4
    assert fields["entities"]["maxItems"] == 3
    assert fields["entities"]["items"]["properties"]["evidence_ids"]["items"]["enum"] == ["E1", "E2"]
    assert fields["summary"]["maxLength"] == 180
    assert fields["summary_evidence_ids"]["items"]["enum"] == ["E1", "E2"]
    assert fields["rules"]["items"]["properties"]["evidence_ids"]["items"]["enum"] == ["E1", "E2"]
    assert original["summary"]["maxLength"] == 1600


@pytest.mark.parametrize("terminal", [True, False])
def test_failed_card_status_distinguishes_terminal_from_retryable(tmp_path, terminal):
    from local_ai_hub.preprocess_status import fetch_file_and_external_counts

    gpu = SimpleNamespace(ready=lambda: True, generate_many=lambda tasks, **_kw: [])
    prep, root, digest, _card_key = _provisional_enrichment_fixture(tmp_path, gpu)
    try:
        model = prep._configured_preprocessing_model()
        claim = prep._claim_file_card_enrichment(digest, model)
        assert claim is not None
        assert prep._finish_file_card_enrichment(claim, success=False, terminal_failure=terminal, error="test")
        with closing(prep._connect()) as con:
            if not terminal:
                con.execute("UPDATE file_card_enrichment SET attempts=3,retry_after=0 WHERE content_hash=?", (digest,))
                con.commit()
            _, _, pending, failed, unknown, terminal_counts = fetch_file_and_external_counts(
                con, [str(root)], True, model, prep._file_card_pipeline_version(), 180000
            )
        assert pending.get(str(root), 0) == (0 if terminal else 1)
        assert failed[str(root)] == 1
        assert unknown.get(str(root), 0) == 0
        assert terminal_counts.get(str(root), 0) == int(terminal)
        if terminal:
            assert prep._claim_file_card_enrichment(digest, model) is None
        prep.rag.workspace_id = lambda _root: "workspace"
        assert prep.register(str(root))["success"]
        with closing(prep._connect()) as con:
            con.execute("UPDATE projects SET status='complete',phase='complete' WHERE root=?", (str(root),))
            con.commit()
        project = prep.status(str(root))["projects"][0]
        assert project["terminal_file_card_enrichment"] == int(terminal)
        if terminal:
            assert "failed without automatic retry" in project["active_detail"]
            assert project["file_card_enrichment_state"] == "failed"
            if project["index_status"] == "complete":
                assert project["status"] == "error"
        else:
            assert project["pending_file_card_enrichment"] == 1
            assert project["file_card_enrichment_state"] == "pending"
            if project["index_status"] == "complete":
                assert project["status"] == "waiting"
    finally:
        prep.close()


@pytest.mark.parametrize("background_gpu", [False, True])
@pytest.mark.parametrize(("draft_state", "expected_status"), [
    ("outcome_unknown", "outcome_unknown"), ("cancelled", "terminal_failure"), ("preempted", "pending"),
])
def test_interrupted_optional_draft_does_not_dispatch_primary(tmp_path, background_gpu, draft_state, expected_status):
    gpu = SimpleNamespace(
        enabled=background_gpu, ready=lambda: background_gpu,
        generate_many=lambda *_args, **_kwargs: pytest.fail("primary batch must not start"),
    )
    prep, root, digest, _ = _provisional_enrichment_fixture(tmp_path, gpu)
    prep._configured_preprocessing_draft_model = lambda: "draft-model"
    prep._file_card_fallbacks = lambda _model: ("draft-model",)
    calls = []

    def generate(model, *_args, **_kwargs):
        calls.append(model)
        return {"success": False, "model": model, draft_state: True}

    prep._run_background_generate = generate
    try:
        prep._step_file_card({"root": str(root), "phase": "file_card_enrichment"})
        assert calls == ["draft-model"]
        with closing(prep._connect()) as con:
            status = con.execute(
                "SELECT status FROM file_card_enrichment WHERE content_hash=?", (digest,)
            ).fetchone()[0]
        assert status == expected_status
    finally:
        prep.close()


@pytest.mark.parametrize("status,reset", [
    ("terminal_failure", True), ("failed", True), ("outcome_unknown", False),
    ("complete", False), ("running", False),
])
def test_legacy_qualification_denial_claims_only_known_unstarted_work(tmp_path, status, reset):
    gpu = SimpleNamespace(ready=lambda: True, generate_many=lambda tasks, **_kw: [])
    prep, root, digest, _card_key = _provisional_enrichment_fixture(tmp_path, gpu)
    try:
        model = prep._configured_preprocessing_model()
        now = time.time()
        with closing(prep._connect()) as con, con:
            con.execute(
                "INSERT INTO file_card_enrichment(content_hash,model,pipeline_version,status,attempts,"
                "retry_after,lease_until,last_error,updated_at) VALUES(?,?,?,?,3,?,?,?,?)",
                (digest, model, prep._file_card_pipeline_version(), status, now + 3600,
                 now + 3600, "model_task_not_qualified", now),
            )
        prep._init_db()
        with closing(prep._connect()) as con:
            row = con.execute(
                "SELECT status,attempts,retry_after,last_error FROM file_card_enrichment WHERE content_hash=?",
                (digest,),
            ).fetchone()
        if reset:
            # Opening the database must preserve history. The claim resets
            # the attempt count for a known pre-inference route denial.
            assert row["status"] == status
            assert row["attempts"] == 3 and row["last_error"] == "model_task_not_qualified"
            assert prep._claim_file_card_enrichment(digest, model) is not None
            with closing(prep._connect()) as con:
                claimed = con.execute(
                    "SELECT status,attempts,last_error FROM file_card_enrichment WHERE content_hash=?",
                    (digest,),
                ).fetchone()
            assert tuple(claimed) == ("running", 1, None)
        else:
            assert row["status"] == status
            assert row["attempts"] == 3 and row["last_error"] == "model_task_not_qualified"
            if status != "complete":
                assert prep._claim_file_card_enrichment(digest, model) is None
    finally:
        prep.close()

@pytest.mark.parametrize("background_gpu", [False, True])
def test_success_envelope_with_uncertain_card_is_not_published(tmp_path, background_gpu):
    def uncertain(model):
        return {"success": True, "model": model, "cleanup_unconfirmed": True, "data": {}}

    gpu = SimpleNamespace(
        enabled=background_gpu, ready=lambda: background_gpu,
        generate_many=lambda tasks, **_kwargs: [uncertain(task["model"]) for task in tasks],
    )
    prep, root, digest, _ = _provisional_enrichment_fixture(tmp_path, gpu)
    prep._configured_preprocessing_draft_model = lambda: ""
    prep._file_card_fallbacks = lambda _model: ()
    prep._run_background_generate = lambda model, *_args, **_kwargs: uncertain(model)
    try:
        prep._step_file_card({"root": str(root), "phase": "file_card_enrichment"})
        with closing(prep._connect()) as con:
            status = con.execute(
                "SELECT status FROM file_card_enrichment WHERE content_hash=?", (digest,)
            ).fetchone()[0]
            published = con.execute(
                "SELECT COUNT(*) FROM content_cards WHERE content_hash=? AND model=?",
                (digest, prep._configured_preprocessing_model()),
            ).fetchone()[0]
        assert status == "outcome_unknown"
        assert published == 0
    finally:
        prep.close()

@pytest.mark.parametrize("failure", ["short", "exception"])
def test_incomplete_background_batch_fences_all_claims(tmp_path, failure):
    def generate_many(_tasks, **_kwargs):
        if failure == "exception":
            raise RuntimeError("transport lost")
        return []

    gpu = SimpleNamespace(enabled=True, ready=lambda: True, generate_many=generate_many)
    prep, root, digest, _ = _provisional_enrichment_fixture(tmp_path, gpu)
    prep._configured_preprocessing_draft_model = lambda: ""
    prep._file_card_fallbacks = lambda _model: ()
    try:
        prep._step_file_card({"root": str(root), "phase": "file_card_enrichment"})
        with closing(prep._connect()) as con:
            row = con.execute(
                "SELECT status,attempts FROM file_card_enrichment WHERE content_hash=?", (digest,)
            ).fetchone()
        assert tuple(row) == ("outcome_unknown", 1)
        assert prep._claim_file_card_enrichment(digest, prep._configured_preprocessing_model()) is None
    finally:
        prep.close()

def test_interrupted_sequential_background_claim_is_fenced(tmp_path):
    gpu = SimpleNamespace(enabled=False, ready=lambda: False)
    prep, root, digest, _ = _provisional_enrichment_fixture(tmp_path, gpu)
    prep._configured_preprocessing_draft_model = lambda: ""
    prep._file_card_fallbacks = lambda _model: ()

    def interrupted(*_args, **_kwargs):
        raise RuntimeError("transport lost after dispatch")

    prep._run_background_generate = interrupted
    try:
        prep._step_file_card({"root": str(root), "phase": "file_card_enrichment"})
        with closing(prep._connect()) as con:
            row = con.execute(
                "SELECT status,attempts FROM file_card_enrichment WHERE content_hash=?", (digest,)
            ).fetchone()
        assert tuple(row) == ("outcome_unknown", 1)
        assert prep._claim_file_card_enrichment(digest, prep._configured_preprocessing_model()) is None
    finally:
        prep.close()

@pytest.mark.parametrize("flag", [{"output_truncated": True}, {"stop_reason": "length"}])
def test_truncated_success_does_not_publish_a_card(tmp_path, flag):
    gpu = SimpleNamespace(enabled=False, ready=lambda: False)
    prep, root, digest, _ = _provisional_enrichment_fixture(tmp_path, gpu)
    prep._configured_preprocessing_draft_model = lambda: ""
    prep._file_card_fallbacks = lambda _model: ()
    data = {"purpose": "A card", "symbols": [], "dependencies": [], "side_effects": [],
            "risks": [], "tests": [], "keywords": []}
    prep._run_background_generate = lambda model, *_args, **_kwargs: {
        "success": True, "model": model, "data": data, **flag,
    }
    try:
        prep._step_file_card({"root": str(root), "phase": "file_card_enrichment"})
        with closing(prep._connect()) as con:
            row = con.execute(
                "SELECT status,last_error FROM file_card_enrichment WHERE content_hash=?", (digest,)
            ).fetchone()
            count = con.execute(
                "SELECT COUNT(*) FROM content_cards WHERE content_hash=? AND model=?",
                (digest, prep._configured_preprocessing_model()),
            ).fetchone()[0]
        assert tuple(row) == ("failed", "model card output was truncated")
        assert count == 0
    finally:
        prep.close()

@pytest.mark.parametrize("flag", [
    {"cleanup_unconfirmed": True}, {"outcome_unknown": True},
    {"output_truncated": True}, {"stop_reason": "length"}, {"cancelled": True},
    {"error_code": "model_circuit_open", "outcome_unknown": True},
])
def test_service_card_projection_preserves_incomplete_execution_state(flag):
    prep = object.__new__(ProjectPreprocessor)
    prep.state_dir = None
    prep.config = {"server": {}}
    prep.cfg = {}
    prep.background_gpu = None
    prep._gpu_yield = lambda: False
    prep.services = SimpleNamespace(_generate=lambda *_args, **_kwargs: {
        "success": True, "text": '{"purpose":"valid JSON"}', **flag,
    })
    result = prep._run_background_generate("model", "prompt", "system", {}, 32, "preprocess:file-card")
    assert result["success"] is False
    assert all(result[key] == value for key, value in flag.items())
    if flag.get("stop_reason") == "length":
        assert result["output_truncated"] is True


@pytest.mark.parametrize("flag,value", [
    ("partial", True), ("complete", False), ("final_response_produced", False),
    ("final_response_status", "incomplete"), ("timed_out", True), ("success", None),
])
def test_file_card_does_not_publish_incomplete_success(tmp_path, flag, value):
    root = tmp_path / "project"
    root.mkdir()
    source = b"class Thing:\n    pass\n"
    (root / "thing.py").write_bytes(source)
    cfg = {"server": {"state_dir": str(tmp_path / "state")}, "preprocessing": {
        "model": "configured-model", "disable_llm_card_synthesis": False}}
    calls = []

    class Deterministic:
        def file_card(self, _root, _path):
            return {"success": True, "card": {"purpose": "provisional Thing", "symbols": ["Thing"]}}

    def generate(tasks, **_kwargs):
        calls.extend(tasks)
        return [{"success": True, "model": "configured-model", "data": _enriched_card(),
                 flag: value} for _ in tasks]

    gpu = SimpleNamespace(ready=lambda: True, generate_many=generate)
    prep = ProjectPreprocessor(cfg, _Noop(), SimpleNamespace(index_reset=False), _Noop(), _Noop(),
                               RepositoryTools(cfg), deterministic=Deterministic(), background_gpu=gpu)
    try:
        _card_ref(prep, root, "thing.py", source)
        assert prep._step_file_card({"root": str(root), "phase": "file_card_enrichment"}) is True
        assert len(calls) == 1
        with closing(prep._connect()) as con:
            row = con.execute(
                "SELECT c.model FROM file_refs f JOIN content_cards c ON c.card_key=f.card_key WHERE f.root=?",
                (str(root),),
            ).fetchone()
        assert row[0] == "deterministic"
    finally:
        prep.close()
def test_business_catalog_stream_matches_canonical_digest_and_bounds(tmp_path):
    import sqlite3
    import time

    from local_ai_hub.preprocess_storage import _business_catalog_page
    from local_ai_hub.repo_knowledge import _digest_value

    with closing(sqlite3.connect(":memory:")) as con:
        con.row_factory = sqlite3.Row
        con.execute("CREATE TABLE file_refs(root TEXT, path TEXT, content_hash TEXT, card_key TEXT, generation INTEGER)")
        root = str(tmp_path / "žluťoučký")
        assert _business_catalog_page(con, root, 0, time.monotonic() + 5) == (_digest_value([root, []]), 0, None)
        rows = [["a.py", "hash-a", "card-a", 1], ["ž.py", "hash-b", "card-b", 2]]
        con.executemany("INSERT INTO file_refs VALUES(?,?,?,?,?)", [(root, *row) for row in reversed(rows)])
        revision, total, selected = _business_catalog_page(con, root, 1, time.monotonic() + 5)
        assert (revision, total, selected) == (_digest_value([root, rows]), 2, "ž.py")
        positions = {"a.py": -1, "ž.py": -1, "missing.py": -1}
        assert _business_catalog_page(con, root, -1, time.monotonic() + 5, positions)[0] == revision
        assert positions == {"a.py": 0, "ž.py": 1, "missing.py": -1}
        con.execute("UPDATE file_refs SET generation=3 WHERE path=?", ("a.py",))
        assert _business_catalog_page(con, root, 0, time.monotonic() + 5)[0] != revision
        with pytest.raises(TimeoutError):
            _business_catalog_page(con, root, 0, time.monotonic() - 1)


def test_pending_inventory_redirects_under_cpu_admission(tmp_path, monkeypatch):
    cfg = {"server": {"state_dir": str(tmp_path / "state")}, "preprocessing": {}}
    prep = ProjectPreprocessor(cfg, _Noop(), SimpleNamespace(index_reset=False, workspace_id=lambda path: "workspace"), _Noop(), _Noop(), RepositoryTools(cfg))
    root = tmp_path / "project"
    root.mkdir()
    try:
        monkeypatch.setattr(prep, "_background_work_allowed", lambda: True)
        monkeypatch.setattr(prep, "_cpu_index_allow_foreground", lambda: False)
        monkeypatch.setattr(prep, "scheduler", SimpleNamespace(
            acquire_background_cpu=lambda *_a, **_kw: {"state": "accepted", "lease_id": "test"},
            release_background_cpu=lambda *_a: None,
        ))
        now = time.time()
        with closing(prep._connect()) as con, con:
            con.execute("INSERT INTO projects(root,workspace,status,phase,registered_at,updated_at,inventory_request_generation) VALUES(?,?,?,?,?,?,?)",
                        (str(root), "workspace", "queued", "rag", now, now, 1))
        row = dict(prep._project_row(str(root)))
        assert prep._run_project_step(row, cpu_index_only=True) is True
        updated = prep._project_row(str(root))
        assert updated["phase"] == "inventory" and updated["status"] == "queued"
        assert updated["inventory_completed_generation"] == 0
    finally:
        prep.close()
