"""Provider quota interpretation and managed-folder trust persistence."""
import importlib.util
import json
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location('worker_test_app', Path(__file__).parent / 'docker/worker.py')
worker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)


def test_missing_quota_is_unknown_not_unused():
    quota = worker.normalize_limits({})
    assert quota['status'] == 'unavailable'
    assert quota['limits'] == []


def test_quota_filters_invalid_numbers_and_retains_service_eligibility():
    result = {'ordinaryUsageAllowed': False, 'rateLimitsByLimitId': {
        'valid': {'planType': 'plus', 'primary': {'usedPercent': 12.5, 'windowDurationMins': 300, 'resetsAt': 1000},
                  'secondary': {'usedPercent': 250}},
        'boolean': {'primary': {'usedPercent': True}},
        'nan': {'primary': {'usedPercent': float('nan')}},
        'text': {'primary': {'usedPercent': '42'}},
        'negative': {'primary': {'usedPercent': -5}},
    }}
    quota = worker.normalize_limits(result)
    assert quota['status'] == 'ok'
    assert quota['ordinary_usage_allowed'] is False
    assert quota['plan_type'] == 'plus'
    assert [limit['used_percent'] for limit in quota['limits']] == [12.5, 100, 0]
    assert quota['limits'][0]['resets_at'] == 1000


def test_legacy_quota_payload_is_supported():
    quota = worker.normalize_limits({'rateLimits': {'primary': {'usedPercent': 0}}})
    assert quota['status'] == 'ok'
    assert quota['limits'][0]['used_percent'] == 0


def test_antigravity_trust_is_scoped_persistent_and_preserves_user_entries(tmp_path, monkeypatch):
    monkeypatch.setenv('CLI_PROVIDER', 'antigravity')
    monkeypatch.setattr(worker.Path, 'home', lambda: tmp_path)
    folder = tmp_path / '.gemini' / 'antigravity-cli'
    folder.mkdir(parents=True)
    target = folder / 'settings.json'
    target.write_text(json.dumps({'trustedWorkspaces': ['/other'], 'customSetting': True}))
    worker.configure_antigravity()
    worker.configure_antigravity()
    settings = json.loads(target.read_text())
    assert settings['trustedWorkspaces'] == ['/other', '/workspace', '/opt']
    assert settings['customSetting'] is True
    assert settings['useG1Credits'] is False
    assert target.stat().st_mode & 0o777 == 0o600
    assert not (folder / 'settings.json.worker.tmp').exists()


def test_codex_does_not_write_antigravity_settings(tmp_path, monkeypatch):
    monkeypatch.setenv('CLI_PROVIDER', 'codex')
    monkeypatch.setattr(worker.Path, 'home', lambda: tmp_path)
    worker.configure_antigravity()
    assert not (tmp_path / '.gemini').exists()


@pytest.mark.parametrize('content', ['[]', '{"trustedWorkspaces": "all"}'])
def test_malformed_trust_file_is_not_overwritten(tmp_path, monkeypatch, content):
    monkeypatch.setenv('CLI_PROVIDER', 'antigravity')
    monkeypatch.setattr(worker.Path, 'home', lambda: tmp_path)
    folder = tmp_path / '.gemini' / 'antigravity-cli'
    folder.mkdir(parents=True)
    target = folder / 'settings.json'
    target.write_text(content)
    with pytest.raises(ValueError):
        worker.configure_antigravity()
    assert target.read_text() == content


@pytest.mark.parametrize('code,payload,expected', [
    (0, {'status':'SUCCESS','response':'OK'}, 'ok'),
    (0, {'status':'ERROR','response':'OK','error':'backend rejected'}, 'error'),
    (1, {'status':'SUCCESS','response':'OK'}, 'error'),
    (0, {'status':'SUCCESS','response':'not OK yet'}, 'error'),
    (0, [], 'error'),
])
def test_antigravity_probe_needs_success_status_and_exact_reply(code, payload, expected):
    assert worker.antigravity_probe_result(code, json.dumps(payload).encode(), b'')['status'] == expected


def test_antigravity_probe_does_not_accept_raw_ok_or_leak_login_url():
    response = worker.antigravity_probe_result(1, b'OK', b'Authentication required: https://accounts.google.com/auth?secret=example')
    assert response['status'] == 'error'
    assert 'https://' not in response['detail']
    assert 'secret=example' not in response['detail']


def test_cli_diagnostic_sanitizes_ansi_urls_and_credential_shaped_text():
    diagnostic = '\x1b[31mhttps://accounts.google.com/auth?code=secret\x1b[0m ' + 'x'*60
    safe = worker.safe_cli_text(diagnostic)
    assert '\x1b' not in safe
    assert 'code=secret' not in safe
    assert 'x'*60 not in safe


