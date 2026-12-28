from types import SimpleNamespace

from local_ai_hub.services import LocalAIServices


def test_affected_run_forwards_verification_choice():
    calls = []

    def run(command, root, **kwargs):
        calls.append((command, root, kwargs))
        return {"success": True}

    service = SimpleNamespace(
        config={},
        agent_state=None,
        commands=SimpleNamespace(run=run),
        _authorize_command_action=lambda *a, **k: None,
        affected_tests=lambda *a, **k: {"success": True, "suggested_command": "pytest -q"},
    )
    for options in ({}, {"record_verification": False}, {"record_verification": True}):
        result = LocalAIServices.command(service, {
            "action": "run_affected", "root": "project", "task_id": "task",
            "criterion": "tests", **options,
        })
        assert result["success"]
    assert [call[2]["record_verification"] for call in calls] == [None, False, True]
    assert all(call[2]["criterion"] == "tests" for call in calls)
