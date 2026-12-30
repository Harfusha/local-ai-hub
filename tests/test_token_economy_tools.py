from __future__ import annotations

import io
import json
import os
import sys
import runpy
from unittest.mock import Mock
from pathlib import Path

import pytest

from local_ai_hub.token_economy import (
    count_tokens,
    filter_and_print_trimmed,
    generate_repo_map,
    strip_ansi,
    tokcount_main,
    trim_run_main,
    repo_map_main,
)
from local_ai_hub.generator import (
    context_economy_contract,
    generate_token_economy_policy,
    TOKEN_ECONOMIZER_SKILL_MD,
    write_all_generated,
)
from tools.clean import clean


def test_importing_cli_does_not_fetch_tokenizer(monkeypatch):
    tokenizer = Mock()
    monkeypatch.setitem(sys.modules, 'tiktoken', tokenizer)
    runpy.run_path(str(Path(__file__).parents[1] / 'src' / 'local_ai_hub' / 'token_economy.py'))
    tokenizer.get_encoding.assert_not_called()


def test_strip_ansi():
    ansi_str = "\x1b[31;1mERROR:\x1b[0m \x1b[32mFile saved\x1b[0m"
    assert strip_ansi(ansi_str) == "ERROR: File saved"
    assert strip_ansi("clean text") == "clean text"


def test_count_tokens():
    text = "def calculate_sum(a: int, b: int) -> int:\n    return a + b\n"
    lines, words, chars, o200k, cl100k = count_tokens(text)
    assert lines >= 2
    assert words >= 6
    assert chars == len(text)
    assert o200k > 0
    assert cl100k > 0

    assert count_tokens("") == (0, 0, 0, 0, 0)


def test_tokcount_main(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture):
    f = tmp_path / "sample.py"
    f.write_text("print('hello world')\n", encoding="utf-8")

    ret = tokcount_main([str(f), "--json"])
    assert ret == 0
    out = capsys.readouterr().out
    data = json.loads(out)
    assert data["total_files"] == 1
    assert data["tokens_o200k"] > 0

    # Quiet mode
    ret_q = tokcount_main([str(f), "-q"])
    assert ret_q == 0
    out_q = capsys.readouterr().out.strip()
    assert out_q.isdigit()


def test_trim_run_filter_and_print(capsys: pytest.CaptureFixture):
    lines = [f"line {i}\n" for i in range(100)]
    filter_and_print_trimmed(lines, max_lines=10)
    out = capsys.readouterr().out
    assert "line 0" in out
    assert "line 4" in out
    assert "truncated by trim-run" in out
    assert "line 99" in out


@pytest.mark.parametrize(
    ("command", "args"),
    [
        ("python", ["-c", "print(1)"]),
        ("rg", ["--pre", "python -c x"]),
        ("fd", ["-x", "python"]),
    ],
)
def test_trim_run_rejects_unlisted_or_command_executing_options(command, args, capsys):
    assert trim_run_main([command, *args]) == 2
    assert "trim-run:" in capsys.readouterr().err


@pytest.mark.parametrize("flag", ["-h", "--help"])
def test_trim_run_help_is_available_without_allowing_command_execution(flag, capsys):
    assert trim_run_main([flag]) == 0
    output = capsys.readouterr().out
    assert "Usage: trim-run" in output
    assert "Maximum output lines" in output


def test_generate_repo_map(tmp_path: Path):
    mod = tmp_path / "module.py"
    mod.write_text(
        "class OrderManager:\n"
        "    def __init__(self):\n"
        "        pass\n\n"
        "    def create_order(self, item_id: str) -> bool:\n"
        "        return True\n",
        encoding="utf-8",
    )
    lines, total = generate_repo_map(tmp_path, max_lines=50)
    assert total == 1
    joined = "\n".join(lines)
    assert "OrderManager" in joined
    assert "create_order" in joined


@pytest.fixture
def generated_policies(tmp_path: Path) -> Path:
    write_all_generated({"models": {"fast_code": "qwen2.5-coder:7b"}}, tmp_path)
    return tmp_path / "generated"


def test_token_economy_policy_generation(generated_policies: Path):
    policy = generate_token_economy_policy()
    assert "<!-- BEGIN TOKEN ECONOMY POLICY -->" in policy
    assert "<!-- END TOKEN ECONOMY POLICY -->" in policy
    trigger = next(line for line in policy.splitlines() if line.startswith("- Before repo work"))
    detailed_skill = (generated_policies.parent / "skills" / "token-economizer" / "SKILL.md").read_text(encoding="utf-8")
    assert "bounded source slice" in detailed_skill
    assert "tokcount" not in detailed_skill
    assert "trim-run" not in detailed_skill
    install_prompt = (Path(__file__).resolve().parents[1] / "docs" / "INSTALL_PROMPT.md").read_text(encoding="utf-8")
    update_prompt = (Path(__file__).resolve().parents[1] / "docs" / "UPDATE_PROMPT.md").read_text(encoding="utf-8")
    agents_file = (generated_policies / "token-economy-policy.md").read_text(encoding="utf-8")
    assert trigger in agents_file
    assert all("(MCP_AND_AGENTS.md)" in prompt for prompt in (install_prompt, update_prompt))


