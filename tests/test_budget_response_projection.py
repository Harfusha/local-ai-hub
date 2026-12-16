from local_ai_hub.execution_admission import request_budgeted


class Service:
    config = {"_execution_manifest": {}}

    @request_budgeted
    def inner(self):
        return {"success": True}

    @request_budgeted
    def run(self, args):
        return {"success": True, "inner": self.inner()}


def test_default_budget_is_enforced_without_repeated_response_snapshots():
    service = Service()
    result = service.run({})
    assert result == {"success": True, "inner": {"success": True}}

    explicit = service.run({"execution_budget": {"timeout_seconds": 10}})
    assert explicit["execution_budget"]["limits"]["timeout_seconds"] == 10
    assert "execution_budget" not in explicit["inner"]
