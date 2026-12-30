from __future__ import annotations

import json
import os
import re
import subprocess
import tomllib
from pathlib import Path

from local_ai_hub import __version__
from local_ai_hub.generator import write_all_generated
from local_ai_hub.hardware import profile_overrides

ROOT = Path(__file__).resolve().parents[1]


def test_release_metadata_and_documentation_are_current():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert __version__ == project["project"]["version"]
    release = json.loads((ROOT / "RELEASE.json").read_text(encoding="utf-8"))
    assert release["version"] == __version__ and release["status"] in {"release-candidate", "production-ready"}
    assert f'placeholder: "{__version__}"' in (ROOT / ".github" / "ISSUE_TEMPLATE" / "bug_report.yml").read_text(encoding="utf-8")
    required = {
        "ARCHITECTURE.md", "INSTALLATION.md", "CONFIGURATION.md", "MCP_AND_AGENTS.md",
        "HTTP_API.md", "DESKTOP_PARITY.md", "OPERATIONS.md", "SECURITY_MODEL.md",
        "TESTING.md", "TROUBLESHOOTING.md",
    }
    assert required <= {p.name for p in (ROOT / "docs").glob("*.md")}



def test_release_uses_only_current_local_ai_hub_contracts():
    roots = [ROOT / "src", ROOT / "tools", ROOT / "docs", ROOT / "skills", ROOT / "tests"]
    files = [ROOT / name for name in ("README.md", "CHANGELOG.md", "FEATURES.md", "AGENTS.md", "CONTRIBUTING.md", "SECURITY.md")]
    for base in roots:
        for path in base.rglob("*"):
            if path.is_file() and path.suffix in {".py", ".md", ".toml", ".yml", ".yaml"}:
                relative = path.relative_to(ROOT)
                if relative.parts[:2] in {("docs", "superpowers"), ("docs", "audits"), ("docs", "history")} or relative in {
                    Path("docs/agent-evaluation/results.md"),
                    Path("docs/agent-evaluation/evaluation-key.md"),
                    Path("docs/agent-evaluation/preprocessing-card-benchmark-v1.json"),
                }:
                    continue
                files.append(path)

    current_major = int(__version__.split(".", 1)[0])
    historical_majors = tuple(str(n) for n in range(1, min(current_major, 4)))
    # The v3 contract no longer contains migration/version markers.  The word
    # "blended" remains valid for the compatibility estimate of old telemetry
    # rows, so it must not be treated as a historical release marker.
    # Check the retired field itself, not unrelated compound identifiers such
    # as a desktop test describing its platform bundle metadata.
    retired_field = re.compile(r"\b" + re.escape("bundle" + "_version") + r"\b")
    forbidden = []
    for major in historical_majors:
        forbidden.extend((f"Version {major}.", f"version {major}.", f"/v{major}/"))
    for path in files:
        text = path.read_text(encoding="utf-8")
        relative = path.relative_to(ROOT)
        if (relative.parts[0] == "docs" and len(relative.parts) == 2
                and text.splitlines()[:1] == ["<!-- historical-document -->"]):
            continue  # Preserve dated evidence without treating it as the active Hub contract.
        assert not retired_field.search(text), f"retired bundle metadata field in {path.relative_to(ROOT)}"
        if path == ROOT / "tools" / "release_inventory.py":
            # OSV versions its external API independently of the Hub contract.
            text = text.replace("https://api.osv.dev/" + "v1" + "/querybatch", "OSV_QUERYBATCH")
        if path == ROOT / "tools" / "generate_audit_acceptance.py":
            # Python's interpreter selector is unrelated to Hub schema versions.
            text = text.replace("--python-" + "version ", "PYTHON_VERSION_ARGUMENT ")
        if path == ROOT / "tools" / "benchmark_semantic_consistency.py":
            # Seeded historical routes are benchmark inputs, not Hub runtime aliases.
            text = re.sub(r"/v[1-3]/", "/benchmark-route/", text)
        if path == ROOT / "tools" / "benchmark_embedding_hybrid.py":
            # The benchmark calls provider embedding APIs, not versioned Hub routes.
            text = text.replace('/' + 'v1' + '/', 'EXTERNAL_PROVIDER_ROUTE/')
        if path in {ROOT / "tests" / "unit" / "test_search_endpoint_precision.py",
                    ROOT / "tests" / "test_mixed_scheduler_integration.py",
                    ROOT / "tests" / "acceptance" / "test_magnitude_native_metadata.py",
                    ROOT / "tests" / "test_basalt_reasoning_control.py",
                    ROOT / "tests" / "test_basalt_resource_acquisition_bounds.py",
                    ROOT / "tests" / "test_basalt_runtime.py",
                    ROOT / "tests" / "test_basalt_tool_result_scope.py",
                    ROOT / "tests" / "test_llama_dispatch_http_fixture.py",
                    ROOT / "tests" / "test_magnitude_generation_role_gate.py",
                    ROOT / "tests" / "test_magnitude_proxy_predispatch.py",
                    ROOT / "tests" / "test_magnitude_runtime_integration.py",
                    ROOT / "tests" / "test_magnitude_service.py",
                    ROOT / "tests" / "test_magnitude_thinking_policy.py",
                    ROOT / "tests" / "test_magnitude_transport.py",
                    ROOT / "tests" / "test_native_elastic_idle.py",
                    ROOT / "tests" / "test_native_tool_dialect.py",
                    ROOT / "tests" / "test_native_transport_admission.py",
                    ROOT / "tests" / "test_nomic_managed_owner.py",
                    ROOT / "tests" / "test_shared_native_stream_provider_contract.py",
                    ROOT / "tests" / "test_supervisor_vision_attestation.py",
                    ROOT / "src" / "local_ai_hub" / "basalt_provider.py",
                    ROOT / "src" / "local_ai_hub" / "basalt_runtime.py",
                    ROOT / "src" / "local_ai_hub" / "embeddings.py",
                    ROOT / "src" / "local_ai_hub" / "magnitude_service.py",
                    ROOT / "src" / "local_ai_hub" / "magnitude_transport.py",
                    ROOT / "src" / "local_ai_hub" / "nomic_candidate_execution.py",
                    ROOT / "src" / "local_ai_hub" / "nomic_managed_owner.py"}:
            # These provider and backend protocols are not the retired Hub API.
            text = text.replace('/' + 'v1' + '/', 'EXTERNAL_API_ROUTE/')
        if path in {ROOT / "tests" / "test_llama_cpp_runtime.py",
                    ROOT / "tests" / "test_llama_cpp_routing.py"}:
            # llama.cpp's OpenAI-compatible endpoint is not a Hub API contract.
            text = text.replace('/' + 'v1' + '/chat/completions', 'EXTERNAL_API_ROUTE/chat/completions')
        if path == ROOT / "tests" / "unit" / "test_llama_cpp_stream_completion.py":
            text = text.replace('/' + 'v1' + '/completions', 'EXTERNAL_API_ROUTE/completions')
        if path == ROOT / "tests" / "test_t04_current_root_acceptance.py":
            # This negative test asserts that a retired Hub route is rejected.
            text = text.replace('/' + 'v1' + '/', 'RETIRED_ROUTE_REJECTION_FIXTURE/')
        if path == ROOT / "tests" / "test_antigravity_setup.py":
            # Google Antigravity schema URI uses external v1 path.
            text = text.replace('/' + 'v1' + '/', '/EXTERNAL_SCHEMA_VERSION/')
        if path.parent == ROOT / "docs" / "agent-evaluation" and path.name in {
            "local-model-gpu-cases.md", "local-model-gpu-scoring.md",
        }:
            # The independent benchmark protocol has its own version numbering.
            text = text.replace("Version " + "1.", "BENCHMARK_PROTOCOL_VERSION")
        for token in forbidden:
            assert token not in text, f"historical contract token {token!r} in {path.relative_to(ROOT)}"

    old_major_pattern = "|".join(re.escape(major) for major in historical_majors)
    historical_name = re.compile(rf"(?:^|[_-])v(?:{old_major_pattern})(?:[_.-]|$)|phase[0-9]+", re.IGNORECASE)
    if (ROOT / ".git").exists():
        candidate_names = subprocess.check_output(
            ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
            cwd=ROOT,
        ).split(b"\0")
        candidates = (ROOT / os.fsdecode(name) for name in candidate_names if name)
    else:
        candidates = ROOT.rglob("*")
    for path in candidates:
        if (path.parent == ROOT / "tests" / "fixtures"
                and path.name.startswith("embedding_retrieval_") and path.suffix == ".json"):
            continue  # Fixture schema version, independent of the Hub release.
        if path.relative_to(ROOT) == Path("docs/EMBEDDING_TRAINING_V2.md"):
            continue  # Training-spec revision, independent of the Hub release.
        if path.relative_to(ROOT) == Path("tools/model_training/train_nomic_v2_moe.py"):
            continue  # Nomic model family version, independent of the Hub release.
        if re.match(r"t\d{2}[-_].*(?:-|_)v\d+", path.name, re.IGNORECASE):
            continue  # task/test artifact version, not a Local AI Hub product release
        relative = path.relative_to(ROOT)
        if relative.parts[:2] == ("docs", "integration") or (
            path.parent == ROOT / "docs"
            and re.match(r"(?:integration-|SYNC_|STASH_|T\d+.*(?:SYNC|HANDOFF|FILES)|WORKTREE_|PRIORITY_STASH)", path.name, re.IGNORECASE)
        ):
            continue  # internal integration ledgers are excluded from the source distribution
        if relative.parent == Path("docs/agent-evaluation") and path.name.startswith(("preprocessing-card-", "vee-semantic-live-")):
            continue  # benchmark run versions are evidence revisions, not product contracts
        if path.is_file() and not any(part in {
            ".git", "__pycache__", ".pytest_cache", ".venv", "tool-envs", "state", "data", ".handoff", "artifacts",
            "generated", "backups", "migration-backups", "dist", "build", "handoff", "T18-review-artifacts-20260928",
        } or part.startswith(".venv") for part in path.parts):
            assert not historical_name.search(path.name), f"historical release name: {path.relative_to(ROOT)}"

