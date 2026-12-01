from __future__ import annotations

import tomllib
from pathlib import Path

from local_ai_hub.generator import (
    T19_RUNTIME_PARITY_CONTRACT,
    T21_HANDOFF_CONTRACT,
    generate_global_policy,
    generate_skill_markdown,
    write_all_generated,
)
from local_ai_hub.hardware import profile_overrides

ROOT = Path(__file__).resolve().parents[1]


def test_change_verification_workflow_records_receipt_before_completion():
    sdk = (ROOT / "docs" / "PYTHON_SDK.md").read_text(encoding="utf-8")
    row = next(line for line in sdk.splitlines() if line.startswith("| Verify"))

    assert "verify_receipt" in row
    assert "verify_completion" in row


def test_current_runtime_contract_matches_between_canonical_prompts(tmp_path: Path):
    install = (ROOT / "docs" / "INSTALL_PROMPT.md").read_text(encoding="utf-8")
    update = (ROOT / "docs" / "UPDATE_PROMPT.md").read_text(encoding="utf-8")
    config = {"models": {"fast_code": "qwen2.5-coder:7b"}}
    generated = generate_skill_markdown(config)
    write_all_generated(config, tmp_path)
    written_skill = (tmp_path / "skills/local-ai-orchestrator/SKILL.md").read_text(encoding="utf-8")
    assert install.split("## Agent instructions", 1)[1] == update.split("## Agent instructions", 1)[1]
    assert T19_RUNTIME_PARITY_CONTRACT in generated
    assert T19_RUNTIME_PARITY_CONTRACT in written_skill
    assert T21_HANDOFF_CONTRACT in generated
    assert "`preprocessing`" in T19_RUNTIME_PARITY_CONTRACT
    for prompt in (install, update):
        assert "(MCP_AND_AGENTS.md)" in prompt
        assert "(VERIFIED_EXECUTION.md)" in prompt
        assert "(PROJECT_CONFIGURATION.md)" in prompt
        assert "<!-- BEGIN LOCAL AI HUB TOOL POLICY -->" not in prompt


def test_profile_routing_summary_matches_between_canonical_prompts():
    for name in ("INSTALL_PROMPT.md", "UPDATE_PROMPT.md"):
        prompt = (ROOT / "docs" / name).read_text(encoding="utf-8")
        assert "(MODEL_CAPABILITIES.md)" in prompt
        assert "Local model routing starts" not in prompt
    resolved_routes = (
        "Model routes above are resolved from active config. Keep hard and extreme reasoning "
        "as distinct tiers; see `docs/MODEL_CAPABILITIES.md` for the full matrix."
    )
    default_config = tomllib.loads((ROOT / "defaults.toml").read_text(encoding="utf-8"))
    default_config["llama_cpp"]["mode"] = "on"
    assert resolved_routes in generate_global_policy(default_config)


def test_generated_policy_routes_match_each_supported_hardware_profile():
    for profile in ("integrated", "balanced", "high", "max"):
        models = profile_overrides(profile)["models"]
        config = {
            "server": {"auto_start_ollama": True},
            "models": models,
        }

        generated = generate_skill_markdown(config)
        expected_tiers = (
            f"- **Tiered local models:** `{models['background_code']}` for preprocessing, "
            f"`{models['fast_code']}` for quick/simple requests, "
            f"`{models['general']}` for ordinary tasks, "
            f"`{models['heavy_code']}` for more involved work, and "
            f"`{models['reasoning']}` for the hardest or highest-risk reasoning."
        )

        assert expected_tiers in generated, profile
        assert f"`{models['vision']}`" in generated, profile
