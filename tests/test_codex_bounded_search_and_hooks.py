from pathlib import Path

from local_ai_hub.project_config import resolve_project_context
from local_ai_hub.repo_plan.host_hooks import handle_host_event
from local_ai_hub.repo_tools import RepositoryTools


def test_root_ranks_before_resolving_unselected_git_files(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    settings = resolve_project_context(root, root / "state").settings
    selected = root / "target.py"
    selected.write_text("answer = 42", encoding="utf-8")
    other = root / "irrelevant.py"
    original = Path.resolve

    def checked(path, *args, **kwargs):
        assert path != other
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", checked)
    paths = RepositoryTools({})._iter_project_search_files(
        root, settings, 25, git_inventory=[other, selected], candidate_limit=1,
        candidate_priority_terms=["target"], search_scope=root,
    )
    assert list(paths) == [selected]


def test_codex_lease_advice_survives_context_limit(tmp_path, monkeypatch):
    monkeypatch.setattr("local_ai_hub.repo_plan.host_hooks._host_context_guidance", lambda: "x" * 512)
    result = handle_host_event(tmp_path, "codex", {
        "hook_event_name": "SubagentStart", "session_id": "test", "cwd": str(tmp_path),
    })
    context = result["hookSpecificOutput"]["additionalContext"]
    assert len(context) <= 512
    assert "Respect active task lease boundaries." in context