def test_release_has_compact_mcp_surface_and_tool_first_policy(tmp_path: Path):
    source = (
        (ROOT / "src" / "local_ai_hub" / "mcp_server.py").read_text(encoding="utf-8")
        + (ROOT / "src" / "local_ai_hub" / "mcp_tools_repo.py").read_text(encoding="utf-8")
    )
    descriptions = (ROOT / "src" / "local_ai_hub" / "mcp_tool_descriptions.py").read_text(encoding="utf-8")
    assert "mcp.tool()" in source and source.count("mcp.tool()") == 7
    assert "Omitted mode selects adaptive" in descriptions
    assert "context mode must be adaptive" in source
    assert "CodeGraphContext" not in source and "handmade grep terms" in descriptions
    write_all_generated({"models": {"fast_code": "qwen2.5-coder:7b"}}, tmp_path)
    skill = (tmp_path / "skills" / "local-ai-orchestrator" / "SKILL.md").read_text(encoding="utf-8")
    assert "native" in skill and "indexed" in skill
    assert "indexed" in skill and "bounded" in skill
    assert "semantic" in skill and "native command tool" in skill
    assert "local_ai_command" not in skill
    assert "CodeGraphContext" in skill and "optional standalone CLI/MCP" in skill
    installation = (ROOT / "docs" / "INSTALLATION.md").read_text(encoding="utf-8")
    assert "## Optional standalone tool: CodeGraphContext" in installation
    assert "CodeGraphContext is a separate tool with no Hub backend or installer integration" in installation
    assert "configure it directly with the agent that should use it" in installation
    assert "not part of the Hub's `local-ai` MCP entry" in installation


