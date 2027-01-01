from contextlib import closing
import hashlib
import json
import threading
from types import SimpleNamespace

import pytest
from local_ai_hub.basalt_profiles import MINICPM_MODEL, MINICPM_PROFILE
from local_ai_hub.basalt_routes import configured_basalt_routes
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.preprocess_cards import (_compact_slice_is_complete, _compact_source_lines,
                                           _expand_compact_file_card)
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


def test_compact_python_comment_rule_requires_code_token_in_complete_source():
    source = _compact_source_lines('1: def eligible(mode):\n2:     return mode == "READY"\n3:     # Straße')
    purpose = {"text": "Report whether the mode permits the action", "start_line": 1, "end_line": 2}
    good = {"text": "Requires the READY mode", "start_line": 2, "end_line": 2}
    bad = {"text": "Returns the written spelling", "start_line": 3, "end_line": 3}
    data = {"purpose": purpose, "business_rules": [good, bad]}
    complete = {"start_line": 1, "end_line": 3, "truncated": False}
    assert _compact_slice_is_complete(complete, source, 4)
    expanded = _expand_compact_file_card(data, source, source_path="fixture.py", complete_source=True)
    assert expanded["business_rules"] == [good["text"]]
    assert expanded["evidence"] == [
        {"field": "purpose", "value": purpose["text"], "quote": 'def eligible(mode):\n    return mode == "READY"'},
        {"field": "business_rules", "value": good["text"], "quote": '    return mode == "READY"'},
    ]
    assert "epistemic_class" not in expanded and "confidence" not in expanded
    # Incomplete/ambiguous slices and non-Python paths retain the previous provenance contract.
    for partial, cap in ((complete, 3), ({**complete, "truncated": True}, 4),
                         ({**complete, "start_line": 2}, 4), ({"end_line": 3}, 4)):
        assert not _compact_slice_is_complete(partial, source, cap)
        assert _expand_compact_file_card(data, source, source_path="fixture.py",
                                         complete_source=False)["business_rules"] == [good["text"], bad["text"]]
    assert _expand_compact_file_card(data, source, source_path="fixture.md",
                                     complete_source=True)["business_rules"] == [good["text"], bad["text"]]


def test_python_docstring_only_rules_removed_but_documentation_and_inline_code_retained():
    source = _compact_source_lines('1: """Module note."""\n2: def f():\n3:     ("""Café\n4:     details\n5:     """);\n6:     return 17  # inline note')
    data = {"purpose": {"text": "Describes the module", "start_line": 1, "end_line": 1},
            "business_rules": [
                {"text": "Module returns a note", "start_line": 1, "end_line": 1},
                {"text": "Returns café details", "start_line": 3, "end_line": 5},
                {"text": "Returns seventeen", "start_line": 6, "end_line": 6},
            ]}
    expanded = _expand_compact_file_card(data, source, source_path="fixture.py", complete_source=True)
    assert expanded["purpose"] == data["purpose"]["text"]
    assert expanded["business_rules"] == ["Returns seventeen"]
    assert expanded["evidence"][0]["quote"] == '"""Module note."""'
    assert expanded["evidence"][1]["quote"] == "    return 17  # inline note"


@pytest.mark.parametrize("source, span", [
    ('1: def f():\n2:     ("Café"); return 17', (2, 2)),
    ('1: value = """literal\n2: # not a comment token\n3: """', (2, 2)),
    ('1: def incomplete(\n2: # unknown parse', (2, 2)),
])
def test_python_code_or_unknown_parse_does_not_infer_absent_support(source, span):
    lines = _compact_source_lines(source)
    purpose = {"text": "Describes a source construct", "start_line": 1, "end_line": 1}
    rule = {"text": "A draft behavior claim", "start_line": span[0], "end_line": span[1]}
    result = _expand_compact_file_card({"purpose": purpose, "business_rules": [rule]}, lines,
                                       source_path="fixture.py", complete_source=True)
    assert result["business_rules"] == [rule["text"]]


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
                                        (False, "unknown"), (True, "cpu"), (True, "mini")])
