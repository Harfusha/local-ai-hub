import pytest

from local_ai_hub.tiered_ollama import TieredOllamaRuntime


def _tiered_fixture():
    runtime = object.__new__(TieredOllamaRuntime)
    runtime.config = {"models": {"fast_code": "fast-model", "heavy_code": "smart-model"},
                      "smart_ollama": {"enabled": True, "model": "smart-model"}}
    return runtime


class _Policy:
    def tier_for(self, model):
        return "smart" if model == "smart-model" else "fast"

    def identity_tiers(self, model):
        return (self.tier_for(model),)


class _Runtime:
    def __init__(self, digest, capabilities):
        self.digest = digest
        self.capabilities = capabilities
        self.calls = []

    def model_digest(self, model):
        self.calls.append(("digest", model))
        return self.digest

    def request(self, endpoint, payload=None, timeout=None):
        self.calls.append((endpoint, payload, timeout))
        return {"capabilities": self.capabilities}


def test_primary_model_uses_same_runtime_for_smart_and_fast_strategy():
    tiered = _tiered_fixture()
    tiered.config = {"models": {"general": "primary", "heavy_code": "other"},
                     "smart_ollama": {"enabled": True, "model": "other"}}
    tiered.policy = _Policy()
    tiered.fast, tiered.smart = object(), object()
    assert tiered._runtime_for_model("primary", "fast")[1] is tiered.fast
    assert tiered._runtime_for_model("primary", "smart")[1] is tiered.fast
    assert tiered._runtime_for_model("other", "smart")[1] is tiered.smart
    tiered.config["smart_ollama"] = {}
    assert tiered._runtime_for_model("primary", "smart")[1] is tiered.fast


def test_explicit_primary_owns_identity_even_without_legacy_role_aliases():
    tiered = _tiered_fixture()
    tiered.config = {"models": {"primary": "chosen", "heavy_code": "old"},
                     "smart_ollama": {"enabled": True, "model": "chosen"}}
    tiered.fast, tiered.smart = object(), object()
    assert tiered._runtime_for_model("chosen", "smart")[1] is tiered.fast
    tiered.config["smart_ollama"]["model"] = "other"
    assert tiered._runtime_for_model("other", "fast")[1] is tiered.smart


def test_legacy_general_does_not_hide_explicit_sidecar():
    tiered = _tiered_fixture()
    tiered.config = {"models": {"primary": "chosen", "general": "sidecar"},
                     "smart_ollama": {"enabled": True, "model": "sidecar"}}
    tiered.fast, tiered.smart = object(), object()
    assert tiered._sidecar_model() == "sidecar"
    assert tiered._runtime_for_model("sidecar", "fast")[1] is tiered.smart
    assert tiered._runtime_for_model("chosen", "smart")[1] is tiered.fast


def test_legacy_roles_do_not_implicitly_select_sidecar():
    tiered = _tiered_fixture()
    tiered.config = {"models": {"primary": "primary", "fast_code": "legacy-fast", "heavy_code": "legacy-heavy"},
                     "smart_ollama": {"enabled": True, "model": ""}}
    tiered.fast, tiered.smart = object(), object()
    assert tiered._sidecar_model() == ""
    assert tiered._runtime_for_model("legacy-heavy", "smart")[1] is tiered.fast
    tiered.config["smart_ollama"]["model"] = "legacy-fast"
    assert tiered._runtime_for_model("legacy-fast", "fast")[1] is tiered.smart
    assert tiered._runtime_for_model("primary", "smart")[1] is tiered.fast


@pytest.mark.parametrize("settings", [
    {"enabled": False, "model": "other"},
    {"enabled": True, "model": ""},
    {"enabled": True, "model": "primary"},
])
def test_unused_sidecar_does_not_create_second_runtime(settings):
    from local_ai_hub.tiered_ollama import configured_sidecar_model
    assert configured_sidecar_model({"models": {"primary": "primary", "heavy_code": "other"},
                                     "smart_ollama": settings}) == ""


def test_metadata_uses_selected_tier_without_handoff():
    tiered = _tiered_fixture()
    tiered.policy = _Policy()
    tiered.fast = _Runtime("f" * 64, [])
    tiered.smart = _Runtime("a" * 64, ["tools"])

    assert tiered.model_digest("smart-model") == "a" * 64
    assert tiered.request("/api/show", {"name": "smart-model"}, 1)["capabilities"] == ["tools"]
    assert tiered.fast.calls == []
    assert tiered.model_digest("fast-model") == "f" * 64
    assert tiered.request("/api/show", {"name": "fast-model"}, 1)["capabilities"] == []


