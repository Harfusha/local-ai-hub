"""Regression coverage for DecisionInput validation immutability."""

import pytest

from local_ai_hub.laya_decisions import DecisionInput


@pytest.mark.parametrize("factory", [
    lambda state, content: DecisionInput(state=state, training_content=content),
    lambda state, content: DecisionInput.from_mapping({
        "state": state,
        "training_content": content,
    }),
])
def test_validated_state_cannot_be_mutated_after_validation(factory):
    decision = factory(
        {"route": "local"},
        {"task_input": "Authorization: Bearer original-secret"},
    )
    with pytest.raises(TypeError):
        decision.state["route"] = "invalid value"
    assert decision.model_state()["route"] == "local"


@pytest.mark.parametrize("factory", [
    lambda state, content: DecisionInput(state=state, training_content=content),
    lambda state, content: DecisionInput.from_mapping({
        "state": state,
        "training_content": content,
    }),
])
def test_validated_training_content_cannot_bypass_redaction(factory):
    decision = factory(
        {"route": "local"},
        {"task_input": "Authorization: Bearer original-secret"},
    )
    with pytest.raises(TypeError):
        decision.training_content["task_input"] = "Authorization: Bearer injected-secret"
    model_state = decision.model_state()
    assert model_state["raw_task_input"] == "Authorization: [REDACTED]"
    assert "injected-secret" not in repr(model_state)
