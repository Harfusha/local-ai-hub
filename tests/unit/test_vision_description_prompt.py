from local_ai_hub.vision_request import build_vision_request


class _Policy:
    def apply_payload(self, model, payload, **kwargs):
        return payload, None


def _plan(**overrides):
    return build_vision_request(
        args=overrides.get("args", {}),
        model="local-vision",
        images=["cG5n"],
        prompt="Describe the colors",
        bundle_context=overrides.get("bundle_context", ""),
        model_context=None,
        model_policy=_Policy(),
        max_output_tokens=128,
    )


def test_plain_description_limits_unrequested_review_advice():
    plan = _plan()
    assert not isinstance(plan, dict)
    assert "plain image description" in plan.prompt_context
    assert "Do not infer accessibility, interaction, or runtime" in plan.prompt_context


def test_frontend_evidence_and_custom_schema_keep_their_contracts():
    assert "plain image description" not in _plan(bundle_context='{"dom": {}}').prompt_context
    assert "plain image description" not in _plan(args={"json_schema": {"type": "object"}}).prompt_context
