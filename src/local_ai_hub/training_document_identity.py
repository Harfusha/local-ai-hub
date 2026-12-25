"""Document label identity for explicitly reviewed code; leakage keys stay separate."""
from __future__ import annotations

import hashlib
from typing import Any, Mapping

EXACT_CODE_MODE = "exact_code.v1"


def exact_document_key(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def exact_code_identity(row: Mapping[str, Any], label_source: Any) -> bool:
    if "document_identity_mode" not in row:
        return False
    if row["document_identity_mode"] != EXACT_CODE_MODE:
        raise ValueError("unsupported document_identity_mode")
    if label_source != "human_reviewed":
        raise ValueError("exact code identity requires human-reviewed labels")
    return True


class DocumentJudgments:
    """Keep exact contradictions and conservative legacy-normalized judgments."""
    def __init__(self) -> None:
        self._exact: dict[tuple[str, str], bool] = {}
        self._legacy: dict[tuple[str, str], bool] = {}
        self._normalized: dict[tuple[str, str], set[bool]] = {}

    def record(self, group: str, *, exact: str, normalized: str, code: bool, relevant: bool) -> bool:
        exact_key, norm_key = (group, exact), (group, normalized)
        seen = self._normalized.get(norm_key, set())
        if self._exact.get(exact_key, relevant) != relevant:
            return False
        # A legacy judgment intentionally covered its normalized equivalent
        # text; do not silently override it with finer-grained code labels.
        if code:
            if self._legacy.get(norm_key, relevant) != relevant:
                return False
        elif not seen.issubset({relevant}):
            return False
        self._exact[exact_key] = relevant
        self._normalized.setdefault(norm_key, set()).add(relevant)
        if not code:
            self._legacy[norm_key] = relevant
        return True
