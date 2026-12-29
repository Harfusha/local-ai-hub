"""Magnitude chat adapter. Lifecycle and resource admission belong to its caller."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
import ipaddress
import json
import time
from typing import Any, Callable
from urllib.parse import urlsplit
from urllib.request import Request

from .basalt_transport import parse_chat_stream
from .llama_cpp import LlamaCppRouter, _cancel_response_on_stop, _open_interruptible_response

PROVIDER = "magnitude"


def admitted_stream_opener(
    origin: str, *, token: str, verify_owner_and_admission: Callable[[tuple[Any, ...]], bool],
) -> Callable[..., Any]:
    """Create a loopback-only opener bound to the caller's live admission guard.

    The guard must verify the connected peer belongs to the owned runtime
    generation and that its scheduler admission remains valid. This function
    never starts, discovers, or adopts a service.
    """
    parsed = urlsplit(origin)
    try:
        address = ipaddress.ip_address(parsed.hostname or "")
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Magnitude requires a literal loopback origin") from exc
    if (parsed.scheme != "http" or not address.is_loopback or not port
            or parsed.username or parsed.password or parsed.path not in ("", "/")
            or parsed.query or parsed.fragment or not token or any(c in token for c in "\r\n")
            or not callable(verify_owner_and_admission)):
        raise ValueError("Invalid admitted Magnitude origin or guard")
    target = origin.rstrip("/") + "/v1/chat/completions"

    @contextmanager
    def open_stream(path: str, body: dict[str, Any], *, deadline: float,
                    should_stop: Callable[[], bool] | None = None,
                    on_dispatch: Callable[[float], None] | None = None) -> Iterator[Any]:
        if path != "/v1/chat/completions":
            raise ValueError("Unsupported Magnitude endpoint")
        request = Request(target, data=json.dumps(body).encode("utf-8"), headers={
            "Content-Type": "application/json", "Accept": "text/event-stream",
            "Authorization": "Bearer " + token,
        })

        def verify(url: str, peer: tuple[Any, ...]) -> None:
            if (url != target or not peer or ipaddress.ip_address(peer[0]) != address
                    or peer[1] != port or verify_owner_and_admission(peer) is not True):
                raise PermissionError("Magnitude owner or admission changed")

        with _open_interruptible_response(request, deadline, should_stop, before_send=verify,
                                          on_dispatch=on_dispatch, allow_redirects=False) as response, \
                _cancel_response_on_stop(response, should_stop, deadline):
            if response.status != 200:
                raise RuntimeError("Magnitude returned an unexpected HTTP status")
            yield response

    return open_stream


def _validate_payload_shape(endpoint: str, payload: dict[str, Any], *, alias: str, context: int,
                            check_context: bool = True) -> bool | None:
    """Validate the existing capability contract and resolve its binary control."""
    if endpoint not in {"/api/chat", "/api/generate"} or payload.get("raw"):
        raise ValueError("Magnitude requires a chat-form text request")
    if not isinstance(alias, str) or not alias or type(context) is not int or context < 1:
        raise ValueError("Magnitude model identity and context are required")
    unsupported = ("images", "tools", "tool_choice")
    if any(key in payload and payload[key] is not None for key in unsupported):
        raise ValueError("Magnitude request capability is not qualified")
    fmt, explicit = payload.get("format"), payload.get("response_format")
    if fmt is not None and fmt != "json" and not isinstance(fmt, dict):
        raise ValueError("Magnitude requires a JSON output format")
    if explicit is not None and (not isinstance(explicit, dict)
            or explicit.get("type") not in {"json_object", "json_schema", "text"}):
        raise ValueError("Magnitude requires a supported response format")
    messages = payload.get("messages", [])
    if not isinstance(messages, list):
        raise ValueError("Invalid Magnitude messages")
    for message in messages:
        if (not isinstance(message, dict) or message.get("role") not in {"system", "user", "assistant"}
                or not isinstance(message.get("content", ""), str)
                or any(key in message for key in ("images", "tool_calls", "tool_name"))):
            raise ValueError("Magnitude requires plain text messages")
    options = payload.get("options") or {}
    if not isinstance(options, dict) or set(options) - {
        "num_ctx", "num_predict", "temperature", "top_p", "top_k", "seed", "stop", "repeat_penalty"
    }:
        raise ValueError("Magnitude request options are not qualified")
    requested = options.get("num_ctx", context)
    if check_context and (type(requested) is not int or not 0 < requested <= context):
        raise ValueError("Magnitude request exceeds admitted context")
    think = payload.get("think")
    if think is not None and type(think) is not bool:
        raise ValueError("Magnitude requires boolean think; named reasoning effort is not qualified")
    effort = payload.get("reasoning_effort")
    if effort is not None:
        if effort != "none":
            raise ValueError("Magnitude supports boolean think and an optional thinking_budget_tokens, not named reasoning effort")
        if think is True:
            raise ValueError("Magnitude reasoning_effort none conflicts with think=true")
        think = False
    budget = payload.get("thinking_budget_tokens")
    if budget is not None and (type(budget) is not int or budget < 0 or think is False):
        raise ValueError("Invalid Magnitude thinking budget")
    return think


def validate_payload(endpoint: str, payload: dict[str, Any], *, context: int, check_context: bool = True) -> None:
    """Validate also the native schema wrapper before any resource or model work."""
    _validate_payload_shape(endpoint, payload, alias="configured-route", context=context, check_context=check_context)
    fmt = payload.get("format")
    normalized: Any = None
    if fmt == "json":
        normalized = {"type": "json_object"}
    elif isinstance(fmt, dict):
        wrapper = fmt if fmt.get("type") in ("json_schema", "json_object") else {"type": "json_schema", "schema": fmt}
        normalized = LlamaCppRouter._native_response_format(wrapper)
    if "response_format" in payload:
        explicit = LlamaCppRouter._native_response_format(payload["response_format"])
        if normalized is not None and normalized != explicit:
            raise ValueError("native response_format conflicts with format")


def unsupported_request(error: str) -> dict[str, Any]:
    return {"success": False, "error_code": "magnitude_request_unsupported", "error": error,
            "status_code": 400, "_lah_provider": PROVIDER, "request_not_sent": True,
            "operation_not_started": True, "outcome_unknown": False, "terminal": True, "retryable": False}


def predispatch_rejection(runtime: Any, model: str, endpoint: str, payload: Any, *,
                          check_context: bool = True) -> dict[str, Any] | None:
    """Only a positively selected existing native Magnitude route owns this gate."""
    if endpoint not in {"/api/chat", "/api/generate"} or not isinstance(payload, dict):
        return None
    provider = getattr(runtime, "magnitude", None)
    route = getattr(provider, "route", None)
    if provider is None or route is None or getattr(route, "model", None) != model or not provider.supports(model):
        return None
    from .model_retirement import is_model_unload
    if is_model_unload(endpoint, payload):
        return None
    try:
        validate_payload(endpoint, payload, context=route.context, check_context=check_context)
    except (ValueError, KeyError, TypeError) as exc:
        return unsupported_request(str(exc) if isinstance(exc, ValueError) else "Invalid Magnitude response format")
    return None


def build_payload(endpoint: str, payload: dict[str, Any], *, alias: str, context: int) -> dict[str, Any]:
    """Translate only the text contract currently qualified for this adapter."""
    think = _validate_payload_shape(endpoint, payload, alias=alias, context=context)
    try:
        body = LlamaCppRouter._openai_payload(endpoint, payload, {"served_model": alias})
    except (TypeError, KeyError) as exc:
        raise ValueError("Invalid Magnitude response format") from exc
    if "repeat_penalty" in body:
        body["repetition_penalty"] = body.pop("repeat_penalty")
    if think is not None:
        body.pop("reasoning_effort", None)
        body["enable_thinking"] = think
    return body


def request_stream(
    endpoint: str, payload: dict[str, Any], *, alias: str, context: int,
    open_stream: Callable[..., Any], deadline: float,
    should_stop: Callable[[], bool] | None = None,
    on_dispatch: Callable[[float], None] | None = None,
    on_chunk: Callable[[str], None] | None = None,
    on_thinking: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Use an already admitted, owner-bound stream opener. Never retry a send."""
    sent = False

    def dispatched(started: float) -> None:
        nonlocal sent
        sent = True
        if on_dispatch:
            on_dispatch(started)

    def failure(reason: str) -> dict[str, Any]:
        return {"success": False, "error": reason, "_lah_provider": PROVIDER,
                "request_not_sent": not sent, "operation_not_started": not sent,
                "outcome_unknown": sent, "terminal": not sent, "retryable": False}

    try:
        body = build_payload(endpoint, payload, alias=alias, context=context)
    except ValueError as exc:
        return unsupported_request(str(exc))
    if time.monotonic() >= deadline or (should_stop and should_stop()):
        return failure("Magnitude request expired before dispatch")
    try:
        with open_stream("/v1/chat/completions", body, deadline=deadline,
                         should_stop=should_stop, on_dispatch=dispatched) as response:
            result = parse_chat_stream(response, model=str(payload.get("model", "")),
                                      endpoint=endpoint, alias=alias, on_chunk=on_chunk,
                                      on_thinking=on_thinking, should_stop=should_stop,
                                      provider=PROVIDER, provider_name="Magnitude", allow_tool_calls=False)
            if result.get("done") is True:
                return result
            return {**result, **failure(str(result.get("error", "Magnitude stream failed")))}
    except Exception as exc:
        return failure(f"Magnitude transport failed: {type(exc).__name__}")
