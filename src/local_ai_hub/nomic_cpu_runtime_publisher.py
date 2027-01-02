"""Owner-maintenance publisher verification of the exact stock Nomic CPU ZIP.

This invokes an independently verified, byte-pinned GitHub CLI using its official
TUF trust policy and a pinned existing public attestation bundle. It never trusts
caller-supplied result JSON, custom roots, or prior receipt booleans. A successful
ZIP verification is not canonical publication, qualification or activation.
"""
from __future__ import annotations

from contextlib import contextmanager, ExitStack
from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import tempfile
from typing import Any

from .install_identity import (StateDirectoryLease, _directory,
                               state_directory_lease, validate_runtime_identity)
from .install_update_guard import installation_update_lock
from .nomic_cpu_runtime_provisioning import (
    NomicCpuProvisioningError, _canonical, _file_identity, _handle_identity,
    _same_file_identity_across_apis, _stock_spec,
)
from .nomic_cpu_runtime_publication import _read_receipt, _verify_under_lease

_GH_SIZE = 41785144
_GH_SHA = "d303d8ac3f5e9438bf7c977b64dd6425513eae46218f8881d30694f28c1d0dfd"
_GH_VERSION = "2.103.3"
_BUNDLE_SIZE = 17830
_BUNDLE_SHA = "3047b0aaff6bdb777ac4bd7f69b37176ac101178b9b7f8824dc7189794b90c28"
_ARCHIVE_NAME = "llama-b13584-bin-win-sycl-x64.zip"
_ARCHIVE_SIZE = 179510799
_ARCHIVE_SHA = "8a5e9ba6ad4a54e07de13dfc000f5be6450e3fa6acf1bde15cc5c68eac809915"
_REPO = "ggml-org/llama.cpp"
_REPO_URI = "https://github.com/" + _REPO
_WORKFLOW = _REPO + "/.github/workflows/release-publish.yml"
_REF = "refs/heads/master"
_COMMIT = "30b3543c9438d7a05f3e085a2e232e2b071ad974"
_SIGNER_URI = "https://github.com/" + _WORKFLOW + "@" + _REF
_ISSUER = "https://token.actions.githubusercontent.com"
_PREDICATE = "https://slsa.dev/provenance/v1"
_RUN_URI = _REPO_URI + "/actions/runs/50902023888/attempts/1"
_MAX_OUTPUT = 2 * 1024 * 1024
_TIMEOUT_SECONDS = 180


class NomicCpuPublisherVerificationError(NomicCpuProvisioningError):
    """The live trusted verifier or current owner could not establish ZIP provenance."""


def _need(condition: bool, code: str) -> None:
    if not condition:
        raise NomicCpuPublisherVerificationError("nomic_cpu_publisher_" + code)


@dataclass(frozen=True)
class NomicCpuPublisherVerification:
    """Raw live stdout is retained separately from its bounded derived metadata."""

    receipt: dict[str, Any]
    verified_stdout: bytes


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _unique_pairs(pairs):
    out = {}
    for key, value in pairs:
        _need(key not in out, "duplicate_output_key")
        out[key] = value
    return out


def _reject_constant(_value):
    raise NomicCpuPublisherVerificationError("nomic_cpu_publisher_invalid_output_constant")


