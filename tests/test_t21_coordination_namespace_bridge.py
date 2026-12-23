from __future__ import annotations

import threading
import sqlite3
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from local_ai_hub import http_server, mcp_server, project_config
from local_ai_hub.app import LocalAIApp
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_tasks import TaskStatus
from local_ai_hub.client import HubClient
from local_ai_hub.features import FeatureSet
from tests.agent_fixture_support import bootstrap_project, task_contract


@pytest.fixture
def coordination_bridge(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda _event: None)
    state_dir = tmp_path / "hub-state"
    app_config = tmp_path / "hub.toml"
    app_config.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n\n'
        f'[server]\nbind = "127.0.0.1"\nstate_dir = "{state_dir.as_posix()}"\n'
        "[agent_state]\nenabled = true\n"
        "[code_intelligence]\nenabled = false\n"
        "[setup]\ninstall_optional_tools = false\n",
        encoding="utf-8",
    )
    app = LocalAIApp(str(app_config))

    class LocalHandler(http_server.Handler):
        def _require_authorized(self) -> bool:
            return True

        def _validate_payload(self, _path: str, _payload: dict) -> None:
            return None

        def log_message(self, *_args) -> None:
            return None

    previous_app = http_server.APP
    monkeypatch.setattr(http_server, "APP", app)
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), LocalHandler)
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()

    client_config = tmp_path / "client.toml"
    client_config.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n\n'
        f'[server]\nbind = "127.0.0.1"\nport = {server.server_port}\n'
        f'state_dir = "{state_dir.as_posix()}"\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(
        mcp_server,
        "FEATURES",
        FeatureSet({"features": {"coord": True, "agent_os": True}}),
    )
    monkeypatch.setattr(mcp_server, "CFG", {"server": {"state_dir": str(state_dir)}})

    common_dirs: dict[Path, Path] = {}
    monkeypatch.setattr(
        project_config,
        "_git_common_dir",
        lambda root: common_dirs.get(Path(root).expanduser().resolve()),
    )

    def project(name: str, *, common: str, namespace: str):
        root = tmp_path / name
        root.mkdir()
        (root / ".local-ai.toml").write_text(
            f'shared_namespace = "{namespace}"\n', encoding="utf-8"
        )
        common_dir = tmp_path / "git-common" / common
        common_dir.mkdir(parents=True, exist_ok=True)
        common_dirs[root.resolve()] = common_dir
        return project_config.resolve_project_context(root, state_dir)

    clients = []
    requests = []

    class CapturingHubClient(HubClient):
        def post(self, path: str, payload: dict, **kwargs):
            if path == "/api/telemetry/tool-accounting":
                return {"success": True}
            requests.append((path, payload))
            return super().post(path, payload, **kwargs)

        def coord(self, action: str, **payload):
            self.last_coord_result = super().coord(action, **payload)
            return self.last_coord_result

    def coord(
        context,
        action: str,
        *,
        owner: str = "owner-a",
        coordination_id_override: str | None = None,
        **kwargs,
    ):
        client_type = CapturingHubClient
        if coordination_id_override is not None:
            class OverrideCoordinationIdClient(CapturingHubClient):
                def coord(self, action: str, **payload):
                    payload["coordination_id"] = coordination_id_override
                    return super().coord(action, **payload)

            client_type = OverrideCoordinationIdClient
        client = client_type(
             config_path=str(client_config), auto_start=False
        )
        clients.append(client)
        monkeypatch.setattr(mcp_server, "CLIENT", client)
        if action in {"claim", "release", "renew"}:
            kwargs["owner"] = owner
        return mcp_server.local_ai_coord(
            action=action,
            root=str(context.root),

            max_response_tokens=3200,
            response_profile="standard",
            extra_fields=["records"],
            **kwargs,
        )

    try:
        yield SimpleNamespace(
            project=project, coord=coord, clients=clients, requests=requests,
            state_dir=state_dir, app=app,
        )
    finally:
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=2)
        http_server.APP = previous_app
        app.close()


def _coordination_id(context) -> str:
    value = context.coordination_id
    assert value is not None
    return value


def _record_repository_memory(
    env, context, *, key: str, value: str = "shared repo rule",
    record_fields: dict | None = None,
) -> dict:
    return env.coord(
        context,
        "memory_record",
        scope="repository",
        key=key,
        value=value,
        **{"status": "confirmed", **(record_fields or {})},
    )