def test_canonical_prompts_share_profile_and_installation_docs_own_standalone_setup():
    for name in ("INSTALL_PROMPT.md", "UPDATE_PROMPT.md"):
        prompt = (ROOT / "docs" / name).read_text(encoding="utf-8")
        assert "(MODEL_CAPABILITIES.md)" in prompt
        assert "(MCP_AND_AGENTS.md)" in prompt
        assert "INSTALLATION.md" in prompt
        assert "Local model routing starts" not in prompt
    installation = (ROOT / "docs/INSTALLATION.md").read_text(encoding="utf-8")
    assert "## Optional standalone tool: CodeGraphContext" in installation
    assert "CodeGraphContext is a separate tool with no Hub backend or installer integration" in installation


def test_optional_codegraph_boundary_lives_in_installation_guide():
    installation = (ROOT / "docs/INSTALLATION.md").read_text(encoding="utf-8")
    assert not (ROOT / "docs" / "DASHBOARD.md").exists()
    assert "## Optional standalone tool: CodeGraphContext" in installation
    assert "CodeGraphContext is a separate tool with no Hub backend or installer integration" in installation


def test_python_sdk_documents_seven_common_workflows():
    sdk = (ROOT / "docs" / "PYTHON_SDK.md").read_text(encoding="utf-8")
    for step in (
        "/api/repo/callers",
        "/api/context/pack",
        "verify_completion",
        "continue_conversation",
        "/api/async-jobs",
        "task_resume",
        "/api/evidence/get",
    ):
        assert step in sdk


