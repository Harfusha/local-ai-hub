"""Grounded validation for the actual versioned preprocessing file-card contract."""
from __future__ import annotations

import json
from typing import Any


def file_card_schema_for_contract(contract: str) -> dict | None:
    if not isinstance(contract, str) or not contract.startswith("file-card:"):
        return None
    from .preprocess import FILE_CARD_GENERATION_SCHEMA, PREPROCESS_ANALYZER_VERSION

    if contract != "file-card:" + PREPROCESS_ANALYZER_VERSION:
        raise ValueError("unsupported file-card contract version")
    return FILE_CARD_GENERATION_SCHEMA


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON field")
        result[key] = value
    return result


def validate_file_card_proposal(contract: str, ideal_output: Any, label: Any,
                                evidence: Any, source: str | None) -> tuple[str, ...]:
    try:
        schema = file_card_schema_for_contract(contract)
    except ValueError:
        return ("unsupported file-card contract version",)
    if schema is None:
        return ("unsupported file-card contract version",)
    if (not isinstance(source, str) or not source or not isinstance(ideal_output, str)
            or len(ideal_output) > 1_000_000):
        return ("file-card requires exact source and JSON output text",)
    try:
        card = json.loads(ideal_output, object_pairs_hook=_unique_object,
                          parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
    except (ValueError, RecursionError):
        return ("file-card output must be a unique-key finite JSON object",)
    from jsonschema import Draft202012Validator

    if not isinstance(label, dict) or card != label or not Draft202012Validator(schema).is_valid(card):
        return ("file-card output and label must match the generation schema",)
    quotes = {item.get("quote") for item in evidence
              if isinstance(item, dict) and isinstance(item.get("quote"), str)} if isinstance(evidence, list) else set()
    card_evidence = card.get("evidence", [])
    for item in card_evidence:
        field, value, quote = item["field"], item["value"], item["quote"]
        if quote not in source or quote not in quotes:
            return ("file-card evidence must match source and offset evidence",)
        if field == "purpose" and value != card["purpose"]:
            return ("file-card evidence does not bind the purpose",)
        if field in ("business_rules", "symbols", "dependencies", "side_effects", "risks", "tests", "keywords"):
            if value not in card.get(field, []):
                return ("file-card evidence references an absent claim",)
    covered = {(item["field"], item["value"]) for item in card_evidence}
    if not card["purpose"].strip() or ("purpose", card["purpose"]) not in covered:
        return ("file-card purpose requires grounded evidence",)
    for field in ("business_rules", "symbols", "dependencies", "side_effects", "risks", "tests", "keywords"):
        if any(not value.strip() or (field, value) not in covered for value in card.get(field, [])):
            return ("file-card claims require grounded evidence",)
    flow = card.get("process_flow")
    if flow is not None:
        ids = [step["id"] for step in flow["steps"]]
        if (len(set(ids)) != len(ids) or any(not item.strip() for item in ids)
                or flow["entry"] not in ids or any(
                    edge["from"] not in ids or edge["to"] not in ids for edge in flow["transitions"])
                or not any(field == "process_flow" for field, _ in covered)):
            return ("file-card flow needs grounded evidence and valid step references",)
    return ()
