"""Invalid post-dispatch output must not authorize replay of a mutation."""
import asyncio
import hashlib
import json

import pytest

from local_ai_hub.config import load_config
from local_ai_hub.deterministic import DeterministicEngine
from local_ai_hub.operation_contracts import validate_operation_output
from local_ai_hub.repo_tools import RepositoryTools


def _wire_call(server, tool, args):
    result = asyncio.run(server.mcp.call_tool(tool, args))
    assert isinstance(result, tuple) and len(result) == 2
    text, structured = result
    assert len(text) == 1
    assert json.loads(text[0].text) == structured
    return structured


@pytest.fixture
def prepared(tmp_path, monkeypatch):
    cfg_path = tmp_path / "config.toml"
    root = tmp_path / "fixture-repo"
    root.mkdir()
    target = root / "fixture.py"
    target.write_text("value = 1\n", encoding="utf-8")
    cfg_path.write_text('[local_ai_hub]\nconfig_schema_version=1\n[server]\nstate_dir='
        + json.dumps(str(tmp_path / "state"))
        + '\n[hardware]\nprofile="cpu"\nauto_tune=false\n[features]\nbatch_replacement=true\n'
          '[security]\nallowed_roots=' + json.dumps([str(root)]) + '\n[telemetry]\nmode="off"\n',
          encoding="utf-8")
    cfg = load_config(cfg_path, probe_hardware=False, include_capability_evidence=False)
    from local_ai_hub import mcp_server
    from local_ai_hub.features import FeatureSet
    from local_ai_hub.operational_mode import set_operational_mode
    set_operational_mode(cfg["server"]["state_dir"], "active")
    monkeypatch.setattr(mcp_server, "CFG", cfg)
    monkeypatch.setattr(mcp_server, "FEATURES", FeatureSet(cfg))
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda _event: None)
    repo = RepositoryTools(cfg)
    engine = DeterministicEngine(cfg, repo)
    try:
        yield mcp_server, root, target, repo, engine
    finally:
        engine.close()


def _edit_args(root, target, *, budget=1024):
    return {"action": "batch_replace", "root": str(root),
            "edits": [{"path":"fixture.py", "old":"value = 1", "new":"value = 2",
                       "expected_sha256":hashlib.sha256(target.read_bytes()).hexdigest()}],
            "dry_run": False, "max_response_tokens": budget}


def _commit(engine, root, args, *, malformed):
    receipt = engine.batch_replace(str(root), args["edits"], dry_run=args["dry_run"])
    assert receipt["success"] is True and receipt["applied"] is True
    receipt["request_id"] = "req_synthetic_committed"
    if malformed:
        receipt["terminal"]="not-boolean"
        assert validate_operation_output("local_ai_repo","batch_replace",receipt)
    return receipt


@pytest.mark.parametrize("outer_wire_only", [False, True])
@pytest.mark.parametrize("budget", [512, 1024])
def test_mutation_applied_then_malformed_receipt_never_allows_replay(prepared, monkeypatch, outer_wire_only, budget):
    server, root, target, _, engine = prepared
    args = _edit_args(root, target, budget=budget)
    calls = []
    def backend(_path, payload, **_kwargs):
        calls.append(_path)
        assert _path == "/api/code/batch_replace"
        return _commit(engine, root, payload, malformed=True)

    monkeypatch.setattr(server.CLIENT, "post", backend)
    if outer_wire_only:
        # Exercise the final SDK wire fence independently when a registered
        # handler returns a malformed receipt without instrumentation.
        tool = server.mcp._tool_manager.get_tool("local_ai_repo")
        cls = type(tool)
        original = cls.run
        async def unwrapped(self, arguments, *a, **kw):
            if self is tool:
                return backend("/api/code/batch_replace", arguments)
            return await original(self, arguments, *a, **kw)
        monkeypatch.setattr(cls, "run", unwrapped)
    response = _wire_call(server, "local_ai_repo", args)
    assert target.read_text() == "value = 2\n"  # Actual synthetic mutation committed.
    assert calls == ["/api/code/batch_replace"]
    assert response["success"] is False
    assert response["status_code"] == 500
    assert "output contract failed" in response["error"]
    assert response.get("request_id") == "req_synthetic_committed"
    assert "not-boolean" not in json.dumps(response)
    print("observed",outer_wire_only,{k:response.get(k) for k in ("terminal","retryable","outcome_unknown","do_not_retry","next_action","operation_not_started")})
    assert response.get("outcome_unknown") is True
    assert response.get("do_not_retry") is True
    assert response.get("next_action") == "inspect_operation_state_before_retry"
    assert response.get("operation_not_started") is not True


def test_valid_mutation_and_malformed_read_preserve_distinct_contracts(prepared, monkeypatch):
    server, root, target, repo, engine = prepared
    calls=[]
    def backend(path, payload, **_kwargs):
        calls.append(path)
        if path=="/api/code/batch_replace":
            return _commit(engine,root,payload,malformed=False)
        assert path=="/api/repo/map"
        return {**repo.repo_map(str(root)),"terminal":"not-boolean","request_id":"req_read"}
    monkeypatch.setattr(server.CLIENT, "post", backend)
    invalid = _wire_call(server,"local_ai_repo", {"action":"batch_replace", "root":str(root)})
    assert invalid["success"] is False and invalid["status_code"] == 400
    assert not calls and target.read_text()=="value = 1\n"
    valid = _wire_call(server,"local_ai_repo",_edit_args(root,target))
    assert valid["success"] is True and target.read_text()=="value = 2\n"
    assert valid.get("outcome_unknown") is not True
    bad_read = _wire_call(server,"local_ai_repo", {"action":"map", "root":str(root)})
    assert bad_read["success"] is False and bad_read["status_code"]==500
    assert "output contract failed" in bad_read["error"]
    assert bad_read.get("outcome_unknown") is not True
    assert bad_read.get("do_not_retry") is not True
    assert calls==["/api/code/batch_replace","/api/repo/map"]


def test_mutation_below_response_floor_is_known_not_started(prepared, monkeypatch):
    server, root, target, _, _ = prepared
    calls=[]
    monkeypatch.setattr(server.CLIENT, "post", lambda *_a, **_kw: calls.append("unexpected"))
    _, response = asyncio.run(server.mcp.call_tool(
        "local_ai_repo", _edit_args(root, target, budget=128),
    ))
    assert response["success"] is False
    assert response["operation_not_started"] is True
    assert response["mutation_applied"] is False
    assert response.get("outcome_unknown") is not True
    assert not calls and target.read_text()=="value = 1\n"


def test_output_failure_classifier_uses_canonical_action_side_effects():
    from local_ai_hub.operation_contracts import operation_output_contract_failure
    index = operation_output_contract_failure("local_ai_repo", "code_index", "fixture")
    assert index["status_code"] == 502 and index["failure_kind"] == "output_contract_violation"
    assert "outcome_unknown" not in index and "do_not_retry" not in index
    task = operation_output_contract_failure("local_ai_coord", "task_create", "fixture")
    assert task["status_code"] == 500 and task["outcome_unknown"] is True
    assert task["do_not_retry"] is True and task["next_action"] == "inspect_operation_state_before_retry"