def _parse_live_output(raw: bytes) -> dict[str, Any]:
    """Internal metadata checks after a successful actual trusted child exit."""
    _need(type(raw) is bytes and 0 < len(raw) <= _MAX_OUTPUT, "output_size")
    try:
        rows = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs,
                          parse_constant=_reject_constant)
        _need(type(rows) is list and len(rows) == 1, "verified_attestation_count")
        item = rows[0]
        _need(type(item) is dict and type(item.get("attestation")) is dict,
              "verified_attestation_missing")
        result = item["verificationResult"]
        cert = result["signature"]["certificate"]
        required_cert = {
            "subjectAlternativeName": _SIGNER_URI, "issuer": _ISSUER,
            "sourceRepositoryURI": _REPO_URI, "sourceRepositoryIdentifier": "612354784",
            "sourceRepositoryOwnerURI": "https://github.com/ggml-org",
            "sourceRepositoryOwnerIdentifier": "134263123",
            "sourceRepositoryDigest": _COMMIT, "sourceRepositoryRef": _REF,
            "buildSignerURI": _SIGNER_URI, "buildSignerDigest": _COMMIT,
            "runnerEnvironment": "github-hosted", "runInvocationURI": _RUN_URI,
            "sourceRepositoryVisibilityAtSigning": "public",
        }
        _need(type(cert) is dict and all(type(cert.get(key)) is str and cert[key] == expected
                                        for key, expected in required_cert.items()),
              "verified_certificate_mismatch")
        statement = result["statement"]
        _need(statement["predicateType"] == _PREDICATE, "verified_predicate_mismatch")
        # A release attestation has multiple subjects; the intended exact ZIP
        # must occur exactly once by both name and SHA. No alias/substr matching.
        subjects = statement["subject"]
        _need(type(subjects) is list and bool(subjects)
              and all(type(row) is dict and type(row.get("name")) is str
                      and type(row.get("digest")) is dict for row in subjects),
              "verified_subjects_invalid")
        named = [row for row in subjects if row["name"] == _ARCHIVE_NAME]
        digested = [row for row in subjects if row["digest"].get("sha256") == _ARCHIVE_SHA]
        _need(len(named) == len(digested) == 1 and named[0] is digested[0],
              "verified_subject_mismatch_or_ambiguous")
        timestamps = result["verifiedTimestamps"]
        _need(type(timestamps) is list and bool(timestamps), "verified_timestamps_missing")
        for timestamp in timestamps:
            _need(type(timestamp) is dict and type(timestamp.get("timestamp")) is str
                  and type(timestamp.get("type")) is str and bool(timestamp["type"])
                  and type(timestamp.get("uri")) is str and bool(timestamp["uri"]),
                  "verified_timestamp_invalid")
            parsed = datetime.fromisoformat(timestamp["timestamp"])
            _need(parsed.utcoffset() is not None, "verified_timestamp_not_absolute")
    except (KeyError, TypeError, ValueError, UnicodeError, RecursionError, AttributeError) as exc:
        if isinstance(exc, NomicCpuPublisherVerificationError):
            raise
        raise NomicCpuPublisherVerificationError("nomic_cpu_publisher_invalid_output") from None
    return {"verified_attestation_count": len(rows), "verified_subject_count": len(subjects),
            "verified_timestamp_count": len(timestamps),
            "verified_source_repository_id": cert["sourceRepositoryIdentifier"],
            "verified_source_owner_id": cert["sourceRepositoryOwnerIdentifier"],
            "verified_invocation_uri": cert["runInvocationURI"]}


def _argv(gh: Path, archive: Path, bundle: Path) -> list[str]:
    return [str(gh), "attestation", "verify", str(archive),
            "--hostname", "github.com", "--repo", _REPO,
            "--signer-workflow", _WORKFLOW, "--source-digest", _COMMIT,
            "--signer-digest", _COMMIT, "--source-ref", _REF,
            "--cert-oidc-issuer", _ISSUER, "--deny-self-hosted-runners",
            "--predicate-type", _PREDICATE, "--digest-alg", "sha256",
            "--bundle", str(bundle), "--format", "json"]


def _ordinary_file(path: Path, name: str | None = None) -> tuple:
    _need(isinstance(path, Path) and path.is_absolute()
          and (name is None or path.name == name)
          and _directory(path.parent) == path.parent
          and path.resolve(strict=True) == path, "ordinary_input_path_required")
    return _file_identity(path)


def _windows_locked_stream(path: Path):
    # FILE_SHARE_READ only: the exact source handle denies write and delete
    # sharing while allowing the real gh.exe to open the executable/artifact.
    # No inherited handles, no POSIX fallback, no caller-selected flags.
    import ctypes
    from ctypes import wintypes
    import msvcrt

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    open_file = kernel32.CreateFileW
    open_file.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                          wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    open_file.restype = wintypes.HANDLE
    close_handle = kernel32.CloseHandle
    close_handle.argtypes = [wintypes.HANDLE]
    close_handle.restype = wintypes.BOOL
    handle = open_file(str(path), 0x80000000, 0x1, None, 3, 0x00200000, None)
    if handle in (None, ctypes.c_void_p(-1).value):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY | os.O_NOINHERIT)
    except BaseException:
        close_handle(handle)
        raise
    try:
        return os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise


def _stream_sha(stream) -> str:
    stream.seek(0)
    digest = hashlib.sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(block)
    return digest.hexdigest()


