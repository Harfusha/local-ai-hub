from __future__ import annotations

import threading
import time
import socket
import json
from urllib.parse import urlparse

import pytest


@pytest.fixture
def live_api(tmp_path, monkeypatch):
    from local_ai_hub import http_server
    from local_ai_hub.app import LocalAIApp
    from local_ai_hub.client import HubClient

    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    state_dir = tmp_path / "state"
    config = tmp_path / "config.toml"
    config.write_text(
        f'[local_ai_hub]\nconfig_schema_version = 1\n\n[server]\nbind = "127.0.0.1"\nport = {server.server_address[1]}\n'
        f'state_dir = "{state_dir.as_posix()}"\n'
        '\n[code_intelligence]\nenabled = false\n'
        f'\n[security]\nallowed_roots = ["{tmp_path.as_posix()}"]\n',
        encoding="utf-8",
    )
    app = LocalAIApp(str(config))
    monkeypatch.setattr(http_server, "APP", app)
    client = HubClient(config_path=str(config), auto_start=False)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    for _ in range(100):
        try:
            res = client.get("/health")
            if res.get("success"):
                break
        except Exception:
            pass
        time.sleep(0.01)
    try:
        yield app, client
    finally:
        client.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
        app.close()


def test_health_reports_running_and_installed_versions_separately(live_api, monkeypatch):
    import importlib.metadata
    from local_ai_hub import __version__
    from local_ai_hub.http_admin import _installed_hub_version

    _app, client = live_api
    _installed_hub_version.cache_clear()
    res = client.get("/health")
    assert res.get("success") is True
    assert res.get("version") == __version__
    assert "installed_version" in res

    monkeypatch.setattr(importlib.metadata, "version", lambda pkg: "8.2.0" if pkg == "local-ai-hub" else None)
    _installed_hub_version.cache_clear()
    res_mocked = client.get("/health")
    assert res_mocked.get("installed_version") == "8.2.0"

    def _raise(pkg):
        raise importlib.metadata.PackageNotFoundError(pkg)

    monkeypatch.setattr(importlib.metadata, "version", _raise)
    _installed_hub_version.cache_clear()
    res_none = client.get("/health")
    assert res_none.get("installed_version") is None



def test_resolve_imports_get_and_post_share_auto_default(live_api, tmp_path):
    from urllib.parse import urlencode

    app, client = live_api
    calls = []
    root = tmp_path / "repo"
    root.mkdir()

    def resolve_imports(root, symbols, language):
        calls.append((root, symbols, language))
        return {"success": True, "language": language}

    app.services.resolve_imports = resolve_imports

    get_result = client.get("/api/resolve_imports?" + urlencode({"root": str(root), "symbols": "Thing"}))
    post_result = client.post("/api/resolve_imports", {"root": str(root), "symbols": ["Thing"]})

    assert get_result.get("success") is True, get_result
    assert post_result.get("success") is True, post_result
    assert get_result["language"] == "auto"
    assert post_result["language"] == "auto"
    assert calls == [(str(root.resolve()), ["Thing"], "auto"), (str(root.resolve()), ["Thing"], "auto")]


def test_chat_completions_uses_only_configured_installed_models_through_hub(live_api, monkeypatch):
    app, client = live_api
    model = "gemma4:12b-q4_K_M"
    app.config.setdefault("models", {})["general"] = model
    monkeypatch.setattr(app.runtime, "installed_models", lambda: [model])
    seen = []

    def proxy(endpoint, payload, *, source, **_kwargs):
        seen.append((endpoint, payload, source))
        return {"done": True, "model": model, "message": {"role": "assistant", "content": "hello"},
                "prompt_eval_count": 3, "eval_count": 1}

    monkeypatch.setattr(app.services, "proxy_request", proxy)

    result = client.post("/api/chat/completions", {
        "model": model, "messages": [{"role": "user", "content": "hello"}],
    })

    assert result["object"] == "chat.completion"
    assert result["choices"][0]["message"]["content"] == "hello"
    assert seen[0][0] == "/api/chat"
    assert seen[0][1]["model"] == model
    assert seen[0][1]["stream"] is False
    assert seen[0][2] == "proxy:opencode"


