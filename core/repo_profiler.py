"""
Domain: Brownfield Existing Repo Importer & 0-Token Deterministic Repo Profiler.
Public: validate_git_repo_url, import_git_repository, profile_repository, format_profile_markdown
Depends: ipaddress, json, os, pathlib, re, shutil, subprocess, urllib.parse
CalledBy: routers.projects_routes
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
import shutil
import subprocess
import urllib.parse
from collections import Counter
from pathlib import Path
from typing import Any

_SKIP_DIRS = {
    ".git",
    ".worktrees",
    ".artifacts",
    ".qa_evidence",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    "build",
    "dist",
    ".dart_tool",
    ".gradle",
    "target",
    ".next",
    ".nuxt",
    "coverage",
}

_EXT_LANG_MAP = {
    ".py": "Python",
    ".ts": "TypeScript",
    ".tsx": "TypeScript (React)",
    ".js": "JavaScript",
    ".jsx": "JavaScript (React)",
    ".dart": "Dart (Flutter)",
    ".kt": "Kotlin",
    ".java": "Java",
    ".go": "Go",
    ".rs": "Rust",
    ".html": "HTML",
    ".css": "CSS",
    ".scss": "SCSS",
    ".sql": "SQL",
    ".sh": "Shell",
}

_FORBIDDEN_HOSTS = {"localhost", "127.0.0.1", "0.0.0.0", "::1", "169.254.169.254", "metadata.google.internal"}


def validate_git_repo_url(url: str) -> str:
    """Validate an HTTPS Git repository URL and reject local/SSRF/non-HTTP schemes."""
    raw = (url or "").strip()
    if not raw:
        raise ValueError("URL Git repository không được để trống")
    if any(ch in raw for ch in ("\n", "\r", "\t", " ", ";", "|", "`", "$")):
        raise ValueError("URL Git chứa ký tự không hợp lệ")
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme.lower() != "https":
        raise ValueError("Chỉ hỗ trợ URL Git giao thức `https://` (VD: https://github.com/owner/repo)")
    host = (parsed.hostname or "").strip().lower()
    if not host or host in _FORBIDDEN_HOSTS or host.endswith(".local") or host.endswith(".internal"):
        raise ValueError(f"Host Git `{host}` không được phép (chặn SSRF/nội bộ)")
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            raise ValueError(f"Địa chỉ IP nội bộ `{host}` không được phép")
    except ValueError as exc:
        if "không được phép" in str(exc):
            raise
    if not parsed.path or parsed.path.strip("/") == "":
        raise ValueError("URL Git thiếu đường dẫn repository (VD: /owner/repo)")
    return raw


def import_git_repository(
    workspace_dir: Path,
    *,
    repo_url: str,
    branch: str = "",
    timeout_seconds: int = 90,
) -> dict[str, Any]:
    """Shallow-clone a customer HTTPS Git repository into an isolated project workspace normalized to branch `main`."""
    clean_url = validate_git_repo_url(repo_url)
    clean_branch = (branch or "").strip()
    if clean_branch and not re.fullmatch(r"[A-Za-z0-9._/\-]{1,120}", clean_branch):
        raise ValueError("Tên nhánh Git không hợp lệ")

    parent = workspace_dir.parent
    parent.mkdir(parents=True, exist_ok=True)
    tmp_clone = parent / f".import_tmp_{workspace_dir.name}"
    if tmp_clone.exists():
        shutil.rmtree(tmp_clone, ignore_errors=True)

    env = {
        **os.environ,
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_AUTHOR_NAME": "AI Orchestrator",
        "GIT_AUTHOR_EMAIL": "orchestrator@local",
        "GIT_COMMITTER_NAME": "AI Orchestrator",
        "GIT_COMMITTER_EMAIL": "orchestrator@local",
    }
    cmd = ["git", "clone", "--depth", "1"]
    if clean_branch:
        cmd.extend(["--branch", clean_branch])
    cmd.extend([clean_url, str(tmp_clone)])

    try:
        res = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=timeout_seconds)
        if res.returncode != 0:
            err = (res.stderr or res.stdout or "").strip()[-500:]
            raise RuntimeError(f"Không clone được repository (exit {res.returncode}): {err}")

        # Replace existing empty/scaffold workspace cleanly
        if workspace_dir.exists():
            shutil.rmtree(workspace_dir, ignore_errors=True)
        shutil.move(str(tmp_clone), str(workspace_dir))

        # Normalize local branch name to `main` so all Worktree/Checkpoint/PreMerge flows work identically
        subprocess.run(["git", "-C", str(workspace_dir), "config", "user.name", "AI Orchestrator"], env=env, check=False)
        subprocess.run(["git", "-C", str(workspace_dir), "config", "user.email", "orchestrator@local"], env=env, check=False)
        cur_br = subprocess.run(
            ["git", "-C", str(workspace_dir), "rev-parse", "--abbrev-ref", "HEAD"],
            env=env, capture_output=True, text=True, check=False,
        ).stdout.strip()
        if cur_br and cur_br != "main":
            subprocess.run(["git", "-C", str(workspace_dir), "branch", "-M", "main"], env=env, check=False)
        head_sha = subprocess.run(
            ["git", "-C", str(workspace_dir), "rev-parse", "--short", "HEAD"],
            env=env, capture_output=True, text=True, check=False,
        ).stdout.strip()
        return {
            "repo_url": clean_url,
            "imported_branch": clean_branch or cur_br or "main",
            "head_sha": head_sha,
        }
    finally:
        if tmp_clone.exists():
            shutil.rmtree(tmp_clone, ignore_errors=True)


def profile_repository(repo_dir: Path) -> dict[str, Any]:
    """0-token deterministic Repo Profiler: detects stack, frameworks, entrypoints, test suites & verify commands."""
    if not repo_dir.exists():
        return {
            "mode": "greenfield",
            "file_count": 0,
            "detected_stack": "python-fastapi",
            "languages": {},
            "frameworks": [],
            "entry_points": [],
            "test_dirs": [],
            "suggested_verify_command": "pytest -q",
            "top_entries": [],
            "readme_excerpt": "",
        }

    rel_files: list[str] = []
    lang_counts: Counter[str] = Counter()
    top_entries: set[str] = set()
    test_dirs: set[str] = set()

    for root, dirs, files in os.walk(repo_dir):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS)
        rel_root = Path(root).relative_to(repo_dir)
        if str(rel_root) == ".":
            for d in dirs[:25]:
                top_entries.add(f"{d}/")
        for fname in sorted(files):
            rel = str((rel_root / fname) if str(rel_root) != "." else Path(fname)).replace("\\", "/")
            if str(rel_root) == ".":
                top_entries.add(fname)
            rel_files.append(rel)
            ext = Path(fname).suffix.lower()
            if ext in _EXT_LANG_MAP:
                lang_counts[_EXT_LANG_MAP[ext]] += 1
            low = rel.lower()
            if low.startswith(("tests/", "test/", "__tests__/", "spec/")):
                test_dirs.add(rel.split("/", 1)[0])
            if len(rel_files) >= 600:
                break
        if len(rel_files) >= 600:
            break

    file_set = set(rel_files)
    frameworks: list[str] = []
    entry_points: list[str] = []

    has_flutter = "pubspec.yaml" in file_set and any(f.startswith("lib/") for f in rel_files)
    has_python = any(f in file_set for f in ("pyproject.toml", "requirements.txt", "setup.py")) or lang_counts.get("Python", 0) > 0
    has_node = "package.json" in file_set

    if has_flutter:
        frameworks.append("Flutter 3")
        pub_txt = (repo_dir / "pubspec.yaml").read_text(encoding="utf-8", errors="replace").lower()
        for pkg, label in [
            ("sherpa_onnx", "Sherpa-ONNX (On-Device ASR)"),
            ("riverpod", "Riverpod"),
            ("provider", "Provider"),
            ("flutter_bloc", "BLoC"),
            ("dio", "Dio HTTP"),
            ("sqflite", "SQLite (sqflite)"),
        ]:
            if pkg in pub_txt:
                frameworks.append(label)
        if "lib/main.dart" in file_set:
            entry_points.append("lib/main.dart")

    if has_python:
        py_meta = ""
        for mf in ("requirements.txt", "pyproject.toml"):
            mp = repo_dir / mf
            if mp.is_file():
                py_meta += "\n" + mp.read_text(encoding="utf-8", errors="replace").lower()
        for pkg, label in [
            ("fastapi", "FastAPI"),
            ("django", "Django"),
            ("flask", "Flask"),
            ("sqlalchemy", "SQLAlchemy"),
            ("pydantic", "Pydantic"),
            ("pytest", "Pytest"),
            ("celery", "Celery"),
        ]:
            if pkg in py_meta:
                frameworks.append(label)
        for ep in ("app/main.py", "backend/main.py", "main.py", "manage.py", "src/main.py", "app.py"):
            if ep in file_set:
                entry_points.append(ep)

    npm_scripts: dict[str, Any] = {}
    if has_node:
        try:
            pkg_json = json.loads((repo_dir / "package.json").read_text(encoding="utf-8", errors="replace"))
            deps = {**(pkg_json.get("dependencies") or {}), **(pkg_json.get("devDependencies") or {})}
            npm_scripts = pkg_json.get("scripts") or {}
            for pkg, label in [
                ("react", "React"),
                ("vite", "Vite"),
                ("next", "Next.js"),
                ("vue", "Vue"),
                ("express", "Express"),
                ("tailwindcss", "Tailwind CSS"),
                ("prisma", "Prisma"),
                ("vitest", "Vitest"),
                ("jest", "Jest"),
            ]:
                if pkg in deps:
                    frameworks.append(label)
        except Exception:
            pass
        for ep in ("src/main.tsx", "src/main.jsx", "src/index.tsx", "src/index.js", "index.js", "server.js"):
            if ep in file_set:
                entry_points.append(ep)

    if has_flutter:
        detected_stack = "flutter-mobile"
        verify_cmd = "flutter analyze --no-pub --no-fatal-infos && flutter test --no-pub"
    elif has_python and has_node:
        detected_stack = "fullstack-py-node"
        verify_cmd = "pytest -q"
    elif has_node:
        detected_stack = "node-react-vite"
        if "test" in npm_scripts:
            verify_cmd = "npm test -- --watchAll=false" if "react-scripts" in json.dumps(npm_scripts) else "npm test"
        elif "build" in npm_scripts:
            verify_cmd = "npm run build"
        else:
            verify_cmd = "node --check index.js"
    else:
        detected_stack = "python-fastapi"
        verify_cmd = "pytest -q"

    readme_excerpt = ""
    for rf in ("README.md", "readme.md", "README.txt"):
        rp = repo_dir / rf
        if rp.is_file():
            readme_excerpt = rp.read_text(encoding="utf-8", errors="replace").strip()[:1200]
            break

    return {
        "mode": "brownfield" if len(rel_files) >= 3 else "greenfield",
        "file_count": len(rel_files),
        "detected_stack": detected_stack,
        "languages": dict(lang_counts.most_common(8)),
        "frameworks": list(dict.fromkeys(frameworks)),
        "entry_points": entry_points[:8],
        "test_dirs": sorted(test_dirs),
        "suggested_verify_command": verify_cmd,
        "top_entries": sorted(top_entries)[:30],
        "readme_excerpt": readme_excerpt,
    }


def format_profile_markdown(profile: dict[str, Any], *, repo_url: str = "", head_sha: str = "") -> str:
    """Format a Repo Profile as a crisp Evidence Markdown card for PM/BA/Architect/Coding."""
    langs = ", ".join(f"{k} ({v})" for k, v in (profile.get("languages") or {}).items()) or "Chưa xác định"
    fws = ", ".join(profile.get("frameworks") or []) or "Chưa xác định"
    eps = ", ".join(f"`{e}`" for e in (profile.get("entry_points") or [])) or "Chưa phát hiện"
    tests = ", ".join(f"`{t}/`" for t in (profile.get("test_dirs") or [])) or "Chưa có thư mục test"
    top = ", ".join(f"`{t}`" for t in (profile.get("top_entries") or [])[:20])
    lines = [
        f"## Hồ sơ Repository Hiện Có (Brownfield Auto-Profiler · 0-Token)",
        f"- **Chế độ dự án**: `{(profile.get('mode') or 'brownfield').upper()}` ({profile.get('file_count', 0)} tệp nguồn)",
    ]
    if repo_url:
        lines.append(f"- **Nguồn Git**: {repo_url}" + (f" (commit `{head_sha}`)" if head_sha else ""))
    lines.extend([
        f"- **Stack tự nhận diện**: `{profile.get('detected_stack')}`",
        f"- **Ngôn ngữ**: {langs}",
        f"- **Frameworks / Thư viện**: {fws}",
        f"- **Entrypoints**: {eps}",
        f"- **Thư mục kiểm thử**: {tests}",
        f"- **Lệnh verify đề xuất**: `{profile.get('suggested_verify_command')}`",
        f"- **Cấu trúc gốc**: {top}",
    ])
    if profile.get("readme_excerpt"):
        lines.extend(["", "### Trích đoạn README hiện có", profile["readme_excerpt"][:900]])
    return "\n".join(lines)
