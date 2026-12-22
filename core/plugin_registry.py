"""
Flow: Git HTTPS URL -> Clone + Pin Commit SHA + Auto-Detect Manifest/Guide -> Pre-Warm Cache -> Vendor into Project
Public: PluginRegistryStore, validate_plugin_repo_url
Depends: json, pathlib, re, shutil, subprocess, tempfile, urllib.parse
CalledBy: routers.plugins_routes, core.engine.stage_architect, core.engine.stage_coding, app
"""
from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

_SAFE_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,63}$")
_SAFE_BRANCH_RE = re.compile(r"^[A-Za-z0-9._/-]{1,80}$")

# Directories/files excluded when vendoring a plugin cleanly into a customer app workspace
_VENDOR_IGNORE = frozenset({
    ".git",
    ".github",
    ".dart_tool",
    ".idea",
    ".vscode",
    "build",
    "example",
    "test",
    "tests",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
})


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _slugify(raw: str) -> str:
    s = re.sub(r"[^a-z0-9_-]+", "_", (raw or "").strip().lower()).strip("_-")
    if len(s) < 2:
        s = "plugin"
    return s[:64]


def validate_plugin_repo_url(repo_url: str, branch: str = "") -> tuple[str, str]:
    """Validate an HTTPS Git plugin repository URL and optional branch name (blocks local paths / shell injection)."""
    url = (repo_url or "").strip()
    if not url:
        raise ValueError("Vui lòng nhập đường dẫn Git HTTPS (VD: https://github.com/owner/repo)")
    if any(ch in url for ch in (" ", "\n", "\r", "\t", ";", "|", "&", "$", "`")):
        raise ValueError("URL Git chứa ký tự không hợp lệ")
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValueError("Chỉ hỗ trợ URL Git giao thức `https://` để đảm bảo bảo mật")
    path_parts = [p for p in parsed.path.split("/") if p]
    if len(path_parts) < 2:
        raise ValueError("URL Git thiếu đường dẫn repository (VD: https://github.com/owner/repo)")
    clean_branch = (branch or "").strip()
    if clean_branch and not _SAFE_BRANCH_RE.match(clean_branch):
        raise ValueError("Tên nhánh Git không hợp lệ")
    return url, clean_branch


def _parse_pubspec_meta(pubspec_path: Path) -> dict[str, Any]:
    """Lightweight 0-dep parser for key fields in Flutter/Dart `pubspec.yaml`."""
    txt = pubspec_path.read_text(encoding="utf-8", errors="replace")
    name_m = re.search(r"^\s*name\s*:\s*([A-Za-z0-9_]+)\s*$", txt, re.M)
    desc_m = re.search(r"^\s*description\s*:\s*(.+)$", txt, re.M)
    ver_m = re.search(r"^\s*version\s*:\s*([^\s#]+)", txt, re.M)
    exec_names: list[str] = []
    in_exec = False
    for line in txt.splitlines():
        if re.match(r"^executables\s*:", line):
            in_exec = True
            continue
        if in_exec:
            if line and not line[0].isspace():
                break
            em = re.match(r"^\s+([A-Za-z0-9_]+)\s*:", line)
            if em:
                exec_names.append(em.group(1))
    pkg = name_m.group(1).strip() if name_m else ""
    setup_cmd = f"dart run {pkg}:{exec_names[0]} --app-dir ." if (pkg and exec_names) else ""
    return {
        "package_name": pkg,
        "description": (desc_m.group(1).strip().strip("'\"") if desc_m else "")[:300],
        "version": ver_m.group(1).strip() if ver_m else "1.0.0",
        "executables": exec_names,
        "setup_command": setup_cmd,
    }


