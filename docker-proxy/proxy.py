"""Docker capability gateway: fixed images, named credential volumes, owned workers only."""
import json
import re
import select
import socket
import socketserver
import time
from urllib.parse import unquote, urlsplit
import httpx

LABEL = 'ai-orchestrator.managed'
IMAGES = {'ai-orchestrator-codex:latest', 'ai-orchestrator-antigravity:latest', 'ai-orchestrator-claude:latest'}
NETWORK = 'ai-orchestrator-workers'
executions = set()
http = httpx.Client(transport=httpx.HTTPTransport(uds='/var/run/docker.sock'), base_url='http://docker', timeout=15)
def owned(kind, identifier):
    path = f'/containers/{identifier}/json' if kind == 'containers' else f'/volumes/{identifier}'
    r = http.get(path)
    if r.status_code == 404:
        return True  # let Docker return not found, without changing another resource
    r.raise_for_status()
    d = r.json()
    labels = (d.get('Config',{}).get('Labels') if kind == 'containers' else d.get('Labels')) or {}
    if re.fullmatch('[a-f0-9]{32}', labels.get(LABEL,'')):
        return True
    if kind == 'containers' and re.fullmatch('[a-f0-9]{32}', labels.get('ai-orchestrator.sandbox','')):
        return True
    return False

