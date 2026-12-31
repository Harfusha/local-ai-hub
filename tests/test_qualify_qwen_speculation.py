import hashlib
import json

import pytest

from tools.model_training.qualify_qwen_speculation import run_paired_speculation


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":")).encode()).hexdigest()


@pytest.fixture
def setup():
    identity = {key + "_sha256": char * 64 for key, char in zip(
        ("target", "draft", "runtime", "hardware", "generation"), "abcde", strict=True)}
    cases = [{"id": "cz-1", "language": "cs", "messages": [{"role": "user", "content": "fixture"}],
              "expected": {"answer": "source"}, "required_facts": [{"field": "answer", "value": "source"}]}]
    schema = {"type": "object", "required": ["answer"], "properties": {"answer": {"type": "string"}}}

    def execute(case, mode):
        assert set(case) == {"id", "language", "messages"}
        draft = mode == "with_draft"
        return {"identity": {**identity, "draft_sha256": identity["draft_sha256"] if draft else None},
                "input_sha256": fingerprint(case["messages"]), "elapsed_ms": 30 if draft else 50,
                "ttft_ms": 10, "response": {"choices": [{"message": {"content": '{"answer":"source"}'},
                                                         "finish_reason": "stop"}],
                "timings": {"draft_n": 4 if draft else 0, "draft_n_accepted": 3 if draft else 0,
                            "predicted_n": 5, "predicted_ms": 20, "prompt_ms": 5}}}

    return dict(cases=cases, output_schema=schema, identity=identity, admitted=lambda *_: True,
                execute=execute, evidence_class="synthetic-fixture")


def test_paired_measurement_never_qualifies(setup):
    result = run_paired_speculation(**setup)
    assert result["overall"]["with_draft"]["acceptance_rate"] == .75
    assert result["overall"]["target_only"]["acceptance_rate"] is None
    assert result["by_language"]["cs"]["with_draft"]["exact_match_rate"] == 1
    assert result["qualified"] is False and result["activated"] is False
    assert result["evidence_class"] == "synthetic-fixture"


@pytest.mark.parametrize("corruption", ["identity", "input", "counters", "nan"])
def test_rejects_unbound_or_invalid_native_evidence(setup, corruption):
    original = setup["execute"]

    def execute(case, mode):
        result = original(case, mode)
        if corruption == "identity":
            result["identity"]["target_sha256"] = "0" * 64
        elif corruption == "input":
            result["input_sha256"] = "0" * 64
        elif corruption == "counters":
            result["response"]["timings"]["draft_n_accepted"] = 1
        else:
            result["elapsed_ms"] = float("nan")
        return result

    with pytest.raises(ValueError):
        run_paired_speculation(**{**setup, "execute": execute})


def test_denial_prevents_runtime_call(setup):
    def forbidden(*args):
        pytest.fail("runtime called without admission")

    with pytest.raises(RuntimeError, match="admission"):
        run_paired_speculation(**{**setup, "admitted": lambda *_: False, "execute": forbidden})


def test_trailing_json_is_not_schema_valid(setup):
    original = setup["execute"]

    def execute(case, mode):
        result = original(case, mode)
        result["response"]["choices"][0]["message"]["content"] += " extra"
        return result

    result = run_paired_speculation(**{**setup, "execute": execute})
    assert result["overall"]["with_draft"]["schema_pass_rate"] == 0
    assert result["overall"]["with_draft"]["required_fact_recall"] == 0
