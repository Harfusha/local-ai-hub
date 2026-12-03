"""Protect portable instructions and executable examples against source drift."""
from __future__ import annotations

import ast
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import pytest

from local_ai_hub.agent_task_models import GoalContract
from local_ai_hub.features import FeatureSet
from local_ai_hub.generator import (
    generate_antigravity_instructions,
    generate_global_policy,
    generate_skill_markdown,
    generate_skill_references,
)
from local_ai_hub.operation_contracts import operation_actions, validate_operation_call
from local_ai_hub.verified_execution import contract_evidence_types
from tools.check_provider_assets import violations
from tools.sync_provider_docs import expected_files

ROOT = Path(__file__).resolve().parents[1]


def test_provider_snapshots_match_canonical_sources_without_hardware_probe(monkeypatch):
    from local_ai_hub import hardware

    def forbidden():
        raise AssertionError("portable documentation must not detect the editing host")

    monkeypatch.setattr(hardware, "detect_hardware", forbidden)
    stale = [str(path.relative_to(ROOT)) for path, content in expected_files().items()
             if not path.is_file() or path.read_bytes() != content]
    assert stale == []


def test_generate_only_keeps_portable_source_docs_and_profiled_install_overlay(tmp_path, monkeypatch):
    import shutil
    import sys
    from types import SimpleNamespace

    from local_ai_hub.generated_assets import publish_generation
    from tools import setup
    from tools.verify_agent_handshake import verified_plugin_generation

    source_root = tmp_path / "source"
    for path, content in expected_files().items():
        target = source_root / path.relative_to(ROOT)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    for relative in (
        "defaults.toml",
        "skills/local-ai-orchestrator/agents/openai.yaml",
        "skills/plan-led-work/SKILL.md",
        "plugins/gemini/local-ai-hub/GEMINI.md",
    ):
        target = source_root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / relative, target)

    doc_paths = (
        "plugins/antigravity/local-ai-hub/rules/AGENTS.md",
        "plugins/codex/local-ai-hub/AGENTS.md",
        "plugins/gemini/local-ai-hub/GEMINI.md",
    )
    owned_before = {
        relative: (source_root / relative).read_bytes()
        for relative in doc_paths[:2]
    }
    unowned_path = doc_paths[2]
    unowned_before = (source_root / unowned_path).read_bytes()
    publish_generation(
        source_root,
        owned_before,
        capability_generation="previous-source-generation",
    )

    install_root = tmp_path / "install"
    install_root.mkdir()
    shutil.copyfile(source_root / "defaults.toml", install_root / "defaults.toml")
    for relative in doc_paths:
        target = install_root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source_root / relative, target)

    cfg = {
        "_execution_manifest": {"generation_id": "profiled-fixture", "tasks": {}},
        "hardware": {"profile": "high"},
        "setup": {"install_dir": str(install_root), "adopt_existing_hub_blocks": False},
    }
    args = SimpleNamespace(
        generate_only=True,
        skip_agent_config=True,
        skip_companion_skills=True,
        setup_choices=None,
        non_interactive=True,
        adopt_existing_hub_blocks=False,
    )
    monkeypatch.setattr(setup, "SOURCE_ROOT", source_root)
    monkeypatch.setattr(setup, "configure_setup_choices", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(setup, "sync_packaged_defaults", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(setup, "generate_provider_plugin_skills", lambda: None)
    monkeypatch.setattr(setup, "sync_generated_prompt_policies", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(setup, "venv_python", lambda _path: Path(sys.executable))

    assert setup.run_installation(args, source_root / "config.toml.example", cfg, install_root) == 0

    source_stale = [
        str(path.relative_to(source_root))
        for path, content in expected_files(source_root).items()
        if not path.is_file() or path.read_bytes() != content
    ]
    assert source_stale == []
    setup.write_all_generated(
        {"hardware": {"profile": "balanced"}},
        source_root,
        Path(sys.executable),
        include_profiled_plugin_assets=False,
    )
    source_stale = [
        str(path.relative_to(source_root))
        for path, content in expected_files(source_root).items()
        if not path.is_file() or path.read_bytes() != content
    ]
    assert source_stale == []
    source_manifest = json.loads(
        (source_root / "generated/capability-generation.json").read_text(encoding="utf-8")
    )
    portable_outputs = expected_files(source_root)
    for relative in owned_before:
        assert (source_root / relative).read_bytes() == portable_outputs[source_root / relative]
        assert relative in source_manifest["files"]
    assert (source_root / unowned_path).read_bytes() == unowned_before
    assert unowned_path not in source_manifest["files"]
    for relative in doc_paths:
        marker_path = source_root / Path(*Path(relative).parts[:3]) / "capability-generation.json"
        marker = json.loads(marker_path.read_text(encoding="utf-8"))
        assert marker["capability_generation"] == "portable"
        verified, detail = verified_plugin_generation(marker_path.parent)
        assert verified is not None, detail
    gemini_marker = json.loads(
        (source_root / Path(*Path(unowned_path).parts[:3]) / "capability-generation.json")
        .read_text(encoding="utf-8")
    )
    assert gemini_marker["files"]["GEMINI.md"] == hashlib.sha256(unowned_before).hexdigest()

    profiled_policy = generate_global_policy(cfg).rstrip() + "\n"
    for relative in doc_paths[:2]:
        assert (install_root / relative).read_text(encoding="utf-8") == profiled_policy

    in_place_root = tmp_path / "in-place-install"
    shutil.copytree(source_root, in_place_root)
    monkeypatch.setattr(setup, "SOURCE_ROOT", in_place_root)
    in_place_cfg = {**cfg, "setup": {**cfg["setup"], "install_dir": str(in_place_root)}}
    assert setup.run_installation(
        args, in_place_root / "config.toml.example", in_place_cfg, in_place_root
    ) == 0
    profiled_policy = generate_global_policy(in_place_cfg).rstrip() + "\n"
    for relative in doc_paths:
        assert (in_place_root / relative).read_text(encoding="utf-8") == profiled_policy


def test_generator_entrypoints_keep_source_outputs_portable_but_honor_in_place_installs(tmp_path, monkeypatch):
    from local_ai_hub import __main__ as app_cli
    from local_ai_hub import config as config_module
    from local_ai_hub import generator

    cfg = {"setup": {"install_dir": str(tmp_path / "separate-install")}}
    calls = []

    def record_generation(_cfg, target, *args, **kwargs):
        calls.append((Path(target).resolve(), kwargs["include_profiled_plugin_assets"]))
        return {}

    monkeypatch.setattr(config_module, "load_config", lambda _path=None: cfg)
    monkeypatch.setattr(generator, "write_all_generated", record_generation)

    assert generator.main(["--output-dir", str(ROOT)]) == 0
    assert app_cli.main(["--generate", "--output-dir", str(ROOT)]) == 0
    assert calls == [(ROOT.resolve(), False), (ROOT.resolve(), False)]

    cfg["setup"]["install_dir"] = str(ROOT)
    assert generator.main(["--output-dir", str(ROOT)]) == 0
    assert app_cli.main(["--generate", "--output-dir", str(ROOT)]) == 0
    assert calls[-2:] == [(ROOT.resolve(), True), (ROOT.resolve(), True)]

    assert generator.main(["--output-dir", str(tmp_path / "explicit-output")]) == 0
    assert calls[-1] == ((tmp_path / "explicit-output").resolve(), True)


def test_main_cli_defers_http_server_until_service_startup():
    script = r"""
import os
import sys
from importlib.abc import MetaPathFinder
from types import ModuleType

class BlockMinimalEnvironmentImports(MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == "jsonschema" or fullname.startswith("jsonschema."):
            raise ModuleNotFoundError("jsonschema intentionally unavailable", name=fullname)
        if fullname == "local_ai_hub.http_server":
            raise AssertionError("source generation must not import the HTTP server")
        return None

sys.meta_path.insert(0, BlockMinimalEnvironmentImports())
from local_ai_hub import __main__ as cli
from local_ai_hub import config, generator

config.load_config = lambda _path=None: {"setup": {"install_dir": "/separate/install"}}
generator.write_all_generated = lambda *_args, **_kwargs: {}
assert cli.main(["--generate", "--output-dir", "."]) == 0
assert "local_ai_hub.http_server" not in sys.modules

server = ModuleType("local_ai_hub.http_server")
dispatched = []
server.serve = lambda config_path=None: dispatched.append(config_path)
sys.modules["local_ai_hub.http_server"] = server
os.environ["LOCAL_AI_CONFIG"] = "configured.toml"
assert cli.main([]) == 0
assert dispatched == ["configured.toml"], dispatched
"""
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "src")
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=ROOT,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_release_provider_asset_check_matches_current_operator_prompts():
    assert violations(ROOT) == []


def test_generated_task_creation_example_has_current_typed_obligations():
    skill = generate_skill_markdown({})
    line = next(line for line in skill.splitlines() if 'local_ai_coord(action="task_create",' in line)
    call = ast.parse(line.strip().strip("`"), mode="eval").body
    arguments = {keyword.arg: ast.literal_eval(keyword.value) for keyword in call.keywords}
    assert validate_operation_call("local_ai_coord", arguments) is None
    contract = GoalContract.from_dict(arguments["contract"])
    assert set(contract_evidence_types(contract)) == set(contract.acceptance_criteria)
    assert set(contract_evidence_types(contract).values()) == {"test"}


def test_mcp_guide_task_contract_passes_current_contract_parser():
    guide = (ROOT / "docs/MCP_AND_AGENTS.md").read_text(encoding="utf-8")
    examples = [json.loads(block) for block in re.findall(r"```json\n(.*?)\n```", guide, re.S)]
    assert examples
    for example in examples:
        contract = GoalContract.from_dict(example)
        assert set(contract_evidence_types(contract)) == set(contract.acceptance_criteria)


def test_generated_artifact_examples_use_action_specific_fields():
    reference = generate_skill_references({})["tools.md"]
    assert 'action="source", path="<relpath>", line_start=N, line_end=M, root=ABS_ROOT' in reference
    assert 'action="slice", path=' not in reference
    assert validate_operation_call("local_ai_artifact", {
        "action": "source", "root": "/example/repo", "path": "README.md",
        "line_start": 1, "line_end": 20,
    }) is None
    assert validate_operation_call("local_ai_artifact", {
        "action": "slice", "artifact_id": "returned-artifact", "offset": 0, "max_chars": 2000,
    }) is None


@pytest.mark.parametrize("profile", ["cpu", "integrated", "low", "balanced", "medium", "high", "max"])
def test_generated_action_examples_respect_profile_gates(profile):
    cfg = {
        "hardware": {"profile": profile},
        "features": {"local_semantic_analysis": True, "bounded_local_work": True},
    }
    features = FeatureSet(cfg)
    documents = {
        "skill": generate_skill_markdown(cfg),
        "policy": generate_global_policy(cfg),
        "antigravity": generate_antigravity_instructions(cfg),
        **generate_skill_references(cfg),
    }
    for name, document in documents.items():
        for tool, action in re.findall(r'(local_ai_\w+)\(action="([a-z_]+)"', document):
            assert action in operation_actions(tool, features), (profile, name, tool, action)


def test_shared_provider_guidance_uses_advertised_native_subagent_controls():
    for instruction in (generate_skill_markdown({}), generate_global_policy({})):
        assert "host's advertised native subagent tools and permissions" in instruction
        assert "approval boundaries" in instruction
        assert "Keep write scopes disjoint" in instruction
        assert "independent bounded implementation or an explicit user request" in instruction
        assert "multi_agent_v1__spawn_agent" not in instruction
        assert "allow_write" not in instruction
        assert "Codex handles native-subagent" not in instruction
        assert "Native Codex subagents" not in instruction
        assert "Codex controls subagent permissions" not in instruction


def test_prompt_sync_preserves_workflow_and_rejects_duplicate_policies(tmp_path, monkeypatch):
    from tools import sync_prompt_policies as sync
    from local_ai_hub.generator import generate_operator_prompt_guidance

    canonical = generate_operator_prompt_guidance()
    prompt = tmp_path / "INSTALL_PROMPT.md"
    prefix, suffix = "# Keep the installation workflow\n\n", "\n\nOperator notes stay here.\n"
    prompt.write_text(prefix + canonical.replace("## Agent instructions", "## Stale title") + suffix)
    monkeypatch.setattr(sync, "CANONICAL_PROMPT_PATHS", (prompt,))
    assert sync.check_prompt_policies()[0] is False
    assert sync.main(["--write"]) == 0
    assert prompt.read_text() == prefix + canonical + suffix
    prompt.write_text(prefix + canonical + canonical + suffix)
    assert sync.check_prompt_policies()[0] is False
    prompt.write_text(prefix + canonical + "\n<!-- BEGIN LOCAL AI HUB TOOL POLICY -->" + suffix)
    assert sync.check_prompt_policies()[0] is False
