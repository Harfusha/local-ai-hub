from contextlib import closing
import hashlib
import json
import threading
from types import SimpleNamespace

import pytest
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.preprocess_cards import _compact_source_lines, _expand_compact_file_card
from local_ai_hub.repo_tools import RepositoryTools
from local_ai_hub.operational_mode import set_operational_mode

SOURCE = "1: def can_book(limit, used):\n2:     return used < limit"
PURPOSE = {"text": "Allow booking when capacity remains", "start_line": 1, "end_line": 2}
RULE = {"text": "Booking requires usage below the limit", "start_line": 2, "end_line": 2}


def test_compact_resolves_exact_raw_contiguous_source_and_individual_rules():
    data = _expand_compact_file_card({"purpose": PURPOSE, "business_rules": [
        RULE, {"text": "Fake rule", "start_line": 9, "end_line": 9}, RULE,
    ]}, _compact_source_lines(SOURCE))
    assert data["evidence"] == [
        {"field": "purpose", "value": PURPOSE["text"], "quote": "def can_book(limit, used):\n    return used < limit"},
        {"field": "business_rules", "value": RULE["text"], "quote": "    return used < limit"},
    ]
    assert data["business_rules"] == [RULE["text"]]
    assert "epistemic_class" not in data and "confidence" not in data


@pytest.mark.parametrize("bad", [
    {"text": "Meaningful", "start_line": 0, "end_line": 2},
    {"text": "Meaningful", "start_line": True, "end_line": 2},
    {"text": "Meaningful", "start_line": 2, "end_line": 1},
    {"text": "Meaningful", "start_line": 1, "end_line": 3},
    {"text": "return used < limit", "start_line": 2, "end_line": 2},
])
def test_bad_compact_purpose_retains_deterministic_card(bad):
    assert _expand_compact_file_card({"purpose": bad, "business_rules": []}, _compact_source_lines(SOURCE)) is None


def test_truncated_and_noncontiguous_source_not_accepted():
    assert _compact_source_lines("1: full\n2: parti\n[…slice truncated…]") == {1: "full"}
    assert _compact_source_lines("1: first\n3: gap") == {}
    assert _compact_source_lines("1: first\n1: duplicate") == {}


def test_optional_flow_validates_structure_without_upgrading_provenance():
    flow = {"entry": "check", "steps": [
        {"id": "check", "title": "Check availability", "kind": "action"},
        {"id": "end", "title": "Return result", "kind": "terminal"},
    ], "transitions": [{"from": "check", "to": "end", "condition": ""}]}
    item = {**PURPOSE, "flow": flow}
    data = _expand_compact_file_card({"purpose": PURPOSE, "business_rules": [], "process_flow": item}, _compact_source_lines(SOURCE))
    assert data["process_flow"] == flow and data["evidence"][-1]["field"] == "process_flow"
    flow["entry"] = "missing"
    data = _expand_compact_file_card({"purpose": PURPOSE, "business_rules": [], "process_flow": item}, _compact_source_lines(SOURCE))
    assert "process_flow" not in data and len(data["evidence"]) == 1


@pytest.mark.parametrize("valid,warm", [(True, "disabled"), (False, "disabled"), (True, "cold"),
                                        (True, "ready"), (False, "ready"), (True, "race"), (True, "context"), (False, "context_unproven"),
                                        (False, "unknown"), (True, "cpu")])