def test_antigravity_model_catalog_parses_only_slug_and_display_rows():
    text = ('Fetching available models...\nMODEL\tNAME\n'
            '\x1b[32mgemini-4-hydrogen-high\tGemini 4 Hydrogen (High)\x1b[0m\n'
            'claude-sonnet-4-6  Claude Sonnet 4.6 (Thinking)\n'
            'gpt-oss-120b-medium\tGPT-OSS 120B (Medium)\n'
            'https://accounts.google.com/  auth link\n'
            'invalid-id single-space-is-not-a-row\n'
            'gemini-4-hydrogen-high\tDuplicate\n')
    assert worker.parse_antigravity_models(text) == [
        {'id':'gemini-4-hydrogen-high','name':'Gemini 4 Hydrogen (High)'},
        {'id':'claude-sonnet-4-6','name':'Claude Sonnet 4.6 (Thinking)'},
        {'id':'gpt-oss-120b-medium','name':'GPT-OSS 120B (Medium)'},
    ]


def test_codex_model_catalog_paginates_and_cleans_up_app_server(monkeypatch):
    import asyncio
    from collections import deque
    messages = deque()
    calls = []
    signals = []
    class Input:
        def write(self, raw):
            message = json.loads(raw)
            calls.append(message)
            if message['method'] == 'initialize':
                result = {'userAgent':'test'}
            elif message['method'] == 'model/list':
                if message['params'].get('cursor') == 'next':
                    result = {'data':[{'model':'gpt-second','displayName':'Second'}], 'nextCursor':None}
                else:
                    result = {'data':[{'model':'gpt-first','displayName':'First','isDefault':True},
                                      {'model':'hidden-test','hidden':True}, {'model':'bad id'}], 'nextCursor':'next'}
            else:
                return
            messages.append(json.dumps({'id':message['id'],'result':result}).encode()+b'\n')
        async def drain(self): pass
    class Output:
        async def readline(self): return messages.popleft()
    class Process:
        returncode = None
        pid = 999999
        stdin = Input()
        stdout = Output()
        async def communicate(self):
            self.returncode = 0
            return b'', b''
    process = Process()
    async def create(*args, **kwargs):
        assert args == ('codex','app-server','--listen','stdio://')
        assert kwargs['start_new_session']
        return process
    monkeypatch.setattr(worker.asyncio, 'create_subprocess_exec', create)
    monkeypatch.setattr(worker.os, 'killpg', lambda pid, sig: signals.append((pid,sig)))
    result = asyncio.run(worker.codex_models())
    assert result['models'] == [
        {'id':'gpt-first','name':'First','is_default':True},
        {'id':'gpt-second','name':'Second','is_default':False},
    ]
    pages = [c['params'] for c in calls if c['method']=='model/list']
    assert pages == [{'limit':100,'includeHidden':False}, {'limit':100,'includeHidden':False,'cursor':'next'}]
    assert len(signals) == 1 and signals[0][0] == process.pid
    assert process.returncode == 0


def test_model_catalog_timeout_cleans_up_process(monkeypatch):
    import asyncio
    signals = []
    class Input:
        def write(self, raw): pass
        async def drain(self): pass
    class Output:
        async def readline(self): raise asyncio.TimeoutError()
    class Process:
        returncode = None
        pid = 999999
        stdin = Input()
        stdout = Output()
        async def communicate(self):
            self.returncode = 0
            return b'', b''
    process = Process()
    async def create(*args, **kwargs): return process
    monkeypatch.setattr(worker.asyncio,'create_subprocess_exec',create)
    monkeypatch.setattr(worker.os,'killpg',lambda pid,sig:signals.append((pid,sig)))
    with pytest.raises(asyncio.TimeoutError):
        asyncio.run(worker.codex_models())
    assert signals and process.returncode == 0


def test_model_endpoint_does_not_leak_provider_diagnostics(monkeypatch):
    import asyncio
    from fastapi import HTTPException
    monkeypatch.setenv('CLI_PROVIDER','codex')
    async def fail(): raise RuntimeError('https://accounts.google.com/auth?secret=credential')
    monkeypatch.setattr(worker,'codex_models',fail)
    with pytest.raises(HTTPException) as caught:
        asyncio.run(worker.models())
    assert caught.value.status_code == 503
    assert 'credential' not in caught.value.detail
    assert 'https://' not in caught.value.detail


def test_probe_rejects_flag_shaped_model_id_and_orders_model_before_prompt(monkeypatch):
    import asyncio
    from fastapi import HTTPException
    monkeypatch.setenv('CLI_PROVIDER', 'antigravity')
    with pytest.raises(HTTPException) as caught:
        asyncio.run(worker.probe(worker.Probe(model='--dangerously-skip-permissions')))
    assert caught.value.status_code == 422

    captured = []
    class FakeProc:
        returncode = 0
        pid = 12345
        async def communicate(self):
            return json.dumps({'status': 'SUCCESS', 'response': 'OK'}).encode(), b''
    async def fake_exec(*args, **kwargs):
        captured.append(args)
        return FakeProc()
    monkeypatch.setattr(worker.asyncio, 'create_subprocess_exec', fake_exec)
    res = asyncio.run(worker.probe(worker.Probe(model='gemini-4-hydrogen-high')))
    assert res['status'] == 'ok'
    assert '--model' in captured[0]
    assert captured[0].index('--model') < captured[0].index('-p')