def test_compact_worker_retains_parser_facts_and_stores_only_grounded_cards(tmp_path, monkeypatch, valid, warm):
    root, state = tmp_path / "project", tmp_path / "state"
    root.mkdir()
    raw = "def can_book(limit, used):\n    return used < limit\n    # Straße\n".encode("utf-8")
    proposed_rules = [RULE, {"text": "Returns the written spelling", "start_line": 3, "end_line": 3}]
    (root / "slot.py").write_bytes(raw)
    set_operational_mode(state, "active")
    model = "qwen3.5:4b-q4_K_M"
    cfg = {"server": {"state_dir": str(state)}, "preprocessing": {
        "enabled": True, "model": model, "cascade_enabled": False, "compact_semantic": True,
        "disable_llm_card_synthesis": False, "prefer_deterministic_cards": True,
    }}
    alias = MINICPM_MODEL if warm == "mini" else "basalt:fixture"
    if warm != "disabled":
        cfg["preprocessing"]["warm_basalt_model"] = alias
        cfg["basalt"] = {"enabled": warm != "cpu", "models": {alias: {"pack": "fixture.basalt",
                         "alias": "fixture", "executable": "fixture.exe", "python": "fixture.py"}}}
    if warm == "mini":
        cfg["basalt"]["models"][alias].update(native_profile=MINICPM_PROFILE, cuda_dll_dir="fixture-cuda",
                                                     identity_proof="fixture-proof.json")
        assert alias in configured_basalt_routes(cfg)
        from test_generation_execution_policy import _service
        from test_minicpm_predispatch import _configure_mini
        mini_service, mini_runtime, mini_scheduler = _service(tmp_path / "mini-service")
        _configure_mini(mini_service, mini_runtime)
        mini_scheduler.resident_basalt_context_hint = lambda _model: 32768
    requests = []
    warm_requests = []
    mini_rejections = []
    def generate_many(tasks, **_kwargs):
        requests.extend(tasks)
        return [{"success": True, "model": model, "data": {
            "purpose": PURPOSE if valid else {**PURPOSE, "end_line": 99},
            "business_rules": proposed_rules}} for task in tasks]
    gpu = SimpleNamespace(enabled=True, ready=lambda: True, model=model, generate_many=generate_many, cpu_fallback_enabled=False)
    def generate(prompt, system, schema, max_tokens, source, **_kwargs):
        requests.append({"prompt": prompt, "system": system, "schema": schema})
        return {"success": True, "model": model, "data": {"purpose": PURPOSE, "business_rules": proposed_rules}}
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
        if warm == "mini":
            rejected = mini_service._generate(logical, prompt, system, max_tokens, temperature, **kwargs)
            mini_rejections.append(rejected)
            assert rejected["error_code"] == "basalt_mini_request_unsupported", rejected
            assert rejected["request_not_sent"] is True and not mini_runtime.calls and not mini_scheduler.calls
            return rejected
        if warm == "race":
            return {"success": False, "error_code": "resident_basalt_unavailable", "operation_not_started": True,
                    "request_not_sent": True, "terminal": True, "retryable": False}
        if warm in {"context", "context_unproven"}:
            return {"success": False, "error_code": "context_budget_exceeded", "operation_not_started": True,
                    "request_not_sent": warm == "context", "terminal": True, "retryable": False}
        if warm == "unknown":
            return {"success": False, "outcome_unknown": True, "error_code": "gpu_outcome_unknown"}
        return {"success": True, "model": alias, "text": json.dumps({
            "purpose": PURPOSE if valid else {**PURPOSE, "end_line": 99}, "business_rules": proposed_rules})}
    services = SimpleNamespace(_battery_context_budget_factor=lambda: 1.0, _generate=generate_warm)
    hint_calls = []
    def resident_hint(model):
        hint_calls.append(model)
        return 32768 if warm in {"ready", "race", "unknown", "context", "context_unproven", "mini"} else None
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False,
                                resident_basalt_context_hint=resident_hint)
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
        if warm == "mini":
            with closing(prep._connect()) as con:
                observed = con.execute("SELECT status,last_error FROM file_card_enrichment").fetchone()
            assert len(requests) == 1, (dict(observed), mini_rejections, hint_calls)
        assert len(requests) == (0 if warm in {"ready", "unknown", "context_unproven"} else 1)
        assert len(warm_requests) == (1 if warm in {"ready", "race", "unknown", "context", "context_unproven"} else 0)
        if warm == "mini":
            assert alias not in hint_calls
            assert not mini_runtime.calls and not mini_scheduler.calls
        request = (warm_requests or requests)[0]
        assert set(request["schema"]["properties"]) == {"purpose", "business_rules", "process_flow"}
        assert "2:     return used < limit" in request["prompt"]
        assert "DETERMINISTIC BASELINE" not in request["prompt"]
        with closing(prep._connect()) as con:
            row = con.execute("SELECT c.model,c.card_json FROM file_refs f JOIN content_cards c ON c.card_key=f.card_key WHERE f.root=?", (resolved,)).fetchone()
            status, last_error = con.execute("SELECT status,last_error FROM file_card_enrichment").fetchone()
        if warm == "unknown":
            assert status == "outcome_unknown"
        elif (warm == "ready" and not valid) or warm == "context_unproven":
            assert status == "terminal_failure"
            if warm == "ready":
                assert last_error == "compact card expansion failed"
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




