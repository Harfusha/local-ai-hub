"""Evaluate paired provider usage against a pinned, source-verified corpus.

Validation reads local Git objects and fixture files only. It makes no model
calls or network requests. Results schema 3 requires paired provider usage and
independently adjudicated findings, groups and outcomes.
"""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

_ID = re.compile(r"[A-Za-z0-9_.:/@-]{1,160}")
_HEX = re.compile(r"[a-f0-9]{64}")
_REVISION = re.compile(r"[a-f0-9]{40}|[a-f0-9]{64}")
_MAX_BYTES = 1024 * 1024
_CORPUS_PROTOCOL = {
    "pairing": "same_task_snapshot_model_and_settings",
    "raw_arm": "standard_git_diff_and_repository_tools",
    "compact_arm": "gci_summary_delta_semantics_dependency_review_targeted_details",
    "usage_source": "provider_reported_required",
    "adjudication": "independent_of_evaluated_model_outputs",
}
_RUN_FIELDS = {
    "identity",
    "input_tokens", "output_tokens", "cached_input_tokens", "calls", "retry_calls",
    "retry_input_tokens", "retry_output_tokens", "detail_followup_calls",
    "tool_schema_input_tokens_est", "elapsed_ms", "local_cpu_ms", "peak_memory_bytes",
    "finding_ids", "commit_groups", "commit_message_scores", "result_correct",
    "completed", "usage_source",
}


def _ids(value: Any) -> set[str]:
    if (not isinstance(value, list) or len(value) > 256
            or any(not isinstance(item, str) or not _ID.fullmatch(item) for item in value)
            or len(set(value)) != len(value)):
        raise ValueError("Invalid or duplicate adjudicated finding IDs")
    return set(value)


def _valid_path(value: Any) -> bool:
    return (isinstance(value, str) and bool(value) and "\x00" not in value
            and len(value.encode("utf-8", errors="surrogatepass")) <= 4096)


def _groups(value: Any, expected_paths: set[str]) -> list[list[str]]:
    if not isinstance(value, list) or not 1 <= len(value) <= 64:
        raise ValueError("Commit groups must be a bounded nonempty partition")
    groups = []
    seen = set()
    for group in value:
        if (not isinstance(group, list) or not group or len(group) > 256
                or any(not _valid_path(path) for path in group)
                or len(set(group)) != len(group) or seen.intersection(group)):
            raise ValueError("Commit groups must be a bounded nonoverlapping partition")
        seen.update(group)
        groups.append(group)
    if seen != expected_paths:
        raise ValueError("Commit groups must partition every changed path exactly once")
    return groups


def _group_pair_counts(predicted: list[list[str]], expected: list[list[str]]) -> tuple[int, int, int]:
    """Count matching co-grouped pairs without materializing quadratic pair sets."""
    expected_index = {path: index for index, group in enumerate(expected) for path in group}

    def pairs(size: int) -> int:
        return size * (size - 1) // 2

    true_positive = 0
    predicted_count = 0
    for group in predicted:
        overlaps = Counter(expected_index[path] for path in group)
        true_positive += sum(pairs(size) for size in overlaps.values())
        predicted_count += pairs(len(group))
    expected_count = sum(pairs(len(group)) for group in expected)
    return true_positive, predicted_count - true_positive, expected_count - true_positive