def test_opencode_gateway_routes_real_service_request_through_hub_scheduler(live_api, monkeypatch, tmp_path):
    import hashlib
    import json

    from capability_evidence_support import config as evidence_config, identity, model as installed_model
    from capability_evidence_support import perf as host_result, receipt as qualification, sync_host_result_task_identity
    from local_ai_hub.budget import estimate_tokens
    from local_ai_hub.execution_admission import model_input_tokens
    from local_ai_hub.model_capability_matrix import execution_settings_identity, load_execution_manifest, select_task_route

    app, client = live_api
    model = "gemma4:12b-128k"
    app.config.setdefault("models", {})["opencode"] = model
    messages = [{"role": "user", "content": "Use Hub scheduling."}]
    raw_payload = {
        "model": model, "messages": messages, "stream": False,
        "keep_alive": app.config.get("ollama", {}).get("keep_alive", "-1"),
        "options": {"num_predict": 256},
    }
    input_tokens = estimate_tokens(json.dumps(messages, ensure_ascii=False, default=str))
    admitted_payload, _ = app.services.model_policy.apply_payload(
        model, raw_payload, role="opencode", input_tokens=input_tokens, output_tokens=256,
        preserve_explicit_think=True, vram_free_mb=None,
    )
    execution = identity() | {
        "prompt_contract": hashlib.sha256(b"").hexdigest(),
        "recipe_version": "direct-v1",
        "execution_settings_hash": execution_settings_identity(admitted_payload),
    }
    app.config["_capability_host_id"] = "test-host"
    app.config["_hardware"] = evidence_config()["_hardware"]
    installed = installed_model() | execution | {
        "model": model, "installed": True, "identity_verified": True,
        "backend_compatible": True, "backend_ready": True,
        "max_context_tokens": 131072, "provider_max_context_tokens": 131072,
        "context_reserve_tokens": 256, "host_id": "test-host",
    }
    qualified = qualification() | execution | {
        "model": model, "task_kind": "semantic_analysis", "purpose": "local_ai_task.delegate",
        "domain": "general", "modality": "text", "language": "en",
        "max_input_tokens": 8192, "max_output_tokens": 2048, "max_context_tokens": 131072,
        "context_reserve_tokens": 256,
    }
    measured = host_result() | execution | {
        "model": model, "host_id": "test-host", "device": "cpu", "device_kind": "cpu",
        "max_input_tokens": 8192, "max_output_tokens": 2048, "max_context_tokens": 131072,
    }
    records = {"schema_version": 2, "installed": [installed], "qualifications": [qualified],
               "host_results": [measured]}
    sync_host_result_task_identity(records)
    (tmp_path / "state" / "model-capability-evidence.json").write_text(json.dumps(records), encoding="utf-8")
    manifest = load_execution_manifest(app.config)
    assert manifest["tasks"]["semantic_analysis"]["routes"], manifest["tasks"]["semantic_analysis"]
    qualified_route = select_task_route(
        manifest, "semantic_analysis", purpose="local_ai_task.delegate", variant=model,
        input_tokens=model_input_tokens(admitted_payload), output_tokens=256,
    )
    assert qualified_route, manifest["tasks"]["semantic_analysis"]["routes"][0]["limits"]
    monkeypatch.setattr(app.runtime, "installed_models", lambda: [model])
    monkeypatch.setattr(app.runtime, "model_digest", lambda _model: installed["model_digest"])
    monkeypatch.setattr(app.runtime, "execution_identity", lambda _model, **_kwargs: {
        key: qualified_route[key] for key in (
            "model_digest", "provider", "quantization", "tokenizer_digest", "template_digest",
            "runtime_version", "device", "device_kind",
        )
    })
    monkeypatch.setattr(app.services, "_available_vram_mb", lambda: None)
    # ServiceGeneration uses the streaming adapter when the runtime exposes it.
    # Patch that production call seam so this test continues to exercise the
    # installed execution scope instead of falling through to a real transport.
    monkeypatch.setattr(app.runtime, "request_stream", lambda *args, **_kwargs: {
        "done": True, "model": model,
        "message": {"role": "assistant", "content": "scheduled"},
        "prompt_eval_count": 1, "eval_count": 1,
    })
    scheduled = []

    def submit(model_name, *, source, execute, **_kwargs):
        scheduled.append((model_name, source))
        return execute()

    monkeypatch.setattr(app.services.scheduler, "submit", submit)

    result = client.post("/api/chat/completions", {
        "model": "auto", "root": str(tmp_path),
        "messages": messages, "max_tokens": 256,
    })

    assert "choices" in result, result
    assert result["choices"][0]["message"]["content"] == "scheduled"
    assert scheduled == [(model, "proxy:opencode")]