def test_cpu_only_file_cards_wait_without_claim_then_resume_on_dedicated_lane(tmp_path, monkeypatch):
    root, state = tmp_path / "project", tmp_path / "state"
    root.mkdir()
    raw = b"def can_book(limit, used):\n    return used < limit\n"
    (root / "slot.py").write_bytes(raw)
    set_operational_mode(state, "active")
    model = "gemma4:e2b-it-qat-q4_0"
    cfg = {"server": {"state_dir": str(state)}, "preprocessing": {
        "enabled": False, "model": model, "cascade_enabled": False, "compact_semantic": True,
        "disable_llm_card_synthesis": False, "prefer_deterministic_cards": True,
    }}
    ready, calls = [False], []
    def forbidden(*_args, **_kwargs):
        pytest.fail("CPU-only preprocessing must not dispatch generic generation")
    def generate_many(tasks, **_kwargs):
        assert ready[0]
        calls.extend(tasks)
        return [{"success": True, "model": model, "data": {"purpose": PURPOSE, "business_rules": [RULE]}} for _ in tasks]
    gpu = SimpleNamespace(enabled=False, cpu_fallback_enabled=True, ready=lambda: ready[0],
                          model=model, generate_many=generate_many)
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False)
    services = SimpleNamespace(_battery_context_budget_factor=lambda: 1.0, _generate=forbidden)
    prep = ProjectPreprocessor(cfg, services, SimpleNamespace(workspace_id=lambda _root: "workspace"),
        scheduler, None, RepositoryTools(cfg), background_gpu=gpu)
    try:
        prep.enabled = True
        monkeypatch.setattr(prep, "_yield", lambda: False)
        assert prep.register(str(root))["success"]
        prep.deterministic = SimpleNamespace(file_card=lambda *_: {"success": True, "card": {
            "purpose": "Python source", "symbols": ["can_book"], "dependencies": [],
            "side_effects": [], "risks": [], "tests": [], "keywords": ["capacity"]}})
        resolved = prep._root(str(root))
        with closing(prep._connect()) as con, con:
            con.execute("INSERT INTO file_refs(root,path,content_hash,size,generation,card_key,updated_at) VALUES(?,?,?,?,?,?,?)",
                        (resolved, "slot.py", hashlib.sha256(raw).hexdigest(), len(raw), 1, None, 0))
        prep._step_file_card({"root": resolved, "phase": "file_card_enrichment"})
        with closing(prep._connect()) as con:
            claim = con.execute("SELECT status,attempts FROM file_card_enrichment").fetchone()
            row = con.execute("SELECT c.model FROM file_refs f JOIN content_cards c ON c.card_key=f.card_key WHERE f.root=?", (resolved,)).fetchone()
        assert row[0] == "deterministic" and (claim is None or tuple(claim) == ("pending", 0))
        assert not calls
        ready[0] = True
        prep._step_file_card({"root": resolved, "phase": "file_card_enrichment"})
        with closing(prep._connect()) as con:
            claim = con.execute("SELECT status,attempts FROM file_card_enrichment").fetchone()
            row = con.execute("SELECT c.model FROM file_refs f JOIN content_cards c ON c.card_key=f.card_key WHERE f.root=?", (resolved,)).fetchone()
        assert len(calls) == 1 and tuple(claim) == ("complete", 1) and row[0] == model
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
    }, "basalt": {"enabled": True, "models": {alias: {"pack": "fixture.basalt", "alias": "fixture",
                  "executable": "fixture.exe", "python": "fixture.py"}}}}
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
        "basalt": {"enabled": True, "models": {alias: {"pack": "fixture.basalt", "alias": "fixture",
                   "executable": "fixture.exe", "python": "fixture.py"}}}}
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


