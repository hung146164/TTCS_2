"""Fixed worker capabilities without importing or starting the Docker proxy server."""
import ast
from copy import deepcopy
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit

import pytest


@pytest.fixture
def policy():
    source = ast.parse((Path(__file__).parent / 'docker-proxy/proxy.py').read_text())
    functions = [node for node in source.body if isinstance(node, ast.FunctionDef) and node.name == 'allowed']
    namespace = {'re': re, 'unquote': unquote, 'urlsplit': urlsplit,
                 'executions': {'abc123'}, 'owned':lambda kind, identifier: identifier=='owned'}
    for node in source.body:
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name) and node.targets[0].id in ('IMAGES','NETWORK','LABEL'):
            namespace[node.targets[0].id] = ast.literal_eval(node.value)
    exec(compile(ast.Module(body=functions, type_ignores=[]), '<proxy-policy>', 'exec'), namespace)
    return namespace['allowed']


def body():
    wid = 'a'*32
    return {'Image':'ai-orchestrator-antigravity:latest', 'Labels':{'ai-orchestrator.managed':wid},
            'HostConfig':{'Binds':[f'ai-worker-{wid}-auth:/home/node:rw'],
                          'CapDrop':['ALL'], 'SecurityOpt':['no-new-privileges:true'],
                          'NetworkMode':'ai-orchestrator-workers', 'Memory':2147483648, 'PidsLimit':128}}


def test_antigravity_fixed_image_and_credential_home_allowed(policy):
    assert policy('POST','/v1.55/containers/create',body())
    # v2.5: also allow isolated Docker named volume ai-orchestrator-workspaces for Agentic Coding
    agentic_body = deepcopy(body())
    agentic_body['HostConfig']['Binds'].append('ai-orchestrator-workspaces:/workspaces:rw')
    assert policy('POST', '/containers/create', agentic_body)
    # Still reject any arbitrary host bind alongside auth volume
    bad_agentic = deepcopy(body())
    bad_agentic['HostConfig']['Binds'].append('/etc:/workspaces:rw')
    assert not policy('POST', '/containers/create', bad_agentic)
    assert policy('POST','/containers/owned/exec',{'Cmd':['agy']})
    assert policy('POST','/exec/abc123/resize?h=50&w=120',{})
    assert not policy('POST','/exec/unregistered/resize',{})


@pytest.mark.parametrize('mutation', [
    {'Image':'ai-orchestrator-gemini:latest'}, {'User':'root'}, {'Cmd':['sh']},
    {'HostConfig':{'Privileged':True}}, {'HostConfig':{'Binds':['/:/host:rw']}},
    {'HostConfig':{'PortBindings':{'8090/tcp':[{'HostPort':'8090'}]}}},
])
def test_proxy_rejects_legacy_image_root_and_escape_settings(policy, mutation):
    request = deepcopy(body())
    for key, value in mutation.items():
        if key == 'HostConfig': request[key].update(value)
        else: request[key]=value
    assert not policy('POST','/containers/create',request)


def test_only_login_exec_and_owned_containers_allowed(policy):
    assert not policy('POST','/containers/owned/exec',{'Cmd':['gemini']})
    assert not policy('POST','/containers/owned/exec',{'Cmd':['agy','-p','arbitrary task']})
    assert not policy('POST','/containers/owned/exec',{'Cmd':['agy'],'Privileged':True})
    assert not policy('POST','/containers/other/exec',{'Cmd':['agy']})