def test_installation_docs_match_declared_python_extras():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    extras = project["project"]["optional-dependencies"]
    installation = (ROOT / "docs" / "INSTALLATION.md").read_text(encoding="utf-8")
    extras_list = re.search(
        r"Optional extras are declared in \[`pyproject\.toml`\]\(\.\./pyproject\.toml\): ([^.]+)\.",
        installation,
    )
    assert extras_list is not None
    documented = re.findall(r"`([^`]+)`", extras_list.group(1))

    assert "install `.[dev]`" in installation
    assert "install the `ml-tests` extra" in installation
    assert sorted([*documented, "dev", "ml-tests"]) == sorted(extras)


def test_guarded_context_release_contract_documents_default_flow_and_fallbacks():
    configuration = (ROOT / "docs" / "CONFIGURATION.md").read_text(encoding="utf-8")
    http_api = (ROOT / "docs" / "HTTP_API.md").read_text(encoding="utf-8")
    testing = (ROOT / "docs" / "TESTING.md").read_text(encoding="utf-8")
    policy = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    combined = "\n".join((configuration, http_api, testing, policy))

    required = (
        "[context.preloads]",
        'local_ai_repo(action=\"context\")',
        "plan",
        "edit",
        "review",
        "test",
        "handoff",
        "evidence_ids",
        "repo_revision",
        "stale",
        "requires_approval",
        "Deterministic/indexed evidence is authoritative",
        "`adaptive`",
        "`fast`",
    )
    assert all(term in combined for term in required)

    for code in ("preload_missing_file", "agent_state_disabled"):
        assert f'"{code}"' in http_api

    assert '"preload_missing"' not in http_api
    assert "context_source" in http_api and "deterministic-fast" in http_api
    assert "continuation" in http_api
    assert "model_degraded" in http_api and "model_degraded_reason" in http_api
    assert "code_intelligence_unavailable" not in http_api
    assert "local_model_timeout" not in http_api

    warning_fields = (
        "severity", "code", "message", "evidence_ids", "affected_paths",
        "recommended_action", "requires_approval",
    )
    assert all(field in http_api for field in warning_fields)


def test_release_docs_match_stable_defaults_and_ci_gate():
    defaults = tomllib.loads((ROOT / "defaults.toml").read_text(encoding="utf-8"))
    assert defaults["agent_state"] == {
        "enabled": True,
        "event_retention_days": 30,
        "max_payload_bytes": 65536,
        "snapshot_interval_events": 50,
        "cleanup_batch_size": 100,
        "problem_reviewers": {},
        "learning_reviewers": {},
    }

    configuration = (ROOT / "docs" / "CONFIGURATION.md").read_text(encoding="utf-8")
    for claim in (
        "event_retention_days = 30",
        "max_payload_bytes = 65536",
        "snapshot_interval_events = 50",
        "cleanup_batch_size = 100",
    ):
        assert claim in configuration
    assert "`retention_days = 30`" not in configuration
    assert "max_event_bytes = 65536" not in configuration

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "(docs/MODEL_CAPABILITIES.md)" in readme
    capabilities = (ROOT / "docs/MODEL_CAPABILITIES.md").read_text(encoding="utf-8")
    assert f'`{defaults["models"]["embedding"]}`' in capabilities
    assert "reranker" not in defaults["models"]
    assert "Neural reranking has been completely retired" in capabilities
    assert "## Placement and fallback" in capabilities
    assert "before claiming GPU/NPU use" in capabilities
    assert "### Shared-memory iGPU and Intel NPU" in configuration

    testing = (ROOT / "docs" / "TESTING.md").read_text(encoding="utf-8")
    for step in ("release_check.py", "release_check.py --post-test", "separate clean release checkout", "python tools/check_desktop_cutover.py"):
        assert step in testing
    cleanup_warning = "Do not use `git clean -fdX` to turn a live developer installation into one."
    testing_prose = " ".join(testing.split())
    assert cleanup_warning in testing_prose
    assert "git clean -fdX" not in testing_prose.replace(cleanup_warning, "", 1)
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "ci_provider_assets.py capture" in workflow
    assert "ci_provider_assets.py cleanup" in workflow
    assert "run: python tools/check_desktop_cutover.py" in workflow


