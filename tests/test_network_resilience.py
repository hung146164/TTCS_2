"""Regression tests for 30-minute+ internet outage resilience across CoreStore, OrchestrationEngine, and Worker."""
from __future__ import annotations

import asyncio
import sys
import tempfile
from datetime import timedelta
from pathlib import Path

from core.db import CoreStore, build_engine, utc_now
from core.engine.dispatcher import OrchestrationEngine
from core.engine.helpers import (
    TransientNetworkError,
    _is_transient_network_error,
    compute_network_backoff_seconds,
)


def _make_store(tmp: str) -> tuple[CoreStore, dict, dict]:
    db_path = Path(tmp) / "net_test.db"
    store = CoreStore(build_engine(db_path))
    proj = store.create_project(
        name="Outage Test App",
        product_type="Mobile App (Flutter)",
        workspace_path="./workspaces/outage-test",
        verify_command="",
        description="Test 30m network drop",
    )
    job = store.enqueue_job(
        proj["id"],
        task_id="CODE-T-02",
        role="Coding",
        title="Wave 2 UI",
        wave=2,
        payload={"task_id": "T-02"},
        max_attempts=2,
    )
    return store, proj, job


def test_transient_network_error_classification() -> None:
    assert _is_transient_network_error("Temporary failure in name resolution") is True
    assert _is_transient_network_error("[NETWORK_ERROR] [sid=abc12345] Agentic CLI mất kết nối mạng") is True
    assert _is_transient_network_error("SocketException: Failed host lookup: 'pub.dev'") is True
    assert _is_transient_network_error("HTTP 503 Service Unavailable") is True
    assert _is_transient_network_error("plain msg", TransientNetworkError("offline")) is True
    assert _is_transient_network_error("plain msg", ConnectionResetError("reset")) is True
    # Must NOT misclassify quota, auth, or app/gate errors as transient network outage
    assert _is_transient_network_error("HTTP 429 Too Many Requests: quota exceeded") is False
    assert _is_transient_network_error("401 Unauthorized: invalid api key") is False
    assert _is_transient_network_error("PreMergeGate CHẶN: file ngoài phạm vi") is False
    assert _is_transient_network_error("SyntaxError: unexpected token") is False


def test_backoff_schedule_caps_at_60s() -> None:
    assert [compute_network_backoff_seconds(i) for i in range(7)] == [10, 20, 30, 45, 60, 60, 60]


def test_30_minute_outage_preserves_attempts_and_resumes_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        store, proj, job = _make_store(tmp)
        claimed = store.claim_next_job()
        assert claimed is not None
        assert claimed["attempt"] == 1

        # Simulate stage_coding saving Git checkpoint + CLI session_id before raising network error
        store.update_job_metrics(
            claimed["id"],
            {"checkpoint_sha": "deadbeef1234", "cli_session_id": "sess-xyz-999"},
        )

        # Defer due to network drop -> attempt must NOT be burned, job returns to pending with future wait
        deferred = store.defer_job_for_network(
            claimed["id"],
            error="[NETWORK_ERROR] [sid=sess-xyz-999] Connection reset by peer",
            delay_seconds=30,
            max_wait_seconds=7200,
            lease_token=claimed["lease_token"],
        )
        assert deferred is not None
        assert deferred["status"] == "pending"
        assert deferred["attempt"] == 0  # NOT burned!
        assert deferred["metrics_json"]["checkpoint_sha"] == "deadbeef1234"
        assert deferred["metrics_json"]["cli_session_id"] == "sess-xyz-999"
        assert deferred["metrics_json"]["network_retries"] == 1

        # Immediate claim must NOT wake it before backoff expires
        assert store.claim_next_job() is None
        assert store.has_due_network_wait_jobs() is False

        # Simulate 30 minutes passing while internet is STILL offline
        past_started = (utc_now() - timedelta(minutes=30)).isoformat()
        past_due = (utc_now() - timedelta(seconds=5)).isoformat()
        store.update_job_metrics(
            claimed["id"],
            {"network_wait_started_at": past_started, "network_wait_until": past_due},
        )
        assert store.has_due_network_wait_jobs() is True

        # While still offline, postpone pushes it forward 60s WITHOUT failing (30m < 120m limit)
        res = store.postpone_due_network_wait_jobs(delay_seconds=60, max_wait_seconds=7200)
        assert res == {"postponed": 1, "expired": 0}
        assert store.claim_next_job(allow_network_wait=False) is None

        # Now internet comes back and wait_until is due -> claim succeeds with checkpoint + session intact!
        store.update_job_metrics(claimed["id"], {"network_wait_until": past_due})
        resumed = store.claim_next_job(allow_network_wait=True)
        assert resumed is not None
        assert resumed["id"] == claimed["id"]
        assert resumed["attempt"] == 1  # Still attempt 1/2!
        assert resumed["metrics_json"]["checkpoint_sha"] == "deadbeef1234"
        assert resumed["metrics_json"]["cli_session_id"] == "sess-xyz-999"
        assert "network_wait_until" not in resumed["metrics_json"]

        # Verify job.network_resumed event was recorded
        events = store.list_events(proj["id"])
        assert any(e["event_type"] == "job.network_resumed" for e in events)


