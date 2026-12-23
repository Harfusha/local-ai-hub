from local_ai_hub.budget import RootFamilyBudget
from local_ai_hub.mcp_tools_task import _task_reservation_scope


def test_task_reservations_only_coalesce_identical_requests():
    budget = RootFamilyBudget(default_limit=100, max_active_scopes=2)
    first = _task_reservation_scope("task", "review", {"task": "first", "context": "private"})
    same = _task_reservation_scope("task", "review", {"context": "private", "task": "first"})
    other = _task_reservation_scope("task", "review", {"task": "second", "context": "private"})
    assert first == same and first != other and "private" not in first
    assert budget.reserve("root", scope=first, owner="one", output_tokens=10)["status"] == "accepted"
    assert budget.reserve("root", scope=same, owner="two", output_tokens=10)["status"] == "coalesced"
    assert budget.reserve("root", scope=other, owner="three", output_tokens=10)["status"] == "accepted"