def test_no_personal_paths_or_runtime_payloads_in_tracked_release_sources():
    forbidden = ("C:" + "\\Users\\" + "Adam", "/Users/" + "Adam", "DROP" + "IN", "RTX " + "4060")
    skip_parts = {
        ".git", "__pycache__", ".pytest_cache", ".venv", "tool-envs", "state", "data", "generated", "target", "build", "dist",
        ".agents", ".serena", ".superpowers", ".handoff", ".local-ai-hub", ".t03-root-current-overlay", "artifacts", "agy-contextless-workspace",
        "backups", "migration-backups", ".worktrees", "handoff", "T18-review-artifacts-20260928",
        ".ownership", ".local-ai-hub-superpowers", "scratch",
    }
    skip_files = {
        "ORIGINAL_REQUEST.md", ".coverage", "config.toml", "config.runtime.toml", "config.runtime.toml.lock", "setup-report.json",
    }
    if (ROOT / ".git").exists():
        names = subprocess.check_output(["git", "ls-files", "-z", "--cached"], cwd=ROOT).split(b"\0")
        candidates = (ROOT / os.fsdecode(name) for name in names if name)
    else:
        candidates = ROOT.rglob("*")
    for path in candidates:
        if not path.is_file():
            continue
        relative = path.relative_to(ROOT)
        if relative == Path("VALIDATION.md"):
            continue  # Local validation log is excluded from release sources.
        if path.parent == ROOT / "docs" and path.match("REPO_WIDE_END_TO_END_AUDIT_*.md"):
            continue  # Excluded by MANIFEST.in.
        if any(part in skip_parts or part.startswith((".venv", ".mypy", ".ruff")) for part in relative.parts) or path.name in skip_files or path.name.startswith(".coverage"):
            continue
        if path.parent == ROOT / "docs" and path.name.startswith("integration-"):
            continue  # internal integration notes are excluded from the source distribution
        if relative.parts[:2] == ("docs", "integration") or (
            path.parent == ROOT / "docs"
            and re.match(r"(?:SYNC_|STASH_|T\d+.*(?:SYNC|HANDOFF|FILES)|WORKTREE_|PRIORITY_STASH)", path.name, re.IGNORECASE)
        ):
            continue
        # MANIFEST.in excludes release-plan and audit docs from the source distribution.
        if path.relative_to(ROOT).parts[:2] in {("docs", "superpowers"), ("docs", "audits"), ("docs", "history")}:
            continue
        if (
            path.suffix in {".pyc", ".sqlite3", ".db", ".zip", ".pkl"}
            or ".local-ai-hub-backup-" in path.name
            or path.name.startswith(".local-ai-hub-")
            or path.name.startswith("config.toml.backup-")
        ):
            continue
        if relative in {
            Path("docs/agent-evaluation/results.md"),
            Path("docs/agent-evaluation/evaluation-key.md"),
        }:
            continue  # local/private evaluation outputs are not release sources
        if relative.parts[0].startswith(".t") and "overlay" in relative.parts[0]:
            continue  # internal candidate overlays are not release sources
        try:
            with path.open(encoding="utf-8") as source:
                tail = ""
                while chunk := source.read(65536):
                    text = tail + chunk
                    if relative in {Path("docs/agent-evaluation/local-model-4060-smoke-2026-11-01.md"),
                                    Path("docs/agent-evaluation/local-model-gpu-cases.md")}:
                        text = text.replace("RTX " + "4060", "RECORDED_GPU_MODEL")
                    assert not any(token in text for token in forbidden), f"forbidden release token in {relative}"
                    tail = chunk[-128:]
        except UnicodeDecodeError:
            continue


def test_telemetry_export_defaults_inside_state_dir(tmp_path: Path):
    from tools import telemetry_report

    output = telemetry_report._default_output_path(tmp_path / "state")
    assert output.parent == (tmp_path / "state" / "diagnostics").resolve()
    assert output.name.startswith("local-ai-diagnostics-")
    assert output.suffix == ".json"


