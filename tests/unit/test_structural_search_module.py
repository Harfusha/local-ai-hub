from types import SimpleNamespace
from pathlib import Path

import pytest

from local_ai_hub.services import ServiceRepositoryMixin
from local_ai_hub.structural_search import search_structurally


def test_extracted_search_finds_python_declaration_in_requested_file(tmp_path: Path) -> None:
    (tmp_path / "example.py").write_text(
        "async def actual():\n    return 1\n", encoding="utf-8"
    )

    result = search_structurally(
        str(tmp_path),
        "fn:actual",
        path="example.py",
        max_results=30,
        is_symlink_or_reparse_point=lambda _path: False,
    )

    assert result["success"] is True
    assert result["count"] == 1
    assert result["matches"][0]["line"] == 1


def test_service_structural_search_returns_retryable_error_on_memory_error() -> None:
    def search(*_args, **_kwargs):
        raise MemoryError

    service = SimpleNamespace(
        deterministic=SimpleNamespace(structural_search=search),
        deterministic_operation=lambda _operation, _root, _params, compute, **_kwargs: compute(),
    )

    result = ServiceRepositoryMixin.structural_search(service, ".", "fn:target")

    assert result == {
        "success": False,
        "error": "Structural search exceeded available memory",
        "error_code": "resource_exhausted",
        "status_code": 503,
        "terminal": False,
        "retryable": True,
    }


def test_split_changes_returns_retryable_error_when_task_projection_is_unavailable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    class TaskStore:
        def list_tasks(self, **_kwargs):
            raise RuntimeError("projection database is locked")

    monkeypatch.setattr("local_ai_hub.repository_scope.authorized_repository_root", lambda _config, root: root)
    result = ServiceRepositoryMixin.split_changes(
        SimpleNamespace(config={}, task_store=TaskStore()), str(tmp_path),
    )

    assert result == {
        "success": False,
        "error": "Task scope projection is temporarily unavailable",
        "status_code": 503,
        "terminal": False,
        "retryable": True,
    }
