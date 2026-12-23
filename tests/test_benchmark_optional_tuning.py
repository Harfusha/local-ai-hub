import pytest

from local_ai_hub.services import ServiceDelegationMixin


def test_benchmark_without_configured_models_does_not_claim_success():
    class Service(ServiceDelegationMixin):
        config = {"models": {}}

        def _generate(self, *_args, **_kwargs):
            pytest.fail("No model should be called")

    result = Service().benchmark()
    assert result["success"] is False
    assert result["operation_not_started"] is True
    assert result["error_code"] == "benchmark_no_configured_models"
    assert result["results"] == []


@pytest.mark.parametrize("success", [True, False])
def test_benchmark_preserves_result_when_tuning_status_is_unavailable(success):
    class BrokenTuner:
        def observe(self, *_args):
            raise RuntimeError("unavailable")

        def stats(self):
            raise RuntimeError("unavailable")

    class Service(ServiceDelegationMixin):
        config = {"models": {"fast_code": "fixture"}}
        tuner = BrokenTuner()

        def _generate(self, model, *_args, **_kwargs):
            return {"success": success, "model": model, **({"text": "OK"} if success else {"error": "failed"})}

    result = Service().benchmark()
    assert result["success"] is success
    assert result["results"][0]["success"] is success
    assert result["autotune"] == {"available": False}


@pytest.mark.parametrize("flag", ["output_truncated", "partial", "outcome_unknown"])
def test_benchmark_does_not_observe_incomplete_generation(flag):
    from local_ai_hub.service_delegation import ServiceDelegationMixin

    observed = []
    class Tuner:
        def observe(self, *args):
            observed.append(args)
        def stats(self):
            return {}

    class Service(ServiceDelegationMixin):
        config = {"models": {"fast_code": "a"}}
        tuner = Tuner()
        def _generate(self, *args, **kwargs):
            return {"success": True, flag: True}

    result = Service().benchmark()
    assert result["success"] is False
    assert result["results"][0]["success"] is False
    assert not observed


def test_benchmark_preserves_prior_results_after_provider_exception():
    from local_ai_hub.service_delegation import ServiceDelegationMixin

    calls = []
    class Service(ServiceDelegationMixin):
        config = {"models": {"fast_code": "a", "heavy_code": "b", "reasoning": "c"}}
        tuner = None
        def _generate(self, model, *args, **kwargs):
            calls.append(model)
            if model == "b":
                raise TimeoutError("private provider details")
            return {"success": True, "model": model, "text": "OK"}

    result = Service().benchmark()
    assert calls == ["a", "b"]
    assert result["success"] is False
    assert result["outcome_unknown"] is True
    assert result["retryable"] is False
    assert [row["success"] for row in result["results"]] == [True, False]
    assert "private provider details" not in str(result)
