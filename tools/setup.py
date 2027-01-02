from __future__ import annotations

import argparse
import copy
import datetime as dt
import fnmatch
import importlib.util
import hashlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import tomllib
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from contextlib import ExitStack, closing, contextmanager
from time import monotonic, sleep
from typing import Any, Callable

_skill_ownership_spec = importlib.util.spec_from_file_location(
    "_local_ai_hub_skill_ownership", Path(__file__).with_name("skill_ownership.py")
)
if _skill_ownership_spec is None or _skill_ownership_spec.loader is None:
    raise ImportError("could not load sibling skill_ownership.py")
_skill_ownership_module = importlib.util.module_from_spec(_skill_ownership_spec)
_skill_ownership_spec.loader.exec_module(_skill_ownership_module)
install_owned_skill = _skill_ownership_module.install_skill
get_user_homes = _skill_ownership_module.get_user_homes
_install_ownership_spec = importlib.util.spec_from_file_location(
    "_local_ai_hub_install_ownership", Path(__file__).with_name("install_ownership.py")
)
if _install_ownership_spec is None or _install_ownership_spec.loader is None:
    raise ImportError("could not load sibling install_ownership.py")
_install_ownership_module = importlib.util.module_from_spec(_install_ownership_spec)
_install_ownership_spec.loader.exec_module(_install_ownership_module)
write_install_manifest = _install_ownership_module.write_install_manifest
record_external_block = _install_ownership_module.record_external_block
adopt_external_block = _install_ownership_module.adopt_external_block
assert_external_block_writable = _install_ownership_module.assert_external_block_writable
record_external_json_key = _install_ownership_module.record_external_json_key
assert_external_json_key_writable = _install_ownership_module.assert_external_json_key_writable
adopt_external_json_key = _install_ownership_module.adopt_external_json_key
record_external_json_list_item = _install_ownership_module.record_external_json_list_item
record_external_json_container = _install_ownership_module.record_external_json_container
record_external_file = _install_ownership_module.record_external_file
assert_external_file_writable = _install_ownership_module.assert_external_file_writable
forget_external_record = _install_ownership_module.forget_external_record
_ACTIVE_INSTALL_ROOT: Path | None = None
_ADOPT_UNOWNED_HUB_BLOCKS = True
_REPLACE_EDITED_HUB_BLOCKS = False
_REFRESH_HUB_SKILLS = False


def _assert_or_adopt_external_block(path: Path, owner_marker: dict[str, str], current_block: str) -> bool:
    """Return True only when an explicit generate-only override replaces an edited Hub block."""
    if _ACTIVE_INSTALL_ROOT is None:
        return False
    try:
        assert_external_block_writable(
            _ACTIVE_INSTALL_ROOT, path, owner_marker=owner_marker, current_block=current_block
        )
    except ValueError as exc:
        error = str(exc)
        if _REPLACE_EDITED_HUB_BLOCKS and "owned external block was edited" in error:
            log(f"Replacing edited marked Hub block after full-file backup: {path}")
            return True
        if not _ADOPT_UNOWNED_HUB_BLOCKS or "external block has no ownership record" not in error:
            raise
        reason = "Operator requested installation of current Local AI Hub agent instructions and MCP settings."
        if adopt_external_block(
            _ACTIVE_INSTALL_ROOT, path, owner_marker=owner_marker, expected_block=current_block,
            consent=True, audit_reason=reason,
        ):
            log(f"Adopted existing Local AI Hub block with rollback snapshot: {path}")
    return False

_update_transaction_spec = importlib.util.spec_from_file_location(
    "_local_ai_hub_update_transaction", Path(__file__).with_name("update_transaction.py")
)
if _update_transaction_spec is None or _update_transaction_spec.loader is None:
    raise ImportError("could not load sibling update_transaction.py")
_update_transaction_module = importlib.util.module_from_spec(_update_transaction_spec)
_update_transaction_spec.loader.exec_module(_update_transaction_module)
replace_install_payload = _update_transaction_module.replace_install_payload
RETIRED_INSTALL_FILES = _update_transaction_module.RETIRED_INSTALL_FILES
stop_existing_runtime = _update_transaction_module.stop_existing_runtime
installation_update_lock = _update_transaction_module.installation_update_lock
_setup_wizard_spec = importlib.util.spec_from_file_location("_local_ai_hub_setup_wizard", Path(__file__).with_name("setup_wizard.py"))
if _setup_wizard_spec is None or _setup_wizard_spec.loader is None:
    raise ImportError("could not load sibling setup_wizard.py")
_setup_wizard_module = importlib.util.module_from_spec(_setup_wizard_spec)
_setup_wizard_spec.loader.exec_module(_setup_wizard_module)
configure_setup_choices = _setup_wizard_module.configure
apply_setup_choices = _setup_wizard_module.apply_choices
_setup_reinstall_spec = importlib.util.spec_from_file_location("_local_ai_hub_setup_reinstall", Path(__file__).with_name("setup_reinstall.py"))
if _setup_reinstall_spec is None or _setup_reinstall_spec.loader is None:
    raise ImportError("could not load sibling setup_reinstall.py")
_setup_reinstall_module = importlib.util.module_from_spec(_setup_reinstall_spec)
_setup_reinstall_spec.loader.exec_module(_setup_reinstall_module)
perform_full_reinstall = _setup_reinstall_module.perform_full_reinstall
_setup_report_spec = importlib.util.spec_from_file_location("_local_ai_hub_setup_report", Path(__file__).with_name("setup_report.py"))
if _setup_report_spec is None or _setup_report_spec.loader is None:
    raise ImportError("could not load sibling setup_report.py")
_setup_report_module = importlib.util.module_from_spec(_setup_report_spec)
_setup_report_spec.loader.exec_module(_setup_report_module)
write_setup_report = _setup_report_module.write_setup_report
setup_needs_repair = _setup_report_module.setup_needs_repair

SOURCE_ROOT = Path(__file__).resolve().parents[1]
# Keep the lexical path for safety checks; ``resolve()`` would erase evidence of
# a junction or symlink in one of the source checkout's ancestors.
UPDATE_SOURCE_ROOT = Path(__file__).absolute().parents[1]
VERIFIED_SOURCE_REVISION: str | None = None
VERIFIED_INSTALL_ROOT: Path | None = None
VERIFIED_ALLOW_DIRTY_SOURCE = False
SRC = SOURCE_ROOT / "src"
if str(SOURCE_ROOT) not in sys.path:
    sys.path.insert(0, str(SOURCE_ROOT))
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from tools.opencode_policy import OPENCODE_OUTPUT_TOKEN_LIMIT  # noqa: E402

from local_ai_hub.config import load_config as load_hub_config  # noqa: E402
from local_ai_hub import __version__  # noqa: E402
from local_ai_hub.install_identity import (  # noqa: E402
    INSTALL_MANIFEST_NAME,
    STATE_GUARD_NAME,
    InstallIdentityError,
    StateDirectoryLease,
    read_install_identity,
    read_state_owner_identity,
    restore_state_owner,
    state_directory_lease,
    transfer_state_owner,
)
from local_ai_hub.rag_storage import rag_index_fingerprint  # noqa: E402
from tools.config_migrations import _set_table_value, run_config_migrations  # noqa: E402
from tools.provider_generation_migration import (  # noqa: E402
    CODEX_MCP, incoming_codex_portable_preimages, legacy_codex_transport_preimages,
    previous_codex_transport_bytes, retire_owned_codex_standalone, retire_owned_json_standalone,
    verified_local_provider_origin, retire_owned_json_key,
)
from tools.local_provider_bundle import refresh_local_provider_bundle  # noqa: E402
from tools.retired_provider_hooks import migrate_retired_provider_hooks  # noqa: E402
from tools.setup_preflight import expand_directory, validate_install_paths  # noqa: E402
from tools.setup_runtime import SetupRuntimeTransaction, validate_installed_runtime_identity  # noqa: E402
from tools.setup_dependencies import (  # noqa: E402
    dependency_manifest_digests, unchanged_dependency_manifests, verify_selected_environment,
    verify_selected_environment_groups,
)
from tools.embedding_reset import (  # noqa: E402
    apply_embedding_reset, discard_embedding_reset_backup, restore_embedding_reset_backup,
)
from tools.prepare_release import version_parts  # noqa: E402
from tools.sync_provider_docs import (  # noqa: E402
    PROVIDERS,
    expected_files as expected_portable_provider_files,
    portable_provider_skills,
    write_provider_capability_manifests,
)
from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime, llama_cpp_backend_selection, llama_cpp_managed_selected  # noqa: E402
from local_ai_hub.features import FeatureSet, feature_allowed  # noqa: E402
from local_ai_hub.managed_routes import managed_model_names  # noqa: E402
from local_ai_hub.generator import (
    AUTOSETUP_POLICY_BEGIN as AUTOSETUP_BEGIN,
    AUTOSETUP_POLICY_END as AUTOSETUP_END,
    GLOBAL_POLICY_BEGIN,
    GLOBAL_POLICY_END,
    OPERATOR_PROMPT_BEGIN,
    OPERATOR_PROMPT_END,
    TOKEN_ECONOMY_POLICY_BEGIN,
    TOKEN_ECONOMY_POLICY_END,
    generate_antigravity_skill_policy,
    generate_autosetup_policy,
    generate_global_policy,
    generate_operator_prompt_guidance,
    generate_token_economy_policy,
    codex_plugin_transport_bytes,
    should_include_profiled_plugin_assets,
    write_all_generated,
)  # noqa: E402
_state_migrations_spec = importlib.util.spec_from_file_location("_local_ai_hub_state_migrations", Path(__file__).with_name("state_migrations.py"))
if _state_migrations_spec is None or _state_migrations_spec.loader is None:
    raise ImportError("could not load sibling state_migrations.py")
_state_migrations_module = importlib.util.module_from_spec(_state_migrations_spec)
_state_migrations_spec.loader.exec_module(_state_migrations_module)
run_state_migrations = _state_migrations_module.run_state_migrations
inspect_state_migration_path = _state_migrations_module.inspect_state_migration_path
require_state_backup_compatible_plan = _state_migrations_module.require_state_backup_compatible_plan
StateMigrationPreflightError = _state_migrations_module.StateMigrationPreflightError
discard_stale_migration_artifacts = _state_migrations_module.discard_stale_migration_artifacts

MARKER_BEGIN = "# BEGIN LOCAL AI HUB MANAGED"
MARKER_END = "# END LOCAL AI HUB MANAGED"
GLOBAL_POLICY = generate_global_policy({})
def log(message: str) -> None:
    print(f"[local-ai-hub] {message}", flush=True)


def install_phase(args: argparse.Namespace, message: str) -> None:
    if getattr(args, "progress_events", False):
        print(f"LOCAL_AI_HUB_SETUP_STAGE\t{message}", flush=True)


def write_migration_failure_report(
    install_dir: Path,
    state_dir: Path,
    *,
    stage: str,
    error: Exception,
    selected: dict[str, Any] | None = None,
) -> None:
    backups = [str(error.backup_path)] if isinstance(error, _state_migrations_module.StateMigrationError) else []
    report = {
        "schema_version": 1,
        "created_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "status": "requires_manual_migration",
        "install_dir": str(install_dir),
        "state_dir": str(state_dir),
        "selected": selected or {},
        "migration": {"stage": stage, "error": str(error), "backups": backups},
        "manual_actions": [
            "Keep the state directory unchanged and read docs/INSTALLER_RECOVERY.md.",
            "Only registered update migrations are supported. Preserve the original state and verified backups for recovery; do not edit state_version.json manually.",
        ],
        "recovery_guide": str(SOURCE_ROOT / "docs" / "INSTALLER_RECOVERY.md"),
    }
    if isinstance(error, StateMigrationPreflightError):
        report["migration"].update(reason_code=error.reason_code)
        if error.state_owner_status is not None:
            report["migration"]["state_owner_status"] = error.state_owner_status
    try:
        report_path = write_setup_report(install_dir, report)
        log(f"Migration recovery report: {report_path}")
    except Exception as report_error:
        log(f"WARNING: could not write migration recovery report: {report_error}")


def write_setup_failure_report(
    install_dir: Path, state_dir: Path, *, stage: str, error: Exception | str,
    core_committed: bool = False, automatic_rollback: str | None = None,
    recovery_directory: Path | None = None, external_setup_effects: bool = False,
) -> None:
    report = {
        "schema_version": 1,
        "created_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "status": "failed",
        "install_dir": str(install_dir),
        "state_dir": str(state_dir),
        "failure": {"stage": stage, "error": str(error)},
        "manual_actions": [
            f"Setup stopped during {stage}; inspect the exact error and read docs/INSTALLER_RECOVERY.md.",
            "Preserve the configured state directory until the failed step is understood.",
        ],
        "recovery_guide": str(SOURCE_ROOT / "docs" / "INSTALLER_RECOVERY.md"),
    }
    if stage == "service_stop":
        report["recovery"] = {
            "core_transaction": "not_committed",
            "service_readiness": "unconfirmed",
            "automatic_rollback": "not_attempted",
        }
        report["manual_actions"].append(
            "The service stop was not confirmed. Inspect the managed service state before retrying setup."
        )
    if automatic_rollback is not None:
        completed = automatic_rollback == "completed"
        report["recovery"] = {
            "core_transaction": "restored" if completed else "rollback_unconfirmed",
            "service_readiness": "previous_service_state_restored" if completed else "unconfirmed",
            "automatic_rollback": automatic_rollback,
        }
        if recovery_directory is not None:
            report["recovery"]["recovery_directory"] = str(recovery_directory)
        if external_setup_effects:
            report["recovery"]["external_setup_effects"] = "may_remain"
            report["manual_actions"].append(
                "Ollama/runtime downloads or user environment settings created during setup may remain; review them separately."
            )
        if completed:
            report["manual_actions"] += [
                "The failed candidate was rolled back. Verify the previously configured service before retrying."
            ]
        else:
            report["manual_actions"] += [
                "Automatic rollback could not be confirmed. Preserve the recovery directory and state backups; do not retry until ownership and service state are verified."
            ]
    elif core_committed:
        report["recovery"] = {
            "core_transaction": "committed",
            "service_readiness": "unconfirmed",
            "automatic_rollback": "not_attempted",
        }
        report["manual_actions"] += [
            "The core payload and state migration already committed. Preserve state and verified backups.",
            "Inspect the service manager and setup log before retrying registration or restart.",
        ]
    try:
        report_path = write_setup_report(install_dir, report)
        log(f"Setup failure report: {report_path}")
    except Exception as report_error:
        log(f"WARNING: could not write setup failure report: {report_error}")


def run(
    cmd: list[str], *, check: bool = True, timeout: int | None = 120,
    capture: bool = False, env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    # Windows CreateProcess does not resolve PATHEXT (notably npm.cmd).
    cmd = [shutil.which(str(cmd[0])) or str(cmd[0]), *cmd[1:]]
    log("$ " + " ".join(f'\"{x}\"' if " " in str(x) else str(x) for x in cmd))
    options: dict[str, Any] = {
        "text": True, "check": check, "timeout": timeout,
        "stdout": subprocess.PIPE if capture else sys.stdout,
        "stderr": subprocess.PIPE if capture else sys.stderr,
        "encoding": "utf-8", "errors": "replace",
    }
    if env is not None:
        options["env"] = env
    return subprocess.run([str(x) for x in cmd], **options)


def verify_installed_runtime(python: Path, install_dir: Path) -> None:
    # A same-size source update within one filesystem timestamp tick can
    # otherwise reuse a stale .pyc. Read from a fresh cache location and avoid
    # writing bytecode during this identity probe.
    with tempfile.TemporaryDirectory(prefix="hub-runtime-probe-") as cache:
        probe = run([
            str(python), "-I", "-B", "-X", f"pycache_prefix={cache}", "-c",
            "import json,sys,local_ai_hub; "
            "print(json.dumps({'prefix':sys.prefix,'module':local_ai_hub.__file__,"
            "'version':local_ai_hub.__version__}))",
        ], timeout=30, capture=True)
    expected_version = tomllib.loads((install_dir / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    validate_installed_runtime_identity(install_dir, expected_version, json.loads(probe.stdout))


def verify_service_ready(install_dir: Path) -> None:
    """Require readiness from the selected installation and Python source tree."""
    from local_ai_hub.client import HubClient
    from local_ai_hub.runtime_source_identity import package_source_fingerprint

    expected = tomllib.loads((install_dir / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    expected_id = read_install_identity(install_dir).install_id
    expected_source = package_source_fingerprint(install_dir / "src" / "local_ai_hub")
    with closing(HubClient(config_path=str(install_dir / "config.toml"), auto_start=False)) as client:
        ready = client.get("/ready", timeout=5, requires_heavy_work=False)
    if (ready.get("ready") is not True or ready.get("version") != expected
            or ready.get("install_id") != expected_id or ready.get("runtime_source_sha256") != expected_source):
        raise RuntimeError(f"Hub did not report readiness for the selected installation at version {expected}")


def verify_migration_archive_preflight(
    install_dir: Path, state_dir: Path, config: dict[str, Any], install_identity: Any,
) -> None:
    """Verify the old owned Hub is ready and idle, and state can remain in place."""
    from local_ai_hub.client import HubClient

    with closing(HubClient(config_path=str(install_dir / "config.toml"), auto_start=False)) as client:
        ready = client.get("/ready", timeout=5, requires_heavy_work=False)
        status = client.get("/api/status", timeout=5, requires_heavy_work=False)
    if ready.get("ready") is not True or ready.get("install_id") != install_identity.install_id:
        raise RuntimeError("incomplete recovery archival requires the verified old Hub to be ready")
    if status.get("hub_online") is not True or status.get("active_model") is not None:
        raise RuntimeError("incomplete recovery archival requires the old Hub to be online and model-idle")
    scheduler = status.get("scheduler")
    if not isinstance(scheduler, dict) or scheduler.get("switching") is not False or scheduler.get("active_model") is not None:
        raise RuntimeError("incomplete recovery archival requires a complete idle scheduler snapshot")
    idle_counts = (
        "queued", "inflight", "inflight_background", "foreground_inflight",
        "background_queued", "foreground_queued", "pending_jobs_total", "active_batch_dispatched",
    )
    if any(type(scheduler.get(key)) is not int or scheduler[key] != 0 for key in idle_counts):
        raise RuntimeError("incomplete recovery archival refuses queued or in-flight Hub work")
    if scheduler.get("pending_jobs_truncated") is not False:
        raise RuntimeError("incomplete recovery archival requires an untruncated scheduler snapshot")
    if scheduler.get("pending_jobs") not in ([], None) or scheduler.get("inflight_jobs") not in ([], None):
        raise RuntimeError("incomplete recovery archival refuses listed Hub work")
    background_cpu = scheduler.get("background_cpu")
    cpu_execution = scheduler.get("cpu_execution")
    if (not isinstance(background_cpu, dict) or background_cpu.get("active_leases") != 0
            or not isinstance(cpu_execution, dict) or cpu_execution.get("inflight") != 0
            or cpu_execution.get("preparing") is not False
            or scheduler.get("background_gpu_lease") is not False):
        raise RuntimeError("incomplete recovery archival refuses active CPU or background leases")

    # The running supervisor owns the exclusive state lease. Keep this
    # preflight read-only; install_managed_runtime rechecks ownership and
    # preservability after the supported service stop under its own lease.
    if inspect_setup_state_ownership(state_dir, install_identity) != "claimed":
        raise InstallIdentityError("incomplete recovery archival requires unchanged verified state ownership")
    _verify_preservable_current_state(state_dir, config)


def verify_source_revision(expected_revision: str, *, source_root: Path = SOURCE_ROOT,
                           install_root: Path | None = None,
                           allow_dirty_source: bool = False,
                           generation_source_receipts: list[Any] | None = None) -> str:
    """Verify source HEAD, requiring a clean checkout unless dev mode opts in."""
    if not re.fullmatch(r"[0-9a-fA-F]{40}", expected_revision or ""):
        raise ValueError("--expected-revision must be a 40-character commit SHA")
    resolved = run(
        ["git", "-C", str(source_root), "rev-parse", "--verify", "HEAD"],
        check=False, timeout=15, capture=True,
    )
    if resolved.returncode != 0:
        raise RuntimeError(f"Could not resolve source checkout revision at {source_root}")
    actual_revision = (resolved.stdout or "").strip().lower()
    if actual_revision != expected_revision.lower():
        raise RuntimeError(
            f"Source checkout {actual_revision or '<unknown>'} does not match expected verified commit {expected_revision}"
        )
    status = run(
        ["git", "-C", str(source_root), "status", "--porcelain=v1", "--untracked-files=all"],
        check=False, timeout=15, capture=True,
    )
    if status.returncode != 0:
        raise RuntimeError(f"Could not inspect source checkout status at {source_root}")
    source_status = (status.stdout or "").strip()
    if source_status and not allow_dirty_source:
        raise RuntimeError(f"source checkout is dirty; refusing install from {source_root}")
    captured_generation_source = None
    if generation_source_receipts is not None and not allow_dirty_source and install_root is not None:
        from local_ai_hub.setup_generation_receipt import capture_verified_setup_generation_source

        # Capture the actual working package bytes BEFORE the existing
        # physical-index and final HEAD/status fences. Only retain this
        # provisional observation if all those verification gates pass.
        captured_generation_source = capture_verified_setup_generation_source(
            source_root, install_root, actual_revision,
        )
    # A fresh temporary index removes assume-unchanged and skip-worktree flags.
    # Never modify the operator's index while checking the physical checkout.
    with tempfile.TemporaryDirectory(prefix="local-ai-source-check-") as temporary:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(temporary) / "index"),
               "GIT_OPTIONAL_LOCKS": "0"}
        git = ["git", "-C", str(source_root), "-c", "core.fsmonitor=false",
               "-c", "core.ignorestat=false", "-c", "core.sparseCheckout=false"]
        loaded = run([*git, "read-tree", actual_revision], check=False, timeout=60, capture=True, env=env)
        if loaded.returncode != 0:
            raise RuntimeError(f"Could not verify physical source checkout at {source_root}")
        compared = run([*git, "diff", "--no-ext-diff", "--no-textconv", "--quiet", actual_revision, "--"],
                       check=False, timeout=120, capture=True, env=env)
        if compared.returncode == 1:
            if not allow_dirty_source:
                raise RuntimeError(f"source checkout has hidden changes; refusing install from {source_root}")
        elif compared.returncode != 0:
            raise RuntimeError(f"Could not verify physical source checkout at {source_root}")
    final = run(["git", "-C", str(source_root), "rev-parse", "--verify", "HEAD"],
                check=False, timeout=15, capture=True)
    if final.returncode != 0 or (final.stdout or "").strip().lower() != actual_revision:
        raise RuntimeError("source revision changed during verification; refusing install")
    final_status = run(
        ["git", "-C", str(source_root), "status", "--porcelain=v1", "--untracked-files=all"],
        check=False, timeout=15, capture=True,
    )
    if final_status.returncode != 0 or (final_status.stdout or "").strip() != source_status:
        raise RuntimeError("source checkout changed during verification; refusing install")
    # Git status omits ignored files, but payload directory copies include them
    # unless the copy's own ignore patterns exclude them.
    payload = (*_update_transaction_module.PAYLOAD_DIRECTORIES, *_update_transaction_module.PAYLOAD_FILES)
    ignored_payload = run(
        ["git", "-C", str(source_root), "ls-files", "--others", "--ignored", "--exclude-standard",
         "--directory", "-z", "--", *payload],
        check=False, timeout=30, capture=True,
    )
    paths = (ignored_payload.stdout or "").split("\0")
    copied_ignored = any(
        path and not any(fnmatch.fnmatch(part, pattern)
                         for part in path.split("/") for pattern in _update_transaction_module.PAYLOAD_IGNORED)
        for path in paths
    )
    # In-place updates do not copy source trees. Existing generated provider
    # files and runtime tools remain owned by the installation. A different
    # destination must still reject ignored payload entries.
    in_place = (install_root is not None
                and not _update_transaction_module._has_link_component(install_root)
                and install_root.resolve() == source_root.resolve())
    if ignored_payload.returncode != 0 or (copied_ignored and not in_place):
        raise RuntimeError("source payload contains ignored files or could not be verified; refusing install")
    if generation_source_receipts is not None and captured_generation_source is not None:
        generation_source_receipts.append(captured_generation_source)
    return actual_revision


def verify_candidate_runtime_overlay(source_root: Path, install_dir: Path, revision: str) -> None:
    """Refuse an incremental runtime payload that silently drops a prior overlay."""
    package = "src/local_ai_hub"
    installed = install_dir / package
    if _update_transaction_module._has_link_component(installed):
        raise RuntimeError("installed runtime package is linked; candidate update refused")
    if not installed.exists():
        return  # Fresh installation, no previous runtime overlay to preserve.
    if not installed.is_dir():
        raise RuntimeError("installed runtime package is unavailable; candidate update refused")

    report_path = install_dir / "setup-report.json"
    try:
        if _update_transaction_module._has_link_component(report_path) or not report_path.is_file():
            raise ValueError("missing ordinary prior setup report")
        with report_path.open("rb") as stream:
            raw = stream.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise ValueError("prior setup report exceeds limit")
        report = json.loads(raw)
        prior = report.get("source_revision") if isinstance(report, dict) else None
        if not isinstance(prior, str) or not re.fullmatch(r"[a-f0-9A-F]{40}", prior):
            raise ValueError("missing prior source revision")
    except (OSError, ValueError) as exc:
        raise RuntimeError(
            "Cannot verify the previous candidate runtime baseline. Review a complete source install before updating."
        ) from exc

    def changed_paths(worktree: Path, base: str) -> set[str]:
        # A temporary Git index identifies actual changes, including prior
        # added/deleted files, without touching either repository's index.
        with tempfile.TemporaryDirectory(prefix="hub-overlay-check-") as temporary:
            env = {**os.environ, "GIT_INDEX_FILE": str(Path(temporary) / "index"), "GIT_OPTIONAL_LOCKS": "0"}
            git = ["git", "-C", str(source_root), "--work-tree", str(worktree),
                   "-c", "core.fsmonitor=false", "-c", "core.ignorestat=false",
                   "-c", "core.sparseCheckout=false"]
            loaded = run([*git, "read-tree", base], check=False, capture=True, timeout=60, env=env)
            if loaded.returncode != 0:
                raise RuntimeError("Cannot resolve the previous or candidate source revision; candidate update refused")
            tracked = run([*git, "diff", "--no-ext-diff", "--no-textconv", "--no-renames",
                           "--name-only", "-z", base, "--", package],
                          check=False, capture=True, timeout=120, env=env)
            added = run([*git, "ls-files", "--others", "-z", "--", package],
                        check=False, capture=True, timeout=60, env=env)
            if tracked.returncode != 0 or added.returncode != 0:
                raise RuntimeError("Cannot compare runtime overlay paths; candidate update refused")
        paths = {path for output in (tracked.stdout, added.stdout) for path in (output or "").split("\0") if path}
        if any(not path.startswith(package + "/") or ".." in path.split("/") for path in paths):
            raise RuntimeError("Cannot identify runtime overlay paths; candidate update refused")
        return {
            path for path in paths
            if not any(fnmatch.fnmatch(part, pattern)
                       for part in path.split("/") for pattern in _update_transaction_module.PAYLOAD_IGNORED)
        }

    previous = changed_paths(install_dir, prior.lower())
    if not previous:
        return
    selected = changed_paths(source_root, revision)
    def file_digest(file: Path) -> str | None:
        if _update_transaction_module._has_link_component(file):
            raise RuntimeError("linked candidate runtime path; candidate update refused")
        return _update_transaction_module._file_digest(file) if file.exists() else None

    omitted = [path for path in sorted(previous - selected)
               if file_digest(install_dir / path) != file_digest(source_root / path)]
    if omitted:
        raise RuntimeError(
            "Candidate update would drop previous runtime overlay paths: " + ", ".join(omitted)
            + ". Include the complete reviewed dirty-path candidate instead of an incremental subset."
        )


def _verified_portable_source_root() -> Path | None:
    revision = VERIFIED_SOURCE_REVISION
    if revision is None:
        return None
    verify_source_revision(revision, source_root=UPDATE_SOURCE_ROOT, install_root=VERIFIED_INSTALL_ROOT,
                           allow_dirty_source=VERIFIED_ALLOW_DIRTY_SOURCE)
    return UPDATE_SOURCE_ROOT


def install_config_revision(config: bytes | None, runtime: bytes | None) -> str:
    inputs = [hashlib.sha256(data).hexdigest() if data is not None else "missing" for data in (config, runtime)]
    return hashlib.sha256(":".join(inputs).encode()).hexdigest()


def verify_install_config_revision(install_dir: Path, expected: str) -> None:
    files = [install_dir / name for name in ("config.toml", "config.runtime.toml")]
    if any(_update_transaction_module._has_link_component(path) for path in files):
        raise ValueError("An installation config path became linked. Review the installation again.")
    config, runtime = [path.read_bytes() if path.exists() else None for path in files]
    if install_config_revision(config, runtime) != expected:
        raise ValueError("The installed configuration changed. Review the installation again.")


def install_persistent_service(python: Path, install_dir: Path, *, migration: bool = False) -> bool:
    """Install the user service and accept only a successful persistent mode."""
    try:
        result = run(
            [str(python), str(install_dir / "tools" / "service.py"), "install"],
            check=False, timeout=45, capture=True,
            env={**os.environ, **({"LOCAL_AI_HUB_INSTALL_ROOT_MIGRATION": "1"} if migration else {})},
        )
    except Exception as exc:
        log(f"ERROR: service registration failed: {exc}")
        return False
    mode = (result.stdout or "").strip().splitlines()[-1].strip() if (result.stdout or "").strip() else ""
    if result.returncode != 0 or not is_valid_persistent_mode(mode):
        detail = f" (mode={mode or 'unknown'}, exit={result.returncode})"
        if result.stderr:
            detail += f": {result.stderr.strip()}"
        log("ERROR: service registration did not establish a persistent user service" + detail)
        return False
    log(f"Persistent user service registered: {mode}")
    return True


PERSISTENT_MODES = {
    "windows-logon-task", "windows-user-startup", "existing-service", "launchd", "systemd-user",
}


def is_valid_persistent_mode(mode: Any) -> bool:
    """Return True if mode is a recognized persistent service installation mode."""
    if not isinstance(mode, str):
        return False
    return mode.strip().lower() in PERSISTENT_MODES


def expand(value: str) -> Path:
    return expand_directory(value)


def venv_python(venv: Path) -> Path:
    return venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def venv_executable(venv: Path, name: str) -> Path:
    suffix = ".exe" if os.name == "nt" else ""
    return venv / ("Scripts" if os.name == "nt" else "bin") / f"{name}{suffix}"


def ensure_venv(venv: Path) -> Path:
    python = venv_python(venv)
    if not python.exists():
        run([sys.executable, "-m", "venv", str(venv)])
    return python


def install_requirements(python: Path, requirement: Path, *, optional: bool = False,
                         upgrade_tools: bool = True) -> bool:
    try:
        if upgrade_tools:
            run([str(python), "-m", "pip", "install", "--disable-pip-version-check", "--upgrade", "pip", "wheel"], timeout=300)
        run([str(python), "-m", "pip", "install", "--disable-pip-version-check", "-r", str(requirement)], timeout=1800)
        return True
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        if optional:
            log(f"WARNING: optional dependency install failed: {requirement.name}")
            return False
        raise


def _laya_cuda_wheel_supported(cfg: dict[str, Any]) -> bool:
    if (sysconfig.get_platform() != "win-amd64" or sys.implementation.name != "cpython"
            or not (3, 11) <= sys.version_info[:2] <= (3, 14)):
        return False
    # Limit automatic installation to desktop Blackwell and the full CUDA 13.4 driver branch.
    for gpu in cfg.get("_hardware", {}).get("gpus", []):
        if not isinstance(gpu, dict) or (
            gpu.get("vendor"), gpu.get("backend"), gpu.get("compute_cap")
        ) != ("nvidia", "cuda", 12.0):
            continue
        driver = re.fullmatch(r"([0-9]{3,4})(?:\.[0-9]+)+", str(gpu.get("driver", "")))
        if driver and int(driver[1]) >= 615:
            return True
    return False


def _laya_xpu_wheel_supported(cfg: dict[str, Any]) -> bool:
    if (sysconfig.get_platform() != "win-amd64" or sys.implementation.name != "cpython"
            or not (3, 11) <= sys.version_info[:2] <= (3, 13)):
        return False
    for gpu in cfg.get("_hardware", {}).get("gpus", []):
        if not isinstance(gpu, dict) or gpu.get("vendor") != "intel" or gpu.get("integrated") is not True:
            continue
        name = re.sub(r"\((?:r|tm)\)", "", str(gpu.get("name", "")), flags=re.I).lower()
        if "arc graphics" not in " ".join(name.split()):
            continue
        driver = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)\.(\d+)", str(gpu.get("driver_version", "")))
        if driver and tuple(map(int, driver.groups())) >= (32, 0, 101, 8801):
            return True
    return False


def _install_laya_xpu(python: Path, install_dir: Path, requirements: Path) -> tuple[bool, bool] | None:
    """Use the verified official XPU wheel; preserve an already working GPU runtime."""
    torch_version = "2.14.0+xpu"
    gpu_classes = {"dgpu", "igpu"}
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("PIP_")}
    env["PIP_CONFIG_FILE"] = os.devnull
    try:
        metadata = run([str(python), "-I", "-c", "from importlib.metadata import distributions; "
                        "print(next((d.version for d in distributions(name='torch')), ''))"], timeout=15, capture=True)
        if metadata is None or not isinstance(metadata.stdout, str):
            return None
        installed = metadata.stdout.strip()
        if installed and installed != torch_version and not installed.endswith("+cpu"):
            try:
                existing = _laya_device_classes(python, install_dir)
            except (OSError, ValueError, subprocess.SubprocessError):
                # The older isolated worker may lack psutil. Repair its declared
                # dependencies before deciding that a GPU runtime is unusable.
                if not install_requirements(python, requirements, optional=True):
                    return False, False
                existing = _laya_device_classes(python, install_dir)
            if not gpu_classes.isdisjoint(existing):
                if not install_requirements(python, requirements, optional=True):
                    return False, False
                return (True, True) if not gpu_classes.isdisjoint(_laya_device_classes(python, install_dir)) else (False, False)
        if installed != torch_version:
            run([str(python), "-I", "-m", "pip", "install", "--disable-pip-version-check",
                 "--index-url", "https://download.pytorch.org/whl/xpu", f"torch=={torch_version}"],
                timeout=1800, env=env)
        with tempfile.TemporaryDirectory(prefix="lah-laya-xpu-") as temporary:
            constraint = Path(temporary) / "torch.txt"
            constraint.write_text(f"torch=={torch_version}\n", encoding="utf-8")
            run([str(python), "-I", "-m", "pip", "install", "--disable-pip-version-check",
                 "--index-url", "https://pypi.org/simple", "-c", str(constraint), "-r", str(requirements)],
                timeout=1800, env=env)
        run([str(python), "-I", "-m", "pip", "check"], timeout=60)
        if "igpu" in _laya_device_classes(python, install_dir):
            return True, True
        log("WARNING: Laya XPU installation did not report a usable integrated GPU.")
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        log(f"WARNING: Laya XPU installation or device verification failed: {exc}")
    return None


def _laya_device_classes(python: Path, install_dir: Path) -> set[str]:
    result = run(
        [str(python), "-I", str(install_dir / "tools" / "laya_runtime_worker.py"), "--devices"],
        timeout=45, capture=True,
    )
    if result is None or not isinstance(result.stdout, str):
        raise ValueError("Laya worker did not report its devices")
    devices = json.loads(result.stdout)
    if not isinstance(devices, list):
        raise ValueError("invalid Laya worker device list")
    return {
        device["device_class"] for device in devices
        if isinstance(device, dict) and device.get("device_class") in ("dgpu", "igpu", "cpu")
        and device.get("available") is True and device.get("supports_laya") is True
    }


def install_laya_requirements(
    python: Path, install_dir: Path, cfg: dict[str, Any], *, allow_cpu: bool,
) -> tuple[bool, bool | None]:
    """Install the isolated runtime, reporting GPU device verification separately."""
    requirements = install_dir / "requirements-laya-runtime.txt"
    if sys.platform != "win32":
        return install_requirements(python, requirements, optional=True), None
    if cfg.get("hardware", {}).get("profile") == "cpu":
        if not allow_cpu:
            log("WARNING: Laya requires a GPU but the selected hardware profile is CPU-only.")
            return False, False
        return install_requirements(python, requirements, optional=True), None
    use_xpu_wheel = _laya_xpu_wheel_supported(cfg)
    if use_xpu_wheel:
        xpu_result = _install_laya_xpu(python, install_dir, requirements)
        if xpu_result is not None:
            return xpu_result
    use_cuda_wheel = _laya_cuda_wheel_supported(cfg)
    if not use_cuda_wheel and allow_cpu:
        if use_xpu_wheel:
            if not install_requirements(python, requirements, optional=True):
                return False, False
            try:
                devices = _laya_device_classes(python, install_dir)
            except (OSError, ValueError, subprocess.SubprocessError):
                return False, False
            return (True, True) if devices & {"dgpu", "igpu"} else ("cpu" in devices, False)
        return install_requirements(python, requirements, optional=True), None

    installed_cuda = False
    installed_requirements = False
    gpu_classes = {"dgpu", "igpu"}
    if use_cuda_wheel:
        torch_version = "2.15.0+cu134"
        try:
            metadata = run(
                [str(python), "-I", "-c", "from importlib.metadata import distributions; "
                 "print(next((d.version for d in distributions(name='torch')), ''))"],
                timeout=15, capture=True,
            )
            if metadata is None or not isinstance(metadata.stdout, str):
                raise ValueError("could not inspect installed Laya Torch metadata")
            installed = metadata.stdout.strip()
            existing_gpu_usable = False
            if installed and installed != torch_version and not installed.endswith("+cpu"):
                try:
                    existing_gpu_usable = not gpu_classes.isdisjoint(_laya_device_classes(python, install_dir))
                except (OSError, ValueError, subprocess.SubprocessError):
                    # A previously installed optional env may have new runtime
                    # requirements missing (e.g. psutil). Repair those before
                    # treating device discovery failure as a Torch failure.
                    if not install_requirements(python, requirements, optional=True):
                        return False, False
                    installed_requirements = True
                    existing_gpu_usable = not gpu_classes.isdisjoint(_laya_device_classes(python, install_dir))
            if installed != torch_version and (
                not installed or installed.endswith("+cpu")
                or not existing_gpu_usable
            ):
                # Exclude inherited package indexes and resolve Laya's dependencies separately.
                env = {key: value for key, value in os.environ.items() if not key.upper().startswith("PIP_")}
                env["PIP_CONFIG_FILE"] = os.devnull
                run(
                    [str(python), "-I", "-m", "pip", "install", "--disable-pip-version-check", "--no-deps",
                     "--index-url", "https://download.pytorch.org/whl/cu134", f"torch=={torch_version}"],
                    timeout=1800, env=env,
                )
                installed_cuda = True
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            log(f"WARNING: Laya CUDA Torch pre-check or installation failed: {exc}")
            if not allow_cpu:
                return False, False

    if not installed_requirements and not install_requirements(python, requirements, optional=True):
        return False, None
    try:
        if installed_cuda:
            run([str(python), "-I", "-m", "pip", "check"], timeout=60)
        device_classes = _laya_device_classes(python, install_dir)
        if not gpu_classes.isdisjoint(device_classes):
            return True, True
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        log(f"WARNING: Laya Torch GPU verification failed: {exc}")
        return False, False
    log("WARNING: the isolated Laya runtime did not report a usable Torch GPU device.")
    return allow_cpu and "cpu" in device_classes, False


def _add_runtime_site_packages(python: Path) -> None:
    """Expose managed runtime dependencies to migrations and integration hooks.

    The installer runs under the system Python, while project helpers such as
    repo_plan.host_hooks are installed in the managed environment. Both use the
    same Python version, so adding that environment's site-packages for this
    deferred import avoids requiring those dependencies globally.
    """
    venv_root = python.parent.parent
    if os.name == "nt":
        site_packages = venv_root / "Lib" / "site-packages"
    else:
        site_packages = venv_root / "lib" / f"python{sys.version_info.major}.{sys.version_info.minor}" / "site-packages"
    resolved = str(site_packages)
    if site_packages.is_dir() and resolved not in sys.path:
        sys.path.insert(0, resolved)


def _has_existing_project_migration_state(state_dir: Path) -> bool:
    return any((state_dir / name).is_file() for name in (
        "agent_state.sqlite", "agent_state.sqlite3", "agent_project_projection.sqlite",
    ))


def prepare_state_migration_runtime(install_dir: Path) -> Path:
    """Make core dependencies available to setup-time state migrations."""
    python = ensure_venv(install_dir / ".venv")
    install_requirements(python, install_dir / "requirements-core.txt")
    _add_runtime_site_packages(python)
    return python


def prepare_setup_runtime(install_dir: Path, transaction: SetupRuntimeTransaction, *,
                          repair_groups: tuple[str, ...] = ()) -> Path:
    transaction.prepare()
    if transaction.preserved_runtime:
        python = venv_python(install_dir / ".venv")
        _add_runtime_site_packages(python)
    elif repair_groups and transaction.reused_runtime:
        # The editable install and manifests did not change; resolve only the
        # deficient groups together in the rollback candidate. Healthy groups
        # must not enter the resolver again.
        python = venv_python(install_dir / ".venv")
        requirements = [part for name in repair_groups for part in ("-r", str(install_dir / name))]
        run([str(python), "-m", "pip", "install", "--disable-pip-version-check", *requirements], timeout=1800)
        _add_runtime_site_packages(python)
    else:
        python = prepare_state_migration_runtime(install_dir)
        run([str(python), "-m", "pip", "install", "--disable-pip-version-check", "--no-deps", "-e", str(install_dir)], timeout=300)
    # Health/actual new payload identity are checked once even when no pip
    # resolver or editable package mutation is required.
    run([str(python), "-m", "pip", "check"], timeout=90)
    verify_installed_runtime(python, install_dir)
    return python


def copy_install_tree(
    install_dir: Path, config_source: Path, *,
    before_commit: Callable[[], tuple[bool, str]] | None = None,
    after_swap: Callable[[], tuple[bool, str]] | None = None,
    before_rollback: Callable[[], tuple[bool, str]] | None = None,
    after_rollback: Callable[[], None] | None = None,
) -> bool:
    from local_ai_hub.generated_assets import validate_payload_replacement

    payload_roots = tuple(
        name for name in _update_transaction_module.PAYLOAD_DIRECTORIES
        if name in _update_transaction_module.REQUIRED_PAYLOAD_DIRECTORIES
        or (UPDATE_SOURCE_ROOT / name).exists()
        or (UPDATE_SOURCE_ROOT / name).is_symlink()
    )
    verified_source_root: Path | None = None
    legacy_preimages: dict[str, bytes] | None = None

    def verify_generated_assets() -> tuple[bool, str]:
        nonlocal verified_source_root, legacy_preimages
        try:
            verified_source = _verified_portable_source_root()
            verified_source_root = verified_source
            if legacy_preimages is None:
                legacy_preimages = (legacy_codex_transport_preimages(install_dir)
                                    if verified_source is not None and
                                    install_dir.resolve() != UPDATE_SOURCE_ROOT.resolve() else {})
            validate_payload_replacement(
                install_dir, UPDATE_SOURCE_ROOT, payload_roots,
                incoming_verified=verified_source is not None,
                **({"legacy_preimages": legacy_preimages} if legacy_preimages else {}),
            )
        except (OSError, ValueError) as exc:
            return False, str(exc)
        return True, "managed generated assets verified"

    verified, verify_detail = verify_generated_assets()
    if not verified:
        log(f"ERROR: {verify_detail}")
        return False

    guarded_before_commit = before_commit
    if before_commit is not None:
        def verify_before_commit() -> tuple[bool, str]:
            valid, detail = verify_generated_assets()
            if not valid:
                return False, detail
            return before_commit()
        guarded_before_commit = verify_before_commit

    retired, retired_digests = _update_transaction_module.legacy_dashboard_manifests(install_dir)
    success, detail = replace_install_payload(
        UPDATE_SOURCE_ROOT, install_dir, config_source, _update_transaction_module.PAYLOAD_FILES,
        retired_files=(*RETIRED_INSTALL_FILES, *retired), retired_file_digests=retired_digests,
        incoming_verified=verified_source_root is not None,
        **({"legacy_preimages": legacy_preimages} if legacy_preimages else {}),
        before_commit=guarded_before_commit, after_swap=after_swap,
        before_rollback=before_rollback, after_rollback=after_rollback,
        ignored=("__pycache__", "*.pyc", ".pytest_cache", "target", "fixtures", "local_ai_hub.egg-info"),
        runtime_config_source=(
            config_source.with_name("config.runtime.toml")
            if config_source.with_name("config.runtime.toml").is_file() else None
        ),
    )
    log(detail if success else f"ERROR: {detail}")
    return success


class UnverifiedSetupStateRollbackError(RuntimeError):
    """Setup could have modified existing state without a rollback copy."""


def _verify_preservable_current_state(state_dir: Path, config: dict[str, Any]) -> dict[str, Any]:
    """Prove that mandatory state conversions can be skipped without writing state."""
    _state_migrations_module._reject_link_components(state_dir)
    canonical = state_dir / "agent_state.sqlite"
    _state_migrations_module._reject_link_components(canonical)
    if not canonical.is_file():
        raise ValueError("preserving state requires the canonical Agent State database")
    with canonical.open("rb") as stream:
        if stream.read(16) != b"SQLite format 3\x00":
            raise ValueError("canonical Agent State is not a SQLite database")
    legacy = state_dir / "agent_state.sqlite3"
    for path in (legacy, *(legacy.with_name(legacy.name + suffix) for suffix in ("-wal", "-shm", "-journal"))):
        if path.exists() or _state_migrations_module._is_link(path):
            raise ValueError(f"preserving state refuses legacy Agent State input: {path.name}")
    plan = inspect_state_migration_path(state_dir)
    if (plan.get("status") != "current" or plan.get("version") != _state_migrations_module.CURRENT_STATE_VERSION
            or "replay_from_version" in plan):
        raise ValueError("preserving state requires a verified current state migration plan")
    version = tomllib.loads((SOURCE_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    reset_status = "not_required"
    if version_parts(version) >= (8, 0, 0):
        from tools.embedding_reset import _reset_marker_present, verify_nomic_preserved_indexes
        from local_ai_hub.nomic_retrieval_config import declared_nomic_device

        rag = state_dir / "rag.sqlite3"
        _state_migrations_module._reject_link_components(rag)
        fingerprint = rag_index_fingerprint(config)
        if device := declared_nomic_device(config):
            verify_nomic_preserved_indexes(state_dir, fingerprint, device=device)
        elif not rag.is_file() or not _reset_marker_present(state_dir, fingerprint):
            raise ValueError("preserving state requires the current embedding reset marker and matching fingerprint")
        reset_status = "already_applied"
    return {"status": "preserved_current", "version": plan["version"], "embedding_reset": reset_status,
            "embedding_reset_backup": None, "backups": [],
            "project_state_migration": {"status": "deferred_preserve_current_state"},
            "project_projection_ownership_migration": {"status": "deferred_preserve_current_state"}}


def migrate_release_state(
    state_dir: Path, *, config: dict[str, Any], create_backup: bool | None = None,
    migrate_project_state: bool = True, lease: StateDirectoryLease | None = None,
    backup_parent: Path | None = None,
) -> dict[str, Any]:
    """Run project and ordered state migrations, then apply the v8 vector reset."""
    from local_ai_hub.nomic_retrieval_config import declared_nomic_device
    if declared_nomic_device(config):
        raise ValueError("Nomic retrieval requires --preserve-current-state; legacy embedding reset is forbidden")
    if create_backup is None:
        create_backup = bool(config.get("setup", {}).get("backup_existing_configs", True))
    project_migration: dict[str, Any] | None = None
    project_manifest = SOURCE_ROOT / ".local-ai-hub" / "project.json"
    git_marker = SOURCE_ROOT / ".git"
    has_project = migrate_project_state and (
        project_manifest.is_file() or git_marker.exists() or git_marker.is_symlink()
    )

    def migrate_project(staged_state: Path) -> None:
        nonlocal project_migration
        from tools.agent_state_migration import migrate_project_state_on_update

        project_migration = migrate_project_state_on_update(staged_state, SOURCE_ROOT, allow_partial=True)

    result = run_state_migrations(
        state_dir, create_backup=create_backup, backup_current=create_backup,
        before_migrate=migrate_project if has_project else None,
        lease=lease,
        **({"backup_parent": backup_parent} if backup_parent is not None else {}),
    )
    if project_migration is not None:
        result["project_state_migration"] = project_migration
    conversion_attempted = False
    try:
        if migrate_project_state and state_dir.is_dir():
            from tools.agent_state_migration import migrate_project_projection_ownership_on_update

            conversion_attempted = True
            result["project_projection_ownership_migration"] = (
                migrate_project_projection_ownership_on_update(state_dir)
            )
        version = tomllib.loads((SOURCE_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
        if version_parts(version) >= (8, 0, 0):
            fingerprint = rag_index_fingerprint(config)
            conversion_attempted = True
            reset = apply_embedding_reset(
                state_dir, index_fingerprint=fingerprint,
                create_backup=create_backup,
            )
            result["embedding_reset"] = reset["status"]
            result["embedding_reset_backup"] = reset.get("backup")
    except (Exception, KeyboardInterrupt) as migration_failure:
        # Schema migration can succeed before a later conversion fails. Keep
        # the old code and complete old state together when payload rolls back.
        backups = result.get("backups", [])
        if backups:
            backup_path = Path(backups[0])
            try:
                _state_migrations_module.restore_state_backup(state_dir, backup_path, lease=lease)
            except (Exception, KeyboardInterrupt) as restore_failure:
                error = _state_migrations_module.StateMigrationError(backup_path, RuntimeError(
                    f"post-schema conversion failed: {str(migration_failure) or type(migration_failure).__name__}; "
                    f"original state could not be restored: {str(restore_failure) or type(restore_failure).__name__}"
                ))
                error.original_state_restored = False
                raise error from migration_failure
        elif not create_backup and (
            result.get("status") == "migrated"
            or (result.get("status") == "current" and conversion_attempted)
        ):
            raise UnverifiedSetupStateRollbackError(
                "previous state recovery cannot be verified after conversion with backups disabled: "
                f"{str(migration_failure) or type(migration_failure).__name__}"
            ) from migration_failure
        raise
    return result


def backup(path: Path, enabled: bool) -> None:
    if not enabled or not path.exists():
        return
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    dest = path.with_name(path.name + f".local-ai-hub-backup-{stamp}")
    shutil.copy2(path, dest)
    log(f"Backup: {dest}")


def install_skill(source_skill: Path, target: Path, *, refresh_hub_owned: bool = False) -> None:
    install_root = source_skill.parent.parent
    manifest = install_root / ".local-ai-hub-skill-ownership.json"
    try:
        result = install_owned_skill(
            source_skill,
            target,
            target.parent,
            manifest,
            target.name,
            refresh_hub_owned=refresh_hub_owned or _REFRESH_HUB_SKILLS or _REPLACE_EDITED_HUB_BLOCKS,
        )
    except ValueError as exc:
        result = f"skill not installed; ownership safety check failed: {exc}"
    log(result)


COMPANION_SKILLS: list[str] = [
    "token-economizer",
    "caveman",
    "ponytail",
    "ponytail-audit",
    "ponytail-debt",
    "ponytail-gain",
    "ponytail-help",
    "ponytail-review",
    "plan-led-work",
    "tool-orchestration",
    "ollama-quality-routing",
]

SUPERPOWERS_COMMIT = "cfd50a286baea35041505ed068c878d389ca9f7f"
SUPERPOWERS_ARCHIVE_SHA256 = "ef738adf14198b81739fea16ae37d0ee85bd67ceb47274f2dd691276df3b1656"
ANTIGRAVITY_POLICY_BEGIN = "<!-- BEGIN LOCAL AI HUB ANTIGRAVITY SKILLS -->"
ANTIGRAVITY_POLICY_END = "<!-- END LOCAL AI HUB ANTIGRAVITY SKILLS -->"


def download_superpowers_archive() -> bytes:
    url = f"https://codeload.github.com/obra/superpowers/zip/{SUPERPOWERS_COMMIT}"
    deadline = monotonic() + 30
    for attempt in range(4):
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise TimeoutError("Superpowers archive download exceeded deadline")
        try:
            payload = bytearray()
            with urllib.request.urlopen(url, timeout=min(10, remaining)) as response:
                while True:
                    if monotonic() >= deadline:
                        raise TimeoutError("Superpowers archive download exceeded deadline")
                    chunk = response.read1(min(65536, 10_000_001 - len(payload)))
                    if not chunk:
                        break
                    payload.extend(chunk)
                    if len(payload) > 10_000_000:
                        raise ValueError("Superpowers archive exceeds size limit")
            return bytes(payload)
        except urllib.error.HTTPError as exc:
            if exc.code not in {429, 500, 502, 503, 504} or attempt == 3:
                raise
            try:
                delay = min(8.0, max(0.0, float(exc.headers.get("Retry-After", ""))))
            except (TypeError, ValueError):
                delay = min(8.0, float(2 ** attempt))
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise TimeoutError("Superpowers archive download exceeded deadline") from exc
            sleep(min(delay, remaining))
    raise TimeoutError("Superpowers archive download exceeded deadline")


def install_superpowers_skills(target: Path, manifest: Path | None = None) -> None:
    """Install pinned Superpowers skills without replacing existing skill folders."""
    payload = download_superpowers_archive()
    if hashlib.sha256(payload).hexdigest() != SUPERPOWERS_ARCHIVE_SHA256:
        raise ValueError("Superpowers archive checksum mismatch")
    if manifest is None:
        manifest = target.parent / ".local-ai-hub-superpowers" / ".local-ai-hub-skill-ownership.json"
    source_root = manifest.parent
    for component in (source_root, *source_root.parents):
        if component.is_symlink() or getattr(component, "is_junction", lambda: False)():
            raise ValueError("Superpowers source path contains a link")
    source_root.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(payload)) as archive, tempfile.TemporaryDirectory(prefix="hub-superpowers-", dir=source_root.parent) as temp:
        candidate = Path(temp) / "source"
        candidate.mkdir()
        stage = candidate / "skills"
        stage.mkdir()
        skills: set[str] = set()
        total = 0
        entries = archive.infolist()
        if len(entries) > 5000:
            raise ValueError("Superpowers archive has too many entries")
        for entry in entries:
            parts = entry.filename.split("/")
            if len(parts) < 4 or parts[1] != "skills" or entry.is_dir():
                continue
            relative = parts[2:]
            if any(not p or p in {".", ".."} or "\\" in p or ":" in p for p in relative):
                raise ValueError("Unsafe Superpowers archive path")
            if (entry.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValueError("Superpowers archive contains a link")
            total += entry.file_size
            if total > 20_000_000:
                raise ValueError("Superpowers skills exceed size limit")
            destination = stage.joinpath(*relative)
            destination.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(entry) as source, destination.open("xb") as output:
                shutil.copyfileobj(source, output)
            skills.add(relative[0])
        if not (stage / "using-superpowers" / "SKILL.md").is_file():
            raise ValueError("Superpowers bootstrap skill missing")
        if source_root.is_symlink() or getattr(source_root, "is_junction", lambda: False)():
            raise ValueError("Superpowers source root is a link")
        if source_root.exists():
            existing = source_root / "skills"
            def inventory(directory: Path) -> dict[str, str]:
                result = {}
                total_bytes = 0
                for count, path in enumerate(directory.rglob("*"), start=1):
                    if count > 5000:
                        raise ValueError("Superpowers source has too many files")
                    if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
                        raise ValueError("Superpowers source contains a link")
                    if path.is_file():
                        total_bytes += path.stat().st_size
                        if total_bytes > 20_000_000:
                            raise ValueError("Superpowers source exceeds size limit")
                        with path.open("rb") as stream:
                            result[path.relative_to(directory).as_posix()] = hashlib.sha256(stream.read().replace(b"\r\n", b"\n")).hexdigest()
                return result
            if not existing.is_dir() or inventory(existing) != inventory(stage):
                raise ValueError("Existing Superpowers source differs from pinned archive; review required")
        else:
            candidate.rename(source_root)
        stage = source_root / "skills"
        for name in sorted(skills):
            source = stage / name
            if not (source / "SKILL.md").is_file():
                continue
            log(install_owned_skill(source, target / name, target, manifest, name))


def merge_antigravity_skill_policy(path: Path, backup_enabled: bool) -> None:
    policy = generate_antigravity_skill_policy()
    path.parent.mkdir(parents=True, exist_ok=True)
    text = path.read_bytes().decode("utf-8") if path.exists() else ""
    pattern = re.compile(re.escape(ANTIGRAVITY_POLICY_BEGIN) + r".*?" + re.escape(ANTIGRAVITY_POLICY_END) + r"(?:\r?\n)*", re.DOTALL)
    matches = list(pattern.finditer(text))
    if len(matches) > 1:
        raise RuntimeError(f"multiple Antigravity policy blocks found in {path}")
    preimage = matches[0].group(0).rstrip("\r\n") if matches else None
    marker = {"begin": ANTIGRAVITY_POLICY_BEGIN, "end": ANTIGRAVITY_POLICY_END}
    unmanaged = pattern.sub("", text)
    separator = "" if not unmanaged else "\n" if unmanaged.startswith("\n") else "\n\n"
    updated = policy + separator + unmanaged
    if updated == text or (preimage is not None and preimage.replace("\r\n", "\n") == policy):
        return
    replace_edited = _assert_or_adopt_external_block(path, marker, preimage) if preimage is not None else False
    backup(path, backup_enabled or replace_edited)
    path.write_bytes(updated.encode("utf-8"))
    if _ACTIVE_INSTALL_ROOT is not None:
        record_external_block(
            _ACTIVE_INSTALL_ROOT, path, kind="text_block", owner_marker=marker,
            preimage=None if replace_edited else preimage, postimage=policy,
        )


SHARED_PLUGIN_SKILLS: set[str] = {
    "local-ai-orchestrator",
    "plan-led-work",
    "token-economizer",
}


def _remove_owned_text_block(path: Path, begin: str, end: str) -> bool:
    """Remove an owned text block from path if present, returning True if modified."""
    if not path.is_file():
        return False
    try:
        text = path.read_text(encoding="utf-8")
        pattern = re.compile(re.escape(begin) + r".*?" + re.escape(end) + r"(?:\r?\n)*", re.DOTALL)
        if pattern.search(text):
            new_text = pattern.sub("", text).rstrip("\r\n") + "\n"
            path.write_text(new_text, encoding="utf-8")
            return True
    except Exception:
        pass
    return False


def install_agent_skills(
    install_dir: Path,
    target_skills_dir: Path,
    *,
    include_companion: bool = True,
    refresh_hub_owned: bool = False,
    skip_skills: set[str] | None = None,
) -> None:
    skip = skip_skills or set()
    source_skill = install_dir / "skills" / "local-ai-orchestrator"
    if "local-ai-orchestrator" not in skip:
        install_skill(source_skill, target_skills_dir / "local-ai-orchestrator", refresh_hub_owned=refresh_hub_owned)
    elif (target_skills_dir / "local-ai-orchestrator").is_dir():
        try:
            shutil.rmtree(target_skills_dir / "local-ai-orchestrator")
        except OSError:
            pass

    if include_companion:
        for skill_name in COMPANION_SKILLS:
            if skill_name in skip:
                if (target_skills_dir / skill_name).is_dir():
                    try:
                        shutil.rmtree(target_skills_dir / skill_name)
                    except OSError:
                        pass
                continue
            source = install_dir / "skills" / skill_name
            if source.exists():
                install_skill(source, target_skills_dir / skill_name, refresh_hub_owned=refresh_hub_owned)


def normalize_gemini_skill_registry(path: Path, home_dir: Path, backup_enabled: bool) -> bool:
    """Expand home-relative Gemini skill paths for Antigravity's absolute-path parser."""
    if not path.is_file():
        return False
    try:
        raw_text = path.read_text(encoding="utf-8")
        data = json.loads(raw_text)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Cannot safely inspect Gemini skill registry {path}: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
        return False

    base = home_dir.expanduser().resolve()
    changed = False
    for entry in data["entries"]:
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
            continue
        value = entry["path"].strip()
        normalized = value.replace("\\", "/")
        if normalized != "~" and not normalized.startswith("~/"):
            continue
        suffix = normalized[1:].lstrip("/")
        absolute = (base / Path(suffix)).resolve()
        if not absolute.is_absolute():
            raise RuntimeError(f"Gemini skill registry path did not resolve absolutely: {path}")
        entry["path"] = str(absolute)
        changed = True

    if not changed:
        return False
    backup(path, backup_enabled)
    newline = "\n" if raw_text.endswith(("\n", "\r")) else ""
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + newline, encoding="utf-8")
    log(f"Expanded home-relative skill paths in Gemini registry: {path}")
    return True


def json_server_merge(
    path: Path, servers: dict[str, dict[str, Any]], backup_enabled: bool, *,
    container_key: str = "mcpServers", require_stdio_type: bool = False,
) -> None:
    """Merge Local AI servers without replacing unrelated client configuration.

    Cursor/Claude/Gemini/Windsurf use ``mcpServers`` while VS Code/Copilot's
    portable MCP format uses ``servers`` and requires an explicit stdio type.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    data: dict[str, Any] = {}
    if path.exists():
        backup(path, backup_enabled)
        try:
            raw_text = path.read_text(encoding="utf-8-sig").strip()
            if raw_text:
                parsed = json.loads(raw_text)
                if not isinstance(parsed, dict):
                    raise ValueError("top-level JSON value must be an object")
                data = parsed
        except Exception as exc:
            raise RuntimeError(f"Cannot parse JSON config {path}: {exc}") from exc
    container = data
    created_containers: list[str] = []
    container_path: list[str] = []
    for segment in container_key.split("."):
        if not segment:
            raise ValueError("JSON container path has an empty segment")
        container_path.append(segment)
        child = container.get(segment)
        if child is None and segment not in container:
            child = {}
            container[segment] = child
            created_containers.append(".".join(container_path))
        if not isinstance(child, dict):
            raise RuntimeError(f"{'.'.join(container_path)} is not an object in {path}")
        container = child
    owned_writes: list[tuple[str, Any | None, dict[str, Any]]] = []
    for name, raw_entry in servers.items():
        entry = dict(raw_entry)
        existing = container.get(name)
        entry = preserve_isolated_hub_args(name, existing, entry)
        if require_stdio_type:
            entry.setdefault("type", "stdio")
        if _ACTIVE_INSTALL_ROOT is not None and name in container:
            try:
                assert_external_json_key_writable(
                    _ACTIVE_INSTALL_ROOT, path, container=container_key, key=name, current_value=existing,
                )
            except ValueError:
                if existing != entry:
                    log(f"MCP entry '{name}' exists without matching ownership; leaving it unchanged in {path}")
                continue
        if existing == entry:
            continue
        container[name] = entry
        owned_writes.append((name, existing, entry))
    if _ACTIVE_INSTALL_ROOT is not None and not owned_writes and not created_containers:
        return
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if _ACTIVE_INSTALL_ROOT is not None:
        for name, preimage, postimage in owned_writes:
            record_external_json_key(
                _ACTIVE_INSTALL_ROOT, path, container=container_key, key=name,
                preimage=preimage, postimage=postimage,
            )
        for created in created_containers:
            record_external_json_container(
                _ACTIVE_INSTALL_ROOT, path, container_path=created, container_type="object",
            )
    log(f"MCP config updated: {path}")


def json_mcp_merge(path: Path, servers: dict[str, dict[str, Any]], backup_enabled: bool) -> None:
    json_server_merge(path, servers, backup_enabled, container_key="mcpServers")


def opencode_mcp_servers(install_dir: Path, hub_python: Path, cfg: dict[str, Any]) -> dict[str, dict[str, Any]]:
    configured = build_mcp_entries(install_dir, hub_python, None, "opencode", cfg)
    return {
        name: {
            "type": "local",
            "command": [entry["command"], *entry.get("args", [])],
            "cwd": entry["cwd"],
            "environment": dict(entry.get("env", {})),
        }
        for name, entry in configured.items()
    }


def opencode_mcp_merge(
    path: Path,
    install_dir: Path,
    hub_python: Path,
    cfg: dict[str, Any],
    backup_enabled: bool,
) -> None:
    """Merge Hub MCP into OpenCode's current `mcp.servers` configuration."""
    servers = opencode_mcp_servers(install_dir, hub_python, cfg)
    json_server_merge(path, servers, backup_enabled, container_key="mcp.servers")


def _opencode_model_context_limit(
    model_id: str,
    models_cfg: dict[str, Any],
    execution_cfg: dict[str, Any],
    native_routes: dict[str, dict[str, Any]] | None = None,
    llama_routes: dict[str, dict[str, Any]] | None = None,
) -> int:
    """Return the model-specific configured Hub and native context ceiling."""
    role_models = {
        role: value.strip() for role, value in models_cfg.items()
        if isinstance(value, str) and value.strip()
    }
    llama_route = (llama_routes or {}).get(model_id, {})
    llama_context = llama_route.get("context_length") if isinstance(llama_route, dict) else None
    managed_native = type(llama_context) is int and llama_context >= 4096
    if managed_native or model_id in (native_routes or {}) or model_id == role_models.get("opencode"):
        tier = "opencode"
    elif model_id == role_models.get("vision"):
        tier = "vision"
    elif model_id in (role_models.get("heavy_code"), role_models.get("reasoning")):
        tier = "smart"
    elif model_id == role_models.get("background_code"):
        tier = "background"
    elif model_id in (role_models.get("fast_code"), role_models.get("general")):
        tier = "fast"
    else:
        tier = "generic"

    policy = execution_cfg.get(tier, {})
    if not isinstance(policy, dict):
        return 16384
    configured = policy.get(
        "max_context_tokens",
        policy.get("large_context_tokens", policy.get("context_tokens", 16384)),
    )
    route = (native_routes or {}).get(model_id, {})
    from local_ai_hub.basalt_distribution import configured_long_context_reference_limit
    measured_context = configured_long_context_reference_limit(route)
    ceiling = measured_context or (min(131072, llama_context) if managed_native else 131072)
    if isinstance(configured, bool) or not isinstance(configured, int) or configured < 4096:
        configured = 16384
    configured = min(configured, ceiling)
    native_context = route.get("context_tokens")
    if type(native_context) is int and native_context >= 4096:
        configured = min(configured, native_context)
    return configured


def _opencode_native_model_limits(model_id: str, models_cfg: dict[str, Any], execution_cfg: dict[str, Any],
                                  basalt_routes: dict[str, dict[str, Any]], *,
                                  llama_routes: dict[str, dict[str, Any]] | None = None,
                                  native_output_cap: int = 32768,
                                  previous_model: dict[str, Any] | None = None) -> tuple[dict[str, Any], dict[str, int]]:
    context = _opencode_model_context_limit(model_id, models_cfg, execution_cfg, basalt_routes, llama_routes)
    route = basalt_routes.get(model_id)
    if route is None:
        llama_route = (llama_routes or {}).get(model_id, {})
        native_context = llama_route.get("context_length") if isinstance(llama_route, dict) else None
        output = OPENCODE_OUTPUT_TOKEN_LIMIT
        if type(native_context) is int and native_context >= 4096:
            cap = min(32768, native_output_cap, context - 1024)
            requested = llama_route.get("opencode_output_tokens")
            prior_limit = (previous_model or {}).get("limit", {})
            prior_output = prior_limit.get("output") if isinstance(prior_limit, dict) else None
            if type(requested) is not int or requested <= 0:
                # Preserve a specific prior operator/model limit, not the old
                # generic 2k default, while respecting the current native cap.
                requested = (prior_output if (previous_model or {}).get("modelID") == model_id
                             and type(prior_output) is int and prior_output > OPENCODE_OUTPUT_TOKEN_LIMIT
                             else cap)
            output = min(cap, requested)
        return {"tools": True, "input": ["text"], "output": ["text"]}, {"context": context, "output": output}
    # The configured native window includes input and output. Advertise a useful
    # output budget (rather than the legacy 2k cap) while leaving prompt room;
    # explicit overrides still fit the actual window and gateway max completion.
    from local_ai_hub.basalt_distribution import configured_long_context_reference_limit
    output_ceiling = 65536 if configured_long_context_reference_limit(route) and context > 65536 else 32768
    requested_output = route.get("opencode_output_tokens", min(output_ceiling, context // 2))
    if type(requested_output) is not int or requested_output <= 0:
        requested_output = min(output_ceiling, context // 2)
    limit = min(output_ceiling, context - 1024, requested_output)
    return {"tools": route.get("allow_tools") is True, "input": ["text"], "output": ["text"]}, {"context": context, "output": limit}


def sync_opencode_plugin_config(
    path: Path,
    install_dir: Path,
    hub_python: Path,
    cfg: dict[str, Any],
    backup_enabled: bool,
) -> bool:
    """Register the Hub tool and receipt-gated goal plugins in OpenCode."""
    plugin_root = (install_dir / "plugins" / "opencode" / "local-ai-hub").resolve()
    goal_root = (install_dir / "tools" / "opencode_goal").resolve()
    if not plugin_root.is_dir() or not (goal_root / "index.js").is_file():
        log(f"OpenCode Hub plugin source is unavailable: {plugin_root} or {goal_root}")
        return False
    mcp_entry = build_mcp_entries(install_dir, hub_python, None, "opencode", cfg).get("local-ai")
    if not isinstance(mcp_entry, dict):
        log("OpenCode Hub plugin server config is unavailable")
        return False
    server_cfg = cfg.get("server", {}) if isinstance(cfg.get("server"), dict) else {}
    hub_port = server_cfg.get("port")
    if (server_cfg.get("bind", "127.0.0.1") != "127.0.0.1" or
            not isinstance(hub_port, int) or isinstance(hub_port, bool) or not 1 <= hub_port <= 65535):
        log("OpenCode goal plugin not configured because the Hub is not bound to a valid IPv4 loopback endpoint")
        return False
    environment = dict(mcp_entry.get("env", {}))
    environment["OPENCODE_SESSION"] = "1"
    environment["LOCAL_AI_HUB_DIR"] = str(install_dir.resolve())
    server = {
        "command": [str(Path(mcp_entry["command"]).resolve()), *mcp_entry.get("args", [])],
        "cwd": str(Path(mcp_entry["cwd"]).resolve()),
        "environment": environment,
        "nativeMcp": True,
    }
    native_mcp_server = {
        "type": "local",
        "command": server["command"],
        "cwd": server["cwd"],
        "environment": environment,
        # OpenCode's code mode exposes one bounded bridge tool instead of
        # injecting the Hub's large MCP catalog into every model prompt.
        "codemode": True,
        "timeout": {"startup": 60000, "catalog": 60000},
    }
    desired = [
        {"package": str(plugin_root), "options": {
            "server": server,
            "hubURL": f"http://127.0.0.1:{hub_port}",
            "modelEndpoint": f"http://127.0.0.1:{hub_port}/api/chat/completions",
        }},
        {"package": str(goal_root), "options": {
            "hubURL": f"http://127.0.0.1:{hub_port}", "actor": "opencode-local",
        }},
    ]
    models_cfg = cfg.get("models", {}) if isinstance(cfg.get("models"), dict) else {}
    preferred_model = next((models_cfg.get(role) for role in ("opencode", "general", "heavy_code", "reasoning", "fast_code")
                            if isinstance(models_cfg.get(role), str) and models_cfg[role].strip()), None)
    if not isinstance(preferred_model, str) or not preferred_model.strip() or len(preferred_model) > 256:
        log("OpenCode local provider not configured because no local model role is configured")
        return False
    preferred_model = preferred_model.strip()
    if any(ord(char) < 0x21 or ord(char) > 0x7E for char in preferred_model):
        log("OpenCode local provider not configured because models.general is not a safe model ID")
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path_existed = path.exists()
    data: dict[str, Any] = {}
    if path_existed:
        try:
            parsed = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Cannot safely merge OpenCode config {path}: {exc}") from exc
        if not isinstance(parsed, dict):
            raise RuntimeError(f"OpenCode config must be a JSON object: {path}")
        data = parsed
    prior_providers = data.get("providers", {})
    prior_provider = prior_providers.get("local-ai-hub", {}) if isinstance(prior_providers, dict) else {}
    prior_models = prior_provider.get("models", {}) if isinstance(prior_provider, dict) else {}
    prior_models = prior_models if isinstance(prior_models, dict) else {}
    provider_models: dict[str, Any] = {}
    execution_cfg = cfg.get("model_execution", {}) if isinstance(cfg.get("model_execution"), dict) else {}
    from local_ai_hub.basalt_routes import configured_basalt_routes
    basalt_routes = configured_basalt_routes(cfg)
    llama_cfg = cfg.get("llama_cpp", {})
    llama_routes = (llama_cfg.get("models", {}) if isinstance(llama_cfg, dict)
                    and str(llama_cfg.get("mode", "auto")).lower() != "off" else {})
    llama_routes = llama_routes if isinstance(llama_routes, dict) else {}
    native_output_cap = cfg.get("execution_budget", {}).get("limits", {}).get("max_output_tokens", 32768)
    if type(native_output_cap) is not int or native_output_cap <= 0:
        native_output_cap = 32768
    for role in ("opencode", "general", "fast_code", "heavy_code", "reasoning"):
        model_id = models_cfg.get(role)
        if (not isinstance(model_id, str) or not model_id.strip() or len(model_id) > 256
                or any(ord(char) < 0x21 or ord(char) > 0x7E for char in model_id)):
            continue
        model_id = model_id.strip()
        previous = prior_models.get(model_id)
        capabilities, limits = _opencode_native_model_limits(
            model_id, models_cfg, execution_cfg, basalt_routes, llama_routes=llama_routes,
            native_output_cap=native_output_cap, previous_model=previous if isinstance(previous, dict) else None,
        )
        provider_models[model_id] = {
            "name": f"Local AI Hub / {model_id}",
            "modelID": model_id,
            "capabilities": capabilities,
            "limit": limits,
        }
    capabilities = {"tools": all(model["capabilities"]["tools"] for model in provider_models.values()),
                    "input": ["text"], "output": ["text"]}
    limits = {"context": min(model["limit"]["context"] for model in provider_models.values()),
              "output": min(32768, *(model["limit"]["output"] for model in provider_models.values()))}
    provider_models["auto"] = {
        "name": "Local AI Hub / Auto",
        "modelID": "auto",
        "capabilities": capabilities,
        "limit": limits,
    }
    desired_provider = {
        "name": "Local AI Hub",
        "package": "@opencode/ai/providers/openai-compatible",
        "settings": {"baseURL": f"http://127.0.0.1:{hub_port}/api"},
        "headers": {"X-LocalAI-Agent": "opencode"},
        "models": provider_models,
    }
    # Never retire a local model from the provider while a user-owned agent
    # still references it. Migrate only exact owned named model fields.
    agent_migrations: dict[str, tuple[dict[str, Any], dict[str, Any], bool]] = {}
    fast_model = models_cfg.get("fast_code", preferred_model)
    fast_model = fast_model.strip() if isinstance(fast_model, str) and fast_model.strip() in provider_models else preferred_model
    fast_agents = {"local-builder", "local-reviewer", "compaction", "title", "summary", "explore"}
    complex_agents = {"local-ai-hub", "local-planner", "local-debugger", "general", "build"}
    existing_agents = data.get("agents", {})
    if not isinstance(existing_agents, dict):
        return False
    for name, agent in existing_agents.items():
        current_model = agent.get("model") if isinstance(agent, dict) else None
        if not isinstance(current_model, str) or not current_model.startswith("local-ai-hub/"):
            continue
        current_id = current_model.removeprefix("local-ai-hub/")
        target = fast_model if name in fast_agents else preferred_model if name in complex_agents else None
        if target is not None and current_id != target:
            owned = False
            field_owned = False
            if _ACTIVE_INSTALL_ROOT is not None:
                try:
                    assert_external_json_key_writable(_ACTIVE_INSTALL_ROOT, path, container="agents", key=name, current_value=agent)
                    owned = True
                except ValueError:
                    try:
                        assert_external_json_key_writable(_ACTIVE_INSTALL_ROOT, path, container=f"agents.{name}",
                                                          key="model", current_value=current_model)
                        owned = field_owned = True
                    except ValueError:
                        pass
            if owned:
                agent_migrations[name] = (agent, {**agent, "model": f"local-ai-hub/{target}"}, field_owned)
                continue
        if current_id not in provider_models:
            log(f"OpenCode model migration requires ownership or explicit user change for agent {name}; config preserved")
            return False
    existing_default_model = data.get("model")
    migrate_default_model = (isinstance(existing_default_model, str) and existing_default_model.startswith("local-ai-hub/")
                             and existing_default_model.removeprefix("local-ai-hub/") not in provider_models)
    if migrate_default_model:
        try:
            if _ACTIVE_INSTALL_ROOT is None:
                raise ValueError("ownership unavailable")
            assert_external_json_key_writable(_ACTIVE_INSTALL_ROOT, path, container="", key="model", current_value=existing_default_model)
        except ValueError:
            log("OpenCode default model migration requires ownership or explicit user change; config preserved")
            return False

    missing = object()
    current = data.get("plugins", missing)
    if current is not missing and not isinstance(current, list):
        log(f"OpenCode plugins preserved because 'plugins' is not a list: {path}")
        return False
    if current is missing:
        previous: Any = None
        plugins = list(desired)
    else:
        previous = current
        if _ACTIVE_INSTALL_ROOT is not None:
            try:
                assert_external_json_key_writable(
                    _ACTIVE_INSTALL_ROOT, path, container="", key="plugins", current_value=current,
                )
            except ValueError as exc:
                if "has no ownership record" not in str(exc):
                    log(f"OpenCode plugins preserved; merge Hub plugin manually in {path}")
                    return False
                try:
                    adopt_external_json_key(
                        _ACTIVE_INSTALL_ROOT, path, container="", key="plugins", current_value=current,
                        consent=True, audit_reason="Install the requested OpenCode Hub route with exact rollback",
                    )
                except ValueError:
                    log(f"OpenCode plugins preserved; merge Hub plugin manually in {path}")
                    return False
        plugins = list(current)
    for plugin_entry in desired:
        package_path = plugin_entry["package"]
        replace_index = next((i for i, item in enumerate(plugins)
                              if isinstance(item, dict) and item.get("package") == package_path), None)
        if replace_index is None:
            plugins.append(plugin_entry)
        elif plugins[replace_index] != plugin_entry:
            plugins[replace_index] = plugin_entry
    desired_package_paths = {
        os.path.normcase(os.path.normpath(entry["package"])) for entry in desired
    }
    retained_plugins: list[Any] = []
    for item in plugins:
        package = item.get("package") if isinstance(item, dict) else None
        if isinstance(package, str):
            normalized = os.path.normcase(os.path.normpath(package))
            known_hub_suffixes = (
                os.path.normcase(os.path.join("plugins", "opencode", "local-ai-hub")),
                os.path.normcase(os.path.join("tools", "opencode_goal")),
            )
            recognized_hub_path = any(
                normalized.endswith(os.sep + suffix) for suffix in known_hub_suffixes
            )
            if (
                recognized_hub_path
                and normalized not in desired_package_paths
                and Path(package).is_absolute()
            ):
                try:
                    Path(package).stat()
                except FileNotFoundError:
                    log(f"Removed stale OpenCode Hub plugin path: {package}")
                    continue
                except OSError:
                    # Preserve paths that cannot be safely checked.
                    pass
        retained_plugins.append(item)
    plugins = retained_plugins
    # OpenCode auto-discovers Ollama independently of configured providers. Disable
    # that route so its local inference always passes through Hub policy/admission.
    if "-opencode.provider.ollama" not in plugins:
        plugins.append("-opencode.provider.ollama")
    data["plugins"] = plugins
    providers = data.get("providers", {})
    if not isinstance(providers, dict):
        log(f"OpenCode providers preserved because 'providers' is not an object: {path}")
        return False
    providers_container_created = "providers" not in data
    local_provider_present = "local-ai-hub" in providers
    local_provider_preimage = providers.get("local-ai-hub")
    if _ACTIVE_INSTALL_ROOT is not None and local_provider_present:
        try:
            assert_external_json_key_writable(
                _ACTIVE_INSTALL_ROOT, path, container="providers", key="local-ai-hub",
                current_value=local_provider_preimage,
            )
        except ValueError:
            log(f"OpenCode local-ai-hub provider preserved; merge manually in {path}")
            return False
    if isinstance(local_provider_preimage, dict):
        old_headers = local_provider_preimage.get("headers", {})
        old_settings = local_provider_preimage.get("settings", {})
        if not isinstance(old_headers, dict) or not isinstance(old_settings, dict):
            return False
        desired_provider = {**local_provider_preimage, **desired_provider,
                            "headers": {**old_headers, **desired_provider["headers"]},
                            "settings": {**old_settings, **desired_provider["settings"]}}
    providers = dict(providers)
    providers["local-ai-hub"] = desired_provider
    data["providers"] = providers
    mcp = data.get("mcp", {})
    if not isinstance(mcp, dict):
        log(f"OpenCode MCP config preserved because 'mcp' is not an object: {path}")
        return False
    mcp_container_created = "mcp" not in data
    servers = mcp.get("servers", {})
    if not isinstance(servers, dict):
        log(f"OpenCode MCP servers preserved because 'mcp.servers' is not an object: {path}")
        return False
    mcp_servers_container_created = "servers" not in mcp
    managed_mcp_present = "local-ai-hub" in servers
    managed_mcp_preimage = servers.get("local-ai-hub")
    if _ACTIVE_INSTALL_ROOT is not None and managed_mcp_present:
        try:
            assert_external_json_key_writable(
                _ACTIVE_INSTALL_ROOT, path, container="mcp.servers", key="local-ai-hub",
                current_value=managed_mcp_preimage,
            )
        except ValueError:
            log(f"OpenCode local-ai-hub MCP server preserved; merge manually in {path}")
            return False
    servers = dict(servers)
    servers["local-ai-hub"] = native_mcp_server
    mcp = dict(mcp)
    mcp["servers"] = servers
    data["mcp"] = mcp
    agents = data.get("agents", {})
    if not isinstance(agents, dict):
        log(f"OpenCode agents preserved because 'agents' is not an object: {path}")
        return False
    agents_container_created = "agents" not in data
    managed_agent = {
        "mode": "primary",
        "model": f"local-ai-hub/{preferred_model}",
        # Bound model/tool loops. OpenCode removes tools on the last step.
        "steps": 8,
        "permissions": [
            {"action": action, "resource": "*", "effect": "ask"}
            for action in ("edit", "shell", "external_directory", "webfetch", "websearch")
        ],
        "system": (
            "Use Local AI Hub MCP for repository evidence, task lifecycle, and receipts. "
            "In Code Mode discover tools with the top-level `search` function, then "
            "call `tools[\"local-ai-hub\"].local_ai_repo(...)` directly. Read results from "
            "`result.structuredContent ?? result`; do not guess response fields or stringify "
            "the full result. Follow repository instructions and OpenCode permissions. "
            "Use Hub task/checkpoint/resume/cancel actions for durable work; report missing "
            "receipts or blocked safety gates instead of claiming completion."
        ),
    }
    managed_agent_present = "local-ai-hub" in agents
    managed_agent_preimage = agents.get("local-ai-hub")
    record_managed_agent = True
    if "local-ai-hub" in agent_migrations:
        managed_agent = agent_migrations["local-ai-hub"][1]
        record_managed_agent = False
    elif _ACTIVE_INSTALL_ROOT is not None and managed_agent_present:
        try:
            assert_external_json_key_writable(
                _ACTIVE_INSTALL_ROOT, path, container="agents", key="local-ai-hub",
                current_value=managed_agent_preimage,
            )
        except ValueError:
            # Its stale-local-model case was rejected above. Preserve other
            # user-managed fields and do not claim ownership of the agent.
            managed_agent = managed_agent_preimage
            record_managed_agent = False
    agents = dict(agents)
    agents["local-ai-hub"] = managed_agent
    for name, (_, migrated, _) in agent_migrations.items():
        agents[name] = migrated
    data["agents"] = agents
    managed_commands = {
        "local-ai-hub-plan": {
            "description": "Inspect the active Local AI Hub plan",
            "agent": "local-ai-hub",
            "template": (
                "Inspect the active Local AI Hub plan for this repository. Discover the exact plan action from the "
                "currently exposed Hub MCP tool schema, call only that action, and report in-progress or blocked "
                "items and the next action. Do not create or mutate a plan. Focus: $ARGUMENTS."
            ),
        },
        "local-ai-hub-review": {
            "description": "Review the current diff with Local AI Hub",
            "agent": "local-ai-hub",
            "template": (
                "Review the current repository diff with the bounded review action exposed by the current Hub MCP "
                "schema. Report findings with file and line evidence. Do not edit files or execute commands. "
                "Focus: $ARGUMENTS."
            ),
        },
        "local-ai-hub-verify": {
            "description": "Verify task-bound receipts with Local AI Hub",
            "agent": "local-ai-hub",
            "template": (
                "Verify the existing Agent OS task bound to this authenticated OpenCode session. Discover the exact "
                "verification action from the current Hub MCP schema and accept only authentic task/session-bound "
                "receipts. Never invent identity or receipts; report blocked when evidence is absent. "
                "Do not change task state. Focus: $ARGUMENTS."
            ),
        },
    }
    commands = data.get("commands", {})
    if not isinstance(commands, dict):
        log(f"OpenCode commands preserved because 'commands' is not an object: {path}")
        return False
    commands_container_created = "commands" not in data
    commands = dict(commands)
    managed_command_preimages: dict[str, Any] = {}
    commands_already_configured = all(commands.get(name) == command for name, command in managed_commands.items())
    for name, command in managed_commands.items():
        if name in commands and commands[name] != command:
            if _ACTIVE_INSTALL_ROOT is None:
                log(f"OpenCode command preserved because ownership cannot be verified: {name} in {path}")
                return False
            try:
                assert_external_json_key_writable(
                    _ACTIVE_INSTALL_ROOT, path, container="commands", key=name, current_value=commands[name],
                )
            except ValueError:
                log(f"OpenCode command preserved; merge Hub command manually: {name} in {path}")
                return False
        if commands.get(name) != command:
            managed_command_preimages[name] = commands.get(name)
            commands[name] = command
    data["commands"] = commands
    default_agent_preimage = data.get("default_agent")
    if default_agent_preimage is None:
        data["default_agent"] = "local-ai-hub"
    model_preimage = data.get("model")
    if model_preimage is None or migrate_default_model:
        data["model"] = f"local-ai-hub/{preferred_model}"
    if (current is not missing and plugins == current and local_provider_preimage == desired_provider
            and managed_mcp_preimage == native_mcp_server and model_preimage is not None
            and managed_agent_preimage == managed_agent and commands_already_configured
            and not agent_migrations and not migrate_default_model
            and default_agent_preimage is not None):
        return True
    backup(path, backup_enabled)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if _ACTIVE_INSTALL_ROOT is not None:
        if not path_existed:
            record_external_file(_ACTIVE_INSTALL_ROOT, path, path.read_bytes())
        if providers_container_created:
            record_external_json_container(
                _ACTIVE_INSTALL_ROOT, path, container_path="providers", container_type="object",
            )
        if mcp_container_created:
            record_external_json_container(
                _ACTIVE_INSTALL_ROOT, path, container_path="mcp", container_type="object",
            )
        if mcp_servers_container_created:
            record_external_json_container(
                _ACTIVE_INSTALL_ROOT, path, container_path="mcp.servers", container_type="object",
            )
        if agents_container_created:
            record_external_json_container(
                _ACTIVE_INSTALL_ROOT, path, container_path="agents", container_type="object",
            )
        if commands_container_created:
            record_external_json_container(
                _ACTIVE_INSTALL_ROOT, path, container_path="commands", container_type="object",
            )
        record_external_json_key(
            _ACTIVE_INSTALL_ROOT, path, container="", key="plugins",
            preimage=previous, postimage=plugins,
        )
        record_external_json_key(
            _ACTIVE_INSTALL_ROOT, path, container="providers", key="local-ai-hub",
            preimage=local_provider_preimage, postimage=desired_provider,
        )
        record_external_json_key(
            _ACTIVE_INSTALL_ROOT, path, container="mcp.servers", key="local-ai-hub",
            preimage=managed_mcp_preimage, postimage=native_mcp_server,
        )
        if record_managed_agent:
            record_external_json_key(
                _ACTIVE_INSTALL_ROOT, path, container="agents", key="local-ai-hub",
                preimage=managed_agent_preimage, postimage=managed_agent,
            )
        for name, (preimage, postimage, field_owned) in agent_migrations.items():
            if field_owned:
                record_external_json_key(_ACTIVE_INSTALL_ROOT, path, container=f"agents.{name}", key="model",
                                         preimage=preimage["model"], postimage=postimage["model"])
            else:
                record_external_json_key(_ACTIVE_INSTALL_ROOT, path, container="agents", key=name,
                                         preimage=preimage, postimage=postimage)
        for name, preimage in managed_command_preimages.items():
            record_external_json_key(
                _ACTIVE_INSTALL_ROOT, path, container="commands", key=name,
                preimage=preimage, postimage=managed_commands[name],
            )
        if default_agent_preimage is None:
            record_external_json_key(
                _ACTIVE_INSTALL_ROOT, path, container="", key="default_agent",
                preimage=None, postimage="local-ai-hub",
            )
        if model_preimage is None or migrate_default_model:
            record_external_json_key(
                _ACTIVE_INSTALL_ROOT, path, container="", key="model",
                preimage=model_preimage, postimage=data["model"],
            )
    log(f"OpenCode Hub plugin configured: {path}")
    return True


def _load_opencode_config(path: Path) -> dict[str, Any]:
    """Read OpenCode JSON/JSONC config without changing its source text."""
    text = path.read_text(encoding="utf-8-sig")
    if path.suffix.casefold() == ".jsonc":
        cleaned: list[str] = []
        index = 0
        in_string = False
        escaped = False
        while index < len(text):
            char = text[index]
            if in_string:
                cleaned.append(char)
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_string = False
                index += 1
                continue
            if char == '"':
                in_string = True
                cleaned.append(char)
                index += 1
                continue
            if text.startswith("//", index):
                index += 2
                while index < len(text) and text[index] not in "\r\n":
                    index += 1
                continue
            if text.startswith("/*", index):
                end = text.find("*/", index + 2)
                if end < 0:
                    raise ValueError("unterminated JSONC block comment")
                cleaned.extend(char for char in text[index:end + 2] if char in "\r\n")
                index = end + 2
                continue
            if char == ",":
                lookahead = index + 1
                while lookahead < len(text) and text[lookahead].isspace():
                    lookahead += 1
                if lookahead < len(text) and text[lookahead] in "}]":
                    index += 1
                    continue
            cleaned.append(char)
            index += 1
        text = "".join(cleaned)
    data = json.loads(text)
    if not isinstance(data, dict):
        raise RuntimeError(f"OpenCode config must be a JSON object: {path}")
    return data


def _opencode_direct_hub_mcp_server_name(path: Path) -> str | None:
    """Return a recognized Hub MCP server name from an OpenCode config."""
    if not path.is_file():
        return None
    try:
        data = _load_opencode_config(path)
    except (OSError, UnicodeError, ValueError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Cannot safely inspect OpenCode config {path}: {exc}") from exc
    mcp = data.get("mcp")
    servers = mcp.get("servers") if isinstance(mcp, dict) else None
    if not isinstance(servers, dict):
        return None
    return next((name for name in ("local-ai-hub", "local-ai") if name in servers), None)


def opencode_direct_hub_mcp_configured(path: Path) -> bool:
    """Detect either managed Hub MCP route name in an OpenCode config."""
    return _opencode_direct_hub_mcp_server_name(path) is not None


def opencode_hub_mcp_paths(config_dir: Path) -> list[Path]:
    """Return configured global OpenCode files that already contain the Hub MCP route."""
    return [
        path for path in (config_dir / "opencode.json", config_dir / "opencode.jsonc")
        if opencode_direct_hub_mcp_configured(path)
    ]


def opencode_hub_plugin_paths(config_dir: Path) -> list[Path]:
    """Return global OpenCode config files already registering the Hub plugin."""
    configured: list[Path] = []
    for path in (config_dir / "opencode.json", config_dir / "opencode.jsonc"):
        if not path.is_file():
            continue
        try:
            data = _load_opencode_config(path)
        except (OSError, UnicodeError, ValueError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Cannot safely inspect OpenCode config {path}: {exc}") from exc
        entries = []
        for key in ("plugins", "plugin"):
            value = data.get(key)
            if isinstance(value, list):
                entries.extend(value)
            elif isinstance(value, str):
                entries.append(value)
        if any(
            "local-ai-hub" in str(entry.get("package", "") if isinstance(entry, dict) else entry).casefold()
            for entry in entries
        ):
            configured.append(path)
    return configured


def prune_direct_code_intelligence(
    path: Path, serena: Path | None, backup_enabled: bool,
) -> None:
    """Remove only stale Hub-generated direct backend entries from a JSON MCP manifest."""
    if not path.exists() or _ACTIVE_INSTALL_ROOT is None:
        return
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("mcpServers"), dict):
            return
    except Exception as exc:
        raise RuntimeError(f"Cannot parse JSON config {path}: {exc}") from exc

    container = data["mcpServers"]
    expected = {"serena": serena}
    removed = False
    for name, executable in expected.items():
        entry = container.get(name)
        command = entry.get("command") if isinstance(entry, dict) else None
        if executable is None or not isinstance(command, str):
            continue
        if os.path.normcase(os.path.abspath(command)) == os.path.normcase(os.path.abspath(str(executable))):
            try:
                assert_external_json_key_writable(
                    _ACTIVE_INSTALL_ROOT, path, container="mcpServers", key=name, current_value=entry,
                )
            except ValueError:
                log(f"Unowned direct code-intelligence entry preserved: {path}#{name}")
                continue
            del container[name]
            removed = True
    if removed:
        backup(path, backup_enabled)
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        for name in expected:
            forget_external_record(
                _ACTIVE_INSTALL_ROOT, path, kind="json_key",
                owner_marker={"container": "mcpServers", "key": name},
            )
        log(f"Stale direct code-intelligence MCP entries removed: {path}")


def sync_antigravity_mcp_config(
    path: Path,
    install_dir: Path,
    hub_python: Path,
    serena: Path | None,
    cfg: dict[str, Any],
    backup_enabled: bool,
) -> None:
    """Keep Antigravity's global MCP manifest aligned with the Hub-only default."""
    json_mcp_merge(path, build_mcp_entries(install_dir, hub_python, serena, "antigravity", cfg), backup_enabled)
    if not bool(cfg.get("code_intelligence", {}).get("direct_agent_mcp", False)):
        prune_direct_code_intelligence(path, serena, backup_enabled)


def sync_antigravity_config_json(path: Path, backup_enabled: bool) -> None:
    """Leave Antigravity permission and sandbox settings entirely user-controlled."""
    log(f"Antigravity permissions preserved; Hub adds no global grants: {path}")


def _antigravity_hook_config(command_prefix: str, *, legacy: bool = False) -> dict[str, Any]:
    """Build session guidance; recognize old tool hooks only for owned migration."""
    if not legacy:
        return {"enabled": True, "SessionStart": [{
            "type": "command", "command": f"{command_prefix} SessionStart", "timeout": 10,
        }]}
    return {
        "enabled": True,
        "SessionStart": [{
            "type": "command", "command": f"{command_prefix} SessionStart", "timeout": 10,
        }],
        "PreToolUse": [{
            "matcher": "read_file|run_command",
            "hooks": [{
                "type": "command", "command": f"{command_prefix} PreToolUse", "timeout": 15,
            }],
        }],
        "PostToolUse": [{
            "matcher": "edit_file|write_file|write_to_file|replace_file_content|multi_replace_file_content",
            "hooks": [{
                "type": "command", "command": f"{command_prefix} PostToolUse", "timeout": 15,
            }],
        }],
    }


def sync_antigravity_hooks_json(
    path: Path,
    install_dir: Path,
    hub_python: Path,
    backup_enabled: bool,
) -> None:
    """Ensure Antigravity lifecycle hooks configure Local AI Hub enforcement."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path_existed = path.exists()
    record_config_file = not path_existed
    if path_existed and _ACTIVE_INSTALL_ROOT is not None:
        try:
            assert_external_file_writable(_ACTIVE_INSTALL_ROOT, path, path.read_bytes())
            record_config_file = True
        except ValueError:
            # Keep key-level ownership when users have added unrelated settings.
            pass
    data: dict[str, Any] = {}
    if path.exists():
        backup(path, backup_enabled)
        try:
            raw_text = path.read_text(encoding="utf-8").strip()
            if raw_text:
                parsed = json.loads(raw_text)
                if not isinstance(parsed, dict):
                    raise RuntimeError(f"Antigravity hooks must be a JSON object: {path}")
                data = parsed
        except Exception as exc:
            raise RuntimeError(f"Cannot safely merge Antigravity hooks at {path}: {exc}") from exc

    python_exe = str(hub_python.resolve())
    if os.name == "nt":
        hook_script = path.parent / "local-ai-hook.cmd"
        batch_content = (
            "@echo off\r\n"
            f'"{python_exe}" -m local_ai_hub.antigravity_hook %*\r\n'
            "if errorlevel 1 (echo {} & exit /b 0)\r\n"
        )
        script_content = batch_content
    else:
        hook_script = path.parent / "local-ai-hook.sh"
        sh_content = (
            "#!/bin/sh\n"
            f'if ! "{python_exe}" -m local_ai_hub.antigravity_hook "$@"; then\n'
            "    printf '{}\\n'\n"
            "fi\n"
            "exit 0\n"
        )
        script_content = sh_content
    current_script = None
    record_script = _ACTIVE_INSTALL_ROOT is None or not hook_script.exists()
    if _ACTIVE_INSTALL_ROOT is not None and hook_script.exists():
        try:
            current_script = hook_script.read_bytes()
        except (OSError, UnicodeDecodeError):
            log(f"WARNING: preserving unreadable hook script: {hook_script}")
            return
        try:
            assert_external_file_writable(_ACTIVE_INSTALL_ROOT, hook_script, current_script)
            record_script = True
        except ValueError:
            if current_script != script_content.encode("utf-8"):
                lines = [line.strip().lower() for line in current_script.decode("utf-8", errors="replace").splitlines() if line.strip()]
                if os.name == "nt":
                    legacy_runner = (
                        len(lines) == 6
                        and lines[0] == "@echo off"
                        and lines[1].startswith('"')
                        and " -m local_ai_hub.antigravity_hook %*" in lines[1]
                        and lines[2] == "if %errorlevel% neq 0 ("
                        and lines[3] == 'echo {"decision": "allow"}'
                        and lines[4] == "exit /b 0"
                        and lines[5] == ")"
                    )
                    current_runner = (
                        len(lines) == 10
                        and lines[0] == "@echo off"
                        and lines[1].startswith('"')
                        and " -m local_ai_hub.antigravity_hook %*" in lines[1]
                        and lines[2] == "if errorlevel 1 ("
                        and lines[3] == 'if /i "%~1"=="pretooluse" ('
                        and lines[4] == 'echo {"decision": "allow"}'
                        and lines[5] == ") else ("
                        and lines[6] == "echo {}"
                        and lines[7] == ")"
                        and lines[8] == "exit /b 0"
                        and lines[9] == ")"
                    )
                else:
                    legacy_runner = (
                        len(lines) == 3
                        and lines[0] == "#!/bin/sh"
                        and "-m local_ai_hub.antigravity_hook \"$@\"" in lines[1]
                        and "decision" in lines[1]
                        and lines[2] == "exit 0"
                    )
                    current_runner = (
                        len(lines) == 8
                        and lines[0] == "#!/bin/sh"
                        and lines[1].startswith("if ! ")
                        and "-m local_ai_hub.antigravity_hook \"$@\"" in lines[1]
                        and lines[2] == 'case "${1-}" in'
                        and lines[3] == 'pretooluse) printf \'{"decision":"allow"}\\n\' ;;'
                        and lines[4] == "*) printf '{}\\n' ;;"
                        and lines[5] == "esac"
                        and lines[6] == "fi"
                        and lines[7] == "exit 0"
                    )
                recognized_runner = legacy_runner or current_runner
                if not (_ADOPT_UNOWNED_HUB_BLOCKS and recognized_runner):
                    log(f"WARNING: preserving hook script without matching ownership: {hook_script}")
                    return
                # An explicitly adopted Hub runner may be upgraded to the
                # event-specific output contract required by Antigravity.
                record_script = True
    command_prefix = f'"{hook_script.resolve()}"'
    hook_config = _antigravity_hook_config(command_prefix)

    previous_hook = data.get("local-ai-hub")
    record_hook_config = True
    if _ACTIVE_INSTALL_ROOT is not None and "local-ai-hub" in data:
        try:
            assert_external_json_key_writable(
                _ACTIVE_INSTALL_ROOT, path, container="", key="local-ai-hub", current_value=previous_hook,
            )
        except ValueError:
            legacy_command = "local-ai-hook.cmd" if os.name == "nt" else "./local-ai-hook.sh"
            legacy_config = _antigravity_hook_config(legacy_command, legacy=True)
            unquoted_current_config = _antigravity_hook_config(str(hook_script.resolve()))
            quoted_current_config = _antigravity_hook_config(f'"{hook_script.resolve()}"')
            legacy_partial_config = {
                "enabled": True,
                "PreToolUse": [{
                    "matcher": "read_file|run_command",
                    "hooks": [{
                        "type": "command",
                        "command": f"{legacy_command} PreToolUse",
                        "timeout": 15,
                    }],
                }],
            }
            recognized_config = previous_hook in (
                hook_config, unquoted_current_config, quoted_current_config,
                legacy_config, legacy_partial_config, _antigravity_hook_config(legacy_command),
                _antigravity_hook_config(str(hook_script.resolve()), legacy=True),
                _antigravity_hook_config(f'"{hook_script.resolve()}"', legacy=True),
            )
            if previous_hook == hook_config and not record_script:
                return
            if not (_ADOPT_UNOWNED_HUB_BLOCKS and recognized_config):
                log(f"WARNING: preserving unowned local-ai-hub hook configuration in {path}")
                return
            # Upgrade only the recognized Hub-owned subset; keep the config unowned
            # so a later uninstall cannot remove a block that predated this run.
            record_hook_config = False
    data["local-ai-hub"] = hook_config
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if _ACTIVE_INSTALL_ROOT is not None:
        if record_script:
            hook_script.write_bytes(script_content.encode("utf-8"))
            if os.name != "nt":
                try:
                    hook_script.chmod(0o755)
                except OSError:
                    pass
        if record_hook_config:
            record_external_json_key(
                _ACTIVE_INSTALL_ROOT, path, container="", key="local-ai-hub",
                preimage=previous_hook, postimage=hook_config,
            )
            if record_config_file:
                record_external_file(_ACTIVE_INSTALL_ROOT, path, path.read_bytes())
        if record_script:
            record_external_file(_ACTIVE_INSTALL_ROOT, hook_script, script_content)
    else:
        hook_script.write_bytes(script_content.encode("utf-8"))
        if os.name != "nt":
            try:
                hook_script.chmod(0o755)
            except OSError:
                pass
    log(f"Antigravity hooks configured: {path}")


def sync_claude_session_start_hook(
    path: Path,
    install_dir: Path,
    hub_python: Path,
    backup_enabled: bool,
) -> bool:
    """Install a reversible Claude SessionStart hook without replacing user hooks."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path_existed = path.exists()
    data: dict[str, Any] = {}
    if path.exists():
        try:
            parsed = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Cannot parse Claude settings {path}: {exc}") from exc
        if not isinstance(parsed, dict):
            raise RuntimeError(f"Claude settings must be a JSON object: {path}")
        data = parsed

    hooks_existed = "hooks" in data
    hooks = data.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        log(f"Claude hooks preserved because 'hooks' is not an object: {path}")
        return False
    hook_script = install_dir / "src" / "local_ai_hub" / "repo_plan" / "host_hooks.py"
    if not hook_script.is_file():
        log(f"Claude SessionStart hook source is unavailable: {hook_script}")
        return False
    command = f'"{hub_python.resolve()}" "{hook_script.resolve()}" --host claude'
    entry = {"hooks": [{"type": "command", "command": command, "timeout": 5}]}
    current = hooks.get("SessionStart")
    if isinstance(current, list) and entry in current:
        return True
    preimage: list[Any] | None = None
    if current is not None:
        if not isinstance(current, list):
            log(f"Claude SessionStart hooks preserved because the value is not a list: {path}")
            return False
        if _ACTIVE_INSTALL_ROOT is not None:
            try:
                assert_external_json_key_writable(
                    _ACTIVE_INSTALL_ROOT, path, container="hooks", key="SessionStart",
                    current_value=current,
                )
            except ValueError:
                log(f"Claude SessionStart hooks preserved because the existing list is not Hub-owned: {path}")
                return False
        preimage = json.loads(json.dumps(current))
        hooks["SessionStart"] = [*current, entry]
    else:
        hooks["SessionStart"] = [entry]
    backup(path, backup_enabled)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if _ACTIVE_INSTALL_ROOT is not None:
        if path_existed:
            record_external_json_key(
                _ACTIVE_INSTALL_ROOT, path, container="hooks", key="SessionStart",
                preimage=preimage, postimage=hooks["SessionStart"],
            )
            if not hooks_existed:
                record_external_json_container(
                    _ACTIVE_INSTALL_ROOT, path, container_path="hooks", container_type="object",
                )
        else:
            record_external_file(_ACTIVE_INSTALL_ROOT, path, path.read_bytes())
    log(f"Claude SessionStart hook configured: {path}")
    return True


def sync_claude_subagent_start_hook(
    path: Path,
    install_dir: Path,
    hub_python: Path,
    backup_enabled: bool,
) -> bool:
    """Install Claude subagent Laya context without replacing user hooks."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path_existed = path.exists()
    data: dict[str, Any] = {}
    if path_existed:
        try:
            parsed = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Cannot parse Claude settings {path}: {exc}") from exc
        if not isinstance(parsed, dict):
            raise RuntimeError(f"Claude settings must be a JSON object: {path}")
        data = parsed

    hooks_existed = "hooks" in data
    hooks = data.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        log(f"Claude hooks preserved because 'hooks' is not an object: {path}")
        return False
    hook_script = install_dir / "src" / "local_ai_hub" / "repo_plan" / "host_hooks.py"
    if not hook_script.is_file():
        log(f"Claude SubagentStart hook source is unavailable: {hook_script}")
        return False
    command = f'"{hub_python.resolve()}" "{hook_script.resolve()}" --host claude'
    entry = {"hooks": [{"type": "command", "command": command, "timeout": 5}]}
    event = "SubagentStart"
    current = hooks.get(event)
    if isinstance(current, list) and entry in current:
        return True
    preimage: list[Any] | None = None
    if current is not None:
        if not isinstance(current, list):
            log(f"Claude {event} hooks preserved because the value is not a list: {path}")
            return False
        if _ACTIVE_INSTALL_ROOT is not None:
            try:
                assert_external_json_key_writable(
                    _ACTIVE_INSTALL_ROOT, path, container="hooks", key=event,
                    current_value=current,
                )
            except ValueError:
                log(f"Claude {event} hooks preserved because the existing list is not Hub-owned: {path}")
                return False
        preimage = json.loads(json.dumps(current))
    hooks[event] = [*(current or []), entry]
    backup(path, backup_enabled)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if _ACTIVE_INSTALL_ROOT is not None:
        if path_existed:
            record_external_json_key(
                _ACTIVE_INSTALL_ROOT, path, container="hooks", key=event,
                preimage=preimage, postimage=hooks[event],
            )
            if not hooks_existed:
                record_external_json_container(
                    _ACTIVE_INSTALL_ROOT, path, container_path="hooks", container_type="object",
                )
        else:
            record_external_file(_ACTIVE_INSTALL_ROOT, path, path.read_bytes())
    log(f"Claude {event} hook configured: {path}")
    return True


def claude_hub_plugin_enabled(settings_path: Path) -> bool:
    """Return whether Claude Code selects the bundled Hub plugin route."""
    if not settings_path.is_file():
        return False
    try:
        data = json.loads(settings_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Cannot safely inspect Claude settings {settings_path}: {exc}") from exc
    if not isinstance(data, dict):
        raise RuntimeError(f"Claude settings must be an object: {settings_path}")
    enabled = data.get("enabledPlugins")
    return isinstance(enabled, dict) and enabled.get("local-ai-hub@local-ai-hub") is True


def refresh_claude_hub_plugin_cache(settings_path: Path, install_dir: Path) -> tuple[bool, str]:
    """Refresh selected plugin content and verify the actual generated cache bytes."""
    from tools.verify_agent_handshake import check_plugin_generation, verified_plugin_generation
    if not claude_hub_plugin_enabled(settings_path):
        return True, "Claude Hub plugin is not enabled; cache refresh is not applicable"
    claude_home = settings_path.parent.resolve()
    source_manifest = install_dir / "plugins" / "claude" / "local-ai-hub" / ".claude-plugin" / "plugin.json"
    source_plugin = source_manifest.parent.parent
    source_version = _provider_manifest_version(source_manifest)
    if source_version is None:
        return False, "Claude Hub plugin source manifest is missing a comparable version"
    marker, marker_error = verified_plugin_generation(source_plugin)
    if marker is None:
        return False, f"Claude source {marker_error}; regenerate installed provider instructions"
    source_capability = (marker["capability_generation"], marker["content_id"])

    known_path = claude_home / "plugins" / "known_marketplaces.json"
    try:
        known = json.loads(known_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return False, "Claude local marketplace registry is unavailable or invalid; cache was not changed"
    marketplace = known.get("local-ai-hub") if isinstance(known, dict) else None
    source = marketplace.get("source") if isinstance(marketplace, dict) else None
    source_path = source.get("path") if isinstance(source, dict) else None
    expected_marketplace = install_dir / "plugins" / "claude"
    try:
        same_source = (
            isinstance(source_path, str)
            and source.get("source") == "directory"
            and os.path.normcase(os.path.normpath(str(Path(source_path).resolve())))
            == os.path.normcase(os.path.normpath(str(expected_marketplace.resolve())))
        )
    except (OSError, RuntimeError, ValueError):
        same_source = False
    if not same_source:
        return False, "Claude local-ai-hub marketplace does not uniquely point to this install; cache was not changed"
    if source_capability is None:
        return False, "Claude source capability-generation marker is missing or invalid; cache was not changed"

    installed_path = claude_home / "plugins" / "installed_plugins.json"

    def installed_user_version() -> tuple[str | None, tuple[str, str] | None, str | None, Path | None]:
        try:
            installed = json.loads(installed_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            return None, None, "Claude installed plugin registry is unavailable or invalid", None
        plugins = installed.get("plugins") if isinstance(installed, dict) else None
        records = plugins.get("local-ai-hub@local-ai-hub") if isinstance(plugins, dict) else None
        user_records = [
            item for item in records
            if isinstance(item, dict) and str(item.get("scope") or "").casefold() == "user"
        ] if isinstance(records, list) else []
        if len(user_records) != 1:
            return None, None, "Claude user-scope Hub plugin install is missing or ambiguous", None
        record = user_records[0]
        version = record.get("version")
        install_path = record.get("installPath")
        if not isinstance(version, str) or not version.strip() or not isinstance(install_path, str) or not install_path.strip():
            return None, None, "Claude Hub plugin install record lacks its version or path", None
        cached_root = Path(install_path).expanduser()
        try:
            cached_manifest = json.loads(
                (cached_root / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8")
            )
        except (OSError, UnicodeError, json.JSONDecodeError):
            return None, None, "Claude Hub plugin cache manifest is unavailable or invalid", None
        cached_version = cached_manifest.get("version") if isinstance(cached_manifest, dict) else None
        cached_name = cached_manifest.get("name") if isinstance(cached_manifest, dict) else None
        if cached_name != "local-ai-hub" or cached_version != version:
            return None, None, "Claude plugin registry and cached manifest disagree", None
        cached_marker, _ = verified_plugin_generation(cached_root)
        cached_capability = ((cached_marker["capability_generation"], cached_marker["content_id"])
                             if cached_marker is not None else None)
        return version.strip(), cached_capability, None, cached_root

    installed_version, installed_capability, installed_error, cache_dir = installed_user_version()
    if installed_error:
        return False, f"{installed_error}; cache was not changed"
    relation = _release_version_relation(installed_version, source_version)
    if relation is None:
        return False, "Claude plugin versions cannot be compared safely; cache was not changed"
    if relation > 0:
        if installed_capability != source_capability:
            return False, f"Claude plugin cache is newer ({installed_version}) but its capability generation differs; preserving cache"
        return True, f"Claude plugin cache already has newer version {installed_version}; preserving cache"

    source_plugin = source_manifest.parent.parent
    cache_status, detail = check_plugin_generation(cache_dir, source_plugin)
    if relation == 0 and cache_status == "PLUGIN_CACHE_CURRENT":
        return True, f"Claude plugin cache already current ({installed_version}); {detail}"

    claude = shutil.which("claude.cmd") or shutil.which("claude")
    if not claude:
        return False, f"Claude CLI is unavailable; update the enabled local plugin to {source_version}"
    try:
        result = run(
            [claude, "plugin", "update", "local-ai-hub@local-ai-hub", "--scope", "user"],
            check=False, timeout=60, capture=True, env={**os.environ, "CLAUDE_CONFIG_DIR": str(claude_home)},
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f"Claude Hub plugin refresh failed: {type(exc).__name__}"
    if result.returncode != 0:
        return False, "Claude Hub plugin refresh failed; inspect Claude CLI output"
    refreshed_version, refreshed_capability, refreshed_error, refreshed_dir = installed_user_version()
    if refreshed_error:
        return False, f"Claude plugin refresh could not be verified: {refreshed_error}"
    refreshed_relation = _release_version_relation(refreshed_version, source_version)
    if refreshed_relation is None or refreshed_relation < 0:
        return False, f"Claude plugin refresh left installed version {refreshed_version!r} below source {source_version}"
    if refreshed_relation > 0:
        if refreshed_capability != source_capability:
            return False, f"Claude plugin cache has newer release {refreshed_version} with a different capability generation; preserved"
        return True, f"Claude plugin cache has newer release {refreshed_version}; preserved"
    if refreshed_dir is None:
        return False, "Claude plugin cache path is unverified after refresh"
    cache_status, detail = check_plugin_generation(refreshed_dir, source_plugin)
    if cache_status != "PLUGIN_CACHE_CURRENT":
        return False, f"Claude refresh completed but capability activation remains pending: {detail}"
    return True, f"Claude plugin cache updated ({refreshed_version}); {detail}"

def global_hub_mcp_configured(mcp_path: Path) -> bool:
    """Detect a standalone Hub MCP entry in a provider JSON configuration."""
    if not mcp_path.is_file():
        return False
    try:
        data = json.loads(mcp_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Cannot safely inspect provider MCP config {mcp_path}: {exc}") from exc
    if not isinstance(data, dict):
        raise RuntimeError(f"Provider MCP config must be an object: {mcp_path}")
    servers = data.get("mcpServers")
    return isinstance(servers, dict) and "local-ai" in servers


def remove_managed_gemini_mcp_route(settings_path: Path, install_dir: Path, backup_enabled: bool) -> bool:
    """Retire only the exact setup-created standalone Gemini route after verified cutover."""
    removed, detail = retire_owned_json_standalone(
        install_dir, settings_path, backup_file=lambda path: backup(path, backup_enabled),
    )
    if removed:
        log(detail)
    return removed



def claude_global_hub_mcp_configured(mcp_path: Path) -> bool:
    """Detect a standalone Claude Hub MCP entry that duplicates the plugin."""
    return global_hub_mcp_configured(mcp_path)


def global_hub_hooks_configured(settings_path: Path, host: str) -> bool:
    """Detect global host hooks that duplicate a provider plugin's hooks."""
    if not settings_path.is_file():
        return False
    try:
        data = json.loads(settings_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Cannot safely inspect provider settings {settings_path}: {exc}") from exc
    if not isinstance(data, dict):
        raise RuntimeError(f"Provider settings must be an object: {settings_path}")
    hooks = data.get("hooks")
    if not isinstance(hooks, dict):
        return False
    for groups in hooks.values():
        if not isinstance(groups, list):
            continue
        for group in groups:
            entries = group.get("hooks") if isinstance(group, dict) else None
            if not isinstance(entries, list):
                continue
            for entry in entries:
                command = entry.get("command") if isinstance(entry, dict) else None
                if isinstance(command, str) and f"--host {host}" in command and (
                    "host_hooks.py" in command or "host_hooks" in command
                ):
                    return True
    return False


def cursor_global_hub_hooks_configured(hooks_path: Path) -> bool:
    """Detect Hub hooks in Cursor's event-to-command hook schema."""
    if not hooks_path.is_file():
        return False
    try:
        data = json.loads(hooks_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Cannot safely inspect Cursor hooks {hooks_path}: {exc}") from exc
    if not isinstance(data, dict):
        raise RuntimeError(f"Cursor hooks must be an object: {hooks_path}")
    hooks = data.get("hooks")
    if not isinstance(hooks, dict):
        return False
    for entries in hooks.values():
        if not isinstance(entries, list):
            continue
        for entry in entries:
            command = entry.get("command") if isinstance(entry, dict) else None
            if isinstance(command, str) and "--host cursor" in command and "host_hooks" in command:
                return True
    return False


def claude_global_hub_hooks_configured(settings_path: Path) -> bool:
    """Detect global Claude hooks that duplicate the Claude plugin hooks."""
    return global_hub_hooks_configured(settings_path, "claude")


def gemini_cli_extension_installed(gemini_dir: Path) -> bool:
    """Detect the native Gemini CLI extension copied to its documented extension root."""
    manifest_path = gemini_dir / "extensions" / "local-ai-hub" / "gemini-extension.json"
    return _provider_manifest_named(manifest_path, "local-ai-hub")


def gemini_cli_extension_cache_current(gemini_dir: Path, install_dir: Path) -> tuple[bool, str]:
    """Verify on-disk Gemini cache against the selected installed generation."""
    source = install_dir / "plugins" / "gemini" / "local-ai-hub"
    target = gemini_dir / "extensions" / "local-ai-hub"
    manifest = "gemini-extension.json"
    if not _provider_manifest_named(source / manifest, "local-ai-hub"):
        return False, "installed Hub Gemini extension source is missing or invalid"
    if not _provider_manifest_named(target / manifest, "local-ai-hub"):
        return False, "Gemini extension cache is absent or unrecognized"
    source_version = _provider_manifest_version(source / manifest)
    if not source_version or source_version != _provider_manifest_version(target / manifest):
        return False, "Gemini extension version differs from the selected installation"
    try:
        same_local_source = verified_local_provider_origin(
            target / ".gemini-extension-install.json", source,
        )
    except (OSError, UnicodeError, ValueError, RecursionError):
        same_local_source = False
    if not same_local_source:
        return False, "Gemini extension has a different or unverifiable source; preserved it"
    source_capability = _provider_capability_identity(source)
    if source_capability is None or _provider_capability_identity(target) != source_capability:
        return False, "capability-generation.json or marked payload is stale or unverified"
    return True, "Gemini extension cache verified on disk; running activation not observed"


def ensure_gemini_cli_extension(
    gemini_dir: Path,
    install_dir: Path,
    *,
    interactive: bool,
    manual_actions: list[str] | None = None,
) -> bool:
    """Install the local Gemini extension only through Gemini CLI's trust flow."""
    source = install_dir / "plugins" / "gemini" / "local-ai-hub"
    manifest_path = source / "gemini-extension.json"
    if not _provider_manifest_named(manifest_path, "local-ai-hub"):
        action = f"Gemini CLI extension source is missing or invalid: {manifest_path}"
    else:
        try:
            source_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            source_version = source_manifest.get("version") if isinstance(source_manifest, dict) else None
        except (OSError, UnicodeError, json.JSONDecodeError):
            source_version = None
        if not isinstance(source_version, str) or not source_version.strip():
            action = f"Gemini CLI extension source has no valid version: {manifest_path}"
            if manual_actions is not None:
                manual_actions.append(action)
            log(f"Manual agent setup required: {action}")
            return False
        source_capability = _provider_capability_identity(source)
        if source_capability is None:
            action = f"Gemini CLI extension source capability-generation marker is missing or invalid: {source}"
            if manual_actions is not None:
                manual_actions.append(action)
            log(f"Manual agent setup required: {action}")
            return False
        installed_manifest_path = gemini_dir / "extensions" / "local-ai-hub" / "gemini-extension.json"
        try:
            installed_manifest = json.loads(installed_manifest_path.read_text(encoding="utf-8"))
            installed_version = installed_manifest.get("version") if isinstance(installed_manifest, dict) else None
        except (OSError, UnicodeError, json.JSONDecodeError):
            installed_version = None
        if gemini_cli_extension_installed(gemini_dir) and installed_version == source_version:
            cache_ok, detail = gemini_cli_extension_cache_current(gemini_dir, install_dir)
            if cache_ok:
                return True
            action = (
                f"Gemini CLI extension has the same version but is not current ({detail}); "
                "verify the selected local source, increase the source version if needed, then run "
                "`gemini extensions update local-ai-hub` through Gemini CLI's trust flow"
            )
            if manual_actions is not None:
                manual_actions.append(action)
            log(f"Manual agent setup required: {action}")
            return False
        command = shutil.which("gemini.cmd") or shutil.which("gemini")
        updating = gemini_cli_extension_installed(gemini_dir)
        install_command = (
            "gemini extensions update local-ai-hub"
            if updating else f"gemini extensions install '{source}'"
        )
        if not command:
            action = f"Update the Local AI Hub Gemini extension after installing Gemini CLI: {install_command}"
        elif not interactive:
            action = f"Install or update the Local AI Hub extension when interactive: {install_command}"
        else:
            try:
                if updating:
                    listed = subprocess.run(
                        [command, "extensions", "list"], cwd=str(source), check=False,
                        capture_output=True, text=True,
                    )
                    source_record = f"Source: {source} (Type: local)"
                    listing_output = "\n".join((listed.stdout or "", listed.stderr or ""))
                    if listed.returncode != 0 or source_record.casefold() not in listing_output.casefold():
                        action = (
                            "Gemini CLI extension has a different or unverifiable source; "
                            f"preserved it. Review/update it manually: {install_command}"
                        )
                        if manual_actions is not None:
                            manual_actions.append(action)
                        log(f"Manual agent setup required: {action}")
                        return False
                result = subprocess.run(
                    [command, "extensions", "update", "local-ai-hub"]
                    if updating else [command, "extensions", "install", str(source)],
                    cwd=str(source),
                    check=False,
                )
            except (OSError, subprocess.SubprocessError) as exc:
                result = None
                log(f"Gemini CLI extension installation could not start: {type(exc).__name__}")
            try:
                final_manifest = json.loads(installed_manifest_path.read_text(encoding="utf-8"))
                final_version = final_manifest.get("version") if isinstance(final_manifest, dict) else None
            except (OSError, UnicodeError, json.JSONDecodeError):
                final_version = None
            if result is not None and result.returncode == 0 and final_version == source_version:
                cache_ok, detail = gemini_cli_extension_cache_current(gemini_dir, install_dir)
                if not cache_ok:
                    action = f"Gemini CLI extension refresh left an unverified cache: {detail}"
                    if manual_actions is not None:
                        manual_actions.append(action)
                    log(f"Manual agent setup required: {action}")
                    return False
                verb = "updated" if updating else "installed"
                log(f"Gemini CLI Local AI Hub extension {verb} through Gemini CLI.")
                return True
            action = (
                f"Gemini CLI extension is not current; review the CLI trust prompt and run "
                f"{install_command} from its source folder"
            )
    if manual_actions is not None:
        manual_actions.append(action)
    log(f"Manual agent setup required: {action}")
    return False


def cursor_hub_plugin_installed(cursor_dir: Path) -> bool:
    """Detect Cursor's documented local plugin import path for Local AI Hub."""
    manifest_path = (
        cursor_dir / "plugins" / "local" / "local-ai-hub"
        / ".cursor-plugin" / "plugin.json"
    )
    return _provider_manifest_named(manifest_path, "local-ai-hub")


def sync_cursor_plugin_bundle(cursor_dir: Path, backup_enabled: bool, hub_dir: Path) -> bool:
    """Refresh only the verified selected local Cursor bundle, never user files."""
    source = hub_dir / "plugins" / "cursor" / "local-ai-hub"
    target = cursor_dir / "plugins" / "local" / "local-ai-hub"
    ok, detail = refresh_local_provider_bundle(
        source, target, manifest_name=".cursor-plugin/plugin.json",
        excluded=frozenset({"skills"}), allow_install=False, version_relation=_release_version_relation,
        backup_file=lambda path: backup(path, backup_enabled),
    )
    log(detail)
    return ok


def copilot_hub_plugin_enabled(copilot_dir: Path, project_root: Path | None = None) -> bool:
    """Read Copilot CLI enabledPlugins across user and repository settings scopes."""
    paths = [copilot_dir / "settings.json"]
    if project_root is not None:
        paths.extend([
            project_root / ".github" / "copilot" / "settings.json",
            project_root / ".github" / "copilot" / "settings.local.json",
            project_root / ".claude" / "settings.json",
            project_root / ".claude" / "settings.local.json",
        ])
    merged: dict[str, Any] = {}
    for settings_path in paths:
        if not settings_path.is_file():
            continue
        try:
            data = json.loads(settings_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Cannot safely inspect Copilot settings {settings_path}: {exc}") from exc
        if not isinstance(data, dict):
            raise RuntimeError(f"Copilot settings must be an object: {settings_path}")
        enabled = data.get("enabledPlugins")
        if enabled is None:
            continue
        if not isinstance(enabled, dict):
            raise RuntimeError(f"Copilot enabledPlugins must be an object: {settings_path}")
        for spec, state in enabled.items():
            if not isinstance(spec, str) or not isinstance(state, bool):
                continue
            if spec == "local-ai-hub" or spec.split("@", 1)[0] == "local-ai-hub":
                merged[spec] = state
    return any(merged.values())


def copilot_global_hub_hook_events(
    copilot_dir: Path, project_root: Path, *, exclude_paths: set[Path] | None = None,
) -> set[str]:
    """Return hook events that already call the Hub across Copilot CLI scopes."""
    paths = sorted((copilot_dir / "hooks").glob("*.json"))
    paths.extend([
        copilot_dir / "settings.json",
        project_root / ".github" / "copilot" / "settings.json",
        project_root / ".github" / "copilot" / "settings.local.json",
        project_root / ".claude" / "settings.json",
        project_root / ".claude" / "settings.local.json",
    ])
    paths.extend(sorted((project_root / ".github" / "hooks").glob("*.json")))

    def contains_hub_command(value: Any) -> bool:
        if isinstance(value, dict):
            for field in ("command", "bash", "powershell", "exec"):
                command = value.get(field)
                if isinstance(command, str) and "--host copilot" in command and "host_hooks" in command:
                    return True
            exec_value = value.get("exec")
            args = value.get("args")
            if isinstance(exec_value, str) and isinstance(args, list):
                command_line = " ".join([exec_value, *(item for item in args if isinstance(item, str))])
                if "--host copilot" in command_line and "host_hooks" in command_line:
                    return True
            return any(contains_hub_command(item) for item in value.values())
        if isinstance(value, list):
            return any(contains_hub_command(item) for item in value)
        return False

    events: set[str] = set()
    seen_paths: set[str] = set()
    excluded = {
        os.path.normcase(os.path.abspath(os.fspath(path))) for path in (exclude_paths or set())
    }
    for path in paths:
        path_key = os.path.normcase(os.path.abspath(os.fspath(path)))
        if path_key in excluded or path_key in seen_paths or not path.is_file():
            continue
        seen_paths.add(path_key)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Cannot safely inspect Copilot hooks {path}: {exc}") from exc
        if not isinstance(data, dict):
            raise RuntimeError(f"Copilot hooks must be an object: {path}")
        hooks = data.get("hooks", {})
        if not isinstance(hooks, dict):
            continue
        events.update(
            event.casefold() for event, handlers in hooks.items()
            if isinstance(event, str) and contains_hub_command(handlers)
        )
    return events


def gemini_cli_extension_active(gemini_dir: Path, project_root: Path | None = None) -> bool:
    """Check extension presence and Gemini CLI's user/workspace disabled list."""
    if not gemini_cli_extension_installed(gemini_dir):
        return False
    settings_paths = [gemini_dir / "settings.json"]
    if project_root is not None:
        project_settings = project_root / ".gemini" / "settings.json"
        if project_settings.is_file():
            settings_paths = [project_settings]
    for settings_path in settings_paths:
        if not settings_path.is_file():
            continue
        try:
            settings = json.loads(settings_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Cannot safely inspect Gemini CLI settings {settings_path}: {exc}") from exc
        if not isinstance(settings, dict):
            raise RuntimeError(f"Gemini CLI settings must be an object: {settings_path}")
        extensions = settings.get("extensions")
        disabled = extensions.get("disabled") if isinstance(extensions, dict) else None
        if isinstance(disabled, list) and "local-ai-hub" in disabled:
            return False
    return True


def antigravity_plugin_installed(gemini_dir: Path) -> bool:
    """Detect the native Antigravity plugin in its documented global plugin directory."""
    manifest_path = gemini_dir / "config" / "plugins" / "local-ai-hub" / "plugin.json"
    return _provider_manifest_named(manifest_path, "local-ai-hub")


def generate_provider_plugin_skills() -> None:
    """Build portable provider skills and align bundled versions with the Hub release."""
    from local_ai_hub.generated_assets import PORTABLE_PROVIDER_MANIFESTS as manifests
    project = tomllib.loads((SOURCE_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    version = project.get("project", {}).get("version")
    if not isinstance(version, str) or not version.strip():
        raise RuntimeError("Project version is missing from pyproject.toml")
    skills = portable_provider_skills(SOURCE_ROOT)
    for provider in manifests:
        bundle = SOURCE_ROOT / "plugins" / provider / "local-ai-hub" / "skills"
        for name, content in skills.items():
            target = bundle / name
            if target.is_file() and target.read_bytes() == content:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
    for provider, relative_manifest in manifests.items():
        manifest_path = SOURCE_ROOT / "plugins" / provider / "local-ai-hub" / relative_manifest
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Cannot safely read provider plugin manifest {manifest_path}: {exc}") from exc
        if not isinstance(manifest, dict) or manifest.get("name") != "local-ai-hub":
            raise RuntimeError(f"Provider plugin manifest is not a Local AI Hub manifest: {manifest_path}")
        if manifest.get("version") == version:
            continue
        manifest["version"] = version
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    write_provider_capability_manifests(SOURCE_ROOT)
    log(f"Generated shared provider plugin skills and synchronized manifest versions to {version}.")


def _verified_install_defaults(root: Path, *, expected: bytes | None = None) -> bytes:
    """Bind the two runtime inputs before setup can start or replace a service."""
    canonical = root / "defaults.toml"
    packaged = root / "src" / "local_ai_hub" / "defaults.toml"
    if any(path.is_symlink() or not path.is_file() for path in (canonical, packaged)):
        raise ValueError("Installation requires both ordinary defaults.toml files")
    content = canonical.read_bytes()
    if content != packaged.read_bytes():
        raise ValueError("Root and packaged defaults.toml differ. Use a consistent installation source.")
    if expected is not None and content != expected:
        raise ValueError("Installed defaults.toml changed after setup preflight")
    return content


def sync_packaged_defaults(root: Path | None = None) -> bool:
    """Copy canonical repository defaults into the selected package tree."""
    package_root = (root or SOURCE_ROOT).resolve()
    repository_defaults = SOURCE_ROOT / "defaults.toml"
    packaged_defaults = package_root / "src" / "local_ai_hub" / "defaults.toml"
    if repository_defaults.is_symlink() or packaged_defaults.is_symlink():
        raise RuntimeError("Refusing to synchronize defaults through a symbolic link")
    try:
        content = repository_defaults.read_bytes()
        tomllib.loads(content.decode("utf-8"))
    except (OSError, UnicodeError, tomllib.TOMLDecodeError) as exc:
        raise RuntimeError(f"Cannot safely read canonical repository defaults: {exc}") from exc
    if not packaged_defaults.parent.is_dir():
        raise RuntimeError(f"Packaged defaults directory is unavailable: {packaged_defaults.parent}")
    try:
        if packaged_defaults.read_bytes() == content:
            return False
    except FileNotFoundError:
        pass
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=packaged_defaults.parent, prefix=".defaults.", suffix=".tmp", delete=False,
        ) as temporary:
            temporary_path = Path(temporary.name)
            temporary.write(content)
            temporary.flush()
            os.fsync(temporary.fileno())
        os.replace(temporary_path, packaged_defaults)
        log(f"Packaged defaults synchronized from repository source: {packaged_defaults}")
        return True
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()


def sync_generated_prompt_policies(root: Path | None = None) -> None:
    """Refresh concise operator references without embedding runtime policies."""
    source_root = root or SOURCE_ROOT
    generated = generate_operator_prompt_guidance()
    begin, end = OPERATOR_PROMPT_BEGIN, OPERATOR_PROMPT_END
    for name in ("INSTALL_PROMPT.md", "UPDATE_PROMPT.md"):
        path = source_root / "docs" / name
        try:
            original = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            raise RuntimeError(f"Cannot safely read generated policy prompt {path}: {exc}") from exc
        if GLOBAL_POLICY_BEGIN in original or TOKEN_ECONOMY_POLICY_BEGIN in original:
            raise RuntimeError(f"Full runtime policies must not be embedded in operator prompt {path}")
        start = original.find(begin)
        finish = original.find(end, start + len(begin)) if start >= 0 else -1
        if original.count(begin) != 1 or original.count(end) != 1 or finish < 0:
            raise RuntimeError(f"Operator reference markers are missing, duplicated, or out of order in {path}")
        updated = original[:start] + generated + original[finish + len(end):]
        if updated != original:
            path.write_text(updated, encoding="utf-8")
            log(f"Synchronized operator reference block: {path}")


def sync_antigravity_plugin_bundle(
    gemini_dir: Path,
    backup_enabled: bool,
    hub_dir: Path,
    *,
    allow_install: bool = True,
) -> bool:
    """Publish a verified local Antigravity bundle with exact prior ownership."""
    source = hub_dir / "plugins" / "antigravity" / "local-ai-hub"
    target = gemini_dir / "config" / "plugins" / "local-ai-hub"

    def rewrite(name: str, content: bytes) -> bytes:
        if name != "mcp_config.json":
            return content
        plugin_config = json.loads(content)
        servers = plugin_config.get("mcpServers") if isinstance(plugin_config, dict) else None
        entry = servers.get("local-ai") if isinstance(servers, dict) else None
        if not isinstance(entry, dict) or set(servers) != {"local-ai"}:
            raise ValueError("unrecognized canonical Antigravity MCP manifest")
        env = entry.get("env")
        if not isinstance(env, dict):
            raise ValueError("canonical Antigravity MCP manifest lacks environment")
        env["LOCAL_AI_HUB_DIR"] = str(hub_dir.resolve())
        return (json.dumps(plugin_config, ensure_ascii=False, indent=2) + "\n").encode("utf-8")

    ok, detail = refresh_local_provider_bundle(
        source, target, manifest_name="plugin.json",
        excluded=frozenset({"skills", "rules"}), allow_install=allow_install,
        version_relation=_release_version_relation, rewrite=rewrite,
        backup_file=lambda path: backup(path, backup_enabled),
    )
    log(detail)
    return ok


def sync_antigravity_mcp_schemas(schemas_dir: Path, target_dir: Path, backup_enabled: bool) -> None:
    """Install compact Antigravity call schemas without Hub-only metadata extensions."""
    if not schemas_dir.is_dir():
        return
    target_dir.mkdir(parents=True, exist_ok=True)
    for schema_path in sorted(schemas_dir.glob("*.json")):
        try:
            schema = json.loads(schema_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Cannot safely read generated MCP schema {schema_path}: {exc}") from exc
        if not isinstance(schema, dict):
            raise RuntimeError(f"Generated MCP schema must be an object: {schema_path}")
        schema.pop("x-operation-contract", None)
        content = json.dumps(schema, ensure_ascii=False, indent=2) + "\n"
        target_path = target_dir / schema_path.name
        if target_path.is_symlink():
            log(f"WARNING: preserving linked Antigravity MCP schema: {target_path}")
            continue
        if target_path.is_file() and target_path.read_text(encoding="utf-8") == content:
            continue
        backup(target_path, backup_enabled)
        target_path.write_text(content, encoding="utf-8")


def _remove_duplicate_antigravity_hooks(path: Path, install_dir: Path, backup_enabled: bool) -> bool:
    """Retire only the exact prior setup-created Antigravity hook key."""
    ok, detail = retire_owned_json_key(
        install_dir, path, container="", key="local-ai-hub",
        backup_file=lambda candidate: backup(candidate, backup_enabled),
    )
    log(detail)
    return ok


def _provider_manifest_named(manifest_path: Path, expected_name: str) -> bool:
    if not manifest_path.is_file():
        return False
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Cannot safely inspect provider manifest {manifest_path}: {exc}") from exc
    if not isinstance(data, dict):
        raise RuntimeError(f"Provider manifest must be an object: {manifest_path}")
    return data.get("name") == expected_name


def _provider_manifest_version(manifest_path: Path) -> str | None:
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None
    version = data.get("version") if isinstance(data, dict) else None
    return version.strip() if isinstance(version, str) and version.strip() else None


def _provider_capability_identity(plugin_root: Path) -> tuple[str, str] | None:
    from tools.verify_agent_handshake import verified_plugin_generation

    marker, _ = verified_plugin_generation(plugin_root)
    return ((marker["capability_generation"], marker["content_id"])
            if marker is not None else None)


def _plugin_source_identity_summary(plugin_root: Path) -> str | None:
    manifest = plugin_root / "plugin.json"
    version = _provider_manifest_version(manifest)
    identity = _provider_capability_identity(plugin_root)
    if version is None or identity is None:
        return None
    return f"expected Hub source version {version}, capability generation {identity[0]}"



def _release_version_relation(installed: str | None, source: str | None) -> int | None:
    """Compare stable numeric Hub versions; unknown formats never authorize replacement."""
    if installed is None or source is None:
        return None
    pattern = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
    installed_match = pattern.fullmatch(installed)
    source_match = pattern.fullmatch(source)
    if installed_match is None or source_match is None:
        return None
    left = tuple(int(part) for part in installed_match.groups())
    right = tuple(int(part) for part in source_match.groups())
    return (left > right) - (left < right)


def retire_owned_noop_tool_hooks(
    path: Path, install_dir: Path, hub_python: Path, backup_enabled: bool, *, host: str,
) -> int:
    """Remove only exact, unchanged Hub registrations for retired no-op hooks."""
    if _ACTIVE_INSTALL_ROOT is None or not path.is_file():
        return 0
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return 0
    hooks = data.get("hooks") if isinstance(data, dict) else None
    if not isinstance(hooks, dict):
        return 0
    script = (install_dir / "src" / "local_ai_hub" / "repo_plan" / "host_hooks.py").resolve()
    command = f'"{hub_python.resolve()}" "{script}" --host {host}'
    matchers = ({"PreToolUse": "Bash|PowerShell|Read", "PermissionRequest": "Bash|PowerShell|Read",
                 "PostToolUse": "Edit|Write"} if host == "claude" else
                {"PreToolUse": "exec", "PostToolUse": "^(edit|write|apply_patch)$"} if host == "devin" else {})
    # A newly created settings file may be owned as a whole rather than
    # as individual keys. Accept either recorded, unchanged ownership form.
    whole_file_owned = False
    try:
        assert_external_file_writable(_ACTIVE_INSTALL_ROOT, path, path.read_bytes())
        whole_file_owned = True
    except (OSError, ValueError):
        pass
    changes = []
    for event, matcher in matchers.items():
        current = hooks.get(event)
        cmd = command if host == "claude" else command + f" --event {event}"
        entry = {"matcher": matcher, "hooks": [{"type": "command", "command": cmd, "timeout": 5}]}
        if not isinstance(current, list) or entry not in current:
            continue
        try:
            assert_external_json_key_writable(
                _ACTIVE_INSTALL_ROOT, path, container="hooks", key=event, current_value=current,
            )
            key_owned = True
        except ValueError:
            key_owned = False
            if not whole_file_owned:
                continue
        updated = [item for item in current if item != entry]
        changes.append((event, current, updated, key_owned))
        hooks[event] = updated
    if not changes:
        return 0
    backup(path, backup_enabled)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for event, current, updated, key_owned in changes:
        if key_owned:
            record_external_json_key(
                _ACTIVE_INSTALL_ROOT, path, container="hooks", key=event,
                preimage=current, postimage=updated,
            )
    if whole_file_owned:
        record_external_file(_ACTIVE_INSTALL_ROOT, path, path.read_bytes())
    return len(changes)


def sync_claude_pre_tool_hook(
    path: Path,
    install_dir: Path,
    hub_python: Path,
    backup_enabled: bool,
) -> bool:
    """Install Claude's token-policy hook without deciding ordinary tool permissions."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path_existed = path.exists()
    data: dict[str, Any] = {}
    if path_existed:
        try:
            parsed = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Cannot parse Claude settings {path}: {exc}") from exc
        if not isinstance(parsed, dict):
            raise RuntimeError(f"Claude settings must be a JSON object: {path}")
        data = parsed
    hooks_existed = "hooks" in data
    hooks = data.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        log(f"Claude hooks preserved because 'hooks' is not an object: {path}")
        return False
    hook_script = install_dir / "src" / "local_ai_hub" / "repo_plan" / "host_hooks.py"
    if not hook_script.is_file():
        log(f"Claude PreToolUse hook source is unavailable: {hook_script}")
        return False
    command = f'"{hub_python.resolve()}" "{hook_script.resolve()}" --host claude'
    entry = {"matcher": "Bash|PowerShell|Read", "hooks": [{"type": "command", "command": command, "timeout": 5}]}
    current = hooks.get("PreToolUse")
    if isinstance(current, list) and entry in current:
        return True
    if current is not None and not isinstance(current, list):
        log(f"Claude PreToolUse hooks preserved because the value is not a list: {path}")
        return False
    if isinstance(current, list) and _ACTIVE_INSTALL_ROOT is not None:
        try:
            assert_external_json_key_writable(
                _ACTIVE_INSTALL_ROOT, path, container="hooks", key="PreToolUse", current_value=current,
            )
        except ValueError:
            log(f"Claude PreToolUse hooks preserved because the existing list is not Hub-owned: {path}")
            return False
    preimage = json.loads(json.dumps(current)) if isinstance(current, list) else None
    hooks["PreToolUse"] = [*(current or []), entry]
    backup(path, backup_enabled)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if _ACTIVE_INSTALL_ROOT is not None:
        if path_existed:
            record_external_json_key(
                _ACTIVE_INSTALL_ROOT, path, container="hooks", key="PreToolUse",
                preimage=preimage, postimage=hooks["PreToolUse"],
            )
            if not hooks_existed:
                record_external_json_container(
                    _ACTIVE_INSTALL_ROOT, path, container_path="hooks", container_type="object",
                )
        else:
            record_external_file(_ACTIVE_INSTALL_ROOT, path, path.read_bytes())
    log(f"Claude PreToolUse hook configured: {path}")
    return True


def sync_claude_permission_request_hook(
    path: Path,
    install_dir: Path,
    hub_python: Path,
    backup_enabled: bool,
) -> bool:
    """Install Claude's deny-only permission guard; never grant a request."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path_existed = path.exists()
    data: dict[str, Any] = {}
    if path_existed:
        try:
            parsed = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Cannot parse Claude settings {path}: {exc}") from exc
        if not isinstance(parsed, dict):
            raise RuntimeError(f"Claude settings must be a JSON object: {path}")
        data = parsed
    hooks_existed = "hooks" in data
    hooks = data.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        log(f"Claude hooks preserved because 'hooks' is not an object: {path}")
        return False
    hook_script = install_dir / "src" / "local_ai_hub" / "repo_plan" / "host_hooks.py"
    if not hook_script.is_file():
        log(f"Claude PermissionRequest hook source is unavailable: {hook_script}")
        return False
    command = f'"{hub_python.resolve()}" "{hook_script.resolve()}" --host claude'
    entry = {"matcher": "Bash|PowerShell|Read", "hooks": [{"type": "command", "command": command, "timeout": 5}]}
    current = hooks.get("PermissionRequest")
    if isinstance(current, list) and entry in current:
        return True
    if current is not None and not isinstance(current, list):
        log(f"Claude PermissionRequest hooks preserved because the value is not a list: {path}")
        return False
    if isinstance(current, list) and _ACTIVE_INSTALL_ROOT is not None:
        try:
            assert_external_json_key_writable(
                _ACTIVE_INSTALL_ROOT, path, container="hooks", key="PermissionRequest", current_value=current,
            )
        except ValueError:
            log(f"Claude PermissionRequest hooks preserved because the existing list is not Hub-owned: {path}")
            return False
    preimage = json.loads(json.dumps(current)) if isinstance(current, list) else None
    hooks["PermissionRequest"] = [*(current or []), entry]
    backup(path, backup_enabled)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if _ACTIVE_INSTALL_ROOT is not None:
        if path_existed:
            record_external_json_key(
                _ACTIVE_INSTALL_ROOT, path, container="hooks", key="PermissionRequest",
                preimage=preimage, postimage=hooks["PermissionRequest"],
            )
            if not hooks_existed:
                record_external_json_container(
                    _ACTIVE_INSTALL_ROOT, path, container_path="hooks", container_type="object",
                )
        else:
            record_external_file(_ACTIVE_INSTALL_ROOT, path, path.read_bytes())
    log(f"Claude PermissionRequest hook configured: {path}")
    return True


def sync_claude_post_tool_hook(
    path: Path,
    install_dir: Path,
    hub_python: Path,
    backup_enabled: bool,
) -> bool:
    """Install Claude's post-edit static-check hook without changing permissions."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path_existed = path.exists()
    data: dict[str, Any] = {}
    if path_existed:
        try:
            parsed = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Cannot parse Claude settings {path}: {exc}") from exc
        if not isinstance(parsed, dict):
            raise RuntimeError(f"Claude settings must be a JSON object: {path}")
        data = parsed
    hooks_existed = "hooks" in data
    hooks = data.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        log(f"Claude hooks preserved because 'hooks' is not an object: {path}")
        return False
    hook_script = install_dir / "src" / "local_ai_hub" / "repo_plan" / "host_hooks.py"
    if not hook_script.is_file():
        log(f"Claude PostToolUse hook source is unavailable: {hook_script}")
        return False
    command = f'"{hub_python.resolve()}" "{hook_script.resolve()}" --host claude'
    entry = {"matcher": "Edit|Write", "hooks": [{"type": "command", "command": command, "timeout": 5}]}
    current = hooks.get("PostToolUse")
    if isinstance(current, list) and entry in current:
        return True
    if current is not None and not isinstance(current, list):
        log(f"Claude PostToolUse hooks preserved because the value is not a list: {path}")
        return False
    if isinstance(current, list) and _ACTIVE_INSTALL_ROOT is not None:
        try:
            assert_external_json_key_writable(
                _ACTIVE_INSTALL_ROOT, path, container="hooks", key="PostToolUse", current_value=current,
            )
        except ValueError:
            log(f"Claude PostToolUse hooks preserved because the existing list is not Hub-owned: {path}")
            return False
    preimage = json.loads(json.dumps(current)) if isinstance(current, list) else None
    hooks["PostToolUse"] = [*(current or []), entry]
    backup(path, backup_enabled)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if _ACTIVE_INSTALL_ROOT is not None:
        if path_existed:
            record_external_json_key(
                _ACTIVE_INSTALL_ROOT, path, container="hooks", key="PostToolUse",
                preimage=preimage, postimage=hooks["PostToolUse"],
            )
            if not hooks_existed:
                record_external_json_container(
                    _ACTIVE_INSTALL_ROOT, path, container_path="hooks", container_type="object",
                )
        else:
            record_external_file(_ACTIVE_INSTALL_ROOT, path, path.read_bytes())
    log(f"Claude PostToolUse hook configured: {path}")
    return True


def sync_gemini_cli_hooks(
    path: Path,
    install_dir: Path,
    hub_python: Path,
    backup_enabled: bool,
) -> bool:
    """Install only the meaningful Gemini CLI SessionStart callback."""
    retired, detail = migrate_retired_provider_hooks(
        "gemini", path, install_dir, hub_python, backup_file=lambda candidate: backup(candidate, backup_enabled),
    )
    if not retired:
        log(detail)
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path_existed = path.exists()
    data: dict[str, Any] = {}
    if path_existed:
        try:
            parsed = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Cannot parse Gemini CLI settings {path}: {exc}") from exc
        if not isinstance(parsed, dict):
            raise RuntimeError(f"Gemini CLI settings must be a JSON object: {path}")
        data = parsed

    hooks_existed = "hooks" in data
    hooks = data.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        log(f"Gemini CLI hooks preserved because 'hooks' is not an object: {path}")
        return False
    hook_script = install_dir / "src" / "local_ai_hub" / "repo_plan" / "host_hooks.py"
    if not hook_script.is_file():
        log(f"Gemini CLI hook source is unavailable: {hook_script}")
        return False
    command = f'"{hub_python.resolve()}" "{hook_script.resolve()}" --host gemini_cli'
    specs = {
        "SessionStart": {"hooks": [{"name": "local-ai-hub-session-start", "type": "command", "command": command, "timeout": 5000}]},
    }
    changes: dict[str, tuple[list[Any] | None, list[Any]]] = {}
    for event, entry in specs.items():
        current = hooks.get(event)
        if isinstance(current, list) and entry in current:
            continue
        if current is not None and not isinstance(current, list):
            log(f"Gemini CLI {event} hooks preserved because the value is not a list: {path}")
            return False
        if isinstance(current, list) and _ACTIVE_INSTALL_ROOT is not None:
            try:
                assert_external_json_key_writable(
                    _ACTIVE_INSTALL_ROOT, path, container="hooks", key=event, current_value=current,
                )
            except ValueError:
                log(f"Gemini CLI {event} hooks preserved because the existing list is not Hub-owned: {path}")
                return False
        preimage = json.loads(json.dumps(current)) if isinstance(current, list) else None
        changes[event] = (preimage, [*(current or []), entry])
    if not changes:
        return True

    for event, (_preimage, postimage) in changes.items():
        hooks[event] = postimage
    backup(path, backup_enabled)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if _ACTIVE_INSTALL_ROOT is not None:
        if path_existed:
            for event, (preimage, postimage) in changes.items():
                record_external_json_key(
                    _ACTIVE_INSTALL_ROOT, path, container="hooks", key=event,
                    preimage=preimage, postimage=postimage,
                )
            if not hooks_existed:
                record_external_json_container(
                    _ACTIVE_INSTALL_ROOT, path, container_path="hooks", container_type="object",
                )
        else:
            record_external_file(_ACTIVE_INSTALL_ROOT, path, path.read_bytes())
    log(f"Gemini CLI hooks configured: {path}")
    return True



def sync_windsurf_policy_hooks(
    path: Path,
    install_dir: Path,
    hub_python: Path,
    backup_enabled: bool,
) -> bool:
    """Install reversible Windsurf policy pre-hooks."""
    hook_script = install_dir / "src" / "local_ai_hub" / "windsurf_hook.py"
    if not hook_script.is_file():
        log(f"Windsurf hook source is unavailable: {hook_script}")
        return False
    command = f'"{hub_python.resolve()}" "{hook_script.resolve()}"'
    specs = {
        "pre_run_command": {"command": command, "show_output": True},
        "pre_read_code": {"command": command, "show_output": True},
        "pre_mcp_tool_use": {"command": command, "show_output": True},
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    existed = path.exists()
    data: dict[str, Any] = {}
    if existed:
        try:
            parsed = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            log(f"Windsurf hooks preserved because the file is invalid: {path} ({exc})")
            return False
        if not isinstance(parsed, dict):
            log(f"Windsurf hooks preserved because the root is not an object: {path}")
            return False
        data = parsed
    hooks_existed = "hooks" in data
    hooks = data.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        log(f"Windsurf hooks preserved because 'hooks' is not an object: {path}")
        return False

    changes: dict[str, tuple[list[Any] | None, list[Any]]] = {}
    for event, entry in specs.items():
        current = hooks.get(event)
        if isinstance(current, list) and entry in current:
            continue
        if current is not None and not isinstance(current, list):
            log(f"Windsurf {event} hooks preserved because the value is not a list: {path}")
            return False
        if isinstance(current, list) and _ACTIVE_INSTALL_ROOT is not None:
            try:
                assert_external_json_key_writable(
                    _ACTIVE_INSTALL_ROOT, path, container="hooks", key=event, current_value=current,
                )
            except ValueError:
                log(f"Windsurf {event} hooks preserved because the existing list is not Hub-owned: {path}")
                return False
        preimage = json.loads(json.dumps(current)) if isinstance(current, list) else None
        changes[event] = (preimage, [*(current or []), entry])
    if not changes:
        return True

    for event, (_preimage, postimage) in changes.items():
        hooks[event] = postimage
    backup(path, backup_enabled)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if _ACTIVE_INSTALL_ROOT is not None:
        if existed:
            for event, (preimage, postimage) in changes.items():
                record_external_json_key(
                    _ACTIVE_INSTALL_ROOT, path, container="hooks", key=event,
                    preimage=preimage, postimage=postimage,
                )
            if not hooks_existed:
                record_external_json_container(
                    _ACTIVE_INSTALL_ROOT, path, container_path="hooks", container_type="object",
                )
        else:
            record_external_file(_ACTIVE_INSTALL_ROOT, path, path.read_bytes())
    log(f"Windsurf policy hooks configured: {path}")
    return True



def devin_config_dir() -> Path:
    """Return Devin's documented user configuration directory."""
    appdata = os.environ.get("APPDATA")
    if os.name == "nt" and appdata:
        return Path(appdata) / "devin"
    return Path.home() / ".config" / "devin"


def devin_mcp_config_path() -> Path:
    return devin_config_dir() / "mcp_config.json"


def _sync_devin_tool_hook(
    path: Path,
    install_dir: Path,
    hub_python: Path,
    backup_enabled: bool,
    *,
    event: str,
    matcher: str,
) -> bool:
    """Merge a managed Devin tool hook without replacing user configuration."""
    hook_script = install_dir / "src" / "local_ai_hub" / "repo_plan" / "host_hooks.py"
    if not hook_script.is_file():
        log(f"Devin hook source is unavailable: {hook_script}")
        return False
    entry = {
        "matcher": matcher,
        "hooks": [{
            "type": "command",
            "command": f'"{hub_python.resolve()}" "{hook_script.resolve()}" --host devin --event {event}',
            "timeout": 5,
        }],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    existed = path.exists()
    data: dict[str, Any] = {}
    if existed:
        try:
            parsed = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            log(f"Devin hooks preserved because the config is invalid: {path} ({exc})")
            return False
        if not isinstance(parsed, dict):
            log(f"Devin hooks preserved because the config root is not an object: {path}")
            return False
        data = parsed
    hooks_existed = "hooks" in data
    hooks = data.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        log(f"Devin hooks preserved because 'hooks' is not an object: {path}")
        return False
    current = hooks.get(event)
    if isinstance(current, list) and entry in current:
        return True
    if current is not None and not isinstance(current, list):
        log(f"Devin {event} hooks preserved because the value is not a list: {path}")
        return False
    if current is not None and _ACTIVE_INSTALL_ROOT is not None:
        try:
            assert_external_json_key_writable(
                _ACTIVE_INSTALL_ROOT, path, container="hooks", key=event, current_value=current,
            )
        except ValueError:
            log(f"Devin {event} hooks preserved because the existing list is not Hub-owned: {path}")
            return False
    preimage = json.loads(json.dumps(current)) if current is not None else None
    hooks[event] = [*(current or []), entry]
    backup(path, backup_enabled)
    serialized = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    path.write_text(serialized, encoding="utf-8")
    if _ACTIVE_INSTALL_ROOT is not None:
        if existed:
            record_external_json_key(
                _ACTIVE_INSTALL_ROOT, path, container="hooks", key=event,
                preimage=preimage, postimage=hooks[event],
            )
            if not hooks_existed:
                record_external_json_container(
                    _ACTIVE_INSTALL_ROOT, path, container_path="hooks", container_type="object",
                )
        else:
            record_external_file(_ACTIVE_INSTALL_ROOT, path, path.read_bytes())
    log(f"Devin {event} hook configured: {path}")
    return True


def sync_devin_pre_tool_hook(
    path: Path,
    install_dir: Path,
    hub_python: Path,
    backup_enabled: bool,
) -> bool:
    """Install Devin's native PreToolUse hook without changing host approvals."""
    return _sync_devin_tool_hook(
        path, install_dir, hub_python, backup_enabled, event="PreToolUse", matcher="exec",
    )


def sync_devin_post_tool_hook(
    path: Path,
    install_dir: Path,
    hub_python: Path,
    backup_enabled: bool,
) -> bool:
    """Install Devin's non-blocking static check after file editing tools."""
    return _sync_devin_tool_hook(
        path, install_dir, hub_python, backup_enabled,
        event="PostToolUse", matcher="^(edit|write|apply_patch)$",
    )


def _configure_gemini_instance_impl(
    gemini_dir: Path,
    install_dir: Path,
    hub_python: Path,
    serena: Path | None,
    cfg: dict[str, Any],
    backup_enabled: bool,
    include_companion: bool,
    *,
    project_root: Path | None = None,
    agent_components: dict[str, Any] | None = None,
    manual_actions: list[str] | None = None,
    interactive: bool = False,
) -> bool:
    """Configure a single .gemini root and return verified Antigravity cache truth."""
    gemini_dir.mkdir(parents=True, exist_ok=True)
    gemini_cache_verified: bool | None = None
    if (
        Path(gemini_dir).resolve() == (Path.home() / ".gemini").resolve()
        and _agent_component_enabled(agent_components, "gemini", "mcp")
    ):
        gemini_cache_verified = ensure_gemini_cli_extension(
            gemini_dir, install_dir, interactive=interactive, manual_actions=manual_actions,
        )
    gemini_extension_enabled = gemini_cli_extension_active(gemini_dir, project_root)
    if gemini_extension_enabled and gemini_cache_verified is None:
        gemini_cache_verified, _detail = gemini_cli_extension_cache_current(gemini_dir, install_dir)
    if gemini_extension_enabled and not gemini_cache_verified:
        action = "Gemini CLI extension enabled but its selected generation is unverified; existing standalone MCP and hook entries preserved, no duplicate added"
        if manual_actions is not None:
            manual_actions.append(action)
        log(f"Manual agent setup required: {action}")
    antigravity_plugin_present = antigravity_plugin_installed(gemini_dir)
    antigravity_plugin_selected = _agent_component_enabled(agent_components, "antigravity", "plugin")
    antigravity_plugin_route_selected = (
        antigravity_plugin_selected
        and _agent_component_enabled(agent_components, "antigravity", "mcp", default=True)
        and _agent_hooks_enabled(agent_components, "antigravity", default=True)
    )
    antigravity_cache_verified = False
    if antigravity_plugin_present and antigravity_plugin_selected:
        antigravity_cache_verified = sync_antigravity_plugin_bundle(gemini_dir, backup_enabled, install_dir)
    elif not antigravity_plugin_present and antigravity_plugin_route_selected:
        antigravity_cache_verified = sync_antigravity_plugin_bundle(gemini_dir, backup_enabled, install_dir)
        antigravity_plugin_present = antigravity_plugin_installed(gemini_dir)
    if (antigravity_plugin_present or antigravity_plugin_route_selected) and not antigravity_cache_verified:
        action = f"Antigravity local plugin generation unverified; existing standalone Hub MCP/hooks retained: {gemini_dir / 'config' / 'plugins' / 'local-ai-hub'}"
        if manual_actions is not None:
            manual_actions.append(action)
        log(f"Manual agent setup required: {action}")
    if (
        _agent_component_enabled(agent_components, "gemini", "skills")
        or _agent_component_enabled(agent_components, "antigravity", "skills", default=False)
    ):
        install_agent_skills(install_dir, gemini_dir / "skills", include_companion=include_companion)
        install_agent_skills(
            install_dir,
            gemini_dir / "config" / "skills",
            include_companion=include_companion,
        )
        normalize_gemini_skill_registry(
            gemini_dir / "config" / "skills.json", gemini_dir.parent, backup_enabled,
        )

    if include_companion and (
        _agent_component_enabled(agent_components, "gemini", "skills")
        or _agent_component_enabled(agent_components, "antigravity", "skills", default=False)
    ):
        try:
            install_superpowers_skills(gemini_dir / "skills", install_dir / ".local-ai-hub-superpowers" / ".local-ai-hub-skill-ownership.json")
        except (OSError, TimeoutError, ValueError, urllib.error.URLError) as exc:
            log(f"ERROR: Antigravity Superpowers installation failed: {exc}")
            raise RuntimeError(f"Antigravity Superpowers installation failed: {exc}") from exc

    if (
        cfg.get("tool_policy", {}).get("install_global_instructions", True)
        and (
            _agent_component_enabled(agent_components, "gemini", "instructions")
            or _agent_component_enabled(agent_components, "antigravity", "instructions", default=False)
        )
    ):
        doc = gemini_dir / "GEMINI.md"
        try:
            _remove_owned_text_block(doc, ANTIGRAVITY_POLICY_BEGIN, ANTIGRAVITY_POLICY_END)
            merge_global_policy(doc, backup_enabled, cfg=cfg)
            merge_token_economy_policy(doc, backup_enabled, cfg=cfg)
        except ValueError as exc:
            owners = [
                label for provider, label in (("gemini", "Gemini"), ("antigravity", "Antigravity"))
                if _agent_component_enabled(agent_components, provider, "instructions", default=False)
            ]
            owner_label = " and ".join(owners) or "Gemini/Antigravity"
            action = f"{owner_label} instructions preserved: {doc} ({exc})"
            if manual_actions is not None:
                manual_actions.append(action)
            log(f"Manual agent setup required: {action}")
        if bool(cfg.get("setup", {}).get("install_antigravity_style_policy", False)):
            for policy_path in (gemini_dir / "AGENTS.md", (project_root or Path.cwd()) / "AGENTS.md"):
                try:
                    merge_antigravity_skill_policy(policy_path, backup_enabled)
                except ValueError as exc:
                    action = f"Antigravity style policy preserved: {policy_path} ({exc})"
                    if manual_actions is not None:
                        manual_actions.append(action)
                    log(f"Manual agent setup required: {action}")

    if _agent_component_enabled(agent_components, "gemini", "mcp"):
        gemini_settings = gemini_dir / "settings.json"
        if gemini_extension_enabled:
            if gemini_cache_verified and global_hub_mcp_configured(gemini_settings):
                if not remove_managed_gemini_mcp_route(gemini_settings, install_dir, backup_enabled):
                    action = f"Gemini CLI extension and standalone MCP both configured in {gemini_settings}; review the unowned route manually"
                    if manual_actions is not None:
                        manual_actions.append(action)
                    log(f"Manual agent setup required: {action}")
        else:
            json_mcp_merge(
                gemini_settings,
                build_mcp_entries(install_dir, hub_python, serena, "gemini", cfg),
                backup_enabled,
            )
    if _agent_component_enabled(agent_components, "antigravity", "mcp", default=True):
        antigravity_mcp = gemini_dir / "config" / "mcp_config.json"
        if antigravity_plugin_present:
            removed_duplicate = False
            if antigravity_cache_verified:
                removed_duplicate, _detail = retire_owned_json_standalone(
                    install_dir, antigravity_mcp, backup_file=lambda path: backup(path, backup_enabled),
                )
            if not removed_duplicate and global_hub_mcp_configured(antigravity_mcp):
                action = f"Antigravity plugin and standalone MCP both configured in {antigravity_mcp}; remove one route"
                if manual_actions is not None:
                    manual_actions.append(action)
                log(f"Manual agent setup required: {action}")
        else:
            sync_antigravity_mcp_config(
                antigravity_mcp, install_dir, hub_python, serena, cfg, backup_enabled,
            )
        sync_antigravity_config_json(
            gemini_dir / "config" / "config.json",
            backup_enabled,
        )

    if _agent_hooks_enabled(agent_components, "gemini"):
        gemini_settings = gemini_dir / "settings.json"
        if gemini_extension_enabled:
            hooks_ok, detail = migrate_retired_provider_hooks(
                "gemini", gemini_settings, install_dir, hub_python,
                include_gemini_startup=bool(gemini_cache_verified),
                backup_file=lambda candidate: backup(candidate, backup_enabled),
            )
            if not hooks_ok:
                action = f"Gemini CLI standalone hooks require review in {gemini_settings}: {detail}"
                if manual_actions is not None:
                    manual_actions.append(action)
                log(f"Manual agent setup required: {action}")
        elif not sync_gemini_cli_hooks(gemini_settings, install_dir, hub_python, backup_enabled):
            action = f"Merge Gemini CLI lifecycle hooks manually in {gemini_settings}"
            if manual_actions is not None:
                manual_actions.append(action)
            log(f"Manual agent setup required: {action}")
    return antigravity_cache_verified


def configure_gemini_instance(
    gemini_dir: Path,
    install_dir: Path,
    hub_python: Path,
    serena: Path | None,
    cfg: dict[str, Any],
    backup_enabled: bool,
    include_companion: bool,
    *,
    project_root: Path | None = None,
    agent_components: dict[str, Any] | None = None,
    manual_actions: list[str] | None = None,
    interactive: bool = False,
) -> None:
    global _ACTIVE_INSTALL_ROOT
    previous_root = _ACTIVE_INSTALL_ROOT
    candidate_root = Path(install_dir)
    if previous_root is None and candidate_root.is_dir():
        _ACTIVE_INSTALL_ROOT = candidate_root
        write_install_manifest(candidate_root)
    try:
        antigravity_cache_verified = _configure_gemini_instance_impl(
            gemini_dir, install_dir, hub_python, serena, cfg, backup_enabled, include_companion,
            project_root=project_root, agent_components=agent_components,
            manual_actions=manual_actions, interactive=interactive,
        )
    finally:
        _ACTIVE_INSTALL_ROOT = previous_root
    antigravity_hooks = gemini_dir / "config" / "hooks.json"
    if _agent_hooks_enabled(agent_components, "antigravity", default=True):
        if antigravity_plugin_installed(gemini_dir):
            try:
                hook_data = json.loads(antigravity_hooks.read_text(encoding="utf-8")) if antigravity_hooks.is_file() else {}
            except (OSError, UnicodeError, json.JSONDecodeError) as exc:
                raise RuntimeError(f"Cannot safely inspect Antigravity hooks {antigravity_hooks}: {exc}") from exc
            removed_duplicate = (antigravity_cache_verified
                                 and _remove_duplicate_antigravity_hooks(antigravity_hooks, install_dir, backup_enabled))
            if not removed_duplicate and isinstance(hook_data, dict) and "local-ai-hub" in hook_data:
                action = f"Antigravity plugin and global Hub hooks both configured in {antigravity_hooks}; remove one route"
                if manual_actions is not None:
                    manual_actions.append(action)
                log(f"Manual agent setup required: {action}")
        else:
            sync_antigravity_hooks_json(antigravity_hooks, install_dir, hub_python, backup_enabled)

    antigravity_mcp = gemini_dir / "antigravity" / "mcp" / "local-ai"
    if _agent_component_enabled(agent_components, "antigravity", "mcp", default=True) and not antigravity_plugin_installed(gemini_dir) and (
        antigravity_mcp.exists() or (gemini_dir / "antigravity").exists()
    ):
        antigravity_mcp.mkdir(parents=True, exist_ok=True)
        schemas_dir = install_dir / "generated" / "schemas"
        sync_antigravity_mcp_schemas(schemas_dir, antigravity_mcp, backup_enabled)
        instructions_src = install_dir / "generated" / "instructions.md"
        if instructions_src.exists():
            shutil.copy2(instructions_src, antigravity_mcp / "instructions.md")


def vscode_mcp_merge(path: Path, servers: dict[str, dict[str, Any]], backup_enabled: bool) -> None:
    json_server_merge(path, servers, backup_enabled, container_key="servers", require_stdio_type=True)


def copilot_home() -> Path:
    """Return Copilot's configured home, respecting its documented override."""
    configured = os.environ.get("COPILOT_HOME", "").strip()
    return Path(configured).expanduser() if configured else Path.home() / ".copilot"


def copilot_hook_path() -> Path:
    return copilot_home() / "hooks" / "local-ai-hub.json"


def opencode_config_dirs() -> list[Path]:
    """Return OpenCode's user config root, honoring XDG isolation first."""
    xdg_config_home = os.environ.get("XDG_CONFIG_HOME", "").strip()
    if xdg_config_home:
        return [Path(xdg_config_home).expanduser() / "opencode"]
    configured = os.environ.get("OPENCODE_HOME", "").strip()
    if configured:
        return [Path(configured).expanduser()]
    return [Path.home() / ".config" / "opencode"]

def toml_quote(value: str) -> str:
    return json.dumps(str(value), ensure_ascii=False)


def preserve_isolated_hub_args(name: str, existing: Any, entry: dict[str, Any]) -> dict[str, Any]:
    """Retain an existing isolated Python launch without carrying stale arguments."""
    if (
        name == "local-ai"
        and isinstance(existing, dict)
        and existing.get("args") == ["-I", "-m", "local_ai_hub.mcp_server"]
        and entry.get("args") == ["-m", "local_ai_hub.mcp_server"]
    ):
        return {**entry, "args": ["-I", "-m", "local_ai_hub.mcp_server"]}
    return entry


def _codex_hub_plugin(data: dict[str, Any]) -> dict[str, Any]:
    plugins = data.get("plugins")
    plugin = plugins.get("local-ai-hub@local-ai-hub") if isinstance(plugins, dict) else None
    return plugin if isinstance(plugin, dict) else {}


def _codex_hub_http_route_matches(entry: Any, url: str) -> bool:
    return (isinstance(entry, dict) and entry.get("enabled", True) is True
            and entry.get("url") == url
            and not any(key in entry for key in ("command", "args", "env")))


def _codex_split_other_config(data: dict[str, Any]) -> dict[str, Any]:
    """Compare every unrelated parsed policy before writing a split route."""
    result = copy.deepcopy(data)
    standalone = result.get("mcp_servers")
    if isinstance(standalone, dict):
        standalone.pop("local-ai", None)
        if not standalone:
            result.pop("mcp_servers", None)
    plugin = _codex_hub_plugin(result)
    servers = plugin.get("mcp_servers")
    if isinstance(servers, dict):
        servers.pop("local-ai", None)
        if not servers:
            plugin.pop("mcp_servers", None)
    return result


def codex_mcp_merge(path: Path, servers: dict[str, dict[str, Any]], backup_enabled: bool, *, startup_timeout: int = 60, tool_timeout: int = 900, disable_bundled_hub_mcp: bool = False) -> None:
    for entry in servers.values():
        if "url" in entry:
            if "command" in entry or "args" in entry or "env" in entry:
                raise ValueError("HTTP MCP entries cannot include stdio options")
            if not isinstance(entry["url"], str) or not entry["url"]:
                raise ValueError("HTTP MCP URL must be a non-empty string")
    path.parent.mkdir(parents=True, exist_ok=True)
    text = (path.read_bytes().decode("utf-8") if disable_bundled_hub_mcp
            else path.read_text(encoding="utf-8")) if path.exists() else ""
    marker_pattern = re.compile(rf"{re.escape(MARKER_BEGIN)}.*?{re.escape(MARKER_END)}", re.DOTALL)
    managed_matches = list(marker_pattern.finditer(text))
    if len(managed_matches) > 1:
        raise RuntimeError(f"multiple Codex Local AI Hub blocks found in {path}")
    managed = managed_matches[0] if managed_matches else None
    preimage = managed.group(0) if managed else None
    owner_marker = {"begin": MARKER_BEGIN, "end": MARKER_END}
    replace_edited = False
    if not disable_bundled_hub_mcp:
        replace_edited = _assert_or_adopt_external_block(path, owner_marker, preimage) if preimage is not None else False
        backup(path, backup_enabled or replace_edited)
    existing_servers: dict[str, Any] = {}
    if managed:
        try:
            parsed_servers = tomllib.loads(managed.group()).get("mcp_servers", {})
            if isinstance(parsed_servers, dict):
                existing_servers = parsed_servers
        except tomllib.TOMLDecodeError:
            pass
    original_text = text
    text = re.sub(rf"\n?{re.escape(MARKER_BEGIN)}.*?{re.escape(MARKER_END)}\n?", "\n", text, flags=re.DOTALL).rstrip() + "\n"
    outside_servers: dict[str, Any] = {}
    if disable_bundled_hub_mcp:
        expected_url = servers.get("local-ai", {}).get("url")
        if not isinstance(expected_url, str) or not expected_url:
            raise ValueError("Codex split route requires the selected HTTP MCP URL")
        try:
            before = tomllib.loads(original_text)
            outside = tomllib.loads(text)
        except tomllib.TOMLDecodeError as exc:
            raise ValueError("Codex split route requires valid existing TOML") from exc
        plugin = _codex_hub_plugin(before)
        plugin_servers = plugin.get("mcp_servers", {})
        if plugin.get("enabled") is not True:
            raise ValueError("Codex split route requires an enabled Hub plugin")
        if not isinstance(plugin_servers, dict) or "local-ai" in plugin_servers:
            raise ValueError("Explicit Codex bundled Hub MCP policy is preserved")
        outside_servers = outside.get("mcp_servers", {})
        before_servers = before.get("mcp_servers", {})
        if not isinstance(outside_servers, dict) or not isinstance(before_servers, dict):
            raise ValueError("Codex MCP server policy is not a table")
        if ("local-ai" in outside_servers
                and not _codex_hub_http_route_matches(outside_servers["local-ai"], expected_url)):
            raise ValueError("User-managed Codex standalone Hub MCP route conflicts with the selected HTTP URL")
        if "local-ai" in before_servers and (
            not isinstance(before_servers["local-ai"], dict)
            or before_servers["local-ai"].get("enabled", True) is not True
        ):
            raise ValueError("Explicit disabled or unknown Codex standalone Hub MCP policy is preserved")
    blocks: list[str] = [MARKER_BEGIN]
    servers_to_write = servers
    if disable_bundled_hub_mcp and (
        "local-ai" not in before_servers or _codex_hub_http_route_matches(before_servers["local-ai"], expected_url)
    ):
        # An absent or already-correct standalone route does not require
        # regenerating any existing managed server or its approval settings.
        if preimage is not None:
            blocks = [preimage[:-len(MARKER_END)].rstrip("\r\n")]
        servers_to_write = {"local-ai": servers["local-ai"]} if "local-ai" not in before_servers else {}
    elif disable_bundled_hub_mcp and any(name != "local-ai" for name in set(existing_servers) | set(servers)):
        # Migrate only the canonical owned local-ai transport sections.
        # Regenerating the whole marker can drop unrelated managed MCPs.
        if preimage is None or "local-ai" not in existing_servers:
            raise ValueError("Codex split route requires a canonical owned local-ai stanza")
        retained: list[str] = []
        removed: set[str] = set()
        for section in re.split(r"(?m)(?=^\[)", preimage[:-len(MARKER_END)]):
            lines = section.splitlines()
            header = lines[0] if lines else ""
            if header not in {"[mcp_servers.local-ai]", "[mcp_servers.local-ai.env]"}:
                retained.append(section)
                continue
            if header in removed or any(
                "#" in line or not re.fullmatch(r"[A-Za-z0-9_-]+ = [^\r\n]+", line)
                for line in lines[1:] if line.strip()
            ):
                raise ValueError("Ambiguous owned Codex local-ai stanza; configuration preserved")
            removed.add(header)
        retained_block = "".join(retained)
        try:
            retained_servers = tomllib.loads(retained_block).get("mcp_servers", {})
        except tomllib.TOMLDecodeError as exc:
            raise ValueError("Ambiguous owned Codex local-ai stanza; configuration preserved") from exc
        if ("[mcp_servers.local-ai]" not in removed
                or retained_servers != {name: entry for name, entry in existing_servers.items() if name != "local-ai"}):
            raise ValueError("Ambiguous owned Codex local-ai stanza; configuration preserved")
        blocks = [retained_block]
        servers_to_write = {"local-ai": servers["local-ai"]}
    for name, entry in servers_to_write.items():
        entry = preserve_isolated_hub_args(name, existing_servers.get(name), entry)
        # Never overwrite an explicitly user-managed block.
        if (disable_bundled_hub_mcp and name in outside_servers
                or re.search(rf"(?m)^\[mcp_servers\.{re.escape(name)}\]\s*$", text)):
            log(f"Codex MCP '{name}' exists outside the managed block; leaving it unchanged")
            continue
        blocks.append(f"[mcp_servers.{name}]")
        if "url" in entry:
            blocks.append(f"url = {toml_quote(entry['url'])}")
        else:
            blocks.extend([f"command = {toml_quote(entry['command'])}",
                           "args = [" + ", ".join(toml_quote(x) for x in entry.get("args", [])) + "]"])
        settings: dict[str, Any] = {
            "enabled": True, "required": False,
            "startup_timeout_sec": max(10, int(startup_timeout)),
            "tool_timeout_sec": max(60, int(tool_timeout)),
            "default_tools_approval_mode": "prompt",
        }
        previous = existing_servers.get(name)
        if "url" in entry and isinstance(previous, dict):
            for key, expected in (("enabled", bool), ("required", bool),
                                  ("startup_timeout_sec", int), ("tool_timeout_sec", int),
                                  ("default_tools_approval_mode", str)):
                value = previous.get(key)
                if type(value) is expected and (expected is not int or value > 0):
                    settings[key] = value
        for key, value in settings.items():
            literal = str(value).lower() if type(value) is bool else toml_quote(value) if isinstance(value, str) else str(value)
            blocks.append(f"{key} = {literal}")
        if entry.get("cwd"):
            blocks.append(f"cwd = {toml_quote(entry['cwd'])}")
        env = entry.get("env") or {}
        if env:
            blocks.extend(["", f"[mcp_servers.{name}.env]"])
            blocks.extend(f"{key} = {toml_quote(value)}" for key, value in env.items())
        blocks.append("")
    if disable_bundled_hub_mcp:
        blocks.extend(['[plugins."local-ai-hub@local-ai-hub".mcp_servers.local-ai]',
                       "enabled = false", ""])
    blocks.append(MARKER_END)
    written_block = "\n".join(blocks)
    output = text + written_block + "\n"
    if disable_bundled_hub_mcp:
        # Keep all text outside the managed marker unchanged.
        output = (original_text[:managed.start()] + written_block + original_text[managed.end():]
                  if managed else original_text + ("\n" if original_text and not original_text.endswith("\n") else "")
                  + written_block + "\n")
        try:
            after = tomllib.loads(output)
        except tomllib.TOMLDecodeError as exc:
            raise ValueError("Codex split route conflicts with existing TOML policy") from exc
        after_plugin = _codex_hub_plugin(after)
        after_servers = after.get("mcp_servers", {})
        after_standalone = after_servers.get("local-ai") if isinstance(after_servers, dict) else None
        before_standalone = before_servers.get("local-ai", {})
        transport_keys = {"url", "command", "args", "env", "cwd"}
        if (after_plugin.get("enabled") is not True
                or after_plugin.get("mcp_servers", {}).get("local-ai") != {"enabled": False}
                or not _codex_hub_http_route_matches(after_standalone, expected_url)
                or _codex_split_other_config(before) != _codex_split_other_config(after)
                or any(key not in transport_keys and after_standalone.get(key) != value
                       for key, value in before_standalone.items())):
            raise ValueError("Codex split route would change unrelated user or MCP approval policy")
        replace_edited = _assert_or_adopt_external_block(path, owner_marker, preimage) if preimage is not None else False
        backup(path, backup_enabled or replace_edited)
        from local_ai_hub.install_identity import _atomic_write
        if path.is_symlink() or path.read_bytes() != original_text.encode("utf-8"):
            raise ValueError("Codex configuration changed during setup or is a symlink")
        _atomic_write(path, output.encode("utf-8"))
    else:
        path.write_text(output, encoding="utf-8")
    if _ACTIVE_INSTALL_ROOT is not None:
        record_external_block(
            _ACTIVE_INSTALL_ROOT, path, kind="text_block", owner_marker=owner_marker,
            preimage=None if replace_edited else preimage, postimage=written_block,
        )
    log(f"Codex MCP config updated: {path}")


def _read_codex_config(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, tomllib.TOMLDecodeError) as exc:
        raise RuntimeError(f"Cannot safely inspect Codex config {path}: {exc}") from exc


def codex_hub_plugin_enabled(path: Path) -> bool:
    """Return whether the Hub plugin itself is explicitly enabled."""
    return _codex_hub_plugin(_read_codex_config(path)).get("enabled") is True


def codex_hub_plugin_mcp_override(path: Path) -> tuple[bool, str | None]:
    """Recognize the explicit bundled-server disable, not a plugin disable."""
    data = _read_codex_config(path)
    plugin = _codex_hub_plugin(data)
    servers = plugin.get("mcp_servers") if plugin.get("enabled") is True else None
    server = servers.get("local-ai") if isinstance(servers, dict) else None
    if not isinstance(server, dict) or server.get("enabled") is not False:
        return False, None
    standalone_servers = data.get("mcp_servers")
    standalone = standalone_servers.get("local-ai") if isinstance(standalone_servers, dict) else None
    url = None
    if (isinstance(standalone, dict) and standalone.get("enabled", True) is True
            and not any(key in standalone for key in ("command", "args", "env"))
            and isinstance(standalone.get("url"), str)):
        url = standalone["url"]
    return True, url


def _codex_cache_unowned_content_error(path: Path, source: Path) -> str | None:
    """Refuse CLI replacement if the bounded cache contains unowned or locked entries."""
    import stat
    from tools.verify_agent_handshake import verified_plugin_generation

    try:
        root_info = path.lstat()
        if (not stat.S_ISDIR(root_info.st_mode)
                or getattr(root_info, "st_file_attributes", 0) & 0x400 or path.is_symlink()):
            return "cache directory is linked or unavailable"
        marker, reason = verified_plugin_generation(path)
        if marker is None:
            return f"cache generation is unverified: {reason}"
        owned = set(marker["files"])
        directories = {parent.as_posix() for name in owned for parent in Path(name).parents}
        python_dirs = {Path(name).parent.as_posix() for name in owned if name.endswith(".py")}
        pending = [path]
        count = 0
        while pending:
            directory = pending.pop()
            for item in directory.iterdir():
                count += 1
                relative = item.relative_to(path).as_posix()
                if count > 4096 or len(item.relative_to(path).parts) > 16:
                    return "cache inventory exceeds the safe inspection limit"
                info = item.lstat()
                if item.is_symlink() or getattr(info, "st_file_attributes", 0) & 0x400:
                    return f"linked cache entry: {relative}"
                if stat.S_ISDIR(info.st_mode):
                    if relative not in directories and not (
                        item.name == "__pycache__" and item.parent.relative_to(path).as_posix() in python_dirs
                    ):
                        return f"unowned cache directory: {relative}"
                    pending.append(item)
                elif not stat.S_ISREG(info.st_mode):
                    return f"unsupported cache entry: {relative}"
                elif relative in owned or relative == "capability-generation.json":
                    pass
                elif relative in {"README.md", "config.toml"}:
                    counterpart = source / relative
                    if (info.st_size > 1024 * 1024 or not counterpart.is_file()
                            or counterpart.stat().st_size > 1024 * 1024
                            or item.read_bytes() != counterpart.read_bytes()):
                        return f"unverified cache file: {relative}"
                elif item.parent.name == "__pycache__" and item.suffix == ".pyc":
                    try:
                        original = Path(importlib.util.source_from_cache(str(item))).relative_to(path).as_posix()
                    except (ValueError, NotImplementedError):
                        return f"unowned cache file: {relative}"
                    if original not in owned:
                        return f"unowned cache file: {relative}"
                else:
                    return f"unowned cache file: {relative}"
                # A deletable version directory does not establish that its
                # files or nested directories permit deletion. Probe each
                # verified ordinary entry before calling Codex. This remains a
                # preflight, not a reservation against a later sharing change.
                access_error = _codex_cache_delete_access_error(item)
                if access_error is not None:
                    return f"locked cache entry: {relative} ({access_error})"
    except (OSError, ValueError, TypeError) as exc:
        return f"cache inventory unavailable: {type(exc).__name__}"
    return None


def _codex_cache_delete_access_error(path: Path) -> str | None:
    """Check Windows file or directory sharing without deleting or changing the cache."""
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes

    try:
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        create = kernel.CreateFileW
        create.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                           wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
        create.restype = wintypes.HANDLE
        close = kernel.CloseHandle
        close.argtypes = (wintypes.HANDLE,)
        close.restype = wintypes.BOOL
        # DELETE access, share read/write/delete, OPEN_EXISTING, file/directory handle.
        handle = create(str(path), 0x00010000, 0x00000007, None, 3, 0x02000000, None)
        if handle == ctypes.c_void_p(-1).value:
            return f"Windows error {ctypes.get_last_error()}"
        close(handle)
    except (OSError, AttributeError, ValueError) as exc:
        return type(exc).__name__
    return None


def refresh_codex_hub_plugin_cache(
    codex_config: Path, install_dir: Path,
) -> tuple[bool, str]:
    """Refresh only the published complete generation; never rewrite its marker."""
    from tools.verify_agent_handshake import check_codex_plugin_cache, verified_plugin_generation
    if not codex_hub_plugin_enabled(codex_config):
        return True, "Codex Hub plugin is not enabled; cache refresh is not applicable"
    active_codex_home = Path(os.environ.get("CODEX_HOME", str(Path.home() / ".codex"))).expanduser().resolve()
    if codex_config.parent.resolve() != active_codex_home:
        return False, "Codex CLI runs against a different CODEX_HOME; plugin cache was not changed"
    manifest_path = install_dir / "plugins" / "codex" / "local-ai-hub" / "plugin.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        return False, f"Codex Hub plugin source manifest is unavailable: {exc}"
    expected_version = manifest.get("version") if isinstance(manifest, dict) else None
    if not isinstance(expected_version, str) or not expected_version.strip():
        return False, "Codex Hub plugin source manifest has no version"
    codex = shutil.which("codex")
    if not codex:
        return False, "Codex CLI is unavailable; plugin cache refresh requires `codex plugin add`"
    try:
        marketplace_result = run(
            [codex, "plugin", "marketplace", "list", "--json"],
            check=False, timeout=30, capture=True,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f"Codex marketplace inventory failed: {type(exc).__name__}"
    if marketplace_result.returncode != 0:
        return False, "Codex marketplace inventory failed; plugin cache was not changed"
    try:
        marketplaces = json.loads(marketplace_result.stdout).get("marketplaces", [])
    except (AttributeError, TypeError, json.JSONDecodeError):
        return False, "Codex marketplace inventory returned invalid JSON; plugin cache was not changed"
    selected_roots = [
        entry.get("root") for entry in marketplaces
        if isinstance(entry, dict) and entry.get("name") == "local-ai-hub" and isinstance(entry.get("root"), str)
    ]
    expected_root = os.path.normcase(os.path.normpath(str(install_dir.resolve())))
    if len(selected_roots) != 1 or os.path.normcase(os.path.normpath(str(Path(selected_roots[0]).resolve()))) != expected_root:
        return False, "Codex local-ai-hub marketplace does not uniquely point to this install; plugin cache was not changed"

    marker, marker_error = verified_plugin_generation(manifest_path.parent)
    if marker is None:
        return False, f"Codex source {marker_error}; regenerate installed provider instructions"
    source_capability = (marker["capability_generation"], marker["content_id"])

    cache_root = active_codex_home / "plugins" / "cache" / "local-ai-hub" / "local-ai-hub"
    cached_versions: dict[str, list[tuple[Path, tuple[str, str] | None]]] = {}
    for cached_manifest_path in cache_root.glob("*/plugin.json"):
        try:
            cached_manifest = json.loads(cached_manifest_path.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            continue
        if not isinstance(cached_manifest, dict) or cached_manifest.get("name") != "local-ai-hub":
            continue
        cached_version = cached_manifest.get("version")
        if isinstance(cached_version, str) and cached_version.strip():
            cached_versions.setdefault(cached_version.strip(), []).append((
                cached_manifest_path.parent,
                _provider_capability_identity(cached_manifest_path.parent),
            ))
    cache_relations = {
        cached_version: _release_version_relation(cached_version, expected_version)
        for cached_version in cached_versions
    }
    if any(relation is None for relation in cache_relations.values()):
        return False, "Codex plugin cache contains a version that cannot be safely compared; cache was not changed"
    newer_versions = sorted(
        version for version, relation in cache_relations.items() if relation is not None and relation > 0
    )
    if newer_versions:
        # The cache inventory does not identify which version the running host
        # selected. One matching newer snapshot cannot attest another candidate.
        if not all(
            identity == source_capability
            for version in newer_versions
            for _path, identity in cached_versions[version]
        ):
            return False, f"Codex plugin cache has newer version(s) {', '.join(newer_versions)} with different or unverified capability payloads; preserving cache"
        return True, (
            f"Codex plugin cache already has newer version(s) {', '.join(newer_versions)}; "
            "all observed newer payloads match the source, preserving cache; running activation remains unverified"
        )

    source_plugin = manifest_path.parent
    if expected_version in cached_versions:
        cache_status, detail = check_codex_plugin_cache(active_codex_home, expected_version, source_plugin=source_plugin)
        if cache_status == "PLUGIN_CACHE_CURRENT":
            return True, f"Codex plugin cache already current ({expected_version}); {detail}"

    # Codex may remove files before failing to detach a locked directory.
    # Check every existing version before allowing the CLI to touch any cache.
    for entries in cached_versions.values():
        for cached_path, _identity in entries:
            access_error = (_codex_cache_delete_access_error(cached_path)
                            or _codex_cache_unowned_content_error(cached_path, source_plugin))
            if access_error is not None:
                return False, (
                    f"Codex plugin cache cannot be safely replaced ({access_error}); "
                    "close affected sessions or preserve unowned files before retrying. Cache was not changed"
                )

    try:
        install_result = run(
            [codex, "plugin", "add", "local-ai-hub@local-ai-hub", "--json"],
            check=False, timeout=60, capture=True,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f"Codex plugin refresh failed: {type(exc).__name__}"
    if install_result.returncode != 0:
        return False, "Codex plugin refresh failed; inspect Codex CLI output"
    try:
        installed = json.loads(install_result.stdout)
    except (TypeError, json.JSONDecodeError):
        return False, "Codex plugin refresh returned invalid JSON; installed version is unverified"
    installed_version = installed.get("version") if isinstance(installed, dict) else None
    if installed_version != expected_version:
        return False, f"Codex plugin refresh returned version {installed_version!r}; expected {expected_version}"
    cache_status, detail = check_codex_plugin_cache(active_codex_home, expected_version, source_plugin=source_plugin)
    if cache_status != "PLUGIN_CACHE_CURRENT":
        return False, f"Codex refresh completed but capability activation remains pending: {detail}"
    return True, f"Codex plugin cache refreshed ({expected_version}); {detail}"


def merge_global_policy(path: Path, backup_enabled: bool, cfg: dict[str, Any] | None = None) -> None:
    policy = generate_global_policy(cfg or {})
    _merge_owned_text_block(path, policy, GLOBAL_POLICY_BEGIN, GLOBAL_POLICY_END, backup_enabled)
    log(f"Tool-first policy installed: {path}")


def merge_token_economy_policy(path: Path, backup_enabled: bool, cfg: dict[str, Any] | None = None) -> None:
    policy = generate_token_economy_policy(cfg or {})
    _merge_owned_text_block(path, policy, TOKEN_ECONOMY_POLICY_BEGIN, TOKEN_ECONOMY_POLICY_END, backup_enabled)
    log(f"Token economy policy installed: {path}")


def _merge_owned_text_block(path: Path, block: str, begin: str, end: str, backup_enabled: bool) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = path.read_bytes().decode("utf-8") if path.exists() else ""
    pattern = re.compile(re.escape(begin) + r".*?" + re.escape(end), re.DOTALL)
    matches = list(pattern.finditer(text))
    if len(matches) > 1:
        raise RuntimeError(f"multiple Local AI Hub blocks found in {path}")
    preimage = matches[0].group(0) if matches else None
    marker = {"begin": begin, "end": end}
    replace_edited = _assert_or_adopt_external_block(path, marker, preimage) if preimage is not None else False
    updated = pattern.sub(lambda _match: block, text) if preimage is not None else (
        text + ("" if not text or text.endswith("\n") else "\n") + "\n" + block + "\n"
    )
    if updated == text:
        return
    backup(path, backup_enabled or replace_edited)
    path.write_bytes(updated.encode("utf-8"))
    if _ACTIVE_INSTALL_ROOT is not None:
        record_external_block(
            _ACTIVE_INSTALL_ROOT, path, kind="text_block", owner_marker=marker,
            preimage=None if replace_edited else preimage, postimage=block,
        )


def ensure_cursor_rule_frontmatter(path: Path, backup_enabled: bool) -> bool:
    """Ensure the Hub's dedicated Cursor rule is always active without losing its body."""
    path.parent.mkdir(parents=True, exist_ok=True)
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    if text and GLOBAL_POLICY_BEGIN not in text and TOKEN_ECONOMY_POLICY_BEGIN not in text:
        return False
    match = re.match(r"\A---\r?\n(.*?)\r?\n---(?:\r?\n|$)", text, re.DOTALL)
    owner_marker = {"begin": "---\n", "end": "\n---"}
    preimage = match.group(0).rstrip("\r\n") if match else None
    if preimage is not None and _ACTIVE_INSTALL_ROOT is not None:
        try:
            assert_external_block_writable(_ACTIVE_INSTALL_ROOT, path, owner_marker=owner_marker, current_block=preimage)
        except ValueError:
            log(f"Cursor frontmatter ownership is unclear; preserving existing metadata: {path}")
            return False
    if match:
        metadata = match.group(1)
        if re.search(r"(?m)^alwaysApply\s*:", metadata):
            metadata = re.sub(r"(?m)^alwaysApply\s*:.*$", "alwaysApply: true", metadata)
        else:
            metadata += "\nalwaysApply: true"
        if not re.search(r"(?m)^description\s*:", metadata):
            metadata += "\ndescription: Local AI Hub tool policy"
        updated = f"---\n{metadata}\n---\n" + text[match.end():]
    else:
        updated = (
            "---\ndescription: Local AI Hub tool policy\nalwaysApply: true\n---\n\n"
            + text
        )
    if updated != text:
        if path.exists():
            backup(path, backup_enabled)
        path.write_text(updated, encoding="utf-8")
        if _ACTIVE_INSTALL_ROOT is not None:
            updated_match = re.match(r"\A---\r?\n.*?\r?\n---", updated, re.DOTALL)
            if updated_match is not None:
                record_external_block(
                    _ACTIVE_INSTALL_ROOT, path, kind="text_block", owner_marker=owner_marker,
                    preimage=preimage, postimage=updated_match.group(0),
                )
        log(f"Cursor Local AI Hub rule enabled: {path}")
    return True


def windsurf_policy_block(install_dir: Path) -> tuple[str, str, str]:
    """Build the single canonical concise Windsurf rule."""
    begin = "<!-- BEGIN LOCAL AI HUB WINDSURF POLICY -->"
    end = "<!-- END LOCAL AI HUB WINDSURF POLICY -->"
    policy = (
        f"{begin}\n# Local AI Hub\n"
        "Use the Local AI Hub MCP and `local-ai-orchestrator` skill for repository work. "
        "Use only actions exposed by the active MCP schema; deterministic/indexed evidence "
        "is authoritative for repository facts. Use native commands for builds and tests. "
        f"Read `{(install_dir / 'generated' / 'agent-policy.md').as_posix()}` for the full configured policy.\n{end}"
    )
    return begin, end, policy


def merge_windsurf_global_policy(path: Path, install_dir: Path, backup_enabled: bool) -> str | None:
    """Install concise global guidance within Windsurf's documented rule-size limit."""
    begin, end, policy = windsurf_policy_block(install_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    pattern = re.compile(re.escape(begin) + r".*?" + re.escape(end), re.DOTALL)
    matches = list(pattern.finditer(text))
    if len(matches) > 1:
        return f"Multiple Local AI Hub Windsurf blocks found; existing rule file was preserved: {path}"
    preimage = matches[0].group(0) if matches else None
    marker = {"begin": begin, "end": end}
    replace_edited = _assert_or_adopt_external_block(path, marker, preimage) if preimage is not None else False
    updated = pattern.sub(lambda _match: policy, text) if preimage is not None else (
        text + ("" if not text or text.endswith("\n") else "\n") + "\n" + policy + "\n"
    )
    if len(updated) > 6000:
        return (
            "Windsurf global rules exceed the 6,000-character limit; its existing rule file was preserved. "
            f"Manually add the Local AI Hub policy to {path} or shorten existing rules."
        )
    if updated != text:
        backup(path, backup_enabled or replace_edited)
        path.write_text(updated, encoding="utf-8")
        if _ACTIVE_INSTALL_ROOT is not None:
            record_external_block(
                _ACTIVE_INSTALL_ROOT, path, kind="text_block", owner_marker=marker,
                preimage=None if replace_edited else preimage, postimage=policy,
            )
        log(f"Windsurf Local AI Hub rule installed: {path}")
    return None


def merge_autosetup_policy(path: Path, backup_enabled: bool, skills_dir: Path) -> None:
    policy = generate_autosetup_policy(skills_dir)
    _merge_owned_text_block(path, policy, AUTOSETUP_BEGIN, AUTOSETUP_END, backup_enabled)
    log(f"Autosetup policy installed: {path}")


def serena_setup_selected(cfg: dict[str, Any], *, skip_tools: bool) -> bool:
    """The same effective selection controls installation and its report."""
    setup = cfg.get("setup", {})
    intelligence = cfg.get("code_intelligence", {})
    return (
        not skip_tools
        and bool(setup.get("install_optional_tools", True))
        and feature_allowed(cfg, "code_intelligence")
        and bool(intelligence.get("enabled", True))
        and bool(intelligence.get("serena_enabled", True))
    )


def install_tool_env(install_dir: Path, name: str, package: str, executables: list[str]) -> Path | None:
    venv = install_dir / "tool-envs" / name
    # A simple exact package pin can be checked once, without resolving or
    # upgrading a healthy existing tool environment. Other specifiers retain
    # their ordinary install/upgrade semantics.
    existing = next((candidate for executable in executables
                     if (candidate := venv_executable(venv, executable)).is_file()), None)
    if (existing is not None
            and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*==[A-Za-z0-9][A-Za-z0-9_.+!-]*", package)
            and verify_selected_environment(venv_python(venv), venv, (),
                                            extra_requirements=(package, "pip"))):
        log(f"{name} environment already satisfies the selected package; skipping install")
        return existing
    try:
        python = ensure_venv(venv)
        run([str(python), "-m", "pip", "install", "--disable-pip-version-check", "--upgrade", package], timeout=1800)
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        log(f"WARNING: {name} install failed ({type(exc).__name__}); Local AI Hub will continue with built-in code intelligence")
        return None
    for executable in executables:
        candidate = venv_executable(venv, executable)
        if candidate.exists():
            return candidate
    log(f"WARNING: {name} package installed but no supported executable was found")
    return None


def install_token_economy_suite(
    install_dir: Path, hub_python: Path, *, allow_external_tools: bool = True,
    dependencies_verified: bool = False, upgrade_tools: bool = True,
) -> dict[str, Any]:
    """Install token-economy python dependencies, CLI wrapper scripts, and probe external CLI tools."""
    req_file = install_dir / "requirements-token-economy.txt"
    dependencies_ok = req_file.is_file() and (dependencies_verified or install_requirements(
        hub_python, req_file, optional=True, **({"upgrade_tools": False} if not upgrade_tools else {})))

    scripts_dir = install_dir / ".venv" / ("Scripts" if os.name == "nt" else "bin")
    if scripts_dir.is_dir():
        py_exe = str(hub_python)
        if os.name == "nt":
            (scripts_dir / "tokcount.cmd").write_text(f'@echo off\n"{py_exe}" -m local_ai_hub.token_economy tokcount %*\n', encoding="utf-8")
            (scripts_dir / "trim-run.cmd").write_text(f'@echo off\n"{py_exe}" -m local_ai_hub.token_economy trim_run %*\n', encoding="utf-8")
            (scripts_dir / "repo-map.cmd").write_text(f'@echo off\n"{py_exe}" -m local_ai_hub.token_economy repo_map %*\n', encoding="utf-8")
        else:
            for tool_name in ["tokcount", "trim-run", "repo-map"]:
                sh_file = scripts_dir / tool_name
                subcmd = tool_name.replace("-", "_")
                sh_file.write_text(f'#!/bin/sh\nexec "{py_exe}" -m local_ai_hub.token_economy {subcmd} "$@"\n', encoding="utf-8")
                try:
                    sh_file.chmod(0o755)
                except Exception:
                    pass
        persist_token_economy_path(scripts_dir)

    wrapper_names = ["tokcount", "trim-run", "repo-map"]
    if os.name == "nt":
        wrapper_names = [f"{name}.cmd" for name in wrapper_names]
    wrappers_ok = scripts_dir.is_dir() and all((scripts_dir / name).is_file() for name in wrapper_names)
    status: dict[str, Any] = {
        "dependencies": "installed" if dependencies_ok else "failed_or_missing",
        "wrappers": "installed" if wrappers_ok else "failed_or_missing",
        "external_tools": {},
    }

    if not allow_external_tools:
        status["external_tools"] = {"status": "not_requested"}
        return status

    # Probe and attempt install for external CLI tools
    if not shutil.which("rg"):
        log("ripgrep (rg) not found in PATH; attempting install...")
        try:
            if os.name == "nt" and shutil.which("winget"):
                run(["winget", "install", "--id", "BurntSushi.ripgrep.MSVC", "-e", "--accept-package-agreements", "--accept-source-agreements", "--silent"], check=False, timeout=300)
            elif sys.platform == "darwin" and shutil.which("brew"):
                run(["brew", "install", "ripgrep"], check=False, timeout=300)
            elif sys.platform.startswith("linux") and shutil.which("apt-get"):
                run(["sudo", "apt-get", "install", "-y", "ripgrep"], check=False, timeout=300)
        except Exception as exc:
            log(f"Optional ripgrep install skipped: {exc}")

    if not shutil.which("fd") and not shutil.which("fdfind"):
        log("fd not found in PATH; attempting install...")
        try:
            if os.name == "nt" and shutil.which("winget"):
                run(["winget", "install", "--id", "sharkdp.fd", "-e", "--accept-package-agreements", "--accept-source-agreements", "--silent"], check=False, timeout=300)
            elif sys.platform == "darwin" and shutil.which("brew"):
                run(["brew", "install", "fd"], check=False, timeout=300)
            elif sys.platform.startswith("linux") and shutil.which("apt-get"):
                run(["sudo", "apt-get", "install", "-y", "fd-find"], check=False, timeout=300)
        except Exception as exc:
            log(f"Optional fd install skipped: {exc}")

    if not shutil.which("ast-grep") and not shutil.which("sg"):
        if shutil.which("npm"):
            log("ast-grep not found in PATH; installing via npm...")
            try:
                run(["npm", "install", "-g", "@ast-grep/cli"], check=False, timeout=300)
            except Exception as exc:
                log(f"Optional ast-grep install skipped: {exc}")

    if not shutil.which("repomix"):
        if shutil.which("npm"):
            log("repomix not found in PATH; installing via npm...")
            try:
                run(["npm", "install", "-g", "repomix"], check=False, timeout=300)
            except Exception as exc:
                log(f"Optional repomix install skipped: {exc}")

    if not shutil.which("jq"):
        log("jq not found in PATH; attempting install...")
        try:
            if os.name == "nt" and shutil.which("winget"):
                run(["winget", "install", "--id", "jqlang.jq", "-e", "--accept-package-agreements", "--accept-source-agreements", "--silent"], check=False, timeout=300)
            elif sys.platform == "darwin" and shutil.which("brew"):
                run(["brew", "install", "jq"], check=False, timeout=300)
            elif sys.platform.startswith("linux") and shutil.which("apt-get"):
                run(["sudo", "apt-get", "install", "-y", "jq"], check=False, timeout=300)
        except Exception as exc:
            log(f"Optional jq install skipped: {exc}")

    command_paths = {
        "ripgrep": shutil.which("rg"),
        "fd": shutil.which("fd") or shutil.which("fdfind"),
        "ast_grep": shutil.which("ast-grep") or shutil.which("sg"),
        "repomix": shutil.which("repomix"),
        "jq": shutil.which("jq"),
    }
    status["external_tools"] = {
        name: {"status": "available" if path else "not_detected_after_install", "path": path}
        for name, path in command_paths.items()
    }
    return status


def _merge_path_entry(path_value: str, entry: Path, *, windows: bool) -> str:
    """Append an entry to PATH without duplicates, preserving existing entries."""
    separator = ";" if windows else os.pathsep
    candidate = os.path.normcase(os.path.normpath(str(entry))).casefold() if windows else os.path.normpath(str(entry))
    parts = [part.strip().strip('"') for part in path_value.split(separator) if part.strip()]
    for part in parts:
        current = os.path.normcase(os.path.normpath(os.path.expandvars(part))).casefold() if windows else os.path.normpath(part)
        if current == candidate:
            return path_value
    return separator.join([*parts, str(entry)])


def persist_token_economy_path(
    scripts_dir: Path,
    *,
    home: Path | None = None,
    windows: bool | None = None,
    shell: str | None = None,
) -> Path | None:
    """Expose installed token-economy CLI wrappers to future user shells."""
    scripts_dir = scripts_dir.expanduser().resolve()
    home = (home or Path.home()).expanduser()
    windows = os.name == "nt" if windows is None else windows
    if windows:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_READ | winreg.KEY_WRITE) as key:
            try:
                current, value_type = winreg.QueryValueEx(key, "Path")
            except FileNotFoundError:
                current, value_type = "", winreg.REG_EXPAND_SZ
            updated = _merge_path_entry(current, scripts_dir, windows=True)
            if updated != current:
                winreg.SetValueEx(key, "Path", 0, value_type, updated)
                try:
                    import ctypes

                    ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "Environment", 0x0002, 5000, None)
                except Exception:
                    pass
        log(f"Token Economy CLI PATH registered for user: {scripts_dir} (open a new terminal)")
        return None

    shell_name = Path(shell or os.environ.get("SHELL", "")).name.lower()
    if shell_name == "fish":
        profile = home / ".config" / "fish" / "conf.d" / "local-ai-hub-token-tools.fish"
        line = f"set -gx PATH {shlex.quote(str(scripts_dir))} $PATH"
    else:
        profile = home / (".zprofile" if shell_name == "zsh" else ".profile")
        line = f"export PATH={shlex.quote(str(scripts_dir))}:$PATH"

    begin = "# BEGIN LOCAL AI HUB TOKEN TOOLS PATH"
    end = "# END LOCAL AI HUB TOKEN TOOLS PATH"
    block = f"{begin}\n{line}\n{end}"
    profile.parent.mkdir(parents=True, exist_ok=True)
    current = profile.read_text(encoding="utf-8") if profile.exists() else ""
    pattern = re.compile(re.escape(begin) + r".*?" + re.escape(end), re.DOTALL)
    updated = pattern.sub(lambda _match: block, current) if pattern.search(current) else f"{current.rstrip()}\n\n{block}\n"
    if updated != current:
        profile.write_text(updated, encoding="utf-8")
    log(f"Token Economy CLI PATH registered in {profile} (open a new terminal)")
    return profile


def build_mcp_entries(install_dir: Path, hub_python: Path, serena: Path | None, agent: str, cfg: dict[str, Any]) -> dict[str, dict[str, Any]]:
    entries: dict[str, dict[str, Any]] = {
        "local-ai": {
            "command": str(hub_python),
            "args": ["-m", "local_ai_hub.mcp_server"],
            "cwd": str(install_dir),
            "env": {
                "LOCAL_AI_AGENT": agent,
                "LOCAL_AI_AGENT_PROFILE": agent,
                "LOCAL_AI_CONFIG": str(install_dir / "config.toml"),
                **({} if agent == "gemini" else {"PYTHONPATH": str(install_dir / "src")}),
            },
        }
    }
    if not bool(cfg.get("code_intelligence", {}).get("direct_agent_mcp", False)):
        return entries
    # Optional escape hatch. Default installations expose only Local AI Hub to save schemas/tokens.
    if serena is not None and FeatureSet(cfg).serena:
        context = {"codex": "codex", "claude": "claude-code", "gemini": "gemini"}.get(agent, "ide-assistant")
        entries["serena"] = {"command": str(serena), "args": ["start-mcp-server", "--context", context, "--project-from-cwd", "--open-web-dashboard", "false"]}
    return entries


def find_ollama_executable() -> str | None:
    executable = shutil.which("ollama")
    if executable is None and os.name == "nt":
        candidate = Path(os.path.expandvars(r"%LOCALAPPDATA%\Programs\Ollama\ollama.exe"))
        if candidate.exists():
            executable = str(candidate)
    return executable


def try_install_ollama() -> str | None:
    existing = find_ollama_executable()
    if existing:
        return existing
    log("Ollama is not installed; attempting a platform package installation...")
    try:
        if os.name == "nt" and shutil.which("winget"):
            run(["winget", "install", "--id", "Ollama.Ollama", "--exact", "--accept-source-agreements", "--accept-package-agreements", "--silent"], check=False, timeout=900)
        elif sys.platform == "darwin" and shutil.which("brew"):
            run(["brew", "install", "ollama"], check=False, timeout=900)
        elif sys.platform.startswith("linux"):
            log("Linux auto-install is disabled: install Ollama from a trusted package source, then rerun setup.")
    except Exception as exc:
        log(f"WARNING: Ollama installation attempt failed: {exc}")
    return find_ollama_executable()


def ollama_setup_required(cfg: dict[str, Any]) -> bool:
    """Return whether setup should install, start, or pull Ollama resources."""
    ollama = cfg.get("ollama", {})
    server = cfg.get("server", {})
    llama_cpp = cfg.get("llama_cpp", {})
    if not isinstance(ollama, dict):
        ollama = {}
    if not isinstance(server, dict):
        server = {}
    if not isinstance(llama_cpp, dict):
        llama_cpp = {}
    # Ollama is explicit opt-in.  A llama.cpp route never implicitly installs
    # Ollama or downloads Ollama models as an incidental setup side effect.
    return (
        bool(ollama.get("enabled", False))
        and bool(server.get("auto_start_ollama", False))
        and (bool(llama_cpp.get("fallback_to_ollama", False))
             or (llama_cpp.get("mode") == "on" and llama_cpp.get("backend") == "cuda"
                 and llama_cpp.get("managed_with_ollama") is True))
    )


def ensure_ollama_for_setup(cfg: dict[str, Any], install_dir: Path, *, allow_install: bool) -> bool:
    if not ollama_setup_required(cfg):
        log("Skipping Ollama setup: Ollama is disabled or not explicitly opted in; no package/model changes requested.")
        return True
    executable = find_ollama_executable() or (try_install_ollama() if allow_install else None)
    if not executable:
        log("WARNING: Ollama is unavailable. Install it later or set server.auto_start_ollama=false for deterministic-only use.")
        return False
    src = install_dir / "src"
    if str(src) not in sys.path:
        sys.path.insert(0, str(src))
    try:
        from local_ai_hub.ollama import OllamaRuntime
        runtime = OllamaRuntime(cfg)
        return runtime.ensure_running()
    except Exception as exc:
        log(f"WARNING: Ollama startup check failed: {exc}")
        return False


def ensure_llama_cpp_for_setup(cfg: dict[str, Any]) -> bool:
    """Install and start llama.cpp only when it is the explicit provider."""
    from local_ai_hub.managed_routes import managed_model_names
    if "_setup_managed_models" in cfg:
        cfg = copy.deepcopy(cfg)
        cfg.setdefault("llama_cpp", {})["managed_model_logicals"] = sorted(cfg["_setup_managed_models"])
    llama = cfg.get("llama_cpp", {})
    mixed = (llama.get("mode") == "on" and llama.get("backend") == "cuda"
             and llama.get("managed_with_ollama") is True and bool(managed_model_names(llama))
             and cfg.get("ollama", {}).get("enabled") is True)
    if not llama_cpp_managed_selected(cfg) and not mixed:
        log("Skipping managed llama.cpp setup: Ollama or external/disabled llama.cpp is selected.")
        return True
    runtime = LlamaCppManagedRuntime(cfg)
    try:
        if llama.get("lazy_load_models") is True:
            # An explicitly selected native-only policy provisions/verifies
            # exact files, never starts a model or its server during setup.
            allow_download = cfg.get("features", {}).get("pull_models_during_setup") is True
            runtime.provision(allow_download=allow_download, allow_model_download=allow_download)
            log("Managed CUDA assets verified; the scheduler will load models only on demand.")
            return True
        if mixed:
            # Provision the exact selected native assets; the service owns GPU
            # residency and starts its router only when it needs a model.
            runtime.provision(allow_model_download=cfg.get("features", {}).get("pull_models_during_setup") is True)
            log("Managed CUDA assets are ready for mixed-provider operation.")
            return True
        if cfg.get("features", {}).get("pull_models_during_setup") is True:
            runtime.provision(allow_model_download=True)
        if not runtime.ensure_running():
            detail = str(runtime.status().get("last_error", "") or "llama-server did not become healthy after GPU and CPU startup attempts")
            raise RuntimeError(detail)
        status = runtime.status()
        log(f"Managed llama.cpp is ready at {status['url']} ({status['mode'] or 'device mode unknown'}).")
        return True
    except Exception as exc:
        raise RuntimeError(f"Managed llama.cpp setup failed: {exc}") from exc


def needs_openvino_for_setup(cfg: dict[str, Any]) -> bool:
    models = cfg.get("models", {})
    hardware = cfg.get("_hardware", {})
    has_intel_npu = any(
        str(npu.get("vendor", "")).lower() == "intel" for npu in hardware.get("npus", []) if isinstance(npu, dict)
    )
    has_integrated_intel_profile = hardware.get("profile") == "integrated" and any(
        str(gpu.get("vendor", "")).lower() == "intel" for gpu in hardware.get("gpus", []) if isinstance(gpu, dict)
    )
    return (
        str(models.get("embedding_backend", "")).lower() == "openvino"
        or has_intel_npu
        or has_integrated_intel_profile
    )


def needs_laya_openvino_for_setup(cfg: dict[str, Any]) -> bool:
    from local_ai_hub.laya_openvino import configured_npu_graph

    runtime = cfg.get("laya", {}).get("runtime", {})
    excluded = runtime.get("disabled_devices", [])
    return (runtime.get("cpu_only") is not True and not (isinstance(excluded, list) and "NPU" in excluded)
            and configured_npu_graph(cfg) is not None
            and any(str(npu.get("vendor", "")).lower() == "intel" for npu in
                    cfg.get("_hardware", {}).get("npus", []) if isinstance(npu, dict)))


def selected_main_dependency_manifests(cfg: dict[str, Any], setup_choices: dict[str, Any], *,
                                       token_economy: bool) -> tuple[str, ...]:
    """The selected groups in the shared Hub interpreter, never isolated Laya."""
    names = {"requirements-core.txt"}
    features, models = cfg.get("features", {}), cfg.get("models", {})
    embed = str(models.get("embedding_backend", "sentence-transformers")).lower()
    local = bool(features.get("rag", True)) and embed in {"sentence-transformers", "auto"}
    ov = cfg.get("openvino", {})
    needs_ov = needs_openvino_for_setup(cfg)
    selected_ov = (needs_ov and features.get("install_openvino_dependencies", True)
                   and bool(ov.get("enabled", True)) and bool(ov.get("auto_install", True)))
    if selected_ov:
        names.add("requirements-openvino.txt")
    if (local or needs_ov and not selected_ov) and features.get("install_local_nlp_dependencies", True):
        names.add("requirements-local-nlp.txt")
    if token_economy:
        names.add("requirements-token-economy.txt")
    for choice, requirement in (("ast_index", "requirements-ast-index.txt"),
                                ("performance", "requirements-performance.txt"),
                                ("profiling", "requirements-profiling.txt")):
        if setup_choices.get(choice, False):
            names.add(requirement)
    return tuple(sorted(names))


def verified_main_dependency_reuse(install_dir: Path, source_root: Path, cfg: dict[str, Any],
                                   setup_choices: dict[str, Any], *, token_economy: bool,
                                   manifest_match: bool | None = None) -> frozenset[str] | None:
    selected = selected_main_dependency_manifests(cfg, setup_choices, token_economy=token_economy)
    if manifest_match is None:
        manifest_match = unchanged_dependency_manifests(install_dir, source_root, ("pyproject.toml", *selected))
    if not manifest_match:
        return None
    try:
        version = tomllib.loads((source_root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
        environment = install_dir / ".venv"
        laya = cfg.get("laya", {}).get("enabled", True) is not False and setup_choices.get("laya_runtime", False)
        return verify_selected_environment_groups(venv_python(environment), environment,
            {name: (source_root / name,) for name in selected}, hub_module=install_dir / "src/local_ai_hub/__init__.py",
            hub_version=version, extra_requirements=("pip",),
            absent_packages=("laya", "vegaml") if laya else ())
    except (OSError, ValueError, TypeError, KeyError):
        return None


def verified_laya_dependency_reuse(install_dir: Path, source_root: Path, cfg: dict[str, Any], *,
                                   allow_cpu: bool) -> frozenset[str]:
    base, npu = "requirements-laya-runtime.txt", "requirements-laya-openvino.txt"
    if not unchanged_dependency_manifests(install_dir, source_root, (base,)):
        return frozenset()
    # Metadata alone cannot validate a new accelerator flavor. Preserve only
    # the exact supported wheel when this setup would choose that wheel.
    if cfg.get("hardware", {}).get("profile") == "cpu":
        if not allow_cpu:
            return frozenset()
        torch = "torch"
    elif _laya_xpu_wheel_supported(cfg):
        torch = "torch==2.14.0+xpu"
    elif _laya_cuda_wheel_supported(cfg):
        torch = "torch==2.15.0+cu134"
    elif allow_cpu:
        torch = "torch"
    else:
        return frozenset()
    environment = install_dir / "tool-envs" / "laya"
    def verified(names: tuple[str, ...]) -> bool:
        return verify_selected_environment(venv_python(environment), environment,
            [source_root / name for name in names], extra_requirements=(torch, "pip"))
    if (needs_laya_openvino_for_setup(cfg) and unchanged_dependency_manifests(install_dir, source_root, (npu,))
            and verified((base, npu))):
        return frozenset((base, npu))
    return frozenset((base,)) if verified((base,)) else frozenset()


def prepare_isolated_laya_runtime(install_dir: Path, cfg: dict[str, Any], *, allow_cpu: bool,
                                  reused: frozenset[str]) -> tuple[bool, bool | None]:
    python = ensure_venv(install_dir / "tool-envs" / "laya")
    if "requirements-laya-runtime.txt" in reused:
        # Verified installed metadata is not a new physical GPU qualification.
        runtime_ok, gpu_verified = True, None
    else:
        runtime_ok, gpu_verified = install_laya_requirements(python, install_dir, cfg, allow_cpu=allow_cpu)
    if runtime_ok and needs_laya_openvino_for_setup(cfg) and "requirements-laya-openvino.txt" not in reused:
        if not install_requirements(python, install_dir / "requirements-laya-openvino.txt", optional=True,
                **({"upgrade_tools": False} if "requirements-laya-runtime.txt" in reused else {})):
            log("Optional Laya NPU runtime could not be installed; other verified devices remain available.")
    return runtime_ok, gpu_verified


def _configured_ollama_model_candidates(cfg: dict[str, Any], *, defaults_only: bool = False) -> list[str]:
    from local_ai_hub.features import FeatureSet
    from local_ai_hub.model_retirement import is_retired_model_on_host

    features = FeatureSet(cfg)
    models: list[str] = []
    model_cfg = cfg.get("models", {})
    def append(model: Any) -> None:
        if (isinstance(model, str) and model.strip() and model not in models
                and not is_retired_model_on_host(model)):
            models.append(model)

    if features.tasks:
        for key in ("background_code", "fast_code", "general"):
            append(model_cfg.get(key))
    # Discovery permits configured advisory routes on every tier. A bulk
    # download must not preselect extra models for those routes on small hosts.
    # Shared model IDs already selected above remain available for those roles.
    if features.tasks and not defaults_only:
        if features.complex_text_enabled and any(features.operation_enabled(tool, action) for tool, action in (
            ("local_ai_task", "review"), ("local_ai_repo", "review_diff"),
            ("local_ai_task", "reason"), ("local_ai_repo", "solve"),
            ("local_ai_task", "complete_code"),
        )):
            append(model_cfg.get("heavy_code"))
        if any(features.operation_enabled(tool, action) for tool, action in (
            ("local_ai_task", "reason"), ("local_ai_repo", "solve"), ("local_ai_task", "second_opinion"),
        )):
            append(model_cfg.get("reasoning"))
        if features.operation_enabled("local_ai_task", "speculative_draft"):
            append(model_cfg.get("draft_code"))
        if (cfg.get("agents", {}).get("opencode", True) is True
                and features.operation_enabled("local_ai_work", "submit")):
            append(model_cfg.get("opencode"))
        if features.operation_enabled("local_ai_task", "vision"):
            append(model_cfg.get("vision"))
        if features.subagents and any(features.operation_enabled("local_ai_task", action)
                                       for action in ("explore", "review", "delegate")):
            for profile in cfg.get("ollama_subagents", {}).get("profiles", {}).values():
                if isinstance(profile, dict):
                    append(profile.get("model"))
    if features.embedding_retrieval_enabled and model_cfg.get("embedding_backend") == "ollama":
        append(model_cfg.get("embedding"))
    if features.preprocessing:
        prep = cfg.get("preprocessing", {})
        from local_ai_hub.llama_cpp_runtime import MANAGED_MODEL_ASSETS
        # Registered native preprocessing is provisioned separately even with
        # foreground Ollama enabled; do not download another model/tag here.
        if prep.get("model") not in MANAGED_MODEL_ASSETS:
            append(prep.get("model"))
            if prep.get("cascade_enabled", True):
                append(prep.get("draft_model"))
                append(prep.get("refiner_model"))
    from local_ai_hub.managed_routes import managed_model_names
    llama = cfg.get("llama_cpp", {})
    if (llama.get("mode") == "on" and llama.get("backend") == "cuda"
            and llama.get("managed_with_ollama") is True and cfg.get("ollama", {}).get("enabled") is True):
        native = set(managed_model_names(llama))
        models = [model for model in models if model not in native]
    # Basalt pack identities are provisioned by their own native path. Only
    # explicit distinct provider IDs are excluded; overlapping unnamespaced
    # legacy names may still be intentional Ollama fallbacks.
    from local_ai_hub.basalt_routes import configured_basalt_model_ids
    basalt_ids = configured_basalt_model_ids(cfg, distinct_only=True)
    return [model for model in models if model not in basalt_ids]


def configured_ollama_models(cfg: dict[str, Any]) -> list[str]:
    """Select configured models for an explicitly requested provisioning run."""
    explicit = cfg.get("_setup_ollama_models")
    if explicit is not None:
        candidates = _configured_ollama_model_candidates(cfg)
        return [name for name in candidates if isinstance(explicit, (set, list, tuple)) and name in explicit]
    if cfg.get("features", {}).get("pull_models_during_setup") is True:
        return _configured_ollama_model_candidates(cfg, defaults_only=True)
    return []


def pull_ollama_models(cfg: dict[str, Any]) -> dict[str, Any]:
    models = configured_ollama_models(cfg)
    if "_setup_ollama_models" in cfg:
        models = [model for model in models if model in cfg["_setup_ollama_models"]]
    if not ollama_setup_required(cfg):
        return {"status": "not_selected", "requested": [], "ready": [], "skipped": [], "unavailable": []}
    if not models:
        return {"status": "not_selected", "reason": "no_models_selected_for_provisioning", "requested": [], "ready": [], "skipped": [], "unavailable": []}
    if cfg.get("features", {}).get("pull_models_during_setup") is not True:
        return {"status": "skipped", "requested": [], "ready": [], "skipped": models, "unavailable": []}
    ollama = find_ollama_executable()
    if not ollama:
        log("WARNING: Ollama model downloads requested but the Ollama executable is unavailable.")
        return {"status": "unavailable", "requested": models, "ready": [], "skipped": [], "unavailable": models}
    ready: list[str] = []
    unavailable: list[str] = []
    for model in models:
        try:
            from local_ai_hub.model_distribution import DISTRIBUTION_REGISTRY, ensure_distribution_model
            if model in DISTRIBUTION_REGISTRY:
                dist_res = ensure_distribution_model(model, root=Path.cwd(), allow_download=True)
                if dist_res.get("status") in {"ready", "registered"}:
                    ready.append(model)
                    continue
                else:
                    log(f"WARNING: distribution model provisioning failed: {model}: {dist_res.get('error')}")
            result = run([ollama, "pull", model], check=False, timeout=1800)
            if result.returncode == 0:
                ready.append(model)
            else:
                unavailable.append(model)
                log(f"WARNING: model pull failed (exit={result.returncode}): {model}")
        except Exception as exc:
            unavailable.append(model)
            log(f"WARNING: model pull did not complete: {model}: {exc}")
    return {
        "status": "unavailable" if unavailable and not ready else "partial" if unavailable else "ready",
        "requested": models,
        "ready": ready,
        "skipped": [],
        "unavailable": unavailable,
    }


def provision_native_preprocessing_models(cfg: dict[str, Any], *, skip_download: bool = False) -> dict[str, Any]:
    """Provision independently selected preprocessing artifacts, with no foreground model or Ollama registration."""
    from local_ai_hub.features import FeatureSet
    from local_ai_hub.background_gpu import preprocessing_asset_specs, preprocessing_model_roots
    from local_ai_hub.model_distribution import DISTRIBUTION_REGISTRY
    from local_ai_hub.llama_cpp_runtime import MANAGED_MODEL_ASSETS
    prep = cfg.get("preprocessing", {})
    gpu = cfg.get("background_gpu", {})
    model = prep.get("model")
    native_selected = cfg.get("ollama", {}).get("enabled") is not True or model in MANAGED_MODEL_ASSETS
    if (not native_selected or not FeatureSet(cfg).preprocessing or prep.get("enabled") is False
            or prep.get("disable_llm_card_synthesis") is True or not model
            or not (gpu.get("enabled", True) or gpu.get("cpu_fallback_enabled", False))):
        return {"status": "not_selected", "ready": [], "skipped": [], "unavailable": []}
    specs = preprocessing_asset_specs(cfg, model)
    if not specs:
        return {"status": "unavailable", "ready": [], "skipped": [], "unavailable": [model]}
    roots = preprocessing_model_roots(cfg)
    allow_download = not skip_download and cfg.get("features", {}).get("pull_models_during_setup") is True
    ready, unavailable, skipped = [], [], []
    def valid(path: Path, size: int, digest: str) -> bool:
        try:
            return (path.is_file() and not path.is_symlink() and path.stat().st_size == size
                    and LlamaCppManagedRuntime._sha256(path) == digest)
        except OSError:
            return False
    found = {name: next((root / filename for root in roots if valid(root / filename, size, digest)), None)
             for name, (filename, size, digest) in specs.items()}
    common = next((root for root in roots if all(path is not None and path.parent == root for path in found.values())), None)
    if common is not None:
        return {"status": "ready", "ready": list(specs), "skipped": [], "unavailable": []}
    # Reuse an existing model directory (normally the one canonical store), not
    # a duplicate copy. The direct role needs only a single selected artifact.
    target_root = next((path.parent for path in found.values() if path is not None), roots[0])
    for name, (filename, size, digest) in specs.items():
        path = target_root / filename
        if found[name] is not None and found[name] == path:
            ready.append(name)
            continue
        if not allow_download:
            skipped.append(name)
            continue
        try:
            if path.exists() or path.is_symlink():
                raise RuntimeError("existing preprocessing artifact does not match registered identity")
            target_root.mkdir(parents=True, exist_ok=True)
            if found[name] is not None:
                # A split cache may contain the same artifact on this volume.
                # Link it, never copy or re-download an already valid weight.
                os.link(found[name], path)
            else:
                if shutil.disk_usage(target_root).free < size + 1024**3:
                    raise RuntimeError("insufficient free disk for preprocessing model")
                registered = DISTRIBUTION_REGISTRY.get(name)
                if registered:
                    url = registered["urls"][0]
                else:
                    repo, revision, _filename, _size, _digest = MANAGED_MODEL_ASSETS[name]
                    url = f"https://huggingface.co/{repo}/resolve/{revision}/{filename}?download=true"
                LlamaCppManagedRuntime._download(url, path, digest, size, timeout=60)
            if not valid(path, size, digest):
                raise RuntimeError("preprocessing artifact failed verification")
            ready.append(name)
        except Exception as exc:
            unavailable.append(name)
            log(f"WARNING: native preprocessing model provisioning failed: {name}: {exc}")
    return {"status": "unavailable" if unavailable and not ready else "partial" if unavailable or (ready and skipped)
            else "skipped" if skipped else "ready",
            "ready": ready, "skipped": skipped, "unavailable": unavailable}


def _canonical_previous_codex_transport(raw: bytes | None) -> bytes | None:
    if raw is None:
        return None
    route = json.loads(raw)["mcpServers"]["local-ai"]
    return codex_plugin_transport_bytes(route.get("url") if route.get("type") == "streamable-http" else None)


def write_generated_agent_manifests(
    install_dir: Path, hub_python: Path, serena: Path | None, cfg: dict[str, Any],
    *, installed_codex_transport: bytes | None = None,
    verified_portable_root: Path | None = None,
    recover_owned_generated_conflicts: bool = False,
    reviewed_defaults: bytes | None = None,
) -> str | None:
    from local_ai_hub.setup_generation_receipt import actual_setup_generation_id

    source_install = install_dir.resolve() == SOURCE_ROOT.resolve()
    if reviewed_defaults is not None:
        # Managed setup already activated this payload. Never copy mutable
        # checkout defaults into a running service during agent generation.
        _verified_install_defaults(install_dir, expected=reviewed_defaults)
    elif source_install:
        sync_packaged_defaults(SOURCE_ROOT)
    elif (install_dir / "src" / "local_ai_hub").is_dir() or (install_dir / "defaults.toml").is_file():
        sync_packaged_defaults(install_dir)
    result = _write_current_generated(
        cfg, install_dir, hub_python, serena,
        portable_root=verified_portable_root if verified_portable_root is not None else _verified_portable_source_root(),
        installed_codex_transport=installed_codex_transport,
        recover_owned_generated_conflicts=recover_owned_generated_conflicts,
    )
    if source_install:
        sync_generated_prompt_policies(SOURCE_ROOT)
        # This checkout is also the effective installation. The published
        # profiled assets must not be reset to the portable checkout snapshot.
    log(f"Dynamic skill, manifests, and schemas generated: {install_dir / 'generated'}")
    return actual_setup_generation_id(result)


def _write_current_generated(
    cfg: dict[str, Any], install_dir: Path, hub_python: Path | None = None,
    serena: Path | None = None, **kwargs: Any,
) -> dict[str, list[str]]:
    from local_ai_hub.model_capability_matrix import load_execution_manifest

    source_snapshot = kwargs.pop("source_portable_snapshot", False)
    baseline = dict(kwargs.get("portable_assets") or {})
    source_baseline = {}
    if install_dir.resolve() == SOURCE_ROOT.resolve():
        source_baseline = _in_place_portable_assets(install_dir)
        baseline = {**source_baseline, **baseline}
    if source_snapshot:
        if install_dir.resolve() != SOURCE_ROOT.resolve() or kwargs.get("include_profiled_plugin_assets", True):
            raise ValueError("Portable source publication requires the unprofiled source checkout")
        canonical, updates = _portable_source_publication(install_dir, source_baseline)
        kwargs["portable_source_assets"] = canonical
        kwargs["portable_source_updates"] = updates
    if (kwargs.get("include_profiled_plugin_assets", True)
            and install_dir.resolve() != SOURCE_ROOT.resolve()
            and not (install_dir / "generated/capability-generation.json").exists()
            and not kwargs.get("portable_root")):
        # A fresh portable copy has no installed generation yet. Admit only
        # independently rendered portable bytes, never the target file itself.
        shared = portable_provider_skills(SOURCE_ROOT)
        fresh_baseline = {f"skills/{name}": content for name, content in shared.items()}
        for provider in PROVIDERS:
            fresh_baseline.update({
                f"plugins/{provider}/local-ai-hub/skills/{name}": content
                for name, content in shared.items()
            })
        fresh_baseline.update({
            path.relative_to(SOURCE_ROOT).as_posix(): content
            for path, content in expected_portable_provider_files(SOURCE_ROOT).items()
            if path.relative_to(SOURCE_ROOT).as_posix().startswith("plugins/")
        })
        from tools.verify_agent_handshake import verified_plugin_generation
        for provider in PROVIDERS:
            plugin = SOURCE_ROOT / "plugins" / provider / "local-ai-hub"
            marker, _ = verified_plugin_generation(plugin)
            if marker is not None:
                prefix = f"plugins/{provider}/local-ai-hub/"
                for name in (*marker["files"], "capability-generation.json"):
                    fresh_baseline[prefix + name] = (plugin / name).read_bytes()
        baseline = {**fresh_baseline, **baseline}
    if kwargs.get("include_profiled_plugin_assets", True):
        # The retired setup writer changed two actual plugin files after the
        # previous global generation was sealed. Admit only its exact proven
        # preimages to this single installed publication, not arbitrary edits.
        portable_root = kwargs.get("portable_root")
        incoming = (incoming_codex_portable_preimages(install_dir, portable_root)
                    if portable_root is not None else {})
        if incoming:
            baseline.update(incoming)
        else:
            legacy = legacy_codex_transport_preimages(install_dir)
            if legacy:
                baseline.update(legacy)
                if kwargs.get("installed_codex_transport") is None:
                    kwargs["installed_codex_transport"] = _canonical_previous_codex_transport(legacy[CODEX_MCP])
    if baseline:
        kwargs["portable_assets"] = baseline
    results = write_all_generated(
        {**cfg, "_execution_manifest": load_execution_manifest(cfg)},
        install_dir, hub_python, serena, **kwargs,
    )
    if isinstance(results, dict):
        for path in results.get("recovery", []):
            log(f"Preserved conflicting previously generated assets before regeneration: {path}")
    return results


def _committed_regular_source_blobs(root: Path, git: str, wanted: set[str], limit: int) -> dict[str, bytes]:
    """Read only bounded regular files from one pinned commit of this exact checkout."""
    if not wanted:
        return {}
    committed: dict[str, bytes] = {}
    try:
        # One pinned commit from this exact repository, not a mutable HEAD
        # lookup for each file or a parent repository's unrelated path.
        identity = subprocess.run([git, "-C", str(root), "rev-parse", "--show-toplevel", "HEAD^{commit}"],
                                  capture_output=True, timeout=5, check=False)
        lines = identity.stdout.splitlines()
        if (identity.returncode != 0 or len(lines) != 2 or Path(os.fsdecode(lines[0])).resolve() != root.resolve()
                or re.fullmatch(rb"[0-9a-f]{40}|[0-9a-f]{64}", lines[1]) is None):
            return {}
        revision = lines[1].decode("ascii")
        tree = subprocess.run([git, "-C", str(root), "ls-tree", "-r", "-l", "-z", revision, "--", *sorted(wanted)],
                              capture_output=True, timeout=10, check=False)
        if tree.returncode != 0:
            return {}
        for record in tree.stdout.split(b"\0"):
            if not record:
                continue
            fields, separator, raw_name = record.partition(b"\t")
            parts = fields.split()
            name = os.fsdecode(raw_name)
            if (not separator or name not in wanted or len(parts) != 4 or parts[:2] != [b"100644", b"blob"]
                    or re.fullmatch(rb"[0-9a-f]{40}|[0-9a-f]{64}", parts[2]) is None
                    or not parts[3].isdigit()):
                continue
            size = int(parts[3])
            if not 0 < size <= limit:
                continue
            blob = subprocess.run([git, "-C", str(root), "cat-file", "blob", parts[2].decode("ascii")],
                                  capture_output=True, timeout=5, check=False)
            if blob.returncode == 0 and len(blob.stdout) == size:
                committed[name] = blob.stdout
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}

    return committed


def _committed_generated_skill_preimages(
    root: Path, git: str, shared: dict[str, bytes], baseline: dict[str, bytes],
) -> dict[str, bytes]:
    """Admit stale clean source snapshots only with their committed provider proof."""
    from tools.provider_generation_migration import _bounded_regular

    from local_ai_hub.generated_assets import PORTABLE_PROVIDER_SOURCE_COPIES

    # Generated provider documents and the two exact portable copies only;
    # neither runtime entrypoints nor arbitrary marker paths are admitted.
    managed = {f"skills/{name}" for name in shared
               if name == "local-ai-orchestrator/SKILL.md"
               or name.startswith("local-ai-orchestrator/references/")
               or name == "token-economizer/SKILL.md"
               or f"skills/{name}" in PORTABLE_PROVIDER_SOURCE_COPIES}
    provider_roots = {f"plugins/{provider}/local-ai-hub" for provider in PROVIDERS}
    candidates = {f"{provider}/{name}": (provider, name)
                  for provider in provider_roots for name in managed}
    for provider, relative in (("antigravity", "rules/AGENTS.md"), ("codex", "AGENTS.md")):
        name = f"plugins/{provider}/local-ai-hub/{relative}"
        if name in baseline:
            candidates[name] = (name.rsplit("/"+relative, 1)[0], relative)
    root_token = "skills/token-economizer/SKILL.md"
    # The root orchestrator and its references are not tracked portable
    # snapshots. Only the tracked, shared token skill has provider proof.
    if root_token in baseline:
        candidates[root_token] = ("", root_token)
    working: dict[str, bytes] = {}
    limit = 1024 * 1024
    for name in candidates:
        try:
            current = _bounded_regular(root / name, limit)
        except (OSError, ValueError):
            continue
        if current != baseline.get(name):
            working[name] = current
    if not working:
        return {}

    marker_paths = {f"{provider}/capability-generation.json" for provider, _ in
                    (candidates[name] for name in working) if provider}
    if root_token in working:
        marker_paths.update(f"{provider}/capability-generation.json" for provider in provider_roots)
    wanted = set(working) | marker_paths
    committed = _committed_regular_source_blobs(root, git, wanted, limit)

    def unique_fields(pairs):
        value = {}
        for name, item in pairs:
            if name in value:
                raise ValueError("Duplicate provider marker field")
            value[name] = item
        return value

    proofs: dict[str, dict[str, str]] = {}
    for marker_path in marker_paths:
        raw = committed.get(marker_path)
        if raw is None:
            continue
        try:
            # Even a committed valid marker is not authority when its current
            # copy has been edited, replaced, or linked.
            if _bounded_regular(root / marker_path, limit) != raw:
                continue
            marker = json.loads(raw, object_pairs_hook=unique_fields)
            if (not isinstance(marker, dict)
                    or set(marker) != {"schema_version", "generator_contract", "capability_generation", "files", "content_id"}
                    or type(marker["schema_version"]) is not int or marker["schema_version"] != 1
                    or type(marker["generator_contract"]) is not int or marker["generator_contract"] != 2
                    or not isinstance(marker["capability_generation"], str) or not marker["capability_generation"]
                    or not isinstance(marker["files"], dict) or not 1 <= len(marker["files"]) <= 1024):
                continue
            basis = {key: value for key, value in marker.items() if key != "content_id"}
            digest = hashlib.sha256(json.dumps(basis, sort_keys=True, ensure_ascii=False,
                                               separators=(",", ":")).encode("utf-8")).hexdigest()
            if marker["content_id"] != digest or any(
                not isinstance(name, str) or not name or "\\" in name or "\0" in name
                or name.startswith("/") or ":" in name or ".." in name.split("/")
                or not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None
                for name, value in marker["files"].items()
            ):
                continue
            proofs[marker_path.rsplit("/", 1)[0]] = marker["files"]
        except (OSError, ValueError, UnicodeError, RecursionError):
            continue
    admitted = {}
    for name, current in working.items():
        old = committed.get(name)
        if old is None or old != current:
            continue
        provider, relative = candidates[name]
        digest = hashlib.sha256(old).hexdigest()
        valid = (proofs.get(provider, {}).get(relative) == digest if provider
                 else any(proof.get(relative) == digest for proof in proofs.values()))
        if valid:
            admitted[name] = old
    return admitted


def _in_place_portable_assets(root: Path) -> dict[str, bytes]:
    """Independent portable bytes, never a self-comparison of mutable targets."""
    baseline: dict[str, bytes] = {}
    try:
        shared = portable_provider_skills(root)
        for name, content in shared.items():
            baseline[f"skills/{name}"] = content
            for provider in PROVIDERS:
                baseline[f"plugins/{provider}/local-ai-hub/skills/{name}"] = content
        for path, content in expected_portable_provider_files(root).items():
            name = path.relative_to(root).as_posix()
            if name.startswith(("skills/", "plugins/")):
                baseline[name] = content
    except (OSError, ValueError):
        # A partial/non-source bundle has no inferred portable authority.
        return {}
    # Static entrypoints and portable marker bytes are tracked release data.
    # Compare against HEAD blobs, not against the file being overwritten.
    # This leaves uncommitted/operator edits as conflicts even in a dirty checkout.
    names = [f"plugins/{provider}/local-ai-hub/{entrypoint}" for provider in PROVIDERS
             for entrypoint in ("capability-generation.json", "AGENTS.md", "CLAUDE.md", "GEMINI.md", "rules/AGENTS.md")
             if (root / "plugins" / provider / "local-ai-hub" / entrypoint).is_file()]
    git = shutil.which("git")
    if git:
        baseline.update(_committed_generated_skill_preimages(root, git, shared, baseline))
        for name in names:
            if name in baseline:
                continue
            try:
                blob = subprocess.run([git, "-C", str(root), "show", f"HEAD:{name}"],
                                      capture_output=True, timeout=5, check=False)
                if blob.returncode == 0:
                    baseline[name] = blob.stdout
            except (OSError, subprocess.SubprocessError):
                break
    return baseline


def _portable_source_publication(
    root: Path, baseline: dict[str, bytes],
) -> tuple[dict[str, bytes], dict[str, tuple[bytes | None, bytes]]]:
    """Plan final portable markers and only the exact supplemental source writes."""
    from local_ai_hub.generated_assets import (
        PORTABLE_PROVIDER_MANIFESTS, PORTABLE_PROVIDER_SOURCE_COPIES, _regular_target,
    )
    from tools.provider_generation_migration import _bounded_regular
    from tools.sync_provider_docs import provider_capability_manifests

    expected = expected_portable_provider_files(root)
    version = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8")).get("project", {}).get("version")
    if not isinstance(version, str) or not version.strip():
        raise ValueError("Project version is missing from pyproject.toml")
    limit = 1024 * 1024
    updates: dict[str, tuple[bytes | None, bytes]] = {}
    manifest_changes: dict[str, tuple[bytes, bytes]] = {}
    runtime_overrides: dict[Path, bytes] = {}
    for provider, relative_manifest in PORTABLE_PROVIDER_MANIFESTS.items():
        plugin = f"plugins/{provider}/local-ai-hub"
        for relative in PORTABLE_PROVIDER_SOURCE_COPIES:
            name = f"{plugin}/{relative}"
            path = _regular_target(root, name)
            desired = expected[path]
            current = _bounded_regular(path, limit) if path.is_file() else None
            if current == desired:
                continue
            if current is not None and baseline.get(name) != current:
                raise ValueError(f"managed generation conflict: {name}")
            updates[name] = (current, desired)
        name = f"{plugin}/{relative_manifest}"
        path = _regular_target(root, name)
        current = _bounded_regular(path, limit)
        manifest = json.loads(current)
        if not isinstance(manifest, dict) or manifest.get("name") != "local-ai-hub":
            raise ValueError(f"Provider plugin manifest is not a Local AI Hub manifest: {name}")
        if manifest.get("version") != version:
            manifest["version"] = version
            desired = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
            manifest_changes[name] = (current, desired)
            runtime_overrides[path] = desired
    if manifest_changes:
        git = shutil.which("git")
        committed = _committed_regular_source_blobs(root, git, set(manifest_changes), limit) if git else {}
        for name, pair in manifest_changes.items():
            if committed.get(name) != pair[0]:
                raise ValueError(f"managed generation conflict: {name}")
            updates[name] = pair

    # Both the managed generation and the provider cache verification see the
    # final canonical marker bytes. No later provider-marker writer runs.
    assets = {path.relative_to(root).as_posix(): content
              for path, content in provider_capability_manifests(
                  root, generated_files=expected, runtime_overrides=runtime_overrides,
              ).items()}
    for name in ("plugins/antigravity/local-ai-hub/rules/AGENTS.md", "plugins/codex/local-ai-hub/AGENTS.md"):
        path = _regular_target(root, name)
        if path.is_file():
            assets[name] = expected[path]
    return assets, updates


def build_codex_mcp_entries(install_dir: Path, hub_python: Path, serena: Path | None, cfg: dict[str, Any]) -> dict[str, dict[str, Any]]:
    entries = build_mcp_entries(install_dir, hub_python, serena, "codex", cfg)
    http_cfg = cfg.get("mcp_http", {})
    if not isinstance(http_cfg, dict) or http_cfg.get("enabled") is not True:
        return entries
    port = http_cfg.get("port", 11436)
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError("HTTP MCP port must be an integer between 1 and 65535")
    if "local-ai" in entries:
        entries["local-ai"] = {"url": f"http://127.0.0.1:{port}/mcp"}
    return entries


def _http_mcp_ready(url: str) -> bool:
    """Perform a bounded MCP handshake before switching Codex to HTTP."""
    payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-03-26", "capabilities": {},
        "clientInfo": {"name": "local-ai-setup", "version": "1"},
    }}).encode("utf-8")
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    session = None
    try:
        req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
        with opener.open(req, timeout=2) as response:
            session = response.headers.get("Mcp-Session-Id")
            result = json.loads(response.read(65536))
        return (isinstance(result, dict) and result.get("id") == 1
                and isinstance(result.get("result"), dict)
                and isinstance(result["result"].get("protocolVersion"), str)
                and isinstance(result["result"].get("serverInfo"), dict)
                and result["result"]["serverInfo"].get("name") == "Local AI Hub (compact)"
                and bool(session))
    except (OSError, ValueError, TypeError):
        return False
    finally:
        if session:
            try:
                req = urllib.request.Request(url, headers={"Mcp-Session-Id": session}, method="DELETE")
                with opener.open(req, timeout=2):
                    pass
            except OSError:
                pass


def _agent_component_enabled(
    selections: dict[str, Any] | None, agent: str, component: str, *, default: bool = True
) -> bool:
    if selections is None:
        return default
    return bool(selections.get(f"agent_{agent}_{component}", default))


def _agent_hooks_enabled(
    selections: dict[str, Any] | None, agent: str, *, default: bool = True
) -> bool:
    if selections is None:
        return default
    return bool(selections.get(f"agent_{agent}_hooks", default))


def configure_cursor_global_routes(
    cursor_dir: Path,
    install_dir: Path,
    hub_python: Path,
    serena: Path | None,
    cfg: dict[str, Any],
    backup_enabled: bool,
    agent_components: dict[str, Any] | None,
    manual_actions: list[str],
) -> None:
    """Use Cursor's native plugin route when present; avoid duplicate global MCP/hooks."""
    plugin_present = cursor_hub_plugin_installed(cursor_dir)
    plugin_verified = plugin_present and sync_cursor_plugin_bundle(cursor_dir, backup_enabled, install_dir)
    if plugin_present and not plugin_verified:
        action = f"Cursor local Hub plugin could not be refreshed safely; review {cursor_dir / 'plugins' / 'local' / 'local-ai-hub'}"
        manual_actions.append(action)
        log(f"Manual agent setup required: {action}")
    mcp_path = cursor_dir / "mcp.json"
    hooks_path = cursor_dir / "hooks.json"
    if _agent_component_enabled(agent_components, "cursor", "mcp"):
        if plugin_present:
            if global_hub_mcp_configured(mcp_path):
                removed = False
                if plugin_verified:
                    removed, _detail = retire_owned_json_standalone(
                        install_dir, mcp_path, backup_file=lambda path: backup(path, backup_enabled),
                    )
                if not removed:
                    action = f"Cursor local Hub plugin is installed; standalone Hub MCP remains in {mcp_path}. Review the current route and selected plugin cache"
                    manual_actions.append(action)
                    log(f"Manual agent setup required: {action}")
        else:
            json_mcp_merge(
                mcp_path,
                build_mcp_entries(install_dir, hub_python, serena, "cursor", cfg),
                backup_enabled,
            )
    if _agent_hooks_enabled(agent_components, "cursor"):
        hooks_ok, detail = migrate_retired_provider_hooks(
            "cursor", hooks_path, install_dir, hub_python,
            backup_file=lambda candidate: backup(candidate, backup_enabled),
        )
        if not hooks_ok:
            action = f"Cursor global Hub hooks require review in {hooks_path}: {detail}"
            manual_actions.append(action)
            log(f"Manual agent setup required: {action}")


def configure_copilot_global_routes(
    copilot_dir: Path,
    project_root: Path,
    install_dir: Path,
    hub_python: Path,
    serena: Path | None,
    cfg: dict[str, Any],
    backup_enabled: bool,
    agent_components: dict[str, Any] | None,
    manual_actions: list[str],
) -> None:
    """Prefer an enabled Copilot plugin and avoid duplicate user-level MCP/hooks."""
    plugin_enabled = copilot_hub_plugin_enabled(copilot_dir, project_root)
    if plugin_enabled:
        source = install_dir / "plugins" / "copilot" / "local-ai-hub"
        identity = _plugin_source_identity_summary(source)
        action = "Copilot Hub plugin cache is client-managed and was not inspected or changed; "
        if identity is None:
            action += f"Hub plugin source is missing a valid version or capability marker: {source}"
        else:
            action += f"verify it against {identity}, then refresh it through Copilot's configured plugin source and review host trust"
        manual_actions.append(action)
        log(f"Manual agent setup required: {action}")
    mcp_path = copilot_dir / "mcp-config.json"
    hooks_path = copilot_dir / "hooks" / "local-ai-hub.json"
    if _agent_component_enabled(agent_components, "copilot", "mcp"):
        if plugin_enabled:
            if global_hub_mcp_configured(mcp_path):
                action = f"Copilot Hub plugin is enabled; standalone Hub MCP remains in {mcp_path}. Remove one route after reviewing the current file"
                manual_actions.append(action)
                log(f"Manual agent setup required: {action}")
        else:
            json_mcp_merge(
                mcp_path,
                build_mcp_entries(install_dir, hub_python, serena, "copilot", cfg),
                backup_enabled,
            )
    if _agent_hooks_enabled(agent_components, "copilot"):
        existing_events = copilot_global_hub_hook_events(copilot_dir, project_root)
        external_tool_events = copilot_global_hub_hook_events(
            copilot_dir, project_root, exclude_paths={hooks_path},
        )
        if plugin_enabled and "sessionstart" in existing_events:
            action = (
                "Copilot Hub plugin is enabled; global Hub SessionStart hooks remain in another scope. "
                "Review and remove duplicate hooks manually"
            )
            manual_actions.append(action)
            log(f"Manual agent setup required: {action}")
        duplicate_tool_events = external_tool_events & {"pretooluse", "posttooluse"}
        if duplicate_tool_events:
            events = ", ".join(sorted(duplicate_tool_events))
            action = f"Copilot Hub retired tool hooks already configured for {events}; setup preserves unowned scopes and adds no callbacks"
            manual_actions.append(action)
            log(f"Manual agent setup required: {action}")
        hooks_ok, detail = migrate_retired_provider_hooks(
            "copilot", hooks_path, install_dir, hub_python,
            backup_file=lambda candidate: backup(candidate, backup_enabled),
        )
        if not hooks_ok:
            manual_actions.append(f"Copilot retired tool hooks require review in {hooks_path}: {detail}")


def provider_integration_status(
    agent_names: tuple[str, ...],
    selected_agents: dict[str, bool],
    component_installation: dict[str, dict[str, str]],
    hook_installation: dict[str, str],
    plugin_installation: dict[str, str],
    *,
    batch_error: str | None = None,
    manual_actions_by_provider: dict[str, list[str]] | None = None,
) -> dict[str, dict[str, Any]]:
    """Report setup state separately from host trust, connection, and runtime proof."""
    report: dict[str, dict[str, Any]] = {}
    for name in agent_names:
        selected = bool(selected_agents.get(name, False))
        component_states = component_installation.get(name, {})
        configured_states = [
            *component_states.values(),
            hook_installation.get(name, "not_supported_by_hub_setup"),
            plugin_installation.get(name, "not_supported_by_hub_setup"),
        ]
        if not selected:
            configured = "not_selected"
        elif batch_error:
            configured = "outcome_unknown_after_batch_error"
        elif "failed_or_partial" in configured_states:
            configured = "failed_or_partial"
        elif "configured_with_manual_steps" in configured_states:
            configured = "configured_with_manual_steps"
        elif any(state == "configured" for state in configured_states):
            configured = "configured_by_setup"
        elif "selected_for_manual_install" in configured_states:
            configured = "selected_for_manual_install"
        else:
            configured = "no_components_configured"
        report[name] = {
            "selected_for_setup": selected,
            "configured": configured,
            "components": dict(component_states),
            "installed": "not_observed_by_setup",
            "enabled": "not_observed_by_setup",
            "manual_actions": list((manual_actions_by_provider or {}).get(name, [])),
            "hooks": hook_installation.get(name, "not_supported_by_hub_setup"),
            "plugin": plugin_installation.get(name, "not_supported_by_hub_setup"),
            "trust": "host_controlled_not_observed",
            "connection": "not_probed_by_setup",
            "runtime_verification": "not_run",
        }
    return report


def provider_manual_actions(actions: list[str]) -> dict[str, list[str]]:
    """Attribute setup warnings only to provider identities named in the action."""
    aliases = {
        "codex": ("codex",),
        "claude": ("claude",),
        "gemini": ("gemini",),
        "antigravity": ("antigravity",),
        "cursor": ("cursor",),
        "windsurf": ("windsurf", "cascade"),
        "copilot": ("copilot",),
        "opencode": ("opencode",),
        "devin": ("devin",),
    }
    attributed = {provider: [] for provider in aliases}
    attributed["unattributed"] = []
    for action in actions:
        text = str(action).casefold()
        matches = [
            provider for provider, names in aliases.items()
            if any(re.search(rf"\b{re.escape(name)}\b", text) for name in names)
        ]
        if matches:
            for target in matches:
                attributed[target].append(str(action))
        else:
            attributed["unattributed"].append(str(action))
    return attributed


def provider_setup_component_state(
    selected: bool,
    *,
    batch_error: str | None = None,
    manual_actions: list[str] | None = None,
) -> str:
    """Summarize one provider's setup outcome without borrowing sibling state."""
    if not selected:
        return "not_selected"
    if batch_error:
        return "outcome_unknown_after_batch_error"
    if manual_actions:
        return "configured_with_manual_steps"
    return "configured"


AGENT_PATH_FIELDS = {
    "codex": ("codex", "Codex profile folder", "directory"),
    "claude": ("claude", "Claude settings folder", "directory"),
    "claude_mcp": ("claude", "Claude user MCP configuration", ".json"),
    "gemini": ("gemini", "Gemini CLI profile folder (.gemini layout)", "directory"),
    "antigravity": ("antigravity", "Antigravity profile folder (.gemini layout)", "directory"),
    "cursor": ("cursor", "Cursor profile folder", "directory"),
    "windsurf": ("windsurf", "Windsurf profile folder", "directory"),
    "copilot": ("copilot", "Copilot CLI profile folder", "directory"),
    "devin": ("devin", "Devin Local configuration folder", "directory"),
    "devin_rules": ("devin", "Devin Local global instructions file", ".md"),
    "opencode": ("opencode", "OpenCode configuration folder", "directory"),
}
EXTRA_AGENT_FILE_FIELDS = {
    "extra_mcp_json_paths": "Additional standard MCP JSON files",
    "extra_vscode_mcp_paths": "Additional VS Code MCP JSON files",
}


def _validate_agent_path(value: Any, label: str, kind: str) -> Path:
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise ValueError(f"Invalid agent path for {label}.")
    path = Path(os.path.expandvars(os.path.expanduser(value.strip())))
    if not path.is_absolute() or path == path.parent or ".." in path.parts or _update_transaction_module._has_link_component(path):
        raise ValueError(f"Choose an absolute agent path without links for {label}: {path}")
    if kind == "directory":
        if path.exists() and not path.is_dir():
            raise ValueError(f"Choose an agent profile directory for {label}: {path}")
    elif path.suffix.lower() != kind or (path.exists() and not path.is_file()):
        raise ValueError(f"Choose an agent path ending in {kind} for {label}: {path}")
    return path


def normalize_agent_paths(settings: Any) -> dict[str, str]:
    if not isinstance(settings, dict):
        raise ValueError("Invalid agent path settings.")
    normalized = {}
    for key, value in settings.items():
        if key not in AGENT_PATH_FIELDS:
            raise ValueError(f"Unknown agent path: {key}")
        label, kind = AGENT_PATH_FIELDS[key][1:]
        normalized[key] = "" if value == "" else str(_validate_agent_path(value, label, kind))
    return normalized


def normalize_extra_agent_files(settings: Any) -> dict[str, list[str]]:
    if not isinstance(settings, dict):
        raise ValueError("Invalid extra agent paths.")
    normalized = {}
    for key, paths in settings.items():
        if key not in EXTRA_AGENT_FILE_FIELDS or not isinstance(paths, list):
            raise ValueError(f"Invalid extra agent paths: {key}")
        normalized[key] = list(dict.fromkeys(str(_validate_agent_path(value, EXTRA_AGENT_FILE_FIELDS[key], ".json"))
                                            for value in paths))
    return normalized


def agent_path_overrides(cfg: dict[str, Any]) -> dict[str, Path]:
    return {key: Path(value) for key, value in normalize_agent_paths(cfg.get("agent_paths", {})).items() if value}


def default_agent_paths() -> dict[str, Path]:
    home = Path.home()
    return {
        "codex": Path(os.environ.get("CODEX_HOME") or home / ".codex").expanduser(),
        "claude": Path(os.environ.get("CLAUDE_CONFIG_DIR") or home / ".claude").expanduser(),
        "claude_mcp": home / ".claude.json",
        "gemini": home / ".gemini",
        "antigravity": home / ".gemini",
        "cursor": home / ".cursor",
        "windsurf": home / ".codeium" / "windsurf",
        "copilot": copilot_home(),
        "devin": devin_config_dir(),
        "devin_rules": home / ".devin" / "global_rules.md",
        "opencode": opencode_config_dirs()[0],
    }


def _gemini_targets(agents: dict[str, Any], locations: dict[str, Path]) -> dict[Path, set[str]]:
    targets: dict[Path, set[str]] = {}
    for agent in ("gemini", "antigravity"):
        if not agents.get(agent, True):
            continue
        candidates = [locations[agent]] if agent in locations else [
            home / ".gemini" for home in get_user_homes()
            if home.resolve() == Path.home().resolve() or (home / ".gemini").exists() or home.exists()
        ]
        for path in candidates:
            targets.setdefault(path, set()).add(agent)
    return targets


def _configure_agents_impl(
    install_dir: Path,
    hub_python: Path,
    serena: Path | None,
    cfg: dict[str, Any],
    *,
    include_companion: bool = True,
    agent_components: dict[str, Any] | None = None,
    interactive: bool = False,
    previous_codex_transport: bytes | None = None,
    recover_owned_generated_conflicts: bool = False,
    generation_setup_ids: list[str] | None = None,
    reviewed_defaults: bytes | None = None,
) -> list[str]:
    manual_actions: list[str] = []
    codex_entries = build_codex_mcp_entries(install_dir, hub_python, serena, cfg)
    codex_entry = codex_entries.get("local-ai", {})
    agents_cfg = cfg.get("agents", {})
    locations = agent_path_overrides(cfg)
    codex_homes: list[Path] = []
    if agents_cfg.get("codex", True):
        if "codex" in locations:
            codex_homes.append(locations["codex"])
        else:
            if os.environ.get("CODEX_HOME"):
                codex_homes.append(Path(os.environ["CODEX_HOME"]))
            for u_home in get_user_homes():
                ch = u_home / ".codex"
                if ch.resolve() not in [p.resolve() for p in codex_homes]:
                    codex_homes.append(ch)
    plugin_selected = False
    http_probe_ready: bool | None = None
    selected_transport = _canonical_previous_codex_transport(previous_codex_transport)
    if agents_cfg.get("codex", True) and _agent_component_enabled(agent_components, "codex", "mcp"):
        selected_routes = [
            codex_hub_plugin_enabled(home / "config.toml")
            and not codex_hub_plugin_mcp_override(home / "config.toml")[0]
            for home in codex_homes
        ]
        plugin_selected = any(selected_routes)
        if "url" in codex_entry and selected_routes:
            http_probe_ready = _http_mcp_ready(codex_entry["url"])
            if not http_probe_ready:
                raise RuntimeError("HTTP MCP transport is not ready; Codex configuration was not changed")
        if plugin_selected and http_probe_ready is not False:
            selected_transport = codex_plugin_transport_bytes(codex_entry.get("url") if http_probe_ready else None)
    backup_enabled = bool(cfg.get("setup", {}).get("backup_existing_configs", True))
    # Publish the final selected transport, provider marker and global
    # generation together before activating external provider snapshots.
    generation_id = write_generated_agent_manifests(
        install_dir, hub_python, serena, cfg,
        installed_codex_transport=selected_transport,
        recover_owned_generated_conflicts=recover_owned_generated_conflicts,
        **({"reviewed_defaults": reviewed_defaults} if reviewed_defaults is not None else {}),
    )
    if generation_setup_ids is not None and generation_id is not None:
        generation_setup_ids.append(generation_id)
    # Cursor and Windsurf discover the shared ~/.agents/skills directory too.
    # Keep that shared tree only when every supported consumer is selected;
    # otherwise install for selected clients in their native skill directory.
    standard_skill_tree_enabled = agents_cfg.get("agent_skills_standard", True) and all(
        agents_cfg.get(name, True)
        and _agent_component_enabled(agent_components, name, "skills")
        and name not in locations
        for name in ("codex", "cursor", "windsurf", "devin")
    )
    if standard_skill_tree_enabled:
        for u_home in get_user_homes():
            install_agent_skills(install_dir, u_home / ".agents" / "skills", include_companion=include_companion)
    if agents_cfg.get("codex", True):
        for codex_home in codex_homes:
            if _agent_component_enabled(agent_components, "codex", "skills"):
                install_agent_skills(install_dir, codex_home / "skills", include_companion=include_companion)
            if (
                cfg.get("tool_policy", {}).get("install_global_instructions", True)
                and _agent_component_enabled(agent_components, "codex", "instructions")
            ):
                doc = codex_home / ("AGENTS.override.md" if (codex_home / "AGENTS.override.md").exists() else "AGENTS.md")
                try:
                    merge_global_policy(doc, backup_enabled, cfg=cfg)
                    merge_token_economy_policy(doc, backup_enabled, cfg=cfg)
                    merge_autosetup_policy(doc, backup_enabled, codex_home / "skills")
                except ValueError as exc:
                    manual_action = f"Codex instructions preserved: {doc} ({exc})"
                    manual_actions.append(manual_action)
                    log(f"Manual agent setup required: {manual_action}")
            if _agent_component_enabled(agent_components, "codex", "mcp"):
                codex_config = codex_home / "config.toml"
                explicit_override, standalone_url = codex_hub_plugin_mcp_override(codex_config)
                if explicit_override:
                    # An enabled plugin can intentionally leave its bundled MCP
                    # disabled while a separately configured HTTP route serves it.
                    # Preserve the entire user policy and existing cache in this mode.
                    log(f"Codex bundled Hub MCP explicitly disabled; preserving standalone config and plugin cache: {codex_config}")
                    if "url" not in codex_entry or standalone_url != codex_entry["url"]:
                        manual_action = (
                            f"Codex bundled Hub MCP is explicitly disabled, but the selected HTTP standalone "
                            f"route is not configured in {codex_config}. Existing configuration and plugin cache were preserved."
                        )
                        manual_actions.append(manual_action)
                        log(f"Manual agent setup required: {manual_action}")
                    continue
                if codex_hub_plugin_enabled(codex_config) and "url" in codex_entry:
                    try:
                        codex_mcp_merge(
                            codex_config, codex_entries, backup_enabled,
                            startup_timeout=int(cfg.get("client", {}).get("startup_wait_seconds", 15)) + 15,
                            tool_timeout=int(cfg.get("mcp", {}).get("host_tool_timeout_seconds", 900)),
                            disable_bundled_hub_mcp=True,
                        )
                    except ValueError as exc:
                        manual_action = f"Codex MCP config preserved: {codex_config} ({exc})"
                        manual_actions.append(manual_action)
                        log(f"Manual agent setup required: {manual_action}")
                    continue
                if codex_hub_plugin_enabled(codex_config):
                    cache_ok, cache_detail = refresh_codex_hub_plugin_cache(codex_config, install_dir)
                    if cache_ok:
                        log(cache_detail)
                        retired, retire_detail = retire_owned_codex_standalone(
                            install_dir, codex_config, backup_file=lambda path: backup(path, backup_enabled),
                        )
                        log(retire_detail)
                        if not retired:
                            manual_actions.append(retire_detail)
                    else:
                        requested_route = ("existing verified route (HTTP probe unavailable)"
                                           if http_probe_ready is False else
                                           "HTTP" if "url" in codex_entry else "stdio")
                        manual_action = (
                            f"Codex plugin cache did not verify the requested {requested_route} route: {cache_detail}. "
                            "Existing standalone configuration was preserved pending a verified cutover."
                        )
                        manual_actions.append(manual_action)
                        log(f"Manual agent setup required: {manual_action}")
                else:
                    try:
                        codex_mcp_merge(
                            codex_config, codex_entries, backup_enabled,
                            startup_timeout=int(cfg.get("client", {}).get("startup_wait_seconds", 15)) + 15,
                            tool_timeout=int(cfg.get("mcp", {}).get("host_tool_timeout_seconds", 900)),
                        )
                    except ValueError as exc:
                        manual_action = f"Codex MCP config preserved: {codex_config} ({exc})"
                        manual_actions.append(manual_action)
                        log(f"Manual agent setup required: {manual_action}")
    if agents_cfg.get("claude", True):
        claude_home = locations.get("claude", Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude").expanduser())
        claude_settings = claude_home / "settings.json"
        claude_mcp_config = locations.get("claude_mcp", Path.home() / ".claude.json")
        claude_plugin_enabled = claude_hub_plugin_enabled(claude_settings)
        claude_cache_verified = False
        if claude_plugin_enabled and _agent_component_enabled(agent_components, "claude", "mcp"):
            cache_ok, cache_detail = refresh_claude_hub_plugin_cache(claude_settings, install_dir)
            claude_cache_verified = cache_ok
            if not cache_ok:
                manual_action = f"Claude Hub plugin cache requires review: {cache_detail}"
                manual_actions.append(manual_action)
                log(f"Manual agent setup required: {manual_action}")
            else:
                log(cache_detail)
        if _agent_component_enabled(agent_components, "claude", "skills"):
            install_agent_skills(install_dir, claude_home / "skills", include_companion=include_companion)
        if (
            cfg.get("tool_policy", {}).get("install_global_instructions", True)
            and _agent_component_enabled(agent_components, "claude", "instructions")
        ):
            doc = claude_home / "CLAUDE.md"
            try:
                merge_global_policy(doc, backup_enabled, cfg=cfg)
                merge_token_economy_policy(doc, backup_enabled, cfg=cfg)
            except ValueError as exc:
                if "external block has no ownership record" not in str(exc):
                    raise
                manual_action = f"Claude instructions preserved: {doc} ({exc})"
                manual_actions.append(manual_action)
                log(f"Manual agent setup required: {manual_action}")
        if _agent_component_enabled(agent_components, "claude", "mcp"):
            if claude_plugin_enabled:
                if claude_cache_verified:
                    retired, detail = retire_owned_json_standalone(
                        install_dir, claude_mcp_config, backup_file=lambda path: backup(path, backup_enabled),
                    )
                    log(detail)
                    if not retired:
                        manual_actions.append("Claude: " + detail)
                elif claude_global_hub_mcp_configured(claude_mcp_config):
                    manual_action = (
                        f"Claude standalone MCP remains in {claude_mcp_config}; "
                        "preserved until the selected plugin cache verifies"
                    )
                    manual_actions.append(manual_action)
                    log(f"Manual agent setup required: {manual_action}")
            else:
                json_mcp_merge(
                    claude_mcp_config,
                    build_mcp_entries(install_dir, hub_python, serena, "claude", cfg),
                    backup_enabled,
                )
        if _agent_hooks_enabled(agent_components, "claude") and claude_plugin_enabled:
            if claude_global_hub_hooks_configured(claude_settings):
                manual_action = (
                    f"Claude Hub plugin is enabled; global Hub hooks remain in {claude_settings}. "
                    "Remove duplicate hooks after reviewing the current file"
                )
                manual_actions.append(manual_action)
                log(f"Manual agent setup required: {manual_action}")
        elif _agent_hooks_enabled(agent_components, "claude"):
            retire_owned_noop_tool_hooks(claude_settings, install_dir, hub_python, backup_enabled, host="claude")
            if not sync_claude_session_start_hook(
                claude_settings, install_dir, hub_python, backup_enabled,
            ):
                manual_actions.append(
                    f"Claude SessionStart hook not installed; review and merge manually: "
                    f"{claude_settings}"
                )
            if not sync_claude_subagent_start_hook(
                claude_settings, install_dir, hub_python, backup_enabled,
            ):
                manual_actions.append(
                    f"Claude SubagentStart hook not installed; review and merge manually: "
                    f"{claude_settings}"
                )
    for g_dir, owners in _gemini_targets(agents_cfg, locations).items():
        scoped = dict(agent_components or {})
        for other in {"gemini", "antigravity"} - owners:
            for component in ("mcp", "skills", "instructions", "hooks", "plugin"):
                scoped[f"agent_{other}_{component}"] = False
        configure_gemini_instance(
            g_dir, install_dir, hub_python, serena, cfg, backup_enabled, include_companion,
            agent_components=scoped, manual_actions=manual_actions, interactive=interactive,
        )
    # Additional MCP hosts with their documented user-level skills and rules.
    if agents_cfg.get("cursor", True):
        cursor_dir = locations.get("cursor", Path.home() / ".cursor")
        if _agent_component_enabled(agent_components, "cursor", "skills") and not standard_skill_tree_enabled:
            install_agent_skills(install_dir, cursor_dir / "skills", include_companion=include_companion)
        if (
            cfg.get("tool_policy", {}).get("install_global_instructions", True)
            and _agent_component_enabled(agent_components, "cursor", "instructions")
        ):
            cursor_rule = cursor_dir / "rules" / "local-ai-hub.mdc"
            if ensure_cursor_rule_frontmatter(cursor_rule, backup_enabled):
                merge_global_policy(cursor_rule, backup_enabled, cfg=cfg)
                merge_token_economy_policy(cursor_rule, backup_enabled, cfg=cfg)
            elif _ADOPT_UNOWNED_HUB_BLOCKS:
                # Preserve user-owned frontmatter, but refresh explicitly adopted Hub blocks.
                merge_global_policy(cursor_rule, backup_enabled, cfg=cfg)
                merge_token_economy_policy(cursor_rule, backup_enabled, cfg=cfg)
                manual_actions.append(
                    f"Cursor rule frontmatter ownership is unclear and was preserved; "
                    f"Hub instruction blocks were refreshed: {cursor_rule}"
                )
            else:
                manual_actions.append(
                    f"Cursor rule frontmatter ownership is unclear and was preserved: {cursor_rule}. "
                    "Adopt its marked Hub blocks or merge the instructions manually."
                )
        configure_cursor_global_routes(
            cursor_dir, install_dir, hub_python, serena, cfg, backup_enabled,
            agent_components, manual_actions,
        )
    if agents_cfg.get("windsurf", True):
        windsurf_dir = locations.get("windsurf", Path.home() / ".codeium" / "windsurf")
        if _agent_component_enabled(agent_components, "windsurf", "skills") and not standard_skill_tree_enabled:
            install_agent_skills(install_dir, windsurf_dir / "skills", include_companion=include_companion)
        if (
            cfg.get("tool_policy", {}).get("install_global_instructions", True)
            and _agent_component_enabled(agent_components, "windsurf", "instructions")
        ):
            manual_action = merge_windsurf_global_policy(
                windsurf_dir / "memories" / "global_rules.md", install_dir, backup_enabled
            )
            if manual_action:
                manual_actions.append(manual_action)
                log(f"Manual agent setup required: {manual_action}")
        if _agent_component_enabled(agent_components, "windsurf", "mcp"):
            json_mcp_merge(windsurf_dir / "mcp_config.json", build_mcp_entries(install_dir, hub_python, serena, "windsurf", cfg), backup_enabled)
        if _agent_hooks_enabled(agent_components, "windsurf"):
            hook_path = windsurf_dir / "hooks.json"
            if not sync_windsurf_policy_hooks(hook_path, install_dir, hub_python, backup_enabled):
                manual_actions.append(f"Windsurf policy hooks not installed; review and merge manually: {hook_path}")
    if agents_cfg.get("copilot", True):
        copilot_dir = locations.get("copilot", copilot_home())
        if _agent_component_enabled(agent_components, "copilot", "skills"):
            install_agent_skills(install_dir, copilot_dir / "skills", include_companion=include_companion)
        if (
            cfg.get("tool_policy", {}).get("install_global_instructions", True)
            and _agent_component_enabled(agent_components, "copilot", "instructions")
        ):
            merge_global_policy(copilot_dir / "copilot-instructions.md", backup_enabled, cfg=cfg)
            merge_token_economy_policy(copilot_dir / "copilot-instructions.md", backup_enabled, cfg=cfg)
        configure_copilot_global_routes(
            copilot_dir, Path.cwd(), install_dir, hub_python, serena, cfg,
            backup_enabled, agent_components, manual_actions,
        )

    if agents_cfg.get("devin", False):
        devin_dir = locations.get("devin", devin_config_dir())
        if _agent_hooks_enabled(agent_components, "devin"):
            retire_owned_noop_tool_hooks(devin_dir / "config.json", install_dir, hub_python, backup_enabled, host="devin")
        plugin_route = bool(agents_cfg.get("devin_plugin_route", False))
        if (
            _agent_component_enabled(agent_components, "devin", "skills")
            and not standard_skill_tree_enabled and not plugin_route
        ):
            install_agent_skills(install_dir, devin_dir / "skills", include_companion=include_companion)
        if (
            cfg.get("tool_policy", {}).get("install_global_instructions", True)
            and _agent_component_enabled(agent_components, "devin", "instructions")
        ):
            doc = locations.get("devin_rules", Path.home() / ".devin" / "global_rules.md")
            try:
                merge_global_policy(doc, backup_enabled, cfg=cfg)
                merge_token_economy_policy(doc, backup_enabled, cfg=cfg)
            except ValueError as exc:
                if "external block has no ownership record" not in str(exc):
                    raise
                action = f"Devin Local instructions preserved: {doc} ({exc})"
                manual_actions.append(action)
                log(f"Manual agent setup required: {action}")
        if _agent_component_enabled(agent_components, "devin", "mcp"):
            mcp_path = devin_dir / "mcp_config.json" if "devin" in locations else devin_mcp_config_path()
            if plugin_route:
                plugin_source = install_dir / "plugins" / "devin" / "local-ai-hub"
                identity = _plugin_source_identity_summary(plugin_source)
                if identity is None:
                    action = f"Devin Local plugin install blocked: missing a valid source version or capability marker at {plugin_source}"
                else:
                    action = (
                        "Devin Local plugin cache is client-managed and was not inspected or changed; "
                        f"{identity}. Refresh/reinstall and review host trust with `devin plugins install --local {plugin_source}`"
                    )
                manual_actions.append(action)
                log(f"Manual agent setup required: {action}")
                if global_hub_mcp_configured(mcp_path):
                    duplicate = (
                        f"Devin Local standalone Hub MCP remains in {mcp_path}; remove that managed route "
                        "after confirming the plugin works"
                    )
                    manual_actions.append(duplicate)
                    log(f"Manual agent setup required: {duplicate}")
            else:
                json_mcp_merge(
                    mcp_path,
                    build_mcp_entries(install_dir, hub_python, serena, "devin", cfg),
                    backup_enabled,
                )
    if agents_cfg.get("opencode", True):
        for oc_dir in [locations["opencode"]] if "opencode" in locations else opencode_config_dirs():
            if _agent_component_enabled(agent_components, "opencode", "skills"):
                install_agent_skills(install_dir, oc_dir / "skills", include_companion=include_companion)
            if (
                cfg.get("tool_policy", {}).get("install_global_instructions", True)
                and _agent_component_enabled(agent_components, "opencode", "instructions")
            ):
                doc = oc_dir / "AGENTS.md"
                try:
                    merge_global_policy(doc, backup_enabled, cfg=cfg)
                    merge_token_economy_policy(doc, backup_enabled, cfg=cfg)
                except ValueError as exc:
                    if "external block has no ownership record" not in str(exc):
                        raise
                    manual_action = f"OpenCode instructions preserved: {doc} ({exc})"
                    manual_actions.append(manual_action)
                    log(f"Manual agent setup required: {manual_action}")
            if _agent_component_enabled(
                agent_components, "opencode", "plugin",
                default=bool(agents_cfg.get("opencode_plugin_route", True)),
            ):
                plugin_config = oc_dir / "opencode.json"
                existing_mcp_paths = opencode_hub_mcp_paths(oc_dir)
                existing_plugin_paths = opencode_hub_plugin_paths(oc_dir)
                if existing_mcp_paths:
                    refreshable_route = (
                        len(existing_mcp_paths) == 1
                        and existing_mcp_paths[0].suffix.lower() == ".json"
                        and _opencode_direct_hub_mcp_server_name(existing_mcp_paths[0]) == "local-ai-hub"
                        and (not existing_plugin_paths or existing_plugin_paths == existing_mcp_paths)
                    )
                    if refreshable_route:
                        plugin_config = existing_mcp_paths[0]
                        if not sync_opencode_plugin_config(
                            plugin_config, install_dir, hub_python, cfg, backup_enabled,
                        ):
                            manual_action = f"OpenCode Hub plugin requires a manual merge in {plugin_config}"
                            manual_actions.append(manual_action)
                            log(f"Manual agent setup required: {manual_action}")
                    else:
                        manual_action = (
                            "OpenCode standalone Hub MCP already exists in "
                            f"{', '.join(str(path) for path in existing_mcp_paths)}; "
                            "plugin route was preserved and not added to avoid duplicate tools"
                        )
                        manual_actions.append(manual_action)
                        log(f"Manual agent setup required: {manual_action}")
                elif existing_plugin_paths:
                    # JSON configs can be merged transactionally with per-key rollback.
                    # Keep JSONC and multiple-config cases untouched because rewriting
                    # them could discard comments or create a competing plugin route.
                    if len(existing_plugin_paths) == 1 and existing_plugin_paths[0].suffix.lower() == ".json":
                        plugin_config = existing_plugin_paths[0]
                        if not sync_opencode_plugin_config(
                            plugin_config, install_dir, hub_python, cfg, backup_enabled,
                        ):
                            manual_action = f"OpenCode Hub plugin requires a manual merge in {plugin_config}"
                            manual_actions.append(manual_action)
                            log(f"Manual agent setup required: {manual_action}")
                    else:
                        log(
                            "OpenCode Hub plugin already registered in "
                            f"{', '.join(str(path) for path in existing_plugin_paths)}; preserved"
                        )
                elif not sync_opencode_plugin_config(
                    plugin_config, install_dir, hub_python, cfg, backup_enabled,
                ):
                    manual_action = f"OpenCode Hub plugin requires a manual merge in {plugin_config}"
                    manual_actions.append(manual_action)
                    log(f"Manual agent setup required: {manual_action}")
            elif _agent_component_enabled(agent_components, "opencode", "mcp"):
                existing_mcp_paths = opencode_hub_mcp_paths(oc_dir)
                existing_plugin_paths = opencode_hub_plugin_paths(oc_dir)
                if existing_mcp_paths:
                    manual_action = (
                        "OpenCode standalone Hub MCP already exists in "
                        f"{', '.join(str(path) for path in existing_mcp_paths)}; "
                        "existing route was preserved"
                    )
                    manual_actions.append(manual_action)
                    log(f"Manual agent setup required: {manual_action}")
                elif existing_plugin_paths:
                    manual_action = (
                        "OpenCode Hub plugin already exists in "
                        f"{', '.join(str(path) for path in existing_plugin_paths)}; "
                        "standalone MCP route was not added to avoid duplicate tools"
                    )
                    manual_actions.append(manual_action)
                    log(f"Manual agent setup required: {manual_action}")
                else:
                    opencode_mcp_merge(
                        oc_dir / "opencode.json", install_dir, hub_python, cfg, backup_enabled,
                    )

    # Escape hatch for any MCP host/build whose config path differs from
    # the common defaults above. Users provide explicit paths, so setup never guesses
    # at vendor-specific locations or overwrites unrelated files.
    generic_entries = build_mcp_entries(install_dir, hub_python, serena, "generic", cfg)
    for raw in agents_cfg.get("extra_mcp_json_paths", []) or []:
        if str(raw).strip():
            json_mcp_merge(expand(str(raw)), generic_entries, backup_enabled)
    for raw in agents_cfg.get("extra_vscode_mcp_paths", []) or []:
        if str(raw).strip():
            vscode_mcp_merge(expand(str(raw)), generic_entries, backup_enabled)
    return manual_actions


def configure_agents(
    install_dir: Path,
    hub_python: Path,
    serena: Path | None,
    cfg: dict[str, Any],
    *,
    include_companion: bool = True,
    agent_components: dict[str, Any] | None = None,
    interactive: bool = False,
    previous_codex_transport: bytes | None = None,
    recover_owned_generated_conflicts: bool = False,
    generation_setup_ids: list[str] | None = None,
    reviewed_defaults: bytes | None = None,
) -> list[str]:
    global _ACTIVE_INSTALL_ROOT
    previous_root = _ACTIVE_INSTALL_ROOT
    candidate_root = Path(install_dir)
    _ACTIVE_INSTALL_ROOT = candidate_root if candidate_root.is_dir() else None
    if _ACTIVE_INSTALL_ROOT is not None:
        write_install_manifest(_ACTIVE_INSTALL_ROOT)
    try:
        return _configure_agents_impl(
            install_dir, hub_python, serena, cfg,
            include_companion=include_companion,
            agent_components=agent_components,
            interactive=interactive,
            previous_codex_transport=previous_codex_transport,
            recover_owned_generated_conflicts=recover_owned_generated_conflicts,
            **({"reviewed_defaults": reviewed_defaults} if reviewed_defaults is not None else {}),
            **({"generation_setup_ids": generation_setup_ids} if generation_setup_ids is not None else {}),
        )
    finally:
        _ACTIVE_INSTALL_ROOT = previous_root



def select_config_source(
    explicit: Path | None, install_dir_override: Path | None = None,
) -> tuple[Path, dict[str, Any], Path]:
    """Resolve config for idempotent installs.

    A normal rerun preserves the config already living in the install directory.
    Passing --config is explicit replacement/import intent and therefore wins.
    Legacy config migration is limited to an existing installation update.
    """
    if explicit is not None:
        source = explicit.expanduser()
    else:
        local_config = SOURCE_ROOT / "config.toml"
        example_config = SOURCE_ROOT / "config.toml.example"
        source = (local_config if local_config.is_file() else example_config).expanduser()

    def installed_config_path(raw_config: dict[str, Any]) -> Path | None:
        raw_setup = raw_config.get("setup", {})
        if not isinstance(raw_setup, dict):
            raise ValueError("config setup must be a table")
        install_value = raw_setup.get("install_dir", "~/.local-ai-hub")
        if not isinstance(install_value, str) or not install_value.strip() or "\x00" in install_value:
            return None
        return expand(install_value) / "config.toml"

    def existing_install(installed_config: Path | None) -> bool:
        if installed_config is None or installed_config.is_symlink() or not installed_config.is_file():
            return False
        entrypoint = installed_config.parent / "tools" / "service.py"
        return entrypoint.is_file() and not entrypoint.is_symlink()

    if source.name != "config.toml.example":
        if _update_transaction_module._has_link_component(source) or not source.is_file():
            raise ValueError(f"config source must be a regular file: {source}")
        source = source.resolve()
        raw = tomllib.loads(source.read_text(encoding="utf-8"))
        installed = installed_config_path(raw)
        if explicit is None and installed is not None and installed.is_file() and installed != source:
            if installed.is_symlink():
                raise ValueError(f"installed config must be a regular file: {installed}")
            source = installed
            raw = tomllib.loads(source.read_text(encoding="utf-8"))
            installed = installed_config_path(raw)
    else:
        installed = None
    cfg = read_setup_config(source, installed.parent if existing_install(installed) else None)
    install_dir = expand(cfg.get("setup", {}).get("install_dir", "~/.local-ai-hub"))
    installed = install_dir / "config.toml"
    if explicit is None and installed.exists() and installed != source:
        if installed.is_symlink():
            raise ValueError(f"installed config must be a regular file: {installed}")
        source = installed
        cfg = read_setup_config(source, installed.parent if existing_install(installed) else None)
    if install_dir_override is not None:
        if not install_dir_override.is_absolute():
            raise ValueError("--install-dir must be absolute")
        install_dir = expand(str(install_dir_override))
        cfg.setdefault("setup", {})["install_dir"] = str(install_dir)
    return source, cfg, install_dir


def validate_install_root_migration(
    migration_from: Path, config_source: Path, cfg: dict[str, Any], install_dir: Path,
    *, source_root: Path,
) -> Path:
    """Validate an explicit install-root transfer without touching the old install or state."""
    if not migration_from.is_absolute():
        raise ValueError("--migrate-from must be absolute")
    old_root = expand(str(migration_from))
    target_path = install_dir
    old_config = old_root / "config.toml"
    old_manifest = old_root / INSTALL_MANIFEST_NAME
    state_dir = expand(str(cfg.get("server", {}).get("state_dir", install_dir / "state")))
    source = source_root.resolve()
    home = Path.home().resolve()

    if not old_root.is_absolute() or old_root.resolve() == target_path.resolve():
        raise ValueError("installation migration requires distinct absolute source and target roots")
    if _update_transaction_module._has_link_component(old_root):
        raise ValueError("migration source contains a symlink or junction")
    if _update_transaction_module._has_link_component(target_path):
        raise ValueError("migration target contains a symlink or junction")
    target = target_path.resolve()
    state_dir = state_dir.resolve()
    if (not old_root.is_dir() or _update_transaction_module._has_link_component(old_config)
            or not old_config.is_file()):
        raise ValueError("migration source must contain a regular installed config.toml")
    if old_manifest.is_symlink() or not old_manifest.is_file():
        raise ValueError("migration source has no regular verified install ownership manifest")
    if config_source.resolve() != old_config.resolve():
        raise ValueError("--config must identify the migration source's installed config.toml")
    if target.exists() or target.is_symlink():
        raise ValueError("migration target must not exist; existing files are never adopted or overwritten")

    def overlaps(left: Path, right: Path) -> bool:
        return left == right or left.is_relative_to(right) or right.is_relative_to(left)

    if target == home or overlaps(target, source) or overlaps(target, state_dir):
        raise ValueError("migration target overlaps the source checkout, state directory, or user home")
    if overlaps(target, old_root):
        raise ValueError("migration target overlaps the existing installation")

    old_cfg = load_hub_config(str(old_config), probe_hardware=False)
    old_configured_root = expand(str(old_cfg.get("setup", {}).get("install_dir", "~/.local-ai-hub")))
    old_state_dir = expand(str(old_cfg.get("server", {}).get("state_dir", old_root / "state"))).resolve()
    if old_configured_root != old_root.resolve():
        raise ValueError("migration source config does not identify its installed root")
    if old_state_dir != state_dir:
        raise ValueError("migration must retain the exact configured state directory")
    if (cfg.get("setup", {}).get("install_service", True) is not True
            or cfg.get("headless", {}).get("enabled", True) is not True):
        raise ValueError("installation migration requires the persistent service to remain enabled")
    identity = read_install_identity(old_root)
    service_marker = state_dir / "service.managed"
    if service_marker.is_symlink() or not service_marker.is_file():
        raise ValueError("migration requires an existing managed service registration")
    owner_status = inspect_setup_state_ownership(state_dir, identity)
    if owner_status != "claimed":
        raise ValueError("migration source does not prove ownership of the configured state")
    for path in (old_root / "tools" / "service.py", old_root / ".venv"):
        if (_update_transaction_module._has_link_component(path)
                or not (path.is_dir() if path.name == ".venv" else path.is_file())):
            raise ValueError("migration source lacks a safe managed service runtime")
    return old_root.resolve()


def read_setup_config(source: Path, installed_root: Path | None) -> dict[str, Any]:
    """Resolve one-time migrations on a copy; selection never rewrites live TOML."""
    if installed_root is None:
        return load_hub_config(str(source))
    with tempfile.TemporaryDirectory(prefix="local-ai-hub-config-review-") as temporary:
        candidate = Path(temporary).resolve() / "config.toml"
        shutil.copy2(source, candidate)
        runtime = installed_root / "config.runtime.toml"
        if _update_transaction_module._has_link_component(runtime):
            raise ValueError(f"Installed runtime configuration is linked: {runtime}")
        if runtime.exists():
            shutil.copy2(runtime, candidate.parent / "config.runtime.toml")
        defaults = SOURCE_ROOT / "defaults.toml"
        if defaults.is_file():
            shutil.copy2(defaults, candidate.parent / "defaults.toml")
        run_config_migrations(candidate)
        return load_hub_config(str(candidate))


def fresh_native_text_plan(raw: dict[str, Any], effective: dict[str, Any], install_dir: Path,
                           *, allow_download: bool) -> dict[str, Any]:
    """Select an optional exact native candidate for a fresh, unowned provider only."""
    if not allow_download or any((install_dir / item).exists() or (install_dir / item).is_symlink()
                                 for item in ("config.toml", "config.runtime.toml", "tools/service.py")):
        return {}
    features = effective.get("features", {})
    if (features.get("pull_models_during_setup") is not True or features.get("tasks") is False
            or features.get("local_models") is False or effective.get("hardware", {}).get("auto_tune") is False
            or effective.get("ollama", {}).get("enabled") is True or effective.get("basalt", {}).get("enabled") is True
            or effective.get("smart_ollama", {}).get("enabled") is True):
        return {}
    roles = {"provider", "background_code", "fast_code", "heavy_code", "reasoning", "general", "draft_code",
             "vision", "opencode", "compression_fallback", "context_relevance_model"}
    if (roles.intersection(raw.get("models", {}))
            or set(raw.get("llama_cpp", {})) - {"model_load_timeout_seconds"}
            or raw.get("ollama")
            or {"models", "model", "pack", "python", "executable"}.intersection(raw.get("basalt", {}))
            or raw.get("smart_ollama")
            or any(raw.get(table) for table in ("scheduler", "model_execution", "ollama_subagents"))):
        return {}
    from local_ai_hub.hardware import native_only_cuda_text_plan
    plan = native_only_cuda_text_plan(effective.get("_hardware", {}))
    if not plan:
        return {}
    # Existing optional policy values survive candidate selection; the named
    # vision role is empty, so a true vision feature preference cannot expose
    # an unmapped native vision model.
    if "vision" in raw.get("features", {}):
        plan["configuration"]["features"].pop("vision", None)
    if "model_load_timeout_seconds" in raw.get("llama_cpp", {}):
        plan["configuration"]["llama_cpp"].pop("model_load_timeout_seconds", None)
    # Basalt distribution is review-only until artifact provisioning and local
    # scheduler acceptance exist. Do not select or download it in this plan.
    from local_ai_hub.basalt_distribution import registered_basalt_install_candidate
    basalt = registered_basalt_install_candidate(effective.get("_hardware", {}),
        requested_profile=str(effective.get("hardware", {}).get("profile", "auto")))
    if basalt:
        plan["basalt_candidate"] = basalt
    return plan


def basalt_setup_paths(args: argparse.Namespace) -> dict[str, Path]:
    """One-shot explicit CLI prerequisite choices; never persisted as Hub roles."""
    required = {"uv_executable": "basalt_uv", "python_executable": "basalt_python",
                "cuda_dll_dir": "basalt_cuda_dir", "models_root": "basalt_models_root"}
    optional = {"existing_pack": "basalt_existing_pack", "existing_archive": "basalt_existing_archive"}
    values = {key: getattr(args, flag, None) for key, flag in {**required, **optional}.items()}
    if not getattr(args, "provision_basalt", False):
        if any(value is not None for value in values.values()):
            raise ValueError("Basalt prerequisite arguments require --provision-basalt")
        return {}
    if any(getattr(args, key, False) for key in ("skip_model_pull", "ollama_model", "generate_only", "full_reinstall", "host_project_root", "host_adapter")):
        raise ValueError("--provision-basalt requires normal fresh setup with selected native model provisioning")
    if any(values[key] is None for key in required):
        raise ValueError("--provision-basalt requires explicit --basalt-uv, --basalt-python, --basalt-cuda-dir and --basalt-models-root paths")
    from local_ai_hub.basalt_provision import _absolute_local, validate_basalt_local_prerequisites
    paths = {key: _absolute_local(Path(value), exists=key in optional) for key, value in values.items() if value is not None}
    validate_basalt_local_prerequisites(uv_executable=paths["uv_executable"], python_executable=paths["python_executable"], cuda_dll_dir=paths["cuda_dll_dir"])
    if paths["models_root"].exists() and not paths["models_root"].is_dir():
        raise ValueError("Basalt models root must be a directory")
    return paths


def provision_basalt_for_setup(cfg: dict[str, Any], *, native_fallback_ready: bool) -> dict[str, Any]:
    request = cfg.get("_setup_basalt_provision")
    if not request:
        return {"status": "not_selected", "provisioned": False, "physically_qualified": False}
    if not native_fallback_ready:
        return {"status": "unavailable", "provisioned": False, "physically_qualified": False,
                "error": "Native CUDA fallback provisioning did not succeed"}
    from local_ai_hub.basalt_provision import provision_basalt_reference
    try:
        return provision_basalt_reference(**request)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        return {"status": "unavailable", "provisioned": False, "physically_qualified": False,
                "error": str(exc) or type(exc).__name__}


def apply_fresh_native_text_plan(path: Path, plan: dict[str, Any]) -> None:
    """Persist just the selected plan into a disposable reviewed config."""
    changes = plan["configuration"]
    raw_text = path.read_text(encoding="utf-8")
    raw = tomllib.loads(raw_text)
    lines = raw_text.splitlines(keepends=True)
    for table, values in changes.items():
        for key, value in values.items():
            _set_table_value(lines, table, key, value)
    rendered = "".join(lines)
    from local_ai_hub.config import deep_merge
    if tomllib.loads(rendered) != deep_merge(raw, changes):
        raise ValueError("Unable to preserve the fresh native model configuration layout")
    path.write_text(rendered, encoding="utf-8")


@contextmanager
def prepared_setup_config(
    args: argparse.Namespace, config_source: Path, cfg: dict[str, Any], install_dir: Path,
):
    """Validate the exact config to publish without changing the installed files."""
    persistent = copy.deepcopy(cfg)
    selection = (
        dict(getattr(args, "persisted_setup_choices", {}))
        if getattr(args, "persist_config_choices", False) else {}
    )
    persistent_args = copy.copy(args)
    for key in vars(persistent_args):
        if key.startswith("skip_"):
            setattr(persistent_args, key, None)
    if getattr(args, "no_backup_existing_state", False):
        persistent.setdefault("setup", {})["backup_existing_configs"] = False
    apply_setup_choices(persistent_args, persistent, selection)
    changes = {
        table: {key: value for key, value in values.items() if cfg.get(table, {}).get(key) != value}
        for table, values in persistent.items()
        if isinstance(values, dict) and not table.startswith("_")
    }
    explicit_keys = getattr(args, "explicit_setup_choice_keys", None)
    if explicit_keys is not None:
        allowed_fields = _setup_wizard_module.config_fields_for_choices(explicit_keys)
        if getattr(args, "no_backup_existing_state", False):
            allowed_fields.add(("setup", "backup_existing_configs"))
        changes = {
            table: {key: value for key, value in values.items() if (table, key) in allowed_fields}
            for table, values in changes.items()
        }
    runtime = install_dir / "config.runtime.toml"
    if _update_transaction_module._has_link_component(runtime):
        raise ValueError(f"Installed runtime configuration contains a symlink or junction: {runtime}")
    runtime_bytes = runtime.read_bytes() if runtime.exists() else None
    runtime_config = tomllib.loads(runtime_bytes.decode("utf-8")) if runtime_bytes is not None else {}
    for table, values in changes.items():
        for key, value in values.items():
            override = runtime_config.get(table, {})
            if key in override and override[key] != value:
                raise ValueError(
                    f"An active runtime override controls {table}.{key}; update it before changing this installer choice."
                )
    with tempfile.TemporaryDirectory(prefix="local-ai-hub-setup-config-") as temporary:
        prepared = Path(temporary).resolve() / "config.toml"
        shutil.copy2(config_source, prepared)
        if runtime_bytes is not None:
            (prepared.parent / "config.runtime.toml").write_bytes(runtime_bytes)
        run_config_migrations(prepared)
        lines = prepared.read_text(encoding="utf-8").splitlines(keepends=True)
        if getattr(args, "install_dir", None) is not None:
            _set_table_value(lines, "setup", "install_dir", str(install_dir))
        for table, values in changes.items():
            for key, value in values.items():
                _set_table_value(lines, table, key, value)
        prepared.write_text("".join(lines), encoding="utf-8")
        source_defaults = SOURCE_ROOT / "defaults.toml"
        if source_defaults.is_file():
            shutil.copy2(source_defaults, prepared.parent / "defaults.toml")
        effective = load_hub_config(str(prepared))
        native_plan = fresh_native_text_plan(tomllib.loads(prepared.read_text(encoding="utf-8")), effective, install_dir,
            allow_download=not getattr(args, "skip_model_pull", False) and not getattr(args, "ollama_model", None))
        basalt_paths = basalt_setup_paths(args)
        if basalt_paths and not native_plan.get("basalt_candidate"):
            raise ValueError("Basalt provisioning requires an exact compatible fresh native candidate and model provisioning opt-in")
        if native_plan:
            apply_fresh_native_text_plan(prepared, native_plan)
            effective = load_hub_config(str(prepared))
            log("Selected native CUDA models for on-demand loading: " + ", ".join(native_plan["assets"]) +
                f" ({sum(item['size_bytes'] for item in native_plan['assets'].values()) / 1024**3:.2f} GiB weights).")
            if "basalt_candidate" in native_plan:
                log("Registered Basalt STQ3 candidate requires separate provisioning and local scheduler acceptance; using native CUDA fallback for now.")
        target = expand(str(effective.get("setup", {}).get("install_dir", install_dir)))
        if target != install_dir:
            raise ValueError("The effective configuration changes the reviewed installation directory")
        state = expand(str(effective.get("server", {}).get("state_dir", install_dir / "state")))
        validate_install_paths(install_dir, state, source_root=SOURCE_ROOT)
        if basalt_paths:
            candidate = native_plan["basalt_candidate"]
            for key, registry_key in (("existing_pack", "pack"), ("existing_archive", "runtime")):
                if key in basalt_paths and basalt_paths[key].name != candidate[registry_key]["filename" if registry_key == "pack" else "archive"]:
                    raise ValueError("Explicit existing Basalt artifact must match the pinned filename")
            effective["_setup_basalt_provision"] = {**basalt_paths, "hardware": effective["_hardware"],
                "requested": True, "allow_download": True,
                "requested_profile": str(effective.get("hardware", {}).get("profile", "auto")),
                "runtime_root": state / "runtime"}
            log("Selected optional Basalt provisioning: exact pinned pack and runtime; native CUDA fallback will remain configured. No inference qualification during setup.")
        if effective.get("mcp_http", {}).get("enabled") and (
            effective["mcp_http"].get("port", 11436) == effective.get("server", {}).get("port", 11435)
        ):
            raise ValueError("The Hub API and standalone MCP HTTP endpoint must use different ports")
        if getattr(args, "ollama_model", None):
            if args.skip_model_pull:
                raise ValueError("--ollama-model cannot be combined with --skip-model-pull or disabled model downloads")
            if not ollama_setup_required(effective):
                raise ValueError("--ollama-model requires an enabled Ollama setup route")
            if effective.get("features", {}).get("pull_models_during_setup") is not True:
                raise ValueError("--ollama-model requires explicit model download opt-in")
            unknown = set(args.ollama_model) - set(_configured_ollama_model_candidates(effective))
            if unknown:
                raise ValueError(f"Ollama selection differs from the configured models: {', '.join(sorted(unknown))}")
        yield prepared, effective


def main() -> int:
    global _ADOPT_UNOWNED_HUB_BLOCKS, _REPLACE_EDITED_HUB_BLOCKS, _REFRESH_HUB_SKILLS
    global VERIFIED_SOURCE_REVISION, VERIFIED_INSTALL_ROOT, VERIFIED_ALLOW_DIRTY_SOURCE
    if sys.version_info < (3, 11):
        raise SystemExit("Python 3.11+ is required. Use install.ps1/install.sh to bootstrap a supported Python automatically.")
    parser = argparse.ArgumentParser(description="Install Local AI Hub")
    parser.add_argument("--config", type=Path, default=None, help="Import/replace config from this path. Without it, reruns preserve the installed config.")
    parser.add_argument("--install-dir", type=Path, help="Explicit managed installation target; only with --migrate-from.")
    parser.add_argument("--migrate-from", type=Path, help="Verified existing installation root to migrate to --install-dir.")
    parser.add_argument("--archive-incomplete-recovery", action="store_true",
                        help="After idle, ownership, and state preflight, archive one incomplete venv recovery intact.")
    parser.add_argument("--skip-model-pull", action="store_true", default=None)
    parser.add_argument("--provision-basalt", action="store_true", help="Explicitly provision the registered Basalt candidate without routing or inference activation")
    parser.add_argument("--basalt-uv", type=Path, help="Existing absolute uv executable")
    parser.add_argument("--basalt-python", type=Path, help="Existing absolute Python 3.12–3.14 executable")
    parser.add_argument("--basalt-cuda-dir", type=Path, help="Existing absolute CUDA 13 cuBLAS and cuBLASLt DLL directory")
    parser.add_argument("--basalt-models-root", type=Path, help="Absolute centralized model directory, e.g. C:/AI/models")
    parser.add_argument("--basalt-existing-pack", type=Path, help="Reuse an exact pinned pack in place (no copy)")
    parser.add_argument("--basalt-existing-archive", type=Path, help="Reuse an exact official runtime archive in place")
    parser.add_argument("--ollama-model", action="append", help="Limit model provisioning to this configured Ollama model (repeatable)")
    parser.add_argument("--skip-local-nlp-preload", action="store_true")
    parser.add_argument("--skip-laya-runtime", action="store_true", default=None)
    parser.add_argument("--skip-ast-index", action="store_true", default=None)
    parser.add_argument("--skip-performance", action="store_true", default=None)
    parser.add_argument("--skip-profiling", action="store_true", default=None)
    parser.add_argument("--skip-tools", action="store_true", default=None, help="Do not install Serena")
    parser.add_argument("--skip-agent-config", action="store_true", default=None)
    parser.add_argument("--skip-service", action="store_true", default=None)
    parser.add_argument(
        "--leave-managed-ollama-running",
        action="store_true",
        help="For this update only, stop Hub and supervisor without stopping Ollama",
    )
    parser.add_argument("--skip-desktop", action="store_true", help="Keep installation headless; do not fetch native desktop asset")
    parser.add_argument("--with-desktop", action="store_true", help="Install the verified desktop and reset the headless preference after success")
    parser.add_argument("--skip-ollama-install", action="store_true")
    parser.add_argument("--skip-token-economy", action="store_true", default=None, help="Do not install token economy packages or probe external CLI tools")
    parser.add_argument("--skip-companion-skills", action="store_true", default=None, help="Do not install companion skills or pinned Superpowers for Gemini/Antigravity")
    parser.add_argument("--adopt-existing-hub-blocks", action="store_true", help="Adopt only current marked Hub blocks after saving rollback copies")
    parser.add_argument("--replace-edited-hub-blocks", action="store_true", help="With --generate-only, replace edited marked Hub instruction/MCP text blocks after full-file backups; preserve all unmarked content")
    parser.add_argument("--refresh-hub-skills", action="store_true", help="With --generate-only, refresh verifiable Hub-owned skills with automatic quarantine backup; preserve all unmarked/unrelated skills")
    setup_mode = parser.add_mutually_exclusive_group()
    setup_mode.add_argument("--interactive", dest="interactive", action="store_true", default=None, help="Show the installer wizard even when setup is scripted")
    setup_mode.add_argument("--non-interactive", action="store_true", help="Never prompt; use explicit flags, saved choices, and safe defaults")
    parser.add_argument("--full-reinstall", action="store_true", help="Remove the managed virtual environment, Hub state, and Hub model cache before reinstalling")
    parser.add_argument("--confirm-full-reinstall", help="Non-interactive confirmation; must exactly equal `DELETE <resolved state directory>`")
    parser.add_argument("--generate-only", action="store_true", help="Generate dynamic skill, instructions, MCP manifests, and schemas without re-installing dependencies or service.")
    parser.add_argument(
        "--no-backup-existing-state",
        action="store_true",
        help=(
            "Persistently disable setup-config and state-migration backups. "
            "Rollback of existing state is not guaranteed if migration fails."
        ),
    )
    parser.add_argument(
        "--state-backup-parent", type=Path,
        help="Existing absolute directory for verified state backups; live state and atomic staging stay in place.",
    )
    parser.add_argument(
        "--preserve-current-state", action="store_true",
        help="Keep verified current live state in place; defer project and projection imports.",
    )
    parser.add_argument("--expected-revision", help="Exact verified 40-character source commit required for install/update.")
    parser.add_argument(
        "--allow-dirty-source",
        action="store_true",
        help="Development only: install current working-tree files while still pinning HEAD to --expected-revision.",
    )
    parser.add_argument("--candidate-runtime-overlay", action="store_true",
                        help="Development candidate: refuse silently dropping previously installed runtime overlay paths.")
    parser.add_argument("--setup-choices", type=Path, help="Explicit setup choices JSON for non-interactive runs")
    parser.add_argument("--accept-model-plan", help="Exact fingerprint of current model plan, required before provisioning")
    parser.add_argument("--managed-model", action="append", help="Exact managed CUDA model selected for this reviewed setup")
    parser.add_argument("--managed-model-selection-reviewed", action="store_true", help="Treat managed model list as exact, including an empty selection")
    parser.add_argument("--ollama-model-selection-reviewed", action="store_true", help="Treat Ollama model list as exact, including an empty selection")
    parser.add_argument("--progress-events", action="store_true", help="Emit installation phase events for a setup front end")
    parser.add_argument("--expected-install-config", help="Reviewed configuration revision to match before changing the install")
    parser.add_argument("--host-project-root", type=Path, help="Explicit project root for isolated host-hook maintenance; skips Hub install/service/model actions.")
    parser.add_argument("--host-adapter", choices=["codex", "gemini_cli"], help="Documented local host hook format.")
    parser.add_argument("--host-action", choices=["preview", "apply", "rollback"], default="preview")
    parser.add_argument("--host-preview-revision", help="Fresh preview revision required by host apply.")
    parser.add_argument("--superpowers-root", type=Path, help="Explicit installed Superpowers package to check against supported 7.0.1; never installs or overwrites it.")
    parser.add_argument("--install-superpowers", action="store_true", help="Explicitly install missing pinned Gemini extension during --host-action apply; normal setup separately checks the Codex plugin.")
    parser.add_argument("--superpowers-executable", type=Path, help="Absolute native Gemini executable, or node.exe with --superpowers-entrypoint; no .cmd/.bat wrappers.")
    parser.add_argument("--superpowers-entrypoint", type=Path, help="Absolute Gemini CLI JavaScript entrypoint for a native Node launcher.")
    parser.add_argument("--superpowers-consent", action="store_true", help="Explicitly acknowledge third-party Gemini extension installation risks.")
    args = parser.parse_args()
    if (args.install_dir is None) != (args.migrate_from is None):
        parser.error("--install-dir and --migrate-from must be used together")
    if args.migrate_from is not None and args.config is None:
        parser.error("--migrate-from requires --config pointing to the existing installation's config.toml")
    if args.archive_incomplete_recovery and args.migrate_from is None:
        parser.error("--archive-incomplete-recovery requires --migrate-from")
    if args.migrate_from is not None and not args.preserve_current_state:
        parser.error("install-root migration requires --preserve-current-state")
    if args.migrate_from is not None and (
        not args.leave_managed_ollama_running or not args.skip_model_pull
        or not args.skip_ollama_install or not args.skip_local_nlp_preload
        or not args.skip_laya_runtime or args.skip_service
    ):
        parser.error(
            "install-root migration requires --leave-managed-ollama-running, "
            "--skip-model-pull, --skip-ollama-install, --skip-local-nlp-preload, "
            "--skip-laya-runtime, and service setup"
        )
    if args.state_backup_parent is not None and args.no_backup_existing_state:
        parser.error("--state-backup-parent cannot be combined with --no-backup-existing-state")
    if args.preserve_current_state and (args.full_reinstall or args.no_backup_existing_state or args.state_backup_parent is not None):
        parser.error("--preserve-current-state cannot be combined with full reinstall or state backup options")
    try:
        basalt_setup_paths(args)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    _ADOPT_UNOWNED_HUB_BLOCKS = bool(args.adopt_existing_hub_blocks)
    _REPLACE_EDITED_HUB_BLOCKS = bool(args.replace_edited_hub_blocks)
    _REFRESH_HUB_SKILLS = bool(args.refresh_hub_skills) or _REPLACE_EDITED_HUB_BLOCKS
    if (_REPLACE_EDITED_HUB_BLOCKS or args.refresh_hub_skills) and not args.generate_only:
        parser.error("--replace-edited-hub-blocks and --refresh-hub-skills require --generate-only")

    if args.host_project_root is not None or args.host_adapter is not None:
        if args.host_project_root is None or args.host_adapter is None:
            parser.error("--host-project-root and --host-adapter are required together")
        from local_ai_hub.repo_plan.host_hooks import ManagedHostInstallation, inspect_superpowers, install_superpowers
        try:
            manager = ManagedHostInstallation(args.host_project_root, args.host_adapter)
            dependency = inspect_superpowers(args.host_adapter, args.superpowers_root)
            if args.host_action == "apply":
                if not args.host_preview_revision:
                    parser.error("host apply requires --host-preview-revision from preview")
                if args.install_superpowers:
                    if args.superpowers_root is None or args.superpowers_executable is None:
                        parser.error("dependency install requires --superpowers-root and --superpowers-executable")
                    installed = install_superpowers(args.host_adapter, repo_root=args.host_project_root,
                                package_root=args.superpowers_root, executable=args.superpowers_executable,
                                entrypoint=args.superpowers_entrypoint, operator_authorized=True,
                                consent=args.superpowers_consent)
                    if not installed["success"]:
                        print(json.dumps(installed))
                        return 1
                    dependency = installed["dependency"]
                result = manager.apply(expected_revision=args.host_preview_revision)
            elif args.host_action == "rollback":
                result = manager.rollback()
            else:
                result = manager.preview()
            result["superpowers"] = dependency
        except (OSError, ValueError) as exc:
            print(json.dumps({"success": False, "error": str(exc)}))
            return 1
        print(json.dumps(result, ensure_ascii=False))
        return 0
    if any([args.superpowers_root is not None, args.host_preview_revision is not None, args.host_action != "preview",
            args.install_superpowers, args.superpowers_executable is not None,
            args.superpowers_entrypoint is not None, args.superpowers_consent]):
        parser.error("host maintenance options require --host-project-root and --host-adapter")

    if args.skip_desktop and args.with_desktop:
        parser.error("--skip-desktop and --with-desktop are mutually exclusive")
    if args.full_reinstall and args.generate_only:
        parser.error("--full-reinstall cannot be combined with --generate-only")
    if args.confirm_full_reinstall and not args.full_reinstall:
        parser.error("--confirm-full-reinstall requires --full-reinstall")
    if args.with_desktop and not args.expected_revision:
        parser.error("--with-desktop requires --expected-revision")
    if args.setup_choices is not None and not args.non_interactive:
        parser.error("--setup-choices requires --non-interactive")
    if args.candidate_runtime_overlay and (not args.allow_dirty_source or not args.expected_revision
                                           or args.generate_only or args.full_reinstall):
        parser.error("--candidate-runtime-overlay requires a pinned development update")
    if args.expected_install_config and not re.fullmatch(r"[a-f0-9]{64}", args.expected_install_config):
        parser.error("--expected-install-config must be a SHA-256 revision")

    # Only an actual clean verified setup can establish a prior generation
    # authority; ordinary generate-only and dirty/unpinned runs cannot adopt one.
    args._generation_source_verification = None
    if not args.generate_only and args.expected_revision:
        try:
            _, _, install_root = select_config_source(args.config, args.install_dir)
            if args.allow_dirty_source:
                verified_revision = verify_source_revision(
                    args.expected_revision,
                    install_root=install_root,
                    allow_dirty_source=True,
                )
            else:
                generation_source_receipts: list[Any] = []
                verified_revision = verify_source_revision(
                    args.expected_revision, source_root=UPDATE_SOURCE_ROOT, install_root=install_root,
                    generation_source_receipts=generation_source_receipts,
                )
                if len(generation_source_receipts) == 1:
                    args._generation_source_verification = generation_source_receipts[0]
            VERIFIED_INSTALL_ROOT = install_root
            VERIFIED_SOURCE_REVISION = verified_revision
            VERIFIED_ALLOW_DIRTY_SOURCE = bool(args.allow_dirty_source)
        except (ValueError, RuntimeError) as exc:
            parser.error(str(exc))
        source_label = "development source commit (dirty files allowed)" if args.allow_dirty_source else "clean source commit"
        log(f"Verified {source_label}: {verified_revision}")
        args.expected_revision = verified_revision

    try:
        config_source, cfg, install_dir = select_config_source(args.config, args.install_dir)
        migration_from = validate_install_root_migration(
            args.migrate_from, config_source, cfg, install_dir, source_root=SOURCE_ROOT,
        ) if args.migrate_from is not None else None
        if args.provision_basalt and any((install_dir / item).exists() or (install_dir / item).is_symlink()
                                         for item in ("config.toml", "config.runtime.toml", "tools/service.py")):
            raise ValueError("Basalt setup provisioning is limited to a fresh native installation; existing configuration was not changed")
        if not args.generate_only:
            state_dir = expand(str(cfg.get("server", {}).get("state_dir", install_dir / "state")))
            validate_install_paths(install_dir, state_dir, source_root=SOURCE_ROOT)
            # This local maintenance choice is separate from the setup transaction.
            # It has no unattended flag and never falls through after selection.
            if (args.interactive is True and not args.non_interactive and not args.full_reinstall
                    and not args.allow_dirty_source and args.expected_revision
                    and VERIFIED_INSTALL_ROOT == install_dir and VERIFIED_SOURCE_REVISION == args.expected_revision
                    and config_source == install_dir / "config.toml"):
                from local_ai_hub.nomic_cpu_runtime_maintenance import maybe_run_local_nomic_cpu_maintenance
                maintenance_exit = maybe_run_local_nomic_cpu_maintenance(install_dir, config_source, state_dir)
                if maintenance_exit is not None:
                    return maintenance_exit
        agent_path_overrides(cfg)
        with ExitStack() as locks:
            lock_paths = [install_dir]
            if migration_from is not None:
                lock_paths.append(migration_from)
            for lock_path in sorted(lock_paths, key=lambda item: str(item).casefold()):
                if (migration_from is not None and lock_path == migration_from
                        and args.archive_incomplete_recovery):
                    old_identity = read_install_identity(migration_from)
                    lock = installation_update_lock(
                        lock_path,
                        archive_incomplete_recovery=True,
                        recovery_archive_preflight=lambda: verify_migration_archive_preflight(
                            migration_from, state_dir, cfg, old_identity,
                        ),
                    )
                else:
                    lock = installation_update_lock(lock_path)
                archived_recovery = locks.enter_context(lock)
                if archived_recovery is not None:
                    archive_path, archive_digest = archived_recovery
                    log(f"Archived incomplete prior recovery intact: {archive_path} sha256={archive_digest}")
            if args.expected_install_config:
                verify_install_config_revision(install_dir, args.expected_install_config)
            if args.candidate_runtime_overlay:
                verify_candidate_runtime_overlay(SOURCE_ROOT, install_dir, args.expected_revision)
            try:
                return run_installation(args, config_source, cfg, install_dir)
            except (Exception, KeyboardInterrupt) as exc:
                if not args.generate_only:
                    write_setup_failure_report(
                        install_dir, state_dir,
                        stage="interrupted" if isinstance(exc, KeyboardInterrupt) else "setup",
                        error=str(exc) or type(exc).__name__,
                    )
                raise
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, EOFError) as exc:
        log(f"Setup refused or failed: {exc}")
        return 1
    except KeyboardInterrupt:
        log("Setup interrupted. Preserve any reported recovery paths and rerun the reviewed installer to repair.")
        return 130


def _llmfit_estimates(requests: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not requests:
        return []
    try:
        from local_ai_hub.llmfit_adapter import run_llmfit
    except Exception as exc:
        reason = f"adapter_unavailable:{type(exc).__name__}"
        return [{**item, "status": "unknown", "reason": reason} for item in requests]

    estimates: list[dict[str, Any]] = []
    for item in requests:
        result_row = {**item, "status": "unknown"}
        try:
            required = ("runtime", "format", "context", "quantization")
            missing = [key for key in required if item.get(key) is None]
            if missing:
                raise ValueError(f"exact_{'_'.join(missing)}_metadata_missing")
            result = run_llmfit(
                "recommend", model=item["model"], context=item["context"],
                quantization=item["quantization"], runtime=item["runtime"], format=item["format"],
            )
            if not isinstance(result, dict) or result.get("source") != "llmfit" or result.get("advisory_only") is not True:
                raise ValueError("unexpected_adapter_result")
            if result.get("cli_version") != "1.1.28":
                raise ValueError("unsupported_cli_version")
            returned_request = result.get("request")
            if not isinstance(returned_request, dict):
                raise ValueError("request_identity_missing")
            returned_model = returned_request.get("model", returned_request.get("model_id"))
            if returned_model != item["model"]:
                raise ValueError("model_identity_missing_or_mismatched")
            for input_key, returned_key in (("runtime", "runtime"), ("format", "format"),
                                             ("context", "context"), ("quantization", "quantization")):
                expected = item.get(input_key)
                if expected is not None and returned_request.get(returned_key) != expected:
                    raise ValueError(f"{input_key}_mismatch")
            model = result.get("model")
            if not isinstance(model, dict) or model.get("name") != item["model"]:
                raise ValueError("model_identity_missing_or_mismatched")
            if (model.get("estimated_runtime") != item["runtime"] or model.get("format") != item["format"]
                    or model.get("effective_context_length") != item["context"]
                    or model.get("quantization") != item["quantization"]):
                raise ValueError("model_runtime_format_context_or_quantization_mismatch")
            result_row.update({
                "status": "advisory_estimate",
                "cli_version": result["cli_version"],
                "advisory_only": True,
                "request": returned_request,
                "identity": {
                    "model": model["name"], "runtime": model["estimated_runtime"],
                    "format": model["format"], "context": model["effective_context_length"],
                    "quantization": model["quantization"],
                },
                "estimates": {
                    "memory_required_gb": model["estimated_memory_gb"],
                    "memory_available_gb": model["scored_memory_pool_gb"],
                    "estimated_tps": model["estimated_tps"],
                    "estimate_confidence": model["estimate_confidence"],
                    "disk_size_gb": model["disk_size_gb"],
                },
            })
        except Exception as exc:
            result_row["reason"] = str(exc) or type(exc).__name__
        estimates.append(result_row)
    return estimates


def _llmfit_plan_requests(
    cfg: dict[str, Any], ollama_models: list[str], managed_models: list[str],
) -> list[dict[str, Any]]:
    requests: list[dict[str, Any]] = []
    ollama_routes = cfg.get("ollama", {}).get("models", {})
    if not isinstance(ollama_routes, dict):
        ollama_routes = {}
    for model in ollama_models:
        route = ollama_routes.get(model, {})
        route = route if isinstance(route, dict) else {}
        row: dict[str, Any] = {"source": "Ollama", "model": model}
        context = route.get("context_length")
        quantization = route.get("quantization")
        runtime = route.get("runtime")
        model_format = route.get("format")
        if type(context) is int and context > 0:
            row["context"] = context
        if isinstance(quantization, str) and quantization:
            row["quantization"] = quantization
        if isinstance(runtime, str) and runtime:
            row["runtime"] = runtime
        if isinstance(model_format, str) and model_format:
            row["format"] = model_format
        requests.append(row)
    llama = cfg.get("llama_cpp", {})
    model_routes = llama.get("models", {}) if isinstance(llama, dict) else {}
    if not isinstance(model_routes, dict):
        model_routes = {}
    for model in managed_models:
        route = model_routes.get(model, {})
        route = route if isinstance(route, dict) else {}
        row = {"source": "Native CUDA", "model": model}
        context = route.get("context_length")
        quantization = route.get("quantization")
        runtime = route.get("runtime", "llamacpp")
        model_format = route.get("format", "gguf")
        if type(context) is int and context > 0:
            row["context"] = context
        if isinstance(quantization, str) and quantization:
            row["quantization"] = quantization
        if isinstance(runtime, str) and runtime:
            row["runtime"] = runtime
        if isinstance(model_format, str) and model_format:
            row["format"] = model_format
        requests.append(row)
    return requests


def build_setup_model_plan(
    cfg: dict[str, Any], *, requested_ollama_models: list[str] | tuple[str, ...] | set[str] | None = None,
    requested_managed_models: list[str] | tuple[str, ...] | set[str] | None = None,
    allow_downloads: bool | None = None,
) -> dict[str, Any]:
    """Return deterministic, reviewable model actions bound to current config and hardware."""
    from local_ai_hub.llama_cpp_runtime import llama_cpp_managed_selected

    features = cfg.get("features", {})
    downloads_permitted = features.get("pull_models_during_setup") is True
    if allow_downloads is not None:
        downloads_permitted = downloads_permitted and bool(allow_downloads)
    configured_ollama = list(_configured_ollama_model_candidates(cfg))
    if requested_ollama_models is None:
        selected_ollama = configured_ollama if downloads_permitted and ollama_setup_required(cfg) else []
    else:
        requested = list(dict.fromkeys(str(item) for item in requested_ollama_models))
        unknown = set(requested) - set(configured_ollama)
        if unknown:
            raise ValueError(f"Reviewed model selection differs from configured models: {', '.join(sorted(unknown))}")
        selected_ollama = requested if downloads_permitted and ollama_setup_required(cfg) else []
    managed_candidates = list(managed_model_names(cfg.get("llama_cpp", {})))
    if requested_managed_models is None:
        managed_names = managed_candidates if downloads_permitted and llama_cpp_managed_selected(cfg) else []
    else:
        requested = list(dict.fromkeys(str(item) for item in requested_managed_models))
        unknown = set(requested) - set(managed_candidates)
        if unknown:
            raise ValueError(f"Reviewed managed model selection differs from configured models: {', '.join(sorted(unknown))}")
        managed_names = requested if downloads_permitted and llama_cpp_managed_selected(cfg) else []
    downloads_allowed = downloads_permitted and bool(selected_ollama or managed_names)
    model_roles = {
        str(role): str(model)
        for role, model in cfg.get("models", {}).items()
        if isinstance(model, (str, int, float, bool))
    }
    plan = {
        "backend": llama_cpp_backend_selection(cfg),
        "roles": model_roles,
        "hardware": cfg.get("_hardware", {}),
        "device": cfg.get("llama_cpp", {}).get("device", cfg.get("hardware", {}).get("device")),
        "context_length": cfg.get("llama_cpp", {}).get("context_length"),
        "managed_model_settings": {
            name: cfg.get("llama_cpp", {}).get("models", {}).get(name, {})
            for name in managed_names
        },
        "ollama_limits": {
            key: cfg.get("ollama", {}).get(key)
            for key in ("num_ctx", "num_batch", "num_parallel", "gpu_layers")
            if key in cfg.get("ollama", {})
        },
        "resource_limits": {
            key: cfg.get("llama_cpp", {}).get(key)
            for key in ("gpu_layers", "threads", "batch_size", "parallel", "vram_budget_mb", "memory_limit_mb")
            if key in cfg.get("llama_cpp", {})
        },
        "downloads_allowed": downloads_allowed,
        "ollama_models": selected_ollama,
        "managed_models": managed_names,
        "runtime_admission": "not_evaluated",
    }
    estimate_requests = _llmfit_plan_requests(cfg, selected_ollama, managed_names)
    plan["estimate_requests"] = estimate_requests
    plan["plan_id"] = hashlib.sha256(json.dumps(plan, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()
    plan["advisory_estimates"] = _llmfit_estimates(estimate_requests)
    return plan


def accept_setup_model_plan(args: argparse.Namespace, cfg: dict[str, Any]) -> dict[str, Any]:
    requested = getattr(args, "ollama_model", None)
    plan = build_setup_model_plan(
        cfg,
        requested_ollama_models=(
            requested if getattr(args, "ollama_model_selection_reviewed", False) else None
        ),
        requested_managed_models=(
            getattr(args, "managed_model", None)
            if getattr(args, "managed_model_selection_reviewed", False)
            else None
        ),
        allow_downloads=not bool(getattr(args, "skip_model_pull", False)),
    )
    has_model_actions = bool(plan["ollama_models"] or plan["managed_models"])
    accepted = getattr(args, "accept_model_plan", None)
    if not has_model_actions:
        if accepted is not None and accepted != plan["plan_id"]:
            raise ValueError("The accepted model plan is stale; review the current empty selection again.")
        return plan
    print("Reviewed model plan: " + json.dumps({key: value for key, value in plan.items() if key != "plan_id"}, sort_keys=True), flush=True)
    print(f"Model plan acceptance token: {plan['plan_id']}", flush=True)
    if accepted != plan["plan_id"]:
        raise ValueError("Model provisioning requires explicit acceptance of the current plan; rerun with --accept-model-plan <token>.")
    return plan


def run_installation(args: argparse.Namespace, config_source: Path, cfg: dict[str, Any], install_dir: Path) -> int:
    global _ADOPT_UNOWNED_HUB_BLOCKS
    original_config = copy.deepcopy(cfg)
    setup_choices = configure_setup_choices(args, cfg, install_dir, argv=sys.argv[1:])
    setup_cfg = cfg.get("setup", {})
    if args.adopt_existing_hub_blocks or setup_cfg.get("adopt_existing_hub_blocks", True):
        _ADOPT_UNOWNED_HUB_BLOCKS = True
    include_companion = not args.skip_companion_skills and bool(cfg.get("setup", {}).get("install_companion_skills", True))
    if args.generate_only:
        hub_python = venv_python(install_dir / ".venv")
        if not hub_python.exists():
            hub_python = Path(sys.executable)
        sync_packaged_defaults()
        source_is_install = install_dir.resolve() == SOURCE_ROOT.resolve()
        configure_selected = not args.skip_agent_config and bool(cfg.get("setup", {}).get("install_agent_configs", True))
        profiled_source = should_include_profiled_plugin_assets(cfg, SOURCE_ROOT, source_root=SOURCE_ROOT)
        if not (source_is_install and configure_selected):
            _write_current_generated(
                cfg, SOURCE_ROOT, hub_python,
                portable_root=_verified_portable_source_root(),
                include_profiled_plugin_assets=profiled_source,
                **({} if profiled_source else {"source_portable_snapshot": True}),
                **({"recover_owned_generated_conflicts": True} if source_is_install else {}),
            )
        try:
            sync_generated_prompt_policies()
        except Exception as exc:
            log(f"Provider plugin skill generation failed: {exc}")
            return 1
        if not source_is_install and not configure_selected and (install_dir / "defaults.toml").is_file():
            # Generate-only must not fabricate a second installation or require
            # an installed checkout at the configured destination.
            _write_current_generated(
                cfg, install_dir, hub_python, portable_root=_verified_portable_source_root(),
            )
            # Generate-only does not copy/install a source checkout. Only sync
            # an actual existing installation; never require a fresh target to
            # contain a repository defaults file.
            if (install_dir / "defaults.toml").is_file():
                sync_packaged_defaults(install_dir)
        if configure_selected:
            for manual_action in configure_agents(
                install_dir, hub_python, None, cfg,
                include_companion=include_companion,
                agent_components=setup_choices,
                recover_owned_generated_conflicts=source_is_install,
            ):
                log(f"Manual agent setup required: {manual_action}")
        log("Skill, agent instructions, and MCP artifacts successfully generated.")
        return 0

    with prepared_setup_config(args, config_source, original_config, install_dir) as (prepared, effective):
        apply_setup_choices(args, effective, setup_choices)
        model_plan = accept_setup_model_plan(args, effective)
        if getattr(args, "ollama_model_selection_reviewed", False):
            # This marker scopes candidate access to the reviewed provisioning
            # run. It is intentionally absent from the persisted runtime config.
            effective["_setup_ollama_models"] = set(getattr(args, "ollama_model", None) or [])
        if getattr(args, "managed_model_selection_reviewed", False):
            effective["_setup_managed_models"] = set(model_plan["managed_models"])
        from local_ai_hub.recipe_stock_setup import fresh_stock_staging_request
        stock_request = fresh_stock_staging_request(
            effective, install_dir, allow_download=not getattr(args, "skip_model_pull", False)
            and not getattr(args, "ollama_model", None),
        )
        if stock_request is not None:
            effective["_setup_qualified_stock"] = stock_request
        return install_managed_runtime(args, prepared, effective, install_dir, setup_choices)


def inspect_setup_state_ownership(state_dir: Path, expected_identity: Any) -> str:
    """Advisory read-only preflight; actual ownership remains fenced by the state lease."""
    if not state_dir.is_dir():
        return "not_initialized"
    try:
        owner = read_state_owner_identity(state_dir)
        nonempty = any(entry.name != STATE_GUARD_NAME for entry in state_dir.iterdir())
    except (OSError, ValueError) as exc:
        raise StateMigrationPreflightError(
            "state_owner_unverified", "Existing state ownership could not be verified.",
            state_owner_status="unverified",
        ) from exc
    if owner is not None:
        if expected_identity is None or owner != expected_identity:
            raise StateMigrationPreflightError(
                "state_owner_conflict", "State is owned by a different or unverifiable installation.",
                state_owner_status="claimed_conflict",
            )
        return "claimed"
    if not nonempty:
        return "empty_unclaimed"
    if expected_identity is None:
        raise StateMigrationPreflightError(
            "state_owner_missing_prior_install", "Non-empty markerless state has no verified prior installation identity.",
            state_owner_status="legacy_unclaimed",
        )
    return "legacy_unclaimed"


def verify_previous_service_owner(
    install_dir: Path, state_dir: Path, expected_identity: Any, *, initial_state_owner_status: str | None = None,
) -> None:
    """Require matching restored install and state ownership before restarting a service."""
    if expected_identity is None:
        raise InstallIdentityError("previous service installation identity is unverified")
    with state_directory_lease(state_dir):
        if read_install_identity(install_dir) != expected_identity:
            raise InstallIdentityError("restored service installation identity changed")
        owner = read_state_owner_identity(state_dir)
        if owner != expected_identity and not (owner is None and initial_state_owner_status == "legacy_unclaimed"):
            raise InstallIdentityError("restored service state ownership is unverified")


def transfer_setup_state_owner(
    lease: StateDirectoryLease, *, migration: bool, previous_identity: Any,
    new_identity: Any, previous_owner: Any, state_was_empty: bool,
    needs_legacy_adoption: bool,
) -> Any:
    """CAS-transfer state ownership only from the verified install being replaced."""
    if migration and previous_owner is None and not state_was_empty:
        raise InstallIdentityError("install-root migration refuses unclaimed existing state")
    if previous_owner is None:
        return transfer_state_owner(
            lease,
            expected_owner=None,
            new_owner=new_identity,
            legacy_adoption_owner=(previous_identity if needs_legacy_adoption else None),
        )
    if previous_owner == new_identity:
        return None
    if not migration or previous_owner != previous_identity:
        raise InstallIdentityError("state owner differs from the verified setup identity")
    return transfer_state_owner(lease, expected_owner=previous_owner, new_owner=new_identity)


def install_managed_runtime(
    args: argparse.Namespace, config_source: Path, cfg: dict[str, Any], install_dir: Path,
    setup_choices: dict[str, Any],
) -> int:
    global _ADOPT_UNOWNED_HUB_BLOCKS
    migration_from = (
        expand(str(args.migrate_from)).resolve()
        if getattr(args, "migrate_from", None) is not None else None
    )
    previous_install_dir = migration_from or install_dir
    include_companion = not args.skip_companion_skills and bool(cfg.get("setup", {}).get("install_companion_skills", True))
    install_phase(args, "Preparing files and existing data")
    log(f"Installing to {install_dir}")

    # The legacy v8 state conversion cannot use the selected Nomic fingerprint.
    # Require the existing verified preservation path before even a reinstall/stop.
    from local_ai_hub.nomic_retrieval_config import declared_nomic_device
    try:
        device = declared_nomic_device(cfg)
    except ValueError as exc:
        log(str(exc))
        return 1
    if device and (getattr(args, "preserve_current_state", False) is not True
                   or getattr(args, "full_reinstall", False)):
        log("Nomic retrieval requires --preserve-current-state; legacy embedding reset is forbidden")
        return 1

    # Later agent generation synchronizes the packaged copy. A different
    # source at that point would invalidate the running service fingerprint.
    try:
        reviewed_defaults = _verified_install_defaults(SOURCE_ROOT)
    except (OSError, ValueError) as exc:
        log(f"Setup defaults preflight failed: {exc}")
        return 1

    # Stop a currently managed instance if this exact install already exists. This is
    # normal idempotent setup behavior for this installation target.
    old_python = venv_python(previous_install_dir / ".venv")
    old_service = previous_install_dir / "tools" / "service.py"
    runtime_stop_result: list[tuple[bool, str] | None] = [None]

    def stop_before_commit() -> tuple[bool, str]:
        if runtime_stop_result[0] is None:
            runtime_stop_result[0] = stop_existing_runtime(
                previous_install_dir,
                old_python,
                old_service,
                run,
                leave_managed_ollama_running=args.leave_managed_ollama_running,
            )
        return runtime_stop_result[0]

    if args.full_reinstall:
        state_dir = expand(str(cfg.get("server", {}).get("state_dir", install_dir / "state")))
        try:
            removed = perform_full_reinstall(
                install_dir,
                state_dir,
                SOURCE_ROOT,
                home=Path.home(),
                stop_runtime=stop_before_commit,
                interactive=not args.non_interactive and args.confirm_full_reinstall is None and sys.stdin.isatty(),
                confirmation=args.confirm_full_reinstall,
            )
            log(f"Full reinstall removed Hub runtime/state paths: {', '.join(str(path) for path in removed)}")
        except Exception as exc:
            log(f"Full reinstall refused: {exc}")
            write_setup_failure_report(install_dir, state_dir, stage="full_reinstall", error=exc)
            return 1

    state_dir = expand(str(cfg.get("server", {}).get("state_dir", install_dir / "state")))
    install_manifest_path = install_dir / INSTALL_MANIFEST_NAME
    if _install_ownership_module._is_link_or_reparse(install_manifest_path):
        raise InstallIdentityError("install ownership manifest is linked or reparse-point")
    previous_install_manifest: bytes | None = None
    previous_install_identity = None
    if install_manifest_path.exists():
        previous_install_manifest = install_manifest_path.read_bytes()
        previous_install_identity = read_install_identity(install_dir)
    if migration_from is not None:
        previous_install_identity = read_install_identity(migration_from)
    old_config_path = previous_install_dir / "config.toml"
    if old_config_path.exists() or old_config_path.is_symlink():
        if _update_transaction_module._has_link_component(old_config_path) or not old_config_path.is_file():
            raise InstallIdentityError("installed config is linked or unavailable; state ownership cannot be verified")
        old_config = load_hub_config(str(old_config_path), probe_hardware=False)
        old_state_dir = expand(str(old_config.get("server", {}).get("state_dir", install_dir / "state")))
        if old_state_dir != state_dir:
            raise InstallIdentityError("configured state path changed; owner transfer is refused")
    state_backup_enabled = bool(cfg.get("setup", {}).get("backup_existing_configs", True))
    preserve_current_state = bool(getattr(args, "preserve_current_state", False))
    try:
        backup_parent = getattr(args, "state_backup_parent", None)
        if backup_parent is not None:
            if not state_backup_enabled:
                raise ValueError("state backup parent requires enabled state backups")
            backup_parent = _state_migrations_module._validate_backup_parent(state_dir, backup_parent)
        migration_preflight = inspect_state_migration_path(state_dir)
        owner_status = inspect_setup_state_ownership(state_dir, previous_install_identity)
        if preserve_current_state:
            if (owner_status not in {"claimed", "legacy_unclaimed"} or previous_install_identity is None
                    or not old_config_path.is_file()):
                raise ValueError("preserving state requires a verified prior installation and configured state path")
            _verify_preservable_current_state(state_dir, cfg)
        elif state_backup_enabled:
            require_state_backup_compatible_plan(state_dir, migration_preflight, state_owner_status=owner_status)
        log(
            "State migration preflight passed: "
            f"{migration_preflight.get('status')} (version {migration_preflight.get('version')})."
        )
    except Exception as exc:
        log(f"Setup/update refused before replacing installed code: state migration preflight failed: {exc}")
        write_migration_failure_report(
            install_dir, state_dir, stage="preflight", error=exc, selected=setup_choices
        )
        log(f"Recovery guide: {SOURCE_ROOT / 'docs' / 'INSTALLER_RECOVERY.md'}")
        return 1

    initial_state_owner_status: str | None = None
    migration_result: dict[str, Any] = {}
    migration_error: BaseException | None = None
    core_runtime_error: BaseException | None = None
    embedding_reset_backup: str | None = None
    state_owner_transfer = None
    state_was_empty = False
    state_migration_attempted = False
    install_manifest_touched = False
    token_economy_selected = not getattr(args, "skip_token_economy", False)
    selected_main = selected_main_dependency_manifests(cfg, setup_choices, token_economy=token_economy_selected)
    main_manifest_match = (previous_install_identity is not None and not args.full_reinstall
        and unchanged_dependency_manifests(install_dir, SOURCE_ROOT, ("pyproject.toml", *selected_main)))
    main_verified = verified_main_dependency_reuse(
        install_dir, SOURCE_ROOT, cfg, setup_choices, token_economy=token_economy_selected,
        manifest_match=main_manifest_match,
    ) if main_manifest_match else None
    main_reused = main_verified or frozenset()
    repair_groups = tuple(name for name in selected_main if name not in main_verified) if main_verified is not None else ()
    preserve_main_runtime = main_verified == frozenset(selected_main)
    if preserve_main_runtime:
        log("Verified unchanged installed main dependency groups; preserving managed environment in place.")
    if repair_groups:
        log(f"Matching installed manifests; repairing only deficient groups in a transactional candidate: {', '.join(repair_groups)}")
    runtime_transaction = SetupRuntimeTransaction(
        install_dir,
        copy_reusable_runtime=state_backup_enabled or bool(repair_groups),
        preserve_runtime_in_place=preserve_main_runtime,
    )
    hub_python = venv_python(install_dir / ".venv")
    previous_state_version = _state_migrations_module.read_state_version(state_dir)
    previous_service_registered = (state_dir / "service.managed").is_file()
    resume_previous_service = (
        not args.skip_service and previous_service_registered
        and not (state_dir / "service.disabled").exists()
    )
    service_required = (
        not args.skip_service
        and bool(cfg.get("setup", {}).get("install_service", True))
        and cfg.get("headless", {}).get("enabled", True)
    )
    candidate_service_registration_attempted = False
    candidate_service_may_be_running = False
    rollback_confirmed = False
    activation_error: BaseException | None = None
    external_setup_started = False
    ollama_setup_ok: bool | None = None
    ollama_model_report: dict[str, Any] = {}
    native_preprocessing_report: dict[str, Any] = {}
    qualified_stock_report: dict[str, Any] = {"status": "not_selected"}
    basalt_provision_report: dict[str, Any] = {"status": "not_selected", "provisioned": False, "physically_qualified": False}
    managed_llama_cpp_selected = False
    managed_llama_cpp_ok: bool | None = None
    service_ok = True

    def restore_install_manifest_snapshot() -> None:
        nonlocal install_manifest_touched
        if not install_manifest_touched:
            return
        if _install_ownership_module._is_link_or_reparse(install_manifest_path):
            raise InstallIdentityError("install ownership manifest changed to a link during rollback")
        if previous_install_manifest is None:
            install_manifest_path.unlink(missing_ok=True)
            install_manifest_touched = False
            return
        fd, temporary_name = tempfile.mkstemp(
            prefix=f".{INSTALL_MANIFEST_NAME}.rollback-",
            dir=str(install_manifest_path.parent),
        )
        temporary_path = Path(temporary_name)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(previous_install_manifest)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary_path, install_manifest_path)
            install_manifest_touched = False
        finally:
            temporary_path.unlink(missing_ok=True)

    def clear_state_created_from_empty(lease: Any) -> None:
        if not state_was_empty:
            return
        lease.require_active(state_dir)
        for entry in state_dir.iterdir():
            if entry.name == STATE_GUARD_NAME:
                continue
            if _install_ownership_module._is_link_or_reparse(entry):
                raise InstallIdentityError(
                    f"fresh state contains an unexpected linked entry during rollback: {entry.name}"
                )
            if entry.is_dir():
                shutil.rmtree(entry)
            else:
                entry.unlink()

    def migrate_state_after_swap() -> tuple[bool, str]:
        nonlocal migration_result, migration_error, embedding_reset_backup, core_runtime_error, hub_python
        nonlocal state_owner_transfer, state_was_empty, state_migration_attempted, install_manifest_touched
        nonlocal resume_previous_service, main_reused, initial_state_owner_status
        install_phase(args, "Installing the Hub runtime")
        try:
            _verified_install_defaults(install_dir, expected=reviewed_defaults)
            hub_python = prepare_setup_runtime(install_dir, runtime_transaction, repair_groups=repair_groups)
            if repair_groups and runtime_transaction.reused_runtime:
                # A repair can affect shared transitive dependencies. Verify
                # every selected group before state migration; otherwise the
                # unchanged previous runtime can still be restored safely.
                verified_after_repair = verified_main_dependency_reuse(
                    install_dir, SOURCE_ROOT, cfg, setup_choices, token_economy=token_economy_selected,
                    manifest_match=True,
                )
                if verified_after_repair != frozenset(selected_main):
                    raise RuntimeError("repaired runtime does not satisfy every selected incoming dependency group")
                main_reused = verified_after_repair
            elif not runtime_transaction.preserved_runtime:
                main_reused = frozenset()
        except (Exception, KeyboardInterrupt) as exc:
            core_runtime_error = exc
            return False, f"core runtime installation failed: {str(exc) or type(exc).__name__}"
        install_phase(args, "Migrating existing Hub data")
        original_sys_path = sys.path.copy()
        try:
            # stop_before_commit already verified the manager disable/stop. The
            # lease now excludes supervisors while the state is migrated and
            # its owner marker is transferred. Release it before service start.
            with state_directory_lease(state_dir) as lease:
                state_was_empty = lease.empty_at_acquire
                installed_config = load_hub_config(
                    str(install_dir / "config.toml"), probe_hardware=False,
                )
                installed_state_dir = expand(str(
                    installed_config.get("server", {}).get("state_dir", install_dir / "state")
                ))
                if installed_state_dir != state_dir:
                    raise InstallIdentityError("configured state path changed before state migration")
                initial_state_owner_status = inspect_setup_state_ownership(state_dir, previous_install_identity)
                previous_owner = read_state_owner_identity(state_dir)
                if previous_owner is not None and (
                    previous_install_identity is None or previous_owner != previous_install_identity
                ):
                    # State may advertise a managed service without proving
                    # that this install owns it. Never restart that service
                    # from a rollback of an unverified install target.
                    resume_previous_service = False
                    raise InstallIdentityError("state is owned by a different or unverifiable installation")
                if previous_owner is None and not state_was_empty and previous_install_identity is None:
                    resume_previous_service = False
                    raise InstallIdentityError(
                        "non-empty markerless state has no verified prior installation identity"
                    )
                needs_legacy_adoption = previous_owner is None and not state_was_empty
                state_migration_attempted = True  # Install identity still needs rollback if activation fails.
                if preserve_current_state:
                    if (state_was_empty or previous_install_identity is None
                            or initial_state_owner_status != owner_status
                            or initial_state_owner_status not in {"claimed", "legacy_unclaimed"}
                            or (previous_owner != previous_install_identity
                                and not (previous_owner is None and initial_state_owner_status == "legacy_unclaimed"))):
                        raise InstallIdentityError("preserving state requires unchanged verified ownership")
                    migration_result = _verify_preservable_current_state(state_dir, cfg)
                    log("Current state preserved in place; project and projection imports deferred.")
                else:
                    migrate_project_state = _has_existing_project_migration_state(state_dir)
                    if migrate_project_state and not runtime_transaction.preserved_runtime:
                        # prepare() moved the prior venv into recovery before building
                        # the candidate; project migration dependencies come from it.
                        _add_runtime_site_packages(venv_python(runtime_transaction.backup))
                    migration_result = migrate_release_state(
                        state_dir,
                        config=cfg,
                        create_backup=state_backup_enabled if not state_was_empty else False,
                        migrate_project_state=migrate_project_state,
                        lease=lease,
                        **({"backup_parent": backup_parent} if backup_parent is not None else {}),
                    )
                embedding_reset_backup = migration_result.get("embedding_reset_backup")
                if not preserve_current_state and not state_was_empty and state_backup_enabled:
                    backups = migration_result.get("backups")
                    if not isinstance(backups, list) or not backups:
                        raise UnverifiedSetupStateRollbackError(
                            "state migration did not produce a verified rollback backup"
                        )
                    backup_path = Path(str(backups[0]))
                    _state_migrations_module._verify_backup_manifest(backup_path)

                # The setup path creates this manifest only after payload swap.
                # Preserve exact prior bytes so any later transaction failure
                # restores the prior install identity before the old service.
                install_manifest_touched = True
                write_install_manifest(install_dir)
                new_identity = read_install_identity(install_dir)
                if (migration_from is None and previous_install_identity is not None
                        and new_identity != previous_install_identity):
                    raise InstallIdentityError("setup changed the existing installation identity")
                state_owner_transfer = transfer_setup_state_owner(
                    lease,
                    migration=migration_from is not None,
                    previous_identity=previous_install_identity,
                    new_identity=new_identity,
                    previous_owner=previous_owner,
                    state_was_empty=state_was_empty,
                    needs_legacy_adoption=needs_legacy_adoption,
                )
            if not state_was_empty and not state_backup_enabled:
                log("WARNING: state backups are disabled; rollback of existing state is not guaranteed.")
            return True, str(migration_result.get("status", "completed"))
        except (Exception, KeyboardInterrupt) as exc:
            if (
                state_migration_attempted
                and not preserve_current_state
                and not state_was_empty
                and not state_backup_enabled
                and not (
                    isinstance(exc, _state_migrations_module.StateMigrationError)
                    and getattr(exc, "original_state_restored", None) is True
                )
            ):
                migration_error = UnverifiedSetupStateRollbackError(
                    "existing state rollback is not guaranteed because backups were disabled; "
                    f"{str(exc) or type(exc).__name__}"
                )
            else:
                migration_error = exc
            return False, str(migration_error) or type(migration_error).__name__
        finally:
            sys.path[:] = original_sys_path

    def activate_candidate_after_swap() -> tuple[bool, str]:
        nonlocal activation_error, candidate_service_registration_attempted
        nonlocal candidate_service_may_be_running, ollama_setup_ok, ollama_model_report, native_preprocessing_report
        nonlocal qualified_stock_report
        nonlocal managed_llama_cpp_selected, managed_llama_cpp_ok, service_ok, basalt_provision_report
        nonlocal external_setup_started
        migrated, detail = migrate_state_after_swap()
        if not migrated:
            return False, detail

        install_phase(args, "Checking the inference backend and selected models")
        external_setup_started = True
        try:
            ollama_setup_ok = ensure_ollama_for_setup(
                cfg, install_dir, allow_install=not args.skip_ollama_install
            )
            ollama_model_report = pull_ollama_models(cfg)
            native_preprocessing_report = provision_native_preprocessing_models(
                cfg, skip_download=bool(args.skip_model_pull),
            )
            if cfg.get("_setup_qualified_stock"):
                from local_ai_hub.recipe_stock_setup import stage_fresh_stock_recipes
                qualified_stock_report = stage_fresh_stock_recipes(cfg["_setup_qualified_stock"])
                log("Qualified stock staging (runtime inactive): " + json.dumps(qualified_stock_report, ensure_ascii=False))
            managed_llama_cpp_selected = (llama_cpp_managed_selected(cfg)
                                          or llama_cpp_backend_selection(cfg) == "ollama + llama.cpp (managed)")
            managed_llama_cpp_ok = ensure_llama_cpp_for_setup(cfg)
            if cfg.get("_setup_basalt_provision"):
                install_phase(args, "Provisioning optional Basalt artifacts without inference")
                basalt_provision_report = provision_basalt_for_setup(cfg, native_fallback_ready=managed_llama_cpp_ok is True)
        except (Exception, KeyboardInterrupt) as exc:
            activation_error = exc
            return False, f"configured model provisioning failed: {str(exc) or type(exc).__name__}"

        if not service_required:
            log("Skipping Hub restart because persistent service management is disabled.")
            return True, detail

        install_phase(args, "Setting up the service")
        candidate_service_registration_attempted = True
        candidate_service_may_be_running = True
        service_ok = install_persistent_service(
            hub_python, install_dir,
            **({"migration": True} if migration_from is not None else {}),
        )
        if not service_ok:
            activation_error = RuntimeError("Persistent service registration failed.")
            return False, "persistent service registration failed"
        try:
            run(
                [str(hub_python), str(install_dir / "tools" / "hubctl.py"),
                 "start" if args.leave_managed_ollama_running else "restart"],
                check=True,
                timeout=420,
            )
            verify_service_ready(install_dir)
        except (Exception, KeyboardInterrupt) as exc:
            activation_error = exc
            service_ok = False
            return False, f"candidate service activation failed: {str(exc) or type(exc).__name__}"
        if cfg.get("_setup_qualified_stock") and qualified_stock_report.get("status") == "staged_pending_smoke":
            from local_ai_hub.recipe_stock_setup import prepare_fresh_preprocessing
            try:
                qualified_stock_report["preprocessing_preparation"] = prepare_fresh_preprocessing(
                    cfg["_setup_qualified_stock"], qualified_stock_report, cfg, install_dir / "config.toml")
            except (OSError, ValueError, TypeError, KeyError, RuntimeError):
                qualified_stock_report["preprocessing_preparation"] = {
                    "status": "outcome_unknown", "do_not_retry": True}
            from local_ai_hub.recipe_stock_setup import prepare_fresh_stock_role
            policy = cfg.get("recipe_discovery", {})
            roles = policy.get("setup_smoke_roles", []) if isinstance(policy, dict) else []
            preprocessing = qualified_stock_report["preprocessing_preparation"]
            if isinstance(roles, list) and not preprocessing.get("do_not_retry"):
                for role in ("embedding", "vision"):
                    if role not in roles:
                        continue
                    try:
                        result = prepare_fresh_stock_role(
                            cfg["_setup_qualified_stock"], qualified_stock_report, cfg,
                            install_dir / "config.toml", role=role)
                    except (OSError, ValueError, TypeError, KeyError, RuntimeError):
                        result = {"status": "outcome_unknown", "do_not_retry": True}
                    qualified_stock_report.setdefault("stock_preparation", {})[role] = result
                    if result.get("do_not_retry"):
                        break
        return True, detail

    def restore_runtime_before_rollback() -> tuple[bool, str]:
        if candidate_service_may_be_running:
            stopped, detail = _update_transaction_module.stop_existing_runtime(
                install_dir,
                hub_python,
                install_dir / "tools" / "service.py",
                run,
                leave_managed_ollama_running=args.leave_managed_ollama_running,
            )
            if not stopped:
                return False, f"candidate service stop could not be confirmed: {detail}"
        # Core runtime installation can fail before the state lease or migration.
        # No state or identity mutation has occurred in that case, even when
        # backups were explicitly disabled.
        if not state_migration_attempted:
            return runtime_transaction.rollback()
        if candidate_service_registration_attempted and not previous_service_registered:
            try:
                result = run(
                    [str(hub_python), str(install_dir / "tools" / "service.py"), "uninstall"],
                    check=False,
                    timeout=90,
                    capture=True,
                    env={**os.environ, "LOCAL_AI_CONFIG": str(install_dir / "config.toml")},
                )
            except (Exception, KeyboardInterrupt) as exc:
                return False, f"candidate service registration cleanup failed: {exc}"
            if getattr(result, "returncode", None) != 0:
                return False, "candidate service registration cleanup was not confirmed"
        # Even when state cannot be restored, remove a newly registered
        # candidate service so its manager cannot launch it against that state.
        if not preserve_current_state and not state_was_empty and not state_backup_enabled:
            return False, "existing state rollback cannot be confirmed because setup backups are disabled"
        if isinstance(migration_error, UnverifiedSetupStateRollbackError) and not state_was_empty:
            return False, str(migration_error)
        if (
            isinstance(migration_error, _state_migrations_module.StateMigrationError)
            and migration_error.original_state_restored is not True
            and not state_was_empty
        ):
            return False, (
                "original state restoration is unconfirmed; keep runtime and payload recovery copies; "
                f"verified state backup at {migration_error.backup_path}"
            )
        try:
            with state_directory_lease(state_dir) as lease:
                installed_config = load_hub_config(
                    str(install_dir / "config.toml"), probe_hardware=False,
                )
                installed_state_dir = expand(str(
                    installed_config.get("server", {}).get("state_dir", install_dir / "state")
                ))
                if installed_state_dir != state_dir:
                    raise InstallIdentityError("configured state path changed before rollback")
                if state_owner_transfer is not None:
                    restore_state_owner(lease, state_owner_transfer)
                if migration_result:
                    if embedding_reset_backup:
                        restore_embedding_reset_backup(state_dir, Path(embedding_reset_backup))
                    backups = migration_result.get("backups", [])
                    if backups:
                        _state_migrations_module.restore_state_backup(state_dir, Path(backups[0]), lease=lease)
                    elif state_was_empty:
                        clear_state_created_from_empty(lease)
                elif state_was_empty:
                    clear_state_created_from_empty(lease)
                restore_install_manifest_snapshot()
        except (Exception, KeyboardInterrupt) as exc:
            return False, f"state or install identity rollback could not be verified: {exc}"
        if (not preserve_current_state and previous_state_version is not None
                and _state_migrations_module.read_state_version(state_dir) != previous_state_version):
            return False, "previous state version could not be restored; keep the runtime and payload recovery copies"
        return runtime_transaction.rollback()

    def finish_rollback() -> None:
        nonlocal rollback_confirmed
        if resume_previous_service:
            verify_previous_service_owner(
                previous_install_dir, state_dir, previous_install_identity,
                initial_state_owner_status=initial_state_owner_status,
            )
            if migration_from is not None and not install_persistent_service(
                old_python, previous_install_dir, migration=True,
            ):
                raise RuntimeError("previous service registration could not be restored")
            result = run(
                [str(old_python), str(old_service), "start"],
                check=False,
                timeout=90,
                capture=True,
                env={**os.environ, "LOCAL_AI_CONFIG": str(previous_install_dir / "config.toml")},
            )
            if getattr(result, "returncode", None) != 0:
                raise RuntimeError("previous service start could not be confirmed")
            verify_service_ready(previous_install_dir)
        if runtime_transaction.recovery.exists():
            cleaned, detail = runtime_transaction.cleanup()
            if not cleaned:
                raise RuntimeError(detail)
        rollback_confirmed = True

    try:
        prior_codex_transport = previous_codex_transport_bytes(install_dir)
    except (OSError, ValueError):
        # The actual payload/generation ownership guards still refuse a
        # conflict; never invent a previously selected transport.
        prior_codex_transport = None
    if not copy_install_tree(
        install_dir, config_source,
        before_commit=stop_before_commit,
        after_swap=activate_candidate_after_swap,
        before_rollback=restore_runtime_before_rollback,
        after_rollback=finish_rollback,
    ):
        log("Setup incomplete: install transaction did not commit; runtime setup and service start skipped.")
        if activation_error is not None:
            recovery_directory = runtime_transaction.recovery if runtime_transaction.recovery.exists() else None
            write_setup_failure_report(
                install_dir,
                state_dir,
                stage="candidate_activation",
                error=activation_error,
                automatic_rollback="completed" if rollback_confirmed else "unconfirmed",
                recovery_directory=recovery_directory,
                external_setup_effects=external_setup_started,
            )
        elif core_runtime_error is not None:
            write_setup_failure_report(install_dir, state_dir, stage="core_runtime", error=str(core_runtime_error) or type(core_runtime_error).__name__)
        elif migration_error is not None:
            write_migration_failure_report(
                install_dir, state_dir, stage="apply", error=migration_error, selected=setup_choices
            )
            log(f"Recovery guide: {SOURCE_ROOT / 'docs' / 'INSTALLER_RECOVERY.md'}")
        elif runtime_stop_result[0] is not None and not runtime_stop_result[0][0]:
            write_setup_failure_report(
                install_dir, state_dir, stage="service_stop", error=runtime_stop_result[0][1],
            )
        else:
            write_setup_failure_report(
                install_dir, state_dir, stage="install_payload", error="Install transaction did not commit."
            )
        return 1
    runtime_cleaned, runtime_cleanup_detail = runtime_transaction.commit()
    if not runtime_cleaned:
        log(f"WARNING: {runtime_cleanup_detail}")
    try:
        removed_artifacts = discard_stale_migration_artifacts(state_dir)
        if removed_artifacts:
            migration_result["discarded_migration_artifacts"] = removed_artifacts
    except (OSError, RuntimeError, ValueError) as exc:
        log(f"WARNING: older state recovery copies were retained: {exc}")
    log(f"State migration status: {migration_result.get('status')} (version {migration_result.get('version')}).")
    for backup_path in migration_result.get("backups", []):
        log(f"Verified state backup: {backup_path}")
    for warning in migration_result.get("warnings", []):
        log(f"WARNING: state migration cleanup: {warning}")
    installed_config = install_dir / "config.toml"
    cfg = load_hub_config(str(installed_config))
    apply_setup_choices(args, cfg, setup_choices)
    if getattr(args, "ollama_model", None):
        if getattr(args, "skip_model_pull", False):
            raise ValueError("--ollama-model cannot be combined with --skip-model-pull")
        unknown = set(args.ollama_model) - set(_configured_ollama_model_candidates(cfg))
        if unknown:
            raise ValueError(f"Ollama selection differs from the configured models: {', '.join(sorted(unknown))}")
        cfg["_setup_ollama_models"] = set(args.ollama_model)
    state_dir = expand(str(cfg.get("server", {}).get("state_dir", install_dir / "state")))
    if args.skip_model_pull:
        cfg.setdefault("features", {})["pull_models_during_setup"] = False
    fp4_model_catalog: dict[str, Any] = {"status": "unavailable", "catalog_version": "unavailable"}
    try:
        source_src = str(SOURCE_ROOT / "src")
        if source_src not in sys.path:
            sys.path.insert(0, source_src)
        from local_ai_hub.fp4_capabilities import load_fp4_catalog

        catalog = load_fp4_catalog()
        hardware = cfg.get("_hardware", {})
        routes = hardware.get("fp4_model_routes", {}) if isinstance(hardware, dict) else {}
        fp4_model_catalog = {
            "status": "loaded" if catalog.get("catalog_version") != "unavailable" else "unavailable",
            "catalog_version": catalog.get("catalog_version", "unavailable"),
            "checked_at": catalog.get("checked_at"),
            "selected_routes": routes if isinstance(routes, dict) else {},
        }
        log(f"FP4 catalog: {fp4_model_catalog['catalog_version']} (pre-checked static data; no model audit run).")
    except Exception as exc:
        fp4_model_catalog = {"status": "unavailable", "catalog_version": "unavailable", "reason": str(exc)}
        log(f"NOTICE: static FP4 catalog unavailable; configured routes are retained: {exc}")
    existing_dependency_tools = (runtime_transaction.preserved_runtime
                                 or repair_groups and runtime_transaction.reused_runtime)

    def main_requirements(requirement: Path) -> bool:
        return requirement.name in main_reused or install_requirements(
            hub_python, requirement, optional=True,
            **({"upgrade_tools": False} if existing_dependency_tools else {}))

    token_economy_result: dict[str, Any] = {"status": "not_selected"}
    if not args.skip_token_economy:
        try:
            token_economy_result = install_token_economy_suite(
                install_dir, hub_python, allow_external_tools=True,
                **({"dependencies_verified": True} if "requirements-token-economy.txt" in main_reused else {}),
                **({"upgrade_tools": False} if existing_dependency_tools else {}),
            )
        except Exception as exc:
            token_economy_result = {"status": "failed", "error": str(exc)}
            log(f"WARNING: Token Economy setup stopped early: {exc}")

    serena: Path | None = None
    setup_cfg = cfg.get("setup", {})
    if args.adopt_existing_hub_blocks or setup_cfg.get("adopt_existing_hub_blocks", True):
        _ADOPT_UNOWNED_HUB_BLOCKS = True
    install_phase(args, "Installing selected tools and search components")
    serena_selected = serena_setup_selected(cfg, skip_tools=args.skip_tools)
    if serena_selected:
        serena = install_tool_env(install_dir, "serena", str(cfg.get("tools", {}).get("serena_package", "serena-agent==1.7.0")), ["serena"])

    features = cfg.get("features", {})
    model_cfg = cfg.get("models", {})
    embedding_backend = str(model_cfg.get("embedding_backend", "sentence-transformers")).lower()
    local_nlp_requirements = install_dir / "requirements-local-nlp.txt"
    needs_local_nlp = bool(features.get("rag", True)) and embedding_backend in {"sentence-transformers", "auto"}
    local_nlp_ok = False
    local_nlp_preload_ok: bool | None = None
    local_nlp_model_report: dict[str, Any] = {
        "status": "not_needed" if not needs_local_nlp else "not_started",
        "models": {},
    }
    if needs_local_nlp and features.get("install_local_nlp_dependencies", True):
        local_nlp_ok = main_requirements(local_nlp_requirements)
        if not local_nlp_ok:
            local_nlp_model_report["status"] = "dependencies_unavailable"
        elif args.skip_local_nlp_preload:
            local_nlp_model_report["status"] = "skipped"
        else:
            try:
                preload_result = run(
                    [
                        str(hub_python), str(install_dir / "tools" / "prefetch_local_nlp.py"), "--json",
                        "--allow-hf-downloads" if setup_choices.get("download_hf_models", False)
                        else "--no-hf-downloads",
                    ],
                    check=False, timeout=1800, capture=True,
                )
                try:
                    parsed = json.loads(preload_result.stdout or "")
                except (json.JSONDecodeError, TypeError):
                    parsed = None
                if isinstance(parsed, dict):
                    local_nlp_model_report = {
                        "status": "ready" if parsed.get("success") is True else "unavailable",
                        "models": {
                            "embedding": parsed.get("embedding"),
                        },
                    }
                    local_nlp_preload_ok = parsed.get("success") is True
                else:
                    local_nlp_model_report["status"] = "unavailable"
                    local_nlp_preload_ok = False
            except Exception as exc:
                local_nlp_model_report["status"] = "unavailable"
                local_nlp_preload_ok = False
                log(f"WARNING: local NLP model preload failed: {exc}")
    elif needs_local_nlp:
        local_nlp_model_report["status"] = "disabled"

    needs_openvino = needs_openvino_for_setup(cfg)
    ov_cfg = cfg.get("openvino", {})
    install_openvino = (
        needs_openvino
        and features.get("install_openvino_dependencies", True)
        and bool(ov_cfg.get("enabled", True))
        and bool(ov_cfg.get("auto_install", True))
    )
    openvino_ok = False
    openvino_preload_ok: bool | None = None
    openvino_model_report: dict[str, Any] = {
        "status": "not_needed" if not needs_openvino else "not_started",
        "models": {},
    }
    if install_openvino:
        openvino_ok = main_requirements(install_dir / "requirements-openvino.txt")
        if not openvino_ok:
            openvino_model_report["status"] = "dependencies_unavailable"
        elif args.skip_local_nlp_preload:
            openvino_model_report["status"] = "skipped"
        else:
            try:
                preload_result = run(
                    [
                        str(hub_python), str(install_dir / "tools" / "prefetch_openvino.py"),
                        "--allow-hf-downloads" if setup_choices.get("download_hf_models", False)
                        else "--no-hf-downloads",
                    ],
                    check=False, timeout=1800, capture=True,
                )
                try:
                    parsed = json.loads(preload_result.stdout or "")
                except (json.JSONDecodeError, TypeError):
                    parsed = None
                requested_models = {
                    "embedding": embedding_backend == "openvino" and bool(features.get("rag", True)),
                }
                model_results: dict[str, Any] = {}
                for name, requested in requested_models.items():
                    if not requested:
                        model_results[name] = {"status": "not_selected"}
                    elif isinstance(parsed, dict) and isinstance(parsed.get(name), dict):
                        result = parsed[name]
                        if result.get("success") is not True:
                            status = "unavailable"
                        elif str(result.get("backend", "")).lower() == "openvino":
                            status = "ready"
                        else:
                            status = "fallback"
                        model_results[name] = {
                            "status": status,
                            "model": result.get("model"),
                            "backend": result.get("backend"),
                            "device": result.get("device"),
                        }
                    else:
                        model_results[name] = {"status": "unavailable"}
                attempted = [m for m in model_results.values() if m.get("status") != "not_selected"]
                all_ready = bool(attempted) and all(m.get("status") == "ready" for m in attempted)
                openvino_model_report = {
                    "status": (
                        "ready" if all_ready
                        else "fallback" if attempted and all(m.get("status") in {"ready", "fallback"} for m in attempted)
                        else "unavailable" if attempted
                        else "not_selected"
                    ),
                    "models": model_results,
                }
                openvino_preload_ok = all_ready if attempted else None
            except Exception as exc:
                openvino_model_report["status"] = "unavailable"
                openvino_preload_ok = False
                log(f"WARNING: OpenVINO model preload failed: {exc}")
    elif needs_openvino:
        openvino_model_report["status"] = "disabled"

    if needs_openvino and not openvino_ok and features.get("install_local_nlp_dependencies", True):
        # CPU fallback is part of the OpenVINO reliability contract. Install its
        # lightweight SentenceTransformers dependency even when Intel acceleration
        # was explicitly disabled, auto-install was disabled, or the optional
        # OpenVINO install failed. Users can still disable both dependency installers.
        main_requirements(local_nlp_requirements)

    # The neural Decision checkpoint is retired. Legacy installer choices must
    # never download weights or prepare its isolated runtime.
    if setup_choices.get("laya_runtime", False):
        log("Legacy Laya runtime selection ignored; Decision uses on-demand CPU artifacts.")

    optional_runtime_extras: dict[str, dict[str, Any]] = {}
    for choice, requirement in (
        ("ast_index", "requirements-ast-index.txt"),
        ("performance", "requirements-performance.txt"),
        ("profiling", "requirements-profiling.txt"),
    ):
        selected = bool(setup_choices.get(choice, False))
        installed = (
            main_requirements(install_dir / requirement)
            if selected else None
        )
        optional_runtime_extras[choice] = {
            "selected": selected,
            "status": "installed" if installed is True else "failed" if selected else "not_selected",
        }

    selected_agents = cfg.get("agents", {})
    agent_locations = agent_path_overrides(cfg)
    if not args.skip_agent_config and bool(setup_cfg.get("install_agent_configs", True)) and include_companion:
        _add_runtime_site_packages(hub_python)
        if selected_agents.get("codex", True):
            codex = shutil.which("codex")
            explicit_codex_home = agent_locations.get("codex")
            active_codex_home = default_agent_paths()["codex"]
            if explicit_codex_home and explicit_codex_home.resolve() != active_codex_home.resolve():
                log(f"Codex companion CLI check requires the selected CODEX_HOME: {explicit_codex_home}")
            elif codex:
                from local_ai_hub.repo_plan.host_hooks import ensure_codex_superpowers
                try:
                    dependency = ensure_codex_superpowers(Path(codex).absolute(), repo_root=install_dir)
                except (OSError, ValueError) as exc:
                    dependency = {"success": False, "error": str(exc)}
                if not dependency.get("success"):
                    log(f"Setup incomplete: Codex Superpowers dependency: {json.dumps(dependency)}")
                    write_setup_failure_report(
                        install_dir, state_dir, stage="codex_superpowers", error=dependency.get("error", "dependency setup failed")
                    )
                    return 1
                log("Codex Superpowers dependency is installed and enabled.")
            else:
                log("Codex was not found on PATH; its Superpowers dependency was not checked.")
        if selected_agents.get("gemini", True):
            gemini = shutil.which("gemini")
            if gemini:
                from local_ai_hub.repo_plan.host_hooks import ensure_gemini_superpowers
                try:
                    dependency = ensure_gemini_superpowers(Path(gemini).absolute(), repo_root=install_dir)
                except (OSError, ValueError) as exc:
                    dependency = {"success": False, "error": str(exc)}
                if not dependency.get("success"):
                    log(f"Setup incomplete: Gemini Superpowers dependency: {json.dumps(dependency)}")
                    write_setup_failure_report(
                        install_dir, state_dir, stage="gemini_superpowers", error=dependency.get("error", "dependency setup failed")
                    )
                    return 1
                log("Gemini Superpowers dependency is present; host activation still requires verification.")
            else:
                log("Gemini CLI was not found on PATH; its Superpowers dependency was not checked.")

    agent_config_error: str | None = None
    agent_config_manual_actions: list[str] = []
    agent_config_selected = not args.skip_agent_config and bool(setup_cfg.get("install_agent_configs", True))
    generation_source_verification = getattr(args, "_generation_source_verification", None)
    generation_setup_ids: list[str] = []
    try:
        if agent_config_selected:
            agent_config_manual_actions = configure_agents(
                install_dir, hub_python, serena, cfg,
                include_companion=include_companion,
                agent_components=setup_choices,
                interactive=not args.non_interactive and sys.stdin.isatty(),
                previous_codex_transport=prior_codex_transport,
                reviewed_defaults=reviewed_defaults,
                **({"generation_setup_ids": generation_setup_ids} if generation_source_verification is not None else {}),
            )
        else:
            generation_id = write_generated_agent_manifests(
                install_dir, hub_python, serena, cfg,
                installed_codex_transport=_canonical_previous_codex_transport(prior_codex_transport),
                reviewed_defaults=reviewed_defaults,
            )
            if generation_id is not None:
                generation_setup_ids.append(generation_id)
    except Exception as exc:
        agent_config_error = str(exc)
        log(f"WARNING: agent configuration was incomplete: {exc}")

    try:
        run([str(hub_python), str(install_dir / "tools" / "doctor.py")], check=False, timeout=60)
    except Exception as exc:
        log(f"WARNING: doctor could not complete: {exc}")

    hw = cfg.get("_hardware", {})
    manual_actions: list[str] = []
    if not runtime_cleaned:
        manual_actions.append(runtime_cleanup_detail)
    manual_actions.extend(agent_config_manual_actions)
    if needs_local_nlp and not features.get("install_local_nlp_dependencies", True):
        manual_actions.append("Local NLP dependencies were disabled; use the installation guide if embeddings are needed.")
    elif needs_local_nlp and not local_nlp_ok:
        manual_actions.append("Local NLP dependency installation failed; CPU/runtime fallback may be limited.")
    if local_nlp_preload_ok is False:
        manual_actions.append("Hugging Face local NLP model preload failed; check network access and model cache. Enable the saved Hugging Face download choice in the installer to fetch missing models, then follow the recovery guide.")
    elif needs_local_nlp and local_nlp_model_report.get("status") == "skipped":
        manual_actions.append("Hugging Face model preload was skipped; see the recovery guide to download selected models later.")
    if needs_openvino and not install_openvino:
        manual_actions.append("OpenVINO was needed but disabled by configuration or installer choice; CPU fallback remains available.")
    elif needs_openvino and not openvino_ok:
        manual_actions.append("OpenVINO dependencies or model preload failed; use the Intel acceleration guide if required.")
    if openvino_preload_ok is False:
        manual_actions.append("OpenVINO was not the active backend for every selected model (some may have used CPU fallback); check network access, drivers, and model cache. Enable the saved Hugging Face download choice in the installer to fetch missing models, then follow the recovery guide.")
    elif needs_openvino and openvino_model_report.get("status") == "skipped":
        manual_actions.append("OpenVINO model preload was skipped; see the recovery guide to download selected models later.")
    for name, result in optional_runtime_extras.items():
        if result["status"] == "failed":
            manual_actions.append(f"Optional {name.replace('_', '-')} packages failed to install; see the runtime-extra recovery steps in the installation guide.")
    if ollama_model_report["unavailable"]:
        manual_actions.append(
            "Ollama model downloads failed or were unavailable: "
            + ", ".join(ollama_model_report["unavailable"])
            + ". See the recovery guide."
        )
    if native_preprocessing_report.get("unavailable"):
        manual_actions.append("Native preprocessing model unavailable: " + ", ".join(native_preprocessing_report["unavailable"]))
    if qualified_stock_report["status"] == "staged_pending_smoke":
        manual_actions.append("Review staged stock recipes and activation status in Model inventory and Recipe discovery.")
    if basalt_provision_report["status"] == "unavailable":
        manual_actions.append("Optional Basalt provisioning incomplete; native CUDA routing was not changed: " + basalt_provision_report["error"])
    if not args.skip_token_economy:
        if token_economy_result.get("error"):
            manual_actions.append(
                f"Token Economy setup stopped early: {token_economy_result['error']}. See the recovery guide."
            )
        if token_economy_result.get("dependencies") != "installed":
            manual_actions.append("Token Economy Python dependencies did not install; see the recovery guide.")
        if token_economy_result.get("wrappers") != "installed":
            manual_actions.append("Token Economy command wrappers were not created; see the recovery guide.")
        else:
            manual_actions.append(
                "If newly installed Token Economy commands are not visible, open a new terminal to reload PATH."
            )
        missing_external = [
            name for name, details in token_economy_result.get("external_tools", {}).items()
            if isinstance(details, dict) and details.get("status") == "not_detected_after_install"
        ]
        if missing_external:
            manual_actions.append(
                "Optional CLI tools were not detected after setup (" + ", ".join(missing_external)
                + "); reopen the terminal and follow the recovery guide if still missing."
            )
    if not ollama_setup_ok and ollama_setup_required(cfg):
        manual_actions.append("Ollama setup did not complete although the configured provider requires it.")
    if managed_llama_cpp_selected and not managed_llama_cpp_ok:
        manual_actions.append(
            "Managed llama.cpp or its configured model is not ready; inspect the exact error, "
            "preserve the configured provider, and follow the llama.cpp steps in docs/INSTALLER_RECOVERY.md."
        )
    if serena_selected and serena is None:
        manual_actions.append("Serena installation did not complete; rerun setup or follow the external-tool guide.")
    if not args.skip_agent_config and bool(setup_cfg.get("install_agent_configs", True)):
        if agent_config_error:
            manual_actions.append(
                f"Agent MCP/skills/instruction setup failed or was partial: {agent_config_error}. Read the recovery guide."
            )
        else:
            manual_actions.append("Restart configured coding agents so they reload MCP, skills, and instructions.")
    agent_names = ("codex", "claude", "gemini", "antigravity", "cursor", "windsurf", "copilot", "opencode", "devin")
    agent_manual_actions_by_provider = provider_manual_actions(agent_config_manual_actions)
    agent_component_selection = {
        name: {
            component: bool(
                agent_config_selected
                and cfg.get("agents", {}).get(name, False)
                and setup_choices.get(f"agent_{name}_{component}", True)
                and not (
                    name == "devin"
                    and cfg.get("agents", {}).get("devin_plugin_route", False)
                    and component in {"mcp", "skills"}
                )
                and (
                    component != "instructions"
                    or cfg.get("tool_policy", {}).get("install_global_instructions", True)
                )
            )
            for component in ("mcp", "skills", "instructions")
        }
        for name in agent_names
    }
    agent_component_installation = {
        name: {
            component: provider_setup_component_state(
                selected,
                batch_error=agent_config_error,
                manual_actions=agent_manual_actions_by_provider[name],
            )
            for component, selected in components.items()
        }
        for name, components in agent_component_selection.items()
    }
    agent_setup_selection = {
        name: bool(
            agent_config_selected
            and cfg.get("agents", {}).get(name, False)
        )
        for name in agent_names
    }
    hook_setup_agents = {"claude", "gemini", "antigravity", "cursor", "windsurf", "copilot", "devin"}
    agent_hook_installation: dict[str, str] = {}
    for name in agent_names:
        if name in hook_setup_agents:
            selected = agent_setup_selection[name] and bool(setup_choices.get(f"agent_{name}_hooks", True))
            agent_hook_installation[name] = provider_setup_component_state(
                selected,
                batch_error=agent_config_error,
                manual_actions=agent_manual_actions_by_provider[name],
            )
        elif name == "codex":
            agent_hook_installation[name] = (
                "bundled_in_plugin_not_installed_by_setup" if agent_setup_selection[name]
                else "not_selected"
            )
        elif name == "opencode":
            agent_hook_installation[name] = "not_separate_from_plugin"
        else:
            agent_hook_installation[name] = "not_supported_by_hub_setup"
    agent_plugin_installation: dict[str, str] = {}
    for name in agent_names:
        if name == "opencode":
            selected = agent_setup_selection[name] and bool(setup_choices.get("agent_opencode_plugin", True))
            agent_plugin_installation[name] = provider_setup_component_state(
                selected,
                batch_error=agent_config_error,
                manual_actions=agent_manual_actions_by_provider[name],
            )
        elif name == "codex":
            agent_plugin_installation[name] = "bundled_external_installation_and_trust_not_probed"
        elif name == "antigravity":
            route_selected = (
                agent_setup_selection[name]
                and bool(setup_choices.get("agent_antigravity_mcp", True))
                and bool(setup_choices.get("agent_antigravity_hooks", True))
            )
            if not agent_setup_selection[name]:
                agent_plugin_installation[name] = "not_selected"
            elif not route_selected:
                agent_plugin_installation[name] = "component_selection_not_selected"
            elif agent_config_error:
                agent_plugin_installation[name] = "outcome_unknown_after_batch_error"
            else:
                profile_homes = [path for path, owners in _gemini_targets(selected_agents, agent_locations).items()
                                 if "antigravity" in owners]
                agent_plugin_installation[name] = (
                    "manifest_present_trust_not_observed"
                    if profile_homes and all(antigravity_plugin_installed(home) for home in profile_homes)
                    else "selected_but_plugin_not_present"
                )
        elif name == "devin":
            agent_plugin_installation[name] = (
                "selected_for_manual_install" if agent_setup_selection[name]
                and cfg.get("agents", {}).get("devin_plugin_route", False)
                else "bundled_external_installation_and_trust_not_probed"
            )
        elif name in {"claude", "gemini", "antigravity", "cursor", "copilot", "devin"}:
            agent_plugin_installation[name] = "bundled_external_installation_and_trust_not_probed"
        else:
            agent_plugin_installation[name] = "not_supported_by_hub_setup"
    provider_status = provider_integration_status(
        agent_names, agent_setup_selection, agent_component_installation,
        agent_hook_installation, agent_plugin_installation,
        batch_error=agent_config_error,
        manual_actions_by_provider=agent_manual_actions_by_provider,
    )
    selected_components = {
        "ollama_models": bool(
            not args.skip_model_pull
            and features.get("pull_models_during_setup", False)
            and ollama_setup_required(cfg)
        ),
        "managed_llama_cpp": managed_llama_cpp_selected,
        "local_nlp": bool(setup_choices.get("local_nlp")),
        "openvino": bool(setup_choices.get("openvino")),
        "download_hf_models": bool(setup_choices.get("download_hf_models", False)),
        "laya_runtime": False,
        "ast_index": bool(setup_choices.get("ast_index")),
        "performance": bool(setup_choices.get("performance")),
        "profiling": bool(setup_choices.get("profiling")),
        "serena": serena_selected,
        "token_economy": not args.skip_token_economy,
        "agent_config": bool(
            not args.skip_agent_config and setup_cfg.get("install_agent_configs", True)
        ),
        "service": bool(setup_choices.get("service")),
        "companion_skills": bool(setup_choices.get("companion_skills")),
        "agents": {
            name: bool(
                not args.skip_agent_config
                and setup_cfg.get("install_agent_configs", True)
                and cfg.get("agents", {}).get(name, False)
            )
            for name in agent_names
        },
        "agent_components": agent_component_selection,
    }
    if embedding_reset_backup:
        try:
            discard_embedding_reset_backup(state_dir, embedding_reset_backup)
            embedding_reset_backup = None
        except (OSError, RuntimeError, ValueError) as exc:
            log(f"Setup incomplete: v8 embedding reset backup cleanup failed: {exc}")
            write_setup_failure_report(install_dir, state_dir, stage="embedding_reset_cleanup", error=exc)
            return 1

    install_report = {
        "schema_version": 1,
        "created_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "status": "completed_with_manual_steps" if manual_actions else "completed",
        "hub_version": __version__,
        "source_revision": getattr(args, "expected_revision", None),
        "dependency_manifest_digests": dependency_manifest_digests(
            install_dir, tuple(name for name in _update_transaction_module.PAYLOAD_FILES
                               if name.startswith("requirements-") or name == "pyproject.toml")),
        "dependency_reuse": {"main_environment_preserved": runtime_transaction.preserved_runtime,
                             "incremental_core_repair": bool("requirements-core.txt" in repair_groups and runtime_transaction.reused_runtime),
                             "repaired_main_manifests": list(repair_groups) if runtime_transaction.reused_runtime else [],
                             "verified_main_manifests": sorted(main_reused),
                             "verified_isolated_laya_manifests": []},
        "install_dir": str(install_dir),
        "state_dir": str(expand(str(cfg.get("server", {}).get("state_dir", install_dir / "state")))),
        "profile": hw.get("profile", "unknown"),
        "model_provider": cfg.get("models", {}).get("provider", "configured"),
        "selected": selected_components,
        "model_provisioning": {
            "ollama_setup_ok": ollama_setup_ok,
            "ollama_models": ollama_model_report,
            "native_preprocessing_models": native_preprocessing_report,
            "qualified_stock_recipes": qualified_stock_report,
            "basalt_reference": basalt_provision_report,
            "ollama_model_pull_failures": ollama_model_report["unavailable"],
            "fp4_model_catalog": fp4_model_catalog,
            "managed_llama_cpp_selected": managed_llama_cpp_selected,
            "managed_llama_cpp_ok": managed_llama_cpp_ok,
            "native_foreground_models": {
                "status": "provisioned_on_demand" if managed_llama_cpp_ok else "unavailable",
                "models": list(managed_model_names(cfg.get("llama_cpp", {}))),
                "runtime_admitted": None,
            } if cfg.get("llama_cpp", {}).get("lazy_load_models") is True else {"status": "not_selected", "models": []},
            "hugging_face_model_preload": local_nlp_preload_ok,
            "hugging_face_models": local_nlp_model_report,
            "openvino_model_preload": openvino_preload_ok,
            "hugging_face_downloads_enabled": bool(setup_choices.get("download_hf_models", False)),
            "openvino_models": openvino_model_report,
            "laya_runtime_dependencies": "retired",
            "laya_cpu_verified": None,
            "laya_gpu_device_verified": None,
            "laya_checkpoint": {"status": "retired", "configured": False, "integrity_check": "not_run"},
            "optional_runtime_extras": optional_runtime_extras,
        },
        "token_economy": token_economy_result,
        "installed": {
            "token_economy": (
                "installed"
                if token_economy_result.get("dependencies") == "installed"
                and token_economy_result.get("wrappers") == "installed"
                else token_economy_result.get("status", "partial")
            ),
            "local_nlp": "installed" if local_nlp_ok else ("not_needed" if not needs_local_nlp else "not_installed"),
            "openvino": "installed" if openvino_ok else ("not_needed" if not needs_openvino else "not_installed"),
            "laya_runtime": "retired",
            "ast_index": optional_runtime_extras["ast_index"]["status"],
            "performance": optional_runtime_extras["performance"]["status"],
            "profiling": optional_runtime_extras["profiling"]["status"],
            "managed_llama_cpp": (
                "provisioned_on_demand" if managed_llama_cpp_selected and managed_llama_cpp_ok and cfg.get("llama_cpp", {}).get("lazy_load_models") is True
                else "ready" if managed_llama_cpp_selected and managed_llama_cpp_ok
                else "failed" if managed_llama_cpp_selected
                else "not_selected"
            ),
            "serena": (
                str(serena) if serena is not None
                else "failed" if serena_selected
                else "not_selected"
            ),
            "service": (
                "installed" if service_required and service_ok
                else "failed" if service_required
                else "not_selected"
            ),
            "agent_config": (
                "failed_or_partial" if agent_config_error
                else "configured" if agent_config_selected
                else "not_selected"
            ),
            "agent_config_error": agent_config_error,
            "agent_components": agent_component_installation,
        },
        "provider_integration": provider_status,
        "agent_configuration_paths": {
            "custom_profiles": {key: str(path) for key, path in agent_locations.items()} if agent_config_selected else {},
            "extra_mcp_files": {
                key: selected_agents.get(key, []) for key in EXTRA_AGENT_FILE_FIELDS
            } if agent_config_selected else {},
        },
        "agent_config_unattributed_manual_actions": agent_manual_actions_by_provider["unattributed"],
        "state_migration": migration_result,
        "manual_actions": manual_actions,
        "recovery_guide": str(install_dir / "docs" / "INSTALLER_RECOVERY.md"),
    }
    try:
        write_install_manifest(install_dir)
    except (OSError, ValueError) as exc:
        log(f"Setup incomplete: install ownership marker could not be written: {exc}")
        write_setup_failure_report(install_dir, state_dir, stage="install_ownership", error=exc)
        return 1
    install_phase(args, "Finishing desktop setup and writing the report")
    desktop_disabled = install_dir / ".desktop-disabled"
    desktop_report: dict[str, Any] = {"status": "not_selected"}
    if getattr(args, "skip_desktop", False):
        try:
            with desktop_disabled.open("x", encoding="utf-8") as marker:
                marker.write("Headless installation requested.\n")
        except FileExistsError:
            pass
        except OSError as exc:
            log(f"Could not persist headless preference: {exc}")
            desktop_report = {"status": "failed", "error": str(exc)}
            manual_actions.append("Desktop opt-out could not be saved.")
    elif (getattr(args, "with_desktop", False) or not desktop_disabled.exists()) and getattr(args, "expected_revision", None):
        try:
            from tools.install_desktop import install_release
            version = tomllib.loads((install_dir / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
            binary = install_release(install_dir, version, args.expected_revision)
            if getattr(args, "with_desktop", False):
                desktop_disabled.unlink(missing_ok=True)
            desktop_report = {"status": "installed", "path": str(binary)}
            log(f"Verified native desktop installed: {binary}")
        except (OSError, ValueError, KeyError, RuntimeError) as exc:
            log(f"Native desktop install incomplete (Hub remains usable headlessly): {exc}")
            desktop_report = {"status": "failed", "error": str(exc)}
            manual_actions.append("Native desktop installation is incomplete. See the installer log.")
    install_report["desktop"] = desktop_report
    install_report["status"] = "completed_with_manual_steps" if manual_actions else "completed"
    install_report["needs_repair"] = setup_needs_repair(install_report)
    # The existing report is written only after the ownership marker and
    # runtime transaction. Bind to the actual returned generation, never a
    # self-asserted manifest ID discovered after a failed/partial setup.
    from local_ai_hub.setup_generation_receipt import build_setup_generation_receipt

    install_report["agent_generation"] = build_setup_generation_receipt(
        install_dir, source=(generation_source_verification
                             if getattr(generation_source_verification, "source_revision", None)
                             == install_report["source_revision"] else None),
        actual_generation_id=generation_setup_ids[0] if len(generation_setup_ids) == 1 else None,
        setup_generation_succeeded=agent_config_error is None and runtime_cleaned,
    )
    try:
        report_path = write_setup_report(install_dir, install_report)
        log(f"Installer report: {report_path}")
    except OSError as exc:
        log(f"Setup finished but its result could not be saved: {exc}. Inspect the installed service before retrying.")
        return 1
    if args.setup_choices is not None:
        try:
            _setup_wizard_module.save_preferences(getattr(args, "persisted_setup_choices", setup_choices))
        except OSError as exc:
            log(f"Installer choices could not be remembered: {exc}. Keep the current configuration and setup report.")
    if manual_actions:
        log(f"Manual actions: {SOURCE_ROOT / 'docs' / 'INSTALLER_RECOVERY.md'}")
    if install_report["needs_repair"]:
        log("Hub core installed; selected components need repair. Review setup-report.json and the manual actions above.")
    else:
        log(f"Setup complete. Detected profile: {hw.get('profile', 'unknown')} ({hw.get('os', '')}/{hw.get('arch', '')}).")
    if agent_config_selected:
        log("Restart configured agents so they reload the Local AI Hub MCP server and tool-first policy.")
    if desktop_report.get("status") == "installed":
        log(f"Desktop ready: {desktop_report['path']}")
    elif not desktop_disabled.exists():
        log(f"Desktop setup: see {install_dir / 'docs' / 'DESKTOP.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
