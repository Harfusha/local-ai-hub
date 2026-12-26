from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime


def test_managed_default_uses_primary_served_alias_not_fast_tier():
    runtime = LlamaCppManagedRuntime.__new__(LlamaCppManagedRuntime)
    runtime.config = {"models": {"primary": "main", "general": "general", "fast_code": "fast"}}
    routes = [("fast-alias", "fast"), ("main-alias", "main"), ("general-alias", "general")]
    assert runtime._default_alias_for_routes(routes) == "main-alias"


def test_managed_default_uses_general_when_primary_is_not_managed():
    runtime = LlamaCppManagedRuntime.__new__(LlamaCppManagedRuntime)
    runtime.config = {"models": {"primary": "other", "general": "general", "fast_code": "fast"}}
    assert runtime._default_alias_for_routes([("fast-alias", "fast"), ("general-alias", "general")]) == "general-alias"
