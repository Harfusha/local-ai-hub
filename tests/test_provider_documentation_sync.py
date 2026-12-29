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
from tools.sync_provider_docs import (
    expected_files,
    provider_capability_manifests,
    verify_provider_capability_cache,
    write_provider_capability_manifests,
)

ROOT = Path(__file__).resolve().parents[1]


def test_provider_snapshots_match_canonical_sources_without_hardware_probe(monkeypatch):
    from local_ai_hub import hardware

    def forbidden():
        raise AssertionError("portable documentation must not detect the editing host")

    monkeypatch.setattr(hardware, "detect_hardware", forbidden)
    stale = [str(path.relative_to(ROOT)) for path, content in expected_files().items()
             if not path.is_file() or path.read_bytes() != content]
    assert stale == []


@pytest.mark.parametrize(
    ("defaults", "expected"),
    [
        ("", {"_hardware": {"inventory_deferred": True}}),
        ('[hardware]\nprofile = "auto"\n', {"hardware": {"profile": "auto"}, "_hardware": {"inventory_deferred": True}}),
        ('[hardware]\nprofile = "high"\n', {"hardware": {"profile": "high"}}),
        ('[hardware]\nprofile = "cpu"\n', {"hardware": {"profile": "cpu"}}),
    ],
)
def test_portable_provider_config_defers_only_auto_without_host_probe(tmp_path, monkeypatch, defaults, expected):
    from local_ai_hub import hardware
    from local_ai_hub.generator import portable_provider_config

    def forbidden():
        raise AssertionError("portable configuration must not detect the editing host")

    monkeypatch.setattr(hardware, "detect_hardware", forbidden)
    path = tmp_path / "defaults.toml"
    path.write_text(defaults, encoding="utf-8")
    assert portable_provider_config(tmp_path) == expected
    assert path.read_text(encoding="utf-8") == defaults


def test_provider_sync_write_uses_generated_codex_body_for_marker_before_check(tmp_path, monkeypatch):
    import shutil

    from tools import sync_provider_docs

    root = tmp_path / "hub"
    for relative in (
        "defaults.toml",
        "AGENTS.md",
        "skills/local-ai-orchestrator/agents/openai.yaml",
        "skills/plan-led-work/SKILL.md",
        "plugins/codex/local-ai-hub/AGENTS.md",
        "plugins/gemini/local-ai-hub/GEMINI.md",
    ):
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / relative, target)

    codex_agents = root / "plugins/codex/local-ai-hub/AGENTS.md"
    codex_agents.write_text("stale generated body\n", encoding="utf-8")
    gemini_entrypoint = root / "plugins/gemini/local-ai-hub/GEMINI.md"
    external_gemini_body = b"externally maintained Gemini entrypoint\n"
    gemini_entrypoint.write_bytes(external_gemini_body)
    monkeypatch.setattr(sync_provider_docs, "ROOT", root)

    assert sync_provider_docs.main(["--write"], root=root) == 0
    assert codex_agents.read_bytes() == expected_files(root)[codex_agents]
    assert gemini_entrypoint.read_bytes() == external_gemini_body
    assert sync_provider_docs.main(["--check"], root=root) == 0


def test_generation_entrypoints_keep_source_provider_assets_portable(tmp_path, monkeypatch):
    from local_ai_hub import __main__ as app_cli
    from local_ai_hub import config as config_module
    from local_ai_hub import generator
    import tools.hubctl as hubctl
    from tools import setup

    install = tmp_path / "install"
    cfg = {"_execution_manifest": {"generation_id": "fixture", "tasks": {}},
           "hardware": {"profile": "high"}, "setup": {"install_dir": str(install)}}
    calls = []
    monkeypatch.setattr(config_module, "load_config", lambda *_args: cfg)
    monkeypatch.setattr(hubctl, "load_config", lambda *_args: cfg)
    monkeypatch.setattr(generator, "write_all_generated", lambda *_args, **kwargs: calls.append(kwargs) or {})
    monkeypatch.setattr(setup, "venv_python", lambda _path: Path(sys.executable))
    monkeypatch.setattr(setup, "expand", lambda value: Path(value).expanduser())
    monkeypatch.setattr(sys, "argv", ["hubctl.py", "generate"])

    assert app_cli.main(["--generate", "--output-dir", str(ROOT)]) == 0
    assert generator.main(["--output-dir", str(ROOT)]) == 0
    assert hubctl.main() == 0
    assert [call.get("include_profiled_plugin_assets", True) for call in calls] == [False, False, False, True]

    calls.clear()
    cfg["setup"]["install_dir"] = str(ROOT)
    assert generator.main(["--output-dir", str(ROOT)]) == 0
    assert calls[0]["include_profiled_plugin_assets"] is True


