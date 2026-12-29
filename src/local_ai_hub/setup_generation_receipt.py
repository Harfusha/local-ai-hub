"""Owner-bound canonical setup generation receipt; no automatic refresh."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
from typing import Any

from .generated_assets import GenerationRefreshError, _refresh_bytes, _refresh_digest
from .generation_provider_preflight import _object, preflight_installed_provider_generation
from .install_identity import _has_reparse_component, read_install_identity
from .runtime_source_identity import package_source_fingerprint

_SETUP_REPORT_LIMIT = 1024 * 1024
_SETUP_GENERATION_STATUS = "owned_setup_generation_verified"
_SETUP_ACTIVATION = "published_pending_provider_reload"


@dataclass(frozen=True, slots=True)
class VerifiedSetupGenerationSource:
    """Captured only after the setup owner's existing clean source verification."""

    install_root: Path
    source_revision: str
    runtime_source_sha256: str


def _source_revision(value: Any) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[a-f0-9]{40}", value) is not None


def _package_fingerprint(root: Path) -> str:
    package = root / "src" / "local_ai_hub"
    if _has_reparse_component(package):
        raise GenerationRefreshError("setup_generation_source_linked")
    return package_source_fingerprint(package)


def capture_verified_setup_generation_source(
    source_root: Path, install_root: Path, source_revision: str,
) -> VerifiedSetupGenerationSource | None:
    """Bind the already clean-verified working source bytes to its intended install.

    The caller must own the verified setup flow; this is not a Git verification
    replacement or permission to write an arbitrary installation.
    """
    if not _source_revision(source_revision):
        return None
    target = Path(os.path.abspath(install_root))
    try:
        if _has_reparse_component(target):
            return None
        return VerifiedSetupGenerationSource(
            target, source_revision, _package_fingerprint(Path(source_root).absolute())
        )
    except (OSError, ValueError):
        return None


def actual_setup_generation_id(result: Any) -> str | None:
    """Extract only the returned canonical publisher receipt, never disk state."""
    if (not isinstance(result, dict) or result.get("activation") != [_SETUP_ACTIVATION]
            or result.get("recovery")):
        return None
    generations = result.get("generation")
    if not isinstance(generations, list) or len(generations) != 1 or not _refresh_digest(generations[0]):
        return None
    return generations[0]


def build_setup_generation_receipt(
    root: Path, *, source: VerifiedSetupGenerationSource | None,
    actual_generation_id: str | None, setup_generation_succeeded: bool,
) -> dict[str, Any]:
    """Build the field for the existing final setup report, after ownership commit.

    A failed or unverified setup remains unavailable; this routine itself
    performs no write and never adopts the current manifest's own ID.
    """
    def unavailable(reason: str) -> dict[str, Any]:
        return {"schema_version": 1, "status": "unavailable", "reason": reason}

    if setup_generation_succeeded is not True:
        return unavailable("setup_generation_not_confirmed")
    if not _refresh_digest(actual_generation_id):
        return unavailable("setup_generation_not_published")
    if (not isinstance(source, VerifiedSetupGenerationSource)
            or not _source_revision(source.source_revision)
            or not _refresh_digest(source.runtime_source_sha256)):
        return unavailable("setup_generation_source_unverified")

    root = Path(root).absolute()
    try:
        install = read_install_identity(root)
        if (install.install_root != source.install_root or install.install_root != root
                or _package_fingerprint(root) != source.runtime_source_sha256):
            return unavailable("setup_generation_source_changed")
        closure = preflight_installed_provider_generation(
            root, expected_install_id=install.install_id, expected_generation_id=actual_generation_id,
        )
    except (OSError, ValueError):
        return unavailable("setup_generation_closure_unverified")
    return {"schema_version": 1, "status": _SETUP_GENERATION_STATUS,
            "install_id": install.install_id, "source_revision": source.source_revision,
            "runtime_source_sha256": source.runtime_source_sha256,
            "generation_id": actual_generation_id,
            "capability_generation": closure["capability_generation"],
            "activation": _SETUP_ACTIVATION}


