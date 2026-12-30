import asyncio
import json
import math
from datetime import datetime
import os
import re
import sqlite3
import socket
import threading
import time
import uuid
from pathlib import Path
import docker
import requests
import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

DATA = Path(os.environ.get('MANAGER_DATA', '/data'))
DATA.mkdir(exist_ok=True)
LABEL = 'ai-orchestrator.managed'
NETWORK = os.environ.get('WORKER_NETWORK', 'ai-orchestrator-workers')
ORCHESTRATOR_URL = os.environ.get('ORCHESTRATOR_INTERNAL_URL', 'http://web:8040').rstrip('/')
TEMPLATES = {
    'codex': ('ai-orchestrator-codex:latest', '/home/node/.codex', ['codex', 'login', '--device-auth']),
    'antigravity': ('ai-orchestrator-antigravity:latest', '/home/node', ['agy']),
    'claude': ('ai-orchestrator-claude:latest', '/home/node', ['claude', 'auth', 'login']),
}
FLUTTER_SDK_VOLUME = 'ai-orchestrator-flutter-sdk'
FLUTTER_CACHE_VOLUME = 'ai-orchestrator-flutter-cache'
FLUTTER_SANDBOX_IMAGE = 'ai-orchestrator-sandbox-flutter:latest'
WORKER_BASE_PATH = '/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin'
_flutter_seed_lock = threading.Lock()
client = docker.from_env()
app = FastAPI(title='AI Worker Manager')
lock = threading.RLock()
sessions = {}
_worker_async_locks: dict[str, asyncio.Lock] = {}


def _worker_lock(wid: str) -> asyncio.Lock:
    lk = _worker_async_locks.get(wid)
    if lk is None:
        lk = asyncio.Lock()
        _worker_async_locks[wid] = lk
    return lk


async def _request_worker_serialized(
    wid: str,
    method: str,
    url: str,
    *,
    timeout: float = 30.0,
    json_body: dict | None = None,
    max_409_retries: int = 4,
) -> httpx.Response:
    """Serialize control-plane calls (/account, /models, /probe) per worker and retry brief 409 locks cleanly."""
    async with _worker_lock(wid):
        last_resp: httpx.Response | None = None
        async with httpx.AsyncClient(timeout=timeout) as http:
            for attempt in range(max_409_retries + 1):
                if method.upper() == 'GET':
                    resp = await http.get(url)
                else:
                    resp = await http.post(url, json=json_body)
                if resp.status_code != 409 or attempt == max_409_retries:
                    return resp
                last_resp = resp
                await asyncio.sleep(1.5 * (attempt + 1))
        assert last_resp is not None
        return last_resp
def db():
    c = sqlite3.connect(DATA / 'manager.db', timeout=15.0)
    c.row_factory = sqlite3.Row
    c.execute('PRAGMA journal_mode=WAL')
    c.execute('PRAGMA busy_timeout=5000')
    return c
with db() as c:
    c.execute('CREATE TABLE IF NOT EXISTS workers (id TEXT PRIMARY KEY, name TEXT, provider TEXT, container_id TEXT, volume TEXT, status TEXT, detail TEXT, checked REAL)')
    c.execute('CREATE TABLE IF NOT EXISTS worker_accounts (worker_id TEXT PRIMARY KEY, payload TEXT NOT NULL, checked REAL NOT NULL)')
    c.execute("CREATE TABLE IF NOT EXISTS worker_models (worker_id TEXT PRIMARY KEY, catalog TEXT NOT NULL DEFAULT '[]', fetched REAL, selected_model TEXT NOT NULL DEFAULT '')")


async def _startup_refresh_worker_accounts():
    """After Manager starts/restarts, seed shared Flutter SDK volume (if image present) and re-sync /account."""
    await asyncio.sleep(3.0)
    try:
        await asyncio.to_thread(_ensure_flutter_sdk_volume_seeded)
    except Exception:
        pass
    try:
        with db() as c:
            rows = [dict(r) for r in c.execute('SELECT * FROM workers')]
    except Exception:
        return
    for r in rows:
        wid = r.get('id') or ''
        if not wid or sessions.get(wid, {}).get('active'):
            continue
        try:
            obj = container(r)
            if obj.status != 'running':
                continue
            resp = await _request_worker_serialized(wid, 'GET', f'http://{obj.name}:8090/account', timeout=25, max_409_retries=1)
            if resp.status_code != 200:
                continue
            acc = normalize_account(resp.json())
            with db() as c:
                c.execute('INSERT OR REPLACE INTO worker_accounts VALUES (?,?,?)', (wid, json.dumps(acc, ensure_ascii=False), time.time()))
                # Also sync worker status if account explicitly reports authenticated while DB still says untested/error
                if acc.get('authenticated') and (r.get('status') in ('untested', 'error', '')):
                    email = acc.get('email') or acc.get('plan') or 'Authenticated'
                    c.execute(
                        'UPDATE workers SET status=?, detail=?, checked=? WHERE id=?',
                        ('ok', f'Đã xác thực ({email})', time.time(), wid),
                    )
        except Exception:
            continue


_health_fail_counts: dict[str, int] = {}


