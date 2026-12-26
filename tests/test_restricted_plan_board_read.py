from types import SimpleNamespace
import json
from pathlib import Path
from urllib import request
from urllib.error import HTTPError

import pytest

from local_ai_hub import http_server, mcp_server
from local_ai_hub.client import HubClient
from local_ai_hub.operational_mode import OperationalModeSnapshot, scoped_plan_board_read
from local_ai_hub.repo_plan.workspace import RepoPlanWorkspace
from local_ai_hub.repo_plan.schema_validation import RepoPlanNotFoundError
from local_ai_hub.service_coordination import ServiceCoordinationMixin
from tests.test_http_route_operation_acceptance import running_http_hub


@pytest.mark.parametrize('mode', ['gaming', 'preprocessing'])
def test_scoped_plan_board_read_allowed_without_enabling_mutations(monkeypatch, mode):
    payload = {'root': 'C:/repo', 'plan_id': 'plan_example', 'query': 'task_example', 'limit': 1}
    snapshot = OperationalModeSnapshot(mode, 1, None)
    monkeypatch.setattr(http_server, 'load_operational_mode', lambda _: snapshot)
    monkeypatch.setattr(http_server, 'APP', SimpleNamespace(config={'server': {'state_dir': 'state'}}))
    assert scoped_plan_board_read(payload)
    assert mcp_server._classify_mcp_operation('local_ai_coord', {'action': 'plan_board_view', **payload}) == ('plan_board_view', False)
    assert http_server._http_mode_gate_error('POST', '/api/coord/plan_board_view', payload) is None
    assert scoped_plan_board_read({**payload, 'query': ''})
    assert http_server._http_mode_gate_error('POST', '/api/coord/plan_board_view', {**payload, 'query': ''}) is None
    for invalid in ({**payload, 'query': 'free text'}, {**payload, 'plan_id': ''}, {**payload, 'limit': True},
                    {**payload, 'worktree_id': 'other'}):
        assert not scoped_plan_board_read(invalid)
        assert http_server._http_mode_gate_error('POST', '/api/coord/plan_board_view', invalid) is not None
    assert mcp_server._classify_mcp_operation('local_ai_coord', {'action': 'plan_task_edit', **payload})[1]
    assert http_server._http_mode_gate_error('POST', '/api/coord/plan_task_edit', payload) is not None


def test_client_preserves_scoped_read_classification(monkeypatch, tmp_path):
    client = HubClient(auto_start=False)
    calls = []
    monkeypatch.setattr(client, 'request', lambda *args, **kwargs: calls.append((args, kwargs)) or {'success': True})
    try:
        assert client.coord(action='plan_board_view', root=str(tmp_path), plan_id='plan_example', query='task_example', limit=1)['success']
        assert calls[0][1]['requires_heavy_work'] is False
        assert calls[0][1]['operational_action'] == 'plan_board_view'
    finally:
        client.close()


def test_http_scoped_board_read_in_gaming_mode(running_http_hub, tmp_path, monkeypatch):
    base_url, _ = running_http_hub
    root = tmp_path / 'repo'
    root.mkdir()
    workspace = RepoPlanWorkspace(root)
    workspace.create_plan('plan_example', 'Example', tasks={'task_example': {'title': 'Example task'}})
    snapshot = OperationalModeSnapshot('gaming', 1, None)
    monkeypatch.setattr(http_server, 'load_operational_mode', lambda _: snapshot)

    def post(path, payload):
        req = request.Request(base_url + path, data=json.dumps(payload).encode(),
                              headers={'Content-Type': 'application/json'}, method='POST')
        try:
            response = request.urlopen(req, timeout=15)
        except HTTPError as exc:
            response = exc
        with response:
            return response.status, json.load(response)

    payload = {'root': str(root), 'plan_id': 'plan_example', 'query': 'task_example', 'limit': 1}
    status, board = post('/api/coord/plan_board_view', payload)
    assert status == 200 and board['columns']['planned'][0]['task_id'] == 'task_example'
    status, board = post('/api/coord/plan_board_view', {**payload, 'query': ''})
    assert status == 200 and board['columns']['planned'][0]['plan_id'] == 'plan_example'
    from local_ai_hub import operational_mode
    monkeypatch.setattr(operational_mode, 'load_operational_mode', lambda *args, **kwargs: snapshot)
    status, preview = post('/api/coord/plan_validate', {
        'root': str(root), 'plan_id': 'plan_example', 'include': ['execution'],
        'task_offset': 0, 'task_limit': 64,
    })
    assert status == 200 and preview['valid'] is True, preview
    assert preview['execution']['status'] == 'snapshot', preview['execution']
    workspace.create_plan('plan_unbound', 'Unbound', tasks={
        f'task_{i}': {'title': f'Task {i}'} for i in range(40)
    })
    status, large = post('/api/coord/plan_validate', {
        'root': str(root), 'plan_id': 'plan_unbound', 'include': ['execution'],
        'task_offset': 0, 'task_limit': 16,
    })
    assert status == 200 and large['execution']['status'] == 'snapshot'
    assert large['execution']['counts']['unbound'] == 40
    assert large['execution']['task_page']['next_offset'] == 16
    status, _ = post('/api/coord/plan_validate', {'root': str(root), 'plan_id': 'plan_example'})
    assert status != 200
    status, _ = post('/api/coord/plan_task_edit', payload)
    assert status != 200


