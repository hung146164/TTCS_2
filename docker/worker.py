"""Private worker control plane. Never expose this port to the host/public network."""
import asyncio
import os
import json
import math
import re
import time
from datetime import datetime
from pathlib import Path
from contextlib import asynccontextmanager
import signal
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

def configure_antigravity():
    """Persist only container-owned workspace trust and terminal display defaults."""
    if os.environ.get('CLI_PROVIDER') != 'antigravity':
        return
    directory = Path.home() / '.gemini' / 'antigravity-cli'
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = directory / 'settings.json'
    settings = json.loads(target.read_text()) if target.exists() else {}
    if not isinstance(settings, dict):
        raise ValueError('Antigravity settings.json must contain an object')
    trusted = settings.setdefault('trustedWorkspaces', [])
    if not isinstance(trusted, list):
        raise ValueError('trustedWorkspaces must be a list')
    folders = ['/workspace', '/opt']
    if os.path.isdir('/workspaces'):
        folders.append('/workspaces')
    for folder in folders:
        if folder not in trusted:
            trusted.append(folder)
    settings.setdefault('altScreenMode', 'never')
    settings.setdefault('colorScheme', 'terminal')
    settings.setdefault('useG1Credits', False)
    temporary = directory / 'settings.json.worker.tmp'
    temporary.write_text(json.dumps(settings))
    temporary.chmod(0o600)
    temporary.replace(target)

@asynccontextmanager
async def lifespan(app):
    configure_antigravity()
    yield

app = FastAPI(lifespan=lifespan)
gate = asyncio.Lock()
active_executions: dict[str, asyncio.subprocess.Process] = {}
live_traces: dict[str, dict] = {}
_MAX_LIVE_TRACES = 40
_ANSI_RE = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]')

_JSON_SECTION_LABELS = (
    ('problem_statement', 'Tóm tắt bài toán'),
    ('requirements', 'Đặc tả yêu cầu (FR/AC)'),
    ('screen_blueprints', 'Thiết kế màn hình'),
    ('diagrams', 'Sơ đồ Mermaid'),
    ('open_questions', 'Câu hỏi làm rõ'),
    ('decisions', 'Quyết định kiến trúc (ADR)'),
    ('interface_contract', 'Hợp đồng API & CSDL'),
    ('folder_structure', 'Cấu trúc thư mục'),
    ('tasks', 'Phân rã Task DAG'),
    ('bugs', 'Danh sách lỗi QA'),
    ('test_cases', 'Kịch bản kiểm thử'),
    ('summary', 'Tóm tắt kết quả'),
    ('files', 'Sinh mã nguồn'),
)
_JSON_SECTION_RE = re.compile(
    r'"(' + '|'.join(k for k, _ in _JSON_SECTION_LABELS) + r')"\s*:'
)
_JSON_SECTION_MAP = dict(_JSON_SECTION_LABELS)
_READ_CMD_RE = re.compile(
    r'^(?:cat|nl|head|tail|sed\s+-n|rg|grep|egrep|fgrep|ls|find|tree|wc|stat|file|head|git\s+(?:status|diff|log|show))\b',
    re.IGNORECASE,
)


def _clean_trace_text(val: str, limit: int = 180) -> str:
    txt = _ANSI_RE.sub('', str(val or ''))
    txt = re.sub(r'\s+', ' ', txt).strip()
    if len(txt) > limit:
        return txt[: max(1, limit - 1)] + '…'
    return txt


def _short_path(path_str: str) -> str:
    s = str(path_str or '').replace('\\', '/').strip()
    if not s:
        return ''
    s = re.sub(r'^/workspaces/[^/]+/\.worktrees/[^/]+/', '', s)
    s = re.sub(r'^/workspaces/[^/]+/', '', s)
    s = re.sub(r'^/workspace/', '', s)
    return s.lstrip('/') or s


def _classify_shell_command(cmd: str) -> tuple[str, str, str]:
    raw = str(cmd or '').strip()
    m_wrap = re.match(r'^(?:/bin/)?(?:ba)?sh\s+-[a-z]*c\s+(.+)$', raw, re.DOTALL)
    if m_wrap:
        inner = m_wrap.group(1).strip()
        if len(inner) >= 2 and inner[0] == inner[-1] and inner[0] in ("'", '"'):
            inner = inner[1:-1].strip()
        raw = inner
    raw = _clean_trace_text(raw, limit=140)
    if not raw:
        return 'cmd', 'Ran', ''
    if _READ_CMD_RE.match(raw):
        return 'file_read', 'Analyzed', raw
    return 'cmd', 'Ran', raw


def _detect_json_section(text_buf: str) -> str:
    if not text_buf:
        return ''
    tail = text_buf[-6000:]
    matches = list(_JSON_SECTION_RE.finditer(tail))
    if not matches:
        return ''
    return _JSON_SECTION_MAP.get(matches[-1].group(1), '')


def _summarize_reasoning(text: str) -> str:
    raw = _ANSI_RE.sub('', str(text or '')).strip()
    if not raw:
        return ''
    bold = re.findall(r'\*\*([^*\n]{3,110})\*\*', raw)
    if bold:
        return _clean_trace_text(bold[-1], limit=140)
    lines = [ln.strip(' #-*>`') for ln in raw.splitlines() if ln.strip(' #-*>`')]
    if lines:
        return _clean_trace_text(lines[-1], limit=140)
    return _clean_trace_text(raw, limit=140)


def _fmt_chars(n: int) -> str:
    if n >= 1000:
        return f'{n / 1000:.1f}k'
    return str(max(0, n))


def _evict_old_traces() -> None:
    if len(live_traces) <= _MAX_LIVE_TRACES:
        return
    inactive = sorted(
        ((k, v) for k, v in live_traces.items() if not v.get('active')),
        key=lambda kv: float(kv[1].get('updated_at') or 0.0),
    )
    for k, _ in inactive:
        if len(live_traces) <= _MAX_LIVE_TRACES:
            break
        live_traces.pop(k, None)


def _init_live_trace(trace_key: str, provider: str, model: str, mode: str) -> dict:
    now = time.time()
    trace = {
        'execution_id': trace_key,
        'provider': provider,
        'model': model,
        'mode': mode,
        'active': True,
        'status': f'Đang khởi chạy {provider} CLI…',
        'chars_received': 0,
        'started_at': now,
        'updated_at': now,
        'items': [],
    }
    live_traces[trace_key] = trace
    _evict_old_traces()
    return trace


def _append_trace_item(
    trace: dict,
    *,
    kind: str,
    verb: str,
    text: str,
    target: str = '',
    replace_same_kind: bool = False,
) -> None:
    clean_text = _clean_trace_text(text, limit=180)
    clean_target = _clean_trace_text(target, limit=120)
    if not clean_text and not clean_target:
        return
    now = time.time()
    entry = {
        'kind': kind,
        'verb': verb,
        'target': clean_target,
        'text': clean_text,
        'ts': now,
    }
    items = trace['items']
    if replace_same_kind and items and items[-1].get('kind') == kind and items[-1].get('verb') == verb:
        items[-1] = entry
    elif items and (
        items[-1].get('kind') == kind
        and items[-1].get('verb') == verb
        and items[-1].get('target') == clean_target
        and items[-1].get('text') == clean_text
    ):
        items[-1]['ts'] = now
    else:
        items.append(entry)
        if len(items) > 60:
            del items[:-60]
    trace['updated_at'] = now


def _extract_agy_tool_info(su: dict) -> tuple[str, dict]:
    ti = su.get('tool_info') if isinstance(su.get('tool_info'), dict) else {}
    tc = su.get('tool_call') if isinstance(su.get('tool_call'), dict) else {}
    name = str(su.get('tool_name') or ti.get('name') or su.get('name') or tc.get('name') or '').strip()
    args = (
        ti.get('parameters')
        or ti.get('arguments')
        or ti.get('input')
        or su.get('arguments')
        or su.get('input')
        or tc.get('arguments')
        or tc.get('input')
        or {}
    )
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            args = {}
    if not isinstance(args, dict):
        args = {}
    for k in ('command', 'CommandLine', 'path', 'Path', 'file_path', 'target_file', 'TargetFile', 'AbsolutePath', 'DirectoryPath', 'SearchPath', 'Query', 'pattern'):
        if k in su and k not in args:
            args[k] = su[k]
    return name, args


_IGNORED_META_TOOLS = {
    'exit_plan_mode',
    'enter_plan_mode',
    'finish',
    'wait',
    'wait_5_seconds',
    'ask_permission',
    'ask_custom_permission',
}


