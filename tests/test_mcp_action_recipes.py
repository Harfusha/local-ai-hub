from itertools import product

from local_ai_hub.generator import _common_mcp_call_examples


class Capabilities:
    def __init__(self, repo, artifact):
        self.repo = repo
        self.artifact = artifact

    def supported_repo_actions(self):
        return self.repo

    def supported_artifact_actions(self):
        return self.artifact


def test_examples_use_action_specific_argument_names():
    text = _common_mcp_call_examples(Capabilities(
        ["search", "structural_search", "git_diff", "batch_replace", "source"],
        ["source", "slice"],
    ))
    assert 'search_mode="lexical", limit=3' in text
    assert 'query="fn:parse_config", max_results=10' in text
    assert 'git_diff", root="<absolute-root>", path="src/file.py"' in text
    assert 'edits=[{"path":"src/file.py","old":"before","new":"after"}]' in text
    assert 'source", root="<absolute-root>", path="src/file.py", line_start=1, line_end=20' in text
    assert 'slice", artifact_id="<returned-id>", offset=0, max_chars=4000' in text


def test_examples_follow_available_actions_without_duplicate_source_route():
    repo_actions = ("search", "structural_search", "git_diff", "batch_replace", "source")
    artifact_actions = ("source", "slice")
    for enabled in product((False, True), repeat=7):
        repo = {a for a, available in zip(repo_actions, enabled[:5]) if available}
        artifact = {a for a, available in zip(artifact_actions, enabled[5:]) if available}
        text = _common_mcp_call_examples(Capabilities(repo, artifact))
        for action in repo_actions[:-1]:
            assert (f'local_ai_repo(action="{action}"' in text) == (action in repo)
        assert ('local_ai_artifact(action="source"' in text) == ("source" in artifact)
        assert ('local_ai_repo(action="source"' in text) == ("source" in repo and "source" not in artifact)
        assert ('local_ai_artifact(action="slice"' in text) == ("slice" in artifact)
        assert bool(text) == bool(repo or artifact)


def test_rendered_examples_validate_against_action_registry():
    import ast
    from jsonschema import Draft202012Validator
    from local_ai_hub.features import FeatureSet
    from local_ai_hub.generator import generate_global_policy, generate_skill_markdown
    from local_ai_hub.operation_contracts import operation_tool_input_schema

    cfg = {"hardware": {"profile": "high"}, "features": {"batch_replacement": True}}
    fs = FeatureSet.from_config(cfg)
    examples = _common_mcp_call_examples(fs)
    assert examples
    for line in examples.splitlines()[1:]:
        call = ast.parse(line.split("`")[1], mode="eval").body
        args = {kw.arg: ast.literal_eval(kw.value) for kw in call.keywords}
        if "root" in args:
            args["root"] = "/repo"
        for compact in (False, True):
            schema = operation_tool_input_schema(call.func.id, fs, compact=compact)
            Draft202012Validator(schema).validate(args)
    for render in (generate_skill_markdown, generate_global_policy):
        assert examples in render(cfg)


def test_start_hook_routes_available_actions_without_hub_or_transcript(tmp_path, monkeypatch):
    from local_ai_hub.features import FeatureSet
    from local_ai_hub.repo_plan.host_hooks import handle_host_event

    def load_config(**kwargs):
        assert kwargs == {"probe_hardware": False, "include_capability_evidence": False}
        return {"hardware": {"profile": "high"}}

    monkeypatch.setattr("local_ai_hub.config.load_config", load_config)
    monkeypatch.setattr(FeatureSet, "supported_repo_actions", lambda self: ["search", "batch_replace"])
    monkeypatch.setattr(FeatureSet, "supported_artifact_actions", lambda self: ["source"])
    monkeypatch.setattr(FeatureSet, "supported_coord_actions", lambda self: ["laya_decision"])
    for host in ("codex", "claude"):
        for event in ("SessionStart", "SubagentStart"):
            output = handle_host_event(tmp_path, host, {
                "hook_event_name": event, "session_id": "synthetic", "cwd": str(tmp_path),
                "agent_transcript_path": str(tmp_path / "private.jsonl"),
            })["hookSpecificOutput"]["additionalContext"]
            assert "local_ai_repo/search(root,query,limit)" in output
            assert "local_ai_artifact/source(root,path,line_start,line_end)" in output
            assert "local_ai_repo/batch_replace(root,edits[path,old,new])" in output
            assert "Laya: ready, typed advice only." in output
            assert "private.jsonl" not in output
            assert len(output) <= 512
    assert not (tmp_path / ".local-ai-hub").exists()


