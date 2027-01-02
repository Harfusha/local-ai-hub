from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
HOST_COMMAND_POLICY = (
    "ordinary bounded source edits in your assigned write scope",
    "unless an explicit user or project instruction requires Hub",
    "If the live schema has no action for an operation",
    "known unavailable or nonessential",
    "do not call Hub just to obtain a failure",
    "stop only that operation",
    "`request_not_sent=true` or `operation_not_started=true` proving no dispatch",
    "`terminal=true`, `retryable=false` and `mutation_applied=false` proving terminal nonmutation",
    "authoritative resolution proving no effect and no pending dispatch",
    "Timeout, file absence and bare HTTP status are not proof",
    "do independent work without repeating the mutation until resolved",
    "Never bypass an explicit denial, authorization, ownership, a required Hub action or cancellation",
)


def test_native_fallback_policy_distinguishes_unknown_commands_and_is_synced() -> None:
    for relative_path in ("docs/INSTALL_PROMPT.md", "docs/UPDATE_PROMPT.md"):
        contents = (ROOT / relative_path).read_text(encoding="utf-8")
        assert "(MCP_AND_AGENTS.md)" in contents
        assert "Never claim that an unavailable tool ran" in contents
    project_policy = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert "Load the installed `local-ai-orchestrator` skill when available" in project_policy
    assert "A clone does not imply" in project_policy
    from local_ai_hub.generator import (
        generate_antigravity_instructions, generate_antigravity_skill_policy,
        generate_autosetup_policy, generate_codex_plugin_policy,
        generate_global_policy, generate_skill_markdown, generate_skill_references,
        generate_token_economy_policy,
    )
    for cfg in ({}, {"models": {"fast_code": "fixture-text"}, "features": {"batch_replacement": True}}):
        references = generate_skill_references(cfg)
        # Each standalone policy that may be loaded by an agent must carry the
        # same safe direct-native and exact nonmutation fallback contract.
        for policy in (
            generate_skill_markdown(cfg), generate_global_policy(cfg),
            generate_antigravity_instructions(cfg),
            generate_autosetup_policy(ROOT / "skills"), generate_antigravity_skill_policy(),
            generate_codex_plugin_policy(), references["tools.md"], references["workflows.md"],
        ):
            for required_text in HOST_COMMAND_POLICY:
                assert required_text in policy
            normalized = policy.casefold()
            for contradictory in (
                "native fallback requires explicit `terminal=true` and `retryable=false`",
                "native fallback after an advertised action requires explicit",
                "fallback requires `terminal=true` and `retryable=false`, except",
                "fallback only when the result has `terminal=true` and `retryable=false`",
            ):
                assert contradictory not in normalized
            assert "positively read-only transport failure" in policy
            assert "`outcome_unknown=true` or `in_progress=true`" in policy
        compact = generate_token_economy_policy(cfg)
        # Keep the existing 1000-byte global token-economy budget while
        # retaining the same authorization and unresolved-mutation semantics.
        assert len(compact.encode("utf-8")) <= 1000
        for required_text in (
            "Authorized native for bounded owned edits unless Hub explicitly required",
            "known unavailable/nonessential", "Required unavailable stays blocked",
            "read-only transport failure", "proven no dispatch",
            "`request_not_sent=true` or `operation_not_started=true`",
            "`terminal=true`, `retryable=false`, `mutation_applied=false`",
            "authoritative no effect and no pending dispatch",
            "outcome_unknown/in_progress/conflicts", "timeout/file absence/HTTP defaults alone: never repeat",
            "No denial/authorization/ownership/required-action/cancellation bypass",
        ):
            assert required_text in compact
        assert "For `outcome_unknown` or `in_progress`, do independent work without polling or repeating the same operation." in generate_skill_markdown(cfg)
