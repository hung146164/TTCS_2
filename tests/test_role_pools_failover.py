"""Tests for Per-Role Agent Pool, Active/Fallback Boundary API, and RoleLLMRunner Auto-Failover."""
from __future__ import annotations

import asyncio
import json
import sqlite3
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

import app as server_app
from core.coding_squad import discover_coding_dev_seats
from core.llm_runner import AgenticNotSupportedError, RoleLLMRunner, RoleNotAssignedError
from core.role_pools import (
    ROLE_POOL_SPECS,
    build_role_pools_from_assignments,
    compile_role_pools_to_assignments,
    is_failover_eligible_error,
)


class _DummyPayload(BaseModel):
    answer: str


@pytest.fixture
def isolated_client(tmp_path, monkeypatch):
    with sqlite3.connect(server_app.DATA / "workspace.db") as source, sqlite3.connect(
        tmp_path / "workspace.db"
    ) as target:
        source.backup(target)
    monkeypatch.setattr(server_app, "DATA", tmp_path)
    return TestClient(server_app.app)


def test_compile_and_rebuild_role_pools_with_coding_boundary():
    pools_in = {
        "PM": {
            "active_limit": 1,
            "active": ["conn_pm_1"],
            "fallback": ["conn_pm_fb1", "conn_pm_fb2"],
            "specialists": {},
        },
        "Coding": {
            "active_limit": 2,
            "active": ["conn_dev1", "conn_dev2"],
            "fallback": ["conn_fb1"],
            "specialists": {"Coding:lead": "conn_lead", "Coding:reviewer": ""},
        },
    }
    flat, limits = compile_role_pools_to_assignments(pools_in)
    assert flat["PM"] == "conn_pm_1"
    assert flat["PM:fallback_1"] == "conn_pm_fb1"
    assert flat["PM:fallback_2"] == "conn_pm_fb2"
    assert flat["Coding"] == "conn_dev1"
    assert flat["Coding:dev_1"] == "conn_dev1"
    assert flat["Coding:dev_2"] == "conn_dev2"
    assert flat["Coding:dev_3"] == ""
    assert flat["Coding:fallback_1"] == "conn_fb1"
    assert flat["Coding:lead"] == "conn_lead"
    assert limits["Coding"] == 2

    rebuilt = build_role_pools_from_assignments(flat, limits)
    assert rebuilt["Coding"]["active_limit"] == 2
    assert rebuilt["Coding"]["active"] == ["conn_dev1", "conn_dev2"]
    assert rebuilt["Coding"]["fallback"] == ["conn_fb1"]
    assert rebuilt["Coding"]["specialists"]["Coding:lead"] == "conn_lead"
    assert rebuilt["PM"]["fallback"] == ["conn_pm_fb1", "conn_pm_fb2"]

    # Exceeding active max for single-active role or Coding must fail validation
    with pytest.raises(ValueError):
        compile_role_pools_to_assignments({"PM": {"active": ["a", "b"], "fallback": []}})
    with pytest.raises(ValueError):
        compile_role_pools_to_assignments({"Coding": {"active": ["a", "b", "c", "d"], "fallback": []}})


