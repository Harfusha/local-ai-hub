from local_ai_hub.execution_admission import request_budgeted
from local_ai_hub.request_budget import current_execution_budget
from local_ai_hub.services import LocalAIServices, ServiceDelegationMixin


def test_budget_decoration_is_idempotent_for_registered_services():
    assert LocalAIServices.reason is ServiceDelegationMixin.reason
    assert request_budgeted(LocalAIServices.reason) is LocalAIServices.reason


def test_distinct_nested_operations_share_the_request_budget():
    class Service:
        config = {"_execution_manifest": {}}

        @request_budgeted
        def inner(self):
            return {"success": True, "same_budget": current_execution_budget() is self.budget}

        @request_budgeted
        def outer(self):
            self.budget = current_execution_budget()
            return self.inner()

    service = Service()
    result = service.outer()
    assert result["success"] and result["same_budget"]
    assert service.budget is not None


def test_direct_positional_output_ceiling_matches_keyword():
    class Service:
        config = {"_execution_manifest": {}}

        @request_budgeted
        def reason(self, prompt, max_tokens):
            return current_execution_budget().snapshot()["limits"]

    service = Service()
    positional = service.reason("hello", 17)
    keyword = service.reason("hello", max_tokens=17)
    assert positional == keyword
    assert positional["max_output_tokens"] < service.reason("hello", 170)["max_output_tokens"]
