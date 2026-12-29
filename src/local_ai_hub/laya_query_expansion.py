"""Deterministic Czech-English developer query expansion for Laya and repository knowledge lookup."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Mapping

# Canonical Czech -> English developer lexicon mapping.
_CZECH_DEV_EXPANSIONS: dict[str, tuple[str, ...]] = {
    "paměť": ("memory", "ram", "vram", "buffer", "allocation"),
    "paměti": ("memory", "ram", "vram", "buffer", "allocation"),
    "sdílená": ("shared", "ipc", "shm"),
    "úložiště": ("storage", "database", "sqlite", "repo"),
    "ověření": ("verification", "validate", "test", "receipt"),
    "ověřit": ("verify", "validate", "check", "test"),
    "spuštění": ("startup", "launch", "init", "bootstrap"),
    "hledání": ("search", "retrieval", "lookup", "find"),
    "vyhledávání": ("search", "retrieval", "query", "index"),
    "chyba": ("error", "exception", "failure", "traceback"),
    "chyby": ("errors", "exceptions", "failures", "bugs"),
    "oprava": ("fix", "repair", "patch", "correction"),
    "opravit": ("fix", "repair", "patch", "resolve"),
    "vlákno": ("thread", "worker", "concurrency"),
    "zámek": ("lock", "mutex", "semaphore"),
    "fronta": ("queue", "channel", "buffer"),
    "zrychlení": ("speedup", "acceleration", "optimization", "perf"),
    "překlad": ("compile", "translation", "inference"),
    "odstranění": ("prune", "evict", "delete", "remove"),
    "ořez": ("prune", "truncate", "skeletonize"),
    "dotaz": ("query", "request", "prompt"),
    "příkaz": ("command", "instruction", "cli"),
    "objednávka": ("order", "booking"),
    "objednávky": ("order", "booking"),
    "objednávku": ("order", "booking"),
    "služba": ("service",),
    "služby": ("service",),
    "platba": ("payment",),
    "platby": ("payment",),
    "zaplacená": ("paid",),
    "zaplacené": ("paid",),
    "rezervace": ("reservation", "booking"),
    "termín": ("appointment", "schedule", "slot"),
    "termínu": ("appointment", "schedule", "slot"),
    "přesun": ("reschedule", "rescheduling"),
    "přesunout": ("reschedule", "rescheduling"),
    "zákazník": ("customer", "client"),
    "faktura": ("invoice",),
    "faktury": ("invoice",),
    "storno": ("cancel", "cancellation"),
    "vrácení": ("refund",),
    "pravidlo": ("rule", "invariant"),
    "pravidla": ("rule", "invariant"),
    "proces": ("process", "workflow"),
    "procesu": ("process", "workflow"),
}


@dataclass(frozen=True)
class CrossLingualExpansion:
    original_query: str
    detected_language: str
    expanded_terms: tuple[str, ...]
    composite_query: str


class LayaCrossLingualQueryExpander:
    """Deterministic Czech-to-English developer query expander."""

    def __init__(self, czech_expansions: Mapping[str, tuple[str, ...]] | None = None) -> None:
        self.expansions = dict(czech_expansions or _CZECH_DEV_EXPANSIONS)

    def detect_language(self, text: str) -> str:
        """Detect whether text is primarily Czech or English."""
        czech_diacritics = re.findall(r"[ěščřžýáíéóúůďťňĚŠČŘŽÝÁÍÉÓÚŮĎŤŇ]", text)
        if len(czech_diacritics) >= 2 or any(w.lower() in self.expansions for w in text.split()):
            return "cs"
        return "en"

    def expand_query(self, query: str) -> CrossLingualExpansion:
        """Expand developer queries with deterministic cross-lingual English synonyms."""
        lang = self.detect_language(query)
        words = re.findall(r"[A-Za-z0-9ěščřžýáíéóúůďťňĚŠČŘŽÝÁÍÉÓÚŮĎŤŇ_]+", query.lower())

        expanded: list[str] = []
        for w in words:
            if w in self.expansions:
                expanded.extend(self.expansions[w])

        unique_expanded = sorted(set(expanded))
        composite = f"{query} ({' '.join(unique_expanded)})" if unique_expanded else query

        return CrossLingualExpansion(
            original_query=query,
            detected_language=lang,
            expanded_terms=tuple(unique_expanded),
            composite_query=composite,
        )
