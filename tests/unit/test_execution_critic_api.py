from types import SimpleNamespace

from local_ai_hub.http_post_agent_state import build_execution_critic_review


def test_critic_review_keeps_only_critic_findings_and_unverified_identity():
    class Services:
        config = {"models": {"semantic_critic_model": "qwen3.5:9b-nvfp4"}}

        def adaptive_context_pack(self, request, *, mode):
            assert request.root == "C:/repo"
            assert request.task_id == "task-1"
            assert request.session_id == "session-1"
            assert request.phase == "review"
            assert "goal=Check API correctness" in request.query
            assert "untrusted_agent_checkpoint=review/inspect API" in request.query
            assert "checkpoint_blockers=route missing" in request.query
            assert "server_completion=False" in request.query
            assert "coverage=0/1" in request.query
            assert "unsatisfied=verify API contract" in request.query
            assert mode == "adaptive"
            return {
                "success": True,
                "retrieval": {"backend_states": {"semantic_critic": "used"}},
                "model_warnings": [
                    {"code": "semantic_critic_finding", "text": "API mismatch", "criterion": "verify API contract",
                     "evidence_ids": ["ev-1"], "paths": ["src/api.py"], "source": "semantic_critic"},
                    {"code": "adaptive_relevance", "text": "not a critic finding",
                     "evidence_ids": ["ev-2"], "paths": ["src/client.py"]},
                ],
            }

    task = SimpleNamespace(
        task_id="task-1", context=SimpleNamespace(session_id="session-1"),
        contract=SimpleNamespace(goal="Check API correctness", acceptance_criteria=("verify API contract",)),
        checkpoint=SimpleNamespace(phase="review", next_action="inspect API", blockers=("route missing",),
                                   affected_paths=("src/api.py",), state_data={}),
    )
    completion = SimpleNamespace(
        complete=False, execution={"coverage": {"verified": 0, "total": 1}, "problems": {}},
        unsatisfied_criteria=("verify API contract",), stale_criteria=(),
    )
    review = build_execution_critic_review(Services(), task, root="C:/repo",
                                           repository_revision="rev-1", completion=completion, now=10)
    assert review["status"] == "identity_unverified"
    assert review["identity_verified"] is False
    assert review["reviewer_identity"] == ""
    assert review["findings"] == [{
        "claim": "API mismatch", "criterion": "verify API contract",
        "evidence_ids": ["ev-1"], "paths": ["src/api.py"],
    }]


def test_unavailable_critic_is_explicit_and_has_no_findings():
    services = SimpleNamespace(
        config={"models": {}},
        adaptive_context_pack=lambda *_args, **_kwargs: {
            "success": False, "retrieval": {"backend_states": {"semantic_critic": "degraded"}},
            "model_warnings": [],
        },
    )
    task = SimpleNamespace(
        task_id="task-2", context=SimpleNamespace(session_id=""),
        contract=SimpleNamespace(acceptance_criteria=("review",)),
        checkpoint=SimpleNamespace(affected_paths=(), state_data={}),
    )
    review = build_execution_critic_review(services, task, root="C:/repo",
                                           repository_revision="rev-2", now=11)
    assert review["status"] == "degraded"
    assert review["reason"]
    assert review["findings"] == []


def test_critic_review_uses_only_server_verified_reviewer_identity():
    identity = "ollama:qwen3.5:9b-nvfp4:sha256:" + "a" * 64
    services = SimpleNamespace(
        config={},
        adaptive_context_pack=lambda *_args, **_kwargs: {
            "success": True,
            "retrieval": {
                "backend_states": {"semantic_critic": "used"},
                "semantic_critic_identity": {
                    "reviewer_identity": identity, "identity_verified": True,
                },
            },
            "model_warnings": [],
        },
    )
    task = SimpleNamespace(
        task_id="task-3", context=SimpleNamespace(session_id="session-3"),
        contract=SimpleNamespace(acceptance_criteria=("review",)),
        checkpoint=SimpleNamespace(affected_paths=(), state_data={}),
    )
    review = build_execution_critic_review(services, task, root="C:/repo",
                                           repository_revision="rev-3", now=12)
    assert review["status"] == "complete"
    assert review["identity_verified"] is True
    assert review["reviewer_identity"] == identity


def test_critic_identity_without_session_binding_cannot_complete_review():
    services = SimpleNamespace(
        config={},
        adaptive_context_pack=lambda *_args, **_kwargs: {
            "success": True,
            "retrieval": {
                "backend_states": {"semantic_critic": "used"},
                "semantic_critic_identity": {
                    "reviewer_identity": "ollama:qwen3.5:9b-nvfp4:sha256:" + "a" * 64,
                    "identity_verified": True,
                },
            },
            "model_warnings": [],
        },
    )
    task = SimpleNamespace(
        task_id="task-4", context=SimpleNamespace(session_id=""),
        contract=SimpleNamespace(acceptance_criteria=("review",)),
        checkpoint=SimpleNamespace(affected_paths=(), state_data={}),
    )
    review = build_execution_critic_review(services, task, root="C:/repo",
                                           repository_revision="rev-4", now=13)
    assert review["status"] == "identity_unverified"
    assert review["identity_verified"] is False
    assert review["reason"] == "critic task has no server-bound session"


