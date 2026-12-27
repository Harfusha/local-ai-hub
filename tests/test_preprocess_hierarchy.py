from __future__ import annotations

from contextlib import closing
import hashlib
import json
from types import SimpleNamespace

import pytest
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.preprocess_cards import _ground_hierarchical_hint
from local_ai_hub.repo_tools import RepositoryTools
from local_ai_hub.operational_mode import set_operational_mode

DRAFT = "fixture-preprocess:draft"
REFINER = "fixture-preprocess:refiner"
TARGET = "qwen3.5:4b-q4_K_M"


@pytest.mark.parametrize("outcome", ["target_ok", "target_bad", "draft_unknown"])
def test_hierarchical_preprocessing_passes_hints_upward_and_only_target_publishes(tmp_path, monkeypatch, outcome):
    root = tmp_path / "project"
    root.mkdir()
    source = b"def can_book(limit, used):\n    return used < limit\n"
    (root / "slot.py").write_bytes(source)
    state = tmp_path / "state"
    set_operational_mode(state, "active")
    cfg = {"server": {"state_dir": str(state)}, "preprocessing": {
        "enabled": True, "model": TARGET, "draft_model": DRAFT, "refiner_model": REFINER,
        "cascade_enabled": True, "hierarchical_semantic_enabled": True, "disable_llm_card_synthesis": False, "prefer_deterministic_cards": True,
    }}
    calls = []
    def intermediate(model, prompt, system, max_tokens, temperature, **kwargs):
        calls.append((model, kwargs["source"], prompt))
        if model == DRAFT and outcome == "draft_unknown":
            return {"success": False, "model": model, "outcome_unknown": True, "terminal": True, "retryable": False}
        claim = "Check available capacity" if model == DRAFT else "Allow only when used is below limit"
        return {"success": True, "model": model, "text": json.dumps({
            "purpose": claim, "quote": "return used < limit", "symbols": ["can_book", "invented"], "dependencies": [],
        })}
    def target(tasks, **_kwargs):
        results = []
        for task in tasks:
            calls.append((task["model"], task["source"], task["prompt"]))
            purpose = "Allow booking only when used capacity is below limit"
            card = {"purpose": purpose, "symbols": ["can_book"], "dependencies": [], "side_effects": [],
                    "risks": [], "tests": [], "keywords": [], "evidence": [] if outcome == "target_bad" else [
                    {"field": "purpose", "value": purpose, "quote": "return used < limit"}]}
            results.append({"success": True, "model": TARGET, "data": card})
        return results
    gpu = SimpleNamespace(enabled=True, ready=lambda: True, model=TARGET, generate_many=target,
                          cpu_fallback_enabled=False)
    services = SimpleNamespace(_battery_context_budget_factor=lambda: 1.0, _generate=intermediate)
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False)
    rag = SimpleNamespace(workspace_id=lambda _root: "workspace")
    prep = ProjectPreprocessor(cfg, services, rag, scheduler, None, RepositoryTools(cfg), background_gpu=gpu)
    try:
        monkeypatch.setattr(prep, "_yield", lambda: False)
        assert prep.register(str(root))["success"]
        resolved = prep._root(str(root))
        digest = hashlib.sha256(source).hexdigest()
        with closing(prep._connect()) as con, con:
            con.execute("INSERT INTO file_refs(root,path,content_hash,size,generation,card_key,updated_at) VALUES(?,?,?,?,?,?,?)",
                        (resolved, "slot.py", digest, len(source), 1, None, 0))
        prep._step_file_card({"root": resolved, "phase": "file_card_enrichment"})
        with closing(prep._connect()) as con:
            attached = con.execute("SELECT c.model,c.card_json FROM file_refs f JOIN content_cards c ON c.card_key=f.card_key WHERE f.root=?", (resolved,)).fetchone()
            intermediate_rows = con.execute("SELECT count(*) FROM content_cards WHERE model IN (?,?)", (DRAFT, REFINER)).fetchone()[0]
        assert intermediate_rows == 0
        if outcome == "draft_unknown":
            assert [x[0] for x in calls] == [DRAFT]
            assert attached[0].startswith("deterministic")
        else:
            assert [x[0] for x in calls] == [DRAFT, REFINER, TARGET]
            assert "Check available capacity" in calls[1][2]
            assert "Allow only when used is below limit" in calls[2][2]
            assert "Check available capacity" in calls[2][2]
            assert "invented" not in calls[2][2]
            assert attached[0] == TARGET if outcome == "target_ok" else attached[0].startswith("deterministic")
    finally:
        prep.close()


