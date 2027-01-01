from __future__ import annotations

import importlib.util
import json
import sys
import tomllib
from pathlib import Path

from local_ai_hub import __version__
from local_ai_hub.config import deep_merge
from local_ai_hub.features import FeatureSet
from local_ai_hub.generator import generate_global_policy, generate_mcp_tool_schemas
from local_ai_hub.hardware import profile_overrides
from tools.sync_prompt_policies import check_prompt_policies


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("local_ai_hub_setup_t19", ROOT / "tools" / "setup.py")
assert SPEC and SPEC.loader
setup = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(setup)


def _file_snapshot(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file()
    }


def test_agent_config_merge_is_idempotent_and_parses_every_supported_host(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setattr(setup, "get_user_homes", lambda: [home])
    monkeypatch.setenv("OPENCODE_HOME", str(home / "opencode"))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setenv("APPDATA", str(home / "AppData" / "Roaming"))
    monkeypatch.setenv("COPILOT_HOME", str(home / "copilot-custom"))
    codex_home = home / ".codex"
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    install_skills = setup.install_agent_skills

    def confined_install_skills(install_dir, destination, **kwargs):
        assert destination.resolve().is_relative_to(tmp_path.resolve()), destination
        return install_skills(install_dir, destination, **kwargs)

    monkeypatch.setattr(setup, "install_agent_skills", confined_install_skills)

    json_configs = {
        ".claude.json": "mcpServers",
        ".gemini/settings.json": "mcpServers",
        ".gemini/config/mcp_config.json": "mcpServers",
        ".cursor/mcp.json": "mcpServers",
        ".codeium/windsurf/mcp_config.json": "mcpServers",
        "copilot-custom/mcp-config.json": "mcpServers",
        ".local-ai/generic-mcp.json": "mcpServers",
        ".local-ai/vscode-mcp.json": "servers",
    }
    for relative, container in json_configs.items():
        path = home / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"user_settings": {"keep": True}, container: {"external": {"command": "keep"}}}),
            encoding="utf-8",
        )
    codex_config = codex_home / "config.toml"
    codex_config.parent.mkdir(parents=True, exist_ok=True)
    codex_config.write_text(
        '[model]\nprovider = "user"\n\n[mcp_servers.external]\ncommand = "keep"\nargs = []\n',
        encoding="utf-8",
    )

    cfg = {
        "setup": {"backup_existing_configs": False},
        "tool_policy": {"install_global_instructions": False},
        "code_intelligence": {"direct_agent_mcp": False, "serena_enabled": False},
        "agents": {
            "agent_skills_standard": False,
            "codex": True,
            "claude": True,
            "gemini": True,
            "cursor": True,
            "windsurf": True,
            "copilot": True,
            "extra_mcp_json_paths": [str(home / ".local-ai" / "generic-mcp.json")],
            "extra_vscode_mcp_paths": [str(home / ".local-ai" / "vscode-mcp.json")],
        },
    }
    install_dir = tmp_path / "install"
    install_dir.mkdir()

    def configure() -> None:
        setup.configure_agents(install_dir, Path(sys.executable), None, cfg, include_companion=False)

    configure()

    for relative, container in json_configs.items():
        payload = json.loads((home / relative).read_text(encoding="utf-8"))
        assert payload["user_settings"] == {"keep": True}
        assert payload[container]["external"]["command"] == "keep"
        # This fixture has no generated Antigravity plugin source. Setup retains
        # the standalone MCP configuration until the plugin can be verified.
        assert "local-ai" in payload[container]
    codex_payload = tomllib.loads(codex_config.read_text(encoding="utf-8"))
    assert codex_payload["model"]["provider"] == "user"
    assert codex_payload["mcp_servers"]["external"]["command"] == "keep"
    assert "local-ai" in codex_payload["mcp_servers"]

    generated = install_dir / "generated"
    assert json.loads((generated / "mcp-servers.json").read_text(encoding="utf-8"))["mcpServers"]
    assert json.loads((generated / "vscode-mcp.json").read_text(encoding="utf-8"))["servers"]
    for schema in sorted((generated / "schemas").glob("*.json")):
        assert isinstance(json.loads(schema.read_text(encoding="utf-8")), dict)

    first_run = _file_snapshot(tmp_path)
    configure()
    assert _file_snapshot(tmp_path) == first_run


def _assert_portable_keys_are_supported(config: dict, defaults: dict, prefix: str = "") -> None:
    for key, value in config.items():
        path = f"{prefix}.{key}" if prefix else key
        assert key in defaults, f"installer example key is absent from defaults: {path}"
        if isinstance(value, dict):
            assert isinstance(defaults[key], dict), f"installer table is not a defaults table: {path}"
            _assert_portable_keys_are_supported(value, defaults[key], path)


