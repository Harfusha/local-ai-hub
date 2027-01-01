"""Code assistance services: compression, FIM code completion, test generation, and patch validation."""

from __future__ import annotations

import ast
import json
import re
import sqlite3
import subprocess
import threading
from pathlib import Path
from typing import Any

from .budget import chars_for_tokens, estimate_tokens
from .cache import _completed_cache_result, stable_hash
from .execution_admission import request_budgeted
from .process_utils import hidden_run_kwargs
from .prompt_contracts import build_prompt
from .repository_scope import reject_retired_tenancy_fields
from .source_slice import read_source_document


def _safe_retry_count(value: Any) -> int:
    return value if type(value) is int and 0 <= value <= 1_000_000 else 0


def _compression_chunks(text: str, token_limit: int) -> list[str]:
    """Split without dropping Unicode or exceeding the estimated token budget."""
    if token_limit < 1:
        raise ValueError("compression token limit must be positive")
    chunks = []
    offset = 0
    while offset < len(text):
        lo, hi = 1, min(len(text) - offset, chars_for_tokens(token_limit))
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if estimate_tokens(text[offset:offset + mid]) <= token_limit:
                lo = mid
            else:
                hi = mid - 1
        chunks.append(text[offset:offset + lo])
        offset += lo
    return chunks


