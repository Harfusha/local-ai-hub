"""Exercise pause ownership through HTTP registration and recovery."""

from contextlib import closing
import json
from types import SimpleNamespace
from urllib import request

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools
from tests.test_http_route_operation_acceptance import running_http_hub


def test_http_registration_and_battery_recovery_preserve_project_pause(running_http_hub, tmp_path, monkeypatch):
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

    def post(action, root=None):
        payload = {'action': action, **({'root': str(root)} if root else {})}
        req = request.Request(base_url + '/api/preprocess', data=json.dumps(payload).encode(),
                              headers={'Content-Type': 'application/json'}, method='POST')
        with request.urlopen(req, timeout=15) as response:
            result = json.load(response)
        assert result['success'], result
        return result

    try:
        for root in roots:
            post('register', root)
        post('pause', roots[0])
        post('register', roots[0])
        pre.pause(source='battery')
        pre.resume(source='battery')
        status = post('status')
        projects = {p['root']: p for p in status['projects']}
        assert projects[str(roots[0])]['paused'] is True
        assert projects[str(roots[1])]['paused'] is False
        post('resume', roots[0])
        with closing(pre._connect()) as con:
            assert con.execute('SELECT paused FROM projects WHERE root=?', (str(roots[0]),)).fetchone()[0] == 0
    finally:
        pre.close()
