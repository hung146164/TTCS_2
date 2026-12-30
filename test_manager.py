"""Manager account cache and post-login readiness without Docker/provider calls."""
import importlib.util
import json
from pathlib import Path
from unittest.mock import MagicMock

import docker
import httpx
import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def manager(tmp_path, monkeypatch):
    monkeypatch.setenv('MANAGER_DATA', str(tmp_path))
    daemon = MagicMock()
    monkeypatch.setattr(docker, 'from_env', lambda: daemon)
    spec = importlib.util.spec_from_file_location('manager_test_app', Path(__file__).parent / 'manager/app.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    wid = 'a' * 32
    obj = daemon.containers.get.return_value
    obj.labels = {module.LABEL: wid}
    obj.name = 'test-worker'
    obj.status = 'running'
    daemon.volumes.get.return_value.attrs = {'Labels': {module.LABEL: wid}}
    with module.db() as c:
        c.execute('INSERT INTO workers VALUES (?,?,?,?,?,?,?,?)',
                  (wid, 'Test worker', 'codex', 'container-id', 'volume-name', 'untested', 'Not probed', None))
    return TestClient(module.app), module, daemon, wid


def test_quota_is_cached_and_does_not_mark_model_usable(manager, monkeypatch):
    client, module, _, wid = manager
    payload = {'provider': 'codex', 'authenticated': True, 'auth_method': 'chatgpt', 'checked_at': 123,
               'quota': {'status': 'ok', 'source': 'Codex app-server', 'limits': [
                   {'name': 'Primary', 'used_percent': 12.5, 'window_minutes': 300, 'resets_at': 1234}]}}
    calls = []
    async def get(self, url):
        calls.append(url)
        return httpx.Response(200, json=payload, request=httpx.Request('GET', url))
    monkeypatch.setattr(httpx.AsyncClient, 'get', get)
    assert client.post(f'/api/workers/{wid}/quota').json() == payload
    row = client.get('/api/workers').json()[0]
    assert row['account'] == payload
    assert row['status'] == 'untested'
    client.get('/api/workers')
    assert calls == ['http://test-worker:8090/account']
    with module.db() as c:
        stored = json.loads(c.execute('SELECT payload FROM worker_accounts').fetchone()[0])
    assert stored == payload


def test_unavailable_account_endpoint_preserves_previous_snapshot(manager, monkeypatch):
    client, module, _, wid = manager
    old = {'authenticated': True, 'quota': {'status': 'unavailable', 'limits': []}}
    with module.db() as c:
        c.execute('INSERT INTO worker_accounts VALUES (?,?,?)', (wid, json.dumps(old), 100))
    async def get(self, url):
        return httpx.Response(404, request=httpx.Request('GET', url))
    monkeypatch.setattr(httpx.AsyncClient, 'get', get)
    assert client.post(f'/api/workers/{wid}/quota').status_code == 503
    assert client.get('/api/workers').json()[0]['account'] == old


def test_finish_login_waits_for_health_before_ready(manager, monkeypatch):
    client, _, daemon, wid = manager
    calls = []
    async def get(self, url):
        calls.append(url)
        return httpx.Response(200, json={'ready': True}, request=httpx.Request('GET', url))
    monkeypatch.setattr(httpx.AsyncClient, 'get', get)
    assert client.delete(f'/api/workers/{wid}/terminal').json() == {'ok': True, 'ready': True}
    daemon.containers.get.return_value.restart.assert_called_once_with(timeout=3)
    assert calls == ['http://test-worker:8090/health']


def test_worker_deletion_removes_quota_cache(manager):
    client, module, daemon, wid = manager
    with module.db() as c:
        c.execute('INSERT INTO worker_accounts VALUES (?,?,?)', (wid, '{}', 100))
    assert client.request('DELETE', f'/api/workers/{wid}', json={'confirmation': 'Test worker'}).status_code == 200
    with module.db() as c:
        assert c.execute('SELECT COUNT(*) FROM worker_accounts').fetchone()[0] == 0
    daemon.containers.get.return_value.remove.assert_called_once_with(force=True)
    daemon.volumes.get.return_value.remove.assert_called_once()


@pytest.mark.parametrize('url,expected', [
    ('https://accounts.google.com/o/oauth2/auth?state=example&code_challenge=wrapped', True),
    ('https://antigravity.google/oauth-callback?state=example', True),
    ('https://accounts.google.com.evil.example/auth?state=example', False),
    ('https://user:password@accounts.google.com/auth', False),
])
def test_terminal_keeps_complete_trusted_osc8_auth_url(manager, url, expected):
    client, module, _, wid = manager
    module.sessions[wid] = {'active': True, 'output': '\x1b]8;id=test;'+url+'\x07visible URL wraps\nacross lines\x1b]8;;\x07'}
    response = client.get(f'/api/workers/{wid}/terminal').json()
    assert response['auth_url'] == (url if expected else None)
    assert '\x1b' not in response['output']
    assert 'visible URL wraps' in response['output']


def test_login_socket_allows_browser_auth_longer_than_http_timeout(manager):
    client, _, daemon, wid = manager
    daemon.api.exec_create.return_value = {'Id': 'auth-execution'}
    stream = daemon.api.exec_start.return_value
    stream.read.return_value = b''
    assert client.post(f'/api/workers/{wid}/login').status_code == 200
    stream._sock.settimeout.assert_called_once_with(900)
    args, size = daemon.api.exec_resize.call_args
    assert args == ('auth-execution',)
    assert size['height'] >= 40 and size['width'] >= 80


def test_quota_does_not_open_parallel_auth_during_login(manager):
    client, module, _, wid = manager
    module.sessions[wid] = {'active': True, 'output': ''}
    assert client.post(f'/api/workers/{wid}/quota').status_code == 409


def test_close_login_unblocks_reader(manager):
    import socket
    _, module, _, wid = manager
    stream = MagicMock()
    module.sessions[wid] = {'socket':stream, 'active':True}
    module.close(wid)
    stream._sock.shutdown.assert_called_once_with(socket.SHUT_RDWR)
    stream.close.assert_called_once()
    assert wid not in module.sessions


def test_antigravity_usage_text_normalizes_into_structured_windows(manager):
    _, module, _, _ = manager
    raw = {
        'provider': 'antigravity',
        'authenticated': True,
        'auth_method': 'google-oauth',
        'checked_at': 123,
        'quota': {
            'status': 'unavailable',
            'source': 'Antigravity CLI /usage',
            'detail': (
                'Gemini Models Weekly Limit Remaining 100% 2026-12-01T19:03:49Z '
                'Gemini Models Five Hour Limit Remaining 82.5% 2026-11-25T00:03:49Z '
                'Claude and GPT models Weekly Limit Remaining 90% 2026-12-01T19:03:49Z '
                'Claude and GPT models Five Hour Limit Remaining 40% 2026-11-25T00:03:49Z'
            ),
            'limits': [],
        },
    }
    normalized = module.normalize_account(raw)
    assert normalized['quota']['status'] == 'ok'
    limits = normalized['quota']['limits']
    assert len(limits) == 4
    by_key = {(l['group'], l['window_label']): l for l in limits}
    assert by_key[('Gemini Models', '5 giờ')]['remaining_percent'] == 82.5
    assert by_key[('Gemini Models', '5 giờ')]['used_percent'] == 17.5
    assert by_key[('Gemini Models', '5 giờ')]['window_minutes'] == 300
    assert by_key[('Gemini Models', '7 ngày')]['window_minutes'] == 10080
    assert by_key[('Claude and GPT models', '5 giờ')]['remaining_percent'] == 40.0
    assert by_key[('Claude and GPT models', '7 ngày')]['remaining_percent'] == 90.0


def test_antigravity_unrecognized_usage_stays_unavailable(manager):
    _, module, _, _ = manager
    raw = {
        'provider': 'antigravity',
        'authenticated': True,
        'quota': {'status': 'unavailable', 'source': 'Antigravity CLI /usage', 'detail': 'No quota info yet', 'limits': []},
    }
    normalized = module.normalize_account(raw)
    assert normalized['quota']['status'] == 'unavailable'
    assert normalized['quota']['limits'] == []


def test_models_catalog_select_probe_and_delete(manager, monkeypatch):
    client, module, _, wid = manager
    catalog = {'models': [{'id': 'gpt-6.2-sol', 'name': 'GPT-6.2-Sol', 'is_default': True},
                          {'id': 'gpt-6.2-astra', 'name': 'GPT-6.2-Astra', 'is_default': False}],
               'source': 'Codex app-server model/list'}
    async def fake_get(self, url):
        assert url == 'http://test-worker:8090/models'
        return httpx.Response(200, json=catalog, request=httpx.Request('GET', url))
    monkeypatch.setattr(httpx.AsyncClient, 'get', fake_get)

    # Reject selecting before catalog is fetched
    assert client.put(f'/api/workers/{wid}/model', json={'model': 'gpt-6.2-astra'}).status_code == 409

    # Fetch catalog
    res = client.get(f'/api/workers/{wid}/models')
    assert res.status_code == 200
    assert res.json()['selected_model'] == ''
    assert len(res.json()['models']) == 2

    # Reject unknown model
    assert client.put(f'/api/workers/{wid}/model', json={'model': 'nonexistent-model'}).status_code == 422

    # Mark worker ok first, then switch model -> resets to untested without probing
    with module.db() as c:
        c.execute("UPDATE workers SET status='ok', detail='ok', checked=100 WHERE id=?", (wid,))
    saved = client.put(f'/api/workers/{wid}/model', json={'model': 'gpt-6.2-astra'})
    assert saved.status_code == 200
    assert saved.json()['selected_model'] == 'gpt-6.2-astra'
    row = client.get('/api/workers').json()[0]
    assert row['selected_model'] == 'gpt-6.2-astra'
    assert row['status'] == 'untested'

    # Probe sends selected model to worker
    probed = []
    async def fake_post(self, url, **kwargs):
        probed.append((url, kwargs.get('json')))
        return httpx.Response(200, json={'status': 'ok', 'detail': 'Worker OK'}, request=httpx.Request('POST', url))
    monkeypatch.setattr(httpx.AsyncClient, 'post', fake_post)
    assert client.post(f'/api/workers/{wid}/probe').json()['status'] == 'ok'
    assert probed == [('http://test-worker:8090/probe', {'model': 'gpt-6.2-astra'})]

    # Resetting back to CLI default ('') works without error
    assert client.put(f'/api/workers/{wid}/model', json={'model': ''}).status_code == 200
    assert client.get('/api/workers').json()[0]['selected_model'] == ''

    # Deleting worker cleans up worker_models
    assert client.request('DELETE', f'/api/workers/{wid}', json={'confirmation': 'Test worker'}).status_code == 200
    with module.db() as c:
        assert c.execute('SELECT COUNT(*) FROM worker_models').fetchone()[0] == 0


def test_models_blocked_during_active_login(manager):
    client, module, _, wid = manager
    module.sessions[wid] = {'active': True, 'output': ''}
    assert client.get(f'/api/workers/{wid}/models').status_code == 409


def test_claude_template_and_osc8_oauth_url_extraction(manager):
    client, module, _, wid = manager
    assert module.TEMPLATES['claude'] == ('ai-orchestrator-claude:latest', '/home/node', ['claude', 'auth', 'login'])
    url = 'https://claude.ai/oauth/authorize?code=test_token_123'
    module.sessions[wid] = {'active': True, 'output': f'\x1b]8;;{url}\x07{url}\x1b]8;;\x07\r\nPaste code here if prompted > '}
    resp = client.get(f'/api/workers/{wid}/terminal').json()
    assert resp['auth_url'] == url
    assert 'Paste code here if prompted' in resp['output']


def test_create_worker_omits_docker_init_for_snap_docker_compat(manager):
    """Snap Docker raises `exec /sbin/docker-init: operation not permitted` when init=True with cap_drop ALL."""
    client, _, daemon, _ = manager
    created = MagicMock()
    created.id = 'new-container-id'
    created.name = 'ai-worker-new'
    created.status = 'running'
    daemon.containers.create.return_value = created
    daemon.containers.get.return_value = created
    resp = client.post('/api/workers', json={'name': 'SnapWorker', 'provider': 'antigravity'})
    assert resp.status_code == 201
    _, kwargs = daemon.containers.create.call_args
    assert 'init' not in kwargs
    assert kwargs['cap_drop'] == ['ALL']
    assert kwargs['security_opt'] == ['no-new-privileges:true']
