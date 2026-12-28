"""Durable cooperating-owner succession for strict generated publications."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
from pathlib import Path
from typing import Any

from .generated_assets import (
    GENERATION_REFRESH_RECEIPT_ROOT,
    GENERATION_REFRESH_RECEIPT_LIMIT,
    GenerationRefreshError,
    _encoded,
    _refresh_bytes,
    _refresh_digest,
)
from .generation_provider_preflight import _object, preflight_installed_provider_generation
from .setup_generation_receipt import _SETUP_REPORT_LIMIT, _read_setup_generation_authority

REFRESH_RECEIPT_LIMIT = GENERATION_REFRESH_RECEIPT_LIMIT
_STATUS = "owned_refresh_generation_published"
_ACTIVATION = "published_pending_provider_reload"


def successor_receipt_name(setup_report_sha256: str) -> str:
    if not _refresh_digest(setup_report_sha256):
        raise GenerationRefreshError("generation_refresh_receipt_invalid")
    return f"{GENERATION_REFRESH_RECEIPT_ROOT}/{setup_report_sha256}.json"


@dataclass(frozen=True, slots=True)
class GenerationRefreshBasis:
    """Verified prior cooperating-owner receipt, never inferred from current manifest."""

    root: Path = field(repr=False)
    install_id: str
    source_revision: str
    runtime_source_sha256: str
    setup_report_sha256: str
    setup_generation_id: str
    prior_generation_id: str
    prior_capability_generation: str
    successor_preimage: bytes | None = field(repr=False)


def read_generation_refresh_basis(root: Path, *, expected_install_id: str,
                                  expected_runtime_source_sha256: str) -> GenerationRefreshBasis:
    """Read exact seeded successor or verified initial setup authority.

    Existing invalid successor is never ignored. A missing successor only
    admits the original setup generation if its full current closure matches.
    Caller must coordinate the installed/config locks for later use.
    """
    root = Path(root).absolute()
    setup, report_sha = _read_setup_generation_authority(
        root, expected_install_id=expected_install_id,
        expected_runtime_source_sha256=expected_runtime_source_sha256,
    )
    try:
        raw = _refresh_bytes(root, successor_receipt_name(report_sha), limit=REFRESH_RECEIPT_LIMIT)
    except OSError:
        raise GenerationRefreshError("generation_refresh_receipt_unavailable") from None
    if raw is None:
        generation_id = setup["generation_id"]
        capability_generation = setup["capability_generation"]
    else:
        successor = _object(raw, "generation_refresh_receipt_invalid")
        if (set(successor) != {"schema_version", "status", "activation", "install_id", "source_revision",
                               "runtime_source_sha256", "setup_report_sha256", "setup_generation_id",
                               "previous_generation_id", "generation_id", "capability_generation",
                               "settings_revision"}
                or type(successor["schema_version"]) is not int or successor["schema_version"] != 1
                or successor["status"] != _STATUS or successor["activation"] != _ACTIVATION
                or successor["install_id"] != expected_install_id
                or successor["source_revision"] != setup["source_revision"]
                or successor["runtime_source_sha256"] != expected_runtime_source_sha256
                or successor["setup_report_sha256"] != report_sha
                or successor["setup_generation_id"] != setup["generation_id"]
                or not all(_refresh_digest(successor[name]) for name in
                           ("previous_generation_id", "generation_id", "capability_generation", "settings_revision"))
                or successor["previous_generation_id"] == successor["generation_id"]):
            raise GenerationRefreshError("generation_refresh_receipt_invalid")
        generation_id = successor["generation_id"]
        capability_generation = successor["capability_generation"]
    closure = preflight_installed_provider_generation(
        root, expected_install_id=expected_install_id, expected_generation_id=generation_id,
    )
    if closure["capability_generation"] != capability_generation:
        raise GenerationRefreshError("generation_refresh_receipt_stale")
    commitment = closure.get("refresh_receipt")
    expected_commitment = (None if raw is None else {
        "setup_report_sha256": report_sha,
        "receipt_sha256": hashlib.sha256(raw).hexdigest(),
    })
    if commitment != expected_commitment:
        raise GenerationRefreshError("generation_refresh_receipt_changed")
    return GenerationRefreshBasis(root, expected_install_id, setup["source_revision"],
                                  expected_runtime_source_sha256, report_sha, setup["generation_id"],
                                  generation_id, capability_generation, raw)


def verify_generation_refresh_basis(basis: GenerationRefreshBasis) -> None:
    """Revalidate the exact prior authority under the publication lock."""
    actual = read_generation_refresh_basis(
        basis.root, expected_install_id=basis.install_id,
        expected_runtime_source_sha256=basis.runtime_source_sha256,
    )
    if actual != basis:
        raise GenerationRefreshError("generation_refresh_receipt_changed")


def verify_setup_report_seed(basis: GenerationRefreshBasis) -> None:
    """Final bounded cooperating-owner report fence; do not adopt a newer seed."""
    try:
        raw = _refresh_bytes(basis.root, "setup-report.json", limit=_SETUP_REPORT_LIMIT)
    except OSError:
        raise GenerationRefreshError("generation_refresh_receipt_changed") from None
    if raw is None or hashlib.sha256(raw).hexdigest() != basis.setup_report_sha256:
        raise GenerationRefreshError("generation_refresh_receipt_changed")


def successor_receipt_bytes(basis: GenerationRefreshBasis, *, generation_id: str,
                            capability_generation: str, settings_revision: str) -> bytes:
    """Bind the actual newly computed publication ID, outside recursive ownership."""
    if (not all(_refresh_digest(value) for value in (generation_id, capability_generation, settings_revision))
            or generation_id == basis.prior_generation_id):
        raise GenerationRefreshError("generation_refresh_receipt_invalid")
    raw = _encoded({
        "schema_version": 1, "status": _STATUS, "activation": _ACTIVATION,
        "install_id": basis.install_id, "source_revision": basis.source_revision,
        "runtime_source_sha256": basis.runtime_source_sha256,
        "setup_report_sha256": basis.setup_report_sha256,
        "setup_generation_id": basis.setup_generation_id,
        "previous_generation_id": basis.prior_generation_id,
        "generation_id": generation_id, "capability_generation": capability_generation,
        "settings_revision": settings_revision,
    })
    if len(raw) > REFRESH_RECEIPT_LIMIT:
        raise GenerationRefreshError("generation_refresh_receipt_invalid")
    return raw
