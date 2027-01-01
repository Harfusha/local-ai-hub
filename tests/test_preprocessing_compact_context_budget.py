"""Bounded preprocessing cache must deliver complete query-ranked JSON evidence."""

import copy
from contextlib import nullcontext
import inspect
import json
import sqlite3
import threading
from types import SimpleNamespace

from local_ai_hub.preprocess import ProjectPreprocessor, PREPROCESS_ANALYZER_VERSION
from local_ai_hub.tool_agent import ToolAwareLocalAgent

ROOT = "fixture-root"
QUERY = "needle"
KEYS = ("project", "modules", "files", "capsules")


def _preprocessor(*, large=False, cold=False):
    from local_ai_hub import preprocess
    opens = []
    pre = ProjectPreprocessor.__new__(ProjectPreprocessor)
    pre.cfg = {"lookup_file_cards": 5}
    pre._root = lambda value: value
    pre.context_revision = lambda *_a, **_kw: "fixture-revision"
    pre._lookup_cache = {}
    pre._lookup_cache_lock = threading.Lock()
    pre._lookup_cache_ttl = 100
    pre.repo_tools = SimpleNamespace(_terms=lambda text: text.casefold().split())
    pre.touch_if_registered = lambda *_a: None

    def connection(*, deadline):
        con = sqlite3.connect(":memory:")
        con.row_factory = sqlite3.Row
        opens.append(con)
        con.executescript("""
            CREATE TABLE project_cards(root TEXT, card_json TEXT, revision_hash TEXT);
            CREATE TABLE module_cards(root TEXT, module TEXT, card_json TEXT);
            CREATE TABLE file_refs(root TEXT, path TEXT, content_hash TEXT, card_key TEXT,
                                   last_accessed_at REAL, updated_at REAL);
            CREATE TABLE content_cards(card_key TEXT, card_json TEXT, model TEXT, analyzer_version TEXT);
            CREATE TABLE task_capsules(root TEXT, query TEXT, capsule_json TEXT, updated_at REAL);
        """)
        if not cold:
            project = {"purpose": "A broad fixture" + (" č" * 2800 if large else ""),
                       "epistemic_class": "llm_draft"}
            con.execute("INSERT INTO project_cards VALUES(?,?,?)",
                        (ROOT, json.dumps(project), "project-rev"))
            rows = [
                ("src/needle-a.py", {"purpose": "needle" + (" x" * 2000 if large else ""),
                                    "epistemic_class": "llm_draft"}),
                ("src/needle-b.py", {"purpose": 'Returns "č"\\n and a backslash \\', "epistemic_class": "llm_draft",
                                    "evidence": [{"quote": "return 2", "value": "Returns two"}]}),
                ("src/other.py", {"purpose": "needle related", "epistemic_class": "deterministic_fact"}),
            ]
            for n, (path, card) in enumerate(rows):
                key = f"card-{n}"
                con.execute("INSERT INTO content_cards VALUES(?,?,?,?)",
                            (key, json.dumps(card), "fixture-model", PREPROCESS_ANALYZER_VERSION))
                con.execute("INSERT INTO file_refs VALUES(?,?,?,?,?,?)",
                            (ROOT, path, f"source-{n}", key, 1, 1))
            con.execute("INSERT INTO module_cards VALUES(?,?,?)",
                        (ROOT, "needle-module", json.dumps({"purpose": "module", "epistemic_class": "llm_draft"})))
            con.execute("INSERT INTO task_capsules VALUES(?,?,?,?)",
                        (ROOT, QUERY, json.dumps({"purpose": "capsule", "epistemic_class": "llm_draft"}), 1))
        con.commit()
        return con
    pre._read_connection = connection
    return pre, opens


def _payload(pre):
    found = pre.lookup(ROOT, QUERY, limit=5)
    return {key: found[key] for key in KEYS}


def _closed(con):
    try:
        con.execute("SELECT 1")
    except sqlite3.ProgrammingError:
        return True
    return False


def test_compact_context_preserves_exact_small_json_and_cold_behavior():
    from local_ai_hub import preprocess
    pre, opens = _preprocessor()
    full = _payload(pre)
    expected = preprocess.json_dumps(full, ensure_ascii=False, separators=(",", ":"))
    assert pre.compact_context(ROOT, QUERY, max_chars=4096) == expected
    assert len(opens) == 1 and _closed(opens[0])
    cold, cold_opens = _preprocessor(cold=True)
    assert cold.compact_context(ROOT, QUERY, max_chars=2800) == ""
    assert len(cold_opens) == 1 and _closed(cold_opens[0])


