"""Apply a previously verified release checkout to an existing installation."""

from __future__ import annotations

import argparse
import errno
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import closing, contextmanager
from pathlib import Path

SOURCE = Path(__file__).absolute().parents[1]
sys.path[:0] = [str(SOURCE), str(SOURCE / "src")]

from local_ai_hub.client import HubClient  # noqa: E402
from local_ai_hub.config import load_config  # noqa: E402
from local_ai_hub.install_identity import (  # noqa: E402
    InstallIdentityError, read_install_identity, read_state_owner_identity,
    restore_state_owner, state_directory_lease, transfer_state_owner,
)
from local_ai_hub.rag_storage import rag_index_fingerprint  # noqa: E402
from local_ai_hub.state_lifecycle import read_state_version  # noqa: E402
from local_ai_hub.startup_timing import startup_wait_seconds  # noqa: E402
from tools.auto_update import installed_version, managed_target  # noqa: E402
from tools.prepare_release import version_parts  # noqa: E402
from tools.setup import run, venv_python, verify_source_revision  # noqa: E402
from tools.setup_report import write_install_report  # noqa: E402
from tools.config_migrations import run_config_migrations  # noqa: E402
from tools.provider_generation_migration import (  # noqa: E402
    legacy_codex_transport_preimages, previous_codex_transport_bytes,
)
from tools.embedding_reset import (  # noqa: E402
    EmbeddingResetMigrationError, apply_embedding_reset,
    discard_embedding_reset_backup, restore_embedding_reset_backup,
)
from tools.state_migrations import (  # noqa: E402
    StateMigrationError, StateMigrationPreflightError, inspect_state_migration_path,
    require_state_backup_compatible_plan, restore_state_backup, run_state_migrations,
)
from tools.update_transaction import (  # noqa: E402
    PAYLOAD_DIRECTORIES, PAYLOAD_FILES, RETIRED_INSTALL_FILES,
    _has_link_component, has_unexpected_python_link, installation_update_lock,
    legacy_dashboard_manifests, replace_install_payload,
    stop_existing_runtime, update_recovery_path,
)


@contextmanager
def _prepared_update_config(install: Path, *, defaults_root: Path | None = None):
    """Migrate private copies without rewriting a running installation."""
    with tempfile.TemporaryDirectory(prefix="local-ai-hub-update-config-") as temporary:
        # Canonicalize only our newly created temporary directory. macOS often
        # exposes its temp root through /var -> /private/var.
        prepared = Path(temporary).resolve()
        for name in ("defaults.toml", "config.toml", "config.runtime.toml"):
            source = (defaults_root or install) / name if name == "defaults.toml" else install / name
            if _has_link_component(source):
                raise ValueError(f"installed configuration contains a linked path: {source}")
            if source.exists():
                if not source.is_file():
                    raise ValueError(f"installed configuration is not a regular file: {source}")
                target = prepared / name
                shutil.copy2(source, target)
                if name == "defaults.toml":
                    # The probe loads adjacent defaults. Migrate their private copy
                    # before adding the operator override files.
                    run_config_migrations(target)
        config = prepared / "config.toml"
        if not config.is_file():
            raise ValueError("installed configuration is missing config.toml")
        run_config_migrations(config)
        yield config


def configured_state(install: Path) -> Path:
    with _prepared_update_config(install) as prepared:
        config = load_config(prepared, probe_hardware=False)
    target = Path(os.path.expandvars(os.path.expanduser(config["setup"]["install_dir"]))).absolute()
    state = Path(os.path.expandvars(os.path.expanduser(config["server"]["state_dir"]))).absolute()
    if target != install or _has_link_component(state):
        raise ValueError("installed configuration does not identify an unlinked state directory for this installation")
    return state


def _release_crosses_embedding_reset_boundary(previous: str, candidate: str) -> bool:
    return version_parts(previous) < version_parts("8.0.0") <= version_parts(candidate)