def test_restricted_missing_plan_does_not_scan_other_plans(tmp_path, monkeypatch):
    from local_ai_hub import operational_mode

    workspace = RepoPlanWorkspace(tmp_path)
    service = ServiceCoordinationMixin()
    service.config = {'server': {'state_dir': str(tmp_path)}}
    service._plan_workspace = lambda *_args: workspace
    monkeypatch.setattr(operational_mode, 'load_operational_mode',
                        lambda _: OperationalModeSnapshot('gaming', 1, None))
    monkeypatch.setattr(Path, 'glob', lambda *_args: pytest.fail('unexpected plan directory scan'))
    with pytest.raises(RepoPlanNotFoundError):
        service.plan_board_view(root=str(tmp_path), plan_id='plan_missing', query='task_example', limit=1)


def test_catalog_alternate_plan_opens_in_restricted_board_without_scan(tmp_path, monkeypatch):
    import time
    from local_ai_hub import operational_mode, registered_plan_catalog

    workspace = RepoPlanWorkspace(tmp_path)
    workspace.create_plan('plan_alternate', 'Example', tasks={'task_example': {'title': 'Example task'}})
    canonical = workspace.plans_dir / 'plan_alternate.plan.json'
    canonical.rename(workspace.plans_dir / 'legacy_name.plan.json')
    row, _ = registered_plan_catalog._root_catalog(str(tmp_path), deadline=time.monotonic() + 10, limit=10)
    assert [p['id'] for p in row['plans']] == ['plan_alternate']
    service = ServiceCoordinationMixin()
    service.config = {'server': {'state_dir': str(tmp_path)}}
    service._plan_workspace = lambda *_args: workspace
    monkeypatch.setattr(operational_mode, 'load_operational_mode',
                        lambda _: OperationalModeSnapshot('gaming', 1, None))
    monkeypatch.setattr(Path, 'glob', lambda *_args: pytest.fail('unexpected plan directory scan'))
    board = service.plan_board_view(root=str(tmp_path), plan_id='plan_alternate', query='', limit=100)
    assert board['columns']['planned'][0]['task_id'] == 'task_example'


def test_restricted_alternate_plan_resolves_without_prior_catalog(tmp_path, monkeypatch):
    from local_ai_hub import plan_catalog_hints
    from local_ai_hub.repo_plan.schema_validation import RepoPlanValidationError

    workspace = RepoPlanWorkspace(tmp_path)
    workspace.create_plan('plan_alternate', 'Example', tasks={})
    canonical = workspace.plans_dir / 'plan_alternate.plan.json'
    legacy = workspace.plans_dir / 'legacy_name.plan.json'
    canonical.rename(legacy)
    monkeypatch.setattr(plan_catalog_hints, 'plan_filename_hint', lambda *_: None)
    assert workspace.get_plan('plan_alternate', canonical_only=True)['plan']['id'] == 'plan_alternate'

    duplicate = workspace.plans_dir / 'duplicate.plan.json'
    duplicate.write_bytes(legacy.read_bytes())
    with pytest.raises(RepoPlanValidationError, match='Duplicate plan identity'):
        workspace.get_plan('plan_alternate', canonical_only=True)


