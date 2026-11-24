import asyncio
from contextlib import asynccontextmanager
import json
import os
import shutil
import sqlite3
import time
import uuid
from pathlib import Path

import httpx
from cryptography.fernet import Fernet
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from core.db import CoreStore, build_engine
from core.engine import OrchestrationEngine
from core.llm_runner import RoleLLMRunner
from routers.workspace import create_workspace_router

ROOT = Path(__file__).parent
DATA = ROOT / 'data'
DATA.mkdir(mode=0o700, exist_ok=True)
KEY = DATA / 'vault.key'
if not KEY.exists():
    fd = os.open(KEY, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'wb') as stream:
        stream.write(Fernet.generate_key())
vault = Fernet(KEY.read_bytes())
ROLES = ['PM', 'BA', 'Architect', 'Coding', 'QA', 'Deploy']
CATALOG = [
    dict(id='managed', name='Docker Worker đã tạo', mode='cli', model='', url='', guide='Mở AI Worker Manager để tạo worker và đăng nhập, sau đó chọn worker tại đây.', link='http://127.0.0.1:8060/'),
    dict(id='groq', name='Groq API', mode='api', model='', url='https://api.groq.com/openai/v1', guide='Tạo key tại Groq Console, nhập key rồi tải danh sách model. Free tier có quota theo model; xem Limits trong Console. Chọn model sinh văn bản để dùng cho agent.', link='https://console.groq.com/keys'),
    dict(id='openai', name='OpenAI API', mode='api', model='', url='https://api.openai.com/v1', guide='Tạo API key trong OpenAI Platform; nhập model có quyền sử dụng. API được tính phí riêng với ChatGPT.', link='https://platform.openai.com/api-keys'),
    dict(id='gemini', name='Gemini API', mode='api', model='', url='https://generativelanguage.googleapis.com/v1beta', guide='Tạo key tại Google AI Studio, nhập model ID trong tài khoản của bạn.', link='https://aistudio.google.com/api-keys'),
    dict(id='anthropic', name='Anthropic API', mode='api', model='', url='https://api.anthropic.com/v1', guide='Tạo key trong Anthropic Console; nhập model ID được cấp quyền.', link='https://console.anthropic.com/'),
    dict(id='compatible', name='OpenAI-compatible / Local', mode='api', model='', url='http://127.0.0.1:11434/v1', guide='Nhập endpoint /v1 và model của Ollama, vLLM, NVIDIA hoặc provider tương thích. Local có thể không cần key.', link='https://docs.ollama.com/openai'),
    dict(id='codex', name='Codex · tài khoản', mode='cli', model='', url='', guide='Cài Codex CLI trên máy chạy server, chạy codex login rồi đăng nhập tài khoản của bạn. Kết nối dùng phiên CLI của tài khoản hệ điều hành đang chạy ứng dụng.', link='https://docs.google.com/document/d/1OZkuLyHWd8iY9Q8gg9DH7-Yzw9l25w0sfQIwuMgOUV0/edit?usp=sharing'),
    dict(id='antigravity', name='Antigravity · tài khoản Google', mode='cli', model='', url='', guide='Khuyến nghị tạo worker Antigravity trong Worker Manager, đăng nhập Google rồi dùng loại Worker được quản lý. Chế độ host: cài Antigravity CLI chính thức và chạy agy một lần để đăng nhập.', link='https://antigravity.google/docs/install?tab=cli'),
    dict(id='claude', name='Claude Code · tài khoản', mode='cli', model='', url='', guide='Cài Claude Code, chạy claude trên máy server và đăng nhập. Kết nối dùng phiên đăng nhập CLI hiện tại.', link='https://docs.google.com/document/d/1OZkuLyHWd8iY9Q8gg9DH7-Yzw9l25w0sfQIwuMgOUV0/edit?usp=sharing'),
]
with sqlite3.connect(DATA / 'workspace.db') as db:
    db.execute('CREATE TABLE IF NOT EXISTS connections (id TEXT PRIMARY KEY, name TEXT, provider TEXT, model TEXT, endpoint TEXT, secret TEXT, status TEXT, detail TEXT, checked REAL)')
    db.execute('CREATE TABLE IF NOT EXISTS roles (role TEXT PRIMARY KEY, connection_id TEXT)')

def connect():
    db = sqlite3.connect(DATA / 'workspace.db')
    db.row_factory = sqlite3.Row
    return db