def test_critic_review_covers_all_criteria_in_bounded_pages():
    criteria = tuple(f"criterion {index}" for index in range(17))
    identity = "ollama:qwen3.5:9b-nvfp4:sha256:" + "b" * 64
    seen = []

    class Services:
        config = {}

        def adaptive_context_pack(self, request, *, mode):
            assert mode == "adaptive"
            seen.append(request.focus)
            return {
                "success": True,
                "retrieval": {
                    "backend_states": {"semantic_critic": "used"},
                    "semantic_critic_identity": {
                        "reviewer_identity": identity, "identity_verified": True,
                    },
                },
                "model_warnings": [{
                    "code": "semantic_critic_finding", "text": "defect",
                    "criterion": request.focus[-1], "evidence_ids": ["ev-1"],
                    "paths": ["src/a.py"],
                }],
            }

    task = SimpleNamespace(
        task_id="task-many", context=SimpleNamespace(session_id="session-many"),
        contract=SimpleNamespace(goal="check", acceptance_criteria=criteria),
        checkpoint=SimpleNamespace(affected_paths=(), state_data={}),
    )
    review = build_execution_critic_review(
        Services(), task, root="C:/repo", repository_revision="rev-many", now=14,
    )
    assert seen == [criteria[:16], criteria[16:]]
    assert review["status"] == "complete"
    assert {item["criterion"] for item in review["findings"]} == {"criterion 15", "criterion 16"}


def test_critic_review_discards_partial_page_results():
    criteria = tuple(f"criterion {index}" for index in range(33))
    calls = 0

    class Services:
        config = {}

        def adaptive_context_pack(self, request, *, mode):
            nonlocal calls
            calls += 1
            if calls == 2:
                return {"success": False, "stop_code": "critic_timeout", "retrieval": {
                    "backend_states": {"semantic_critic": "degraded"},
                }}
            return {"success": True, "retrieval": {
                "backend_states": {"semantic_critic": "used"},
                "semantic_critic_identity": {
                    "reviewer_identity": "ollama:qwen3.5:9b:sha256:" + "c" * 64,
                    "identity_verified": True,
                },
            }, "model_warnings": [{
                "code": "semantic_critic_finding", "text": "partial defect",
                "criterion": request.focus[0], "evidence_ids": ["ev-1"],
                "paths": ["src/a.py"],
            }]}

    task = SimpleNamespace(
        task_id="task-partial", context=SimpleNamespace(session_id="session-partial"),
        contract=SimpleNamespace(goal="check", acceptance_criteria=criteria),
        checkpoint=SimpleNamespace(affected_paths=(), state_data={}),
    )
    review = build_execution_critic_review(
        Services(), task, root="C:/repo", repository_revision="rev-partial", now=15,
    )
    assert calls == 2
    assert review["status"] == "degraded"
    assert review["reason"] == "critic_timeout"
    assert review["findings"] == []


def test_critic_review_rejects_reviewer_identity_change_between_pages():
    criteria = tuple(f"criterion {index}" for index in range(17))
    calls = 0

    class Services:
        config = {}

        def adaptive_context_pack(self, request, *, mode):
            nonlocal calls
            calls += 1
            return {"success": True, "retrieval": {
                "backend_states": {"semantic_critic": "used"},
                "semantic_critic_identity": {
                    "reviewer_identity": f"ollama:qwen3.5:9b:sha256:{('d' if calls == 1 else 'e') * 64}",
                    "identity_verified": True,
                },
            }, "model_warnings": []}

    task = SimpleNamespace(
        task_id="task-identity-drift", context=SimpleNamespace(session_id="session-drift"),
        contract=SimpleNamespace(goal="check", acceptance_criteria=criteria),
        checkpoint=SimpleNamespace(affected_paths=(), state_data={}),
    )
    review = build_execution_critic_review(
        Services(), task, root="C:/repo", repository_revision="rev-drift", now=16,
    )
    assert calls == 2
    assert review["status"] == "identity_unverified"
    assert review["identity_verified"] is False
    assert review["reviewer_identity"] == ""
    assert review["reason"] == "critic reviewer identity changed between criterion pages"


def test_critic_review_fails_closed_when_global_finding_limit_is_exceeded():
    criteria = tuple(f"criterion {index}" for index in range(49))
    identity = "ollama:qwen3.5:9b:sha256:" + "f" * 64

    class Services:
        config = {}

        def adaptive_context_pack(self, request, *, mode):
            return {"success": True, "retrieval": {
                "backend_states": {"semantic_critic": "used"},
                "semantic_critic_identity": {
                    "reviewer_identity": identity, "identity_verified": True,
                },
            }, "model_warnings": [{
                "code": "semantic_critic_finding", "text": f"defect {index}",
                "criterion": criterion, "evidence_ids": [f"ev-{index}"],
                "paths": ["src/a.py"],
            } for index, criterion in enumerate(request.focus)]}

    task = SimpleNamespace(
        task_id="task-overflow", context=SimpleNamespace(session_id="session-overflow"),
        contract=SimpleNamespace(goal="check", acceptance_criteria=criteria),
        checkpoint=SimpleNamespace(affected_paths=(), state_data={}),
    )
    review = build_execution_critic_review(
        Services(), task, root="C:/repo", repository_revision="rev-overflow", now=17,
    )
    assert review["status"] == "degraded"
    assert review["reason"] == "critic findings exceed the global review limit"
    assert review["findings"] == []
    assert review["identity_verified"] is False
