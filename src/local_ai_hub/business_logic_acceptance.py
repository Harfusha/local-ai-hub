"""Bind blind business-logic review and scoring to a specific candidate."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
import sys
from typing import Any

from .business_logic_evaluation import score_business_logic_cases
from .reviewer_signatures import authenticate_reviewer_signature


def digest(value: Any) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _signature_payload(domain: str, values: dict[str, Any]) -> bytes:
    payload = {"domain": domain, "schema": 1, **values}
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def review_signature_payloads(candidate: dict[str, Any], gold: dict[str, Any],
                              mapping: dict[str, Any]) -> dict[str, str]:
    """Return canonical bytes to sign; private reviewer keys stay external."""
    packet = blind_packet(candidate)
    if not isinstance(gold, dict) or not isinstance(mapping, dict):
        raise ValueError("review envelopes required")
    if gold.get("packet_sha256") != digest(packet):
        raise ValueError("gold source packet mismatch")
    if mapping.get("candidate_sha256") != digest(candidate) or mapping.get("gold_sha256") != digest(gold):
        raise ValueError("mapping candidate or gold mismatch")
    gold_reviewer = _text(gold.get("reviewer_id"))
    mapping_reviewer = _text(mapping.get("reviewer_id"))
    if gold_reviewer.strip().casefold() == mapping_reviewer.strip().casefold():
        raise ValueError("label and mapping reviewers must be distinct")
    gold_payload = _signature_payload("local-ai-hub.business-logic-gold-review.v1", {
        "candidate_sha256": digest(candidate), "packet_sha256": digest(packet),
        "gold_sha256": digest(gold), "reviewer_id": gold_reviewer, "blind_reviewed": True,
    })
    mapping_payload = _signature_payload("local-ai-hub.business-logic-mapping-review.v1", {
        "candidate_sha256": digest(candidate), "gold_sha256": digest(gold),
        "mapping_sha256": digest(mapping), "reviewer_id": mapping_reviewer, "blind_reviewed": True,
    })
    return {"gold": gold_payload.decode("utf-8"), "mapping": mapping_payload.decode("utf-8")}


def _text(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("nonempty text required")
    return value


def _cases(value: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(value, list) or not value:
        raise ValueError("nonempty cases required")
    result = {}
    for case in value:
        if not isinstance(case, dict):
            raise ValueError("invalid case")
        key = _text(case.get("case_id"))
        if key in result:
            raise ValueError("duplicate case ID")
        result[key] = case
    return result


def _claims(value: Any) -> dict[str, str]:
    if not isinstance(value, list):
        raise ValueError("claim list required")
    result = {}
    for claim in value:
        if not isinstance(claim, dict):
            raise ValueError("invalid claim")
        key, statement = _text(claim.get("id")), _text(claim.get("statement"))
        if key in result:
            raise ValueError("duplicate claim ID")
        result[key] = statement
    return result


def collect_sources(bundle: dict[str, Any], root: Path) -> dict[str, Any]:
    """Read explicitly selected review files, preserving their original bytes."""
    if not root.is_absolute() or not root.is_dir() or not isinstance(bundle, dict):
        raise ValueError("absolute source root and draft bundle required")
    root = root.resolve()
    collected = []
    total_bytes = 0
    for entry in _cases(bundle.get("drafts")).values():
        paths = entry.get("source_paths")
        if not isinstance(paths, list) or not paths or "source_files" in entry:
            raise ValueError("explicit source paths required")
        files = {}
        for path in paths:
            if (not isinstance(path, str) or not path or "\\" in path or ":" in path
                    or any(ord(char) < 32 for char in path)
                    or any(part in ("", ".", "..") for part in path.split("/"))):
                raise ValueError("invalid source file")
            if path in files:
                raise ValueError("duplicate source file")
            from .source_slice import read_source_document

            result = read_source_document(str(root), path)
            if result.get("success") is not True:
                if "exceeds" in str(result.get("error")):
                    raise ValueError("source bundle exceeds size limit")
                raise ValueError("source file outside root or unavailable")
            if result["relative_path"] != path:
                raise ValueError("source file must use its canonical path")
            data = result["_content"].encode("utf-8")
            total_bytes += len(data)
            if len(data) > 2 * 1024 * 1024 or total_bytes > 16 * 1024 * 1024:
                raise ValueError("source bundle exceeds size limit")
            files[path] = data.decode("utf-8")
        collected.append({**entry, "source_files": files})
    return {**bundle, "drafts": collected}


def _prediction_scope(value: dict[str, Any]) -> str:
    scope = value.get("prediction_scope", "end_to_end")
    if not isinstance(scope, str) or scope not in {"end_to_end", "model_synthesis"}:
        raise ValueError("invalid prediction scope")
    return scope


def blind_packet(candidate: dict[str, Any]) -> dict[str, Any]:
    """Expose source cases to labelers without model predictions."""
    if not isinstance(candidate, dict) or not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", _text(candidate.get("revision"))):
        raise ValueError("candidate revision must be a Git or source digest")
    model_only = _prediction_scope(candidate) == "model_synthesis"
    cases = _cases(candidate.get("cases"))
    packet = []
    seen_sources = set()
    for key, case in cases.items():
        source, language = _text(case.get("source")), _text(case.get("language"))
        source_id = (language, digest(source))
        if source_id in seen_sources:
            raise ValueError("duplicate source case")
        seen_sources.add(source_id)
        _claims(case.get("predictions"))
        if model_only:
            for claim in case["predictions"]:
                kind, details, refs = claim.get("kind"), claim.get("details"), claim.get("evidence_ids")
                if (claim.get("origin") != "model_synthesis_draft"
                        or not isinstance(refs, list) or not refs
                        or any(not isinstance(ref, str) or not ref for ref in refs)
                        or len(set(refs)) != len(refs)
                        or kind not in ("summary", "rules", "processes", "entities", "relationships")
                        or (kind == "summary" and details is not None)
                        or (kind != "summary" and (not isinstance(details, dict) or "source_candidate" in details))):
                    raise ValueError("model synthesis prediction provenance required")
        packet.append({"case_id": key, "language": language, "source": source, "source_sha256": source_id[1]})
    return {"schema": 1, "cases": packet}


def extract_candidate(value: dict[str, Any]) -> dict[str, Any]:
    """Prepare review cases from source-refreshed business drafts."""
    if not isinstance(value, dict):
        raise ValueError("draft bundle required")
    model_only = _prediction_scope(value) == "model_synthesis"
    drafts = _cases(value.get("drafts"))
    cases = []
    for key, entry in drafts.items():
        draft = entry.get("business_logic")
        if not isinstance(draft, dict) or draft.get("epistemic_class") != "llm_draft":
            raise ValueError("business draft required")
        generated_claims_allowed = True
        if model_only:
            status, method = draft.get("status"), draft.get("generation_method")
            if (status not in ("generated_draft", "partial_evidence", "evidence_only",
                               "source_candidates", "no_source_evidence", "stale_evidence")
                    or method not in (None, "project_page_synthesis", "source_candidates")):
                raise ValueError("completed canonical business draft provenance required")
            generated_claims_allowed = status in ("generated_draft", "partial_evidence") and method != "source_candidates"
        # The review scope must be supplied independently of the model's citations.
        # Otherwise omitted source rules disappear from the recall denominator.
        source_files = entry.get("source_files")
        if not isinstance(source_files, dict) or not source_files:
            raise ValueError("independently scoped source files required")
        file_digests = {}
        for path, content in source_files.items():
            if (not isinstance(path, str) or not path or "\\" in path or ":" in path
                    or any(ord(char) < 32 for char in path)
                    or any(part in ("", ".", "..") for part in path.split("/"))
                    or not isinstance(content, str)):
                raise ValueError("invalid source file")
            file_digests[path] = hashlib.sha256(content.encode("utf-8")).hexdigest()
        evidence = draft.get("evidence")
        if not isinstance(evidence, list):
            raise ValueError("source evidence required")
        sources = {}
        for item in evidence:
            if not isinstance(item, dict) or item.get("freshness") != "matching_source":
                raise ValueError("current source evidence required")
            eid, source = _text(item.get("id")), item.get("source")
            if eid in sources or not isinstance(source, dict):
                raise ValueError("invalid source evidence")
            if not re.fullmatch(r"[a-f0-9]{64}", _text(source.get("content_digest"))):
                raise ValueError("source content digest required")
            path, quote = _text(source.get("path")), _text(source.get("quote"))
            start, end = source.get("start_line"), source.get("end_line")
            if file_digests.get(path) != source["content_digest"]:
                raise ValueError("source file digest mismatch")
            lines = source_files[path].splitlines()
            if (type(start) is not int or type(end) is not int or not 1 <= start <= end <= len(lines)
                    or "\n".join(quote.splitlines()) not in "\n".join(lines[start - 1:end])):
                raise ValueError("source quote does not match scoped lines")
            sources[eid] = {"path": path, "quote": quote,
                            "content_digest": source["content_digest"],
                            "start_line": start, "end_line": end, "flow": item.get("flow")}
        predictions = {}
        occurrences: dict[str, int] = {}

        def add(kind: str, statement: Any, refs: Any, details: Any = None, *, include: bool = True) -> None:
            statement = _text(statement)
            if (not isinstance(refs, list) or not refs or any(not isinstance(ref, str) or ref not in sources for ref in refs)):
                raise ValueError("claim must reference current evidence")
            if not include:
                return
            claim = {"kind": kind, "statement": statement, "evidence_ids": refs, "details": details}
            identity = digest(claim)
            occurrence = occurrences.get(identity, 0)
            occurrences[identity] = occurrence + 1
            if occurrence:
                # Preserve repeated output so duplicate predictions cannot disappear
                # from the precision denominator during review.
                identity = digest({"claim": claim, "occurrence": occurrence})
            predictions[identity] = {"id": identity, **claim,
                                     **({"origin": "model_synthesis_draft"} if model_only else {})}

        if draft.get("summary"):
            if model_only and not generated_claims_allowed:
                raise ValueError("model synthesis summary provenance unavailable")
            add("summary", draft["summary"], draft.get("summary_evidence_ids"))
        reviewed_flows: set[str] = set()
        for group in ("rules", "processes", "entities", "relationships"):
            items = draft.get(group, [])
            if not isinstance(items, list):
                raise ValueError("invalid claim group")
            for item in items:
                if not isinstance(item, dict):
                    raise ValueError("invalid claim")
                details = {k: v for k, v in item.items() if k not in ("statement", "evidence_ids")}
                source_candidate = item.get("source_candidate") is True
                if model_only and (("source_candidate" in item and not source_candidate)
                                   or (not source_candidate and not generated_claims_allowed)):
                    raise ValueError("model synthesis claim provenance unavailable")
                add(group, item.get("statement"), item.get("evidence_ids"), details,
                    include=not model_only or not source_candidate)
                if group != "processes":
                    continue
                for evidence_id in item["evidence_ids"]:
                    flow = sources[evidence_id]["flow"]
                    if flow is None or evidence_id in reviewed_flows:
                        continue
                    if (not isinstance(flow, dict) or not isinstance(flow.get("steps"), list)
                            or not isinstance(flow.get("transitions"), list)
                            or not 1 <= len(flow["steps"]) <= 64 or len(flow["transitions"]) > 128):
                        raise ValueError("invalid process flow")
                    steps = {}
                    for step in flow["steps"]:
                        if not isinstance(step, dict):
                            raise ValueError("invalid process flow step")
                        step_id, title = _text(step.get("id")), _text(step.get("title"))
                        if step_id in steps:
                            raise ValueError("duplicate process flow step")
                        steps[step_id] = title
                        add("process_step", title, [evidence_id], {"step": step}, include=not model_only)
                    flow_entry = flow.get("entry")
                    if not isinstance(flow_entry, str) or flow_entry not in steps:
                        raise ValueError("invalid process flow entry")
                    add("process_entry", steps[flow_entry], [evidence_id], {"entry": flow_entry}, include=not model_only)
                    for edge in flow["transitions"]:
                        if (not isinstance(edge, dict) or not isinstance(edge.get("from"), str)
                                or not isinstance(edge.get("to"), str) or edge["from"] not in steps
                                or edge["to"] not in steps or not isinstance(edge.get("condition", ""), str)):
                            raise ValueError("invalid process flow transition")
                        condition = edge.get("condition", "")
                        statement = f'{steps[edge["from"]]} → {steps[edge["to"]]}'
                        if condition:
                            statement += f" — {condition}"
                        add("process_transition", statement, [evidence_id], edge, include=not model_only)
                    reviewed_flows.add(evidence_id)
        source_packet = "\n\n".join(
            f"--- {path} (sha256 {file_digests[path]}, {len(content)} characters) ---\n{content}"
            for path, content in sorted(source_files.items())
        )
        cases.append({"case_id": key, "language": _text(entry.get("language")),
                      "source": source_packet, "source_sha256": file_digests,
                      "predictions": list(predictions.values()), "coverage": draft.get("coverage", {})})
    candidate = {"revision": value.get("revision"), "cases": cases,
                 **({"prediction_scope": "model_synthesis"} if model_only else {})}
    blind_packet(candidate)
    return candidate


def verify_candidate_sources(candidate: dict[str, Any], root: Path) -> bool:
    """Verify the reviewed source packet against the current checkout."""
    cases = _cases(candidate.get("cases"))
    manifest = {}
    drafts = []
    for key, case in cases.items():
        hashes = case.get("source_sha256")
        if not isinstance(hashes, dict) or not hashes or any(
            not isinstance(path, str) or not isinstance(value, str)
            or not re.fullmatch(r"[a-f0-9]{64}", value) for path, value in hashes.items()
        ):
            raise ValueError("candidate source manifest required")
        manifest[key] = hashes
        drafts.append({"case_id": key, "source_paths": list(hashes)})
    collected = collect_sources({"drafts": drafts}, root)
    for entry in collected["drafts"]:
        key, files = entry["case_id"], entry["source_files"]
        hashes = {path: hashlib.sha256(content.encode("utf-8")).hexdigest()
                  for path, content in files.items()}
        if hashes != manifest[key]:
            raise ValueError("current source digest mismatch")
        packet = "\n\n".join(
            f"--- {path} (sha256 {hashes[path]}, {len(content)} characters) ---\n{content}"
            for path, content in sorted(files.items())
        )
        if packet != cases[key].get("source"):
            raise ValueError("current source packet mismatch")
    revision = candidate.get("revision")
    if isinstance(revision, str) and len(revision) == 64:
        if revision != digest({"cases": manifest}):
            raise ValueError("source manifest revision mismatch")
    elif isinstance(revision, str) and len(revision) == 40:
        try:
            head = subprocess.run(["git", "-C", str(root), "rev-parse", "--verify", "HEAD"],
                                  capture_output=True, text=True, timeout=3, check=True).stdout.strip()
        except (OSError, subprocess.SubprocessError) as exc:
            raise ValueError("current Git revision unavailable") from exc
        if head != revision:
            raise ValueError("current Git revision mismatch")
    else:
        raise ValueError("invalid candidate revision")
    return True


def _policy(value: Any) -> dict[str, Any]:
    fields = {"languages", "min_cases_per_language", "min_no_match_cases_per_language",
              "min_precision", "min_recall", "min_no_match_accuracy"}
    if not isinstance(value, dict) or set(value) != fields:
        raise ValueError("explicit evaluation policy required")
    languages = value["languages"]
    if (not isinstance(languages, list) or not languages or any(not isinstance(x, str) or not x.strip() for x in languages)
            or len(set(languages)) != len(languages)):
        raise ValueError("invalid policy languages")
    for key in ("min_cases_per_language", "min_no_match_cases_per_language"):
        if type(value[key]) is not int or value[key] < 1:
            raise ValueError("invalid minimum case count")
    for key in ("min_precision", "min_recall", "min_no_match_accuracy"):
        if type(value[key]) not in (int, float) or not math.isfinite(value[key]) or not 0 <= value[key] <= 1:
            raise ValueError("invalid evaluation threshold")
    return value


def assess(candidate: dict[str, Any], gold: dict[str, Any], mapping: dict[str, Any],
           policy: dict[str, Any], expected_policy_sha256: str,
           review_signatures: dict[str, Any] | None = None,
           reviewer_config_path: str | None = None,
           source_root: Path | None = None) -> dict[str, Any]:
    """Assess candidate-bound reviews using server-configured reviewer keys."""
    packet = blind_packet(candidate)
    policy = _policy(policy)
    if digest(policy) != expected_policy_sha256:
        raise ValueError("policy digest mismatch")
    if not isinstance(gold, dict) or not isinstance(mapping, dict):
        raise ValueError("review envelopes required")
    if gold.get("reviewed") is not True or mapping.get("reviewed") is not True:
        raise ValueError("independent reviewed labels and mappings required")
    if _text(gold.get("reviewer_id")).strip().casefold() == _text(mapping.get("reviewer_id")).strip().casefold():
        raise ValueError("label and mapping reviewers must be distinct")
    if gold.get("packet_sha256") != digest(packet):
        raise ValueError("gold source packet mismatch")
    if mapping.get("candidate_sha256") != digest(candidate) or mapping.get("gold_sha256") != digest(gold):
        raise ValueError("mapping candidate or gold mismatch")
    authenticated_reviews = None
    if review_signatures is not None:
        if not isinstance(review_signatures, dict) or not reviewer_config_path:
            raise ValueError("review signatures and reviewer configuration required")
        from .config import load_config

        configured = load_config(reviewer_config_path, probe_hardware=False,
                                 include_capability_evidence=False)
        reviewer_public_keys = configured.get("agent_state", {}).get("problem_reviewers", {})
        if not isinstance(reviewer_public_keys, dict):
            raise ValueError("configured reviewer keys are invalid")
        signature_payloads = review_signature_payloads(candidate, gold, mapping)
        verified = {}
        for kind, review, expected_reviewer in (
            ("gold", gold, _text(gold.get("reviewer_id"))),
            ("mapping", mapping, _text(mapping.get("reviewer_id"))),
        ):
            envelope = review_signatures.get(kind)
            if not isinstance(envelope, dict) or envelope.get("reviewer_id") != expected_reviewer:
                raise ValueError("signed reviewer identity mismatch")
            verified[kind] = authenticate_reviewer_signature(
                payload=signature_payloads[kind].encode("utf-8"),
                reviewer_id=expected_reviewer,
                signature_text=envelope.get("signature"),
                reviewer_public_keys=reviewer_public_keys,
            )
        if verified["gold"]["public_key_sha256"] == verified["mapping"]["public_key_sha256"]:
            raise ValueError("label and mapping reviewers must use distinct configured keys")
        authenticated_reviews = verified
    candidates, labels, pairs = (_cases(x.get("cases")) for x in (candidate, gold, mapping))
    if candidates.keys() != labels.keys() or candidates.keys() != pairs.keys():
        raise ValueError("review case coverage mismatch")
    scored = []
    for key, case in candidates.items():
        gold_claims = _claims(labels[key].get("claims"))
        predictions = _claims(case.get("predictions"))
        scored.append({"case_id": key, "language": case["language"], "label_reviewed": True,
                       "mapping_reviewed": True, "gold_ids": list(gold_claims),
                       "prediction_ids": list(predictions), "matches": pairs[key].get("matches")})
    result = score_business_logic_cases(scored)
    reasons = []
    if set(result["by_language"]) != set(policy["languages"]):
        reasons.append("language_coverage_mismatch")
    for language in policy["languages"]:
        row = result["by_language"].get(language)
        if not row:
            reasons.append(f"{language}:missing")
            continue
        if row["cases"] < policy["min_cases_per_language"]:
            reasons.append(f"{language}:insufficient_cases")
        if row["no_match_cases"] < policy["min_no_match_cases_per_language"]:
            reasons.append(f"{language}:insufficient_no_match_cases")
        no_match_accuracy = row["correct_no_match"] / row["no_match_cases"] if row["no_match_cases"] else None
        for metric, actual, threshold in (("precision", row["precision"], policy["min_precision"]),
                                          ("recall", row["recall"], policy["min_recall"]),
                                          ("no_match_accuracy", no_match_accuracy, policy["min_no_match_accuracy"])):
            if actual is None or actual < threshold:
                reasons.append(f"{language}:{metric}")
    metric_status = "failed" if reasons else "passed"
    # Reviewer signatures authenticate configured keys and bind each review to
    # this exact candidate. The offline evaluator never authorizes promotion.
    authentication_verified = authenticated_reviews is not None
    source_binding_verified = verify_candidate_sources(candidate, source_root) if source_root is not None else False
    status = "failed" if reasons else ("passed" if authentication_verified and source_binding_verified else "unverified")
    acceptance_reasons = []
    if not authentication_verified:
        acceptance_reasons.append("reviewer_authentication_unverified")
    if not source_binding_verified:
        acceptance_reasons.append("current_source_binding_unverified")
    return {"status": status, "metric_status": metric_status,
            **({"prediction_scope": "model_synthesis"} if _prediction_scope(candidate) == "model_synthesis" else {}),
            "reasons": reasons, "acceptance_reasons": acceptance_reasons, "score": result,
            "candidate_sha256": digest(candidate), "packet_sha256": digest(packet),
            "gold_sha256": digest(gold), "mapping_sha256": digest(mapping), "policy_sha256": digest(policy),
            "reviewer_authentication_verified": authentication_verified,
            "current_source_binding_verified": source_binding_verified,
            "authenticated_reviewers": authenticated_reviews, "promotion_authorized": False,
            "promotion_reason": "offline_evaluator_does_not_authorize_promotion"}


def _pair_preflight_input(stream: Any) -> dict[str, Any]:
    """Bounded explicit input only; no config discovery, filesystem or runtime."""
    from .business_logic_qualification import prepare_business_synthesis_pair
    from .operational_mode import OperationalModeSnapshot, is_valid_operational_mode

    limit = 32 * 1024 * 1024
    raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("pair preflight input exceeds bound")

    def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate preflight JSON field")
            result[key] = value
        return result

    def nonfinite(_: str) -> None:
        raise ValueError("nonfinite preflight JSON")

    def finite_float(value: str) -> float:
        parsed = float(value)
        if not math.isfinite(parsed):
            raise ValueError("nonfinite preflight JSON")
        return parsed

    data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique, parse_constant=nonfinite,
                      parse_float=finite_float)
    if not isinstance(data, dict) or set(data) != {"manifest", "inventories", "config_snapshot", "mode_snapshot", "budget"}:
        raise ValueError("explicit preflight envelope required")
    mode = data["mode_snapshot"]
    if mode is not None:
        if (not isinstance(mode, dict) or set(mode) != {"mode", "revision", "degraded"}
                or not is_valid_operational_mode(mode["mode"])
                or type(mode["revision"]) is not int or mode["revision"] < 0
                or type(mode["degraded"]) is not bool):
            raise ValueError("explicit declared mode required")
        mode = OperationalModeSnapshot(mode["mode"], mode["revision"], None, mode["degraded"])
    budget = data["budget"]
    required = {"max_calls", "max_input_tokens", "max_output_tokens", "timeout_seconds"}
    if not isinstance(budget, dict) or not required <= set(budget) or set(budget) - required - {"citation_retry_round"}:
        raise ValueError("explicit pair budget required")
    return prepare_business_synthesis_pair(data["manifest"], data["inventories"], config=data["config_snapshot"],
                                           mode=mode, **budget)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("extract", "prepare", "digest", "assess", "signature-payloads", "preflight-pair"))
    parser.add_argument("--policy-sha256")
    parser.add_argument("--config")
    parser.add_argument("--source-root", type=Path)
    args = parser.parse_args()
    if args.action == "preflight-pair":
        try:
            if any(value is not None for value in (args.policy_sha256, args.config, args.source_root)):
                raise ValueError("pair preflight uses only the explicit stdin snapshot")
            result = _pair_preflight_input(sys.stdin.buffer)
            invalid = result["error_code"] in {"invalid_pair_budget", "invalid_pair_configuration",
                "invalid_business_output_budget", "invalid_source_manifest", "source_manifest_mismatch",
                "invalid_canonical_batch", "invalid_canonical_evidence"}
            print(json.dumps({"status": "invalid" if invalid else "unverified", **result}, ensure_ascii=False,
                             allow_nan=False, separators=(",", ":")))
            return 2 if invalid else 3
        except (ValueError, KeyError, TypeError, OSError, UnicodeError, RecursionError, OverflowError):
            print(json.dumps({"status": "invalid", "error_code": "invalid_preflight_input",
                              "operation_not_started": True, "physical_calls": 0, "qualified": False},
                             separators=(",", ":")))
            return 2
    try:
        data = json.load(sys.stdin)
        if args.source_root is not None and args.action not in {"extract", "assess"}:
            raise ValueError("source root is only valid for extraction or assessment")
        if args.action == "digest":
            result = {"sha256": digest(data)}
        elif args.action == "extract":
            if args.source_root is not None:
                data = collect_sources(data, args.source_root)
            result = extract_candidate(data)
        elif args.action == "prepare":
            result = blind_packet(data)
        elif args.action == "signature-payloads":
            result = review_signature_payloads(data["candidate"], data["gold"], data["mapping"])
        else:
            result = assess(data["candidate"], data["gold"], data["mapping"], data["policy"],
                            args.policy_sha256, data.get("review_signatures"), args.config, args.source_root)
        print(json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":")))
        return {"failed": 1, "unverified": 3}.get(result.get("status"), 0)
    except (ValueError, KeyError, TypeError, OSError) as exc:
        print(json.dumps({"status": "invalid", "error": str(exc)}, separators=(",", ":")))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
