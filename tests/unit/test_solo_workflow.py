import json

from local_ai_hub.repo_plan import host_hooks


def _event(root, event, *, prompt=None, host="opencode"):
    payload = {
        "hook_event_name": event,
        "session_id": "solo-workflow-test",
        "cwd": str(root),
    }
    if prompt is not None:
        payload["prompt"] = prompt
    return host_hooks.handle_host_event(root, host, payload)


def test_routine_solo_prompt_does_not_require_tracking_or_repeat_warmup(tmp_path):
    session = _event(tmp_path, "SessionStart")
    prompt = _event(tmp_path, "UserPromptSubmit", prompt="What is 2 + 2?")

    context = session["additionalContext"]
    assert "Routine solo work does not need plans, Agent OS tasks, checkpoints or receipts" in context
    assert "verify_completion" not in context
    assert prompt == {}


def test_formally_tracked_plan_is_not_injected_on_every_prompt(tmp_path):
    plans_dir = tmp_path / ".local-ai-hub" / "plans"
    plans_dir.mkdir(parents=True)
    (plans_dir / "tracked.plan.json").write_text(json.dumps({
        "id": "tracked-plan",
        "lifecycle": "active",
        "description": "Explicitly tracked work",
        "tasks": {"task-1": {"work_status": "in_progress", "description": "Implement change"}},
    }), encoding="utf-8")

    session = _event(tmp_path, "SessionStart")
    prompt = _event(tmp_path, "UserPromptSubmit", prompt="Continue tracked task")

    assert "tracked-plan" not in session["additionalContext"]
    assert prompt == {}
    assert json.loads((plans_dir / "tracked.plan.json").read_text(encoding="utf-8"))["id"] == "tracked-plan"


def test_codex_only_provides_guidance_at_session_start(tmp_path, monkeypatch):
    lookups = []
    monkeypatch.setattr(
        host_hooks,
        "_host_context_guidance",
        lambda: lookups.append("guidance") or "Use Hub evidence when useful.",
    )

    session = _event(tmp_path, "SessionStart", host="codex")
    prompt = _event(tmp_path, "UserPromptSubmit", prompt="What is 2 + 2?", host="codex")

    session_context = session["hookSpecificOutput"]["additionalContext"]
    assert session_context == "Use Hub evidence when useful."
    assert prompt == {}
    assert lookups == ["guidance"]
