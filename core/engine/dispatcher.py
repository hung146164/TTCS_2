"""
Domain: Core OrchestrationEngine event loop, lease heartbeat, concurrency & stage dispatch.
Public: OrchestrationEngine
Depends: core.db, core.llm_runner, core.workspace_git, core.docker_sandbox, core.github_ci, stage_* mixins
CalledBy: app.py, routers.*
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Any, Callable

from ..db import CoreStore
from ..docker_sandbox import DockerSandboxRunner
from ..github_ci import GitHubCIConfigStore
from ..llm_runner import RoleLLMRunner, RoleNotAssignedError
from ..workspace_git import ProjectWorkspaceManager
from .helpers import (
    _is_quota_error,
    _is_transient_network_error,
    check_internet_connectivity,
    compute_network_backoff_seconds,
)
from .stage_architect import ArchitectStageMixin
from .stage_coding import CodingStageMixin
from .stage_deploy import DeployStageMixin
from .stage_pm_ba import PMBAStageMixin
from .stage_qa import QAStageMixin

logger = logging.getLogger("ai_orchestrator.engine")


class OrchestrationEngine(
    PMBAStageMixin,
    ArchitectStageMixin,
    CodingStageMixin,
    QAStageMixin,
    DeployStageMixin,
):
    """Consumes `execution_jobs` asynchronously and advances the PM/BA/Architect/Coding/QA/Deploy state machine."""

    def __init__(
        self,
        store: CoreStore,
        runner: RoleLLMRunner,
        *,
        workspace_mgr: ProjectWorkspaceManager | None = None,
        sandbox: DockerSandboxRunner | None = None,
        github_ci_store: GitHubCIConfigStore | None = None,
        plugin_registry: Any | None = None,
        max_concurrency: int = 6,
        connectivity_checker: Callable[[], bool] | None = None,
        network_wait_max_seconds: int = 7200,
    ):
        self.store = store
        self.runner = runner
        self.workspace_mgr = workspace_mgr or ProjectWorkspaceManager()
        self.sandbox = sandbox or DockerSandboxRunner()
        self.github_ci_store = github_ci_store
        self.plugin_registry = plugin_registry
        self._max_concurrency = max(1, int(max_concurrency))
        self._connectivity_checker = connectivity_checker or check_internet_connectivity
        self._network_wait_max_seconds = max(60, int(network_wait_max_seconds))
        self._last_net_probe_at: float = 0.0
        self._last_net_online: bool = True
        self._wakeup = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._active_tasks: set[asyncio.Task[Any]] = set()
        self._active_job_ids: set[str] = set()
        self._job_tasks: dict[str, asyncio.Task[Any]] = {}
        self._git_locks: dict[str, asyncio.Lock] = {}
        self._live_traces: dict[str, dict[str, Any]] = {}
        self._stop = False

    async def cancel_running_job(self, job_id: str, *, role: str = "", execution_id: str = "") -> bool:
        """Immediately stop an in-flight job's coroutine, sandbox container, and CLI worker subprocess."""
        if execution_id and hasattr(self.sandbox, "cancel_execution"):
            try:
                await asyncio.to_thread(self.sandbox.cancel_execution, execution_id)
            except Exception:
                pass
        if role and hasattr(self.runner, "cancel_execution"):
            try:
                await self.runner.cancel_execution(role=role, execution_id=execution_id or job_id)
            except Exception:
                pass
        task = self._job_tasks.get(job_id)
        if task and not task.done():
            task.cancel()
            return True
        return False

    def _git_lock(self, project_id: str) -> asyncio.Lock:
        lock = self._git_locks.get(project_id)
        if lock is None:
            lock = asyncio.Lock()
            self._git_locks[project_id] = lock
        return lock

    def notify(self) -> None:
        self._wakeup.set()

    def _reconcile_git_db_on_startup(self) -> int:
        """Minimal Git-DB crash recovery: if a `running` Coding job already merged onto `main`, mark it completed."""
        reconciled = 0
        for row in self.store.list_running_jobs():
            if row.get("role") != "Coding":
                continue
            payload = row.get("payload_json") or {}
            task_id = str(payload.get("task_id") or row.get("task_id") or "")
            if not task_id:
                continue
            try:
                exec_id = str(row.get("execution_id") or "")
                sha = self.workspace_mgr.find_task_merge_commit(row["project_id"], task_id, execution_id=exec_id)
                if not sha and exec_id:
                    # Legacy fallback for commits created before execution_id trailers existed
                    sha = self.workspace_mgr.find_task_merge_commit(row["project_id"], task_id)
            except Exception:
                sha = None
            if sha:
                self.store.complete_job(
                    row["id"],
                    worker_name=row.get("worker_name") or "Recovered",
                    model_used=row.get("model_used") or "git-reconciled",
                    result={"task_id": task_id, "commit_sha": sha, "reconciled": True},
                    metrics={"reconciled": True},
                )
                reconciled += 1
        return reconciled

    def start(self) -> None:
        if hasattr(self.sandbox, "cleanup_orphan_ephemeral_containers"):
            try:
                cleaned = self.sandbox.cleanup_orphan_ephemeral_containers()
                if cleaned:
                    logger.info("Removed %d orphan ephemeral sandbox container(s) on startup", cleaned)
            except Exception as exc:
                logger.warning("Orphan sandbox cleanup skipped: %s", exc)
        reconciled = self._reconcile_git_db_on_startup()
        if reconciled:
            logger.info("Reconciled %d already-merged Coding job(s) on startup", reconciled)
        recovered = self.store.recover_stale_jobs()
        if recovered:
            logger.info("Recovered %d stale running job(s) on startup", recovered)
            # Prune orphan worktrees left behind by interrupted containers so disk stays clean
            try:
                import shutil, subprocess
                for proj in self.store.list_projects():
                    ws = self.workspace_mgr.project_dir(proj["id"])
                    wt_root = ws / ".worktrees"
                    if wt_root.is_dir():
                        for entry in wt_root.iterdir():
                            if entry.is_dir():
                                shutil.rmtree(entry, ignore_errors=True)
                        if (ws / ".git").exists():
                            subprocess.run(["git", "-C", str(ws), "worktree", "prune"], check=False, timeout=5, capture_output=True)
            except Exception as exc:
                logger.warning("Orphan worktree prune skipped: %s", exc)
        if self._task is None or self._task.done():
            self._stop = False
            self._task = asyncio.create_task(self._loop(), name="orchestrator-dispatcher")

    async def stop(self) -> None:
        self._stop = True
        self._wakeup.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        if self._active_tasks:
            try:
                await asyncio.wait(list(self._active_tasks), timeout=4.0)
            except Exception:
                pass
        for task in list(self._active_tasks):
            if not task.done():
                task.cancel()
        if self._active_tasks:
            await asyncio.gather(*self._active_tasks, return_exceptions=True)
            self._active_tasks.clear()

    def _on_job_task_done(self, task: asyncio.Task[Any]) -> None:
        self._active_tasks.discard(task)
        if not task.cancelled():
            exc = task.exception()
            if exc:
                logger.exception("Unhandled error in background job task: %s", exc)
        self._wakeup.set()

    def _probe_connectivity_cached(self) -> bool:
        now = time.monotonic()
        if (now - self._last_net_probe_at) < 5.0:
            return self._last_net_online
        try:
            online = bool(self._connectivity_checker())
        except Exception:
            online = False
        self._last_net_probe_at = now
        self._last_net_online = online
        return online

    async def _loop(self) -> None:
        last_stale_sweep = time.monotonic()
        while not self._stop:
            try:
                if (time.monotonic() - last_stale_sweep) >= 60.0:
                    last_stale_sweep = time.monotonic()
                    try:
                        swept = await asyncio.to_thread(
                            self.store.recover_stale_jobs,
                            expired_only=True,
                            exclude_job_ids=set(self._active_job_ids),
                        )
                        if swept:
                            logger.info("Periodic stale-lease sweep recovered %d job(s)", swept)
                    except Exception as sweep_exc:
                        logger.warning("Periodic stale-lease sweep skipped: %s", sweep_exc)
                allow_network_wait = True
                if hasattr(self.store, "has_due_network_wait_jobs") and await asyncio.to_thread(
                    self.store.has_due_network_wait_jobs
                ):
                    online = await asyncio.to_thread(self._probe_connectivity_cached)
                    if not online:
                        allow_network_wait = False
                        await asyncio.to_thread(
                            self.store.postpone_due_network_wait_jobs,
                            delay_seconds=60,
                            max_wait_seconds=self._network_wait_max_seconds,
                        )
                while not self._stop and len(self._active_tasks) < self._max_concurrency:
                    claim_kwargs: dict[str, Any] = {"active_job_ids": set(self._active_job_ids)}
                    if not allow_network_wait:
                        claim_kwargs["allow_network_wait"] = False
                    job = await asyncio.to_thread(
                        self.store.claim_next_job,
                        **claim_kwargs,
                    )
                    if not job:
                        break
                    self._active_job_ids.add(job["id"])
                    t = asyncio.create_task(self.process_job(job), name=f"job-{job['task_id']}")
                    self._active_tasks.add(t)
                    t.add_done_callback(self._on_job_task_done)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception("Dispatcher loop error: %s", exc)
            self._wakeup.clear()
            try:
                await asyncio.wait_for(self._wakeup.wait(), timeout=2.0)
            except asyncio.TimeoutError:
                pass

    async def process_one_now(self) -> dict[str, Any] | None:
        """Helper for deterministic tests: claim and run one pending job synchronously."""
        job = self.store.claim_next_job(active_job_ids=set(self._active_job_ids))
        if not job:
            return None
        self._active_job_ids.add(job["id"])
        await self.process_job(job)
        return job

    async def _lease_heartbeat(
        self,
        job_id: str,
        lease_token: str | None,
        owner_task: asyncio.Task[Any] | None = None,
        *,
        role: str = "",
        execution_id: str = "",
    ) -> None:
        try:
            while True:
                await asyncio.sleep(60)
                ok = await asyncio.to_thread(
                    self.store.extend_job_lease,
                    job_id,
                    lease_token=lease_token,
                    lease_seconds=900,
                )
                if not ok:
                    logger.warning("Lease lost for job %s (fenced out) — cancelling active execution", job_id)
                    if execution_id and hasattr(self.sandbox, "cancel_execution"):
                        try:
                            await asyncio.to_thread(self.sandbox.cancel_execution, execution_id)
                        except Exception:
                            pass
                    if execution_id and role and hasattr(self.runner, "cancel_execution"):
                        try:
                            await self.runner.cancel_execution(role=role, execution_id=execution_id)
                        except Exception:
                            pass
                    if owner_task and not owner_task.done():
                        owner_task.cancel()
                    return
        except asyncio.CancelledError:
            return
        except Exception as exc:
            logger.warning("Lease heartbeat error for job %s: %s", job_id, exc)
            return

    async def process_job(self, job: dict[str, Any]) -> None:
        role = job["role"]
        project_id = job["project_id"]
        job_id = job["id"]
        lease_token = job.get("lease_token")
        execution_id = str(job.get("execution_id") or job_id)
        self._active_job_ids.add(job_id)
        # Immediately record the assigned worker/model so Live Flight Tracker displays live ownership from second 0
        try:
            resolve_fn = getattr(self.runner, "resolve_seat", None)
            if callable(resolve_fn) and hasattr(self.store, "set_job_runtime_info"):
                seat_hint = str((job.get("payload_json") or {}).get("dev_seat") or ("dev_1" if role == "Coding" else ""))
                conn_obj, _ = resolve_fn(role, seat_hint) if seat_hint else resolve_fn(role)
                if isinstance(conn_obj, dict):
                    self.store.set_job_runtime_info(
                        job_id,
                        worker_name=str(conn_obj.get("name") or ""),
                        model_used=str(conn_obj.get("model") or ""),
                    )
        except Exception:
            pass
        current_task = asyncio.current_task()
        if current_task is not None:
            self._job_tasks[job_id] = current_task
        hb_task = asyncio.create_task(
            self._lease_heartbeat(job_id, lease_token, current_task, role=role, execution_id=execution_id)
        )
        cb_token = None
        exec_token = None
        trace_token = None
        seen_trace_keys: set[tuple[str, str, str]] = set()
        persisted_trace_count = 0
        last_soft_persist_ts = 0.0
        try:
            from ..llm_runner import (
                ACTIVE_EXECUTION_ID,
                ACTIVE_LIVE_TRACE_CALLBACK,
                ACTIVE_WORKER_CALLBACK,
            )

            def _on_live_worker(w_name: str, w_model: str, idx: int, reason: str) -> None:
                if hasattr(self.store, "set_job_runtime_info"):
                    try:
                        self.store.set_job_runtime_info(job_id, worker_name=w_name, model_used=w_model)
                    except Exception:
                        pass
                if idx > 0:
                    try:
                        self.store.add_event(
                            project_id,
                            role,
                            "job.failover",
                            f"[{job.get('task_id')}] Failover sang dự phòng {w_name} ({w_model or 'CLI'}) sau lỗi: {reason[:120]}",
                            {"job_id": job_id, "worker_name": w_name, "model_used": w_model, "attempt_idx": idx},
                        )
                    except Exception:
                        pass

            def _on_live_trace(trace_data: dict[str, Any]) -> None:
                nonlocal persisted_trace_count, last_soft_persist_ts
                if not isinstance(trace_data, dict):
                    return
                items = list(trace_data.get("items") or [])[-30:]
                self._live_traces[job_id] = {
                    "execution_id": str(trace_data.get("execution_id") or execution_id),
                    "active": bool(trace_data.get("active", True)),
                    "status": str(trace_data.get("status") or ""),
                    "chars_received": int(trace_data.get("chars_received") or 0),
                    "updated_at": float(trace_data.get("updated_at") or time.time()),
                    "items": items,
                }
                if persisted_trace_count >= 25 or not items:
                    return
                now_ts = time.monotonic()
                for item in items:
                    if not isinstance(item, dict) or persisted_trace_count >= 25:
                        break
                    kind = str(item.get("kind") or "cmd")
                    verb = str(item.get("verb") or "")
                    target = str(item.get("target") or "")
                    text = str(item.get("text") or target or "")
                    if not text and not target:
                        continue
                    is_soft = kind in ("write", "think")
                    if is_soft and (now_ts - last_soft_persist_ts) < 2.5:
                        continue
                    milestone_text = (
                        re.sub(r"\s*·\s*[0-9.,]+k?\s*ký tự.*$", "", text).strip()
                        if verb == "Writing"
                        else text
                    )
                    dedup_key = (verb, target, milestone_text[:80] if is_soft else text)
                    if dedup_key in seen_trace_keys:
                        continue
                    seen_trace_keys.add(dedup_key)
                    if is_soft:
                        last_soft_persist_ts = now_ts
                    if verb in ("Analyzed", "Edited", "Created", "Ran", "Tool") and target:
                        summary = f"{verb} {target}"
                    elif verb == "Thinking":
                        summary = f"Thinking: {text}"
                    elif verb == "Writing":
                        summary = milestone_text or text
                    else:
                        summary = text or f"{verb} {target}".strip()
                    try:
                        self.store.add_event(
                            project_id,
                            role,
                            "ai.activity",
                            summary[:220],
                            {
                                "job_id": job_id,
                                "task_id": job.get("task_id"),
                                "kind": kind,
                                "verb": verb,
                                "target": target,
                                "detail": text,
                            },
                        )
                        persisted_trace_count += 1
                    except Exception:
                        pass

            cb_token = ACTIVE_WORKER_CALLBACK.set(_on_live_worker)
            exec_token = ACTIVE_EXECUTION_ID.set(execution_id)
            trace_token = ACTIVE_LIVE_TRACE_CALLBACK.set(_on_live_trace)
        except Exception:
            cb_token = None
            exec_token = None
            trace_token = None
        try:
            if role == "PM":
                await self._run_pm_job(job)
            elif role == "BA":
                await self._run_ba_job(job)
            elif role == "Architect":
                await self._run_architect_job(job)
            elif role == "Coding":
                await self._run_coding_job(job)
            elif role == "QA":
                await self._run_qa_job(job)
            elif role == "Deploy":
                payload = job.get("payload_json") or {}
                kind = str(payload.get("kind") or "")
                if kind == "ci_build_apk":
                    await self._run_ci_build_apk_job(job)
                elif kind == "local_build_apk":
                    await self._run_local_build_apk_job(job)
                else:
                    await self._run_deploy_job(job)
            else:
                self.store.fail_job(job["id"], error=f"Vai trò không được hỗ trợ: {role}", block=True, lease_token=lease_token)
        except RoleNotAssignedError as exc:
            self.store.fail_job(job["id"], error=str(exc), block=True, lease_token=lease_token)
            self.store.add_message(
                project_id,
                sender="pm",
                role="System",
                content=f"Không thể chạy ticket `{job['task_id']}`: {exc}",
                actions=[f"job.blocked({job['task_id']})"],
            )
        except asyncio.CancelledError:
            logger.warning("Job %s cancelled (lease lost or shutdown)", job["task_id"])
            raise
        except Exception as exc:
            err = str(exc) or type(exc).__name__
            is_quota = _is_quota_error(err)
            is_non_retryable = (
                is_quota
                or "PreMerge path gate CHẶN" in err
                or "PreMergeGate CHẶN" in err
                or "Docker Sandbox verify thất bại" in err
            )
            is_network = (not is_non_retryable) and _is_transient_network_error(err, exc)
            if is_network and hasattr(self.store, "defer_job_for_network"):
                prev_retries = int((job.get("metrics_json") or {}).get("network_retries") or 0)
                delay_s = compute_network_backoff_seconds(prev_retries)
                deferred = self.store.defer_job_for_network(
                    job["id"],
                    error=err,
                    delay_seconds=delay_s,
                    max_wait_seconds=self._network_wait_max_seconds,
                    lease_token=lease_token,
                )
                if deferred is not None:
                    self._last_net_probe_at = 0.0  # force fresh probe when backoff elapses
                    if prev_retries == 0:
                        self.store.add_message(
                            project_id,
                            sender="pm",
                            role="System",
                            content=(
                                f"Mạng tạm gián đoạn khi chạy `{job['task_id']}` ({role}). "
                                f"Hệ thống đã lưu checkpoint & KHÔNG trừ lượt retry; sẽ tự dò mạng và chạy tiếp ngay khi có internet trở lại (chờ tối đa {int(self._network_wait_max_seconds // 60)} phút)."
                            ),
                            actions=[f"job.network_wait({job['task_id']})"],
                        )
                    return
            updated = self.store.fail_job(job["id"], error=err, block=is_non_retryable, lease_token=lease_token)
            if is_quota and updated:
                try:
                    self.store.update_job_metrics(job["id"], {"block_reason": "quota"})
                except Exception:
                    pass
            if updated and updated["status"] in ("failed", "blocked"):
                hint = (
                    "\n\nGợi ý: Tài khoản/worker đang hết hạn mức (quota). Hãy sang tab **Đội ngũ AI** đổi sang worker/API khác rồi bấm **Thử lại** ở Bảng việc."
                    if is_quota
                    else ""
                )
                self.store.add_message(
                    project_id,
                    sender="pm",
                    role="System",
                    content=f"Ticket `{job['task_id']}` ({role}) dừng ({updated['status']}):\n{err}{hint}",
                    actions=[f"job.{updated['status']}({job['task_id']})"],
                )
        finally:
            if cb_token is not None or exec_token is not None or trace_token is not None:
                try:
                    from ..llm_runner import (
                        ACTIVE_EXECUTION_ID,
                        ACTIVE_LIVE_TRACE_CALLBACK,
                        ACTIVE_WORKER_CALLBACK,
                    )
                    if cb_token is not None:
                        ACTIVE_WORKER_CALLBACK.reset(cb_token)
                    if exec_token is not None:
                        ACTIVE_EXECUTION_ID.reset(exec_token)
                    if trace_token is not None:
                        ACTIVE_LIVE_TRACE_CALLBACK.reset(trace_token)
                except Exception:
                    pass
            hb_task.cancel()
            try:
                await hb_task
            except asyncio.CancelledError:
                pass
            self._live_traces.pop(job_id, None)
            self._active_job_ids.discard(job_id)
            self._job_tasks.pop(job_id, None)

    def _emit_progress(self, project_id: str, job: dict[str, Any], step: str, detail: str = "") -> None:
        try:
            self.store.extend_job_lease(job["id"], lease_token=job.get("lease_token"), lease_seconds=900)
        except Exception:
            pass
        self.store.add_event(
            project_id,
            job["role"],
            "job.progress",
            f"[{job['task_id']}] {step}",
            {
                "job_id": job["id"],
                "task_id": job["task_id"],
                "step": step,
                "detail": detail[:6000] if detail else "",
            },
        )