def test_agent_instructions_keep_safe_fallback_without_token_telemetry(generated_policies: Path):
    root = Path(__file__).resolve().parents[1]
    instructions = (
        context_economy_contract(),
        generate_token_economy_policy(),
        TOKEN_ECONOMIZER_SKILL_MD,
        (root / "docs" / "INSTALL_PROMPT.md").read_text(encoding="utf-8"),
        (root / "docs" / "UPDATE_PROMPT.md").read_text(encoding="utf-8"),
        (generated_policies / "token-economy-policy.md").read_text(encoding="utf-8"),
        (generated_policies.parent / "skills" / "local-ai-orchestrator" / "SKILL.md").read_text(encoding="utf-8"),
        (root / "skills" / "tool-orchestration" / "SKILL.md").read_text(encoding="utf-8"),
    )
    from local_ai_hub.generator import generate_global_policy

    global_instructions = (generate_global_policy({}),)
    assert all("(MCP_AND_AGENTS.md)" in prompt for prompt in (instructions[3], instructions[4]))

    for text in (instructions[0], instructions[1], instructions[2], instructions[5], instructions[6], instructions[7]):
        assert "token_savings_delta_est" not in text
        assert "protocol_tokens_est" not in text
    assert "Preserve status, errors, evidence identity, and uncertainty" in instructions[0]
    for text in (instructions[0], instructions[6]):
        assert "response_budget.returned_tokens" in text
        assert "Reject `max_response_tokens` below 128; never raise the request silently." in text
        assert "For a response-budget rejection, reduce the requested envelope or fetch a smaller artifact page/slice" in text
    for text in global_instructions:
        fallback = next(line for line in text.splitlines() if "**Native fallback**" in line)
        for clause in ("no matching Hub action", "terminal=true", "retryable=false",
                       "read-only transport failure", "operation_not_started=true",
                       "outcome_unknown=false", "local-ai-orchestrator"):
            assert clause in fallback
    fallback = next(line for line in instructions[6].splitlines() if line.startswith("- After calling an advertised Hub action"))
    for clause in ("terminal=true", "retryable=false", "bounded native read after read-only transport failure",
                   "operation_not_started=true", "outcome_unknown=false"):
        assert clause in fallback
    for clause in ("Hub first for matching advertised, enabled, available, authorized actions",
                   "terminal=true", "retryable=false", "read-only transport failure",
                   "operation_not_started=true", "outcome_unknown=false", "Never repeat uncertain writes"):
        assert clause in instructions[5]
    assert "If the live schema has no action for an operation, use the authorized native tool directly." in instructions[6]
    assert "A transport failure without those fields permits only a bounded authorized native read for a positively read-only operation" in instructions[6]
    assert "Apply terminal/retryable fallback gates after calling an advertised Hub action except bounded native reads after a positively read-only transport failure" in instructions[7]


def test_token_economizer_skill_md(tmp_path: Path):
    assert "name: token-economizer" in TOKEN_ECONOMIZER_SKILL_MD
    assert "- Skip: Self-contained questions." in TOKEN_ECONOMIZER_SKILL_MD
    assert "before any coding or repository task" not in TOKEN_ECONOMIZER_SKILL_MD
    assert "not create formal tracking for routine solo work" in TOKEN_ECONOMIZER_SKILL_MD
    assert "For work already tracked in an Agent OS task" in TOKEN_ECONOMIZER_SKILL_MD
    assert "do not create\n   a task or checkpoint just to save context" in TOKEN_ECONOMIZER_SKILL_MD
    write_all_generated({"models": {"fast_code": "qwen2.5-coder:7b"}}, tmp_path)
    generated = (tmp_path / "skills" / "token-economizer" / "SKILL.md").read_text(encoding="utf-8")
    assert generated.strip() == TOKEN_ECONOMIZER_SKILL_MD.strip()
    assert "Use only needed context" in TOKEN_ECONOMIZER_SKILL_MD
    assert "token use is a" in TOKEN_ECONOMIZER_SKILL_MD
    assert "80 lines" not in TOKEN_ECONOMIZER_SKILL_MD
    assert "trim-run" not in TOKEN_ECONOMIZER_SKILL_MD
    assert "tokcount" not in TOKEN_ECONOMIZER_SKILL_MD


def test_clean_tool(tmp_path: Path):
    # Setup dummy directory with cache and valid files
    pycache = tmp_path / "src" / "__pycache__"
    pycache.mkdir(parents=True)
    pyc_file = pycache / "main.cpython-313.pyc"
    pyc_file.write_bytes(b"dummy bytecode")

    valid_file = tmp_path / "src" / "main.py"
    valid_file.write_text("print('hello')", encoding="utf-8")

    cov_file = tmp_path / ".coverage"
    cov_file.write_bytes(b"cov data")

    dirs_removed, files_removed = clean(tmp_path, all_clean=True)
    assert dirs_removed >= 1
    assert files_removed >= 1
    assert not pycache.exists()
    assert not cov_file.exists()
    assert valid_file.exists()
