from types import SimpleNamespace

import pytest

from local_ai_hub.services import LocalAIServices


def _direct_delegate_service(root, evidence_id="ev-direct"):
    service = LocalAIServices.__new__(LocalAIServices)
    service.config = {"workflow": {}}
    service.laya_advisory_available = lambda: True
    service.router = SimpleNamespace(
        classify=lambda *_args: {
            "task_type": "code", "complexity": "fast", "semantic_required": True,
        },
        model_for_role=lambda role: {"fast_code": "fast-model", "heavy_code": "smart-model"}[role],
    )
    service._hybrid_context = lambda *_args, **_kwargs: {
        "success": True,
        "root": str(root),
        "context": "verified repository context",
        "evidence": [{"evidence_id": evidence_id}],
    }
    canonical_root = str(root.resolve(strict=True))
    service.evidence_store = SimpleNamespace(get_many=lambda ids, **_kwargs: [
        {"success": True, "evidence_id": item, "root": canonical_root, "stale": False}
        for item in ids
    ])
    service._resolve_local_task_project = lambda *_args: (None, None, None, None)
    service._available_laya_model_route_options = lambda *_args, **_kwargs: {"fast", "smart"}
    service.delegate_calls = []
    service.delegate = lambda payload, **_kwargs: (
        service.delegate_calls.append(payload) or {"success": True}
    )
    return service


def test_direct_repo_delegate_applies_taskless_typed_model_route(tmp_path):
    service = _direct_delegate_service(tmp_path)
    evaluated = []
    service.evaluate_laya_advisory = lambda operation, **_kwargs: (
        evaluated.append(operation) or "smart"
    )

    result = service.delegate_repo({"root": str(tmp_path), "task": "implement a small change"})

    assert result["success"] is True
    assert len(evaluated) == 1
    assert evaluated[0]["action"] == "evaluate_decision"
    assert evaluated[0]["decision"]["category"] == "model_route"
    assert "task_id" not in evaluated[0]
    assert service.delegate_calls[0]["model"] == "smart-model"
    assert service.delegate_calls[0]["complexity"] == "auto"
    assert result["laya_model_route"] == "smart"


def test_direct_repo_delegate_keeps_explicit_model_authoritative(tmp_path):
    service = _direct_delegate_service(tmp_path)
    service.evaluate_laya_advisory = lambda *_args, **_kwargs: "smart"

    service.delegate_repo({
        "root": str(tmp_path), "task": "implement a small change", "model": "operator-model",
    })

    assert service.delegate_calls[0]["model"] == "operator-model"


def test_direct_repo_delegate_does_not_send_unverified_evidence_to_laya(tmp_path):
    service = _direct_delegate_service(tmp_path)
    service.evidence_store.get_many = lambda *_args, **_kwargs: []
    evaluated = []
    service.evaluate_laya_advisory = lambda *args, **kwargs: evaluated.append(args)

    service.delegate_repo({"root": str(tmp_path), "task": "implement a small change"})

    assert evaluated == []
    assert "model" not in service.delegate_calls[0]


def _direct_proxy_service():
    service = LocalAIServices.__new__(LocalAIServices)
    service.config = {"models": {"general": "general-model"}}
    service.scheduled_models = []
    service.model_policy = SimpleNamespace(
        apply_payload=lambda _model, payload, **_kwargs: (payload, None),
    )
    service.semantic_cache = SimpleNamespace(enabled=False)
    service.generation_cache = SimpleNamespace(
        get_or_compute=lambda _key, compute: (compute(), False, False),
    )
    service.scheduler = SimpleNamespace(
        submit=lambda model, *, execute, **_kwargs: (service.scheduled_models.append(model), execute())[1],
    )
    service.runtime = SimpleNamespace(
        request=lambda endpoint, payload, **_kwargs: {
            "endpoint": endpoint, "payload": payload,
        },
    )
    return service


@pytest.mark.parametrize("source", ["proxy:opencode", "proxy:codex", "proxy:antigravity"])
def test_repository_scoped_chat_uses_taskless_laya_model_route_for_provider(source, tmp_path):
    service = _direct_proxy_service()
    service.router = SimpleNamespace(classify=lambda *_args: {"task_type": "code", "complexity": "fast"})
    service._resolve_local_task_project = lambda *_args: (None, None, None, None)
    calls = []

    def advise(args, route, task, context, *, project_settings=None, cancel_event=None):
        calls.append((args, task, context, project_settings))
        route["model"] = "smart-model"
        return "smart"

    service._request_laya_model_route = advise
    result = service.proxy_request(
        "/api/chat",
        {"messages": [{"role": "user", "content": "Explain this repository module"}]},
        source=source,
        repository_root=str(tmp_path),
    )

    assert result["endpoint"] == "/api/chat"
    assert len(calls) == 1
    assert calls[0][0] == {"root": str(tmp_path)}
    assert calls[0][1] == "Explain this repository module"
    assert service.scheduled_models == ["smart-model"]
    assert result["payload"]["messages"][0]["content"] == "Explain this repository module"