def test_start_hook_fails_open_when_capability_discovery_unavailable(monkeypatch):
    from local_ai_hub.repo_plan.host_hooks import _host_context_guidance

    def unavailable(**kwargs):
        raise ValueError("synthetic configuration failure")

    monkeypatch.setattr("local_ai_hub.config.load_config", unavailable)
    text = _host_context_guidance()
    assert "Host rules/permissions and live schema govern." in text
    assert "Never repeat uncertain writes." in text
    assert "local_ai_repo/" not in text
    assert "Laya" not in text


def test_generated_provider_text_has_no_unavailable_or_compound_action_examples():
    import random
    import re
    from local_ai_hub.features import FeatureSet
    from local_ai_hub.generator import (
        generate_antigravity_instructions, generate_global_policy,
        generate_skill_markdown, generate_skill_references,
    )
    from local_ai_hub.operation_contracts import operation_actions, operation_enabled

    flags = ("repo", "agent_os", "coordination", "tasks", "local_models", "rag", "artifacts",
             "preprocessing", "code_intelligence", "semantic", "vision", "batch_replacement",
             "work_orchestrator", "local_semantic_analysis", "bounded_local_work", "commands", "laya", "automation")
    rng = random.Random(44)
    configs = [{}, {"features": dict.fromkeys(flags, False)}]
    configs += [{"features": {name: False}} for name in flags]
    configs += [{"features": {name: bool(rng.getrandbits(1)) for name in flags}} for _ in range(50)]
    literal = re.compile(r'\b(local_ai_(?:repo|artifact|task|coord|work|rag))\s*\(\s*action\s*=\s*["\']([^"\']+)')
    compound = re.compile(r'local_ai_(?:repo|task|coord|artifact|work|rag)\s*\(\s*action\s*=\s*[^\n)]*\|')
    for cfg in configs:
        features = FeatureSet.from_config(cfg)
        texts = {"skill": generate_skill_markdown(cfg), "global": generate_global_policy(cfg),
                 "antigravity": generate_antigravity_instructions(cfg), **generate_skill_references(cfg)}
        for name, body in texts.items():
            assert not compound.search(body), (cfg, name)
            for tool, action in set(literal.findall(body)):
                assert operation_enabled(features, tool), (cfg, name, tool, action)
                assert action in operation_actions(tool, features), (cfg, name, tool, action)


def test_cheap_only_profile_does_not_promote_model_benchmarks_or_ai_diff_review():
    from local_ai_hub.features import FeatureSet
    from local_ai_hub.generator import generate_skill_markdown, generate_mcp_tool_schemas

    cfg = {"features": {"local_models": False, "tasks": True}}
    fs = FeatureSet.from_config(cfg)
    assert "benchmark" not in fs.supported_task_actions()
    assert "hardware_benchmark" not in fs.supported_task_actions()
    skill = generate_skill_markdown(cfg)
    assert "runs the configured model suite" not in skill
    assert "hardware_benchmark` accepts" not in skill
    if "review_diff" in fs.supported_repo_actions():
        repo = generate_mcp_tool_schemas(cfg)["local_ai_repo"]
        assert "mode=ast" in repo["description"]


def test_explicit_ast_review_is_cheap_without_enabling_model_review_or_new_job():
    from local_ai_hub.mcp_server import _classify_mcp_operation
    from local_ai_hub.http_server import HTTP_MODE_ACTION_POST_PATHS, _http_mode_policy
    from local_ai_hub.operational_mode import OperationalModeSnapshot, operational_mode_gate_error

    assert "/api/review/diff" in HTTP_MODE_ACTION_POST_PATHS
    assert _http_mode_policy("POST", "/api/review/diff", {"mode": "ast"}) == "gaming_read"
    assert _http_mode_policy("POST", "/api/review/diff", {"mode": "ast", "delivery": "sync"}) == "gaming_read"
    assert _http_mode_policy("POST", "/api/review/diff", {"mode": "ast", "delivery": "async"}) == "blocked"
    assert _http_mode_policy("POST", "/api/review/diff", {"mode": "llm"}) == "blocked"
    assert _http_mode_policy("POST", "/api/review/diff", {"instructions": "ast"}) == "blocked"
    for mode in ("gaming", "preprocessing"):
        snapshot = OperationalModeSnapshot(mode, 1, None)
        action, heavy = _classify_mcp_operation("local_ai_repo", {"action": "review_diff", "mode": "ast"})
        assert not heavy and operational_mode_gate_error(snapshot, action, requires_heavy_work=heavy) is None
        action, heavy = _classify_mcp_operation("local_ai_repo", {"action": "review_diff", "mode": "llm"})
        assert heavy and operational_mode_gate_error(snapshot, action, requires_heavy_work=heavy)
