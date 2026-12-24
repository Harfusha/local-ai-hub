"""Basalt's OpenAI chat protocol, independent of provider lifecycle/admission."""
from __future__ import annotations

import json
from typing import Any, Callable, Iterable

from .llama_cpp import LlamaCppRouter

PROVIDER = "basalt-cuda"


def build_chat_payload(endpoint: str, payload: dict[str, Any], alias: str, *,
                       context: int, effort: str | None = None,
                       allow_tools: bool = False, allow_images: bool = False) -> dict[str, Any]:
    """Convert only capabilities explicitly admitted for the selected pack."""
    if endpoint not in {"/api/chat", "/api/generate"} or payload.get("raw"):
        raise ValueError("Basalt chat route does not admit raw completion")
    options = payload.get("options") or {}
    if not isinstance(options, dict) or type(context) is not int or context <= 0:
        raise ValueError("Invalid native context contract")
    requested = options.get("num_ctx", context)
    if type(requested) is not int or not 0 < requested <= context:
        raise ValueError("Request exceeds the admitted Basalt context")
    out = LlamaCppRouter._openai_payload(endpoint, payload, {"served_model": alias})
    if not alias:
        raise ValueError("Missing native model alias")
    known_calls = set()
    for message in out["messages"]:
        role = message.get("role")
        if role not in {"system", "user", "assistant", "tool"}:
            raise ValueError("Unsupported message role")
        if isinstance(message.get("content"), list):
            for part in message["content"]:
                if not isinstance(part, dict):
                    raise ValueError("Invalid content part")
                if part.get("type") == "text":
                    if not isinstance(part.get("text"), str):
                        raise ValueError("Invalid text part")
                elif part.get("type") == "image_url" and allow_images:
                    image = part.get("image_url")
                    url = image.get("url") if isinstance(image, dict) else None
                    if not isinstance(url, str) or not url.startswith("data:image/") or ";base64," not in url:
                        raise ValueError("Basalt accepts admitted inline images only")
                else:
                    raise ValueError("Content type not qualified for Basalt")
        if message.get("tool_calls"):
            if not allow_tools or role != "assistant":
                raise ValueError("Tool calls not qualified for Basalt")
            calls = []
            for call in message["tool_calls"]:
                if not isinstance(call, dict) or not isinstance(call.get("function"), dict):
                    raise ValueError("Invalid tool call")
                fn = dict(call["function"])
                call_id = call.get("id")
                if not isinstance(call_id, str) or not call_id or not fn.get("name") or call_id in known_calls:
                    raise ValueError("Tool call identity missing or repeated")
                known_calls.add(call_id)
                arguments = fn.get("arguments", {})
                if not isinstance(arguments, str):
                    arguments = json.dumps(arguments, ensure_ascii=False, allow_nan=False)
                if not isinstance(json.loads(arguments), dict):
                    raise ValueError("Tool arguments must be a JSON object")
                fn["arguments"] = arguments
                calls.append({"id": call_id, "type": "function", "function": fn})
            message["tool_calls"] = calls
        if role == "tool" and (not allow_tools or message.get("tool_call_id") not in known_calls):
            raise ValueError("Tool result does not identify a prior admitted call")
    if not allow_tools and (out.get("tools") or "tool_choice" in out):
        raise ValueError("Tool calls not qualified for Basalt")
    if "repeat_penalty" in out:
        out["repetition_penalty"] = out.pop("repeat_penalty")
    # Native Qwen4 aliases medium to high and max to xhigh; preserve requested
    # effort instead of inventing a smaller reasoning-token cap.
    effort = "none" if payload.get("think") is False else effort or out.get("reasoning_effort")
    if effort is not None:
        if effort not in {"none", "low", "medium", "high", "xhigh", "max"}:
            raise ValueError("Unsupported reasoning effort")
        out["reasoning_effort"] = effort
    fmt = out.get("response_format")
    if isinstance(fmt, dict) and fmt.get("type") == "json_schema" and "json_schema" not in fmt:
        schema = fmt.get("schema")
        if not isinstance(schema, dict):
            raise ValueError("Invalid Basalt response schema")
        out["response_format"] = {"type": "json_schema", "json_schema": {"name": "hub_response", "schema": schema}}
    return out


