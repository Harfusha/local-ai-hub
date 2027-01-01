"""Local model administration, benchmarking and evaluation operations."""
from __future__ import annotations

import json
import math
import re
import time
from typing import Any


def _compare_route(control: Any, prompt: str, tier: str) -> dict[str, Any]:
    """Retain the actual result of one independent, non-replayed inference."""
    started = time.monotonic()
    client = None
    sent = False
    try:
        client = control._client()
        if not client._online(timeout=2.0):
            result = {
                "success": False,
                "error": "Hub is not reachable. Start Hub first.",
                "request_not_sent": True,
                "terminal": True,
                "retryable": False,
            }
        else:
            sent = True
            # /api/delegate is not replay-safe in HubClient. Two bounded calls
            # fit inside the desktop's existing 900-second comparison deadline.
            result = client.post(
                "/api/delegate", {"task": prompt, "complexity": tier}, timeout=360.0,
            )
            if not isinstance(result, dict):
                result = {
                    "success": False, "outcome_unknown": True,
                    "error": "The Hub returned an invalid comparison response.",
                    "retryable": False,
                }
    except Exception as exc:
        result = {
            "success": False,
            "error": str(exc)[:4000] or type(exc).__name__,
            "outcome_unknown": sent,
            "request_not_sent": not sent,
            "retryable": False,
        }
    finally:
        if client is not None:
            try:
                client.close()
            except Exception:
                # Closing a client must not discard an already completed arm.
                pass
    if result.get("outcome_unknown") is True or result.get("in_progress") is True:
        state = "unknown"
    elif result.get("request_not_sent") is True:
        state = "not_sent"
    elif result.get("success") is True:
        # A completed inference can lose part of its delivered output when
        # artifact storage fails. Retain the producer result, but don't call
        # the response complete.
        state = "incomplete" if result.get("output_truncated") is True else "succeeded"
    elif result.get("success") is False:
        state = "failed"
    else:
        state = "unknown"
    return {"state": state, "elapsed_seconds": time.monotonic() - started, "result": result}


