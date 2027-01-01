"""Evaluate stored teacher proposals against independently reviewed local gold."""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
from datetime import datetime
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
from typing import Any

from local_ai_hub.training_teacher import TEACHER_VALIDATOR_VERSION, validate_teacher_proposal
from local_ai_hub.pipeline_manifest_validation import validate_capture_time_split
from local_ai_hub.training_teacher_worker import TeacherQueueWorker


def _digest(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _label(task: str, label: Any, inputs: dict) -> Any:
    if type(label) is not dict:
        raise ValueError("gold label must be an object")
    if task == "decision":
        if (set(label) != {"selected", "abstain"} or type(label["abstain"]) is not bool
                or (label["abstain"] and label["selected"] is not None)
                or (not label["abstain"] and label["selected"] not in inputs["options"])):
            raise ValueError("invalid decision gold")
        return label
    if task == "embedding":
        if set(label) != {"positive_ids", "negative_ids"}:
            raise ValueError("invalid embedding gold")
        positive, negative = label["positive_ids"], label["negative_ids"]
        allowed = set(inputs["candidate_ids"])
        if (type(positive) is not list or type(negative) is not list or not positive or not negative
                or any(type(x) is not str for x in positive + negative)
                or len(set(positive + negative)) != len(positive + negative)
                or not set(positive + negative) <= allowed):
            raise ValueError("invalid embedding gold")
        return {"positive_ids": sorted(positive), "negative_ids": sorted(negative)}
    if task == "preprocessing":
        from local_ai_hub.teacher_file_card_contract import validate_file_card_proposal

        # Gold cards must satisfy the same source contract as teacher cards.
        errors = validate_file_card_proposal(
            inputs["contract_version"],
            json.dumps(label, ensure_ascii=False, allow_nan=False),
            label, label.get("evidence"), inputs["source"],
        )
        if errors:
            raise ValueError("invalid or ungrounded preprocessing gold")
        return label
    raise ValueError("unsupported task or empty preprocessing gold")


def evaluate_teacher_holdout(database: Path, manifest: dict, gold: list[dict], *,
                             teacher_model: str, teacher_revision: str,
                             language_groups: bool = False) -> dict:
    """Read one snapshot. Gold independence is an operator attestation, not authenticated."""
    if not teacher_model.strip() or not teacher_revision.strip():
        raise ValueError("exact teacher identity required")
    body = {key: value for key, value in manifest.items() if key != "sha256"}
    if manifest.get("sha256") != _digest(body) or manifest.get("schema_version") != 1:
        raise ValueError("invalid sealed holdout manifest")
    validate_capture_time_split(manifest)
    manifest_task = manifest.get("task_type")
    if not isinstance(manifest_task, str) or not manifest_task.strip():
        raise ValueError("unsupported teacher task")
    task = manifest_task if manifest_task in {"decision", "embedding", "preprocessing"} else "decision"
    examples = manifest.get("examples")
    if type(examples) is not list or not 1 <= len(examples) <= 100_000:
        raise ValueError("bounded manifest examples required")
    test, other_groups, seen_records = {}, set(), set()
    for row in examples:
        if (type(row) is not dict or type(row.get("record_id")) is not str
                or type(row.get("group_id")) is not str or row.get("split") not in {"train", "dev", "test"}):
            raise ValueError("invalid manifest row")
        if manifest_task != task:
            sample = row.get("sample")
            if (not isinstance(sample, dict) or sample.get("role") != manifest_task
                    or not isinstance(row.get("task_types"), list) or manifest_task not in row["task_types"]
                    or not isinstance(sample.get("allowed_options"), list)):
                raise ValueError("manifest role does not identify a decision example")
        if row["record_id"] in seen_records:
            raise ValueError("duplicate manifest record")
        seen_records.add(row["record_id"])
        if row["split"] == "test":
            if row["record_id"] in test:
                raise ValueError("duplicate holdout record")
            test[row["record_id"]] = row
        else:
            other_groups.add(row["group_id"])
    if not test or any(row["group_id"] in other_groups for row in test.values()):
        raise ValueError("empty or overlapping holdout")
    if type(gold) is not list or len(gold) != len(test):
        raise ValueError("independent gold must cover the entire test split")
    judgments = {}
    for row in gold:
        if (type(row) is not dict or row.get("independent_of_teacher") is not True
                or type(row.get("reviewer")) is not str or not row["reviewer"].strip()
                or type(row.get("reviewed_at")) is not str):
            raise ValueError("independent reviewer attestation required")
        try:
            reviewed = datetime.fromisoformat(row["reviewed_at"].replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("invalid review timestamp") from exc
        if reviewed.tzinfo is None:
            raise ValueError("review timestamp needs a timezone")
        rid = row.get("record_id")
        if rid not in test or rid in judgments:
            raise ValueError("unknown or duplicate gold record")
        judgments[rid] = row
    if not database.is_absolute() or not database.is_file() or database.is_symlink():
        raise ValueError("existing absolute non-symlink database required")
    counts = Counter(total=len(test), verified=0, abstained=0, pending=0, correct=0,
                     answered=0, correct_answered=0, positive_tp=0, positive_fp=0, positive_fn=0)
    decision_safety = Counter(reference_abstentions=0, assessed_reference_abstentions=0,
                              correct_abstentions=0, false_acceptances=0)
    languages = {language: Counter(total=0, answered=0, correct=0) for language in ("cs", "en", "other", "unknown")}
    confidence_bins = {index: [] for index in range(10)}
    groups = {}
    language_group_counts = {language: {} for language in languages}
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as con:
        con.row_factory = sqlite3.Row
        con.execute("BEGIN")
        for rid, item in test.items():
            saved = con.execute("SELECT group_id,sample_json FROM examples WHERE record_id=?", (rid,)).fetchone()
            if saved is None or saved["group_id"] != item["group_id"]:
                raise ValueError("holdout record identity changed")
            sample = json.loads(saved["sample_json"])
            if manifest_task != task and (sample.get("role") != manifest_task
                    or manifest_task not in sample.get("task_types", [])):
                raise ValueError("stored decision role differs from manifest")
            if (_digest(sample["input"]) != _digest(item["sample"]["input"])
                    or sample["contract_version"] != item["sample"]["contract_version"]
                    or sample.get("allowed_options") != item["sample"].get("allowed_options")):
                raise ValueError("holdout input changed")
            judgment = judgments[rid]
            if judgment.get("group_id") != item["group_id"] or judgment.get("input_sha256") != _digest(sample["input"]):
                raise ValueError("gold input identity mismatch")
            inputs = TeacherQueueWorker._captured_input(task, sample)
            expected = _label(task, judgment["label"], inputs)
            group = groups.setdefault(item["group_id"], Counter())
            group["total"] += 1
            if task == "decision" and expected["abstain"]:
                group["negative"] += 1
            if task == "decision":
                decision_safety["reference_abstentions"] += int(expected["abstain"])
            language = judgment.get("language", "unknown")
            if language not in languages:
                raise ValueError("unsupported gold language")
            languages[language]["total"] += 1
            language_group = language_group_counts[language].setdefault(item["group_id"], Counter())
            language_group["total"] += 1
            if task == "decision" and expected["abstain"]:
                language_group["negative"] += 1
            queued = con.execute("SELECT status,proposal_json FROM teacher_queue WHERE record_id=? AND task=?",
                                 (rid, task)).fetchone()
            if queued is None or queued["status"] in {"queued", "running", "paused", "cancelled"}:
                counts["pending"] += 1
                continue
            proposal = json.loads(queued["proposal_json"]) if queued["proposal_json"] else None
            if (not isinstance(proposal, dict) or proposal.get("teacher") !=
                    {"model": teacher_model, "revision": teacher_revision} or proposal.get("example_id") != rid
                    or proposal.get("task") != task):
                raise ValueError("teacher identity mismatch")
            if _digest(proposal.get("input")) != _digest(inputs):
                raise ValueError("teacher input identity mismatch")
            if queued["status"] == "abstained":
                counts["abstained"] += 1
                continue
            if queued["status"] != "verified":
                raise ValueError("unknown teacher status")
            validation = validate_teacher_proposal(proposal, source_text=inputs.get("source") if task == "preprocessing" else None)
            if not validation.verified:
                raise ValueError("stored verified proposal fails current validator")
            predicted = _label(task, proposal["label"], inputs)
            counts["verified"] += 1
            abstain = task == "decision" and predicted["abstain"]
            if abstain:
                counts["abstained"] += 1
            else:
                counts["answered"] += 1
            if task == "decision" and expected["abstain"]:
                language_group["negative_assessed"] += 1
                language_group["negative_false_accepts"] += int(not abstain)
                group["negative_assessed"] += 1
                group["negative_false_accepts"] += int(not abstain)
                decision_safety["assessed_reference_abstentions"] += 1
                decision_safety["correct_abstentions"] += int(abstain)
                decision_safety["false_acceptances"] += int(not abstain)
            correct = _digest(expected) == _digest(predicted)
            language_group["correct"] += int(correct)
            language_group["answered"] += int(not abstain)
            group["correct"] += int(correct)
            counts["correct"] += int(correct)
            counts["correct_answered"] += int(correct and not abstain)
            languages[language]["answered"] += int(not abstain)
            languages[language]["correct"] += int(correct)
            confidence = proposal["confidence"]
            confidence_bins[min(9, int(confidence * 10))].append((confidence, correct))
            if task == "embedding":
                truth, guess = set(expected["positive_ids"]), set(predicted["positive_ids"])
                counts["positive_tp"] += len(truth & guess)
                counts["positive_fp"] += len(guess - truth)
                counts["positive_fn"] += len(truth - guess)
    calibration_sample_count = sum(len(values) for values in confidence_bins.values())
    expected_calibration_error = (
        sum(
            len(values) / calibration_sample_count
            * abs(
                sum(confidence for confidence, _correct in values) / len(values)
                - sum(correct for _confidence, correct in values) / len(values)
            )
            for values in confidence_bins.values()
            if values
        )
        if calibration_sample_count
        else None
    )
    language_evidence = {}
    if language_groups:
        for language, members in language_group_counts.items():
            values = list(members.values())
            language_evidence[language] = {
                "total": len(values),
                "all_correct": sum(g["correct"] == g["total"] for g in values),
                "negative_groups": sum(g["negative"] > 0 for g in values),
                "fully_assessed_negative_groups": sum(
                    g["negative"] > 0 and g["negative_assessed"] == g["negative"] for g in values),
                "fully_assessed_negative_groups_with_false_accept": sum(
                    g["negative"] > 0 and g["negative_assessed"] == g["negative"]
                    and g["negative_false_accepts"] > 0 for g in values),
            }
    return {**({"by_language_groups": language_evidence} if language_groups else {}),
            "schema": "teacher-holdout-evaluation-v2" if language_groups else "teacher-holdout-evaluation-v1", "task": task, "manifest_task_type": manifest_task,
            "teacher": {"model": teacher_model, "revision": teacher_revision},
            "manifest_sha256": manifest["sha256"], "gold_sha256": _digest(gold),
            "validator_version": TEACHER_VALIDATOR_VERSION,
            "gold_trust": "operator-attested-independent", "counts": dict(counts),
            "accuracy_all": counts["correct"] / counts["total"],
            "group_evaluation": {
                "total": len(groups),
                "all_correct": sum(g["correct"] == g["total"] for g in groups.values()),
                "negative_groups": sum(g["negative"] > 0 for g in groups.values()),
                "fully_assessed_negative_groups": sum(
                    g["negative"] > 0 and g["negative_assessed"] == g["negative"] for g in groups.values()),
                "negative_groups_with_false_accept": sum(
                    g["negative_false_accepts"] > 0 for g in groups.values()),
                "fully_assessed_negative_groups_with_false_accept": sum(
                    g["negative"] > 0 and g["negative_assessed"] == g["negative"]
                    and g["negative_false_accepts"] > 0 for g in groups.values()),
            },
            "by_language": {key: dict(value) for key, value in languages.items() if value["total"]},
            "confidence_bins": [{"lower": index / 10, "count": len(values),
                "mean_confidence": sum(v[0] for v in values) / len(values),
                "accuracy": sum(v[1] for v in values) / len(values)}
                for index, values in confidence_bins.items() if values],
            "calibration_sample_count": calibration_sample_count,
            "expected_calibration_error_verified": expected_calibration_error,
            "answer_coverage": counts["answered"] / counts["total"],
            "accuracy_answered": counts["correct_answered"] / counts["answered"] if counts["answered"] else None,
            "decision_safety": ({
                **dict(decision_safety),
                "abstention_recall": (decision_safety["correct_abstentions"] / decision_safety["reference_abstentions"]
                                      if decision_safety["reference_abstentions"] else None),
                "false_acceptance_rate_assessed": (
                    decision_safety["false_acceptances"] / decision_safety["assessed_reference_abstentions"]
                    if decision_safety["assessed_reference_abstentions"] else None),
            } if task == "decision" else None),
            "activation_eligible": False}


def evaluate_teacher_training_admission(database: Path, manifest: dict, gold: list[dict], *,
                                        teacher_model: str, teacher_revision: str, policy: dict) -> dict:
    """Assess explicit local training-review policy; never authorize training or activation.

    Evidence is recomputed from the sealed manifest and independently attested gold.
    The policy must pin the exact evidence and teacher. Synthetic evidence can only
    establish synthetic acceptance.
    """
    import math

    required = {"schema", "task", "manifest_task_type", "teacher", "manifest_sha256",
                "gold_sha256", "data_class", "min_groups", "min_accuracy",
                "min_answer_coverage", "min_negative_groups", "max_false_acceptance"}
    if type(policy) is not dict:
        raise ValueError("invalid teacher training policy")
    version = policy.get("schema")
    if version == "teacher-training-policy-v2":
        required.add("language_rules")
    elif version != "teacher-training-policy-v1":
        raise ValueError("invalid teacher training policy")
    if set(policy) != required:
        raise ValueError("invalid teacher training policy")
    if version == "teacher-training-policy-v1" and policy["data_class"] == "operator-reviewed-local":
        raise ValueError("real teacher data class requires teacher-training-policy-v2")
    if policy["data_class"] not in ("synthetic-fixture", "operator-reviewed-local"):
        raise ValueError("explicit teacher data class required")
    for key in ("min_groups", "min_negative_groups"):
        if type(policy[key]) is not int or policy[key] < (1 if key == "min_groups" else 0):
            raise ValueError("invalid teacher policy count")
    for key in ("min_accuracy", "min_answer_coverage", "max_false_acceptance"):
        value = policy[key]
        if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 1:
            raise ValueError("invalid teacher policy threshold")
    if version == "teacher-training-policy-v2":
        rules = policy["language_rules"]
        if type(rules) is not dict or set(rules) != {"cs", "en"}:
            raise ValueError("explicit cs and en teacher language rules required")
        for rule in rules.values():
            if type(rule) is not dict or set(rule) != {
                "min_groups", "min_group_accuracy", "min_answer_coverage",
                "min_negative_groups", "max_false_acceptance",
            }:
                raise ValueError("invalid teacher language rule")
            for key in ("min_groups", "min_negative_groups"):
                if type(rule[key]) is not int or rule[key] < (1 if key == "min_groups" else 0):
                    raise ValueError("invalid teacher language count")
            for key in ("min_group_accuracy", "min_answer_coverage", "max_false_acceptance"):
                value = rule[key]
                if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 1:
                    raise ValueError("invalid teacher language threshold")
            if policy["data_class"] == "operator-reviewed-local" and (
                rule["min_group_accuracy"] <= 0 or rule["min_answer_coverage"] <= 0
                or (policy["task"] == "decision" and (
                    rule["min_negative_groups"] < 1 or rule["max_false_acceptance"] >= 1))
            ):
                raise ValueError("real teacher language rules require meaningful coverage and safety")
            if policy["task"] != "decision" and rule["min_negative_groups"] != 0:
                raise ValueError("negative group policy only applies to decision")
    for row in manifest.get("examples", []):
        provenance = row.get("sample", {}).get("provenance")
        if not isinstance(provenance, dict) or not isinstance(provenance.get("source"), str) or not provenance["source"].strip():
            raise ValueError("teacher source provenance required")
        synthetic = (provenance.get("synthetic") is True
                     or provenance.get("simulated") is True
                     or provenance.get("evidence_class") == "synthetic-fixture"
                     or provenance["source"].strip().casefold().startswith("synthetic"))
        if synthetic != (policy["data_class"] == "synthetic-fixture"):
            raise ValueError("teacher data class differs from source provenance")
    if policy["data_class"] == "operator-reviewed-local":
        from local_ai_hub.pipeline_manifest_validation import require_forward_available
        require_forward_available(manifest)
    result = evaluate_teacher_holdout(database, manifest, gold, teacher_model=teacher_model,
                                      teacher_revision=teacher_revision,
                                      language_groups=version == "teacher-training-policy-v2")
    for key in ("task", "manifest_task_type", "teacher", "manifest_sha256", "gold_sha256"):
        if policy[key] != result[key]:
            raise ValueError("teacher policy evidence identity mismatch: " + key)
    reasons = []
    groups = result["group_evaluation"]
    if groups["total"] < policy["min_groups"]:
        reasons.append("insufficient_groups")
    if result["accuracy_all"] < policy["min_accuracy"]:
        reasons.append("accuracy_below_policy")
    if result["answer_coverage"] < policy["min_answer_coverage"]:
        reasons.append("coverage_below_policy")
    if result["task"] == "decision":
        assessed = groups["fully_assessed_negative_groups"]
        if assessed < max(1, policy["min_negative_groups"]):
            reasons.append("insufficient_negative_groups")
        if assessed and groups["fully_assessed_negative_groups_with_false_accept"] / assessed > policy["max_false_acceptance"]:
            reasons.append("false_acceptance_above_policy")
    elif policy["min_negative_groups"] != 0:
        raise ValueError("negative group policy only applies to decision")
    language_readiness = {}
    if version == "teacher-training-policy-v2":
        for language, rule in policy["language_rules"].items():
            evidence = result["by_language_groups"][language]
            total = evidence["total"]
            if total < rule["min_groups"]:
                reasons.append(language + "_insufficient_groups")
            if not total or evidence["all_correct"] / total < rule["min_group_accuracy"]:
                reasons.append(language + "_group_accuracy_below_policy")
            rows = result["by_language"].get(language, {"total": 0, "answered": 0})
            language_readiness[language] = {
                "missing_groups": max(0, rule["min_groups"] - total),
                "group_accuracy": evidence["all_correct"] / total if total else None,
                "answer_coverage": rows["answered"] / rows["total"] if rows["total"] else None,
                "missing_negative_groups": (max(0, max(1, rule["min_negative_groups"]) -
                    evidence["fully_assessed_negative_groups"]) if result["task"] == "decision" else None),
                "false_acceptance": (evidence["fully_assessed_negative_groups_with_false_accept"] /
                    evidence["fully_assessed_negative_groups"] if evidence["fully_assessed_negative_groups"] else None),
            }
            if not rows["total"] or rows["answered"] / rows["total"] < rule["min_answer_coverage"]:
                reasons.append(language + "_coverage_below_policy")
            if result["task"] == "decision":
                assessed = evidence["fully_assessed_negative_groups"]
                if assessed < max(1, rule["min_negative_groups"]):
                    reasons.append(language + "_insufficient_negative_groups")
                if assessed and evidence["fully_assessed_negative_groups_with_false_accept"] / assessed > rule["max_false_acceptance"]:
                    reasons.append(language + "_false_acceptance_above_policy")
    return {**({"language_readiness": language_readiness} if version == "teacher-training-policy-v2" else {}),
            "schema": "teacher-training-assessment-v2" if version == "teacher-training-policy-v2" else "teacher-training-assessment-v1",
            "data_class": policy["data_class"],
            "status": "review_required" if not reasons else "rejected", "reasons": reasons,
            "policy_sha256": _digest(policy), "evaluation": result, "training_authorized": False,
            "activation_eligible": False}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("database", "manifest", "gold"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--teacher-model", required=True)
    parser.add_argument("--teacher-revision", required=True)
    parser.add_argument("--qualification-policy", type=Path, help="Optional explicit training-review policy JSON")
    parser.add_argument("--confirm-local-evaluation", action="store_true", required=True)
    args = parser.parse_args(argv)
    try:
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
        gold = json.loads(args.gold.read_text(encoding="utf-8"))
        if args.qualification_policy:
            policy = json.loads(args.qualification_policy.read_text(encoding="utf-8"))
            result = evaluate_teacher_training_admission(args.database, manifest, gold, teacher_model=args.teacher_model,
                                                         teacher_revision=args.teacher_revision, policy=policy)
        else:
            result = evaluate_teacher_holdout(args.database, manifest, gold, teacher_model=args.teacher_model,
                                             teacher_revision=args.teacher_revision)
        print(json.dumps(result, sort_keys=True, allow_nan=False))
        return 0
    except (ValueError, KeyError, TypeError, OSError, sqlite3.Error) as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
