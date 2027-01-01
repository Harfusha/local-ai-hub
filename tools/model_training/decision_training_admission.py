"""Admission for CPU Decision training; qualification and activation remain separate."""
from __future__ import annotations

from collections.abc import Mapping


def decision_training_admission(manifest: Mapping, role: str, teacher_quality=None) -> str:
    """Verify the seal and require pinned operator review for non-fixture data.

    Synthetic provenance permits unqualified fixture experiments only. Qualification
    independently rejects synthetic provenance. A source label never grants approval.
    """
    from .orchestrator_adapters import _decision_manifest_identity

    _decision_manifest_identity(manifest, role=role)
    sources = []
    for row in manifest["examples"]:
        sample = row.get("sample") if isinstance(row, Mapping) else None
        provenance = sample.get("provenance") if isinstance(sample, Mapping) else None
        source = provenance.get("source") if isinstance(provenance, Mapping) else None
        if not isinstance(source, str) or not source.strip():
            raise ValueError("missing Decision training provenance")
        sources.append(source)
    synthetic = [source.casefold().startswith("synthetic") for source in sources]
    if not sources or (any(synthetic) and not all(synthetic)):
        raise ValueError("mixed or missing Decision provenance")
    if all(synthetic):
        # Reject ambiguous fixture markers used to disguise a real source.
        if len(set(sources)) != 1 or sources[0] not in {
            "synthetic-fixture", "synthetic-budget-v1", "synthetic-retrieval-v1"
        }:
            raise ValueError("mixed or missing Decision provenance: unsupported synthetic source")
        if any(row["sample"]["provenance"].get("evidence_class", "synthetic-fixture") != "synthetic-fixture"
               for row in manifest["examples"]):
            raise ValueError("conflicting synthetic Decision evidence class")
        return "synthetic-fixture"
    from .shared_training_service import _require_teacher_quality

    _require_teacher_quality({"training": {"data_class": "operator-reviewed-local",
                                           "teacher_quality": teacher_quality}}, manifest, task="decision")
    return "operator-reviewed-local"