def test_sandbox_verify_and_preview_policy(policy):
    pid = 'b' * 32
    verify_req = {
        'Image': 'ai-orchestrator-sandbox:latest',
        'User': '1000',
        'WorkingDir': f'/workspaces/{pid}',
        'Cmd': ['/bin/sh', '-lc', 'pytest -v'],
        'Labels': {'ai-orchestrator.sandbox': pid, 'ai-orchestrator.sandbox.mode': 'verify'},
        'HostConfig': {
            'Binds': ['ai-orchestrator-workspaces:/workspaces:rw'],
            'CapDrop': ['ALL'],
            'SecurityOpt': ['no-new-privileges:true'],
            'NetworkMode': 'none',
            'Memory': 536870912,
            'PidsLimit': 128,
        },
    }
    assert policy('POST', '/containers/create', verify_req)
    assert policy('POST', '/containers/owned/wait', {})
    # Reject verify mode trying to use network or bind host paths
    bad_net = deepcopy(verify_req)
    bad_net['HostConfig']['NetworkMode'] = 'bridge'
    assert not policy('POST', '/containers/create', bad_net)
    bad_bind = deepcopy(verify_req)
    bad_bind['HostConfig']['Binds'] = ['/:/workspaces:rw']
    assert not policy('POST', '/containers/create', bad_bind)
    bad_dir = deepcopy(verify_req)
    bad_dir['WorkingDir'] = '/workspaces/../etc'
    assert not policy('POST', '/containers/create', bad_dir)

    # Preview mode allows ONLY 127.0.0.1:8100-8199 -> 8000/tcp
    preview_req = deepcopy(verify_req)
    preview_req['Labels']['ai-orchestrator.sandbox.mode'] = 'preview'
    preview_req['HostConfig']['NetworkMode'] = 'bridge'
    preview_req['HostConfig']['PortBindings'] = {'8000/tcp': [{'HostIp': '127.0.0.1', 'HostPort': '8120'}]}
    assert policy('POST', '/containers/create', preview_req)

    # Reject public 0.0.0.0 bind or out-of-range port
    bad_ip = deepcopy(preview_req)
    bad_ip['HostConfig']['PortBindings'] = {'8000/tcp': [{'HostIp': '0.0.0.0', 'HostPort': '8120'}]}
    assert not policy('POST', '/containers/create', bad_ip)
    bad_port = deepcopy(preview_req)
    bad_port['HostConfig']['PortBindings'] = {'8000/tcp': [{'HostIp': '127.0.0.1', 'HostPort': '22'}]}
    assert not policy('POST', '/containers/create', bad_port)

    # Phase 3: Node stack & controlled network install mode (no PortBindings)
    install_req = deepcopy(verify_req)
    install_req['Image'] = 'ai-orchestrator-sandbox-node:latest'
    install_req['Labels']['ai-orchestrator.sandbox.mode'] = 'install'
    install_req['HostConfig']['NetworkMode'] = 'bridge'
    assert policy('POST', '/containers/create', install_req)
    bad_install_port = deepcopy(install_req)
    bad_install_port['HostConfig']['PortBindings'] = {'8000/tcp': [{'HostIp': '127.0.0.1', 'HostPort': '8120'}]}
    assert not policy('POST', '/containers/create', bad_install_port)

    # Phase 4: Air-gapped Playwright QA BrowserEnv (strictly qa image + NetworkMode=none + up to 2GB/512 pids)
    qa_req = deepcopy(verify_req)
    qa_req['Image'] = 'ai-orchestrator-sandbox-qa:latest'
    qa_req['Labels']['ai-orchestrator.sandbox.mode'] = 'qa_browser'
    qa_req['HostConfig']['NetworkMode'] = 'none'
    qa_req['HostConfig']['Memory'] = 2147483648
    qa_req['HostConfig']['PidsLimit'] = 512
    assert policy('POST', '/containers/create', qa_req)
    bad_qa_net = deepcopy(qa_req)
    bad_qa_net['HostConfig']['NetworkMode'] = 'bridge'
    assert not policy('POST', '/containers/create', bad_qa_net)
    bad_qa_img = deepcopy(qa_req)
    bad_qa_img['Image'] = 'ai-orchestrator-sandbox:latest'
    assert not policy('POST', '/containers/create', bad_qa_img)

    # Mobile stack: Flutter sandbox allows up to 4GB RAM, 512 pids, and optional flutter-cache named volume
    fl_req = deepcopy(verify_req)
    fl_req['Image'] = 'ai-orchestrator-sandbox-flutter:latest'
    fl_req['HostConfig']['Binds'] = [
        'ai-orchestrator-workspaces:/workspaces:rw',
        'ai-orchestrator-flutter-cache:/flutter-cache:rw',
    ]
    fl_req['HostConfig']['Memory'] = 4294967296
    fl_req['HostConfig']['PidsLimit'] = 512
    assert policy('POST', '/containers/create', fl_req)
    # Non-flutter sandbox image must NOT get 4GB RAM or flutter-cache bind
    bad_fl_mem = deepcopy(verify_req)
    bad_fl_mem['HostConfig']['Memory'] = 4294967296
    assert not policy('POST', '/containers/create', bad_fl_mem)


def test_claude_worker_image_auth_home_and_login_exec_allowed(policy):
    req = deepcopy(body())
    req['Image'] = 'ai-orchestrator-claude:latest'
    req['HostConfig']['Binds'].append('ai-orchestrator-workspaces:/workspaces:rw')
    assert policy('POST', '/containers/create', req)
    assert policy('GET', '/images/ai-orchestrator-claude:latest/json', {})
    assert policy('POST', '/containers/owned/exec', {'Cmd': ['claude', 'auth', 'login']})
    assert policy('POST', '/containers/owned/exec', {'Cmd': ['claude']})
    assert not policy('POST', '/containers/owned/exec', {'Cmd': ['claude', '-p', 'evil']})
    assert not policy('POST', '/containers/owned/exec', {'Cmd': ['claude', 'auth', 'login'], 'Privileged': True})