def allowed(method, target, body):
    path = unquote(urlsplit(target).path)
    path = re.sub(r'^/v[0-9.]+', '', path)
    sandbox_images = {
        'ai-orchestrator-sandbox:latest',
        'ai-orchestrator-sandbox-node:latest',
        'ai-orchestrator-sandbox-qa:latest',
        'ai-orchestrator-sandbox-flutter:latest',
    }
    if method == 'GET' and path in ('/version','/_ping'):
        return True
    if method == 'GET' and path.startswith('/images/') and path.endswith('/json'):
        img_name = path[len('/images/'):-len('/json')]
        return img_name in IMAGES or img_name in sandbox_images
    if method == 'POST' and path == '/volumes/create':
        vol_name = body.get('Name', '')
        if body.get('DriverOpts') or body.get('Driver', 'local') not in ('', 'local'):
            return False
        if vol_name in ('ai-orchestrator-flutter-sdk', 'ai-orchestrator-flutter-cache'):
            return True
        wid = (body.get('Labels') or {}).get(LABEL, '')
        return bool(re.fullmatch('[a-f0-9]{32}', wid)) and vol_name == f'ai-worker-{wid}-auth'
    if method == 'GET' and path in ('/volumes/ai-orchestrator-flutter-sdk', '/volumes/ai-orchestrator-flutter-cache'):
        return True
    m = re.fullmatch(r'/volumes/(ai-worker-[a-f0-9]{32}-auth)', path)
    if m and method in ('GET','DELETE'):
        return owned('volumes', m[1])
    if method == 'POST' and path == '/containers/create':
        labels = body.get('Labels') or {}
        host = body.get('HostConfig') or {}
        image = body.get('Image')
        # Branch A: Ephemeral Verify / Install / QA Browser / Local Preview Sandbox container
        sid = labels.get('ai-orchestrator.sandbox', '')
        if sid and image in sandbox_images:
            mode = labels.get('ai-orchestrator.sandbox.mode', 'verify')
            workdir = body.get('WorkingDir', '')
            cmd = body.get('Cmd')
            binds = host.get('Binds') or []
            is_flutter = image == 'ai-orchestrator-sandbox-flutter:latest'
            max_mem = 4294967296 if is_flutter else (2147483648 if mode == 'qa_browser' else 1073741824)
            max_pids = 512 if (mode == 'qa_browser' or is_flutter) else 256
            allowed_sandbox_binds = (
                binds == ['ai-orchestrator-workspaces:/workspaces:rw']
                or (
                    is_flutter
                    and len(binds) == 2
                    and set(binds) == {'ai-orchestrator-workspaces:/workspaces:rw', 'ai-orchestrator-flutter-cache:/flutter-cache:rw'}
                )
            )
            if mode == 'seed_sdk':
                return (
                    image == 'ai-orchestrator-sandbox-flutter:latest'
                    and bool(re.fullmatch('[a-f0-9]{32}', sid))
                    and not labels.get(LABEL)
                    and body.get('User', '') in ('sandbox', '1000')
                    and not body.get('Entrypoint')
                    and isinstance(cmd, list) and len(cmd) == 3 and cmd[0] == '/bin/sh' and cmd[1] == '-lc' and isinstance(cmd[2], str)
                    and workdir in ('/workspaces', '/sdks/flutter', '/')
                    and len(binds) == 2 and set(binds) == {'ai-orchestrator-flutter-sdk:/sdks/flutter:rw', 'ai-orchestrator-flutter-cache:/flutter-cache:rw'}
                    and not host.get('Mounts')
                    and not host.get('Privileged') and not host.get('Devices') and not host.get('VolumesFrom')
                    and not host.get('CapAdd') and host.get('CapDrop') == ['ALL']
                    and host.get('SecurityOpt') == ['no-new-privileges:true']
                    and not host.get('PidMode') and not host.get('IpcMode')
                    and 0 < host.get('Memory', 0) <= max_mem and 0 < host.get('PidsLimit', 0) <= max_pids
                    and host.get('NetworkMode') == 'none' and not host.get('PortBindings')
                )
            base_ok = (
                bool(re.fullmatch('[a-f0-9]{32}', sid))
                and not labels.get(LABEL)
                and body.get('User', '') in ('sandbox', '1000')
                and not body.get('Entrypoint')
                and isinstance(cmd, list) and len(cmd) == 3 and cmd[0] == '/bin/sh' and cmd[1] == '-lc' and isinstance(cmd[2], str)
                and workdir.startswith('/workspaces/') and '..' not in workdir
                and allowed_sandbox_binds and not host.get('Mounts')
                and not host.get('Privileged') and not host.get('Devices') and not host.get('VolumesFrom')
                and not host.get('CapAdd') and host.get('CapDrop') == ['ALL']
                and host.get('SecurityOpt') == ['no-new-privileges:true']
                and not host.get('PidMode') and not host.get('IpcMode')
                and 0 < host.get('Memory', 0) <= max_mem and 0 < host.get('PidsLimit', 0) <= max_pids
            )
            if not base_ok:
                return False
            if mode == 'verify':
                return host.get('NetworkMode') == 'none' and not host.get('PortBindings')
            if mode == 'install':
                return host.get('NetworkMode') == 'bridge' and not host.get('PortBindings')
            if mode == 'qa_browser':
                return (
                    image == 'ai-orchestrator-sandbox-qa:latest'
                    and host.get('NetworkMode') == 'none'
                    and not host.get('PortBindings')
                )
            if mode == 'preview':
                pb = host.get('PortBindings') or {}
                if host.get('NetworkMode') != 'bridge' or set(pb.keys()) != {'8000/tcp'}:
                    return False
                bindings = pb.get('8000/tcp') or []
                if not isinstance(bindings, list) or len(bindings) != 1:
                    return False
                b0 = bindings[0] or {}
                hp = str(b0.get('HostPort', ''))
                return b0.get('HostIp') == '127.0.0.1' and hp.isdigit() and 8100 <= int(hp) <= 8199
            return False

        # Branch B: Managed CLI Worker container (optional isolated workspaces volume for Agentic Coding)
        wid = labels.get(LABEL,'')
        network = (body.get('NetworkingConfig') or {}).get('EndpointsConfig') or {}
        binds = host.get('Binds') or []
        destination = '/home/node/.codex' if image == 'ai-orchestrator-codex:latest' else '/home/node'
        auth_bind = f'ai-worker-{wid}-auth:{destination}:rw'
        optional_worker_binds = {
            'ai-orchestrator-workspaces:/workspaces:rw',
            'ai-orchestrator-flutter-sdk:/sdks/flutter:rw',
            'ai-orchestrator-flutter-cache:/flutter-cache:rw',
        }
        allowed_binds = (
            auth_bind in binds
            and len(binds) == len(set(binds))
            and (set(binds) - {auth_bind}).issubset(optional_worker_binds)
        )
        return (bool(re.fullmatch('[a-f0-9]{32}',wid)) and image in IMAGES
            and body.get('User','') in ('','node','1000') and not body.get('Entrypoint') and not body.get('Cmd')
            and allowed_binds and not host.get('Mounts')
            and not host.get('Privileged') and not host.get('Devices') and not host.get('VolumesFrom')
            and not host.get('CapAdd') and host.get('CapDrop') == ['ALL']
            and host.get('SecurityOpt') == ['no-new-privileges:true']
            and not host.get('PortBindings') and not host.get('PidMode') and not host.get('IpcMode')
            and host.get('NetworkMode') == NETWORK and set(network).issubset({NETWORK})
            and host.get('Memory',0) <= 3221225472 and host.get('PidsLimit',0) <= 512)
    m = re.fullmatch(r'/containers/([a-zA-Z0-9_-]+)(?:/(json|start|stop|restart|wait|logs|exec))?',path)
    if m and owned('containers',m[1]):
        action = m[2]
        if method == 'DELETE' and action is None:
            return True
        if method == 'GET' and action in ('json','logs'):
            return True
        if method == 'POST' and action in ('start','stop','restart','wait'):
            return True
        if method == 'POST' and action == 'exec':
            return body.get('Cmd') in (['codex','login','--device-auth'],['agy'],['claude','auth','login'],['claude']) and body.get('User','') in ('','node','1000') and not body.get('Privileged')
    m = re.fullmatch(r'/exec/([a-f0-9]+)/(start|json|resize)',path)
    return bool(m and m[1] in executions and ((method=='POST' and m[2] in ('start','resize')) or (method=='GET' and m[2]=='json')))

