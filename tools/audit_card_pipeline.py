"""Inspect cached preprocessing cards without changing state or running models."""
from __future__ import annotations

import argparse
import json
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from local_ai_hub.config import load_config
from local_ai_hub.preprocess_card_store import PreprocessCardStoreMixin
from local_ai_hub.preprocess_controls import PreprocessControlsMixin


class _CardInspector(PreprocessCardStoreMixin, PreprocessControlsMixin):
    pass


def _failure_category(error: object) -> str:
    # Never publish stored error text, which may contain source or backend data.
    known = {
        "compact card failed source line or schema validation": "compact_source_or_schema",
        "compact card expansion failed": "compact_expansion_failed",
        "expanded compact card failed schema validation": "card_schema_failed",
        "compact_source_no_citable_complete_line": "no_citable_complete_line",
    }
    return known.get(error, "other_or_unknown") if isinstance(error, str) else "other_or_unknown"


def audit(database: Path, config_path: Path) -> dict:
    inspector = _CardInspector()
    inspector.config = load_config(config_path, probe_hardware=False, include_capability_evidence=False)
    inspector.cfg = inspector.config["preprocessing"]
    model = inspector._configured_preprocessing_model()
    pipeline = inspector._file_card_pipeline_version()
    models = {model, *inspector._file_card_fallbacks(model)}
    warm_model = inspector._warm_file_card_model()
    if warm_model:
        models.add(warm_model)
    counts: Counter = Counter()
    validated: Counter = Counter()
    failures: Counter = Counter()
    uri = database.resolve(strict=True).as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        connection.row_factory = sqlite3.Row
        for row in connection.execute("""
            SELECT content_hash,model,pipeline_version,status,last_error FROM file_card_enrichment
        """):
            if row["model"] != model or row["pipeline_version"] != pipeline:
                counts["other_pipeline:" + str(row["status"])] += 1
                continue
            counts["current:" + str(row["status"])] += 1
            if row["status"] in {"failed", "terminal_failure", "outcome_unknown"}:
                failures[str(row["status"]) + ":" + _failure_category(row["last_error"])] += 1
            if row["status"] != "complete":
                continue
            card = connection.execute(
                "SELECT * FROM content_cards WHERE card_key=?",
                (inspector._content_card_key(row["content_hash"]),),
            ).fetchone()
            if card is None or not inspector._reusable_file_card(card, models):
                validated["invalid_or_missing"] += 1
            else:
                validated[str(card["model"])] += 1
    return {"observed_at": datetime.now(timezone.utc).isoformat(), "model": model,
            "pipeline": pipeline, "claims": dict(counts), "validated_cached_cards": dict(validated),
            "current_failure_categories": dict(failures),
            "scope": "cached identities only; no inference or outcome reconciliation"}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("--config", required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(audit(args.database, args.config), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