def _emit_tool_trace(trace: dict, tool_name: str, inp: dict) -> None:
    low = (tool_name or '').lower()
    if low in _IGNORED_META_TOOLS:
        return
    if low == 'update_focus':
        focus = str(inp.get('focus') or '').strip()
        if focus:
            _append_trace_item(trace, kind='think', verb='Thinking', text=focus, replace_same_kind=True)
            trace['status'] = f'Thinking: {_clean_trace_text(focus, 110)}'
        return
    if low == 'update_steps':
        steps = inp.get('steps')
        if isinstance(steps, list):
            active_step = next((s for s in steps if isinstance(s, dict) and s.get('status') == 'in_progress' and s.get('title')), None)
            if active_step:
                title = str(active_step['title']).strip()
                _append_trace_item(trace, kind='think', verb='Thinking', text=title, replace_same_kind=True)
                trace['status'] = f'Thinking: {_clean_trace_text(title, 110)}'
        return
    if low in ('read', 'view', 'view_file', 'read_file', 'list_dir', 'grep', 'glob', 'grep_search', 'find_by_name'):
        target = (
            inp.get('file_path')
            or inp.get('path')
            or inp.get('Path')
            or inp.get('AbsolutePath')
            or inp.get('pattern')
            or inp.get('Query')
            or inp.get('DirectoryPath')
            or inp.get('SearchPath')
            or ''
        )
        raw_t = str(target).strip()
        if not raw_t or raw_t.lower() == low:
            return
        short = _short_path(raw_t) if ('/' in raw_t or '\\' in raw_t) else raw_t
        _append_trace_item(trace, kind='file_read', verb='Analyzed', target=short, text=short)
        trace['status'] = f'Analyzed {short}'
    elif low in ('write', 'write_file', 'write_to_file'):
        target = inp.get('file_path') or inp.get('path') or inp.get('TargetFile') or inp.get('Path') or ''
        raw_t = str(target).strip()
        if not raw_t or raw_t.lower() == low:
            return
        short = _short_path(raw_t)
        _append_trace_item(trace, kind='file_edit', verb='Created', target=short, text=short)
        trace['status'] = f'Created {short}'
    elif low in ('edit', 'edit_file', 'multiedit', 'replace_file_content', 'multi_replace_file_content', 'sed_file'):
        target = inp.get('file_path') or inp.get('path') or inp.get('TargetFile') or inp.get('Path') or ''
        raw_t = str(target).strip()
        if not raw_t or raw_t.lower() == low:
            return
        short = _short_path(raw_t)
        _append_trace_item(trace, kind='file_edit', verb='Edited', target=short, text=short)
        trace['status'] = f'Edited {short}'
    elif low in ('bash', 'run_command'):
        cmd = str(inp.get('command') or inp.get('CommandLine') or '').strip()
        k, v, t = _classify_shell_command(cmd)
        if t:
            _append_trace_item(trace, kind=k, verb=v, target=t, text=t)
            trace['status'] = f'{v} {t}'
    else:
        lbl = tool_name or 'tool'
        _append_trace_item(trace, kind='cmd', verb='Tool', target=lbl, text=lbl)
        trace['status'] = f'Đang gọi {lbl}…'


def _process_stream_line(provider: str, raw_line: str, trace: dict, state: dict) -> None:
    line = (raw_line or '').strip()
    if not line or not line.startswith('{'):
        return
    try:
        ev = json.loads(line)
    except ValueError:
        return
    if not isinstance(ev, dict):
        return

    now = time.time()
    if provider == 'codex':
        ev_type = str(ev.get('type') or '')
        if ev_type == 'thread.started':
            trace['status'] = 'Đã khởi tạo phiên Codex…'
            trace['updated_at'] = now
        elif ev_type == 'turn.started':
            trace['status'] = 'Đang suy luận & lập kế hoạch…'
            trace['updated_at'] = now
        elif ev_type in ('item.started', 'item.updated', 'item.completed'):
            item = ev.get('item')
            if not isinstance(item, dict):
                return
            itype = str(item.get('type') or '')
            if itype == 'reasoning':
                summary_raw = item.get('text') or ''
                if not summary_raw and isinstance(item.get('summary'), list):
                    summary_raw = ' '.join(str(x) for x in item['summary'])
                s_txt = _summarize_reasoning(str(summary_raw))
                if s_txt:
                    _append_trace_item(
                        trace,
                        kind='think',
                        verb='Thinking',
                        text=s_txt,
                        replace_same_kind=(ev_type != 'item.completed'),
                    )
                    trace['status'] = f'Thinking: {s_txt}'
            elif itype == 'command_execution':
                k, v, t = _classify_shell_command(str(item.get('command') or ''))
                if t:
                    _append_trace_item(trace, kind=k, verb=v, target=t, text=t)
                    trace['status'] = f'{v} {t}'
            elif itype == 'file_change':
                changes = item.get('changes')
                if isinstance(changes, list):
                    for ch in changes:
                        if not isinstance(ch, dict):
                            continue
                        p = _short_path(str(ch.get('path') or ''))
                        ck = str(ch.get('kind') or '').lower()
                        verb = 'Created' if ck in ('add', 'create', 'new') else 'Edited'
                        if p:
                            _append_trace_item(trace, kind='file_edit', verb=verb, target=p, text=p)
                            trace['status'] = f'{verb} {p}'
            elif itype in ('mcp_tool_call', 'web_search'):
                tgt = str(item.get('tool') or item.get('query') or itype)
                _append_trace_item(trace, kind='cmd', verb='Tool', target=tgt, text=tgt)
                trace['status'] = f'Tool: {_clean_trace_text(tgt, 90)}'
            elif itype == 'agent_message':
                msg_txt = str(item.get('text') or '')
                if msg_txt:
                    if len(msg_txt) >= int(state.get('text_len') or 0):
                        state['text_len'] = len(msg_txt)
                        trace['chars_received'] = len(msg_txt)
                    else:
                        trace['chars_received'] = int(trace.get('chars_received') or 0) + len(msg_txt)
                    sec = _detect_json_section(msg_txt)
                    label = (
                        f'Đang soạn {sec} · {_fmt_chars(trace["chars_received"])} ký tự…'
                        if sec
                        else f'Đang xuất kết quả · {_fmt_chars(trace["chars_received"])} ký tự…'
                    )
                    _append_trace_item(trace, kind='write', verb='Writing', text=label, replace_same_kind=True)
                    trace['status'] = label
        elif ev_type == 'turn.completed':
            trace['status'] = 'Hoàn tất phản hồi'
            trace['updated_at'] = now
        return

    if provider == 'claude':
        ev_type = str(ev.get('type') or '')
        if ev_type == 'system' and ev.get('subtype') == 'init':
            trace['status'] = 'Đã kết nối Claude Code…'
            trace['updated_at'] = now
        elif ev_type == 'stream_event':
            inner = ev.get('event')
            if not isinstance(inner, dict):
                return
            itype = str(inner.get('type') or '')
            if itype == 'content_block_start':
                cb = inner.get('content_block')
                if isinstance(cb, dict):
                    cbt = str(cb.get('type') or '')
                    if cbt == 'thinking':
                        state['block'] = 'thinking'
                        trace['status'] = 'Đang suy luận…'
                        trace['updated_at'] = now
                    elif cbt == 'text':
                        state['block'] = 'text'
                    elif cbt == 'tool_use':
                        tname = str(cb.get('name') or 'tool')
                        state['tool_name'] = tname
                        trace['status'] = f'Đang gọi {tname}…'
                        trace['updated_at'] = now
            elif itype == 'content_block_delta':
                delta = inner.get('delta')
                if not isinstance(delta, dict):
                    return
                dt = str(delta.get('type') or '')
                if dt == 'thinking_delta':
                    chunk = str(delta.get('thinking') or '')
                    if chunk:
                        buf = (str(state.get('think_buf') or '') + chunk)[-4000:]
                        state['think_buf'] = buf
                        last_len = int(state.get('think_emit_len') or 0)
                        total_len = int(state.get('think_total') or 0) + len(chunk)
                        state['think_total'] = total_len
                        if total_len - last_len >= 80 or last_len == 0:
                            state['think_emit_len'] = total_len
                            s_txt = _summarize_reasoning(buf)
                            if s_txt:
                                _append_trace_item(trace, kind='think', verb='Thinking', text=s_txt, replace_same_kind=True)
                                trace['status'] = f'Thinking: {s_txt}'
                elif dt == 'text_delta':
                    chunk = str(delta.get('text') or '')
                    if chunk:
                        buf = (str(state.get('text_buf') or '') + chunk)[-8000:]
                        state['text_buf'] = buf
                        total_len = int(trace.get('chars_received') or 0) + len(chunk)
                        trace['chars_received'] = total_len
                        last_len = int(state.get('text_emit_len') or 0)
                        if total_len - last_len >= 200 or last_len == 0:
                            state['text_emit_len'] = total_len
                            sec = _detect_json_section(buf)
                            label = (
                                f'Đang soạn {sec} · {_fmt_chars(total_len)} ký tự…'
                                if sec
                                else f'Đang xuất kết quả · {_fmt_chars(total_len)} ký tự…'
                            )
                            _append_trace_item(trace, kind='write', verb='Writing', text=label, replace_same_kind=True)
                            trace['status'] = label
        elif ev_type == 'assistant':
            msg = ev.get('message')
            content = msg.get('content') if isinstance(msg, dict) else None
            if isinstance(content, list):
                for block in content:
                    if not isinstance(block, dict):
                        continue
                    bt = str(block.get('type') or '')
                    if bt == 'tool_use':
                        inp = block.get('input') if isinstance(block.get('input'), dict) else {}
                        _emit_tool_trace(trace, str(block.get('name') or ''), inp)
                    elif bt == 'thinking':
                        s_txt = _summarize_reasoning(str(block.get('thinking') or ''))
                        if s_txt:
                            _append_trace_item(trace, kind='think', verb='Thinking', text=s_txt, replace_same_kind=True)
                            trace['status'] = f'Thinking: {s_txt}'
        elif ev_type == 'result':
            trace['status'] = 'Hoàn tất phản hồi'
            trace['updated_at'] = now
        return

    if provider == 'antigravity':
        ev_name = str(ev.get('event') or '')
        if ev_name == 'init':
            trace['status'] = 'Đã kết nối Antigravity CLI…'
            trace['updated_at'] = now
        elif ev_name == 'step_update':
            su = ev.get('step_update')
            if not isinstance(su, dict):
                return
            step_type = str(su.get('step_type') or '').lower()
            t_delta = su.get('thinking_delta')
            x_delta = su.get('text_delta')
            if t_delta or (x_delta and 'think' in step_type):
                chunk = str(t_delta or x_delta or '')
                if chunk:
                    buf = (str(state.get('think_buf') or '') + chunk)[-4000:]
                    state['think_buf'] = buf
                    total_len = int(state.get('think_total') or 0) + len(chunk)
                    state['think_total'] = total_len
                    last_len = int(state.get('think_emit_len') or 0)
                    if total_len - last_len >= 80 or last_len == 0:
                        state['think_emit_len'] = total_len
                        s_txt = _summarize_reasoning(buf)
                        if s_txt:
                            _append_trace_item(trace, kind='think', verb='Thinking', text=s_txt, replace_same_kind=True)
                            trace['status'] = f'Thinking: {s_txt}'
            elif x_delta:
                chunk = str(x_delta)
                buf = (str(state.get('text_buf') or '') + chunk)[-8000:]
                state['text_buf'] = buf
                total_len = int(trace.get('chars_received') or 0) + len(chunk)
                trace['chars_received'] = total_len
                last_len = int(state.get('text_emit_len') or 0)
                if total_len - last_len >= 200 or last_len == 0:
                    state['text_emit_len'] = total_len
                    sec = _detect_json_section(buf)
                    label = (
                        f'Đang soạn {sec} · {_fmt_chars(total_len)} ký tự…'
                        if sec
                        else f'Đang xuất kết quả · {_fmt_chars(total_len)} ký tự…'
                    )
                    _append_trace_item(trace, kind='write', verb='Writing', text=label, replace_same_kind=True)
                    trace['status'] = label
            elif (
                su.get('tool_name')
                or su.get('name')
                or isinstance(su.get('tool_info'), dict)
                or isinstance(su.get('tool_call'), dict)
                or any(k in step_type for k in ('tool', 'command', 'file', 'view', 'read', 'write', 'edit', 'grep', 'find', 'search'))
            ):
                tname, args = _extract_agy_tool_info(su)
                if not tname and step_type:
                    tname = step_type
                _emit_tool_trace(trace, tname, args)
        elif ev_name == 'result':
            trace['status'] = 'Hoàn tất phản hồi'
            trace['updated_at'] = now