def prepare_dependencies(python: Path, requirements: Path, wheel: Path, wheelhouse: Path) -> None:
    # Hash-locked bootstrap requirements must be resolved separately. A hash
    # on any requirement enables pip's hash mode for the entire invocation.
    constraints = requirements.parent / "tools" / "release-runtime-constraints.txt"
    run([str(python), "-I", "-m", "pip", "--isolated", "download", "--only-binary=:all:",
         "--no-input", "--disable-pip-version-check", "--constraint", str(constraints), "--dest", str(wheelhouse),
         "-r", str(requirements)], timeout=600)
    run([str(python), "-I", "-m", "pip", "--isolated", "download", "--only-binary=:all:",
         "--no-input", "--disable-pip-version-check", "--constraint", str(constraints), "--dest", str(wheelhouse),
         str(wheel)], timeout=600)


def install_runtime(python: Path, requirements: Path, wheel: Path, wheelhouse: Path, version: str) -> None:
    # The copied environment can already satisfy a version range with a
    # different release. Match the same constraints used for the wheelhouse.
    constraints = requirements.parent / "tools" / "release-runtime-constraints.txt"
    install = [str(python), "-I", "-m", "pip", "--isolated", "install", "--no-index", "--no-input",
               "--disable-pip-version-check", "--find-links", str(wheelhouse), "--constraint", str(constraints)]
    run([*install, "-r", str(requirements)], timeout=300)
    run([*install, str(wheel)], timeout=300)
    run([str(python), "-I", "-m", "pip", "check"], timeout=90)
    actual = run([str(python), "-I", "-B", "-m", "local_ai_hub", "--version"], capture=True, timeout=30).stdout.strip()
    if actual != f"Local AI Hub {version}":
        raise ValueError(f"installed runtime version mismatch: expected {version}, got {actual!r}")


def _wait_for_rebind(port: int, *, reuse_address: bool, timeout: float = 65.0) -> None:
    deadline = time.monotonic() + timeout
    while True:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            if reuse_address:
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind(("127.0.0.1", port))
            except OSError as exc:
                remaining = deadline - time.monotonic()
                if exc.errno != errno.EADDRINUSE or remaining <= 0:
                    raise
            else:
                return
        time.sleep(min(0.5, remaining))


def _restored_listener_owned(install: Path, config: dict) -> bool:
    """Prove a restored older runtime's listener belongs to this state owner."""
    from local_ai_hub.install_identity import _read_regular_json
    from local_ai_hub.process_utils import find_listening_pid, process_owner_state

    try:
        state = Path(config["server"]["state_dir"])
        if read_state_owner_identity(state) != read_install_identity(install):
            return False
        owner = _read_regular_json(state / "hub.owner.json")
        if not isinstance(owner, dict) or type(owner.get("pid")) is not int:
            return False
        listener = find_listening_pid(int(config["server"]["port"]))
        return (listener == owner["pid"]
                and process_owner_state(owner, state, "hub") == "owned"
                and find_listening_pid(int(config["server"]["port"])) == listener)
    except (OSError, ValueError, KeyError, TypeError):
        return False