async def _worker_health_watchdog():
    """Periodic 45s health watchdog: auto-restart exited worker containers (preserving auth volumes) & flag unresponsive workers."""
    await asyncio.sleep(15.0)
    while True:
        try:
            with db() as c:
                rows = [dict(r) for r in c.execute('SELECT * FROM workers')]
            for r in rows:
                wid = r.get('id') or ''
                if not wid or sessions.get(wid, {}).get('active'):
                    continue
                try:
                    obj = container(r)
                    obj.reload()
                    if obj.status in ('exited', 'created'):
                        try:
                            obj.start()
                            await asyncio.sleep(2.0)
                            obj.reload()
                            with db() as c:
                                c.execute(
                                    'UPDATE workers SET detail=?, checked=? WHERE id=?',
                                    ('Watchdog tự khởi động lại container worker', time.time(), wid),
                                )
                        except Exception:
                            pass
                    if obj.status != 'running':
                        _health_fail_counts[wid] = _health_fail_counts.get(wid, 0) + 1
                        continue
                    async with httpx.AsyncClient(timeout=6.0) as http:
                        resp = await http.get(f'http://{obj.name}:8090/health')
                    if resp.status_code == 200:
                        _health_fail_counts[wid] = 0
                        if r.get('status') == 'error' and 'Watchdog:' in str(r.get('detail') or ''):
                            with db() as c:
                                c.execute(
                                    'UPDATE workers SET status=?, detail=?, checked=? WHERE id=?',
                                    ('ok', 'Worker đã hồi phục (Watchdog)', time.time(), wid),
                                )
                    else:
                        fails = _health_fail_counts.get(wid, 0) + 1
                        _health_fail_counts[wid] = fails
                        if fails >= 2:
                            with db() as c:
                                c.execute(
                                    'UPDATE workers SET status=?, detail=?, checked=? WHERE id=?',
                                    ('error', f'Watchdog: /health trả HTTP {resp.status_code}', time.time(), wid),
                                )
                except Exception as exc:
                    fails = _health_fail_counts.get(wid, 0) + 1
                    _health_fail_counts[wid] = fails
                    if fails >= 2:
                        try:
                            with db() as c:
                                c.execute(
                                    'UPDATE workers SET status=?, detail=?, checked=? WHERE id=?',
                                    ('error', f'Watchdog: không kết nối được worker ({str(exc)[:120]})', time.time(), wid),
                                )
                        except Exception:
                            pass
        except asyncio.CancelledError:
            raise
        except Exception:
            pass
        await asyncio.sleep(45.0)


@app.on_event('startup')
async def _on_manager_startup():
    asyncio.create_task(_startup_refresh_worker_accounts())
    asyncio.create_task(_worker_health_watchdog())

@app.middleware('http')
async def origin_check(request: Request, call_next):
    from urllib.parse import urlsplit
    origin = request.headers.get('origin')
    if request.method not in ('GET', 'HEAD') and origin and urlsplit(origin).netloc != request.headers.get('host'):
        return JSONResponse({'detail': 'Origin không hợp lệ'}, status_code=403)
    return await call_next(request)

@app.exception_handler(requests.exceptions.RequestException)
@app.exception_handler(docker.errors.DockerException)
async def docker_error(request, exc):
    return JSONResponse({'detail': 'Lỗi Docker: ' + str(exc)[:500]}, status_code=503)

def worker(wid):
    with db() as c:
        row = c.execute('SELECT * FROM workers WHERE id=?', (wid,)).fetchone()
    if not row:
        raise HTTPException(404, 'Không tìm thấy worker')
    return dict(row)
def container(row):
    try:
        obj = client.containers.get(row['container_id'])
    except docker.errors.NotFound:
        # Auto-heal if container was recreated with the same deterministic name after an image upgrade
        try:
            obj = client.containers.get('ai-worker-' + row['id'])
            if obj.labels.get(LABEL) == row['id']:
                with db() as c:
                    c.execute('UPDATE workers SET container_id=? WHERE id=?', (obj.id, row['id']))
                row['container_id'] = obj.id
                return obj
        except docker.errors.NotFound:
            pass
        raise HTTPException(409, 'Container đã mất; xóa worker và tạo lại')
    if obj.labels.get(LABEL) != row['id']:
        raise HTTPException(409, 'Container không thuộc worker này')
    return obj
def close(wid):
    s = sessions.pop(wid, None)
    if s:
        try:
            s['socket']._sock.shutdown(socket.SHUT_RDWR)
            s['socket'].close()
        except OSError:
            pass

def normalize_account(account):
    """Convert only recognized native Antigravity /usage rows, never estimate quota."""
    if not account or account.get('provider') != 'antigravity':
        return account
    result = dict(account)
    quota = dict(account.get('quota') or {})
    if quota.get('limits'):
        return account
    pattern = r'([A-Za-z][A-Za-z0-9 &/+()._-]*?)\s+(Weekly|Five Hour)\s+Limit Remaining\s+([0-9]+(?:\.[0-9]+)?)%\s+(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2}))'
    limits = {}
    for group, window, percentage, reset in re.findall(pattern, quota.get('detail',''), flags=re.I):
        remaining = float(percentage)
        if not math.isfinite(remaining) or not 0 <= remaining <= 100:
            continue
        try:
            timestamp = datetime.fromisoformat(reset.replace('Z','+00:00')).timestamp()
        except ValueError:
            continue
        weekly = window.lower() == 'weekly'
        group = group.strip()
        limits[(group, weekly)] = {'name': group, 'group': group, 'window_label':'7 ngày' if weekly else '5 giờ',
            'remaining_percent': remaining, 'used_percent': 100-remaining,
            'window_minutes': 10080 if weekly else 300, 'resets_at': timestamp}
    if limits:
        quota.update(status='ok', limits=list(limits.values()), detail='Hạn mức còn lại do Antigravity CLI cung cấp.')
        result['quota'] = quota
    return result