def test_missing_digest_reader_fails_closed():
    tiered = _tiered_fixture()
    tiered.policy = _Policy()
    tiered.smart = object()
    tiered.fast = object()
    assert tiered.model_digest("smart-model") is None


def test_cpu_resource_policy_follows_physical_provider():
    from types import SimpleNamespace
    from local_ai_hub.model_policy import resource_device_for_model

    tiered = _tiered_fixture()
    calls = []
    tiered.fast = SimpleNamespace(cpu_route_device_for_model=lambda _: None)
    tiered.smart = SimpleNamespace(
        cpu_route_device_for_model=lambda _: "none",
        cpu_memory_estimate_for_model=lambda model, context, **kw: (
            calls.append((model, context, kw)) or {"required_memory_bytes": 1234}),
    )
    assert resource_device_for_model(tiered, "fast-model") is None
    assert resource_device_for_model(tiered, "smart-model") == "cpu"
    assert tiered.cpu_memory_estimate_for_model("fast-model", 8192) is None
    assert tiered.cpu_memory_estimate_for_model("smart-model", 8192, deadline=42) == {"required_memory_bytes": 1234}
    assert calls == [("smart-model", 8192, {"deadline": 42})]


def test_fresh_digest_bypasses_cache_and_uses_selected_tier():
    from local_ai_hub.ollama import OllamaRuntime
    runtime = object.__new__(OllamaRuntime)
    runtime._meta_cache = {}
    runtime._meta_cache_at = {}
    rows = [{"models": [{"name": "smart-model", "digest": "a" * 64}]},
            {"models": [{"name": "smart-model", "digest": "b" * 64}]}]
    runtime.request = lambda *_args, **_kwargs: rows.pop(0)
    tiered = _tiered_fixture()
    tiered.policy = _Policy()
    tiered.fast = object()
    tiered.smart = runtime
    assert tiered.model_digest("smart-model") == "a" * 64
    assert tiered.model_digest("smart-model", force_refresh=True) == "b" * 64


def test_task_strategy_does_not_change_physical_model_identity():
    tiered = _tiered_fixture()
    tiered.policy = _Policy()
    tiered.fast = object()
    tiered.smart = object()
    tiered._cpu_dispatch = {}
    tiered._handoff = lambda *_args, **_kwargs: None

    target, name = tiered._target("smart-model", task_strategy="fast")
    assert (target, name) == (tiered.smart, "smart")

    target, name = tiered._target("fast-model", task_strategy="smart")
    assert (target, name) == (tiered.fast, "fast")

    target, name = tiered._target("smart-model")
    assert (target, name) == (tiered.smart, "smart")


def test_model_listing_and_digest_follow_the_selected_tier():
    class ListingRuntime:
        def __init__(self, models, digest):
            self.models = models
            self.digest = digest

        def model_listing_details(self):
            return self.models

        def model_listing_inventory(self):
            return {
                "complete": True,
                "models": [
                    {**row, "digest": self.digest.get(row["name"])}
                    for row in self.models
                ],
            }

        def model_listing_digest(self, model):
            return self.digest.get(model)

    tiered = _tiered_fixture()
    tiered.policy = _Policy()
    tiered.fast = ListingRuntime(
        [{"name": "fast-model", "size_bytes": 100}, {"name": "smart-model", "size_bytes": 200}],
        {"fast-model": "f" * 64, "smart-model": "wrong-fast-identity"},
    )
    tiered.smart = ListingRuntime(
        [{"name": "smart-model", "size_bytes": 300}],
        {"smart-model": "s" * 64},
    )

    inventory = tiered.model_listing_inventory()

    assert inventory["complete"] is True
    assert [
        (row["name"], row["tier"], row["size_bytes"], row["digest"])
        for row in inventory["models"]
    ] == [
        ("fast-model", "fast", 100, "f" * 64),
        ("smart-model", "smart", 300, "s" * 64),
    ]
    assert tiered.model_listing_digest("smart-model") == "s" * 64


def test_prepare_model_for_strategy_forwards_the_explicit_strategy():
    tiered = _tiered_fixture()
    calls = []
    tiered.prepare_model = lambda model, **kwargs: calls.append((model, kwargs)) or []

    assert tiered.prepare_model_for_strategy("shared-model", task_strategy="fast", unload_others=False) == []
    assert calls == [("shared-model", {"task_strategy": "fast", "unload_others": False})]


