from local_ai_hub.generator import (
    context_pack_guidance,
    generate_global_policy,
    generate_skill_markdown,
)


def test_generated_guidance_does_not_require_routine_hub_rituals():
    policy = generate_global_policy({})
    skill = generate_skill_markdown({})
    assert "MANDATORY LOCAL AI HUB PRIORITIZATION" not in policy
    assert "MUST prioritize" not in policy
    assert "Ordinary local work may use authorized native tools directly" in policy
    assert "After edits, run the applicable indexed" not in skill
    assert "call `local_ai_repo(action=\"context\", mode=\"adaptive\")` once" not in context_pack_guidance()
    assert "terminal=true" in policy and "retryable=false" in policy