@app.get('/')
def index():
    return FileResponse(Path(__file__).with_name('index.html'), headers={'Cache-Control':'no-store'})
@app.get('/api/workers')
def workers():
    with db() as c:
        rows = [dict(r) for r in c.execute('SELECT * FROM workers')]
        accounts = {r['worker_id']: normalize_account(json.loads(r['payload'])) for r in c.execute('SELECT * FROM worker_accounts')}
        selected = {r['worker_id']: r['selected_model'] for r in c.execute('SELECT worker_id,selected_model FROM worker_models')}
    for r in rows:
        try:
            r['container_status'] = container(r).status
        except HTTPException:
            r['container_status'] = 'missing'
        except (docker.errors.DockerException, requests.exceptions.RequestException):
            r['container_status'] = 'unavailable'
        r['login_active'] = bool(sessions.get(r['id'], {}).get('active'))
        r['account'] = accounts.get(r['id'])
        r['selected_model'] = selected.get(r['id'], '')
    return rows
class Create(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    provider: str
def _ensure_flutter_sdk_volume_seeded() -> bool:
    """Idempotently seed shared Flutter SDK + Pub cache volumes from `ai-orchestrator-sandbox-flutter:latest`."""
    with _flutter_seed_lock:
        try:
            client.images.get(FLUTTER_SANDBOX_IMAGE)
        except docker.errors.ImageNotFound:
            return False
        except Exception:
            return False
        for vol_name in (FLUTTER_SDK_VOLUME, FLUTTER_CACHE_VOLUME):
            try:
                client.volumes.get(vol_name)
            except docker.errors.NotFound:
                try:
                    client.volumes.create(vol_name, driver='local')
                except docker.errors.APIError:
                    pass
        sid = uuid.uuid4().hex
        # Native Docker named-volume initialization: mounting an EMPTY volume at `/sdks/flutter`
        # causes Docker Engine itself to copy `/sdks/flutter` (with uid=1000 ownership!) from
        # `ai-orchestrator-sandbox-flutter:latest` into the volume — completely unprivileged!
        seed_cmd = (
            'test -x /sdks/flutter/bin/flutter && '
            '( [ -d /flutter-cache/pub-cache ] || cp -an /opt/flutter_seed_cache/. /flutter-cache/ 2>/dev/null || true )'
        )
        seeder = None
        try:
            seeder = client.containers.create(
                FLUTTER_SANDBOX_IMAGE,
                name=f'ai-sdk-seed-{sid[:12]}',
                user='1000',
                working_dir='/workspaces',
                command=['/bin/sh', '-lc', seed_cmd],
                labels={'ai-orchestrator.sandbox': sid, 'ai-orchestrator.sandbox.mode': 'seed_sdk'},
                volumes={
                    FLUTTER_SDK_VOLUME: {'bind': '/sdks/flutter', 'mode': 'rw'},
                    FLUTTER_CACHE_VOLUME: {'bind': '/flutter-cache', 'mode': 'rw'},
                },
                network_mode='none',
                cap_drop=['ALL'],
                security_opt=['no-new-privileges:true'],
                mem_limit='1g',
                pids_limit=128,
            )
            seeder.start()
            res = seeder.wait(timeout=180)
            return int((res or {}).get('StatusCode', 1)) == 0
        except Exception:
            return False
        finally:
            if seeder is not None:
                try:
                    seeder.remove(force=True)
                except Exception:
                    pass


def _build_worker_create_kwargs(
    wid: str,
    provider: str,
    image: str,
    volume_name: str,
    directory: str,
    *,
    include_flutter: bool,
) -> dict:
    env = {
        'CLI_PROVIDER': provider,
        'NO_BROWSER': 'true',
        'GIT_CONFIG_COUNT': '1',
        'GIT_CONFIG_KEY_0': 'safe.directory',
        'GIT_CONFIG_VALUE_0': '*',
        **({'SSH_CONNECTION': '127.0.0.1 1 127.0.0.1 22'} if provider == 'antigravity' else {}),
    }
    volumes = {
        volume_name: {'bind': directory, 'mode': 'rw'},
        'ai-orchestrator-workspaces': {'bind': '/workspaces', 'mode': 'rw'},
    }
    if include_flutter:
        volumes[FLUTTER_SDK_VOLUME] = {'bind': '/sdks/flutter', 'mode': 'rw'}
        volumes[FLUTTER_CACHE_VOLUME] = {'bind': '/flutter-cache', 'mode': 'rw'}
        env.update({
            'FLUTTER_HOME': '/sdks/flutter',
            'PUB_CACHE': '/flutter-cache/pub-cache',
            'FLUTTER_SUPPRESS_ANALYTICS': 'true',
            'CI': 'true',
            'PATH': f'/sdks/flutter/bin:/sdks/flutter/bin/cache/dart-sdk/bin:{WORKER_BASE_PATH}',
        })
    return {
        'name': 'ai-worker-' + wid,
        'labels': {LABEL: wid},
        'environment': env,
        'volumes': volumes,
        'network': NETWORK,
        'cap_drop': ['ALL'],
        'security_opt': ['no-new-privileges:true'],
        'mem_limit': '3g',
        'pids_limit': 384,
        'restart_policy': {'Name': 'unless-stopped'},
        'log_config': docker.types.LogConfig(type='json-file', config={'max-size': '5m', 'max-file': '2'}),
    }


@app.post('/api/workers', status_code=201)
def create(body: Create):
    if body.provider not in TEMPLATES:
        raise HTTPException(422, 'Chỉ hỗ trợ Codex, Antigravity hoặc Claude Code')
    include_flutter = _ensure_flutter_sdk_volume_seeded()
    with lock:
        wid = uuid.uuid4().hex
        image, directory, _ = TEMPLATES[body.provider]
        try:
            client.images.get(image)
        except docker.errors.ImageNotFound:
            raise HTTPException(
                409,
                f'Chưa build ảnh Docker cho {body.provider} ({image}). '
                f'Hãy chạy: docker compose --profile images build {body.provider} (thêm sudo trên Linux nếu cần) rồi thử lại.',
            )
        volume_name = 'ai-worker-' + wid + '-auth'
        volume = client.volumes.create(volume_name, labels={LABEL: wid})
        obj = None
        try:
            kw = _build_worker_create_kwargs(
                wid, body.provider, image, volume_name, directory, include_flutter=include_flutter
            )
            obj = client.containers.create(image, **kw)
            obj.start()
            with db() as c:
                c.execute('INSERT INTO workers VALUES (?,?,?,?,?,?,?,?)',(wid,body.name.strip(),body.provider,obj.id,volume_name,'untested','Chưa kiểm tra',None))
        except Exception:
            if obj:
                obj.remove(force=True)
            volume.remove()
            raise
    return worker(wid)


@app.post('/api/workers/recreate-all')
def recreate_all_workers():
    """Recreate all managed CLI workers to attach the shared Flutter SDK volume while preserving 100% of auth volumes."""
    include_flutter = _ensure_flutter_sdk_volume_seeded()
    recreated: list[str] = []
    skipped: list[dict] = []
    with lock:
        with db() as c:
            rows = [dict(r) for r in c.execute('SELECT * FROM workers ORDER BY name')]
        for r in rows:
            wid = r['id']
            if sessions.get(wid, {}).get('active'):
                skipped.append({'id': wid, 'name': r['name'], 'reason': 'interactive_login_active'})
                continue
            image, directory, _ = TEMPLATES[r['provider']]
            try:
                client.images.get(image)
            except docker.errors.ImageNotFound:
                skipped.append({'id': wid, 'name': r['name'], 'reason': f'missing_image:{image}'})
                continue
            old_name = 'ai-worker-' + wid
            for ref in (r.get('container_id'), old_name):
                if not ref:
                    continue
                try:
                    old_obj = client.containers.get(ref)
                    old_obj.remove(force=True)
                except docker.errors.NotFound:
                    pass
                except Exception:
                    pass
            # Wait briefly until Docker releases container name
            for _ in range(15):
                try:
                    client.containers.get(old_name)
                    time.sleep(0.2)
                except docker.errors.NotFound:
                    break
            kw = _build_worker_create_kwargs(
                wid, r['provider'], image, r['volume'], directory, include_flutter=include_flutter
            )
            new_obj = client.containers.create(image, **kw)
            new_obj.start()
            with db() as c:
                c.execute('UPDATE workers SET container_id=? WHERE id=?', (new_obj.id, wid))
            recreated.append(r['name'])
    return {'ok': True, 'flutter_mounted': include_flutter, 'recreated': recreated, 'skipped': skipped}

class WorkerRunRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=300000)
    timeout_seconds: int = Field(default=900, ge=15, le=7200)
    execution_id: str = Field(default='', max_length=64)
    image_rels: list[str] = Field(default_factory=list, max_length=4)
    session_id: str = Field(default='', max_length=128)
    reasoning_effort: str = Field(default='', max_length=24)
    allow_network: bool = False


class WorkerAgenticRunRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=300000)
    workdir_rel: str = Field(min_length=1, max_length=300)
    timeout_seconds: int = Field(default=3600, ge=30, le=7200)
    execution_id: str = Field(default='', max_length=64)
    session_id: str = Field(default='', max_length=128)
    reasoning_effort: str = Field(default='', max_length=24)
    allow_network: bool = False


async def _restart_and_wait_ready(obj) -> bool:
    await asyncio.to_thread(obj.restart, timeout=2)
    deadline = time.monotonic() + 15
    async with httpx.AsyncClient(timeout=2) as http:
        while time.monotonic() < deadline:
            try:
                resp = await http.get(f'http://{obj.name}:8090/health')
                if resp.status_code == 200 and resp.json().get('ready'):
                    return True
            except (httpx.HTTPError, ValueError):
                pass
            await asyncio.sleep(0.4)
    return False


@app.post('/api/workers/{wid}/cancel/{execution_id}')
async def cancel_worker_execution(wid: str, execution_id: str):
    row = worker(wid)
    obj = container(row)
    if obj.status != 'running':
        return {'ok': True, 'found': False, 'stopped': True}
    try:
        async with httpx.AsyncClient(timeout=10) as http:
            r = await http.post(f'http://{obj.name}:8090/cancel/{execution_id}')
            if r.status_code == 200:
                return r.json()
            if r.status_code == 404:
                # Worker container runs older protocol (<2.6): restart cleanly and WAIT until /health ready!
                ready = await _restart_and_wait_ready(obj)
                return {'ok': True, 'found': True, 'stopped': True, 'restarted': True, 'ready': ready}
            return {'ok': False, 'found': False, 'stopped': False, 'status_code': r.status_code}
    except httpx.HTTPError:
        ready = await _restart_and_wait_ready(obj)
        return {'ok': True, 'found': True, 'stopped': True, 'restarted': True, 'ready': ready}