def test_compact_worker_retains_parser_facts_and_stores_only_grounded_cards(tmp_path, monkeypatch, valid, warm):
    root, state = tmp_path / "project", tmp_path / "state"
    root.mkdir()
    raw = b"def can_book(limit, used):\n    return used < limit\n"
    (root / "slot.py").write_bytes(raw)
    set_operational_mode(state, "active")
    model = "qwen3.5:4b-q4_K_M"
    cfg = {"server": {"state_dir": str(state)}, "preprocessing": {
        "enabled": True, "model": model, "cascade_enabled": False, "compact_semantic": True,
        "disable_llm_card_synthesis": False, "prefer_deterministic_cards": True,
    }}
    alias = "basalt:fixture"
    if warm != "disabled":
        cfg["preprocessing"]["warm_basalt_model"] = alias
        cfg["basalt"] = {"enabled": warm != "cpu", "model": alias, "pack": "fixture.basalt",
                         "alias": "fixture", "executable": "fixture.exe", "python": "fixture.py"}
    requests = []
    warm_requests = []
    def generate_many(tasks, **_kwargs):
        requests.extend(tasks)
        return [{"success": True, "model": model, "data": {
            "purpose": PURPOSE if valid else {**PURPOSE, "end_line": 99},
            "business_rules": [RULE]}} for task in tasks]
    gpu = SimpleNamespace(enabled=True, ready=lambda: True, model=model, generate_many=generate_many, cpu_fallback_enabled=False)
    def generate(prompt, system, schema, max_tokens, source, **_kwargs):
        requests.append({"prompt": prompt, "system": system, "schema": schema})
        return {"success": True, "model": model, "data": {"purpose": PURPOSE, "business_rules": [RULE]}}
    gpu.generate = generate
    def generate_warm(logical, prompt, system, max_tokens, temperature, **kwargs):
        assert logical == alias and kwargs["resident_basalt_only"] is True
        assert kwargs["source"] == "preprocess:file-card" and kwargs["allow_model_fallback"] is False
        # Match the exact input charge in service_generation before provider handoff.
        from local_ai_hub.execution_admission import model_input_tokens
        from local_ai_hub.request_budget import current_execution_budget
        budget = current_execution_budget()
        packed = model_input_tokens({"prompt": prompt, "system": system, "format": kwargs["format"]})
        assert budget.snapshot()["limits"]["max_input_tokens_per_call"] >= packed
        if warm == "ready":
            # Native tokenization can report more than the packed text estimate.
            # Confirmed usage must settle, not discard a valid grounded card.
            ticket = budget.reserve(logical, packed, max_tokens)
            ticket.complete(input_tokens=packed + 51, output_tokens=32, confirmed=True)
            assert budget.snapshot()["usage"]["input_tokens"] == packed + 51
        warm_requests.append({"prompt": prompt, "system": system, "schema": kwargs["format"]})
        if warm == "race":
            return {"success": False, "error_code": "resident_basalt_unavailable", "operation_not_started": True,
                    "request_not_sent": True, "terminal": True, "retryable": False}
        if warm in {"context", "context_unproven"}:
            return {"success": False, "error_code": "context_budget_exceeded", "operation_not_started": True,
                    "request_not_sent": warm == "context", "terminal": True, "retryable": False}
        if warm == "unknown":
            return {"success": False, "outcome_unknown": True, "error_code": "gpu_outcome_unknown"}
        return {"success": True, "model": alias, "text": json.dumps({
            "purpose": PURPOSE if valid else {**PURPOSE, "end_line": 99}, "business_rules": [RULE]})}
    services = SimpleNamespace(_battery_context_budget_factor=lambda: 1.0, _generate=generate_warm)
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False,
                                resident_basalt_context_hint=lambda _model: 32768 if warm in {"ready", "race", "unknown", "context", "context_unproven"} else None)
    rag = SimpleNamespace(workspace_id=lambda _root: "workspace")
    baseline = {"purpose": "Python source", "symbols": ["can_book"], "dependencies": [],
                "side_effects": [], "risks": [], "tests": [], "keywords": ["capacity"]}
    parser = SimpleNamespace(file_card=lambda *_: {"success": True, "card": baseline})
    prep = ProjectPreprocessor(cfg, services, rag, scheduler, None, RepositoryTools(cfg), background_gpu=gpu)
    try:
        monkeypatch.setattr(prep, "_yield", lambda: False)
        assert prep.register(str(root))["success"]
        prep.deterministic = parser
        resolved = prep._root(str(root))
        with closing(prep._connect()) as con, con:
            con.execute("INSERT INTO file_refs(root,path,content_hash,size,generation,card_key,updated_at) VALUES(?,?,?,?,?,?,?)",
                        (resolved, "slot.py", hashlib.sha256(raw).hexdigest(), len(raw), 1, None, 0))
        prep._step_file_card({"root": resolved, "phase": "file_card_enrichment"})
        assert len(requests) == (0 if warm in {"ready", "unknown", "context_unproven"} else 1)
        assert len(warm_requests) == (1 if warm in {"ready", "race", "unknown", "context", "context_unproven"} else 0)
        request = (warm_requests or requests)[0]
        assert set(request["schema"]["properties"]) == {"purpose", "business_rules", "process_flow"}
        assert "2:     return used < limit" in request["prompt"]
        assert "DETERMINISTIC BASELINE" not in request["prompt"]
        with closing(prep._connect()) as con:
            row = con.execute("SELECT c.model,c.card_json FROM file_refs f JOIN content_cards c ON c.card_key=f.card_key WHERE f.root=?", (resolved,)).fetchone()
            status = con.execute("SELECT status FROM file_card_enrichment").fetchone()[0]
        if warm == "unknown":
            assert status == "outcome_unknown"
        elif (warm == "ready" and not valid) or warm == "context_unproven":
            assert status == "terminal_failure"
        elif valid:
            assert status == "complete"
        data = json.loads(row[1])
        assert data["symbols"] == ["can_book"] and "capacity" in data["keywords"]
        if valid:
            assert row[0] == (alias if warm == "ready" else model) and data["epistemic_class"] == "llm_draft"
            assert data["business_rules"] == [RULE["text"]]
            assert data["evidence"][0]["quote"] == "def can_book(limit, used):\n    return used < limit"
            assert "confidence" not in data
        else:
            assert row[0] == "deterministic" and data["purpose"] == baseline["purpose"]
    finally:
        prep.close()