def _find_repository_memory(env, context, *, key: str) -> dict:
    return env.app.agent_memory.find(
        scope="repository",
        repository_id=_coordination_id(context),

        key=key,
        semantic=False,
    )


def _assert_repository_memory_route_retired(result: dict) -> None:
    assert result["success"] is False
    assert result["status_code"] == 400
    assert result["terminal"] is True
    assert result["retryable"] is False
    assert "published through /api/repo/knowledge/manage" in result["error"]


def test_repository_memory_writes_require_canonical_knowledge_route(coordination_bridge):
    env = coordination_bridge
    worktree_a = env.project("worktree-a", common="repo-common", namespace="team")
    worktree_b = env.project("worktree-b", common="repo-common", namespace="team")
    assert _coordination_id(worktree_a) == _coordination_id(worktree_b)

    written = _record_repository_memory(env, worktree_a, key="shared-rule")
    _assert_repository_memory_route_retired(written)
    assert env.requests == []

    found = _find_repository_memory(env, worktree_b, key="shared-rule")
    assert found == []


@pytest.mark.parametrize(
    ("right_common", "right_namespace"),
    [("other-repo", "team"), ("repo-common", "other-team")],
    ids=["different-repository", "different-namespace"],
)
def test_repo_memory_does_not_cross_repository_or_namespace(
    coordination_bridge, right_common: str, right_namespace: str
):
    env = coordination_bridge
    worktree_a = env.project("worktree-a", common="repo-common", namespace="team")
    unrelated = env.project(
        "worktree-unrelated", common=right_common, namespace=right_namespace
    )
    assert _coordination_id(worktree_a) != _coordination_id(unrelated)
    _assert_repository_memory_route_retired(
        _record_repository_memory(env, worktree_a, key="private-rule")
    )

    found = _find_repository_memory(
        env, unrelated, key="private-rule"
    )
    assert found == []


def test_session_memory_remains_bound_to_actual_session_id(coordination_bridge):
    env = coordination_bridge
    repository = env.project("repo", common="repo-common", namespace="team")
    created = env.coord(
        repository,
        "memory_record",
        scope="session",
        session_id="session-a",
        key="session-rule",
        value="private session rule",
    )
    assert created["success"] is True, created

    found = env.app.agent_memory.find(
        scope="session",
        session_id="session-b",
        root=str(repository.root),
        key="session-rule",
        semantic=False,
    )
    assert found == []


def test_task_finding_round_trips_without_crossing_task_scope(coordination_bridge):
    env = coordination_bridge
    repository = env.project("task-memory-repo", common="task-repo", namespace="team")
    project_id = bootstrap_project(repository.root)
    for task_id in ("task-one", "task-two"):
        env.app.agent_tasks.create(
            task_contract("Retain a scoped finding"),
            ScopeContext(repository_id=project_id, task_id=task_id), task_id=task_id,
            actor="operator", repo_root=str(repository.root),
        )
        env.app.agent_tasks.transition(
            task_id, TaskStatus.ACTIVE, actor="operator", reason="inspect current source",
            idempotency_key=f"start-{task_id}",
        )
    created = env.coord(
        repository, "memory_record", scope="task", task_id="task-one", kind="finding",
        key="task-bound-observation", value="Current checkout behavior was inspected.",
    )
    assert created["success"] is True, created
    records = env.coord(
        repository, "memory_find", scope="task", task_id="task-one", key="task-bound-observation",
    )
    assert records["success"] is True, records
    assert len(records["records"]) == 1
    record_id = records["records"][0]["record_id"]
    assert records["records"][0]["scope_id"] == "task-one"

    other = env.coord(
        repository, "memory_find", scope="task", task_id="task-two", key="task-bound-observation",
    )
    assert other["success"] is True, other
    assert other.get("records", []) == []
    fetched = env.coord(
        repository, "memory_get", scope="task", task_id="task-one", record_id=record_id,
    )
    assert fetched["success"] is True, fetched
    denied = env.coord(
        repository, "memory_delete", scope="task", task_id="task-two", record_id=record_id,
    )
    assert denied["success"] is False
    promoted = env.coord(
        repository, "memory_promote", scope="task", task_id="task-one", record_id=record_id,
        target_scope="session", target_scope_id="session-destination",
    )
    assert promoted["success"] is True, promoted
    source_after_promotion = env.coord(
        repository, "memory_find", scope="task", task_id="task-one", key="task-bound-observation",
    )
    assert source_after_promotion["success"] is True, source_after_promotion
    assert source_after_promotion.get("records", []) == []
    destination = env.coord(
        repository, "memory_find", scope="session", session_id="session-destination",
        key="task-bound-observation",
    )
    assert destination["success"] is True, destination
    assert [record["record_id"] for record in destination["records"]] == [record_id]
    assert destination["records"][0]["scope_id"] == "session-destination"
    destination_get = env.coord(
        repository, "memory_get", scope="session", session_id="session-destination", record_id=record_id,
    )
    assert destination_get["success"] is True, destination_get
    foreign_destination = env.coord(
        repository, "memory_get", scope="session", session_id="foreign-session", record_id=record_id,
    )
    assert foreign_destination["success"] is False
    deleted = env.coord(
        repository, "memory_delete", scope="session", session_id="session-destination", record_id=record_id,
    )
    assert deleted["success"] is True, deleted
    after_delete = env.coord(
        repository, "memory_find", scope="session", session_id="session-destination", key="task-bound-observation",
    )
    assert after_delete["success"] is True, after_delete
    assert after_delete.get("records", []) == []