def test_repository_scoped_generate_uses_taskless_laya_model_route(tmp_path):
    service = _direct_proxy_service()
    service.router = SimpleNamespace(classify=lambda *_args: {"task_type": "code", "complexity": "fast"})
    service._resolve_local_task_project = lambda *_args: (None, None, None, None)
    calls = []

    def advise(args, route, task, context, *, project_settings=None, cancel_event=None):
        calls.append((args, task, context))
        route["model"] = "smart-model"
        return "smart"

    service._request_laya_model_route = advise
    service.proxy_request(
        "/api/generate",
        {"prompt": "Explain this repository module"},
        source="proxy:/api/generate",
        repository_root=str(tmp_path),
    )

    assert calls == [({"root": str(tmp_path)}, "Explain this repository module", "")]
    assert service.scheduled_models == ["smart-model"]


def test_explicit_proxy_model_bypasses_laya_route(tmp_path):
    service = _direct_proxy_service()
    service.router = SimpleNamespace(classify=lambda *_args: (_ for _ in ()).throw(AssertionError("unexpected classify")))
    service._request_laya_model_route = lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("unexpected Laya"))

    service.proxy_request(
        "/api/generate",
        {"prompt": "Explain this repository module", "model": "operator-model"},
        source="proxy:/api/generate",
        repository_root=str(tmp_path),
    )


def test_proxy_without_authorized_repository_root_bypasses_laya():
    service = _direct_proxy_service()
    service.router = SimpleNamespace(classify=lambda *_args: (_ for _ in ()).throw(AssertionError("unexpected classify")))
    service._request_laya_model_route = lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("unexpected Laya"))

    service.proxy_request(
        "/api/generate", {"prompt": "Explain this repository module"}, source="proxy:/api/generate",
    )


def test_embedding_proxy_bypasses_laya_route(tmp_path):
    service = _direct_proxy_service()
    service.router = SimpleNamespace(classify=lambda *_args: (_ for _ in ()).throw(AssertionError("unexpected classify")))
    service._request_laya_model_route = lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("unexpected Laya"))

    service.proxy_request(
        "/api/embed", {"input": "Explain this repository module"}, source="proxy:/api/embed",
        repository_root=str(tmp_path),
    )

@pytest.mark.parametrize("explicit_model", [False, True])
def test_direct_delegate_skips_unused_laya_evidence_verification(tmp_path, explicit_model):
    service = _direct_delegate_service(tmp_path)
    if not explicit_model:
        service.laya_advisory_available = lambda: False
    service.evidence_store.get_many = lambda *_args, **_kwargs: pytest.fail("unused evidence verification")
    service.evaluate_laya_advisory = lambda *_args, **_kwargs: pytest.fail("unused advisory")
    args = {"root": str(tmp_path), "task": "implement a small change"}
    if explicit_model:
        args["model"] = "operator-model"
    result = service.delegate_repo(args)
    assert result["success"] is True
    assert service.delegate_calls[0]["evidence_ids"] == ["ev-direct"]


@pytest.mark.parametrize(("suggestion", "model", "complexity"), [
    ("fast", "fast-model", "heavy"),
    ("generic", "general-model", "heavy"),
])
def test_laya_accepts_offered_distinct_models_without_quality_floor(tmp_path, suggestion, model, complexity):
    service = _direct_delegate_service(tmp_path)
    service.router.model_for_role = lambda role: {
        "fast_code": "fast-model", "heavy_code": "smart-model", "general": "general-model",
    }[role]
    service._available_laya_model_route_options = lambda *a, **kw: {"fast", "smart", "generic"}
    service.evaluate_laya_advisory = lambda *a, **kw: suggestion
    route = {"task_type": "code", "complexity": "heavy", "model": "smart-model"}
    result = service._request_laya_model_route({"root": str(tmp_path), "evidence_ids": ["ev-direct"]},
                                              route, "task", "context")
    assert result == suggestion
    assert route["model"] == model
    assert route["complexity"] == complexity


def test_laya_route_inventory_is_resolved_once_per_decision(tmp_path):
    service = _direct_delegate_service(tmp_path)
    calls = []
    service._available_laya_model_route_options = lambda *a, **kw: calls.append(a) or {"fast", "smart"}
    service.evaluate_laya_advisory = lambda *a, **kw: "smart"
    route = {"task_type": "code", "complexity": "fast", "model": "fast-model"}
    assert service._request_laya_model_route({"root": str(tmp_path), "evidence_ids": ["ev-direct"]},
                                            route, "task", "context") == "smart"
    assert len(calls) == 1


