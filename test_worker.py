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


def test_parse_antigravity_output_supports_json_and_stream_json():
    single = worker.parse_antigravity_output(json.dumps({
        'status': 'SUCCESS',
        'response': 'OK',
        'conversation_id': 'conv-1',
    }))
    assert single['status'] == 'SUCCESS'
    assert single['conversation_id'] == 'conv-1'

    ndjson = '\n'.join([
        json.dumps({'event': 'init', 'conversation_id': 'conv-stream-1', 'init': {}}),
        json.dumps({'event': 'step_update', 'step_update': {'step_type': 'agent_response', 'text_delta': 'OK'}}),
        json.dumps({'event': 'result', 'result': {'status': 'SUCCESS', 'response': 'OK\n', 'num_turns': 1, 'usage': {'total_tokens': 42}}}),
    ])
    parsed = worker.parse_antigravity_output(ndjson)
    assert parsed['status'] == 'SUCCESS'
    assert parsed['conversation_id'] == 'conv-stream-1'
    assert parsed['response'] == 'OK\n'
    assert parsed['usage']['total_tokens'] == 42


def test_parse_claude_json_supports_stream_json_ndjson():
    ndjson = '\n'.join([
        json.dumps({'type': 'system', 'subtype': 'init', 'session_id': 'sess-1'}),
        json.dumps({'type': 'stream_event', 'event': {'type': 'content_block_delta', 'delta': {'type': 'text_delta', 'text': 'hi'}}}),
        json.dumps({'type': 'result', 'subtype': 'success', 'is_error': False, 'result': 'OK', 'session_id': 'sess-1', 'num_turns': 2, 'usage': {'input_tokens': 10, 'output_tokens': 5}}),
    ])
    obj, text, sid, usage, turns = worker.parse_claude_json(ndjson)
    assert obj is not None
    assert text == 'OK'
    assert sid == 'sess-1'
    assert turns == 2
    assert usage['total_tokens'] == 15


