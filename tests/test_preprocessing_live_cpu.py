"""Opt-in isolated CPU inference; never pulls or touches the live Hub's server."""
from contextlib import closing
import hashlib
import json
import os
import socket
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from local_ai_hub.background_gpu import IdleGPUWorker
from local_ai_hub.operational_mode import publish_preprocessing_ready, set_operational_mode
from local_ai_hub.preprocess import PREPROCESS_ANALYZER_VERSION, ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools
from local_ai_hub.preprocess_card_store import path_file_card_key
from local_ai_hub.scheduler import AffinityScheduler


class _SampledScheduler(AffinityScheduler):
    def _cpu_resource_status(self):
        resource = super()._cpu_resource_status()
        if not resource:
            # Native CPU admission needs two samples at least 50 ms apart.
            time.sleep(0.1)
            resource = super()._cpu_resource_status()
        if resource.get("cpu_usage_percent", 0) >= 99:
            # A short sample can capture a transient 100% burst. Measure a
            # longer real interval for this isolated, single-thread test.
            from local_ai_hub.scheduler import _cpu_time_counters
            before = _cpu_time_counters()
            time.sleep(0.5)
            after = _cpu_time_counters()
            resource = super()._cpu_resource_status()
            if before and after and after[0] > before[0] and resource:
                total, idle = after[0] - before[0], after[1] - before[1]
                if 0 <= idle <= total:
                    resource["cpu_usage_percent"] = 100 * (1 - idle / total)
        return resource


class _Noop:
    def __getattr__(self, name):
        return lambda *args, **kwargs: None


live_cpu_only = pytest.mark.skipif(
    os.environ.get("LOCAL_AI_TEST_PREPROCESS_CPU") != "1", reason="explicit isolated CPU model test required"
)


@pytest.fixture
def live_cpu_preprocessor(tmp_path, monkeypatch):
    if os.environ.get("LOCAL_AI_TEST_PREPROCESS_CPU") == "1" and "OLLAMA_MODELS" not in os.environ:
        # The test suite isolates HOME. Live inference must still read the
        # operator's existing model inventory, without downloading models.
        import conftest
        original_home = (conftest._ORIGINAL_HOME_ENV.get("USERPROFILE")
                         or conftest._ORIGINAL_HOME_ENV.get("HOME"))
        if original_home:
            models = Path(original_home) / ".ollama" / "models"
            if models.is_dir():
                monkeypatch.setenv("OLLAMA_MODELS", str(models))
    model = os.environ.get("LOCAL_AI_TEST_PREPROCESS_MODEL", "qwen2.5-coder:3b")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    cfg = {
        "server": {"state_dir": str(tmp_path / "state"), "auto_start_ollama": False},
        "ollama": {"enabled": True},
        "preprocessing": {"enabled": False, "model": model, "prefer_deterministic_cards": False,
                          "disable_llm_card_synthesis": False, "reject_temp_projects": False,
                          "exclusive": {"enrich_stub_cards": True, "model_parallel": 1}},
        "background_gpu": {"enabled": False, "cpu_fallback_enabled": True,
                           "cpu_ollama_url": f"http://127.0.0.1:{port}", "cpu_context_tokens": 8192,
                           "request_timeout_seconds": 150, "file_batch_size": 1},
    }
    scheduler = _SampledScheduler(None, cfg)
    worker = IdleGPUWorker(cfg, scheduler)
    results = []
    generate_many = worker.generate_many

    def observe_batch(*args, **kwargs):
        batch = generate_many(*args, **kwargs)
        results.extend({key: item.get(key) for key in ("success", "model", "error", "data")}
                       for item in batch if isinstance(item, dict))
        return batch

    worker.generate_many = observe_batch
    services = SimpleNamespace(repo_profile=lambda _root: {}, repo_map=lambda *_args: {})
    prep = ProjectPreprocessor(cfg, services, SimpleNamespace(index_reset=False, workspace_id=lambda _root: "live-fixture"), scheduler, _Noop(),
                               RepositoryTools(cfg), background_gpu=worker)
    try:
        snapshot = set_operational_mode(tmp_path / "state", "preprocessing")
        publish_preprocessing_ready(tmp_path / "state", snapshot)
        yield prep, worker, model, results
    finally:
        prep.close()
        worker.close()
        scheduler.close()
    assert "version" not in worker.cpu_runtime.request("/api/version", timeout=1), "isolated CPU server did not stop"


