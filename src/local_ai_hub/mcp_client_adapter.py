from __future__ import annotations

from typing import Any, Callable
from urllib.parse import urlencode

from local_ai_hub.client import HubClient


class _MCPHubClientPostProxy:
    """Expose HubClient state while routing its post calls through the adapter."""

    def __init__(self, client: HubClient, post: Callable[..., Any]) -> None:
        self._client = client
        self._post = post

    def post(self, *args: Any, **kwargs: Any) -> Any:
        return self._post(*args, **kwargs)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._client, name)

class _MCPHubClientPolicyProxy:
    """Forward post internals to the client without modifying its request method."""

    def __init__(self, client: HubClient) -> None:
        self._client = client

    def request(self, *args: Any, **kwargs: Any) -> Any:
        from . import mcp_server as services_module

        action, requires_heavy_work = services_module._CURRENT_OPERATIONAL_CONTEXT.get()
        kwargs.setdefault("operational_action", action or None)
        kwargs.setdefault("requires_heavy_work", requires_heavy_work)
        cancel_event = services_module.CURRENT_REQUEST_CANCEL_EVENT.get()
        if cancel_event is not None and kwargs.get("cancel_event") is None:
            parameters = services_module.inspect.signature(self._client.request).parameters
            if "cancel_event" in parameters or any(
                p.kind == services_module.inspect.Parameter.VAR_KEYWORD for p in parameters.values()
            ):
                kwargs["cancel_event"] = cancel_event
        return self._client.request(*args, **kwargs)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._client, name)


class _MCPHubClientAdapter:
    """Pass MCP action policy metadata through HubClient without changing wire payloads."""

    def __init__(self, client: HubClient) -> None:
        from . import mcp_server as services_module
        self._client = client
        try:
            parameters = services_module.inspect.signature(client.request).parameters
        except (AttributeError, TypeError, ValueError):
            parameters = {}
        self._supports_operational_metadata = {
            "operational_action", "requires_heavy_work"
        } <= set(parameters)

    def get(self, path: str, **kwargs: Any) -> Any:
        from . import mcp_server as services_module
        cancel_event = services_module.CURRENT_REQUEST_CANCEL_EVENT.get()
        if cancel_event is not None:
            kwargs.setdefault("cancel_event", cancel_event)
        # HubClient.get owns connection failure and bounded startup recovery.
        if self._supports_operational_metadata:
            action, requires_heavy_work = services_module._CURRENT_OPERATIONAL_CONTEXT.get()
            kwargs.setdefault("operational_action", action or None)
            kwargs.setdefault("requires_heavy_work", requires_heavy_work)
        try:
            parameters = services_module.inspect.signature(self._client.get).parameters
            has_var_keyword = any(p.kind == services_module.inspect.Parameter.VAR_KEYWORD for p in parameters.values())
            if not has_var_keyword:
                kwargs = {k: v for k, v in kwargs.items() if k in parameters}
        except (AttributeError, TypeError, ValueError):
            pass
        return self._client.get(path, **kwargs)

    def post(self, *args: Any, **kwargs: Any) -> Any:
        if self._supports_operational_metadata:
            proxy = _MCPHubClientPolicyProxy(self._client)
            return type(self._client).post(proxy, *args, **kwargs)
        return self._client.post(*args, **kwargs)

    def coord(self, action: str, **kwargs: Any) -> dict[str, Any]:
        from . import mcp_server as services_module
        proxy = services_module._MCPHubClientPostProxy(self._client, self.post)
        return type(self._client).coord(proxy, action, **kwargs)

    def ensure_server(self, *args: Any, **kwargs: Any) -> Any:
        return self._client.ensure_server(*args, **kwargs)

    def status(
        self, detail: str = "brief", scope: str = "process", *,
        min_duration_ms: int = 0, trace_action: str = "",
    ) -> Any:
        if not isinstance(min_duration_ms, int) or isinstance(min_duration_ms, bool) or not 0 <= min_duration_ms <= 86_400_000:
            return {"success": False, "error": "min_duration_ms must be an integer between 0 and 86400000", "status_code": 400, "terminal": True, "retryable": False}
        if not isinstance(trace_action, str) or len(trace_action) > 64:
            return {"success": False, "error": "trace_action must be a string of at most 64 characters", "status_code": 400, "terminal": True, "retryable": False}
        if detail == "traces":
            query = urlencode({"min_duration_ms": min_duration_ms, "action": trace_action.strip(), "limit": 20})
            return self.get(f"/api/debug-traces?{query}")
        if min_duration_ms or trace_action:
            return {"success": False, "error": "trace filters require detail=traces",
                    "status_code": 400, "terminal": True, "retryable": False}
        if detail == "agent_state":
            return self.get("/api/status?detail=agent_state")
        query = urlencode({"light": 1, "scope": scope, "detail": detail})
        return self.get(f"/api/live/status?{query}")

    def close(self) -> None:
        close = getattr(self._client, "close", None)
        if callable(close):
            close()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._client, name)

    def __setattr__(self, name: str, value: Any) -> None:
        if name in {"_client", "_supports_operational_metadata"}:
            super().__setattr__(name, value)
        elif callable(getattr(type(self), name, None)):
            # Keep adapter method overrides on the adapter. Test monkeypatches
            # and instrumentation must not replace HubClient.get with this
            # bound proxy method, which would recurse through __getattr__.
            super().__setattr__(name, value)
        elif hasattr(self, "_client") and self._client is not None:
            setattr(self._client, name, value)
        else:
            super().__setattr__(name, value)