def test_loaded_details_selects_one_runtime_for_model_and_strategy():
    class DetailsRuntime:
        def __init__(self, marker):
            self.marker = marker
            self.calls = []

        def loaded_model_details(self, *, force_refresh=False):
            self.calls.append(force_refresh)
            return [{"name": "smart-model", "marker": self.marker}]

    tiered = _tiered_fixture()
    tiered.policy = _Policy()
    tiered.fast = DetailsRuntime("fast")
    tiered.smart = DetailsRuntime("smart")

    assert tiered.loaded_model_details_for_strategy("smart-model", task_strategy="fast", force_refresh=True) == [
        {"name": "smart-model", "marker": "smart", "endpoint": "smart"},
    ]
    assert tiered.fast.calls == []
    assert tiered.smart.calls == [True]

    assert tiered.loaded_model_details_for_strategy("smart-model", force_refresh=True) == [
        {"name": "smart-model", "marker": "smart", "endpoint": "smart"},
    ]
    assert tiered.smart.calls == [True, True]


def test_dispatch_rechecks_digest_on_the_identity_owner():
    import threading

    from local_ai_hub.ollama import OllamaRuntime

    class DispatchRuntime:
        def __init__(self, digest):
            self.digest = digest
            self.digest_calls = []
            self.sent = []
            self.strategies = []

        def model_digest(self, model, *, force_refresh=False):
            self.digest_calls.append((model, force_refresh))
            return self.digest

        def request(self, endpoint, payload=None, timeout=None, **kwargs):
            self.strategies.append(kwargs.get("task_strategy"))
            checked, error = OllamaRuntime._recheck_expected_model_digest(self, endpoint, payload)
            if error is not None:
                return error
            self.sent.append((endpoint, checked))
            return {"success": True}

    tiered = _tiered_fixture()
    tiered.policy = _Policy()
    tiered.fast = DispatchRuntime("a" * 64)
    tiered.smart = DispatchRuntime("b" * 64)
    tiered._lock = threading.RLock()
    tiered._cpu_dispatch = {}
    tiered._handoff = lambda *_args, **_kwargs: None

    result = tiered.request("/api/chat", {
        "model": "smart-model", "expected_model_digest": "b" * 64,
        "messages": [{"role": "user", "content": "fixture"}],
    }, timeout=1.0, task_strategy="fast")

    assert result == {"success": True}
    assert tiered.smart.digest_calls == [("smart-model", True), ("smart-model", True)]
    assert tiered.smart.sent == [("/api/chat", {
        "model": "smart-model", "messages": [{"role": "user", "content": "fixture"}],
    })]
    assert tiered.smart.strategies == ["fast"]
    assert tiered.fast.digest_calls == []
    assert tiered.fast.sent == []


@pytest.mark.parametrize("entrypoint", ["request_stream", "request_interruptible"])
def test_stream_dispatch_forwards_task_strategy_to_selected_runtime(entrypoint):
    import threading

    class StreamRuntime:
        def __init__(self):
            self.calls = []

        def request_stream(self, *args, **kwargs):
            self.calls.append(("stream", kwargs.get("task_strategy")))
            return {"success": True}

        def request_interruptible(self, *args, **kwargs):
            self.calls.append(("interruptible", kwargs.get("task_strategy")))
            return {"success": True}

    tiered = _tiered_fixture()
    tiered.policy = _Policy()
    tiered.fast = StreamRuntime()
    tiered.smart = StreamRuntime()
    tiered._lock = threading.RLock()
    tiered._cpu_dispatch = {}
    tiered._handoff = lambda *_args, **_kwargs: None

    payload = {"model": "smart-model"}
    if entrypoint == "request_stream":
        result = tiered.request_stream("/api/generate", payload, None, timeout=1, task_strategy="fast")
        expected_call = "stream"
    else:
        result = tiered.request_interruptible(
            "/api/generate", payload, lambda: False, timeout=1, task_strategy="fast",
        )
        expected_call = "interruptible"

    assert result == {"success": True}
    assert tiered.smart.calls == [(expected_call, "fast")]
    assert tiered.fast.calls == []