def test_restricted_plan_lookup_reports_incomplete_budget(tmp_path, monkeypatch):
    from local_ai_hub import plan_catalog_hints, registered_plan_catalog
    from local_ai_hub.repo_plan.schema_validation import RepoPlanValidationError

    workspace = RepoPlanWorkspace(tmp_path)
    workspace.create_plan('plan_alternate', 'Example', tasks={})
    (workspace.plans_dir / 'plan_alternate.plan.json').rename(workspace.plans_dir / 'legacy.plan.json')
    monkeypatch.setattr(plan_catalog_hints, 'plan_filename_hint', lambda *_: None)
    monkeypatch.setattr(registered_plan_catalog, 'CATALOG_PLAN_READ_BUDGET', 0)
    with pytest.raises(RepoPlanValidationError, match='budget'):
        workspace.get_plan('plan_alternate', canonical_only=True)


def test_restricted_execution_verifies_bound_tasks_by_page(tmp_path, monkeypatch):
    from local_ai_hub import agent_tasks, plan_execution, verification_rules
    from local_ai_hub.repo_plan import agent_bridge

    root = str(tmp_path)
    specs = {f'task_{i:03}': {'work_status': 'done', 'acceptance_criteria': ['inspect']}
             for i in range(80)}
    specs['task_000']['depends_on'] = [{'plan_id': 'large', 'task_id': 'task_079'},
                                       {'plan_id': 'other', 'task_id': 'external'}]
    snapshot = {'plan': {'tasks': specs}, 'file_revision': 'plan-rev', 'rel_path': 'plan.json'}
    external = {'plan': {'tasks': {'external': {'work_status': 'done', 'acceptance_criteria': ['inspect']}}},
                'file_revision': 'external-rev', 'rel_path': 'plan.json'}
    workspace = SimpleNamespace(repo_root=tmp_path, get_plan=lambda key, **_: snapshot if key == 'large' else external)
    bindings = [SimpleNamespace(plan_task_id=key, task_id=key, bound_at=1, plan_rel_path='plan.json',
                                session_id='session', contract_revision=1) for key in specs]
    task = SimpleNamespace(contract=SimpleNamespace(acceptance_criteria=('inspect',), slo_profile={}),
                           context=SimpleNamespace(session_id='session'), checkpoint=SimpleNamespace(state_data={}),
                           status=SimpleNamespace(value='completed'))
    calls = []
    external_binding = SimpleNamespace(plan_task_id='external', task_id='external', bound_at=1,
                                       plan_rel_path='plan.json', session_id='session', contract_revision=1)
    monkeypatch.setattr(agent_bridge, 'TaskBindingManager', lambda *_: SimpleNamespace(
        bindings_for_plan=lambda key: bindings if key == 'large' else [external_binding]))
    monkeypatch.setattr(agent_tasks, '_task_scope_root', lambda _: root)
    monkeypatch.setattr(verification_rules, 'evaluate_project_completion',
                        lambda _v, key, **_: calls.append(key) or SimpleNamespace(complete=True, execution={}))
    store = SimpleNamespace(get=lambda _: task)
    verifier = SimpleNamespace(state_store=SimpleNamespace(db_path=tmp_path / 'state.sqlite'))
    tracker = SimpleNamespace(fingerprint=lambda *_, **__: {'fingerprint': 'repo-rev'})
    first = plan_execution.plan_execution_preview(workspace, 'large', store, verifier, tracker, restricted=True)
    assert len(calls) == 65 and first['verification_scope'] == 'page'
    assert first['complete'] is False and first['truncated'] is True
    assert first['actionability']['next_plan_task'] is None
    assert first['tasks'][0]['status'] == 'dependency_unverified'
    assert first['referenced_dependencies']['verified_tasks'] == 1
    assert first['task_page']['total'] == 80
    calls.clear()
    wide = plan_execution.plan_execution_preview(workspace, 'large', store, verifier, tracker,
                                                  restricted=True, task_limit=80)
    assert len(calls) == 65
    assert wide['status'] == 'snapshot' and wide['complete'] is False
    assert len(wide['tasks']) == 64
    assert wide['task_page'] == {'offset': 0, 'limit': 64, 'total': 80, 'next_offset': 64, 'has_more': True}
    calls.clear()
    last = plan_execution.plan_execution_preview(workspace, 'large', store, verifier, tracker,
                                                 restricted=True, task_offset=64)
    assert len(calls) == 16 and last['execution_snapshot_id'] == first['execution_snapshot_id']
    assert last['referenced_dependencies']['scanned_tasks'] == 0
    calls.clear()
    monkeypatch.setattr(plan_execution, 'RESTRICTED_EXTERNAL_TASKS', 0)
    limited = plan_execution.plan_execution_preview(workspace, 'large', store, verifier, tracker, restricted=True)
    assert len(calls) == 64
    assert limited['referenced_dependencies']['truncated'] is True
    assert limited['referenced_dependencies']['limits']['cross_plan_task_references'] == 0
    assert limited['referenced_dependencies']['limits']['cross_plan_attempts'] == 64
    assert limited['tasks'][0]['status'] == 'dependency_unverified'
    assert limited['complete'] is False
    monkeypatch.setattr(plan_execution, 'RESTRICTED_EXTERNAL_TASKS', 32)
    external_reads = []
    def changing_plan(key, **_):
        if key == 'large':
            return snapshot
        external_reads.append(key)
        return external if len(external_reads) == 1 else {**external, 'file_revision': 'changed'}
    workspace.get_plan = changing_plan
    changed = plan_execution.plan_execution_preview(workspace, 'large', store, verifier, tracker, restricted=True)
    assert changed['status'] == 'snapshot_changed' and changed['tasks'] == []
    assert changed['complete'] is False and changed['actionability']['next_plan_task'] is None