@pytest.mark.parametrize("model", ["gemma4:12b-128k", "qwen3.5:9b-nvfp4", "qwen2.5-coder:7b"])
def test_chat_completions_accepts_explicit_opencode_model_role(live_api, monkeypatch, model):
    app, client = live_api
    app.config.setdefault("models", {})["opencode"] = model
    monkeypatch.setattr(app.runtime, "installed_models", lambda: [model])
    seen = []
    monkeypatch.setattr(app.services, "proxy_request", lambda endpoint, payload, *, source, **_kwargs: (
        seen.append((endpoint, payload, source)) or {
            "done": True, "model": model, "message": {"role": "assistant", "content": "ok"},
            "prompt_eval_count": 1, "eval_count": 1,
        }
    ))

    result = client.post("/api/chat/completions", {
        "model": model, "messages": [{"role": "user", "content": "hello"}],
    })

    assert result["choices"][0]["message"]["content"] == "ok"
    assert seen[0][0] == "/api/chat"
    assert seen[0][1]["model"] == model
    assert "num_ctx" not in seen[0][1].get("options", {})
    assert seen[0][2] == "proxy:opencode"


def test_opencode_context_policy_uses_bounded_fallback_without_vram_evidence():
    from local_ai_hub.model_policy import ModelExecutionPolicy

    model = "gemma4:12b-128k"
    policy = ModelExecutionPolicy({
        "models": {"opencode": model},
        "model_execution": {
            "opencode": {
                "context_tokens": 65536,
                "large_context_tokens": 131072,
                "max_context_tokens": 131072,
            },
        },
    })

    payload, profile = policy.apply_payload(model, {}, role="opencode", vram_free_mb=None)

    assert payload["options"]["num_ctx"] == profile.num_ctx
    assert profile.num_ctx <= 16384


def test_chat_completions_resolves_auto_to_setup_preferred_model_and_drops_root(live_api, tmp_path, monkeypatch):
    app, client = live_api
    app.config.setdefault("models", {}).update({
        "opencode": "opencode-special:latest",
        "general": "general:latest",
    })
    monkeypatch.setattr(app.runtime, "installed_models", lambda: ["opencode-special:latest"])
    seen = []
    monkeypatch.setattr(app.services, "proxy_request", lambda endpoint, payload, *, source, **_kwargs: (
        seen.append((endpoint, payload, source)) or {
            "done": True, "model": payload["model"],
            "message": {"role": "assistant", "content": "ok"},
            "prompt_eval_count": 1, "eval_count": 1,
        }
    ))

    result = client.post("/api/chat/completions", {
        "model": "auto", "root": str(tmp_path.resolve()),
        "messages": [{"role": "user", "content": "hello"}],
    })

    assert result["choices"][0]["message"]["content"] == "ok"
    assert seen[0][0] == "/api/chat"
    assert seen[0][1]["model"] == "opencode-special:latest"
    assert "root" not in seen[0][1]
    assert seen[0][2] == "proxy:opencode"


def test_chat_completions_rejects_remote_or_uninstalled_model_without_dispatch(live_api, monkeypatch):
    app, client = live_api
    app.config.setdefault("models", {})["general"] = "local:1b"
    monkeypatch.setattr(app.runtime, "installed_models", lambda: ["local:1b"])
    calls = []
    monkeypatch.setattr(app.services, "proxy_request", lambda *a, **k: calls.append((a, k)))

    result = client.post("/api/chat/completions", {
        "model": "cloud/provider", "messages": [{"role": "user", "content": "hello"}],
    })

    assert result["success"] is False
    assert result["status_code"] == 400
    assert calls == []