@app.post('/api/workers/{wid}/run-agentic')
async def run_agentic_on_worker(wid: str, body: WorkerAgenticRunRequest):
    row = worker(wid)
    obj = container(row)
    if obj.status != 'running':
        raise HTTPException(409, 'Khởi động worker trước')
    if sessions.get(wid, {}).get('active'):
        raise HTTPException(409, 'Hoàn tất phiên đăng nhập trước khi giao việc cho worker')
    with db() as c:
        preference = c.execute('SELECT selected_model FROM worker_models WHERE worker_id=?', (wid,)).fetchone()
    selected_model = preference['selected_model'] if preference else ''
    try:
        async with httpx.AsyncClient(timeout=body.timeout_seconds + 25) as http:
            response = await http.post(
                'http://' + obj.name + ':8090/run-agentic',
                json={
                    'prompt': body.prompt,
                    'workdir_rel': body.workdir_rel,
                    'model': selected_model,
                    'timeout_seconds': body.timeout_seconds,
                    'execution_id': body.execution_id,
                    'session_id': body.session_id,
                    'reasoning_effort': body.reasoning_effort,
                    'allow_network': bool(body.allow_network),
                },
            )
            if response.status_code != 200:
                try:
                    detail = response.json().get('detail', response.text[:500])
                except ValueError:
                    detail = response.text[:500]
                raise HTTPException(response.status_code, detail)
            result = response.json()
    except httpx.HTTPError as exc:
        raise HTTPException(503, f'Worker không phản hồi hoặc quá thời gian: {type(exc).__name__}')
    return {**result, 'worker_id': wid, 'worker_name': row['name'], 'model': selected_model or result.get('model') or 'CLI default'}


@app.post('/api/workers/{wid}/run')
async def run_on_worker(wid: str, body: WorkerRunRequest):
    row = worker(wid)
    obj = container(row)
    if obj.status != 'running':
        raise HTTPException(409, 'Khởi động worker trước')
    if sessions.get(wid, {}).get('active'):
        raise HTTPException(409, 'Hoàn tất phiên đăng nhập trước khi giao việc cho worker')
    with db() as c:
        preference = c.execute('SELECT selected_model FROM worker_models WHERE worker_id=?', (wid,)).fetchone()
    selected_model = preference['selected_model'] if preference else ''
    try:
        async with httpx.AsyncClient(timeout=body.timeout_seconds + 20) as http:
            response = await http.post(
                'http://' + obj.name + ':8090/run',
                json={
                    'prompt': body.prompt,
                    'model': selected_model,
                    'timeout_seconds': body.timeout_seconds,
                    'execution_id': body.execution_id,
                    'image_rels': body.image_rels,
                    'session_id': body.session_id,
                    'reasoning_effort': body.reasoning_effort,
                    'allow_network': bool(body.allow_network),
                },
            )
            if response.status_code != 200:
                try:
                    detail = response.json().get('detail', response.text[:500])
                except ValueError:
                    detail = response.text[:500]
                raise HTTPException(response.status_code, detail)
            result = response.json()
    except httpx.HTTPError as exc:
        raise HTTPException(503, f'Worker không phản hồi hoặc quá thời gian: {type(exc).__name__}')
    return {**result, 'worker_id': wid, 'worker_name': row['name'], 'model': selected_model or result.get('model') or 'CLI default'}


@app.get('/api/workers/{wid}/live-trace/{execution_id}')
async def get_worker_live_trace(wid: str, execution_id: str):
    row = worker(wid)
    obj = container(row)
    if obj.status != 'running':
        return {'execution_id': execution_id, 'worker_id': wid, 'worker_name': row['name'], 'active': False, 'items': []}
    try:
        async with httpx.AsyncClient(timeout=2.5) as http:
            response = await http.get(f'http://{obj.name}:8090/live-trace/{execution_id}')
            if response.status_code == 200:
                return {**response.json(), 'worker_id': wid, 'worker_name': row['name']}
    except (httpx.HTTPError, ValueError):
        pass
    return {'execution_id': execution_id, 'worker_id': wid, 'worker_name': row['name'], 'active': False, 'items': []}


