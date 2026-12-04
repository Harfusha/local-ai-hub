from __future__ import annotations

import hashlib
import json
import sys
import threading
from pathlib import Path

import pytest

from tests.agent_fixture_support import bootstrap_project


@pytest.fixture
def scenario_hub(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from local_ai_hub import http_server
    from local_ai_hub.app import LocalAIApp
    from local_ai_hub.client import HubClient

    # This integration fixture must not inherit stale process-wide requests
    # from tests that exercise operational-mode draining.
    monkeypatch.setattr(
        http_server, "_ACTIVE_TRANSCRIPTIONS", http_server._ActiveTranscriptionRegistry()
    )
    monkeypatch.setattr(
        http_server, "_ACTIVE_CONVERSATIONS", http_server._ActiveTranscriptionRegistry()
    )

    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    state_dir = tmp_path / "state"
    config = tmp_path / "config.toml"
    config.write_text(
        f'[local_ai_hub]\nconfig_schema_version = 1\n\n[server]\nbind = "127.0.0.1"\nport = {server.server_address[1]}\n'
        f'state_dir = "{state_dir.as_posix()}"\n'
        "\n[hardware]\nprofile = \"balanced\"\n"
        "\n[features]\nlocal_semantic_analysis = true\n"
        # The SDK route contract uses the built-in index and the explicit fake
        # generation backend. Never discover, install, or start host tools.
        "\n[code_intelligence]\nenabled = false\n"
        "\n[setup]\ninstall_optional_tools = false\n"
        "\n[agent_state]\nenabled = true\n"
        f'allowed_roots = ["{tmp_path.as_posix()}"]\n',
        encoding="utf-8",
    )
    app = LocalAIApp(str(config))
    from capability_evidence_support import config as evidence_config, evidence, sync_host_result_task_identity

    test_host = evidence_config(profile="balanced")
    app.config["_capability_host_id"] = test_host["_capability_host_id"]
    app.config["_hardware"] = test_host["_hardware"]
    records = evidence(hardware_config=app.config)
    base_qualification = records["qualifications"][0]
    base_host = records["host_results"][0]
    records["qualifications"] = []
    records["host_results"] = []
    for action in ("delegate", "continue", "reason"):
        receipt_id = f"sdk-conversation-{action}"
        records["qualifications"].append(base_qualification | {
            "task_kind": "semantic_analysis", "purpose": f"local_ai_task.{action}",
            "output_schema_id": "test.semantic_analysis.v1", "receipt_id": receipt_id,
        })
        records["host_results"].append(base_host | {
            "task_kind": "semantic_analysis", "purpose": f"local_ai_task.{action}",
            "output_schema_id": "test.semantic_analysis.v1", "receipt_id": receipt_id,
        })
    sync_host_result_task_identity(records)
    (state_dir / "model-capability-evidence.json").write_text(json.dumps(records), encoding="utf-8")
    generations: list[dict[str, str]] = []

    def fake_generate(
        model,
        prompt,
        system,
        max_tokens,
        temperature,
        source,
        priority,
        **kwargs,
    ):
        generations.append({"prompt": prompt, "system": system})
        return {
            "success": True,
            "model": model,
            "text": f"scenario answer {len(generations)}",
        }

    app.services._generate = fake_generate
    app.async_jobs._resource_admission = lambda: {
        "state": "accepted",
        "reason": "capacity_available",
        "retryable": False,
        "pressure_level": "nominal",
        "context_budget_factor": 1.0,
    }
    monkeypatch.setattr(http_server, "APP", app)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield app, HubClient(config_path=str(config), auto_start=False), generations
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
        app.close()


def _observe(client):
    calls: list[dict[str, object]] = []
    original = client._pooled_open

    def observed(method, path, body, headers, timeout):
        payload = json.loads(body.decode("utf-8")) if body else None
        calls.append({"method": method, "path": path, "payload": payload})
        return original(method, path, body, headers, timeout)

    client._pooled_open = observed
    return calls


def test_seven_sdk_workflows_have_measured_production_route_outcomes(
    scenario_hub, tmp_path: Path
):
    app, client, generations = scenario_hub
    calls = _observe(client)
    workspace = tmp_path / "repo"
    workspace.mkdir()
    bootstrap_project(workspace)
    (workspace / "sample.py").write_text(
        "def target():\n    return 1\n\ndef caller():\n    return target()\n",
        encoding="utf-8",
    )
    (workspace / "test_sample.py").write_text(
        "from sample import target\n\ndef test_target():\n    assert target() == 1\n",
        encoding="utf-8",
    )
    (workspace / ".local-ai.toml").write_text(
        f'[commands.test]\nargv = [{json.dumps(sys.executable)}, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider"]\n'
        '[verification_rules]\nrequired_commands = ["test"]\n',
        encoding="utf-8",
    )
    measurements: dict[str, dict[str, object]] = {}

    callers = client.callers(str(workspace), "target", limit=10)
    measurements["caller discovery"] = {
        "success": callers.get("success") is True,
        "calls": len(calls),
    }
    assert callers.get("success") is True
    assert len(calls) == 1
    assert calls[0]["path"] == "/api/repo/callers"
    assert calls[0]["payload"] == {
        "root": str(workspace),
        "symbol": "target",
        "limit": 10,
    }

    calls.clear()
    context = client.post(
        "/api/context/pack",
        {"root": str(workspace), "query": "find target function", "max_tokens": 500},
    )
    measurements["context acquisition"] = {
        "success": context.get("success") is True,
        "calls": len(calls),
    }
    assert context.get("success") is True
    assert len(calls) == 1
    assert calls[0]["path"] == "/api/context/pack"
    assert calls[0]["payload"] == {
        "root": str(workspace),
        "query": "find target function",
        "max_tokens": 500,
    }
    context_payload = json.dumps(context).casefold()
    assert "sample.py" in context_payload
    assert "def target()" in context_payload

    calls.clear()
    criterion = "test"
    created = client.create_task(
        {
            "goal": "Verify sample change",
            "acceptance_criteria": [criterion],
            "slo_profile": {
                "verified_execution": {
                    "version": 1,
                    "units": {criterion: {"evidence_type": "test"}}
                }
            },
        },
        task_id="t19-change-check",
        root=str(workspace),
    )
    assert created.get("success") is True
    task = app.agent_tasks.get("t19-change-check")
    assert task is not None
    repository_revision = app.repo_state.fingerprint(str(workspace), force=True)[
        "fingerprint"
    ]
    source_text = (workspace / "sample.py").read_text(encoding="utf-8")
    evidence_id = app.evidence.put(
        str(workspace),
        {
            "path": "sample.py",
            "text": source_text,
            "file_sha256": hashlib.sha256(
                (workspace / "sample.py").read_bytes()
            ).hexdigest(),
            "start_line": 1,
            "end_line": len(source_text.splitlines()),
        },
    )
    assert evidence_id
    execution = app.commands.run_project_command(
        "test", str(workspace), task_id="t19-change-check", criterion=criterion,
        args=["test_sample.py"], timeout=30, force=True,
    )
    assert execution.get("success") is True, execution
    broker_receipt = execution.get("verification_receipt")
    assert isinstance(broker_receipt, dict), execution
    receipt = client.post(
        "/api/agent-state/verification",
        {"action": "receipt", "root": str(workspace), "receipt": broker_receipt},
    )
    completion = client.verify_completion("t19-change-check", root=str(workspace))
    measurements["change verification"] = {
        "success": receipt.get("success") is True and completion.get("success") is True,
        "calls": len(calls),
    }
    assert receipt.get("success") is True, (receipt, broker_receipt, repository_revision)
    assert completion.get("success") is True
    assert len(calls) == 3
    assert calls[0]["path"] == "/api/agent-state/tasks"
    assert calls[0]["payload"] == {
        "action": "create",
        "contract": {
            "goal": "Verify sample change",
            "acceptance_criteria": [criterion],
            "slo_profile": {
                "verified_execution": {
                    "version": 1,
                    "units": {criterion: {"evidence_type": "test"}},
                }
            },
        },
        "task_id": "t19-change-check",
        "root": str(workspace),
    }
    assert calls[1]["path"] == "/api/agent-state/verification"
    assert calls[1]["payload"] == {
        "action": "receipt",
        "receipt": broker_receipt,
        "root": str(workspace),
    }
    assert calls[2]["path"] == "/api/agent-state/verification"
    assert calls[2]["payload"] == {
        "action": "completion",
        "task_id": "t19-change-check",
        "root": str(workspace),
    }
    assert calls[1]["payload"]["action"] == "receipt"
    assert calls[2]["payload"]["action"] == "completion"

    calls.clear()
    generations.clear()
    started = client.post(
        "/api/delegate",
        {
            "task": "first scenario question",
            "context": "grounded facts",
            "conversation": True,
        },
    )
    continued = client.continue_conversation(
        started["conversation_id"], "follow-up question"
    )
    measurements["conversation continuation"] = {
        "success": started.get("success") is True and continued.get("success") is True,
        "calls": len(calls),
    }
    assert started.get("success") is True
    assert continued.get("success") is True
    assert len(calls) == 2
    assert calls[0]["path"] == "/api/delegate"
    assert calls[0]["payload"] == {
        "task": "first scenario question",
        "context": "grounded facts",
        "conversation": True,
    }
    assert calls[1]["path"] == "/api/conversations/continue"
    assert calls[1]["payload"] == {
        "conversation_id": started["conversation_id"],
        "task": "follow-up question",
    }
    conversation_prompts = [
        item["prompt"] for item in generations
        if "first scenario question" in item["prompt"] or "follow-up question" in item["prompt"]
    ]
    assert len(conversation_prompts) == 2
    assert "follow-up question" not in conversation_prompts[0]
    assert "follow-up question" in conversation_prompts[1]

    calls.clear()
    app.async_jobs._dispatch = lambda _job_id: None
    submitted = client.post(
        "/api/async-jobs",
        {"action": "submit", "job_action": "reason", "task": "cancel me"},
    )
    cancelled = client.post(
        "/api/async-jobs", {"action": "cancel", "job_id": submitted["job_id"]}
    )
    measurements["job cancellation"] = {
        "success": submitted.get("success") is True
        and cancelled.get("state") == "cancelled",
        "calls": len(calls),
    }
    assert submitted.get("success") is True
    assert cancelled.get("success") is True
    assert cancelled.get("state") == "cancelled"
    assert len(calls) == 2
    assert calls[0]["path"] == "/api/async-jobs"
    assert calls[0]["payload"] == {
        "action": "submit",
        "job_action": "reason",
        "task": "cancel me",
    }
    assert calls[1]["path"] == "/api/async-jobs"
    assert calls[1]["payload"] == {
        "action": "cancel",
        "job_id": submitted["job_id"],
    }

    calls.clear()
    resume_contract = {
        "goal": "Resume task",
        "acceptance_criteria": ["resume"],
        "slo_profile": {
            "verified_execution": {
                "version": 1,
                "units": {"resume": {"evidence_type": "test"}},
            }
        },
    }
    resumable = client.create_task(
        resume_contract, task_id="t19-resume", root=str(workspace)
    )
    resumed = client.coord(
        "task_resume", task_id="t19-resume", root=str(workspace)
    )
    measurements["task resume"] = {
        "success": resumable.get("success") is True and resumed.get("success") is True,
        "calls": len(calls),
    }
    assert resumable.get("success") is True
    assert resumed.get("success") is True
    assert resumed["task"]["status"] == "active"
    assert len(calls) == 2
    assert calls[0]["payload"] == {
        "action": "create",
        "contract": resume_contract,
        "task_id": "t19-resume",
        "root": str(workspace),
    }
    assert calls[1]["payload"] == {
        "action": "resume",
        "task_id": "t19-resume",
        "root": str(workspace),
    }

    calls.clear()
    evidence = client.post(
        "/api/evidence/get", {"evidence_id": evidence_id, "verify": True}
    )
    measurements["evidence lookup"] = {
        "success": evidence.get("success") is True,
        "calls": len(calls),
    }
    assert evidence.get("success") is True
    assert evidence.get("text") == source_text
    assert len(calls) == 1
    assert calls[0]["path"] == "/api/evidence/get"
    assert calls[0]["payload"] == {"evidence_id": evidence_id, "verify": True}

    calls.clear()
    invalid = client.post(
        "/api/context/pack",
        {"root": str(workspace), "query": "sample", "mode": "adaptive", "max_tokens": -1},
    )
    measurements["error clarity"] = {
        "success": invalid.get("success") is False,
        "calls": len(calls),
        "error": invalid.get("error"),
    }
    assert invalid.get("success") is False
    assert invalid.get("error") == "max_tokens must be non-negative"
    assert invalid.get("terminal") is True
    assert invalid.get("retryable") is False
    assert len(calls) == 1
    assert calls[0]["path"] == "/api/context/pack"
    assert calls[0]["payload"] == {
        "root": str(workspace),
        "query": "sample",
        "mode": "adaptive",
        "max_tokens": -1,
    }

    assert all(row["success"] for row in measurements.values())
    assert {name: row["calls"] for name, row in measurements.items()} == {
        "caller discovery": 1,
        "context acquisition": 1,
        "change verification": 3,
        "conversation continuation": 2,
        "job cancellation": 2,
        "task resume": 2,
        "evidence lookup": 1,
        "error clarity": 1,
    }


def test_sdk_wrappers_match_live_http_handler_contracts(
    scenario_hub, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    app, client, _generations = scenario_hub
    root = str(tmp_path / "repo")
    Path(root).mkdir()
    received: dict[str, tuple[tuple[object, ...], dict[str, object]]] = {}

    def capture(service_name: str):
        def call(*args: object, **kwargs: object) -> dict[str, object]:
            received[service_name] = (args, kwargs)
            return {"success": True, "service": service_name}

        return call

    for service_name in (
        "circular_dependencies",
        "code_complexity",
        "extract_api_spec",
        "slice_dependency_graph",
        "find_hotspots",
    ):
        monkeypatch.setattr(app.services, service_name, capture(service_name))

    cases = [
        (
            "circular_dependencies",
            {"root": root, "language": "python"},
            "/api/repo/circular_dependencies",
            {"root": root, "language": "python"},
            "circular_dependencies",
            (root,),
            {"language": "python"},
        ),
        (
            "complexity",
            {"root": root, "path": None, "max_results": 7},
            "/api/repo/complexity",
            {"root": root, "path": None, "max_results": 7},
            "code_complexity",
            (root,),
            {"path": None, "max_results": 7, "include_tests": False},
        ),
        (
            "api_spec",
            {"root": root, "framework": "fastapi"},
            "/api/repo/api_spec",
            {"root": root, "framework": "fastapi"},
            "extract_api_spec",
            (root,),
            {"framework": "fastapi"},
        ),
        (
            "dependency_slice",
            {
                "root": root,
                "symbol": "HubClient.post",
                "path": "src/client.py",
                "depth": 3,
            },
            "/api/repo/dependency_slice",
            {
                "root": root,
                "symbol": "HubClient.post",
                "path": "src/client.py",
                "depth": 3,
            },
            "slice_dependency_graph",
            (root, "HubClient.post"),
            {"path": "src/client.py", "depth": 3},
        ),
        (
            "hotspots",
            {"root": root, "days": 14, "limit": 5},
            "/api/repo/hotspots",
            {"root": root, "days": 14, "limit": 5},
            "find_hotspots",
            (root,),
            {"days": 14, "limit": 5},
        ),
    ]
    calls = _observe(client)
    for method, kwargs, route, payload, service_name, args, service_kwargs in cases:
        calls.clear()
        result = getattr(client, method)(**kwargs)
        assert result["success"] is True
        assert result["service"] == service_name
        assert set(result) == {"success", "service", "request_id"}
        assert isinstance(result["request_id"], str) and result["request_id"]
        assert calls == [{"method": "POST", "path": route, "payload": payload}]
        assert received[service_name] == (args, service_kwargs)
