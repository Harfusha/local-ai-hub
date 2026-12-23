import inspect

from local_ai_hub import mcp_server
from local_ai_hub.operational_mode import OperationalModeSnapshot


def test_scaffold_forwards_canonical_prompt(monkeypatch):
    captured = []
    monkeypatch.setattr(mcp_server.FEATURES, "tasks", True)
    monkeypatch.setattr(mcp_server.FEATURES, "has_any_model", lambda: True)
    monkeypatch.setattr(mcp_server, "load_operational_mode",
                        lambda _: OperationalModeSnapshot("active", 0, None))
    def post(path, payload, **kwargs):
        captured.append((path, payload))
        return {"success": True, "text": "def add(a, b): return a + b"}
    monkeypatch.setattr(mcp_server.CLIENT, "post", post)
    result = inspect.unwrap(mcp_server.local_ai_task)(
        action="scaffold", prompt="Add two integers", max_tokens=512,
    )
    assert result["success"]
    path, payload = captured[-1]
    assert path == "/api/task/scaffold"
    assert payload["prompt"] == "Add two integers"
    assert payload["max_tokens"] == 512
    assert "spec" not in payload


def test_skeletonize_does_not_send_retired_targets(monkeypatch, tmp_path):
    captured = []
    def post(path, payload, **kwargs):
        captured.append((path, payload))
        return {"success": True, "text": "def add(a, b): ..."}
    monkeypatch.setattr(mcp_server.CLIENT, "post", post)
    result = inspect.unwrap(mcp_server.local_ai_repo)(
        action="skeletonize", root=str(tmp_path), query="def add(a, b): return a + b",
    )
    assert result["success"]
    path, payload = captured[-1]
    assert path == "/api/repo/skeletonize"
    assert "target_symbols" in payload
    assert "targets" not in payload

def test_generate_tests_supplies_required_priority():
    from types import SimpleNamespace
    from local_ai_hub.service_code_assist import generate_tests

    def generate(model, prompt, system, max_tokens, temperature, *, source, priority, **kwargs):
        assert source == "generate_tests"
        assert isinstance(priority, int)
        return {"success": True, "text": "def test_add(): assert 1 + 1 == 2"}

    services = SimpleNamespace(config={}, router=None, _generate=generate)
    result = generate_tests(services, {"code": "def add(a, b): return a + b", "path": "calc.py"})
    assert result["success"]
    assert result["framework"] == "pytest"

def test_image_only_vision_schema_cannot_claim_dom_evidence():
    from local_ai_hub.vision_service import VisionService

    fields = VisionService.default_schema(image_only=True)["properties"]["findings"]["items"]["properties"]
    assert fields["element_ids"]["maxItems"] == 0
    assert fields["observation_facts"]["maxItems"] == 0
    assert fields["bbox"]["minItems"] == 4
    grounded = VisionService.default_schema()["properties"]["findings"]["items"]["properties"]
    assert "maxItems" not in grounded["observation_facts"]