def _resolve_role_connection(role: str):
    with connect() as db:
        assigned = db.execute('SELECT connection_id FROM roles WHERE role=?', (role,)).fetchone()
        if not assigned:
            return None
        row = db.execute('SELECT * FROM connections WHERE id=?', (assigned['connection_id'],)).fetchone()
    if not row:
        return None
    item = dict(row)
    item['secret'] = vault.decrypt(item['secret'].encode()).decode() if item['secret'] else ''
    return item

core_store = CoreStore(build_engine(DATA / 'core.db'))
role_runner = RoleLLMRunner(_resolve_role_connection)
orchestration_engine = OrchestrationEngine(core_store, role_runner)

@asynccontextmanager
async def lifespan(_app: FastAPI):
    orchestration_engine.start()
    try:
        yield
    finally:
        await orchestration_engine.stop()

app = FastAPI(title='AI Orchestrator · AI Management', lifespan=lifespan)
app.include_router(create_workspace_router(core_store, orchestration_engine))
if (ROOT / 'web').is_dir():
    app.mount('/static', StaticFiles(directory=ROOT / 'web'), name='static')

def public(row):
    result = dict(row)
    result['has_secret'] = bool(result.pop('secret'))
    return result

class Connection(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    provider: str
    model: str = Field(default='', max_length=200)
    endpoint: str = Field(default='', max_length=1000)
    api_key: str = Field(default='', max_length=4000)
    worker_id: str = Field(default='', max_length=32, pattern=r'^[a-f0-9]*$')

def gemini_model_id(value: str) -> str:
    return value.strip().removeprefix('gemini/').removeprefix('models/')

class ModelDiscovery(BaseModel):
    api_key: str = Field(min_length=1, max_length=4000)

@app.post('/api/providers/{provider}/models')
async def provider_models(provider: str, body: ModelDiscovery):
    if provider == 'gemini':
        return await discover_models(body)
    if provider not in ('openai', 'anthropic', 'groq'):
        raise HTTPException(422, 'Provider chưa hỗ trợ tải model')
    url = {'openai': 'https://api.openai.com/v1/models', 'anthropic': 'https://api.anthropic.com/v1/models', 'groq': 'https://api.groq.com/openai/v1/models'}[provider]
    headers = {'Authorization': f'Bearer {body.api_key}'} if provider in ('openai', 'groq') else {'x-api-key': body.api_key, 'anthropic-version': '2023-06-01'}
    models = []
    params = {}
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            while True:
                response = await client.get(url, headers=headers, params=params)
                if response.status_code != 200:
                    detail = response.text[:700].replace(body.api_key, '[REDACTED]')
                    raise HTTPException(400, f'{provider} HTTP {response.status_code}: {detail}')
                data = response.json()
                models.extend({'id': item['id'], 'name': item.get('display_name', item['id'])} for item in data.get('data', []))
                if provider != 'anthropic' or not data.get('has_more'):
                    break
                cursor = data.get('last_id')
                if not cursor or params.get('after_id') == cursor:
                    raise HTTPException(502, 'Provider trả về phân trang không hợp lệ')
                params = {'after_id': cursor}
        return {'models': sorted(models, key=lambda m: m['id'])}
    except httpx.HTTPError:
        raise HTTPException(502, 'Không tải được model; kiểm tra mạng và thử lại')

@app.post('/api/gemini/models')
async def discover_models(body: ModelDiscovery):
    models = []
    token = None
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            while True:
                params = {'pageSize': 1000}
                if token:
                    params['pageToken'] = token
                response = await client.get('https://generativelanguage.googleapis.com/v1beta/models', headers={'x-goog-api-key': body.api_key}, params=params)
                if response.status_code != 200:
                    detail = response.text[:700].replace(body.api_key, '[REDACTED]')
                    raise HTTPException(400, f'Google HTTP {response.status_code}: {detail}')
                data = response.json()
                for item in data.get('models', []):
                    if 'generateContent' in item.get('supportedGenerationMethods', []):
                        models.append({'id': gemini_model_id(item['name']), 'name': item.get('displayName', item['name'])})
                token = data.get('nextPageToken')
                if not token:
                    break
        return {'models': models}
    except httpx.HTTPError:
        raise HTTPException(502, 'Không tải được model từ Google; kiểm tra mạng và thử lại')

@app.get('/')
def index():
    target = ROOT / 'web/index.html'
    if not target.is_file():
        target = ROOT / 'index.html'
    return FileResponse(target, headers={'Cache-Control': 'no-store'})

@app.get('/api/state')
def state():
    catalog = [dict(item) for item in CATALOG]
    if os.environ.get('CLI_WORKER_REQUIRED') == '1':
        for item in catalog:
            if item['id'] == 'codex':
                item['guide'] = 'Docker worker: mở terminal tại thư mục chứa compose.yaml, chạy docker compose exec codex codex login --device-auth. Hoàn tất đăng nhập rồi quay lại bấm Kiểm tra.'
            elif item['id'] == 'antigravity':
                item['guide'] = 'Mở Worker Manager → tạo Antigravity → Đăng nhập Google → Hoàn tất & kiểm tra. Sau đó chọn Worker được quản lý trong Orchestrator để gắn worker vào role. Phiên Gemini CLI cũ không được chuyển tự động.'
            elif item['id'] == 'claude':
                item['guide'] = 'Chưa có worker Claude trong bộ Docker hiện tại. Hãy dùng Anthropic API hoặc cấu hình worker Claude riêng.'
    with connect() as db:
        return dict(catalog=catalog, manager_url=os.environ.get('WORKER_MANAGER_PUBLIC_URL','http://127.0.0.1:8060/'), roles=ROLES, connections=[public(r) for r in db.execute('SELECT * FROM connections')], assignments=dict(db.execute('SELECT role,connection_id FROM roles').fetchall()))

@app.get('/api/workers')
async def available_workers():
    try:
        async with httpx.AsyncClient(timeout=10) as http:
            response = await http.get(os.environ.get('WORKER_MANAGER_URL','http://127.0.0.1:8060')+'/api/workers')
            response.raise_for_status()
            return response.json()
    except httpx.HTTPError:
        raise HTTPException(503,'Worker Manager chưa chạy. Khởi động Docker Compose trước.')

@app.post('/api/connections')
def save(body: Connection):
    if body.provider == 'gemini':
        body.model = gemini_model_id(body.model)
    provider = next((p for p in CATALOG if p['id'] == body.provider), None)
    if not provider:
        raise HTTPException(422, 'Provider không hợp lệ')
    if provider['mode'] == 'api' and not body.model.strip():
        raise HTTPException(422, 'Hãy nhập model ID')
    if provider['mode'] == 'api' and body.provider != 'compatible' and not body.api_key.strip():
        raise HTTPException(422, 'Hãy nhập API key')
    endpoint = provider['url'] if body.provider != 'compatible' else body.endpoint.rstrip('/')
    if body.provider == 'managed':
        if len(body.worker_id) != 32:
            raise HTTPException(422,'Hãy chọn Docker worker')
        endpoint = body.worker_id
    if provider['mode'] == 'api' and not endpoint.startswith(('http://', 'https://')):
        raise HTTPException(422, 'Endpoint phải là http:// hoặc https://')
    cid = uuid.uuid4().hex
    secret = vault.encrypt(body.api_key.encode()).decode() if body.api_key else ''
    with connect() as db:
        db.execute('INSERT INTO connections VALUES (?,?,?,?,?,?,?,?,?)', (cid, body.name.strip(), body.provider, body.model.strip(), endpoint, secret, 'untested', 'Chưa kiểm tra', None))
    return {'id': cid}

@app.put('/api/roles/{role}/{cid}')
def assign(role: str, cid: str):
    with connect() as db:
        if role not in ROLES or not db.execute('SELECT id FROM connections WHERE id=?', (cid,)).fetchone():
            raise HTTPException(404, 'Role hoặc kết nối không tồn tại')
        db.execute('INSERT OR REPLACE INTO roles VALUES (?,?)', (role, cid))
    return {'ok': True}

@app.delete('/api/connections/{cid}')
def remove(cid: str):
    with connect() as db:
        db.execute('DELETE FROM roles WHERE connection_id=?', (cid,))
        db.execute('DELETE FROM connections WHERE id=?', (cid,))
    return {'ok': True}

@app.delete('/api/roles/{role}')
def unassign(role: str):
    with connect() as db:
        db.execute('DELETE FROM roles WHERE role=?', (role,))
    return {'ok': True}

@app.post('/api/connections/{cid}/test')
async def test(cid: str):
    with connect() as db:
        row = db.execute('SELECT * FROM connections WHERE id=?', (cid,)).fetchone()
    if row is None:
        raise HTTPException(404, 'Không tìm thấy kết nối')
    row = dict(row)
    secret = vault.decrypt(row['secret'].encode()).decode() if row['secret'] else ''
    started = time.monotonic()
    try:
        prompt = 'Reply with only OK.'
        provider, model = row['provider'], row['model']
        if provider == 'managed':
            async with httpx.AsyncClient(timeout=85) as http:
                response = await http.post(os.environ.get('WORKER_MANAGER_URL','http://127.0.0.1:8060')+'/api/workers/'+row['endpoint']+'/probe')
                if response.status_code != 200:
                    raise ValueError(response.json().get('detail','Worker không khả dụng'))
                result = response.json()
            with connect() as db:
                db.execute('UPDATE connections SET status=?,detail=?,checked=? WHERE id=?',(result['status'],result['detail'],time.time(),cid))
            return result
        if provider in ('codex', 'antigravity', 'claude'):
            worker_env = {'codex': 'CODEX_WORKER_URL', 'antigravity': 'ANTIGRAVITY_WORKER_URL', 'claude': 'CLAUDE_WORKER_URL'}[provider]
            worker_url = os.environ.get(worker_env)
            if worker_url:
                async with httpx.AsyncClient(timeout=70) as client:
                    result = await client.post(worker_url.rstrip('/') + '/probe', json={'model': model})
                    result.raise_for_status()
                    probe = result.json()
                status, detail = probe['status'], probe['detail']
                with connect() as db:
                    db.execute('UPDATE connections SET status=?,detail=?,checked=? WHERE id=?', (status, detail, time.time(), cid))
                return probe
            if os.environ.get('CLI_WORKER_REQUIRED') == '1':
                raise ValueError('Chưa chọn worker cho kết nối này. Hãy tạo Codex/Antigravity trong Worker Manager rồi dùng loại Worker được quản lý; Claude cần worker riêng.')
            executable = {'codex': 'codex', 'antigravity': 'agy', 'claude': 'claude'}[provider]
            bundled = {'codex': ROOT / 'tools/codex/codex-x86_64-unknown-linux-musl'}
            if provider in bundled and bundled[provider].is_file():
                executable = str(bundled[provider])
            if not shutil.which(executable):
                raise ValueError(f'Chưa cài {executable} CLI hoặc không có trong PATH của server')
            args = {'codex': ['exec', '--skip-git-repo-check', '--sandbox', 'read-only', prompt], 'antigravity': ['-p', prompt], 'claude': ['-p', prompt, '--tools', '']}[provider]
            if model:
                args.extend(['--model', model])
            cli_env = os.environ.copy()
            cli_env['PATH'] = str(ROOT / 'tools/node/bin') + os.pathsep + cli_env.get('PATH', '')
            process = await asyncio.create_subprocess_exec(executable, *args, cwd=DATA, env=cli_env, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, start_new_session=True)
            try:
                stdout, stderr = await asyncio.wait_for(process.communicate(), 60)
            except asyncio.TimeoutError:
                import signal
                os.killpg(process.pid, signal.SIGKILL)
                await process.communicate()
                raise ValueError('CLI quá 60 giây; kiểm tra đăng nhập, mạng và quota')
            if process.returncode or 'OK' not in stdout.decode(errors='replace'):
                raise ValueError((stderr or stdout).decode(errors='replace')[-700:] or 'CLI không trả về OK')
        else:
            headers = {}
            payload = dict(model=model, messages=[dict(role='user', content=prompt)], max_tokens=16)
            url = row['endpoint'] + '/chat/completions'
            if secret:
                headers['Authorization'] = f'Bearer {secret}'
            if provider == 'openai':
                url = row['endpoint'] + '/responses'
                payload = {'model': model, 'input': prompt, 'max_output_tokens': 64, 'store': False}
            if provider == 'anthropic':
                url = row['endpoint'] + '/messages'
                headers = {'x-api-key': secret, 'anthropic-version': '2023-06-01'}
            if provider == 'gemini':
                url = row['endpoint'] + '/models/' + gemini_model_id(model) + ':generateContent'
                headers = {'x-goog-api-key': secret}
                payload = {'contents': [{'parts': [{'text': prompt}]}]}
            async with httpx.AsyncClient(timeout=25, follow_redirects=False) as client:
                response = await client.post(url, headers=headers, json=payload)
                if response.status_code >= 300:
                    raise ValueError(f'HTTP {response.status_code}: {response.text[:700]}')
                data = response.json()
                if not (data.get('choices') or data.get('content') or data.get('candidates') or data.get('output')):
                    raise ValueError('Provider trả về dữ liệu không có câu trả lời model')
        status, detail = 'ok', f'Hoạt động · {time.monotonic()-started:.1f}s · request thật đã thành công'
    except Exception as exc:
        status, detail = 'error', str(exc) or type(exc).__name__
        if secret:
            detail = detail.replace(secret, '[REDACTED]')
    with connect() as db:
        db.execute('UPDATE connections SET status=?,detail=?,checked=? WHERE id=?', (status, detail, time.time(), cid))
    return dict(status=status, detail=detail)