def test_claude_json_parser_and_probe_result():
    payload = {
        'type': 'result',
        'is_error': False,
        'result': 'OK',
        'session_id': 'sess-123456',
        'num_turns': 2,
        'usage': {
            'input_tokens': 120,
            'output_tokens': 15,
            'cache_read_input_tokens': 800,
            'cache_creation_input_tokens': 50,
        },
    }
    obj, text, sid, usage, turns = worker.parse_claude_json(json.dumps(payload))
    assert obj is not None and text == 'OK' and sid == 'sess-123456' and turns == 2
    assert usage['input_tokens'] == 170
    assert usage['output_tokens'] == 15
    assert usage['cache_read_tokens'] == 800
    assert usage['total_tokens'] == 985
    assert worker.claude_probe_result(0, json.dumps(payload).encode(), b'')['status'] == 'ok'
    err_payload = {**payload, 'is_error': True, 'result': 'Not logged in'}
    assert worker.claude_probe_result(0, json.dumps(err_payload).encode(), b'')['status'] == 'error'
    assert worker.claude_probe_result(1, b'not json', b'Please sign in https://claude.ai/oauth?secret=abc')['status'] == 'error'


def test_claude_probe_and_account_and_models_mocked(monkeypatch):
    import asyncio
    monkeypatch.setenv('CLI_PROVIDER', 'claude')
    calls = []

    class FakeProc:
        def __init__(self, rc, out, err=b''):
            self.returncode = rc
            self.pid = 77777
            self._out = out
            self._err = err
        async def communicate(self, input=None):
            return self._out, self._err

    async def fake_exec(*args, **kwargs):
        calls.append(args)
        if args[:3] == ('claude', 'auth', 'status'):
            return FakeProc(0, json.dumps({'loggedIn': True, 'authMethod': 'claudeai', 'email': 'dev@example.com'}).encode())
        return FakeProc(0, json.dumps({'type': 'result', 'is_error': False, 'result': 'OK', 'session_id': 's-0001'}).encode())

    monkeypatch.setattr(worker.asyncio, 'create_subprocess_exec', fake_exec)
    async def fake_ctrl(include_usage=False):
        init = {
            'models': [
                {'value': 'default', 'resolvedModel': 'claude-opus-5-6', 'displayName': 'Default'},
                {'value': 'opus', 'resolvedModel': 'claude-opus-5-6', 'displayName': 'Opus 5.6'},
                {'value': 'sonnet', 'resolvedModel': 'claude-sonnet-5-6', 'displayName': 'Sonnet 5.6'},
                {'value': 'fable', 'resolvedModel': 'claude-fable-5-2', 'displayName': 'Fable 5.2'},
                {'value': 'claude-opus-4-6', 'resolvedModel': 'claude-opus-4-6', 'displayName': 'Opus 4.6'},
            ]
        }
        usage = {
            'subscription_type': 'pro',
            'rate_limits': {
                'five_hour': {'utilization_precise': 7.4, 'resets_at': '2026-12-30T06:10:00+00:00'},
                'seven_day': {'utilization_precise': 19.2, 'resets_at': '2027-01-03T14:00:00+00:00'},
            },
        } if include_usage else None
        return init, usage
    monkeypatch.setattr(worker, 'claude_control_query', fake_ctrl)

    acc = asyncio.run(worker.account())
    assert acc['provider'] == 'claude'
    assert acc['authenticated'] is True
    assert acc['email'] == 'dev@example.com'
    assert acc['quota']['status'] == 'ok'
    assert len(acc['quota']['limits']) == 2
    assert acc['quota']['limits'][0]['remaining_percent'] == 92.6
    assert acc['quota']['limits'][1]['remaining_percent'] == 80.8

    mods = asyncio.run(worker.models())
    assert [m['id'] for m in mods['models']] == ['opus', 'sonnet', 'fable', 'claude-opus-4-6']
    assert mods['models'][0]['is_default'] is True
    assert 'claude-opus-5-6' in mods['models'][0]['name']

    res = asyncio.run(worker.probe(worker.Probe(model='sonnet')))
    assert res['status'] == 'ok'
    probe_cmd = calls[-1]
    assert '--safe-mode' in probe_cmd
    assert '--strict-mcp-config' in probe_cmd
    assert '--no-session-persistence' in probe_cmd
    assert '--tools' in probe_cmd and probe_cmd[probe_cmd.index('--tools') + 1] == ''
    assert '--model' in probe_cmd and probe_cmd[probe_cmd.index('--model') + 1] == 'sonnet'