async def _run_subprocess_streaming(
    *,
    args: list[str],
    cwd: str,
    env: dict | None,
    input_bytes: bytes,
    timeout_seconds: int,
    provider: str,
    model: str,
    mode: str,
    execution_id: str,
    output_file: str | None = None,
    timeout_label: str = 'CLI',
) -> tuple[int, bytes, bytes, str]:
    trace_key = execution_id or f'latest-{provider}'
    trace = _init_live_trace(trace_key, provider, model, mode)
    state: dict = {}
    exec_kwargs: dict = {
        'cwd': cwd,
        'stdin': asyncio.subprocess.PIPE,
        'stdout': asyncio.subprocess.PIPE,
        'stderr': asyncio.subprocess.PIPE,
        'start_new_session': True,
    }
    if env is not None:
        exec_kwargs['env'] = env

    proc = await asyncio.create_subprocess_exec(*args, **exec_kwargs)
    if execution_id:
        active_executions[execution_id] = proc

    out_chunks: list[bytes] = []
    err_chunks: list[bytes] = []
    last_io = [time.monotonic()]
    stalled_flag = [False]
    stall_timeout = int(os.environ.get('WORKER_STALL_TIMEOUT_SECONDS', '180'))

    async def _write_stdin() -> None:
        if proc.stdin is None:
            return
        try:
            proc.stdin.write(input_bytes)
            await proc.stdin.drain()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            try:
                proc.stdin.close()
            except Exception:
                pass

    async def _read_stdout() -> None:
        if proc.stdout is None:
            return
        buf = b''
        while True:
            chunk = await proc.stdout.read(65536)
            if not chunk:
                break
            last_io[0] = time.monotonic()
            out_chunks.append(chunk)
            buf += chunk
            while b'\n' in buf:
                raw_line, buf = buf.split(b'\n', 1)
                _process_stream_line(provider, raw_line.decode('utf-8', errors='replace'), trace, state)
        if buf:
            _process_stream_line(provider, buf.decode('utf-8', errors='replace'), trace, state)

    async def _read_stderr() -> None:
        if proc.stderr is None:
            return
        while True:
            chunk = await proc.stderr.read(65536)
            if not chunk:
                break
            last_io[0] = time.monotonic()
            err_chunks.append(chunk)

    async def _stall_watchdog() -> None:
        if stall_timeout <= 0 or timeout_seconds <= stall_timeout:
            return
        poll_step = min(5.0, max(0.1, stall_timeout / 4.0))
        while proc.returncode is None:
            await asyncio.sleep(poll_step)
            if proc.returncode is not None:
                return
            if (time.monotonic() - last_io[0]) >= stall_timeout:
                stalled_flag[0] = True
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                return

    tasks = [
        asyncio.create_task(_write_stdin()),
        asyncio.create_task(_read_stdout()),
        asyncio.create_task(_read_stderr()),
    ]
    watchdog_task = asyncio.create_task(_stall_watchdog())
    captured_last = ''
    try:
        await asyncio.wait_for(asyncio.gather(*tasks, proc.wait()), timeout_seconds)
    except asyncio.TimeoutError:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        try:
            await asyncio.wait_for(proc.wait(), 5)
        except Exception:
            pass
        trace['status'] = f'{timeout_label} quá thời gian {timeout_seconds}s'
        raise HTTPException(504, f'{timeout_label} quá thời gian {timeout_seconds}s')
    finally:
        watchdog_task.cancel()
        try:
            await watchdog_task
        except (asyncio.CancelledError, Exception):
            pass
        trace['active'] = False
        trace['updated_at'] = time.time()
        if execution_id:
            active_executions.pop(execution_id, None)
        if output_file and os.path.exists(output_file):
            try:
                captured_last = Path(output_file).read_text(encoding='utf-8', errors='replace')
            except OSError:
                captured_last = ''
            try:
                os.unlink(output_file)
            except OSError:
                pass
    if stalled_flag[0]:
        trace['status'] = f'{timeout_label} đứng hình không phát output quá {stall_timeout}s'
        raise HTTPException(504, f'{timeout_label} đứng hình không phát output quá {stall_timeout}s')
    return proc.returncode or 0, b''.join(out_chunks), b''.join(err_chunks), captured_last


@app.get('/live-trace/{execution_id}')
def get_live_trace(execution_id: str):
    """Return in-memory streaming activity trace for an execution without acquiring `gate`."""
    trace = live_traces.get(execution_id)
    if not trace:
        return {'execution_id': execution_id, 'active': False, 'items': []}
    return {
        **trace,
        'items': list(trace.get('items') or [])[-40:],
    }


@app.get('/live-trace')
def get_latest_live_trace():
    """Return the most recently updated active trace without acquiring `gate`."""
    if not live_traces:
        return {'execution_id': '', 'active': False, 'items': []}
    active = [v for v in live_traces.values() if v.get('active')]
    pick = max(active or live_traces.values(), key=lambda v: float(v.get('updated_at') or 0.0))
    return {
        **pick,
        'items': list(pick.get('items') or [])[-40:],
    }

class Probe(BaseModel):
    model: str = Field(default='', max_length=200)


class RunTask(BaseModel):
    prompt: str = Field(min_length=1, max_length=300000)
    model: str = Field(default='', max_length=200)
    timeout_seconds: int = Field(default=150, ge=15, le=1800)
    execution_id: str = Field(default='', max_length=64)
    image_rels: list[str] = Field(default_factory=list, max_length=4)
    session_id: str = Field(default='', max_length=128)
    reasoning_effort: str = Field(default='', max_length=24)


class RunAgenticTask(BaseModel):
    prompt: str = Field(min_length=1, max_length=300000)
    workdir_rel: str = Field(min_length=1, max_length=300)
    model: str = Field(default='', max_length=200)
    timeout_seconds: int = Field(default=1800, ge=30, le=2400)
    execution_id: str = Field(default='', max_length=64)
    session_id: str = Field(default='', max_length=128)
    reasoning_effort: str = Field(default='', max_length=24)
    allow_network: bool = False


WORKER_PROTOCOL_VERSION = '2.12'
SESSION_ID_RE = re.compile(r'^[A-Za-z0-9._-]{4,128}$')

_WORKER_NET_ERR_TOKENS = (
    'temporary failure in name resolution',
    'failed host lookup',
    'name or service not known',
    'getaddrinfo',
    'eai_again',
    'enotfound',
    'network is unreachable',
    'no route to host',
    'connection reset',
    'connection refused',
    'connection aborted',
    'connection timed out',
    'econnreset',
    'etimedout',
    'econnrefused',
    'tls handshake',
    'unexpected eof',
    'stream disconnected',
    'fetch failed',
    '502 bad gateway',
    '503 service unavailable',
    '504 gateway timeout',
    'socket hang up',
    'could not resolve host',
)


def _is_worker_network_error(text: str) -> bool:
    low = (text or '').lower()
    if any(k in low for k in ('quota', 'rate limit', 'usage limit', 'http 429', 'too many requests')):
        return False
    return any(tok in low for tok in _WORKER_NET_ERR_TOKENS)


def _is_worker_quota_error(text: str) -> bool:
    low = (text or '').lower()
    return any(k in low for k in ('quota', 'rate limit', 'usage limit', 'http 429', 'too many requests', 'insufficient_quota'))


def _extract_partial_session_id(text: str) -> str:
    if not text:
        return ''
    m = re.search(r'"(?:session_id|thread_id|conversation_id)"\s*:\s*"([A-Za-z0-9._-]{6,128})"', text)
    if m and SESSION_ID_RE.fullmatch(m.group(1)):
        return m.group(1)
    return ''


@app.post('/cancel/{execution_id}')
async def cancel_execution(execution_id: str):
    """Stop a running CLI subprocess group by execution_id and confirm termination before handoff."""
    proc = active_executions.get(execution_id)
    if not proc:
        return {'ok': True, 'found': False, 'stopped': True}
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    try:
        await asyncio.wait_for(proc.wait(), timeout=5.0)
    except asyncio.TimeoutError:
        return {'ok': False, 'found': True, 'stopped': False}
    finally:
        active_executions.pop(execution_id, None)
    return {'ok': True, 'found': True, 'stopped': True}


@app.get('/health')
def health():
    provider = os.environ['CLI_PROVIDER']
    return {
        'ready': True,
        'provider': provider,
        'worker_version': WORKER_PROTOCOL_VERSION,
        'supports_usage': provider in ('antigravity', 'claude', 'claude_code', 'codex'),
        'supports_sessions': provider in ('antigravity', 'claude', 'codex'),
        'supports_live_trace': True,
        'agentic_workspace': os.path.isdir('/workspaces'),
    }


