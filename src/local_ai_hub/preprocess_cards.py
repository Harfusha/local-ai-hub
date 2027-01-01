from __future__ import annotations

from collections.abc import Iterator
from typing import Any, TypeGuard
import json
import re

from .preprocess_state import PreprocessState
from .cache import _completed_cache_result
from .features import feature_allowed
from .preprocess_card_store import (
    ENRICHABLE_DETERMINISTIC_MODELS, _card_step_current, _card_step_guard, file_card_outcome_uncertain,
)
from .preprocess_contract import FILE_CARD_SYSTEM, COMPACT_FILE_CARD_SYSTEM, compact_file_card_schema
from .preprocess_controls import structured_synthesis_disabled
from .telemetry_attempts import inference_attempt_callback
from .execution_admission import generation_boundary, measured_usage, model_input_tokens
from .model_policy import preprocessing_generation_route, resource_device_for_model
from .source_business_guards import BUSINESS_OBSERVATION_LIMIT, BUSINESS_SOURCE_SUFFIXES, PARSED_BUSINESS_SUFFIXES
from .source_business_documents import DOCUMENT_SUFFIXES
from .source_business_scenarios import SCENARIO_SUFFIXES

PROJECT_PROMPT_VERSION = 40
BUSINESS_SOURCE_SCAN_VERSION = 41
_MAX_BUSINESS_CITATIONS = 12


def _warm_card_unstarted(result: dict[str, Any]) -> bool:
    return (result.get("error_code") in {"resident_basalt_unavailable", "context_budget_exceeded"}
            and result.get("operation_not_started") is True and result.get("request_not_sent") is True
            and not result.get("cancelled") and not result.get("output_truncated")
            and not file_card_outcome_uncertain(result))


def _normalize_generated_card(data: Any) -> Any:
    """Remove empty string entries without repairing invalid types or adding claims."""
    if not isinstance(data, dict):
        return data
    result = dict(data)
    for field in ("symbols", "dependencies", "side_effects", "risks", "tests", "keywords", "business_rules"):
        values = result.get(field)
        if isinstance(values, list):
            result[field] = [
                value.strip() if isinstance(value, str) else value
                for value in values if not isinstance(value, str) or value.strip()
            ]
    return result


def _compact_source_lines(source: str) -> dict[int, str]:
    """Resolve only complete lines of the exact numbered file_slice."""
    rendered = source.splitlines()
    # file_slice truncates by characters; the last preceding line may be partial.
    if rendered and rendered[-1] == "[…slice truncated…]":
        rendered = rendered[:-2]
    lines: dict[int, str] = {}
    for line in rendered:
        match = re.fullmatch(r"(\d+): (.*)", line)
        if not match:
            return {}
        number = int(match.group(1))
        if lines and number != next(reversed(lines)) + 1:
            return {}
        lines[number] = match.group(2)
    return lines


def _compact_slice_is_complete(slice_result: dict[str, Any], source_lines: dict[int, str],
                               requested_end: int) -> bool:
    """A short, untruncated line-1 slice proves EOF; an equal cap does not."""
    start, end = slice_result.get("start_line"), slice_result.get("end_line")
    return (slice_result.get("truncated") is False
            and type(start) is int and start == 1
            and type(end) is int and type(requested_end) is int and 0 < end < requested_end
            and len(source_lines) == end and list(source_lines) == list(range(1, end + 1)))


def _python_code_token_lines(source_lines: dict[int, str]) -> set[int] | None:
    """Line IDs with non-comment, non-docstring Python tokens; not behavior proof."""
    import ast
    import io
    import tokenize

    if not source_lines or list(source_lines) != list(range(1, len(source_lines) + 1)):
        return None
    source = "\n".join(source_lines.values())
    try:
        tree = ast.parse(source)
        docstrings: list[tuple[tuple[int, int], tuple[int, int]]] = []
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
                first = node.body[0]
                if (isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant)
                        and isinstance(first.value.value, str)):
                    if first.end_lineno is None or first.end_col_offset is None:
                        return None
                    docstrings.append(((first.lineno, first.col_offset),
                                       (first.end_lineno, first.end_col_offset)))

        def byte_position(position: tuple[int, int]) -> tuple[int, int]:
            # tokenize columns are characters; AST columns are UTF-8 bytes.
            line, column = position
            return line, len(source_lines[line][:column].encode("utf-8"))

        ignored = {tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE, tokenize.INDENT,
                   tokenize.DEDENT, tokenize.ENDMARKER, tokenize.ENCODING}
        code_lines: set[int] = set()
        for token in tokenize.generate_tokens(io.StringIO(source).readline):
            if token.type == tokenize.ERRORTOKEN:
                return None
            if token.type in ignored or (token.type == tokenize.OP and token.string == ";"):
                continue
            start, end = byte_position(token.start), byte_position(token.end)
            if any(doc_start <= start and end <= doc_end for doc_start, doc_end in docstrings):
                continue
            code_lines.update(range(token.start[0], token.end[0] + 1))
        return code_lines
    except (SyntaxError, ValueError, RecursionError, tokenize.TokenError, KeyError):
        return None


def _expand_compact_file_card(data: Any, source_lines: dict[int, str], *,
                              source_path: str | None = None,
                              complete_source: bool = False) -> dict[str, Any] | None:
    """Map model line IDs to exact source quotes; all interpretations stay drafts."""
    if not isinstance(data, dict) or set(data) - {"purpose", "business_rules", "process_flow"}:
        return None
    raw_source = "\n".join(source_lines.values())
    code_lines = (_python_code_token_lines(source_lines)
                  if complete_source is True and isinstance(source_path, str)
                  and source_path.lower().endswith(".py") and data.get("business_rules") else None)

    def claim(value: Any, field: str, *, flow: bool = False) -> dict[str, str] | None:
        if not isinstance(value, dict) or set(value) != ({"text", "start_line", "end_line", "flow"} if flow else {"text", "start_line", "end_line"}):
            return None
        text, start, end = value["text"], value["start_line"], value["end_line"]
        if (not isinstance(text, str) or not text.strip() or len(text) > 500 or text.strip() in raw_source
                or type(start) is not int or type(end) is not int or start < 1 or end < start or end - start >= 500
                or any(n not in source_lines for n in range(start, end + 1))):
            return None
        if (field == "business_rules" and code_lines is not None
                and not any(n in code_lines for n in range(start, end + 1))):
            return None
        from .ollama import RepetitionWatchdog
        if RepetitionWatchdog(max_repeat=3).push(text):
            return None
        quote = "\n".join(source_lines[n] for n in range(start, end + 1))
        if not quote.strip() or len(quote) > 500:
            return None
        return {"field": field, "value": text.strip(), "quote": quote}

    purpose = claim(data.get("purpose"), "purpose")
    if purpose is None:
        return None
    evidence = [purpose]
    business_rules: list[str] = []
    result: dict[str, object] = {
        "purpose": purpose["value"], "evidence": evidence,
        **{name: [] for name in ("symbols", "dependencies", "side_effects", "risks", "tests", "keywords")},
        "business_rules": business_rules,
    }
    rules = data.get("business_rules")
    if not isinstance(rules, list):
        return None
    for value in rules[:12]:
        grounded = claim(value, "business_rules")
        if grounded and grounded["value"] not in business_rules:
            business_rules.append(grounded["value"])
            evidence.append(grounded)
    candidate = data.get("process_flow")
    grounded_flow = claim(candidate, "process_flow", flow=True)
    if grounded_flow and isinstance(candidate, dict):
        from .repo_plan.schema_validation import RepoPlanError
        from .repo_knowledge_graph import validate_process_flow
        try:
            validate_process_flow(candidate["flow"])
        except RepoPlanError:
            pass
        else:
            result["process_flow"] = candidate["flow"]
            evidence.append(grounded_flow)
    return result


def _has_grounded_purpose_claim(data: Any, source_text: str) -> bool:
    """Require exact provenance for a new purpose draft, not semantic proof."""
    if not isinstance(data, dict):
        return False
    purpose = data.get("purpose")
    evidence = data.get("evidence")
    return bool(isinstance(purpose, str) and purpose.strip() and isinstance(evidence, list) and any(
        isinstance(item, dict) and item.get("field") == "purpose" and item.get("value") == purpose
        and isinstance(item.get("quote"), str) and item["quote"].strip() and item["quote"] in source_text
        for item in evidence
    ))


_HIERARCHICAL_HINT_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "purpose": {"type": "string", "maxLength": 300},
        "quote": {"type": "string", "maxLength": 500},
        "symbols": {"type": "array", "maxItems": 16, "items": {"type": "string", "maxLength": 80}},
        "dependencies": {"type": "array", "maxItems": 16, "items": {"type": "string", "maxLength": 80}},
    },
    "required": ["purpose", "quote", "symbols", "dependencies"],
}


def _ground_hierarchical_hint(data: Any, source: str) -> dict[str, Any]:
    """Keep candidate facts as hints only, never attach them as final cards."""
    if not isinstance(data, dict):
        return {}
    purpose, quote = data.get("purpose"), data.get("quote")
    result: dict[str, Any] = {}
    if (isinstance(purpose, str) and purpose.strip() and isinstance(quote, str)
            and quote.strip() and quote in source and purpose.strip() not in source):
        result.update(purpose=purpose.strip()[:300], quote=quote[:500])
    for key in ("symbols", "dependencies"):
        values = data.get(key)
        if isinstance(values, list):
            supported = list(dict.fromkeys(v.strip()[:80] for v in values
                                          if isinstance(v, str) and v.strip() and v.strip() in source))[:16]
            if supported:
                result[key] = supported
    return result


def _decision_process_flow_omitted(
    guards: list[dict[str, Any]], process_evidence: list[dict[str, Any]],
) -> bool:
    """Report decision observations without a matching source-bound process flow."""
    for guard in guards:
        source_kind = guard.get("source_kind")
        if source_kind == "python_match_decision":
            line_start = guard.get("line_start")
            if type(line_start) is int and any(
                item.get("source_kind") == "python_state_transition"
                and item.get("process_line_start") == line_start
                for item in process_evidence
            ):
                continue
            return True
        if source_kind not in {"parsed_match_decision", "parsed_switch_decision"}:
            continue
        process_quote = guard.get("process_quote")
        decision_quote = guard.get("quote")
        group_line = guard.get("decision_group_line_start")
        group_quote = guard.get("decision_group_quote")
        group_offset = guard.get("decision_group_start_byte")
        covered = False
        for item in process_evidence:
            process_source_quote = item.get("quote")
            flow = item.get("flow")
            if type(group_line) is int and (not isinstance(group_quote, str)
                    or process_source_quote != group_quote or item.get("line_start") != group_line
                    or type(group_offset) is not int or item.get("decision_group_start_byte") != group_offset):
                # An identical arm in another returned match is not coverage.
                continue
            if (item.get("source_kind") != source_kind or not isinstance(process_source_quote, str)
                    or not isinstance(flow, dict)
                    or not ((isinstance(process_quote, str) and process_source_quote == process_quote)
                            or (isinstance(decision_quote, str) and decision_quote in process_source_quote))):
                continue
            transitions = flow.get("transitions")
            if not isinstance(transitions, list):
                continue
            source_decisions = [
                candidate for candidate in guards
                if candidate.get("source_kind") == source_kind
                and isinstance(candidate.get("quote"), str)
                and candidate["quote"] in process_source_quote
                and (type(group_line) is not int or (candidate.get("decision_group_line_start") == group_line
                     and candidate.get("decision_group_quote") == group_quote
                     and candidate.get("decision_group_start_byte") == group_offset))
            ]
            if source_decisions and len(transitions) >= len(source_decisions):
                covered = True
                break
        if not covered:
            return True
    return False


def _public_business_source_scan(scan: dict[str, Any]) -> dict[str, Any]:
    count = scan.get("scanned_files")
    skipped = scan.get("skipped_files")
    limited = scan.get("limited_files")
    status = scan.get("status")
    failure_code = scan.get("last_publication_failure_code")
    public = {"status": status if isinstance(status, str) and status in {"pending", "complete", "partial", "authorization_unavailable", "publication_unavailable"} else "unknown",
              "scanned_files": count if type(count) is int and count >= 0 else 0,
              "skipped_files": skipped if type(skipped) is int and skipped >= 0 else 0,
              "limited_files": limited if type(limited) is int and limited >= 0 else 0}
    offset = scan.get("publication_offset")
    if type(offset) is int and offset > 0:
        public["current_file_observations_processed"] = offset
    if isinstance(failure_code, str) and failure_code in {
        "not_authorized", "not_shared", "uninitialized", "changed",
        "source_unavailable", "source_changed", "source_read_error", "writer_unavailable",
        "writer_conflict", "writer_invalid_record", "writer_io_error",
        "analysis_limited",
        "unexpected_publication_outcome",
    }:
        public["last_failure_code"] = failure_code
    return public


def _is_safe_vram_budget_admission_rejection(result: dict[str, Any]) -> bool:
    """Permit bounded fallback only when the scheduler rejected before dispatch."""
    if (
        result.get("retryable") is not True
        or result.get("terminal") is True
        or file_card_outcome_uncertain(result)
        or result.get("cancelled")
    ):
        return False
    error_text = " ".join(
        str(result.get(key) or "") for key in ("error", "error_message", "message")
    ).casefold()
    return (
        "model preparation admission rejected" in error_text
        and "vram_budget_after_unload" in error_text
    )