EXPECTED_PACKAGE_DATA = [
    "defaults.toml",
    "automation_browser.js",
    "grammars/*.gbnf",
    "data/*.json",
    "data/qualified_recipes/*.json",
]


def test_package_data_includes_qualified_recipe_manifests():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert project["tool"]["setuptools"]["package-data"]["local_ai_hub"] == EXPECTED_PACKAGE_DATA
    assert "recursive-include src/local_ai_hub/data *.json" in (ROOT / "MANIFEST.in").read_text(encoding="utf-8")


def test_dry_install_copy_keeps_portable_toml_version_models_policy_and_schemas(tmp_path):
    install_dir = tmp_path / "install-fixture"
    assert setup.copy_install_tree(install_dir, ROOT / "config.toml.example")

    config_text = (install_dir / "config.toml").read_text(encoding="utf-8")
    assert config_text == (ROOT / "config.toml.example").read_text(encoding="utf-8")
    config = tomllib.loads(config_text)
    defaults = tomllib.loads((install_dir / "defaults.toml").read_text(encoding="utf-8"))
    source_defaults = tomllib.loads(
        (install_dir / "src" / "local_ai_hub" / "defaults.toml").read_text(encoding="utf-8")
    )
    _assert_portable_keys_are_supported(config, defaults)
    assert "dashboard" not in config.get("features", {})
    assert defaults == source_defaults

    project = tomllib.loads((install_dir / "pyproject.toml").read_text(encoding="utf-8"))
    release = json.loads((install_dir / "RELEASE.json").read_text(encoding="utf-8"))
    assert project["project"]["version"] == release["version"] == __version__
    manifest = (ROOT / "MANIFEST.in").read_text(encoding="utf-8")
    assert "include config.toml.example" in manifest
    assert "include defaults.toml" in manifest
    assert project["tool"]["setuptools"]["package-data"]["local_ai_hub"] == EXPECTED_PACKAGE_DATA
    assert not (install_dir / "src" / "local_ai_hub" / "ui_static").exists()
    assert (install_dir / "desktop" / "Cargo.toml").is_file()
    assert (install_dir / "desktop" / "Cargo.lock").is_file()
    assert (install_dir / "src" / "local_ai_hub" / "automation_browser.js").read_bytes() == (
        ROOT / "src" / "local_ai_hub" / "automation_browser.js"
    ).read_bytes()

    prompts_current, stale_prompts = check_prompt_policies()
    assert prompts_current, stale_prompts
    rollout_features = (
        "enriched_search",
        "batch_replacement",
        "diagnostic_artifacts",
        "local_diagnostic_dispatch",
    )
    for feature in rollout_features:
        expected_default = feature != "local_diagnostic_dispatch"
        assert defaults["features"][feature] is expected_default
        assert config["features"][feature] is defaults["features"][feature]
    for copied in (defaults, config):
        assert copied["features"]["code_intelligence"] is True
        assert copied["code_intelligence"]["enabled"] is True
        assert copied["code_intelligence"]["serena_enabled"] is True

    model_docs = (ROOT / "docs" / "MODEL_CAPABILITIES.md").read_text(encoding="utf-8")
    for profile in ("integrated", "balanced", "high", "max"):
        models = profile_overrides(profile)["models"]
        for key in ("background_code", "fast_code", "general", "heavy_code", "reasoning", "vision"):
            if models[key]:
                assert f"`{models[key]}`" in model_docs, f"{profile}.{key} missing from model docs"

    effective = deep_merge(defaults, config)
    # The copied plugin files have a known portable baseline in this fixture.
    setup.write_generated_agent_manifests(
        install_dir, Path(sys.executable), None, effective, verified_portable_root=ROOT,
    )
    from local_ai_hub.model_capability_matrix import load_execution_manifest
    generated_config = {**effective, "_execution_manifest": load_execution_manifest(effective)}
    expected_schemas = generate_mcp_tool_schemas(generated_config)
    schema_dir = install_dir / "generated" / "schemas"
    actual_schema_names = {path.stem for path in schema_dir.glob("*.json")}
    assert actual_schema_names == set(expected_schemas)
    assert len(list(schema_dir.glob("*.json"))) == len(expected_schemas)
    features = FeatureSet.from_config(generated_config)
    expected_actions = {
        "local_ai_repo": features.supported_repo_actions(),
        "local_ai_task": features.supported_task_actions(),
        "local_ai_rag": features.supported_rag_actions(),
        "local_ai_coord": features.supported_coord_actions(),
    }
    assert "local_ai_command" not in expected_schemas
    for tool, actions in expected_actions.items():
        if tool not in expected_schemas:
            assert not actions, f"disabled tool {tool} unexpectedly has actions"
            continue
        assert expected_schemas[tool]["parameters"]["properties"]["action"]["enum"] == actions
    for name, expected in expected_schemas.items():
        serialized_expected = json.loads(json.dumps(expected))
        serialized_expected["x-capability-generation"] = features.capability_generation
        assert json.loads((schema_dir / f"{name}.json").read_text(encoding="utf-8")) == serialized_expected
    policy = (install_dir / "generated" / "agent-policy.md").read_text(encoding="utf-8")
    assert policy == generate_global_policy(generated_config) + "\n"


