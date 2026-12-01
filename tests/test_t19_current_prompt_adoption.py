"""Install/update prompts link current contracts instead of copying runtime manuals."""
from pathlib import Path
import re

import pytest

ROOT = Path(__file__).resolve().parents[1]
PROMPTS = ("INSTALL_PROMPT.md", "UPDATE_PROMPT.md")


@pytest.mark.parametrize("name", PROMPTS)
def test_operator_prompt_links_canonical_runtime_contracts(name: str) -> None:
    prompt = (ROOT / "docs" / name).read_text(encoding="utf-8")
    links = set(re.findall(r"\]\(([^)]+)\)", prompt))
    required = {
        "MCP_AND_AGENTS.md", "MODEL_CAPABILITIES.md", "PROJECT_CONFIGURATION.md",
        "VERIFIED_EXECUTION.md", "OPERATIONS.md", "PROVIDER_INTEGRATION_MATRIX.md",
    }
    assert required <= links
    assert all((ROOT / "docs" / target).is_file() for target in required)
    assert "<!-- BEGIN LOCAL AI HUB TOOL POLICY -->" not in prompt
    assert "Local model routing starts" not in prompt


@pytest.mark.parametrize("name", PROMPTS)
def test_operator_prompt_preserves_installation_evidence_and_permission_boundary(name: str) -> None:
    prompt = (ROOT / "docs" / name).read_text(encoding="utf-8")
    assert "tools/hubctl.py generate --install" in prompt
    assert "live" in prompt and "schema" in prompt
    assert "preserve unrelated host instructions" in prompt
    assert "unavailable tool" in prompt and "fabricate a task/receipt" in prompt
    assert "not proof of host connection" in prompt
    assert "Never" in prompt and "host permission" in prompt


def test_both_prompts_share_the_agent_instruction_entrypoint() -> None:
    sections = [
        (ROOT / "docs" / name).read_text(encoding="utf-8").split("## Agent instructions", 1)[1]
        for name in PROMPTS
    ]
    assert sections[0] == sections[1]