@pytest.mark.parametrize("source_case", ["partial_tail", "no_complete", "long_only"])
def test_compact_dispatch_uses_only_complete_citable_lines(tmp_path, monkeypatch, source_case):
    root, state = tmp_path / "project", tmp_path / "state"
    root.mkdir()
    if source_case == "partial_tail":
        raw = b"def can_book(limit, used):\n    return used < limit\n# " + b"x" * 600 + b"\n"
        max_chars = len(SOURCE) + len("\n3: # xxxx")
    else:
        raw = b"# " + b"x" * 600 + b"\n"
        max_chars = 40 if source_case == "no_complete" else 1000
    path = root / "slot.py"
    path.write_bytes(raw)
    set_operational_mode(state, "active")
    model = "qwen3.5:4b-q4_K_M"
    cfg = {"server": {"state_dir": str(state)}, "preprocessing": {
        "enabled": False, "model": model, "cascade_enabled": False, "compact_semantic": True,
        "disable_llm_card_synthesis": False, "prefer_deterministic_cards": True,
        "file_card_max_chars": max_chars,
    }}
    calls = []
    def generate_many(tasks, **_kwargs):
        calls.extend(tasks)
        return [{"success": True, "model": model, "data": {
            "purpose": PURPOSE, "business_rules": [RULE]}} for task in tasks]
    gpu = SimpleNamespace(enabled=True, ready=lambda: True, model=model,
                          generate_many=generate_many, cpu_fallback_enabled=False)
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False)
    rag = SimpleNamespace(workspace_id=lambda _root: "workspace")
    baseline = {"purpose": "Python source", "symbols": [], "dependencies": [], "side_effects": [],
                "risks": [], "tests": [], "keywords": []}
    repo = RepositoryTools(cfg)
    prep = ProjectPreprocessor(cfg, SimpleNamespace(_battery_context_budget_factor=lambda: 1.0),
                               rag, scheduler, None, repo, background_gpu=gpu)
    try:
        prep.enabled = True  # Explicit single synthetic step, no worker threads.
        monkeypatch.setattr(prep, "_yield", lambda: False)
        assert prep.register(str(root))["success"]
        prep.deterministic = SimpleNamespace(file_card=lambda *_: {"success": True, "card": baseline})
        resolved = prep._root(str(root))
        initial = repo.file_slice(resolved, "slot.py", 1, 900, max_chars)
        assert initial["truncated"] is (source_case != "long_only")
        with closing(prep._connect()) as con, con:
            con.execute("INSERT INTO file_refs(root,path,content_hash,size,generation,card_key,updated_at) VALUES(?,?,?,?,?,?,?)",
                        (resolved, "slot.py", hashlib.sha256(raw).hexdigest(), len(raw), 1, None, 0))
        prep._step_file_card({"root": resolved, "phase": "file_card_enrichment"})
        with closing(prep._connect()) as con:
            claim = con.execute("SELECT status,last_error,attempts FROM file_card_enrichment").fetchone()
            row = con.execute("SELECT c.model,c.card_json FROM file_refs f JOIN content_cards c ON c.card_key=f.card_key WHERE f.root=?", (resolved,)).fetchone()
        if source_case == "partial_tail":
            assert len(calls) == 1
            request = calls[0]
            assert request["prompt"].endswith("CURRENT SOURCE (authority):\n" + SOURCE)
            assert request["_file_card_source"] == SOURCE
            assert "slice truncated" not in request["prompt"] and "3: #" not in request["prompt"]
            assert "500 raw characters" in request["system"] and "inclusive" in request["system"]
            assert claim["status"] == "complete" and row["model"] == model
            assert json.loads(row["card_json"])["evidence"][0]["quote"] in "\n".join(_compact_source_lines(initial["text"]).values())
        else:
            assert not calls
            assert claim["status"] == "terminal_failure" and claim["last_error"] == "compact_source_no_citable_complete_line"
            assert row["model"] == "deterministic"
            assert prep._pending_stub_cards(resolved) == 0
    finally:
        prep.close()