def start_service(install: Path, python: Path, version: str, *, restoring: bool = False) -> None:
    config = install / "config.toml"
    expected_id = read_install_identity(install).install_id
    expected_source = None
    if not restoring:
        from local_ai_hub.runtime_source_identity import package_source_fingerprint
        expected_source = package_source_fingerprint(install / "src" / "local_ai_hub")
    # The restored runtime needs its original config bytes. The updater's newer
    # client can inspect a migrated copy without rewriting that previous schema.
    with _prepared_update_config(install) as probe_config:
        active_config = load_config(probe_config, probe_hardware=False)
        if os.name == "posix":
            # When restoring, assume the previous runtime needs an exclusive bind.
            port = int(active_config["server"]["port"])
            _wait_for_rebind(port, reuse_address=not restoring)
        run([str(python), str(install / "tools/service.py"), "start"], timeout=startup_wait_seconds(active_config) + 10.0,
            env={**os.environ, "LOCAL_AI_CONFIG": str(config)})
        with closing(HubClient(config_path=str(probe_config), auto_start=False)) as client:
            ready = client.get("/ready", timeout=5, requires_heavy_work=False)
        identity_matches = ready.get("install_id") == expected_id
        if not restoring:
            identity_matches = (identity_matches and ready.get("runtime_source_sha256") == expected_source
                                and package_source_fingerprint(install / "src" / "local_ai_hub") == expected_source)
        # Older rollback targets may predate the readiness identity field.
        # Accept only an independently verified managed listener for that case.
        if restoring and "install_id" not in ready and ready.get("ready") is True and ready.get("version") == version:
            identity_matches = _restored_listener_owned(install, active_config)
        elif restoring and not ready.get("runtime_source_sha256"):
            identity_matches = identity_matches and _restored_listener_owned(install, active_config)
        elif restoring:
            from local_ai_hub.runtime_source_identity import package_source_fingerprint
            identity_matches = (identity_matches and ready.get("runtime_source_sha256") ==
                                package_source_fingerprint(install / "src" / "local_ai_hub"))
        if ready.get("ready") is not True or ready.get("version") != version or not identity_matches:
            raise RuntimeError(f"service did not report readiness for the selected installation at version {version}")


def install_candidate(source: Path, install: Path, state: Path, wheel: Path, version: str, previous: str,
                     *, verified_source_revision: str | None = None) -> dict:
    with installation_update_lock(install):
        if installed_version(install) != previous or version_parts(version) <= version_parts(previous):
            raise ValueError("installation changed while preparing the update or candidate is not newer")
        if configured_state(install) != state:
            raise ValueError("configured state target changed while preparing the update")
        payload = [install / name for name in (
            *PAYLOAD_FILES, *PAYLOAD_DIRECTORIES, ".venv", "config.toml", "config.runtime.toml",
        )]
        recovery = update_recovery_path(install)
        if install.is_relative_to(state) or any(
            state.is_relative_to(path) or path.is_relative_to(state) for path in (*payload, recovery)
        ):
            raise ValueError("configured state overlaps the install payload or recovery directory")
        plan = inspect_state_migration_path(state)
        if plan["status"] == "initialize":
            raise ValueError("automatic updates require an existing versioned state directory")
        # Managed release updates always require a verified rollback snapshot.
        require_state_backup_compatible_plan(state, plan)

        with tempfile.TemporaryDirectory(prefix="local-ai-hub-wheels-") as temporary:
            wheelhouse = Path(temporary)
            python = venv_python(install / ".venv")
            if has_unexpected_python_link(install, python):
                raise ValueError("installed runtime contains a linked Python path")
            prepare_dependencies(python, source / "requirements-core.txt", wheel, wheelhouse)
            return _activate(
                source, install, state, wheel, wheelhouse, version, previous,
                int(plan["version"]), recovery,
                verified_source_revision=verified_source_revision,
            )


def _activate(source: Path, install: Path, state: Path, wheel: Path, wheelhouse: Path,
              version: str, previous: str, previous_state_version: int, recovery: Path,
              *, verified_source_revision: str | None = None) -> dict:
    with _prepared_update_config(install, defaults_root=source) as prepared:
        return _activate_prepared(
            source, install, state, wheel, wheelhouse, version, previous,
            previous_state_version, recovery, prepared,
            verified_source_revision=verified_source_revision,
        )