def parse_chat_stream(lines: Iterable[bytes | str], *, model: str, endpoint: str,
                      alias: str, on_chunk: Callable[[str], None] | None = None,
                      on_thinking: Callable[[str], None] | None = None,
                      should_stop: Callable[[], bool] | None = None) -> dict[str, Any]:
    """Read exact SSE completion/usage, keeping reasoning separate and refusing torn tool calls."""
    text: list[str] = []
    thinking: list[str] = []
    calls: dict[int, dict[str, Any]] = {}
    usage: dict[str, Any] | None = None
    finish = None
    done = False
    timing = None

    def fail(reason: str, **extra: Any) -> dict[str, Any]:
        return {"success": False, "error": reason, "_lah_provider": PROVIDER,
                "_lah_partial_response": bool(text or thinking or calls), "retryable": False, **extra}

    try:
        for raw in lines:
            if should_stop and should_stop():
                return fail("Basalt request cancelled", preempted=True)
            line = (raw.decode("utf-8", errors="strict") if isinstance(raw, bytes) else raw).strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                done = True
                break
            row = json.loads(data)
            if not isinstance(row, dict) or row.get("error"):
                return fail("Basalt stream reported an error")
            if row.get("model") not in (None, alias):
                return fail("Basalt stream model identity changed")
            if isinstance(row.get("usage"), dict):
                usage = row["usage"]
            if isinstance(row.get("timings"), dict):
                timing = row["timings"]
            for choice in row.get("choices", []):
                if not isinstance(choice, dict) or choice.get("index", 0) != 0:
                    return fail("Unexpected Basalt stream choice")
                delta = choice.get("delta") or {}
                if not isinstance(delta, dict):
                    return fail("Malformed Basalt stream delta")
                for key, parts, callback in (("content", text, on_chunk), ("reasoning_content", thinking, on_thinking)):
                    value = delta.get(key)
                    if value is not None and not isinstance(value, str):
                        return fail("Malformed Basalt text delta")
                    if value:
                        parts.append(value)
                        if callback:
                            callback(value)
                for item in delta.get("tool_calls", []):
                    index = item.get("index")
                    if type(index) is not int or index < 0:
                        return fail("Malformed tool call index")
                    state = calls.setdefault(index, {"id": "", "function": {"name": "", "arguments": ""}})
                    if item.get("id"):
                        if state["id"] and state["id"] != item["id"]:
                            return fail("Tool call identity changed")
                        state["id"] = item["id"]
                    fn = item.get("function") or {}
                    for field in ("name", "arguments"):
                        if fn.get(field):
                            state["function"][field] += fn[field]
                if choice.get("finish_reason"):
                    finish = choice["finish_reason"]
    except (ValueError, TypeError, AttributeError, OSError, UnicodeError) as exc:
        return fail(f"Basalt stream failed: {type(exc).__name__}")
    if not done or not finish or usage is None:
        return fail("Basalt stream ended without complete terminal usage", incomplete_stream=True)
    counts = [usage.get(key) for key in ("prompt_tokens", "completion_tokens")]
    if any(type(n) is not int or n < 0 for n in counts):
        return fail("Basalt returned missing or invalid token usage")
    if calls and finish != "tool_calls":
        return fail("Basalt tool call was cut off", incomplete_stream=True)
    ready_calls = []
    try:
        for index in sorted(calls):
            call = calls[index]
            fn = call["function"]
            args = json.loads(fn["arguments"])
            if not call["id"] or not fn["name"] or not isinstance(args, dict):
                raise ValueError("Invalid call")
            ready_calls.append({"id": call["id"], "type": "function", "function": {"name": fn["name"], "arguments": args}})
    except (ValueError, TypeError):
        return fail("Basalt returned incomplete or invalid tool arguments")
    if finish == "tool_calls" and not ready_calls:
        return fail("Basalt reported tool calls without a complete call")
    result: dict[str, Any] = {"done": True, "model": model, "response": "".join(text),
                             "prompt_eval_count": counts[0], "eval_count": counts[1],
                             "done_reason": finish, "_lah_retry_count": 0, "_lah_provider": PROVIDER}
    if timing is not None:
        result["timings"] = timing
    if endpoint == "/api/chat":
        result["message"] = {"role": "assistant", "content": result["response"]}
        if ready_calls:
            result["message"]["tool_calls"] = ready_calls
    return result
