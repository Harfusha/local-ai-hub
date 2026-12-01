"""Validate executable documentation against the checked-out source contracts."""

from __future__ import annotations

import ast
import json
from pathlib import Path
import re

import pytest

from local_ai_hub.verified_execution import expand_declared_inventory, normalize_execution


ROOT = Path(__file__).resolve().parents[1]
EXECUTION_DOC = (ROOT / "docs/VERIFIED_EXECUTION.md").read_text(encoding="utf-8")
TASK_EXAMPLES = [json.loads(block) for block in re.findall(r"```json\n(.*?)\n```", EXECUTION_DOC, re.S)]
PROFILE_EXAMPLES = json.loads(
    (ROOT / "docs/examples/verified-execution-profiles.json").read_text(encoding="utf-8")
)["profiles"]


@pytest.mark.parametrize("contract", TASK_EXAMPLES, ids=lambda item: item["goal"])
def test_documented_task_contracts_have_valid_typed_obligations(contract):
    assert contract["goal"].strip()
    criteria, execution = expand_declared_inventory(
        contract.get("acceptance_criteria", ()),
        contract["slo_profile"]["verified_execution"],
    )
    normalized = normalize_execution(criteria, execution)
    assert normalized["version"] == 1
    assert set(normalized["units"]) == set(criteria)


@pytest.mark.parametrize("profile,checks", PROFILE_EXAMPLES.items(), ids=PROFILE_EXAMPLES)
def test_documented_inventory_profiles_compile(profile, checks):
    criteria, execution = expand_declared_inventory((), {
        "version": 1,
        "profile": profile,
        "inventory": {"resources": ["first-module", "second-module"], "checks": checks},
    })
    normalized = normalize_execution(criteria, execution)
    assert len(normalized["units"]) == 2 * len(checks)


def test_sdk_examples_only_call_existing_client_helpers():
    source = ast.parse((ROOT / "src/local_ai_hub/client.py").read_text(encoding="utf-8"))
    client = next(node for node in source.body if isinstance(node, ast.ClassDef) and node.name == "HubClient")
    methods = {node.name for node in client.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
    document = (ROOT / "docs/PYTHON_SDK.md").read_text(encoding="utf-8")
    calls = set(re.findall(r"\bclient\.([a-zA-Z_]\w*)\s*\(", document))
    assert calls
    assert not calls - methods, f"Documented helpers absent from HubClient: {sorted(calls - methods)}"
