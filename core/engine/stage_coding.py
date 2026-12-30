"""
Domain: Stage 3 (Coding in isolated Git Worktree, Agentic CLI, Scope Guard, Autofix & Bugfix).
Public: CodingStageMixin (_run_coding_job, enqueue_next_coding_task, _normalize_flutter_verify_commands)
Depends: core.contracts, core.docker_sandbox, core.workspace_git, core.runtime_stacks, core.engine.prompts
CalledBy: core.engine.dispatcher.OrchestrationEngine.process_job
"""
from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import re
import time
from pathlib import Path
from typing import Any

from ..budget_escalation import TaskBudgetTracker, classify_failure, decide_next_coding_action
from ..coding_squad import (
    discover_coding_dev_seats,
    is_dart_fix_worth_running,
    is_native_only_diff,
    is_solo_final_integration_task,
    route_bugs_to_owners,
    select_parallel_ready_tasks,
    update_module_ownership,
)
from ..company_memory import (
    extract_lesson_from_bugfix,
    extract_lesson_from_pr_finding,
    format_lessons_for_prompt,
    select_relevant_lessons,
)
from ..spec_kit import (
    build_standalone_bugfix_brief,
    render_constitution,
    sanitize_bug_slug,
    write_bugfix_verdict,
)
from ..contracts import (
    CodingTaskResponseEnvelope,
    PRDefenseResponseEnvelope,
    PRLeadRulingEnvelope,
    PRReviewEnvelope,
    parse_coding_response,
)
from ..context_slicer import build_surgical_repo_context
from ..harness_gates import (
    AUTO_HEALABLE_PROTECTED_PATHS,
    DEFAULT_PROTECTED_PATHS,
    check_pre_merge_paths,
    classify_protected_hits,
    clean_raw_verify_logs_tail,
    distill_failure_summary,
    find_protected_path_conflicts,
    run_static_micro_gates,
    slice_sandbox_error,
)
from ..llm_runner import AgenticNotSupportedError, RoleLLMRunner
from ..plugin_registry import ensure_flutter_analysis_excludes_packages
from ..runtime_stacks import get_runtime_stack
from ..workspace_git import _run_git as _run_git_cmd
from ..skills import load_domain_playbook, load_stack_skill
from .helpers import (
    TransientNetworkError,
    _build_metrics,
    _is_transient_network_error,
    _merge_usage,
)
from .prompts import (
    CODING_AGENTIC_PROMPT,
    CODING_SYSTEM_PROMPT,
    PR_DIFF_REVIEW_PROMPT,
    PR_LEAD_TIEBREAKER_PROMPT,
    PR_OWNER_DEFENSE_PROMPT,
)