@pytest.mark.parametrize("mode", ["warm", "race", "context", "stale", "foreign", "barrel", "warm_cpu_ready", "cpu_owner_race"])
def test_gpu_loop_schedules_only_due_warm_cards_when_dedicated_cold(tmp_path, monkeypatch, mode):
    root, state = tmp_path / "project", tmp_path / "state"
    root.mkdir()
    raw = b"def can_book(limit, used):\n    return used < limit\n"
    (root / "slot.py").write_bytes(raw)
    set_operational_mode(state, "active")
    model, alias = "qwen3.5:4b-q4_K_M", "basalt:fixture"
    cfg = {"server": {"state_dir": str(state)}, "preprocessing": {
        "enabled": False, "model": model, "cascade_enabled": False, "compact_semantic": True,
        "disable_llm_card_synthesis": False, "prefer_deterministic_cards": True,
        "warm_basalt_model": alias, "startup_delay_seconds": 0, "poll_seconds": 0.2,
    }, "basalt": {"enabled": True, "model": alias, "pack": "fixture.basalt", "alias": "fixture",
                  "executable": "fixture.exe", "python": "fixture.py"}}
    calls, hints = [], []
    def forbidden(*_args, **_kwargs):
        pytest.fail("warm-only worker must not generate cold cards or summaries")
    gpu = SimpleNamespace(enabled=mode != "warm_cpu_ready", ready=lambda: mode == "warm_cpu_ready",
                          model=model, generate_many=forbidden, generate=forbidden,
                          cpu_fallback_enabled=mode == "warm_cpu_ready")
    def hint(selected):
        assert selected == alias
        hints.append(selected)
        if mode == "foreign" or (mode == "stale" and len(hints) > 1) or (mode == "race" and calls):
            return None
        return 32768
    def generate(logical, prompt, system, max_tokens, temperature, **kwargs):
        assert logical == alias and kwargs["resident_basalt_only"] is True
        calls.append(logical)
        if mode in {"race", "context", "cpu_owner_race"}:
            return {"success": False, "error_code": "context_budget_exceeded" if mode == "context" else "resident_basalt_unavailable", "operation_not_started": True,
                    "request_not_sent": True, "terminal": True, "retryable": False}
        return {"success": True, "model": alias, "text": json.dumps({"purpose": PURPOSE, "business_rules": [RULE]})}
    services = SimpleNamespace(_battery_context_budget_factor=lambda: 1.0, _generate=generate)
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: mode == "foreign",
                                resident_basalt_context_hint=hint)
    rag = SimpleNamespace(workspace_id=lambda _root: "workspace")
    prep = ProjectPreprocessor(cfg, services, rag, scheduler, None, RepositoryTools(cfg), background_gpu=gpu)
    try:
        prep.enabled = True
        monkeypatch.setattr(prep, "_yield", lambda: False)
        assert prep.register(str(root))["success"]
        other = tmp_path / "unrelated"
        other.mkdir()
        assert prep.register(str(other))["success"]
        prep._set_project(str(other), phase="modules", status="queued")
        baseline = {"purpose": "Python source", "symbols": ["can_book"], "dependencies": [],
                    "side_effects": [], "risks": [], "tests": [], "keywords": ["capacity"]}
        prep.deterministic = SimpleNamespace(file_card=lambda *_: {"success": True, "card": baseline})
        resolved = prep._root(str(root))
        with closing(prep._connect()) as con, con:
            con.execute("INSERT INTO file_refs(root,path,content_hash,size,generation,card_key,updated_at) VALUES(?,?,?,?,?,?,?)",
                        (resolved, "slot.py", hashlib.sha256(raw).hexdigest(), len(raw), 1, None, 0))
        assert prep._step_file_card({"root": resolved, "phase": "files"})
        prep._set_project(resolved, phase="complete", status="complete", next_check_at=10**12)
        if mode == "barrel":
            with closing(prep._connect()) as con, con:
                con.execute("UPDATE content_cards SET model='deterministic-barrel'")
        # A real GPU loop will select/reopen the completed root, then sleep once
        # no due warm cards remain. Stop the fixture on that idle wait.
        class StopOnWait:
            def wait(self, *_):
                prep._stop.set()
                return True
            def clear(self): pass
            def set(self): pass
        prep._gpu_wakeup = StopOnWait()
        monkeypatch.setattr(prep, "_refresh_deferred_card_summaries", forbidden)
        if mode == "warm_cpu_ready":
            # With ordinary CPU readiness the unrelated module phase would be
            # selected by the normal scheduler; the due warm card must win.
            assert prep._next_gpu_project()["phase"] == "modules"
            run_step = prep._run_project_step
            def run_once(row, **kwargs):
                assert kwargs == {"warm_cards_only": True}
                result = run_step(row, **kwargs)
                prep._stop.set()
                return result
            monkeypatch.setattr(prep, "_run_project_step", run_once)
        if mode == "cpu_owner_race":
            # Invoke the exact ordinary CPU owner entrypoint without the GPU-only
            # keyword. It must still defer rather than fall through to Qwen.
            prep._set_project(resolved, phase="file_card_enrichment", status="queued")
            prep._run_project_step(dict(prep._project_row(resolved)))
        else:
            prep._gpu_loop()
        with closing(prep._connect()) as con:
            row = con.execute("SELECT c.model FROM file_refs f JOIN content_cards c ON c.card_key=f.card_key WHERE f.root=?", (resolved,)).fetchone()
            claim = con.execute("SELECT status,attempts FROM file_card_enrichment").fetchone()
        assert prep._project_row(str(other))["phase"] == "modules"
        if mode in {"warm", "warm_cpu_ready"}:
            assert calls == [alias] and row[0] == alias and claim[0] == "complete"
        elif mode in {"race", "context", "cpu_owner_race"}:
            assert calls == [alias] and row[0] == "deterministic" and tuple(claim) == ("pending", 0)
        else:
            assert not calls and row[0] == ("deterministic-barrel" if mode == "barrel" else "deterministic") and claim is None
    finally:
        prep.close()