def test_portable_source_snapshot_and_profiled_install_overlay(tmp_path):
    import shutil

    from local_ai_hub.generator import generate_global_policy, write_all_generated

    source = tmp_path / "source"
    for path, content in expected_files().items():
        target = source / path.relative_to(ROOT)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    for relative in (
        "defaults.toml", "skills/local-ai-orchestrator/agents/openai.yaml",
        "skills/plan-led-work/SKILL.md",
    ):
        target = source / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / relative, target)
    cfg = {"_execution_manifest": {"generation_id": "fixture", "tasks": {}},
           "hardware": {"profile": "high"}, "setup": {"install_dir": str(tmp_path / "install")}}

    write_all_generated(cfg, source, Path(sys.executable), include_profiled_plugin_assets=False)
    assert all(path.read_bytes() == content for path, content in expected_files(source).items())
    for provider, policy in (
        ("antigravity", "plugins/antigravity/local-ai-hub/capability-generation.json"),
        ("codex", "plugins/codex/local-ai-hub/capability-generation.json"),
    ):
        marker = json.loads((source / policy).read_text(encoding="utf-8"))
        assert marker["capability_generation"] == "portable"

    install = tmp_path / "install"
    shutil.copytree(source, install)
    write_all_generated(cfg, install, Path(sys.executable), include_profiled_plugin_assets=True)
    profiled = (generate_global_policy(cfg).rstrip() + "\n").encode()
    assert (install / "plugins/antigravity/local-ai-hub/rules/AGENTS.md").read_bytes() == profiled
    assert (install / "plugins/codex/local-ai-hub/AGENTS.md").read_bytes() == profiled
    from tools.verify_agent_handshake import verified_plugin_generation
    for provider in ("antigravity", "codex", "copilot"):
        marker, detail = verified_plugin_generation(install / "plugins" / provider / "local-ai-hub")
        assert marker is not None, detail
        assert marker["capability_generation"] == FeatureSet.from_config(cfg).capability_generation