def _ratio(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def _read_json_file(path: Path, label: str) -> Any:
    with path.open("rb") as stream:
        raw = stream.read(_MAX_BYTES + 1)
    if len(raw) > _MAX_BYTES:
        raise ValueError(f"{label} file exceeds byte budget")
    return json.loads(raw)


def _run(value: Any, expected_findings: set[str], expected_paths: set[str]) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != _RUN_FIELDS:
        raise ValueError("Each run requires complete provider usage, resource and adjudication fields")
    if value["usage_source"] != "provider_reported" or type(value["completed"]) is not bool:
        raise ValueError("Provider-reported usage and explicit completion are required")
    if type(value["result_correct"]) is not bool:
        raise ValueError("An independently adjudicated result correctness value is required")
    numeric_limits = {
        "input_tokens": 100_000_000, "output_tokens": 100_000_000,
        "cached_input_tokens": 100_000_000, "calls": 100_000,
        "retry_calls": 100_000, "retry_input_tokens": 100_000_000,
        "retry_output_tokens": 100_000_000, "detail_followup_calls": 100_000,
        "tool_schema_input_tokens_est": 100_000_000, "elapsed_ms": 31_536_000_000,
        "local_cpu_ms": 31_536_000_000, "peak_memory_bytes": 1 << 50,
    }
    for key, maximum in numeric_limits.items():
        if type(value[key]) is not int or not 0 <= value[key] <= maximum:
            raise ValueError(f"Invalid {key}")
    if (not value["calls"] or value["cached_input_tokens"] > value["input_tokens"]
            or value["retry_calls"] + value["detail_followup_calls"] > value["calls"]
            or value["retry_input_tokens"] > value["input_tokens"]
            or value["retry_output_tokens"] > value["output_tokens"]
            or value["tool_schema_input_tokens_est"] > value["input_tokens"]):
        raise ValueError("Inconsistent provider usage or call counts")
    groups = _groups(value["commit_groups"], expected_paths)
    scores = value["commit_message_scores"]
    if (not isinstance(scores, list) or len(scores) != len(groups)
            or any(type(score) is not int or not 0 <= score <= 5 for score in scores)):
        raise ValueError("Every commit message requires an independently adjudicated 0–5 score")
    found = _ids(value["finding_ids"])
    return {
        **{key: value[key] for key in numeric_limits},
        "completed": value["completed"],
        "result_correct": value["result_correct"],
        "true_positive": len(found & expected_findings),
        "false_positive": len(found - expected_findings),
        "false_negative": len(expected_findings - found),
        "commit_groups": groups,
        "commit_message_scores": scores,
    }


def evaluate(document: Any) -> dict[str, Any]:
    if not isinstance(document, dict) or set(document) != {"schema", "cases"} or document["schema"] != 3:
        raise ValueError("Expected paired evaluation schema 3")
    cases = document["cases"]
    if not isinstance(cases, list) or not 1 <= len(cases) <= 128:
        raise ValueError("Provide 1–128 paired cases")
    seen = set()
    paired = []
    totals = {name: {key: 0 for key in (
        "input_tokens", "output_tokens", "cached_input_tokens", "calls", "retry_calls",
        "retry_input_tokens", "retry_output_tokens", "detail_followup_calls",
        "tool_schema_input_tokens_est", "elapsed_ms", "local_cpu_ms", "peak_memory_bytes",
        "true_positive", "false_positive", "false_negative", "completed_cases",
        "result_correct_cases", "grouping_true_positive", "grouping_false_positive",
        "grouping_false_negative", "commit_message_score_sum", "commit_message_count",
    )} for name in ("raw", "compact")}
    for case in cases:
        if not isinstance(case, dict) or set(case) != {
            "case_id", "task_digest", "revision", "provider_model", "provider_settings_digest",
            "expected_finding_ids",
            "expected_commit_groups", "raw", "compact",
        }:
            raise ValueError("Every paired case requires shared task, revision, model, settings and adjudication")
        case_id, task, revision, model, settings_digest = (
            case[k] for k in ("case_id", "task_digest", "revision", "provider_model", "provider_settings_digest")
        )
        if (not isinstance(case_id, str) or not _ID.fullmatch(case_id) or case_id in seen
                or not isinstance(task, str) or not _HEX.fullmatch(task)
                or not isinstance(revision, str) or not _REVISION.fullmatch(revision)
                or not isinstance(model, str) or not _ID.fullmatch(model)
                or not isinstance(settings_digest, str) or not _HEX.fullmatch(settings_digest)):
            raise ValueError("Invalid or duplicate evaluation identity")
        seen.add(case_id)
        expected_findings = _ids(case["expected_finding_ids"])
        raw_expected_groups = case["expected_commit_groups"]
        if (not isinstance(raw_expected_groups, list)
                or any(not isinstance(group, list) or any(not _valid_path(path) for path in group)
                       for group in raw_expected_groups)):
            raise ValueError("Expected commit groups must partition every changed path exactly once")
        expected_groups = _groups(raw_expected_groups, {
            path for group in raw_expected_groups if isinstance(group, list) for path in group
        })
        expected_paths = {path for group in expected_groups for path in group}
        identity = {key: case[key] for key in (
            "case_id", "task_digest", "revision", "provider_model", "provider_settings_digest"
        )}
        for arm in ("raw", "compact"):
            if not isinstance(case[arm], dict) or case[arm].get("identity") != identity:
                raise ValueError(f"{arm} run identity does not match the paired case")
        runs = {name: _run(case[name], expected_findings, expected_paths) for name in ("raw", "compact")}
        metrics = {}
        for name, run in runs.items():
            group_tp, group_fp, group_fn = _group_pair_counts(run["commit_groups"], expected_groups)
            metrics[name] = {
                "grouping_precision": _ratio(group_tp, group_tp + group_fp),
                "grouping_recall": _ratio(group_tp, group_tp + group_fn),
                "commit_message_mean": _ratio(sum(run["commit_message_scores"]), len(run["commit_message_scores"])),
            }
            total = totals[name]
            for key in total:
                if key == "peak_memory_bytes":
                    total[key] = max(total[key], run[key])
                elif key == "completed_cases":
                    total[key] += int(run["completed"])
                elif key == "result_correct_cases":
                    total[key] += int(run["result_correct"])
                elif key in {"grouping_true_positive", "grouping_false_positive", "grouping_false_negative"}:
                    total[key] += {"grouping_true_positive": group_tp,
                                   "grouping_false_positive": group_fp,
                                   "grouping_false_negative": group_fn}[key]
                elif key == "commit_message_score_sum":
                    total[key] += sum(run["commit_message_scores"])
                elif key == "commit_message_count":
                    total[key] += len(run["commit_message_scores"])
                else:
                    total[key] += run[key]
        paired.append({
            "case_id": case_id, "provider_model": model,
            "provider_settings_digest": settings_digest,
            "input_token_difference": runs["raw"]["input_tokens"] - runs["compact"]["input_tokens"],
            "output_token_difference": runs["raw"]["output_tokens"] - runs["compact"]["output_tokens"],
            "uncached_input_token_difference": (
                runs["raw"]["input_tokens"] - runs["raw"]["cached_input_tokens"]
                - runs["compact"]["input_tokens"] + runs["compact"]["cached_input_tokens"]
            ),
            "retry_input_token_difference": runs["raw"]["retry_input_tokens"] - runs["compact"]["retry_input_tokens"],
            "retry_output_token_difference": runs["raw"]["retry_output_tokens"] - runs["compact"]["retry_output_tokens"],
            "compact_additional_missed_findings": runs["compact"]["false_negative"] - runs["raw"]["false_negative"],
            "raw_grouping_precision": metrics["raw"]["grouping_precision"],
            "raw_grouping_recall": metrics["raw"]["grouping_recall"],
            "compact_grouping_precision": metrics["compact"]["grouping_precision"],
            "compact_grouping_recall": metrics["compact"]["grouping_recall"],
            "raw_commit_message_mean": metrics["raw"]["commit_message_mean"],
            "compact_commit_message_mean": metrics["compact"]["commit_message_mean"],
            "raw_result_correct": runs["raw"]["result_correct"],
            "compact_result_correct": runs["compact"]["result_correct"],
            "raw_completed": runs["raw"]["completed"], "compact_completed": runs["compact"]["completed"],
        })
    scores = {}
    for name, total in totals.items():
        tp, fp, fn = (total[k] for k in ("true_positive", "false_positive", "false_negative"))
        group_tp, group_fp, group_fn = (total[k] for k in (
            "grouping_true_positive", "grouping_false_positive", "grouping_false_negative",
        ))
        message_count = total["commit_message_count"]
        scores[name] = {
            **total,
            "precision": _ratio(tp, tp + fp), "recall": _ratio(tp, tp + fn),
            "grouping_precision": _ratio(group_tp, group_tp + group_fp),
            "grouping_recall": _ratio(group_tp, group_tp + group_fn),
            "commit_message_mean": _ratio(total["commit_message_score_sum"], message_count),
            "completion_rate": _ratio(total["completed_cases"], len(cases)),
            "result_correct_rate": _ratio(total["result_correct_cases"], len(cases)),
            "average_elapsed_ms": _ratio(total["elapsed_ms"], len(cases)),
            "average_local_cpu_ms": _ratio(total["local_cpu_ms"], len(cases)),
        }
    raw, compact = scores["raw"], scores["compact"]
    return {
        "case_count": len(cases), "aggregate": scores, "pairs": paired,
        "input_token_difference": raw["input_tokens"] - compact["input_tokens"],
        "output_token_difference": raw["output_tokens"] - compact["output_tokens"],
        "uncached_input_token_difference": (
            raw["input_tokens"] - raw["cached_input_tokens"]
            - compact["input_tokens"] + compact["cached_input_tokens"]
        ),
        "all_pairs_completed": all(p["raw_completed"] and p["compact_completed"] for p in paired),
        "compact_no_additional_missed_findings_per_case": all(
            p["compact_additional_missed_findings"] <= 0 for p in paired
        ),
        "usage_provenance": "caller_supplied_provider_reported_counters_not_independently_authenticated",
        "adjudication_provenance": "caller_supplied_scores_and_ground_truth_not_independently_authenticated",
        "limitations": "No billing or statistical significance claim. Provider totals must include every request, schema, retry and detail follow-up; tool-schema tokens are a separate estimate within input totals. Findings, commit groups, message scores and result correctness require independent adjudication; this evaluator cannot verify it.",
    }


def _task_digest(task: str, paths: list[str]) -> str:
    payload = json.dumps({"task": task, "changed_paths": paths}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _corpus_path(value: Any) -> bool:
    return (_valid_path(value) and not value.startswith(("/", "\\"))
            and "\\" not in value and all(part not in {"", ".", ".."} for part in value.split("/")))


def validate_corpus(document: Any) -> dict[str, Any]:
    """Validate a pinned corpus without claiming that provider runs exist."""
    if (not isinstance(document, dict) or set(document) != {"schema", "repository", "protocol", "cases"}
            or type(document["schema"]) is not int or document["schema"] != 1
            or not isinstance(document["repository"], str)
            or not _ID.fullmatch(document["repository"]) or document["protocol"] != _CORPUS_PROTOCOL):
        raise ValueError("Expected pinned evaluation corpus schema 1 and the required paired protocol")
    cases = document["cases"]
    if not isinstance(cases, list) or not 1 <= len(cases) <= 128:
        raise ValueError("Provide 1–128 pinned corpus cases")
    seen = set()
    for case in cases:
        fields = {"case_id", "task", "task_digest", "revision", "cost_scenario", "changed_paths",
                  "expected_finding_ids", "expected_commit_groups", "findings", "source", "adjudication"}
        if not isinstance(case, dict) or set(case) != fields:
            raise ValueError("Every corpus case requires exact source, task, gold and adjudication fields")
        case_id, task, revision = case["case_id"], case["task"], case["revision"]
        if (not isinstance(case_id, str) or not _ID.fullmatch(case_id) or case_id in seen
                or not isinstance(task, str) or not task.strip() or len(task.encode("utf-8")) > 16_384
                or not isinstance(revision, str) or not _REVISION.fullmatch(revision)):
            raise ValueError("Invalid or duplicate corpus case identity")
        seen.add(case_id)
        paths = case["changed_paths"]
        if (not isinstance(paths, list) or not paths or len(paths) > 256
                or any(not _corpus_path(path) for path in paths) or len(set(paths)) != len(paths)):
            raise ValueError("Corpus changed paths must be unique, safe relative Git paths")
        if case["task_digest"] != _task_digest(task, sorted(paths)):
            raise ValueError("Corpus task digest does not match its pinned task and changed paths")
        if not isinstance(case["cost_scenario"], str) or case["cost_scenario"] not in {
            "ordinary", "small_change_may_cost_more",
        }:
            raise ValueError("Invalid corpus cost scenario")
        expected = _ids(case["expected_finding_ids"])
        _groups(case["expected_commit_groups"], set(paths))
        findings = case["findings"]
        if (not isinstance(findings, list) or len(findings) != len(expected)
                or any(not isinstance(item, dict) or set(item) != {"id", "severity", "summary", "evidence"}
                       or not isinstance(item["id"], str) or not _ID.fullmatch(item["id"])
                       or not isinstance(item["severity"], str)
                       or item["severity"] not in {"low", "moderate", "high", "critical"}
                       or not isinstance(item["summary"], str) or not item["summary"].strip()
                       or not isinstance(item["evidence"], list) or not item["evidence"]
                       for item in findings)
                or {item["id"] for item in findings} != expected):
            raise ValueError("Corpus finding records must exactly match independently adjudicated finding IDs")
        source = case["source"]
        if (not isinstance(source, dict) or not isinstance(source.get("kind"), str)
                or source["kind"] not in {"synthetic_fixture", "historical_git"}):
            raise ValueError("Corpus source must be a synthetic fixture or historical Git range")
        if source["kind"] == "synthetic_fixture":
            if set(source) != {"kind", "files"} or not isinstance(source["files"], list) or len(source["files"]) != len(paths):
                raise ValueError("Synthetic source files must cover every changed path")
            files = {}
            for file in source["files"]:
                if (not isinstance(file, dict) or set(file) != {"path", "fixture", "sha256"}
                        or file["path"] not in paths or not _corpus_path(file["fixture"])
                        or not isinstance(file["sha256"], str) or not _HEX.fullmatch(file["sha256"])
                        or file["path"] in files):
                    raise ValueError("Invalid or duplicate synthetic fixture mapping")
                files[file["path"]] = file
            if set(files) != set(paths):
                raise ValueError("Synthetic fixtures must cover every changed path exactly once")
            synthetic_revision = hashlib.sha256(json.dumps(
                sorted((path, item["sha256"]) for path, item in files.items()),
                separators=(",", ":"), ensure_ascii=False,
            ).encode("utf-8")).hexdigest()
            if revision != synthetic_revision:
                raise ValueError("Synthetic corpus revision must be the content digest")
        elif (set(source) != {"kind", "base", "head"}
              or not all(isinstance(source[key], str) and _REVISION.fullmatch(source[key])
                         for key in ("base", "head"))
              or revision != source["head"]):
            raise ValueError("Historical corpus revision must equal its pinned Git head")
        adjudication = case["adjudication"]
        if (not isinstance(adjudication, dict)
                or set(adjudication) != {"method", "independent_of_model_outputs", "rationale", "evidence_refs"}
                or not isinstance(adjudication["method"], str) or not adjudication["method"].strip()
                or adjudication["independent_of_model_outputs"] is not True
                or not isinstance(adjudication["rationale"], str) or not adjudication["rationale"].strip()):
            raise ValueError("Corpus gold labels require explicit independent adjudication")
        if not isinstance(adjudication["evidence_refs"], list):
            raise ValueError("Corpus adjudication requires source evidence references")
        refs = list(adjudication["evidence_refs"])
        for finding in findings:
            refs.extend(finding["evidence"])
        if not refs:
            raise ValueError("Every corpus case requires pinned source evidence")
        for ref in refs:
            evidence_revisions = (revision, source["base"]) if source["kind"] == "historical_git" else (revision,)
            if (not isinstance(ref, dict) or set(ref) != {"path", "revision", "start_line", "end_line", "snippet", "basis"}
                    or ref["path"] not in paths or ref["revision"] not in evidence_revisions
                    or type(ref["start_line"]) is not int or type(ref["end_line"]) is not int
                    or not 1 <= ref["start_line"] <= ref["end_line"] <= 1_000_000
                    or not isinstance(ref["snippet"], str) or not ref["snippet"].strip()
                    or not isinstance(ref["basis"], str) or not ref["basis"].strip()):
                raise ValueError("Invalid or unpinned corpus source evidence")
    return document


def _git_read(command: list[str], *, cwd: Path, capture_output: bool, check: bool) -> subprocess.CompletedProcess[bytes]:
    # Ignore inherited Git routing variables when verifying a pinned checkout.
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    try:
        return subprocess.run(command, cwd=cwd, env=env, capture_output=capture_output, check=check, timeout=30)
    except subprocess.TimeoutExpired as exc:
        raise ValueError("Pinned historical Git source verification timed out") from exc


def _require_git_root(root: Path) -> None:
    result = _git_read(["git", "rev-parse", "--show-toplevel"], cwd=root, capture_output=True, check=False)
    if result.returncode or Path(os.fsdecode(result.stdout).rstrip("\r\n")).resolve() != root:
        raise ValueError("Historical repository root must identify the exact Git checkout")


def validate_corpus_sources(document: Any, repository_root: Path) -> None:
    """Verify all pinned fixture bytes and historical changed-path inventories locally."""
    corpus = validate_corpus(document)
    root = repository_root.resolve(strict=True)
    for case in corpus["cases"]:
        source = case["source"]
        if source["kind"] == "synthetic_fixture":
            contents = {}
            for item in source["files"]:
                path = (root / item["fixture"]).resolve(strict=True)
                if not path.is_relative_to(root) or not path.is_file():
                    raise ValueError("Synthetic fixture escapes repository root or is not a file")
                data = path.read_bytes()
                if hashlib.sha256(data).hexdigest() != item["sha256"]:
                    raise ValueError("Synthetic fixture content digest changed")
                contents[item["path"]] = data.decode("utf-8")
            actual_revision = hashlib.sha256(json.dumps(
                sorted((item["path"], item["sha256"]) for item in source["files"]),
                separators=(",", ":"), ensure_ascii=False,
            ).encode("utf-8")).hexdigest()
            if actual_revision != case["revision"]:
                raise ValueError("Synthetic fixture revision changed")
        else:
            _require_git_root(root)
            command = ["git", "diff", "--no-ext-diff", "--no-textconv", "--no-renames",
                       "--name-only", "-z", source["base"], source["head"], "--"]
            result = _git_read(command, cwd=root, capture_output=True, check=False)
            if result.returncode:
                raise ValueError("Pinned historical Git range is unavailable in this repository")
            actual_paths = sorted(path.decode("utf-8") for path in result.stdout.split(b"\0") if path)
            if actual_paths != sorted(case["changed_paths"]):
                raise ValueError("Historical Git path inventory does not match the pinned corpus")
            deleted_result = _git_read(
                ["git", "diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--diff-filter=D",
                 "--name-only", "-z", source["base"], source["head"], "--"],
                cwd=root, capture_output=True, check=False,
            )
            if deleted_result.returncode:
                raise ValueError("Pinned historical deletion inventory is unavailable")
            deleted = {path.decode("utf-8") for path in deleted_result.stdout.split(b"\0") if path}
            contents = {}
            for path in case["changed_paths"]:
                evidence_revision = source["base"] if path in deleted else source["head"]
                show = _git_read(["git", "show", f"{evidence_revision}:{path}"], cwd=root,
                                      capture_output=True, check=False)
                if show.returncode:
                    raise ValueError("Pinned historical evidence blob is unavailable")
                contents[path] = show.stdout.decode("utf-8", errors="replace")
        refs = list(case["adjudication"]["evidence_refs"])
        for finding in case["findings"]:
            refs.extend(finding["evidence"])
        for ref in refs:
            expected_revision = (source["base"] if source["kind"] == "historical_git" and ref["path"] in deleted
                                 else case["revision"])
            if ref["revision"] != expected_revision:
                raise ValueError("Corpus evidence revision does not match the changed path")
            lines = contents[ref["path"]].splitlines()
            if ref["end_line"] > len(lines) or ref["snippet"] not in "\n".join(
                    lines[ref["start_line"] - 1:ref["end_line"]]):
                raise ValueError("Pinned corpus evidence does not match its source lines")


def evaluate_with_corpus(corpus_document: Any, results_document: Any, *, repository_root: Path) -> dict[str, Any]:
    corpus = validate_corpus(corpus_document)
    results = evaluate(results_document)
    pinned = {case["case_id"]: case for case in corpus["cases"]}
    if set(pinned) != {case["case_id"] for case in results_document["cases"]}:
        raise ValueError("Evaluation cases do not match pinned corpus")
    for result in results_document["cases"]:
        case = pinned[result["case_id"]]
        if any(result[key] != case[corpus_key] for key, corpus_key in (
            ("task_digest", "task_digest"), ("revision", "revision"),
            ("expected_finding_ids", "expected_finding_ids"),
            ("expected_commit_groups", "expected_commit_groups"),
        )):
            raise ValueError("Evaluation does not match pinned corpus identity or gold labels")
    validate_corpus_sources(corpus, repository_root)
    report = results
    report["corpus_sha256"] = hashlib.sha256(json.dumps(
        corpus, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    ).encode("utf-8")).hexdigest()
    report["corpus_provenance"] = "pinned_source_digest_and_independent_adjudication_declarations_not_provider_evidence"
    return report


def evaluate_billing(results: dict[str, Any], billing: Any) -> dict[str, Any]:
    """Compare explicit provider charge totals for the exact evaluated arms."""
    evaluate(results)
    if not isinstance(billing, dict) or set(billing) != {"schema", "charges"} or billing["schema"] != 1:
        raise ValueError("Expected billing schema 1")
    charges = billing["charges"]
    if not isinstance(charges, list) or len(charges) != 2 * len(results["cases"]):
        raise ValueError("Billing must cover every paired arm")
    cases = {case["case_id"]: case for case in results["cases"]}
    seen = set()
    totals = {"raw": 0, "compact": 0}
    currency = None
    for charge in charges:
        if not isinstance(charge, dict) or set(charge) != {
            "identity", "arm", "currency", "amount_microunits", "calls", "source"
        }:
            raise ValueError("Invalid billing charge")
        identity = charge["identity"]
        if not isinstance(identity, dict) or not isinstance(identity.get("case_id"), str):
            raise ValueError("Invalid billing identity")
        case = cases.get(identity["case_id"])
        arm = charge["arm"]
        if case is None or arm not in ("raw", "compact") or identity != case[arm]["identity"]:
            raise ValueError("Billing identity does not match evaluated arm")
        key = (identity["case_id"], arm)
        if key in seen:
            raise ValueError("Duplicate billing arm")
        seen.add(key)
        if (type(charge["calls"]) is not int or charge["calls"] != case[arm]["calls"]
                or type(charge["amount_microunits"]) is not int
                or not 0 <= charge["amount_microunits"] <= 10**15
                or not isinstance(charge["currency"], str)
                or not re.fullmatch(r"[A-Z]{3}", charge["currency"])
                or charge["source"] != "provider_reported"):
            raise ValueError("Invalid or incomplete provider charge")
        currency = currency or charge["currency"]
        if charge["currency"] != currency:
            raise ValueError("Billing currencies differ")
        totals[arm] += charge["amount_microunits"]
    amounts = {(charge["identity"]["case_id"], charge["arm"]): charge["amount_microunits"]
               for charge in charges}
    pairs = [{"case_id": case_id, "raw_microunits": amounts[case_id, "raw"],
              "compact_microunits": amounts[case_id, "compact"],
              "raw_minus_compact_microunits": amounts[case_id, "raw"] - amounts[case_id, "compact"]}
             for case_id in cases]
    return {"currency": currency, "amount_microunits": totals, "pairs": pairs,
            "raw_minus_compact_microunits": totals["raw"] - totals["compact"],
            "provenance": "caller_supplied_provider_charges_not_independently_authenticated"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path)
    parser.add_argument("--corpus", type=Path, required=True)
    parser.add_argument("--billing", type=Path, help="Optional paired provider-reported charge totals")
    parser.add_argument("--repository-root", type=Path, default=Path(__file__).parents[1])
    args = parser.parse_args()
    try:
        results = _read_json_file(args.results, "Evaluation")
        corpus = validate_corpus(_read_json_file(args.corpus, "Corpus"))
        report = evaluate_with_corpus(corpus, results, repository_root=args.repository_root)
        if args.billing:
            report["billing"] = evaluate_billing(results, _read_json_file(args.billing, "Billing"))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
