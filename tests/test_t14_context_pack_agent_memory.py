from __future__ import annotations

import hashlib
import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from local_ai_hub import http_server
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_memory import MemoryKind, MemoryRecord, MemoryStatus
from local_ai_hub.agent_tasks import GoalContract
from local_ai_hub.agent_verification import VerificationReceipt
from local_ai_hub.app import LocalAIApp
from local_ai_hub.project_config import resolve_project_context


def test_context_pack_after_task_resume_keeps_memory_scoped_fresh_and_bounded(tmp_path: Path):
    import subprocess

    from local_ai_hub.repo_agent_state import ensure_agent_os_layout
    from local_ai_hub.repo_knowledge import RepoKnowledgeStore

    root = tmp_path / "repo"
    root.mkdir()
    (root / "src").mkdir()
    (root / "src" / "keep.py").write_text("value = 'keep'\n", encoding="utf-8")
    (root / "src" / "changed.py").write_text("value = 'before'\n", encoding="utf-8")
    subprocess.run(["git", "init", "--quiet", str(root)], check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "config", "user.name", "Fixture"], check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "config", "user.email", "fixture@example.invalid"], check=True, timeout=15)
    (root / ".local-ai-hub").mkdir()
    (root / ".local-ai-hub" / ".gitignore").write_text("local/\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", ".local-ai-hub/.gitignore", "src"], check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "commit", "--quiet", "-m", "initialize checkout"], check=True, timeout=15)
    ensure_agent_os_layout(root)
    RepoKnowledgeStore(root).bootstrap(
        "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", mode="shared", owner="context-test",
        idempotency_key="context-test-bootstrap", authorize_write=lambda: True,
    )
    subprocess.run(["git", "-C", str(root), "add", ".local-ai-hub"], check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "commit", "--quiet", "-m", "bootstrap shared Agent OS"], check=True, timeout=15)
    state_dir = tmp_path / "state"
    project_context = resolve_project_context(root, state_dir)
    coordination_id = project_context.coordination_id
    assert isinstance(coordination_id, str) and coordination_id
    config_path = tmp_path / "config.toml"
    config_path.write_text(
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
=======
>>>>>>> codex/pr9-v4-snapshot
=======
>>>>>>> codex/pr9-v4-clean-publish
        '[local_ai_hub]\nconfig_schema_version = 1\n\n'
        f'[server]\nbind = "127.0.0.1"\nport = 11497\nstate_dir = "{state_dir.as_posix()}"\n'
=======
        '[local_ai_hub]\nconfig_schema_version = 1\n' + (f'[server]\nbind = "127.0.0.1"\nport = 11497\nstate_dir = "{state_dir.as_posix()}"\n'
>>>>>>> origin/feat/git-change-intelligence
        "\n[agent_state]\nenabled = true\n"
        "\n[telemetry]\nmode = \"full\"\n"),
=======
        ('[local_ai_hub]\nconfig_schema_version = 1\n\n' + (f'[server]\nbind = "127.0.0.1"\nport = 11497\nstate_dir = "{state_dir.as_posix()}"\n'
        "\n[agent_state]\nenabled = true\n"
        "\n[telemetry]\nmode = \"full\"\n")),
>>>>>>> origin/feat/verified-execution-engine
        encoding="utf-8",
    )
    app = LocalAIApp(str(config_path))
    previous_app = http_server.APP
    http_server.APP = app
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        task_id = "task-context-pack-resume"
        task = app.agent_tasks.create(
            GoalContract(
                goal="Resume scoped context task",
                acceptance_criteria=("context pack",),
                slo_profile={"verified_execution": {"version": 1, "units": {
                    "context pack": {"evidence_type": "test"},
                }}},
            ),
            ScopeContext(repository_id=coordination_id, task_id=task_id, session_id="session-a"),
            task_id=task_id,
            repo_root=str(root),
        )
        assert task.status.value == "planned"
        resumed = app.agent_tasks.resume(task_id)
        assert resumed.status.value == "active"
        compiled_requests = []
        compile_context = app.agent_context.compile

        def capture_context_request(request):
            compiled_requests.append(request)
            return compile_context(request)

        app.agent_context.compile = capture_context_request

        from local_ai_hub.repo_project_memory import build_project_memory_record

        project_store = RepoKnowledgeStore(root)

        def save_project_memory(record_id: str, key: str, value: str, path: str) -> None:
            content_digest = hashlib.sha256((root / path).read_bytes()).hexdigest()
            record = build_project_memory_record(project_store, {
                "record_id": record_id, "kind": "fact", "scope": "project",
                "key": key, "value": value,
                "evidence": [{"schema_version": 1, "path": path, "content_digest": content_digest,
                              "start_line": 1, "end_line": 1}],
            }, provenance={"origin_kind": "context-test"})
            assert project_store.save(
                record, expected_revision="", owner="context-test", idempotency_key=record_id,
                authorize_write=lambda: True,
            )["success"] is True

        save_project_memory("mem-fresh-context", "safe fact", "repository fresh value", "src/keep.py")
        save_project_memory("mem-stale-context", "stale fact", "old changed-path value", "src/changed.py")
        (root / "src" / "changed.py").write_text("value = 'after'\n", encoding="utf-8")
        assert project_store.get("memory", "mem-stale-context")["freshness"] == "stale"
        app.agent_memory.record(MemoryRecord.create(
            kind=MemoryKind.FACT,
            scope="session",
            key="session-only fact",
            value="session-b private value",
            scope_id="session-b",
            status=MemoryStatus.CONFIRMED,
            provenance={"root": str(root), "repository_id": coordination_id},
            repository_revision="revision-1",
            path_refs=("src/keep.py",),
        ))

        app.services.adaptive_context_pack = lambda *_args, **_kwargs: {
            "success": True,
            "context": "repository evidence",
            "repo_revision": "revision-1",
            "evidence": [],
        }
        request_payload = {
            "root": str(root),
            "query": "resume task context",
            "task_id": task_id,
            "phase": "review",
            "repository_revision": "revision-1",
            "clone_id": "clone-current",
            "worktree_id": "worktree-current",
            "branch": "feature/context-pack",
            "repository_id": coordination_id,
            "session_id": "session-a",
            "include_diagnostics": True,
            "max_tokens": 128,
        }
        request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_address[1]}/api/context/pack",
            data=json.dumps(request_payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request) as response:
            result = json.loads(response.read().decode("utf-8"))

        assert result["success"] is True
        assert result["task_context"]["complete"] is True
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
        assert "repository fresh value" not in result["task_context"]["text"]