@pytest.mark.parametrize("destination", ("missing-task", "foreign-task"))
def test_promotion_rejects_unbound_destination_task_before_mutation(
    coordination_bridge, monkeypatch, destination,
):
    env = coordination_bridge
    repository = env.project("memory-source", common="source-common", namespace="team")
    bootstrap_project(repository.root)
    foreign = env.project("memory-foreign", common="foreign-common", namespace="private")
    foreign_project_id = bootstrap_project(foreign.root)
    env.app.agent_tasks.create(
        task_contract("Foreign project task"),
        ScopeContext(repository_id=foreign_project_id, task_id="foreign-task"),
        task_id="foreign-task", actor="operator", repo_root=str(foreign.root),
    )
    created = env.coord(
        repository, "memory_record", scope="session", session_id="source-session",
        kind="finding", key="candidate-for-promotion", value="Source observation",
    )
    assert created["success"] is True, created
    record_id = env.clients[-1].last_coord_result["record"]["record_id"]

    def snapshot():
        with closing(sqlite3.connect(env.app.agent_memory.state_store.db_path)) as connection:
            return (
                connection.execute("SELECT * FROM agent_memory_records ORDER BY record_id").fetchall(),
                connection.execute("SELECT * FROM agent_events ORDER BY event_id").fetchall(),
            )

    before = snapshot()
    mutation_calls = []

    def rejected_backend_call(*args, **kwargs):
        mutation_calls.append((args, kwargs))
        raise AssertionError("HTTP must reject an unbound destination before calling the memory store")

    monkeypatch.setattr(env.app.agent_memory, "promote", rejected_backend_call)
    result = env.coord(
        repository, "memory_promote", scope="session", session_id="source-session",
        record_id=record_id, target_scope="task", target_scope_id=destination,
    )

    assert result["success"] is False, result
    assert result["status_code"] == 404
    assert mutation_calls == []
    assert snapshot() == before


def test_overlapping_lease_from_same_namespace_conflicts_across_worktrees(
    coordination_bridge,
):
    env = coordination_bridge
    worktree_a = env.project("worktree-a", common="repo-common", namespace="team")
    worktree_b = env.project("worktree-b", common="repo-common", namespace="team")
    assert _coordination_id(worktree_a) == _coordination_id(worktree_b)

    held = env.coord(
        worktree_a, "claim", owner="owner-a", paths=["src/config.py"]
    )
    assert held["success"] is True

    conflicting = env.coord(
        worktree_b, "claim", owner="owner-b", paths=["src/config.py"]
    )
    assert conflicting["success"] is False
    assert "overlaps" in conflicting["error"]


def test_lease_renew_and_release_require_the_owner(coordination_bridge):
    env = coordination_bridge
    repository = env.project("repo", common="repo-common", namespace="team")
    held = env.coord(repository, "claim", owner="owner-a", paths=["src/config.py"])
    assert held["success"] is True

    wrong_renewal = env.coord(
        repository, "renew", owner="owner-b", lease_id=held["lease_id"]
    )
    wrong_release = env.coord(
        repository, "release", owner="owner-b", lease_id=held["lease_id"]
    )
    assert wrong_renewal["success"] is False
    assert wrong_release["released_rows"] == 0

    renewed = env.coord(
        repository, "renew", owner="owner-a", lease_id=held["lease_id"]
    )
    released = env.coord(
        repository, "release", owner="owner-a", lease_id=held["lease_id"]
    )
    assert renewed["success"] is True
    assert released["released_rows"] == 1


