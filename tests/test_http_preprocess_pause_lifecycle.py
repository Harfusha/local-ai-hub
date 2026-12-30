"""Exercise pause ownership through HTTP registration and recovery."""

from contextlib import closing
import json
from types import SimpleNamespace
from urllib import request
from urllib.error import HTTPError
from urllib.parse import urlsplit
import time

import pytest

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools
from tests.test_http_route_operation_acceptance import running_http_hub


def test_all_projects_keeps_unavailable_and_paused_roots_over_http_mcp(running_http_hub, tmp_path, monkeypatch):
    from local_ai_hub import client as client_module, mcp_server

    base_url, app = running_http_hub
    roots = [tmp_path / 'first', tmp_path / 'second']
    for root in roots:
        root.mkdir()
    config = {'server': {'state_dir': str(tmp_path / 'pre-state')},
              'preprocessing': {'enabled': False, 'fs_watcher_enabled': False, 'require_project_markers': False,
                                'reject_temp_projects': False}}
    pre = ProjectPreprocessor(config, None, SimpleNamespace(workspace_id=str),
                              SimpleNamespace(background_allowed=lambda: False), None, RepositoryTools(config))
    pre.enabled = True
    monkeypatch.setattr(app, 'preprocessor', pre)
    monkeypatch.setattr(app.services, 'preprocessor', pre)
    monkeypatch.setattr(client_module, 'load_config', lambda *a, **k: {'server': {'port': urlsplit(base_url).port}})
    client = client_module.HubClient(auto_start=False)
    monkeypatch.setattr(client, 'post', lambda *a, **k: {'success': True})
    monkeypatch.setattr(mcp_server, 'CLIENT', client)
    try:
        for root in roots:
            assert pre.register(str(root))['success']
        assert pre.pause(str(roots[1]))['success']
        roots[0].rmdir()
        roots[0].write_text('temporarily unavailable', encoding='utf-8')
        assert pre._cleanup_missing_projects_before_interval(time.time())
        first = mcp_server.local_ai_repo(action='preprocess_status', mode='all_projects', limit=1)
        assert first.get('total_projects') == 2, first
        second = mcp_server.local_ai_repo(action='preprocess_status', mode='all_projects', limit=1,
                                         offset=1, expected_revision=first['inventory_revision'])
        assert second.get('success') is True, second
        projects = {p['root']: p for p in first['projects'] + second['projects']}
        assert projects[str(roots[0])]['status'] == 'missing'
        assert pre._project_row(str(roots[0]))['status'] == 'waiting'
        assert projects[str(roots[1])]['paused'] is True
        assert second['next_offset'] is None
        roots[0].unlink()
        roots[0].mkdir()
        (roots[0] / 'restored.py').write_text('value = 1\n', encoding='utf-8')
        assert pre.request_project_inventory(str(roots[0]))
        restored = pre._project_row(str(roots[0]))
        assert restored['status'] == 'queued'
        assert restored['inventory_request_generation'] > restored['inventory_completed_generation']
        page = mcp_server.local_ai_repo(action='preprocess_status', mode='all_projects', limit=2)
        assert page['inventory_revision'] == first['inventory_revision']
        by_root = {p['root']: p for p in page['projects']}
        assert by_root[str(roots[0])]['status'] != 'missing'
        assert by_root[str(roots[1])]['paused'] is True
        roots[1].rmdir()
        pre._invalidate_status_cache()  # No filesystem watcher in this fixture.
        missing_page = mcp_server.local_ai_repo(action='preprocess_status', mode='all_projects', limit=2)
        missing = {p['root']: p for p in missing_page['projects']}[str(roots[1])]
        assert missing['status'] == 'missing'
        assert missing['paused'] is True
        assert missing['waiting'] is False
    finally:
        client.close()
        pre.close()