def test_scheduled_preprocessing_input_settlement_uses_context_and_operator_ceiling():
    from local_ai_hub.preprocess_cards import PreprocessCardsMixin
    from local_ai_hub.request_budget import ExecutionBudget, BudgetExceededError
    prep = PreprocessCardsMixin()
    model = "qwen3.5:4b-q4_K_M"
    prep.config = {"model_execution": {"background": {"context_tokens": 8192, "large_context_tokens": 8192,
        "max_context_tokens": 8192, "background_context_tokens": 8192}}}
    limits = prep._scheduled_input_limits(915, [model], 2, source="preprocess:file-card", max_tokens=256)
    assert limits == {"max_input_tokens_per_call": 8192, "max_input_tokens": 16384}
    # Old aggregate estimator ceiling rejected a valid measured completion.
    old = ExecutionBudget.from_request(prep.config, {"execution_budget": {"max_model_calls": 1,
        "max_input_tokens_per_call": 915, "max_input_tokens": 915, "max_output_tokens": 256}})
    with pytest.raises(BudgetExceededError, match="input_tokens"):
        old.reserve(model, 915, 256).complete(input_tokens=966, output_tokens=32, confirmed=True)
    budget = ExecutionBudget.from_request(prep.config, {"execution_budget": {**limits,
        "max_model_calls": 2, "max_output_tokens": 512}})
    for _ in range(2):
        budget.reserve(model, 915, 256).complete(input_tokens=966, output_tokens=32, confirmed=True)
    assert budget.snapshot()["usage"]["input_tokens"] == 1932
    assert budget.snapshot()["usage"]["output_tokens"] == 64
    warm = prep._scheduled_input_limits(915, [model], 2, source="preprocess:file-card", max_tokens=256,
                                       resident_context=32768)
    assert warm == {"max_input_tokens_per_call": 32768, "max_input_tokens": 65536}
    prep.config["execution_budget"] = {"limits": {"max_input_tokens_per_call": 915, "max_input_tokens": 915}}
    capped = prep._scheduled_input_limits(915, [model], 2, source="preprocess:file-card", max_tokens=256,
                                         resident_context=32768)
    assert capped == {"max_input_tokens_per_call": 915, "max_input_tokens": 915}
    strict = ExecutionBudget.from_request(prep.config, {"execution_budget": {**capped,
        "max_model_calls": 1, "max_output_tokens": 256}})
    with pytest.raises(BudgetExceededError, match="input_tokens"):
        strict.reserve(model, 915, 256).complete(input_tokens=966, output_tokens=32, confirmed=True)