@app.post('/api/workers/{wid}/{action}')
async def action(wid: str, action: str):
    row = worker(wid)
    obj = container(row)
    if action in ('start','stop'):
        with lock:
            close(wid)
            obj.start() if action == 'start' else obj.stop(timeout=5)
        return {'ok':True}
    if obj.status != 'running':
        raise HTTPException(409,'Khởi động worker trước')
    if action == 'quota':
        if sessions.get(wid,{}).get('active'):
            raise HTTPException(409,'Hoàn tất phiên đăng nhập trước khi đọc hạn mức để không mở hai phiên xác thực cùng lúc.')
        try:
            response = await _request_worker_serialized(wid, 'GET', 'http://'+obj.name+':8090/account', timeout=35)
            if response.status_code == 409:
                raise HTTPException(409, 'Worker đang bận chạy tác vụ AI; chờ xong rồi đọc lại hạn mức.')
            response.raise_for_status()
            result = normalize_account(response.json())
        except HTTPException:
            raise
        except (httpx.HTTPError, ValueError):
            raise HTTPException(503, 'Chưa đọc được tài khoản/hạn mức. Worker cần cập nhật image hoặc đang khởi động; thử lại sau.')
        # Cache only the worker's public account/quota view; never terminal output or credentials.
        with db() as c:
            c.execute('INSERT OR REPLACE INTO worker_accounts VALUES (?,?,?)', (wid,json.dumps(result,ensure_ascii=False),time.time()))
        return result
    if action == 'probe':
        if sessions.get(wid,{}).get('active'):
            raise HTTPException(409,'Đóng phiên đăng nhập trước khi kiểm tra')
        with db() as c:
            preference = c.execute('SELECT selected_model FROM worker_models WHERE worker_id=?',(wid,)).fetchone()
        sel_model = preference['selected_model'] if preference else ''
        try:
            response = await _request_worker_serialized(
                wid,
                'POST',
                'http://'+obj.name+':8090/probe',
                timeout=75,
                json_body={'model': sel_model},
            )
            if response.status_code == 409:
                # Never overwrite a healthy worker's status to 'error' just because it is busy running a task!
                raise HTTPException(409, 'Worker đang bận xử lý tác vụ khác; vui lòng thử Kiểm tra lại sau vài giây.')
            if response.status_code >= 400:
                try:
                    err_detail = response.json().get('detail') or response.text[:300]
                except ValueError:
                    err_detail = response.text[:300]
                result = {'status': 'error', 'detail': f'Worker báo lỗi HTTP {response.status_code}: {err_detail}'}
            else:
                result = response.json()
        except HTTPException:
            raise
        except httpx.HTTPError as exc:
            result = {'status':'error','detail':f'Worker chưa sẵn sàng hoặc mất kết nối ({type(exc).__name__}); chờ vài giây rồi thử lại'}
        with db() as c:
            c.execute('UPDATE workers SET status=?,detail=?,checked=? WHERE id=?',(result['status'],result['detail'],time.time(),wid))
        return result
    if action != 'login':
        raise HTTPException(404,'Thao tác không tồn tại')
    with lock:
        if sessions.get(wid,{}).get('active'):
            return {'ok':True}
        close(wid)
        execution = client.api.exec_create(obj.id,TEMPLATES[row['provider']][2],stdin=True,tty=True,environment={'NO_BROWSER':'true','TERM':'xterm-256color',**({'SSH_CONNECTION':'127.0.0.1 1 127.0.0.1 22'} if row['provider']=='antigravity' else {})})
        stream = client.api.exec_start(execution['Id'],socket=True,tty=True)
        # Docker SDK inherits a short HTTP timeout; browser OAuth can take minutes.
        stream._sock.settimeout(900)
        client.api.exec_resize(execution['Id'],height=60,width=120)
        s = {'socket':stream,'output':'','active':True}
        sessions[wid] = s
        def read():
            try:
                while True:
                    chunk = stream.read(4096)
                    if not chunk:
                        break
                    s['output'] = (s['output']+chunk.decode(errors='replace'))[-60000:]
            except (OSError,ValueError):
                pass
            finally:
                s['active'] = False
        threading.Thread(target=read,daemon=True).start()
    return {'ok':True}

@app.get('/api/workers/{wid}/terminal')
def terminal(wid: str):
    worker(wid)
    s = sessions.get(wid)
    if not s:
        return {'active':False,'output':'Bấm Đăng nhập để mở CLI.'}
    output = re.sub(r'\x1b\][^\x07]*(?:\x07|\x1b\\)','',s['output'])
    output = re.sub(r'\x1b\[[0-?]*[ -/]*[@-~]','',output)
    # Preserve the actual OSC8 hyperlink target: the visible TUI URL can be wrapped or paged.
    from urllib.parse import urlsplit
    links = re.findall(r'\x1b\]8;[^;]*;(https://[^\x07\x1b]+)(?:\x07|\x1b\\)', s['output'])
    auth_url = None
    for link in reversed(links):
        parsed = urlsplit(link)
        if parsed.hostname in ('accounts.google.com','auth.openai.com','antigravity.google','antigravity.google.com','claude.ai','console.anthropic.com','platform.claude.com') and parsed.scheme == 'https' and not parsed.username and not parsed.password:
            auth_url = link
            break
    return {'active':s['active'],'output':output,'auth_url':auth_url}
class Input(BaseModel):
    text: str = Field(max_length=4000)
@app.post('/api/workers/{wid}/terminal/input')
def input_text(wid: str, body: Input):
    worker(wid)
    s = sessions.get(wid)
    if not s or not s['active']:
        raise HTTPException(409,'Phiên đăng nhập đã đóng')
    s['socket']._sock.sendall(body.text.encode())
    return {'ok':True}