def parse_codex_usage(stderr_text: str) -> dict[str, int]:
    """Parse token usage reported by `codex exec` on stderr (best-effort fallback)."""
    if not stderr_text:
        return {}
    clean = re.sub(r'\x1b\[[0-?]*[ -/]*[@-~]', '', stderr_text)
    m = re.search(r'tokens\s+used\s*[:\r\n]+\s*([0-9][0-9,]*)', clean, re.IGNORECASE)
    if not m:
        return {}
    total = int(m.group(1).replace(',', ''))
    if total <= 0:
        return {}
    return {'input_tokens': 0, 'output_tokens': 0, 'thinking_tokens': 0, 'cache_read_tokens': 0, 'total_tokens': total}


def parse_codex_jsonl(stdout_text: str) -> tuple[str, str, dict[str, int]]:
    """Parse `codex exec --json` JSONL events into `(thread_id, last_agent_message, usage_dict)`."""
    thread_id = ''
    last_msg = ''
    in_tok = out_tok = think_tok = cache_tok = 0
    for raw_line in (stdout_text or '').splitlines():
        line = raw_line.strip()
        if not line or not line.startswith('{'):
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if not isinstance(ev, dict):
            continue
        ev_type = ev.get('type')
        if ev_type == 'thread.started' and isinstance(ev.get('thread_id'), str):
            thread_id = ev['thread_id'].strip()
        elif ev_type == 'item.completed':
            item = ev.get('item')
            if isinstance(item, dict) and item.get('type') == 'agent_message' and isinstance(item.get('text'), str):
                last_msg = item['text'].strip()
        elif ev_type == 'turn.completed':
            u = ev.get('usage')
            if isinstance(u, dict):
                in_tok += int(u.get('input_tokens') or 0)
                out_tok += int(u.get('output_tokens') or 0)
                think_tok += int(u.get('reasoning_output_tokens') or 0)
                cache_tok += int(u.get('cached_input_tokens') or 0)
    total = in_tok + out_tok
    usage = (
        {
            'input_tokens': in_tok,
            'output_tokens': out_tok,
            'thinking_tokens': think_tok,
            'cache_read_tokens': cache_tok,
            'total_tokens': total,
        }
        if total > 0
        else {}
    )
    return thread_id, last_msg, usage


def parse_antigravity_output(stdout_text: str) -> dict | None:
    """Parse Antigravity CLI output from either `--output-format json` or NDJSON `--output-format stream-json`."""
    raw = (stdout_text or '').strip()
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return parsed
    except ValueError:
        pass
    fallback_conv_id = ''
    result_obj = None
    for line in raw.splitlines():
        s = line.strip()
        if not s or not s.startswith('{'):
            continue
        try:
            ev = json.loads(s)
        except ValueError:
            continue
        if not isinstance(ev, dict):
            continue
        if not fallback_conv_id and isinstance(ev.get('conversation_id'), str) and ev['conversation_id'].strip():
            fallback_conv_id = ev['conversation_id'].strip()
        if ev.get('event') == 'result' and isinstance(ev.get('result'), dict):
            result_obj = dict(ev['result'])
        elif ev.get('event') == 'step_update' and isinstance(ev.get('step_update'), dict):
            cid = str(ev['step_update'].get('conversation_id') or '').strip()
            if cid and not fallback_conv_id:
                fallback_conv_id = cid
    if result_obj is not None:
        if not result_obj.get('conversation_id') and fallback_conv_id:
            result_obj['conversation_id'] = fallback_conv_id
        return result_obj
    return None


def parse_claude_json(stdout_text: str) -> tuple[dict | None, str, str, dict[str, int], int]:
    """Parse `claude -p` output from `--output-format json` or NDJSON `--output-format stream-json`."""
    raw = (stdout_text or '').strip()
    if not raw:
        return None, '', '', {}, 1
    obj = None
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            obj = parsed
        elif isinstance(parsed, list):
            for item in reversed(parsed):
                if isinstance(item, dict) and item.get('type') == 'result':
                    obj = item
                    break
            if obj is None:
                for item in reversed(parsed):
                    if isinstance(item, dict) and 'result' in item:
                        obj = item
                        break
    except ValueError:
        lines = [ln.strip() for ln in raw.splitlines() if ln.strip().startswith('{')]
        objs = []
        for ln in lines:
            try:
                it = json.loads(ln)
            except ValueError:
                continue
            if isinstance(it, dict):
                objs.append(it)
        for item in reversed(objs):
            if item.get('type') == 'result':
                obj = item
                break
        if obj is None:
            for item in reversed(objs):
                if 'result' in item:
                    obj = item
                    break
    if not isinstance(obj, dict):
        return None, '', '', {}, 1
    result_text = str(obj.get('result') or '')
    session_id = str(obj.get('session_id') or '').strip()
    num_turns = int(obj.get('num_turns') or 1)
    raw_u = obj.get('usage') if isinstance(obj.get('usage'), dict) else {}
    in_tok = int(raw_u.get('input_tokens') or 0)
    out_tok = int(raw_u.get('output_tokens') or 0)
    cache_read = int(raw_u.get('cache_read_input_tokens') or raw_u.get('cache_read_tokens') or 0)
    cache_create = int(raw_u.get('cache_creation_input_tokens') or 0)
    total = in_tok + out_tok + cache_read + cache_create
    usage = (
        {
            'input_tokens': in_tok + cache_create,
            'output_tokens': out_tok,
            'thinking_tokens': 0,
            'cache_read_tokens': cache_read,
            'total_tokens': total,
        }
        if total > 0
        else {}
    )
    return obj, result_text, session_id, usage, num_turns


def claude_probe_result(returncode: int, stdout: bytes, stderr: bytes) -> dict:
    raw = stdout.decode(errors='replace')
    obj, result_text, _, _, _ = parse_claude_json(raw)
    if obj is None:
        text = (stderr + stdout).decode(errors='replace')
        low = text.lower()
        if any(tok in low for tok in ('not logged in', 'please run /login', 'authentication', 'sign in', 'unauthorized')):
            detail = 'Chưa đăng nhập Claude Code. Nhấn Đăng nhập và hoàn tất xác thực tài khoản Anthropic.'
        else:
            detail = 'Claude Code không trả kết quả JSON hợp lệ. ' + safe_cli_text(text)
        return {'status': 'error', 'detail': detail}
    is_err = bool(obj.get('is_error'))
    success = returncode == 0 and not is_err and result_text.strip() == 'OK'
    return {
        'status': 'ok' if success else 'error',
        'detail': (
            'Worker đã gọi model thành công'
            if success
            else safe_cli_text(str(result_text or obj.get('error') or stderr.decode(errors='replace') or 'Claude Code chưa hoàn tất phản hồi.'))
        ),
    }

@asynccontextmanager
async def _acquire_gate_briefly(timeout_s: float = 20.0):
    """Wait briefly for concurrent quick control calls (/account, /models, /probe) instead of failing immediately with 409."""
    try:
        await asyncio.wait_for(gate.acquire(), timeout_s)
    except asyncio.TimeoutError:
        raise HTTPException(409, 'Worker đang bận xử lý tác vụ khác; thử lại sau')
    try:
        yield
    finally:
        gate.release()