@contextmanager
def _locked_input(path: Path, expected_size: int, expected_sha: str, name: str | None = None):
    before = _ordinary_file(path, name)
    _need(before[2] == expected_size, "input_size_mismatch")
    with _windows_locked_stream(path) as stream:
        handle = _handle_identity(stream)
        _need(_same_file_identity_across_apis(before, handle)
              and _stream_sha(stream) == expected_sha
              and _handle_identity(stream) == handle, "input_identity_or_digest_mismatch")
        yield before
        # Re-read while the original deny-write/delete handle is held.
        _need(_stream_sha(stream) == expected_sha and _handle_identity(stream) == handle
              and _ordinary_file(path, name) == before,
              "input_changed_during_verification")


def _isolated_env(directory: Path) -> dict[str, str]:
    # gh v2.103.3 uses official TUF roots by default; go-gh v2.17.0 honors
    # XDG_CACHE_HOME first and GH_CONFIG_DIR first. Fresh owner scratch means
    # no pre-existing imported trust/cache/config, credentials, proxy or aliases.
    system_root = Path(os.environ["SystemRoot"])
    _need(system_root.is_absolute() and _directory(system_root) == system_root,
          "windows_system_root_unverified")
    root = str(directory)
    variables = ("GH_CONFIG_DIR", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME",
                 "XDG_STATE_HOME", "APPDATA", "LOCALAPPDATA", "HOME", "USERPROFILE",
                 "TEMP", "TMP")
    return {"SystemRoot": str(system_root), "WINDIR": str(system_root),
            "PATH": str(system_root / "System32"), "GH_HOST": "github.com",
            "GH_PROMPT_DISABLED": "1", **{key: root for key in variables}}


def _run_live(gh: Path, archive: Path, bundle: Path, scratch_root: Path) -> bytes:
    # Private disposable gh config/cache; official TUF may fetch trust metadata.
    # No custom trusted roots, token, inherited config, network fallback, or shell.
    with tempfile.TemporaryDirectory(prefix="nomic-stock-publisher-", dir=scratch_root) as tmp:
        directory = Path(tmp)
        _need(_directory(directory) == directory, "isolated_scratch_invalid")
        with tempfile.TemporaryFile(dir=directory) as stdout, tempfile.TemporaryFile(dir=directory) as stderr:
            try:
                completed = subprocess.run(_argv(gh, archive, bundle), stdin=subprocess.DEVNULL,
                                           stdout=stdout, stderr=stderr, shell=False, close_fds=True,
                                           cwd=directory, env=_isolated_env(directory),
                                           timeout=_TIMEOUT_SECONDS, check=False)
            except subprocess.TimeoutExpired:
                raise NomicCpuPublisherVerificationError("nomic_cpu_publisher_verifier_timeout") from None
            except OSError:
                raise NomicCpuPublisherVerificationError("nomic_cpu_publisher_verifier_start_failed") from None
            _need(type(completed.returncode) is int and completed.returncode == 0,
                  "verifier_nonzero_exit")
            stdout.seek(0)
            raw = stdout.read(_MAX_OUTPUT + 1)
            _need(0 < len(raw) <= _MAX_OUTPUT, "output_size")
    return raw