@live_cpu_only
def test_real_cpu_model_enriches_existing_stub(tmp_path, live_cpu_preprocessor):
    prep, worker, model, results = live_cpu_preprocessor
    project = tmp_path / "project"
    project.mkdir()
    content = "The inventory module tracks products and their quantities.\n"
    (project / "inventory.md").write_text(content, encoding="utf-8")
    content_hash = hashlib.sha256((project / "inventory.md").read_bytes()).hexdigest()
    with closing(prep._connect()) as con:
        con.execute("INSERT INTO content_cards(card_key,content_hash,model,analyzer_version,card_json,created_at,accessed_at,hits) VALUES(?,?,?,?,?,?,?,?)",
                    ("stub", content_hash, "deterministic-stub", PREPROCESS_ANALYZER_VERSION, "{}", 0, 0, 0))
        con.execute("INSERT INTO file_refs(root,path,content_hash,size,needs_hash,generation,card_key,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                    (str(project), "inventory.md", content_hash, (project / "inventory.md").stat().st_size, 0, 1, "stub", 0))
        con.commit()
    assert prep._step_file_card({"root": str(project), "phase": "file_card_enrichment"}) is True, worker.status()
    with closing(prep._connect()) as con:
        row = con.execute("SELECT c.model,c.card_json FROM file_refs f JOIN content_cards c ON c.card_key=f.card_key WHERE f.root=?", (str(project),)).fetchone()
        diagnostics = [dict(item) for item in con.execute(
            "SELECT status,attempts,retry_after,last_error FROM file_card_enrichment WHERE content_hash=?",
            (content_hash,),
        )]
        assert row["model"] == model, repr({
            "stored_model": row["model"], "enrichment": diagnostics,
            "worker_error": worker.status().get("last_error"),
            "results": results,
        })
        card = json.loads(row["card_json"])
        assert prep._valid_enriched_file_card(card)
        assert any(term in json.dumps(card).lower() for term in ("invent", "product", "quantit", "stock"))
        assert con.execute("SELECT COUNT(*) FROM content_cards WHERE card_key='stub'").fetchone()[0] == 1



@pytest.mark.parametrize("failures", [0, 1, 3])
def test_indexed_source_scan_publishes_readable_business_logic(tmp_path, live_cpu_preprocessor, monkeypatch, failures):
    from local_ai_hub import repo_knowledge_discovery
    from local_ai_hub.repo_knowledge import query_repository_knowledge

    prep, worker, _model, _results = live_cpu_preprocessor
    project = tmp_path / "project"
    project.mkdir()
    (project / ".local-ai-hub").mkdir()
    (project / ".local-ai-hub" / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    (project / "launch.py").write_text(
        "def authorize_launch(mass, limit):\n    if mass > limit:\n        return False\n    return True\n",
        encoding="utf-8",
    )
    prep.config["security"] = {"allowed_roots": [str(project)]}
    prep.enabled = True
    monkeypatch.setattr(prep, "_yield", lambda: False)
    monkeypatch.setattr(prep, "_gpu_yield", lambda: False)
    monkeypatch.setattr(worker, "ready", lambda **kwargs: False)
    monkeypatch.setattr(worker, "generate_many", lambda *a, **k: pytest.fail("unexpected model dispatch"))
    prompts = []

    def generate_project_draft(model, prompt, *args, **kwargs):
        prompts.append(json.loads(prompt))
        return {"success": True, "model": model, "data": {"business_logic": {
            "summary": "Launch is refused when mass exceeds the limit.", "summary_evidence_ids": ["E1"],
            "rules": [], "processes": [],
        }}}

    monkeypatch.setattr(prep, "_run_background_generate", generate_project_draft)
    publish = repo_knowledge_discovery.publish_source_business_page
    attempts = []

    def publish_with_failure(*args, **kwargs):
        attempts.append(True)
        if len(attempts) <= failures:
            return {"status": "writer_unavailable"}
        return publish(*args, **kwargs)

    monkeypatch.setattr(repo_knowledge_discovery, "publish_source_business_page", publish_with_failure)
    assert prep.register(str(project))["success"] is True
    root = str(project)
    assert prep._step_inventory(dict(prep._project_row(root)))
    for _ in range(10):
        row = dict(prep._project_row(root))
        if row["phase"] != "hash":
            break
        assert prep._step_hash(row)
    with closing(prep._connect()) as con:
        ref = con.execute("SELECT content_hash FROM file_refs WHERE root=? AND path='launch.py'", (root,)).fetchone()
        assert ref and ref["content_hash"]
    prep.deterministic = SimpleNamespace(project_card=lambda *args: {
        "success": True, "confidence": 1, "card": {"summary": "Launch project"},
    })
    card = {}
    for _ in range(10):
        row = dict(prep._project_row(root))
        row["phase"] = "project"
        assert prep._step_project(row)
        with closing(prep._connect()) as con:
            card = json.loads(con.execute("SELECT card_json FROM project_cards WHERE root=?", (root,)).fetchone()[0])
        scan = card.get("business_source_scan", {})
        if scan.get("status") in {"complete", "publication_unavailable"}:
            break
        if scan.get("retry_after"):
            # The persisted checkpoint waits without redispatching publication.
            before = len(attempts)
            assert prep._step_project(row) is False
            assert len(attempts) == before
            scan["retry_after"] = 0
            with closing(prep._connect()) as con:
                con.execute("UPDATE project_cards SET card_json=? WHERE root=?", (json.dumps(card), root))
                con.commit()
    assert prompts and any("authorize_launch" in item["statement"] for item in prompts[0]["business_logic_evidence"])
    assert card["business_logic"]["summary_evidence_ids"]
    if failures == 3:
        assert scan["status"] == "publication_unavailable"
        assert len(attempts) == 3
        return
    assert card["business_source_scan"]["status"] == "complete"
    assert len(attempts) == failures + 1
    answer = query_repository_knowledge(prep.config, {"root": root, "query": "business logic"})["grounded_answer"]
    assert any("authorize_launch" in item["statement"] and item["sources"][0]["path"] == "launch.py"
               for item in answer["statements"])


def test_indexed_markdown_requirements_reach_knowledge_query(tmp_path, live_cpu_preprocessor, monkeypatch):
    from local_ai_hub.repo_knowledge import query_repository_knowledge

    prep, worker, _model, _results = live_cpu_preprocessor
    project = tmp_path / "project"
    project.mkdir()
    (project / ".local-ai-hub").mkdir()
    (project / ".local-ai-hub" / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    (project / "shipping.md").write_text("# Shipping\n\nOrders must be paid before shipping.\n", encoding="utf-8")
    prep.config["security"] = {"allowed_roots": [str(project)]}
    prep.enabled = True
    monkeypatch.setattr(prep, "_yield", lambda: False)
    monkeypatch.setattr(prep, "_gpu_yield", lambda: True)
    monkeypatch.setattr(worker, "ready", lambda **kwargs: False)
    monkeypatch.setattr(worker, "generate_many", lambda *a, **k: pytest.fail("unexpected model dispatch"))
    assert prep.register(str(project))["success"]
    root = str(project)
    assert prep._step_inventory(dict(prep._project_row(root)))
    for _ in range(10):
        row = dict(prep._project_row(root))
        if row["phase"] != "hash":
            break
        assert prep._step_hash(row)
    prep.deterministic = SimpleNamespace(project_card=lambda *args: {
        "success": True, "confidence": 1, "card": {"summary": "Shipping project"},
    })
    for _ in range(10):
        row = dict(prep._project_row(root))
        row["phase"] = "project"
        assert prep._step_project(row)
        with closing(prep._connect()) as con:
            card = json.loads(con.execute("SELECT card_json FROM project_cards WHERE root=?", (root,)).fetchone()[0])
        if card.get("business_source_scan", {}).get("status") == "complete":
            break
    assert card["business_source_scan"]["status"] == "complete"
    answer = query_repository_knowledge(prep.config, {"root": root, "query": "business logic"})["grounded_answer"]
    assert any("Orders must be paid" in item["statement"] and item["sources"][0]["path"] == "shipping.md"
               for item in answer["statements"])


def _exercise_project_business_logic(tmp_path, live_cpu_preprocessor):
    prep, worker, model, results = live_cpu_preprocessor
    project = tmp_path / "project"
    project.mkdir()
    # Seed source evidence for the project synthesis step. The model still
    # generates the project draft through the real background transport.
    source = b"def ship(order):\n    if not order.paid:\n        return False\n    return True\n"
    (project / "src").mkdir()
    (project / "src" / "order.py").write_bytes(source)
    prep.enabled = True
    assert prep.register(str(project))["success"] is True
    digest = hashlib.sha256(source).hexdigest()
    rule = "Only paid orders can be shipped."
    source_card = {"business_rules": [rule], "evidence": [{
        "field": "business_rules", "value": rule, "quote": "if not order.paid:\n        return False",
    }]}
    card_key = path_file_card_key(digest, model, str(project), "src/order.py")
    with closing(prep._connect()) as con:
        con.execute("INSERT INTO content_cards(card_key,content_hash,model,analyzer_version,card_json,created_at,accessed_at,hits) VALUES(?,?,?,?,?,?,?,0)",
                    (card_key, digest, model, PREPROCESS_ANALYZER_VERSION, json.dumps(source_card), 0, 0))
        con.execute("INSERT INTO file_refs(root,path,content_hash,size,generation,card_key,updated_at) VALUES(?,?,?,?,?,?,?)",
                    (str(project), "src/order.py", digest, len(source), 1, card_key, 0))
        con.commit()
    prep.deterministic = SimpleNamespace(project_card=lambda *_args: {
        "success": True, "confidence": 1, "card": {"summary": "Order processing"},
    })
    draft = None
    # Project initialization publishes source candidates first. Advance the
    # bounded page-synthesis lifecycle and inspect its persisted model draft.
    for _ in range(12):
        project_row = dict(prep._project_row(str(project)))
        project_row.update(phase="project", structural_hash="live-fixture")
        assert prep._step_project(project_row) is True, (worker.status().get("last_error"), results, prep._gpu_yield())
        with closing(prep._connect()) as con:
            page = con.execute(
                "SELECT draft_json FROM project_business_logic_pages WHERE root=? AND path=?",
                (str(project), "src/order.py"),
            ).fetchone()
        if page:
            draft = json.loads(page["draft_json"])
            if draft["status"] != "in_progress":
                break
    assert draft and draft["status"] == "generated_draft", {
        "draft_status": (draft or {}).get("status"),
        "stop_reason": (draft or {}).get("synthesis_stop_reason"),
        "synthesis_error": (draft or {}).get("synthesis_error"),
        "failed_evidence_count": (draft or {}).get("failed_evidence_count"),
        "failure_code": (draft or {}).get("validation_failure_code"),
        "rejections": (draft or {}).get("validation_rejection_counts"),
        "results": results,
    }
    assert draft["summary_evidence_ids"] or draft["rules"] or draft["processes"], draft
    generated_text = [draft.get("summary", "")]
    generated_text.extend(item["statement"] for kind in ("rules", "processes")
                          for item in draft[kind] if not item.get("source_candidate"))
    assert any(term in " ".join(generated_text).lower() for term in ("paid", "order", "ship")), draft
    assert draft["coverage"]["complete"] is False
    public_page = prep.project_business_logic_source_page(str(project), 0)
    assert public_page["success"] and public_page["path"] == "src/order.py", public_page
    assert public_page["business_logic"]["status"] == "generated_draft", public_page
    assert public_page["business_logic"]["rules"] == draft["rules"], public_page


@live_cpu_only
def test_real_cpu_model_synthesizes_business_logic(tmp_path, live_cpu_preprocessor):
    _exercise_project_business_logic(tmp_path, live_cpu_preprocessor)


def test_project_business_page_lifecycle_with_stubbed_generation(tmp_path, live_cpu_preprocessor, monkeypatch):
    prep, _worker, _model, _results = live_cpu_preprocessor

    def generate(*args, **kwargs):
        evidence = json.loads(args[1])["business_logic_evidence"]
        ids = [item["id"] for item in evidence]
        return {"success": True, "data": {"business_logic": {
            "summary": "Only paid orders can be shipped.",
            "summary_evidence_ids": ids[:3],
            "rules": [{"statement": "Only paid orders can be shipped.", "evidence_ids": ids[i:i + 3]}
                      for i in range(0, len(ids), 3)],
            "processes": [],
        }}}

    monkeypatch.setattr(prep, "_run_background_generate", generate)
    _exercise_project_business_logic(tmp_path, live_cpu_preprocessor)