def test_chat_completions_sse_is_openai_shaped_and_still_uses_hub_queue(live_api, monkeypatch):
    app, client = live_api
    model = "gemma4:12b-q4_K_M"
    app.config.setdefault("models", {})["general"] = model
    monkeypatch.setattr(app.runtime, "installed_models", lambda: [model])
    seen = []

    def proxy(endpoint, payload, *, source, **_kwargs):
        seen.append((endpoint, payload, source))
        return {"done": True, "model": model, "message": {"role": "assistant", "content": "streamed"},
                "prompt_eval_count": 2, "eval_count": 1}

    monkeypatch.setattr(app.services, "proxy_request", proxy)
    payload = json.dumps({"model": model, "messages": [{"role": "user", "content": "hi"}], "stream": True}).encode()
    raw = client._open("POST", "/api/chat/completions", payload, {
        "Content-Type": "application/json", "X-LocalAI-Agent": client.agent,
        "X-LocalAI-Request-ID": "opencode-sse-test",
    }, 10.0)

    text = raw.decode()
    assert text.startswith("data: {")
    assert '"object":"chat.completion.chunk"' in text
    assert '"content":"streamed"' in text
    assert text.rstrip().endswith("data: [DONE]")
    assert seen[0][0] == "/api/chat" and seen[0][2] == "proxy:opencode"


@pytest.mark.parametrize(
    "messages",
    [
        "not-a-list",
        [],
        [{}] * 129,
    ],
)
def test_chat_completions_returns_400_for_invalid_payloads(live_api, messages):
    _app, client = live_api

    result = client.post("/api/chat/completions", {"messages": messages})

    assert result["success"] is False
    assert result["status_code"] == 400


def test_chat_completions_large_body_is_bounded(live_api):
    _app, client = live_api

    # A full-body client can encounter a reset while the server rejects it;
    # an unknown outcome must not be fabricated into an HTTP response.
    result = client.post("/api/chat/completions", {
        "messages": [{"role": "user", "content": "x" * 1_000_001}]
    })
    assert result["success"] is False
    assert result.get("status_code") in {400, 413} or result.get("outcome_unknown") is True


@pytest.mark.parametrize("message", [None, "text"])
def test_chat_completions_returns_400_for_non_object_messages(live_api, message):
    _app, client = live_api

    result = client.post("/api/chat/completions", {"messages": [message]})

    assert result["success"] is False
    assert result["status_code"] == 400


def test_task_list_query_filters_contract_and_checkpoint_before_limit(live_api, tmp_path):
    from test_agent_tasks import bootstrap_shared_task_project

    app, client = live_api
    project = tmp_path / "project"
    bootstrap_shared_task_project(project)
    root = str(project)

    def contract(goal, criterion):
        return {
            "goal": goal,
            "acceptance_criteria": [criterion],
            "slo_profile": {"verified_execution": {"version": 1, "units": {
                criterion: {"evidence_type": "test"},
            }}},
        }

    matching = client.create_task(
        contract("goal-needle", "criterion-needle"),
        task_id="query-match",
        root=root,
    )
    assert matching["success"] is True
    checkpoint = client.post("/api/agent-state/tasks", {
        "action": "checkpoint",
        "task_id": "query-match",
        "root": root,
        "checkpoint": {
            "phase": "phase-needle",
            "next_action": "action-needle",
            "affected_paths": ["path-needle"],
            "blockers": ["blocker-needle"],
        },
    })
    assert checkpoint["success"] is True
    unrelated = client.create_task(contract("Newest unrelated task", "unrelated task"), task_id="query-other", root=root)
    assert unrelated["success"] is True

    owner_client = type(client)(config_path=str(tmp_path / "config.toml"), auto_start=False)
    owner_client.agent = "distinct-owner"
    try:
        owner_task = owner_client.create_task(contract("Owner-only task", "owner-only task"), task_id="query-owner", root=root)
        assert owner_task["success"] is True
    finally:
        owner_client.close()
    store_result = app.agent_tasks.list_tasks(query="BLOCKER-NEEDLE", limit=1)
    assert [task.task_id for task in store_result.tasks] == ["query-match"]

    queries = [
        "query-match",
        "goal-needle",
        "criterion-needle",
        "phase-needle",
        "action-needle",
        "path-needle",
        "blocker-needle",
    ]
    for query in queries:
        post_result = client.list_tasks(query=query.upper(), limit=1, root=root)
        assert [item["task_id"] for item in post_result["tasks"]] == ["query-match"], query

    owner_result = client.list_tasks(query="DISTINCT-OWNER", limit=1, root=root)
    assert [item["task_id"] for item in owner_result["tasks"]] == ["query-owner"]

    from urllib.parse import urlencode

    get_result = client.get("/api/agent-state/tasks?" + urlencode({"root": root, "query": "BLOCKER-NEEDLE", "limit": 1}))
    assert [task["task_id"] for task in get_result["tasks"]] == ["query-match"]

    unfiltered = client.list_tasks(query="  ", limit=10, root=root)
    assert {task["task_id"] for task in unfiltered["tasks"]} == {"query-match", "query-other", "query-owner"}