def _verify_publisher_under_lease(lease: StateDirectoryLease, install_root: Path, *,
                                  gh: Path, archive: Path, bundle: Path, scratch_root: Path,
                                  stage: dict[str, Any], stage_sha: str,
                                  prior_review: dict[str, Any], review_sha: str) -> NomicCpuPublisherVerification:
    _need(isinstance(lease, StateDirectoryLease), "owner_lease_required")
    state = lease.require_active()
    owner = validate_runtime_identity(lease, install_root)
    _need(owner is not None, "state_unclaimed")
    _need(isinstance(scratch_root, Path) and _directory(scratch_root) == scratch_root
          and not scratch_root.is_relative_to(state) and not scratch_root.is_relative_to(install_root),
          "scratch_must_be_separate")
    spec = _stock_spec()
    source = spec.sources[0]
    _need(source["filename"] == _ARCHIVE_NAME and source["size_bytes"] == _ARCHIVE_SIZE
          and source["sha256"] == _ARCHIVE_SHA and source["source_revision"] == _COMMIT,
          "stock_archive_contract_changed")
    _need(stage.get("install_id") == owner.install_id and prior_review.get("install_id") == owner.install_id
          and prior_review.get("stage_receipt_sha256") == stage_sha,
          "stage_review_owner_mismatch")
    with ExitStack() as stack:
        gh_identity = stack.enter_context(_locked_input(gh, _GH_SIZE, _GH_SHA, "gh.exe"))
        archive_identity = stack.enter_context(_locked_input(archive, _ARCHIVE_SIZE, _ARCHIVE_SHA, _ARCHIVE_NAME))
        bundle_identity = stack.enter_context(_locked_input(bundle, _BUNDLE_SIZE, _BUNDLE_SHA))
        raw = _run_live(gh, archive, bundle, scratch_root)
        metadata = _parse_live_output(raw)
        fresh = _verify_under_lease(lease, install_root, spec, stage, stage_sha)
        _need(_canonical(fresh) == _canonical(prior_review)
              and validate_runtime_identity(lease, install_root) == owner,
              "current_candidate_or_owner_changed")
    # No verified flag or result escapes until real child exit, strict output,
    # fresh actual candidate review and all pinned handle rechecks succeed.
    receipt = {"schema": "hub-nomic-cpu-stock-publisher-observation/1",
               "status": "archive_publisher_verified_candidate_reviewed",
               "install_id": owner.install_id, "stage_receipt_sha256": stage_sha,
               "candidate_review_receipt_sha256": review_sha,
               "runtime_manifest_sha256": fresh["runtime_manifest_sha256"],
               "runtime_closure_sha256": fresh["runtime_closure_sha256"],
               "runtime_catalog_roster_sha256": spec.catalog_roster_sha256,
               "actual_candidate_member_count": fresh["actual_candidate_member_count"],
               "archive_sha256": _ARCHIVE_SHA, "archive_size_bytes": _ARCHIVE_SIZE,
               "gh_version": _GH_VERSION, "gh_executable_sha256": _GH_SHA,
               "gh_executable_size_bytes": _GH_SIZE, "bundle_sha256": _BUNDLE_SHA,
               "bundle_size_bytes": _BUNDLE_SIZE, "trust_policy": "official_gh_default_tuf_fresh_cache",
               "gh_file_identity": list(gh_identity), "archive_file_identity": list(archive_identity),
               "bundle_file_identity": list(bundle_identity),
               "verification_argv_sha256": _sha(_canonical(_argv(gh, archive, bundle))),
               "verification_returncode": 0, "verified_stdout_sha256": _sha(raw),
               "verified_stdout_bytes": len(raw), **metadata,
               "snapshot_only_reverify_before_publication": True,
               "archive_publisher_verified": True, "publication_authorized": False,
               "publication_performed": False, "runtime_active": False,
               "qualification_receipt_issued": False, "activation_allowed": False}
    return NomicCpuPublisherVerification(receipt, raw)


def verify_nomic_cpu_runtime_publisher(install_root: Path, state_dir: Path, *,
                                       gh: Path, archive: Path, bundle: Path, scratch_root: Path,
                                       stage_receipt: bytes, expected_stage_receipt_sha256: str,
                                       review_receipt: bytes, expected_review_receipt_sha256: str,
                                       verification_authorized: bool = False) -> NomicCpuPublisherVerification:
    """Owner-approved maintenance only; manager must actually be stopped.

    The caller must independently verify the trusted installed gh directory and
    explicitly permit official trust-metadata retrieval. This code additionally
    checks exact previously independently signed executable bytes. No custom
    trust root or arbitrary executable pin is accepted. Result is a snapshot,
    never a capability/authorization token for canonical publication.
    """
    _need(verification_authorized is True, "authorization_required")
    _need(os.name == "nt" and platform.machine().casefold() in {"amd64", "x86_64"},
          "windows_x64_required")
    _need(isinstance(install_root, Path) and isinstance(state_dir, Path)
          and _directory(install_root) == install_root and _directory(state_dir) == state_dir,
          "roots_invalid")
    stage = _read_receipt(stage_receipt, expected_stage_receipt_sha256)
    review = _read_receipt(review_receipt, expected_review_receipt_sha256)
    with installation_update_lock(install_root, timeout=0):
        with state_directory_lease(state_dir, timeout=0) as lease:
            return _verify_publisher_under_lease(
                lease, install_root, gh=gh, archive=archive, bundle=bundle,
                scratch_root=scratch_root, stage=stage, stage_sha=expected_stage_receipt_sha256,
                prior_review=review, review_sha=expected_review_receipt_sha256)