def _read_setup_generation_authority(root: Path, *, expected_install_id: str,
                                     expected_runtime_source_sha256: str) -> tuple[dict[str, Any], str]:
    """Read the historical setup owner record and hash its exact report bytes.

    This proves the successful setup source/owner receipt, not that its
    generation remains current after a subsequent owned refresh.
    """
    root = Path(root).absolute()
    try:
        identity = read_install_identity(root)
        if (identity.install_id != expected_install_id or identity.install_root != root
                or not _refresh_digest(expected_runtime_source_sha256)
                or _package_fingerprint(root) != expected_runtime_source_sha256):
            raise GenerationRefreshError("setup_generation_receipt_owner_or_source_changed")
        raw = _refresh_bytes(root, "setup-report.json", limit=_SETUP_REPORT_LIMIT)
        if raw is None:
            raise GenerationRefreshError("setup_generation_receipt_unavailable")
        report = _object(raw, "setup_generation_receipt_invalid")
        receipt = report.get("agent_generation")
        if (type(report.get("schema_version")) is not int or report["schema_version"] != 1
                or not isinstance(report.get("status"), str)
                or report["status"] not in {"completed", "completed_with_manual_steps"}
                or not isinstance(report.get("install_dir"), str) or Path(report["install_dir"]) != root
                or not isinstance(receipt, dict)
                or set(receipt) != {"schema_version", "status", "install_id", "source_revision",
                                   "runtime_source_sha256", "generation_id", "capability_generation", "activation"}
                or type(receipt["schema_version"]) is not int or receipt["schema_version"] != 1
                or receipt["status"] != _SETUP_GENERATION_STATUS
                or receipt["activation"] != _SETUP_ACTIVATION
                or receipt["install_id"] != expected_install_id
                or receipt["runtime_source_sha256"] != expected_runtime_source_sha256
                or not _source_revision(receipt["source_revision"])
                or receipt["source_revision"] != report.get("source_revision")
                or not _refresh_digest(receipt["generation_id"])
                or not _refresh_digest(receipt["capability_generation"])):
            raise GenerationRefreshError("setup_generation_receipt_unavailable")
    except GenerationRefreshError:
        raise
    except (OSError, ValueError):
        raise GenerationRefreshError("setup_generation_receipt_unavailable") from None
    return dict(receipt), hashlib.sha256(raw).hexdigest()


def read_prior_setup_generation_receipt(root: Path, *, expected_install_id: str,
                                        expected_runtime_source_sha256: str) -> dict[str, Any]:
    """Read the exact previous owner receipt, revalidating current closure.

    The report is trusted only as the cooperating setup owner's successful
    publication record, not a signature against arbitrary external writers.
    A future installed refresh must hold the shared installer/config locks
    and repeat its generation/static fence at publication.
    """
    receipt, report_sha = _read_setup_generation_authority(
        root, expected_install_id=expected_install_id,
        expected_runtime_source_sha256=expected_runtime_source_sha256,
    )
    from .generation_refresh_receipt import REFRESH_RECEIPT_LIMIT, successor_receipt_name

    # Once a seeded successor exists, the historical setup record cannot
    # become a bypass even when a current generation happens to return to
    # the original ID. The successor reader must validate it explicitly.
    if _refresh_bytes(Path(root).absolute(), successor_receipt_name(report_sha),
                      limit=REFRESH_RECEIPT_LIMIT) is not None:
        raise GenerationRefreshError("setup_generation_successor_present")
    closure = preflight_installed_provider_generation(
        root, expected_install_id=expected_install_id, expected_generation_id=receipt["generation_id"],
    )
    if "refresh_receipt" in closure:
        raise GenerationRefreshError("setup_generation_successor_present")
    if closure["capability_generation"] != receipt["capability_generation"]:
        raise GenerationRefreshError("setup_generation_receipt_stale")
    return receipt
