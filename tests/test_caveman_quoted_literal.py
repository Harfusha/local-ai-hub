"""Caveman input compaction does not rewrite possible quoted literal values."""
from __future__ import annotations

import pytest

from local_ai_hub.caveman_instructions import compact_local_prompt
from local_ai_hub.model_policy import ModelExecutionPolicy
from test_generation_execution_policy import MODEL, ROUTE, SYSTEM, _service


@pytest.mark.parametrize("prompt", [
    'Return the exact string "alpha  beta" unchanged.',
    "Return the exact string 'alpha  beta' unchanged.",
    "Zachovej přesný text „alpha  beta“.",
    "Preserve ‘alpha  beta’ exactly.",
    "Copy «alpha  beta» without alteration.",
    'Return exactly "line one\n\n\nline two".',
    'Return exactly "line one  \n\nline two".',
    'Keep the escaped literal "alpha \\"  beta".',
    'Preserve the possible unfinished literal "alpha  beta.',
    "Copy 「alpha  beta」 unmodified.",
])
def test_possible_quote_preserves_input_and_caveman_output(prompt):
    new_prompt, system = compact_local_prompt(prompt, "System", input_enabled=True,
                                               output_enabled=True, structured=False)
    assert new_prompt == prompt
    assert system.count("Caveman style (full)") == 1
    assert "Preserve exact code, JSON schema, tool arguments, strings and values" in system


@pytest.mark.parametrize("prompt,expected", [
    ("Summarize this.  \n\n\nMore context.", "Summarize this.\n\nMore context."),
    ("Don't  repeat this.", "Don't repeat this."),
    ("Don’t  repeat this.", "Don’t repeat this."),
    ("O'Reilly  has a note.", "O'Reilly has a note."),
])
def test_safe_prose_keeps_existing_compaction(prompt, expected):
    new_prompt, system = compact_local_prompt(prompt, "System", input_enabled=True,
                                               output_enabled=True, structured=False)
    assert new_prompt == expected
    assert system.count("Caveman style (full)") == 1
    assert compact_local_prompt(prompt, "System", input_enabled=False,
                                output_enabled=False, structured=False) == (prompt, "System")


@pytest.mark.parametrize("source,prompt", [
    ("delegate:worker", 'Return the exact string "alpha  beta" unchanged.'),
    ("pipeline:explorer", 'Plan for preserving "line one\n\n\nline two" exactly.'),
    ("pipeline:worker", "Zachovej přesný text „alpha  beta“."),
])
def test_actual_generation_handoff_keeps_literal(tmp_path, source, prompt):
    service, runtime, _scheduler = _service(tmp_path)
    service.config["token_saving"] = {"concise_local_output": True, "compress_local_input": True}
    service.model_policy = ModelExecutionPolicy(service.config)
    result = service._generate(MODEL, prompt, SYSTEM, 64, 0.0, source=source, priority=5,
                               route={**ROUTE, "model": MODEL}, use_cache=False)
    assert result["success"] is True, result
    assert len(runtime.calls) == 1
    payload = runtime.calls[0]["payload"]
    assert payload["prompt"] == prompt
    assert payload["system"].count("Caveman style (full)") == 1