def test_task_list_query_skips_stale_matches_before_limit(live_api):
    from local_ai_hub.agent_identity import ScopeContext
    from local_ai_hub.agent_tasks import GoalContract
    from local_ai_hub.sqlite_support import connect_sqlite

    app, _client = live_api
    def contract(goal):
        return GoalContract(
            goal=goal,
            acceptance_criteria=("query pagination",),
            slo_profile={"verified_execution": {"version": 1, "units": {
                "query pagination": {"evidence_type": "test"},
            }}},
        )

    stale = app.agent_tasks.create(contract("page-needle stale"), ScopeContext(), task_id="stale-match")
    fresh = app.agent_tasks.create(contract("page-needle fresh"), ScopeContext(), task_id="fresh-match")
    con = connect_sqlite(app.agent_state.db_path)
    try:
        con.execute(
            "UPDATE agent_tasks_projection SET heartbeat_expires_at=?, updated_at=? WHERE task_id=?",
            (1.0, 2.0, stale.task_id),
        )
        con.execute(
            "UPDATE agent_tasks_projection SET heartbeat_expires_at=?, updated_at=? WHERE task_id=?",
            (0.0, 1.0, fresh.task_id),
        )
        con.commit()
    finally:
        con.close()

    tasks = app.agent_tasks.list_tasks(query="page-needle", limit=1)

    assert [task.task_id for task in tasks.tasks] == ["fresh-match"]


def test_task_list_surfaces_query_scan_truncation(live_api, monkeypatch, tmp_path):
    from local_ai_hub.agent_tasks import TaskPage

    app, client = live_api
    monkeypatch.setattr(
        app.agent_tasks,
        "list_tasks",
        lambda **_kwargs: TaskPage(query_truncated=True),
    )

    result = client.list_tasks(query="needle", root=str(tmp_path))

    assert result["success"] is True
    assert result["tasks"] == []
    assert result["query_truncated"] is True


def test_task_list_post_rejects_non_string_query(live_api, tmp_path):
    _app, client = live_api
    root = str(tmp_path)

    response = client.post("/api/agent-state/tasks", {"action": "list", "query": ["needle"], "root": root})

    assert response["success"] is False
    assert response["terminal"] is True
    assert response["retryable"] is False
    assert "query" in response["error"].lower()


def test_coord_task_list_forwards_query(monkeypatch):
    from local_ai_hub import mcp_server

    captured = {}

    class DummyClient:
        def coord(self, action, **kwargs):
            captured.update(action=action, kwargs=kwargs)
            return {"success": True, "tasks": []}

    monkeypatch.setattr(mcp_server, "CLIENT", DummyClient())
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)

    result = mcp_server.local_ai_coord(action="task_list", query="needle")

    assert result["success"] is True
    assert captured["action"] == "task_list"
    assert captured["kwargs"]["query"] == "needle"


def test_lean_rag_description_lists_every_supported_action(monkeypatch):
    from local_ai_hub import mcp_server

    monkeypatch.setattr(mcp_server, "LEAN_SCHEMAS", True)
    description = mcp_server._desc_rag()

    for action in (
        "index",
        "search",
        "list",
        "docset_index",
        "docset_search",
        "ingest_document",
        "ingest_diagram",
    ):
        assert action in description
    for control in ("max_response_tokens", "response_profile", "delta", "reuse_key", "extra_fields"):
        assert control in description