@app.post('/probe')
async def probe(body: Probe):
    async with _acquire_gate_briefly(20.0):
        provider = os.environ['CLI_PROVIDER']
        if provider == 'codex':
            login = await asyncio.create_subprocess_exec('codex', 'login', 'status', stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            try:
                await asyncio.wait_for(login.communicate(), 10)
            except asyncio.TimeoutError:
                login.kill()
                await login.communicate()
                return {'status': 'error', 'detail': 'Không đọc được phiên Codex; hãy kiểm tra worker.'}
            if login.returncode:
                return {'status': 'error', 'detail': 'Chưa đăng nhập Codex. Mở Worker Manager → Đăng nhập trên worker này, hoàn tất xác thực rồi Kiểm tra lại.'}
        elif provider == 'claude':
            login = await asyncio.create_subprocess_exec('claude', 'auth', 'status', cwd='/opt', stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, start_new_session=True)
            try:
                l_out, _ = await asyncio.wait_for(login.communicate(), 12)
            except asyncio.TimeoutError:
                await stop_model_process(login)
                return {'status': 'error', 'detail': 'Không đọc được phiên Claude Code; hãy kiểm tra worker.'}
            try:
                l_data = json.loads(l_out.decode(errors='replace'))
            except ValueError:
                l_data = {}
            if login.returncode != 0 or not (isinstance(l_data, dict) and l_data.get('loggedIn') is True):
                return {'status': 'error', 'detail': 'Chưa đăng nhập Claude Code. Mở Worker Manager → Đăng nhập trên worker này, hoàn tất xác thực Anthropic rồi Kiểm tra lại.'}
        if body.model and not MODEL_ID.fullmatch(body.model):
            raise HTTPException(422, 'Model ID không hợp lệ')
        prompt = 'Reply with only OK. Do not use tools.'
        if provider == 'codex':
            args = ['codex', 'exec', '--ignore-user-config', '--ephemeral', '--skip-git-repo-check', '--sandbox', 'read-only']
            if body.model:
                args.extend(['--model', body.model])
            args.append(prompt)
        elif provider == 'claude':
            args = [
                'claude', '-p', '--output-format', 'json',
                '--safe-mode', '--strict-mcp-config', '--disable-slash-commands',
                '--no-session-persistence', '--tools', '',
                '--permission-mode', 'plan', '--permission-prompts', 'none',
            ]
            if body.model:
                args.extend(['--model', body.model])
            args.append(prompt)
        else:
            # Probe only from the image-owned runtime folder, never an uploaded project.
            args = ['agy', '--output-format', 'json', '--mode', 'plan', '--print-timeout', '45s']
            if body.model:
                args.extend(['--model', body.model])
            args.extend(['-p', prompt])
        process = await asyncio.create_subprocess_exec(*args, cwd='/opt' if provider in ('antigravity', 'claude') else '/workspace', stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, start_new_session=True)
        try:
            stdout, stderr = await asyncio.wait_for(process.communicate(), 60)
        except asyncio.TimeoutError:
            os.killpg(process.pid, signal.SIGKILL)
            await process.communicate()
            return {'status': 'error', 'detail': 'CLI quá 60 giây. Hãy đăng nhập trong worker và kiểm tra quota.'}
        if provider == 'antigravity':
            return antigravity_probe_result(process.returncode, stdout, stderr)
        if provider == 'claude':
            return claude_probe_result(process.returncode, stdout, stderr)
        success = process.returncode == 0 and 'OK' in stdout.decode(errors='replace')
        return {'status': 'ok' if success else 'error', 'detail': 'Worker đã gọi model thành công' if success else (stderr or stdout).decode(errors='replace')[-700:] or 'CLI không trả lời OK'}


def safe_cli_text(value):
    value = re.sub(r'\x1b\][^\x07]*(?:\x07|\x1b\\)', '', value)
    value = re.sub(r'\x1b\[[0-?]*[ -/]*[@-~]', '', value)
    value = re.sub(r'https?://\S+', '[URL đăng nhập: mở bằng nút Đăng nhập]', value)
    # Do not send credential-shaped strings from upstream diagnostics to the dashboard.
    value = re.sub(r'[A-Za-z0-9_.%/+=:-]{40,}', '[đã ẩn]', value)
    return value[-1800:]


def antigravity_probe_result(returncode, stdout, stderr):
    raw = stdout.decode(errors='replace')
    try:
        result = json.loads(raw)
    except ValueError:
        text = (stderr+stdout).decode(errors='replace')
        detail = 'Chưa đăng nhập Antigravity. Nhấn Đăng nhập và hoàn tất xác thực Google.' if 'authentication' in text.lower() or 'sign in' in text.lower() else 'Antigravity không trả kết quả JSON hợp lệ. ' + safe_cli_text(text)
        return {'status':'error','detail':detail}
    if not isinstance(result, dict):
        return {'status':'error','detail':'Antigravity trả sai định dạng kết quả.'}
    success = returncode == 0 and result.get('status') == 'SUCCESS' and str(result.get('response','')).strip() == 'OK'
    return {'status':'ok' if success else 'error', 'detail':'Worker đã gọi model thành công' if success else safe_cli_text(str(result.get('error') or result.get('response') or 'Antigravity chưa hoàn tất phản hồi.'))}



def normalize_limits(result):
    buckets = result.get('rateLimitsByLimitId') or {'codex': result.get('rateLimits') or {}}
    limits = []
    plan = None
    for key, bucket in buckets.items():
        if not isinstance(bucket, dict):
            continue
        plan = plan or bucket.get('planType')
        for window in ('primary', 'secondary'):
            value = bucket.get(window)
            if not isinstance(value, dict):
                continue
            used = value.get('usedPercent')
            if isinstance(used, bool) or not isinstance(used, (int, float)) or not math.isfinite(used):
                continue
            limits.append({'name': (bucket.get('limitName') or str(key)) + ' · ' + window,
                'used_percent': max(0, min(100, used)),
                'window_minutes': value.get('windowDurationMins'), 'resets_at': value.get('resetsAt')})
    quota = {'status': 'ok' if limits else 'unavailable', 'source': 'Codex app-server',
        'detail': 'Hạn mức tài khoản do OpenAI trả về; dùng chung giữa các worker dùng cùng tài khoản.' if limits else 'Nhà cung cấp chưa trả dữ liệu hạn mức.',
        'limits': limits, 'plan_type': plan}
    # These are authoritative service flags, never derive eligibility from a percentage.
    if 'ordinaryUsageAllowed' in result:
        quota['ordinary_usage_allowed'] = result['ordinaryUsageAllowed']
    return quota

async def codex_account():
    process = await asyncio.create_subprocess_exec('codex', 'app-server', '--listen', 'stdio://',
        cwd='/opt', stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL, start_new_session=True, limit=1024*1024)
    async def request(identifier, method, params=None):
        message = {'id': identifier, 'method': method}
        if params is not None:
            message['params'] = params
        process.stdin.write((json.dumps(message)+'\n').encode())
        await process.stdin.drain()
        while True:
            line = await process.stdout.readline()
            if not line:
                raise RuntimeError('app-server exited')
            payload = json.loads(line)
            if payload.get('id') == identifier and ('result' in payload or 'error' in payload):
                return payload
            # Reject unsolicited RPC requests; no tools or login are authorized here.
            if 'id' in payload and 'method' in payload:
                process.stdin.write((json.dumps({'id':payload['id'],'error':{'code':-32601,'message':'Read-only quota client'}})+'\n').encode())
                await process.stdin.drain()
    authenticated = False
    method = None
    try:
        async def read():
            nonlocal authenticated, method
            hello = await request(1, 'initialize', {'clientInfo':{'name':'ai_worker_manager','title':'AI Worker Manager','version':'0.1.0'}})
            if 'error' in hello:
                raise RuntimeError('initialize rejected')
            process.stdin.write(b'{"method":"initialized"}\n')
            await process.stdin.drain()
            payload = await request(2, 'account/read', {'refreshToken':False})
            if 'error' in payload:
                raise RuntimeError('account read rejected')
            account = (payload.get('result') or {}).get('account') or {}
            authenticated = bool(account)
            method = account.get('type')
            if not authenticated:
                return {'status':'unavailable','source':'Codex app-server','detail':'Chưa đăng nhập Codex.','limits':[]}
            if method not in ('chatgpt', 'chatgptAuthTokens'):
                return {'status':'unavailable','source':'Codex app-server','detail':'Phương thức xác thực này không cung cấp quota ChatGPT.','limits':[]}
            payload = await request(3, 'account/rateLimits/read')
            if 'error' in payload:
                return {'status':'error','source':'Codex app-server','detail':'Không đọc được hạn mức từ OpenAI; thử lại sau.','limits':[]}
            return normalize_limits(payload.get('result') or {})
        quota = await asyncio.wait_for(read(), 22)
    except (asyncio.TimeoutError, RuntimeError, ValueError, OSError):
        quota = {'status':'error','source':'Codex app-server','detail':'Không đọc được hạn mức (timeout hoặc lỗi giao thức); thử lại sau.','limits':[]}
    finally:
        if process.returncode is None:
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(process.communicate(), 3)
            except asyncio.TimeoutError:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                await process.communicate()
    return {'provider':'codex','authenticated':authenticated,'auth_method':method,'checked_at':time.time(),'quota':quota}

@app.get('/account')
async def account():
    async with _acquire_gate_briefly(20.0):
        provider = os.environ['CLI_PROVIDER']
        if provider == 'codex':
            return await codex_account()
        if provider == 'claude':
            return await claude_account()
        return await antigravity_account()


def normalize_claude_rate_limits(usage_resp: dict) -> dict | None:
    """Convert Claude Code CLI `get_usage` rate_limits into normalized Worker Manager quota windows."""
    if not isinstance(usage_resp, dict):
        return None
    rate_limits = usage_resp.get('rate_limits')
    if not isinstance(rate_limits, dict):
        return None
    windows = (
        ('five_hour', 'Claude', '5 giờ', 300),
        ('seven_day', 'Claude', '7 ngày', 10080),
        ('seven_day_opus', 'Claude Opus', '7 ngày', 10080),
        ('seven_day_sonnet', 'Claude Sonnet', '7 ngày', 10080),
    )
    limits = []
    for key, group, win_label, mins in windows:
        bucket = rate_limits.get(key)
        if not isinstance(bucket, dict):
            continue
        raw_val = bucket.get('utilization_precise')
        if isinstance(raw_val, bool) or not isinstance(raw_val, (int, float)) or not math.isfinite(raw_val):
            raw_val = bucket.get('utilization')
        if isinstance(raw_val, bool) or not isinstance(raw_val, (int, float)) or not math.isfinite(raw_val):
            continue
        used = max(0.0, min(100.0, float(raw_val)))
        remaining = round(100.0 - used, 2)
        reset_ts = None
        raw_reset = bucket.get('resets_at')
        if isinstance(raw_reset, (int, float)) and not isinstance(raw_reset, bool) and math.isfinite(raw_reset):
            reset_ts = float(raw_reset)
        elif isinstance(raw_reset, str) and raw_reset.strip():
            try:
                reset_ts = datetime.fromisoformat(raw_reset.strip().replace('Z', '+00:00')).timestamp()
            except ValueError:
                reset_ts = None
        limits.append({
            'name': f'{group} · {win_label}',
            'group': group,
            'window_label': win_label,
            'used_percent': used,
            'remaining_percent': remaining,
            'window_minutes': mins,
            'resets_at': reset_ts,
        })
    if not limits:
        return None
    return {
        'status': 'ok',
        'source': 'Claude Code CLI get_usage',
        'detail': 'Hạn mức tài khoản do Anthropic cung cấp qua Claude Code CLI.',
        'limits': limits,
        'plan_type': usage_resp.get('subscription_type'),
    }


def parse_claude_models_from_init(init_resp: dict) -> list[dict]:
    """Parse live model catalog from Claude Code CLI `initialize` control_response."""
    if not isinstance(init_resp, dict) or not isinstance(init_resp.get('models'), list):
        return []
    raw_models = init_resp['models']
    default_resolved = ''
    for item in raw_models:
        if isinstance(item, dict) and item.get('value') == 'default':
            default_resolved = str(item.get('resolvedModel') or '').strip()
            break
    catalog = []
    seen = set()
    marked_default = False
    for item in raw_models:
        if not isinstance(item, dict):
            continue
        mid = str(item.get('value') or '').strip()
        if not mid or mid == 'default' or mid in seen or not MODEL_ID.fullmatch(mid):
            continue
        seen.add(mid)
        disp = str(item.get('displayName') or mid).strip()
        resolved = str(item.get('resolvedModel') or '').strip()
        label = f'{disp} ({resolved})' if (resolved and resolved != mid and resolved not in disp) else disp
        is_def = False
        if not marked_default and default_resolved and resolved == default_resolved:
            is_def = True
            marked_default = True
        catalog.append({'id': mid, 'name': label[:300], 'is_default': is_def})
    return catalog


async def claude_control_query(include_usage: bool = False) -> tuple[dict, dict | None]:
    """Query Claude Code CLI 0-token SDK control protocol (`initialize` and optional `get_usage`)."""
    process = await asyncio.create_subprocess_exec(
        'claude', '-p',
        '--input-format', 'stream-json',
        '--output-format', 'stream-json',
        '--verbose',
        '--safe-mode',
        '--strict-mcp-config',
        '--disable-slash-commands',
        '--no-session-persistence',
        '--tools', '',
        cwd='/opt',
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        start_new_session=True,
        limit=2 * 1024 * 1024,
    )

    async def send_ctrl(req_id: str, subtype: str):
        msg = {'type': 'control_request', 'request_id': req_id, 'request': {'subtype': subtype}}
        process.stdin.write((json.dumps(msg) + '\n').encode())
        await process.stdin.drain()

    async def wait_ctrl(req_id: str) -> dict:
        while True:
            line = await process.stdout.readline()
            if not line:
                raise RuntimeError('claude control channel exited')
            raw = line.decode(errors='replace').strip()
            if not raw or not raw.startswith('{'):
                continue
            try:
                payload = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(payload, dict) or payload.get('type') != 'control_response':
                continue
            resp = payload.get('response')
            if isinstance(resp, dict) and resp.get('request_id') == req_id:
                if resp.get('subtype') != 'success':
                    raise RuntimeError(str(resp.get('error') or 'control_request rejected'))
                inner = resp.get('response')
                return inner if isinstance(inner, dict) else {}

    try:
        async def run():
            await send_ctrl('init_1', 'initialize')
            init_resp = await wait_ctrl('init_1')
            usage_resp = None
            if include_usage:
                try:
                    await send_ctrl('usage_1', 'get_usage')
                    usage_resp = await wait_ctrl('usage_1')
                except (RuntimeError, ValueError):
                    usage_resp = None
            return init_resp, usage_resp

        return await asyncio.wait_for(run(), 20)
    finally:
        await stop_model_process(process)


async def claude_account():
    process = await asyncio.create_subprocess_exec(
        'claude', 'auth', 'status',
        cwd='/opt',
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=True,
    )
    authenticated = None
    auth_method = None
    email = None
    plan = None
    detail = 'Chưa đọc được trạng thái đăng nhập Claude Code.'
    quota = None
    try:
        stdout, _stderr = await asyncio.wait_for(process.communicate(), 15)
        raw = stdout.decode(errors='replace').strip()
        try:
            data = json.loads(raw)
        except ValueError:
            data = {}
        if isinstance(data, dict) and 'loggedIn' in data:
            authenticated = bool(data.get('loggedIn'))
            if authenticated:
                auth_method = str(data.get('authMethod') or 'claudeai')
                email = data.get('email') or None
                plan = data.get('subscriptionType') or data.get('plan') or None
                who = f' ({email})' if email else ''
                plan_str = f' · gói {plan}' if plan else ''
                detail = f'Đã đăng nhập Claude Code{who}{plan_str}.'
                try:
                    _, usage_resp = await claude_control_query(include_usage=True)
                    quota = normalize_claude_rate_limits(usage_resp)
                except (asyncio.TimeoutError, RuntimeError, ValueError, OSError):
                    quota = None
            else:
                detail = 'Chưa đăng nhập Claude Code. Nhấn Đăng nhập để xác thực tài khoản Anthropic.'
        else:
            authenticated = False if process.returncode != 0 else None
            detail = 'Không đọc được JSON trạng thái từ claude auth status.'
    except asyncio.TimeoutError:
        await stop_model_process(process)
        detail = 'Đọc trạng thái đăng nhập Claude Code quá thời gian; thử lại sau.'
    if not quota:
        quota = {
            'status': 'unavailable',
            'source': 'Claude Code CLI auth status',
            'detail': detail,
            'limits': [],
        }
    payload = {
        'provider': 'claude',
        'authenticated': authenticated,
        'auth_method': auth_method,
        'checked_at': time.time(),
        'quota': quota,
    }
    if email:
        payload['email'] = email
    if plan:
        payload['plan'] = plan
    return payload

async def antigravity_account():
    # /usage is a native CLI quota command, not a model-generation prompt.
    process = await asyncio.create_subprocess_exec('agy', '-p', '/usage', '--output-format', 'json', '--print-timeout', '15s',
        cwd='/opt', stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE, start_new_session=True)
    authenticated = None
    communication = asyncio.create_task(process.communicate())
    try:
        stdout, stderr = await asyncio.wait_for(asyncio.shield(communication), 22)
        raw = stdout.decode(errors='replace')
        try:
            result = json.loads(raw)
        except ValueError:
            result = {}
        auth_needed = any(word in (stderr+stdout).decode(errors='replace').lower() for word in ('authentication required', 'not signed in', 'please sign in'))
        if auth_needed:
            authenticated = False
            detail = 'Chưa đăng nhập Antigravity. Nhấn Đăng nhập để xác thực Google.'
        elif process.returncode == 0 and (isinstance(result, dict) and result.get('status') == 'SUCCESS' or not result and bool(raw.strip()) and any(word in raw.lower() for word in ('quota', 'usage', 'remaining'))):
            authenticated = True
            detail = safe_cli_text(str(result.get('response') or raw)) if isinstance(result,dict) else 'CLI chưa cung cấp quota có cấu trúc.'
        else:
            detail = 'Chưa đọc được hạn mức Antigravity. Mở Đăng nhập, hoàn tất rồi dùng /usage trong CLI.'
    except asyncio.TimeoutError:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        stdout, stderr = await communication
        if b'Authentication required' in stderr+stdout:
            authenticated = False
            detail = 'Chưa đăng nhập Antigravity. Nhấn Đăng nhập để xác thực Google.'
        else:
            detail = 'Đọc hạn mức Antigravity quá thời gian. Có thể xem /usage trong phiên CLI.'
    return {'provider':'antigravity','authenticated':authenticated,'auth_method':'google-oauth' if authenticated else None,'checked_at':time.time(),
        'quota':{'status':'unavailable','source':'Antigravity CLI /usage','detail':detail or 'Chưa có quota dạng số. Có thể xem /usage trong CLI.','limits':[]}}


MODEL_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}\Z')