def test_hints_discard_unquoted_purpose_and_invented_symbols():
    assert _ground_hierarchical_hint({"purpose": "fake claim", "quote": "invented", "symbols": ["known", "fake"], "dependencies": []}, "def known(): pass") == {"symbols": ["known"]}


def test_dedicated_hierarchical_worker_batches_all_files_by_role(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    state = tmp_path / "state"
    set_operational_mode(state, "active")
    cfg = {"server": {"state_dir": str(state)}, "background_gpu": {"parallel": 4}, "preprocessing": {
        "enabled": True, "model": TARGET, "draft_model": DRAFT, "refiner_model": REFINER,
        "cascade_enabled": True, "hierarchical_semantic_enabled": True, "disable_llm_card_synthesis": False, "prefer_deterministic_cards": True,
    }}
    batches = []
    def generate_many(tasks, **_kwargs):
        batches.append([task["model"] for task in tasks])
        stage = tasks[0]["model"]
        assert all(task["model"] == stage for task in tasks)
        if stage != TARGET:
            if stage == REFINER:
                assert all("Draft source purpose" in t["prompt"] for t in tasks)
            claim = "Draft source purpose" if stage == DRAFT else "Refined source purpose"
            return [{"success": True, "model": stage, "data": {"purpose": claim, "quote": "return used < limit", "symbols": [], "dependencies": []}} for _ in tasks]
        assert all("Refined source purpose" in t["prompt"] and "Draft source purpose" in t["prompt"] for t in tasks)
        purpose = "Allow booking only when used capacity is below limit"
        return [{"success": True, "model": TARGET, "data": {"purpose": purpose, "symbols": [], "dependencies": [],
                "side_effects": [], "risks": [], "tests": [], "keywords": [], "evidence": [
                    {"field": "purpose", "value": purpose, "quote": "return used < limit"}]}} for _ in tasks]
    gpu = SimpleNamespace(enabled=True, ready=lambda: True, model=TARGET, generate_many=generate_many,
                          supports_preprocessing_model=lambda model: model in {DRAFT, REFINER, TARGET}, cpu_fallback_enabled=False)
    prep = ProjectPreprocessor(cfg, SimpleNamespace(), SimpleNamespace(workspace_id=lambda _root: "workspace"),
                               SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False),
                               None, RepositoryTools(cfg), background_gpu=gpu)
    try:
        monkeypatch.setattr(prep, "_yield", lambda: False)
        assert prep.register(str(root))["success"]
        resolved = prep._root(str(root))
        with closing(prep._connect()) as con, con:
            for i in (1, 2):
                source = f"def book_{i}(limit, used):\n    return used < limit\n".encode()
                path = f"slot{i}.py"
                (root / path).write_bytes(source)
                con.execute("INSERT INTO file_refs(root,path,content_hash,size,generation,card_key,updated_at) VALUES(?,?,?,?,?,?,?)",
                            (resolved, path, hashlib.sha256(source).hexdigest(), len(source), 1, None, 0))
        prep._step_file_card({"root": resolved, "phase": "file_card_enrichment"})
        assert batches == [[DRAFT, DRAFT], [REFINER, REFINER], [TARGET, TARGET]]
        with closing(prep._connect()) as con:
            assert con.execute("SELECT count(*) FROM file_refs f JOIN content_cards c ON c.card_key=f.card_key WHERE f.root=? AND c.model=?", (resolved, TARGET)).fetchone()[0] == 2
    finally:
        prep.close()


