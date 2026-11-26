import asyncio
import sqlite3

import httpx
import pytest
from fastapi.testclient import TestClient

import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    with app.connect() as source, sqlite3.connect(tmp_path / 'workspace.db') as target:
        source.backup(target)
    monkeypatch.setattr(app, 'DATA', tmp_path)
    return TestClient(app.app)


def test_secret_is_encrypted_and_never_returned(client):
    r = client.post('/api/connections', json={'name': 'Test', 'provider': 'openai', 'model': 'test', 'api_key': 'secret-test-key'})
    assert r.status_code == 200
    assert 'secret-test-key' not in client.get('/api/state').text
    with app.connect() as db:
        secret = db.execute('SELECT secret FROM connections WHERE id=?', (r.json()['id'],)).fetchone()[0]
    assert secret != 'secret-test-key'
    assert app.vault.decrypt(secret.encode()) == b'secret-test-key'


def test_roles_persist_and_unlink_when_connection_removed(client):
    cid = client.post('/api/connections', json={'name': 'Local', 'provider': 'compatible', 'model': 'local', 'endpoint': 'http://localhost:11434/v1'}).json()['id']
    assert client.put('/api/roles/BA/' + cid).status_code == 200
    assert client.get('/api/state').json()['assignments']['BA'] == cid
    client.delete('/api/connections/' + cid)
    assert 'BA' not in client.get('/api/state').json()['assignments']


def test_provider_error_is_redacted_and_recorded(client, monkeypatch):
    cid = client.post('/api/connections', json={'name': 'Bad key', 'provider': 'openai', 'model': 'test', 'api_key': 'private-key'}).json()['id']
    async def fail(*args, **kwargs):
        raise ValueError('Invalid private-key')
    monkeypatch.setattr(httpx.AsyncClient, 'post', fail)
    r = client.post('/api/connections/' + cid + '/test').json()
    assert r['status'] == 'error'
    assert 'private-key' not in r['detail']
    assert '[REDACTED]' in r['detail']


def test_gemini_normalizes_litellm_prefix(client):
    cid = client.post('/api/connections', json={'name': 'Gemini', 'provider': 'gemini', 'model': 'gemini/gemini-test', 'api_key': 'test-key'}).json()['id']
    row = next(c for c in client.get('/api/state').json()['connections'] if c['id'] == cid)
    assert row['model'] == 'gemini-test'


def test_model_discovery_filters_and_paginates(client, monkeypatch):
    pages = []
    async def fake_get(self, url, **kwargs):
        pages.append(kwargs['params'].copy())
        if len(pages) == 1:
            return httpx.Response(200, json={'models': [{'name': 'models/embed', 'supportedGenerationMethods': ['embedContent']}], 'nextPageToken': 'next'})
        return httpx.Response(200, json={'models': [{'name': 'models/gemini-test', 'displayName': 'Test', 'supportedGenerationMethods': ['generateContent']}]})
    monkeypatch.setattr(httpx.AsyncClient, 'get', fake_get)
    response = client.post('/api/gemini/models', json={'api_key': 'test-key'})
    assert response.json() == {'models': [{'id': 'gemini-test', 'name': 'Test'}]}
    assert pages[1]['pageToken'] == 'next'


@pytest.mark.parametrize('provider', ['openai', 'anthropic', 'groq'])
def test_other_provider_model_discovery(client, monkeypatch, provider):
    async def fake_get(self, url, **kwargs):
        if provider in ('openai', 'groq'):
            assert kwargs['headers']['Authorization'] == 'Bearer test-key'
        else:
            assert kwargs['headers']['x-api-key'] == 'test-key'
        return httpx.Response(200, json={'data': [{'id': 'text-model', 'display_name': 'Text model'}], 'has_more': False})
    monkeypatch.setattr(httpx.AsyncClient, 'get', fake_get)
    r = client.post(f'/api/providers/{provider}/models', json={'api_key': 'test-key'})
    assert r.status_code == 200
    assert r.json()['models'][0]['id'] == 'text-model'


def test_cli_routes_to_worker(client, monkeypatch):
    monkeypatch.setenv('CODEX_WORKER_URL', 'http://codex:8090')
    async def fake_post(self, url, **kwargs):
        assert url == 'http://codex:8090/probe'
        assert kwargs['json'] == {'model': ''}
        return httpx.Response(200, json={'status': 'ok', 'detail': 'Worker OK'}, request=httpx.Request('POST', url))
    monkeypatch.setattr(httpx.AsyncClient, 'post', fake_post)
    cid = client.post('/api/connections', json={'name': 'Docker Codex', 'provider': 'codex'}).json()['id']
    assert client.post('/api/connections/' + cid + '/test').json()['status'] == 'ok'


def test_docker_mode_does_not_fallback_to_host_cli(client, monkeypatch):
    monkeypatch.setenv('CLI_WORKER_REQUIRED', '1')
    monkeypatch.delenv('CLAUDE_WORKER_URL', raising=False)
    cid = client.post('/api/connections', json={'name': 'Claude', 'provider': 'claude'}).json()['id']
    result = client.post('/api/connections/' + cid + '/test').json()
    assert result['status'] == 'error'
    assert 'worker' in result['detail']


def test_batch_role_save_blocks_dead_connection_and_syncs_workers(client, monkeypatch):
    import app as server_app

    # 1. Sync workers from mocked Worker Manager: 1 healthy running worker + 1 stopped worker
    wid_ok = 'a' * 32
    wid_dead = 'b' * 32

    class FakeResp:
        def __init__(self, payload):
            self._payload = payload
            self.status_code = 200
        def raise_for_status(self):
            return None
        def json(self):
            return self._payload

    class FakeHttp:
        def __init__(self, *a, **kw):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *a):
            return False
        async def get(self, url, **kw):
            return FakeResp([
                {'id': wid_ok, 'name': 'Worker OK', 'provider': 'antigravity', 'container_status': 'running', 'status': 'ok', 'selected_model': 'gemini-4-hydrogen-medium', 'detail': 'OK'},
                {'id': wid_dead, 'name': 'Worker Stopped', 'provider': 'antigravity', 'container_status': 'exited', 'status': 'ok', 'selected_model': 'gemini-4-hydrogen-medium', 'detail': 'Stopped'},
            ])

    monkeypatch.setattr(server_app.httpx, 'AsyncClient', FakeHttp)
    synced = client.post('/api/connections/sync-workers')
    assert synced.status_code == 200
    conns = {c['name']: c for c in synced.json()['connections']}
    assert conns['Worker OK']['status'] == 'ok'
    assert conns['Worker Stopped']['status'] == 'error'

    # 2. Batch PUT /api/roles MUST reject assigning dead/error connection (409)
    bad = client.put('/api/roles', json={'assignments': {'PM': conns['Worker Stopped']['id']}})
    assert bad.status_code == 409

    # 3. Batch PUT /api/roles succeeds for healthy connection
    good = client.put('/api/roles', json={'assignments': {'PM': conns['Worker OK']['id'], 'BA': conns['Worker OK']['id']}})
    assert good.status_code == 200
    assert good.json()['assignments']['PM'] == conns['Worker OK']['id']
    assert good.json()['assignments']['BA'] == conns['Worker OK']['id']
