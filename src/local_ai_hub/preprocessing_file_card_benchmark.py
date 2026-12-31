"""Score paired file-card outputs against source quotes and reviewed claims.

Quote matching establishes provenance, not semantic entailment. Claims absent
from the reference are unmatched and may still be valid discoveries.
"""
from __future__ import annotations

from copy import deepcopy
import json

from jsonschema import Draft202012Validator

from .preprocessing_paired_benchmark import _digest, _strict_json, run_paired_preprocessing
from .teacher_file_card_contract import file_card_schema_for_contract, validate_file_card_proposal

_LIST_FIELDS = ("business_rules", "symbols", "dependencies", "side_effects", "risks", "tests", "keywords")


def _claims(card):
    return {("purpose", card["purpose"])} | {
        (field, value) for field in _LIST_FIELDS for value in card[field]
    }


def _grounded(raw, card, source, contract):
    spans = []
    if isinstance(card, dict) and isinstance(card.get("evidence"), list):
        for item in card["evidence"]:
            quote = item.get("quote") if isinstance(item, dict) else None
            if isinstance(quote, str) and quote:
                start = source.find(quote)
                if start >= 0:
                    spans.append({"start": start, "end": start + len(quote), "quote": quote})
    return not validate_file_card_proposal(contract, raw, card, spans, source)


def run_paired_file_card_preprocessing(*, cases, contract, identities, admitted, execute,
                                       evidence_class="unverified", require_baseline_pass=False):
    """Measure paired outputs using the actual versioned file-card contract.

    The runtime receives the original prompt only. Process flow is checked by
    the contract validator but is excluded from exact claim matching.
    """
    schema = file_card_schema_for_contract(contract)
    if schema is None or type(cases) is not list or not 1 <= len(cases) <= 1000:
        raise ValueError("supported file-card contract and bounded cases required")
    cases = deepcopy(cases)
    by_id = {}
    for case in cases:
        if type(case) is not dict or type(case.get("id")) is not str or case["id"] in by_id:
            raise ValueError("invalid or duplicate file-card case")
        source, expected = case.get("source"), case.get("expected")
        if (type(source) is not str or not source or type(expected) is not dict
                or not _grounded(json.dumps(expected, allow_nan=False), expected, source, contract)):
            raise ValueError("reference file card lacks grounded source evidence")
        by_id[case["id"]] = case
    validator = Draft202012Validator(schema)
    scores = {"baseline": {}, "candidate": {}}

    def measured(prompt, arm):
        response = execute(deepcopy(prompt), arm)
        if (type(response) is not dict or type(response.get("text")) is not str
                or len(response["text"]) > 1_000_000):
            raise ValueError("invalid file-card runtime response")
        case = by_id[prompt["id"]]
        try:
            card = _strict_json(response["text"])
            grounded = _grounded(response["text"], card, case["source"], contract)
            claims = _claims(card) if validator.is_valid(card) else set()
        except (ValueError, TypeError, KeyError):
            grounded, claims = False, set()
        reference = _claims(case["expected"])
        scores[arm][case["id"]] = {
            "grounding_pass": grounded, "complete": response.get("complete") is True,
            "output_sha256": _digest(response["text"]), "reference_claims": len(reference),
            "predicted_claims": len(claims), "matched_claims": len(claims & reference)
                if grounded and response.get("complete") is True else 0,
        }
        return response

    paired = run_paired_preprocessing(cases=cases, output_schema=schema, identities=identities,
                                      admitted=admitted, execute=measured, evidence_class=evidence_class,
                                      require_baseline_pass=require_baseline_pass)

    def summarize(rows):
        count = len(rows)
        grounded = sum(row["grounding_pass"] and row["complete"] for row in rows)
        predicted = sum(row["predicted_claims"] for row in rows if row["complete"])
        matched = sum(row["matched_claims"] for row in rows)
        reference = sum(row["reference_claims"] for row in rows)
        return {"cases": count, "grounding_rate": grounded / count,
                "reference_claim_precision": matched / predicted if predicted else None,
                "reference_claim_recall": matched / reference if reference else None}

    metrics = {}
    for arm, rows in scores.items():
        for row in paired["cases"][arm]:
            if rows[row["id"]]["output_sha256"] != row["output_sha256"]:
                raise ValueError("file-card score output identity mismatch")
        languages = {case["language"] for case in cases}
        metrics[arm] = {**summarize(list(rows.values())), "by_language": {
            language: summarize([rows[case["id"]] for case in cases if case["language"] == language])
            for language in sorted(languages)}}
    return {"schema": "preprocessing-file-card-grounding.v1", "contract": contract,
            "paired_report": paired, "paired_report_sha256": _digest(paired), "scores": scores,
            "metrics": metrics, "activation_allowed": False}