=======
        assert "repository fresh value" in result["task_context"]["text"]
>>>>>>> codex/pr9-v4-completion
=======
        assert "repository fresh value" in result["task_context"]["text"]
>>>>>>> codex/pr9-v4-final-publish-20261130
        assert "repository evidence" in result["task_context"]["text"]
=======
        assert "repository fresh" in result["task_context"]["text"]
>>>>>>> origin/feat/verified-execution-engine
=======
        assert "repository fresh value" in result["task_context"]["text"]
        assert "repository evidence" in result["task_context"]["text"]
<<<<<<< HEAD
>>>>>>> codex/pr9-v4-snapshot
=======
>>>>>>> codex/pr9-v4-clean-publish
        assert "old changed-path value" not in result["task_context"]["text"]
        assert "session-b private value" not in result["task_context"]["text"]
        assert len(result["task_context"]["text"]) <= 128 * 4
        assert len(compiled_requests) == 1
        assert compiled_requests[0].session_id == "session-a"
        assert compiled_requests[0].clone_id == "clone-current"
        assert compiled_requests[0].worktree_id == "worktree-current"
        assert compiled_requests[0].branch == "feature/context-pack"
        assert compiled_requests[0].repository_id == coordination_id
        assert compiled_requests[0].repository_revision == "revision-1"
        assert compiled_requests[0].include_diagnostics is True

        class FailedMemoryStore:
            def find_for_context(self, **_kwargs):
                raise OSError("memory backend unavailable")

        app.agent_context.memory_store = FailedMemoryStore()
        degraded_request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_address[1]}/api/context/pack",
            data=json.dumps(request_payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(degraded_request) as response:
            degraded = json.loads(response.read().decode("utf-8"))
        assert degraded["success"] is True
        assert degraded["task_context"]["complete"] is True
        assert any(warning["code"] == "memory_context_unavailable" for warning in degraded["task_context"]["warnings"])
        assert "repository fresh value" in degraded["task_context"]["text"]

        app.services.adaptive_context_pack = lambda *_args, **_kwargs: {
            "success": False,
            "terminal": False,
            "retryable": True,
            "degraded": True,
            "degraded_reason": "repository_context_unavailable",
            "error": "repository index temporarily unavailable",
        }
        unavailable_request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_address[1]}/api/context/pack",
            data=json.dumps(request_payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(unavailable_request) as response:
                unavailable_status = response.status
                unavailable = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            with error:
                unavailable_status = error.code
                unavailable = json.loads(error.read().decode("utf-8"))
        assert unavailable_status == 503
        assert unavailable["success"] is False
        assert unavailable["stop_code"] == "context_task_context_incomplete"
        assert "Resume scoped context task" in unavailable["task_context"]["text"]
        assert unavailable["task_context"]["repository"]["degraded"] is True
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
        assert not any(
            element["element_id"] == safe.record_id
            for element in result["task_context"]["agent_state"]["elements"]
        )
=======
        memory_elements = result["task_context"]["agent_state"]["elements"]
        assert any(element["element_id"] == "mem-fresh-context" for element in memory_elements)
        assert not any(element["element_id"] == "mem-stale-context" for element in memory_elements)
>>>>>>> codex/pr9-v4-snapshot
=======
        memory_elements = result["task_context"]["agent_state"]["elements"]
        assert any(element["element_id"] == "mem-fresh-context" for element in memory_elements)
        assert not any(element["element_id"] == "mem-stale-context" for element in memory_elements)
>>>>>>> codex/pr9-v4-clean-publish
=======
        memory_elements = result["task_context"]["agent_state"]["elements"]
        assert any(element["element_id"] == "mem-fresh-context" for element in memory_elements)
        assert not any(element["element_id"] == "mem-stale-context" for element in memory_elements)
>>>>>>> codex/pr9-v4-completion
=======
        memory_elements = result["task_context"]["agent_state"]["elements"]
        assert any(element["element_id"] == "mem-fresh-context" for element in memory_elements)
        assert not any(element["element_id"] == "mem-stale-context" for element in memory_elements)
>>>>>>> codex/pr9-v4-final-publish-20261130
        task = app.agent_tasks.get(task_id)
        evidence_id = app.artifacts.put_json(
            {
                "kind": "work_source_review",
                "passed": True,
                "task_id": task_id,
                "owner": task.owner,
                "criteria": ["context pack"],
                "repository_revision": "revision-1",
                "mutation_generation": 0,
                "details": {"context_id": result["task_context"]["context_id"], "complete": True},
            },
            kind="source_review",
        )
        # A successful context response is not a broker-backed command receipt.
        with pytest.raises(ValueError, match="authentic broker execution provenance"):
            app.agent_verification.record(VerificationReceipt.create(
                task_id=task_id,
                criterion="context pack",
                evidence_type="source_review",
                evidence_id=evidence_id,
                repository_revision="revision-1",
                owner=task.owner,
                details={"context_id": result["task_context"]["context_id"], "complete": True},
            ))
        completion = app.agent_verification.completion(task_id, current_revision="revision-1")
        assert "context pack" not in app.agent_tasks.get(task_id).verification_receipts
        assert completion.complete is False
    finally:
        server.shutdown()
        server.server_close()
        http_server.APP = previous_app
        app.close()