@app.delete('/api/workers/{wid}/terminal')
async def end_login(wid: str):
    with lock:
        row = worker(wid)
        close(wid)
        obj = container(row)
    await asyncio.to_thread(obj.restart, timeout=3)
    deadline = time.monotonic() + 15
    async with httpx.AsyncClient(timeout=2) as http:
        while time.monotonic() < deadline:
            try:
                response = await http.get('http://'+obj.name+':8090/health')
                response.raise_for_status()
                if response.json().get('ready'):
                    return {'ok':True,'ready':True}
            except (httpx.HTTPError, ValueError):
                pass
            await asyncio.sleep(0.5)
    return {'ok':True,'ready':False,'detail':'Worker đã khởi động lại nhưng chưa sẵn sàng. Chờ rồi bấm Kiểm tra.'}
class Delete(BaseModel):
    confirmation: str
@app.delete('/api/workers/{wid}')
def delete_worker(wid: str, body: Delete):
    with lock:
        row = worker(wid)
        if body.confirmation != row['name']:
            raise HTTPException(422,'Tên xác nhận không đúng')
        close(wid)
        try:
            container(row).remove(force=True)
        except HTTPException as exc:
            if 'đã mất' not in str(exc.detail):
                raise
        try:
            volume = client.volumes.get(row['volume'])
            if (volume.attrs.get('Labels') or {}).get(LABEL) != wid:
                raise HTTPException(409,'Volume không thuộc worker; từ chối xóa')
            volume.remove()
        except docker.errors.NotFound:
            pass
        with db() as c:
            c.execute('DELETE FROM worker_models WHERE worker_id=?',(wid,))
            c.execute('DELETE FROM worker_accounts WHERE worker_id=?',(wid,))
            c.execute('DELETE FROM workers WHERE id=?',(wid,))
    return {'ok':True}
@app.get('/api/workers/{wid}/logs')
def logs(wid: str):
    return {'output':container(worker(wid)).logs(tail=100).decode(errors='replace')[-20000:]}


