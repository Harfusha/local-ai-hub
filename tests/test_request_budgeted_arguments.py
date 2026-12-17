import pytest

from local_ai_hub.execution_admission import request_budgeted
from local_ai_hub.request_budget import current_execution_budget


class DirectGeneration:
    config = {"_execution_manifest": {}}

    @request_budgeted
    def reason(self, prompt, max_tokens=0):
        return current_execution_budget().snapshot()["limits"]["max_output_tokens"]


@pytest.mark.parametrize("positional", [False, True])
def test_direct_generation_respects_explicit_output_ceiling(positional):
    service = DirectGeneration()
    actual = service.reason("example", 333) if positional else service.reason("example", max_tokens=333)
    assert actual == 333


def test_explicit_budget_still_limits_generation_ceiling():
    from local_ai_hub.request_budget import ExecutionBudget

    budget = ExecutionBudget.from_request({}, {
        "max_tokens": 333, "execution_budget": {"max_output_tokens": 111},
    })
    assert budget.snapshot()["limits"]["max_output_tokens"] == 111
