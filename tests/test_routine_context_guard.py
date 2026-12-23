import test_context_delivery as support
from test_context_delivery import _Guard, _guarded_services, _request


def test_routine_task_context_skips_guard_and_unavailable_optional_memory(tmp_path, monkeypatch):
    root = tmp_path / "repository"
    root.mkdir()
    monkeypatch.setattr(support, "_TEST_ROOT", root)
    monkeypatch.setattr(support, "_TEST_STATE_DIR", tmp_path / "state")
    guard = _Guard()
    services = _guarded_services(guard)

    def unavailable(_request):
        raise OSError("memory unavailable")

    monkeypatch.setattr(services, "_adaptive_memory_revision", unavailable)
    monkeypatch.setattr(services, "_apply_context_preloads", lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError()))
    result = services.adaptive_context_pack(_request(enforce_guard=False), mode="adaptive")
    assert result["success"] is True, result
    assert result["guarded"] is False
    assert result["memory_revision_unavailable"] is True
    assert not guard.calls


def test_git_context_is_optional_for_routine_requests():
    from types import SimpleNamespace
    from unittest.mock import Mock
    from local_ai_hub.agent_context import ContextCompiler, ContextRequest

    compiler = ContextCompiler.__new__(ContextCompiler)
    split = Mock(side_effect=RuntimeError("unavailable"))
    compiler.git_change_service = SimpleNamespace(split_changes=split)
    warnings = []
    request = ContextRequest(task_id="task", root="repo", phase="edit", include_git_changes=False)
    assert compiler._git_change_context_element(request, warnings) is None
    split.assert_not_called()
    from dataclasses import replace
    assert compiler._git_change_context_element(replace(request, include_git_changes=True), warnings) is None
    split.assert_called_once_with("repo", mode="summary")


def test_resolved_memory_revision_is_not_read_again(tmp_path, monkeypatch):
    import test_context_delivery as support
    from dataclasses import replace

    root = tmp_path / "repository"
    root.mkdir()
    monkeypatch.setattr(support, "_TEST_ROOT", root)
    monkeypatch.setattr(support, "_TEST_STATE_DIR", tmp_path / "state")
    services = _guarded_services(_Guard())
    def unexpected(_request):
        raise AssertionError("revision read twice")
    monkeypatch.setattr(services, "_adaptive_memory_revision", unexpected)
    request = replace(_request(enforce_guard=False), memory_revision_resolved=True,
                      memory_revision="revision-1")
    result = services.adaptive_context_pack(request, mode="adaptive")
    assert result["success"] is True
    assert not result.get("memory_revision_unavailable", False)
    result = services.adaptive_context_pack(
        replace(request, memory_revision="", memory_revision_unavailable=True), mode="adaptive"
    )
    assert result["memory_revision_unavailable"] is True
    result = services.adaptive_context_pack(
        replace(request, memory_revision="", memory_revision_unavailable=True, enforce_guard=True),
        mode="adaptive",
    )
    assert result["stop_code"] == "context_memory_revision_unavailable"


def test_explicit_guard_unavailable_never_returns_repository_content(tmp_path):
    services = _guarded_services(_Guard())
    services.consistency_guard = None
    services._hybrid_context = lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError())
    result = services.adaptive_context_pack(_request(root=str(tmp_path)), mode="adaptive")
    assert result["stop_code"] == "context_guard_unavailable"
    assert result["success"] is False
    assert result["context"] == "" and result["evidence"] == []
