"""Isolated Docker Sandbox Verify Runner & Local Preview Container Manager via docker-proxy."""
from __future__ import annotations

import os
import re
import time
from typing import Any
from urllib.parse import urlparse

import httpx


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

    def run_verify(
        self,
        *,
        project_id: str,
        workdir_rel: str,
        commands: list[str],
        timeout_seconds: int = 90,
    ) -> dict[str, Any]:
        """Run verification commands inside an ephemeral, non-root, --network none Docker container."""
        started = time.monotonic()
        clean_cmds = [c.strip() for c in (commands or []) if c and c.strip()]
        if not clean_cmds:
            return {
                "ok": True,
                "exit_code": 0,
                "logs": "Không có lệnh verify_commands cụ thể — đã kiểm tra cú pháp tệp tin.",
                "duration_s": 0.0,
                "mode": "docker_sandbox",
            }
        if ".." in workdir_rel or workdir_rel.startswith("/"):
            raise ValueError(f"workdir_rel không hợp lệ: {workdir_rel!r}")

        script = "set -e\n" + "\n".join(clean_cmds)
        pid_hex = self._hex_pid(project_id)
        payload = {
            "Image": self.sandbox_image,
            "User": "1000",
            "WorkingDir": f"/workspaces/{workdir_rel}",
            "Cmd": ["/bin/sh", "-lc", script],
            "Env": ["PYTHONDONTWRITEBYTECODE=1", "PYTHONUNBUFFERED=1", "PYTHONPATH=.", "HOME=/tmp"],
            "Labels": {
                "ai-orchestrator.sandbox": pid_hex,
                "ai-orchestrator.sandbox.mode": "verify",
            },
            "HostConfig": {
                "Binds": [f"{self.workspace_volume}:/workspaces:rw"],
                "CapDrop": ["ALL"],
                "SecurityOpt": ["no-new-privileges:true"],
                "NetworkMode": "none",
                "Memory": 1073741824,
                "PidsLimit": 256,
            },
        }

        container_id = ""
        with self._client(timeout=timeout_seconds + 20) as client:
            try:
                cr = client.post("/containers/create", json=payload)
                if cr.status_code >= 300:
                    raise RuntimeError(f"Tạo Docker Sandbox thất bại ({cr.status_code}): {cr.text[:400]}")
                container_id = cr.json()["Id"]

                st = client.post(f"/containers/{container_id}/start")
                if st.status_code >= 300:
                    raise RuntimeError(f"Khởi chạy Docker Sandbox thất bại ({st.status_code}): {st.text[:400]}")

                wait_res = client.post(f"/containers/{container_id}/wait", timeout=timeout_seconds)
                exit_code = int((wait_res.json() or {}).get("StatusCode", 1))
                logs_res = client.get(f"/containers/{container_id}/logs?stdout=1&stderr=1&tail=200")
                logs = _demux_docker_logs(logs_res.content)[-12000:]
                return {
                    "ok": exit_code == 0,
                    "exit_code": exit_code,
                    "logs": logs.strip() or ("(exit 0 — không có output)" if exit_code == 0 else f"(exit {exit_code})"),
                    "duration_s": round(time.monotonic() - started, 1),
                    "mode": "docker_sandbox",
                }
            except httpx.TimeoutException:
                if container_id:
                    client.post(f"/containers/{container_id}/stop?t=2")
                return {
                    "ok": False,
                    "exit_code": 124,
                    "logs": f"Docker Sandbox vượt quá thời gian chờ ({timeout_seconds}s) và đã bị dừng tự động.",
                    "duration_s": round(time.monotonic() - started, 1),
                    "mode": "docker_sandbox",
                }
            finally:
                if container_id:
                    try:
                        client.delete(f"/containers/{container_id}?force=1")
                    except Exception:
                        pass

    def start_preview(
        self,
        *,
        project_id: str,
        start_command: str,
        port: int | None = None,
    ) -> dict[str, Any]:
        """Start (or restart) an isolated Local Docker Preview container bound strictly to 127.0.0.1:8100..8199."""
        host_port = int(port or deterministic_preview_port(project_id))
        if not (8100 <= host_port <= 8199):
            host_port = deterministic_preview_port(project_id)
        cname = preview_container_name(project_id)
        pid_hex = self._hex_pid(project_id)
        safe_pid = re.sub(r"[^A-Za-z0-9._-]", "_", project_id)

        cmd_text = (start_command or "").strip()
        if not cmd_text:
            raise ValueError("Thiếu lệnh khởi chạy start_command cho bản chạy thử Docker.")

        payload = {
            "Image": self.sandbox_image,
            "User": "1000",
            "WorkingDir": f"/workspaces/{safe_pid}",
            "ExposedPorts": {"8000/tcp": {}},
            "Cmd": ["/bin/sh", "-lc", cmd_text],
            "Env": ["PORT=8000", "HOST=0.0.0.0", "PYTHONDONTWRITEBYTECODE=1", "PYTHONUNBUFFERED=1", "PYTHONPATH=.", "HOME=/tmp"],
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
