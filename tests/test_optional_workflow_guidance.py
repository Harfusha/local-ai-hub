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
    assert "Use authorized native tools for inherently native" in policy
    assert "After edits, run the applicable indexed" not in skill
    assert "Before native discovery or validation" not in skill
    assert "native source reads only for unavailable or inherently native operations" in skill
    assert "call `local_ai_repo(action=\"context\", mode=\"adaptive\")` once" not in context_pack_guidance()
    assert "terminal=true" in policy and "retryable=false" in policy


def test_routine_native_checks_do_not_require_hub_audit_records():
    from local_ai_hub.generator import generate_global_policy

    policy = generate_global_policy({})
    assert "Before native discovery or validation retain" not in policy
    assert "For formal audits, retain relevant Hub action" in policy
    assert "`terminal=true`" in policy and "`retryable=false`" in policy
    assert "A Hub-classified unknown command requires" not in generate_skill_markdown({})
    assert "Respect explicit policy denials and native-tool permissions" in generate_skill_markdown({})


def test_global_policy_does_not_repeat_workflow_recipes():
    policy = generate_global_policy({})
    assert "Recipe \u2014 Explore" not in policy
    assert "Recipe \u2014 Agent OS" not in policy
    assert "Optional Hub routes" not in policy
    assert "terminal=true" in policy and "retryable=false" in policy


def test_global_policy_points_to_skill_for_detailed_triggers():
    from local_ai_hub.generator import generate_global_policy, generate_skill_markdown

    policy = generate_global_policy({})
    assert "Trigger map:" not in policy
    assert "Detailed triggers live in the installed local-ai-orchestrator skill" in policy
    assert "Trigger map:" in generate_skill_markdown({})
