"""Basalt's OpenAI chat protocol, independent of provider lifecycle/admission."""
from __future__ import annotations

from copy import deepcopy
import json
import logging
import re
from typing import Any, Callable, Iterable

from .llama_cpp import LlamaCppRouter
from .basalt_profiles import MINICPM_PROFILE

PROVIDER = "basalt-cuda"
logger = logging.getLogger(__name__)


def native_chat_request_id(response: Any) -> str | None:
    headers = getattr(response, "headers", None)
    if headers is None:
        return None
    all_values = getattr(headers, "get_all", None)
    values = all_values("X-Request-Id") if callable(all_values) else [headers.get("X-Request-Id")]
    value = values[0] if values and len(values) == 1 else None
    return value if isinstance(value, str) and re.fullmatch(r"chatcmpl-[0-9a-f]{24}", value) else None


class _ThinkingRepeat:
    """Detect exact, sustained contiguous repetition, not long/diverse reasoning."""

    def __init__(self) -> None:
        self.tail = ""
        self.until_check = 128

    def push(self, delta: str) -> tuple[int, int] | None:
        # Fixed check boundaries make the detector independent of HTTP chunk sizes.
        for offset in range(0, len(delta), 128):
            part = delta[offset:offset + 128]
            while part:
                take = min(len(part), self.until_check)
                self.tail = (self.tail + part[:take])[-8192:]
                part = part[take:]
                self.until_check -= take
                if self.until_check:
                    continue
                self.until_check = 128
                if len(self.tail) < 1536:
                    continue
                end = len(self.tail) - 64
                anchor = self.tail[end:]
                # The last 64 characters locate a possible exact cycle. Verify
                # the whole repeated region, not merely a repeated short n-gram.
                start = self.tail.rfind(anchor, max(0, end - 1024), len(self.tail) - 1)
                if start < 0:
                    continue
                width = end - start
                if not 0 < width <= 1024:
                    continue
                repetitions = max(6, (1536 + width - 1) // width)
                span = width * repetitions
                block = self.tail[-width:]
                if span <= len(self.tail) and len({c.casefold() for c in block if c.isalpha()}) >= 2 \
                        and self.tail[-span:] == block * repetitions:
                    return width, repetitions
        return None


def build_chat_payload(endpoint: str, payload: dict[str, Any], alias: str, *,
                       context: int, effort: str | None = None,
                       allow_tools: bool = False, allow_images: bool = False, native_profile: str = "stable") -> dict[str, Any]:
    """Convert only capabilities explicitly admitted for the selected pack."""
    if endpoint not in {"/api/chat", "/api/generate"} or payload.get("raw"):
        raise ValueError("Basalt chat route does not admit raw completion")
    if endpoint != "/api/chat" and (payload.get("tools") or "tool_choice" in payload):
        raise ValueError("Basalt tool calls require /api/chat")
    mini = native_profile == MINICPM_PROFILE
    if mini:
        allow_tools = allow_images = False
        if (payload.get("format") not in (None, "") or payload.get("response_format") is not None
                or payload.get("tools") or "tool_choice" in payload or payload.get("images")
                or payload.get("thinking_budget_tokens") is not None):
            raise ValueError("Experimental MiniCPM admits only plain text and boolean thinking")
        if payload.get("think") is not None and type(payload["think"]) is not bool:
            raise ValueError("Experimental MiniCPM reasoning is boolean, not numeric effort")
    elif native_profile != "stable":
        raise ValueError("Unknown Basalt native profile")
    options = payload.get("options") or {}
    if not isinstance(options, dict) or type(context) is not int or context <= 0:
        raise ValueError("Invalid native context contract")
    requested = options.get("num_ctx", context)
    if type(requested) is not int or not 0 < requested <= context:
        raise ValueError("Request exceeds the admitted Basalt context")
    out = LlamaCppRouter._openai_payload(endpoint, payload, {"served_model": alias})
    if endpoint != "/api/chat":
        out.pop("tools", None)  # an empty list is no tool request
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
    # Freeze only the tool contract shared by the wire body and result scope.
    # Otherwise a caller mutating the original list after payload construction
    # could change which tool names appear authorized after dispatch.
    for field in ("tools", "tool_choice"):
        if field in out:
            out[field] = deepcopy(out[field])
    if "repeat_penalty" in out:
        out["repetition_penalty"] = out.pop("repeat_penalty")
    if mini:
        requested = payload.get("reasoning_effort")
        if any(value not in (None, "none") for value in (requested, effort, out.get("reasoning_effort"))):
            raise ValueError("Experimental MiniCPM reasoning is boolean, not numeric effort")
        thinking = payload.get("think") is not False and requested != "none" and effort != "none"
        out.pop("reasoning_effort", None)
        out.update(enable_thinking=thinking, reasoning_budget_tokens=-1 if thinking else 0)
        return out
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


def native_tool_result_names(endpoint: str, body: dict[str, Any], *, allow_tools: bool) -> frozenset[str]:
    """The actual admitted request's tool names, not merely route capability."""
    if endpoint != "/api/chat" or not allow_tools or body.get("tool_choice") == "none":
        return frozenset()
    tools = body.get("tools")
    if not isinstance(tools, list):
        return frozenset()
    names = set()
    for tool in tools:
        # The pinned native frontend also accepts flat function/MCP entries.
        fn = tool.get("function", tool) if isinstance(tool, dict) and tool.get("type") == "function" else tool
        name = fn.get("name") if isinstance(fn, dict) else None
        if isinstance(name, str) and name:
            names.add(name)
    choice = body.get("tool_choice")
    if isinstance(choice, dict):
        kind = choice.get("type")
        if kind in ("function", "tool", "custom"):
            fn = choice.get("function")
            name = (fn.get("name") if isinstance(fn, dict) else None) or choice.get("name")
            namespace = choice.get("namespace")
            if not isinstance(name, str) or not name:
                return frozenset()
            if isinstance(namespace, str) and namespace:
                name = f"{namespace}.{name}"
            names.intersection_update({name})
        elif kind not in ("auto", "any", "required"):
            return frozenset()
    elif choice not in (None, "auto", "required"):
        return frozenset()
    return frozenset(names)


def parse_chat_stream(lines: Iterable[bytes | str], *, model: str, endpoint: str,
                      alias: str, on_chunk: Callable[[str], None] | None = None,
                      on_thinking: Callable[[str], None] | None = None,
                      should_stop: Callable[[], bool] | None = None,
                      request_id: str | None = None,
                      answer_now: Callable[[], str] | None = None,
                      allowed_tool_names: frozenset[str] = frozenset(),
                      provider: str = PROVIDER, provider_name: str = "Basalt",
                      allow_tool_calls: bool = True) -> dict[str, Any]:
    """Read exact SSE completion/usage, keeping reasoning separate and refusing torn tool calls."""
    text: list[str] = []
    thinking_seen = False
    visible_seen = False
    watch = _ThinkingRepeat() if answer_now and request_id and re.fullmatch(r"chatcmpl-[0-9a-f]{24}", request_id) else None
    control: dict[str, Any] | None = None
    calls: dict[int, dict[str, Any]] = {}
    usage: dict[str, Any] | None = None
    finish = None
    done = False
    timing = None
    tool_error_code = "basalt_tool_result_unqualified" if provider == PROVIDER else f"{provider}_tool_result_unqualified"

    def fail(reason: str, **extra: Any) -> dict[str, Any]:
        return {"success": False, "error": reason.replace("Basalt", provider_name), "_lah_provider": provider,
                "_lah_partial_response": bool(text or thinking_seen or calls), "retryable": False,
                **({"reasoning_control": control} if control else {}), **extra}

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
            # Known owned native responses use the same request ID and model
            # in every data frame, including the terminal usage-only chunk.
            # Do not let a foreign frame reach callbacks or a successful DTO.
            if row.get("model") not in (None, alias) or (request_id is not None and row.get("model") != alias):
                return fail("Basalt stream model identity changed")
            if request_id is not None and row.get("id") != request_id:
                return fail("Basalt stream request identity changed")
            choices = row.get("choices", [])
            if not isinstance(choices, list) or len(choices) > 1:
                return fail("Unexpected Basalt stream choice")
            row_usage = row.get("usage")
            if row_usage is not None and not isinstance(row_usage, dict):
                return fail("Malformed Basalt token usage")
            # Native can put usage on the unique finish frame or in one
            # following empty-choices frame. Never overwrite terminal state.
            if finish is not None and (choices or row_usage is None or usage is not None):
                return fail("Basalt stream data after terminal finish")
            incoming_finish = None
            if choices:
                choice = choices[0]
                if (not isinstance(choice, dict) or type(choice.get("index", 0)) is not int
                        or choice.get("index", 0) != 0):
                    return fail("Unexpected Basalt stream choice")
                incoming_finish = choice.get("finish_reason")
                if incoming_finish is not None and incoming_finish not in {"stop", "length", "tool_calls"}:
                    return fail("Unknown Basalt stream finish reason")
            if row_usage is not None:
                if usage is not None or (finish is None and incoming_finish is None):
                    return fail("Basalt token usage outside terminal receipt")
                usage = row_usage
            if isinstance(row.get("timings"), dict):
                timing = row["timings"]
            for choice in choices:
                delta = choice.get("delta")
                if delta is None:
                    delta = {}
                if not isinstance(delta, dict):
                    return fail("Malformed Basalt stream delta")
                content, reasoning = delta.get("content"), delta.get("reasoning_content")
                for value in (content, reasoning):
                    if value is not None and not isinstance(value, str):
                        return fail("Malformed Basalt text delta")
                tool_delta = delta.get("tool_calls")
                if tool_delta is None:
                    tool_delta = []
                if not isinstance(tool_delta, list):
                    return fail("Malformed Basalt tool call delta")
                if tool_delta and (not allow_tool_calls or endpoint != "/api/chat" or not allowed_tool_names):
                    return fail("Basalt returned unqualified tool calls" if not allow_tool_calls
                                else "Basalt tool result is outside the admitted request",
                                error_code=tool_error_code)
                if (content and content.strip()) or tool_delta or choice.get("finish_reason"):
                    visible_seen = True  # never steer an answer/tool call or a finished turn
                    watch = None
                if content:
                    text.append(content)
                    if on_chunk:
                        on_chunk(content)
                if reasoning:
                    thinking_seen = True
                    if watch is not None and answer_now is not None and not visible_seen and (evidence := watch.push(reasoning)):
                        watch = None  # one attempt, including refused/unknown control outcomes
                        if should_stop and should_stop():
                            return fail("Basalt request cancelled", preempted=True)
                        width, repeats = evidence
                        try:
                            outcome = answer_now()
                        except Exception:
                            outcome = "unconfirmed"
                        if not isinstance(outcome, str) or outcome not in {"acknowledged", "refused", "not_found", "unconfirmed", "not_sent"}:
                            outcome = "unconfirmed"
                        control = {"reason": "repeated_hidden_block", "block_chars": width,
                                   "exact_repeats": repeats, "outcome": outcome}
                        logger.info("Basalt reasoning control: block_chars=%d repeats=%d outcome=%s", width, repeats, outcome)
                    if on_thinking:
                        on_thinking(reasoning)
                for item in tool_delta:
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
                if incoming_finish is not None:
                    finish = incoming_finish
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
        indices = sorted(calls)
        if indices != list(range(len(indices))):
            raise ValueError("Incomplete tool call indices")
        known_ids = set()
        for index in indices:
            call = calls[index]
            fn = call["function"]
            args = json.loads(fn["arguments"])
            call_id = call["id"]
            if (not isinstance(call_id, str) or not call_id or call_id in known_ids
                    or not fn["name"] or not isinstance(args, dict)):
                raise ValueError("Invalid call")
            if not allow_tool_calls or endpoint != "/api/chat" or fn["name"] not in allowed_tool_names:
                return fail("Basalt tool result is outside the admitted request",
                            error_code=tool_error_code)
            known_ids.add(call_id)
            ready_calls.append({"id": call_id, "type": "function", "function": {"name": fn["name"], "arguments": args}})
    except (ValueError, TypeError):
        return fail("Basalt returned incomplete or invalid tool arguments")
    if finish == "tool_calls" and not ready_calls:
        return fail("Basalt reported tool calls without a complete call")
    if control and (finish not in {"stop", "tool_calls"} or not ("".join(text).strip() or ready_calls)):
        return fail("Basalt repetition recovery produced no complete answer", _lah_repetition_loop_detected=True,
                    _lah_backend_completed=True, terminal=True, error_code="basalt_reasoning_loop_no_answer")
    result: dict[str, Any] = {"done": True, "model": model, "response": "".join(text),
                             "prompt_eval_count": counts[0], "eval_count": counts[1],
                             "done_reason": finish, "_lah_retry_count": 0, "_lah_provider": provider}
    if control:
        result["reasoning_control"] = control
    details = usage.get("completion_tokens_details")
    if isinstance(details, dict) and details.get("reasoning_wrap_up") in {"budget", "loop"}:
        result["reasoning_wrap_up"] = details["reasoning_wrap_up"]
    if timing is not None:
        result["timings"] = timing
    if endpoint == "/api/chat":
        result["message"] = {"role": "assistant", "content": result["response"]}
        if ready_calls:
            result["message"]["tool_calls"] = ready_calls
    return result