def test_restricted_execution_can_complete_when_entire_small_plan_and_dependencies_are_verified(tmp_path, monkeypatch):
    from local_ai_hub import agent_tasks, plan_execution, verification_rules
    from local_ai_hub.repo_plan import agent_bridge

    root = str(tmp_path)
    root_spec = {
        "work_status": "done", "acceptance_criteria": ["inspect"],
        "depends_on": [{"plan_id": "external", "task_id": "external-task"}],
    }
    external_spec = {"work_status": "done", "acceptance_criteria": ["inspect"]}
    snapshots = {
        "root": {"plan": {"tasks": {"root-task": root_spec}}, "file_revision": "root-rev", "rel_path": "root.json"},
        "external": {"plan": {"tasks": {"external-task": external_spec}},
                     "file_revision": "external-rev", "rel_path": "external.json"},
    }

    def binding(plan_task_id, task_id, rel_path):
        return SimpleNamespace(plan_task_id=plan_task_id, task_id=task_id, bound_at=1,
                               plan_rel_path=rel_path, session_id="session", contract_revision=1)

    bindings = {
        "root": [binding("root-task", "root-bound", "root.json")],
        "external": [binding("external-task", "external-bound", "external.json")],
    }

    def completed_task():
        return SimpleNamespace(
            contract=SimpleNamespace(acceptance_criteria=("inspect",), slo_profile={}),
            context=SimpleNamespace(session_id="session"),
            checkpoint=SimpleNamespace(state_data={}),
            status=SimpleNamespace(value="completed"),
        )

    tasks = {"root-bound": completed_task(), "external-bound": completed_task()}
    monkeypatch.setattr(agent_bridge, "TaskBindingManager", lambda *_: SimpleNamespace(
        bindings_for_plan=lambda plan_id: bindings[plan_id]))
    monkeypatch.setattr(agent_tasks, "_task_scope_root", lambda _: root)
    monkeypatch.setattr(verification_rules, "evaluate_project_completion", lambda *_args, **_kwargs:
                        SimpleNamespace(complete=True, execution={"coverage": {}, "dimensions": {}}))
    workspace = SimpleNamespace(repo_root=tmp_path, get_plan=lambda plan_id, **_kwargs: snapshots[plan_id])
    store = SimpleNamespace(get=tasks.get)
    verifier = SimpleNamespace(state_store=SimpleNamespace(db_path=tmp_path / "state.sqlite"))
    tracker = SimpleNamespace(fingerprint=lambda *_, **__: {"fingerprint": "repo-rev"})

    result = plan_execution.plan_execution_preview(workspace, "root", store, verifier, tracker, restricted=True)

    assert result["verification_scope"] == "page"
    assert result["complete"] is True
    assert result["truncated"] is False
    assert result["task_page"]["has_more"] is False
    assert result["referenced_dependencies"]["verified_tasks"] == 1
    assert result["actionability"]["next_plan_task"] is None
    assert result["actionability"]["ready_count"] == 0
    assert result["actionability"]["waiting_count"] == 0