def test_setup_generated_work_surface_tracks_effective_capability_profile(tmp_path, monkeypatch):
    from capability_evidence_support import execution_manifest_for_operations
    from local_ai_hub import model_capability_matrix

    defaults = tomllib.loads((ROOT / "src" / "local_ai_hub" / "defaults.toml").read_text(encoding="utf-8"))
    base = deep_merge(defaults, {})
    base["_hardware"] = {"profile": "balanced"}
    base["models"]["fast_code"] = "fixture-text"
    base["ollama"]["enabled"] = True  # explicit synthetic configured provider
    base["features"].update(bounded_local_work=True, work_orchestrator=True)
    base["work_orchestrator"]["enabled"] = True

    manifest = execution_manifest_for_operations((("local_ai_work", "submit"),))
    load_manifest = model_capability_matrix.load_execution_manifest
    monkeypatch.setattr(model_capability_matrix, "load_execution_manifest",
                        lambda cfg: cfg.get("_execution_manifest") or load_manifest(cfg))
    profile_configs = [
        (profile, {**base, "_hardware": {"profile": profile}, "_execution_manifest": manifest})
        for profile in ("cpu", "integrated", "low", "balanced", "medium", "high", "max")
    ]

    generated = {}
    for label, config in [("base", base), *profile_configs]:
        install_dir = tmp_path / label
        install_dir.mkdir()
        setup.write_generated_agent_manifests(install_dir, Path(sys.executable), None, config)
        schemas = generate_mcp_tool_schemas(config)
        schema_path = install_dir / "generated" / "schemas" / "local_ai_work.json"
        generated[label] = (
            schemas["local_ai_work"]["parameters"]["properties"]["action"]["enum"],
            json.loads(schema_path.read_text(encoding="utf-8"))["parameters"]["properties"]["action"]["enum"],
            (install_dir / "generated" / "agent-policy.md").read_text(encoding="utf-8"),
        )

    for profile in ("base", "cpu", "integrated", "low", "balanced", "medium", "high", "max"):
        # A configured route and quality evidence do not override the
        # effective minimum for new bounded mutation.
        allowed = profile in {"base", "balanced", "medium", "high", "max"}
        assert ("submit" in generated[profile][0]) == allowed
        assert generated[profile][0] == generated[profile][1]
        assert ('local_ai_work(action="submit", mode="bounded")' in generated[profile][2]) == allowed
        assert {"status", "wait", "get", "cancel"}.issubset(generated[profile][0])
    assert generated["base"][0] == generated["balanced"][0]
    assert generated["high"][0] == generated["max"][0]


def test_install_update_security_prompts_match_current_http_contract() -> None:
    docs = ROOT / "docs"
    prompts = tuple(
        (docs / name).read_text(encoding="utf-8")
        for name in ("INSTALL_PROMPT.md", "UPDATE_PROMPT.md")
    )
    mcp = (docs / "MCP_AND_AGENTS.md").read_text(encoding="utf-8")
    http = (docs / "HTTP_API.md").read_text(encoding="utf-8")
    security = (docs / "SECURITY_MODEL.md").read_text(encoding="utf-8")
    config = (docs / "CONFIGURATION.md").read_text(encoding="utf-8")

    assert all("(MCP_AND_AGENTS.md)" in prompt for prompt in prompts)
    assert "(HTTP_API.md)" in mcp
    assert "(SECURITY_MODEL.md)" in http

    assert "loopback-only and single-owner" in mcp
    assert "non-loopback bind settings reject at startup" in http
    assert "GET /health" in http and "GET /ready" in http
    assert "remote binding or remote Hub access is unsupported" in config
    assert "loopback HTTP/MCP calls need no Hub token" in config
    assert "keys reject by presence, including empty values" in config
    for field in ("api_token", "supervisor_token", "action_tokens", "api_token_permissions"):
        assert f"`security.{field}`" in config
    assert "There is no Hub bearer token, user-account database or tenant namespace" in security
    assert "X-LocalAI-Tenant" in security and "headers are rejected" in security

    for document in (*prompts, mcp, http, security, config):
        normalized = document.lower().replace("`", "")
        for unsupported_claim in (
            "at least 16 characters",
            "api_token_permissions grants",
            "principal namespace uses",
            "maximum 32",
            "hmac-sha256",
            "effective tenant as root-",
        ):
            assert unsupported_claim not in normalized