@pytest.mark.parametrize("models,expected_actions", [
    ({"primary": "fixture:configured-text"}, ("submit", "status", "wait", "get", "cancel", "continue")),
    ({}, ("status", "wait", "get", "cancel")),
])
def test_lean_work_description_lists_continuation_and_response_controls(monkeypatch, models, expected_actions):
    from local_ai_hub import mcp_server
    from local_ai_hub.features import FeatureSet
    from local_ai_hub.operation_contracts import operation_actions

    features = FeatureSet({
        "hardware": {"profile": "high"},
        "_hardware": {"profile": "high", "inventory_deferred": True},
        "ollama": {"enabled": True}, "models": models,
        "automation": {"enabled": True},
    })
    assert features.bounded_work_enabled is bool(models)
    assert operation_actions("local_ai_work", features) == expected_actions
    monkeypatch.setattr(mcp_server, "FEATURES", features)
    monkeypatch.setattr(mcp_server, "LEAN_SCHEMAS", True)
    description = mcp_server._desc_work()

    for control in ("max_output_tokens", "max_response_tokens", "response_profile", "reuse_key"):
        assert control in description
    assert f"Actions: {', '.join(expected_actions)}." in description
    assert "return_fields" in description
    assert ("Manage existing Local AI Hub work only." in description) is not bool(models)


def test_call_graph_diff_action_uses_public_call_graph_diff_route(monkeypatch, tmp_path):
    from local_ai_hub import mcp_server

    captured = []

    def fake_post(path, payload, **kwargs):
        captured.append({"path": path, "payload": payload})
        return {"success": True, "changes": []}

    monkeypatch.setattr(mcp_server.CLIENT, "post", fake_post)
    root = tmp_path / "repo"
    root.mkdir()
    result = mcp_server.local_ai_repo(
        action="call_graph_diff",
        root=str(root),
        diff="diff --git a/a.cs b/a.cs",
    )

    assert result.get("success") is True, result
    route_call = next(call for call in captured if call["path"] == "/api/repo/call_graph_diff")
    assert route_call["payload"]["root"].endswith("repo")
    assert route_call["payload"]["diff"] == "diff --git a/a.cs b/a.cs"


def test_artifact_list_is_bounded_shared_metadata_and_needs_no_id(live_api, monkeypatch):
    from types import SimpleNamespace

    from local_ai_hub import mcp_server

    app, client = live_api
    with app.artifacts.batch() as batch:
        for index in range(105):
            batch.put(f"artifact-{index}", kind="test")

    with app.artifacts.batch() as batch:
        shared_id = batch.put("shared installation artifact", kind="test")

    route_result = client.post("/api/artifact/list", {"limit": 1000})
    assert route_result["success"] is True
    artifacts = route_result["artifacts"]
    assert len(artifacts) == 100
    expected_fields = {"artifact_id", "kind", "size_bytes", "created_at", "mime_type"}
    assert all(set(item) == expected_fields for item in artifacts)
    assert all(left["created_at"] >= right["created_at"] for left, right in zip(artifacts, artifacts[1:]))

    assert shared_id in {item["artifact_id"] for item in artifacts}

    captured = {}

    def fake_post(path, payload):
        captured.update(path=path, payload=payload)
        return {"success": True, "artifacts": artifacts[:20]}

    monkeypatch.setattr(mcp_server, "CLIENT", SimpleNamespace(post=fake_post))
    public_result = mcp_server.local_ai_artifact(action="list")

    assert captured == {"path": "/api/artifact/list", "payload": {"limit": 20}}
    assert public_result["success"] is True
    assert len(public_result["artifacts"]) == 20


def test_artifact_store_rejects_legacy_schema_without_rewriting(tmp_path):
    import sqlite3
    from contextlib import closing

    from local_ai_hub.artifacts import ArtifactStore, UnsupportedArtifactSchema

    db_path = tmp_path / "artifacts.sqlite3"
    with closing(sqlite3.connect(db_path)) as con:
        con.execute(
            "CREATE TABLE artifacts (artifact_id TEXT PRIMARY KEY, created_at REAL NOT NULL, "
            "tenant TEXT NOT NULL, kind TEXT NOT NULL, text TEXT NOT NULL)"
        )
        con.execute("INSERT INTO artifacts VALUES ('legacy-id', 9999999999, 'tenant', 'text', 'kept')")
        con.commit()

    original = db_path.read_bytes()
    with pytest.raises(UnsupportedArtifactSchema):
        ArtifactStore(tmp_path)
    assert db_path.read_bytes() == original
    assert not db_path.with_name(db_path.name + "-wal").exists()