def test_compact_background_packs_whole_lines_before_final_budget_check(monkeypatch):
    from local_ai_hub import background_gpu
    from local_ai_hub.preprocess_contract import compact_file_card_schema
    monkeypatch.setattr(background_gpu, "_host_memory_admission", lambda: None)
    source = "\n".join(f"{n}: " + "x" * 80 for n in range(1, 200))
    packed = []
    schemas = []
    def apply(_model, payload, **_kwargs):
        packed.append(payload["prompt"])
        schemas.append(payload["format"])
        return payload, SimpleNamespace(prompt_budget_tokens=1)
    worker = SimpleNamespace(config={}, _bg_config={}, model="fixture", runtime=SimpleNamespace(),
                             supports_preprocessing_model=lambda _model: True,
                             _foreground_requested=lambda: False,
                             policy=SimpleNamespace(profile=lambda *a, **k: SimpleNamespace(prompt_budget_tokens=400),
                                                    apply_payload=apply))
    result = background_gpu.IdleGPUWorker._generate_one_admitted(worker, {
        "model": "fixture", "source": "preprocess:file-card", "_compact_semantic": True,
        "_file_card_path": "fixture.py", "_file_card_source": source,
        "prompt": "FILE: fixture.py\n\nCURRENT SOURCE (authority):\n" + source,
        "system": "Cite only whole source lines.",
        "schema": compact_file_card_schema({}),
        "max_tokens": 128,
    }, preprocessing=True)
    assert len(packed) == 1
    excerpt = packed[0].removeprefix("FILE: fixture.py\n\nCURRENT SOURCE (authority):\n")
    lines = excerpt.splitlines()
    assert 0 < len(lines) < len(source.splitlines())
    assert lines == source.splitlines()[:len(lines)]
    assert schemas[0]["properties"]["purpose"]["properties"]["end_line"]["maximum"] == len(lines)
    # The deliberately smaller final policy budget still prevents dispatch.
    assert result["success"] is False


def test_compact_evidence_range_keeps_exact_500_character_limit():
    lines = {1: "x" * 250, 2: "y" * 250}
    intent = {"text": "Synthetic behavior", "start_line": 1, "end_line": 2}
    # The newline counts; a combined 501-character quote cannot be published.
    assert _expand_compact_file_card({"purpose": intent, "business_rules": []}, lines) is None
    lines[2] = "y" * 249
    expanded = _expand_compact_file_card({"purpose": intent, "business_rules": []}, lines)
    assert expanded["evidence"][0]["quote"] == "\n".join(lines.values())
    assert len(expanded["evidence"][0]["quote"]) == 500


@pytest.mark.parametrize("variant", ["wide_keywords", "long_keyword", "long_test_path", "long_ast_symbol"])
def test_full_production_validation_preserves_grounded_claim_when_parser_summary_exceeds_limits(variant):
    from local_ai_hub.file_card_summary import build_file_card
    from local_ai_hub.preprocess_cards import _has_grounded_purpose_claim

    path = "fixture.py"
    symbols = ["increment"]
    dependencies = []
    source = "def increment(value):\n    return value + 1"
    is_test = False
    if variant == "wide_keywords":
        symbols += [f"fixture_metric_{i:02}" for i in range(23)]
        dependencies = [f"fixture_library_{i:02}" for i in range(24)]
        source += "\n" + "\n".join(f"import {name}" for name in dependencies)
        source += "\n" + "\n".join(f"def {name}(value):\n    return value" for name in symbols[1:])
    elif variant == "long_keyword":
        symbols = ["calculate_" + "specialized_" * 8 + "value"]
        source = f"def {symbols[0]}(value):\n    return value + 1"
    elif variant == "long_test_path":
        path = "tests/" + "/".join(["fixture_collection_with_many_descriptive_parts"] * 4) + "/test_increment.py"
        is_test = True
    else:
        symbols = ["calculate_" + "specialized_" * 17 + "value"]
        source = f"def {symbols[0]}(value):\n    return value + 1"

    parser_card = build_file_card(path, "python", is_test, {}, symbols, dependencies, {})["card"]
    parser_card["epistemic_class"] = "deterministic_fact"
    source_lines = _compact_source_lines("\n".join(f"{i}: {line}" for i, line in enumerate(source.splitlines(), 1)))
    claim = {"text": "Increases the supplied number by one", "start_line": 1, "end_line": 2}
    expanded = _expand_compact_file_card({"purpose": claim, "business_rules": []}, source_lines)
    prep = ProjectPreprocessor.__new__(ProjectPreprocessor)
    assert prep._valid_enriched_file_card(expanded)
    grounded = prep._ground_card_data(expanded, path, source, parser_card)
    assert _has_grounded_purpose_claim(grounded, source)
    assert prep._valid_grounded_file_card(grounded)
    assert grounded["purpose"] == claim["text"] and grounded["epistemic_class"] == "llm_draft"
    assert grounded["evidence"][0]["quote"] == "\n".join(source.splitlines()[:2])
    if variant == "long_ast_symbol":
        assert grounded["ast_symbol_chunks"][0]["name"] == symbols[0]
        assert symbols[0] not in grounded["symbols"]
        assert parser_card["symbols"] == symbols
    elif variant == "long_test_path":
        assert grounded["tests"] == [] and parser_card["tests"] == [path]
    elif variant == "long_keyword":
        assert symbols[0] in grounded["symbols"] and grounded["keywords"] == []
    else:
        assert len(grounded["keywords"]) <= 32
        assert all(value in parser_card["keywords"] for value in grounded["keywords"])