def parse_antigravity_models(text):
    # `agy models` prints one slug and display name per line. Never parse login
    # prompts or diagnostics as a catalog, and do not infer models from examples.
    text = re.sub(r'\x1b\][^\x07]*(?:\x07|\x1b\\)', '', text)
    text = re.sub(r'\x1b\[[0-?]*[ -/]*[@-~]', '', text)
    models = []
    seen = set()
    for line in text.splitlines():
        match = re.fullmatch(r'\s*([A-Za-z0-9][A-Za-z0-9._:/-]{0,199})(?:\t+| {2,})(\S[^\r\n]*)\s*', line)
        if not match:
            continue
        identifier, name = match.groups()
        # Slugs in this CLI are hyphenated; this also excludes table headers.
        if '-' not in identifier or '://' in identifier or identifier in seen:
            continue
        if any(ord(char) < 32 for char in name) or len(name) > 300:
            continue
        seen.add(identifier)
        models.append({'id':identifier, 'name':name.strip()})
    return models


async def stop_model_process(process):
    if process.returncode is None:
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            await asyncio.wait_for(process.communicate(), 3)
        except asyncio.TimeoutError:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            await process.communicate()


async def codex_models():
    process = await asyncio.create_subprocess_exec('codex', 'app-server', '--listen', 'stdio://',
        cwd='/opt', stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL, start_new_session=True, limit=1024*1024)
    sequence = 0
    async def request(method, params=None):
        nonlocal sequence
        sequence += 1
        identifier = sequence
        payload = {'id':identifier, 'method':method}
        if params is not None:
            payload['params'] = params
        process.stdin.write((json.dumps(payload)+'\n').encode())
        await process.stdin.drain()
        while True:
            line = await process.stdout.readline()
            if not line:
                raise RuntimeError('app-server exited')
            message = json.loads(line)
            if not isinstance(message, dict):
                raise ValueError('Invalid app-server message')
            if message.get('id') == identifier and ('result' in message or 'error' in message):
                if 'error' in message:
                    raise RuntimeError('Model catalog request rejected')
                return message['result']
            if 'id' in message and 'method' in message:
                # This connection is read-only: no tools, login, or approval requests.
                process.stdin.write((json.dumps({'id':message['id'], 'error':{'code':-32601,'message':'Read-only model catalog client'}})+'\n').encode())
                await process.stdin.drain()
    async def read():
        await request('initialize', {'clientInfo':{'name':'ai_worker_manager','title':'AI Worker Manager','version':'0.1.0'}})
        process.stdin.write(b'{"method":"initialized"}\n')
        await process.stdin.drain()
        models = []
        seen = set()
        cursors = set()
        cursor = None
        while True:
            params = {'limit':100, 'includeHidden':False}
            if cursor is not None:
                params['cursor'] = cursor
            page = await request('model/list', params)
            if not isinstance(page, dict) or not isinstance(page.get('data'), list):
                raise ValueError('Invalid model catalog')
            for item in page['data']:
                if not isinstance(item, dict) or item.get('hidden'):
                    continue
                identifier = item.get('model') or item.get('id')
                if not isinstance(identifier, str) or not MODEL_ID.fullmatch(identifier) or identifier in seen:
                    continue
                seen.add(identifier)
                name = item.get('displayName') or identifier
                models.append({'id':identifier, 'name':str(name)[:300], 'is_default':item.get('isDefault') is True})
            cursor = page.get('nextCursor')
            if not cursor:
                return {'models':models, 'source':'Codex app-server model/list'}
            if not isinstance(cursor, str) or cursor in cursors or len(cursors) >= 100:
                raise ValueError('Invalid model pagination')
            cursors.add(cursor)
    try:
        return await asyncio.wait_for(read(), 22)
    finally:
        await stop_model_process(process)


async def antigravity_models():
    process = await asyncio.create_subprocess_exec('agy', 'models', cwd='/opt',
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE, start_new_session=True)
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), 22)
        output = (stderr + stdout).decode(errors='replace').lower()
        if process.returncode != 0 or any(marker in output for marker in ('authentication required', 'not signed in', 'please sign in')):
            raise RuntimeError('Antigravity model catalog unavailable')
        catalog = parse_antigravity_models(stdout.decode(errors='replace'))
        if not catalog:
            raise ValueError('Unknown Antigravity model catalog format')
        return {'models':catalog, 'source':'Antigravity CLI agy models'}
    finally:
        await stop_model_process(process)