def test_agent_and_python_matrix_contracts():
    defaults = (ROOT / "defaults.toml").read_text(encoding="utf-8")
    for key in ("cursor = true", "windsurf = true", "copilot = true", "git_files_timeout_seconds", "watcher_refresh_seconds"):
        assert key in defaults
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    for version in ("3.11", "3.12", "3.13", "3.14"):
        assert version in ci
    setup_source = (ROOT / "tools" / "setup.py").read_text(encoding="utf-8")
    assert ".cursor" in setup_source and "windsurf" in setup_source and ".copilot" in setup_source


def test_bounded_runtime_and_sqlite_contracts():
    defaults = (ROOT / "defaults.toml").read_text(encoding="utf-8")
    for key in ("max_concurrent_requests", "request_body_timeout_seconds", "max_caller_wait_timeout_seconds", "coalesced_wait_seconds", "extra_mcp_json_paths", "extra_vscode_mcp_paths"):
        assert key in defaults
    assert (ROOT / "src" / "local_ai_hub" / "sqlite_support.py").exists()
    http = (
        (ROOT / "src" / "local_ai_hub" / "http_server.py").read_text(encoding="utf-8")
        + (ROOT / "src" / "local_ai_hub" / "http_routes_post.py").read_text(encoding="utf-8")
    )
    assert "BoundedSemaphore" in http and "Retry-After: 1" in http and "APP.scheduler.submit" in http
    scheduler = (ROOT / "src" / "local_ai_hub" / "scheduler.py").read_text(encoding="utf-8")
    assert "max_caller_wait_timeout_seconds" in scheduler and "model_switch_failure_cooldown_seconds" in scheduler


def test_agent_policy_and_packaging_hardening_contracts(tmp_path: Path):
    write_all_generated({"models": {"fast_code": "qwen2.5-coder:7b"}}, tmp_path)
    skill = (tmp_path / "skills" / "local-ai-orchestrator" / "SKILL.md").read_text(encoding="utf-8")
    assert "reuse fresh sufficient repository evidence" in skill.lower()
    assert "in_progress=true" in skill and "never poll" in skill
    for phrase in ("READ-ONLY AUDIT CONTRACT", "git worktree add", "terminal=true", "host's advertised native subagent tools and permissions", "approval boundaries"):
        assert phrase in skill
    setup_source = (ROOT / "tools" / "setup.py").read_text(encoding="utf-8")
    assert "extra_mcp_json_paths" in setup_source and "extra_vscode_mcp_paths" in setup_source
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "wheel-smoke" in ci
    install_sh = (ROOT / "install.sh").read_text(encoding="utf-8")
    assert "zypper" in install_sh and "apk" in install_sh and "pacman" in install_sh
    install_ps1 = (ROOT / "install.ps1").read_text(encoding="utf-8")
    assert "Python314" in install_ps1


def test_agent_prompts_link_durable_task_and_async_lifecycle():
    for name in ("INSTALL_PROMPT.md", "UPDATE_PROMPT.md"):
        prompt = (ROOT / "docs" / name).read_text(encoding="utf-8")
        assert "(MCP_AND_AGENTS.md)" in prompt
        assert "(VERIFIED_EXECUTION.md)" in prompt
    contract = (ROOT / "docs/MCP_AND_AGENTS.md").read_text(encoding="utf-8")
    assert "task_create" in contract and "task_checkpoint" in contract
    assert "bounded `wait`" in contract and "Do not poll in loops" in contract


def test_generated_skills_are_ignored_in_source_tree():
    gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
    for pattern in (
        "/skills/local-ai-orchestrator/SKILL.md",
        "/skills/local-ai-orchestrator/references/*.md",
        "/skills/token-economizer/SKILL.md",
    ):
        assert pattern in gitignore


def test_update_prompt_preserves_exact_revision_and_generated_artifact_safety():
    prompt = (ROOT / "docs" / "UPDATE_PROMPT.md").read_text(encoding="utf-8")
    assert "git pull --ff-only origin main" not in prompt
    assert "verified release or exact" in prompt and "revision I selected" in prompt
    assert "Never turn a dirty source checkout into an update target by reset or deletion" in prompt
    assert "checked-in/generated schemas" not in prompt
    assert "generated skills, global instructions and MCP manifests" in prompt
    assert "tools/hubctl.py generate --install" in prompt