def compress(
    services: Any,
    args: dict[str, Any],
    *,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    reject_retired_tenancy_fields(args)
    def cancelled() -> dict[str, Any]:
        return {"success": False, "cancelled": True, "reason": "cancelled", "terminal": True, "retryable": False}

    if cancel_event is not None and cancel_event.is_set():
        return cancelled()
    text = str(args.get("text", ""))
    default_instruction = "Compress this while preserving facts, identifiers, numbers, decisions, errors and uncertainty."
    instruction = str(args.get("instruction", default_instruction))
    target_tokens = max(128, int(args.get("target_tokens", 900)))
    if not text.strip():
        return {"success": True, "text": "", "input_tokens": 0}

    models = services.config.get("models", {})
    models = models if isinstance(models, dict) else {}
    general_model = models.get("primary") or models.get("general") or models.get("fast_code") or ""
    from .model_retirement import is_retired_model_on_host
    # A retired primary must not shadow a usable configured foreground route.
    # Preserve the retired identity when no alternative exists so rejection
    # remains explicit at the inference boundary.
    if isinstance(general_model, str) and is_retired_model_on_host(general_model):
        general_model = next((model for role in ("general", "fast_code")
                              if isinstance(model := models.get(role), str) and model.strip()
                              and not is_retired_model_on_host(model)), general_model)
    profile = str(services.config.get("_hardware", {}).get("profile", "auto")).strip().lower()
    requested_role = args.get("model_role")
    requested_model = args.get("model")
    if requested_role is not None and requested_model not in (None, ""):
        return {
            "success": False, "status_code": 400, "terminal": True, "retryable": False,
            "error": "compress accepts only one of model_role or model",
        }
    if requested_role is not None:
        if type(requested_role) is not str or requested_role not in {"fast_code", "general"}:
            return {
                "success": False, "status_code": 400, "terminal": True, "retryable": False,
                "error": "compress model_role must be fast_code or general",
            }
        selected_model = models.get(requested_role)
        if type(selected_model) is not str or not selected_model.strip():
            return {
                "success": False, "status_code": 400, "terminal": True, "retryable": False,
                "error": f"compress model_role {requested_role!r} is not configured",
            }
        general_model = selected_model
    elif requested_model not in (None, ""):
        configured_models = {
            configured
            for configured in models.values()
            if type(configured) is str and configured.strip()
        }
        if type(requested_model) is not str or requested_model not in configured_models:
            return {
                "success": False, "status_code": 400, "terminal": True, "retryable": False,
                "error": "compress model must match a configured model",
            }
        general_model = requested_model
    fallback_model = models.get("compression_fallback")
    fallback_model = fallback_model.strip() if isinstance(fallback_model, str) else ""
    allow_automatic_fallback = (
        requested_role is None
        and requested_model in (None, "")
        and bool(fallback_model)
        and fallback_model != general_model
    )

    # Local AI deterministic compressor handles logs/repetitive diagnostics without
    # spending any local-model inference. Narrative text falls through to Ollama.
    if (instruction == default_instruction and requested_role is None and requested_model in (None, "") and services.deterministic is not None
            and bool(services.config.get("deterministic", {}).get("compression", True))):
        try:
            det = services.deterministic.compress_text(text, target_tokens)
        except Exception:
            det = {"success": False}
        if cancel_event is not None and cancel_event.is_set():
            return cancelled()
        if det.get("success") and float(det.get("confidence", 0.0)) >= float(services.config.get("deterministic", {}).get("compression_confidence", 0.88)):
            det["compression"] = {
                "input_tokens_est": estimate_tokens(text),
                "output_tokens_est": estimate_tokens(str(det.get("text", ""))),
                "chunks": 0, "method": "deterministic-script", "ollama_calls": 0,
            }
            return det

    # Restricted modes may use the deterministic compressor above, but must
    # never turn a low-confidence or explicit-model request into inference.
    state_dir = services.config.get("server", {}).get("state_dir")
    if state_dir is not None:
        from .operational_mode import load_operational_mode, operational_mode_gate_error
        rejection = operational_mode_gate_error(load_operational_mode(state_dir), "compress")
        if rejection is not None:
            return {**rejection, "model_operation_not_started": True}

    features = services.config.get("features", {})
    if isinstance(features, dict) and features.get("local_models") is False:
        return {"success": False, "error_code": "local_models_disabled", "operation_not_started": True,
                "terminal": True, "retryable": False}
    if allow_automatic_fallback and is_retired_model_on_host(fallback_model):
        allow_automatic_fallback = False
    if requested_role is None and requested_model in (None, "") and isinstance(general_model, str) and is_retired_model_on_host(general_model):
        return {"success": False, "error_code": "model_retired", "operation_not_started": True,
                "terminal": True, "retryable": False}

    chunk_tokens = int(services.config.get("token_saving", {}).get("compression_chunk_tokens", 4800))
    laya_context_budget = None
    root_value = args.get("root")
    supplied_evidence_ids = args.get("evidence_ids")
    if (
        services.laya_advisory_available()
        and estimate_tokens(text) > chunk_tokens
        and isinstance(root_value, str) and root_value.strip()
    ):
        evidence_ids = list(dict.fromkeys(
            item.strip() for item in supplied_evidence_ids
            if isinstance(item, str) and item.strip()
        ))[:64] if isinstance(supplied_evidence_ids, (list, tuple)) else []
        evidence_store = getattr(services, "evidence_store", None)
        get_many = getattr(evidence_store, "get_many", None)
        evaluate_laya = getattr(services, "evaluate_laya_advisory", None)
        if evidence_ids and callable(get_many) and callable(evaluate_laya):
            try:
                canonical_root = str(Path(root_value).expanduser().resolve(strict=True))
                if not Path(canonical_root).is_dir():
                    raise ValueError("repository root is not a directory")
                rows = get_many(evidence_ids, verify=True, root=canonical_root)
                verified = (
                    type(rows) is list and len(rows) == len(evidence_ids)
                    and all(
                        type(row) is dict
                        and row.get("success") is True
                        and row.get("evidence_id") == evidence_id
                        and row.get("root") == canonical_root
                        and row.get("stale") is False
                        for row, evidence_id in zip(rows, evidence_ids, strict=True)
                    )
                )
                if verified:
                    suggestion = evaluate_laya(
                        {
                            "action": "evaluate_decision",
                            "decision": {
                                "category": "context_budget",
                                "evidence_ids": evidence_ids,
                                "options": ["compact", "standard"],
                                "state": {
                                    "operation": "compress",
                                    "input_tokens": str(estimate_tokens(text)),
                                    "target_tokens": str(target_tokens),
                                    "chunk_tokens": str(chunk_tokens),
                                },
                                "training_content": {
                                    "task_input": instruction.encode("utf-8", errors="replace")[:2048].decode("utf-8", errors="ignore"),
                                },
                            },
                        },
                        root=canonical_root,
                        baseline={
                            "method": "compression_chunk_budget",
                            "suggestion": "standard",
                            "evidence_id": evidence_ids[0],
                        },
                    )
                    if suggestion == "compact":
                        chunk_tokens = max(512, int(chunk_tokens * 0.75))
                        laya_context_budget = suggestion
                        from .laya_usage import record_laya_usage
                        record_laya_usage(services, "context_budget", "applied", "changed_budget")
                    elif suggestion == "standard":
                        from .laya_usage import record_laya_usage
                        record_laya_usage(services, "context_budget", "accepted_unchanged", "same_as_baseline")
            except Exception:
                laya_context_budget = None
    if not isinstance(general_model, str) or not general_model.strip():
        return {"success": False, "terminal": True, "retryable": False,
                "error_code": "model_not_configured", "operation_not_started": True}
    # Reserve room for the prompt and output against the configured model
    # context. The fallback must fit the same chunks as the primary.
    policy = getattr(services, "model_policy", None)
    profile_for = getattr(policy, "profile", None)
    if callable(profile_for):
        candidates = [general_model] + ([fallback_model] if allow_automatic_fallback else [])
        for candidate in candidates:
            hint = profile_for(candidate, output_tokens=max(700, target_tokens))
            package = build_prompt(operation="compress", model=candidate, profile=profile,
                                   task=f"{instruction}\nChunk 999999/999999", context="")
            available = hint.prompt_budget_tokens - estimate_tokens(package.user) - estimate_tokens(package.system) - 128
            if available < 128:
                return {"success": False, "terminal": True, "retryable": False,
                        "error_code": "compression_context_exceeded",
                        "error": "The configured model context cannot fit the compression prompt."}
            chunk_tokens = min(chunk_tokens, available)
    chunks = _compression_chunks(text, max(1, chunk_tokens))
    summaries: list[str] = []
    per_chunk_out = max(128, min(700, chunk_tokens // 4, target_tokens // len(chunks) + 120))

    def incomplete_generation(result: dict[str, Any]) -> bool:
        if result.get("success") is True and (not _completed_cache_result(result)
                or not isinstance(result.get("text"), str) or not result["text"].strip()):
            return True
        return any(result.get(key) for key in (
            "outcome_unknown", "cleanup_unconfirmed", "in_progress", "timed_out",
            "cancelled", "preempted", "partial", "output_truncated", "_lah_partial_response",
        ))

    def generate_compression(
        model: str,
        user_prompt: str,
        system_prompt: str,
        max_tokens: int,
        *,
        source: str,
    ) -> dict[str, Any]:
        generate_kwargs = {
            "source": source,
            "priority": int(args.get("priority", 4)),
            "internal": True,
        }
        if cancel_event is not None:
            generate_kwargs["cancel_event"] = cancel_event
        result = services._generate(
            model, user_prompt, system_prompt, max_tokens, 0.1, **generate_kwargs
        )
        if incomplete_generation(result):
            return {**result, "success": False, "retryable": False}
        if result.get("success") or not allow_automatic_fallback:
            return result
        if (result.get("last_admission_reason") != "resource_pressure"
                or any(result.get(key) for key in ("outcome_unknown", "in_progress", "cleanup_unconfirmed", "cancelled"))):
            return result

        fallback = services._generate(
            fallback_model, user_prompt, system_prompt, max_tokens, 0.1,
            **generate_kwargs,
        )
        if incomplete_generation(fallback):
            return {**fallback, "success": False, "retryable": False}
        if fallback.get("success"):
            fallback.setdefault("model", fallback_model)
            fallback["model_fallback"] = {
                "from": model,
                "to": fallback_model,
                "reason": "resource_pressure",
            }
            return fallback
        result["fallback_attempt"] = {
            "model": fallback_model,
            "error_code": fallback.get("error_code"),
            "error": fallback.get("error"),
        }
        return result

    for index, chunk in enumerate(chunks):
        if cancel_event is not None and cancel_event.is_set():
            return cancelled()
        package = build_prompt(
            operation="compress",
            model=general_model,
            profile=str(getattr(services, "config", {}).get("_hardware", {}).get("profile", "auto")),
            task=f"{instruction}\nChunk {index + 1}/{len(chunks)}",
            context=chunk,
        )
        result = generate_compression(
            general_model, package.user, package.system, per_chunk_out,
            source="compress:map",
        )
        if not result.get("success"):
            return result
        summaries.append(str(result.get("text", "")))
        map_fallback = result.get("model_fallback")

    # Large map outputs can exceed one model context. Merge adjacent
    # summaries in a bounded tree before the final reduction.
    reduction_limit = max(1, chunk_tokens)
    combined = "\n\n".join(summaries)
    while len(summaries) > 1 and estimate_tokens(combined) > reduction_limit:
        merged: list[str] = []
        for index in range(0, len(summaries), 2):
            if cancel_event is not None and cancel_event.is_set():
                return cancelled()
            pair = summaries[index:index + 2]
            if len(pair) == 1:
                merged.append(pair[0])
                continue
            context = "\n\n".join(pair)
            if estimate_tokens(context) > reduction_limit:
                return {"success": False, "terminal": True, "retryable": False,
                        "error_code": "compression_context_exceeded",
                        "error": "A generated summary exceeds the reduction context."}
            package = build_prompt(
                operation="compress", model=general_model,
                profile=str(getattr(services, "config", {}).get("_hardware", {}).get("profile", "auto")),
                task=f"{instruction}\nMerge these summaries while preserving their facts.",
                context=context,
            )
            result = generate_compression(
                general_model, package.user, package.system,
                min(per_chunk_out, max(128, reduction_limit // 4)), source="compress:merge",
            )
            if not result.get("success"):
                return result
            merged.append(str(result.get("text", "")))
        summaries = merged
        combined = "\n\n".join(summaries)
    if len(chunks) > 1 and estimate_tokens(combined) > reduction_limit:
        return {"success": False, "terminal": True, "retryable": False,
                "error_code": "compression_context_exceeded",
                "error": "A generated summary exceeds the reduction context."}
    if cancel_event is not None and cancel_event.is_set():
        return cancelled()
    if len(chunks) > 1 or estimate_tokens(combined) > target_tokens:
        package = build_prompt(
            operation="compress",
            model=general_model,
            profile=str(getattr(services, "config", {}).get("_hardware", {}).get("profile", "auto")),
            task=f"{instruction}\nTarget: <= {target_tokens} estimated tokens.",
            context=combined,
        )
        final = generate_compression(
            general_model, package.user, package.system, target_tokens,
            source="compress:reduce",
        )
    else:
        final = {
            "success": True,
            "model": result.get("model", general_model),
            "text": combined,
        }
        if isinstance(map_fallback, dict):
            final["model_fallback"] = map_fallback
    if incomplete_generation(final):
        return {**final, "success": False, "retryable": False}
    if cancel_event is not None and cancel_event.is_set():
        return cancelled()
    final["compression"] = {
        "input_tokens_est": estimate_tokens(text),
        "output_tokens_est": estimate_tokens(str(final.get("text", ""))),
        "chunks": len(chunks),
    }
    if laya_context_budget is not None:
        final["laya_context_budget"] = laya_context_budget
    return services.artifacts.compact(final, kind="compress")


@request_budgeted
def complete_code(
    services: Any,
    args: dict[str, Any],
    *,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    """Low-latency FIM (Fill-In-The-Middle) code completion for tab auto-complete."""
    reject_retired_tenancy_fields(args)
    if cancel_event is not None and cancel_event.is_set():
        return {"success": False, "cancelled": True, "reason": "cancelled", "validated": False}
    prefix = args.get("prefix", "")
    suffix = args.get("suffix", "")
    max_tokens = args.get("max_tokens", 80)
    language = args.get("language", "auto")
    if (not isinstance(prefix, str) or not isinstance(suffix, str)
            or type(max_tokens) is not int or not 1 <= max_tokens <= 256
            or not isinstance(language, str) or not language.strip() or len(language) > 32):
        return {"success": False, "error_code": "invalid_request", "validated": False,
                "error": "prefix and suffix must be strings; max_tokens must be an integer in [1,256]; language must be a non-empty string of at most 32 characters",
                "terminal": True, "retryable": False}
    selected = args.get("model")
    if selected is not None and (not isinstance(selected, str) or not selected or selected != selected.strip() or chr(0) in selected):
        return {"success": False, "error_code": "invalid_model", "error": "model must be a valid model name",
                "terminal": True, "retryable": False, "validated": False}
    models = services.config.get("models", {})
    model = selected or ((models.get("primary") or models.get("fast_code") or models.get("general"))
                         if isinstance(models, dict) else "")
    if not isinstance(model, str) or not model.strip() or model != model.strip() or chr(0) in model:
        return {"success": False, "error_code": "completion_model_not_configured",
                "error": "Configure a code model or select one explicitly.", "terminal": True,
                "retryable": False, "operation_not_started": True, "validated": False}
    qwen_fim = re.search(r"qwen(?:2(?:\.5)?|3)?[-_.]?coder", model, re.IGNORECASE) is not None
    if qwen_fim:
        prompt = f"<|fim_prefix|>{prefix}<|fim_suffix|>{suffix}<|fim_middle|>"
        system = ""
        generation_options = {"raw": True, "stop": ["<|fim_prefix|>", "<|fim_suffix|>", "<|fim_middle|>",
                                                  "<|endoftext|>", "<|file_separator|>"]}
        # An insertion into an unfinished line should stop at the line boundary.
        # Leave block starts and multiline suffixes eligible for multiline FIM.
        line = prefix.rsplit("\n", 1)[-1]
        if (line.strip() and not line.rstrip().endswith(":") and line[-1:].isspace()
                and not suffix):
            generation_options["stop"].append("\n")
        contract = "qwen-fim-v1"
    else:
        # Chat models need an instruction instead of Qwen-specific special tokens.
        prompt = json.dumps({"prefix": prefix, "suffix": suffix}, ensure_ascii=False, separators=(",", ":"))
        system = ("Complete the code between the supplied prefix and suffix. Return only the missing code, "
                  "including necessary whitespace. Do not include markdown or repeat either side.")
        generation_options = {}
        contract = "code-insertion-v1"
    # The shared generation owner qualifies the exact raw FIM prompt and
    # stop tokens, then owns cache identity, subscribers and physical work.
    # Preserve the complete caller input; an oversized context is rejected.
    result = services._generate(
        model, prompt, system, max_tokens, 0.0,
        source="complete_code", priority=int(args.get("priority", 5)),
        **generation_options,
        allow_model_fallback=False, request_timeout_seconds=max(6.0, min(30.0, max_tokens / 4)),
        route={"task_kind": "code_generation", "purpose": "complete_code", "language": "en",
               "domain": "code", "prompt_contract": contract, "recipe_version": "direct-v1",
               "advisory_model": model, "local_only": True,
               **({"model_override": True, "model": model} if selected is not None else {})},
        **({"cancel_event": cancel_event} if cancel_event is not None else {}),
    )
    repeated = result.get("_lah_repetition_loop_detected") is True
    if repeated or result.get("success") is not True or not _completed_cache_result(result) or any(result.get(flag) for flag in (
            "outcome_unknown", "cleanup_unconfirmed", "in_progress", "timed_out", "cancelled",
            "preempted", "partial", "output_truncated", "_lah_partial_response")):
        failure = {**result, "success": False, "validated": False}
        if result.get("_lah_partial_response") is True:
            failure["partial"] = True
        if repeated:
            failure.update(
                error=str(result.get("error") or "model output repetition loop detected"),
                error_code=result.get("error_code") or "model_repetition_loop",
                repetition_loop_detected=True, model=str(result.get("model") or model),
                terminal=result.get("terminal", True), retryable=False,
                retry_count=_safe_retry_count(result.get("_lah_retry_count", result.get("retry_count"))),
            )
        if any(failure.get(flag) is True for flag in ("outcome_unknown", "cleanup_unconfirmed", "in_progress")):
            failure["retryable"] = False
            failure["terminal"] = False
        return failure
    if cancel_event is not None and cancel_event.is_set():
        return {**result, "success": False, "cancelled": True, "reason": "cancelled", "validated": False}
    completion = result.get("text")
    if not isinstance(completion, str) or not completion.strip():
        return {**result, "success": False, "error": "Model returned an empty completion.", "validated": False}
    validated = False
    if language.strip().casefold() == "python":
        try:
            ast.parse(prefix + completion + suffix)
        except (SyntaxError, ValueError):
            failure = {key: value for key, value in result.items() if key not in {"text", "completion"}}
            return {
                **failure,
                "success": False,
                "error_code": "invalid_python_completion",
                "error": "Model completion produced invalid Python syntax.",
                "validation": "python_syntax",
                "validated": False,
            }
        validated = True
    validation = "python_syntax" if validated else "not_run"
    return {**result, "completion": completion, "validation": validation, "validated": validated}


def _test_source_context(root: str, path: str, symbol: str, code_index: Any, declaration: Any = None,
                         cancel_event: threading.Event | None = None) -> dict[str, Any]:
    """Select source from one bounded, validated file snapshot."""
    def cancelled() -> bool:
        return cancel_event is not None and cancel_event.is_set()

    cancellation = {"success": False, "cancelled": True, "reason": "cancelled"}
    if cancelled():
        return cancellation
    document = read_source_document(root, path)
    if document.get("success") is not True:
        return document
    content = document.pop("_content")
    if cancelled():
        return cancellation
    start, end = 1, document["total_lines"]
    if symbol and code_index is not None:
        try:
            declaration = declaration or code_index.inspect_symbol(root, symbol)
            indexed_path = Path(root) / str(declaration.get("path", ""))
            if (declaration.get("success") is True
                    and indexed_path.resolve() == Path(document["path"]).resolve()
                    and type(declaration.get("line")) is int
                    and type(declaration.get("end_line")) is int
                    and 1 <= declaration["line"] <= declaration["end_line"] <= end):
                start, end = declaration["line"], declaration["end_line"]
        except Exception:  # The source file remains authoritative if the optional index is unavailable.
            pass
    if start == 1 and end == document["total_lines"]:
        return {**document, "text": content}
    import io

    parts = []
    for line_number, line in enumerate(io.StringIO(content, newline=""), 1):
        if line_number % 200 == 0 and cancelled():
            return cancellation
        if line_number >= start:
            parts.append(line)
        if line_number >= end:
            break
    return {**document, "text": "".join(parts)}


def generate_tests(
    services: Any,
    payload: dict[str, Any],
    *,
    cancel_event: threading.Event | None = None,
    diff_context: bool = False,
) -> dict[str, Any]:
    """Generate complete unit test code for a symbol or file."""
    reject_retired_tenancy_fields(payload)
    if cancel_event is not None and cancel_event.is_set():
        return {"success": False, "cancelled": True, "reason": "cancelled"}
    symbol = str(payload.get("symbol", ""))
    code_context = payload.get("code") if isinstance(payload.get("code"), str) else ""
    framework = str(payload.get("framework", "auto")).lower()
    path = str(payload.get("path", payload.get("file", "")))
    root = str(payload.get("root", "."))
    template_only = bool(payload.get("template_only") or payload.get("deterministic"))

    code_index = getattr(services, "code_index", None)
    declaration = None
    if not template_only and not code_context and not path and symbol and code_index is not None:
        try:
            declaration = code_index.inspect_symbol(root, symbol)
            if declaration.get("success") is True and isinstance(declaration.get("path"), str):
                path = declaration["path"]
        except Exception:  # The index is optional.
            declaration = None
    if not template_only and not code_context and path:
        source = _test_source_context(root, path, symbol, code_index, declaration, cancel_event)
        if source.get("success") is not True:
            return {**source, "complete": False}
        code_context = source["text"]
    if not template_only and not code_context.strip():
        return {"success": False, "error_code": "source_unavailable",
                "error": "Provide source code, a readable workspace file, or an indexed symbol.",
                "complete": False}

    if not framework or framework == "auto":
        if diff_context and not path:
            framework = "auto"
        elif path.endswith(".cs"):
            framework = "nunit"
        elif path.endswith(".py"):
            framework = "pytest"
        elif path.endswith((".ts", ".js", ".tsx", ".jsx")):
            framework = "jest"
        else:
            framework = "pytest"

    if cancel_event is not None and cancel_event.is_set():
        return {"success": False, "cancelled": True, "reason": "cancelled"}
    if template_only:
        clean_sym = re.sub(r"[^A-Za-z0-9_]", "_", symbol) or "target"
        pending_reason = "Replace scaffold with behavior-based assertions before enabling this test."
        if framework == "pytest":
            scaffold = (
                "import pytest\n\n"
                f"@pytest.mark.skip(reason={json.dumps(pending_reason, separators=(',', ':'))})\n"
                f"def test_{clean_sym}_basic():\n"
                f"    \"\"\"Unit test scaffold for {clean_sym}.\"\"\"\n"
                f"    # TODO: instantiate and verify {clean_sym} behavior\n"
                '    pytest.fail("TODO: implement behavior-based assertions")\n'
            )
        elif framework == "jest":
            scaffold = (
                f"describe('{clean_sym}', () => {{\n"
                f"    it.skip('basic behavior', () => {{\n"
                f"        // TODO: test {clean_sym}\n"
                "        throw new Error('TODO: implement behavior-based assertions');\n"
                "    });\n"
                "});\n"
            )
        elif framework == "nunit":
            scaffold = (
                "using NUnit.Framework;\n\n"
                "[TestFixture]\n"
                f"public class {clean_sym}Tests {{\n"
                f"    [Test, Ignore({json.dumps(pending_reason, separators=(',', ':'))})]\n"
                "    public void Test_Basic() {\n"
                '        Assert.Fail("TODO: implement behavior-based assertions");\n'
                "    }\n"
                "}\n"
            )
        else:
            scaffold = (
                f"def test_{clean_sym}_basic():\n"
                f"    raise NotImplementedError({json.dumps(pending_reason, separators=(',', ':'))})\n"
            )
        return {
            "success": True,
            "framework": framework,
            "test_code": scaffold,
            "method": "template-scaffold",
            "complete": False,
            "requires_review": True,
            "symbol": symbol,
            "path": path,
        }

    # Source may itself contain Markdown examples. Delimit it with a fence
    # longer than any literal backtick run, preserving the original bytes.
    source_fence = "`" * (1 + max(
        (match.end() - match.start() for match in re.finditer(r"`{3,}", code_context)), default=2))
    source_context = (
        f"Git diff:\n{source_fence}diff\n{code_context}\n{source_fence}\n\n" if diff_context else
        f"File: {path}\nSymbol: {symbol}\n\n{source_fence}\n{code_context}\n{source_fence}\n\n"
    )
    business_logic_context = None
    preprocessor = getattr(services, "preprocessor", None)
    search_business_logic = getattr(preprocessor, "search_project_business_logic", None)
    repo_tools = getattr(services, "repo_tools", None)
    search_terms = getattr(repo_tools, "search_terms", None)
    if str(payload.get("root", "")).strip():
        from .repository_scope import authorized_repository_root
        from .repo_knowledge import attach_knowledge_context, build_knowledge_context
        from .knowledge_chat_candidates import append_business_logic_context

        try:
            scope = authorized_repository_root(services.config, root)
            raw_query = f"{symbol} {path}\n{code_context[:1600]}".strip()
            try:
                query_terms = list(search_terms(raw_query))[:8] if callable(search_terms) else []
            except Exception:
                query_terms = []
            query = " ".join(map(str, query_terms)) if query_terms else raw_query[:2000]
            base_tokens = estimate_tokens(source_context)
            max_context = base_tokens + 640
            packed = {"success": True, "context": source_context, "estimated_tokens": base_tokens}
            # Reserve at most 400 of the existing 640 additional tokens for
            # current repository declarations before considering provisional
            # generated evidence. No second declaration-catalog lookup.
            # Indexed business terms split symbol/path compounds; present
            # those same lexical anchors to the declaration reader.
            declaration_query = " ".join(re.findall(r"[^\W_]+", query, re.UNICODE))[:2000]
            try:
                knowledge = build_knowledge_context(scope, declaration_query, token_budget=398, prioritize_reviewed=True)
                packed = attach_knowledge_context(packed, knowledge, token_budget=max_context)
            except Exception:
                knowledge = {"status": "unavailable", "text": "", "needs_revalidation": True}
            attached = knowledge.get("context_records", []) if packed.get("knowledge_context_digest") else []
            if callable(search_business_logic) and query_terms:
                try:
                    search_result = search_business_logic(scope, query, 4, match_mode="relevant")
                    packed = append_business_logic_context(packed, search_result, max_context, reviewed_records=attached)
                except Exception:
                    packed["business_logic_context"] = {"status": "unavailable", "included": [],
                                                         "included_count": 0, "omitted_count": 0,
                                                         "coverage_complete": False}
            business_logic_context = packed.get("business_logic_context")
            if knowledge.get("status") not in {"uninitialized", "skipped"}:
                if business_logic_context is None:
                    business_logic_context = {"status": "not_requested", "included": [], "included_count": 0,
                                              "omitted_count": 0, "coverage_complete": False}
                retrieval = packed.get("retrieval", {})
                business_logic_context["declaration_context"] = {
                    "status": retrieval.get("knowledge_context_status", knowledge.get("status")),
                    "included_count": len(attached),
                    "reviewed_current_count": sum(row.get("review_status") == "reviewed_current" for row in attached),
                    "excluded_stale_count": knowledge.get("excluded_stale", 0),
                    "declared_conflict_candidate_count": knowledge.get("declared_conflict_candidate_count", 0),
                    "needs_revalidation": bool(retrieval.get("knowledge_needs_revalidation", knowledge.get("needs_revalidation"))),
                }
            source_context = packed.get("context", source_context)
        except Exception:
            # Business context is optional; current source remains the test authority.
            business_logic_context = {"status": "unavailable", "included": [], "included_count": 0,
                                      "omitted_count": 0, "coverage_complete": False}
    framework_instruction = ("the appropriate test framework for each changed file"
                             if diff_context and framework == "auto" else framework)
    prompt = (
        f"Generate idiomatic, self-contained unit tests using {framework_instruction} for "
        f"{'the changes in this diff' if diff_context else 'this code'}:\n\n"
        f"{source_context}"
        "Requirements:\n"
        "- Cover happy path, edge cases, and error conditions\n"
        "- Use proper assertions\n"
        "- Return ONLY the executable test code inside markdown code blocks\n"
    )
    models = services.config.get("models", {})
    model = models.get("primary") or models.get("fast_code") or models.get("general")
    if not isinstance(model, str) or not model.strip():
        return {"success": False, "error_code": "model_not_configured", "operation_not_started": True}
    laya_model_route = None
    classifier = getattr(getattr(services, "router", None), "classify", None)
    if callable(classifier) and isinstance(payload.get("root"), str) and payload.get("root", "").strip():
        try:
            route = classifier(
                f"Generate tests for {symbol} in {path}", code_context, "code", "fast",
            )
            route["complexity"] = "fast"
            route["model"] = model
            route_args = dict(payload)
            if path:
                route_args["changed_paths"] = [path]
            if cancel_event is not None and cancel_event.is_set():
                return {"success": False, "cancelled": True, "reason": "cancelled"}
            laya_model_route = services._request_laya_model_route(
                route_args,
                route,
                f"Generate tests for {symbol} in {path}",
                code_context,
                cancel_event=cancel_event,
            )
            if laya_model_route is not None:
                model = str(route["model"])
        except Exception:
            laya_model_route = None
    if cancel_event is not None and cancel_event.is_set():
        return {"success": False, "cancelled": True, "reason": "cancelled"}
    # This operation selects its model from configuration, even when a
    # routing advisory has changed the initial choice.
    from .model_retirement import is_retired_model_on_host
    if is_retired_model_on_host(model):
        return {"success": False, "error_code": "model_retired", "complete": False,
                "operation_not_started": True, "request_not_sent": True,
                "terminal": True, "retryable": False}
    res = services._generate(model, prompt, "You are an expert test engineer.", 1500, 0.2, source="generate_tests", priority=5,
                             adaptive_output=True,
                             **({"cancel_event": cancel_event} if cancel_event is not None else {}))
    # Preserve the physical outcome before interpreting caller cancellation.
    if any(res.get(key) for key in ("outcome_unknown", "cleanup_unconfirmed", "in_progress")):
        return {**res, "success": False, "complete": False, "retryable": False}
    if any(res.get(key) for key in ("timed_out", "cancelled", "preempted", "partial", "output_truncated", "_lah_partial_response")):
        return {**res, "success": False, "complete": False}
    if cancel_event is not None and cancel_event.is_set():
        return {"success": False, "cancelled": True, "reason": "cancelled"}
    if not res.get("success"):
        return res
    if not _completed_cache_result(res):
        return {**res, "success": False, "complete": False}
    raw_code = res.get("text")
    if not isinstance(raw_code, str):
        raw_code = ""
    blocks = list(re.finditer(r"```([A-Za-z0-9_+-]*)[ \t]*\r?\n(.*?)```", raw_code, re.DOTALL))
    if "```" in raw_code and (not blocks or raw_code.count("```") != 2 * len(blocks)):
        return {"success": False, "error_code": "model_output_incomplete",
                "error": "Model returned an unclosed test-code block.", "complete": False}
    languages = {block.group(1).casefold() for block in blocks if block.group(1)}
    aliases = {"py": "python", "js": "javascript", "ts": "typescript", "cs": "csharp"}
    languages = {aliases.get(language, language) for language in languages}
    if len(languages) > 1:
        if not diff_context:
            return {"success": False, "error_code": "model_output_mixed_test_blocks",
                    "error": "Generated test blocks use different languages; separate them into files.",
                    "test_code": raw_code, "complete": False}
        # A repository diff can span languages. Keep those tests in separate
        # fenced blocks instead of combining incompatible source into one file.
        grouped: dict[str, list[str]] = {}
        for block in blocks:
            language = aliases.get(block.group(1).casefold(), block.group(1).casefold())
            if not language or not block.group(2).strip():
                return {"success": False, "error_code": "model_output_no_tests",
                        "error": "Mixed test blocks require a language and code.", "complete": False}
            grouped.setdefault(language, []).append(block.group(2).strip())
        for language, parts in grouped.items():
            code = "\n\n".join(parts)
            if language == "python":
                try:
                    tree = ast.parse(code)
                except (SyntaxError, ValueError):
                    return {"success": False, "error_code": "model_output_invalid_python",
                            "error": "Generated Python test code has invalid syntax.", "complete": False}
                has_tests = any(isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                                and node.name.startswith("test_") for node in ast.walk(tree))
            else:
                has_tests = bool(re.search(
                    r"\b(?:it|test|describe)(?:\.(?:only|skip|each))?\s*\(|"
                    r"\[(?:Test|TestMethod|Fact|Theory)(?:\s*\]|\()|"
                    r"@(?:Test|ParameterizedTest)\b|(?m:^\s*func\s+Test\w+\s*\()|"
                    r"#\[(?:test|tokio::test)\]", code,
                ))
            if not has_tests:
                return {"success": False, "error_code": "model_output_no_tests",
                        "error": "A generated language block contains no recognizable tests.", "complete": False}
        fence = chr(96) * 3
        test_code = "\n\n".join(f"{fence}{language}\n" + "\n\n".join(parts) + f"\n{fence}"
                                for language, parts in grouped.items())
        return {"success": True, "framework": "mixed", "test_code": test_code,
                "test_code_format": "fenced_multiple_languages", "model": model, **({"laya_model_route": laya_model_route} if laya_model_route is not None else {}),
                "symbol": symbol, "path": path, "requires_review": True}
    test_code = "\n\n".join(block.group(2).strip() for block in blocks) if blocks else raw_code.strip()
    if not test_code:
        return {"success": False, "error_code": "model_empty_response",
                "error": "Model returned no test code.", "complete": False}
    validation_framework = framework
    python_tests = not languages and re.search(r"(?m)^\s*(?:async\s+)?def\s+test_\w+\s*\(", test_code)
    if framework == "auto" and ("python" in languages or python_tests):
        validation_framework = "pytest"
    if validation_framework in {"pytest", "unittest"}:
        # A completed model response can still contain prose or incomplete
        # Python. Parse without importing or executing generated code.
        try:
            tree = ast.parse(test_code)
        except (SyntaxError, ValueError) as exc:
            return {"success": False, "error_code": "model_output_invalid_python",
                    "error": "Generated Python test code has invalid syntax.",
                    "test_code": test_code, "complete": False,
                    "line": getattr(exc, "lineno", None)}
        def is_test_function(node):
            return isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_")

        def is_unittest_class(node):
            return isinstance(node, ast.ClassDef) and any(
                (isinstance(base, ast.Name) and base.id == "TestCase")
                or (isinstance(base, ast.Attribute) and base.attr == "TestCase")
                for base in node.bases
            )

        has_tests = any(
            is_test_function(node) or (
                isinstance(node, ast.ClassDef) and node.name.startswith("Test")
                and any(is_test_function(member) for member in node.body)
            ) or (
                is_unittest_class(node) and any(
                    isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)) and member.name.startswith("test")
                    for member in node.body
                )
            )
            for node in tree.body
        )
        if not has_tests:
            return {"success": False, "error_code": "model_output_no_tests",
                    "error": "Generated Python contains no discoverable pytest tests.",
                    "test_code": test_code, "complete": False}
    if framework == "auto" and validation_framework == "auto":
        test_markers = (
            r"(?m)^\s*(?:async\s+)?def\s+test_\w+\s*\(",
            r"\b(?:it|test|describe)(?:\.(?:only|skip|each))?\s*\(",
            r"\[(?:Test|TestMethod|Fact|Theory)(?:\s*\]|\()",
            r"@(?:Test|ParameterizedTest)\b",
            r"(?m)^\s*func\s+Test\w+\s*\(",
            r"#\[(?:test|tokio::test)\]",
        )
        if not any(re.search(pattern, test_code) for pattern in test_markers):
            return {"success": False, "error_code": "model_output_no_tests",
                    "error": "Generated output contains no recognizable tests.",
                    "test_code": test_code, "complete": False}
    result = {
        "success": True,
        "framework": framework,
        "test_code": test_code,
        "model": model,
        "symbol": symbol,
        "path": path,
    }
    if laya_model_route is not None:
        result["laya_model_route"] = laya_model_route
    if business_logic_context is not None:
        result["business_logic_context"] = business_logic_context
    return result


def generate_tests_for_diff(
    services: Any, root: str, *, diff: str | None = None, path: str | None = None,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    """Generate test code from the actual diff; keep source analysis cacheable."""
    if cancel_event is not None and cancel_event.is_set():
        return {"success": False, "cancelled": True, "reason": "cancelled"}
    if diff is not None and not isinstance(diff, str):
        return {"success": False, "error_code": "invalid_diff", "error": "diff must be a string"}
    source_truncated = False
    if not diff:
        if services.deterministic is None:
            return {"success": False, "error_code": "diff_required", "error": "Provide a diff or enable repository indexing."}
        diff_result = services.deterministic.git_diff(root, path=path)
        if diff_result.get("success") is False:
            return diff_result
        source_truncated = diff_result.get("truncated") if type(diff_result.get("truncated")) is bool else None
        diff = diff_result.get("diff")
    if not isinstance(diff, str) or not diff.strip():
        return {"success": False, "error_code": "diff_required", "error": "No diff content provided or found."}
    analysis = {}
    if services.deterministic is not None:
        # An unavailable local index must not block generation from a supplied diff.
        try:
            analysis = services.deterministic_operation(
                "generate-tests-for-diff", root, {"diff": stable_hash(diff), "path": path},
                lambda: services.deterministic.generate_tests_for_diff(root, diff=diff, path=path),
            )
        except sqlite3.OperationalError:
            analysis = {"analysis_degraded": True}
    generated = generate_tests(services, {"root": root, "code": diff, "path": path or ""},
                               cancel_event=cancel_event, diff_context=True)
    if generated.get("success") is not True:
        return {**generated, "analysis": analysis, "complete": False}
    # Keep one copy of generated code in the public diff response. Duplicating
    # it under both names can exhaust the MCP response budget.
    return {**{k: v for k, v in analysis.items() if k != "test_skeleton"},
            **{k: v for k, v in generated.items() if k != "test_code"},
            "test_skeleton": generated["test_code"], "complete": source_truncated is False,
            "source_truncated": source_truncated,
            "validated": False, "requires_review": True}


def validate_patch(services: Any, payload: dict[str, Any]) -> dict[str, Any]:
    """Validate whether a diff patch applies cleanly and preserves valid syntax."""
    reject_retired_tenancy_fields(payload)
    if services is not None and payload.get("root"):
        from .repository_scope import RepositoryScopeError, authorized_repository_root
        try:
            payload = {**payload, "root": authorized_repository_root(services.config, payload["root"])}
        except RepositoryScopeError as exc:
            return {"success": False, "status_code": exc.status_code, "error_code": exc.code,
                    "error": str(exc), "terminal": True, "retryable": False,
                    "operation_not_started": True}
    diff_text = payload.get("patch", payload.get("diff", ""))
    if not isinstance(diff_text, str):
        return {
            "success": False,
            "status_code": 400,
            "terminal": True,
            "retryable": False,
            "error_code": "invalid_patch",
            "error": "patch must be a string",
        }
    if not diff_text.strip():
        return {
            "success": False,
            "status_code": 400,
            "terminal": True,
            "retryable": False,
            "error_code": "patch_required",
            "error": "empty patch",
        }

    affected_files: list[str] = []
    syntax_errors: list[str] = []
    previous_old: str | None = None
    hunks = 0
    old_remaining = new_remaining = 0
    hunk_errors: list[str] = []

    def patch_path(raw: str) -> str | None:
        value = raw.strip().split("\t", 1)[0].replace("\\", "/")
        if value == "/dev/null":
            return value
        if value.startswith(("a/", "b/")):
            value = value[2:]
        parts = value.split("/")
        if (not value or value.startswith("/") or re.match(r"^[A-Za-z]:", value)
                or "\x00" in value or any(part in {"", ".", ".."} for part in parts)):
            return None
        return value

    for line in diff_text.splitlines():
        if old_remaining or new_remaining:
            if line.startswith("\\ No newline at end of file"):
                continue
            if line.startswith((" ", "-", "+")):
                old_used, new_used = int(line[0] != "+"), int(line[0] != "-")
                if old_used > old_remaining or new_used > new_remaining:
                    hunk_errors.append("hunk line counts do not match header")
                old_remaining = max(0, old_remaining - old_used)
                new_remaining = max(0, new_remaining - new_used)
                continue
            hunk_errors.append("hunk ended before its declared line counts")
            old_remaining = new_remaining = 0
        if line.startswith("--- "):
            previous_old = patch_path(line[4:])
            if previous_old is None:
                syntax_errors.append("invalid old patch path")
        elif line.startswith("+++ "):
            current = patch_path(line[4:])
            if previous_old is None or current is None:
                syntax_errors.append("patch file header is malformed")
            elif current != "/dev/null":
                affected_files.append(current)
            elif previous_old != "/dev/null":
                affected_files.append(previous_old)
            else:
                syntax_errors.append("patch has no file path")
            previous_old = None
        elif line.startswith("@@ "):
            hunk = re.match(r"^@@ -[0-9]{1,9}(?:,([0-9]{1,9}))? \+[0-9]{1,9}(?:,([0-9]{1,9}))? @@", line)
            if not hunk:
                syntax_errors.append("invalid hunk header")
            else:
                hunks += 1
                old_remaining = int(hunk.group(1) or 1)
                new_remaining = int(hunk.group(2) or 1)
        elif hunks and line.startswith((" ", "+", "-")):
            hunk_errors.append("unexpected patch lines after declared hunk counts")

    if old_remaining or new_remaining:
        hunk_errors.append("hunk ended before its declared line counts")
    if previous_old is not None:
        syntax_errors.append("patch has an unpaired file header")
    if not affected_files:
        syntax_errors.append("patch changes no files")
    if not hunks:
        syntax_errors.append("patch contains no hunks")
    errors = list(syntax_errors)
    valid = not errors
    applicability_checked = False
    if valid and payload.get("root"):
        root = Path(str(payload["root"])).expanduser().resolve()
        applicability_checked = True
        if not root.is_dir():
            errors.append("patch root directory does not exist")
        else:
            try:
                timeout = 8.0 if services is None else max(1.0, min(30.0, float(services.config.get("commands", {}).get("patch_check_timeout_seconds", 8.0))))
                checked = subprocess.run(
                    ["git", "-C", str(root), "apply", "--check", "--"], input=diff_text.encode("utf-8"), capture_output=True,
                    timeout=timeout, check=False, **hidden_run_kwargs(text=False),
                )
                if checked.returncode != 0:
                    check_error = (checked.stderr or checked.stdout or b"git apply --check failed").decode(
                        "utf-8", errors="replace"
                    ).strip()[:500]
                    errors.append(check_error)
                    if any(marker in check_error.casefold() for marker in (
                        "corrupt patch", "patch fragment without header", "unrecognized input",
                    )):
                        syntax_errors.append(check_error)
            except FileNotFoundError:
                errors.append("git is unavailable for applicability check")
            except subprocess.TimeoutExpired:
                errors.append("git apply --check timed out")
        valid = not errors

    if hunk_errors:
        syntax_errors.extend(hunk_errors)
        errors.extend(hunk_errors)
        valid = False

    return {
        "success": True,
        "valid": valid,
        "syntax_valid": not syntax_errors,
        "applicability_checked": applicability_checked,
        "files_affected": list(dict.fromkeys(affected_files)),
        "errors": errors,
        "message": f"Patch syntax {'is valid' if not syntax_errors else 'is invalid'}; applicability {'was checked' if applicability_checked else 'was not checked'}.",
    }