def test_compact_context_keeps_whole_ranked_cards_and_explicit_omissions():
    pre, opens = _preprocessor(large=True)
    full = _payload(pre)
    assert [row["path"] for row in full["files"]] == ["src/needle-a.py", "src/needle-b.py", "src/other.py"]
    for cap in (2800, 512, 256, 1):
        raw = pre.compact_context(ROOT, QUERY, cap)
        assert len(raw) <= max(256, cap)
        value = json.loads(raw)
        assert set(value) == {*KEYS, "omitted_cards"}
        assert value["project"] in ({}, full["project"])
        for key in ("files", "modules", "capsules"):
            indexes = [full[key].index(row) for row in value[key]]
            assert indexes == sorted(set(indexes))
            assert value["omitted_cards"][key] == len(full[key]) - len(value[key])
        assert value["omitted_cards"]["project"] == int(value["project"] != full["project"])
    raw = pre.compact_context(ROOT, QUERY, 2800)
    value = json.loads(raw)
    assert value["files"] == full["files"][1:]
    assert value["modules"] == full["modules"] and value["capsules"] == full["capsules"]
    assert value["omitted_cards"] == {"project": 1, "files": 1, "modules": 0, "capsules": 0}
    assert pre.compact_context(ROOT, QUERY, 2800) == raw
    assert _payload(pre) == full
    assert len(opens) == 1 and _closed(opens[0])


def test_tool_agent_receives_complete_preprocessed_json_and_one_model_call(monkeypatch):
    import local_ai_hub.tool_agent as module

    pre, opens = _preprocessor(large=True)
    requests = []
    def request(endpoint, payload, **_kwargs):
        assert endpoint == "/api/chat"
        requests.append(copy.deepcopy(payload))
        return {"done": True, "message": {"content": "Fixture response."}, "eval_count": 1}

    for name in ("current_deadline", "current_execution_budget", "observer",
                 "inference_attempt_callback", "resource_device_for_model"):
        monkeypatch.setattr(module, name, lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "generation_boundary", lambda *_args, **_kwargs: nullcontext())
    monkeypatch.setattr(module, "_native_tool_format_unavailable", lambda *_args: False)

    agent = ToolAwareLocalAgent.__new__(ToolAwareLocalAgent)
    agent.config = {}
    agent.enabled = True
    agent.bootstrap_deterministic_tools = False
    agent.auto_register_project = False
    agent.max_steps = 2
    agent.max_calls = 6
    agent.pre_context_chars = 2800
    agent.max_tool_chars = 3000
    agent.runs = agent.tool_calls = agent.cache_hits = agent.failures = 0
    agent.external_tools = None
    agent._record_model_response = lambda *_args: None
    agent.preprocessor = pre
    agent.rag = SimpleNamespace(workspace_id=lambda value: value)
    agent.services = SimpleNamespace(
        config={}, repo_tools=SimpleNamespace(_root=lambda value: value),
        scheduler=SimpleNamespace(submit=lambda *_args, execute, **_kwargs: execute()),
        runtime=SimpleNamespace(request_interruptible=request),
        _battery_context_budget_factor=lambda: 1.0, _available_vram_mb=lambda: None,
    )
    agent.model_policy = SimpleNamespace(
        resolve_task_strategy=lambda *_args, **_kwargs: "fast",
        apply_payload=lambda _model, payload, **_kwargs: (payload, None),
    )
    result = inspect.unwrap(ToolAwareLocalAgent.run)(
        agent, "fixture-model", "explorer", QUERY, ROOT, 128, 5,
        cancel_event=threading.Event(), tool_capability_observation=True,
    )
    assert result["success"] is True and len(requests) == 1
    assert len(opens) == 1 and _closed(opens[0])
    user = requests[0]["messages"][1]["content"]
    context = user.split("PREPROCESSED CACHE:\n", 1)[1]
    value, end = json.JSONDecoder().raw_decode(context)
    assert end <= 2800
    assert [row["path"] for row in value["files"]] == ["src/needle-b.py", "src/other.py"]
    assert value["omitted_cards"]["project"] == 1
    assert value["omitted_cards"]["files"] == 1