def test_warm_context_rejection_defers_one_file_and_continues_other_due_cards(tmp_path, monkeypatch):
    root, state = tmp_path / "project", tmp_path / "state"
    root.mkdir()
    model, alias = "qwen3.5:4b-q4_K_M", "basalt:fixture"
    files = {"a.py": b"def can_book(limit, used):\n    return used < limit\n",
             "z.py": b"def can_book(limit, used):\n    return used < limit\n# second\n"}
    for name, raw in files.items():
        (root / name).write_bytes(raw)
    set_operational_mode(state, "active")
    cfg = {"server": {"state_dir": str(state)}, "preprocessing": {"enabled": True, "model": model,
        "cascade_enabled": False, "compact_semantic": True, "prefer_deterministic_cards": True,
        "disable_llm_card_synthesis": False, "warm_basalt_model": alias},
        "basalt": {"enabled": True, "model": alias, "pack": "fixture.basalt", "alias": "fixture",
                   "executable": "fixture.exe", "python": "fixture.py"}}
    calls = []
    def warm(logical, prompt, *_args, **_kwargs):
        calls.append(logical)
        if "FILE: a.py" in prompt:
            return {"success": False, "error_code": "context_budget_exceeded", "operation_not_started": True,
                    "request_not_sent": True, "terminal": True, "retryable": False}
        return {"success": True, "model": alias, "text": json.dumps({"purpose": PURPOSE, "business_rules": [RULE]})}
    def forbidden(*_args, **_kwargs):
        pytest.fail("warm-only context rejection cannot activate cold lane")
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False,
                                resident_basalt_context_hint=lambda _model: 32768)
    services = SimpleNamespace(_battery_context_budget_factor=lambda: 1.0, _generate=warm)
    gpu = SimpleNamespace(enabled=False, ready=lambda: False, model=model, generate_many=forbidden,
                          generate=forbidden, cpu_fallback_enabled=False)
    prep = ProjectPreprocessor(cfg, services, SimpleNamespace(workspace_id=lambda _root: "workspace"),
        scheduler, None, RepositoryTools(cfg), background_gpu=gpu)
    try:
        monkeypatch.setattr(prep, "_yield", lambda: False)
        assert prep.register(str(root))["success"]
        prep.deterministic = SimpleNamespace(file_card=lambda *_: {"success": True, "card": {
            "purpose": "Python source", "symbols": ["can_book"], "dependencies": [], "side_effects": [],
            "risks": [], "tests": [], "keywords": ["capacity"]}})
        resolved = prep._root(str(root))
        with closing(prep._connect()) as con, con:
            for name, raw in files.items():
                con.execute("INSERT INTO file_refs(root,path,content_hash,size,generation,card_key,updated_at) VALUES(?,?,?,?,?,?,?)",
                            (resolved, name, hashlib.sha256(raw).hexdigest(), len(raw), 1, None, 0))
        prep._step_file_card({"root": resolved, "phase": "files"})
        prep._step_file_card({"root": resolved, "phase": "file_card_enrichment", "_warm_cards_only": True})
        assert calls == [alias, alias]
        with closing(prep._connect()) as con:
            rows = dict(con.execute("SELECT f.path,c.model FROM file_refs f JOIN content_cards c ON c.card_key=f.card_key WHERE f.root=?", (resolved,)))
            claims = {r[0]: (r[1], r[2]) for r in con.execute("SELECT f.path,e.status,e.attempts FROM file_refs f JOIN file_card_enrichment e ON e.content_hash=f.content_hash WHERE f.root=?", (resolved,))}
        assert rows == {"a.py": "deterministic", "z.py": alias}
        assert claims["a.py"] == ("pending", 0) and claims["z.py"] == ("complete", 1)
    finally:
        prep.close()
