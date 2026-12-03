from __future__ import annotations

from types import SimpleNamespace

from local_ai_hub import mcp_server
from local_ai_hub.features import FeatureSet


def test_assist_refresh_keeps_repo_schema_compact_after_batch_projection(monkeypatch):
    old_features = SimpleNamespace(assist_manifest={"generation_id": "old"}, batch_replacement=False)
    new_features = SimpleNamespace(assist_manifest={"generation_id": "new"}, batch_replacement=False)
    repo_tool = SimpleNamespace(parameters={})
    registered_tools = {"local_ai_repo": repo_tool}
    schema_modes: list[bool] = []

    def schema_for_repo(_tool_name, _features, *, compact=False):
        schema_modes.append(compact)
        return {"properties": {"action": {"enum": ["search"]}}, "compact": compact}

    def repo_callable(action: str):
        return {"success": True}

    monkeypatch.setattr(mcp_server, "CFG", object())
    monkeypatch.setattr(mcp_server, "FEATURES", old_features)
    monkeypatch.setattr(mcp_server, "_ALL_REGISTERED_TOOLS", registered_tools)
    monkeypatch.setattr(mcp_server, "mcp", SimpleNamespace(
        _tool_manager=SimpleNamespace(_tools=registered_tools),
    ))
    monkeypatch.setattr(mcp_server, "local_ai_repo", repo_callable)
    monkeypatch.setattr(mcp_server, "_client_adapter", SimpleNamespace(
        capabilities=SimpleNamespace(compact_mcp_schemas=True),
        mutate_tool_description=lambda _name, description: description,
    ))
    monkeypatch.setattr(mcp_server, "_desc_repo", lambda: "repo")
    monkeypatch.setattr(mcp_server, "_desc_task", lambda: "task")
    monkeypatch.setattr(mcp_server, "operation_tool_input_schema", schema_for_repo)
    monkeypatch.setattr(mcp_server, "operation_tool_output_schema", lambda *_args: {})
    monkeypatch.setattr(mcp_server, "_repo_action_type", lambda _features: str)
    monkeypatch.setattr(
        "local_ai_hub.config.refresh_mcp_host_snapshot",
        lambda *_args, **_kwargs: False,
    )
    monkeypatch.setattr(FeatureSet, "from_config", classmethod(lambda cls, _config: new_features))

    assert mcp_server._refresh_assist_capability_projection() is True

    assert schema_modes == [True, True]
    assert repo_tool.parameters["compact"] is True