def _result_post(control: Any, route: str, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
    """Keep a bounded operation's structured outcome for the native result view."""
    client = None
    sent = False
    try:
        client = control._client()
        if not client._online(timeout=2.0):
            return {
                "success": False, "error": "Hub is not reachable. Start Hub first.",
                "request_not_sent": True, "terminal": True, "retryable": False,
            }
        sent = True
        result = client.post(route, payload, timeout=timeout)
        if isinstance(result, dict):
            return result
        return {
            "success": False, "error": "The Hub returned an invalid operation response.",
            "outcome_unknown": True, "retryable": False,
        }
    except Exception as exc:
        return {
            "success": False, "error": str(exc)[:4000] or type(exc).__name__,
            "outcome_unknown": sent, "request_not_sent": not sent, "retryable": False,
        }
    finally:
        if client is not None:
            try:
                client.close()
            except Exception:
                pass  # Cleanup cannot erase an operation's captured outcome.


def dispatch_models(bridge: Any, control: Any, op: str, args: dict[str, Any]) -> Any:
    if op in {"recipe_nomic_review", "recipe_nomic_publish"}:
        from tools.desktop_dispatch_recipe_review import dispatch_recipe_review

        return dispatch_recipe_review(control, args, publish=op == "recipe_nomic_publish")
    if op == "recipe_nomic_cpu_execute":
        from tools.desktop_dispatch_recipe_execution import dispatch_recipe_execution

        return dispatch_recipe_execution(control, args)
    if op == "recipe_discovery":
        role = args.get("role")
        if set(args) != {"role"} or role not in {"embedding", "preprocessing", "vision"}:
            raise ValueError("Recipe discovery requires one supported model role.")
        return _result_post(
            control,
            "/api/recipe-discovery",
            {"role": role, "candidate_catalog": "selected_stock_models"},
            timeout=30.0,
        )
    if op == "model_manage":
        if args.get("confirmed") is not True:
            raise ValueError("Explicit confirmation required")
        action = args.get("action")
        if action == "teacher_queue":
            from tools.desktop_dispatch_teacher_queue import dispatch_teacher_queue

            return dispatch_teacher_queue(control, args)
        if action == "prepare_qualified_stock_recipe":
            from tools.desktop_dispatch_recipe_staging import dispatch_recipe_staging

            return dispatch_recipe_staging(control, {key: value for key, value in args.items() if key != "action"})
        if action in ("evaluate_cpu_preprocessing_recipes", "evaluate_cuda_preprocessing_recipes",
                      "smoke_staged_cpu_preprocessing", "smoke_staged_cuda_preprocessing",
                      "preview_qualified_cpu_preprocessing_settings", "apply_qualified_cpu_preprocessing_settings",
                      "rollback_qualified_cpu_preprocessing_settings", "preview_qualified_cuda_preprocessing_settings",
                      "apply_qualified_cuda_preprocessing_settings", "rollback_qualified_cuda_preprocessing_settings"):
            from tools.desktop_dispatch_recipe_preprocessing import dispatch_recipe_preprocessing

            return dispatch_recipe_preprocessing(control, args)
        if action == "prepare_resident_vision":
            if args.get("role") != "vision":
                raise ValueError("Resident model preparation supports only the configured vision role")
            # Keep the load explicitly user-initiated. The Hub owns exact model
            # selection, scheduler admission, and proof that it is resident.
            result = _result_post(
                control,
                "/api/models/resident/prepare",
                {"role": "vision"},
                timeout=900.0,
            )
            if result.get("success") is False:
                result.setdefault("role", "vision")
                result.setdefault("error_code", "resident_vision_prepare_failed")
            return result
        if action not in ("pull", "delete"):
            raise ValueError("Unsupported model operation")
        name = bridge.text_field(args, "model", 256)
        # Accept registry/model identifiers, never local paths or URLs.
        if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,255}", name)
                or ".." in name or "//" in name or name.endswith(("/", ":"))):
            raise ValueError("Invalid Ollama model identifier")
        # Use the canonical installation and admin authorization, not a
        # direct call to an arbitrary model server. Disabled Ollama is not
        # enabled as an incidental side effect of desktop management.
        config = control.read("Settings")
        if config.get("config", {}).get("ollama", {}).get("enabled") is not True:
            raise RuntimeError("Ollama is disabled in the active Hub configuration")
        if action == "delete":
            inventory = control.read("Ollama management")
            rows = inventory.get("models")
            matches = [row for row in rows if isinstance(row, dict) and row.get("name") == name] if isinstance(rows, list) else []
            if len(matches) != 1 or inventory.get("running_status_available") is not True or matches[0].get("running") is not False:
                raise RuntimeError("Delete requires an exact installed model with verified non-resident status")
        result = _result_post(control, "/api/models/manage", {"action": action, "model": name},
                              timeout=630.0 if action == "pull" else 30.0)
        if result.get("outcome_unknown") is True or result.get("in_progress") is True:
            return {**result, "success": False, "outcome_unknown": True, "retryable": False}
        if result.get("success") is False:
            return result
        field = "pulled" if action == "pull" else "deleted"
        if result.get("success") is not True or result.get(field) != name:
            return {
                "success": False, "outcome_unknown": True, "retryable": False,
                "error_code": "model_receipt_incomplete",
                "error": "Model receipt incomplete; reload inventory before retrying",
            }
        return result

    if op == "compare":
        if args.get("confirmed") is not True:
            raise ValueError("Explicit confirmation required before running two inference requests")
        prompt = bridge.text_field(args, "prompt", 12000)
        # Read raw outcomes instead of checked_post, which intentionally raises
        # on failure and would discard the other arm's completed response.
        results = {tier: _compare_route(control, prompt, tier) for tier in ("auto", "high")}
        successes = sum(arm["state"] == "succeeded" for arm in results.values())
        unknown = any(arm["state"] == "unknown" for arm in results.values())
        incomplete = any(arm["state"] == "incomplete" for arm in results.values())
        return {
            "kind": "model_comparison", "prompt": prompt,
            "success": successes == 2, "partial": successes == 1,
            "outcome_unknown": unknown, "retryable": False,
            "state": ("unknown" if unknown else "completed" if successes == 2 else "partial" if successes
                      else "incomplete" if incomplete else "failed"),
            **results,
        }

    if op == "benchmark_run":
        if args.get("confirmed") is not True:
            raise ValueError("Explicit confirmation required before running a hardware benchmark")
        model = args.get("model", "")
        if not isinstance(model, str) or len(model) > 160:
            raise ValueError("Invalid benchmark model")
        model = model.strip()
        if model and (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,159}", model)
                      or ".." in model or "//" in model):
            raise ValueError("Invalid benchmark model")
        prompt = bridge.text_field(args, "prompt", 12000)
        num_tokens = args.get("num_tokens")
        context_tokens = args.get("context_tokens")
        if type(num_tokens) is not int or not 1 <= num_tokens <= 1000:
            raise ValueError("num_tokens must be an integer from 1 to 1000")
        if type(context_tokens) is not int or not 4096 <= context_tokens <= 32768:
            raise ValueError("context_tokens must be an integer from 4096 to 32768")
        return _result_post(control, "/api/benchmark/run", {
            "model": model, "prompt": prompt, "num_tokens": num_tokens,
            "context_tokens": context_tokens,
        }, timeout=900.0)

    if op in {"eval_suite", "eval_drift"}:
        if args.get("confirmed") is not True:
            raise ValueError("Explicit confirmation required before running evaluation inference")
        suite_name = args.get("suite_name", "default")
        if not isinstance(suite_name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_. -]{0,63}", suite_name):
            raise ValueError("Invalid evaluation suite name")
        payload = {"suite_name": suite_name}
        route = "/api/task/eval_drift" if op == "eval_drift" else "/api/task/eval_suite"
        timeout = 900.0
        if op == "eval_suite":
            model = args.get("model", "")
            if not isinstance(model, str) or len(model) > 160:
                raise ValueError("Invalid evaluation model")
            model = model.strip()
            if model and (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,159}", model)
                          or ".." in model or "//" in model):
                raise ValueError("Invalid evaluation model")
            if model:
                payload["model"] = model
        return _result_post(control, route, payload, timeout=timeout)

    if op == "prompt_eval":
        if args.get("confirmed") is not True:
            raise ValueError("Explicit confirmation required before evaluating a prompt")
        template = bridge.text_field(args, "template", 12000)
        raw_variables = bridge.text_field(args, "variables_json", 16384)

        def reject_constant(value: str) -> None:
            raise ValueError(f"Invalid JSON number: {value}")

        try:
            variables = json.loads(raw_variables, parse_constant=reject_constant)
        except (TypeError, ValueError) as exc:
            raise ValueError("Prompt variables must be a JSON object") from exc
        if (not isinstance(variables, dict) or len(variables) > 32
                or any(not isinstance(key, str) or not 1 <= len(key) <= 128
                       or type(value) not in (str, int, float, bool)
                       or (isinstance(value, str) and len(value) > 2048)
                       or (isinstance(value, float) and not math.isfinite(value))
                       for key, value in variables.items())):
            raise ValueError("Prompt variables must be a bounded JSON object of scalar values")
        return _result_post(control, "/api/task/prompt_eval",
                            {"template": template, "variables": variables}, timeout=60.0)

    if op == "evaluation_report":
        days = args.get("days")
        if type(days) is not int or not 1 <= days <= 365:
            raise ValueError("days must be an integer from 1 to 365")
        return bridge.checked_post(control, "/api/evaluation", {"action": "report", "days": days})

    if op == "evaluation_record":
        if args.get("confirmed") is not True:
            raise ValueError("Explicit confirmation required before recording evaluation results")
        task_id = bridge.text_field(args, "task_id", 96)
        if not re.fullmatch(r"[A-Za-z0-9._:-]+", task_id):
            raise ValueError("Invalid evaluation task identifier")
        cohort = args.get("cohort")
        if not isinstance(cohort, str) or cohort not in {"hub_on", "hub_off"}:
            raise ValueError("cohort must be hub_on or hub_off")
        quality_pass = args.get("quality_pass")
        test_pass = args.get("test_pass")
        if quality_pass is not None and type(quality_pass) is not bool:
            raise ValueError("quality_pass must be boolean or unreported")
        if test_pass is not None and type(test_pass) is not bool:
            raise ValueError("test_pass must be boolean or unreported")
        duration_ms = args.get("duration_ms")
        if (type(duration_ms) not in (int, float) or not math.isfinite(duration_ms)
                or not 0 <= duration_ms <= 86_400_000):
            raise ValueError("duration_ms must be finite and between 0 and 86400000")
        result = bridge.checked_post(control, "/api/evaluation", {
            "action": "record", "task_id": task_id, "cohort": cohort,
            "quality_pass": quality_pass, "test_pass": test_pass, "duration_ms": duration_ms,
        })
        if (result.get("success") is not True or result.get("task_id") != task_id
                or result.get("cohort") != cohort):
            raise RuntimeError("Evaluation record receipt is incomplete; reload before retrying")
        return result