def _activate_prepared(source: Path, install: Path, state: Path, wheel: Path, wheelhouse: Path,
                       version: str, previous: str, previous_state_version: int, recovery: Path,
                       config_source: Path, *, verified_source_revision: str | None = None) -> dict:
    from local_ai_hub.generated_assets import validate_payload_replacement

    payload_roots = tuple(
        name for name in PAYLOAD_DIRECTORIES
        if name in ("src", "skills", "tools", "plugins")
        or (source / name).exists()
        or (source / name).is_symlink()
    )

    legacy_preimages: dict[str, bytes] | None = None
    prior_codex_transport: bytes | None = None

    def verify_generated_assets() -> None:
        nonlocal legacy_preimages, prior_codex_transport
        if verified_source_revision is not None:
            verify_source_revision(verified_source_revision, source_root=source)
        if legacy_preimages is None:
            legacy_preimages = (legacy_codex_transport_preimages(install)
                                if verified_source_revision is not None and
                                install.resolve() != source.resolve() else {})
            if verified_source_revision is not None:
                prior_codex_transport = previous_codex_transport_bytes(install, legacy_preimages)
        validate_payload_replacement(
            install, source, payload_roots,
            incoming_verified=verified_source_revision is not None,
            **({"legacy_preimages": legacy_preimages} if legacy_preimages else {}),
        )

    # Validate before creating a recovery transaction or doing runtime work.
    verify_generated_assets()
    previous_identity = read_install_identity(install)
    active_config = load_config(config_source, probe_hardware=False)
    from local_ai_hub.nomic_retrieval_config import declared_nomic_device
    if declared_nomic_device(active_config):
        raise ValueError("Automatic update cannot preserve a selected Nomic index; use setup --preserve-current-state")
    backup_enabled = bool(active_config.get("setup", {}).get("backup_existing_configs", True))
    venv = install / ".venv"
    previous_venv = recovery / ".venv"
    python = venv_python(venv)
    service = install / "tools/service.py"
    disabled = state / "service.disabled"
    was_disabled = disabled.exists()
    resume_service = (state / "service.managed").is_file() and not was_disabled
    service_touched = False
    payload_unchanged_or_restored = True
    start_attempted = False
    rollback_blocked = False
    migration: dict = {}
    migration_error: StateMigrationError | None = None
    projection_migration_attempted = False
    state_owner_transfer = None
    state_owner_snapshot = None
    state_ownership_validated = False
    state_ownership_rollback_confirmed = False
    embedding_reset_backup: str | None = None
    failed_state: Path | None = None
    recovery.mkdir()
    try:
        write_install_report(recovery / "update.json", {
            "install": str(install), "state": str(state), "previous_state_version": previous_state_version,
            "previous_version": previous, "candidate_version": version,
        })
    except OSError:
        # No live files or service state have changed yet. Do not leave an
        # empty recovery marker that blocks repair after a report-write error.
        try:
            recovery.rmdir()
        except OSError:
            pass
        raise

    def stop() -> tuple[bool, str]:
        nonlocal service_touched
        service_touched = True
        return stop_existing_runtime(install, python, service, run, leave_managed_ollama_running=True)

    def stop_before_swap() -> tuple[bool, str]:
        nonlocal payload_unchanged_or_restored
        try:
            verify_generated_assets()
        except (OSError, ValueError) as exc:
            return False, str(exc)
        stopped, detail = stop()
        payload_unchanged_or_restored = not stopped
        if not stopped and resume_service:
            try:
                start_service(install, python, previous, restoring=True)
            except (OSError, RuntimeError, ValueError, KeyError) as exc:
                detail += f"; prior service restore failed: {str(exc) or type(exc).__name__}"
            else:
                detail += "; prior service restored after stop refusal"
        return stopped, detail

    def activate() -> tuple[bool, str]:
        nonlocal migration, migration_error, start_attempted, embedding_reset_backup, python
        nonlocal projection_migration_attempted, state_owner_transfer
        nonlocal state_owner_snapshot, state_ownership_validated
        if configured_state(install) != state:
            raise ValueError("release defaults change the configured state path")
        os.replace(venv, previous_venv)
        if backup_enabled:
            shutil.copytree(previous_venv, venv, symlinks=True)
        else:
            run([sys._base_executable, "-m", "venv", str(venv)], timeout=120)
            python = venv_python(venv)
        install_runtime(python, install / "requirements-core.txt", wheel, wheelhouse, version)
        project_migration = None
        project_manifest = install / ".local-ai-hub" / "project.json"
        git_marker = install / ".git"
        has_project = project_manifest.is_file() or git_marker.exists() or git_marker.is_symlink()

        # Stop was verified by before_commit. Keep the supervisor's state lease
        # across migrations and any one-time ownership cutover, then release it
        # before start_service so the candidate can acquire the same guard.
        with state_directory_lease(state) as lease:
            if configured_state(install) != state:
                raise ValueError("configured state target changed before migration")
            new_identity = read_install_identity(install)
            if new_identity != previous_identity:
                raise InstallIdentityError("candidate changed the installation identity")
            prior_owner = read_state_owner_identity(state)
            if prior_owner is not None and prior_owner != previous_identity:
                raise InstallIdentityError("state is owned by a different installation")
            state_owner_snapshot = prior_owner
            state_ownership_validated = True
            if declared_nomic_device(load_config(install / "config.toml", probe_hardware=False)):
                raise ValueError("Nomic index selected during update; use setup --preserve-current-state")

            def migrate_project(staged_state: Path) -> None:
                nonlocal project_migration
                from tools.agent_state_migration import migrate_project_state_on_update

                project_migration = migrate_project_state_on_update(staged_state, install, allow_partial=True)
            try:
                migration = run_state_migrations(
                    state, create_backup=True, backup_current=True,
                    before_migrate=migrate_project if has_project else None,
                    lease=lease,
                )
                if project_migration is not None:
                    migration["project_state_migration"] = project_migration
                from tools.agent_state_migration import migrate_project_projection_ownership_on_update

                # This cutover also applies when the numbered schema is current.
                # Runtime no longer reads the retired ownership sidecar.
                projection_migration_attempted = True
                migration["project_projection_ownership_migration"] = (
                    migrate_project_projection_ownership_on_update(state)
                )
            except StateMigrationError as exc:
                migration_error = exc
                migration["backups"] = [str(exc.backup_path)]
                raise
            if _release_crosses_embedding_reset_boundary(previous, version):
                try:
                    active_config = load_config(install / "config.toml", probe_hardware=False)
                    fingerprint = rag_index_fingerprint(active_config)
                    migration["embedding_reset"] = "unconfirmed"
                    reset = apply_embedding_reset(
                        state, index_fingerprint=fingerprint,
                        create_backup=True,
                    )
                    embedding_reset_backup = reset.get("backup")
                    migration["embedding_reset"] = reset["status"]
                    migration["embedding_reset_backup"] = embedding_reset_backup
                except EmbeddingResetMigrationError as exc:
                    embedding_reset_backup = str(exc.backup_path)
                    migration["embedding_reset"] = "failed"
                    migration["embedding_reset_backup"] = embedding_reset_backup
                    raise

            if prior_owner is None:
                # run_state_migrations has already created and verified the
                # rollback image while the lease was held. Never transfer an
                # unclaimed, populated state without that image.
                backups = migration.get("backups")
                if not isinstance(backups, list) or not backups:
                    raise InstallIdentityError(
                        "legacy state-owner migration did not produce a verified state backup"
                    )
                state_owner_transfer = transfer_state_owner(
                    lease,
                    expected_owner=None,
                    new_owner=new_identity,
                    legacy_adoption_owner=previous_identity,
                )
        if resume_service:
            start_attempted = True
            start_service(install, python, version)
        elif not was_disabled:
            disabled.unlink(missing_ok=True)
        return True, "runtime and state verified"

    def restore() -> tuple[bool, str]:
        nonlocal rollback_blocked, failed_state, state_owner_transfer
        nonlocal state_ownership_rollback_confirmed
        rollback_blocked = True
        if start_attempted:
            stopped, detail = stop()
            if not stopped:
                return False, detail
        if migration_error is not None and migration_error.original_state_restored is not True:
            return False, (
                "previous state restoration was not confirmed; keep the payload/runtime recovery copies "
                f"and verified state backup at {migration_error.backup_path}"
            )
        restore_embedding = bool(
            embedding_reset_backup
            and (start_attempted or migration.get("embedding_reset") in {"migrated", "failed"})
        )
        backups = migration.get("backups", [])
        if (
            not backups and not embedding_reset_backup
            and migration.get("embedding_reset") in {"unconfirmed", "migrated"}
        ):
            return False, "previous vector state cannot be verified after an embedding reset without a rollback backup"
        restore_state = bool(
            backups and (start_attempted or projection_migration_attempted or migration.get("status") == "migrated")
        )
        if (
            state_owner_transfer is not None or restore_embedding or restore_state
            or state_ownership_validated
        ):
            with state_directory_lease(state) as lease:
                # The verified state backup predates the one-time owner marker;
                # restore marker bytes first so the backup stays byte-exact.
                if state_owner_transfer is not None:
                    restore_state_owner(lease, state_owner_transfer)
                    state_owner_transfer = None
                if restore_embedding:
                    restore_embedding_reset_backup(state, Path(embedding_reset_backup))
                if restore_state:
                    failed_state = restore_state_backup(state, Path(backups[0]), lease=lease)
                if state_ownership_validated:
                    if read_state_owner_identity(state) != state_owner_snapshot:
                        return False, "previous state owner could not be verified after rollback"
                    state_ownership_rollback_confirmed = True
                if read_state_version(state) != previous_state_version:
                    return False, "previous state version could not be verified"
        elif read_state_version(state) != previous_state_version:
            return False, "previous state version could not be verified"
        if previous_venv.exists():
            if venv.exists():
                os.replace(venv, recovery / "failed-venv")
            os.replace(previous_venv, venv)
        rollback_blocked = False
        return True, "runtime and state restored"

    def confirm_payload_restored() -> None:
        nonlocal payload_unchanged_or_restored
        payload_unchanged_or_restored = True

    dashboard_manifests, dashboard_digests = legacy_dashboard_manifests(install)
    runtime_config = config_source.with_name("config.runtime.toml")
    success, detail = replace_install_payload(
        source, install, config_source, PAYLOAD_FILES,
        runtime_config_source=runtime_config if runtime_config.is_file() else None,
        retired_files=(*RETIRED_INSTALL_FILES, *dashboard_manifests),
        retired_file_digests=dashboard_digests,
        incoming_verified=verified_source_revision is not None,
        **({"legacy_preimages": legacy_preimages} if legacy_preimages else {}),
        before_commit=stop_before_swap, after_swap=activate, before_rollback=restore,
        after_rollback=confirm_payload_restored,
    )
    if success and embedding_reset_backup:
        try:
            discard_embedding_reset_backup(state, embedding_reset_backup)
            embedding_reset_backup = None
        except OSError as exc:
            detail += f". Embedding backup retained at {embedding_reset_backup}: {exc}"
    result = {"success": success, "message": detail, "backups": migration.get("backups", [])}
    if success:
        # External provider activation is a separate outcome after the runtime
        # transaction committed. Never roll back a ready service merely because
        # a provider cache reload is unavailable, and never retry it as though
        # the release install had not happened.
        if verified_source_revision is None:
            result["provider_generation"] = {"status": "not_run_without_verified_source"}
        else:
            try:
                from tools.provider_update import refresh_updated_provider_generation

                verify_source_revision(verified_source_revision, source_root=source)
                provider_result = refresh_updated_provider_generation(
                    install, python, load_config(install / "config.toml"),
                    verified_portable_root=source, previous_codex_transport=prior_codex_transport,
                    runtime_ready=resume_service,
                )
                result["provider_generation"] = provider_result
                if provider_result.get("status") != "published":
                    result["message"] += ". Current provider generation has pending external refresh steps."
            except (OSError, ValueError, RuntimeError, KeyError) as exc:
                result["provider_generation"] = {
                    "status": "pending", "error": str(exc) or type(exc).__name__,
                    "retryable_install": False,
                }
                result["message"] += ". Provider refresh pending; runtime update was committed."
    if embedding_reset_backup:
        result["embedding_reset_backup"] = embedding_reset_backup
    if failed_state is not None:
        result["failed_candidate_state"] = str(failed_state)
    if not success and service_touched and not rollback_blocked:
        try:
            if not payload_unchanged_or_restored or installed_version(install) != previous:
                raise RuntimeError("payload rollback could not be confirmed")
            if read_state_version(state) != previous_state_version:
                raise RuntimeError("prior state version could not be confirmed")
            if (resume_service or not was_disabled) and not (
                state_ownership_validated and state_ownership_rollback_confirmed
            ):
                raise RuntimeError(
                    "previous service remains disabled until state ownership and rollback are verified"
                )
            if resume_service:
                start_service(install, python, previous, restoring=True)
                result["message"] += ". Previous service is ready."
            elif not was_disabled:
                disabled.unlink(missing_ok=True)
            result["previous_install_restored"] = True
        except Exception as exc:
            result["restore_error"] = str(exc)
            rollback_blocked = True
    if rollback_blocked:
        result["recovery_directory"] = str(recovery)
    else:
        try:
            shutil.rmtree(recovery)
        except OSError as exc:
            result.update(recovery_directory=str(recovery), cleanup_error=str(exc))
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("install", type=Path)
    parser.add_argument("wheel", type=Path)
    parser.add_argument("wheel_digest")
    parser.add_argument("revision")
    parser.add_argument("version")
    parser.add_argument("previous_version")
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    try:
        install = args.install.absolute()
        managed_target(install)
        verified_revision = verify_source_revision(args.revision, source_root=SOURCE)
        if installed_version(SOURCE) != args.version or _has_link_component(args.wheel):
            raise ValueError("source version or wheel path is inconsistent with the verified release")
        with args.wheel.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != args.wheel_digest:
                raise ValueError("release wheel digest changed before installation")
        result = install_candidate(
            SOURCE, install, configured_state(install), args.wheel, args.version, args.previous_version,
            verified_source_revision=verified_revision,
        )
        if result.get("success") is True and (install / ".desktop-disabled").exists():
            result["desktop"] = {"skipped": True, "reason": "headless installation preference"}
        elif result.get("success") is True:
            try:
                from tools.install_desktop import install_release
                binary = install_release(install, args.version, args.revision)
                result["desktop"] = {"success": True, "path": str(binary)}
            except (OSError, ValueError, KeyError, RuntimeError) as exc:
                # Native binaries are versioned; the previous executable is not
                # overwritten while running, and the service update is independent.
                result["desktop"] = {"success": False, "error": str(exc)}
    except KeyboardInterrupt:
        result = {"success": False, "error": "Update interrupted. Review the installation and retained recovery files."}
    except StateMigrationPreflightError as exc:
        result = {"success": False, "error": str(exc), "stage": "preflight", "reason_code": exc.reason_code}
        if exc.state_owner_status is not None:
            result["state_owner_status"] = exc.state_owner_status
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        result = {"success": False, "error": str(exc)}
    recovery = update_recovery_path(args.install.absolute())
    if recovery.exists():
        result.setdefault("recovery_directory", str(recovery))
    try:
        write_install_report(args.report, result)
    except OSError as exc:
        # The installation may already have succeeded. Preserve that observed
        # outcome in stdout/the attempt log instead of reporting it never ran.
        result.update(report_error=str(exc), report_path=str(args.report), retryable=False)
        print(json.dumps(result, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["success"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