class CodingStageMixin:
    @staticmethod
    def _normalize_flutter_verify_commands(commands: list[str]) -> list[str]:
        out: list[str] = []
        for raw in commands or []:
            c = (raw or "").strip()
            if not c:
                continue
            low = c.lower()
            # Filter out commands incompatible with air-gapped `--network none` Flutter verify sandbox
            if any(
                bad in low
                for bad in (
                    "~/.pub-cache",
                    "flutter build apk",
                    "gradlew",
                    "app-debug.apk",
                    "app-release.apk",
                    "http.server",
                )
            ):
                continue
            if "&&" not in c:
                if re.match(r"^flutter\s+pub\s+get\b", c):
                    if "--offline" not in c:
                        c += " --offline"
                elif re.match(r"^flutter\s+analyze\b", c):
                    if "--no-pub" not in c:
                        c += " --no-pub"
                    if "--no-fatal-infos" not in c:
                        c += " --no-fatal-infos"
                elif re.match(r"^flutter\s+test\b", c):
                    if "--no-pub" not in c:
                        c += " --no-pub"
                elif re.match(r"^flutter\s+build\s+web\b", c):
                    if "--no-pub" not in c:
                        c += " --no-pub"
                    if "--no-wasm-dry-run" not in c:
                        c += " --no-wasm-dry-run"
            if re.search(r"\bflutter\s+test\b", c) and "--reporter" not in c and not re.search(r"(?:^|\s)-r(?:\s|=)", c):
                c = re.sub(r"(\bflutter\s+test\b)", r"\1 --reporter expanded", c)
            out.append(c)
        return out or ["flutter analyze --no-pub --no-fatal-infos", "flutter test --reporter expanded --no-pub"]

    async def _invoke_coding(
        self,
        *,
        user_prompt: str,
        timeout_seconds: int = 900,
        seat: str | None = None,
        execution_id: str = "",
    ) -> tuple[CodingTaskResponseEnvelope, dict[str, Any]]:
        # Support test mocks that override invoke_json without overriding invoke_text
        if type(self.runner).invoke_text is RoleLLMRunner.invoke_text and type(self.runner).invoke_json is not RoleLLMRunner.invoke_json:
            sig = inspect.signature(self.runner.invoke_json)
            kwargs: dict[str, Any] = {
                "role": "Coding",
                "system_prompt": CODING_SYSTEM_PROMPT,
                "user_prompt": user_prompt,
                "output_type": CodingTaskResponseEnvelope,
                "timeout_seconds": timeout_seconds,
            }
            if "seat" in sig.parameters:
                kwargs["seat"] = seat
            if "execution_id" in sig.parameters:
                kwargs["execution_id"] = execution_id
            return await self.runner.invoke_json(**kwargs)
        last_err: Exception | None = None
        prompt = user_prompt
        sig_text = inspect.signature(self.runner.invoke_text)
        for attempt in range(2):
            kwargs_t: dict[str, Any] = {
                "role": "Coding",
                "system_prompt": CODING_SYSTEM_PROMPT,
                "user_prompt": prompt,
                "timeout_seconds": timeout_seconds,
            }
            if "seat" in sig_text.parameters:
                kwargs_t["seat"] = seat
            if "execution_id" in sig_text.parameters:
                kwargs_t["execution_id"] = execution_id
            raw_text, meta = await self.runner.invoke_text(**kwargs_t)
            try:
                return parse_coding_response(raw_text), meta
            except Exception as exc:
                last_err = exc
                if attempt == 0:
                    prompt = (
                        f"{user_prompt}\n\n--- REPAIR ---\n"
                        f"Định dạng trước không đọc được ({exc}). Hãy trả lời ĐÚNG các khối "
                        "`<<<SUMMARY>>>...<<<END_SUMMARY>>>` và `<<<FILE:path>>>...<<<END_FILE>>>`, KHÔNG gọi tool ngoài."
                    )
                    continue
                raise RuntimeError(f"Coding không trả về đúng định dạng khối tệp: {last_err}") from exc
        raise RuntimeError(f"Coding thất bại: {last_err}")

    def _completed_coding_task_ids(self, project_id: str) -> set[str]:
        src_art = self.store.get_latest_artifact(project_id, "source_code")
        done: set[str] = set()
        if src_art:
            for item in (src_art.get("data_json") or {}).get("completed_tasks") or []:
                if item.get("task_id"):
                    done.add(str(item["task_id"]))
        return done

    def _list_active_coding_jobs(self, project_id: str, *, exclude_job_id: str | None = None) -> list[dict[str, Any]]:
        if hasattr(self.store, "list_active_jobs"):
            return self.store.list_active_jobs(project_id, "Coding", exclude_job_id=exclude_job_id)
        active = self.store.has_active_job(project_id, "Coding", exclude_job_id=exclude_job_id)
        return [active] if active else []

    def enqueue_ready_coding_tasks(
        self,
        project_id: str,
        *,
        exclude_job_id: str | None = None,
        skip_user_cancelled: bool = False,
    ) -> list[dict[str, Any]]:
        """
        Schedule ALL dependency-ready Coding tasks that can safely execute IN PARALLEL across distinct
        configured dev seats (`Coding:dev_1`, `Coding:dev_2`, `Coding:dev_3`) with 0-token `allowed_files`
        Overlap Guard so concurrent Git Worktrees never conflict.
        """
        task_art = self.store.get_latest_artifact(project_id, "task_contract")
        if not task_art:
            return []
        tasks = list((task_art.get("data_json") or {}).get("tasks") or [])
        if not tasks:
            return []

        all_jobs = self.store.list_jobs(project_id)
        if skip_user_cancelled:
            latest_by_task: dict[str, dict[str, Any]] = {}
            for existing_job in all_jobs:
                if existing_job.get("role") != "Coding":
                    continue
                ep = existing_job.get("payload_json") or {}
                if ep.get("kind") != "code_task":
                    continue
                tid = str(ep.get("task_id") or "")
                if tid and tid not in latest_by_task:
                    latest_by_task[tid] = existing_job
            cancelled_tids = {
                tid
                for tid, lj in latest_by_task.items()
                if lj.get("status") == "blocked" and "Đã hủy bởi người dùng" in str(lj.get("last_error") or "")
            }
            if cancelled_tids:
                tasks = [t for t in tasks if str(t.get("id") or "") not in cancelled_tids]
                if not tasks:
                    return []

        done = self._completed_coding_task_ids(project_id)
        active_jobs = self._list_active_coding_jobs(project_id, exclude_job_id=exclude_job_id)
        available_seats, seat_conns = discover_coding_dev_seats(self.runner)
        seat_usage_counts: dict[str, int] = {s: 0 for s in available_seats}
        for existing_job in all_jobs:
            if existing_job.get("role") != "Coding":
                continue
            ep = existing_job.get("payload_json") or {}
            if ep.get("kind") != "code_task":
                continue
            eseat = str(ep.get("seat") or "dev_1").strip()
            if eseat in seat_usage_counts:
                seat_usage_counts[eseat] += 1
        ready_pairs = select_parallel_ready_tasks(
            tasks,
            completed_task_ids=done,
            active_coding_jobs=active_jobs,
            available_seats=available_seats,
            seat_connections=seat_conns,
            seat_usage_counts=seat_usage_counts,
        )
        if not ready_pairs:
            return []

        enqueued: list[dict[str, Any]] = []
        for t, seat in ready_pairs:
            tid = str(t.get("id") or "")
            code_task_id = f"CODE-{tid}"
            job = self.store.enqueue_job(
                project_id,
                task_id=code_task_id,
                role="Coding",
                title=f"Thi công {tid} [{seat}]: {t.get('title', '')}",
                wave=int(t.get("wave") or 1),
                payload={"kind": "code_task", "task_id": tid, "task": t, "seat": seat},
            )
            if hasattr(self.store, "supersede_failed_jobs_for_task"):
                self.store.supersede_failed_jobs_for_task(project_id, code_task_id, new_job_id=job["id"])
            enqueued.append(job)

        if len(enqueued) > 1:
            summary_pairs = ", ".join(
                f"{j['task_id']}→{(j.get('payload_json') or {}).get('seat', 'dev_1')}" for j in enqueued
            )
            self.store.add_event(
                project_id,
                "Coding",
                "coding.parallel_wave_dispatched",
                f"⚡ Phóng song song {len(enqueued)} Dev trên các Git Worktree độc lập: {summary_pairs}",
                {
                    "jobs": [
                        {"job_id": j["id"], "task_id": j["task_id"], "seat": (j.get("payload_json") or {}).get("seat", "dev_1")}
                        for j in enqueued
                    ],
                    "available_seats": available_seats,
                },
            )
        self.notify()
        return enqueued

    def enqueue_next_coding_task(self, project_id: str, *, exclude_job_id: str | None = None) -> dict[str, Any] | None:
        """Backward-compatible helper: schedules all ready parallel tasks and returns the first enqueued job."""
        jobs = self.enqueue_ready_coding_tasks(project_id, exclude_job_id=exclude_job_id)
        return jobs[0] if jobs else None

    def enqueue_owner_routed_bugfixes(
        self,
        project_id: str,
        *,
        bugs: list[dict[str, Any]],
        qa_logs: str = "",
        user_instruction: str = "",
        task_prefix: str = "BUGFIX",
        title_prefix: str = "Sửa lỗi",
    ) -> list[dict[str, Any]]:
        """
        Route QA bugs or user hotfixes directly to the dev seat (`owner_seat`) that authored the affected
        module(s) and resume its `cli_session_id`! Splits disjoint multi-module bugs into parallel jobs.
        """
        src_art = self.store.get_latest_artifact(project_id, "source_code")
        src_data = (src_art.get("data_json") or {}) if src_art else {}
        ownership = src_data.get("module_ownership") or {}
        known_files = list(src_data.get("file_tree") or [])
        available_seats, _ = discover_coding_dev_seats(self.runner)

        dispatches = route_bugs_to_owners(
            bugs,
            ownership,
            qa_logs=qa_logs,
            user_instruction=user_instruction,
            known_files=known_files,
            available_seats=available_seats,
        )

        seq_base = len(self.store.list_jobs(project_id)) + 1
        enqueued: list[dict[str, Any]] = []
        multi = len(dispatches) > 1
        for idx, d in enumerate(dispatches):
            seat = str(d.get("seat") or "dev_1")
            owner_tid = str(d.get("owner_task_id") or "")
            d_bugs = list(d.get("bugs") or bugs)
            tid = f"{task_prefix}-{seq_base + idx:02d}" + (f"-{seat}" if multi else "")
            owner_tag = f" [{seat}" + (f" · chủ {owner_tid}]" if owner_tid else "]")
            if user_instruction:
                title = f"{title_prefix}{owner_tag}: {user_instruction[:65]}"
            else:
                title = f"{title_prefix}{owner_tag} ({len(d_bugs)} lỗi)"
            payload_obj: dict[str, Any] = {
                "kind": "fix_bugs",
                "seat": seat,
                "owner_task_id": owner_tid,
                "owner_cli_session_id": str(d.get("owner_cli_session_id") or ""),
                "owner_worker_id": str(d.get("owner_worker_id") or ""),
                "routing_reason": str(d.get("routing_reason") or ""),
                "bugs": d_bugs,
                "qa_logs": qa_logs,
            }
            if user_instruction:
                payload_obj["user_instruction"] = user_instruction
            job = self.store.enqueue_job(
                project_id,
                task_id=tid,
                role="Coding",
                title=title,
                payload=payload_obj,
            )
            enqueued.append(job)

        if enqueued:
            routes_txt = ", ".join(
                f"{j['task_id']}→{(j.get('payload_json') or {}).get('seat', 'dev_1')}"
                + (f" ({(j.get('payload_json') or {}).get('routing_reason')})" if (j.get("payload_json") or {}).get("routing_reason") else "")
                for j in enqueued
            )
            self.store.add_event(
                project_id,
                "Coding",
                "coding.owner_routed_bugfix",
                f"🎯 Định tuyến sửa lỗi theo chính chủ module ({len(enqueued)} luồng): {routes_txt}",
                {
                    "parallel": len(enqueued) > 1,
                    "dispatches": [
                        {
                            "job_id": j["id"],
                            "task_id": j["task_id"],
                            "seat": (j.get("payload_json") or {}).get("seat", "dev_1"),
                            "owner_task_id": (j.get("payload_json") or {}).get("owner_task_id", ""),
                            "routing_reason": (j.get("payload_json") or {}).get("routing_reason", ""),
                        }
                        for j in enqueued
                    ],
                },
            )
            self.notify()
        return enqueued

    def _extract_traceback_files(self, logs: str, project_files: list[str]) -> list[str]:
        """Find existing project files referenced in pytest/Python/Node failure tracebacks for controlled patch escalation."""
        if not logs or not project_files:
            return []
        found: list[str] = []
        for f in project_files:
            if f in logs and f not in found:
                found.append(f)
        return found[:6]

    def _detect_web_start_command(self, project_id: str, file_tree: list[str], dep_art: dict[str, Any] | None = None) -> str:
        if dep_art:
            cmd = str((dep_art.get("data_json") or {}).get("start_command") or "").strip()
            if cmd:
                return cmd
        if "app/main.py" in file_tree:
            return "uvicorn app.main:app --host 127.0.0.1 --port 8000"
        if "backend/main.py" in file_tree:
            return "uvicorn backend.main:app --host 127.0.0.1 --port 8000"
        if "main.py" in file_tree:
            return "uvicorn main:app --host 127.0.0.1 --port 8000"
        if "package.json" in file_tree:
            return "PORT=8000 npm start"
        return ""

    def _extract_template_routes(self, project_id: str) -> list[str]:
        """Deterministically extract internal `<a href="/...">` routes from HTML templates for QA audit."""
        repo = self.workspace_mgr.project_dir(project_id)
        routes: list[str] = ["/"]
        if not repo.exists():
            return routes
        for p in sorted(repo.rglob("*.html")):
            if any(part in (".git", ".worktrees", "node_modules", ".venv") for part in p.parts):
                continue
            try:
                txt = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for m in re.finditer(r'href=["\'](/[^"\'#?{]+)', txt):
                href = m.group(1).strip()
                if href.startswith("/static/") or href.startswith("/api/"):
                    continue
                if href not in routes and len(routes) < 15:
                    routes.append(href)
        return routes

    async def _maybe_run_dependency_install(
        self,
        *,
        project_id: str,
        job: dict[str, Any],
        worktree_dir: Path,
        rel_workdir: str,
        policy: dict[str, Any],
        stack_image: str,
    ) -> dict[str, Any] | None:
        """Phase 3: Run 2-phase controlled network install if dependency manifests changed and policy allows."""
        mode = str(policy.get("network_install") or "block")
        req_file = worktree_dir / "requirements.txt"
        pkg_file = worktree_dir / "package.json"
        pub_file = worktree_dir / "pubspec.yaml"
        if not req_file.exists() and not pkg_file.exists() and not pub_file.exists():
            return None

        hasher = hashlib.sha256()
        install_cmds: list[str] = []
        safe_pid = re.sub(r"[^A-Za-z0-9._-]", "_", project_id)
        if req_file.exists():
            raw_req = req_file.read_text(encoding="utf-8", errors="replace")
            hasher.update(raw_req.encode("utf-8"))
            if raw_req.strip():
                install_cmds.append(
                    f"mkdir -p /workspaces/{safe_pid}/.py_deps && pip install --no-cache-dir --upgrade --target /workspaces/{safe_pid}/.py_deps -r requirements.txt"
                )
        if pkg_file.exists():
            raw_pkg = pkg_file.read_text(encoding="utf-8", errors="replace")
            hasher.update(raw_pkg.encode("utf-8"))
            if raw_pkg.strip():
                install_cmds.append("npm install --no-audit --no-fund")
        if pub_file.exists():
            raw_pub = pub_file.read_text(encoding="utf-8", errors="replace")
            hasher.update(raw_pub.encode("utf-8"))
            if raw_pub.strip():
                install_cmds.append("flutter pub get")

        if not install_cmds:
            return None

        manifest_hash = hasher.hexdigest()[:16]
        proj_dir = self.workspace_mgr.project_dir(project_id)
        marker = proj_dir / ".deps_hash"
        deps_present = True
        if req_file.exists() and req_file.read_text(encoding="utf-8", errors="replace").strip():
            if not (proj_dir / ".py_deps").is_dir():
                deps_present = False
        if pkg_file.exists() and pkg_file.read_text(encoding="utf-8", errors="replace").strip():
            if not (worktree_dir / "node_modules").is_dir():
                deps_present = False
        if pub_file.exists() and pub_file.read_text(encoding="utf-8", errors="replace").strip():
            if not (worktree_dir / ".dart_tool" / "package_config.json").is_file():
                deps_present = False
        if deps_present and marker.exists() and marker.read_text(encoding="utf-8", errors="replace").strip() == manifest_hash:
            return None

        if mode == "block":
            return None
        if mode == "require_approval":
            self.store.add_event(
                project_id,
                "Coding",
                "policy.network_install_blocked",
                "Phát hiện requirements.txt/package.json mới nhưng Policy đang đặt `require_approval` — bỏ qua pha cài mạng và chạy thẳng offline.",
                {"job_id": job["id"], "manifest_hash": manifest_hash},
            )
            return None

        if not self.sandbox.enabled or not hasattr(self.sandbox, "run_install"):
            return None

        self._emit_progress(
            project_id,
            job,
            f"2.5/5 Pha 1 (Network Install · {stack_image}): đang cài dependency trước khi khóa --network none…",
        )
        res = await asyncio.to_thread(
            self.sandbox.run_install,
            project_id=project_id,
            workdir_rel=rel_workdir,
            commands=install_cmds,
            timeout_seconds=300,
            image=stack_image,
        )
        self.store.add_event(
            project_id,
            "Coding",
            "sandbox.network_install",
            f"Pha cài gói mạng ({stack_image}): {'PASS' if res['ok'] else 'FAIL'} ({res['duration_s']}s)",
            {"job_id": job["id"], "ok": res["ok"], "exit_code": res["exit_code"], "duration_s": res["duration_s"]},
        )
        if res["ok"]:
            try:
                marker.write_text(manifest_hash, encoding="utf-8")
            except OSError:
                pass
        else:
            install_out = str(res.get("logs") or res.get("output") or "")
            if _is_transient_network_error(install_out):
                raise TransientNetworkError(
                    f"Mất kết nối mạng trong pha cài gói ({stack_image}): {install_out[-600:]}"
                )
        return res

    async def _run_coding_job(self, job: dict[str, Any]) -> None:
        started = time.monotonic()
        project_id = job["project_id"]
        proj = self.store.get_project(project_id)
        if not proj:
            self.store.fail_job(job["id"], error="Dự án không tồn tại", block=True)
            return

        payload = job.get("payload_json") or {}
        is_bugfix = payload.get("kind") == "fix_bugs"
        task_info = payload.get("task") or {}
        task_id = str(payload.get("task_id") or job["task_id"])

        req_art = self.store.get_latest_artifact(project_id, "requirement")
        adr_art = self.store.get_latest_artifact(project_id, "adr")
        api_art = self.store.get_latest_artifact(project_id, "api_contract")
        task_art = self.store.get_latest_artifact(project_id, "task_contract")
        bug_art = self.store.get_latest_artifact(project_id, "bug_ticket")
        prev_src = self.store.get_latest_artifact(project_id, "source_code")

        if not is_bugfix and (not task_art or not task_info):
            self.store.fail_job(job["id"], error="Thiếu Task Contract để thi công", block=True)
            return

        policy = proj.get("policy_json") or {}
        stack_spec = get_runtime_stack(policy.get("runtime_stack"))

        # Phase Mobile: Auto-scaffold pre-warmed Flutter Android + Web skeleton once before Task 1
        if stack_spec.supports_flutter and self.sandbox.enabled and hasattr(self.sandbox, "scaffold_flutter_project"):
            repo_dir = self.workspace_mgr.ensure_repo(project_id, proj["name"])
            if not (repo_dir / "pubspec.yaml").exists() or not (repo_dir / "android").exists():
                self._emit_progress(project_id, job, "0.5/5 Khởi tạo khung Flutter 3 (Android + Web) chuẩn trong Sandbox Flutter…")
                async with self._git_lock(project_id):
                    scaf = await asyncio.to_thread(self.sandbox.scaffold_flutter_project, project_id=project_id)
                    if scaf.get("ok"):
                        await asyncio.to_thread(
                            self.workspace_mgr.commit_direct,
                            project_id,
                            [],
                            "chore: scaffold Flutter Android + Web project template",
                        )

        # Auto-vendor any enabled company plugins (pinned commit SHA) into the project repo BEFORE worktree creation
        enabled_plugins = list(policy.get("enabled_plugins") or [])
        if enabled_plugins and getattr(self, "plugin_registry", None) is not None:
            async with self._git_lock(project_id):
                repo_dir = await asyncio.to_thread(self.workspace_mgr.ensure_repo, project_id, proj["name"])
                missing_plugins = [
                    str(pid_slug)
                    for pid_slug in enabled_plugins
                    if (p_meta := self.plugin_registry.get_plugin(str(pid_slug)))
                    and not (repo_dir / str(p_meta.get("vendor_subdir") or f"packages/{p_meta['id']}")).exists()
                ]
                if missing_plugins:
                    vendored = await asyncio.to_thread(
                        self.plugin_registry.vendor_plugins_into_project,
                        repo_dir,
                        missing_plugins,
                    )
                    if vendored:
                        await asyncio.to_thread(
                            self.workspace_mgr.commit_direct,
                            project_id,
                            [],
                            f"chore(plugins): vendor {', '.join(v['id'] for v in vendored)}",
                        )
        # Always exclude vendored `packages/**` from root `flutter analyze` regardless of plugin order or policy race
        if stack_spec.supports_flutter:
            async with self._git_lock(project_id):
                repo_dir = await asyncio.to_thread(self.workspace_mgr.ensure_repo, project_id, proj["name"])
                if (repo_dir / "packages").is_dir():
                    patched_ao = await asyncio.to_thread(ensure_flutter_analysis_excludes_packages, repo_dir)
                    if patched_ao:
                        await asyncio.to_thread(
                            self.workspace_mgr.commit_direct,
                            project_id,
                            [],
                            "chore(plugins): exclude vendored packages/** from flutter analyze",
                        )

        allowed_files = ["*"] if is_bugfix else list(task_info.get("allowed_files") or ["*"])
        if allowed_files != ["*"]:
            fallback_scope = (
                ["lib/*", "test/*"]
                if stack_spec.supports_flutter
                else (["src/*", "tests/*"] if stack_spec.id == "node-react-vite" else ["app/*", "tests/*"])
            )
            allowed_files = [
                p for p in allowed_files if not find_protected_path_conflicts([p], DEFAULT_PROTECTED_PATHS)
            ] or fallback_scope
        all_contract_tasks = list(((task_art.get("data_json") or {}).get("tasks") or [])) if task_art else []
        is_solo_final_integration = (not is_bugfix) and is_solo_final_integration_task(task_info, all_contract_tasks)
        enforce_task_scope = (not is_bugfix) and (not is_solo_final_integration)
        execution_id = str(job.get("execution_id") or "")
        budget = TaskBudgetTracker.from_dict((job.get("metrics_json") or {}).get("budget"), policy=policy)
        active_seat = str(payload.get("seat") or "dev_1")
        lead_used = False
        failure_history: list[dict[str, Any]] = []
        seat_fallback_seen = False

        async with self._git_lock(project_id):
            repo_dir = await asyncio.to_thread(self.workspace_mgr.ensure_repo, project_id, proj["name"])
            # Always capture base_sha & baseline_tests from `main` so PreMergeGate enforces invariants even after checkpoint resume
            base_sha = await asyncio.to_thread(self.workspace_mgr.get_head_sha, repo_dir)
            baseline_tests = await asyncio.to_thread(self.workspace_mgr.count_test_cases, repo_dir)
            resumed_from_checkpoint = await asyncio.to_thread(
                self.workspace_mgr.has_task_checkpoint, project_id, task_id
            )
            wt_dir, rel_workdir = await asyncio.to_thread(
                self.workspace_mgr.create_task_worktree,
                project_id,
                task_id,
                proj["name"],
                execution_id=execution_id,
                resume_checkpoint=resumed_from_checkpoint,
            )
            if resumed_from_checkpoint:
                cp_changed = await asyncio.to_thread(self.workspace_mgr.get_changed_files_since, wt_dir, base_sha)
                _, cp_healable = classify_protected_hits(
                    find_protected_path_conflicts(cp_changed, DEFAULT_PROTECTED_PATHS)
                )
                if cp_healable:
                    await asyncio.to_thread(
                        self.workspace_mgr.revert_paths_to_base, wt_dir, base_sha, cp_healable
                    )
                    self.store.add_event(
                        project_id,
                        "Coding",
                        "coding.checkpoint_sanitized",
                        f"Tự gỡ tệp khóa khỏi Checkpoint của {task_id}: {', '.join(cp_healable)}",
                        {"job_id": job["id"], "task_id": task_id, "reverted": cp_healable},
                    )
            file_tree = await asyncio.to_thread(self.workspace_mgr.list_dir_files, wt_dir)
            ctx_budget = 9000 if policy.get("context_budget") == "compact" else 16000
            repo_snapshot = await asyncio.to_thread(
                build_surgical_repo_context,
                wt_dir,
                file_tree,
                target_files=allowed_files,
                budget_chars=ctx_budget,
            )
        checkpoint_prev_error = str((job.get("metrics_json") or {}).get("checkpoint_error") or job.get("last_error") or "").strip()
        active_cli_session_id = str((job.get("metrics_json") or {}).get("cli_session_id") or "").strip() if resumed_from_checkpoint else ""
        active_cli_worker_id = str((job.get("metrics_json") or {}).get("cli_worker_id") or "").strip() if resumed_from_checkpoint else ""
        if not active_cli_session_id and is_bugfix:
            owner_sid = str(payload.get("owner_cli_session_id") or "").strip()
            owner_wid = str(payload.get("owner_worker_id") or "").strip()
            if owner_sid:
                active_cli_session_id = owner_sid
                active_cli_worker_id = owner_wid
        if resumed_from_checkpoint:
            was_net_drop = _is_transient_network_error(checkpoint_prev_error)
            self.store.add_event(
                project_id,
                "Coding",
                "coding.checkpoint_resumed",
                (
                    f"Khôi phục Checkpoint sau gián đoạn mạng cho {task_id} — giữ nguyên toàn bộ mã nguồn đã viết và làm nốt phần còn lại!"
                    if was_net_drop
                    else f"Khôi phục Checkpoint cho {task_id} — giữ nguyên mã nguồn đã viết ở lần trước, chỉ sửa phần lỗi còn lại!"
                ),
                {"job_id": job["id"], "task_id": task_id, "execution_id": execution_id, "network_recovery": was_net_drop},
            )

        if stack_spec.supports_flutter:
            raw_mandatory = (
                ["flutter analyze --no-pub", "flutter test --no-pub"]
                if is_bugfix
                else list(task_info.get("verify_commands") or ["flutter analyze --no-pub", "flutter test --no-pub"])
            )
            mandatory_verify_cmds = self._normalize_flutter_verify_commands(raw_mandatory)
        else:
            has_py_tests = any(
                (f.startswith("tests/") or f.startswith("tests_contract/")) and f.endswith(".py")
                for f in file_tree
            )
            default_bugfix_verify = ["python3 -m compileall -q .", "pytest -q"] if has_py_tests else ["python3 -m compileall -q ."]
            mandatory_verify_cmds = (
                default_bugfix_verify
                if is_bugfix
                else list(task_info.get("verify_commands") or ["python3 -m compileall -q ."])
            )
        default_verify = list(mandatory_verify_cmds)

        def _compose_verify_commands(extra_overrides: list[str] | None) -> list[str]:
            """Orchestrator-owned mandatory checks ALWAYS run last; AI overrides can only prepend extra checks."""
            extras = [c.strip() for c in (extra_overrides or []) if (c or "").strip()]
            if stack_spec.supports_flutter and extras:
                extras = self._normalize_flutter_verify_commands(extras)
            merged_cmds: list[str] = []
            for cmd in [*extras, *mandatory_verify_cmds]:
                if cmd and cmd not in merged_cmds:
                    merged_cmds.append(cmd)
            return merged_cmds or list(mandatory_verify_cmds)

        req_data = (req_art["data_json"] or {}) if req_art else {}
        adr_data = (adr_art["data_json"] or {}) if adr_art else {}
        api_data = (api_art["data_json"] or {}) if api_art else {}

        # Scope-filter context strictly to this Task so prompts stay lean & reliable on all CLI/API models
        task_fr_ids = set(task_info.get("requirement_ids") or [])
        all_reqs = list(req_data.get("requirements") or [])
        scoped_reqs = [r for r in all_reqs if r.get("id") in task_fr_ids] if (not is_bugfix and task_fr_ids) else all_reqs[:12]
        all_eps = list(api_data.get("endpoints") or [])
        scoped_eps = [
            e for e in all_eps
            if not task_fr_ids or not e.get("requirement_ids") or bool(set(e.get("requirement_ids") or []) & task_fr_ids)
        ] if not is_bugfix else all_eps

        compact_adr = {
            "stack_summary": adr_data.get("stack_summary", ""),
            "architecture_style": adr_data.get("architecture_style", ""),
            "folder_structure": adr_data.get("folder_structure", []),
            "security_rules": adr_data.get("security_rules", []),
            "data_strategy": adr_data.get("data_strategy", ""),
            "decisions": [
                {"id": d.get("id"), "title": d.get("title"), "decision": d.get("decision")}
                for d in (adr_data.get("decisions") or [])
            ],
        }
        compact_api = {
            "endpoints": scoped_eps[:25],
            "data_entities": (api_data.get("data_entities") or [])[:20],
            "events_or_jobs": (api_data.get("events_or_jobs") or [])[:12],
        }

        context: dict[str, Any] = {
            "mode": "bugfix" if is_bugfix else "implement_task",
            "project": {
                "name": proj["name"],
                "product_type": proj["product_type"],
                "description": proj["description"][:1500],
                "tech_constraints": proj["tech_constraints"],
            },
            "adr": compact_adr,
            "interface_contract": compact_api,
            "requirement_summary": {
                "problem_statement": str(req_data.get("problem_statement", ""))[:1000],
                "target_requirements": scoped_reqs,
            },
            "repo_snapshot": repo_snapshot,
        }
        if is_bugfix:
            # CRITICAL: Always prioritize explicit `payload["bugs"]` (e.g. user feature/change requests from PM)
            # over any stale historical QA `bug_ticket` artifact!
            explicit_bugs = payload.get("bugs") if isinstance(payload.get("bugs"), list) and payload.get("bugs") else None
            raw_bugs = explicit_bugs if explicit_bugs is not None else ((bug_art["data_json"] or {}).get("bugs", []) if bug_art else [])
            # Deduplicate & prioritize critical/high bugs so Bugfix prompts stay crisp and focused
            dedup_bugs: list[dict[str, Any]] = []
            seen_bug_titles: set[str] = set()
            sev_rank = {"critical": 0, "high": 1, "medium": 2, "low": 3}
            for b in sorted(raw_bugs, key=lambda x: sev_rank.get(str((x or {}).get("severity", "medium")).lower(), 2)):
                if not isinstance(b, dict):
                    continue
                tkey = str(b.get("title") or "").strip().lower()
                if not tkey or tkey in seen_bug_titles:
                    continue
                seen_bug_titles.add(tkey)
                dedup_bugs.append(
                    {
                        "id": b.get("id"),
                        "severity": b.get("severity"),
                        "title": b.get("title"),
                        "repro_steps": str(b.get("repro_steps") or "")[:2000],
                        "expected": str(b.get("expected") or "")[:500],
                        "actual": str(b.get("actual") or "")[:600],
                        "affected_files": b.get("affected_files") or [],
                    }
                )
                if len(dedup_bugs) >= 10:
                    break
            context["bugs_to_fix"] = dedup_bugs
            if payload.get("user_instruction"):
                context["user_change_request"] = str(payload.get("user_instruction"))[:3000]
            context["qa_logs"] = str(payload.get("qa_logs") or "")[-2500:]
        else:
            context["current_task"] = task_info

        max_autofix = max(0, min(3, int(policy.get("max_coding_autofix_rounds", 2))))
        allow_net = str(policy.get("network_install") or "block") == "allow"
        context["network_install_policy"] = (
            "Cho phép cài gói mạng (network_install=allow): được phép khai báo package uy tín trong "
            "requirements.txt / package.json / pubspec.yaml và cài đặt ở Pha 1 có mạng; "
            "Orchestrator tự chạy cài gói trước khi khóa --network none để verify."
            if allow_net
            else "Đang chặn cài gói mạng (network_install=block): chỉ dùng thư viện có sẵn trong Sandbox."
        )
        context["protected_paths_policy"] = (
            f"TUYỆT ĐỐI KHÔNG tạo/chỉnh sửa các đường dẫn được PreMergeGate bảo vệ: {list(DEFAULT_PROTECTED_PATHS)}. "
            "Kể cả khi mô tả task cũ nhắc tới `pytest.ini`, hãy đặt cấu hình pytest trong `pyproject.toml` (`[tool.pytest.ini_options]`) hoặc cờ CLI."
        )
        acc_usage = _merge_usage(None, None)
        llm_calls = 0
        autofix_rounds_used = 0
        patches_applied_total = 0
        agentic_mode = False
        agentic_turns = 0

        stack_skill = load_stack_skill(stack_spec.id)
        if stack_skill:
            context["stack_engineering_skill"] = stack_skill
        dom_id, dom_playbook = load_domain_playbook(
            product_type=proj.get("product_type", ""),
            description=proj.get("description", ""),
            stack_id=stack_spec.id,
        )
        if dom_playbook:
            context["domain_playbook"] = f"[{dom_id}]\n{dom_playbook}"

        matched_lessons = select_relevant_lessons(
            self.store.list_company_lessons(active_only=True) if hasattr(self.store, "list_company_lessons") else [],
            stack=stack_spec.id,
            product_type=proj.get("product_type", ""),
            query_text=" ".join([
                str(proj.get("name", "")),
                str(proj.get("description", "")),
                str(task_info.get("title", "")),
                str(task_info.get("objective", "")),
                " ".join(str(p) for p in allowed_files[:20]),
                str(payload.get("user_instruction") or "")[:800],
            ]),
            limit=8,
        )
        lessons_block = format_lessons_for_prompt(matched_lessons, max_chars=3600)
        if lessons_block:
            context["company_lessons"] = lessons_block
            if hasattr(self.store, "record_lesson_applications"):
                self.store.record_lesson_applications([str(x["id"]) for x in matched_lessons])

        if enabled_plugins and getattr(self, "plugin_registry", None) is not None:
            plugins_block = self.plugin_registry.format_plugins_prompt_block(enabled_plugins)
            if plugins_block:
                context["enabled_plugins_guide"] = plugins_block

        if stack_spec.supports_flutter:
            context["flutter_runtime_guidance"] = (
                "Dự án đang dùng stack `flutter-mobile` (Flutter 3 + Material 3, Android APK + Web Preview). "
                "Khung `android/`, `web/`, `pubspec.yaml` đã được scaffold sẵn — hãy tập trung viết mã Dart sạch đẹp trong `lib/` và widget test trong `test/`, "
                "KHÔNG xóa thư mục `android/` hoặc `web/`, ưu tiên thư viện chuẩn Material 3 / Cupertino (không đòi tải gói mạng nếu `network_install=block`). "
                "Flutter SDK ĐÃ ĐƯỢC MOUNT SẴN trong `PATH` (`flutter`, `dart`, `PUB_CACHE=/flutter-cache/pub-cache`) — **TUYỆT ĐỐI KHÔNG** tải lại Flutter SDK vào `/tmp`! "
                "Hãy chủ động chạy `flutter analyze --no-pub --no-fatal-infos` và `flutter test --reporter expanded --no-pub <các_file_test_liên_quan>` "
                "ngay trong shell của worktree và sửa sạch 100% lỗi biên dịch/analyze/widget test trước khi hoàn tất! "
                "Sau khi bạn nộp, Orchestrator vẫn sẽ kiểm định độc lập lại trong `sandbox-flutter` (`--network none`)."
            )

        def _build_agentic_mission(extra_note: str = "") -> str:
            # Hoist `studio_constitution`, standalone bugfix protocol, and `company_lessons` out of the JSON blob
            # and place them prominently at the TOP so the coding agent MUST obey them BEFORE coding!
            brief_obj = {k: v for k, v in context.items() if k not in ("repo_snapshot", "company_lessons")}
            brief_obj["file_tree"] = repo_snapshot.get("file_tree") or []
            brief_obj["verify_commands"] = default_verify
            parts = [CODING_AGENTIC_PROMPT.strip()]
            constitution_block = render_constitution(
                stack_spec.id,
                product_type=proj.get("product_type", ""),
                hint_text=f"{proj.get('name', '')} {proj.get('description', '')}",
                workspace_dir=repo_dir,
                preset=policy.get("spec_kit_preset"),
                max_chars=2200,
            )
            if constitution_block:
                parts.extend([
                    "",
                    "## 📜 HIẾN PHÁP STUDIO (SPEC-KIT CONSTITUTION — BẮT BUỘC TUÂN THỦ)",
                    constitution_block,
                ])
            if is_bugfix and payload.get("standalone_bugfix"):
                primary_bug = (context.get("bugs_to_fix") or [{}])[0]
                sdd_bug_brief = build_standalone_bugfix_brief(
                    str(payload.get("user_instruction") or primary_bug.get("title") or job.get("title") or task_id),
                    slug=sanitize_bug_slug(str(payload.get("bug_slug") or task_id)),
                    severity=str(primary_bug.get("severity") or "high"),
                    repro_steps=str(primary_bug.get("repro_steps") or ""),
                    expected=str(primary_bug.get("expected") or ""),
                    actual=str(primary_bug.get("actual") or ""),
                    affected_files=list(primary_bug.get("affected_files") or []),
                    stack_id=stack_spec.id,
                )
                parts.extend(["", sdd_bug_brief])
            if lessons_block:
                parts.extend([
                    "",
                    "## ⚠️ TRI THỨC LỖI SAI CẦN TRÁNH (BẮT BUỘC ĐỌC & TUÂN THỦ TRƯỚC KHI VIẾT CODE)",
                    lessons_block,
                ])
            parts.extend([
                "",
                "--- NHIỆM VỤ CỤ THỂ TRONG WORKTREE NÀY ---",
                json.dumps(brief_obj, ensure_ascii=False, indent=2),
            ])
            if extra_note:
                parts.extend(["", "--- YÊU CẦU BỔ SUNG / LỖI CẦN VÁ NGAY ---", extra_note])
            return "\n".join(parts)

        def _build_agentic_fix_mission(fix_note: str, *, cmds: list[str] | None = None, is_resume: bool = False) -> str:
            """Lightweight delta prompt (~75-85% smaller than full mission) for Autofix & Checkpoint Resume."""
            header = (
                f"TIẾP TỤC TỪ CHECKPOINT CHO TASK `{task_id}` (toàn bộ tệp lần trước đã được giữ nguyên trong thư mục hiện tại — TUYỆT ĐỐI KHÔNG viết lại từ đầu những file đã đúng!)."
                if is_resume
                else f"VÁ LỖI CỤC BỘ TRONG WORKTREE HIỆN TẠI CHO TASK `{task_id}` (KHÔNG đọc lại hay viết lại các file không liên quan!)."
            )
            fix_parts = [
                header,
                f"- Mục tiêu task: {task_info.get('title', task_id)}",
                f"- Phạm vi được phép (allowed_files): {', '.join(allowed_files[:14])}",
                f"- Lệnh verify bắt buộc: {' && '.join(cmds or default_verify)}",
                f"- Quy tắc cứng: chỉ mở & sửa đúng tệp gây lỗi, chạy lại lệnh verify để xác nhận PASS 100%, NGHIÊM CẤM xóa test hoặc chạm vào {', '.join(DEFAULT_PROTECTED_PATHS)} (nếu cần cấu hình pytest hãy dùng `pyproject.toml`).",
            ]
            if lessons_block:
                fix_parts.extend([
                    "",
                    "--- TRI THỨC LỖI SAI CẦN TRÁNH (NHẮC LẠI) ---",
                    lessons_block[:1800],
                ])
            fix_parts.extend([
                "",
                "--- LỖI CẦN VÁ NGAY ---",
                fix_note,
            ])
            return "\n".join(fix_parts)

        try:
            async def _call_agentic(*, prompt_txt: str, seat_name: str, timeout_s: int) -> tuple[str, dict[str, Any]]:
                nonlocal active_cli_session_id, active_cli_worker_id
                sig_a = inspect.signature(self.runner.invoke_agentic_workspace)
                kw_a: dict[str, Any] = {
                    "role": "Coding",
                    "prompt": prompt_txt,
                    "workdir_rel": rel_workdir,
                    "timeout_seconds": timeout_s,
                }
                if "seat" in sig_a.parameters:
                    kw_a["seat"] = seat_name
                if "execution_id" in sig_a.parameters:
                    kw_a["execution_id"] = execution_id
                if "allow_network" in sig_a.parameters:
                    kw_a["allow_network"] = allow_net
                # Only resume an existing native CLI session when targeting the exact same worker!
                if "session_id" in sig_a.parameters and active_cli_session_id:
                    target_wid = ""
                    if hasattr(self.runner, "resolve_seat"):
                        t_conn, _ = self.runner.resolve_seat("Coding", seat_name)
                        target_wid = str((t_conn or {}).get("worker_id") or (t_conn or {}).get("endpoint") or "")
                    if not active_cli_worker_id or not target_wid or target_wid == active_cli_worker_id:
                        kw_a["session_id"] = active_cli_session_id
                t0 = time.monotonic()
                try:
                    out_s, m_s = await self.runner.invoke_agentic_workspace(**kw_a)
                    if m_s.get("session_id"):
                        active_cli_session_id = str(m_s.get("session_id") or "")
                    if m_s.get("worker_id"):
                        active_cli_worker_id = str(m_s.get("worker_id") or "")
                    if m_s.get("resumed"):
                        cache_hit = int((m_s.get("usage") or {}).get("cache_read_tokens") or 0)
                        self.store.add_event(
                            project_id,
                            "Coding",
                            "coding.session_resumed",
                            f"Nối tiếp phiên CLI thật ({active_cli_session_id[:12]}…) giữ nguyên ngữ cảnh"
                            + (f" · KV-Cache {cache_hit:,} tok" if cache_hit else ""),
                            {
                                "job_id": job["id"],
                                "task_id": task_id,
                                "session_id": active_cli_session_id,
                                "cache_read_tokens": cache_hit,
                            },
                        )
                    budget.record_attempt(
                        calls=int(m_s.get("llm_calls") or 1),
                        usage=m_s.get("usage"),
                        wall_seconds=time.monotonic() - t0,
                    )
                    return out_s, m_s
                except AgenticNotSupportedError:
                    raise
                except Exception:
                    budget.record_attempt(calls=1, wall_seconds=time.monotonic() - t0, unknown_cost=True)
                    raise

            can_try_agentic = type(self.runner) is RoleLLMRunner or bool(getattr(self.runner, "supports_agentic", False))
            if can_try_agentic:
                if resumed_from_checkpoint:
                    self._emit_progress(
                        project_id,
                        job,
                        f"1/5 Khôi phục Checkpoint ({rel_workdir}) — giữ nguyên code đã viết, chỉ sửa nốt lỗi cuối…",
                    )
                    resume_note = (
                        f"Lần chạy trước đã viết sẵn mã nguồn trong thư mục này nhưng dừng vì:\n{checkpoint_prev_error[:2400]}\n\n"
                        "Hãy kiểm tra nhanh `git status`, giữ nguyên các phần đã làm tốt và chỉ sửa dứt điểm nguyên nhân lỗi trên cho tới khi verify PASS 100%."
                    )
                    initial_agentic_prompt = _build_agentic_fix_mission(resume_note, cmds=default_verify, is_resume=True)
                else:
                    self._emit_progress(
                        project_id,
                        job,
                        f"1/5 Chế độ Agentic CLI thật trong Worktree ({rel_workdir}) — AI tự đọc/sửa file & chạy test lặp nhiều bước…",
                    )
                    initial_agentic_prompt = _build_agentic_mission()
                try:
                    agentic_summary, meta = await _call_agentic(
                        prompt_txt=initial_agentic_prompt,
                        seat_name=active_seat,
                        timeout_s=3600,
                    )
                    agentic_mode = True
                    agentic_turns += int(meta.get("num_turns") or 1)
                    acc_usage = _merge_usage(acc_usage, meta.get("usage"))
                    llm_calls += int(meta.get("llm_calls") or 1)
                    changed_now = await asyncio.to_thread(self.workspace_mgr.get_changed_files_since, wt_dir, base_sha)
                    code_res = CodingTaskResponseEnvelope(summary=agentic_summary[:1500])
                    self._emit_progress(
                        project_id,
                        job,
                        f"2/5 Agentic Coding ({meta['connection_name']} · {meta['model']} · {agentic_turns} lượt tool) đã chỉnh {len(changed_now)} tệp trong worktree",
                        f"Files: {', '.join(changed_now[:12])}\nSummary: {agentic_summary[:1200]}",
                    )
                except AgenticNotSupportedError:
                    agentic_mode = False

            if not agentic_mode:
                self._emit_progress(project_id, job, f"1/5 Đã tạo Git Worktree cô lập ({rel_workdir}) · Đang gọi AI Coding sinh mã nguồn…")
                t_call0 = time.monotonic()
                try:
                    code_res, meta = await self._invoke_coding(
                        user_prompt=json.dumps(context, ensure_ascii=False, indent=2),
                        timeout_seconds=900,
                        seat=active_seat,
                        execution_id=execution_id,
                    )
                    budget.record_attempt(
                        calls=int(meta.get("llm_calls") or 1),
                        usage=meta.get("usage"),
                        wall_seconds=time.monotonic() - t_call0,
                    )
                except Exception:
                    budget.record_attempt(calls=1, wall_seconds=time.monotonic() - t_call0, unknown_cost=True)
                    raise
                acc_usage = _merge_usage(acc_usage, meta.get("usage"))
                llm_calls += int(meta.get("llm_calls") or 1)

                files_payload = [f.model_dump(mode="json") for f in code_res.files_to_write]
                patches_payload = [p.model_dump(mode="json") for p in code_res.patches]
                if not files_payload and not patches_payload and not code_res.files_to_delete:
                    raise RuntimeError("Coding AI không sinh tệp tin mã nguồn hay bản vá nào.")

                file_names = ", ".join([f["path"] for f in files_payload[:6]] + [f"patch:{p['path']}" for p in patches_payload[:4]])
                self._emit_progress(
                    project_id,
                    job,
                    f"2/5 AI Coding ({meta['connection_name']} · {meta['model']}) trả về {len(files_payload)} tệp + {len(patches_payload)} bản vá — đang ghi vào worktree",
                    f"Files: {file_names}\nSummary: {code_res.summary}",
                )
                if files_payload or code_res.files_to_delete:
                    await asyncio.to_thread(
                        self.workspace_mgr.apply_changes,
                        wt_dir,
                        allowed_files=allowed_files,
                        files_to_write=files_payload,
                        files_to_delete=code_res.files_to_delete,
                        enforce_scope=not is_bugfix,
                    )
                if patches_payload:
                    patch_out = await asyncio.to_thread(
                        self.workspace_mgr.apply_patches,
                        wt_dir,
                        allowed_files=allowed_files,
                        patches=patches_payload,
                        enforce_scope=not is_bugfix,
                    )
                    patches_applied_total += len(patch_out["patched"])

            # Phase 3: Optional 2-phase network dependency install before air-gapped verify
            install_res = await self._maybe_run_dependency_install(
                project_id=project_id,
                job=job,
                worktree_dir=wt_dir,
                rel_workdir=rel_workdir,
                policy=policy,
                stack_image=stack_spec.sandbox_image,
            )

            # Harness v3: 0-Token Deterministic Static Micro-Gates (syntax, NotImplementedError, 0-byte/stub HTML)
            changed_now = await asyncio.to_thread(self.workspace_mgr.get_changed_files_since, wt_dir, base_sha)
            micro_gate = await asyncio.to_thread(
                run_static_micro_gates,
                wt_dir,
                changed_files=changed_now,
                supports_flutter=stack_spec.supports_flutter,
                supports_python=stack_spec.supports_python,
                is_bugfix=is_bugfix,
            )

            verify_cmds = _compose_verify_commands(code_res.verify_commands_override)
            native_only_change = bool(stack_spec.supports_flutter and is_native_only_diff(changed_now))
            if is_bugfix and native_only_change:
                # Fast-Path: Kotlin/Swift/Gradle-only hotfix does not compile via Flutter Web — drop slow `flutter build web`!
                filtered_cmds = [c for c in verify_cmds if "flutter build web" not in c.lower()]
                if filtered_cmds and len(filtered_cmds) < len(verify_cmds):
                    verify_cmds = filtered_cmds
                    self.store.add_event(
                        project_id,
                        "Coding",
                        "coding.native_only_fast_verify",
                        f"⚡ Diff chỉ sửa mã Native ({len(changed_now)} tệp) — bỏ qua `flutter build web` thừa trong bước verify {task_id}!",
                        {"job_id": job["id"], "task_id": task_id, "changed_files": changed_now[:10]},
                    )
            verify_timeout = 600 if stack_spec.supports_flutter else 300

            async def _execute_verify(cmds: list[str], *, allow_mutation: bool = False) -> dict[str, Any]:
                has_custom_override = (cmds != mandatory_verify_cmds) and not allow_mutation
                tree_before = await asyncio.to_thread(self.workspace_mgr.get_tree_hash, wt_dir) if has_custom_override else ""
                sig_v = inspect.signature(self.sandbox.run_verify)
                kw_v: dict[str, Any] = {
                    "project_id": project_id,
                    "workdir_rel": rel_workdir,
                    "commands": cmds,
                    "timeout_seconds": verify_timeout,
                    "image": stack_spec.sandbox_image,
                }
                if "execution_id" in sig_v.parameters:
                    kw_v["execution_id"] = execution_id
                res = await asyncio.to_thread(self.sandbox.run_verify, **kw_v)
                if has_custom_override and res.get("ok"):
                    tree_after = await asyncio.to_thread(self.workspace_mgr.get_tree_hash, wt_dir)
                    if tree_before != tree_after:
                        return {
                            **res,
                            "ok": False,
                            "exit_code": 3,
                            "logs": (res.get("logs") or "")
                            + "\n[Harness Guard] verify_commands_override đã tự sửa tệp trong khi verify — từ chối kết quả PASS.",
                        }
                return res

            if install_res is not None and not install_res.get("ok"):
                sandbox_res = {
                    **install_res,
                    "logs": f"[Phase 1 Network Install FAIL (exit {install_res.get('exit_code')})]\n{install_res.get('logs') or ''}",
                }
            elif not micro_gate["ok"]:
                self.store.add_event(
                    project_id,
                    "Coding",
                    "coding.micro_gate_blocked",
                    f"0-token Micro-Gate chặn {len(micro_gate['violations'])} lỗi cơ học ở {task_id} trước khi chạy Docker",
                    {"job_id": job["id"], "violations": micro_gate["violations"]},
                )
                sandbox_res = {
                    "ok": False,
                    "exit_code": 2,
                    "logs": micro_gate["summary"],
                    "duration_s": 0.0,
                    "mode": "micro_gate:0_token",
                }
            else:
                self._emit_progress(
                    project_id,
                    job,
                    f"3/5 Đang chạy kiểm thử chính thức trong Docker Sandbox (--network none · {stack_spec.id}): {' && '.join(verify_cmds)[:120]}",
                )
                sandbox_res = await _execute_verify(verify_cmds)

            # 0-Token Mechanical Pre-Fixer (Flutter `dart fix --apply`) — ONLY when analyzer output shows fixable
            # lint/deprecation issues (skip wasted ~55s container runs on missing-symbol compile errors!).
            if (
                not sandbox_res["ok"]
                and stack_spec.supports_flutter
                and self.sandbox.enabled
                and sandbox_res.get("mode") != "micro_gate:0_token"
                and is_dart_fix_worth_running(str(sandbox_res.get("logs") or ""))
            ):
                pre_cls = classify_failure(int(sandbox_res.get("exit_code") or 1), str(sandbox_res.get("logs") or ""), commands=verify_cmds)
                if pre_cls.get("route") == "APP_FAIL" and pre_cls.get("stage") == "collect_build":
                    self._emit_progress(project_id, job, "3.5/5 Chạy 0-token `dart fix --apply` tự sửa lint/cú pháp cơ học trước khi gọi AI…")
                    # Snapshot which out-of-scope files were untouched BEFORE `dart fix --apply`,
                    # then run `dart fix --apply` and immediately revert any out-of-scope edits it touched
                    # so `PreMerge path gate` is NEVER triggered by mechanical formatting outside `allowed_files`.
                    before_changed = set(await asyncio.to_thread(self.workspace_mgr.get_changed_files_since, wt_dir, base_sha))
                    await _execute_verify(["dart fix --apply"], allow_mutation=True)
                    if allowed_files and allowed_files != ["*"]:
                        after_changed = await asyncio.to_thread(self.workspace_mgr.get_changed_files_since, wt_dir, base_sha)
                        newly_touched = [f for f in after_changed if f not in before_changed]
                        if newly_touched:
                            scope_check = check_pre_merge_paths(
                                newly_touched,
                                allowed_files=allowed_files,
                                protected_paths=DEFAULT_PROTECTED_PATHS,
                                enforce_scope=enforce_task_scope,
                            )
                            to_revert = sorted(set((scope_check.get("scope_violations") or []) + (scope_check.get("protected_hits") or [])))
                            if to_revert:
                                await asyncio.to_thread(
                                    _run_git_cmd,
                                    wt_dir,
                                    ["checkout", "--", *to_revert],
                                    check=False,
                                )
                    has_web_build = any("flutter build web" in c.lower() for c in verify_cmds)
                    if has_web_build:
                        quick_check = await _execute_verify(
                            [c for c in verify_cmds if "flutter build web" not in c.lower()],
                            allow_mutation=False,
                        )
                        mech_res = await _execute_verify(verify_cmds) if quick_check.get("ok") else quick_check
                    else:
                        mech_res = await _execute_verify(verify_cmds, allow_mutation=False)
                    if mech_res.get("ok"):
                        sandbox_res = mech_res
                        self.store.add_event(
                            project_id,
                            "Coding",
                            "coding.mechanical_prefixed",
                            f"0-token `dart fix --apply` tự sửa thành công lỗi analyze cho {task_id} — tiết kiệm 1 vòng AI Autofix!",
                            {"job_id": job["id"], "task_id": task_id},
                        )

            # Sprint 2B-1: 0-Token Failure Classifier + Ordered-Stage Escalation State Machine (Dev -> Coding:lead)
            weakening_warning = ""
            all_extra_patch_files: set[str] = set()
            cheap_rounds_used = 0
            micro_gate_fails = 1 if not micro_gate["ok"] else 0
            escalation_stop_reason = ""
            max_total_recovery = max_autofix + 1  # allows up to max_autofix cheap rounds + 1 Coding:lead rescue turn

            for fix_round in range(1, max_total_recovery + 1):
                if sandbox_res["ok"]:
                    break

                cls = classify_failure(
                    int(sandbox_res.get("exit_code") or 1),
                    str(sandbox_res.get("logs") or ""),
                    commands=verify_cmds,
                )
                decision = decide_next_coding_action(
                    current_cls=cls,
                    history=failure_history,
                    budget=budget,
                    lead_used=lead_used,
                    max_cheap_autofix=max_autofix,
                    cheap_rounds_used=cheap_rounds_used,
                    micro_gate_repeated=micro_gate_fails >= 2,
                )
                failure_history.append(cls)
                action = decision["action"]

                if action in ("block", "block_budget", "block_env", "block_spec", "triage"):
                    escalation_stop_reason = decision["reason"]
                    self.store.add_event(
                        project_id,
                        "Coding",
                        "coding.escalation_stopped",
                        f"Dừng vòng tự sửa ({action}): {escalation_stop_reason}",
                        {
                            "job_id": job["id"],
                            "task_id": task_id,
                            "execution_id": execution_id,
                            "action": action,
                            "classification": cls,
                            "budget": budget.to_dict(),
                        },
                    )
                    self._emit_progress(project_id, job, f"4/5 {escalation_stop_reason}")
                    break

                if action == "escalate_lead":
                    # Stop any lingering sandbox/worker execution before handing off worktree ownership to Coding:lead.
                    # Note: if Coding:lead falls back to the same worker and the previous Dev CLI already returned cleanly,
                    # skip restarting an older worker container to avoid an unnecessary self-restart.
                    lead_seat_info: dict[str, Any] = {}
                    if hasattr(self.runner, "resolve_seat"):
                        _, lead_seat_info = self.runner.resolve_seat("Coding", "lead")
                    if execution_id and hasattr(self.sandbox, "cancel_execution"):
                        await asyncio.to_thread(self.sandbox.cancel_execution, execution_id)
                    if execution_id and hasattr(self.runner, "cancel_execution") and not lead_seat_info.get("is_fallback"):
                        await self.runner.cancel_execution(role="Coding", seat=active_seat, execution_id=execution_id)
                    if not lead_seat_info.get("is_fallback") and lead_seat_info.get("distinct_from_base_role"):
                        # Handing off to a distinct Lead worker/model -> start fresh conversation on Lead!
                        active_cli_session_id = ""
                        active_cli_worker_id = ""
                    active_seat = "lead"
                    lead_used = True
                    if lead_seat_info.get("is_fallback"):
                        seat_fallback_seen = True
                        self.store.add_event(
                            project_id,
                            "Coding",
                            "seat.fallback",
                            "Coding:lead chưa được gán kết nối riêng — đang dùng cùng connection với Coding (không phải model mạnh hơn).",
                            {"job_id": job["id"], "seat": lead_seat_info},
                        )
                    self.store.add_event(
                        project_id,
                        "Coding",
                        "coding.escalated_to_lead",
                        f"Leo thang {task_id} sang Coding:lead: {decision['reason']}",
                        {
                            "job_id": job["id"],
                            "task_id": task_id,
                            "execution_id": execution_id,
                            "classification": cls,
                            "seat": lead_seat_info,
                            "budget": budget.to_dict(),
                        },
                    )
                else:
                    cheap_rounds_used += 1

                autofix_rounds_used = fix_round
                err_slice = await asyncio.to_thread(slice_sandbox_error, sandbox_res["logs"], wt_dir)
                distilled_err = distill_failure_summary(
                    sandbox_res["logs"], exit_code=sandbox_res["exit_code"], commands=verify_cmds
                )
                seat_badge = "Coding:lead (Cứu hộ)" if active_seat == "lead" else f"Coding:{active_seat}"
                self._emit_progress(
                    project_id,
                    job,
                    f"4/5 [{cls['stage']}/{cls['category']}] {seat_badge} sửa lỗi vòng {fix_round}/{max_total_recovery}…",
                    distilled_err + "\n\n" + err_slice["compact_text"],
                )
                self.store.add_event(
                    project_id,
                    "Coding",
                    "coding.sandbox_retry",
                    f"Sandbox báo lỗi ở {task_id} ({cls['route']}/{cls['stage']}) — {seat_badge} sửa vòng {fix_round}",
                    {
                        "job_id": job["id"],
                        "task_id": job["task_id"],
                        "execution_id": execution_id,
                        "seat": active_seat,
                        "round": fix_round,
                        "exit_code": sandbox_res["exit_code"],
                        "classification": cls,
                        "logs": distilled_err + "\n" + err_slice["compact_text"][:1600],
                    },
                )

                if agentic_mode:
                    fix_note = (
                        f"Lệnh verify chính thức (`{' && '.join(verify_cmds)}`) bị FAIL với exit_code={sandbox_res['exit_code']} "
                        f"[{cls['route']} · pha={cls['stage']} · {cls['fingerprint']}].\n"
                        f"{err_slice['compact_text']}\n\n"
                        "Hãy đọc file lỗi trong thư mục hiện tại, sửa tận gốc nguyên nhân và tự chạy lại lệnh verify cho tới khi PASS 100%. "
                        "NGHIÊM CẤM xóa test, làm yếu assertion hoặc chạm vào `tests_contract/`!"
                        + (f"\nCẢNH BÁO: {weakening_warning}" if weakening_warning else "")
                    )
                    try:
                        fix_summary, meta = await _call_agentic(
                            prompt_txt=_build_agentic_fix_mission(fix_note, cmds=verify_cmds, is_resume=False),
                            seat_name=active_seat,
                            timeout_s=1800,
                        )
                        agentic_turns += int(meta.get("num_turns") or 1)
                        acc_usage = _merge_usage(acc_usage, meta.get("usage"))
                        llm_calls += int(meta.get("llm_calls") or 1)
                        code_res = CodingTaskResponseEnvelope(summary=fix_summary[:1500])
                        applied_any = True
                    except AgenticNotSupportedError:
                        # Lead seat may be an API model (e.g. Claude/OpenAI API) while Dev was CLI! Fall back cleanly to Patch mode.
                        agentic_mode = False
                        applied_any = False

                if not agentic_mode:
                    live_tree = await asyncio.to_thread(self.workspace_mgr.list_dir_files, wt_dir)
                    changed_live = await asyncio.to_thread(self.workspace_mgr.get_changed_files_since, wt_dir, base_sha)
                    raw_extra = self._extract_traceback_files(sandbox_res["logs"], live_tree)
                    extra_patch_files = [
                        f for f in raw_extra
                        if check_pre_merge_paths([f], allowed_files=["*"], protected_paths=DEFAULT_PROTECTED_PATHS, enforce_scope=False)["ok"]
                    ]
                    all_extra_patch_files.update(extra_patch_files)
                    if extra_patch_files and not is_bugfix:
                        self.store.add_event(
                            project_id,
                            "Coding",
                            "coding.scope_escalation",
                            f"Cho phép vá cục bộ (<<<PATCH>>>) các tệp xuất hiện trong traceback: {', '.join(extra_patch_files)}",
                            {"job_id": job["id"], "files": extra_patch_files},
                        )
                    # Refresh surgical snapshot from LIVE worktree so <<<PATCH>>> always matches current edits
                    live_targets = list(dict.fromkeys([*changed_live, *extra_patch_files, *allowed_files]))
                    live_snapshot = await asyncio.to_thread(
                        build_surgical_repo_context,
                        wt_dir,
                        live_tree,
                        target_files=live_targets,
                        budget_chars=ctx_budget,
                    )
                    fix_context = {
                        **context,
                        "repo_snapshot": live_snapshot,
                        "previous_summary": code_res.summary,
                        "previous_written_files": [f.path for f in code_res.files_to_write],
                        "autofix_round": fix_round,
                        "active_seat": active_seat,
                        "failure_classification": cls,
                        "extra_patchable_files_from_traceback": extra_patch_files,
                        "sandbox_failure": {
                            "commands": verify_cmds,
                            "exit_code": sandbox_res["exit_code"],
                            "distilled": distilled_err,
                            "surgical_error_slice": err_slice["compact_text"],
                            "raw_logs_tail": clean_raw_verify_logs_tail(sandbox_res.get("logs") or "", max_chars=4500),
                        },
                        "instruction": (
                            "ƯU TIÊN dùng khối `<<<PATCH:duong/dan>>>` (`<<<SEARCH>>>` / `<<<REPLACE>>>` / `<<<END_PATCH>>>`) "
                            "để vá đúng đoạn lỗi thay vì in lại cả tệp lớn. "
                            "NGHIÊM CẤM xóa test case, làm yếu assertion trong `tests/` hoặc chạm vào `tests_contract/` để ép pass — hãy sửa lỗi thật trong mã nguồn ứng dụng!"
                            + (f"\nCẢNH BÁO: {weakening_warning}" if weakening_warning else "")
                        ),
                    }
                    t_fix0 = time.monotonic()
                    try:
                        fix_res, meta = await self._invoke_coding(
                            user_prompt=json.dumps(fix_context, ensure_ascii=False, indent=2),
                            timeout_seconds=900,
                            seat=active_seat,
                            execution_id=execution_id,
                        )
                        budget.record_attempt(
                            calls=int(meta.get("llm_calls") or 1),
                            usage=meta.get("usage"),
                            wall_seconds=time.monotonic() - t_fix0,
                        )
                    except Exception:
                        budget.record_attempt(calls=1, wall_seconds=time.monotonic() - t_fix0, unknown_cost=True)
                        raise
                    acc_usage = _merge_usage(acc_usage, meta.get("usage"))
                    llm_calls += int(meta.get("llm_calls") or 1)
                    applied_any = False
                    if fix_res.patches:
                        patch_out = await asyncio.to_thread(
                            self.workspace_mgr.apply_patches,
                            wt_dir,
                            allowed_files=allowed_files,
                            patches=[p.model_dump(mode="json") for p in fix_res.patches],
                            enforce_scope=not is_bugfix,
                            extra_allowed_files=extra_patch_files,
                        )
                        if patch_out["patched"]:
                            applied_any = True
                            patches_applied_total += len(patch_out["patched"])
                    if fix_res.files_to_write or fix_res.files_to_delete:
                        await asyncio.to_thread(
                            self.workspace_mgr.apply_changes,
                            wt_dir,
                            allowed_files=allowed_files,
                            files_to_write=[f.model_dump(mode="json") for f in fix_res.files_to_write],
                            files_to_delete=fix_res.files_to_delete,
                            enforce_scope=not is_bugfix,
                        )
                        applied_any = True
                    if applied_any:
                        code_res = fix_res
                        verify_cmds = _compose_verify_commands(fix_res.verify_commands_override)

                if applied_any:
                    after_tests = await asyncio.to_thread(self.workspace_mgr.count_test_cases, wt_dir)
                    if baseline_tests["test_funcs"] > 0 and after_tests["test_funcs"] < baseline_tests["test_funcs"]:
                        weakening_warning = (
                            f"Phát hiện số lượng test giảm từ {baseline_tests['test_funcs']} xuống {after_tests['test_funcs']}! "
                            "Không được xóa test để né lỗi — PreMergeGate sẽ CHẶN merge nếu chưa khôi phục."
                        )
                        self.store.add_event(
                            project_id,
                            "Coding",
                            "coding.test_weakening_detected",
                            weakening_warning,
                            {"job_id": job["id"], "before": baseline_tests, "after": after_tests},
                        )

                    changed_after_fix = await asyncio.to_thread(self.workspace_mgr.get_changed_files_since, wt_dir, base_sha)
                    fix_mg = await asyncio.to_thread(
                        run_static_micro_gates,
                        wt_dir,
                        changed_files=changed_after_fix,
                        supports_flutter=stack_spec.supports_flutter,
                        supports_python=stack_spec.supports_python,
                        is_bugfix=is_bugfix,
                    )
                    if not fix_mg["ok"]:
                        micro_gate_fails += 1
                        sandbox_res = {
                            "ok": False,
                            "exit_code": 2,
                            "logs": fix_mg["summary"],
                            "duration_s": 0.0,
                            "mode": "micro_gate:0_token",
                        }
                    else:
                        fix_install_res = await self._maybe_run_dependency_install(
                            project_id=project_id,
                            job=job,
                            worktree_dir=wt_dir,
                            rel_workdir=rel_workdir,
                            policy=policy,
                            stack_image=stack_spec.sandbox_image,
                        )
                        if fix_install_res is not None and not fix_install_res.get("ok"):
                            sandbox_res = {
                                **fix_install_res,
                                "logs": f"[Phase 1 Network Install FAIL (exit {fix_install_res.get('exit_code')})]\n{fix_install_res.get('logs') or ''}",
                            }
                        else:
                            self._emit_progress(
                                project_id,
                                job,
                                f"4.5/5 Đã áp dụng bản sửa ({seat_badge}) — chạy lại Docker Sandbox verify…",
                            )
                            sandbox_res = await _execute_verify(verify_cmds)
                else:
                    break

            if not sandbox_res["ok"]:
                extra_stop = f" [{escalation_stop_reason}]" if escalation_stop_reason else ""
                self._emit_progress(project_id, job, f"Verify thất bại (exit {sandbox_res['exit_code']}){extra_stop}", sandbox_res["logs"][-4000:])
                raise RuntimeError(
                    f"Docker Sandbox verify thất bại cho {task_id} (exit {sandbox_res['exit_code']}){extra_stop}:\n{sandbox_res['logs'][-1500:]}"
                )

            # Unified Self-Healing PreMergeGate helper (enforced identically for Agentic CLI, File/Patch, and PR-review re-gate)
            async def _enforce_or_self_heal_path_gate(stage_tag: str) -> list[str]:
                nonlocal sandbox_res, code_res, verify_cmds, acc_usage, llm_calls, patches_applied_total
                cur_changed = await asyncio.to_thread(self.workspace_mgr.get_changed_files_since, wt_dir, base_sha)
                pg = check_pre_merge_paths(
                    cur_changed,
                    allowed_files=allowed_files,
                    protected_paths=DEFAULT_PROTECTED_PATHS,
                    enforce_scope=enforce_task_scope,
                    extra_allowed_files=sorted(all_extra_patch_files),
                )
                if pg["ok"]:
                    return cur_changed

                sacred_hits, healable_hits = classify_protected_hits(pg["protected_hits"])
                scope_hits = list(pg["scope_violations"])
                if sacred_hits:
                    self.store.add_event(
                        project_id,
                        "Coding",
                        "coding.pre_merge_blocked",
                        pg["summary"],
                        {
                            "job_id": job["id"],
                            "task_id": task_id,
                            "stage": stage_tag,
                            "protected_hits": pg["protected_hits"],
                            "scope_violations": scope_hits,
                        },
                    )
                    raise RuntimeError(pg["summary"])

                to_revert = sorted(set(healable_hits + scope_hits))
                removed_pytest_ini_snippet = ""
                if "pytest.ini" in to_revert:
                    p_ini = wt_dir / "pytest.ini"
                    if p_ini.is_file():
                        try:
                            removed_pytest_ini_snippet = p_ini.read_text(encoding="utf-8", errors="replace")[:1200]
                        except OSError:
                            removed_pytest_ini_snippet = ""

                # Pass 1: 0-token auto-revert + Sandbox re-verify
                await asyncio.to_thread(self.workspace_mgr.revert_paths_to_base, wt_dir, base_sha, to_revert)
                cur_changed = await asyncio.to_thread(self.workspace_mgr.get_changed_files_since, wt_dir, base_sha)
                re_pg = check_pre_merge_paths(
                    cur_changed,
                    allowed_files=allowed_files,
                    protected_paths=DEFAULT_PROTECTED_PATHS,
                    enforce_scope=enforce_task_scope,
                    extra_allowed_files=sorted(all_extra_patch_files),
                )
                if cur_changed and re_pg["ok"]:
                    self._emit_progress(
                        project_id,
                        job,
                        f"4.8/5 Self-healing PreMerge Guard: tự hoàn tác tệp vi phạm ({', '.join(to_revert[:5])}) và chạy lại Docker Sandbox verify…",
                    )
                    sandbox_res = await _execute_verify(verify_cmds)
                    if sandbox_res["ok"]:
                        self.store.add_event(
                            project_id,
                            "Coding",
                            "coding.pre_merge_self_healed",
                            f"Self-healing PreMerge Guard (0-token) đã tự gỡ {', '.join(to_revert)} và verify PASS cho {task_id}",
                            {
                                "job_id": job["id"],
                                "task_id": task_id,
                                "stage": stage_tag,
                                "reverted": to_revert,
                                "used_ai_heal": False,
                            },
                        )
                        return cur_changed

                # Pass 2: 1 bounded AI self-heal turn (only if Pass 1 failed verify or left 0 changed files)
                self._emit_progress(
                    project_id,
                    job,
                    f"4.9/5 Self-healing PreMerge Guard: gọi 1 lượt AI vá lại đúng phạm vi allowed_files…",
                )
                heal_parts = [
                    f"PreMerge Guard đã tự hoàn tác các tệp vi phạm: {', '.join(to_revert)}.",
                    f"CẤM tạo hoặc sửa lại bất kỳ tệp nào trong: {', '.join(DEFAULT_PROTECTED_PATHS)}.",
                ]
                if removed_pytest_ini_snippet:
                    heal_parts.append(
                        "Nội dung `pytest.ini` vừa bị gỡ — hãy chuyển cấu hình cần thiết sang `pyproject.toml` dưới mục `[tool.pytest.ini_options]`:\n"
                        + removed_pytest_ini_snippet
                    )
                if not sandbox_res.get("ok"):
                    heal_parts.append(
                        "Kết quả Docker Sandbox verify sau khi gỡ tệp:\n"
                        + distill_failure_summary(
                            str(sandbox_res.get("logs") or ""),
                            exit_code=int(sandbox_res.get("exit_code") or 1),
                            commands=verify_cmds,
                        )
                    )
                elif not cur_changed:
                    heal_parts.append(
                        "Sau khi gỡ tệp vi phạm, worktree không còn thay đổi nào hợp lệ — hãy triển khai thay đổi cần thiết đúng trong `allowed_files`."
                    )
                heal_note = "\n\n".join(heal_parts)

                try:
                    if agentic_mode:
                        heal_out, heal_meta = await _call_agentic(
                            prompt_txt=_build_agentic_fix_mission(heal_note, cmds=verify_cmds),
                            seat_name=active_seat,
                            timeout_s=1200,
                        )
                        acc_usage = _merge_usage(acc_usage, heal_meta.get("usage"))
                        llm_calls += int(heal_meta.get("llm_calls") or 1)
                        if heal_out:
                            code_res = CodingTaskResponseEnvelope(summary=(heal_out or code_res.summary)[:1200])
                    else:
                        live_tree = await asyncio.to_thread(self.workspace_mgr.list_dir_files, wt_dir)
                        live_snapshot = await asyncio.to_thread(
                            build_surgical_repo_context,
                            wt_dir,
                            live_tree,
                            target_files=allowed_files,
                            budget_chars=ctx_budget,
                        )
                        heal_ctx = {
                            **context,
                            "repo_snapshot": live_snapshot,
                            "instruction": heal_note,
                        }
                        heal_res, heal_meta = await self._invoke_coding(
                            user_prompt=json.dumps(heal_ctx, ensure_ascii=False, indent=2),
                            timeout_seconds=900,
                            seat=active_seat,
                            execution_id=execution_id,
                        )
                        acc_usage = _merge_usage(acc_usage, heal_meta.get("usage"))
                        llm_calls += int(heal_meta.get("llm_calls") or 1)
                        safe_patches = [
                            p.model_dump(mode="json")
                            for p in heal_res.patches
                            if not find_protected_path_conflicts([p.path], DEFAULT_PROTECTED_PATHS)
                        ]
                        safe_writes = [
                            f.model_dump(mode="json")
                            for f in heal_res.files_to_write
                            if not find_protected_path_conflicts([f.path], DEFAULT_PROTECTED_PATHS)
                        ]
                        safe_deletes = [
                            d
                            for d in heal_res.files_to_delete
                            if not find_protected_path_conflicts([d], DEFAULT_PROTECTED_PATHS)
                        ]
                        if safe_patches:
                            patch_out = await asyncio.to_thread(
                                self.workspace_mgr.apply_patches,
                                wt_dir,
                                allowed_files=allowed_files,
                                patches=safe_patches,
                                enforce_scope=not is_bugfix,
                                extra_allowed_files=sorted(all_extra_patch_files),
                            )
                            patches_applied_total += len(patch_out["patched"])
                        if safe_writes or safe_deletes:
                            await asyncio.to_thread(
                                self.workspace_mgr.apply_changes,
                                wt_dir,
                                allowed_files=allowed_files,
                                files_to_write=safe_writes,
                                files_to_delete=safe_deletes,
                                enforce_scope=not is_bugfix,
                            )
                        code_res = heal_res
                        verify_cmds = _compose_verify_commands(heal_res.verify_commands_override)
                except Exception as heal_exc:
                    logger.warning("PreMerge Guard AI self-heal error on %s: %s", task_id, heal_exc)

                cur_changed = await asyncio.to_thread(self.workspace_mgr.get_changed_files_since, wt_dir, base_sha)
                re_pg = check_pre_merge_paths(
                    cur_changed,
                    allowed_files=allowed_files,
                    protected_paths=DEFAULT_PROTECTED_PATHS,
                    enforce_scope=enforce_task_scope,
                    extra_allowed_files=sorted(all_extra_patch_files),
                )
                post_sacred, post_healable = classify_protected_hits(re_pg["protected_hits"])
                if post_sacred:
                    self.store.add_event(
                        project_id,
                        "Coding",
                        "coding.pre_merge_blocked",
                        re_pg["summary"],
                        {
                            "job_id": job["id"],
                            "task_id": task_id,
                            "stage": stage_tag,
                            "protected_hits": re_pg["protected_hits"],
                            "scope_violations": re_pg["scope_violations"],
                        },
                    )
                    raise RuntimeError(re_pg["summary"])
                if post_healable or re_pg["scope_violations"]:
                    extra_rev = sorted(set(post_healable + list(re_pg["scope_violations"])))
                    await asyncio.to_thread(self.workspace_mgr.revert_paths_to_base, wt_dir, base_sha, extra_rev)
                    cur_changed = await asyncio.to_thread(self.workspace_mgr.get_changed_files_since, wt_dir, base_sha)
                    re_pg = check_pre_merge_paths(
                        cur_changed,
                        allowed_files=allowed_files,
                        protected_paths=DEFAULT_PROTECTED_PATHS,
                        enforce_scope=enforce_task_scope,
                        extra_allowed_files=sorted(all_extra_patch_files),
                    )
                sandbox_res = await _execute_verify(verify_cmds)
                if sandbox_res["ok"] and re_pg["ok"] and cur_changed:
                    self.store.add_event(
                        project_id,
                        "Coding",
                        "coding.pre_merge_self_healed",
                        f"Self-healing PreMerge Guard (AI 1 lượt) đã gỡ {', '.join(to_revert)} và verify PASS cho {task_id}",
                        {
                            "job_id": job["id"],
                            "task_id": task_id,
                            "stage": stage_tag,
                            "reverted": to_revert,
                            "used_ai_heal": True,
                        },
                    )
                    return cur_changed

                fail_msg = re_pg["summary"] if not re_pg["ok"] else (
                    f"{pg['summary']} (Self-healing thất bại: verify exit {sandbox_res.get('exit_code')})"
                )
                self.store.add_event(
                    project_id,
                    "Coding",
                    "coding.pre_merge_blocked",
                    fail_msg,
                    {
                        "job_id": job["id"],
                        "task_id": task_id,
                        "stage": stage_tag,
                        "protected_hits": re_pg["protected_hits"],
                        "scope_violations": re_pg["scope_violations"],
                        "self_heal_attempted": True,
                    },
                )
                raise RuntimeError(fail_msg)

            # Solo final-wave integration tasks (no parallel sibling worktrees) relax `enforce_scope`
            # so cross-module wiring mismatches can be fixed while `DEFAULT_PROTECTED_PATHS` stays locked.
            final_changed = await _enforce_or_self_heal_path_gate("premerge")

            final_mg = await asyncio.to_thread(
                run_static_micro_gates,
                wt_dir,
                changed_files=final_changed,
                supports_flutter=stack_spec.supports_flutter,
                supports_python=stack_spec.supports_python,
                is_bugfix=is_bugfix,
            )
            if not final_mg["ok"]:
                self.store.add_event(
                    project_id,
                    "Coding",
                    "coding.pre_merge_blocked",
                    final_mg["summary"],
                    {"job_id": job["id"], "task_id": task_id, "violations": final_mg["violations"]},
                )
                raise RuntimeError(final_mg["summary"])

            final_tests = await asyncio.to_thread(self.workspace_mgr.count_test_cases, wt_dir)
            if (
                baseline_tests["test_funcs"] > 0
                and final_tests["test_funcs"] < baseline_tests["test_funcs"]
                and not payload.get("allow_test_reduction")
            ):
                block_msg = (
                    f"PreMergeGate CHẶN: Số lượng test giảm từ {baseline_tests['test_funcs']} xuống {final_tests['test_funcs']} "
                    "(nghiêm cấm xóa test để ép pass)."
                )
                self.store.add_event(
                    project_id,
                    "Coding",
                    "coding.pre_merge_blocked",
                    block_msg,
                    {"job_id": job["id"], "task_id": task_id, "before": baseline_tests, "after": final_tests},
                )
                raise RuntimeError(block_msg)

            # Cross-AI PR Diff Code Review Gate (catches real-world async/hardware/latency/security bugs that mock tests miss!)
            pr_review_mode = str(policy.get("pr_code_review") or "auto").lower()
            pr_review_summary: dict[str, Any] | None = None
            if pr_review_mode != "off" and hasattr(self.workspace_mgr, "get_diff_text_since"):
                diff_txt, changed_app_lines = await asyncio.to_thread(
                    self.workspace_mgr.get_diff_text_since, wt_dir, base_sha, max_chars=28000
                )
                should_run_pr = bool(diff_txt.strip()) and (
                    pr_review_mode == "always" or changed_app_lines >= 25
                )
                if should_run_pr:
                    pr_rev_role = "PM"
                    pr_routing: dict[str, Any] = {}
                    if hasattr(self.runner, "resolve_cross_ai_reviewer_role"):
                        pr_rev_role, pr_routing = self.runner.resolve_cross_ai_reviewer_role(
                            "Coding", ("PM", "QA", "Architect")
                        )
                    self._emit_progress(
                        project_id,
                        job,
                        f"4.8/5 PR Review ({pr_rev_role}) đang soi diff ({changed_app_lines} dòng) trước khi merge vào main…",
                    )
                    pr_ctx = {
                        "task_id": task_id,
                        "task_title": task_info.get("title", task_id),
                        "runtime_stack": stack_spec.id,
                        "changed_files": final_changed[:30],
                        "company_lessons": lessons_block,
                        "git_diff": diff_txt,
                    }
                    pr_res: PRReviewEnvelope | None = None
                    pr_meta: dict[str, Any] = {}
                    try:
                        pr_res, pr_meta = await self.runner.invoke_json(
                            role=pr_rev_role,
                            system_prompt=PR_DIFF_REVIEW_PROMPT,
                            user_prompt=json.dumps(pr_ctx, ensure_ascii=False, indent=2),
                            output_type=PRReviewEnvelope,
                            timeout_seconds=600,
                        )
                        if not isinstance(pr_res, PRReviewEnvelope):
                            pr_res = None
                    except Exception:
                        pr_res = None

                    if pr_res is not None:
                        acc_usage = _merge_usage(acc_usage, pr_meta.get("usage"))
                        llm_calls += int(pr_meta.get("llm_calls") or 1)
                        crit_findings = [f for f in pr_res.findings if f.severity == "critical"]

                        def _pr_model_family(model_name: str, provider_name: str = "") -> str:
                            m = f"{model_name or ''} {provider_name or ''}".lower()
                            if any(k in m for k in ("gpt", "codex", "openai", "o1-", "o3-", "o4-")):
                                return "openai"
                            if any(k in m for k in ("claude", "sonnet", "opus", "haiku", "anthropic")):
                                return "anthropic"
                            if "gemini" in m or "google" in m:
                                return "google"
                            if "deepseek" in m:
                                return "deepseek"
                            if "qwen" in m:
                                return "qwen"
                            return (provider_name or "").strip().lower()

                        author_fam = _pr_model_family(str(meta.get("model") or ""), str(meta.get("provider") or ""))
                        rev_fam = _pr_model_family(str(pr_meta.get("model") or ""), str(pr_meta.get("provider") or ""))
                        is_true_cross_pr = bool(author_fam and rev_fam and author_fam != rev_fam)
                        cross_tag = "Cross-AI" if is_true_cross_pr else "Independent Session"
                        pr_review_summary = {
                            "verdict": pr_res.verdict,
                            "reviewer_role": pr_rev_role,
                            "reviewer_connection": pr_meta.get("connection_name", ""),
                            "reviewer_model": pr_meta.get("model", ""),
                            "author_model": meta.get("model", ""),
                            "cross_provider": is_true_cross_pr,
                            "critical_count": len(crit_findings),
                            "warning_count": len(pr_res.findings) - len(crit_findings),
                            "summary": pr_res.summary,
                        }
                        if pr_res.verdict == "request_changes" and crit_findings:
                            self.store.add_event(
                                project_id,
                                "Coding",
                                "coding.pr_review_changes_requested",
                                f"[{cross_tag} PR Review · {pr_meta.get('connection_name') or pr_rev_role}] Phát hiện {len(crit_findings)} lỗi CRITICAL cần vá trước khi merge: {crit_findings[0].title}",
                                {
                                    "job_id": job["id"],
                                    "task_id": task_id,
                                    **pr_review_summary,
                                    "findings": [f.model_dump(mode="json") for f in pr_res.findings],
                                },
                            )
                            # Structured Owner PR Defense (max 1 round + Coding:lead tie-breaker):
                            # Just like a real engineering team, the author who wrote this module can either
                            # accept & fix OR defend intentional design with evidence — settled in 1 shot by Lead!
                            should_apply_pr_fix = True
                            lead_override_directive = ""
                            if str(policy.get("pr_owner_defense", "on")).lower() != "off":
                                defense_ctx = {
                                    "task_id": task_id,
                                    "owner_seat": active_seat,
                                    "reviewer_role": pr_rev_role,
                                    "critical_findings": [f.model_dump(mode="json") for f in crit_findings[:5]],
                                    "git_diff_excerpt": diff_txt[:6000],
                                }
                                defense_res: PRDefenseResponseEnvelope | None = None
                                try:
                                    sig_def = inspect.signature(self.runner.invoke_json)
                                    def_kw: dict[str, Any] = {
                                        "role": "Coding",
                                        "system_prompt": PR_OWNER_DEFENSE_PROMPT,
                                        "user_prompt": json.dumps(defense_ctx, ensure_ascii=False, indent=2),
                                        "output_type": PRDefenseResponseEnvelope,
                                        "timeout_seconds": 600,
                                    }
                                    if "seat" in sig_def.parameters:
                                        def_kw["seat"] = active_seat
                                    defense_res, def_meta = await self.runner.invoke_json(**def_kw)
                                    if isinstance(defense_res, PRDefenseResponseEnvelope):
                                        acc_usage = _merge_usage(acc_usage, def_meta.get("usage"))
                                        llm_calls += int(def_meta.get("llm_calls") or 1)
                                    else:
                                        defense_res = None
                                except Exception:
                                    defense_res = None

                                if defense_res is not None and defense_res.action == "defend_with_evidence":
                                    self.store.add_event(
                                        project_id,
                                        "Coding",
                                        "coding.pr_owner_defended",
                                        f"🛡 Chính chủ ({active_seat}) phản biện PR Review cho {task_id}: {defense_res.summary[:160]}",
                                        {
                                            "job_id": job["id"],
                                            "task_id": task_id,
                                            "owner_seat": active_seat,
                                            "defense": defense_res.model_dump(mode="json"),
                                        },
                                    )
                                    # Max 1 round hard cap: Coding:lead settles immediately!
                                    tie_ctx = {
                                        "task_id": task_id,
                                        "reviewer_findings": [f.model_dump(mode="json") for f in crit_findings[:5]],
                                        "owner_seat": active_seat,
                                        "owner_defense": defense_res.model_dump(mode="json"),
                                        "git_diff_excerpt": diff_txt[:6000],
                                    }
                                    ruling_res: PRLeadRulingEnvelope | None = None
                                    try:
                                        sig_tie = inspect.signature(self.runner.invoke_json)
                                        tie_kw: dict[str, Any] = {
                                            "role": "Coding",
                                            "system_prompt": PR_LEAD_TIEBREAKER_PROMPT,
                                            "user_prompt": json.dumps(tie_ctx, ensure_ascii=False, indent=2),
                                            "output_type": PRLeadRulingEnvelope,
                                            "timeout_seconds": 600,
                                        }
                                        if "seat" in sig_tie.parameters:
                                            tie_kw["seat"] = "lead"
                                        ruling_res, tie_meta = await self.runner.invoke_json(**tie_kw)
                                        if isinstance(ruling_res, PRLeadRulingEnvelope):
                                            acc_usage = _merge_usage(acc_usage, tie_meta.get("usage"))
                                            llm_calls += int(tie_meta.get("llm_calls") or 1)
                                        else:
                                            ruling_res = None
                                    except Exception:
                                        ruling_res = None

                                    if ruling_res is not None:
                                        pr_review_summary["owner_defended"] = True
                                        pr_review_summary["lead_ruling"] = ruling_res.ruling
                                        pr_review_summary["lead_reason"] = ruling_res.reason
                                        self.store.add_event(
                                            project_id,
                                            "Coding",
                                            "coding.pr_lead_ruling",
                                            f"⚖ Coding:lead chốt hạ PR {task_id} → {ruling_res.ruling}: {ruling_res.reason[:160]}",
                                            {
                                                "job_id": job["id"],
                                                "task_id": task_id,
                                                "ruling": ruling_res.model_dump(mode="json"),
                                            },
                                        )
                                        if ruling_res.ruling == "uphold_owner":
                                            should_apply_pr_fix = False
                                        elif ruling_res.fix_directive:
                                            lead_override_directive = ruling_res.fix_directive

                            # Bounded 1-shot autofix inside the SAME persistent CLI session (high KV-Cache hit!)
                            pr_fix_bullets = "\n".join(
                                f"- [{f.file_path or 'app'}] {f.title}: {f.detail}"
                                + (f" → Cách sửa: {f.fix_instruction}" if f.fix_instruction else "")
                                for f in crit_findings[:5]
                            )
                            pr_fix_note = (
                                f"{cross_tag} PR Reviewer phát hiện {len(crit_findings)} lỗi CRITICAL trong `git diff` trước khi merge:\n"
                                f"{pr_fix_bullets}\n"
                                + (f"\nChỉ thị chốt hạ từ Coding:lead: {lead_override_directive}\n" if lead_override_directive else "")
                                + "\nHãy vá dứt điểm đúng các lỗi CRITICAL trên và chạy lại lệnh verify để PASS 100%!"
                            )
                            pr_applied = False
                            if should_apply_pr_fix and agentic_mode:
                                try:
                                    fix_s, fix_m = await _call_agentic(
                                        prompt_txt=_build_agentic_fix_mission(pr_fix_note, cmds=verify_cmds, is_resume=False),
                                        seat_name=active_seat,
                                        timeout_s=1800,
                                    )
                                    agentic_turns += int(fix_m.get("num_turns") or 1)
                                    acc_usage = _merge_usage(acc_usage, fix_m.get("usage"))
                                    llm_calls += int(fix_m.get("llm_calls") or 1)
                                    code_res = CodingTaskResponseEnvelope(summary=fix_s[:1500])
                                    pr_applied = True
                                except Exception:
                                    pr_applied = False
                            elif should_apply_pr_fix:
                                try:
                                    fix_res, fix_m = await self._invoke_coding(
                                        user_prompt=json.dumps({**context, "pr_review_critical_fixes": pr_fix_note}, ensure_ascii=False, indent=2),
                                        timeout_seconds=900,
                                        seat=active_seat,
                                        execution_id=execution_id,
                                    )
                                    acc_usage = _merge_usage(acc_usage, fix_m.get("usage"))
                                    llm_calls += int(fix_m.get("llm_calls") or 1)
                                    if fix_res.patches:
                                        await asyncio.to_thread(
                                            self.workspace_mgr.apply_patches,
                                            wt_dir,
                                            allowed_files=allowed_files,
                                            patches=[p.model_dump(mode="json") for p in fix_res.patches],
                                            enforce_scope=not is_bugfix,
                                            extra_allowed_files=sorted(all_extra_patch_files),
                                        )
                                        pr_applied = True
                                    if fix_res.files_to_write or fix_res.files_to_delete:
                                        await asyncio.to_thread(
                                            self.workspace_mgr.apply_changes,
                                            wt_dir,
                                            allowed_files=allowed_files,
                                            files_to_write=[f.model_dump(mode="json") for f in fix_res.files_to_write],
                                            files_to_delete=fix_res.files_to_delete,
                                            enforce_scope=not is_bugfix,
                                        )
                                        pr_applied = True
                                except Exception:
                                    pr_applied = False

                            if pr_applied:
                                sandbox_res = await _execute_verify(verify_cmds)
                                if not sandbox_res["ok"]:
                                    raise RuntimeError(
                                        f"Verify thất bại sau khi vá lỗi PR Review cho {task_id} (exit {sandbox_res['exit_code']}):\n{sandbox_res['logs'][-1200:]}"
                                    )
                                final_changed = await _enforce_or_self_heal_path_gate("pr_review")
                                # Auto-learn from every CRITICAL PR Review catch into Company Memory!
                                if hasattr(self.store, "add_company_lesson"):
                                    for cf in crit_findings[:2]:
                                        cand_lesson = extract_lesson_from_pr_finding(
                                            stack=stack_spec.id,
                                            finding=cf.model_dump(mode="json"),
                                            source_project_id=project_id,
                                            source_job_id=task_id,
                                        )
                                        if cand_lesson:
                                            try:
                                                self.store.add_company_lesson(**cand_lesson)
                                            except Exception:
                                                pass
                                pr_review_summary["fixed_in_pr"] = True
                        else:
                            self.store.add_event(
                                project_id,
                                "Coding",
                                "coding.pr_review_passed",
                                f"[{cross_tag} PR Review · {pr_meta.get('connection_name') or pr_rev_role}] PASS ({len(pr_res.findings)} lưu ý): {pr_res.summary[:160]}",
                                {"job_id": job["id"], "task_id": task_id, **pr_review_summary},
                            )

            self._emit_progress(
                project_id,
                job,
                f"5/5 Docker Sandbox PASS ({sandbox_res['duration_s']}s) + PreMergeGate PASS — đang commit & merge vào nhánh main",
                sandbox_res["logs"][-2000:],
            )
            merge_kw: dict[str, Any] = {"execution_id": execution_id}
            merged: dict[str, Any] | None = None
            conflict_exc: RuntimeError | None = None
            async with self._git_lock(project_id):
                if not self.store.verify_job_lease(job["id"], job.get("lease_token")):
                    raise RuntimeError(
                        f"Mất quyền sở hữu lease cho {task_id} trước khi merge — từ chối publish vào nhánh main."
                    )
                sig_merge = inspect.signature(self.workspace_mgr.commit_and_merge_worktree)
                if "base_sha" in sig_merge.parameters:
                    merge_kw["base_sha"] = base_sha
                try:
                    merged = await asyncio.to_thread(
                        self.workspace_mgr.commit_and_merge_worktree,
                        project_id,
                        task_id,
                        f"{task_id}: {code_res.summary[:90]}",
                        **merge_kw,
                    )
                except RuntimeError as m_exc:
                    if "Merge conflict" not in str(m_exc):
                        raise
                    conflict_exc = m_exc

            if merged is None and conflict_exc is not None:
                # 1 bounded conflict-resolution turn outside _git_lock using Coding:lead (or active seat)
                self._emit_progress(
                    project_id,
                    job,
                    f"4.95/5 Phát hiện Git Merge Conflict — gọi 1 lượt hòa giải & verify lại trước khi merge `{task_id}`…",
                )
                await asyncio.to_thread(_run_git_cmd, wt_dir, ["add", "-A"], check=False)
                await asyncio.to_thread(_run_git_cmd, wt_dir, ["commit", "-m", f"{task_id}: pre-conflict-resolve"], check=False)
                await asyncio.to_thread(_run_git_cmd, wt_dir, ["merge", "--no-edit", "main"], check=False)
                unmerged_wt = await asyncio.to_thread(
                    _run_git_cmd, wt_dir, ["diff", "--name-only", "--diff-filter=U"], check=False
                )
                conflict_files = [ln.strip() for ln in (unmerged_wt.stdout or "").splitlines() if ln.strip()]
                if conflict_files:
                    conflict_note = (
                        f"Nhánh `main` đã tiến lên khi `{task_id}` đang chạy song song và gây merge conflict ở: {', '.join(conflict_files)}.\n"
                        "Hãy mở các file có dấu conflict markers (`<<<<<<<`, `=======`, `>>>>>>>`), giữ ĐẦY ĐỦ thay đổi của cả `main` và task hiện tại, "
                        "gỡ sạch marker, rồi chạy lại lệnh verify để PASS 100%."
                    )
                    if agentic_mode:
                        await _call_agentic(
                            prompt_txt=_build_agentic_fix_mission(conflict_note, cmds=verify_cmds),
                            seat_name="lead",
                            timeout_s=1200,
                        )
                    else:
                        live_tree = await asyncio.to_thread(self.workspace_mgr.list_dir_files, wt_dir)
                        live_snapshot = await asyncio.to_thread(
                            build_surgical_repo_context, wt_dir, live_tree, target_files=conflict_files, budget_chars=ctx_budget
                        )
                        c_res, _c_meta = await self._invoke_coding(
                            user_prompt=json.dumps({**context, "repo_snapshot": live_snapshot, "instruction": conflict_note}, ensure_ascii=False, indent=2),
                            timeout_seconds=900,
                            seat="lead",
                            execution_id=execution_id,
                        )
                        if c_res.files_to_write:
                            await asyncio.to_thread(
                                self.workspace_mgr.apply_changes,
                                wt_dir,
                                allowed_files=["*"],
                                files_to_write=[f.model_dump(mode="json") for f in c_res.files_to_write],
                                enforce_scope=False,
                            )
                re_v = await _execute_verify(verify_cmds)
                if not re_v["ok"]:
                    raise conflict_exc
                sandbox_res = re_v
                async with self._git_lock(project_id):
                    if not self.store.verify_job_lease(job["id"], job.get("lease_token")):
                        raise RuntimeError(f"Mất quyền sở hữu lease cho {task_id} trước khi merge lại.")
                    merged = await asyncio.to_thread(
                        self.workspace_mgr.commit_and_merge_worktree,
                        project_id,
                        task_id,
                        f"{task_id}: {code_res.summary[:90]}",
                        **merge_kw,
                    )
                    self.store.add_event(
                        project_id,
                        "Coding",
                        "coding.merge_conflict_resolved",
                        f"Đã tự hòa giải Git Merge Conflict cho {task_id}: {', '.join(conflict_files[:6])}",
                        {"job_id": job["id"], "task_id": task_id, "files": conflict_files},
                    )

            assert merged is not None
            async with self._git_lock(project_id):

                # Atomic read-modify-write of `source_code` artifact + `module_ownership` INSIDE `_git_lock`
                # so 2-3 parallel Dev seats finishing simultaneously NEVER clobber each other's completed_tasks!
                elapsed = round(time.monotonic() - started, 1)
                latest_src = self.store.get_latest_artifact(project_id, "source_code") or prev_src
                prev_data = (latest_src.get("data_json") or {}) if latest_src else {}
                completed_list = list(prev_data.get("completed_tasks") or [])
                if not is_bugfix:
                    completed_list = [c for c in completed_list if c.get("task_id") != task_id]
                    completed_list.append(
                        {
                            "task_id": task_id,
                            "title": task_info.get("title", task_id),
                            "wave": int(task_info.get("wave") or 1),
                            "owner_seat": active_seat,
                            "commit_sha": merged["commit_sha"],
                            "changed_files": merged["changed_files"],
                            "verify_ok": True,
                            "verify_logs": sandbox_res["logs"][-2000:],
                            "summary": code_res.summary,
                            "duration_s": elapsed,
                        }
                    )
                commits = list(prev_data.get("commits") or [])
                commits.append(
                    {
                        "task_id": task_id,
                        "owner_seat": active_seat,
                        "sha": merged["commit_sha"],
                        "message": code_res.summary[:140],
                        "files": merged["changed_files"],
                    }
                )
                ownership_task_key = str(payload.get("owner_task_id") or task_id) if is_bugfix else task_id
                ownership_map = update_module_ownership(
                    prev_data.get("module_ownership"),
                    task_id=ownership_task_key,
                    title=task_info.get("title", ownership_task_key),
                    owner_seat=active_seat,
                    worker_id=active_cli_worker_id or str(meta.get("worker_id") or ""),
                    connection_name=str(meta.get("connection_name") or ""),
                    cli_session_id=active_cli_session_id,
                    changed_files=merged.get("changed_files") or [],
                    rationale=code_res.summary,
                )

                total_tasks = len((task_art.get("data_json") or {}).get("tasks") or []) if task_art else len(completed_list)
                all_done = (not is_bugfix) and total_tasks > 0 and len(completed_list) >= total_tasks
                merged_native_only = bool(stack_spec.supports_flutter and is_native_only_diff(merged.get("changed_files") or []))
                verify_reusable = bool(sandbox_res.get("ok")) and not bool(merged.get("main_advanced"))

                creator = f"Coding:{active_seat} ({meta['connection_name']} · {meta['model']} · {elapsed}s)"
                saved_src = self.store.save_artifact(
                    project_id,
                    kind="source_code",
                    title="Source Code · Worktree Diff",
                    stage_label="Giai đoạn 3",
                    owner_role="Coding",
                    status="approved" if all_done else "in_review",
                    data={
                        "completed_tasks": completed_list,
                        "total_tasks": total_tasks,
                        "commits": commits[-25:],
                        "file_tree": merged["file_tree"],
                        "module_ownership": ownership_map,
                        "latest_task_id": task_id,
                        "latest_owner_seat": active_seat,
                        "latest_diff": merged["diff_text"],
                        "latest_changed_files": merged.get("changed_files") or [],
                        "latest_verify": sandbox_res,
                        "latest_verify_head_sha": merged.get("head_sha") or merged.get("commit_sha") or "",
                        "latest_verify_reusable": verify_reusable,
                        "latest_synced_web_build": bool(merged.get("synced_web_build")),
                        "latest_native_only": merged_native_only,
                        "workspace_isolated": True,
                    },
                    diagrams=[],
                    validation={"valid": True, "completed": len(completed_list), "total": total_tasks, "sandbox_ok": True},
                    created_by=creator,
                )
        except BaseException as exc:
            # User explicit Cancel -> clean rollback (clear checkpoint too).
            # Non-cancel failures -> save Git checkpoint branch so Retry resumes from existing worktree instead of starting over!
            saved_cp_sha = None
            if isinstance(exc, asyncio.CancelledError):
                await asyncio.to_thread(self.workspace_mgr.clear_task_checkpoint, project_id, task_id)
            else:
                try:
                    cp_changed_save = await asyncio.to_thread(
                        self.workspace_mgr.get_changed_files_since, wt_dir, base_sha
                    )
                    cp_heal_save = find_protected_path_conflicts(
                        cp_changed_save, AUTO_HEALABLE_PROTECTED_PATHS
                    )
                    if cp_heal_save:
                        await asyncio.to_thread(
                            self.workspace_mgr.revert_paths_to_base, wt_dir, base_sha, cp_heal_save
                        )
                except Exception:
                    pass
                try:
                    saved_cp_sha = await asyncio.to_thread(
                        self.workspace_mgr.save_task_checkpoint,
                        project_id,
                        task_id,
                        execution_id=execution_id,
                        reason=str(exc)[:180],
                    )
                except Exception:
                    saved_cp_sha = None
            try:
                cp_patch: dict[str, Any] = {
                    "budget": budget.to_dict(),
                    "execution_id": execution_id,
                    "cache_read_tokens": int(acc_usage.get("cache_read_tokens") or 0),
                    "escalated_to_lead": lead_used,
                    "seat_fallback": seat_fallback_seen,
                    "failure_classifications": failure_history[-6:],
                }
                if saved_cp_sha:
                    cp_patch["checkpoint_sha"] = saved_cp_sha
                    cp_patch["checkpoint_error"] = str(exc)[:2400]
                if isinstance(exc, asyncio.CancelledError):
                    cp_patch["cli_session_id"] = ""
                    cp_patch["cli_worker_id"] = ""
                else:
                    recovered_sid = active_cli_session_id
                    if not recovered_sid:
                        m_sid = re.search(r"\[sid=([A-Za-z0-9._:-]{6,128})\]", str(exc))
                        if m_sid:
                            recovered_sid = m_sid.group(1)
                    if recovered_sid:
                        cp_patch["cli_session_id"] = recovered_sid
                        if active_cli_worker_id:
                            cp_patch["cli_worker_id"] = active_cli_worker_id
                self.store.update_job_metrics(job["id"], cp_patch)
            except Exception:
                pass
            await asyncio.to_thread(self.workspace_mgr.cleanup_worktree, project_id, task_id, execution_id=execution_id)
            raise

        actions = [
            f"{meta['connection_name']} ({active_seat}) · {meta['model']} · {elapsed}s",
            f"worktree.merged({task_id}@{merged['commit_sha']})",
            "sandbox.verify=PASS",
            f"artifact.created(source_code@v{saved_src['version']})",
        ]

        next_note = ""
        other_coding_active = bool(self.store.has_active_job(project_id, "Coding", exclude_job_id=job["id"]))
        if is_bugfix:
            dep_art = self.store.get_latest_artifact(project_id, "deployment_manifest")
            if proj["stage"] >= 5 and dep_art and self.sandbox.enabled and not other_coding_active:
                dep_data = dep_art.get("data_json") or {}
                start_cmd = dep_data.get("start_command") or ""
                prev_port = (dep_data.get("preview") or {}).get("port")
                if start_cmd:
                    try:
                        refreshed = await asyncio.to_thread(
                            self.sandbox.start_preview,
                            project_id=project_id,
                            start_command=start_cmd,
                            port=prev_port,
                            image=stack_spec.sandbox_image,
                        )
                        actions.append(f"preview.restarted({refreshed.get('port')})")
                        next_note = f"\n\n🚀 Đã tự động khởi động lại bản chạy thử Docker tại `{refreshed.get('url')}` để bạn F5 kiểm tra ngay!"
                    except Exception:
                        pass
            if payload.get("standalone_bugfix"):
                bug_slug = sanitize_bug_slug(str(payload.get("bug_slug") or task_id))
                changed_list = list(merged.get("changed_files") or [])
                reg_tests = [
                    fp for fp in changed_list
                    if "test" in str(fp).lower() or str(fp).lower().endswith("_test.dart")
                ]
                bug_verdict = "verified" if (sandbox_res.get("ok") and changed_list) else "partial"
                try:
                    verdict_rec = write_bugfix_verdict(
                        repo_dir,
                        slug=bug_slug,
                        symptom=str(payload.get("user_instruction") or job.get("title") or task_id),
                        verdict=bug_verdict,
                        commit_sha=str(merged.get("commit_sha") or merged.get("merge_commit") or ""),
                        changed_files=changed_list,
                        sandbox_passed=bool(sandbox_res.get("ok")),
                        summary=str(envelope.summary if "envelope" in locals() and getattr(envelope, "summary", None) else ""),
                        regression_tests=reg_tests,
                    )
                    self.store.add_event(
                        project_id,
                        "Coding",
                        "spec_kit.bugfix_verdict",
                        f"🩺 Spec-Kit Bugfix `{bug_slug}`: **{bug_verdict.upper()}** ({len(changed_list)} file · {len(reg_tests)} regression test)",
                        verdict_rec,
                    )
                    actions.append(f"spec_kit.bugfix={bug_verdict}({bug_slug})")
                    next_note += (
                        f"\n\n🩺 **Spec-Kit Bugfix (`{bug_slug}`)**: Verdict **`{bug_verdict}`** "
                        f"· báo cáo lưu tại `.specify/bugs/{bug_slug}/report.md`."
                    )
                except Exception:
                    pass
                if (
                    payload.get("auto_build_apk_ci")
                    and stack_spec.supports_flutter
                    and bug_verdict == "verified"
                    and getattr(self, "github_ci_store", None) is not None
                ):
                    pub_ci = self.github_ci_store.get_public_config()
                    if pub_ci.get("configured") and not self.store.has_active_job(project_id, "Deploy"):
                        ci_seq = len(self.store.list_jobs(project_id)) + 1
                        ci_mode = str(pub_ci.get("build_mode") or "release")
                        ci_job = self.store.enqueue_job(
                            project_id,
                            role="Deploy",
                            task_id=f"CI-APK-{ci_seq:02d}",
                            title=f"Build Android {ci_mode.title()} APK sau Bugfix `{bug_slug}` ({pub_ci['repo']})",
                            payload={"kind": "ci_build_apk", "build_mode": ci_mode},
                            wave=6,
                            max_attempts=1,
                        )
                        actions.append(f"dispatch.ci_apk({ci_job['task_id']})")
                        next_note += f"\n🚀 Đã tự động kích hoạt **GitHub Actions CI APK** (`{ci_job['task_id']}`)."

            if other_coding_active:
                next_note += "\n\n⏳ Các Dev song song khác vẫn đang hoàn tất phần sửa lỗi của module mình — QA Retest sẽ chạy ngay khi tất cả merge xong."
            elif payload.get("skip_full_qa"):
                actions.append("qa.retest_skipped(standalone_bugfix)")
            elif str(job.get("task_id") or "").startswith("BUGFIX-") and proj["stage"] >= 5 and dep_art:
                actions.append("qa.retest_skipped(stage5_handed_over)")
                next_note += "\n\n*(Dự án đã duyệt sang Giai đoạn 5 Bàn giao nên không tự phóng QA-RETEST thừa; bạn có thể bấm **Chạy lại QA** nếu muốn kiểm tra lại.)*"
            elif not self.store.has_active_job(project_id, "QA"):
                self.store.enqueue_job(
                    project_id,
                    task_id=f"QA-RETEST-{len(self.store.list_jobs(project_id)) + 1:02d}",
                    role="QA",
                    title="Kiểm thử lại toàn bộ hệ thống sau khi sửa Bug",
                    payload={"kind": "qa_verify", "retest": True},
                )
                actions.append("dispatch.qa(retest)")
                next_note += "\n\nĐã tự động chuyển sang phòng **QA** kiểm thử lại trong Docker Sandbox."
            # 0-token Post-Mortem Learning: capture real-world user-reported bugfix lessons into Company Memory!
            if payload.get("user_instruction") and hasattr(self.store, "add_company_lesson"):
                cand = extract_lesson_from_bugfix(
                    stack=stack_spec.id,
                    title=job.get("title") or task_id,
                    instruction=str(payload.get("user_instruction") or ""),
                    files_changed=merged.get("changed_files") or [],
                    source_project_id=project_id,
                    source_job_id=task_id,
                )
                if cand:
                    try:
                        saved_lesson = self.store.add_company_lesson(**cand)
                        self.store.add_event(
                            project_id,
                            "System",
                            "company_memory.lesson_recorded",
                            f"🧠 Bộ nhớ Công ty đã tự ghi nhận bài học từ `{task_id}`: {saved_lesson['title'][:120]}",
                            {"lesson_id": saved_lesson["id"], "stack": saved_lesson["stack"], "category": saved_lesson["category"]},
                        )
                    except Exception:
                        pass
        else:
            next_jobs = self.enqueue_ready_coding_tasks(project_id, exclude_job_id=job["id"])
            if next_jobs:
                for nj in next_jobs:
                    actions.append(f"dispatch.coding({nj['task_id']})")
                if len(next_jobs) == 1:
                    nj = next_jobs[0]
                    nj_seat = (nj.get("payload_json") or {}).get("seat", "dev_1")
                    next_note = f"\n\nTiếp tục tự động thi công gói tiếp theo: **`{nj['task_id']}`** (`{nj_seat}`) — ({len(completed_list)}/{total_tasks} Task)."
                else:
                    launched_txt = ", ".join(
                        f"**`{nj['task_id']}`** (`{(nj.get('payload_json') or {}).get('seat', 'dev_1')}`)"
                        for nj in next_jobs
                    )
                    next_note = f"\n\n⚡ Phóng **song song {len(next_jobs)} Dev** cùng lúc trên các Worktree riêng: {launched_txt} ({len(completed_list)}/{total_tasks} Task)."
            elif all_done and not other_coding_active:
                self.store.update_project(project_id, stage=max(4, proj["stage"]))
                if not self.store.has_active_job(project_id, "QA"):
                    self.store.enqueue_job(
                        project_id,
                        task_id=f"QA-{len(self.store.list_jobs(project_id)) + 1:02d}",
                        role="QA",
                        title="Kiểm thử độc lập toàn bộ ứng dụng trong Docker Sandbox",
                        payload={"kind": "qa_verify"},
                    )
                    actions.append("dispatch.qa")
                    next_note = f"\n\n🎉 **Đã hoàn tất 100% ({len(completed_list)}/{total_tasks}) Task thi công!** Hệ thống tự động chuyển sang **Giai đoạn 4 (QA)** để kiểm thử độc lập trong Docker Sandbox."
            elif other_coding_active:
                next_note = f"\n\n⏳ Đang chờ các Dev song song còn lại trong Wave hoàn tất & merge ({len(completed_list)}/{total_tasks} Task)."

        self.store.add_message(
            project_id,
            sender="pm",
            role="PM",
            content=(
                f"Phòng **Coding** hoàn tất **`{task_id}`** (commit `{merged['commit_sha']}`, verify Docker Sandbox **PASS** trong {sandbox_res['duration_s']}s):\n\n"
                f"{code_res.summary}\n"
                f"- Tệp tin thay đổi ({len(merged['changed_files'])}): `{', '.join(merged['changed_files'][:8])}`"
                f"{next_note}"
            ),
            actions=actions,
        )
        self.store.complete_job(
            job["id"],
            worker_name=meta["connection_name"],
            model_used=meta["model"],
            result={
                "task_id": task_id,
                "commit_sha": merged["commit_sha"],
                "changed_files": merged["changed_files"],
                "sandbox": sandbox_res,
                "pr_review": pr_review_summary,
                "duration_s": elapsed,
            },
            metrics=_build_metrics(
                meta,
                elapsed,
                usage_override=acc_usage,
                extra={
                    "llm_calls": llm_calls,
                    "autofix_rounds": autofix_rounds_used,
                    "patches_applied": patches_applied_total,
                    "execution_id": execution_id,
                    "cli_session_id": active_cli_session_id,
                    "cache_read_tokens": int(acc_usage.get("cache_read_tokens") or 0),
                    "escalated_to_lead": lead_used,
                    "seat_fallback": seat_fallback_seen,
                    "pr_review": pr_review_summary,
                    "budget": budget.to_dict(),
                },
            ),
            lease_token=job.get("lease_token"),
        )
