from unittest.mock import patch

from local_ai_hub.client import HubClient


def test_task_page_preserves_scope_and_continuation():
    from urllib.parse import parse_qs, urlsplit
    import pytest

    client = HubClient.__new__(HubClient)
    with patch.object(client, "get", return_value={"next_offset": 25}) as get:
        assert client.list_task_page("C:/project with spaces", offset=20, limit=5, query="a&b") == {"next_offset": 25}
        path = urlsplit(get.call_args.args[0])
        assert path.path == "/api/agent-state/tasks"
        assert parse_qs(path.query) == {"root": ["C:/project with spaces"], "offset": ["20"],
                                       "limit": ["5"], "include_counts": ["false"], "query": ["a&b"]}
        with pytest.raises(ValueError):
            client.list_task_page("")
        assert get.call_count == 1


def test_short_control_calls_use_control_timeout():
    client = HubClient.__new__(HubClient)
    with patch.object(client, "post", return_value={"success": True}) as post:
        client.get_task("task", root="C:/project")
        client.list_tasks(root="C:/project")
        client.find_memory(root="C:/project")
        client.cancel_job("job")
        client.coord("task_get", task_id="task", root="C:/project")
        client.coord("task_list", root="C:/project")
        client.coord("memory_find", root="C:/project")
    assert post.call_count == 7
    assert all(call.kwargs["timeout"] == 15.0 for call in post.call_args_list)


def test_rag_caller_header_uses_remaining_attempt_budget_after_unsent_startup(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace
    from local_ai_hub import client as client_module
    from local_ai_hub.client import _TransportFailure
    from local_ai_hub.search_modes import RAG_CALLER_TIMEOUT_HEADER

    config = tmp_path / "config.toml"
    config.write_text('[local_ai_hub]\nconfig_schema_version=1\n[server]\nstate_dir="' +
                      (tmp_path / "state").as_posix() + '"\n', encoding="utf-8")
    client = HubClient(config_path=str(config), auto_start=True)
    now = [100.0]
    seen = []
    monkeypatch.setattr(client_module, "time", SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(client, "_request_scope", lambda *a: None)
    monkeypatch.setattr(client, "_terminal_preflight", lambda *a: None)
    monkeypatch.setattr(client, "_drop_connection", lambda: None)

    def start(timeout):
        assert timeout == 8.0
        now[0] += 1
        return True

    def open_request(method, path, body, headers, timeout, **_kw):
        seen.append((path, headers.copy(), timeout))
        if len(seen) == 1:
            now[0] += 2
            raise _TransportFailure(OSError("unopened synthetic connection"), request_not_sent=True)
        return json.dumps({"success": True}).encode()

    monkeypatch.setattr(client, "ensure_server", start)
    monkeypatch.setattr(client, "_open", open_request)
    try:
        assert client.request("/api/rag/search", {"query": "synthetic"}, timeout=10)["success"] is True
        assert [x[2] for x in seen] == [10, 7]
        assert [float(x[1][RAG_CALLER_TIMEOUT_HEADER]) for x in seen] == [10, 7]
        assert seen[0][1]["X-LocalAI-Request-ID"] == seen[1][1]["X-LocalAI-Request-ID"]
        assert client.request("/api/command", {"command": "synthetic"}, timeout=10)["success"] is True
        assert RAG_CALLER_TIMEOUT_HEADER not in seen[-1][1]
    finally:
        client.close()
