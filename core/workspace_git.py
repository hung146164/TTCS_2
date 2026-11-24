"""Isolated per-project Git workspace, Task Worktree manager, Scope Guard, and ZIP exporter."""
from __future__ import annotations

import fnmatch
import io
import os
import re
import shutil
import subprocess
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

SKIP_DIRS = {".git", ".worktrees", "__pycache__", ".pytest_cache", "node_modules", ".venv", "venv"}
MAX_SNAPSHOT_FILE_BYTES = 16_000


def workspaces_root() -> Path:
    default_dir = Path(__file__).resolve().parent.parent / "data" / "workspaces"
    root = Path(os.environ.get("WORKSPACES_ROOT", str(default_dir)))
    root.mkdir(parents=True, exist_ok=True)
    return root


def _safe_segment(val: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", str(val or "").strip())
    if not cleaned or cleaned in (".", ".."):
        raise ValueError(f"Tên thư mục không hợp lệ: {val!r}")
    return cleaned


def _run_git(cwd: Path, args: list[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
    res = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        timeout=60,
        env={
            **os.environ,
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_AUTHOR_NAME": "AI Orchestrator",
            "GIT_AUTHOR_EMAIL": "orchestrator@local",
            "GIT_COMMITTER_NAME": "AI Orchestrator",
            "GIT_COMMITTER_EMAIL": "orchestrator@local",
        },
    )
    if check and res.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} thất bại: {(res.stderr or res.stdout).strip()[:600]}")
    return res


def normalize_rel_path(rel_path: str) -> str:
    raw = str(rel_path or "").replace("\\", "/").strip()
    while raw.startswith("./"):
        raw = raw[2:]
    if not raw or raw.startswith("/") or raw.startswith("~"):
        raise ValueError(f"Đường dẫn file không hợp lệ (cấm đường dẫn tuyệt đối): {rel_path!r}")
    parts = PurePosixPath(raw).parts
    if not parts or any(p in ("", ".", "..", ".git", ".worktrees") for p in parts):
        raise ValueError(f"Đường dẫn file vi phạm ranh giới sandbox: {rel_path!r}")
    return "/".join(parts)


def path_matches_scope(rel_path: str, allowed_files: list[str]) -> bool:
    """Scope Guard: checks whether a file path is permitted by a Task Contract's allowed_files."""
    norm = normalize_rel_path(rel_path)
    if not allowed_files:
        return True
    cleaned_rules = [str(r).replace("\\", "/").lstrip("./").strip() for r in allowed_files if str(r).strip()]
    if not cleaned_rules or "*" in cleaned_rules or "**" in cleaned_rules:
        return True

    # Always allow standard package/dependency/init metadata and unit test files alongside scoped code
    basename = PurePosixPath(norm).name
    if basename in ("requirements.txt", "package.json", "pyproject.toml", ".env.example", "README.md"):
        return True
    if norm.startswith("tests/") or "/tests/" in f"/{norm}" or basename.startswith("test_") or basename.endswith(".test.js"):
        return True

    for rule in cleaned_rules:
        if rule.endswith("/"):
            if norm.startswith(rule):
                return True
        if fnmatch.fnmatch(norm, rule):
            return True
        # Directory prefix match (e.g. rule="backend/app" or "backend/app/*")
        rule_base = rule.rstrip("*").rstrip("/")
        if rule_base and (norm == rule_base or norm.startswith(rule_base + "/")):
            return True
        # Allow __init__.py inside any parent directory of an allowed file
        if basename == "__init__.py":
            rule_parent = str(PurePosixPath(rule_base).parent)
            norm_parent = str(PurePosixPath(norm).parent)
            if norm_parent == "." or rule_parent == norm_parent or rule_parent.startswith(norm_parent + "/"):
                return True
    return False


class ProjectWorkspaceManager:
    """Manages isolated Git repository, per-task worktrees, diffs, and ZIP export."""

    def __init__(self, root: Path | None = None):
        self.root = root or workspaces_root()
        self.root.mkdir(parents=True, exist_ok=True)

    def project_dir(self, project_id: str) -> Path:
        return self.root / _safe_segment(project_id)

    def ensure_repo(self, project_id: str, project_name: str = "") -> Path:
        repo = self.project_dir(project_id)
        repo.mkdir(parents=True, exist_ok=True)
        if not (repo / ".git").exists():
            _run_git(repo, ["init", "-b", "main"])
            _run_git(repo, ["config", "user.name", "AI Orchestrator"])
            _run_git(repo, ["config", "user.email", "orchestrator@local"])
            (repo / ".gitignore").write_text(
                "__pycache__/\n*.pyc\n.pytest_cache/\n.worktrees/\nnode_modules/\n*.db-wal\n*.db-shm\n.venv/\n",
                encoding="utf-8",
            )
            (repo / "README.md").write_text(
                f"# {project_name or project_id}\n\nKhởi tạo bởi AI Orchestrator (Docker Isolated Workspace).\n",
                encoding="utf-8",
            )
            _run_git(repo, ["add", ".gitignore", "README.md"])
            _run_git(repo, ["commit", "-m", "chore: initialize isolated project workspace"])
        return repo

    def create_task_worktree(self, project_id: str, task_id: str, project_name: str = "") -> tuple[Path, str]:
        repo = self.ensure_repo(project_id, project_name=project_name)
        safe_tid = _safe_segment(task_id)
        wt_root = repo / ".worktrees"
        wt_root.mkdir(parents=True, exist_ok=True)
        wt_dir = wt_root / safe_tid
        branch = f"task/{safe_tid}"

        # Clean up any leftover worktree/branch from a previous retry
        _run_git(repo, ["worktree", "prune"], check=False)
        if wt_dir.exists():
            _run_git(repo, ["worktree", "remove", "--force", str(wt_dir)], check=False)
            shutil.rmtree(wt_dir, ignore_errors=True)
        _run_git(repo, ["branch", "-D", branch], check=False)

        _run_git(repo, ["worktree", "add", "-b", branch, str(wt_dir), "main"])
        rel_workdir = f"{_safe_segment(project_id)}/.worktrees/{safe_tid}"
        return wt_dir, rel_workdir

    def apply_changes(
        self,
        worktree_dir: Path,
        *,
        allowed_files: list[str],
        files_to_write: list[dict[str, Any]],
        files_to_delete: list[str] | None = None,
        enforce_scope: bool = True,
    ) -> dict[str, list[str]]:
        written: list[str] = []
        deleted: list[str] = []
        violations: list[str] = []

        for item in files_to_write:
            raw_path = item.get("path", "")
            norm = normalize_rel_path(raw_path)
            if enforce_scope and not path_matches_scope(norm, allowed_files):
                violations.append(norm)
                continue
            target = (worktree_dir / norm).resolve()
            if not str(target).startswith(str(worktree_dir.resolve())):
                raise ValueError(f"Path traversal blocked: {raw_path!r}")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(str(item.get("content", "")), encoding="utf-8")
            written.append(norm)

        for raw_path in files_to_delete or []:
            norm = normalize_rel_path(raw_path)
            if enforce_scope and not path_matches_scope(norm, allowed_files):
                violations.append(norm)
                continue
            target = (worktree_dir / norm).resolve()
            if target.exists() and target.is_file():
                target.unlink()
                deleted.append(norm)

        if violations:
            raise ValueError(
                f"Scope Guard chặn ghi file ngoài phạm vi allowed_files ({', '.join(allowed_files)}): {', '.join(violations)}"
            )
        return {"written": written, "deleted": deleted}

    def commit_and_merge_worktree(
        self,
        project_id: str,
        task_id: str,
        commit_message: str,
    ) -> dict[str, Any]:
        repo = self.project_dir(project_id)
        safe_tid = _safe_segment(task_id)
        wt_dir = repo / ".worktrees" / safe_tid
        branch = f"task/{safe_tid}"

        _run_git(wt_dir, ["add", "-A"])
        status = _run_git(wt_dir, ["status", "--porcelain"]).stdout.strip()
        changed_files = [line[3:].strip() for line in status.splitlines() if line.strip()]
        if status:
            _run_git(wt_dir, ["commit", "-m", commit_message])
        diff_text = _run_git(repo, ["diff", f"main..{branch}"], check=False).stdout[:24000]

        if status:
            _run_git(repo, ["checkout", "main"])
            merge = _run_git(repo, ["merge", "--no-ff", branch, "-m", f"merge({task_id}): {commit_message}"], check=False)
            if merge.returncode != 0:
                _run_git(repo, ["merge", "--abort"], check=False)
                # Prefer task branch files cleanly if main diverged on boilerplate
                _run_git(repo, ["merge", "-X", "theirs", "--no-ff", branch, "-m", f"merge({task_id}): {commit_message}"])

        commit_sha = _run_git(repo, ["rev-parse", "--short", "HEAD"]).stdout.strip()
        self.cleanup_worktree(project_id, task_id)
        return {
            "commit_sha": commit_sha,
            "changed_files": changed_files,
            "diff_text": diff_text,
            "file_tree": self.list_files(project_id),
        }

    def cleanup_worktree(self, project_id: str, task_id: str) -> None:
        repo = self.project_dir(project_id)
        safe_tid = _safe_segment(task_id)
        wt_dir = repo / ".worktrees" / safe_tid
        branch = f"task/{safe_tid}"
        if (repo / ".git").exists():
            _run_git(repo, ["worktree", "remove", "--force", str(wt_dir)], check=False)
            _run_git(repo, ["worktree", "prune"], check=False)
            _run_git(repo, ["branch", "-D", branch], check=False)
        shutil.rmtree(wt_dir, ignore_errors=True)

    def commit_direct(self, project_id: str, files_to_write: list[dict[str, Any]], commit_message: str) -> dict[str, Any]:
        """Used by Stage 5 Deploy to commit Dockerfile / compose.yaml / run scripts directly to main."""
        repo = self.ensure_repo(project_id)
        applied = self.apply_changes(repo, allowed_files=["*"], files_to_write=files_to_write, enforce_scope=False)
        _run_git(repo, ["add", "-A"])
        status = _run_git(repo, ["status", "--porcelain"]).stdout.strip()
        if status:
            _run_git(repo, ["commit", "-m", commit_message])
        commit_sha = _run_git(repo, ["rev-parse", "--short", "HEAD"]).stdout.strip()
        return {"commit_sha": commit_sha, "written": applied["written"], "file_tree": self.list_files(project_id)}

    def list_files(self, project_id: str) -> list[str]:
        repo = self.project_dir(project_id)
        if not repo.exists():
            return []
        files: list[str] = []
        for path in sorted(repo.rglob("*")):
            if path.is_dir():
                continue
            rel = path.relative_to(repo)
            if any(part in SKIP_DIRS for part in rel.parts):
                continue
            files.append(rel.as_posix())
        return files

    def read_file(self, project_id: str, rel_path: str) -> str:
        repo = self.project_dir(project_id)
        norm = normalize_rel_path(rel_path)
        target = (repo / norm).resolve()
        if not str(target).startswith(str(repo.resolve())) or not target.is_file():
            raise FileNotFoundError(f"Không tìm thấy file: {norm}")
        return target.read_text(encoding="utf-8", errors="replace")

    def get_repo_snapshot(self, project_id: str, *, max_total_chars: int = 26000) -> dict[str, Any]:
        files = self.list_files(project_id)
        repo = self.project_dir(project_id)
        contents: dict[str, str] = {}
        used = 0
        for rel in files:
            if rel.endswith((".png", ".jpg", ".jpeg", ".gif", ".ico", ".sqlite", ".db", ".lock")):
                continue
            p = repo / rel
            try:
                size = p.stat().st_size
                if size > MAX_SNAPSHOT_FILE_BYTES:
                    continue
                txt = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if used + len(txt) > max_total_chars:
                break
            contents[rel] = txt
            used += len(txt)
        return {"file_tree": files, "files": contents}

    def build_zip_bytes(self, project_id: str) -> bytes:
        repo = self.project_dir(project_id)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for rel in self.list_files(project_id):
                zf.write(repo / rel, arcname=rel)
        return buf.getvalue()
