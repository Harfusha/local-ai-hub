from pathlib import Path

from local_ai_hub.hardware import profile_overrides


ROOT = Path(__file__).resolve().parents[1]


def test_prompt_role_matrix_matches_hardware_profiles() -> None:
    model_doc = (ROOT / "docs" / "MODEL_CAPABILITIES.md").read_text(encoding="utf-8")
    roles = ("background_code", "fast_code", "heavy_code", "reasoning", "general", "vision")
    for profile in ("cpu", "integrated", "low", "balanced", "medium", "high", "max"):
        configured = profile_overrides(profile)["models"]
        values = (profile, *(configured[role] for role in roles))
        row = "| " + " | ".join(f"`{value}`" if value else "—" for value in values) + " |"
        assert row in model_doc, profile
    for name in ("INSTALL_PROMPT.md", "UPDATE_PROMPT.md"):
        prompt = (ROOT / "docs" / name).read_text(encoding="utf-8")
        assert "[Model capabilities](MODEL_CAPABILITIES.md)" in prompt
        assert "Do not copy a static catalog or a hardware-profile model table" in prompt
        assert "Local model routing starts" not in prompt


def test_agents_profile_routes_match_hardware() -> None:
    agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    routing = next(line for line in agents.splitlines() if line.startswith("Local model policy:"))

    assert "Model routing follows the active hardware profile and user overrides" in routing
    assert "consult `docs/MODEL_CAPABILITIES.md` for foreground role targets" in routing
    assert "Routing targets do not prove installed-model availability" in routing
