from types import SimpleNamespace

from local_ai_hub.service_eval import eval_drift, prompt_eval


def test_prompt_substitution_is_order_independent_and_non_recursive():
    template = "{{first}} / {second} / {missing}"
    variables = {"first": "{second}", "second": "value"}
    forward = prompt_eval(None, {"template": template, "variables": variables})
    reverse = prompt_eval(None, {"template": template, "variables": dict(reversed(list(variables.items())))})
    assert forward["rendered_prompt"] == "{second} / value / {missing}"
    assert reverse["rendered_prompt"] == forward["rendered_prompt"]


def test_prompt_preserves_unknown_double_braces_and_literal_values():
    result = prompt_eval(None, {"template": "{{unknown}} {x} {{x}}", "variables": {"x": r"\1 {unknown}"}})
    assert result["rendered_prompt"] == r"{{unknown}} \1 {unknown} \1 {unknown}"


def test_drift_rejects_nonfinite_and_failed_results_without_writing(tmp_path):
    service = SimpleNamespace(state_dir=tmp_path)
    for rate in (float("nan"), float("inf"), -1, True):
        result = eval_drift(service, {"current": {"summary": {"pass_rate": rate}}})
        assert result["error_code"] == "invalid_eval_result"
    assert not (tmp_path / "eval_history.json").exists()


def test_drift_new_model_is_baseline(tmp_path):
    service = SimpleNamespace(state_dir=tmp_path)
    def run(model, rate):
        return eval_drift(service, {"current": {"model": model, "summary": {"pass_rate": rate}}})
    assert run("one", 0.9)["status"] == "baseline"
    assert run("two", 0.1)["status"] == "baseline"
