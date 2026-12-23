from __future__ import annotations

from local_ai_hub.execution_admission import request_budgeted
from local_ai_hub.request_budget import current_execution_budget


class _KeywordBudgetService:
    config: dict[str, object] = {}

    @request_budgeted
    def run(self, *, execution_budget: dict[str, int | float] | None = None) -> dict[str, object]:
        budget = current_execution_budget()
        return {"success": True, "budget_active": budget is not None}


def test_keyword_execution_budget_creates_a_shared_request_scope() -> None:
    result = _KeywordBudgetService().run(
        execution_budget={"max_model_calls": 0, "timeout_seconds": 30},
    )

    assert result["success"] is True
    assert result["budget_active"] is True
    assert result["execution_budget"]["limits"]["max_model_calls"] == 0


def test_none_keyword_budget_keeps_unbudgeted_call_compatible() -> None:
    result = _KeywordBudgetService().run(execution_budget=None)

    assert result == {"success": True, "budget_active": False}