def test_public_contract_notes_match_install_update_and_generated_skill(tmp_path: Path):
    write_all_generated({"models": {"fast_code": "qwen2.5-coder:7b"}}, tmp_path)
    prompts = [
        (ROOT / "docs" / "INSTALL_PROMPT.md").read_text(encoding="utf-8"),
        (ROOT / "docs" / "UPDATE_PROMPT.md").read_text(encoding="utf-8"),
    ]
    mcp_docs = (ROOT / "docs" / "MCP_AND_AGENTS.md").read_text(encoding="utf-8")
    generated = (tmp_path / "skills" / "local-ai-orchestrator" / "SKILL.md").read_text(encoding="utf-8")
    generic_manifest = json.loads((tmp_path / "generated" / "mcp-servers.json").read_text(encoding="utf-8"))
    vscode_manifest = json.loads((tmp_path / "generated" / "vscode-mcp.json").read_text(encoding="utf-8"))
    rag_schema = json.loads((tmp_path / "generated" / "schemas" / "local_ai_rag.json").read_text(encoding="utf-8"))
    generic_entry = generic_manifest["mcpServers"]["local-ai"]
    vscode_entry = vscode_manifest["servers"]["local-ai"]
    assert generic_entry["args"] == ["-m", "local_ai_hub.mcp_server"]
    assert generic_entry["env"]["LOCAL_AI_AGENT"] == "generic"
    assert vscode_entry["type"] == "stdio"
    assert vscode_entry["env"]["LOCAL_AI_AGENT"] == "copilot"
    rag_properties = rag_schema["parameters"]["properties"]
    assert {"ingest_document", "ingest_diagram"} <= set(rag_properties["action"]["enum"])
    assert {"content", "title", "metadata", "image_path", "caption"} <= rag_properties.keys()
    ingest_notes = (
        'non-empty `content` is required; `title` and `metadata` are optional.',
        'Success returns `success`, `workspace`, `document_title`, `chunks_ingested`, and `embedded`.',
        'Embedding errors do not stop lexical publication.',
        '`image_path` must resolve to an existing `.png`, `.jpg`, `.jpeg`, `.webp`, `.svg`, or `.bmp` file; `caption` and `metadata` are optional.',
        'Success also returns `diagram_indexed` and the resolved image path.',
    )
    synthesis_notes = (
        "`disable_llm_card_synthesis = true` skips LLM synthesis for unparsed file cards and stores deterministic stubs.",
        "It does not disable module/project cards:",
        '`prefer_deterministic_modules` and `prefer_deterministic_project` are separate preferences',
        "either path can use background LLM synthesis when deterministic output is unavailable or below its confidence threshold.",
        "Check active configuration and backend state before claiming synthesis is disabled.",
    )
    notes = (
        *ingest_notes,
        '`local_ai_repo(action="pipeline")` accepts closed step objects',
        '`local_ai_artifact(action="list")` does not require `artifact_id`',
        '`local_ai_coord(action="pubsub_poll")` accepts `after_seq`',
        '`local_ai_coord` bounds `max_tokens` to 0 through 100000.',
        "Repository pipelines serialize preprocessing mutation actions with other mutating steps.",
        "CodeGraphContext/KuzuDB was removed from Local AI Hub.",
        "optional standalone CLI/MCP",
        "It is not a Hub dependency, runtime, backend, or MCP integration.",
        *synthesis_notes,
    )

    assert all("(MCP_AND_AGENTS.md)" in prompt for prompt in prompts)
    for note in notes:
        if note.startswith('`image_path`'):
            assert (
                '`image_path` must resolve to an existing `.png`, `.jpg`, `.jpeg`, '
                '`.webp`, `.svg`, or `.bmp` file within that root, without symlink/junction escapes; '
                '`caption` and `metadata` are optional.'
            ) in generated
        else:
            assert note in generated
    assert "(HTTP_API.md)" in mcp_docs
    assert "(MODEL_CAPABILITIES.md)" in mcp_docs
    assert all(note in generated for note in synthesis_notes)


def test_install_and_update_prompts_share_profile_aware_model_routing():
    for name in ("INSTALL_PROMPT.md", "UPDATE_PROMPT.md"):
        prompt = (ROOT / "docs" / name).read_text(encoding="utf-8")
        assert "[Model capabilities](MODEL_CAPABILITIES.md)" in prompt
        assert "from the active configuration" in prompt
        assert "Do not copy a static catalog or a hardware-profile model table" in prompt