class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        upstream = None
        try:
            request = self.rfile.readline(8192)
            method,target,version = request.decode().strip().split(' ')
            headers = []
            length = 0
            upgrade = False
            while True:
                line = self.rfile.readline(8192)
                if line in (b'\r\n',b'\n',b''):
                    break
                name,value = line.decode().split(':',1)
                if name.lower() == 'transfer-encoding':
                    raise ValueError('chunked requests denied')
                if name.lower() == 'content-length':
                    length = int(value)
                if name.lower() == 'upgrade':
                    upgrade = True
                if name.lower() != 'connection':
                    headers.append(line)
            if length > 65536:
                raise ValueError('body too large')
            raw = self.rfile.read(length)
            body = json.loads(raw) if raw else {}
            if not allowed(method,target,body):
                raise ValueError('operation denied by worker policy')
            # Exec creation is small JSON; intercept its ID for future attach authorization.
            if method == 'POST' and re.search(r'/containers/[^/]+/exec$',urlsplit(target).path):
                r = http.post(target,json=body)
                if r.is_success:
                    executions.add(r.json()['Id'])
                data = r.content
                self.wfile.write(f'HTTP/1.1 {r.status_code} Result\r\nContent-Type: application/json\r\nContent-Length: {len(data)}\r\nConnection: close\r\n\r\n'.encode()+data)
                return
            upstream = socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
            upstream.connect('/var/run/docker.sock')
            connection = b'Connection: Upgrade\r\n' if upgrade else b'Connection: close\r\n'
            upstream.sendall(request+b''.join(headers)+connection+b'\r\n'+raw)
            # Forward exactly one authorized HTTP request; only exec attach upgrades to raw I/O.
            sockets = [upstream,self.connection] if upgrade else [upstream]
            # Device login can require up to 15 minutes; container /wait (e.g. Flutter APK build) up to 10 minutes.
            is_wait = urlsplit(target).path.endswith('/wait')
            deadline = time.monotonic() + (900 if upgrade else (600 if is_wait else 180))
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return
                readable,_,_ = select.select(sockets,[],[],remaining)
                if not readable:
                    return
                for s in readable:
                    data = s.recv(65536)
                    if not data:
                        return
                    (self.connection if s is upstream else upstream).sendall(data)
        except Exception:
            try:
                payload = b'{"message":"Docker operation denied or unavailable"}'
                self.wfile.write(b'HTTP/1.1 403 Forbidden\r\nContent-Type: application/json\r\nConnection: close\r\nContent-Length: '+str(len(payload)).encode()+b'\r\n\r\n'+payload)
            except OSError:
                pass
        finally:
            if upstream:
                upstream.close()

class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True
Server(('0.0.0.0',2375),Handler).serve_forever()