def verify_file_card_grounding(report, cases, contract):
    """Rebuild score summaries and bind them to the reviewed reference and outputs."""
    grounding = report.get("file_card_grounding")
    if (type(grounding) is not dict or grounding.get("schema") != "preprocessing-file-card-grounding.v1"
            or grounding.get("contract") != contract or grounding.get("activation_allowed") is not False):
        raise ValueError("file-card grounding evidence required")
    base_keys = ("schema", "evidence_class", "dataset_sha256", "output_schema_sha256",
                 "identities", "metrics", "cases", "activation", "activation_eligible")
    if _digest({key: report[key] for key in base_keys}) != grounding.get("paired_report_sha256"):
        raise ValueError("file-card paired report digest mismatch")
    references = {case["id"]: case for case in cases}
    scores = grounding.get("scores")
    if type(scores) is not dict or set(scores) != {"baseline", "candidate"}:
        raise ValueError("paired file-card scores required")
    metrics = {}
    for arm, rows in scores.items():
        paired = report["cases"][arm]
        if type(rows) is not dict or set(rows) != set(references) or len(paired) != len(references):
            raise ValueError("file-card score coverage mismatch")
        seen = set()
        for item in paired:
            rid = item["id"]
            if rid not in references or rid in seen:
                raise ValueError("file-card case identity mismatch")
            seen.add(rid)
            row = rows[rid]
            if (type(row) is not dict or set(row) != {"grounding_pass", "complete", "output_sha256",
                    "reference_claims", "predicted_claims", "matched_claims"}
                    or type(row["grounding_pass"]) is not bool or type(row["complete"]) is not bool
                    or row["complete"] != item["complete"] or row["output_sha256"] != item["output_sha256"]
                    or any(type(row[key]) is not int or row[key] < 0 for key in
                           ("reference_claims", "predicted_claims", "matched_claims"))
                    or row["reference_claims"] != len(_claims(references[rid]["expected"]))
                    or row["matched_claims"] > min(row["reference_claims"], row["predicted_claims"])
                    or (not row["grounding_pass"] or not row["complete"]) and row["matched_claims"] != 0):
                raise ValueError("invalid file-card score evidence")
        def summarize(ids):
            subset = [rows[rid] for rid in ids]
            predicted = sum(r["predicted_claims"] for r in subset if r["complete"])
            matched = sum(r["matched_claims"] for r in subset)
            reference = sum(r["reference_claims"] for r in subset)
            return {"cases": len(subset), "grounding_rate": sum(r["grounding_pass"] and r["complete"] for r in subset) / len(subset),
                    "reference_claim_precision": matched / predicted if predicted else None,
                    "reference_claim_recall": matched / reference if reference else None}
        metrics[arm] = {**summarize(references), "by_language": {
            lang: summarize([rid for rid, case in references.items() if case["language"] == lang])
            for lang in sorted({case["language"] for case in cases})}}
    if metrics != grounding.get("metrics"):
        raise ValueError("file-card grounding summary mismatch")
    return metrics