def test_setup_generate_only_uses_portable_source_instructions(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from tools import setup

    source = tmp_path / "source"
    install = tmp_path / "install"
    calls = []
    monkeypatch.setattr(setup, "SOURCE_ROOT", source)
    monkeypatch.setattr(setup, "configure_setup_choices", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(setup, "venv_python", lambda _path: Path(sys.executable))
    monkeypatch.setattr(setup, "sync_packaged_defaults", lambda *_args: None)
    monkeypatch.setattr(setup, "_verified_portable_source_root", lambda: None)
    monkeypatch.setattr(setup, "write_all_generated", lambda *args, **kwargs: calls.append(kwargs) or {})
    canonical = {"plugins/cursor/local-ai-hub/capability-generation.json": b"canonical"}
    updates = {"plugins/cursor/local-ai-hub/skills/plan-led-work/SKILL.md": (b"old", b"new")}
    monkeypatch.setattr(setup, "_portable_source_publication", lambda _root, _baseline: (canonical, updates))
    monkeypatch.setattr(setup, "generate_provider_plugin_skills", lambda: pytest.fail("must not rewrite published markers"))
    monkeypatch.setattr(setup, "sync_generated_prompt_policies", lambda *_args: None)
    args = SimpleNamespace(
        generate_only=True, skip_agent_config=True, skip_companion_skills=True,
        setup_choices=None, non_interactive=True, adopt_existing_hub_blocks=False,
    )

    assert setup.run_installation(
        args, source / "config.toml", {"setup": {"install_dir": str(install)}}, install,
    ) == 0
    assert calls == [{
        "portable_root": None,
        "include_profiled_plugin_assets": False,
        "portable_source_assets": canonical,
        "portable_source_updates": updates,
    }]


def test_setup_in_place_keeps_effective_provider_assets(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from tools import setup

    source = tmp_path / "install"
    calls = []
    monkeypatch.setattr(setup, "SOURCE_ROOT", source)
    monkeypatch.setattr(setup, "configure_setup_choices", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(setup, "venv_python", lambda _path: Path(sys.executable))
    monkeypatch.setattr(setup, "sync_packaged_defaults", lambda *_args: None)
    monkeypatch.setattr(setup, "_verified_portable_source_root", lambda: None)
    monkeypatch.setattr(setup, "_in_place_portable_assets", lambda _: {"plugins/copilot/local-ai-hub/skills/SKILL.md": b"portable"})
    monkeypatch.setattr(setup, "write_all_generated", lambda *args, **kwargs: calls.append(kwargs) or {})
    monkeypatch.setattr(setup, "generate_provider_plugin_skills", lambda: pytest.fail("must not overwrite profiled assets"))
    monkeypatch.setattr(setup, "sync_generated_prompt_policies", lambda *_args: None)
    args = SimpleNamespace(generate_only=True, skip_agent_config=True, skip_companion_skills=True,
                           setup_choices=None, non_interactive=True, adopt_existing_hub_blocks=False)
    assert setup.run_installation(args, source / "config.toml", {"setup": {"install_dir": str(source)}}, source) == 0
    assert len(calls) == 1
    assert calls[0]["include_profiled_plugin_assets"] is True
    assert calls[0]["recover_owned_generated_conflicts"] is True
    assert calls[0]["portable_assets"] == {"plugins/copilot/local-ai-hub/skills/SKILL.md": b"portable"}


def test_main_generation_does_not_import_the_http_server():
    script = r"""
import sys
from importlib.abc import MetaPathFinder
from types import ModuleType

class BlockRuntimeImports(MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == "jsonschema" or fullname.startswith("jsonschema."):
            raise ModuleNotFoundError("jsonschema intentionally unavailable", name=fullname)
        if fullname == "local_ai_hub.http_server":
            raise AssertionError("generation must not import the HTTP server")
        return None

sys.meta_path.insert(0, BlockRuntimeImports())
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
assert cli.main(["--config", "configured.toml"]) == 0
assert dispatched == ["configured.toml"], dispatched
"""
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "src")
    result = subprocess.run(
        [sys.executable, "-c", script], cwd=ROOT, env=env,
        text=True, capture_output=True, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
def test_provider_cache_markers_invalidate_on_generation_and_verify_assets(tmp_path):
    import shutil

    from tools.sync_provider_docs import PROVIDERS

    root = tmp_path / "hub"
    for relative in (
        "defaults.toml", "AGENTS.md", "skills/local-ai-orchestrator/agents/openai.yaml",
        "skills/plan-led-work/SKILL.md", "plugins/codex/local-ai-hub/AGENTS.md",
        "plugins/gemini/local-ai-hub/GEMINI.md",
    ):
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / relative, target)
    for provider in PROVIDERS:
        (root / "plugins" / provider / "local-ai-hub").mkdir(parents=True, exist_ok=True)
    for path, content in expected_files(root).items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)

    codex_entrypoint = root / "plugins/codex/local-ai-hub/AGENTS.md"
    rendered_codex_body = b"caller-rendered Codex entrypoint\n"
    codex_entrypoint.write_bytes(rendered_codex_body)
    write_provider_capability_manifests(root)
    assert all(verify_provider_capability_cache(root, provider) for provider in PROVIDERS)
    codex_marker = root / "plugins/codex/local-ai-hub/capability-generation.json"
    marker = json.loads(codex_marker.read_text(encoding="utf-8"))
    assert marker["files"]["AGENTS.md"] == hashlib.sha256(rendered_codex_body).hexdigest()

    expected_markers = provider_capability_manifests(root)
    for relative in (
        "plugins/codex/local-ai-hub/AGENTS.md",
        "plugins/gemini/local-ai-hub/GEMINI.md",
    ):
        path = root / relative
        content = path.read_bytes().replace(b"\r\n", b"\n")
        path.write_bytes(content.replace(b"\n", b"\r\n"))
    assert provider_capability_manifests(root) == expected_markers
    assert verify_provider_capability_cache(root, "codex")
    assert verify_provider_capability_cache(root, "gemini")

    old_generation = json.loads(codex_marker.read_text(encoding="utf-8"))["capability_generation"]
    generated_input = root / "skills/local-ai-orchestrator/agents/openai.yaml"
    generated_input.write_bytes(generated_input.read_bytes() + b"\n# capability change\n")
    new_generation = json.loads(
        provider_capability_manifests(root)[codex_marker].decode("utf-8")
    )["capability_generation"]
    assert new_generation != old_generation
    assert not verify_provider_capability_cache(root, "codex")

    for path, content in expected_files(root).items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    write_provider_capability_manifests(root)
    assert verify_provider_capability_cache(root, "codex")
    (root / "plugins/codex/local-ai-hub/skills/local-ai-orchestrator/SKILL.md").write_bytes(b"stale")
    assert not verify_provider_capability_cache(root, "codex")


def test_release_provider_asset_check_matches_current_operator_prompts():
    assert violations(ROOT) == []


def test_generated_provider_schemas_match_current_action_contracts():
    from local_ai_hub.features import FeatureSet
    from local_ai_hub.generator import generate_mcp_tool_schemas
    from local_ai_hub.operation_contracts import operation_actions

    for config in ({}, {"features": {"local_semantic_analysis": False}}):
        features = FeatureSet.from_config(config)
        schemas = generate_mcp_tool_schemas(config)
        for tool in ("local_ai_repo", "local_ai_task"):
            if tool in schemas:
                action = schemas[tool]["parameters"]["properties"]["action"]
                assert tuple(action["enum"]) == operation_actions(tool, features)


@pytest.mark.parametrize(
    ("prompt", "required_guidance"),
    [
        (
            "INSTALL_PROMPT.md",
            (
                "Resolve the requested release/tag to its exact commit and inspect its release/CI evidence.",
                "Preserve installed configuration on reruns",
                "follow the matching recovery guide",
                "Verify one shared per-user service, the installed version, effective config",
            ),
        ),
        (
            "UPDATE_PROMPT.md",
            (
                "Inspect the target release/commit and its matching release/CI evidence.",
                "run the matching bootstrap with the exact expected source revision.",
                "Preserve existing component choices, model provider, configuration and unrelated agent settings.",
                "Before changing runtime/state, follow the rollback guide.",
                "Verify the single service registration, installed/running version",
            ),
        ),
    ],
)
def test_operator_prompts_preserve_safe_install_and_update_guidance(prompt, required_guidance):
    text = " ".join((ROOT / "docs" / prompt).read_text(encoding="utf-8").split())
    for guidance in (*required_guidance, "A generated configuration is setup evidence, not proof of host connection"):
        assert guidance in text, f"{prompt} lost guidance: {guidance}"


def test_generated_routine_task_creation_example_has_no_invented_obligations():
    skill = generate_skill_references({})["workflows.md"]
    line = next(line for line in skill.splitlines() if 'local_ai_coord(action="task_create",' in line)
    call = ast.parse(line.strip().strip("`"), mode="eval").body
    arguments = {keyword.arg: ast.literal_eval(keyword.value) for keyword in call.keywords}
    assert validate_operation_call("local_ai_coord", arguments) is None
    contract = GoalContract.from_dict(arguments["contract"])
    assert contract.acceptance_criteria == ()
    assert contract_evidence_types(contract) == {}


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


@pytest.mark.parametrize("profile", ["cpu", "integrated", "low", "balanced", "medium", "high", "max"])
def test_hub_first_policy_uses_each_matching_authorized_route(profile):
    from local_ai_hub.generator import (
        generate_autosetup_policy, generate_codex_plugin_policy,
        generate_antigravity_skill_policy, generate_token_economy_policy,
    )
    cfg = {"hardware": {"profile": profile}, "features": {"local_semantic_analysis": True, "bounded_local_work": True}}
    docs = [generate_global_policy(cfg), generate_skill_markdown(cfg),
            generate_skill_references(cfg)["workflows.md"], generate_skill_references(cfg)["tools.md"],
            generate_antigravity_instructions(cfg), generate_codex_plugin_policy(),
            generate_antigravity_skill_policy(), generate_autosetup_policy(Path("/fixture/skills"))]
    for document in docs:
        assert "use the matching advertised, enabled, available and authorized Hub action first" in document
        assert "reuse sufficient fresh results" in document
        assert "gaming, preprocessing and eco/power-saving modes" in document
        assert "known disabled or unavailable before dispatch" in document
        assert "never bypass authorization or repeat an unresolved mutation" in document
        assert "mandatory model/check rituals" in document
        assert "bounded native read after read-only transport failure" in document
    assert "routine solo" in docs[1].lower()

    # The compact block delegates the full reference to the installed skill.
    compact = generate_token_economy_policy(cfg)
    assert "load `local-ai-orchestrator` (full reference)" in compact
    assert "Hub first for matching advertised, enabled, available, authorized actions" in compact
    assert "Reuse fresh indexed evidence" in compact
    assert "Skip duplicates, rituals and unrelated calls" in compact
    assert "allowed cheap actions in gaming, preprocessing and eco modes" in compact
    assert "authorized native tools for native-only, absent or known disabled/unavailable routes" in compact
    assert "bounded native reads after read-only transport failure" in compact
    assert "explicit mode rejection with `operation_not_started=true` and `outcome_unknown=false`" in compact
    assert "Never repeat uncertain writes" in compact
    assert "Preserve authorization" in compact

    for document in [*docs, compact]:
        assert "terminal=true" in document and "retryable=false" in document
        assert "OPTIONAL LOCAL AI HUB ROUTES" not in document
        assert "when they save effort or provide needed project context" not in document
        assert "when they help with the current task" not in document
        assert "Optional Hub routes when useful" not in document