def test_grounded_card_bounds_legacy_parser_arrays_without_mutating_underlying_facts():
    from local_ai_hub.preprocess_cards import _has_grounded_purpose_claim

    source = "def increment(value):\n    return value + 1"
    expanded = _expand_compact_file_card({"purpose": {"text": "Adds one to the input number", "start_line": 1, "end_line": 2},
                                          "business_rules": []}, _compact_source_lines("1: def increment(value):\n2:     return value + 1"))
    legacy = {"epistemic_class": "deterministic_fact", "keywords": ["Alpha", "alpha", "same same same same"] + [f"key_{i:02}" for i in range(40)]}
    prep = ProjectPreprocessor.__new__(ProjectPreprocessor)
    assert prep._valid_enriched_file_card(expanded)
    grounded = prep._ground_card_data(expanded, "fixture.py", source, legacy)
    assert prep._valid_grounded_file_card(grounded) and _has_grounded_purpose_claim(grounded, source)
    assert grounded["keywords"] == ["Alpha"] + [f"key_{i:02}" for i in range(31)]
    assert len(legacy["keywords"]) == 43



def test_optional_compact_indexed_neighborhood_keeps_exact_source_and_budget(monkeypatch):
    from local_ai_hub.background_gpu import _fit_optional_compact_neighborhood
    from local_ai_hub.budget import estimate_tokens, fit_text
    from local_ai_hub.preprocess_contract import compact_file_card_schema
    from local_ai_hub import request_budget

    marker = "\n\nCURRENT SOURCE (authority):\n"
    original = "FILE: fixture.py" + marker + SOURCE
    prepared = fit_text(original, 4096)
    hint = "Indexed relative import: fixture/storage.py\nUnverified draft summary."
    task = {"_file_card_path": "fixture.py", "_file_card_source": SOURCE,
            "_file_card_neighborhood_hint": hint}
    schema = compact_file_card_schema({})
    monkeypatch.setattr(request_budget, "current_execution_budget", lambda: SimpleNamespace(
        snapshot=lambda: {"limits": {"max_input_tokens_per_call": 100000, "max_input_tokens": 100000},
                          "usage": {"input_tokens": 0}}))
    def fit(budget=4096, excerpt=False, item=task, source=prepared):
        return _fit_optional_compact_neighborhood(item, source, source_excerpt=excerpt,
                                                 prompt_budget=budget, system="Cite source.", schema=schema,
                                                 fixed_input_tokens=estimate_tokens("Cite source."))
    packed, receipt = fit()
    assert receipt["included"] is True and receipt["added_estimated_tokens"] > 0
    assert packed.text.split(marker, 1)[1] == SOURCE
    assert json.dumps(hint, ensure_ascii=False) in packed.text
    for budget, excerpt, expected in ((prepared.estimated_tokens + 1, False, "context_budget"),
                                       (4096, True, "source_excerpt")):
        result, info = fit(budget, excerpt)
        assert result == prepared and info == {"included": False, "reason": expected, "added_estimated_tokens": 0}
    result, info = fit(item={**task, "_file_card_neighborhood_hint": "x" * 801})
    assert result == prepared and info["reason"] == "invalid_hint"
    result, info = fit(source=fit_text(original + "\nextra", 4096))
    assert info["reason"] == "noncanonical_source"
    monkeypatch.setattr(request_budget, "current_execution_budget", lambda: None)
    result, info = fit()
    assert result == prepared and info["reason"] == "execution_budget"