def test_restricted_large_plan_exposes_actionability_for_verified_page_only(tmp_path, monkeypatch):
    from local_ai_hub import agent_tasks, plan_execution, verification_rules
    from local_ai_hub.repo_plan import agent_bridge

    root = str(tmp_path)
    root_tasks = {
        f"task_{index:03}": {"work_status": "todo", "acceptance_criteria": ["inspect"]}
        for index in range(80)
    }
    root_tasks["task_000"]["depends_on"] = [{"plan_id": "external", "task_id": "external-task"}]
    snapshots = {
        "large": {"plan": {"tasks": root_tasks}, "file_revision": "root-rev", "rel_path": "root.json"},
        "external": {"plan": {"tasks": {"external-task": {
            "work_status": "done", "acceptance_criteria": ["inspect"],
        }}}, "file_revision": "external-rev", "rel_path": "external.json"},
    }
    external_binding = SimpleNamespace(
        plan_task_id="external-task", task_id="external-bound", bound_at=1,
        plan_rel_path="external.json", session_id="session", contract_revision=1,
    )
    monkeypatch.setattr(agent_bridge, "TaskBindingManager", lambda *_: SimpleNamespace(
        bindings_for_plan=lambda plan_id: [] if plan_id == "large" else [external_binding]))
    monkeypatch.setattr(agent_tasks, "_task_scope_root", lambda _: root)
    monkeypatch.setattr(verification_rules, "evaluate_project_completion", lambda *_args, **_kwargs:
                        SimpleNamespace(complete=True, execution={"coverage": {}, "dimensions": {}}))
    completed_task = SimpleNamespace(
        contract=SimpleNamespace(acceptance_criteria=("inspect",), slo_profile={}),
        context=SimpleNamespace(session_id="session"), checkpoint=SimpleNamespace(state_data={}),
        status=SimpleNamespace(value="completed"),
    )
    workspace = SimpleNamespace(repo_root=tmp_path, get_plan=lambda key, **_kwargs: snapshots[key])
    store = SimpleNamespace(get=lambda task_id: completed_task if task_id == "external-bound" else None)
    verifier = SimpleNamespace(state_store=SimpleNamespace(db_path=tmp_path / "state.sqlite"))
    tracker = SimpleNamespace(fingerprint=lambda *_, **__: {"fingerprint": "repo-rev"})

    result = plan_execution.plan_execution_preview(
        workspace, "large", store, verifier, tracker, restricted=True, task_limit=1,
    )

    assert result["verification_scope"] == "page"
    assert result["complete"] is False
    assert result["tasks"][0]["plan_task_id"] == "task_000"
    assert result["actionability"]["ready_count"] == 1
    assert result["actionability"]["next_plan_task"]["plan_task_id"] == "task_000"


def test_unbound_restricted_preview_never_fingerprints_repository(tmp_path, monkeypatch):
    from local_ai_hub import plan_execution
    from local_ai_hub.repo_plan import agent_bridge

    workspace = RepoPlanWorkspace(tmp_path)
    workspace.create_plan('plan_unbound', 'Unbound', tasks={
        f'task_{i}': {'title': f'Task {i}'} for i in range(40)
    })
    monkeypatch.setattr(agent_bridge, 'TaskBindingManager',
                        lambda *_: SimpleNamespace(bindings_for_plan=lambda _: []))
    monkeypatch.setattr(plan_execution, '_revision',
                        lambda *_: pytest.fail('unbound preview must not fingerprint the repository'))
    result = plan_execution.plan_execution_preview(workspace, 'plan_unbound', object(), object(), object(),
                                                   restricted=True, task_limit=10)
    assert result['status'] == 'snapshot' and not result['complete']
    assert result['repository_revision'] == ''
    assert result['counts'] == {'unbound': 40}
    assert result['task_page']['next_offset'] == 10