@pytest.mark.parametrize("complexity", ["auto", "heavy"])
@pytest.mark.parametrize(("suggestion", "expected"), [("fast", "fast-model"), ("smart", "smart-model"), ("generic", "general-model")])
def test_repository_delegate_honors_offered_model_without_changing_complexity(tmp_path, suggestion, expected, complexity):
    service = _direct_delegate_service(tmp_path)
    service.router.classify = lambda *_a: {"task_type": "code", "complexity": "heavy", "semantic_required": True}
    service.router.model_for_role = lambda role: {
        "fast_code": "fast-model", "heavy_code": "smart-model", "general": "general-model",
    }[role]
    service._available_laya_model_route_options = lambda *a, **kw: {"fast", "smart", "generic"}
    service.evaluate_laya_advisory = lambda *a, **kw: suggestion
    result = service.delegate_repo({"root": str(tmp_path), "task": "implement a small change", "complexity": complexity})
    assert result["laya_model_route"] == suggestion
    assert service.delegate_calls[0]["model"] == expected
    assert service.delegate_calls[0]["complexity"] == complexity

def test_nonheavy_reasoning_can_use_offered_model_advice(tmp_path):
    service = _direct_delegate_service(tmp_path)
    service._available_laya_model_route_options = lambda *a, **kw: {"fast", "smart"}
    service.evaluate_laya_advisory = lambda *a, **kw: "fast"
    route = {"task_type": "reasoning", "complexity": "fast", "model": "smart-model"}
    assert service._request_laya_model_route(
        {"root": str(tmp_path), "evidence_ids": ["ev-direct"]}, route, "task", "context"
    ) == "fast"


def test_smart_model_advice_does_not_escalate_direct_workflow(tmp_path):
    service = _direct_delegate_service(tmp_path)
    service.evaluate_laya_advisory = lambda *_args, **_kwargs: "smart"
    route = {"task_type": "code", "complexity": "fast", "model": "fast-model"}
    assert service._request_laya_model_route(
        {"root": str(tmp_path), "evidence_ids": ["ev-direct"]}, route, "task", "context"
    ) == "smart"
    assert route["model"] == "smart-model"
    assert route["complexity"] == "fast"


def test_real_proxy_advisory_requires_verified_evidence_and_never_forwards_it(tmp_path):
    service = _direct_proxy_service()
    service.router = SimpleNamespace(
        classify=lambda *_args: {"task_type": "code", "complexity": "fast"},
        model_for_role=lambda role: {"fast_code": "general-model", "heavy_code": "smart-model"}[role],
    )
    service._resolve_local_task_project = lambda *_args: (None, None, None, None)
    service._available_laya_model_route_options = lambda *_a, **_kw: {"fast", "smart"}
    service.laya_advisory_available = lambda: True
    canonical = str(tmp_path.resolve())
    service.evidence_store = SimpleNamespace(get_many=lambda ids, **_kwargs: [
        {"success": item == "ev-verified", "evidence_id": item, "root": canonical, "stale": item != "ev-verified"}
        for item in ids])
    calls = []
    service.evaluate_laya_advisory = lambda operation, **_kw: calls.append(operation) or "smart"
    result = service.proxy_request("/api/chat", {"messages": [{"role": "user", "content": "Explain repository module"}]},
                                   source="proxy:opencode", repository_root=canonical, repository_evidence_ids=["ev-verified"])
    assert calls[0]["decision"]["evidence_ids"] == ["ev-verified"]
    assert service.scheduled_models[-1] == "smart-model"
    assert "evidence_ids" not in result["payload"] and "root" not in result["payload"]
    for evidence in (None, ["ev-stale"]):
        service.proxy_request("/api/chat", {"messages": [{"role": "user", "content": "Explain repository module"}]},
                              source="proxy:opencode", repository_root=canonical, repository_evidence_ids=evidence)
        assert service.scheduled_models[-1] == "general-model"
    assert len(calls) == 1
    service.proxy_request("/api/chat", {"messages": [{"role": "user", "content": "Explain repository module"}], "model": "operator-model"},
                          source="proxy:opencode", repository_root=canonical, repository_evidence_ids=["ev-verified"])
    assert service.scheduled_models[-1] == "operator-model" and len(calls) == 1


def test_openai_auto_allows_only_explicit_verified_evidence_metadata(tmp_path):
    from local_ai_hub.opencode_gateway import to_ollama_chat
    request = {"model": "auto", "root": str(tmp_path.resolve()), "evidence_ids": ["ev-verified"],
               "messages": [{"role": "user", "content": "Explain repository module"}]}
    forwarded, _ = to_ollama_chat(request, {"general-model"}, auto_model="general-model")
    assert "evidence_ids" not in forwarded and "root" not in forwarded
    with pytest.raises(ValueError):
        to_ollama_chat({**request, "evidence_ids": ["ev-verified", "ev-verified"]}, {"general-model"}, auto_model="general-model")
    with pytest.raises(ValueError):
        to_ollama_chat({**request, "model": "general-model"}, {"general-model"})
