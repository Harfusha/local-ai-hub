from types import SimpleNamespace
from unittest.mock import Mock

from local_ai_hub.app_status import AppStatusMixin


def test_agent_state_counts_distinguish_zero_missing_and_failed():
    failed = Mock(side_effect=RuntimeError("unavailable"))
    app = SimpleNamespace(
        agent_state=SimpleNamespace(enabled=True),
        agent_tasks=SimpleNamespace(count=lambda *args, **kwargs: 0),
        agent_incidents=SimpleNamespace(summary_count=failed),
        agent_learning=None,
        agent_memory=SimpleNamespace(count=lambda: 0),
        config={},
    )
    result = AppStatusMixin._agent_state_summary(app)
    assert result["status"] == "degraded"
    assert result["active_tasks_count"] == result["tasks_count"] == 0
    assert result["memory_records_count"] == 0
    assert result["incidents_count"] is result["candidates_count"] is None
    failed.assert_called_once()


def test_agent_state_disabled_differs_from_unavailable():
    assert AppStatusMixin._agent_state_summary(SimpleNamespace()) == {"enabled": None, "status": "unavailable"}
    assert AppStatusMixin._agent_state_summary(
        SimpleNamespace(agent_state=SimpleNamespace(enabled=False))
    ) == {"enabled": False}