def test_outage_exceeding_max_wait_fails_cleanly_preserving_checkpoint() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        store, proj, _job = _make_store(tmp)
        claimed = store.claim_next_job()
        assert claimed is not None
        store.update_job_metrics(claimed["id"], {"checkpoint_sha": "cafe9999"})
        store.defer_job_for_network(
            claimed["id"],
            error="Temporary failure in name resolution",
            delay_seconds=10,
            max_wait_seconds=7200,
            lease_token=claimed["lease_token"],
        )
        # Fast-forward > 2 hours outage
        old_start = (utc_now() - timedelta(minutes=125)).isoformat()
        past_due = (utc_now() - timedelta(seconds=5)).isoformat()
        store.update_job_metrics(
            claimed["id"],
            {"network_wait_started_at": old_start, "network_wait_until": past_due},
        )
        res = store.postpone_due_network_wait_jobs(delay_seconds=60, max_wait_seconds=7200)
        assert res == {"postponed": 0, "expired": 1}
        final_job = store.list_jobs(proj["id"])[0]
        assert final_job["status"] == "failed"
        assert final_job["metrics_json"]["checkpoint_sha"] == "cafe9999"


def test_dispatcher_defers_network_error_without_burning_attempts() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        store, proj, _job = _make_store(tmp)

        class DummyRunner:
            pass

        engine = OrchestrationEngine(
            store,
            DummyRunner(),  # type: ignore[arg-type]
            connectivity_checker=lambda: False,
            network_wait_max_seconds=7200,
        )

        async def _fake_coding_drop(job: dict) -> None:
            raise RuntimeError("[NETWORK_ERROR] [sid=s-112233] Temporary failure in name resolution")

        engine._run_coding_job = _fake_coding_drop  # type: ignore[method-assign]

        async def _run() -> None:
            ran = await engine.process_one_now()
            assert ran is not None

        asyncio.run(_run())
        after = store.list_jobs(proj["id"])[0]
        assert after["status"] == "pending"
        assert after["attempt"] == 0
        assert after["metrics_json"]["network_retries"] == 1
        assert "network_wait_until" in after["metrics_json"]


def test_worker_network_helpers_preserve_session_id() -> None:
    import importlib.util

    worker_path = Path(__file__).resolve().parents[1] / "docker" / "worker.py"
    spec = importlib.util.spec_from_file_location("worker_mod_test", str(worker_path))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    assert mod._is_worker_network_error("getaddrinfo EAI_AGAIN api.google.com") is True
    assert mod._is_worker_network_error("HTTP 429 quota exceeded") is False
    assert mod._is_worker_quota_error("usage limit reached") is True
    assert mod._extract_partial_session_id('{"session_id":"abc-123456","status":"ERROR"}') == "abc-123456"