def test_api_role_pools_roundtrip_dead_guard_and_coding_squad_discovery(isolated_client):
    c1 = isolated_client.post(
        "/api/connections",
        json={"name": "Dev1", "provider": "compatible", "model": "m1", "endpoint": "http://localhost:11434/v1"},
    ).json()["id"]
    c2 = isolated_client.post(
        "/api/connections",
        json={"name": "Dev2", "provider": "compatible", "model": "m2", "endpoint": "http://localhost:11434/v1"},
    ).json()["id"]
    c3 = isolated_client.post(
        "/api/connections",
        json={"name": "Backup1", "provider": "compatible", "model": "m3", "endpoint": "http://localhost:11434/v1"},
    ).json()["id"]
    c_lead = isolated_client.post(
        "/api/connections",
        json={"name": "TechLead", "provider": "compatible", "model": "m-lead", "endpoint": "http://localhost:11434/v1"},
    ).json()["id"]
    c_dead = isolated_client.post(
        "/api/connections",
        json={"name": "DeadWorker", "provider": "compatible", "model": "m-dead", "endpoint": "http://localhost:11434/v1"},
    ).json()["id"]

    with server_app.connect() as db:
        db.execute("UPDATE connections SET status='ok' WHERE id IN (?,?,?,?)", (c1, c2, c3, c_lead))
        db.execute("UPDATE connections SET status='error', detail='dead' WHERE id=?", (c_dead,))

    # Blocking dead connection even in fallback slot
    bad = isolated_client.put(
        "/api/roles",
        json={"role_pools": {"PM": {"active_limit": 1, "active": [c1], "fallback": [c_dead]}}},
    )
    assert bad.status_code == 409

    # Valid save: 2 active Coding devs + 1 fallback + 1 Lead
    resp = isolated_client.put(
        "/api/roles",
        json={
            "role_pools": {
                "Coding": {
                    "active_limit": 2,
                    "active": [c1, c2],
                    "fallback": [c3],
                    "specialists": {"Coding:lead": c_lead},
                },
                "PM": {
                    "active_limit": 1,
                    "active": [c_lead],
                    "fallback": [c3],
                    "specialists": {},
                },
            }
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["role_pools"]["Coding"]["active_limit"] == 2
    assert body["role_pools"]["Coding"]["active"] == [c1, c2]
    assert body["role_pools"]["Coding"]["fallback"] == [c3]
    assert body["role_pools"]["Coding"]["specialists"]["Coding:lead"] == c_lead

    state = isolated_client.get("/api/state").json()
    assert "role_specs" in state and state["role_specs"]["Coding"]["max_active"] == 3
    assert state["role_specs"]["PM"]["max_active"] == 1
    assert state["role_pools"]["Coding"]["active"] == [c1, c2]
    assert state["role_pools"]["Coding"]["fallback"] == [c3]

    # Crucial: discover_coding_dev_seats sees ONLY the 2 active devs, NOT the fallback c3!
    runner = RoleLLMRunner(server_app._resolve_role_connection)
    seats, seat_conns = discover_coding_dev_seats(runner)
    assert seats == ["dev_1", "dev_2"]
    assert seat_conns["dev_1"] == c1
    assert seat_conns["dev_2"] == c2


def test_runner_auto_failover_json_and_text_on_quota_or_outage(monkeypatch):
    conns = {
        "PM": {
            "id": "c_primary",
            "name": "Primary-429",
            "provider": "openai",
            "endpoint": "http://primary.local/v1",
            "model": "gpt-primary",
            "secret": "k1",
        },
        "PM:fallback_1": {
            "id": "c_fb1",
            "name": "Fallback-Healthy",
            "provider": "openai",
            "endpoint": "http://fallback.local/v1",
            "model": "gpt-backup",
            "secret": "k2",
        },
    }
    runner = RoleLLMRunner(lambda key: conns.get(key))
    calls: list[str] = []

    async def fake_api_provider(**kwargs: Any):
        calls.append(kwargs["model"])
        if kwargs["model"] == "gpt-primary":
            raise RuntimeError("openai HTTP 429: quota exceeded")
        return json.dumps({"answer": "from-fallback"}), {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15}

    monkeypatch.setattr("core.llm_runner._call_api_provider", fake_api_provider)

    parsed, meta = asyncio.run(
        runner.invoke_json(
            role="PM",
            system_prompt="sys",
            user_prompt="usr",
            output_type=_DummyPayload,
        )
    )
    assert parsed.answer == "from-fallback"
    assert calls == ["gpt-primary", "gpt-backup"]
    assert meta["connection_name"] == "Fallback-Healthy"
    assert meta["failover"]["used"] is True
    assert meta["failover"]["from_connection"] == "Primary-429"
    assert meta["failover"]["to_connection"] == "Fallback-Healthy"
    assert meta["failover"]["fallback_slot"] == "PM:fallback_1"

    # Also verify invoke_text failover
    calls.clear()
    text, text_meta = asyncio.run(
        runner.invoke_text(
            role="PM",
            system_prompt="sys",
            user_prompt="usr",
        )
    )
    assert "from-fallback" in text
    assert calls == ["gpt-primary", "gpt-backup"]
    assert text_meta["failover"]["used"] is True


def test_runner_agentic_failover_to_managed_fallback_and_clears_stale_session(monkeypatch):
    conns = {
        "Coding": {
            "id": "w1",
            "name": "Worker-Dead",
            "provider": "managed",
            "endpoint": "aaaa1111bbbb2222cccc3333dddd4444",
            "model": "gemini-3-pro",
        },
        "Coding:dev_1": {
            "id": "w1",
            "name": "Worker-Dead",
            "provider": "managed",
            "endpoint": "aaaa1111bbbb2222cccc3333dddd4444",
            "model": "gemini-3-pro",
        },
        "Coding:fallback_1": {
            "id": "w2",
            "name": "Worker-Backup",
            "provider": "managed",
            "endpoint": "eeee5555ffff6666aaaa7777bbbb8888",
            "model": "gpt-5.3-codex",
        },
    }
    runner = RoleLLMRunner(lambda key: conns.get(key))
    sent_payloads: list[tuple[str, dict[str, Any]]] = []

    class FakeResp:
        def __init__(self, status_code: int, body: dict[str, Any]):
            self.status_code = status_code
            self._body = body
            self.text = json.dumps(body)

        def json(self):
            return self._body

    class FakeHttp:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url: str, json: dict[str, Any]):
            sent_payloads.append((url, dict(json)))
            if "aaaa1111" in url:
                return FakeResp(503, {"detail": "Worker container exited / quota exhausted"})
            return FakeResp(200, {"text": "Fixed by backup worker", "model": "gpt-5.3-codex", "session_id": "new-sid-2"})

    monkeypatch.setattr("core.llm_runner.httpx.AsyncClient", FakeHttp)

    summary, meta = asyncio.run(
        runner.invoke_agentic_workspace(
            role="Coding",
            seat="dev_1",
            prompt="fix bug",
            workdir_rel="w/task1",
            session_id="old-dead-sid",
        )
    )
    assert summary == "Fixed by backup worker"
    assert len(sent_payloads) == 2
    assert sent_payloads[0][1].get("session_id") == "old-dead-sid"
    assert "session_id" not in sent_payloads[1][1]  # Stale session cleared on failover!
    assert meta["connection_name"] == "Worker-Backup"
    assert meta["failover"]["used"] is True
    assert meta["failover"]["fallback_slot"] == "Coding:fallback_1"


def test_failover_error_classifier_boundaries():
    assert is_failover_eligible_error(RuntimeError("openai HTTP 429: Too Many Requests")) is True
    assert is_failover_eligible_error(RuntimeError("Worker a2: hết quota 5 giờ")) is True
    assert is_failover_eligible_error(httpx.ConnectTimeout("timed out")) is True
    assert is_failover_eligible_error(asyncio.CancelledError()) is False
    assert is_failover_eligible_error(RoleNotAssignedError("no role")) is False
    assert is_failover_eligible_error(AgenticNotSupportedError("no agentic")) is False
    assert is_failover_eligible_error(json.JSONDecodeError("bad", "x", 0)) is False
    assert ROLE_POOL_SPECS["Coding"]["min_active"] == 1
    assert ROLE_POOL_SPECS["Coding"]["max_active"] == 3
