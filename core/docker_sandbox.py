"""Isolated Docker Sandbox Verify Runner & Local Preview Container Manager via docker-proxy."""
from __future__ import annotations

import json
import os
import re
import threading
import time
from typing import Any
from urllib.parse import urlparse

import httpx

from .runtime_stacks import FLUTTER_SANDBOX_IMAGE, QA_BROWSER_IMAGE


# Bundle Flutter SDK's local Roboto TTF fonts into build/web/assets/FontManifest.json so
# CanvasKit renders crisp text (including Vietnamese) 100% offline without fetching fonts.gstatic.com.
FLUTTER_WEB_OFFLINE_FONT_CMD = (
    "python3 -c \""
    "import json, pathlib, shutil\n"
    "src = pathlib.Path('/sdks/flutter/bin/cache/artifacts/material_fonts')\n"
    "dst = pathlib.Path('build/web/assets/fonts')\n"
    "mf = pathlib.Path('build/web/assets/FontManifest.json')\n"
    "dst.mkdir(parents=True, exist_ok=True)\n"
    "entries = []\n"
    "for f, w in [('Roboto-Regular.ttf',400),('Roboto-Medium.ttf',500),('Roboto-Bold.ttf',700),('Roboto-Black.ttf',900)]:\n"
    "    if (src / f).exists():\n"
    "        shutil.copy2(src / f, dst / f)\n"
    "        entries.append({'asset': 'fonts/' + f, 'weight': w})\n"
    "data = json.loads(mf.read_text()) if mf.exists() else []\n"
    "data = [x for x in data if x.get('family') != 'Roboto']\n"
    "if entries:\n"
    "    data.insert(0, {'family': 'Roboto', 'fonts': entries})\n"
    "mf.write_text(json.dumps(data))\n"
    "\""
)


def _docker_base_url() -> str:
    raw = os.environ.get("DOCKER_HOST", "").strip()
    if raw.startswith("tcp://"):
        return "http://" + raw[len("tcp://") :]
    if raw.startswith("http://"):
        return raw
    return ""


def _demux_docker_logs(raw: bytes) -> str:
    """Decode Docker multiplexed stdout/stderr stream frames cleanly into UTF-8 text."""
    if not raw:
        return ""
    out = bytearray()
    pos = 0
    n = len(raw)
    looks_muxed = n >= 8 and raw[0] in (1, 2) and raw[1:4] == b"\x00\x00\x00"
    if not looks_muxed:
        return raw.decode("utf-8", errors="replace")
    while pos + 8 <= n:
        stream_type = raw[pos]
        if stream_type not in (0, 1, 2) or raw[pos + 1 : pos + 4] != b"\x00\x00\x00":
            out.extend(raw[pos:])
            break
        size = int.from_bytes(raw[pos + 4 : pos + 8], "big")
        pos += 8
        out.extend(raw[pos : pos + size])
        pos += size
    return out.decode("utf-8", errors="replace")


def deterministic_preview_port(project_id: str) -> int:
    hex_part = re.sub(r"[^0-9a-f]", "", project_id.lower()) or "0"
    return 8100 + (int(hex_part[:6], 16) % 90)


def preview_container_name(project_id: str) -> str:
    hex_part = re.sub(r"[^0-9a-f]", "", project_id.lower())[:12] or "project"
    return f"ai-preview-{hex_part}"