def test_http_registration_and_battery_recovery_preserve_project_pause(running_http_hub, tmp_path, monkeypatch):
    from local_ai_hub import client as client_module, mcp_server

    base_url, app = running_http_hub
    roots = [tmp_path / 'first', tmp_path / 'second']
    for root in roots:
        root.mkdir()
        (root / 'main.py').write_text('value = 1\n', encoding='utf-8')
    config = {'server': {'state_dir': str(tmp_path / 'pre-state')},
              'preprocessing': {'enabled': False, 'fs_watcher_enabled': False,
                                'require_project_markers': False}}
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False)
    pre = ProjectPreprocessor(config, None, SimpleNamespace(workspace_id=str), scheduler, None, RepositoryTools(config))
    pre.enabled = True  # No workers or inference in this HTTP fixture.
    monkeypatch.setattr(app.services, 'preprocessor', pre)
    monkeypatch.setattr(client_module, 'load_config', lambda *a, **k: {'server': {'port': urlsplit(base_url).port}})
    client = client_module.HubClient(auto_start=False)
    monkeypatch.setattr(mcp_server, 'CLIENT', client)

    def post(action, root=None, *, success=True):
        payload = {'action': action, **({'root': str(root)} if root else {})}
        req = request.Request(base_url + '/api/preprocess', data=json.dumps(payload).encode(),
                              headers={'Content-Type': 'application/json'}, method='POST')
        try:
            response = request.urlopen(req, timeout=15)
        except HTTPError as exc:
            if success:
                raise
            response = exc
        with response:
            result = json.load(response)
        assert result['success'] is success, result
        return result

    try:
        for action in ('pause', 'resume', 'cancel', 'unregister'):
            rejected = post(action, '.', success=False)
            assert rejected['error_code'] == 'project_root_required'
            assert rejected['operation_not_started'] is True
        for action in ('preprocess_pause', 'preprocess_resume'):
            rejected = mcp_server.local_ai_repo(action=action)
            assert rejected['success'] is False, rejected
        (tmp_path / 'unregistered').mkdir()
        for action in ('preprocess_pause', 'preprocess_resume', 'preprocess_cancel'):
            missing = mcp_server.local_ai_repo(action=action, root=str(tmp_path / 'unregistered'))
            assert missing['success'] is False, missing
            assert missing['error_code'] == 'project_not_registered', missing
        for root in roots:
            post('register', root)
        post('pause', roots[0])
        post('register', roots[0])
        with monkeypatch.context() as scoped:
            scoped.setattr(pre, '_rebalance_processing_slots',
                           lambda *args, **kwargs: pytest.fail('paused refresh must not rebalance'))
            post('refresh', roots[0])
        pre.pause(source='battery')
        pre.resume(source='battery')
        status = post('status')
        projects = {p['root']: p for p in status['projects']}
        assert projects[str(roots[0])]['paused'] is True
        assert projects[str(roots[1])]['paused'] is False
        with closing(pre._connect()) as con:
            row = con.execute('SELECT status,force_refresh,inventory_request_generation FROM projects WHERE root=?',
                              (str(roots[0]),)).fetchone()
            assert row['status'] == 'paused' and row['force_refresh'] == 1
            assert row['inventory_request_generation'] > 0
        post('resume', roots[0])
        with closing(pre._connect()) as con:
            assert con.execute('SELECT paused FROM projects WHERE root=?', (str(roots[0]),)).fetchone()[0] == 0
            generation = con.execute('SELECT inventory_request_generation FROM projects WHERE root=?',
                                     (str(roots[0]),)).fetchone()[0]
        cancelled_result = mcp_server.local_ai_repo(action='preprocess_cancel', root=str(roots[0]))
        assert cancelled_result['success'], cancelled_result
        with closing(pre._connect()) as con:
            cancelled = con.execute('SELECT paused,status,inventory_request_generation FROM projects WHERE root=?',
                                    (str(roots[0]),)).fetchone()
            assert tuple(cancelled) == (1, 'paused', generation)
            assert con.execute('SELECT paused FROM projects WHERE root=?', (str(roots[1]),)).fetchone()[0] == 0
        post('resume', roots[0])
        with closing(pre._connect()) as con:
            assert con.execute('SELECT paused FROM projects WHERE root=?', (str(roots[0]),)).fetchone()[0] == 0
    finally:
        client.close()
        pre.close()