def test_process_stream_line_extracts_live_activity_for_all_providers():
    # Codex: reasoning, read cmd, shell cmd, file_change, agent_message section
    c_trace = worker._init_live_trace('t-codex', 'codex', 'gpt-6.1-sol', 'agentic_workspace')
    c_state = {}
    worker._process_stream_line('codex', json.dumps({'type': 'item.completed', 'item': {'type': 'reasoning', 'text': '**Checking database schema**'}}), c_trace, c_state)
    worker._process_stream_line('codex', json.dumps({'type': 'item.started', 'item': {'type': 'command_execution', 'command': "/bin/bash -lc 'cat app/main.py'"}}), c_trace, c_state)
    worker._process_stream_line('codex', json.dumps({'type': 'item.started', 'item': {'type': 'command_execution', 'command': 'pytest -q'}}), c_trace, c_state)
    worker._process_stream_line('codex', json.dumps({'type': 'item.completed', 'item': {'type': 'file_change', 'changes': [{'path': '/workspaces/proj/.worktrees/t1/app/main.py', 'kind': 'update'}]}}), c_trace, c_state)
    worker._process_stream_line('codex', json.dumps({'type': 'item.completed', 'item': {'type': 'agent_message', 'text': '{"requirements": [{"id": "FR-01"}]}'}}), c_trace, c_state)
    c_pairs = [(it['verb'], it['target']) for it in c_trace['items']]
    assert ('Thinking', '') in c_pairs
    assert ('Analyzed', 'cat app/main.py') in c_pairs
    assert ('Ran', 'pytest -q') in c_pairs
    assert ('Edited', 'app/main.py') in c_pairs
    assert any(it['verb'] == 'Writing' and 'Đặc tả yêu cầu' in it['text'] for it in c_trace['items'])

    # Claude: tool_use Read/Edit/Bash + thinking_delta + text_delta
    l_trace = worker._init_live_trace('t-claude', 'claude', 'opus', 'agentic_workspace')
    l_state = {}
    worker._process_stream_line('claude', json.dumps({'type': 'stream_event', 'event': {'type': 'content_block_delta', 'delta': {'type': 'thinking_delta', 'thinking': '**Planning API routes**'}}}), l_trace, l_state)
    worker._process_stream_line('claude', json.dumps({'type': 'assistant', 'message': {'content': [
        {'type': 'tool_use', 'name': 'Read', 'input': {'file_path': '/workspaces/proj/app/db.py'}},
        {'type': 'tool_use', 'name': 'Edit', 'input': {'file_path': '/workspaces/proj/app/db.py'}},
        {'type': 'tool_use', 'name': 'Bash', 'input': {'command': 'pytest tests/test_app.py'}},
    ]}}), l_trace, l_state)
    worker._process_stream_line('claude', json.dumps({'type': 'stream_event', 'event': {'type': 'content_block_delta', 'delta': {'type': 'text_delta', 'text': '{"diagrams": []}'}}}), l_trace, l_state)
    l_verbs = [(it['verb'], it['target']) for it in l_trace['items']]
    assert ('Analyzed', 'app/db.py') in l_verbs
    assert ('Edited', 'app/db.py') in l_verbs
    assert ('Ran', 'pytest tests/test_app.py') in l_verbs
    assert any(it['verb'] == 'Writing' and 'Sơ đồ Mermaid' in it['text'] for it in l_trace['items'])

    # Antigravity: text_delta + real tool_info.parameters + meta tools
    a_trace = worker._init_live_trace('t-agy', 'antigravity', 'gemini-4-neon-xhigh', 'run')
    a_state = {}
    worker._process_stream_line('antigravity', json.dumps({'event': 'step_update', 'step_update': {'step_type': 'tool', 'tool_name': 'read_file'}}), a_trace, a_state)
    worker._process_stream_line('antigravity', json.dumps({'event': 'step_update', 'step_update': {'step_type': 'tool', 'tool_name': 'read_file', 'tool_info': {'name': 'read_file', 'parameters': {'Path': '/workspaces/proj/.worktrees/T-01__abc123/app/routes.py', 'StartLine': 1, 'EndLine': 40}}}}), a_trace, a_state)
    worker._process_stream_line('antigravity', json.dumps({'event': 'step_update', 'step_update': {'step_type': 'tool', 'tool_name': 'write_file', 'tool_info': {'name': 'write_file', 'parameters': {'Path': '/workspaces/proj/.worktrees/T-01__abc123/app/new_mod.py'}}}}), a_trace, a_state)
    worker._process_stream_line('antigravity', json.dumps({'event': 'step_update', 'step_update': {'step_type': 'tool', 'tool_name': 'edit_file', 'tool_info': {'name': 'edit_file', 'parameters': {'Path': '/workspaces/proj/.worktrees/T-01__abc123/app/db.py'}}}}), a_trace, a_state)
    worker._process_stream_line('antigravity', json.dumps({'event': 'step_update', 'step_update': {'step_type': 'tool', 'tool_name': 'run_command', 'tool_info': {'name': 'run_command', 'parameters': {'CommandLine': 'pytest -q tests/foundation'}}}}), a_trace, a_state)
    worker._process_stream_line('antigravity', json.dumps({'event': 'step_update', 'step_update': {'step_type': 'tool', 'tool_name': 'exit_plan_mode', 'tool_info': {'name': 'exit_plan_mode', 'parameters': {}}}}), a_trace, a_state)
    worker._process_stream_line('antigravity', json.dumps({'event': 'step_update', 'step_update': {'step_type': 'tool', 'tool_name': 'update_focus', 'tool_info': {'name': 'update_focus', 'parameters': {'focus': 'Designing database schema'}}}}), a_trace, a_state)
    worker._process_stream_line('antigravity', json.dumps({'event': 'step_update', 'step_update': {'step_type': 'tool', 'tool_name': 'update_steps', 'tool_info': {'name': 'update_steps', 'parameters': {'steps': [{'title': 'Wire auth routes', 'status': 'in_progress'}]}}}}) , a_trace, a_state)
    worker._process_stream_line('antigravity', json.dumps({'event': 'step_update', 'step_update': {'step_type': 'agent_response', 'text_delta': '{"tasks": [{"id": "T-01"}]}'}}), a_trace, a_state)
    a_verbs = [(it['verb'], it['target']) for it in a_trace['items']]
    assert ('Analyzed', 'app/routes.py') in a_verbs
    assert ('Analyzed', 'read_file') not in a_verbs
    assert ('Created', 'app/new_mod.py') in a_verbs
    assert ('Edited', 'app/db.py') in a_verbs
    assert ('Ran', 'pytest -q tests/foundation') in a_verbs
    assert not any(it['target'] == 'exit_plan_mode' for it in a_trace['items'])
    assert any(it['verb'] == 'Thinking' and 'Wire auth routes' in it['text'] for it in a_trace['items'])
    assert any(it['verb'] == 'Writing' and 'Task DAG' in it['text'] for it in a_trace['items'])

    # Cleanup test traces
    for k in ('t-codex', 't-claude', 't-agy'):
        worker.live_traces.pop(k, None)


def test_worker_stall_timeout_kills_hung_process(monkeypatch):
    """_run_subprocess_streaming must abort hung processes with HTTP 504 once idle exceeds WORKER_STALL_TIMEOUT_SECONDS."""
    import asyncio
    import sys
    from fastapi import HTTPException

    monkeypatch.setenv('WORKER_STALL_TIMEOUT_SECONDS', '1')
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(
            worker._run_subprocess_streaming(
                args=[sys.executable, '-c', 'import time; time.sleep(15)'],
                cwd='.',
                env=None,
                input_bytes=b'',
                timeout_seconds=10,
                provider='codex',
                model='test',
                mode='run',
                execution_id='stall-test-1',
                timeout_label='CLI',
            )
        )
    assert exc_info.value.status_code == 504
    assert 'đứng hình' in str(exc_info.value.detail)
