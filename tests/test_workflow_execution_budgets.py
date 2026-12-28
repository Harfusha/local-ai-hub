from local_ai_hub.execution_admission import request_budgeted
from local_ai_hub.request_budget import current_execution_budget
from local_ai_hub.service_code_assist import compress as compress_service
from local_ai_hub.services import LocalAIServices, ServiceCommandMixin
from types import SimpleNamespace


class Workflow:
    config = {"_execution_manifest": {}, "hardware": {"profile": "cpu"}}

    @request_budgeted
    def solve_repo(self, args):
        budget = current_execution_budget()
        self.observed_budget = budget
        for _ in range(4):
            budget.reserve("fixture", 100, 1300)
        return {"success": True}

    @request_budgeted
    def delegate_repo(self, args):
        budget = current_execution_budget()
        budget.reserve("fixture", 100, 4096)
        return {"success": True}

    @request_budgeted
    def generate_tests(self, args):
        current_execution_budget().reserve("fixture", 100, 1500)
        return {"success": True}


def test_cpu_profile_does_not_apply_single_call_budget_to_repository_workflows():
    service = Workflow()
    result = service.solve_repo({"task": "inspect"})
    assert result["success"]
    assert service.observed_budget.snapshot()["usage"]["model_calls"] == 4
    assert service.delegate_repo({"task": "inspect"})["success"]
    assert service.generate_tests({"symbol": "example"})["success"]


def test_explicit_workflow_budget_still_limits_nested_calls():
    result = Workflow().solve_repo({"execution_budget": {"max_model_calls": 1}})
    assert not result["success"]
    assert result["execution_budget"]["usage"]["model_calls"] == 1


def test_compression_maps_and_reduces_with_a_shared_budget():
    class Compression:
        config = {"_execution_manifest": {}, "models": {"general": "fixture"},
                  "token_saving": {"compression_chunk_tokens": 512}}
        deterministic = None

        class artifacts:
            @staticmethod
            def compact(result, **kwargs):
                return result

        @request_budgeted
        def compress(self, args):
            self.observed_budget = current_execution_budget()
            return compress_service(self, args)

        def _generate(self, model, prompt, system, max_tokens, temperature, **kwargs):
            current_execution_budget().reserve(model, 100, max_tokens)
            return {"success": True, "text": "summary", "model": model}

    service = Compression()
    result = service.compress({"text": "word " * 900, "target_tokens": 900})
    assert result["success"]
    assert service.observed_budget.snapshot()["usage"]["model_calls"] > 2


def test_assist_and_speculative_draft_use_their_workflow_limits():
    class Assistance:
        config = {"_execution_manifest": {}, "hardware": {"profile": "cpu"}}

        @request_budgeted
        def assist(self, args):
            current_execution_budget().reserve("fixture", 100, args["max_tokens"])
            return {"success": True}

        @request_budgeted
        def speculative_draft(self, args):
            for output in (1024, 2048, 512):
                current_execution_budget().reserve("fixture", 100, output)
            return {"success": True}

    service = Assistance()
    assert service.assist({"max_tokens": 512})["success"]
    assert service.speculative_draft({"smart_review": True})["success"]


def test_batch_delegation_shares_a_multi_item_budget():
    class Batch(ServiceCommandMixin):
        config = {"_execution_manifest": {}, "hardware": {"profile": "cpu"}}
        router = SimpleNamespace(classify=lambda *args: {"model": "fixture"})
        scheduler = SimpleNamespace(status=lambda: {})

        @request_budgeted
        def batch_delegate(self, args):
            self.observed_budget = current_execution_budget()
            return super().batch_delegate(args)

        @request_budgeted
        def delegate(self, args, **kwargs):
            current_execution_budget().reserve("fixture", 100, 4096)
            return {"success": True}

    service = Batch()
    result = service.batch_delegate({"tasks": [{"task": str(i)} for i in range(16)]})
    assert result["success"]
    assert service.observed_budget.snapshot()["usage"]["model_calls"] == 16


def test_conversation_uses_saved_output_limit():
    class Conversation:
        config = {"_execution_manifest": {}, "hardware": {"profile": "cpu"}}

        @request_budgeted
        def continue_conversation(self, args):
            current_execution_budget().reserve("fixture", 100, 8192)
            return {"success": True}

    assert Conversation().continue_conversation({"conversation_id": "fixture"})["success"]


def test_real_solve_entrypoint_shares_budget_with_pipeline_stages():
    service = LocalAIServices.__new__(LocalAIServices)
    service.config = {"_execution_manifest": {}, "hardware": {"profile": "cpu"}}

    observed = []

    def solve(args):
        observed.append(current_execution_budget())
        for output in (650, 1300, 750):
            current_execution_budget().reserve("fixture", 100, output)
        return {"success": True, "task": args["task"]}

    service.pipeline = SimpleNamespace(solve_repo=solve)
    result = service.solve_repo({"task": "inspect"})
    assert result["success"]
    assert observed[0].snapshot()["usage"]["model_calls"] == 3
    limited = service.solve_repo({"task": "inspect", "execution_budget": {"max_model_calls": 1}})
    assert not limited["success"]


def test_generate_tests_allows_configured_fallback_attempts():
    class Generator:
        config = {"_execution_manifest": {}, "resilience": {"max_model_fallbacks": 2}}

        @request_budgeted
        def generate_tests(self, args):
            budget = current_execution_budget()
            for index in range(3):
                budget.reserve(str(index), 100, 1500, retry=index > 0)
            return {"success": True}

    assert Generator().generate_tests({"symbol": "fixture"})["success"]