async def claude_models():
    process = await asyncio.create_subprocess_exec(
        'claude', 'auth', 'status',
        cwd='/opt',
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=True,
    )
    try:
        stdout, _ = await asyncio.wait_for(process.communicate(), 15)
        try:
            data = json.loads(stdout.decode(errors='replace'))
        except ValueError:
            data = {}
        if process.returncode != 0 or not (isinstance(data, dict) and data.get('loggedIn') is True):
            raise RuntimeError('Claude Code not authenticated')
    finally:
        await stop_model_process(process)
    try:
        init_resp, _ = await claude_control_query(include_usage=False)
        catalog = parse_claude_models_from_init(init_resp)
        if catalog:
            return {'models': catalog, 'source': 'Claude Code CLI initialize'}
    except (asyncio.TimeoutError, RuntimeError, ValueError, OSError):
        pass
    return {
        'models': [
            {'id': 'opus', 'name': 'Claude Opus (Latest Alias)', 'is_default': True},
            {'id': 'sonnet', 'name': 'Claude Sonnet (Latest Alias)', 'is_default': False},
            {'id': 'fable', 'name': 'Claude Fable (Latest Alias)', 'is_default': False},
            {'id': 'haiku', 'name': 'Claude Haiku (Latest Alias)', 'is_default': False},
        ],
        'source': 'Claude Code CLI aliases',
    }


@app.get('/models')
async def models():
    async with _acquire_gate_briefly(20.0):
        try:
            provider = os.environ['CLI_PROVIDER']
            if provider == 'codex':
                return await codex_models()
            if provider == 'antigravity':
                return await antigravity_models()
            if provider == 'claude':
                return await claude_models()
            raise HTTPException(422, 'CLI này chưa hỗ trợ danh sách model')
        except (asyncio.TimeoutError, RuntimeError, ValueError, OSError):
            raise HTTPException(503, 'Chưa đọc được danh sách model từ CLI. Kiểm tra đăng nhập và thử tải lại.')


@app.post('/run')
async def run_prompt(body: RunTask):
    """Execute one bounded read-only structured prompt on the authenticated CLI (with optional native session resume)."""
    if gate.locked():
        raise HTTPException(409, 'Worker đang bận xử lý tác vụ khác; thử lại sau')
    if body.model and not MODEL_ID.fullmatch(body.model):
        raise HTTPException(422, 'Model ID không hợp lệ')
    req_sid = (body.session_id or '').strip()
    if req_sid and not SESSION_ID_RE.fullmatch(req_sid):
        raise HTTPException(422, 'Session ID không hợp lệ')
    async with gate:
        provider = os.environ['CLI_PROVIDER']
        started = time.monotonic()
        # Safely resolve optional screenshot attachments strictly inside /workspaces
        resolved_images: list[Path] = []
        if body.image_rels and os.path.isdir('/workspaces'):
            ws_root = Path('/workspaces').resolve()
            for raw_rel in body.image_rels[:3]:
                rel = str(raw_rel or '').replace('\\', '/').strip().lstrip('/')
                if not rel or '..' in rel.split('/'):
                    continue
                cand = (ws_root / rel).resolve()
                if str(cand).startswith(str(ws_root) + '/') and cand.is_file() and cand.suffix.lower() in ('.png', '.jpg', '.jpeg', '.webp'):
                    resolved_images.append(cand)

        eff_prompt = body.prompt
        run_cwd = '/opt' if provider in ('antigravity', 'claude') else '/workspace'
        if provider in ('antigravity', 'claude') and resolved_images:
            run_cwd = str(resolved_images[0].parent.parent)
            img_list = ', '.join(str(p) for p in resolved_images)
            read_hint = 'Read' if provider == 'claude' else 'read_file'
            eff_prompt = (
                f"[VISUAL QA ATTACHMENT] Trước khi chấm điểm và trả về JSON, hãy dùng công cụ đọc ảnh ({read_hint}) "
                f"để quan sát trực tiếp ảnh chụp màn hình thật của ứng dụng tại: {img_list}\n\n"
                + eff_prompt
            )

        async def _run_once(use_sid: str) -> tuple[int, bytes, bytes, str]:
            output_file = None
            eff_effort = (body.reasoning_effort or '').strip().lower()
            if eff_effort not in ('low', 'medium', 'high', 'xhigh', 'max'):
                eff_effort = ''
            if provider == 'codex':
                import tempfile
                fd, output_file = tempfile.mkstemp(prefix='codex-out-', suffix='.txt', dir='/tmp')
                os.close(fd)
                codex_effort = eff_effort or 'medium'
                if use_sid:
                    args = [
                        'codex', 'exec', 'resume', '--json', '--ignore-user-config',
                        '--skip-git-repo-check', '-c', f'model_reasoning_effort="{codex_effort}"',
                        '-o', output_file,
                    ]
                    for img in resolved_images:
                        args.extend(['-i', str(img)])
                    if body.model:
                        args.extend(['--model', body.model])
                    args.extend([use_sid, '-'])
                else:
                    args = [
                        'codex', 'exec', '--json', '--ignore-user-config',
                        '--skip-git-repo-check', '--sandbox', 'read-only',
                        '-c', f'model_reasoning_effort="{codex_effort}"',
                        '-o', output_file,
                    ]
                    for img in resolved_images:
                        args.extend(['-i', str(img)])
                    if body.model:
                        args.extend(['--model', body.model])
                    args.append('-')
            elif provider == 'antigravity':
                args = [
                    'agy', '--output-format', 'stream-json', '--mode', 'plan',
                    '--disable-slash-commands',
                    '--print-timeout', f'{max(15, body.timeout_seconds - 10)}s',
                ]
                if use_sid:
                    args.extend(['--resume', use_sid])
                if resolved_images:
                    args.append('--dangerously-skip-permissions')
                if body.model:
                    args.extend(['--model', body.model])
            elif provider == 'claude':
                args = [
                    'claude', '-p', '--output-format', 'stream-json',
                    '--verbose', '--include-partial-messages',
                    '--safe-mode', '--strict-mcp-config', '--disable-slash-commands',
                ]
                if resolved_images:
                    args.extend(['--tools', 'Read', '--permission-mode', 'bypassPermissions'])
                else:
                    args.extend(['--tools', '', '--permission-mode', 'plan', '--permission-prompts', 'none'])
                claude_effort = eff_effort or 'medium'
                args.extend(['--effort', claude_effort])
                if use_sid:
                    args.extend(['--resume', use_sid])
                if body.model:
                    args.extend(['--model', body.model])
            else:
                raise HTTPException(422, f'CLI provider không hỗ trợ: {provider}')

            return await _run_subprocess_streaming(
                args=args,
                cwd=run_cwd,
                env=None,
                input_bytes=eff_prompt.encode('utf-8'),
                timeout_seconds=body.timeout_seconds,
                provider=provider,
                model=body.model,
                mode='run',
                execution_id=body.execution_id,
                output_file=output_file,
                timeout_label='CLI',
            )

        used_sid = req_sid
        rc, stdout, stderr, captured_last = await _run_once(used_sid)
        combined_err = (stderr + b'\n' + stdout).decode(errors='replace')
        if rc != 0 and _is_worker_network_error(combined_err):
            keep_sid = used_sid or _extract_partial_session_id(combined_err)
            sid_tag = f'[sid={keep_sid}] ' if keep_sid else ''
            raise HTTPException(503, f'[NETWORK_ERROR] {sid_tag}CLI mất kết nối mạng: ' + safe_cli_text(combined_err))
        # Resilient fallback: ONLY retry fresh if resuming an expired/missing session (never on network/quota errors!)
        if used_sid and rc != 0 and not _is_worker_quota_error(combined_err):
            used_sid = ''
            rc, stdout, stderr, captured_last = await _run_once('')

        elapsed = round(time.monotonic() - started, 2)
        if provider == 'antigravity':
            raw = stdout.decode(errors='replace')
            parsed = parse_antigravity_output(raw)
            if parsed is None:
                raise HTTPException(502, 'Antigravity không trả JSON hợp lệ: ' + safe_cli_text((stderr + stdout).decode(errors='replace')))
            if rc != 0 or not isinstance(parsed, dict) or parsed.get('status') != 'SUCCESS':
                err_msg = str(parsed.get('error') or parsed.get('response') or stderr.decode(errors='replace')) if isinstance(parsed, dict) else raw
                raise HTTPException(502, 'Antigravity lỗi thực thi: ' + safe_cli_text(err_msg))
            raw_usage = parsed.get('usage') if isinstance(parsed.get('usage'), dict) else {}
            usage = {
                'input_tokens': int(raw_usage.get('input_tokens') or 0),
                'output_tokens': int(raw_usage.get('output_tokens') or 0),
                'thinking_tokens': int(raw_usage.get('thinking_tokens') or 0),
                'cache_read_tokens': int(raw_usage.get('cache_read_tokens') or 0),
                'total_tokens': int(raw_usage.get('total_tokens') or 0),
            }
            conv_id = str(parsed.get('conversation_id') or used_sid or '').strip()
            return {
                'status': 'ok',
                'text': str(parsed.get('response') or ''),
                'model': body.model,
                'provider': provider,
                'duration_s': elapsed,
                'usage': usage,
                'session_id': conv_id,
                'resumed': bool(used_sid),
            }

        if provider == 'claude':
            raw = stdout.decode(errors='replace')
            obj, result_text, sid, usage, _ = parse_claude_json(raw)
            if obj is None:
                raise HTTPException(502, 'Claude Code không trả JSON hợp lệ: ' + safe_cli_text((stderr + stdout).decode(errors='replace')))
            if rc != 0 or obj.get('is_error'):
                err_msg = str(result_text or obj.get('error') or stderr.decode(errors='replace'))
                raise HTTPException(502, 'Claude Code lỗi thực thi: ' + safe_cli_text(err_msg))
            return {
                'status': 'ok',
                'text': result_text,
                'model': body.model,
                'provider': provider,
                'duration_s': elapsed,
                'usage': usage,
                'session_id': sid or used_sid,
                'resumed': bool(used_sid),
            }

        stdout_str = stdout.decode(errors='replace')
        thread_id, jsonl_msg, jsonl_usage = parse_codex_jsonl(stdout_str)
        text = captured_last.strip() or jsonl_msg or stdout_str.strip()
        if rc != 0 or not text:
            err_msg = (stderr or stdout).decode(errors='replace')
            raise HTTPException(502, 'Codex lỗi thực thi: ' + safe_cli_text(err_msg))
        return {
            'status': 'ok',
            'text': text,
            'model': body.model,
            'provider': provider,
            'duration_s': elapsed,
            'usage': jsonl_usage or parse_codex_usage(stderr.decode(errors='replace')),
            'session_id': thread_id or used_sid,
            'resumed': bool(used_sid),
        }