def test_repository_memory_coord_wrapper_rejects_retired_write(coordination_bridge):
    env = coordination_bridge
    repository = env.project("repo-crud", common="repo-common", namespace="team")
    created = _record_repository_memory(
        env, repository, key="crud-rule", value="stored"
    )
    _assert_repository_memory_route_retired(created)

    found = env.coord(
        repository,
        "memory_find",
        scope="repository",
        key="crud-rule",
    )
    assert found["success"] is False
    assert found["status_code"] == 400

    fetched = env.coord(repository, "memory_get", scope="repository", record_id="retired")
    assert fetched["success"] is False


def test_repository_memory_coord_wrapper_rejects_retired_correction_writes(coordination_bridge):
    env = coordination_bridge
    repository = env.project("repo-correction", common="repo-common", namespace="team")
    created = _record_repository_memory(
        env,
        repository,
        key="correction-rule",
        value="original",
        record_fields={"status": "confirmed"},
    )
    _assert_repository_memory_route_retired(created)

    _assert_repository_memory_route_retired(
        _record_repository_memory(
            env, repository, key="corrected-rule", value="corrected",
            record_fields={"status": "confirmed"},
        )
    )


def test_client_cannot_override_repository_scope_for_memory_find(
    coordination_bridge,
):
    env = coordination_bridge
    victim = env.project("victim-repo", common="repo-common", namespace="private")
    attacker = env.project("attacker-repo", common="repo-common", namespace="public")
    assert _coordination_id(victim) != _coordination_id(attacker)
    created = _record_repository_memory(
        env, victim, key="private-rule", value="secret"
    )
    _assert_repository_memory_route_retired(created)

    result = env.coord(
        attacker,
        "memory_find",
        scope="repository",
        key="private-rule",
        repository_id=_coordination_id(victim),
        coordination_id_override=_coordination_id(victim),
    )
    assert result["success"] is False, result
    assert result["status_code"] == 400
    assert result.get("records", []) == []
    assert "coordination_id" in result["error"]
    assert env.requests == []


def test_client_session_memory_requests_leave_repository_identity_to_server(
    monkeypatch,
):
    client = HubClient.__new__(HubClient)
    captured: dict[str, object] = {}

    def capture_post(path: str, payload: dict) -> dict:
        captured.update(path=path, payload=payload)
        return {"success": True}

    monkeypatch.setattr(client, "post", capture_post)
    request = {
        "root": "C:/repo", "scope": "session", "session_id": "session-a",
        "key": "identity-rule", "value": "must use server identity",
    }
    rejected = client.coord(
        "memory_record", repository_id="forged-repository", coordination_id="forged-coordination",
        **request,
    )
    assert rejected["success"] is False
    assert rejected["status_code"] == 400
    assert captured == {}

    result = client.coord("memory_record", **request)
    assert result["success"] is True, result
    assert captured["path"] == "/api/agent-state/memory"
    payload = captured["payload"]
    assert isinstance(payload, dict)
    assert payload["root"] == "C:/repo"
    assert payload["scope"] == "session"
    assert payload["session_id"] == "session-a"
    assert {"repository_id", "coordination_id", "scope_id"}.isdisjoint(payload)
    assert payload["key"] == "identity-rule"
    assert payload["value"] == "must use server identity"
    assert "record" not in payload


def test_client_rejects_retired_tenant_field_before_memory_transport(monkeypatch):
    client = HubClient.__new__(HubClient)
    transported = []
    monkeypatch.setattr(client, "post", lambda *args, **kwargs: transported.append((args, kwargs)))

    result = HubClient.coord(
        client,
        "memory_record",
        root="C:/repo",
        scope="repository",
        record={"kind": "finding", "key": "x", "value": "y", "tenant": None},
    )

    assert result["success"] is False
    assert transported == []

def test_client_memory_record_rejects_repository_scope_before_transport(
    monkeypatch,
):
    client = HubClient.__new__(HubClient)
    captured: dict[str, object] = {}

    def capture_post(path: str, payload: dict) -> dict:
        captured.update(path=path, payload=payload)
        return {"success": True}

    monkeypatch.setattr(client, "post", capture_post)
    result = HubClient.coord(
        client,
        "memory_record",
        root="C:/repo",
        scope="repository",
        key="nested-identity-rule",
        value="must use server identity",
    )

    _assert_repository_memory_route_retired(result)
    assert captured == {}
