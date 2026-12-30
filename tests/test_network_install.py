"""Regression tests for end-to-end `network_install=allow` support."""
from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from core.engine.helpers import TransientNetworkError
from core.engine.stage_coding import CodingStageMixin
from core.harness_gates import check_pre_merge_paths


def test_pre_merge_paths_allows_network_install_lockfiles():
    lockfiles = [
        "package-lock.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        "requirements.lock",
        "poetry.lock",
    ]
    res = check_pre_merge_paths(lockfiles, allowed_files=["app/main.py"], enforce_scope=True)
    assert res["ok"], res["summary"]
    assert res["scope_violations"] == []


class _FakeStore:
    def __init__(self):
        self.events = []

    def add_event(self, project_id, role, event_type, summary, payload=None):
        self.events.append((project_id, role, event_type, summary, payload or {}))


class _FakeWorkspaceMgr:
    def __init__(self, proj_dir: Path):
        self._proj_dir = proj_dir

    def project_dir(self, project_id: str) -> Path:
        return self._proj_dir


class _DummyCodingEngine(CodingStageMixin):
    def __init__(self, store, workspace_mgr, sandbox):
        self.store = store
        self.workspace_mgr = workspace_mgr
        self.sandbox = sandbox

    def _emit_progress(self, *args, **kwargs):
        pass


def test_dependency_install_reads_logs_for_transient_network_error(tmp_path):
    proj_dir = tmp_path / "proj"
    wt_dir = tmp_path / "wt"
    proj_dir.mkdir()
    wt_dir.mkdir()
    (wt_dir / "requirements.txt").write_text("httpx>=0.27\n", encoding="utf-8")

    sandbox = MagicMock()
    sandbox.enabled = True
    sandbox.run_install.return_value = {
        "ok": False,
        "exit_code": 1,
        "duration_s": 1.2,
        "logs": "ERROR: Temporary failure in name resolution while fetching pypi.org",
    }
    eng = _DummyCodingEngine(_FakeStore(), _FakeWorkspaceMgr(proj_dir), sandbox)

    with pytest.raises(TransientNetworkError):
        asyncio.run(
            eng._maybe_run_dependency_install(
                project_id="p1",
                job={"id": "j1"},
                worktree_dir=wt_dir,
                rel_workdir="p1/.worktrees/t1",
                policy={"network_install": "allow"},
                stack_image="ai-orchestrator-sandbox:latest",
            )
        )


def test_dependency_install_reruns_when_node_modules_missing_despite_marker(tmp_path):
    proj_dir = tmp_path / "proj"
    wt_dir = tmp_path / "wt"
    proj_dir.mkdir()
    wt_dir.mkdir()
    pkg_text = '{"name":"demo","dependencies":{"lodash":"^4.17.21"}}\n'
    (wt_dir / "package.json").write_text(pkg_text, encoding="utf-8")

    import hashlib
    h = hashlib.sha256(pkg_text.encode("utf-8")).hexdigest()[:16]
    (proj_dir / ".deps_hash").write_text(h, encoding="utf-8")

    sandbox = MagicMock()
    sandbox.enabled = True
    sandbox.run_install.return_value = {
        "ok": False,
        "exit_code": 1,
        "duration_s": 0.9,
        "logs": "npm ERR! 404 Not Found - GET https://registry.npmjs.org/missing-pkg",
    }
    eng = _DummyCodingEngine(_FakeStore(), _FakeWorkspaceMgr(proj_dir), sandbox)

    res = asyncio.run(
        eng._maybe_run_dependency_install(
            project_id="p1",
            job={"id": "j1"},
            worktree_dir=wt_dir,
            rel_workdir="p1/.worktrees/t1",
            policy={"network_install": "allow"},
            stack_image="ai-orchestrator-sandbox-node:latest",
        )
    )
    assert sandbox.run_install.call_count == 1
    assert res is not None and res["ok"] is False
    assert "404 Not Found" in res["logs"]


def test_manager_agentic_request_accepts_allow_network():
    spec = importlib.util.spec_from_file_location("mgr_app_net_test", Path(__file__).parent.parent / "manager/app.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    req_default = mod.WorkerAgenticRunRequest(prompt="hi", workdir_rel="proj/wt")
    assert req_default.allow_network is False
    req_allow = mod.WorkerAgenticRunRequest(prompt="hi", workdir_rel="proj/wt", allow_network=True)
    assert req_allow.allow_network is True
    run_default = mod.WorkerRunRequest(prompt="hi")
    assert run_default.allow_network is False
    run_allow = mod.WorkerRunRequest(prompt="hi", allow_network=True)
    assert run_allow.allow_network is True


def test_worker_codex_allow_network_flag_in_source():
    worker_src = (Path(__file__).parent.parent / "docker/worker.py").read_text(encoding="utf-8")
    assert "allow_network: bool = False" in worker_src
    assert "ALLOW_NETWORK_INSTALL" in worker_src
    assert "sandbox_workspace_write.network_access=true" in worker_src