def ensure_flutter_analysis_excludes_packages(project_dir: Path) -> bool:
    """
    Ensure Flutter's `analysis_options.yaml` excludes `packages/**` so vendored sub-packages
    (e.g. optional RevenueCat adapters inside `packages/flutter_monetization_kit`) never cause
    spurious `flutter analyze` failures on the main app workspace. Idempotent.
    """
    ao_path = project_dir / "analysis_options.yaml"
    if not ao_path.is_file():
        return False
    raw = ao_path.read_text(encoding="utf-8", errors="ignore")
    if re.search(r"^\s*-\s*['\"]?packages/\*\*['\"]?\s*$", raw, flags=re.MULTILINE):
        return False
    lines = raw.splitlines()
    inserted = False
    for idx, line in enumerate(lines):
        if re.match(r"^\s*exclude\s*:\s*$", line):
            indent = " " * (len(line) - len(line.lstrip()) + 2)
            insert_at = idx + 1
            while insert_at < len(lines) and re.match(r"^\s*-\s+", lines[insert_at]):
                indent = " " * (len(lines[insert_at]) - len(lines[insert_at].lstrip()))
                insert_at += 1
            lines.insert(insert_at, f"{indent}- packages/**")
            inserted = True
            break
    if not inserted:
        for idx, line in enumerate(lines):
            if re.match(r"^analyzer\s*:\s*$", line):
                lines.insert(idx + 1, "  exclude:")
                lines.insert(idx + 2, "    - packages/**")
                inserted = True
                break
    if not inserted:
        if lines and lines[-1].strip():
            lines.append("")
        lines.extend(["analyzer:", "  exclude:", "    - packages/**"])
    ao_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return True


def detect_plugin_metadata(repo_dir: Path, *, repo_url: str) -> dict[str, Any]:
    """
    Inspect a cloned plugin repository and extract structured metadata:
    1) Explicit `orchestrator_plugin.json` manifest (highest priority)
    2) Auto-detect from `pubspec.yaml` (Flutter), `package.json` (Node), or `pyproject.toml` (Python)
    3) Read integration guide (`AGENTS_INTEGRATION_GUIDE.md` > `PROJECT_MAP.md` > `README.md`)
    """
    repo_tail = urlparse(repo_url).path.rstrip("/").rsplit("/", 1)[-1]
    if repo_tail.endswith(".git"):
        repo_tail = repo_tail[:-4]

    manifest: dict[str, Any] = {}
    manifest_file = repo_dir / "orchestrator_plugin.json"
    if manifest_file.is_file():
        try:
            manifest = json.loads(manifest_file.read_text(encoding="utf-8", errors="replace"))
        except Exception:
            manifest = {}

    stack = str(manifest.get("stack") or "").strip()
    package_name = str(manifest.get("package_name") or "").strip()
    description = str(manifest.get("description") or "").strip()
    version = str(manifest.get("version") or "").strip()
    setup_command = str(manifest.get("setup_command") or "").strip()
    vendor_subdir = str(manifest.get("vendor_subdir") or "").strip()

    if (repo_dir / "pubspec.yaml").is_file():
        ps = _parse_pubspec_meta(repo_dir / "pubspec.yaml")
        stack = stack or "flutter-mobile"
        package_name = package_name or ps["package_name"] or _slugify(repo_tail)
        description = description or ps["description"]
        version = version or ps["version"]
        setup_command = setup_command or ps["setup_command"]
        vendor_subdir = vendor_subdir or f"packages/{package_name}"
    elif (repo_dir / "package.json").is_file():
        try:
            pj = json.loads((repo_dir / "package.json").read_text(encoding="utf-8", errors="replace"))
        except Exception:
            pj = {}
        stack = stack or "node-react-vite"
        package_name = package_name or _slugify(str(pj.get("name") or repo_tail))
        description = description or str(pj.get("description") or "")[:300]
        version = version or str(pj.get("version") or "1.0.0")
        vendor_subdir = vendor_subdir or f"packages/{package_name}"
    elif (repo_dir / "pyproject.toml").is_file() or any(repo_dir.glob("*.py")):
        stack = stack or "python-fastapi"
        package_name = package_name or _slugify(repo_tail)
        version = version or "1.0.0"
        vendor_subdir = vendor_subdir or f"vendor_plugins/{package_name}"
    else:
        stack = stack or "general"
        package_name = package_name or _slugify(repo_tail)
        version = version or "1.0.0"
        vendor_subdir = vendor_subdir or f"packages/{package_name}"

    slug = _slugify(str(manifest.get("id") or package_name or repo_tail))
    name = str(manifest.get("name") or package_name or repo_tail).strip()

    guide_file_used = ""
    guide_text = ""
    guide_candidates = [
        str(manifest.get("guide_file") or "").strip(),
        "AGENTS_INTEGRATION_GUIDE.md",
        "PROJECT_MAP.md",
        "README.md",
    ]
    for cand in guide_candidates:
        if not cand:
            continue
        p = repo_dir / cand
        if p.is_file():
            guide_file_used = cand
            guide_text = p.read_text(encoding="utf-8", errors="replace")[:4500].strip()
            break

    return {
        "id": slug,
        "name": name,
        "package_name": package_name or slug,
        "stack": stack,
        "version": version or "1.0.0",
        "description": description or f"Capability plugin cài từ {repo_url}",
        "setup_command": setup_command,
        "vendor_subdir": vendor_subdir,
        "guide_file": guide_file_used,
        "guide_markdown": guide_text,
    }