def test_owned_gpu_session_never_switches_a_live_stage():
    from threading import RLock
    from local_ai_hub.background_gpu import IdleGPUWorker
    worker = IdleGPUWorker.__new__(IdleGPUWorker)
    worker.model = TARGET
    worker._preprocessing_models = frozenset({DRAFT, REFINER, TARGET})
    worker._resident_model = DRAFT
    worker._closed = False; worker.enabled = True; worker._startup_circuit_open = False; worker._stop_unconfirmed = False
    worker._retry_after = 0.0; worker._lease = True; worker._last_error = None; worker._active = 1
    worker._lock = worker._setup_lock = RLock()
    loaded = []
    worker.runtime = SimpleNamespace(is_online=lambda: True,
         prepare_model=lambda model, unload_others: loaded.append((model, unload_others)),
         loaded_model_details=lambda: [{"name": loaded[-1][0]}])
    worker.scheduler = SimpleNamespace(acquire_background_gpu=lambda _idle: True)
    worker._foreground_requested = lambda: False
    assert not worker._acquire_session(REFINER)
    assert loaded == []
    worker._active = 0
    assert worker._acquire_session(REFINER)
    assert worker._resident_model == REFINER
    assert loaded == [(REFINER, True)]
    assert worker._acquire_session(REFINER)
    assert len(loaded) == 1
    assert not worker._acquire_session("unconfigured-stock-model")


def test_cpu_fallback_ready_during_ordinary_idle_active_mode(tmp_path):
    from local_ai_hub.background_gpu import IdleGPUWorker
    set_operational_mode(tmp_path, "active")
    worker = IdleGPUWorker.__new__(IdleGPUWorker)
    worker.config = {"server": {"state_dir": str(tmp_path)}, "preprocessing": {"cpu_runs_during_foreground": False}}
    worker.model = TARGET
    worker.enabled = False
    worker.cpu_fallback_enabled = True
    worker._stop_unconfirmed = False
    worker._startup_circuit_open = False
    worker._cpu_retry_after = 0.0
    worker.scheduler = SimpleNamespace(foreground_busy=lambda: False)
    assert worker.ready()
    worker.scheduler.foreground_busy = lambda: True
    assert not worker.ready()


def test_three_stage_semantic_path_requires_explicit_opt_in():
    from local_ai_hub.preprocess_controls import PreprocessControlsMixin
    config = {"preprocessing": {"model": TARGET, "draft_model": DRAFT, "refiner_model": REFINER, "cascade_enabled": True}}
    graph = PreprocessControlsMixin._role_graph(SimpleNamespace(config=config))
    assert not graph.hierarchical
    assert graph.fallback_models == (REFINER, DRAFT)
    config["preprocessing"]["hierarchical_semantic_enabled"] = True
    graph = PreprocessControlsMixin._role_graph(SimpleNamespace(config=config))
    assert graph.hierarchical and graph.effective_phases == ("deterministic", "draft", "refiner", "target")
    assert graph.fallback_models == ()
    config["preprocessing"].update(cascade_enabled=False)
    graph = PreprocessControlsMixin._role_graph(SimpleNamespace(config=config))
    assert not graph.hierarchical and graph.primary_model == TARGET and graph.draft_model is None and graph.refiner_model is None


@pytest.mark.parametrize("value", ["false", 0, 1, None, []])
def test_preprocessing_role_graph_rejects_non_boolean_fallback_switch(value):
    from local_ai_hub.preprocess_controls import PreprocessControlsMixin

    config = {
        "preprocessing": {"model": TARGET, "draft_model": DRAFT, "cascade_enabled": True},
        "resilience": {"model_fallback_enabled": value},
    }
    graph = PreprocessControlsMixin._role_graph(SimpleNamespace(config=config))
    assert graph.fallback_enabled is False
    assert graph.fallback_models == ()


def test_preprocessing_role_graph_requires_boolean_true_for_cascade():
    from local_ai_hub.preprocess_controls import PreprocessControlsMixin

    config = {"preprocessing": {"model": TARGET, "draft_model": DRAFT, "cascade_enabled": "false"}}
    graph = PreprocessControlsMixin._role_graph(SimpleNamespace(config=config))
    assert graph.cascade_enabled is False
    assert graph.draft_model is None
    assert graph.fallback_models == ()
