from types import SimpleNamespace

from local_ai_hub.service_code_assist import complete_code, generate_tests


def test_general_only_configuration_reaches_code_assists():
    calls = []

    def generate(model, *_args, **_kwargs):
        calls.append(model)
        return {"success": True, "text": "def test_example():\n    assert True\n", "cache_hit": True}

    services = SimpleNamespace(config={"models": {"general": "general-model"}}, _generate=generate)
    assert complete_code(services, {"prefix": "def example():"})["success"]
    assert generate_tests(services, {"symbol": "example", "code": "def example(): return True"})["success"]
    assert calls == ["general-model", "general-model"]
