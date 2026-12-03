from local_ai_hub.pipeline import LocalAgentPipeline
from types import SimpleNamespace














def test_repo_worker_uses_basic_qwen_for_ordinary_adaptive_tasks():
    route = {"complexity": "fast", "complexity_score": 1}
    assert LocalAgentPipeline._select_worker_model(route, "adaptive", 0, 4, "qwen2.5-coder:1.5b", "qwen2.5-coder:3b") == "qwen2.5-coder:1.5b"


def test_repo_worker_escalates_smart_for_explicit_quality_or_risk():
    fast = {"complexity": "fast", "complexity_score": 1}
    heavy = {"complexity": "heavy", "complexity_score": 3}
    assert LocalAgentPipeline._select_worker_model(fast, "quality", 0, 4, "fast", "smart") == "smart"
    assert LocalAgentPipeline._select_worker_model(heavy, "adaptive", 0, 4, "fast", "smart") == "smart"
    assert LocalAgentPipeline._select_worker_model(fast, "adaptive", 4, 4, "fast", "smart") == "smart"


def test_repo_critic_keeps_ordinary_review_on_basic_qwen():
    review = {"complexity": "fast", "complexity_score": 1}
    assert LocalAgentPipeline._select_worker_model(review, "adaptive", 1, 4, "qwen2.5-coder:1.5b", "qwen2.5-coder:3b") == "qwen2.5-coder:1.5b"


def test_pipeline_initialization_has_max_final_chars(tmp_path):
    cfg = {
        "server": {"state_dir": str(tmp_path)},
        "local_pipeline": {"max_final_chars": 2500},
        "token_saving": {"max_inline_chars": 1800},
    }
    p = LocalAgentPipeline(cfg, None, None)
    assert p.max_final_chars == 2500

    cfg_fallback = {
        "server": {"state_dir": str(tmp_path)},
        "token_saving": {"max_inline_chars": 1800},
    }
    p2 = LocalAgentPipeline(cfg_fallback, None, None)
    assert p2.max_final_chars == 1800


def test_solve_repo_keeps_deterministic_answer_but_blocks_model_and_tool_routes(tmp_path):
    tool_calls = []
    deterministic = {"success": True, "direct_answer": True, "confidence": 0.99,
                     "root": str(tmp_path), "evidence": []}
    services = SimpleNamespace(
        config={},
        router=SimpleNamespace(classify=lambda *_args: {"semantic_required": False}),
        deterministic=SimpleNamespace(render_answer=lambda _result: "deterministic answer"),
        deterministic_query=lambda *_args: deterministic,
    )
    pipeline = object.__new__(LocalAgentPipeline)
    pipeline.services = services
    pipeline.enabled = True
    pipeline.default_mode = "adaptive"
    pipeline.tool_agent = SimpleNamespace(run=lambda *args, **kwargs: tool_calls.append((args, kwargs)))
    pipeline.runs = 0
    result = pipeline.solve_repo({"root": str(tmp_path), "task": "show exact facts"})
    assert result["success"] is True
    assert result["text"] == "deterministic answer"

    services.deterministic_query = lambda *_args: {"success": False, "confidence": 0.0}
    result = pipeline.solve_repo({"root": str(tmp_path), "task": "analyze behavior"})
    assert result["success"] is False
    assert result["error_code"] == "backend_digest_pin_unavailable"
    assert result["request_sent"] is False
    assert tool_calls == []