@app.post('/run-agentic')
async def run_agentic_task(body: RunAgenticTask):
    """Execute a real multi-turn Agentic CLI coding session directly inside an isolated Git worktree (with native session resume)."""
    if gate.locked():
        raise HTTPException(409, 'Worker đang bận xử lý tác vụ khác; thử lại sau')
    if body.model and not MODEL_ID.fullmatch(body.model):
        raise HTTPException(422, 'Model ID không hợp lệ')
    req_sid = (body.session_id or '').strip()
    if req_sid and not SESSION_ID_RE.fullmatch(req_sid):
        raise HTTPException(422, 'Session ID không hợp lệ')

    workspaces_root = Path('/workspaces').resolve()
    if not workspaces_root.is_dir():
        raise HTTPException(501, 'Worker chưa gắn volume /workspaces cho Agentic Coding')
    rel = body.workdir_rel.replace('\\', '/').strip().lstrip('/')
    if not rel or '..' in rel.split('/'):
        raise HTTPException(422, 'workdir_rel không hợp lệ')
    target_dir = (workspaces_root / rel).resolve()
    if not str(target_dir).startswith(str(workspaces_root) + '/') or not target_dir.is_dir():
        raise HTTPException(404, f'Không tìm thấy thư mục worktree: {rel}')

    async with gate:
        provider = os.environ['CLI_PROVIDER']
        started = time.monotonic()
        proj_root = rel.split('/')[0]
        child_env = {
            **os.environ,
            'PYTHONDONTWRITEBYTECODE': '1',
            'PYTHONUNBUFFERED': '1',
            'PYTHONPATH': f'.:/workspaces/{proj_root}/.py_deps',
            'ALLOW_NETWORK_INSTALL': '1' if body.allow_network else '0',
        }

        async def _run_agentic_once(use_sid: str) -> tuple[int, bytes, bytes, str]:
            output_file = None
            eff_effort = (body.reasoning_effort or '').strip().lower()
            if eff_effort not in ('low', 'medium', 'high', 'xhigh', 'max'):
                eff_effort = ''
            if provider == 'codex':
                import tempfile
                fd, output_file = tempfile.mkstemp(prefix='codex-agentic-', suffix='.txt', dir='/tmp')
                os.close(fd)
                if use_sid:
                    args = [
                        'codex', 'exec', 'resume', '--json', '--skip-git-repo-check',
                        '-o', output_file,
                    ]
                    if eff_effort:
                        args.extend(['-c', f'model_reasoning_effort="{eff_effort}"'])
                    if body.allow_network:
                        args.extend(['-c', 'sandbox_workspace_write.network_access=true'])
                    if body.model:
                        args.extend(['--model', body.model])
                    args.extend([use_sid, '-'])
                else:
                    args = [
                        'codex', 'exec', '--json', '--approve-for-me', '--skip-git-repo-check',
                        '--sandbox', 'workspace-write', '-C', str(target_dir),
                        '-o', output_file,
                    ]
                    if eff_effort:
                        args.extend(['-c', f'model_reasoning_effort="{eff_effort}"'])
                    if body.allow_network:
                        args.extend(['-c', 'sandbox_workspace_write.network_access=true'])
                    if body.model:
                        args.extend(['--model', body.model])
                    args.append('-')
            elif provider == 'antigravity':
                args = [
                    'agy', '--output-format', 'stream-json', '--mode', 'auto',
                    '--dangerously-skip-permissions', '--disable-slash-commands',
                    '--print-timeout', f'{max(30, body.timeout_seconds - 15)}s',
                ]
                if use_sid:
                    args.extend(['--resume', use_sid])
                if body.model:
                    args.extend(['--model', body.model])
            elif provider == 'claude':
                args = [
                    'claude', '-p', '--output-format', 'stream-json',
                    '--verbose', '--include-partial-messages',
                    '--safe-mode', '--strict-mcp-config', '--disable-slash-commands',
                    '--permission-mode', 'bypassPermissions',
                ]
                if eff_effort:
                    args.extend(['--effort', eff_effort])
                if use_sid:
                    args.extend(['--resume', use_sid])
                if body.model:
                    args.extend(['--model', body.model])
            else:
                raise HTTPException(422, f'CLI provider không hỗ trợ Agentic mode: {provider}')

            return await _run_subprocess_streaming(
                args=args,
                cwd=str(target_dir),
                env=child_env,
                input_bytes=body.prompt.encode('utf-8'),
                timeout_seconds=body.timeout_seconds,
                provider=provider,
                model=body.model,
                mode='agentic_workspace',
                execution_id=body.execution_id,
                output_file=output_file,
                timeout_label='Agentic CLI',
            )

        used_sid = req_sid
        rc, stdout, stderr, captured_last = await _run_agentic_once(used_sid)
        combined_err = (stderr + b'\n' + stdout).decode(errors='replace')
        if rc != 0 and _is_worker_network_error(combined_err):
            keep_sid = used_sid or _extract_partial_session_id(combined_err)
            sid_tag = f'[sid={keep_sid}] ' if keep_sid else ''
            raise HTTPException(503, f'[NETWORK_ERROR] {sid_tag}Agentic CLI mất kết nối mạng: ' + safe_cli_text(combined_err))
        # Only drop session_id and retry fresh when the session itself is expired/invalid — NEVER on network/quota drops!
        if used_sid and rc != 0 and not _is_worker_quota_error(combined_err):
            used_sid = ''
            rc, stdout, stderr, captured_last = await _run_agentic_once('')

        elapsed = round(time.monotonic() - started, 2)
        if provider == 'antigravity':
            raw = stdout.decode(errors='replace')
            parsed = parse_antigravity_output(raw)
            if parsed is None:
                raise HTTPException(502, 'Antigravity Agentic không trả JSON hợp lệ: ' + safe_cli_text((stderr + stdout).decode(errors='replace')))
            if rc != 0 or not isinstance(parsed, dict) or parsed.get('status') != 'SUCCESS':
                err_msg = str(parsed.get('error') or parsed.get('response') or stderr.decode(errors='replace')) if isinstance(parsed, dict) else raw
                raise HTTPException(502, 'Antigravity Agentic lỗi thực thi: ' + safe_cli_text(err_msg))
            raw_usage = parsed.get('usage') if isinstance(parsed.get('usage'), dict) else {}
            usage = {
                'input_tokens': int(raw_usage.get('input_tokens') or 0),
                'output_tokens': int(raw_usage.get('output_tokens') or 0),
                'thinking_tokens': int(raw_usage.get('thinking_tokens') or 0),
                'cache_read_tokens': int(raw_usage.get('cache_read_tokens') or 0),
                'total_tokens': int(raw_usage.get('total_tokens') or 0),
            }
            conv_id = str(parsed.get('conversation_id') or used_sid or '').strip()
            return {
                'status': 'ok',
                'text': str(parsed.get('response') or '').strip() or 'Agentic Coding hoàn tất cập nhật mã nguồn trong worktree.',
                'model': body.model,
                'provider': provider,
                'duration_s': elapsed,
                'usage': usage,
                'num_turns': int(parsed.get('num_turns') or 1),
                'mode': 'agentic_workspace',
                'session_id': conv_id,
                'resumed': bool(used_sid),
            }

        if provider == 'claude':
            raw = stdout.decode(errors='replace')
            obj, result_text, sid, usage, num_turns = parse_claude_json(raw)
            if obj is None:
                raise HTTPException(502, 'Claude Code Agentic không trả JSON hợp lệ: ' + safe_cli_text((stderr + stdout).decode(errors='replace')))
            if rc != 0 or obj.get('is_error'):
                err_msg = str(result_text or obj.get('error') or stderr.decode(errors='replace'))
                raise HTTPException(502, 'Claude Code Agentic lỗi thực thi: ' + safe_cli_text(err_msg))
            return {
                'status': 'ok',
                'text': result_text.strip() or 'Claude Code Agentic hoàn tất cập nhật mã nguồn trong worktree.',
                'model': body.model,
                'provider': provider,
                'duration_s': elapsed,
                'usage': usage,
                'num_turns': num_turns,
                'mode': 'agentic_workspace',
                'session_id': sid or used_sid,
                'resumed': bool(used_sid),
            }

        stdout_str = stdout.decode(errors='replace')
        thread_id, jsonl_msg, jsonl_usage = parse_codex_jsonl(stdout_str)
        text = captured_last.strip() or jsonl_msg or stdout_str.strip()
        if rc != 0:
            err_msg = (stderr or stdout).decode(errors='replace')
            raise HTTPException(502, 'Codex Agentic lỗi thực thi: ' + safe_cli_text(err_msg))
        return {
            'status': 'ok',
            'text': text or 'Codex Agentic hoàn tất cập nhật mã nguồn trong worktree.',
            'model': body.model,
            'provider': provider,
            'duration_s': elapsed,
            'usage': jsonl_usage or parse_codex_usage(stderr.decode(errors='replace')),
            'num_turns': 1,
            'mode': 'agentic_workspace',
            'session_id': thread_id or used_sid,
            'resumed': bool(used_sid),
        }
