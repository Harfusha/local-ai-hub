from __future__ import annotations


def test_semantic_request_keeps_one_local_explorer_even_with_strong_evidence():
    from local_ai_hub.planner import AdaptivePlanner

    planner = AdaptivePlanner({"execution_planner": {"direct_confidence": 0.90}})
    plan = planner.plan(
        {"task_type": "reasoning", "complexity": "fast", "complexity_score": 0, "semantic_required": True},
        risk=0,
        graph={"confidence": 0.99},
        evidence_count=0,
        mode="adaptive",
    )

    assert plan["explorer"] is True
    assert plan["worker"] is False
    assert plan["critic"] is False
    assert plan["reason"] == "bounded-semantic-pass"


def test_fast_mode_still_runs_local_explorer_for_semantic_request():
    from local_ai_hub.planner import AdaptivePlanner

    planner = AdaptivePlanner({"execution_planner": {}})
    plan = planner.plan(
        {"task_type": "general", "complexity": "fast", "complexity_score": 0, "semantic_required": True},
        risk=0,
        graph={"confidence": 0.99},
        evidence_count=0,
        mode="fast",
    )

    assert plan["explorer"] is True
    assert plan["worker"] is False
    assert plan["reason"] == "bounded-semantic-pass"

def test_heavy_semantic_request_does_not_get_downgraded_to_explorer():
    from local_ai_hub.planner import AdaptivePlanner

    plan = AdaptivePlanner({}).plan(
        {"task_type": "reasoning", "complexity": "heavy", "complexity_score": 8, "semantic_required": True},
        risk=2, graph={"confidence": 0.99}, evidence_count=20, mode="fast",
    )
    assert plan["worker"] is True
    assert plan["explorer"] is False
    assert plan["reason"] == "direct-qualified-heavy"


def test_quality_mode_preserves_complete_exact_zero_inference():
    from local_ai_hub.planner import AdaptivePlanner

    plan = AdaptivePlanner({"execution_planner": {"direct_confidence": 0.90}}).plan(
        {"task_type": "code", "complexity": "fast", "complexity_score": 0, "semantic_required": False, "exact_complete": True},
        risk=0, graph={"confidence": 0.99}, evidence_count=20, mode="quality",
    )
    assert (plan["explorer"], plan["worker"], plan["critic"]) == (False, False, False)
    assert plan["reason"] == "exact-requested-output-satisfied"


def test_quality_bounded_semantics_not_three_passes():
    from local_ai_hub.planner import AdaptivePlanner

    plan = AdaptivePlanner({}).plan(
        {"task_type": "reasoning", "complexity": "fast", "complexity_score": 0, "semantic_required": True},
        risk=0, graph={"confidence": 0.9}, evidence_count=0, mode="quality",
    )
    assert (plan["explorer"], plan["worker"], plan["critic"]) == (True, False, False)

def test_quality_mode_does_not_infer_completion_from_confidence():
    from local_ai_hub.planner import AdaptivePlanner

    plan = AdaptivePlanner({}).plan(
        {"task_type": "code", "complexity": "fast", "complexity_score": 0, "semantic_required": False},
        risk=0, graph={"confidence": 1.0}, evidence_count=60, mode="quality",
    )
    assert any(plan[step] for step in ("explorer", "worker", "critic"))
    assert plan["reason"] != "exact-requested-output-satisfied"
    assert plan["reason"] != "quality-exact"


def test_quality_mode_handles_missing_route_without_claiming_exact_completion():
    from local_ai_hub.planner import AdaptivePlanner

    plan = AdaptivePlanner({}).plan(None, risk=0, graph=None, evidence_count=0, mode="quality")

    assert plan["explorer"] is True
    assert plan["reason"] == "quality-bounded"