@app.get('/api/workers/{wid}/models')
async def list_models(wid: str):
    row = worker(wid)
    obj = container(row)
    if obj.status != 'running':
        raise HTTPException(409,'Khởi động worker trước')
    if sessions.get(wid,{}).get('active'):
        raise HTTPException(409,'Hoàn tất phiên đăng nhập trước khi tải danh sách model')
    try:
        response = await _request_worker_serialized(wid, 'GET', 'http://'+obj.name+':8090/models', timeout=35)
        if response.status_code == 409:
            raise HTTPException(409, 'Worker đang bận xử lý tác vụ khác; thử tải lại danh sách model sau vài giây.')
        response.raise_for_status()
        result = response.json()
        models = result['models']
        if not isinstance(models,list) or not models or any(not isinstance(m,dict) or not isinstance(m.get('id'),str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}',m['id']) for m in models):
            raise ValueError('invalid model catalog')
    except HTTPException:
        raise
    except (httpx.HTTPError, ValueError, KeyError):
        raise HTTPException(503,'Chưa tải được model từ CLI. Kiểm tra đăng nhập và cập nhật image worker rồi thử lại.')
    with db() as c:
        c.execute("INSERT INTO worker_models (worker_id,catalog,fetched) VALUES (?,?,?) ON CONFLICT(worker_id) DO UPDATE SET catalog=excluded.catalog,fetched=excluded.fetched",(wid,json.dumps(models,ensure_ascii=False),time.time()))
        selected = c.execute('SELECT selected_model FROM worker_models WHERE worker_id=?',(wid,)).fetchone()['selected_model']
    return {**result,'models':models,'selected_model':selected}

class ModelSelection(BaseModel):
    model: str = Field(default='',max_length=200)

@app.put('/api/workers/{wid}/model')
def select_model(wid: str, body: ModelSelection):
    worker(wid)
    value = body.model.strip()
    with db() as c:
        previous = c.execute('SELECT * FROM worker_models WHERE worker_id=?',(wid,)).fetchone()
        if value:
            if not previous or not previous['fetched'] or time.time()-previous['fetched']>3600:
                raise HTTPException(409,'Tải lại danh sách model trước khi chọn')
            if value not in {m['id'] for m in json.loads(previous['catalog'])}:
                raise HTTPException(422,'Model không có trong danh sách CLI của worker này')
        c.execute("INSERT INTO worker_models (worker_id,selected_model) VALUES (?,?) ON CONFLICT(worker_id) DO UPDATE SET selected_model=excluded.selected_model",(wid,value))
        if value != (previous['selected_model'] if previous else ''):
            c.execute("UPDATE workers SET status='untested',detail='Đã đổi model; nhấn Kiểm tra để xác minh quyền sử dụng.',checked=NULL WHERE id=?",(wid,))
    return {'selected_model':value,'detail':'Đã lưu model cho lần gọi tiếp theo; chưa gửi prompt kiểm tra.'}


# ---------- Proxy API Key Connections management to Orchestrator's encrypted Fernet vault ----------
def _orchestrator_url() -> str:
    return os.environ.get('ORCHESTRATOR_URL', 'http://web:8040').rstrip('/')


@app.get('/api/api-connections')
async def list_api_connections():
    try:
        async with httpx.AsyncClient(timeout=15) as http:
            r = await http.get(_orchestrator_url() + '/api/state')
            r.raise_for_status()
            data = r.json()
    except httpx.HTTPError as exc:
        raise HTTPException(503, f'Không kết nối được AI Orchestrator để đọc danh sách API: {type(exc).__name__}')
    api_catalog = [p for p in data.get('catalog', []) if p.get('mode') == 'api']
    api_conns = [c for c in data.get('connections', []) if c.get('provider') != 'managed']
    return {'catalog': api_catalog, 'connections': api_conns}


@app.post('/api/api-connections')
async def create_api_connection(request: Request):
    body = await request.json()
    try:
        async with httpx.AsyncClient(timeout=45) as http:
            r = await http.post(_orchestrator_url() + '/api/connections', json=body)
            if r.status_code >= 300:
                try:
                    detail = r.json().get('detail', r.text[:400])
                except ValueError:
                    detail = r.text[:400]
                raise HTTPException(r.status_code, detail)
            created = r.json()
            cid = created.get('id')
            test_res = None
            if cid:
                tr = await http.post(f"{_orchestrator_url()}/api/connections/{cid}/test")
                if tr.status_code == 200:
                    test_res = tr.json()
            return {'id': cid, 'test': test_res}
    except httpx.HTTPError as exc:
        raise HTTPException(503, f'Lỗi kết nối AI Orchestrator: {type(exc).__name__}')


@app.post('/api/api-connections/{cid}/test')
async def test_api_connection(cid: str):
    try:
        async with httpx.AsyncClient(timeout=45) as http:
            r = await http.post(f"{_orchestrator_url()}/api/connections/{cid}/test")
            if r.status_code >= 300:
                raise HTTPException(r.status_code, r.json().get('detail', r.text[:400]))
            return r.json()
    except httpx.HTTPError as exc:
        raise HTTPException(503, f'Lỗi kiểm tra kết nối API: {type(exc).__name__}')


@app.delete('/api/api-connections/{cid}')
async def delete_api_connection(cid: str):
    try:
        async with httpx.AsyncClient(timeout=15) as http:
            r = await http.delete(f"{_orchestrator_url()}/api/connections/{cid}")
            if r.status_code >= 300:
                raise HTTPException(r.status_code, r.json().get('detail', r.text[:400]))
            return r.json()
    except httpx.HTTPError as exc:
        raise HTTPException(503, f'Lỗi xóa kết nối API: {type(exc).__name__}')


@app.post('/api/api-providers/{provider}/models')
async def proxy_provider_models(provider: str, request: Request):
    body = await request.json()
    try:
        async with httpx.AsyncClient(timeout=30) as http:
            r = await http.post(f"{_orchestrator_url()}/api/providers/{provider}/models", json=body)
            if r.status_code >= 300:
                try:
                    detail = r.json().get('detail', r.text[:400])
                except ValueError:
                    detail = r.text[:400]
                raise HTTPException(r.status_code, detail)
            return r.json()
    except httpx.HTTPError as exc:
        raise HTTPException(503, f'Lỗi tải danh sách model từ provider: {type(exc).__name__}')


# ---------- Proxy GitHub Actions CI Build Farm config (encrypted Fernet vault on Orchestrator) ----------
@app.get('/api/github-ci')
async def proxy_get_github_ci():
    try:
        async with httpx.AsyncClient(timeout=15) as http:
            r = await http.get(_orchestrator_url() + '/api/github-ci')
            r.raise_for_status()
            return r.json()
    except httpx.HTTPError as exc:
        raise HTTPException(503, f'Không đọc được cấu hình GitHub CI từ Orchestrator: {type(exc).__name__}')


@app.post('/api/github-ci')
async def proxy_save_github_ci(request: Request):
    body = await request.json()
    try:
        async with httpx.AsyncClient(timeout=30) as http:
            r = await http.post(_orchestrator_url() + '/api/github-ci', json=body)
            if r.status_code >= 300:
                try:
                    detail = r.json().get('detail', r.text[:400])
                except ValueError:
                    detail = r.text[:400]
                raise HTTPException(r.status_code, detail)
            return r.json()
    except httpx.HTTPError as exc:
        raise HTTPException(503, f'Lỗi lưu cấu hình GitHub CI: {type(exc).__name__}')


@app.post('/api/github-ci/test')
async def proxy_test_github_ci():
    try:
        async with httpx.AsyncClient(timeout=25) as http:
            r = await http.post(_orchestrator_url() + '/api/github-ci/test')
            if r.status_code >= 300:
                try:
                    detail = r.json().get('detail', r.text[:400])
                except ValueError:
                    detail = r.text[:400]
                raise HTTPException(r.status_code, detail)
            return r.json()
    except httpx.HTTPError as exc:
        raise HTTPException(503, f'Lỗi kiểm tra kết nối GitHub CI: {type(exc).__name__}')


@app.delete('/api/github-ci/token')
async def proxy_delete_github_ci_token():
    try:
        async with httpx.AsyncClient(timeout=15) as http:
            r = await http.delete(_orchestrator_url() + '/api/github-ci/token')
            if r.status_code >= 300:
                raise HTTPException(r.status_code, r.text[:400])
            return r.json()
    except httpx.HTTPError as exc:
        raise HTTPException(503, f'Lỗi xóa GitHub PAT: {type(exc).__name__}')
