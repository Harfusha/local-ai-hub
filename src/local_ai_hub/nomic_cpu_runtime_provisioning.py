"""Prepare a verified, candidate-only stock Nomic CPU runtime manifest.

This is not a runtime/recipe qualification writer. The caller must be the
installation owner, already in the normal stopped-manager maintenance window.
The stage is deliberately NOT the runtime path consumed by NomicManagedOwner.
An independently reviewed owner transaction must publish it separately.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import stat
import tempfile

from .install_identity import (StateDirectoryLease, _directory, _has_reparse_component,
                               state_directory_lease, validate_runtime_identity)
from .install_update_guard import installation_update_lock
from .managed_artifact_store import ManagedArtifactStore
from .managed_runtime_archives import import_runtime_members_from_archives
from .nomic_retrieval_config import NOMIC_CPU_RUNTIME_ROSTER_SHA
from .selected_pack_installer import PackMember, PortablePackError
from .selected_stock_packs import RUNTIME_MANIFESTS

_REVISION = "30b3543c9438d7a05f3e085a2e232e2b071ad974"
_CATALOG_ROSTER_SHA = "df800bbaa81b6f1a5af1ccf295496e48d9d00c6463cd00c144bd995efd814421"
_ENGINE = "llama-server.exe"
_ARCHIVE_SHA = "8a5e9ba6ad4a54e07de13dfc000f5be6450e3fa6acf1bde15cc5c68eac809915"
_SHA = re.compile(r"[a-f0-9]{64}")


class NomicCpuProvisioningError(PortablePackError):
    """No candidate-ready receipt; preserve any partial candidate for review."""


@dataclass(frozen=True)
class _RuntimeSpec:
    revision: str
    members: tuple[PackMember, ...]
    sources: tuple[dict, ...]
    catalog_roster_sha256: str


def _canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False).encode("utf-8")


def _digest(value) -> str:
    return hashlib.sha256(_canonical(value)).hexdigest()


def _stock_spec() -> _RuntimeSpec:
    """Only the currently pinned official b13584 Windows CPU-on-SYCL closure."""
    definition = RUNTIME_MANIFESTS["cpu"]
    runtime, files = definition.compose()
    sources = tuple(definition.distribution_manifest()["sources"])
    if (definition.runtime_id != "llama_cpp-cpu-b13584" or definition.platform != "windows-amd64"
            or definition.backend != "llama_cpp" or definition.device_kind != "cpu"
            or definition.revision != _REVISION or runtime["runtime_artifact_sha256"] != _CATALOG_ROSTER_SHA
            or _digest(files) != _CATALOG_ROSTER_SHA or len(files) != 51 or len(sources) != 1
            or sources[0] != {"filename": "llama-b13584-bin-win-sycl-x64.zip",
                              "size_bytes": 179510799, "sha256": _ARCHIVE_SHA,
                              "source_url": "https://github.com/ggml-org/llama.cpp/releases/download/b13584/llama-b13584-bin-win-sycl-x64.zip",
                              "attestation_url": "https://github.com/ggml-org/llama.cpp/attestations/84819664",
                              "source_revision": _REVISION}):
        raise NomicCpuProvisioningError("stock_nomic_cpu_definition_changed")
    members = tuple(PackMember("runtime", name, size, digest) for name, size, digest in files)
    engine = next((row for row in members if row.name == _ENGINE), None)
    if engine is None or engine.sha256 != definition.executable_sha256:
        raise NomicCpuProvisioningError("stock_nomic_cpu_engine_changed")
    return _RuntimeSpec(_REVISION, members, sources, _CATALOG_ROSTER_SHA)


def _file_identity(path: Path) -> tuple:
    if _has_reparse_component(path):
        raise NomicCpuProvisioningError("nomic_cpu_provision_linked_path")
    row = path.lstat()
    if not stat.S_ISREG(row.st_mode):
        raise NomicCpuProvisioningError("nomic_cpu_provision_not_regular")
    return row.st_dev, row.st_ino, row.st_size, row.st_mtime_ns, row.st_ctime_ns


def _handle_identity(stream) -> tuple:
    row = os.fstat(stream.fileno())
    if not stat.S_ISREG(row.st_mode):
        raise NomicCpuProvisioningError("nomic_cpu_provision_not_regular")
    return row.st_dev, row.st_ino, row.st_size, row.st_mtime_ns, row.st_ctime_ns


def _same_file_identity_across_apis(path_identity: tuple, handle_identity: tuple,
                                    *, windows: bool | None = None) -> bool:
    if path_identity[:4] != handle_identity[:4]:
        return False
    is_windows = os.name == "nt" if windows is None else windows
    return is_windows or path_identity[4] == handle_identity[4]


def _verify_file(path: Path, size: int, digest: str) -> tuple:
    before = _file_identity(path)
    if before[2] != size:
        raise NomicCpuProvisioningError("nomic_cpu_provision_size_mismatch")
    h = hashlib.sha256()
    with path.open("rb") as stream:
        handle_before = _handle_identity(stream)
        if not _same_file_identity_across_apis(before, handle_before):
            raise NomicCpuProvisioningError("nomic_cpu_provision_file_changed")
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
        handle_after = _handle_identity(stream)
    path_after = _file_identity(path)
    if (h.hexdigest() != digest or path_after != before or handle_after != handle_before
            or not _same_file_identity_across_apis(path_after, handle_after)):
        raise NomicCpuProvisioningError("nomic_cpu_provision_digest_or_identity_mismatch")
    return before


def _publish_manifest(stage: Path, raw: bytes) -> Path:
    """Commit marker, no replacement of any existing name, on the same volume."""
    destination = stage / "runtime-manifest.json"
    fd, name = tempfile.mkstemp(prefix=".manifest-", suffix=".tmp", dir=stage)
    temporary = Path(name)
    identity = None
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
            info = os.fstat(stream.fileno())
            identity = (info.st_dev, info.st_ino)
        os.link(temporary, destination)  # Atomic no-clobber publication.
        if _verify_file(destination, len(raw), hashlib.sha256(raw).hexdigest())[:2] != identity:
            raise NomicCpuProvisioningError("nomic_cpu_provision_manifest_identity_changed")
    finally:
        if identity is not None and _file_identity(temporary)[:2] == identity:
            temporary.unlink()
    return destination


def _stage_under_lease(lease: StateDirectoryLease, install_root: Path,
                       store: ManagedArtifactStore, spec: _RuntimeSpec) -> dict:
    # Private helper only; real entrypoint obtains both installed-owner locks.
    if not isinstance(lease, StateDirectoryLease) or not isinstance(store, ManagedArtifactStore):
        raise NomicCpuProvisioningError("nomic_cpu_provision_owner_invalid")
    state = lease.require_active()
    owner = validate_runtime_identity(lease, install_root)
    if owner is None:
        raise NomicCpuProvisioningError("nomic_cpu_provision_state_unclaimed")
    members = sorted(spec.members, key=lambda member: member.name.casefold())
    names = {member.name for member in members}
    if (not members or len(names) != len(members) or len({n.casefold() for n in names}) != len(names)
            or any(member.kind != "runtime" or re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", member.name) is None
                   or member.name in {".", "..", "runtime-manifest.json"}
                   or type(member.size_bytes) is not int or member.size_bytes < 1
                   or not _SHA.fullmatch(member.sha256) for member in members)
            or _ENGINE not in names or not _SHA.fullmatch(spec.catalog_roster_sha256)
            or re.fullmatch(r"[a-f0-9]{40}", spec.revision) is None
            or _digest([(m.name, m.size_bytes, m.sha256) for m in spec.members]) != spec.catalog_roster_sha256):
        raise NomicCpuProvisioningError("nomic_cpu_provision_roster_invalid")
    if len(spec.sources) != 1:
        raise NomicCpuProvisioningError("nomic_cpu_provision_source_invalid")
    source = spec.sources[0]
    runtime = state / "runtime"
    # Check absence/ordinary identity before opening or importing archive bytes.
    if _has_reparse_component(runtime):
        raise NomicCpuProvisioningError("nomic_cpu_provision_runtime_linked")
    stage = runtime / ("nomic-cpu-candidate-" + spec.catalog_roster_sha256)
    if stage.exists() or stage.is_symlink() or _has_reparse_component(stage):
        raise NomicCpuProvisioningError("nomic_cpu_provision_candidate_exists_review_first")
    if _directory(store.root) != store.root or store.root.stat().st_dev != state.stat().st_dev:
        raise NomicCpuProvisioningError("nomic_cpu_provision_cross_volume_or_store_invalid")
    archive = store.find_verified_artifact(source["filename"], expected_sha256=source["sha256"],
                                           size_bytes=source["size_bytes"])
    if archive is None:
        raise NomicCpuProvisioningError("nomic_cpu_provision_verified_local_archive_required")
    archive_identity = _verify_file(archive.path, source["size_bytes"], source["sha256"])
    store.preflight_capacity([(m.name, m.sha256, m.size_bytes) for m in members],
                             temporary_bytes=sum(m.size_bytes for m in members))
    # The archive seam MUST hash extracted source bytes even if a member is
    # already cached. It is not sufficient to verify the cached member alias.
    imported = import_runtime_members_from_archives(store, members, spec.sources,
                                                   downloads_authorized=False)
    if set(imported) != {"runtime:" + name for name in names}:
        raise NomicCpuProvisioningError("nomic_cpu_provision_import_roster_mismatch")
    if _verify_file(archive.path, source["size_bytes"], source["sha256"]) != archive_identity:
        raise NomicCpuProvisioningError("nomic_cpu_provision_archive_changed")
    if validate_runtime_identity(lease, install_root) != owner:
        raise NomicCpuProvisioningError("nomic_cpu_provision_owner_changed")
    runtime.mkdir(exist_ok=True)
    if _directory(runtime) != runtime or runtime.stat().st_dev != store.root.stat().st_dev:
        raise NomicCpuProvisioningError("nomic_cpu_provision_runtime_invalid")
    stage.mkdir(exist_ok=False, mode=0o700)
    stage_info = stage.lstat()
    stage_identity = stage_info.st_dev, stage_info.st_ino

    def stage_current() -> bool:
        info = stage.lstat()
        return (_directory(stage) == stage and (info.st_dev, info.st_ino) == stage_identity)

    # No automatic rollback or overwrite on an uncertain stage; a partial
    # directory has no manifest and is never the managed runtime path.
    observed = {}
    for member in members:
        source_path = Path(imported["runtime:" + member.name])
        if (not source_path.is_absolute() or source_path.name != member.name
                or not source_path.is_relative_to(store.root)):
            raise NomicCpuProvisioningError("nomic_cpu_provision_member_path_invalid")
        _verify_file(source_path, member.size_bytes, member.sha256)
        if not stage_current():
            raise NomicCpuProvisioningError("nomic_cpu_provision_stage_identity_changed")
        destination = stage / member.name
        os.link(source_path, destination)
        observed[member.name] = _verify_file(destination, member.size_bytes, member.sha256)
    if (not stage_current() or {p.name for p in stage.iterdir()} != names
            or validate_runtime_identity(lease, install_root) != owner):
        raise NomicCpuProvisioningError("nomic_cpu_provision_stage_or_owner_changed")
    engine = next(member for member in members if member.name == _ENGINE)
    rows = [{"filename": member.name, "sha256": member.sha256} for member in members]
    manifest = {"schema": 1, "backend": "llama_cpp", "device": "cpu",
                "build": spec.revision[:8], "engine": _ENGINE,
                "engine_sha256": engine.sha256, "modules": rows}
    raw = _canonical(manifest)
    manifest_path = _publish_manifest(stage, raw)
    _verify_file(manifest_path, len(raw), hashlib.sha256(raw).hexdigest())
    if (not stage_current() or {p.name for p in stage.iterdir()} != names | {"runtime-manifest.json"}
            or any(_file_identity(stage / name) != identity for name, identity in observed.items())
            or validate_runtime_identity(lease, install_root) != owner):
        raise NomicCpuProvisioningError("nomic_cpu_provision_commit_unconfirmed_review_first")
    return {"schema": "hub-nomic-cpu-runtime-provisioning/1", "status": "staged_pending_independent_review",
            "install_id": owner.install_id, "install_root": str(owner.install_root),
            "state_dir": str(state), "candidate_dir": str(stage),
            "managed_runtime_path": str(runtime / "llama.cpp-nomic-cpu"),
            "source": dict(source), "archive_sha256_verified": True,
            "publisher_attestation_independently_verified": False, "runtime_revision": spec.revision,
            "runtime_catalog_roster_sha256": spec.catalog_roster_sha256,
            "declared_portable_capability_roster_sha256": NOMIC_CPU_RUNTIME_ROSTER_SHA,
            "runtime_closure_sha256": _digest(rows),
            "runtime_manifest_sha256": hashlib.sha256(raw).hexdigest(),
            "runtime_manifest_bytes": len(raw), "runtime_member_count": len(rows),
            "engine_sha256": engine.sha256, "build": manifest["build"],
            "new_provisioning_not_historical_reconstruction": True,
            "native_executed": False, "independently_reviewed": False,
            "runtime_active": False, "activation_allowed": False,
            "qualification_receipt_issued": False}


def stage_nomic_cpu_runtime_candidate(install_root: Path, state_dir: Path,
                                      store: ManagedArtifactStore, *,
                                      staging_authorized: bool = False) -> dict:
    """Explicit local-only preparation; no download, launch, config or activation.

    Call only after the actual install owner has disabled the old manager and
    verified that the supervisor stopped, using its existing transaction
    orchestration. This helper never stops/restarts a manager. It takes both
    existing locks in normal order; a live supervisor prevents the state lease.
    """
    if staging_authorized is not True:
        raise NomicCpuProvisioningError("nomic_cpu_provision_authorization_required")
    if os.name != "nt" or platform.machine().casefold() not in {"amd64", "x86_64"}:
        raise NomicCpuProvisioningError("nomic_cpu_provision_windows_x64_required")
    if not isinstance(install_root, Path) or not isinstance(state_dir, Path):
        raise NomicCpuProvisioningError("nomic_cpu_provision_roots_invalid")
    if _directory(install_root) != install_root or _directory(state_dir) != state_dir:
        raise NomicCpuProvisioningError("nomic_cpu_provision_roots_invalid")
    with installation_update_lock(install_root, timeout=0):
        with state_directory_lease(state_dir, timeout=0) as lease:
            return _stage_under_lease(lease, install_root, store, _stock_spec())