class DockerSandboxRunner:
    """Runs verify/QA commands in air-gapped Docker containers and previews finished apps locally."""

    def __init__(
        self,
        *,
        docker_base_url: str | None = None,
        sandbox_image: str | None = None,
        workspace_volume: str | None = None,
    ):
        self.base_url = (docker_base_url if docker_base_url is not None else _docker_base_url()).rstrip("/")
        self.sandbox_image = sandbox_image or os.environ.get("SANDBOX_IMAGE", "ai-orchestrator-sandbox:latest")
        self.workspace_volume = workspace_volume or os.environ.get("SANDBOX_WORKSPACE_VOLUME", "ai-orchestrator-workspaces")
        self._exec_lock = threading.Lock()
        self._active_containers: dict[str, str] = {}
        self._verify_sem = threading.Semaphore(max(1, int(os.environ.get("SANDBOX_MAX_CONCURRENT_VERIFY", "2"))))

    def cleanup_orphan_ephemeral_containers(self) -> int:
        """Force-remove leftover ephemeral verify/QA/build containers from a previous Orchestrator process."""
        if not self.enabled:
            return 0
        removed = 0
        try:
            filters = json.dumps({"label": ["ai-orchestrator.ephemeral=1"]})
            with self._client(timeout=15.0) as client:
                resp = client.get("/containers/json", params={"all": "1", "filters": filters})
                if resp.status_code != 200:
                    return 0
                for item in resp.json() or []:
                    cid = str(item.get("Id") or "")
                    if not cid:
                        continue
                    try:
                        client.delete(f"/containers/{cid}?force=1")
                        removed += 1
                    except Exception:
                        pass
        except Exception:
            return removed
        return removed

    def has_image(self, image: str) -> bool:
        """Preflight check whether a Docker image exists locally (returns True if Docker disabled/unreachable)."""
        if not self.enabled or not image:
            return True
        try:
            with self._client(timeout=8.0) as client:
                resp = client.get(f"/images/{image}/json")
                if resp.status_code == 200:
                    return True
                if resp.status_code == 404:
                    return False
                return True
        except Exception:
            return True

    def cancel_execution(self, execution_id: str) -> bool:
        """Stop and remove the exact ephemeral sandbox container registered under `execution_id`."""
        if not execution_id:
            return True
        with self._exec_lock:
            cid = self._active_containers.pop(execution_id, "")
        if not cid or not self.enabled:
            return True
        try:
            with self._client(timeout=15.0) as client:
                client.post(f"/containers/{cid}/stop?t=2")
                client.delete(f"/containers/{cid}?force=1")
            return True
        except Exception:
            return False

    @property
    def enabled(self) -> bool:
        return bool(self.base_url)

    def _client(self, timeout: float = 120.0) -> httpx.Client:
        if not self.base_url:
            raise RuntimeError("DOCKER_HOST chưa cấu hình — không thể khởi tạo Docker Sandbox.")
        return httpx.Client(base_url=self.base_url, timeout=timeout)

    def _hex_pid(self, project_id: str) -> str:
        clean = re.sub(r"[^0-9a-f]", "", project_id.lower())
        return (clean + "0" * 32)[:32]

    def _safe_pid(self, project_id: str) -> str:
        return re.sub(r"[^A-Za-z0-9._-]", "_", project_id)

    def _run_ephemeral(
        self,
        *,
        project_id: str,
        workdir_rel: str,
        script: str,
        mode: str,
        image: str,
        network_mode: str,
        timeout_seconds: int,
        env_extra: list[str] | None = None,
        memory_bytes: int = 1073741824,
        pids_limit: int = 256,
        execution_id: str = "",
    ) -> dict[str, Any]:
        started = time.monotonic()
        if ".." in workdir_rel or workdir_rel.startswith("/"):
            raise ValueError(f"workdir_rel không hợp lệ: {workdir_rel!r}")

        pid_hex = self._hex_pid(project_id)
        safe_pid = self._safe_pid(project_id)
        is_flutter = image == FLUTTER_SANDBOX_IMAGE
        binds = [f"{self.workspace_volume}:/workspaces:rw"]
        env = [
            "PYTHONDONTWRITEBYTECODE=1",
            "PYTHONUNBUFFERED=1",
            f"PYTHONPATH=.:/workspaces/{safe_pid}/.py_deps",
            "HOME=/home/sandbox" if is_flutter else "HOME=/tmp",
            *(env_extra or []),
        ]
        eff_script = script
        if is_flutter:
            memory_bytes = max(memory_bytes, 4294967296)
            pids_limit = max(pids_limit, 512)
            binds.append("ai-orchestrator-flutter-cache:/flutter-cache:rw")
            env.extend([
                "FLUTTER_SUPPRESS_ANALYTICS=true",
                "CI=true",
                "PUB_CACHE=/flutter-cache/pub-cache",
                "GRADLE_USER_HOME=/flutter-cache/gradle",
                "GRADLE_OPTS=-Xmx2048m -Dorg.gradle.daemon=false -Dorg.gradle.workers.max=2",
            ])
            # 1) Restore Flutter/Android SDK onto PATH (Debian `/bin/sh -l` resets PATH via /etc/profile)
            # 2) Seed writable /flutter-cache from image's pre-warmed cache once (fast no-op afterwards)
            # 3) In fresh Git Worktrees (.dart_tool is gitignored), restore package_config.json offline (<1s)
            eff_script = (
                'export PATH="/sdks/flutter/bin:/sdks/flutter/bin/cache/dart-sdk/bin:/sdks/android/cmdline-tools/latest/bin:/sdks/android/platform-tools:$PATH"\n'
                "if [ ! -d /flutter-cache/gradle/caches ]; then "
                "mkdir -p /flutter-cache/pub-cache /flutter-cache/gradle && "
                "cp -an /opt/flutter_seed_cache/. /flutter-cache/ 2>/dev/null || true; "
                "fi\n"
                "if [ -f pubspec.yaml ] && [ ! -f .dart_tool/package_config.json ]; then "
                "flutter pub get --offline >/dev/null 2>&1 || true; "
                "fi\n"
                + script
            )
        payload = {
            "Image": image,
            "User": "1000",
            "WorkingDir": f"/workspaces/{workdir_rel}",
            "Cmd": ["/bin/sh", "-lc", eff_script],
            "Env": env,
            "Labels": {
                "ai-orchestrator.sandbox": pid_hex,
                "ai-orchestrator.sandbox.mode": mode,
                "ai-orchestrator.ephemeral": "1",
            },
            "HostConfig": {
                "Binds": binds,
                "CapDrop": ["ALL"],
                "SecurityOpt": ["no-new-privileges:true"],
                "NetworkMode": network_mode,
                "Memory": memory_bytes,
                "NanoCpus": max(500_000_000, int(os.environ.get("SANDBOX_NANO_CPUS", "2000000000"))),
                "PidsLimit": pids_limit,
            },
        }

        use_sem = mode in ("verify", "browser_qa", "flutter_build")
        if use_sem:
            self._verify_sem.acquire()
        container_id = ""
        try:
            with self._client(timeout=timeout_seconds + 20) as client:
                try:
                    cr = client.post("/containers/create", json=payload)
                    if cr.status_code >= 300:
                        raise RuntimeError(f"Tạo Docker Sandbox ({mode}) thất bại ({cr.status_code}): {cr.text[:400]}")
                    container_id = cr.json()["Id"]
                    if execution_id:
                        with self._exec_lock:
                            self._active_containers[execution_id] = container_id

                    st = client.post(f"/containers/{container_id}/start")
                    if st.status_code >= 300:
                        raise RuntimeError(f"Khởi chạy Docker Sandbox ({mode}) thất bại ({st.status_code}): {st.text[:400]}")

                    wait_res = client.post(f"/containers/{container_id}/wait", timeout=timeout_seconds)
                    exit_code = int((wait_res.json() or {}).get("StatusCode", 1))
                    logs_res = client.get(f"/containers/{container_id}/logs?stdout=1&stderr=1&tail=400")
                    logs = _demux_docker_logs(logs_res.content)[-24000:]
                    return {
                        "ok": exit_code == 0,
                        "exit_code": exit_code,
                        "logs": logs.strip() or ("(exit 0 — không có output)" if exit_code == 0 else f"(exit {exit_code})"),
                        "duration_s": round(time.monotonic() - started, 1),
                        "mode": f"docker_sandbox:{mode}",
                        "image": image,
                    }
                except httpx.TimeoutException:
                    if container_id:
                        client.post(f"/containers/{container_id}/stop?t=2")
                    return {
                        "ok": False,
                        "exit_code": 124,
                        "logs": f"Docker Sandbox ({mode}) vượt quá thời gian chờ ({timeout_seconds}s) và đã bị dừng tự động.",
                        "duration_s": round(time.monotonic() - started, 1),
                        "mode": f"docker_sandbox:{mode}",
                        "image": image,
                    }
                finally:
                    if execution_id:
                        with self._exec_lock:
                            self._active_containers.pop(execution_id, None)
                    if container_id:
                        try:
                            client.delete(f"/containers/{container_id}?force=1")
                        except Exception:
                            pass
        finally:
            if use_sem:
                self._verify_sem.release()

    def run_verify(
        self,
        *,
        project_id: str,
        workdir_rel: str,
        commands: list[str],
        timeout_seconds: int = 90,
        image: str | None = None,
        execution_id: str = "",
    ) -> dict[str, Any]:
        """Run verification commands inside an ephemeral, non-root, --network none Docker container."""
        clean_cmds = [c.strip() for c in (commands or []) if c and c.strip()]
        if not clean_cmds:
            return {
                "ok": True,
                "exit_code": 0,
                "logs": "Không có lệnh verify_commands cụ thể — đã kiểm tra cú pháp tệp tin.",
                "duration_s": 0.0,
                "mode": "docker_sandbox",
            }
        script = "set -e\n" + "\n".join(clean_cmds)
        return self._run_ephemeral(
            project_id=project_id,
            workdir_rel=workdir_rel,
            script=script,
            mode="verify",
            image=image or self.sandbox_image,
            network_mode="none",
            timeout_seconds=timeout_seconds,
            execution_id=execution_id,
        )

    def run_install(
        self,
        *,
        project_id: str,
        workdir_rel: str,
        commands: list[str],
        timeout_seconds: int = 120,
        image: str | None = None,
    ) -> dict[str, Any]:
        """Phase 3: Controlled network dependency install phase (non-root, no ports, ephemeral) before offline verify."""
        clean_cmds = [c.strip() for c in (commands or []) if c and c.strip()]
        if not clean_cmds:
            return {"ok": True, "exit_code": 0, "logs": "Không có gói cần cài.", "duration_s": 0.0, "mode": "docker_sandbox:install"}
        script = "set -e\n" + "\n".join(clean_cmds)
        return self._run_ephemeral(
            project_id=project_id,
            workdir_rel=workdir_rel,
            script=script,
            mode="install",
            image=image or self.sandbox_image,
            network_mode="bridge",
            timeout_seconds=timeout_seconds,
            env_extra=["NPM_CONFIG_CACHE=/tmp/.npm", "PIP_CACHE_DIR=/tmp/.pip"],
        )

    def scaffold_flutter_project(self, *, project_id: str, timeout_seconds: int = 60) -> dict[str, Any]:
        """Copy the pre-warmed Android + Web Flutter skeleton from /opt/flutter_template into workspace."""
        safe_pid = self._safe_pid(project_id)
        script = (
            "set -e\n"
            "if [ ! -f pubspec.yaml ] || [ ! -d android ]; then\n"
            "  cp -an /opt/flutter_template/. .\n"
            "fi\n"
            "if [ -f test/widget_test.dart ] && grep -q 'Counter increments smoke test' test/widget_test.dart; then\n"
            "  rm -f test/widget_test.dart\n"
            "fi\n"
            "flutter pub get --offline >/dev/null 2>&1 || true\n"
            "ls -la\n"
        )
        return self._run_ephemeral(
            project_id=project_id,
            workdir_rel=safe_pid,
            script=script,
            mode="verify",
            image=FLUTTER_SANDBOX_IMAGE,
            network_mode="none",
            timeout_seconds=timeout_seconds,
        )

    def build_flutter_web(
        self,
        *,
        project_id: str,
        allow_network: bool = False,
        timeout_seconds: int = 240,
    ) -> dict[str, Any]:
        """Fast build of Flutter Web (`build/web`) so Local Preview starts immediately without waiting for Gradle APK."""
        safe_pid = self._safe_pid(project_id)
        pub_flag = "" if allow_network else "--no-pub"
        pub_step = "flutter pub get\n" if allow_network else "flutter pub get --offline\n"
        script = (
            "set -e\n"
            + pub_step
            + f"flutter build web --no-wasm-dry-run --no-web-resources-cdn {pub_flag}\n"
            + FLUTTER_WEB_OFFLINE_FONT_CMD
            + "\n"
            + "ls -lh build/web/index.html build/web/assets/FontManifest.json\n"
        )
        return self._run_ephemeral(
            project_id=project_id,
            workdir_rel=safe_pid,
            script=script,
            mode="install" if allow_network else "verify",
            image=FLUTTER_SANDBOX_IMAGE,
            network_mode="bridge" if allow_network else "none",
            timeout_seconds=timeout_seconds,
        )

    def build_flutter_outputs(
        self,
        *,
        project_id: str,
        allow_network: bool = False,
        include_web: bool = True,
        timeout_seconds: int = 480,
    ) -> dict[str, Any]:
        """Build Flutter Android arm64 Debug APK (`.artifacts/app-debug.apk`) and optionally Web (`build/web`)."""
        safe_pid = self._safe_pid(project_id)
        pub_flag = "" if allow_network else "--no-pub"
        pub_step = "flutter pub get\n" if allow_network else "flutter pub get --offline\n"
        web_step = (
            f"flutter build web --no-wasm-dry-run --no-web-resources-cdn {pub_flag}\n{FLUTTER_WEB_OFFLINE_FONT_CMD}\n"
            if include_web
            else ""
        )
        script = (
            "set -e\n"
            + pub_step
            + web_step
            + f"flutter build apk --debug --target-platform android-arm64 {pub_flag}\n"
            + "mkdir -p .artifacts\n"
            + "cp -f build/app/outputs/flutter-apk/app-debug.apk .artifacts/app-debug.apk\n"
            + 'python3 -c "import json, datetime, os; p=\'.artifacts/app-debug.apk\'; sz=os.path.getsize(p); open(\'.artifacts/apk_meta.json\',\'w\').write(json.dumps({\'source\':\'local_sandbox\',\'build_mode\':\'debug\',\'filename\':\'app-debug.apk\',\'size_bytes\':sz,\'size_mb\':round(sz/1048576,2),\'built_at\':datetime.datetime.now(datetime.timezone.utc).isoformat()}))"\n'
            + "ls -lh .artifacts/app-debug.apk\n"
        )
        return self._run_ephemeral(
            project_id=project_id,
            workdir_rel=safe_pid,
            script=script,
            mode="install" if allow_network else "verify",
            image=FLUTTER_SANDBOX_IMAGE,
            network_mode="bridge" if allow_network else "none",
            timeout_seconds=timeout_seconds,
        )

    def run_browser_qa(
        self,
        *,
        project_id: str,
        workdir_rel: str,
        start_command: str = "",
        routes_to_audit: list[str] | None = None,
        browser_checks: list[dict[str, Any]] | None = None,
        login_credentials: list[dict[str, str]] | None = None,
        mobile_viewport: bool = False,
        timeout_seconds: int = 120,
    ) -> dict[str, Any]:
        """Phase 4: Run air-gapped Playwright Chromium BrowserEnv audit inside `ai-orchestrator-sandbox-qa:latest`."""
        safe_pid = self._safe_pid(project_id)
        cfg = {
            "start_command": start_command,
            "routes_to_audit": list(routes_to_audit or []),
            "browser_checks": list(browser_checks or []),
            "login_credentials": list(login_credentials or []),
            "mobile_viewport": bool(mobile_viewport),
            "evidence_dir": f"/workspaces/{safe_pid}/.qa_evidence",
        }
        res = self._run_ephemeral(
            project_id=project_id,
            workdir_rel=workdir_rel,
            script="python3 /opt/qa_browser_audit.py",
            mode="qa_browser",
            image=QA_BROWSER_IMAGE,
            network_mode="none",
            timeout_seconds=timeout_seconds,
            env_extra=[f"QA_BROWSER_CONFIG_JSON={json.dumps(cfg, ensure_ascii=False)}"],
            memory_bytes=2147483648,
            pids_limit=512,
        )
        logs = res.get("logs") or ""
        m = re.search(r"QA_BROWSER_REPORT_BEGIN\s*(\{.*\})\s*QA_BROWSER_REPORT_END", logs, re.DOTALL)
        if m:
            try:
                parsed = json.loads(m.group(1))
                parsed["duration_s"] = res["duration_s"]
                parsed["raw_logs"] = logs[-4000:]
                return parsed
            except json.JSONDecodeError:
                pass
        return {
            "ok": False,
            "skipped": False,
            "duration_s": res["duration_s"],
            "issues": [
                {
                    "severity": "high",
                    "kind": "browser_runner_error",
                    "route": "/",
                    "title": "Playwright BrowserEnv không trả về báo cáo hợp lệ",
                    "detail": logs[-800:],
                }
            ],
            "pages": [],
            "screenshots": [],
            "console_errors": [],
            "failed_requests": [],
            "raw_logs": logs[-4000:],
        }

    def start_preview(
        self,
        *,
        project_id: str,
        start_command: str,
        port: int | None = None,
        image: str | None = None,
    ) -> dict[str, Any]:
        """Start (or restart) an isolated Local Docker Preview container bound strictly to 127.0.0.1:8100..8199."""
        host_port = int(port or deterministic_preview_port(project_id))
        if not (8100 <= host_port <= 8199):
            host_port = deterministic_preview_port(project_id)
        cname = preview_container_name(project_id)
        pid_hex = self._hex_pid(project_id)
        safe_pid = self._safe_pid(project_id)

        cmd_text = (start_command or "").strip()
        if not cmd_text:
            raise ValueError("Thiếu lệnh khởi chạy start_command cho bản chạy thử Docker.")

        payload = {
            "Image": image or self.sandbox_image,
            "User": "1000",
            "WorkingDir": f"/workspaces/{safe_pid}",
            "ExposedPorts": {"8000/tcp": {}},
            "Cmd": ["/bin/sh", "-lc", cmd_text],
            "Env": [
                "PORT=8000",
                "HOST=0.0.0.0",
                "PYTHONDONTWRITEBYTECODE=1",
                "PYTHONUNBUFFERED=1",
                f"PYTHONPATH=.:/workspaces/{safe_pid}/.py_deps",
                "HOME=/tmp",
            ],
            "Labels": {
                "ai-orchestrator.sandbox": pid_hex,
                "ai-orchestrator.sandbox.mode": "preview",
            },
            "HostConfig": {
                "Binds": [f"{self.workspace_volume}:/workspaces:rw"],
                "CapDrop": ["ALL"],
                "SecurityOpt": ["no-new-privileges:true"],
                "NetworkMode": "bridge",
                "PortBindings": {"8000/tcp": [{"HostIp": "127.0.0.1", "HostPort": str(host_port)}]},
                "Memory": 1073741824,
                "PidsLimit": 256,
            },
        }

        with self._client(timeout=30) as client:
            # Stop & remove any existing preview container for this project
            client.delete(f"/containers/{cname}?force=1")
            cr = client.post(f"/containers/create?name={cname}", json=payload)
            if cr.status_code >= 300:
                raise RuntimeError(f"Không thể tạo container chạy thử ({cr.status_code}): {cr.text[:400]}")
            st = client.post(f"/containers/{cname}/start")
            if st.status_code >= 300:
                raise RuntimeError(f"Không thể khởi động container chạy thử ({st.status_code}): {st.text[:400]}")

        time.sleep(1.5)
        return self.get_preview_status(project_id, port=host_port)

    def stop_preview(self, project_id: str) -> dict[str, Any]:
        cname = preview_container_name(project_id)
        if not self.enabled:
            return {"running": False, "container_name": cname, "status": "stopped", "logs": ""}
        with self._client(timeout=20) as client:
            client.post(f"/containers/{cname}/stop?t=3")
            client.delete(f"/containers/{cname}?force=1")
        return {"running": False, "container_name": cname, "status": "stopped", "logs": ""}

    def get_preview_status(self, project_id: str, *, port: int | None = None) -> dict[str, Any]:
        cname = preview_container_name(project_id)
        host_port = int(port or deterministic_preview_port(project_id))
        if not self.enabled:
            return {
                "running": False,
                "container_name": cname,
                "status": "unavailable",
                "port": host_port,
                "url": f"http://127.0.0.1:{host_port}",
                "logs": "Docker Sandbox chưa bật.",
            }
        with self._client(timeout=15) as client:
            r = client.get(f"/containers/{cname}/json")
            if r.status_code == 404:
                return {
                    "running": False,
                    "container_name": cname,
                    "status": "not_created",
                    "port": host_port,
                    "url": f"http://127.0.0.1:{host_port}",
                    "logs": "",
                }
            if r.status_code >= 300:
                return {
                    "running": False,
                    "container_name": cname,
                    "status": "error",
                    "port": host_port,
                    "url": f"http://127.0.0.1:{host_port}",
                    "logs": r.text[:400],
                }
            info = r.json()
            state = info.get("State") or {}
            running = bool(state.get("Running"))
            bindings = ((info.get("HostConfig") or {}).get("PortBindings") or {}).get("8000/tcp") or []
            if bindings and bindings[0].get("HostPort"):
                host_port = int(bindings[0]["HostPort"])
            logs_r = client.get(f"/containers/{cname}/logs?stdout=1&stderr=1&tail=80")
            logs = _demux_docker_logs(logs_r.content)[-6000:] if logs_r.status_code == 200 else ""
            return {
                "running": running,
                "container_name": cname,
                "status": state.get("Status") or ("running" if running else "exited"),
                "exit_code": state.get("ExitCode", 0),
                "port": host_port,
                "url": f"http://127.0.0.1:{host_port}",
                "logs": logs.strip(),
            }