def test_tiered_preparation_passes_strategy_into_selected_runtime():
    import threading

    class PreparationRuntime:
        def __init__(self):
            self.preparations = []

        def prepare_model(self, model, **kwargs):
            self.preparations.append((model, kwargs))
            return []

    tiered = _tiered_fixture()
    tiered.policy = _Policy()
    tiered.fast = PreparationRuntime()
    tiered.smart = PreparationRuntime()
    tiered._lock = threading.RLock()
    tiered._cpu_dispatch = {}
    tiered._handoff = lambda *_args, **_kwargs: None

    assert tiered.prepare_model("smart-model", task_strategy="fast", unload_others=False) == []
    assert tiered.smart.preparations == [
        ("smart-model", {"unload_others": False, "task_strategy": "fast"}),
    ]
    assert tiered.fast.preparations == []


def test_model_preparation_uses_task_strategy_context_for_shared_identity():
    from types import SimpleNamespace

    from local_ai_hub.model_policy import ModelExecutionPolicy
    from local_ai_hub.ollama import OllamaRuntime

    runtime = object.__new__(OllamaRuntime)
    runtime.config = {
        "llama_cpp": {"mode": "off", "fallback_to_ollama": True},
        "ollama": {"enabled": True, "keep_alive": "5m"},
        "models": {"fast_code": "shared-model", "heavy_code": "shared-model"},
        "model_execution": {
            "fast": {"context_tokens": 8192, "large_context_tokens": 8192},
            "smart": {"context_tokens": 16384, "large_context_tokens": 16384},
        },
    }
    runtime.model_policy = ModelExecutionPolicy(runtime.config)
    runtime.llama_cpp = SimpleNamespace(supports_model=lambda _model: False, ensure_model=lambda *_args, **_kwargs: False)
    runtime.timeout = 1.0
    runtime.ensure_running = lambda **_kwargs: True
    runtime._is_embedding_model = lambda _model: False
    runtime._invalidate_loaded_cache = lambda: None
    runtime.model_digest = lambda _model, **_kwargs: "a" * 64
    requests = []
    runtime.request = lambda endpoint, payload, **_kwargs: requests.append((endpoint, payload)) or {"done": True}
    loaded_reads = []

    def loaded_model_details(**_kwargs):
        loaded_reads.append(True)
        if len(loaded_reads) == 1:
            return []
        return [{
            "name": "shared-model", "backend": "ollama", "digest": "a" * 64,
            "size_bytes": 6 * 1024**3,
            "vram_bytes": 6 * 1024**3, "cpu_bytes": 0,
            "context_length": 8192, "placement_observed": True,
        }]

    runtime.loaded_model_details = loaded_model_details

    assert runtime.prepare_model("shared-model", task_strategy="fast") == []
    assert requests[0][0] == "/api/generate"
    assert requests[0][1]["options"]["num_ctx"] == 8192


@pytest.mark.parametrize("smart_context,expected", [(8192, "fast"), (32768, "fast")])
def test_shared_foreground_runtime_does_not_reload_compatible_model(smart_context, expected):
    from local_ai_hub.model_policy import ModelExecutionPolicy

    model = "minicpm5:15b"
    tiered = _tiered_fixture()
    tiered.config = {"models": {"fast_code": model, "general": model, "heavy_code": model,
                        "reasoning": model, "opencode": model}, "model_execution": {
        "fast": {"context_tokens": 8192, "max_context_tokens": 8192},
        "smart": {"context_tokens": smart_context, "max_context_tokens": smart_context},
    }}
    tiered.policy = ModelExecutionPolicy(tiered.config)
    tiered.fast, tiered.smart = object(), object()
    assert tiered._runtime_for_model(model)[0] == "fast"
    assert tiered._runtime_for_model(model, "fast")[0] == "fast"
    assert tiered._runtime_for_model(model, "smart")[0] == expected
    assert tiered._runtime_for_model(model, "opencode")[0] == "fast"

@pytest.mark.parametrize("same_context", [True, False])
def test_primary_only_residency_does_not_depend_on_legacy_identity(same_context):
    from local_ai_hub.model_policy import ModelExecutionPolicy

    runtime = _tiered_fixture()
    runtime.config = {
        "models": {"primary": "primary"},
        "model_execution": {
            "fast": {"context_tokens": 8192, "max_context_tokens": 8192},
            "smart": {"context_tokens": 8192 if same_context else 16384,
                      "max_context_tokens": 8192 if same_context else 16384},
        },
    }
    runtime.policy = ModelExecutionPolicy(runtime.config)
    runtime.fast, runtime.smart = object(), object()
    fast = runtime.residency_route_key("primary", "fast")
    smart = runtime.residency_route_key("primary", "smart")
    assert fast == smart == ("shared-foreground:fast" if same_context else None)
    assert runtime.residency_route_key("primary", "background") is None