class PluginRegistryStore:
    """Manages company-wide capability plugins cloned from Git HTTPS URLs, pinned to commit SHAs."""

    def __init__(self, root_dir: Path):
        self.root = Path(root_dir)
        self.repos_dir = self.root / "repos"
        self.index_path = self.root / "registry.json"
        self.repos_dir.mkdir(parents=True, exist_ok=True)

    def _load_index(self) -> dict[str, dict[str, Any]]:
        if not self.index_path.is_file():
            return {}
        try:
            raw = json.loads(self.index_path.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {}
        except Exception:
            return {}

    def _save_index(self, data: dict[str, dict[str, Any]]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.index_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.index_path)

    def list_plugins(self) -> list[dict[str, Any]]:
        idx = self._load_index()
        items = list(idx.values())
        items.sort(key=lambda x: str(x.get("id") or ""))
        return items

    def get_plugin(self, plugin_id: str) -> dict[str, Any] | None:
        slug = _slugify(plugin_id)
        return self._load_index().get(slug)

    def plugin_repo_dir(self, plugin_id: str) -> Path:
        slug = _slugify(plugin_id)
        if not _SAFE_SLUG_RE.match(slug):
            raise ValueError(f"Mã plugin không hợp lệ: {plugin_id}")
        return self.repos_dir / slug

    def install_from_git(
        self,
        repo_url: str,
        *,
        branch: str = "",
        github_token: str = "",
        prewarm_fn: Callable[[Path, dict[str, Any]], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Clone an HTTPS Git plugin repo (public or private GitHub via ephemeral header), pin commit SHA, and pre-warm cache."""
        clean_url, clean_branch = validate_plugin_repo_url(repo_url, branch)
        parsed_host = urlparse(clean_url).netloc.lower()
        tok = (github_token or "").strip()
        git_env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
        with tempfile.TemporaryDirectory(prefix="agy-plugin-") as tmp_str:
            stage_dir = Path(tmp_str) / "repo"
            cmd = ["git"]
            if tok and parsed_host == "github.com":
                basic = base64.b64encode(f"x-access-token:{tok}".encode("utf-8")).decode("ascii")
                cmd.extend(["-c", f"http.https://github.com/.extraheader=AUTHORIZATION: basic {basic}"])
            cmd.extend(["clone", "--depth", "1"])
            if clean_branch:
                cmd.extend(["--branch", clean_branch])
            cmd.extend([clean_url, str(stage_dir)])
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120, check=False, env=git_env)
            if proc.returncode != 0:
                detail = (proc.stderr or proc.stdout or "git clone failed").strip()[:400]
                if tok:
                    detail = detail.replace(tok, "***")
                raise RuntimeError(f"Không thể clone plugin từ `{clean_url}`: {detail}")

            sha_proc = subprocess.run(
                ["git", "-C", str(stage_dir), "rev-parse", "HEAD"],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            commit_sha = (sha_proc.stdout or "").strip() or "unknown"
            br_proc = subprocess.run(
                ["git", "-C", str(stage_dir), "rev-parse", "--abbrev-ref", "HEAD"],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            resolved_branch = clean_branch or (br_proc.stdout or "").strip() or "main"

            meta = detect_plugin_metadata(stage_dir, repo_url=clean_url)
            slug = meta["id"]
            dest_dir = self.plugin_repo_dir(slug)
            if dest_dir.exists():
                shutil.rmtree(dest_dir, ignore_errors=True)
            shutil.copytree(stage_dir, dest_dir)

        prewarm_result: dict[str, Any] = {"status": "skipped", "detail": ""}
        if callable(prewarm_fn):
            try:
                prewarm_result = prewarm_fn(dest_dir, meta) or {"status": "ok", "detail": ""}
            except Exception as exc:
                prewarm_result = {"status": "warn", "detail": str(exc)[:300]}

        now = _utc_iso()
        idx = self._load_index()
        prev = idx.get(slug) or {}
        record = {
            **meta,
            "repo_url": clean_url,
            "branch": resolved_branch,
            "commit_sha": commit_sha,
            "commit_short": commit_sha[:8],
            "prewarm": prewarm_result,
            "installed_at": prev.get("installed_at") or now,
            "updated_at": now,
        }
        idx[slug] = record
        self._save_index(idx)
        return record

    def update_plugin(
        self,
        plugin_id: str,
        *,
        github_token: str = "",
        prewarm_fn: Callable[[Path, dict[str, Any]], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        existing = self.get_plugin(plugin_id)
        if not existing:
            raise KeyError(f"Plugin `{plugin_id}` chưa được cài đặt")
        return self.install_from_git(
            existing["repo_url"],
            branch=str(existing.get("branch") or ""),
            github_token=github_token,
            prewarm_fn=prewarm_fn,
        )

    def remove_plugin(self, plugin_id: str) -> bool:
        slug = _slugify(plugin_id)
        idx = self._load_index()
        if slug not in idx:
            return False
        del idx[slug]
        self._save_index(idx)
        repo_dir = self.plugin_repo_dir(slug)
        if repo_dir.exists():
            shutil.rmtree(repo_dir, ignore_errors=True)
        return True

    def vendor_plugins_into_project(self, project_dir: Path, plugin_ids: list[str]) -> list[dict[str, Any]]:
        """
        Cleanly vendor each enabled plugin (pinned at installed commit SHA) into `<project_dir>/<vendor_subdir>`
        so `--network none` Docker Sandbox, GitHub Actions CI APK, and downloaded `.zip` all work self-contained!
        """
        vendored: list[dict[str, Any]] = []
        for raw_id in plugin_ids or []:
            meta = self.get_plugin(str(raw_id))
            if not meta:
                continue
            src_dir = self.plugin_repo_dir(meta["id"])
            if not src_dir.is_dir():
                continue
            rel_sub = str(meta.get("vendor_subdir") or f"packages/{meta['id']}").strip("/")
            dst_dir = project_dir / rel_sub
            if dst_dir.exists():
                shutil.rmtree(dst_dir, ignore_errors=True)
            dst_dir.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(
                src_dir,
                dst_dir,
                ignore=lambda _d, names: [n for n in names if n in _VENDOR_IGNORE],
            )
            vendored.append(
                {
                    "id": meta["id"],
                    "package_name": meta.get("package_name", meta["id"]),
                    "vendor_subdir": rel_sub,
                    "commit_short": meta.get("commit_short", ""),
                    "setup_command": meta.get("setup_command", ""),
                }
            )
        if vendored:
            ensure_flutter_analysis_excludes_packages(project_dir)
        return vendored

    def format_plugins_prompt_block(self, plugin_ids: list[str]) -> str:
        """Build a compact integration instruction block injected into Architect & Coding for enabled plugins."""
        blocks: list[str] = []
        for raw_id in plugin_ids or []:
            meta = self.get_plugin(str(raw_id))
            if not meta:
                continue
            vendor_sub = str(meta.get("vendor_subdir") or f"packages/{meta['id']}").strip("/")
            pkg_name = str(meta.get("package_name") or meta["id"])
            setup_cmd = str(meta.get("setup_command") or "").strip()
            guide = str(meta.get("guide_markdown") or "").strip()[:2600]
            lines = [
                f"### Plugin ĐÃ VENDOR SẴN: `{pkg_name}` (SHA `{meta.get('commit_short', '')}` · stack `{meta.get('stack', '')}`)",
                f"- **Đường dẫn trong dự án (100% offline + GitHub CI safe):** `{vendor_sub}`",
                f"- **Khai báo trong `pubspec.yaml` (BẮT BUỘC dùng `path: {vendor_sub}`, TUYỆT ĐỐI KHÔNG dùng `../` hay `git:`):**",
                f"  ```yaml\n  dependencies:\n    {pkg_name}:\n      path: {vendor_sub}\n  ```",
            ]
            if setup_cmd:
                lines.append(f"- **Lệnh CLI patch native (idempotent, chạy trong Sandbox):** `{setup_cmd}`")
            if guide:
                lines.append(f"- **Hướng dẫn tích hợp chuẩn từ repo plugin (`{meta.get('guide_file') or 'guide'}`):**\n{guide}")
            blocks.append("\n".join(lines))
        return "\n\n".join(blocks)