def _related_business_evidence_pairs(
    paths: list[str], candidates: dict[str, list[dict[str, Any]]], file_limit: int, max_pairs: int,
) -> list[tuple[tuple[str, dict[str, Any]], tuple[str, dict[str, Any]]]]:
    """Prioritize source excerpts sharing uncommon identifiers across files.

    Shared identifiers guide retrieval only. They do not establish a relationship.
    """
    from itertools import combinations

    if max_pairs <= 0 or len(paths) < 2:
        return []
    ignored = {
        "return", "raise", "self", "this", "true", "false", "none", "null", "class", "function",
        "const", "var", "let", "else", "elif", "with", "from", "import", "public", "private",
        "static", "void", "int", "string", "value", "type", "data", "name", "test", "result",
        "async", "await", "throw", "new", "def", "and", "not", "for", "while", "pass",
    }
    ordered = sorted(paths)
    if len(ordered) > 2048:
        ordered = [ordered[i * (len(ordered) - 1) // 2047] for i in range(2048)]
    # A term occurring in many files provides little evidence of a useful link.
    by_term: dict[str, dict[str, int] | None] = {}
    for path in ordered:
        for index, item in enumerate(candidates[path][:min(file_limit, 8)]):
            quote = item.get("quote", "")
            words = re.findall(r"[^\W\d]\w{3,}", quote, flags=re.UNICODE)
            terms: set[str] = set()
            for word in words[:32]:
                parts = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", word).replace("_", " ").split()
                terms.update(part.casefold() for part in (word, *parts)
                             if len(part) >= 4 and part.casefold() not in ignored)
            for term in sorted(terms):
                if term not in by_term:
                    if len(by_term) >= 30000:
                        continue
                    by_term[term] = {}
                locations = by_term[term]
                if locations is None:
                    continue
                locations.setdefault(path, index)
                if len(locations) > 8:
                    by_term[term] = None

    scores: dict[tuple[tuple[str, int], tuple[str, int]], float] = {}
    for locations in by_term.values():
        if locations is None or len(locations) < 2:
            continue
        weight = 1 / (len(locations) - 1)
        for left, right in combinations(sorted(locations.items()), 2):
            pair = (left, right)
            if pair not in scores and len(scores) >= 50000:
                continue
            scores[pair] = scores.get(pair, 0.0) + weight
    ranked = sorted(scores, key=lambda pair: (
        -(scores[pair] + (0.5 if candidates[pair[0][0]][pair[0][1]]["field"]
                          != candidates[pair[1][0]][pair[1][1]]["field"] else 0)),
        pair,
    ))
    selected = []
    used: set[tuple[str, int]] = set()
    for left, right in ranked:
        if left in used or right in used:
            continue
        selected.append(((left[0], candidates[left[0]][left[1]]),
                         (right[0], candidates[right[0]][right[1]])))
        used.update((left, right))
        if len(selected) >= max_pairs:
            break
    return selected


def _project_business_logic_evidence(
    root: str,
    rows: list[Any],
    *,
    total_files: int,
    max_evidence: int = 24,
    per_file_limit: int = 32,
) -> dict[str, Any]:
    """Collect only current-card business claims whose quotes still match source."""
    from . import preprocess as services_module
    from .preprocess_card_store import path_file_card_identity_matches
    from .repo_knowledge_discovery import _is_test_code_path
    from .repo_knowledge_privacy import contains_private_project_data
    from .repo_task_handoff import _safe_relative_path
    from .source_slice import locate_source_quotes

    candidates_by_path: dict[str, list[dict[str, Any]]] = {}
    card_file_count = 0
    limited_source_paths: set[str] = set()
    decision_paths_without_process_flow: set[str] = set()
    parsed_paths = sorted({str(row["path"]) for row in rows
                           if str(row["path"]).lower().endswith((*PARSED_BUSINESS_SUFFIXES, ".sql"))})
    document_paths = sorted({str(row["path"]) for row in rows
                             if str(row["path"]).lower().endswith((*DOCUMENT_SUFFIXES, *SCENARIO_SUFFIXES))})
    schema_paths = sorted({str(row["path"]) for row in rows
                           if str(row["path"]).lower().endswith(".json")},
                          key=lambda path: (not path.lower().endswith(".schema.json"), path))
    parsed_scan_limit = 64
    if len(parsed_paths) > parsed_scan_limit:
        parsed_scan_paths = {parsed_paths[i * (len(parsed_paths) - 1) // (parsed_scan_limit - 1)]
                             for i in range(parsed_scan_limit)}
    else:
        parsed_scan_paths = set(parsed_paths)
    if len(document_paths) > parsed_scan_limit:
        parsed_scan_paths.update(document_paths[i * (len(document_paths) - 1) // (parsed_scan_limit - 1)]
                                 for i in range(parsed_scan_limit))
    else:
        parsed_scan_paths.update(document_paths)
    if len(schema_paths) > parsed_scan_limit:
        # Prefer explicitly named schemas, then sample the remaining JSON files.
        named = [path for path in schema_paths if path.lower().endswith(".schema.json")]
        other = [path for path in schema_paths if not path.lower().endswith(".schema.json")]
        chosen = named[:parsed_scan_limit]
        slots = parsed_scan_limit - len(chosen)
        if slots == 1:
            chosen.append(other[0])
        elif slots > 1:
            chosen.extend(other[i * (len(other) - 1) // (slots - 1)] for i in range(slots))
        parsed_scan_paths.update(chosen)
    else:
        parsed_scan_paths.update(schema_paths)
    for row in rows:
        path = str(row["path"] or "")
        content_hash = str(row["content_hash"] or "")
        card_key = str(row["card_key"] or "")
        model = str(row["model"] or "")
        if (
            not _safe_relative_path(path)
            or path.startswith(".local-ai-hub/")
            or not path_file_card_identity_matches(card_key, content_hash, model, root, path)
        ):
            continue
        card_file_count += int(bool(card_key))
        try:
            card = services_module.json.loads(row["card_json"] or "{}")
        except (services_module.json.JSONDecodeError, TypeError, ValueError, RecursionError):
            continue
        if not isinstance(card, dict):
            continue
        source_observations = model.startswith("deterministic") or not card_key
        trusted_evidence: set[int] = set()
        if source_observations or path.lower().endswith(".py") or path in parsed_scan_paths:
            # Source observations supplement model cards as well as deterministic cards.
            from .evidence import _evidence_path_under_root
            from .source_business_guards import source_business_rule_evidence, source_state_transition_processes
            from .source_business_sequences import describe_call_sequence, source_call_sequence_processes
            from .source_business_sql import sql_constraint_evidence

            if source_observations and not path.lower().endswith(".py") and path not in parsed_scan_paths:
                continue
            source = _evidence_path_under_root(root, path, strict=True) if path.lower().endswith(BUSINESS_SOURCE_SUFFIXES) and (path.lower().endswith(".py") or path in parsed_scan_paths) else None
            if source is None:
                guards = []
            elif _is_test_code_path(path):
                guards = source_business_rule_evidence(source, content_hash, include_test_code=True)
            else:
                guards = source_business_rule_evidence(source, content_hash)
            # A run of early guard branches can consume the whole sequence
            # sample. For cited Python cards, look within the same 64-item
            # evidence bound and retain matching source graphs first.
            citations = card.get("evidence")
            cited_quotes = {
                item["quote"] for item in citations[:64]
                if isinstance(item, dict) and item.get("field") == "business_rules"
                and isinstance(item.get("quote"), str)
            } if not source_observations and path.lower().endswith(".py") and isinstance(citations, list) else set()
            if source is not None and cited_quotes:
                sequences = source_call_sequence_processes(source, content_hash, limit=64)
                sequences.sort(key=lambda fragment: fragment["evidence"][0]["quote"] not in cited_quotes)
                sequences = sequences[:BUSINESS_OBSERVATION_LIMIT]
            else:
                sequences = source_call_sequence_processes(source, content_hash) if source is not None else []
            entities = (sql_constraint_evidence(source, content_hash, 32, tables_only=True) or []
                        if source is not None and path.lower().endswith(".sql") else [])
            relations = (sql_constraint_evidence(source, content_hash, 32, relationships_only=True) or []
                         if source is not None and path.lower().endswith(".sql") else [])
            observation_counts: dict[str, int] = {}
            for guard in guards:
                kind = str(guard.get("source_kind") or ("transition" if "condition" in guard else "guard"))
                observation_counts[kind] = observation_counts.get(kind, 0) + 1
            if (len(sequences) >= BUSINESS_OBSERVATION_LIMIT or len(entities) >= 32 or len(relations) >= 32
                    or any(count >= BUSINESS_OBSERVATION_LIMIT for count in observation_counts.values())):
                limited_source_paths.add(path)
            if not guards and not sequences and not entities and not relations and source_observations:
                continue
            process_evidence = []
            for fragment in sequences:
                flow = fragment["process_flow"]
                process_evidence.append({"field": "process_flow", "value": describe_call_sequence(flow),
                    "quote": fragment["evidence"][0]["quote"], "line_start": fragment["evidence"][0]["line_start"],
                    "flow": flow, "source_kind": ("python_call_sequence" if path.lower().endswith(".py") else
                        "parsed_match_decision" if fragment.get("source_kind") == "parsed_match_decision" else "parsed_call_sequence"),
                    **({"decision_group_start_byte": fragment["decision_group_start_byte"]}
                       if type(fragment.get("decision_group_start_byte")) is int else {})})
            python_sequence_quotes = {
                (process.get("line_start"), process["quote"]) for process in process_evidence
                if process.get("source_kind") == "python_call_sequence"
            }
            if source is not None and any(
                g.get("source_kind") in {"python_state_transition", "python_match_decision",
                                         "parsed_switch_decision", "parsed_match_decision"}
                or "condition" in g for g in guards
            ):
                for guard in guards:
                    flow = guard.get("process_flow")
                    quote = guard.get("process_quote")
                    if (guard.get("source_kind") in {"parsed_switch_decision", "parsed_match_decision"}
                            and isinstance(flow, dict) and isinstance(quote, str)):
                        process_evidence.append({
                            "field": "process_flow", "value": guard["value"],
                            "quote": quote, "flow": flow, "source_kind": guard["source_kind"],
                        })
                for fragment in source_state_transition_processes(source, content_hash):
                    flow = fragment["process_flow"]
                    quote = fragment["evidence"][0]["quote"]
                    if (path.lower().endswith(".py")
                            and (fragment["evidence"][0].get("line_start"), quote) in python_sequence_quotes):
                        # The sequence graph preserves ordered match guard fallthrough.
                        # Keep its richer graph instead of publishing a second graph
                        # for the same Python source span.
                        continue
                    condition = flow["transitions"][0]["condition"]
                    action = flow["steps"][1]["title"]
                    process_evidence.append({"field": "process_flow", "value":
                        f"Observed branch {condition}: {action}. Verify its domain meaning.",
                        "quote": quote, "flow": flow,
                        "process_line_start": fragment["evidence"][0].get("line_start"),
                        "source_kind": "python_state_transition" if path.lower().endswith(".py") else "parsed_guard"})
            if _decision_process_flow_omitted(guards, process_evidence):
                decision_paths_without_process_flow.add(path)
            # Keep explicit transitions and their process fragments within the
            # per-file budget even when earlier guards fill the source scan.
            transitions = [g for g in guards if g.get("source_kind") == "python_state_transition" or "condition" in g]
            transition_ids = {id(g) for g in transitions}
            other_guards = [g for g in guards if id(g) not in transition_ids]
            processes_by_quote: dict[tuple[Any, str], list[dict[str, Any]]] = {}
            for process in process_evidence:
                location = process.get("process_line_start", process.get("line_start"))
                processes_by_quote.setdefault((location, process["quote"]), []).append(process)
            observations = []
            for transition in transitions:
                observations.append(transition)
                observations.extend(processes_by_quote.pop((transition.get("line_start"), transition["quote"]), []))
            # Only transition pairs take precedence over cited card claims.
            # Standalone sequences still precede the potentially large guard list.
            transition_end = len(observations)
            # A single guard can also produce a process over the exact same
            # span. Prefer a distinct sequence before spending a second slot
            # on that guard, retaining the graph for larger inventories.
            guard_spans = {(guard.get("line_start"), guard["quote"]) for guard in other_guards}
            for span, group in sorted(processes_by_quote.items(), key=lambda pair: pair[0] in guard_spans):
                for process in group:
                    if span in guard_spans:
                        process["duplicates_guard"] = True
                    observations.append(process)
            observations.extend(other_guards)
            observations.extend(entities)
            observations.extend(relations)
            trusted_evidence = {id(item) for item in observations}
            source_kind = ("scenario_expectation" if path.lower().endswith(SCENARIO_SUFFIXES)
                           else "document_requirement" if path.lower().endswith(DOCUMENT_SUFFIXES)
                           else "json_schema_constraint" if path.lower().endswith(".json")
                           else "sql_constraint" if path.lower().endswith(".sql")
                           else "python_guard" if path.lower().endswith(".py") else "parsed_guard")
            if source_observations:
                card = {"business_rules": [guard["value"] for guard in guards], "evidence": observations}
            else:
                rules, citations = card.get("business_rules"), card.get("evidence")
                if isinstance(citations, list):
                    observations[transition_end:transition_end] = citations
                card = {**card, "business_rules": (rules if isinstance(rules, list) else []) + [guard["value"] for guard in guards],
                        "evidence": observations}
        else:
            source_kind = "file_card"
        raw_rules = card.get("business_rules")
        rule_values = {
            value.strip().casefold() for value in raw_rules
            if isinstance(value, str) and value.strip()
        } if isinstance(raw_rules, list) else set()
        evidence = card.get("evidence")
        if not isinstance(evidence, list):
            continue
        for item in evidence[:64]:
            if (not isinstance(item, dict) or item.get("field") not in {"business_rules", "process_flow", "entities", "relationships"}
                    or (item.get("field") in {"entities", "relationships"} and id(item) not in trusted_evidence)):
                continue
            value, quote = item.get("value"), item.get("quote")
            if not isinstance(value, str) or not value.strip() or not isinstance(quote, str):
                continue
            value = value.strip()[:500]
            quote = quote.strip()[:500]
            if not 4 <= len(quote) <= 500:
                continue
            field = str(item["field"])
            if field == "business_rules" and value.casefold() not in rule_values:
                continue
            flow = (item.get("flow", card.get("process_flow")) if id(item) in trusted_evidence
                    else card.get("process_flow")) if field == "process_flow" else None
            if field == "process_flow" and not isinstance(flow, dict):
                continue
            privacy_probe = {
                "kind": {"business_rules": "business_rule", "entities": "entity", "relationships": "relationship"}.get(field, "process"),
                "payload": {"statement": value},
                "evidence": [{"path": path, "quote": quote}],
            }
            if contains_private_project_data(privacy_probe):
                continue
            candidates_by_path.setdefault(path, []).append({
                "field": field, "value": value, "quote": quote,
                **({"title": item["title"]} if field == "entities" and isinstance(item.get("title"), str) else {}),
                **({key: item[key] for key in ("source_entity", "target_entity")}
                   if field == "relationships" and all(isinstance(item.get(key), str) for key in ("source_entity", "target_entity")) else {}),
                "source_digest": content_hash, "flow": flow,
                "line_start": item.get("line_start") if id(item) in trusted_evidence else None,
                "duplicates_guard": id(item) in trusted_evidence and item.get("duplicates_guard", False),
                "source_kind": ("test_observation" if _is_test_code_path(path) else
                                item.get("source_kind", source_kind) if id(item) in trusted_evidence else "file_card"),
            })

    evidence_limit = max(1, min(64, int(max_evidence)))
    unique_by_path: dict[str, list[dict[str, Any]]] = {}
    for path in sorted(candidates_by_path):
        unique: list[dict[str, Any]] = []
        seen: set[tuple[str, str, str]] = set()
        for candidate in candidates_by_path[path]:
            identity = (candidate["field"], candidate["value"], candidate["quote"])
            if identity not in seen:
                seen.add(identity)
                unique.append(candidate)
        if unique:
            unique_by_path[path] = unique
    unique_candidate_count = sum(len(items) for items in unique_by_path.values())

    paths = sorted(unique_by_path)
    if len(paths) > evidence_limit:
        if evidence_limit == 1:
            sampled_indices = {len(paths) // 2}
        else:
            sampled_indices = {
                index * (len(paths) - 1) // (evidence_limit - 1)
                for index in range(evidence_limit)
            }
        path_order = [paths[index] for index in sorted(sampled_indices)]
        path_order.extend(path for index, path in enumerate(paths) if index not in sampled_indices)
    else:
        path_order = paths

    def test_source(path: str) -> bool:
        parts = path.replace("\\", "/").lower().split("/")
        name = parts[-1]
        return (any(part in {"test", "tests", "spec", "specs", "__tests__"} for part in parts[:-1])
                or name.startswith("test_") or any(marker in name for marker in ("_test.", ".test.", "_spec.", ".spec.")))

    related_pairs = _related_business_evidence_pairs(
        [path for path in path_order if not test_source(path)], unique_by_path,
        max(1, min(64, int(per_file_limit))), max(1, evidence_limit // 6),
    ) if evidence_limit >= 6 else []

    # Keep test-only specifications available as fallback evidence while
    # preferring implementation and documentation for the overview.
    path_order.sort(key=test_source)

    # Spread the first evidence budget over the whole project before taking
    # second claims from a file. If source quotes are stale, later candidates
    # still get a chance to fill the bounded inventory.
    def candidate_order() -> Iterator[tuple[str, dict[str, Any]]]:
        file_limit = max(1, min(64, int(per_file_limit)))
        # Reserve a chance for each kind before filling the remaining budget
        # across paths. A large inventory of rule-only files must not hide
        # explicit process evidence from the project overview.
        emitted: set[int] = set()
        if evidence_limit >= 2:
            for kind in ("business_rule", "process", "entity", "relationship"):
                if len(emitted) >= evidence_limit:
                    break
                field = {"business_rule": "business_rules", "process": "process_flow", "entity": "entities", "relationship": "relationships"}[kind]
                candidates = ((path, item) for path in path_order
                              for item in unique_by_path[path][:file_limit]
                              if item["field"] == field and id(item) not in emitted)
                candidate = (min(candidates, key=lambda pair: (test_source(pair[0]), pair[1]["duplicates_guard"]),
                                 default=None) if field == "process_flow" else next(candidates, None))
                if candidate is not None:
                    emitted.add(id(candidate[1]))
                    yield candidate
        for pair in related_pairs:
            for path, item in pair:
                if id(item) not in emitted:
                    emitted.add(id(item))
                    yield path, item
        for depth in range(max((min(file_limit, len(unique_by_path[path])) for path in path_order), default=0)):
            for path in path_order:
                if depth < min(file_limit, len(unique_by_path[path])):
                    item = unique_by_path[path][depth]
                    if id(item) not in emitted:
                        yield path, item

    evidence_rows: list[dict[str, Any]] = []
    checked_candidates: dict[int, dict[str, Any]] = {}
    evidence_paths: set[str] = set()
    selected_candidate_count = 0
    # Stale cards must not turn a small evidence request into an unbounded
    # source-file scan. Keep room for replacement candidates.
    source_check_limit = max(64, evidence_limit * 8)
    candidate_iter = iter(candidate_order())
    while len(evidence_rows) < evidence_limit and selected_candidate_count < source_check_limit:
        selected: list[tuple[str, dict[str, Any]]] = []
        for _ in range(min(evidence_limit - len(evidence_rows), source_check_limit - selected_candidate_count)):
            try:
                selected.append(next(candidate_iter))
            except StopIteration:
                break
        if not selected:
            break
        selected_candidate_count += len(selected)
        selected_by_path: dict[str, list[dict[str, Any]]] = {}
        for path, candidate in selected:
            selected_by_path.setdefault(path, []).append(candidate)
        for path, candidates in selected_by_path.items():
            located = locate_source_quotes(
                root, path, [item["quote"] for item in candidates],
                expected_file_sha256=candidates[0]["source_digest"],
                line_starts=[item["line_start"] for item in candidates],
            )
            if located.get("success") is not True or located.get("relative_path") != path:
                continue
            for candidate, match in zip(candidates, located.get("matches", [])):
                if match is None:
                    continue
                evidence_id = "evidence-" + services_module.stable_hash({
                    "path": path, "digest": candidate["source_digest"], "field": candidate["field"],
                    "value": candidate["value"], "quote": candidate["quote"],
                })[:24]
                evidence_rows.append({
                    "id": evidence_id,
                    "kind": {"business_rules": "business_rule", "entities": "entity", "relationships": "relationship"}.get(candidate["field"], "process"),
                    "statement": candidate["value"],
                    **({"title": candidate["title"]} if "title" in candidate else {}),
                    **({key: candidate[key] for key in ("source_entity", "target_entity")}
                       if "source_entity" in candidate and "target_entity" in candidate else {}),
                    **({"source_kind": candidate["source_kind"]}
                       if candidate["source_kind"] in {"python_guard", "parsed_guard", "sql_constraint", "sql_table", "sql_foreign_key", "test_observation", "document_requirement", "scenario_expectation", "json_schema_constraint", "python_state_transition",
                                                       "python_return_decision", "python_return_expression", "parsed_return_decision",
                                                       "parsed_return_expression",
                                                       "python_match_decision", "python_call_sequence", "parsed_call_sequence",
                                                       "parsed_match_decision", "parsed_switch_decision"} else {}),
                    "source": {
                        "path": path, "content_digest": candidate["source_digest"],
                        "start_line": match["start_line"], "end_line": match["end_line"],
                        "quote": candidate["quote"],
                    },
                    **({"flow": candidate["flow"]} if candidate["flow"] is not None else {}),
                })
                checked_candidates[id(candidate)] = evidence_rows[-1]
                evidence_paths.add(path)

    for pair in related_pairs:
        if all(id(item) in checked_candidates for _path, item in pair):
            for _path, item in pair:
                checked_candidates[id(item)]["retrieval_hint"] = "shared_identifier"

    files_with_evidence = len(evidence_paths)
    candidate_count = sum(len(items) for items in candidates_by_path.values())
    truncated = (selected_candidate_count < unique_candidate_count or bool(limited_source_paths)
                 or bool(decision_paths_without_process_flow)
                 or any(len(paths) > parsed_scan_limit for paths in (parsed_paths, document_paths, schema_paths)))
    return {
        "status": "evidence_only" if evidence_rows else "no_source_evidence",
        "epistemic_class": "llm_draft",
        "coverage": {
            "complete": False,
            "source_files": max(0, int(total_files)),
            "files_with_current_cards": card_file_count,
            "files_with_business_evidence": files_with_evidence,
            "candidate_count": candidate_count,
            "included_count": len(evidence_rows),
            "truncated": truncated,
            **({"decision_paths_without_process_flow": len(decision_paths_without_process_flow)}
               if decision_paths_without_process_flow else {}),
            **({"source_observation_limit_reached": len(limited_source_paths)} if limited_source_paths else {}),
            **({"source_check_limit_reached": True}
               if selected_candidate_count >= source_check_limit and selected_candidate_count < unique_candidate_count else {}),
            **({"parsed_guard_scan_truncated": True} if len(parsed_paths) > parsed_scan_limit else {}),
            **({"document_scan_truncated": True} if len(document_paths) > parsed_scan_limit else {}),
            **({"schema_scan_truncated": True} if len(schema_paths) > parsed_scan_limit else {}),
        },
        "evidence": evidence_rows,
    }


def _include_verified_source_links(
    inventory: dict[str, Any], graph: dict[str, Any], limit: int, *, kind: str,
) -> dict[str, Any]:
    """Reserve whole citation groups for verified cross-file links in project synthesis."""
    import hashlib

    result = {**inventory, "coverage": dict(inventory["coverage"])}
    result["coverage"][f"{kind}_link_scan"] = graph.get("status", "store_unavailable")
    if graph.get("status") != "available" or limit < 3:
        return result
    if "unparsed_files" in graph:
        result["coverage"][f"{kind}_link_unparsed_files"] = graph["unparsed_files"]
    sources = {item["id"]: item["source"] for item in graph.get("evidence", [])
               if isinstance(item, dict) and isinstance(item.get("source"), dict)}
    groups: list[dict[str, Any]] = []
    group_budget = min(limit, 16, max(12 if kind in {"csharp", "rust", "php"} else 4, limit // 3))
    seen_groups: set[str] = set()
    for relation in graph.get("relationships", []):
        refs = relation.get("evidence_ids", [])
        if not refs or any(ref not in sources for ref in refs):
            continue
        group_id = hashlib.sha256(json.dumps(
            [kind, relation.get("source_entity"), relation.get("target_entity"), [sources[ref] for ref in refs]],
            sort_keys=True, ensure_ascii=False, separators=(",", ":"),
        ).encode()).hexdigest()[:24]
        if group_id in seen_groups:
            continue
        group = []
        for ref in refs:
            source = sources[ref]
            identity = hashlib.sha256(json.dumps([group_id, source], sort_keys=True, ensure_ascii=False,
                                                 separators=(",", ":")).encode()).hexdigest()[:24]
            group.append({"id": f"{kind}-link-" + identity, "kind": "relationship",
                          "statement": relation.get("statement", ""), "source": source,
                          "retrieval_hint": f"direct_{kind}_link", "source_relation_id": group_id,
                          "source_relation": {"source_entity": relation.get("source_entity"),
                                              "target_entity": relation.get("target_entity")}})
        if len(group) > _MAX_BUSINESS_CITATIONS:
            result["coverage"].update(citation_group_limit_reached=True, truncated=True)
        if group and len(groups) + len(group) <= group_budget:
            groups.extend(group)
            seen_groups.add(group_id)
        if len(groups) >= group_budget:
            break
    if groups:
        original = list(inventory.get("evidence", []))
        for group in _business_evidence_groups(original):
            if len(groups) + len(group) <= limit:
                groups.extend(group)
        result["evidence"] = groups
        result["coverage"]["included_count"] = len(result["evidence"])
        result["coverage"]["files_with_business_evidence"] = len({
            item["source"]["path"] for item in result["evidence"]
        })
        result["coverage"]["truncated"] = True
    return result


def _merge_project_source_links(inventory: dict[str, Any], graphs: list[tuple[str, dict[str, Any]]],
                                limit: int) -> dict[str, Any]:
    """Share the citation budget across source kinds without splitting a link."""
    result = {**inventory, "coverage": dict(inventory["coverage"])}
    candidates = []
    for kind, graph in graphs:
        linked = _include_verified_source_links({"coverage": {}, "evidence": []}, graph, limit, kind=kind)
        result["coverage"].update(linked["coverage"])
        candidates.append(list(_business_evidence_groups(linked["evidence"])))
    budget = min(limit, 16, max(4, limit * 2 // 3 if len(graphs) > 2 else limit // 3))
    if len(graphs) > 3:
        first_groups = sum(len(groups[0]) for groups in candidates if groups)
        budget = min(limit, max(budget, min(first_groups, max(0, limit - 1))))
    selected: list[dict[str, Any]] = []
    for index in range(max((len(groups) for groups in candidates), default=0)):
        for groups in candidates:
            if index < len(groups) and len(selected) + len(groups[index]) <= budget:
                selected.extend(groups[index])
    if not selected:
        return result
    for group in _business_evidence_groups(list(inventory.get("evidence", []))):
        if len(selected) + len(group) <= limit:
            selected.extend(group)
    result["evidence"] = selected
    result["coverage"]["included_count"] = len(selected)
    result["coverage"]["files_with_business_evidence"] = len({item["source"]["path"] for item in selected})
    result["coverage"]["truncated"] = True
    return result


def _business_evidence_groups(evidence: list[dict[str, Any]]) -> Iterator[list[dict[str, Any]]]:
    """Keep the citations for one verified call together when packing a prompt."""
    seen: set[str] = set()
    for item in evidence:
        group = item.get("source_relation_id")
        if isinstance(group, str):
            if group in seen:
                continue
            seen.add(group)
            yield [entry for entry in evidence if entry.get("source_relation_id") == group]
        else:
            yield [item]


def _project_generation_prompt(profile: Any, repo_map: Any, modules: list[Any],
                               inventory: dict[str, Any], limit: int = 40000) -> tuple[str, set[str]]:
    """Keep the prompt valid JSON and reserve space for cited source evidence."""
    groups = list(_business_evidence_groups(inventory["evidence"]))
    coverage = dict(inventory["coverage"])
    if any(len(group) > _MAX_BUSINESS_CITATIONS for group in groups):
        coverage.update(citation_group_limit_reached=True, truncated=True)
    payload: dict[str, Any] = {"profile": {}, "repo_map": {}, "modules": [],
                               "business_logic_evidence": [],
                               "business_logic_coverage": coverage}

    def encoded_length(value: Any) -> int:
        return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")))

    # Compact JSON has no surrounding whitespace. Replacing an empty object
    # or appending complete array members changes only their own encoded
    # character lengths and the exact comma separators. Keep the existing
    # character budget, not the UTF-8 byte length, and render the final JSON
    # once instead of repeatedly serializing every accepted earlier item.
    used = encoded_length(payload)
    ids: set[str] = set()
    for group in groups:
        if len(group) > _MAX_BUSINESS_CITATIONS:
            # A larger group cannot be cited completely within the validator\'s bound.
            # Retain it in the source inventory, not as impossible prompt input.
            continue
        # Short request-local citations are mapped back to source identities
        # during validation. Models need not reproduce long hashes.
        start = len(payload["business_logic_evidence"])
        aliased = [{**item, "id": f"E{start + index}"}
                   for index, item in enumerate(group, start=1)]
        added = sum(map(encoded_length, aliased)) + len(aliased) - int(start == 0)
        if not used + added <= limit:
            continue
        payload["business_logic_evidence"].extend(aliased)
        used += added
        ids.update(item["id"] for item in group)
    for key, value in (("profile", profile), ("repo_map", repo_map)):
        added = encoded_length(value) - 2  # replaces the existing empty object
        if used + added <= limit:
            payload[key] = value
            used += added
    for module in modules:
        added = encoded_length(module) + int(bool(payload["modules"]))
        if not used + added <= limit:
            break
        payload["modules"].append(module)
        used += added
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")), ids


def _business_page_system(citation_retry_round: int) -> str:
    """The exact production system text shared by page generation and preflight."""
    system = ("Return business_logic only. Write concise rules, processes, entities, relationships, and a short summary. "
              "Use the exact titles of listed entities for relationships. Cite evidence for each claim. "
              "Use the supplied evidence IDs (E1, E2) for every claim. "
              "Describe source observations as unverified drafts. Do not invent runtime behavior.")
    if citation_retry_round > 0:
        system += (" For each remaining supported excerpt prefer an individually cited rule, process or entity over a summary-only claim. "
                   "Combine citations only when they support the same claim; leave unsupported excerpts uncited.")
    return system


def _fit_project_business_prompt(profile: Any, repo_map: Any, modules: list[Any], inventory: dict[str, Any],
                                 schema_for_count: Any, policy: Any, model: str, system: str,
                                 output_tokens: int) -> tuple[str, set[str], Any] | None:
    """Pack whole evidence items into the same context budget used by background inference."""
    from .budget import estimate_tokens

    budget = policy.profile(model, role="background", background=True,
                            output_tokens=max(32, output_tokens)).prompt_budget_tokens
    system_tokens = estimate_tokens(system)
    evidence = list(inventory.get("evidence", []))
    # Navigation is optional here. Preserve source evidence before adding it.
    while evidence:
        for nav_profile, nav_map, nav_modules in ((profile, repo_map, modules), ({}, {}, [])):
            prompt, ids = _project_generation_prompt(
                nav_profile, nav_map, nav_modules, {**inventory, "evidence": evidence},
            )
            if not ids:
                continue
            largest_group = max((len(group) for group in _business_evidence_groups(evidence)
                                 if all(item["id"] in ids for item in group)), default=1)
            schema = schema_for_count(len(ids), largest_group)
            schema_tokens = estimate_tokens(json.dumps(schema, ensure_ascii=False, separators=(",", ":")))
            if estimate_tokens(prompt) + system_tokens + schema_tokens <= budget:
                return prompt, ids, schema
        # A single large excerpt must not prevent later, smaller excerpts from
        # being processed. Leave omitted IDs for the next page-synthesis step.
        ordinary = [i for i, item in enumerate(evidence)
                    if item.get("retrieval_hint") not in {"shared_identifier", "direct_python_link", "direct_sql_link",
                                                          "direct_javascript_link", "direct_csharp_link", "direct_rust_link",
                                                          "direct_go_link", "direct_php_link"}]
        largest = max(ordinary or range(len(evidence)),
                      key=lambda i: len(json.dumps(evidence[i], ensure_ascii=False, separators=(",", ":"))))
        group = evidence[largest].get("source_relation_id")
        if isinstance(group, str):
            evidence = [item for item in evidence if item.get("source_relation_id") != group]
        else:
            evidence.pop(largest)
    return None


def _background_worker_state(worker: Any, model: str) -> tuple[bool, bool, bool, bool]:
    """One current worker readiness observation; it can recover a native route."""
    if worker is None:
        return False, False, False, False
    enabled = bool(getattr(worker, "enabled", True))
    ready = bool(getattr(worker, "ready", lambda: enabled)())
    # ready() may have adopted the exact missing native route synchronously.
    enabled = bool(getattr(worker, "enabled", enabled))
    cpu_enabled = bool(getattr(worker, "cpu_fallback_enabled", False))
    pending_reader = getattr(worker, "native_gpu_artifact_pending", None)
    pending = callable(pending_reader) and pending_reader(model) is True
    return enabled, cpu_enabled, ready, pending


def _background_prompt_policy(preprocessor: Any, model: str) -> Any:
    from .model_policy import ModelExecutionPolicy

    worker = getattr(preprocessor, "background_gpu", None)
    if worker is not None and getattr(worker, "model", None) == model and getattr(worker, "policy", None) is not None:
        return worker.policy
    return ModelExecutionPolicy(preprocessor.config)


def _project_business_generation_schema(project_schema: dict[str, Any], evidence_count: int,
                                        largest_group: int = 1) -> dict[str, Any]:
    """Keep the background response small and emit claims before the summary."""
    business = project_schema["properties"]["business_logic"]
    fields = business["properties"]
    if type(evidence_count) is not int or not 1 <= evidence_count <= 64:
        raise ValueError("project generation requires 1 to 64 supplied evidence items")
    if type(largest_group) is not int or not 1 <= largest_group <= min(_MAX_BUSINESS_CITATIONS, evidence_count):
        raise ValueError("invalid complete citation group size")
    aliases = [f"E{index}" for index in range(1, evidence_count + 1)]
    citations = {"type": "array", "minItems": 1, "maxItems": min(max(3, largest_group), len(aliases)),
                 "items": {"type": "string", "enum": aliases}}

    def claim_group(field: str, limit: int) -> dict[str, Any]:
        group = fields[field]
        item = group["items"]
        properties = dict(item["properties"])
        properties["evidence_ids"] = citations
        properties["statement"] = {**properties["statement"], "maxLength": 180}
        return {**group, "maxItems": limit, "items": {**item, "properties": properties}}

    rules = claim_group("rules", 4)
    processes = claim_group("processes", 3)
    entities = claim_group("entities", 3)
    relation_item = fields["relationships"]["items"]
    relationships = {**fields["relationships"], "maxItems": 3, "items": {
        **relation_item, "properties": {**relation_item["properties"], "evidence_ids": citations,
                                         "statement": {"type": "string", "minLength": 1, "maxLength": 180}},
    }}
    summary = {**fields["summary"], "maxLength": 180}
    ordered = {
        "rules": rules,
        "processes": processes,
        "entities": entities,
        "relationships": relationships,
        "summary": summary,
        "summary_evidence_ids": citations,
    }
    return {"type": "object", "properties": {"business_logic": {
        **business, "properties": ordered,
    }}, "required": ["business_logic"], "additionalProperties": False}


def _validated_project_business_logic(
    generated: Any, evidence_inventory: dict[str, Any], *, include_diagnostics: bool = False,
) -> dict[str, Any]:
    """Keep only generated draft claims that cite current collected evidence IDs."""
    rejections: dict[str, int] = {}

    def reject(code: str) -> None:
        rejections[code] = rejections.get(code, 0) + 1

    def finish(result: dict[str, Any]) -> dict[str, Any]:
        if include_diagnostics:
            result["validation_rejection_counts"] = rejections
        return result

    evidence = evidence_inventory.get("evidence")
    if not isinstance(generated, dict) or not isinstance(evidence, list):
        reject("invalid_model_output")
        return finish({**evidence_inventory, "status": "evidence_only", "synthesis_error": "invalid_model_output"})
    evidence_by_id = {
        item["id"]: item for item in evidence
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    aliases = {f"E{index}": item["id"] for index, item in enumerate(evidence, 1)
               if isinstance(item, dict) and isinstance(item.get("id"), str)}
    citation_groups: dict[str, set[str]] = {}
    for item in evidence_by_id.values():
        group = item.get("source_relation_id")
        if isinstance(group, str):
            citation_groups.setdefault(group, set()).add(item["id"])

    def usable_prose(value: object) -> TypeGuard[str]:
        if not isinstance(value, str) or not value.strip():
            return False
        # Reject common model serialization artifacts and repeated words.
        # Source observations remain available when a draft is rejected.
        return not (re.search(r"\\[nrt]|[\x00-\x1f]|\b(\w+)\s+\1\b|\b[a-z]{25,}\b", value, re.IGNORECASE)
                    or value.rstrip().endswith(("},", "],")))

    def numbers(text: str) -> set[str]:
        return set(re.findall(r"(?<![\w.])[-+]?\d+(?:\.\d+)?(?!\w|\.\d)", text))

    def source_overlap(value: str, ids: list[str], minimum: int = 4, title: str = "") -> bool:
        def words(text: str) -> set[str]:
            text = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", text)
            text = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
            return {word.casefold() for word in re.findall(r"[^\W\d_]+", text) if len(word) >= minimum}
        claim_words = words(value)
        sources = []
        for evidence_id in ids:
            item = evidence_by_id[evidence_id]
            source = item.get("source")
            quote = source.get("quote") if isinstance(source, dict) else None
            if isinstance(quote, str) and quote.strip():
                sources.append(quote)
        # A citation sharing a word cannot support a newly invented threshold.
        # Compare explicit numeric literals conservatively across the cited
        # excerpts. This does not establish semantic equivalence.
        if not (numbers(value) | numbers(title)).issubset(numbers(" ".join(sources))):
            return False
        # A shared word is a minimal grounding check, never semantic proof.
        return bool(sources and claim_words.intersection(words(" ".join(sources))))

    def valid_ids(value: Any) -> list[str]:
        if not isinstance(value, list) or not 1 <= len(value) <= _MAX_BUSINESS_CITATIONS:
            return []
        ids = list(dict.fromkeys(aliases.get(item, item) for item in value if isinstance(item, str)))
        if len(ids) != len(value) or any(item not in evidence_by_id for item in ids):
            return []
        for item in ids:
            group = evidence_by_id[item].get("source_relation_id")
            if isinstance(group, str) and not citation_groups[group].issubset(ids):
                return []
        return ids

    summary = generated.get("summary")
    summary_ids = valid_ids(generated.get("summary_evidence_ids"))
    if not usable_prose(summary) or not summary_ids or not source_overlap(summary, summary_ids):
        if summary or generated.get("summary_evidence_ids"):
            if summary_ids:
                reject("unsupported_summary")
            else:
                reject("invalid_summary_citation")
        summary = ""
        summary_ids = []
    else:
        summary = summary.strip()[:1600]
    groups: dict[str, list[dict[str, Any]]] = {"processes": [], "rules": [], "entities": [], "relationships": []}
    for kind, max_items in (("processes", 16), ("entities", 16), ("rules", 32)):
        values = generated.get(kind)
        if not isinstance(values, list):
            if values is not None:
                reject("invalid_claim_group")
            continue
        for item in values[:max_items]:
            if not isinstance(item, dict):
                reject("invalid_claim")
                continue
            ids = valid_ids(item.get("evidence_ids"))
            if not ids:
                reject("invalid_claim_citation")
                continue
            if kind in {"processes", "entities"}:
                title, statement = item.get("title"), item.get("statement")
                if not usable_prose(title) or not usable_prose(statement):
                    reject("invalid_claim_prose")
                    continue
                if not source_overlap(statement, ids, title=title):
                    reject("unsupported_claim")
                    continue
                if kind == "entities":
                    name_terms = [word for word in re.findall(r"[^\W\d_]+", title)
                                  if word.casefold() not in {"the", "and", "for", "with", "from", "this", "that", "if", "an", "of", "to", "in", "is"}]
                    if not source_overlap(" ".join(name_terms), ids, minimum=2):
                        reject("unsupported_entity_title")
                        continue
                groups[kind].append({
                    "title": title.strip()[:160], "statement": statement.strip()[:500],
                    "evidence_ids": ids,
                })
            else:
                statement = item.get("statement")
                if not usable_prose(statement):
                    reject("invalid_claim_prose")
                    continue
                if not source_overlap(statement, ids):
                    reject("unsupported_claim")
                    continue
                groups[kind].append({"statement": statement.strip()[:500], "evidence_ids": ids})
    entity_titles = {item["title"].casefold(): item["title"] for item in groups["entities"]}
    relationships = generated.get("relationships")
    if isinstance(relationships, list):
        for item in relationships[:16]:
            if not isinstance(item, dict):
                reject("invalid_relationship")
                continue
            start, end, statement = item.get("source_entity"), item.get("target_entity"), item.get("statement")
            ids = valid_ids(item.get("evidence_ids"))
            if not (isinstance(start, str) and isinstance(end, str) and ids and usable_prose(statement)):
                reject("invalid_relationship_citation_or_prose")
                continue
            start, end = start.strip().casefold(), end.strip().casefold()
            if (start == end or start not in entity_titles or end not in entity_titles
                    or not source_overlap(entity_titles[start], ids, minimum=2)
                    or not source_overlap(entity_titles[end], ids, minimum=2)
                    or not source_overlap(statement, ids)
                    # Separate mentions do not establish a relationship. Require
                    # one cited excerpt to contain both endpoints and the claim.
                    or not any(source_overlap(entity_titles[start], [eid], minimum=2)
                               and source_overlap(entity_titles[end], [eid], minimum=2)
                               and source_overlap(statement, [eid]) for eid in ids)):
                reject("unsupported_relationship")
                continue
            groups["relationships"].append({"source_entity": entity_titles[start], "target_entity": entity_titles[end],
                                            "statement": statement.strip()[:500], "evidence_ids": ids})
    elif relationships is not None:
        reject("invalid_relationship_group")
    generated_claims = bool(summary or any(groups.values()))
    return finish({
        "status": "generated_draft" if generated_claims else "evidence_only",
        "epistemic_class": "llm_draft",
        "coverage": evidence_inventory.get("coverage", {}),
        "summary": summary,
        "summary_evidence_ids": summary_ids,
        **groups,
        "evidence": evidence,
    })


def _business_logic_failure_code(result: dict[str, Any]) -> str:
    """Expose only a bounded machine error code, never provider error text."""
    for key in ("error_code", "validation_reason", "stop_reason"):
        value = result.get(key)
        if isinstance(value, str):
            code = value.strip().lower()
            if re.fullmatch(r"[a-z0-9_]{1,64}", code):
                return code
    return "unspecified"


def _record_business_logic_validation_diagnostics(progress: dict[str, Any], draft: dict[str, Any]) -> None:
    counts = draft.get("validation_rejection_counts")
    if not isinstance(counts, dict):
        return
    rejected = sum(value for value in counts.values() if type(value) is int and value > 0)
    code = draft.get("validation_failure_code")
    if isinstance(code, str) and code in {"claim_validation_rejected", "no_supported_claims", "empty_model_output"}:
        progress["last_validation_failure_code"] = code
    if rejected:
        previous = progress.get("validation_rejected_claims")
        previous = previous if type(previous) is int and previous > 0 else 0
        progress["validation_rejected_claims"] = min(999999, previous + rejected)


def _business_logic_cited_ids(draft: dict[str, Any]) -> set[str]:
    cited = set(draft.get("summary_evidence_ids", []))
    for group in ("rules", "processes", "entities", "relationships"):
        for claim in draft.get(group, []):
            cited.update(claim.get("evidence_ids", []))
    return cited


def _business_route_alias(value: Any) -> str | None:
    """Expose a bounded route alias, not a model artifact identity."""
    if (not isinstance(value, str) or not value or value.strip() != value
            or any(ord(char) < 32 or ord(char) == 127 for char in value)):
        return None
    try:
        return value if len(value.encode("utf-8")) + value.count('"') + value.count("\\") <= 128 else None
    except UnicodeEncodeError:
        return None


_BUSINESS_RECEIPT_COUNTERS = ("confirmed_responses", "supplied_evidence_occurrences",
                              "validated_claim_occurrences", "newly_retained_citations")


def _valid_business_receipt_counter(value: Any) -> bool:
    return type(value) is int and 0 <= value <= 65535


def _valid_business_synthesis_receipt(value: object) -> TypeGuard[dict[str, Any]]:
    if (not isinstance(value, dict) or set(value) != {
            "version", "prompt_version", "prior_attribution_unknown", "attribution_incomplete",
            "unattributed_responses", "routes", "generation_coverage", *_BUSINESS_RECEIPT_COUNTERS}
            or type(value.get("version")) is not int or value["version"] != 1
            or type(value.get("prompt_version")) is not int or value["prompt_version"] != PROJECT_PROMPT_VERSION
            or type(value.get("prior_attribution_unknown")) is not bool
            or type(value.get("attribution_incomplete")) is not bool
            or not all(_valid_business_receipt_counter(value.get(key)) for key in
                       (*_BUSINESS_RECEIPT_COUNTERS, "unattributed_responses"))):
        return False
    rows = value.get("routes")
    if (not isinstance(rows, list) or len(rows) > 4 or not all(
        isinstance(row, dict) and set(row) == {"requested_model", "execution_model", *_BUSINESS_RECEIPT_COUNTERS}
        and all(row.get(key) is None or _business_route_alias(row[key]) == row[key]
                for key in ("requested_model", "execution_model"))
        and all(_valid_business_receipt_counter(row.get(key)) for key in _BUSINESS_RECEIPT_COUNTERS)
        for row in rows
    )):
        return False
    if (len({(row["requested_model"], row["execution_model"]) for row in rows}) != len(rows)
            or any(sum(row[key] for row in rows) > value[key] for key in _BUSINESS_RECEIPT_COUNTERS)
            or value["unattributed_responses"] > value["confirmed_responses"]):
        return False
    coverage = value.get("generation_coverage")
    return (isinstance(coverage, dict) and set(coverage) == {
        "inventory_evidence_count", "retained_cited_evidence_count", "uncited_evidence_count"}
        and all(type(count) is int and 0 <= count <= 64 for count in coverage.values())
        and coverage["retained_cited_evidence_count"] + coverage["uncited_evidence_count"] == coverage["inventory_evidence_count"]
        and value["newly_retained_citations"] <= coverage["retained_cited_evidence_count"])

def _business_generation_completed(result: dict[str, Any]) -> bool:
    """Only a confirmed, complete response can contribute model draft claims."""
    return (result.get("success") is True and _completed_cache_result(result)
            and not file_card_outcome_uncertain(result)
            and ("_business_response_complete" not in result or result["_business_response_complete"] is True)
            and not (isinstance(result.get("prompt_budget"), dict)
                     and result["prompt_budget"].get("truncated") is True))


def _record_business_synthesis_receipt(
    draft: dict[str, Any], requested_model: str, result: dict[str, Any],
    supplied_ids: set[str], validated: dict[str, Any], cited_before: set[str],
    cited_after: set[str], *, resumed: bool = False,
) -> None:
    """Summarize confirmed generation-time attribution without recording prompts."""
    if not _business_generation_completed(result):
        return
    previous = draft.get("synthesis_receipt")
    if _valid_business_synthesis_receipt(previous):
        receipt = previous
    else:
        receipt = {"version": 1, "prompt_version": PROJECT_PROMPT_VERSION,
                   "prior_attribution_unknown": resumed or previous is not None,
                   "attribution_incomplete": resumed or previous is not None,
                   "unattributed_responses": 0, "routes": [],
                   **dict.fromkeys(_BUSINESS_RECEIPT_COUNTERS, 0)}
        draft["synthesis_receipt"] = receipt
    requested = _business_route_alias(requested_model)
    selected = _business_route_alias(result.get("_business_execution_model", result.get("model")))
    counts = {
        "confirmed_responses": 1,
        "supplied_evidence_occurrences": len(supplied_ids),
        "validated_claim_occurrences": int(bool(validated.get("summary"))) + sum(
            len(validated[group]) for group in ("rules", "processes", "entities", "relationships")
            if isinstance(validated.get(group), list)
        ),
        "newly_retained_citations": len((cited_after - cited_before).intersection(supplied_ids)),
    }

    def increment(target: dict[str, Any], key: str, amount: int) -> None:
        total = target[key] + amount
        if total > 65535:
            receipt["attribution_incomplete"] = True
        target[key] = min(65535, total)

    for key, amount in counts.items():
        increment(receipt, key, amount)
    route = next((row for row in receipt["routes"]
                  if row.get("requested_model") == requested and row.get("execution_model") == selected), None)
    if route is None and len(receipt["routes"]) < 4:
        route = {"requested_model": requested, "execution_model": selected,
                 **dict.fromkeys(_BUSINESS_RECEIPT_COUNTERS, 0)}
        receipt["routes"].append(route)
    if requested is None or selected is None or route is None:
        receipt["attribution_incomplete"] = True
        increment(receipt, "unattributed_responses", 1)
    if route is not None:
        for key, amount in counts.items():
            increment(route, key, amount)
    # This describes the retained model-cited source coverage at generation,
    # before deterministic fallbacks or read-time freshness filtering.
    inventory_ids = {item["id"] for item in draft.get("evidence", [])
                     if isinstance(item, dict) and isinstance(item.get("id"), str)}
    cited_count = len(cited_after.intersection(inventory_ids))
    receipt["generation_coverage"] = {"inventory_evidence_count": len(inventory_ids),
                                      "retained_cited_evidence_count": cited_count,
                                      "uncited_evidence_count": len(inventory_ids) - cited_count}


def _finalize_project_business_logic_page(
    draft: dict[str, Any], evidence: list[dict[str, Any]], *, failed: int,
    stop_reason: str | None, max_citation_retries: int = 2,
) -> dict[str, Any]:
    """Keep exhausted citation coverage visible as partial, never generated-complete."""
    draft.pop("_processed_ids", None)
    draft["failed_evidence_count"] = failed
    for group in ("rules", "processes", "entities", "relationships"):
        draft.setdefault(group, [])
    cited = _business_logic_cited_ids(draft)
    draft["uncited_evidence_count"] = sum(item["id"] not in cited for item in evidence)

    if failed:
        draft["synthesis_error"] = "page_generation_incomplete"
        if stop_reason:
            draft["synthesis_stop_reason"] = stop_reason
        has_claims = bool(draft.get("summary") or any(
            draft.get(group) for group in ("rules", "processes", "entities", "relationships")
        ))
        draft["status"] = "partial_evidence" if has_claims else "evidence_only"
    elif draft["uncited_evidence_count"]:
        if int(draft.get("citation_retry_round") or 0) < max_citation_retries:
            # Resume from uncited sources and retain already grounded claims.
            draft["status"] = "in_progress"
            draft["citation_retry_round"] = int(draft.get("citation_retry_round") or 0) + 1
            draft["_processed_ids"] = sorted(cited)
        else:
            draft["synthesis_error"] = "citation_coverage_incomplete"
            draft["synthesis_stop_reason"] = ("citation_no_progress" if stop_reason == "citation_no_progress"
                                              else "citation_retry_limit")
            has_claims = bool(draft.get("summary") or any(
                draft.get(group) for group in ("rules", "processes", "entities", "relationships")
            ))
            draft["status"] = "partial_evidence" if has_claims else "evidence_only"
    else:
        draft.pop("_processed_ids", None)
        draft["status"] = "generated_draft"
    return draft


def _source_business_logic_candidates(inventory: dict[str, Any], *, per_kind_limit: int | None = None) -> dict[str, Any]:
    """Expose source observations for each claim kind missing from synthesis."""
    def existing(key: str) -> list[object]:
        value = inventory.get(key)
        return list(value) if isinstance(value, list) else []

    rules, processes = existing("rules"), existing("processes")
    entities, relationships = existing("entities"), existing("relationships")
    mixed = bool(inventory.get("summary") or rules or processes or entities or relationships)
    added = False
    seen: set[tuple[str, str]] = set()
    represented_claims: dict[str, set[str]] = {"business_rule": set(), "process": set()}
    for claim_kind, claims in (("business_rule", rules), ("process", processes)):
        for claim in claims:
            if not isinstance(claim, dict):
                continue
            statement = claim.get("statement")
            if isinstance(statement, str) and statement.strip():
                seen.add((claim_kind, statement.strip().casefold()))
            refs = claim.get("evidence_ids")
            if isinstance(refs, list):
                represented_claims[claim_kind].update(ref for ref in refs if isinstance(ref, str))
    for item in inventory.get("evidence", []):
        if not isinstance(item, dict):
            continue
        if item.get("source_kind") == "test_observation":
            continue
        kind, statement, evidence_id = item.get("kind"), item.get("statement"), item.get("id")
        if (kind not in {"business_rule", "process", "entity"} or not isinstance(statement, str)
                or not statement.strip() or not isinstance(evidence_id, str) or not evidence_id):
            continue
        identity = (kind, statement.strip().casefold())
        if identity in seen:
            continue
        seen.add(identity)
        if evidence_id in represented_claims.get(kind, set()):
            continue
        marker = {"source_candidate": True}
        if kind == "business_rule" and len(rules) < (32 if per_kind_limit is None else per_kind_limit):
            rules.append({"statement": statement.strip()[:500], "evidence_ids": [evidence_id], **marker})
            added = True
        elif kind == "process" and len(processes) < (16 if per_kind_limit is None else per_kind_limit):
            processes.append({"title": statement.strip()[:160], "statement": statement.strip()[:500],
                              "evidence_ids": [evidence_id], **marker})
            added = True
        elif (kind == "entity" and isinstance(item.get("title"), str) and item["title"].strip()
              and not any(isinstance(entity, dict) and entity.get("title") == item["title"] for entity in entities)
              and len(entities) < (16 if per_kind_limit is None else per_kind_limit)):
            entities.append({"title": item["title"].strip()[:160], "statement": statement.strip()[:500],
                             "evidence_ids": [evidence_id], **marker})
            added = True
    # Resolve only exact declared table names. Unqualified or ambiguous references
    # remain observations until a reviewer supplies the intended entity mapping.
    titles = {entity.get("title") for entity in entities if isinstance(entity, dict) and isinstance(entity.get("title"), str)}
    table_ids: dict[str, set[str]] = {}
    for item in inventory.get("evidence", []):
        if (isinstance(item, dict) and item.get("source_kind") == "sql_table"
                and isinstance(item.get("title"), str) and isinstance(item.get("id"), str)):
            table_ids.setdefault(item["title"], set()).add(item["id"])
    represented = {ref for relation in relationships if isinstance(relation, dict)
                   and isinstance(relation.get("evidence_ids"), list)
                   for ref in relation["evidence_ids"] if isinstance(ref, str)}
    # Direct syntax links carry a complete group of source excerpts. Keep the
    # endpoints and the link together even when model synthesis is unavailable.
    direct_groups: dict[str, list[dict[str, Any]]] = {}
    for item in inventory.get("evidence", []):
        if (isinstance(item, dict) and isinstance(item.get("source_relation_id"), str)
                and item.get("retrieval_hint") in {
                    "direct_python_link", "direct_javascript_link", "direct_csharp_link",
                    "direct_rust_link", "direct_go_link", "direct_php_link",
                }):
            direct_groups.setdefault(item["source_relation_id"], []).append(item)
    entity_limit = 16 if per_kind_limit is None else per_kind_limit
    relation_limit = 16 if per_kind_limit is None else per_kind_limit
    linked_endpoints = {(item.get("source_entity"), item.get("target_entity"), item.get("statement"))
                        for item in relationships if isinstance(item, dict)
                        and all(isinstance(item.get(key), str) for key in
                                ("source_entity", "target_entity", "statement"))}
    for group in direct_groups.values():
        relation = group[0].get("source_relation")
        if not isinstance(relation, dict):
            continue
        source, target = relation.get("source_entity"), relation.get("target_entity")
        statement = group[0].get("statement")
        refs = [item.get("id") for item in group]
        if (not isinstance(source, str) or not source or not isinstance(target, str) or not target
                or not isinstance(statement, str) or not statement
                or not all(isinstance(ref, str) and ref for ref in refs)
                or source == target or max(len(source), len(target)) > 160
                or any(item.get("source_relation") != relation or item.get("statement") != statement for item in group)
                or any(ref in represented for ref in refs)
                or (source, target, statement[:500]) in linked_endpoints
                or len(relationships) >= relation_limit):
            continue
        missing = [title for title in (source, target) if title not in titles]
        if len(entities) + len(missing) > entity_limit:
            continue
        for title in missing:
            entities.append({"title": title, "statement": f"Source symbol {title}.",
                             "evidence_ids": list(refs), "source_candidate": True})
            titles.add(title)
        relationships.append({"source_entity": source, "target_entity": target,
                              "statement": statement[:500], "evidence_ids": list(refs),
                              "source_candidate": True})
        represented.update(refs)
        linked_endpoints.add((source, target, statement[:500]))
        added = True
    for item in inventory.get("evidence", []):
        if not isinstance(item, dict) or item.get("source_kind") != "sql_foreign_key":
            continue
        source, target, statement, evidence_id = (item.get(key) for key in ("source_entity", "target_entity", "statement", "id"))
        if (not isinstance(source, str) or not source or not isinstance(target, str) or not target
                or not isinstance(statement, str) or not statement
                or not isinstance(evidence_id, str) or not evidence_id
                or source not in titles or target not in titles or ("relationship", statement.casefold()) in seen
                or evidence_id in represented or len(table_ids.get(source, ())) != 1 or len(table_ids.get(target, ())) != 1
                or len(relationships) >= (16 if per_kind_limit is None else per_kind_limit)):
            continue
        seen.add(("relationship", statement.casefold()))
        relationships.append({"source_entity": source, "target_entity": target, "statement": statement[:500],
                              "evidence_ids": list(dict.fromkeys([evidence_id, *table_ids[source], *table_ids[target]])),
                              "source_candidate": True})
        added = True
    if not added:
        return inventory
    if mixed:
        return {**inventory, "rules": rules, "processes": processes, "entities": entities, "relationships": relationships}
    return {**inventory, "status": "source_candidates", "generation_method": "source_candidates",
            "summary": "", "summary_evidence_ids": [], "rules": rules, "processes": processes, "entities": entities, "relationships": relationships}


def _business_logic_page_digest(inventory: dict[str, Any]) -> str:
    from . import preprocess as services_module

    digest: str = services_module.stable_hash({
        "version": PROJECT_PROMPT_VERSION, "evidence": inventory.get("evidence", []),
    })
    return digest


def _merge_business_logic_claims(target: list[dict[str, Any]], incoming: list[dict[str, Any]]) -> None:
    """Combine identical claims while preserving the per-claim citation bound."""
    for claim in incoming:
        keys = ("title", "statement", "source_entity", "target_entity")
        identity = tuple(claim.get(key) for key in keys)
        for existing in target:
            if tuple(existing.get(key) for key in keys) != identity:
                continue
            ids = list(dict.fromkeys(existing["evidence_ids"] + claim["evidence_ids"]))
            if len(ids) <= 12:
                existing["evidence_ids"] = ids
                break
        else:
            target.append(claim)


def _business_logic_terms(text: str) -> set[str]:
    return {word for word in re.findall(r"[^\W_]+", text.casefold(), re.UNICODE) if len(word) >= 2}


def _business_logic_query_terms(text: str) -> set[str]:
    """Remove conversational scaffolding from a lexical search request."""
    stopwords = {
        "how", "what", "which", "why", "does", "do", "is", "are", "the", "a", "an",
        "of", "for", "in", "to", "and", "work", "works", "happens", "when",
        "jak", "jaký", "jaká", "jaké", "jaky", "jaka", "jake", "co", "proč", "proc",
        "je", "jsou", "se", "ve", "na", "pro", "od", "do", "až", "az", "funguje", "fungují", "funguji",
    }
    return _business_logic_terms(text) - stopwords


def _business_logic_draft_terms(path: str, draft: dict[str, Any]) -> set[str]:
    parts = [path, str(draft.get("summary") or "")]
    for group in ("rules", "processes", "entities", "relationships"):
        for item in draft.get(group, []):
            if isinstance(item, dict):
                parts.extend(str(item.get(key) or "") for key in ("title", "statement", "source_entity", "target_entity"))
    return _business_logic_terms(" ".join(parts))


def _refresh_project_business_logic_freshness(root: str, generated: Any, *, deadline: float | None = None) -> dict[str, Any] | None:
    """Retain only claims whose complete citation set still matches its sources."""
    from .source_slice import locate_source_quotes
    from time import monotonic

    if not isinstance(generated, dict) or generated.get("epistemic_class") != "llm_draft":
        return None
    evidence = generated.get("evidence")
    if not isinstance(evidence, list) or not evidence:
        return None
    by_path: dict[str, list[tuple[int, dict[str, Any], str, str]]] = {}
    checked: list[dict[str, Any] | None] = [None] * min(len(evidence), 64)
    fresh = len(evidence) <= 64
    for index, item in enumerate(evidence[:64]):
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not item["id"]:
            fresh = False
            continue
        source = item.get("source")
        if not isinstance(source, dict):
            fresh = False
            continue
        path, digest, quote = source.get("path"), source.get("content_digest"), source.get("quote")
        if (not isinstance(path, str) or not path or not isinstance(digest, str) or not digest
                or not isinstance(quote, str) or not quote):
            fresh = False
            continue
        by_path.setdefault(path, []).append((index, item, digest, quote))
    # Hash each source file once and locate all of its cited quotes in one call.
    # This keeps overview-query freshness checks bounded when a model cites many
    # rules from the same large source file.
    for path, group in by_path.items():
        if deadline is not None and monotonic() >= deadline:
            fresh = False
            break
        expected_digest = group[0][2]
        same_digest = all(item[2] == expected_digest for item in group)
        located = locate_source_quotes(
            root, path, [item[3] for item in group], expected_file_sha256=expected_digest,
        ) if same_digest else {}
        matches = located.get("matches") if isinstance(located, dict) else None
        for offset, (index, item, _digest, _quote) in enumerate(group):
            item_copy = dict(item)
            item_copy["freshness"] = (
                "matching_source"
                if same_digest and located.get("success") is True
                and located.get("relative_path") == path
                and isinstance(matches, list) and offset < len(matches)
                and matches[offset] is not None
                else "stale_or_unavailable"
            )
            if item_copy["freshness"] != "matching_source":
                fresh = False
            checked[index] = item_copy
    checked_rows = [item for item in checked if item is not None]
    ids = [row["id"] for row in checked_rows]
    if len(checked_rows) != len(evidence) or len(set(ids)) != len(ids):
        fresh = False
    result = dict(generated)
    result["evidence"] = checked_rows
    result["freshness"] = "matching_sources" if fresh and len(checked_rows) == len(evidence) else "stale_or_unavailable"
    if result["freshness"] != "matching_sources":
        matching = {row["id"] for row in checked_rows if row["freshness"] == "matching_source"
                    and ids.count(row["id"]) == 1} if len(evidence) <= 64 else set()
        # A syntax link is an indivisible set of excerpts. If any member
        # changed, surviving excerpts cannot support a reconstructed link.
        relation_members: dict[str, list[Any]] = {}
        for item in evidence:
            if isinstance(item, dict) and isinstance(item.get("source_relation_id"), str):
                relation_members.setdefault(item["source_relation_id"], []).append(item.get("id"))
        for members in relation_members.values():
            if any(not isinstance(member, str) or member not in matching for member in members):
                matching.difference_update(member for member in members if isinstance(member, str))

        def supported(refs: Any) -> bool:
            return (isinstance(refs, list) and bool(refs)
                    and all(isinstance(ref, str) and ref in matching for ref in refs))

        result["evidence"] = [row for row in checked_rows if row["id"] in matching]
        if not supported(result.get("summary_evidence_ids")):
            result.update(summary="", summary_evidence_ids=[])
        for key in ("processes", "rules", "entities", "relationships"):
            values = result.get(key)
            result[key] = [item for item in values if isinstance(item, dict) and supported(item.get("evidence_ids"))] if isinstance(values, list) else []
        titles = {item.get("title", "").casefold() for item in result["entities"] if isinstance(item.get("title"), str)}
        result["relationships"] = [item for item in result["relationships"]
                                   if isinstance(item.get("source_entity"), str) and isinstance(item.get("target_entity"), str)
                                   and item["source_entity"].casefold() in titles and item["target_entity"].casefold() in titles]
        has_claims = bool(result.get("summary") or any(result[key] for key in ("processes", "rules", "entities", "relationships")))
        result.update(status="partial_evidence" if has_claims else "stale_evidence",
                      stale_evidence_count=len(evidence) - len(matching),
                      synthesis_error="source_evidence_stale_or_unavailable")
    if result.get("status") in {"generated_draft", "partial_evidence"}:
        # A generated claim can cover only part of a source file. Keep the
        # remaining grounded observations visible as explicitly marked candidates.
        result = _source_business_logic_candidates(result, per_kind_limit=64)
    elif result.get("status") == "stale_evidence" and result["evidence"]:
        # All generated claims may have been invalidated while other source
        # observations still match. Retain those without concealing staleness.
        candidates = _source_business_logic_candidates(result, per_kind_limit=64)
        if candidates.get("status") == "source_candidates":
            result = {**candidates, "status": "partial_evidence"}
    return result


class PreprocessCardsMixin(PreprocessState):
    def _scheduled_input_limits(self, estimate: int, models: list[str], calls: int, *,
                                source: str, max_tokens: int, resident_context: int | None = None) -> dict[str, int]:
        """Settle measured backend input within the existing context/host ceilings.

        A character-based estimate is a reservation, not the tokenizer's exact
        usage. A server-owned card job must allow settlement within its admitted
        model context. Caller-owned ledgers never use this helper.
        """
        from .model_policy import ModelExecutionPolicy
        from .request_budget import DEFAULT_INPUT_PER_CALL_LIMIT, DEFAULT_INPUT_TOTAL_LIMIT
        operator = self.config.get("execution_budget", {}).get("limits", {})
        context_limit = max(estimate, resident_context or 0)
        worker = getattr(self, "background_gpu", None)
        policies = [ModelExecutionPolicy(self.config)]
        for name in ("policy", "cpu_policy"):
            policy = getattr(worker, name, None)
            if isinstance(policy, ModelExecutionPolicy):
                policies.append(policy)
        for model in dict.fromkeys(model for model in models if model):
            for policy in policies:
                profile = policy.profile(model, role=source.removeprefix("preprocess:"),
                                         task_strategy="background", background=True,
                                         input_tokens=estimate, output_tokens=max_tokens)
                context_limit = max(context_limit, profile.max_ctx)
        per_call = min(context_limit, int(operator.get("max_input_tokens_per_call", DEFAULT_INPUT_PER_CALL_LIMIT)))
        aggregate = min(per_call * calls, int(operator.get("max_input_tokens", DEFAULT_INPUT_TOTAL_LIMIT)))
        return {"max_input_tokens_per_call": per_call, "max_input_tokens": aggregate}

    @staticmethod
    def _derived_epistemic_class(inputs: list[dict[str, Any]]) -> str:
        trusted = {"deterministic_fact", "source_verified_fact"}
        if not inputs:
            return "llm_draft"
        for item in inputs:
            card = item.get("card")
            if not isinstance(card, dict):
                card = item
            if not isinstance(card, dict) or card.get("epistemic_class") not in trusted:
                return "llm_draft"
        return "deterministic_fact"

    def _run_background_generate(
        self, model: str, prompt: str, system: str, schema: Any, max_tokens: int, source: str,
        *, allow_model_fallback: bool = False, resident_basalt_only: bool = False,
    ) -> dict[str, Any]:
        from .config import NAMED_PREPROCESSING_PROFILE_HOLD, named_preprocessing_profile_declared

        if named_preprocessing_profile_declared(self.config):
            return {"success": False, "operation_not_started": True, "request_not_sent": True,
                    "terminal": True, "retryable": False,
                    "error_code": "preprocessing_speculative_profile_unqualified",
                    "error": NAMED_PREPROCESSING_PROFILE_HOLD}
        from . import preprocess as services_module
        from .request_budget import ExecutionBudget, current_execution_budget, execution_budget_scope
        from .basalt_profiles import experimental_mini, mini_plain_predispatch_rejection

        if experimental_mini(model):
            rejection: dict[str, Any] = mini_plain_predispatch_rejection(
                "Experimental MiniCPM admits only plain text, not structured preprocessing"
            )
            return rejection
        if current_execution_budget() is None:
            # Scheduled module/project work has no interactive request budget.
            # Reserve one bounded call using its actual output contract, as file
            # cards do. Existing caller budgets and operator limits still apply.
            input_limit = model_input_tokens({"prompt": prompt, "system": system, "format": schema}) + 32
            limits = {
                "timeout_seconds": min(float(self.cfg.get("background_request_timeout_seconds", 300)),
                                       float(self.config.get("server", {}).get("request_timeout_seconds", 300))),
                "max_model_calls": 1,
                **self._scheduled_input_limits(input_limit, [model], 1, source=source, max_tokens=int(max_tokens)),
                "max_output_tokens": int(max_tokens),
                "max_retries": 0, "max_model_switches": 0,
            }
            operator_limits = self.config.get("execution_budget", {}).get("limits", {})
            for name, value in operator_limits.items():
                if name in limits and type(value) in (int, float):
                    limits[name] = min(limits[name], value)
            budget = ExecutionBudget.from_request(self.config, {"execution_budget": limits})
            with execution_budget_scope(budget):
                return self._run_background_generate(model, prompt, system, schema, max_tokens, source,
                                                     allow_model_fallback=allow_model_fallback, resident_basalt_only=resident_basalt_only)
        from .operational_mode import load_operational_mode, operational_mode_gate_error, preprocessing_mode_ready
        from .scheduler import (
            QueueFullError, SchedulerAdmissionTimeoutError, SchedulerCancelledError, SchedulerTimeoutError,
        )

        state_dir = getattr(self, "state_dir", None) or self.config.get("server", {}).get("state_dir")
        mode = None
        if state_dir is not None:
            try:
                mode = load_operational_mode(state_dir)
            except Exception:
                mode = None
        prep_cfg = self.config.get("preprocessing", {})
        active_cpu_fallback = (
            mode is not None
            and not mode.degraded
            and mode.mode == "active"
            and isinstance(prep_cfg, dict)
            and bool(prep_cfg.get("cpu_runs_during_foreground", False))
            and bool(getattr(self.background_gpu, "cpu_fallback_enabled", False))
        )
        if (
            state_dir is not None
            and (
                mode is None
                or mode.degraded
                or (mode.mode != "active" and not preprocessing_mode_ready(state_dir, mode))
            )
            and not active_cpu_fallback
        ):
            gate_error: dict[str, object] | None = operational_mode_gate_error(mode, "preprocess")
            if gate_error is not None:
                return gate_error
        if active_cpu_fallback:
            yielded = self._stop.is_set() or self._paused.is_set() or not self._background_work_allowed()
        else:
            yielded = self._gpu_yield()
        if yielded:
            return {"success": False, "preempted": True, "error": "foreground work pending"}

        # Local AI production path: a dedicated Ollama server owns the small background
        # model only after the foreground GPU has been idle long enough. Embeddings
        # and reranking never enter this path.
        worker_enabled, cpu_enabled, worker_ready, native_pending = _background_worker_state(self.background_gpu, model)
        worker_model = getattr(self.background_gpu, "model", model) if self.background_gpu is not None else model
        supports_model = getattr(self.background_gpu, "supports_preprocessing_model", None)
        dedicated_model = model == worker_model or (callable(supports_model) and supports_model(model) is True)
        if (not resident_basalt_only and self.background_gpu is not None and dedicated_model
                and (worker_enabled or cpu_enabled or worker_ready or active_cpu_fallback or native_pending)):
            # A configured CPU-only lane is still the owner during cooldown;
            # do not accidentally dispatch its work on the foreground runtime.
            if cpu_enabled and not worker_enabled and not worker_ready:
                return {"success": False, "preempted": True, "idle_wait": True,
                        "operation_not_started": True, "request_not_sent": True, "retryable": True,
                        "error_code": "background_capacity_deferred",
                        "error": "Waiting for preprocessing CPU model or resources"}
            if native_pending and not worker_ready:
                return {"success": False, "preempted": True, "idle_wait": True,
                        "operation_not_started": True, "request_not_sent": True, "retryable": True,
                        "error_code": "background_capacity_deferred",
                        "error": "Waiting for registered native preprocessing model artifacts"}
            try:
                result = self.background_gpu.generate(
                    prompt=prompt, system=system, schema=schema, max_tokens=int(max_tokens), source=source,
                    preprocessing=True, temperature=0.2,
                    **({"model": model} if model != worker_model else {}),
                )
            except (services_module._RetryablePreprocessingError, services_module._NonRetryablePreprocessingError):
                raise
            except Exception as exc:
                self._record_model_failure_trace(model, prompt, system, schema, max_tokens, source, exc)
                return {"success": False, "model": model, "outcome_unknown": True,
                        "terminal": True, "retryable": False, "error_code": "backend_outcome_unknown",
                        "error": "Background generation did not return a confirmed result"}
            if not isinstance(result, dict) or not result:
                result = {"success": False, "model": model, "outcome_unknown": True,
                          "terminal": True, "retryable": False, "error_code": "backend_outcome_unknown",
                          "error": "Background generation did not return a confirmed result"}
            if result.get("success") is not True:
                self._record_model_failure_trace(model, prompt, system, schema, max_tokens, source, result)
            return result

        generate = getattr(getattr(self, "services", None), "_generate", None)
        if callable(generate):
            try:
                result = generate(
                    model, prompt, system, int(max_tokens), 0.2,
                    source=source, priority=0, internal=True, use_cache=False, format=schema,
                    request_timeout_seconds=float(self.cfg.get("background_request_timeout_seconds", 300)),
                    # Card retries belong to this explicit bounded role graph,
                    # never the generic foreground model fallback chain.
                    allow_model_fallback=False,
                    route=preprocessing_generation_route(source),
                    **({"resident_basalt_only": True} if resident_basalt_only else {}),
                )
            except (services_module._RetryablePreprocessingError, services_module._NonRetryablePreprocessingError):
                raise
            except Exception as exc:
                self._record_model_failure_trace(model, prompt, system, schema, max_tokens, source, exc)
                return {"success": False, "model": model, "outcome_unknown": True,
                        "terminal": True, "retryable": False, "error_code": "backend_outcome_unknown",
                        "error": "Background generation did not return a confirmed result"}
            # Preserve execution state before projecting the provider response
            # into a card. Parsing JSON must never erase uncertainty or truncation.
            if not isinstance(result, dict) or not result:
                return {"success": False, "model": model, "outcome_unknown": True,
                        "terminal": True, "retryable": False, "error_code": "backend_outcome_unknown",
                        "error": "Background generation did not return a confirmed result"}
            if (file_card_outcome_uncertain(result) or result.get("cancelled")
                    or result.get("preempted") or result.get("output_truncated") is True
                    or result.get("stop_reason") == "length"):
                projected = {**result, "success": False, "model": result.get("model", model)}
                if result.get("stop_reason") == "length":
                    projected["output_truncated"] = True
                return projected
            if resident_basalt_only and _warm_card_unstarted(result):
                return result
            if result.get("error_code") == "model_circuit_open":
                self._record_model_failure_trace(model, prompt, system, schema, max_tokens, source, result)
                retry_after = result.get("retry_after_seconds", 60.0)
                raise services_module._RetryablePreprocessingError(
                    f"preprocessing model circuit is open: {model}",
                    retry_after_seconds=float(retry_after),
                    error_code="model_circuit_open",
                )
            if not result.get("success"):
                self._record_model_failure_trace(model, prompt, system, schema, max_tokens, source, result)
                return result
            generated_text = str(result.get("text", "")).strip()
            try:
                data = services_module._parse_generated_json(generated_text)
            except (TypeError, ValueError):
                self._record_model_failure_trace(
                    model, prompt, system, schema, max_tokens, source,
                    {"error": "preprocessing model returned invalid JSON", "error_code": "invalid_preprocess_json", "response": result},
                )
                return {
                    "success": False, "model": result.get("model", model),
                    "error": "preprocessing model returned invalid JSON",
                    "error_code": "invalid_preprocess_json",
                }
            if not isinstance(data, dict):
                self._record_model_failure_trace(
                    model, prompt, system, schema, max_tokens, source,
                    {"error": "preprocessing model returned a non-object card", "error_code": "invalid_preprocess_json", "response": result},
                )
                return {
                    "success": False, "model": result.get("model", model),
                    "error": "preprocessing model returned a non-object card",
                    "error_code": "invalid_preprocess_json",
                }
            return {
                "success": True, "model": result.get("model", model), "data": data,
                # Preserve actual returned route identity separately from the legacy
                # requested-model fallback; no model artifact attestation.
                **({"_business_execution_model": result.get("model"),
                    "_business_response_complete": _completed_cache_result(result)} if source in {
                    "preprocess:project", "preprocess:project_business_page"} else {}),
                "prompt_budget": result.get("prompt_budget"),
                "fallback_used": bool(result.get("fallback_used", False)),
            }

        if resident_basalt_only:
            unstarted: dict[str, Any] = self.scheduler._resident_basalt_unstarted()
            return unstarted

        # Defensive fallback for tests/minimal embeddings that construct the
        # preprocessor without the Local AI idle GPU worker.
        def execute() -> dict[str, services_module.Any]:
            from .budget import estimate_tokens, fit_text

            fixed_input_tokens = estimate_tokens(system) + estimate_tokens(services_module.json_dumps(schema, ensure_ascii=False))
            context_budget_factor = self.services._battery_context_budget_factor()
            profile_hint = self.services.model_policy.profile(
                model, role="background", input_tokens=estimate_tokens(prompt) + fixed_input_tokens,
                output_tokens=int(max_tokens), background=True,
                context_budget_factor=context_budget_factor,
                resource_device=resource_device_for_model(getattr(self.services, "runtime", None), model),
            )
            prompt_budget = profile_hint.prompt_budget_tokens - fixed_input_tokens
            if prompt_budget < 64:
                return {"success": False, "error": "context cannot fit the system prompt, output schema and request prompt"}
            prepared = fit_text(prompt, prompt_budget)
            payload, profile = self.services.model_policy.apply_payload(
                model,
                {
                    "model": model, "prompt": prepared.text, "system": system, "format": schema, "think": False,
                    "keep_alive": self.config.get("ollama", {}).get("keep_alive", "-1"),
                    "options": {"num_predict": int(max_tokens), "temperature": 0.2},
                },
                role="background", input_tokens=prepared.estimated_tokens + fixed_input_tokens,
                output_tokens=int(max_tokens), background=True, preserve_explicit_think=True,
                context_budget_factor=context_budget_factor,
                resource_device=resource_device_for_model(getattr(self.services, "runtime", None), model),
            )
            if prepared.estimated_tokens + fixed_input_tokens > getattr(profile, 'prompt_budget_tokens', getattr(profile_hint, 'prompt_budget_tokens', 8192)):
                return {"success": False, "error": "selected context cannot fit the prepared prompt and system input"}
            # A queued scheduler closure must recheck mode at the runtime handoff.
            if state_dir is not None:
                try:
                    mode = load_operational_mode(state_dir)
                except Exception:
                    mode = None
                # The same revision-bound readiness check used before queueing
                # must also admit the exclusive preprocessing handoff.
                rejection = (None if mode is not None and preprocessing_mode_ready(state_dir, mode)
                             else operational_mode_gate_error(mode, "preprocess"))
                if rejection is not None:
                    return {
                        **rejection,
                        "preempted": True,
                        "error_code": "operational_mode_paused",
                    }
            if self.is_paused():
                return {"success": False, "preempted": True, "error": "preprocessing paused"}
            attempt_callback = inference_attempt_callback(
                self.runtime, getattr(self, "telemetry", None), action=source, model=model,
            )
            attempt_kwargs = {"on_request_attempt": attempt_callback} if attempt_callback is not None else {}
            from .request_budget import current_execution_budget
            budget = current_execution_budget()
            ticket = budget.reserve(model, model_input_tokens(payload), int(max_tokens)) if budget is not None else None
            response = {}
            try:
                with generation_boundary(self.config, source, {"model": model, "model_override": True, "local_only": True}):
                    response = self.runtime.request_interruptible(
                        "/api/generate", payload, self.scheduler.foreground_busy,
                        timeout=float(self.cfg.get("background_request_timeout_seconds", 300)),
                        **attempt_kwargs,
                    )
            finally:
                if ticket is not None:
                    ticket.complete(
                        input_tokens=measured_usage(response, "prompt_eval_count"),
                        output_tokens=measured_usage(response, "eval_count"),
                        confirmed=response.get("done") is True and not response.get("_lah_retry_count") and not any(
                            response.get(key) for key in ("outcome_unknown", "cleanup_unconfirmed", "in_progress")
                        ),
                    )
            if file_card_outcome_uncertain(response) or response.get("preempted") or response.get("cancelled"):
                return {**response, "success": False}
            if response.get("done_reason") == "length":
                return {
                    "success": False, "model": model,
                    "error": "local model output reached its token limit",
                    "error_code": "model_output_truncated", "output_truncated": True,
                    "stop_reason": "length", "terminal": True, "retryable": False,
                    **({"_lah_backend_completed": True} if response.get("done") is True else {}),
                }
            if "error" in response or response.get("success") is False:
                return {**response, "success": False, "model": model}
            text = str(response.get("response", "")).strip()
            try:
                data = services_module._parse_generated_json(text)
            except (TypeError, ValueError):
                failure = {"error": "preprocessing model returned invalid JSON", "error_code": "invalid_preprocess_json", "response": response}
                self._record_model_failure_trace(model, prompt, system, schema, max_tokens, source, failure)
                return {"success": False, "model": model, **failure,
                        **({"_lah_backend_completed": True} if response.get("done") is True else {})}
            if not isinstance(data, dict):
                failure = {"error": "preprocessing model returned a non-object card", "error_code": "invalid_preprocess_json", "response": response}
                self._record_model_failure_trace(model, prompt, system, schema, max_tokens, source, failure)
                return {"success": False, "model": model, **failure,
                        **({"_lah_backend_completed": True} if response.get("done") is True else {})}
            return {"success": True, "model": model, "data": data,
                    **({"_business_execution_model": model,
                        "_business_response_complete": response.get("done") is True and _completed_cache_result(response)}
                       if source in {"preprocess:project", "preprocess:project_business_page"} else {}),
                    "prompt_budget": {"estimated_tokens": prepared.estimated_tokens,
                                      "original_estimated_tokens": prepared.original_tokens,
                                      "truncated": prepared.truncated},
                    "load_duration_ns": response.get("load_duration", 0)}

        try:
            scheduled: dict[str, Any] = self.scheduler.submit(
                model, source=source, execute=execute, priority=0,
                wait_timeout=float(self.cfg.get("background_scheduler_timeout_seconds", 120)), background=True,
            )
            if isinstance(scheduled, dict) and not scheduled.get("success") and not scheduled.get("preempted"):
                self._record_model_failure_trace(model, prompt, system, schema, max_tokens, source, scheduled)
            return scheduled
        except QueueFullError as exc:
            self._record_model_failure_trace(model, prompt, system, schema, max_tokens, source, exc)
            if not exc.retryable:
                raise
            raise services_module._RetryablePreprocessingError(
                f"background scheduler deferred preprocessing: {exc}",
                retry_after_seconds=30.0,
            ) from exc
        except SchedulerCancelledError as exc:
            self._record_model_failure_trace(model, prompt, system, schema, max_tokens, source, exc)
            if exc.state == "pending":
                return {"success": False, "preempted": True, "operation_not_started": True,
                        "cancelled": True, "error_code": "scheduler_caller_cancelled"}
            return {"success": False, "outcome_unknown": True, "terminal": True, "retryable": False,
                    "error_code": "scheduler_caller_cancelled",
                    "error": "Background work was dispatched and cancellation is unconfirmed"}
        except SchedulerTimeoutError as exc:
            self._record_model_failure_trace(model, prompt, system, schema, max_tokens, source, exc)
            if exc.state != "pending":
                return {"success": False, "outcome_unknown": True, "terminal": True,
                        "retryable": False, "error_code": "scheduler_caller_timeout",
                        "error": "Background work was dispatched and its result is unknown"}
            return {"success": False, "preempted": True, "retry_after_seconds": 60.0,
                    "error": "Background scheduler wait timed out before dispatch"}
        except SchedulerAdmissionTimeoutError as exc:
            self._record_model_failure_trace(model, prompt, system, schema, max_tokens, source, exc)
            return {"success": False, "preempted": True, "operation_not_started": True,
                    "retry_after_seconds": 60.0, "error": "background admission deadline expired"}
        except Exception as exc:
            self._record_model_failure_trace(model, prompt, system, schema, max_tokens, source, exc)
            # An unclassified scheduler error does not prove that dispatch failed.
            return {"success": False, "outcome_unknown": True, "terminal": True, "retryable": False,
                    "error_code": "backend_outcome_unknown",
                    "error": "Background scheduler did not confirm the result"}

    def _step_file_card(self, row: dict[str, Any]) -> bool:
        from . import preprocess as services_module
        root = str(row["root"])
        warm_only = row.get("_warm_cards_only") is True
        if warm_only and not self._warm_file_card_ready():
            return False
        from .preprocess_inventory import _inventory_current
        snapshot = row if row.get("registered_at") is not None else None
        request_generation = row.get("inventory_request_generation")

        def advance(phase: str, **values: Any) -> bool:
            if snapshot is None:
                self._set_project(root, phase=phase, **values)
                return True
            return self._set_project(
                root, phase=phase, _expected_snapshot=snapshot,
                _expected_inventory_generation=request_generation, **values,
            )

        def current(con: services_module.sqlite3.Connection) -> bool:
            return snapshot is None or _inventory_current(con, snapshot, request_generation)

        def needs_hash(con: services_module.sqlite3.Connection) -> bool:
            return con.execute(
                "SELECT 1 FROM file_refs WHERE root=? AND needs_hash=1 LIMIT 1", (root,),
            ).fetchone() is not None

        migration_paths = getattr(getattr(self, "rag", None), "chunker_migration_paths", None)
        if row.get("phase") == "files" and row.get("workspace") and callable(migration_paths):
            stale = migration_paths(root, workspace=str(row["workspace"]), limit=128)
            if stale:
                placeholders = ",".join("?" for _ in stale)
                with self._db_lock, services_module.closing(self._connect()) as con:
                    owned = con.execute(
                        f"SELECT 1 FROM file_refs WHERE root=? AND needs_hash=0 "
                        f"AND path IN ({placeholders}) LIMIT 1", (root, *stale),
                    ).fetchone()
                if owned is not None:
                    # Resume the earlier RAG phase before generating more
                    # optional cards from an obsolete chunk index.
                    return advance("rag")
        with self._db_lock, services_module.closing(self._connect()) as con:
            if not current(con):
                return False
            pending_hash = needs_hash(con)
        if pending_hash:
            return advance("hash")
        # Finish the deterministic index first. The existing deferred queue
        # schedules model enrichment for completed projects independently.
        enrich_cards = (row.get("phase") == "file_card_enrichment"
                        and self._file_card_enrichment_enabled())
        bg_cfg = self.config.get("background_gpu", {})
        batch_size = max(1, int(bg_cfg.get("file_batch_size", 64)))
        items = self._find_next_files(
            root, batch_size, enrich_cards=enrich_cards,
            focus_registered_at=row.get("registered_at") if not warm_only else None,
        )
        if not items:
            if warm_only:
                return False
            def store_oversized(con: services_module.sqlite3.Connection) -> bool:
                # The reader can yield long enough for a replacement, a forced
                # inventory, or a watcher invalidation to win the next write.
                if not current(con) or needs_hash(con):
                    return False
                oversized = con.execute(
                    "SELECT * FROM file_refs WHERE root=? AND card_key IS NULL AND size>?",
                    (root, int(self.cfg.get("file_card_max_bytes", 180000))),
                ).fetchall()
                for item in oversized:
                    content_hash = str(item["content_hash"])
                    card_key = services_module.stable_hash({"app_version": services_module.PREPROCESS_ANALYZER_VERSION, "sha": content_hash, "source": "deterministic-oversized"})
                    data = {"purpose": "oversized source file", "symbols": [], "dependencies": [], "side_effects": [], "risks": [], "tests": [], "keywords": []}
                    con.execute(
                        "INSERT OR REPLACE INTO content_cards(card_key,content_hash,model,analyzer_version,card_json,created_at,accessed_at,hits) VALUES(?,?,?,?,?,?,?,0)",
                        (card_key, content_hash, "deterministic-oversized", services_module.PREPROCESS_ANALYZER_VERSION, services_module.json_dumps(data), services_module.time.time(), services_module.time.time()),
                    )
                    con.execute("UPDATE file_refs SET card_key=?,updated_at=? WHERE root=? AND path=?", (card_key, services_module.time.time(), root, item["path"]))
                if snapshot is not None and row["phase"] == "files":
                    # Commit the ordinary handoff with its last derived cards.
                    con.execute("UPDATE projects SET phase='serena_optional',force_refresh=0,updated_at=? "
                                "WHERE root=?", (services_module.time.time(), root))
                return True

            if not self._write_retry(store_oversized):
                return False
            if row.get("phase") == "file_card_enrichment":
                return bool(self._refresh_deferred_card_summaries(row))
            if row.get("phase") == "files":
                if snapshot is None:
                    return advance("serena_optional", force_refresh=0)
                self._invalidate_status_cache()
            return True

        graph = self._role_graph()
        configured_model = self._configured_preprocessing_model()
        hierarchical = graph.hierarchical
        # All three distinct trained roles form one chain: only the target may
        # publish. For legacy one-/two-role profiles preserve existing fallback.
        stored_candidates = self._file_card_fallbacks(configured_model) if configured_model and not hierarchical else ()
        configured_candidates = self._file_card_dispatch_fallbacks(configured_model) if configured_model and not hierarchical else ()
        background_model = configured_model
        candidates = tuple(configured_candidates)
        draft_model = self._configured_preprocessing_draft_model()
        refiner_model = (graph.refiner_model or "") if hierarchical else ""
        max_configured_fallbacks = services_module.configured_model_fallback_limit(self.config)
        eligible_candidates = candidates[:max_configured_fallbacks]
        draft_system = (
            "Extract basic file-card claims as JSON with purpose, symbols, and dependencies. "
            "Do not invent facts; the source is authoritative."
        )
        if not hierarchical and draft_model not in eligible_candidates:
            draft_model = ""
        accepted_models = {background_model, *stored_candidates} if background_model else set()
        dispatch_models = {background_model, *candidates} if background_model else set()
        # Optional exact provider alias: never part of ordinary model fallback.
        warm_model = self._warm_file_card_model()
        if warm_model:
            accepted_models.add(warm_model)
            dispatch_models.add(warm_model)

        pending_tasks: list[dict[str, services_module.Any]] = []
        pending_meta: list[tuple[services_module.sqlite3.Row, str, str, dict[str, services_module.Any] | None]] = []
        progressed = False
        deferred_enrichment = False
        cached_cards: dict[tuple[str, str], str] = {}
        if not bool(row.get("force_refresh")):
            content_hashes = list(dict.fromkeys(
                str(item["content_hash"] or "") for item in items if item["content_hash"]
            ))
            cache_column = "card_key" if enrich_cards else "content_hash"
            cache_keys = [self._content_card_key(digest) for digest in content_hashes] if enrich_cards else content_hashes
            now = services_module.time.time()
            pipeline_version = self._file_card_pipeline_version() if enrich_cards else ""

            def update_cache(con: services_module.sqlite3.Connection) -> tuple[dict[tuple[str, str], str], int, bool] | None:
                if not current(con) or needs_hash(con):
                    return None
                found: dict[tuple[str, str], str] = {}
                linked_keys: list[str] = []
                stale_refs = False
                for batch in services_module.sqlite_batches(cache_keys):
                    placeholders = ",".join("?" for _ in batch)
                    cached_rows = con.execute(
                        f"""SELECT content_hash,card_key,card_json,model,analyzer_version FROM content_cards
                            WHERE analyzer_version=? AND {cache_column} IN ({placeholders})
                            ORDER BY content_hash,hits DESC""",
                        (services_module.PREPROCESS_ANALYZER_VERSION, *batch),
                    ).fetchall()
                    for cached_row in cached_rows:
                        for item in items:
                            content_hash = str(item["content_hash"] or "")
                            path = str(item["path"])
                            if str(cached_row["content_hash"]) != content_hash or not self._reusable_file_card(
                                cached_row, accepted_models, allow_deterministic=not enrich_cards,
                                root=root, path=path,
                            ):
                                continue
                            if enrich_cards:
                                con.execute(
                                    """INSERT INTO file_card_enrichment(
                                           content_hash,model,pipeline_version,status,attempts,retry_after,lease_until,last_error,updated_at
                                       ) VALUES(?,?,?,'complete',0,0,0,NULL,?)
                                       ON CONFLICT(content_hash,model,pipeline_version) DO UPDATE SET
                                           status='complete',lease_until=0,last_error=NULL,updated_at=excluded.updated_at""",
                                    (content_hash, background_model, pipeline_version, now),
                                )
                            found.setdefault((content_hash, path), str(cached_row["card_key"]))
                for item in items:
                    content_hash = str(item["content_hash"] or "")
                    path = str(item["path"])
                    cached_key = found.get((content_hash, path))
                    if cached_key:
                        linked = con.execute(
                            "UPDATE file_refs SET card_key=?,updated_at=? WHERE root=? AND path=? AND content_hash=?",
                            (cached_key, now, root, path, content_hash),
                        )
                        if linked.rowcount:
                            linked_keys.append(cached_key)
                        else:
                            stale_refs = True
                if linked_keys:
                    con.executemany(
                        "UPDATE content_cards SET hits=hits+1,accessed_at=? WHERE card_key=?",
                        [(now, card_key) for card_key in linked_keys],
                    )
                return found, len(linked_keys), stale_refs

            cache_result = self._write_retry(update_cache)
            if cache_result is None:
                return False
            cached_cards, cache_hits, deferred_enrichment = cache_result
            if cache_hits:
                with self._stats_lock:
                    self._stats["file_card_hits"] += cache_hits
                progressed = True

        batch_start = -1
        batch_cards: dict[str, dict[str, services_module.Any]] | None = None
        for item_index, item in enumerate(items):
            if self._yield():
                # Previously stored cards remain committed. Resume this batch
                # from the existing per-file references after foreground work.
                deferred_enrichment = True
                break
            content_hash = str(item["content_hash"])
            provisional_data: dict[str, services_module.Any] | None = None
            # 1. Instant global content-addressed cache hit across all branches & worktrees
            if cached_cards.get((content_hash, str(item["path"]))):
                continue

            if enrich_cards and item["card_key"] is not None:
                with self._db_lock, services_module.closing(self._connect()) as con:
                    prior = con.execute(
                        "SELECT content_hash,card_key,model,card_json,analyzer_version FROM content_cards WHERE card_key=?",
                        (str(item["card_key"]),),
                    ).fetchone()
                if prior and prior["model"] in ENRICHABLE_DETERMINISTIC_MODELS and self._reusable_file_card(
                    prior, accepted_models, allow_deterministic=True, root=root, path=str(item["path"]),
                ):
                    try:
                        parsed_prior = services_module.json.loads(str(prior["card_json"]))
                        provisional_data = parsed_prior if isinstance(parsed_prior, dict) else None
                    except (TypeError, ValueError):
                        provisional_data = None

            # 2. Deterministic AST/facts fallback
            if self.deterministic is not None and bool(self.cfg.get("prefer_deterministic_cards", True)):
                try:
                    from .deterministic import DeterministicEngine
                    if type(self.deterministic) is DeterministicEngine:
                        start = (item_index // 32) * 32
                        if start != batch_start:
                            batch_start = start
                            expected = {
                                str(candidate["path"]): str(candidate["content_hash"])
                                for candidate in items[start:start + 32]
                                if not cached_cards.get((str(candidate["content_hash"]), str(candidate["path"])))
                            }
                            try:
                                batch_cards = self.deterministic.file_card_batch(root, expected)
                            except Exception:
                                # Keep the existing per-file path if the optional
                                # snapshot cannot be read.
                                batch_cards = None
                        if batch_cards is None:
                            det = self.deterministic.file_card(root, str(item["path"]), expected_hash=content_hash)
                        else:
                            det = batch_cards.get(str(item["path"]), {"success": False})
                    else:
                        det = self.deterministic.file_card(root, str(item["path"]))
                except Exception:
                    det = {"success": False}
                if det.get("success"):
                    card_key = self._path_file_card_key(content_hash, "deterministic", root, str(item["path"]))
                    det_card = det.get("card", {})
                    if isinstance(det_card, dict):
                        det_card = {**det_card, "epistemic_class": "deterministic_fact"}
                    if not self._store_file_card(
                        root, item, card_key, det_card, "deterministic", content_hash, expected_snapshot=snapshot,
                    ):
                        deferred_enrichment = True
                        continue
                    with self._stats_lock:
                        self._stats["deterministic_card_hits"] = self._stats.get("deterministic_card_hits", 0) + 1
                    progressed = True
                    provisional_data = det_card if isinstance(det_card, dict) else None
                    if not enrich_cards:
                        continue

            card_key = self._content_card_key(content_hash)

            slice_result = self.repo_tools.file_slice(
                root, str(item["path"]), 1, int(self.cfg.get("file_card_max_lines", 900)),
                int(self.cfg.get("file_card_max_chars", 18000)),
            )
            if not slice_result.get("success"):
                if enrich_cards and item["card_key"] is not None:
                    deferred_enrichment = True
                    continue
                data: dict[str, Any] = {"purpose": "unreadable/skipped", "symbols": [], "dependencies": [], "side_effects": [], "risks": [], "tests": [], "keywords": []}
                if not self._store_file_card(
                    root, item, card_key, data, "deterministic-unreadable", content_hash, expected_snapshot=snapshot,
                ):
                    deferred_enrichment = True
                    continue
                progressed = True
                continue

            file_text = slice_result.get("text", "")
            source_hash = str(slice_result.get("file_sha256") or content_hash)
            if source_hash != content_hash:
                deferred_enrichment = True
                continue
            rel_name = services_module.Path(str(item["path"])).name
            is_trivial_file = services_module.is_trivial_barrel_module(rel_name, int(item["size"] or 0), file_text) or (
                rel_name == "__init__.py" and len(file_text.strip()) < 300
            )
            if is_trivial_file:
                data = services_module.derive_barrel_card_data(rel_name, file_text, str(item["path"]))
                data["epistemic_class"] = "deterministic_fact"
                barrel_key = self._path_file_card_key(content_hash, "deterministic-barrel", root, str(item["path"]))
                if not self._store_file_card(
                    root, item, barrel_key, data, "deterministic-barrel", content_hash, expected_snapshot=snapshot,
                ):
                    deferred_enrichment = True
                    continue
                progressed = True
                continue

            if provisional_data is None:
                # Always persist deterministic metadata first before any model attempt (LAH-006).
                data = {
                    "purpose": f"source file ({services_module.Path(str(item['path'])).suffix})",
                    "symbols": [],
                    "dependencies": [],
                    "side_effects": [],
                    "risks": [],
                    "tests": [],
                    "keywords": [services_module.Path(str(item["path"])).stem],
                    "epistemic_class": "deterministic_fact",
                    "confidence": 1.0,
                }
                stub_key = self._path_file_card_key(content_hash, "deterministic-stub", root, str(item["path"]))
                if not self._store_file_card(
                    root, item, stub_key, data, "deterministic-stub", content_hash, expected_snapshot=snapshot,
                ):
                    deferred_enrichment = True
                    continue
                progressed = True
                provisional_data = data
                if not enrich_cards:
                    continue

            if not enrich_cards:
                continue

            compact = bool(self.cfg.get("compact_semantic", False))
            if compact:
                # Offer exactly the complete numbered source lines the claim
                # validator will later resolve. A partial slice tail is not evidence.
                source_lines = _compact_source_lines(file_text)
                if not any(line.strip() and len(line) <= 500 for line in source_lines.values()):
                    # No valid purpose quote can be formed from this bounded slice.
                    # Keep parser facts; record the known unstarted failure once.
                    claim = self._claim_file_card_enrichment(source_hash, background_model)
                    if claim is not None and self._finish_file_card_enrichment(
                        claim, success=False, terminal_failure=True,
                        error="compact_source_no_citable_complete_line",
                    ):
                        progressed = True
                    else:
                        deferred_enrichment = True
                    continue
                file_text = "\n".join(f"{number}: {line}" for number, line in source_lines.items())

            # Optional draft and primary passes share the durable claim and request budget below.

            item_model = background_model

            neighborhood_section = ""
            try:
                from .preprocess_context import find_file_neighbors, format_neighborhood_prompt_section
                # Only a complete current Python slice can establish relative
                # import syntax. Never infer callers from truncated or bare
                # indexed module names.
                if (self.deterministic is not None
                        and services_module.Path(str(item["path"])).suffix.lower() == ".py"):
                    current_lines = _compact_source_lines(file_text)
                    line_cap = int(self.cfg.get("file_card_max_lines", 900))
                    if _compact_slice_is_complete(slice_result, current_lines, line_cap):
                        complete_source = "\n".join(current_lines.values())
                        if re.search(r"\bfrom\s+\.", complete_source):
                            deadline = services_module.time.monotonic() + 1.0
                            with services_module.closing(services_module.connect_sqlite(
                                self.deterministic.db_path,
                                timeout_seconds=min(1.0, self._sqlite_busy_seconds),
                                read_only=True, wal=False,
                            )) as facts_con:
                                facts_con.set_progress_handler(
                                    lambda: int(services_module.time.monotonic() >= deadline), 1000,
                                )
                                facts_con.execute("BEGIN")
                                with self._db_lock, services_module.closing(self._read_connection(deadline=deadline)) as con:
                                    neighbors = find_file_neighbors(
                                        con, root, str(item["path"]), facts_con=facts_con,
                                        expected_content_hash=source_hash, complete_source=complete_source,
                                    )
                                    for count in range(len(neighbors), 0, -1):
                                        section = format_neighborhood_prompt_section(neighbors[:count])
                                        if len(section) <= 800:
                                            neighborhood_section = section + "\n\n"
                                            break
            except Exception as exc:
                services_module.logger.debug("Neighborhood resolution failed for %s: %s", item["path"], exc)

            if compact:
                # The parser baseline remains authoritative at the host; do not
                # spend model tokens reproducing it. Keep the numbered source
                # prompt exact; any neighborhood hint is separate optional data.
                prompt_text = f"FILE: {item['path']}\n\nCURRENT SOURCE (authority):\n{file_text}"
            else:
                from .preprocess_context import bounded_file_card_hint, complete_minor_source_diff
                # Offer historical hints only when both source snapshots and the entire small diff fit.
                old_card_text: str | None = None
                diff_section: str | None = None
                with self._db_lock, services_module.closing(self._connect()) as con:
                    old_src_row = con.execute(
                        "SELECT content_hash, text FROM source_index WHERE root=? AND path=? AND content_hash<>? "
                        "AND text_origin='source' ORDER BY updated_at DESC LIMIT 1",
                        (root, str(item["path"]), content_hash),
                    ).fetchone()
                    if old_src_row:
                        old_hash = str(old_src_row[0])
                        old_src_text = str(old_src_row[1])
                        prev_rows = con.execute(
                            "SELECT content_hash,card_key,card_json,model,analyzer_version FROM content_cards WHERE content_hash=? AND analyzer_version=?",
                            (old_hash, services_module.PREPROCESS_ANALYZER_VERSION),
                        ).fetchall()
                        prev = next((candidate for candidate in prev_rows if self._reusable_file_card(
                            candidate, accepted_models, allow_deterministic=True, root=root, path=str(item["path"]),
                        )), None)
                        if prev:
                            new_lines = _compact_source_lines(file_text)
                            line_cap = int(self.cfg.get("file_card_max_lines", 900))
                            if _compact_slice_is_complete(slice_result, new_lines, line_cap):
                                diff_section = complete_minor_source_diff(
                                    old_src_text.splitlines(), list(new_lines.values()),
                                )
                                if diff_section is not None:
                                    old_card_text = bounded_file_card_hint(str(prev["card_json"]), 800)

                if old_card_text and old_card_text != "none" and diff_section is not None:
                    prompt_text = f"FILE: {item['path']}\n\n{neighborhood_section}PREVIOUS SUMMARY:\n{old_card_text}\n\nDIFF (<15% lines changed):\n{diff_section}\n\nCURRENT SOURCE (authority):\n{file_text}"
                else:
                    card_properties = services_module.FILE_CARD_GENERATION_SCHEMA["properties"]
                    if not isinstance(card_properties, dict):
                        raise TypeError("Invalid file card schema properties")
                    prompt_baseline = {key: value for key, value in (provisional_data or {}).items()
                                       if key in card_properties}
                    baseline_hint = bounded_file_card_hint(
                        services_module.json_dumps(prompt_baseline, ensure_ascii=False), 1800,
                    ) if prompt_baseline else "none"
                    prompt_text = f"FILE: {item['path']}\n\n{neighborhood_section}DETERMINISTIC BASELINE (preserve valid parsed facts and complement with semantic details):\n{baseline_hint}\n\nCURRENT SOURCE (authority):\n{file_text}"
            pending_tasks.append({
                "prompt": prompt_text,
                "_compact_semantic": compact,
                # Keep the source separate from optional hints, which may themselves
                # contain strings resembling prompt delimiters.
                "_file_card_path": str(item["path"]),
                "_file_card_source": file_text,
                **({"_file_card_neighborhood_hint": neighborhood_section.rstrip()} if compact and neighborhood_section else {}),
                "model": item_model,
                "system": COMPACT_FILE_CARD_SYSTEM if compact else FILE_CARD_SYSTEM,
                "schema": (compact_file_card_schema(services_module.CARD_SCHEMA["properties"]["process_flow"])
                           if compact else services_module.FILE_CARD_GENERATION_SCHEMA),
                "max_tokens": int(self.cfg.get("file_card_output_tokens", 3072)),
                "temperature": 0.2,
                "source": "preprocess:file-card",
            })
            if draft_model:
                pending_tasks[-1]["draft_prompt"] = (
                    f"FILE: {item['path']}\n\nCURRENT SOURCE (extract facts):\n{file_text[:4000]}"
                )
                pending_tasks[-1]["draft_system"] = draft_system
            pending_meta.append((item, card_key, source_hash, provisional_data))

        if not pending_tasks:
            return progressed or not deferred_enrichment
        if snapshot is not None:
            with services_module.closing(self._read_connection()) as con:
                if not current(con) or needs_hash(con):
                    return progressed

        # Do not even start/lease the background GPU until the full foreground idle
        # grace is satisfied. This avoids pointless unload/reload churn between users.
        use_background_gpu = False
        hint = getattr(self.scheduler, "resident_basalt_context_hint", None)
        warm_context = hint(warm_model) if warm_model and callable(hint) else None
        warm_available = bool(warm_context)
        if warm_only and not warm_available:
            return progressed
        if self.background_gpu is not None and not warm_available:
            worker_enabled, cpu_enabled, worker_ready, native_pending = _background_worker_state(
                self.background_gpu, background_model,
            )
            use_background_gpu = worker_ready
            if not worker_ready and (worker_enabled or cpu_enabled or native_pending):
                return progressed
        claimed_tasks: list[dict[str, services_module.Any]] = []
        claimed_meta: list[tuple[services_module.sqlite3.Row, str, services_module._FileCardClaim, dict[str, services_module.Any] | None]] = []
        for task, meta in zip(pending_tasks, pending_meta):
            item, card_key, source_hash, provisional_data = meta
            claim = self._claim_file_card_enrichment(source_hash, background_model)
            if claim is not None:
                from .budget import estimate_tokens
                from .request_budget import ExecutionBudget, current_execution_budget
                budget = current_execution_budget()
                if budget is None:
                    # A scheduled card has its own finite allowance. On-demand
                    # preparation instead consumes the requesting call tree's
                    # existing budget, including all permitted fallback calls.
                    call_limit = 1 + min(len(candidates), max_configured_fallbacks)
                    packed_input = model_input_tokens({"prompt": task["prompt"], "system": task["system"],
                                                       "format": task["schema"]})
                    draft_call = int(bool(draft_model and task.get("draft_prompt")))
                    refiner_call = int(bool(refiner_model and draft_call))
                    stage_calls = draft_call + refiner_call
                    if draft_call:
                        draft_input = model_input_tokens({"prompt": task["draft_prompt"], "system": task["draft_system"],
                                                          "format": task["schema"]})
                        draft_hint_tokens = estimate_tokens("x" * 1800)
                        packed_input = max(packed_input + draft_hint_tokens * (draft_call + refiner_call),
                                           draft_input + draft_hint_tokens * refiner_call)
                    limits = {
                        "timeout_seconds": min(float(self.cfg.get("background_request_timeout_seconds", 300)),
                                               float(self.config.get("server", {}).get("request_timeout_seconds", 300))),
                        "max_model_calls": call_limit + stage_calls,
                        **self._scheduled_input_limits(packed_input,
                            [background_model, *candidates, draft_model, refiner_model, warm_model if warm_available else ""],
                            call_limit + stage_calls, source=str(task["source"]), max_tokens=int(task["max_tokens"]),
                            resident_context=warm_context if type(warm_context) is int else None),
                        "max_output_tokens": int(task["max_tokens"]) * call_limit + 384 * draft_call + 512 * refiner_call,
                        "max_retries": max(0, call_limit - 1),
                        "max_model_switches": max(0, call_limit - 1) + stage_calls,
                    }
                    operator_limits = self.config.get("execution_budget", {}).get("limits", {})
                    for name, value in operator_limits.items():
                        if name in limits and type(value) in (int, float):
                            limits[name] = min(limits[name], value)
                    try:
                        budget = ExecutionBudget.from_request(self.config, {"execution_budget": limits})
                    except (TypeError, ValueError) as exc:
                        self._finish_file_card_enrichment(claim, success=False, error=str(exc))
                        continue
                task["_execution_budget"] = budget
                claimed_tasks.append(task)
                claimed_meta.append((item, card_key, claim, provisional_data))
        if not claimed_tasks:
            return progressed

        def model_pause_remaining(model: str) -> float:
            if not model:
                return 0.0
            with self._db_lock:
                pauses = getattr(self, "_file_card_model_paused_until", {})
                until = services_module._safe_float(
                    pauses.get(model, 0.0) if isinstance(pauses, dict) else 0.0,
                    0.0, min_val=0.0,
                )
            remaining: float = until - services_module.time.monotonic()
            return max(0.0, remaining)

        def pause_model(model: str, retry_after_seconds: Any) -> None:
            if not model:
                return
            delay = services_module._safe_float(
                retry_after_seconds, 60.0, min_val=1.0, max_val=300.0,
            )
            retry_at = services_module.time.monotonic() + delay
            with self._db_lock:
                pauses = getattr(self, "_file_card_model_paused_until", None)
                if not isinstance(pauses, dict):
                    pauses = {}
                    self._file_card_model_paused_until = pauses
                current = services_module._safe_float(pauses.get(model, 0.0), 0.0, min_val=0.0)
                pauses[model] = max(current, retry_at)

        def pause_deferred_model(result: dict[str, services_module.Any], attempted_model: str) -> None:
            model = str(result.get("model") or attempted_model)
            if result.get("error_code") == "model_circuit_open":
                pause_model(model, result.get("retry_after_seconds"))
                return
            retry_after = self._file_card_deferral_delay(result)
            if (retry_after is not None and retry_after > 0
                    and result.get("preempted") is not True
                    and (result.get("retryable") is True
                         or result.get("last_admission_state") == "rejected")):
                pause_model(model, retry_after)

        def defer_remaining(start: int, exc: services_module._RetryablePreprocessingError) -> None:
            for _item, _card_key, claim, _baseline in claimed_meta[start:]:
                self._finish_file_card_enrichment(
                    claim, success=False, preempted=True,
                    retry_after_seconds=exc.retry_after_seconds,
                )

        def invalid_scheduled_card(result: dict[str, services_module.Any], model: str, task: dict[str, Any]) -> bool:
            backend_repeat_limit = any(
                "prediction aborted, token repeat limit reached" in str(result.get(key) or "").casefold()
                for key in ("error", "error_message", "message")
            )
            repetition_loop = (
                (
                    result.get("_lah_repetition_loop_detected") is True
                    and result.get("_lah_backend_completed") is True
                )
                or backend_repeat_limit
            )
            # An incomplete successful envelope cannot justify another physical
            # attempt. Leave its outcome for the normal completion boundary.
            if result.get("success") is True and not _completed_cache_result(result) and not repetition_loop:
                return False
            model_circuit_open = result.get("error_code") == "model_circuit_open"
            safe_vram_fallback = _is_safe_vram_budget_admission_rejection(result)
            if (model not in dispatch_models or result.get("stop_reason") == "length"
                    or (
                        self._file_card_deferral_delay(result) is not None
                        and not (model_circuit_open or repetition_loop or safe_vram_fallback)
                    )
                    or (result.get("terminal") and not repetition_loop)
                    or file_card_outcome_uncertain(result)
                    or result.get("cancelled") or result.get("output_truncated")):
                return False
            if repetition_loop or model_circuit_open or safe_vram_fallback:
                return True
            if result.get("success") is True:
                data = result.get("data")
                if task.get("_compact_semantic"):
                    data = _expand_compact_file_card(data, _compact_source_lines(str(task["_file_card_source"])))
                return not self._valid_enriched_file_card(_normalize_generated_card(data))
            return result.get("error_code") == "invalid_preprocess_json"

        max_fallbacks = services_module.configured_model_fallback_limit(self.config)

        def fallback_scheduled_card(
            task: dict[str, services_module.Any], generated: dict[str, services_module.Any],
            initial_model: str = background_model,
        ) -> dict[str, services_module.Any]:
            args = task["prompt"], task["system"], task["schema"], int(task["max_tokens"]), str(task["source"])
            attempted = {initial_model, background_model, str(generated.get("model") or "")}
            pause_deferred_model(generated, initial_model)
            remaining = max_fallbacks
            for candidate in candidates:
                if candidate in attempted:
                    continue
                if model_pause_remaining(candidate) > 0:
                    continue
                if not remaining or not invalid_scheduled_card(generated, str(generated.get("model") or ""), task):
                    break
                attempted.add(candidate)
                remaining -= 1
                try:
                    generated = self._run_background_generate(candidate, *args, allow_model_fallback=False)
                except services_module._RetryablePreprocessingError as exc:
                    if exc.error_code != "model_circuit_open":
                        raise
                    # An open breaker rejected this candidate before dispatch.
                    # Continue with the next distinct model instead of deferring
                    # the whole card while a healthy fallback remains available.
                    pause_model(candidate, exc.retry_after_seconds)
                    generated = {
                        "success": False,
                        "model": candidate,
                        "error": str(exc),
                        "error_code": exc.error_code,
                        "retryable": True,
                        "retry_after_seconds": exc.retry_after_seconds,
                    }
                pause_deferred_model(generated, candidate)
            return generated

        def hierarchical_stage_payload(task: dict[str, Any], model: str, stage: str) -> dict[str, Any]:
            source_text = str(task["_file_card_source"])
            hint = task.get("_hierarchical_draft_hint", {})
            prompt = ("SOURCE (authority):\n" + source_text[:4000] if stage == "draft" else
                      "UNVERIFIED PROPOSAL (correct or discard):\n" + services_module.json_dumps(hint, ensure_ascii=False)
                      + "\n\nSOURCE (authority):\n" + source_text)
            system = ("Draft a concise file purpose, exact supporting quote, symbols and dependencies. Extract source facts only."
                      if stage == "draft" else
                      "Refine the provisional file-card hint using the source as authority. Correct unsupported claims; provide a concise purpose and exact supporting quote. Return only useful source facts.")
            return {"model": model, "prompt": prompt, "system": system, "schema": _HIERARCHICAL_HINT_SCHEMA,
                    "max_tokens": 384 if stage == "draft" else 512, "temperature": 0.2,
                    "source": f"preprocess:{stage}-card", "_execution_budget": task["_execution_budget"]}

        def accept_hierarchical_stage(task: dict[str, Any], model: str, stage: str, result: Any) -> dict[str, Any] | None:
            if not isinstance(result, dict):
                return unknown_background_result()
            if (file_card_outcome_uncertain(result) or result.get("cancelled") or result.get("preempted")
                    or result.get("output_truncated") is True or result.get("stop_reason") == "length"):
                return result
            pause_deferred_model(result, model)
            if result.get("success") is not True or not _completed_cache_result(result) or str(result.get("model") or model) != model:
                return None
            grounded = _ground_hierarchical_hint(result.get("data") or result.get("card"), str(task["_file_card_source"]))
            if grounded:
                task[f"_hierarchical_{stage}_hint"] = grounded
            return None

        def prepare_hierarchical_stage(task: dict[str, Any], model: str, stage: str) -> dict[str, Any] | None:
            if model_pause_remaining(model) > 0:
                return None
            if self._gpu_yield():
                return {"success": False, "preempted": True, "operation_not_started": True, "retryable": True}
            payload = hierarchical_stage_payload(task, model, stage)
            try:
                result = self._run_background_generate(model, payload["prompt"], payload["system"], payload["schema"],
                                                       payload["max_tokens"], payload["source"], allow_model_fallback=False)
            except services_module._RetryablePreprocessingError as exc:
                if exc.error_code != "model_circuit_open":
                    raise
                pause_model(model, exc.retry_after_seconds)
                return None
            return accept_hierarchical_stage(task, model, stage, result)

        def append_hierarchical_hints(task: dict[str, Any]) -> None:
            hints = {stage: task[f"_hierarchical_{stage}_hint"] for stage in ("draft", "refiner")
                     if task.get(f"_hierarchical_{stage}_hint")}
            if hints:
                marker = "\n\nCURRENT SOURCE (authority):"
                task["prompt"] = task["prompt"].replace(marker,
                    "\n\nUNVERIFIED HIERARCHICAL HINTS (verify against CURRENT SOURCE):\n"
                    + services_module.json_dumps(hints, ensure_ascii=False) + marker, 1)

        def prepare_draft_card(
            task: dict[str, services_module.Any], meta: tuple[Any, str, Any, dict[str, Any] | None],
        ) -> dict[str, Any] | None:
            if (not draft_model or model_pause_remaining(draft_model) > 0
                    or not task.get("draft_prompt")):
                return None
            item, _card_key, claim, _baseline = meta
            try:
                result = self._run_background_generate(
                    draft_model, str(task["draft_prompt"]), str(task["draft_system"]),
                    services_module.FILE_CARD_GENERATION_SCHEMA, 384, "preprocess:draft-card",
                )
            except services_module._RetryablePreprocessingError as exc:
                if exc.error_code != "model_circuit_open":
                    raise
                services_module.logger.debug("Optional draft-card model circuit is open for %s", item["path"])
                pause_model(draft_model, exc.retry_after_seconds)
                return None
            if isinstance(result, dict) and file_card_outcome_uncertain(result):
                # A draft may still be running. Do not start the dependent
                # primary generation until its outcome is known.
                return {**result, "success": False, "terminal": True, "retryable": False}
            if isinstance(result, dict) and result.get("cancelled"):
                return {**result, "success": False, "terminal": True, "retryable": False}
            if isinstance(result, dict) and result.get("preempted"):
                return {**result, "success": False}
            if (not isinstance(result, dict) or result.get("success") is not True
                    or str(result.get("model") or draft_model) != draft_model):
                if isinstance(result, dict):
                    retry_after = self._file_card_deferral_delay(result)
                    if retry_after is not None:
                        pause_model(str(result.get("model") or draft_model), retry_after)
                return None
            data = result.get("data") or result.get("card")
            if not isinstance(data, dict):
                return None
            source = str(task["draft_prompt"]).split("CURRENT SOURCE (extract facts):\n", 1)[-1]
            source_folded = source.casefold()

            def source_values(key: str) -> list[str]:
                values = data.get(key)
                if not isinstance(values, list):
                    return []
                return [value.strip()[:80] for value in values if isinstance(value, str) and value.strip()
                        and value.strip().casefold() in source_folded][:30]

            def string_values(key: str) -> list[str]:
                values = data.get(key)
                if not isinstance(values, list):
                    return []
                return [value.strip()[:100] for value in values if isinstance(value, str) and value.strip()][:20]

            raw_purpose = data.get("purpose")
            purpose = raw_purpose if isinstance(raw_purpose, str) else ""
            draft = {
                "purpose": purpose[:300],
                "symbols": source_values("symbols"),
                "dependencies": source_values("dependencies"),
                "side_effects": string_values("side_effects"),
                "risks": string_values("risks"),
                "tests": string_values("tests"),
                "keywords": source_values("keywords"),
                "epistemic_class": "llm_draft",
                "model": draft_model,
                "read_span": [0, min(len(source), 4000)],
            }
            if not draft["purpose"] and not draft["symbols"]:
                return None
            latest = self.repo_tools.file_slice(
                root, str(item["path"]), 1, int(self.cfg.get("file_card_max_lines", 900)),
                int(self.cfg.get("file_card_max_chars", 18000)),
            )
            if not latest.get("success") or str(latest.get("file_sha256") or "") != claim.content_hash:
                return None
            draft_key = services_module.stable_hash({
                "app_version": services_module.PREPROCESS_ANALYZER_VERSION,
                "sha": claim.content_hash,
                "source": f"draft-{draft_model}",
            })
            if not self._store_file_card(
                root, item, draft_key, draft, draft_model, claim.content_hash, expected_snapshot=snapshot,
            ):
                return None
            marker = "\n\nCURRENT SOURCE (authority):"
            draft_hint = {
                "purpose": draft["purpose"][:200],
                "symbols": draft["symbols"][:4],
                "dependencies": draft["dependencies"][:4],
                "side_effects": draft["side_effects"][:2],
                "risks": draft["risks"][:2],
                "tests": draft["tests"][:2],
                "keywords": draft["keywords"][:4],
            }
            task["prompt"] = task["prompt"].replace(
                marker,
                "\n\nUNVERIFIED DRAFT HINT (verify every claim against CURRENT SOURCE):\n"
                + services_module.json_dumps(draft_hint, ensure_ascii=False)
                + marker,
                1,
            )
            return None

        def unknown_background_result() -> dict[str, services_module.Any]:
            return {
                "success": False, "outcome_unknown": True, "terminal": True,
                "retryable": False, "error_code": "background_outcome_unknown",
                "error": "Background inference did not return a confirmed result.",
            }

        def scheduled_results() -> Iterator[dict[str, Any]]:
            from .request_budget import BudgetExceededError, execution_budget_scope
            for index, task in enumerate(claimed_tasks):
                if self._gpu_yield():
                    defer_remaining(index, services_module._RetryablePreprocessingError(
                        "foreground work pending", retry_after_seconds=0,
                    ))
                    return
                attempted_model = background_model
                if model_pause_remaining(attempted_model) > 0:
                    attempted_model = next((candidate for candidate in candidates
                                            if model_pause_remaining(candidate) <= 0), "")
                if not attempted_model:
                    remaining = [model_pause_remaining(model) for model in (background_model, *candidates)]
                    retry_after = min((delay for delay in remaining if delay > 0), default=60.0)
                    defer_remaining(index, services_module._RetryablePreprocessingError(
                        "file-card models are cooling after admission deferral",
                        retry_after_seconds=retry_after,
                    ))
                    return
                args = task["prompt"], task["system"], task["schema"], int(task["max_tokens"]), str(task["source"])
                try:
                    with execution_budget_scope(task["_execution_budget"]):
                        if hierarchical:
                            draft_unresolved = prepare_hierarchical_stage(task, draft_model, "draft")
                            if draft_unresolved is None and refiner_model:
                                draft_unresolved = prepare_hierarchical_stage(task, refiner_model, "refiner")
                            append_hierarchical_hints(task)
                        else:
                            draft_unresolved = prepare_draft_card(task, claimed_meta[index])
                        if draft_unresolved is not None:
                            generated = draft_unresolved
                        else:
                            args = task["prompt"], task["system"], task["schema"], int(task["max_tokens"]), str(task["source"])
                            generated = None
                            warm_context_unavailable = False
                            if warm_available:
                                generated = self._run_background_generate(warm_model, *args, resident_basalt_only=True)
                                if _warm_card_unstarted(generated):
                                    warm_context_unavailable = generated.get("error_code") == "context_budget_exceeded"
                                    generated = None
                                else:
                                    generated = {**generated, "_warm_basalt_attempt": True}
                                    if generated.get("success") is not True:
                                        generated = {**generated, "terminal": True, "retryable": False}
                            if generated is None:
                                if warm_only:
                                    if warm_context_unavailable:
                                        # This file alone cannot fit; do not abandon other
                                        # due cards or launch a cold model on the warm lane.
                                        yield {"success": False, "preempted": True, "retry_after_seconds": 60.0,
                                               "operation_not_started": True, "request_not_sent": True,
                                               "error_code": "context_budget_exceeded"}
                                        continue
                                    defer_remaining(index, services_module._RetryablePreprocessingError(
                                        "resident Basalt no longer available",
                                        retry_after_seconds=max(0.2, float(self.cfg.get("poll_seconds", 1.0))),
                                    ))
                                    return
                                generated = self._run_background_generate(attempted_model, *args)
                                generated = fallback_scheduled_card(task, generated, attempted_model)
                    if generated is None:
                        raise RuntimeError("Scheduled generation returned no result")
                    yield generated
                    if generated.get("_warm_basalt_attempt") and file_card_outcome_uncertain(generated):
                        defer_remaining(index + 1, services_module._RetryablePreprocessingError(
                            "previous warm preprocessing outcome is unknown", retry_after_seconds=60,
                        ))
                        return
                except BudgetExceededError as exc:
                    yield exc.result()
                except services_module._RetryablePreprocessingError as exc:
                    defer_remaining(index, exc)
                    raise
                except Exception:
                    # The current request may have been dispatched. Later
                    # claims have not started and can safely return to pending.
                    yield unknown_background_result()
                    defer_remaining(index + 1, services_module._RetryablePreprocessingError(
                        "previous background outcome is unknown", retry_after_seconds=60,
                    ))
                    return

        if use_background_gpu:
            from .request_budget import BudgetExceededError, execution_budget_scope
            draft_failures: dict[int, dict[str, services_module.Any]] = {}
            stages = ((draft_model, "draft"), (refiner_model, "refiner")) if hierarchical else ((draft_model, "legacy"),)
            for model, stage in stages:
                supports_model = getattr(self.background_gpu, "supports_preprocessing_model", None)
                if hierarchical and callable(supports_model) and supports_model(model) is True:
                    if model_pause_remaining(model) > 0:
                        continue
                    indexes = [index for index in range(len(claimed_tasks)) if index not in draft_failures]
                    if self._gpu_yield():
                        draft_failures.update({index: {"success": False, "preempted": True,
                                                       "operation_not_started": True, "retryable": True}
                                               for index in indexes})
                        continue
                    try:
                        worker = self.background_gpu
                        results = None if worker is None else worker.generate_many(
                            [hierarchical_stage_payload(claimed_tasks[index], model, stage) for index in indexes],
                            preprocessing=True,
                        ) if indexes else []
                    except Exception:
                        results = None
                    if not isinstance(results, list) or len(results) != len(indexes):
                        results = [unknown_background_result() for _ in indexes]
                    uncertain = False
                    for index, result in zip(indexes, results):
                        failure = accept_hierarchical_stage(claimed_tasks[index], model, stage, result)
                        if failure is not None:
                            draft_failures[index] = failure
                            uncertain = uncertain or file_card_outcome_uncertain(failure)
                    if uncertain:
                        # No further stage may switch the backend while a prior
                        # physical result remains unresolved.
                        draft_failures.update({index: {"success": False, "preempted": True,
                                                       "operation_not_started": True, "retryable": True}
                                               for index in indexes if index not in draft_failures})
                    continue
                for index, (task, claimed_item) in enumerate(zip(claimed_tasks, claimed_meta)):
                    if index in draft_failures:
                        continue
                    try:
                        with execution_budget_scope(task["_execution_budget"]):
                            draft_unresolved = (prepare_hierarchical_stage(task, model, stage) if hierarchical
                                                else prepare_draft_card(task, claimed_item))
                            if draft_unresolved is not None:
                                draft_failures[index] = draft_unresolved
                    except BudgetExceededError as exc:
                        draft_failures[index] = exc.result()
            if hierarchical:
                for task in claimed_tasks:
                    append_hierarchical_hints(task)
            batch_indexes = [index for index in range(len(claimed_tasks)) if index not in draft_failures]
            try:
                worker = self.background_gpu
                batch_results = None if worker is None else worker.generate_many(
                    [claimed_tasks[index] for index in batch_indexes], preprocessing=True,
                ) if batch_indexes else []
            except Exception:
                # Dispatch may have started before the batch failed. Keep its
                # claims fenced until the outcome can be established.
                batch_results = None
            if (not isinstance(batch_results, list) or len(batch_results) != len(batch_indexes)
                    or any(not isinstance(result, dict) for result in batch_results)):
                batch_results = [unknown_background_result() for _ in batch_indexes]
            results = []
            batch_cursor = 0
            for index in range(len(claimed_tasks)):
                if index in draft_failures:
                    results.append(draft_failures[index])
                else:
                    results.append(batch_results[batch_cursor])
                    batch_cursor += 1
            for index, (task, generated) in enumerate(zip(claimed_tasks, results)):
                try:
                    with execution_budget_scope(task["_execution_budget"]):
                        results[index] = fallback_scheduled_card(task, generated, background_model)
                except BudgetExceededError as exc:
                    results[index] = exc.result()
                except services_module._RetryablePreprocessingError as exc:
                    defer_remaining(index, exc)
                    raise
            completed_cards = iter(results)
        else:
            completed_cards = scheduled_results()

        for index, ((item, card_key, claim, baseline), generated) in enumerate(zip(claimed_meta, completed_cards)):
            source_hash = claim.content_hash
            retry_after = self._file_card_deferral_delay(generated)
            if retry_after is not None:
                self._finish_file_card_enrichment(
                    claim, success=False, preempted=True,
                    retry_after_seconds=retry_after,
                )
                continue
            # A partial or still-running response cannot authorize a card write,
            # even if a backend also set success on its envelope.
            truncated = generated.get("output_truncated") is True or generated.get("stop_reason") == "length"
            if (generated.get("success") is not True or not _completed_cache_result(generated)
                    or file_card_outcome_uncertain(generated)):
                recorded = self._finish_file_card_enrichment(
                    claim, success=False, outcome_unknown=file_card_outcome_uncertain(generated),
                    terminal_failure=generated.get("terminal") is True or generated.get("retryable") is False,
                    error=("model card output was truncated" if truncated else
                           "model card output was incomplete" if generated.get("success") is True else
                           "context_budget_exceeded_pre_dispatch" if generated.get("error_code") == "context_budget_exceeded"
                               and generated.get("operation_not_started") is True and generated.get("request_not_sent") is True
                           else str(generated.get("error_code") if generated.get("error_code") in
                               {"no_qualified_route_within_envelope", "model_task_not_qualified"}
                               else generated.get("error") or generated.get("error_code") or "model generation failed")),
                )
                if recorded:
                    with self._stats_lock:
                        self._stats["file_card_failures"] = self._stats.get("file_card_failures", 0) + 1
                continue
            compact = bool(claimed_tasks[index].get("_compact_semantic"))
            if not compact:
                generated = {**generated, "data": _normalize_generated_card(generated.get("data"))}
            generated_model = str(generated.get("model") or "")
            if generated_model not in dispatch_models or (not compact and not self._valid_enriched_file_card(generated.get("data"))):
                recorded = self._finish_file_card_enrichment(
                    claim, success=False, error="model card failed schema or model validation",
                    terminal_failure=generated.get("_warm_basalt_attempt") is True,
                )
                if recorded:
                    with self._stats_lock:
                        self._stats["file_card_failures"] = self._stats.get("file_card_failures", 0) + 1
                continue
            latest_line_cap = int(self.cfg.get("file_card_max_lines", 900))
            latest = self.repo_tools.file_slice(
                root, str(item["path"]), 1, latest_line_cap,
                int(self.cfg.get("file_card_max_chars", 18000)),
            )
            if not latest.get("success") or str(latest.get("file_sha256") or "") != source_hash:
                self._finish_file_card_enrichment(claim, success=False,
                                                  error="source changed during enrichment")
                continue
            latest_source = str(latest.get("text") or "")
            if compact:
                source_lines = _compact_source_lines(latest_source)
                expanded = _expand_compact_file_card(
                    generated.get("data"), source_lines, source_path=str(item["path"]),
                    complete_source=_compact_slice_is_complete(latest, source_lines, latest_line_cap),
                )
                if not self._valid_enriched_file_card(expanded):
                    self._finish_file_card_enrichment(
                        claim, success=False,
                        error=("compact card expansion failed" if expanded is None
                               else "expanded compact card failed schema validation"),
                        terminal_failure=generated.get("_warm_basalt_attempt") is True,
                    )
                    continue
                generated = {**generated, "data": expanded}
                latest_source = "\n".join(source_lines.values())
            grounded_data = self._ground_card_data(
                self._generated_card_data(generated),
                str(item["path"]),
                latest_source,
                baseline,
            )
            # New model enrichments must bind their actual purpose to a source
            # quote. Historical cards are not invalidated by this write guard.
            if (not self._valid_grounded_file_card(grounded_data)
                    or not _has_grounded_purpose_claim(grounded_data, latest_source)):
                self._finish_file_card_enrichment(
                    claim, success=False, error="model card claim is missing source-grounded evidence",
                    terminal_failure=generated.get("_warm_basalt_attempt") is True,
                    terminal_after_attempts=3,
                )
                continue
            if not self._store_file_card(
                root, item, card_key, grounded_data, generated_model, source_hash,
                enrichment_claim=claim, expected_snapshot=snapshot,
            ):
                self._finish_file_card_enrichment(claim, success=False,
                                                  error="source hash changed before card commit")
                continue
            from .repo_knowledge_discovery import publish_file_card_candidate
            publish_file_card_candidate(
                self.config, root, str(item["path"]), source_hash, grounded_data, generated_model,
            )
            from .repo_knowledge_discovery import publish_process_card_candidate
            publish_process_card_candidate(
                self.config, root, str(item["path"]), source_hash, grounded_data, generated_model,
            )
            from .repo_knowledge_discovery import publish_business_rule_card_candidate
            publish_business_rule_card_candidate(
                self.config, root, str(item["path"]), source_hash, grounded_data, generated_model,
            )
            progressed = True
            with self._stats_lock:
                self._stats["file_card_generations"] = self._stats.get("file_card_generations", 0) + 1
            self._record_progress(root, 1)
        return progressed

    def _step_module(self, row: dict[str, Any]) -> bool:
        from . import preprocess as services_module
        root = str(row["root"])
        # Pin the exact revision/synthesis prefix for this microstep.
        card_limit = int(self.cfg.get("module_max_files", 80))

        def configured_batch_size() -> int:
            bg_cfg = self.config.get("background_gpu", {})
            return max(1, int(bg_cfg.get("module_batch_size", bg_cfg.get("parallel", 4))))

        try:
            needed_limit = configured_batch_size()
        except (AttributeError, TypeError, ValueError, OverflowError):
            # Historically invalid batch configuration mattered only if there
            # was work. Preserve the empty-project phase transition and let the
            # existing post-selection conversion report an invalid active cap.
            needed_limit = None
        needed = self._modules_needing_card(root, prefix_limit=card_limit, needed_limit=needed_limit)
        if not needed:
            if row.get("phase") == "file_card_enrichment":
                return self._step_project(row)
            return self._set_project(root, phase="project", **_card_step_guard(row)) is not False

        store_guard = {"expected_snapshot": row} if row.get("registered_at") is not None else {}

        # Respect a reduced current cap if settings changed during selection.
        # An increased cap applies to the next fresh batch; it cannot expand
        # the already selected snapshot or require a second database read.
        batch_size = configured_batch_size()
        background_model = self._configured_preprocessing_model()
        module_system = (
            "Synthesize a compact module card. Only deterministic_fact and source_verified_fact inputs are verified; "
            "treat llm_draft, llm_enriched, missing labels, confidence values, lexical overlap, and quotes as unverified. "
            "Keep useful draft claims, never promote them to verified facts. This model-generated card remains llm_draft. "
            "Do not invent code."
        )
        pending_tasks: list[dict[str, services_module.Any]] = []
        pending_meta: list[tuple[str, str]] = []
        progressed = False

        synthesis_disabled = structured_synthesis_disabled(self) or not background_model
        bg_ready = bool(not synthesis_disabled and self.background_gpu and self.background_gpu.ready())
        for module, revision, cards in needed[:batch_size]:
            compact_cards = [{"path": x["path"], "card": x["card"]} for x in cards[:card_limit]]
            input_epistemic = self._derived_epistemic_class(compact_cards)
            module_data = None
            if self.deterministic is not None and bool(self.cfg.get("prefer_deterministic_modules", True)):
                try:
                    det = self.deterministic.module_card(root, module, compact_cards)
                except Exception:
                    det = {"success": False}
                if det.get("success") and (float(det.get("confidence", 0.0)) >= float(self.cfg.get("deterministic_module_confidence", 0.75)) or not bg_ready):
                    module_data = dict(det.get("card", {}))
                    module_data.pop("confidence", None)
                    module_data["epistemic_class"] = input_epistemic
                    with self._stats_lock:
                        self._stats["deterministic_module_hits"] += 1
            if synthesis_disabled and module_data is None:
                # The optional facts index may be absent. Reduce only the
                # existing file cards rather than dispatching a model request.
                from .module_card_summary import build_module_card_summary

                paths = [item["path"] for item in compact_cards]
                summary = build_module_card_summary(module, compact_cards, paths, [])
                module_data = {**summary["card"], "epistemic_class": input_epistemic}
            if module_data is not None:
                if self._store_module_card(root, module, revision, module_data, **store_guard) is False:
                    return progressed
                progressed = True
                continue

            llm_cards = [{"path": x["path"], **x["card"]} for x in cards[:card_limit]]
            pending_tasks.append({
                "prompt": f"MODULE: {module}\nFILE CARDS:\n{services_module.json_dumps(llm_cards, ensure_ascii=False)[:30000]}",
                "system": module_system,
                "schema": services_module.MODULE_SCHEMA,
                "max_tokens": int(self.cfg.get("module_output_tokens", 420)),
                "source": "preprocess:module",
            })
            pending_meta.append((module, revision))

        if not pending_tasks:
            return progressed
        pending_error = None
        if self.background_gpu is not None:
            if not self.background_gpu.ready():
                return False
            results = self.background_gpu.generate_many(pending_tasks, preprocessing=True)
        else:
            results = []
            for task in pending_tasks:
                try:
                    result = self._run_background_generate(
                        background_model, task["prompt"], task["system"], task["schema"],
                        int(task["max_tokens"]), str(task["source"]),
                    )
                except services_module._RetryablePreprocessingError as exc:
                    result = {"success": False, "retryable": True,
                              "retry_after_seconds": exc.retry_after_seconds, "error_code": exc.error_code}
                except services_module._NonRetryablePreprocessingError as exc:
                    pending_error = exc
                    result = {"success": False, "terminal": True, "retryable": False}
                results.append(result)
                if (file_card_outcome_uncertain(result) or pending_error is not None
                        or (not result.get("success") and self._file_card_deferral_delay(result) is not None)):
                    results.extend({"success": False, "preempted": True, "operation_not_started": True}
                                   for _ in pending_tasks[len(results):])
                    break

        preempted = False
        deferred = None
        unsafe = pending_error
        for (module, revision), generated in zip(pending_meta, results):
            if file_card_outcome_uncertain(generated):
                unsafe = services_module._NonRetryablePreprocessingError(
                    "Module generation outcome is unknown; inspect the backend before resuming",
                    error_code="backend_outcome_unknown",
                )
                continue
            if generated.get("preempted"):
                preempted = True
                continue
            if generated.get("output_truncated") is True or generated.get("stop_reason") == "length":
                unsafe = unsafe or services_module._NonRetryablePreprocessingError(
                    "Module generation output was truncated", error_code="backend_output_truncated",
                )
                continue
            if not generated.get("success"):
                delay = self._file_card_deferral_delay(generated)
                if delay is not None:
                    deferred = max(deferred or 0.0, delay)
                elif generated.get("terminal") is True or generated.get("retryable") is False:
                    unsafe = unsafe or services_module._NonRetryablePreprocessingError(
                        "Module generation was rejected; inspect the backend before resuming",
                        error_code="backend_generation_failed",
                    )
                with self._stats_lock:
                    self._stats["module_failures"] = self._stats.get("module_failures", 0) + 1
                continue
            module_data = self._generated_card_data(generated)
            module_data["epistemic_class"] = "llm_draft"
            module_data.pop("confidence", None)
            if self._store_module_card(root, module, revision, module_data, **store_guard) is False:
                continue
            progressed = True
            with self._stats_lock:
                self._stats["module_generations"] += 1
        # Keep completed cards from the batch, but never redispatch an
        # uncertain generation automatically.
        if unsafe is not None:
            raise unsafe
        if deferred is not None:
            raise services_module._RetryablePreprocessingError(
                "Module generation deferred by backend", retry_after_seconds=deferred,
                error_code="backend_deferred",
            )
        return False if preempted else progressed

    def _step_business_logic_pages(self, row: dict[str, Any], current: Any, card: dict[str, Any]) -> bool:
        """Synthesize each indexed source file in bounded background steps."""
        from . import preprocess as services_module

        root = str(row["root"])
        scan = card["business_logic_page_scan"]
        after = str(scan.get("after_path") or "")
        disabled = structured_synthesis_disabled(self)
        with self._db_lock, services_module.closing(self._connect()) as con:
            rows = [] if disabled else con.execute(
                """SELECT f.path,f.content_hash,f.card_key,c.card_json,c.model
                   FROM file_refs f LEFT JOIN content_cards c ON c.card_key=f.card_key
                   WHERE f.root=? AND f.path>? ORDER BY f.path LIMIT 32""", (root, after),
            ).fetchall()
        selected = None
        inventory = None
        stop_reason = None
        citation_no_progress = False
        skipped = 0
        for item in rows:
            candidate = _project_business_logic_evidence(
                root, [item], total_files=1, max_evidence=64, per_file_limit=64,
            )
            if candidate["evidence"]:
                selected, inventory = item, candidate
                break
            after = str(item["path"])
            skipped += 1

        draft = None
        digest = None
        if selected is not None and inventory is not None:
            digest = _business_logic_page_digest(inventory)
            with self._db_lock, services_module.closing(self._connect()) as con:
                cached = con.execute(
                    "SELECT draft_json FROM project_business_logic_pages WHERE root=? AND path=? AND input_digest=?",
                    (root, selected["path"], digest),
                ).fetchone()
            if cached:
                try:
                    prior = services_module.json.loads(cached["draft_json"])
                    if prior.get("status") == "in_progress":
                        draft = prior
                    elif prior.get("status") in {"generated_draft", "partial_evidence", "evidence_only"}:
                        draft = prior
                        # Revisit only uncited evidence on a later scan. Bound retries
                        # even when the model consistently omits the same sources.
                        if (not prior.get("synthesis_stop_reason")
                                and prior.get("uncited_evidence_count")
                                and int(prior.get("citation_retry_round") or 0) < 2):
                            cited = _business_logic_cited_ids(prior)
                            draft["status"] = "in_progress"
                            draft["citation_retry_round"] = int(prior.get("citation_retry_round") or 0) + 1
                            draft["_processed_ids"] = sorted(cited)
                            draft["failed_evidence_count"] = 0
                            draft.pop("synthesis_error", None)
                            draft.pop("synthesis_stop_reason", None)
                except (ValueError, TypeError, AttributeError):
                    pass
            if draft is None or draft.get("status") == "in_progress":
                resumed_draft = draft is not None
                if draft is None:
                    draft = {**inventory, "status": "in_progress", "generation_method": "project_page_synthesis",
                         "summary": "", "summary_evidence_ids": [], "rules": [], "processes": [], "entities": [], "relationships": []}
                processed = set(draft.get("_processed_ids", []))
                remaining = [item for item in inventory["evidence"] if item["id"] not in processed]
                failed = int(draft.get("failed_evidence_count") or 0)
                if remaining:
                    if self._gpu_yield():
                        return False
                    citation_retry_round = int(draft.get("citation_retry_round") or 0)
                    # Confirmed semantic misses retry only uncited excerpts.
                    # Divide the existing bounded rounds into smaller prompts;
                    # do not change the configured model or call budget.
                    batch = remaining[:(16 if citation_retry_round <= 0 else 8 if citation_retry_round == 1 else 4)]
                    model = self._configured_preprocessing_model()
                    system = _business_page_system(citation_retry_round)
                    output_tokens = int(self.cfg.get("project_business_logic_output_tokens", 1400))
                    fitted = _fit_project_business_prompt(
                        {}, {}, [], {**inventory, "evidence": batch},
                        lambda n, group: _project_business_generation_schema(services_module.PROJECT_SCHEMA, n, group),
                        _background_prompt_policy(self, model), model, system, output_tokens,
                    )
                    prompt, supplied, schema = fitted if fitted else ("", set(), None)
                    if not supplied:
                        failed += len(batch)
                        stop_reason = "context_budget_exceeded"
                        draft["synthesis_stop_reason"] = stop_reason
                        processed.update(item["id"] for item in batch)
                        remaining = [item for item in remaining if item["id"] not in processed]
                    else:
                        result = self._run_background_generate(
                            model, prompt, system, schema, output_tokens, "preprocess:project_business_page",
                        )
                        if file_card_outcome_uncertain(result):
                            result = {**result, "success": False}
                        elif result.get("preempted"):
                            return False
                        elif result.get("success") and not _business_generation_completed(result):
                            # Do not retry a response already reporting incomplete output.
                            result = {**result, "success": False, "terminal": True, "retryable": False,
                                      "error_code": result.get("error_code") or "backend_output_incomplete"}
                        elif (result.get("cancelled") or result.get("incomplete")
                              or result.get("output_truncated") is True or result.get("stop_reason") == "length"
                              or (isinstance(result.get("prompt_budget"), dict)
                                  and result["prompt_budget"].get("truncated") is True)):
                            result = {**result, "success": False}
                        if result.get("success") is not True:
                            delay = self._file_card_deferral_delay(result)
                            if delay is not None:
                                raise services_module._RetryablePreprocessingError(
                                    "Business logic page generation deferred",
                                    retry_after_seconds=delay,
                                    error_code=str(result.get("error_code") or "backend_deferred"),
                                )
                        if result.get("success") is not True:
                            # Do not send the same unavailable or uncertain backend
                            # hundreds of requests while scanning the project.
                            stop_reason = ("backend_outcome_unknown" if file_card_outcome_uncertain(result)
                                           else "backend_generation_failed")
                            draft["generation_failure_code"] = _business_logic_failure_code(result)
                        subset = [item for item in batch if item["id"] in supplied]
                        cited_before = _business_logic_cited_ids(draft)
                        data = self._generated_card_data(result) if result.get("success") is True else {}
                        validated = _validated_project_business_logic(
                            data.get("business_logic") if isinstance(data, dict) else None,
                            {**inventory, "evidence": subset},
                            include_diagnostics=result.get("success") is True,
                        )
                        rejection_counts = validated.get("validation_rejection_counts")
                        if isinstance(rejection_counts, dict):
                            current_counts = draft.setdefault("validation_rejection_counts", {})
                            if isinstance(current_counts, dict):
                                for code, count in rejection_counts.items():
                                    if isinstance(code, str) and type(count) is int and count > 0:
                                        previous = current_counts.get(code)
                                        previous = previous if type(previous) is int and previous > 0 else 0
                                        current_counts[code] = min(9999, previous + count)
                            if any(type(count) is int and count > 0 for count in rejection_counts.values()):
                                draft["validation_failure_code"] = "claim_validation_rejected"
                        if validated.get("status") != "generated_draft":
                            # A completed response with no supported claims is a
                            # citation miss, not transport failure. It can use the
                            # two existing uncited-evidence retry rounds.
                            if result.get("success") is not True:
                                failed += len(subset)
                            if isinstance(rejection_counts, dict):
                                draft["validation_failure_code"] = (
                                    "no_supported_claims" if any(
                                        type(count) is int and count > 0 for count in rejection_counts.values()
                                    ) else "empty_model_output"
                                )
                        else:
                            if not draft["summary"] and validated.get("summary"):
                                draft["summary"] = validated["summary"]
                                draft["summary_evidence_ids"] = validated["summary_evidence_ids"]
                            elif draft["summary"] == validated.get("summary"):
                                ids = list(dict.fromkeys(draft["summary_evidence_ids"] + validated["summary_evidence_ids"]))
                                if len(ids) <= 12:
                                    draft["summary_evidence_ids"] = ids
                            for group in ("rules", "processes", "entities", "relationships"):
                                draft.setdefault(group, [])
                                _merge_business_logic_claims(draft[group], validated[group])
                        if result.get("success") is True:
                            cited_after = _business_logic_cited_ids(draft)
                            _record_business_synthesis_receipt(
                                draft, model, result, supplied, validated, cited_before, cited_after,
                                resumed=resumed_draft,
                            )
                        processed.update(supplied)
                        remaining = [item for item in remaining if item["id"] not in processed]
                        if stop_reason:
                            failed += len(remaining)
                            remaining = []
                        elif not failed and result.get("success") is True:
                            cited = cited_after
                            if not (cited - cited_before).intersection(supplied):
                                # No new retained citation: try the next size,
                                # never repeat an unproductive minimum batch.
                                if citation_retry_round < 2:
                                    draft["citation_retry_round"] = citation_retry_round + 1
                                    processed = cited
                                    remaining = [item for item in inventory["evidence"] if item["id"] not in cited]
                                else:
                                    # Finish just this page, not the project
                                    # scan. Its uncited source evidence survives.
                                    citation_no_progress = True
                                    remaining = []
                draft["failed_evidence_count"] = failed
                if remaining:
                    draft["_processed_ids"] = sorted(processed)
                else:
                    draft = _finalize_project_business_logic_page(
                        draft, inventory["evidence"], failed=failed,
                        stop_reason="citation_no_progress" if citation_no_progress else stop_reason,
                    )

        selected_identity = tuple(selected) if selected is not None else None
        if selected is not None:
            with self._db_lock, services_module.closing(self._connect()) as con:
                latest_selected = con.execute(
                    """SELECT f.path,f.content_hash,f.card_key,c.card_json,c.model
                       FROM file_refs f LEFT JOIN content_cards c ON c.card_key=f.card_key
                       WHERE f.root=? AND f.path=?""", (root, selected["path"]),
                ).fetchone()
            if latest_selected is None or tuple(latest_selected) != selected_identity:
                return False
            latest_inventory = _project_business_logic_evidence(
                root, [latest_selected], total_files=1, max_evidence=64, per_file_limit=64,
            )
            if _business_logic_page_digest(latest_inventory) != digest:
                return False

        def persist(con: services_module.sqlite3.Connection) -> bool:
            if not _card_step_current(con, row):
                return False
            fresh = con.execute("SELECT revision_hash,card_json FROM project_cards WHERE root=?", (root,)).fetchone()
            if fresh is None or fresh["revision_hash"] != current["revision_hash"] or fresh["card_json"] != current["card_json"]:
                return False
            if selected is not None:
                if draft is None:
                    return False
                latest = con.execute(
                    """SELECT f.path,f.content_hash,f.card_key,c.card_json,c.model
                       FROM file_refs f LEFT JOIN content_cards c ON c.card_key=f.card_key
                       WHERE f.root=? AND f.path=?""", (root, selected["path"]),
                ).fetchone()
                if latest is None or tuple(latest) != selected_identity:
                    return False
                con.execute("DELETE FROM project_business_logic_pages WHERE root=? AND path=? AND input_digest<>?",
                            (root, selected["path"], digest))
                # A verified cached page is already the current search snapshot.
                # Replacing identical bytes would churn terms and invalidate cursors.
                con.execute(
                    """INSERT INTO project_business_logic_pages
                       (root,path,input_digest,draft_json,updated_at) VALUES(?,?,?,?,?)
                       ON CONFLICT(root,path,input_digest) DO UPDATE SET
                       draft_json=excluded.draft_json,updated_at=excluded.updated_at
                       WHERE project_business_logic_pages.draft_json IS NOT excluded.draft_json""",
                    (root, selected["path"], digest, services_module.json_dumps(draft, ensure_ascii=False),
                     services_module.time.time()),
                )
                if draft.get("status") == "in_progress":
                    return True
                desired_terms = (
                    {(term, digest) for term in _business_logic_draft_terms(str(selected["path"]), draft)}
                    if draft.get("status") in {"generated_draft", "partial_evidence"} else set()
                )
                current_terms = {(item["term"], item["input_digest"]) for item in con.execute(
                    "SELECT term,input_digest FROM project_business_logic_terms WHERE root=? AND path=?",
                    (root, selected["path"]),
                )}
                removed = current_terms - desired_terms
                added = desired_terms - current_terms
                if removed == current_terms and removed:
                    # Changed input digest invalidates the entire prior term set.
                    con.execute("DELETE FROM project_business_logic_terms WHERE root=? AND path=?",
                                (root, selected["path"]))
                elif removed:
                    con.executemany(
                        "DELETE FROM project_business_logic_terms WHERE root=? AND path=? AND term=? AND input_digest=?",
                        ((root, selected["path"], term, input_digest) for term, input_digest in sorted(removed)),
                    )
                if added:
                    con.executemany(
                        "INSERT INTO project_business_logic_terms(root,term,path,input_digest) VALUES(?,?,?,?)",
                        ((root, term, selected["path"], input_digest) for term, input_digest in sorted(added)),
                    )
            updated = dict(card)
            progress = dict(scan)
            failure_code = (draft or {}).get("generation_failure_code")
            if isinstance(failure_code, str):
                progress["last_generation_failure_code"] = failure_code
            if isinstance(draft, dict):
                _record_business_logic_validation_diagnostics(progress, draft)
            progress["processed_files"] = int(progress.get("processed_files") or 0) + skipped + int(selected is not None)
            progress["generated_pages"] = int(progress.get("generated_pages") or 0) + int(bool(draft and draft["status"] == "generated_draft"))
            progress["failed_pages"] = int(progress.get("failed_pages") or 0) + int(bool(draft and draft["status"] != "generated_draft"))
            progress["truncated_files"] = int(progress.get("truncated_files") or 0) + int(bool(
                inventory and inventory.get("coverage", {}).get("truncated")
            ))
            progress["uncited_evidence"] = int(progress.get("uncited_evidence") or 0) + int(
                (draft or {}).get("uncited_evidence_count") or 0
            )
            progress["after_path"] = str(selected["path"]) if selected is not None else after
            if stop_reason:
                progress.update(status="partial", stop_reason=stop_reason)
            if not rows:
                progress["status"] = "disabled" if disabled else (
                    "partial" if progress["failed_pages"] or progress["truncated_files"] or progress["uncited_evidence"] else "complete"
                )
                con.execute(
                    """DELETE FROM project_business_logic_pages WHERE root=? AND NOT EXISTS
                       (SELECT 1 FROM file_refs f WHERE f.root=project_business_logic_pages.root
                        AND f.path=project_business_logic_pages.path)""", (root,),
                )
                con.execute(
                    """DELETE FROM project_business_logic_terms WHERE root=? AND NOT EXISTS
                       (SELECT 1 FROM file_refs f WHERE f.root=project_business_logic_terms.root
                        AND f.path=project_business_logic_terms.path)""", (root,),
                )
            updated["business_logic_page_scan"] = progress
            if isinstance(updated.get("business_logic"), dict):
                updated["business_logic"]["page_scan"] = {k: v for k, v in progress.items() if k not in {"after_path", "finish_phase"}}
            con.execute("UPDATE project_cards SET card_json=?,updated_at=? WHERE root=?",
                        (services_module.json_dumps(updated, ensure_ascii=False), services_module.time.time(), root))
            return True

        return bool(self._write_retry(persist))

    def _step_business_source_scan(self, root: str, current: Any, card: dict[str, Any],
                                   *, expected_snapshot: dict[str, Any] | None = None) -> bool:
        """Publish existing indexed source observations in resumable bounded batches."""
        from . import preprocess as services_module
        from .repo_knowledge_discovery import publish_source_business_page, source_business_scan_enabled

        scan = dict(card["business_source_scan"])
        retry_after = scan.get("retry_after", 0)
        if isinstance(retry_after, (int, float)) and retry_after > services_module.time.time():
            return False
        if not source_business_scan_enabled(self.config, root):
            scan["status"] = "authorization_unavailable"
        else:
            with self._db_lock, services_module.closing(self._connect()) as con:
                rows = con.execute(
                    "SELECT path,content_hash FROM file_refs WHERE root=? AND path>? ORDER BY path LIMIT 16",
                    (root, str(scan.get("after_path") or "")),
                ).fetchall()
            for item in rows:
                if self._yield():
                    if not scan.get("after_path") or scan["after_path"] == card["business_source_scan"].get("after_path"):
                        return False
                    break
                path = str(item["path"])
                if not path.startswith(".local-ai-hub/") and path.lower().endswith(BUSINESS_SOURCE_SUFFIXES):
                    digest = str(item["content_hash"])
                    offset = (scan.get("publication_offset", 0)
                              if scan.get("publication_path") == path and scan.get("publication_digest") == digest else 0)
                    page = publish_source_business_page(self.config, root, path, digest, offset=offset)
                    outcome = page["status"]
                    if outcome == "source_too_large":
                        scan["skipped_files"] = int(scan.get("skipped_files") or 0) + 1
                    elif outcome == "analysis_limited":
                        scan["limited_files"] = int(scan.get("limited_files") or 0) + 1
                    elif outcome in {
                        "writer_unavailable", "writer_conflict", "writer_invalid_record",
                        "writer_io_error", "source_read_error",
                    }:
                        # Retry transient reads and guarded writer failures at one checkpoint.
                        scan["last_publication_failure_code"] = outcome
                        attempts = int(scan.get("publication_attempts") or 0) + 1
                        scan["publication_attempts"] = attempts
                        if attempts < 3:
                            scan["retry_after"] = services_module.time.time() + 2 ** attempts
                            break
                        else:
                            scan["status"] = "publication_unavailable"
                        break
                    elif outcome not in {"published", "unchanged", "human_preserved", "no_candidate"}:
                        scan["last_publication_failure_code"] = (
                            outcome if outcome in {
                                "not_authorized", "not_shared", "uninitialized", "changed",
                                "source_unavailable", "source_changed",
                            }
                            else "unexpected_publication_outcome"
                        )
                        scan["status"] = ("authorization_unavailable" if outcome == "not_authorized"
                                          else "publication_unavailable")
                        break
                    scan.pop("publication_attempts", None)
                    scan.pop("retry_after", None)
                    scan.pop("last_publication_failure_code", None)
                    if page["next_offset"] is not None:
                        scan.update(publication_path=path, publication_digest=digest,
                                    publication_offset=page["next_offset"])
                        break
                    for key in ("publication_path", "publication_digest", "publication_offset"):
                        scan.pop(key, None)
                scan["after_path"] = path
                scan["scanned_files"] = int(scan.get("scanned_files") or 0) + 1
            if not rows:
                scan["status"] = "partial" if scan.get("skipped_files") or scan.get("limited_files") else "complete"
        updated = {**card, "business_source_scan": scan}
        if isinstance(card.get("business_logic"), dict):
            updated["business_logic"] = {**card["business_logic"], "source_scan": _public_business_source_scan(scan)}

        def persist(con: services_module.sqlite3.Connection) -> bool:
            if expected_snapshot is not None and not _card_step_current(con, expected_snapshot):
                return False
            updated_count: int = con.execute(
                "UPDATE project_cards SET card_json=?,updated_at=? WHERE root=? AND revision_hash=? AND card_json=?",
                (services_module.json_dumps(updated, ensure_ascii=False), services_module.time.time(), root,
                 current["revision_hash"], current["card_json"]),
            ).rowcount
            return updated_count == 1

        return bool(self._write_retry(persist))

    def _project_business_inventory_with_links(
        self, root: str, rows: list[Any], total_files: int, limit: int,
    ) -> dict[str, Any]:
        from . import preprocess as services_module
        from .business_logic_python_graph import project_python_graph
        from .business_logic_sql_graph import project_sql_graph
        from .business_logic_js_graph import project_js_graph
        from .business_logic_csharp_graph import project_csharp_graph
        from .business_logic_rust_graph import project_rust_graph
        from .business_logic_go_graph import project_go_graph
        from .business_logic_php_graph import project_php_graph

        inventory = _project_business_logic_evidence(root, rows, total_files=total_files, max_evidence=limit)
        kinds = [("python", (".py",), project_python_graph), ("sql", (".sql",), project_sql_graph),
                 ("javascript", (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts"), project_js_graph),
                 ("csharp", (".cs",), project_csharp_graph), ("rust", (".rs",), project_rust_graph),
                 ("go", (".go",), project_go_graph), ("php", (".php",), project_php_graph)]
        if limit < 3:
            return inventory
        paths = [str(row["path"]).lower() for row in rows]
        graphs = []
        for kind, suffix, scan in kinds:
            if not any(path.endswith(suffix) for path in paths):
                continue
            deadline = services_module.time.monotonic() + (15.0 if kind in {"javascript", "csharp", "rust", "go", "php"} else 5.0)
            try:
                with services_module.closing(self._read_connection(deadline=deadline)) as con:
                    graph = scan(con, root, deadline=deadline)
            except (services_module.sqlite3.Error, OSError, ValueError, TypeError):
                graph = {"status": "store_unavailable"}
            graphs.append((kind, graph))
        return _merge_project_source_links(inventory, graphs, limit)

    def _step_project(self, row: dict[str, Any]) -> bool:
        from . import preprocess as services_module
        root = str(row["root"])
        synthesis_disabled = structured_synthesis_disabled(self) or not self._configured_preprocessing_model()
        with self._db_lock, services_module.closing(self._connect()) as con:
            existing = con.execute("SELECT revision_hash,card_json FROM project_cards WHERE root=?", (root,)).fetchone()
        if existing and row.get("phase") == "project":
            scan_guard = {"expected_snapshot": row} if row.get("registered_at") is not None else {}
            try:
                existing_card = services_module.json.loads(existing["card_json"])
                source_scan = existing_card.get("business_source_scan", {})
                if not isinstance(source_scan, dict):
                    source_scan = {}
                inventory_hash = str(row.get("inventory_hash") or "")
                if (existing_card.get("project_prompt_version") == PROJECT_PROMPT_VERSION
                        and source_scan.get("version") == BUSINESS_SOURCE_SCAN_VERSION
                        and source_scan.get("inventory_hash") != inventory_hash):
                    from .repo_knowledge_discovery import source_business_scan_enabled

                    if source_business_scan_enabled(self.config, root):
                        existing_card["business_source_scan"] = {
                            "version": BUSINESS_SOURCE_SCAN_VERSION, "status": "pending",
                            "inventory_hash": inventory_hash, "after_path": "", "scanned_files": 0,
                        }
                        return self._step_business_source_scan(root, existing, existing_card, **scan_guard)
                if (existing_card.get("project_prompt_version") == PROJECT_PROMPT_VERSION
                        and source_scan.get("version") == BUSINESS_SOURCE_SCAN_VERSION
                        and source_scan.get("status") == "pending"):
                    return self._step_business_source_scan(root, existing, existing_card, **scan_guard)
                if (existing_card.get("project_prompt_version") == PROJECT_PROMPT_VERSION
                        and (source_scan.get("version") != BUSINESS_SOURCE_SCAN_VERSION
                             or source_scan.get("status") == "authorization_unavailable")):
                    from .repo_knowledge_discovery import source_business_scan_enabled

                    if source_business_scan_enabled(self.config, root):
                        existing_card["business_source_scan"] = {
                            "version": BUSINESS_SOURCE_SCAN_VERSION, "status": "pending",
                            "inventory_hash": inventory_hash,
                            "after_path": "",
                            "scanned_files": 0,
                        }
                        return self._step_business_source_scan(root, existing, existing_card, **scan_guard)
                if (existing_card.get("project_prompt_version") == PROJECT_PROMPT_VERSION
                        and existing_card.get("synthesis_disabled") == synthesis_disabled
                        and existing_card.get("business_logic_page_scan", {}).get("status") == "pending"):
                    return self._step_business_logic_pages(row, existing, existing_card)
            except (ValueError, TypeError, AttributeError):
                pass
        with self._db_lock, services_module.closing(self._connect()) as con:
            modules = con.execute("SELECT module,revision_hash,card_json FROM module_cards WHERE root=? ORDER BY module", (root,)).fetchall()
            current = con.execute("SELECT revision_hash,card_json FROM project_cards WHERE root=?", (root,)).fetchone()
            file_cards = con.execute(
                """SELECT f.path,f.content_hash,f.card_key,c.card_json,c.model
                   FROM file_refs f LEFT JOIN content_cards c ON c.card_key=f.card_key
                   WHERE f.root=? ORDER BY f.path""",
                (root,),
            ).fetchall()
            total_files = int(con.execute("SELECT COUNT(*) FROM file_refs WHERE root=?", (root,)).fetchone()[0])
            obsolete = self._obsolete_module_names(con, root, {item["module"] for item in modules})
        modules = [item for item in modules if item["module"] not in obsolete]
        revision = services_module.stable_hash({
            "analyzer": services_module.PREPROCESS_ANALYZER_VERSION,
            "project_prompt_version": PROJECT_PROMPT_VERSION,
            "synthesis_disabled": synthesis_disabled,
            "modules": [(x["module"], x["revision_hash"]) for x in modules],
            "business_logic_cards": services_module.stable_hash([
                (item["path"], item["content_hash"], item["card_key"], item["card_json"])
                for item in file_cards
            ]),
            "struct": row.get("structural_hash"),
        })
        try:
            synthesis_pending = bool(current and services_module.json.loads(current["card_json"]).get("synthesis_pending"))
        except (ValueError, TypeError, AttributeError):
            synthesis_pending = False
        if current and current["revision_hash"] == revision and not synthesis_pending:
            if obsolete and not self._write_retry(
                lambda con: _card_step_current(con, row) and self._prune_obsolete_module_cards(con, root, obsolete)
            ):
                return False
            try:
                finish_phase = services_module.json.loads(current["card_json"]).get("business_logic_page_scan", {}).get("finish_phase")
            except (ValueError, TypeError, AttributeError):
                finish_phase = None
            # The destination of a resumed scan is separate from the phase
            # that must still match in SQLite at the point of publication.
            if finish_phase == "file_card_enrichment":
                row = {**row, "_finish_enrichment": True}
            return self._finish_project_card_step(row) is not False
        evidence_limit = min(64, max(1, int(self.cfg.get("project_business_logic_max_evidence", 24))))
        business_logic = self._project_business_inventory_with_links(root, file_cards, total_files, evidence_limit)
        profile = self._project_profile(root, self.services.repo_profile(root))
        repo_map = self.services.repo_map(root, int(self.cfg.get("preprocess_symbol_sample", 300)))
        module_data = []
        for x in modules:
            try:
                module_data.append({"module": x["module"], **services_module.json.loads(x["card_json"] or "{}")})
            except (KeyError, services_module.json.JSONDecodeError, TypeError, ValueError) as card_exc:
                services_module.logger.warning("Malformed module card skipped (%s)", type(card_exc).__name__)
                pass
        input_epistemic = self._derived_epistemic_class(module_data)
        project_data = None
        deterministic_candidate = {}
        bg_ready = bool(not synthesis_disabled and self.background_gpu and self.background_gpu.ready())
        if self.deterministic is not None and bool(self.cfg.get("prefer_deterministic_project", True)):
            try:
                det = self.deterministic.project_card(root, profile, repo_map, module_data)
            except Exception:
                det = {"success": False}
            if det.get("success") and isinstance(det.get("card"), dict) and det["card"]:
                deterministic_candidate = dict(det["card"])
            if det.get("success") and (float(det.get("confidence", 0.0)) >= float(self.cfg.get("deterministic_project_confidence", 0.75)) or not bg_ready):
                project_data = dict(det.get("card", {}))
                project_data.pop("confidence", None)
                project_data["epistemic_class"] = input_epistemic
                with self._stats_lock:
                    self._stats["deterministic_project_hits"] += 1
        # Publish deterministic navigation and source observations while GPU
        # work is deferred. Inventory requeues synthesis when admission returns.
        defer_synthesis = bool(not synthesis_disabled and business_logic["evidence"] and self._gpu_yield())
        if synthesis_disabled or defer_synthesis:
            if project_data is None:
                project_data = {"summary": "", "epistemic_class": input_epistemic}
        if defer_synthesis and project_data is not None:
            project_data["synthesis_pending"] = True
            business_logic["synthesis_pending"] = True
        elif not synthesis_disabled and (project_data is None or business_logic["evidence"]):
            if self._gpu_yield():
                return False
            prompt, supplied_ids = _project_generation_prompt(profile, repo_map, module_data, business_logic)
            bg_model = self._configured_preprocessing_model()
            business_only = project_data is not None and bool(supplied_ids)
            schema = services_module.PROJECT_SCHEMA
            system = (
                ("Synthesize project business logic from business_logic_evidence. Return only business_logic. "
                 "Combine behavior across source files when their cited excerpts jointly support it. "
                 "Cite each participating source; shared names alone do not establish a workflow. "
                 if business_only else "Build a compact project navigation draft and, when business_logic_evidence is present, a concise project-wide business-logic draft. ") +
                "Direct source link groups identify source syntax only. Cite every excerpt in a source_relation_id group together. "
                "Use the short evidence IDs (E1, E2) in the citation arrays. Write short, complete prose sentences without code fragments, escaped newlines or repeated words. Describe the cited behavior directly. "
                "Only cite supplied business_logic_evidence IDs. Every summary, process, rule, entity, and relationship must cite evidence. Describe supported entity roles and relationships using exact titles of listed entities. Omit unsupported claims. Preserve uncertainty and do not infer runtime behavior. Only deterministic_fact and source_verified_fact inputs are verified; treat llm_draft, llm_enriched, missing labels, confidence values, lexical overlap, and quotes as unverified. This model-generated card remains llm_draft. Do not invent unseen facts."
            )
            # A combined response must reserve both navigation and cited business
            # logic. The same total is used in prompt fitting and execution.
            output_tokens = 0 if business_only else int(self.cfg.get("project_output_tokens", 650))
            if supplied_ids:
                output_tokens += int(self.cfg.get("project_business_logic_output_tokens", 1400))
            fitted = None
            if supplied_ids:
                def schema_for_count(n: int, largest_group: int) -> Any:
                    business_schema = _project_business_generation_schema(services_module.PROJECT_SCHEMA, n, largest_group)
                    if business_only:
                        return business_schema
                    # Supplied citations mean this is a combined request, not
                    # a navigation-only response. Require the business object.
                    properties = services_module.PROJECT_SCHEMA["properties"]
                    if not isinstance(properties, dict):
                        raise TypeError("Invalid project schema properties")
                    return {
                        **services_module.PROJECT_SCHEMA,
                        "properties": {**properties,
                                       "business_logic": business_schema["properties"]["business_logic"]},
                        "required": [*services_module.PROJECT_SCHEMA["required"], "business_logic"],
                    }

                fitted = _fit_project_business_prompt(
                    profile, repo_map, module_data, business_logic,
                    schema_for_count,
                    _background_prompt_policy(self, bg_model), bg_model, system, output_tokens,
                )
                if fitted:
                    prompt, supplied_ids, schema = fitted
                else:
                    supplied_ids = set()
            generated: dict[str, Any] = (self._run_background_generate(
                bg_model, prompt, system, schema, output_tokens, "preprocess:project",
            ) if not business_logic["evidence"] or fitted else {
                "success": False, "error_code": "context_budget_exceeded", "terminal": True,
            })
            if file_card_outcome_uncertain(generated):
                # The provider may still be running. Do not publish a
                # completed project card or automatically dispatch it again.
                raise services_module._NonRetryablePreprocessingError(
                    "Project generation outcome is unknown; inspect the backend before resuming",
                    error_code="backend_outcome_unknown",
                )
            if generated.get("preempted"):
                return False
            if generated.get("output_truncated") is True or generated.get("stop_reason") == "length":
                raise services_module._NonRetryablePreprocessingError(
                    "Project generation output was truncated",
                    error_code="backend_output_truncated",
                )
            if generated.get("success") and not _business_generation_completed(generated):
                generated = {**generated, "success": False, "terminal": True, "retryable": False,
                             "error_code": generated.get("error_code") or "backend_output_incomplete"}
            if generated.get("success") is not True:
                delay = self._file_card_deferral_delay(generated)
                if delay is not None:
                    raise services_module._RetryablePreprocessingError(
                        "Project generation deferred by backend",
                        retry_after_seconds=delay,
                        error_code=str(generated.get("error_code") or "backend_deferred"),
                    )
                if (generated.get("retryable") is True and not generated.get("terminal")
                        and not generated.get("outcome_unknown") and not generated.get("cleanup_unconfirmed")
                        and not generated.get("in_progress")):
                    raise services_module._RetryablePreprocessingError(
                        "Project generation deferred by backend",
                        retry_after_seconds=float(generated.get("retry_after_seconds") or 60),
                        error_code=str(generated.get("error_code") or "backend_deferred"),
                    )
                if project_data is None:
                    if not deterministic_candidate:
                        raise services_module._NonRetryablePreprocessingError(
                            "Project generation returned no usable card",
                            error_code="backend_generation_failed",
                        )
                    project_data = {**deterministic_candidate, "epistemic_class": input_epistemic}
                    project_data.pop("confidence", None)
                if business_logic["evidence"]:
                    business_logic["synthesis_error"] = str(generated.get("error_code") or "generation_failed")[:80]
            else:
                generated_project_data = self._generated_card_data(generated)
                if not isinstance(generated_project_data, dict):
                    generated_project_data = {}
                if project_data is None or (generated_project_data and not business_only):
                    project_data = generated_project_data if generated_project_data else project_data
                    if project_data is None:
                        if not deterministic_candidate:
                            raise services_module._NonRetryablePreprocessingError(
                                "Project generation returned no usable card",
                                error_code="backend_generation_failed",
                            )
                        project_data = {**deterministic_candidate, "epistemic_class": input_epistemic}
                        project_data.pop("confidence", None)
                    else:
                        project_data["epistemic_class"] = "llm_draft"
                        project_data.pop("confidence", None)
                if business_logic["evidence"]:
                    supplied_inventory = {**business_logic, "evidence": [
                        item for item in business_logic["evidence"] if item["id"] in supplied_ids
                    ]}
                    validated = _validated_project_business_logic(
                        generated_project_data.get("business_logic"), supplied_inventory,
                    )
                    business_logic = {**validated, "evidence": business_logic["evidence"]}
                    _record_business_synthesis_receipt(
                        business_logic, bg_model, generated, supplied_ids, validated, set(),
                        _business_logic_cited_ids(validated),
                    )
            with self._stats_lock:
                self._stats["project_generations"] += 1
        if project_data is None:
            return False
        business_logic = _source_business_logic_candidates(business_logic)
        from .repo_knowledge_discovery import source_business_scan_enabled

        previous_source_scan = {}
        if current:
            try:
                previous_source_scan = services_module.json.loads(current["card_json"]).get("business_source_scan", {})
            except (ValueError, TypeError, AttributeError):
                pass
        if not isinstance(previous_source_scan, dict):
            previous_source_scan = {}
        if total_files and source_business_scan_enabled(self.config, root):
            if (previous_source_scan.get("version") == BUSINESS_SOURCE_SCAN_VERSION
                    and previous_source_scan.get("inventory_hash") == str(row.get("inventory_hash") or "")
                    and previous_source_scan.get("status") in {"pending", "complete", "partial", "publication_unavailable"}):
                project_data["business_source_scan"] = previous_source_scan
            else:
                project_data["business_source_scan"] = {
                    "version": BUSINESS_SOURCE_SCAN_VERSION, "status": "pending",
                    "inventory_hash": str(row.get("inventory_hash") or ""), "after_path": "", "scanned_files": 0,
                }
            business_logic["source_scan"] = _public_business_source_scan(project_data["business_source_scan"])
        start_page_scan = bool(total_files and not defer_synthesis and not synthesis_disabled)
        if synthesis_disabled:
            business_logic["page_scan"] = {"status": "disabled"}
        if start_page_scan:
            page_scan = {"status": "pending", "after_path": "", "finish_phase": row.get("phase"),
                         "processed_files": 0,
                         "generated_pages": 0, "failed_pages": 0, "truncated_files": 0, "uncited_evidence": 0}
            project_data["business_logic_page_scan"] = page_scan
            business_logic["page_scan"] = {k: v for k, v in page_scan.items() if k not in {"after_path", "finish_phase"}}
        project_data["business_logic"] = business_logic
        project_data["project_prompt_version"] = PROJECT_PROMPT_VERSION
        project_data["synthesis_disabled"] = synthesis_disabled
        # Source quote validation reads files from disk. Keep it outside the
        # single-writer transaction; the transaction below still checks the
        # complete card revision before accepting these results.
        latest_business_logic = self._project_business_inventory_with_links(root, file_cards, total_files, evidence_limit)
        if ([item["id"] for item in latest_business_logic.get("evidence", [])]
                != [item["id"] for item in business_logic.get("evidence", [])]
                or latest_business_logic.get("coverage") != business_logic.get("coverage")):
            return False
        def store(con: services_module.sqlite3.Connection) -> bool:
            if not _card_step_current(con, row):
                return False
            # A project generation can take long enough for preprocessing to
            # replace its source cards. Rebuild the input revision and exact
            # source evidence immediately before persisting, so the generated
            # draft cannot be attached to a newer project snapshot by accident.
            current_modules = con.execute(
                "SELECT module,revision_hash,card_json FROM module_cards WHERE root=? ORDER BY module",
                (root,),
            ).fetchall()
            current_file_cards = con.execute(
                """SELECT f.path,f.content_hash,f.card_key,c.card_json,c.model
                   FROM file_refs f LEFT JOIN content_cards c ON c.card_key=f.card_key
                   WHERE f.root=? ORDER BY f.path""",
                (root,),
            ).fetchall()
            current_modules = [item for item in current_modules if item["module"] not in obsolete]
            current_revision = services_module.stable_hash({
                "analyzer": services_module.PREPROCESS_ANALYZER_VERSION,
                "project_prompt_version": PROJECT_PROMPT_VERSION,
                "synthesis_disabled": synthesis_disabled,
                "modules": [(item["module"], item["revision_hash"]) for item in current_modules],
                "business_logic_cards": services_module.stable_hash([
                    (item["path"], item["content_hash"], item["card_key"], item["card_json"])
                    for item in current_file_cards
                ]),
                "struct": row.get("structural_hash"),
            })
            if current_revision != revision:
                return False
            if [(item["path"], item["model"]) for item in current_file_cards] != [
                (item["path"], item["model"]) for item in file_cards
            ]:
                return False
            if obsolete and not self._prune_obsolete_module_cards(con, root, obsolete):
                return False
            con.execute(
                "INSERT OR REPLACE INTO project_cards(root,revision_hash,card_json,updated_at) VALUES(?,?,?,?)",
                (root, revision, services_module.json_dumps(project_data, ensure_ascii=False), services_module.time.time()),
            )
            return True

        if not self._write_retry(store):
            return False
        if start_page_scan or project_data.get("business_source_scan", {}).get("status") == "pending":
            return self._set_project(root, phase="project", status="queued", retry_after=0,
                                     **_card_step_guard(row)) is not False
        return self._finish_project_card_step(row) is not False

    def _step_hot_query(self, row: dict[str, Any]) -> bool:
        from . import preprocess as services_module
        root = str(row["root"])
        workspace = str(row["workspace"])
        if not feature_allowed(self.config, "rag") or not bool(self.cfg.get("hot_queries_enabled", True)):
            return self._set_project(root, phase="diagnostics", **_card_step_guard(row)) is not False
        revision = self.rag.revision(workspace=workspace)
        queries = []
        if self.learner is not None:
            try:
                for q in self.learner.hot_queries(root, int(self.cfg.get("learned_hot_queries", 12))):
                    q_str = str(q).strip()
                    if q_str and len(q_str) <= 120 and len(q_str.split()) <= 15 and "\n" not in q_str:
                        queries.append(q_str)
            except Exception as learner_exc:
                services_module.logger.debug("Learned hot-query lookup unavailable (%s)", type(learner_exc).__name__)
                pass
        for q in self._hot_queries():
            if q not in queries:
                queries.append(q)
        with self._db_lock, services_module.closing(self._connect()) as con:
            if not _card_step_current(con, row):
                return False
            existing = {r["query"]: r["revision_hash"] for r in con.execute("SELECT query,revision_hash FROM hot_query_state WHERE root=?", (root,)).fetchall()}
        query = next((q for q in queries if existing.get(q) != revision), None)
        if query is None:
            return self._set_project(root, phase="diagnostics", **_card_step_guard(row)) is not False
        if self._yield():
            return False
        # Local AI: do not spend embeddings/reranking on hot intents that parser/index facts
        # already answer with high confidence. The RAG path remains the fallback for
        # architecture/general intents that need semantic synthesis.
        det = {}
        if self.deterministic is not None:
            try:
                det = self.deterministic.query(root, query, limit=30)
            except Exception:
                det = {}
        deterministic_hot = bool(det.get("direct_answer")) and float(det.get("confidence", 0.0)) >= float(self.cfg.get("deterministic_hot_query_confidence", 0.94))
        graph = self.code_index.query(root, query, 20) if self.code_index is not None else {}
        if deterministic_hot:
            result: dict[str, Any] = {"success": True, "results": [], "deterministic": True}
            paths = self.deterministic.related_paths(root, query, 8) if self.deterministic is not None else []
            evidence_ids = [str(x.get("evidence_id")) for x in det.get("evidence", []) if x.get("evidence_id")][:10]
        else:
            selected_profile = self.rag.require_workspace_root(workspace=workspace, root=root)
            search_timeout = max(1.0, float(self.cfg.get("background_scheduler_timeout_seconds", 180)))
            from .search_modes import rag_search_deadlines, run_rag_search_with_fallback
            semantic_deadline, deadline = rag_search_deadlines(services_module.time.perf_counter(), search_timeout)
            result = run_rag_search_with_fallback(self.rag.search, query, {
                "workspace": workspace, "top_k": int(self.cfg.get("hot_query_top_k", 8)),
                **({"source_root": root} if selected_profile == "legacy" else {}),
                "priority": 0, "deadline": semantic_deadline,
            }, deadline, telemetry=getattr(self.services, "telemetry", None))
            if not result.get("success"):
                raise RuntimeError(str(result.get("error", "hot query failed")))
            if result.get("stale_reason") == "source_verification_unavailable":
                # A verification budget or read failure cannot be fixed by reindexing.
                # Keep the query runnable after a bounded delay if verification recovers.
                self._set_project(root, phase="hot_queries", status="queued",
                                  retry_after=services_module.time.time() + 60,
                                  last_error="source_verification_unavailable", **_card_step_guard(row))
                return False
            if result.get("stale_reason") in {"source_metadata_changed", "source_content_changed"}:
                # Even an unchanged index revision can refer to an older checkout.
                # Reconcile the inventory before publishing a new query capsule.
                self._set_project(root, phase="inventory", status="queued", retry_after=0,
                                  last_error=result["stale_reason"], **_card_step_guard(row))
                return False
            if result.get("index_revision") and result["index_revision"] != revision:
                # The index changed after this capsule's revision was selected.
                # Leave it pending for the next scheduler pass.
                return False
            paths = [str(x.get("path")) for x in result.get("results", [])[:8] if x.get("path")]
            evidence_ids = list(dict.fromkeys(
                str(x["evidence_id"]) for x in result.get("results", []) if x.get("evidence_id")
            ))[:10]
            if not evidence_ids and not result.get("semantic_fallback_used"):
                # Assemble another context only when search supplied no evidence IDs.
                hybrid = self.services._hybrid_context(
                    root, query, workspace=workspace, max_tokens=int(self.cfg.get("hot_context_tokens", 1800)),
                    prefetched_rag_result=result,
                )
                evidence_ids = [str(x.get("evidence_id")) for x in (hybrid.get("evidence", []) if isinstance(hybrid, dict) else []) if x.get("evidence_id")][:10]
        capsule = {
            "intent": query,
            "paths": paths,
            "evidence_ids": evidence_ids,
            "symbols": graph.get("symbols", [])[:12] if isinstance(graph, dict) else [],
            "references": graph.get("references", [])[:12] if isinstance(graph, dict) else [],
            "deterministic": deterministic_hot,
            "semantic_fallback": result.get("semantic_fallback") if not deterministic_hot else None,
        }
        with self._db_lock, services_module.closing(self._connect()) as con, services_module.write_transaction(
            con, max_duration_seconds=5.0, rollback_label="preprocessor hot query",
        ):
            if not _card_step_current(con, row):
                return False
            con.execute(
                "INSERT OR REPLACE INTO hot_query_state(root,query,revision_hash,updated_at) VALUES(?,?,?,?)",
                (root, query, revision, services_module.time.time()),
            )
            con.execute(
                "INSERT OR REPLACE INTO task_capsules(root,query,revision_hash,capsule_json,updated_at) VALUES(?,?,?,?,?)",
                (root, query, revision, services_module.json_dumps(capsule, ensure_ascii=False), services_module.time.time()),
            )
        with self._stats_lock:
            self._stats["hot_queries"] += 1
            if deterministic_hot:
                self._stats["deterministic_hot_query_hits"] += 1
        return True

    def _step_diagnostics(self, row: dict[str, Any]) -> bool:
        from . import preprocess as services_module
        root = str(row["root"])

        def complete() -> bool:
            completed_at = services_module.time.time()
            interval = max(30, int(self.cfg.get("auto_recheck_seconds", 1800)))
            applied = self._set_project(
                root, phase="complete", status="complete", last_complete_at=completed_at,
                next_check_at=completed_at + interval, force_refresh=0, **_card_step_guard(row),
            )
            # Detached diagnostic checks have no registration to advance.
            return row.get("registered_at") is None or applied

        if self.cfg.get("idle_diagnostics_enabled", False) is not True:
            return complete()
        if self._gpu_yield() or not self._scheduler_background_allowed():
            return False

        profile = self._project_profile(root, self.services.repo_profile(root))
        validation_cmds = profile.get("validation_commands", [])
        if not validation_cmds:
            return complete()

        cmd_info = validation_cmds[0]
        cmd_value = (
            cmd_info.get("argv", cmd_info.get("command"))
            if isinstance(cmd_info, dict)
            else cmd_info
        )
        cmd_str = (
            services_module.json_dumps(cmd_value)
            if isinstance(cmd_value, (list, tuple))
            else str(cmd_value or "")
        )
        if not cmd_value:
            return complete()

        import subprocess
        from .process_utils import (
            ProcessCancelledError,
            hidden_run_kwargs,
            run_hidden,
        )
        if row.get("registered_at") is not None:
            with services_module.closing(self._read_connection()) as con:
                if not _card_step_current(con, row):
                    return False
        cleanup_error: BaseException | None = None

        class _DiagnosticCancelEvent:
            def is_set(cancel_event_self) -> bool:
                return self._gpu_yield()

        try:
            if isinstance(cmd_value, (list, tuple)):
                argv = [str(value) for value in cmd_value]
            else:
                argv = services_module.shlex.split(cmd_str, posix=(services_module.os.name != "nt"))
                if services_module.os.name == "nt":
                    argv = [
                        value[1:-1]
                        if len(value) >= 2
                        and (
                            (value.startswith('"') and value.endswith('"'))
                            or (value.startswith("'") and value.endswith("'"))
                        )
                        else value
                        for value in argv
                    ]
            if not argv or not argv[0]:
                raise ValueError("diagnostic command must contain an executable")
            if services_module.os.name == "nt" and services_module.Path(argv[0]).suffix.casefold() in {".cmd", ".bat"}:
                raise ValueError(
                    "Windows batch files are not permitted as idle diagnostic commands"
                )
            child_env = services_module.os.environ.copy()
            if services_module.Path(argv[0]).name.casefold().startswith(("python", "pypy")):
                # Python otherwise uses the active Windows code page for stdout,
                # while this capture is decoded as UTF-8 below.
                child_env["PYTHONIOENCODING"] = "utf-8"
            completed = run_hidden(
                argv,
                shell=False,
                cwd=root,
                env=child_env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15.0,
                cancel_event=_DiagnosticCancelEvent(),
                **hidden_run_kwargs(),
            )
            stdout, stderr = completed.stdout or "", completed.stderr or ""
            exit_code = completed.returncode
            preview = (stderr or stdout or "")[:2000]
            error_count = preview.lower().count("error")
        except ProcessCancelledError as exc:
            if getattr(exc, "cleanup_confirmed", True):
                return False
            cleanup_error = exc
            exit_code = -1
            detail = "diagnostic process-tree cleanup could not be verified"
            output = str(getattr(exc, "stderr", None) or getattr(exc, "output", None) or "").strip()
            preview = f"{detail}: {output}"[:2000] if output else detail
            error_count = 1
        except subprocess.TimeoutExpired as exc:
            exit_code = -1
            if getattr(exc, "cleanup_confirmed", True) is False:
                cleanup_error = exc
                output = str(exc.stderr or exc.output or "").strip()
                detail = "diagnostic process-tree cleanup could not be verified"
                preview = f"{detail}: {output}"[:2000] if output else detail
            else:
                preview = "diagnostic timed out after 15s"
            error_count = 1
        except Exception as exc:
            exit_code = -1
            cleanup_unconfirmed = (
                getattr(exc, "cleanup_confirmed", True) is False
                or getattr(exc, "tree_termination_confirmed", True) is False
            )
            if cleanup_unconfirmed:
                cleanup_error = exc
                detail = "diagnostic process-tree cleanup could not be verified"
                output = str(getattr(exc, "stderr", None) or getattr(exc, "output", None) or "").strip()
                preview = f"{detail}: {output}"[:2000] if output else detail
            else:
                preview = f"diagnostic failed: {exc}"
            error_count = 1

        def save_baseline(con: services_module.sqlite3.Connection) -> bool:
            if not _card_step_current(con, row):
                return False
            con.execute(
                "INSERT OR REPLACE INTO diagnostic_baselines(root, command, exit_code, error_count, stdout_preview, updated_at) VALUES(?, ?, ?, ?, ?, ?)",
                (root, cmd_str, exit_code, error_count, preview, services_module.time.time()),
            )
            return True

        stored = self._write_retry(save_baseline)
        if cleanup_error is not None:
            raise cleanup_error
        return bool(stored) and complete()

