"""Exercise registered operation pages through the three public read surfaces."""
import asyncio
import json
import os
import subprocess
import threading
from contextlib import closing
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import urlopen

from local_ai_hub import http_server, mcp_server
from local_ai_hub.app import LocalAIApp
from local_ai_hub.client import HubClient
from tests.source_desktop_command import source_desktop_command


def test_registered_operation_pages_across_surfaces(tmp_path, monkeypatch):
    repo = Path(__file__).resolve().parents[1]
    roots = [tmp_path / 'a', tmp_path / 'b', tmp_path / 'unregistered']
    for root in roots:
        root.mkdir()
    server = http_server.LocalAIHTTPServer(('127.0.0.1', 0), http_server.Handler)
    config = tmp_path / 'isolated.toml'
    config.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n[server]\n'
        f'port = {server.server_address[1]}\nstate_dir = {json.dumps(str(tmp_path / "state"))}\n'
        'auto_start_ollama = false\n[ollama]\nenabled = false\n[smart_ollama]\nenabled = false\n'
        '[observability]\nenabled = false\n[background_gpu]\nenabled = false\n'
        '[preprocessing]\nenabled = false\n[agent_state]\nenabled = true\n'
        '[code_intelligence]\nenabled = false\nserena_enabled = false\npreprocess_serena = false\n'
        '[setup]\ninstall_optional_tools = false\ninstall_dir = ' + json.dumps(str(tmp_path / 'installation'))
        + '\n[prewarm]\nenabled = false\n[models]\nallow_hf_downloads = false\n'
        '[security]\nallowed_roots = ' + json.dumps([str(tmp_path)]) + '\n', encoding='utf-8')
    app = thread = client = None
    try:
        app = LocalAIApp(str(config))
        monkeypatch.setattr(http_server, 'APP', app)
        with closing(app.preprocessor._connect()) as con:
            for root in roots[:2]:
                con.execute("INSERT INTO projects(root,workspace,status,phase,registered_at,updated_at) "
                            "VALUES(?,?,'queued','inventory',1,1)", (str(root), str(root)))
            con.commit()
        app.async_jobs._init_db()
        app.swarm._init_db()
        with closing(app.async_jobs._connect()) as con:
            for i, root in enumerate(roots):
                con.execute('INSERT INTO async_jobs(job_id,action,request_hash,payload_json,state,created_at,updated_at,expires_at) '
                            'VALUES(?,?,?,?,?,?,?,?)', (f'job-{i}', 'reason', f'hash-{i}',
                            json.dumps({'root': str(root), 'private': 'PRIVATE-SECRET'}), 'done', i+1, i+1, 9999999999))
            con.commit()
        with closing(app.swarm._connect()) as con:
            for i, root in enumerate(roots):
                con.execute('INSERT INTO agent_swarms VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                            (f'swarm-{i}', 'PRIVATE-SECRET', '[]', '', 'fixture', str(root), 'completed', None, '[]', i+1, i+1, 1))
            con.commit()
        with closing(app.work_orchestrator._connect()) as con:
            for i, root in enumerate(roots):
                con.execute('INSERT INTO work_orders VALUES(?,?,?,?,?,?,0,?,?)',
                            (f'work-{i}', str(root), 'PRIVATE-SECRET', 'queued', '{}', '{}', i+1, i+1))
            con.commit()
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        client = HubClient(config_path=str(config), auto_start=False)
        monkeypatch.setattr(mcp_server, 'CLIENT', client)
        monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, 'record', lambda *a, **k: None)
        catalog_url = client.base_url + '/api/coord/plan-catalog'
        with urlopen(catalog_url + '?page_size=1', timeout=10) as response:
            first_catalog = json.load(response)
            assert response.status == 200 and first_catalog['success'], first_catalog
        assert first_catalog['projects'][0]['root'] == str(roots[0])
        assert first_catalog['next_root_offset'] == 1
        catalog_query = urlencode({'page_size': 1, 'root_offset': 1,
                                   'registry_revision': first_catalog['registry_revision']})
        with urlopen(catalog_url + '?' + catalog_query, timeout=10) as response:
            second_catalog = json.load(response)
            assert response.status == 200 and second_catalog['success'], second_catalog
        assert second_catalog['projects'][0]['root'] == str(roots[1])
        assert second_catalog['next_root_offset'] is None
        for query, expected_status, code in (
            ('page_size=0', 400, 'invalid_catalog_pagination'),
            ('root_offset=1&registry_revision=' + '0' * 64, 409, 'catalog_changed'),
        ):
            try:
                response = urlopen(catalog_url + '?' + query, timeout=10)
            except HTTPError as exc:
                response = exc
            with response:
                rejected_catalog = json.load(response)
                assert response.status == expected_status, rejected_catalog
                assert rejected_catalog['error_code'] == code, rejected_catalog
        for query in ('kind=unknown', 'kind=work_orders&limit=0', 'kind=work_orders&kind=swarms'):
            try:
                response = urlopen(client.base_url + '/api/operations/inventory?' + query, timeout=10)
            except HTTPError as exc:
                response = exc
            with response:
                rejected = json.load(response)
                assert response.status == 400
                assert rejected['error_code'] == 'invalid_operation_inventory_query'
                assert rejected['terminal'] is True and rejected['retryable'] is False
        for kind, field in [('async_jobs', 'job_id'), ('work_orders', 'work_id'), ('swarms', 'swarm_id')]:
            seen = []
            for offset in range(2):
                args = {'kind': kind, 'offset': offset, 'limit': 1}
                direct = client.get('/api/operations/inventory?' + urlencode(args), requires_heavy_work=False)
                bridge = subprocess.run(source_desktop_command(repo, '--bridge', '--config', str(config)),
                    input=json.dumps({'op': 'registered_operations', 'args': args}),
                    capture_output=True, text=True, encoding='utf-8', timeout=40,
                    env={**os.environ, 'LOCAL_AI_CONFIG': str(config)}, cwd=repo, check=True)
                payload = json.loads(bridge.stdout)
                assert payload['ok'], payload
                _, mcp = asyncio.run(mcp_server.mcp.call_tool('local_ai_coord',
                    {'action': 'operations_inventory', **args, 'max_response_tokens': 4096}))
                assert direct['items'] == payload['result']['items'] == mcp['items']
                assert direct['known_total'] == 2 and 'PRIVATE-SECRET' not in json.dumps(direct)
                assert direct['next_offset'] == (1 if offset == 0 else None)
                seen.extend(row['root'] for row in direct['items'])
                assert direct['items'][0][field]
            assert set(seen) == {str(root) for root in roots[:2]}
        # Pin a project partition for item pagination, then advance to the
        # next partition through the same HTTP, desktop and MCP surfaces.
        first = client.get('/api/operations/inventory?kind=work_orders', requires_heavy_work=False)
        registry = first['scope']['registry_revision']
        for start, end in ((0, 1), (1, 2)):
            args = {'kind': 'work_orders', 'offset': 0, 'limit': 1, 'scope_offset': start,
                    'scope_end': end, 'registry_revision': registry}
            direct = client.get('/api/operations/inventory?' + urlencode(args), requires_heavy_work=False)
            args['scope_revision'] = direct['scope']['revision']
            bridge = subprocess.run(source_desktop_command(repo, '--bridge', '--config', str(config)),
                input=json.dumps({'op': 'registered_operations', 'args': args}),
                capture_output=True, text=True, encoding='utf-8', timeout=40,
                env={**os.environ, 'LOCAL_AI_CONFIG': str(config)}, cwd=repo, check=True)
            result = json.loads(bridge.stdout)
            assert result['ok'] and result['result']['items'] == direct['items']
            assert result['result']['scope']['offset'] == start
            mcp_args = {key: value for key, value in args.items() if key != 'scope_revision'}
            mcp_args['state_revision'] = args['scope_revision']
            _, mcp = asyncio.run(mcp_server.mcp.call_tool('local_ai_coord',
                {'action': 'operations_inventory', **mcp_args, 'max_response_tokens': 4096}))
            assert mcp['items'] == direct['items']
            assert [row['root'] for row in direct['items']] == [str(roots[start])]
        with closing(app.work_orchestrator._connect()) as con:
            con.execute('INSERT INTO work_orders VALUES(?,?,?,?,?,?,0,?,?)',
                        ('pending-finalization', str(roots[0]), 'PRIVATE-SECRET', 'complete', '{}',
                         json.dumps({'task_barrier_status': 'pending_finalization'}), 3, 3))
            con.commit()
        direct = client.get('/api/operations/inventory?kind=work_orders&state=finalizing',
                            requires_heavy_work=False)
        _, mcp = asyncio.run(mcp_server.mcp.call_tool('local_ai_coord', {
            'action': 'operations_inventory', 'kind': 'work_orders',
            'inventory_filters': {'state': 'finalizing'}, 'max_response_tokens': 4096,
        }))
        assert direct['items'] == mcp['items']
        assert direct['items'][0]['work_id'] == 'pending-finalization'
        assert direct['items'][0]['state'] == 'finalizing'
    finally:
        if client is not None:
            client.close()
        if thread is not None:
            server.shutdown()
            thread.join(timeout=3)
        server.server_close()
        if app is not None:
            app.close()
