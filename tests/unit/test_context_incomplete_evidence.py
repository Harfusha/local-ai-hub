from types import SimpleNamespace

import pytest

from local_ai_hub.services import LocalAIServices


class Guard:
    def structured_evidence(self, evidence, *, limit):
        return list(evidence[:limit])

    def postprocess_model_claims(self, *_args):
        pytest.fail("incomplete model output must not become evidence")


@pytest.mark.parametrize("flag", [
    "output_truncated", "outcome_unknown", "partial", "timed_out",
])
@pytest.mark.parametrize("operation", ["relevance", "critic"])
def test_incomplete_context_models_are_not_promoted(flag, operation):
    service = LocalAIServices.__new__(LocalAIServices)
    service.consistency_guard = Guard()
    service.config = {"models": {
        "context_relevance_model": "local", "semantic_critic_model": "local",
    }}
    payload = '{"claims":[],"findings":[],"selected_evidence_ids":[]}'
    service._generate = lambda *_a, **_kw: {"success": True, "text": payload, flag: True}
    service._repo_cached = lambda _op, _root, _params, compute: compute()
    request = SimpleNamespace(
        root="C:/synthetic", task_id="task", session_id="session", phase="review",
        preload_profile="default", focus=(), changed_paths=(), query="review", token_budget=512,
    )
    evidence = (
        {"evidence_id": "a", "path": "a.py", "text": "first"},
        {"evidence_id": "b", "path": "b.py", "text": "second"},
    )
    if operation == "relevance":
        result = service._adaptive_relevance(request, evidence, "rev", "memory")
    else:
        result = service._semantic_critic(request, evidence, "rev")
    assert result["success"] is False
    assert not result["warnings"]
