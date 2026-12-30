"""Isolated per-project Git workspace, Task Worktree manager, Scope Guard, and ZIP exporter."""
from __future__ import annotations

import difflib
import fnmatch
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import zipfile
from collections import deque
from pathlib import Path, PurePosixPath
from typing import Any

BINARY_PREVIEW_EXTS = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".bmp",
    ".pdf", ".zip", ".tar", ".gz", ".7z", ".apk", ".aab",
    ".sqlite", ".sqlite3", ".db", ".wal", ".shm",
    ".woff", ".woff2", ".ttf", ".otf", ".eot",
    ".pyc", ".pyo", ".so", ".dll", ".dylib", ".exe", ".bin", ".class", ".jar",
}
MAX_PREVIEW_BYTES = 160_000

SKIP_DIRS = {
    ".git", ".worktrees", "__pycache__", ".pytest_cache", "node_modules", ".venv", "venv",
    ".py_deps", ".qa_evidence", "tests_qa_adversarial", ".artifacts", "build", ".dart_tool", ".gradle",
}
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
                "__pycache__/\n*.pyc\n.pytest_cache/\n.worktrees/\nnode_modules/\n*.db-wal\n*.db-shm\n.venv/\n.py_deps/\n.qa_evidence/\ntests_qa_adversarial/\n.artifacts/\nbuild/\n.dart_tool/\n.gradle/\n",
                encoding="utf-8",
            )
            (repo / "README.md").write_text(
                f"# {project_name or project_id}\n\nKhởi tạo bởi AI Orchestrator (Docker Isolated Workspace).\n",
                encoding="utf-8",
            )
            _run_git(repo, ["add", ".gitignore", "README.md"])
            _run_git(repo, ["commit", "-m", "chore: initialize isolated project workspace"])
        return repo

    @staticmethod
    def _worktree_key(task_id: str, execution_id: str = "") -> str:
        safe_tid = _safe_segment(task_id)
        if execution_id:
            exec_short = _safe_segment(execution_id)[:12]
            return f"{safe_tid}__{exec_short}"
        return safe_tid

    def has_task_checkpoint(self, project_id: str, task_id: str) -> bool:
        repo = self.project_dir(project_id)
        if not (repo / ".git").exists():
            return False
        cp_branch = f"checkpoint/{_safe_segment(task_id)}"
        res = _run_git(repo, ["rev-parse", "--verify", f"refs/heads/{cp_branch}"], check=False)
        return res.returncode == 0

    def clear_task_checkpoint(self, project_id: str, task_id: str) -> None:
        repo = self.project_dir(project_id)
        if not (repo / ".git").exists():
            return
        cp_branch = f"checkpoint/{_safe_segment(task_id)}"
        _run_git(repo, ["branch", "-D", cp_branch], check=False)

    def save_task_checkpoint(
        self,
        project_id: str,
        task_id: str,
        *,
        execution_id: str = "",
        reason: str = "",
    ) -> str | None:
        """
        Save in-progress worktree changes onto `checkpoint/{task_id}` (never touching `main`)
        so retries resume right where Coding left off instead of burning tokens from scratch.
        """
        repo = self.project_dir(project_id)
        wt_key = self._worktree_key(task_id, execution_id)
        wt_dir = repo / ".worktrees" / wt_key
        if not wt_dir.exists() or not (repo / ".git").exists():
            return None
        _run_git(wt_dir, ["add", "-A"], check=False)
        status = _run_git(wt_dir, ["status", "--porcelain"], check=False).stdout.strip()
        if status:
            msg = f"checkpoint({task_id}): {(reason or 'saved before failure')[:120]}"
            _run_git(wt_dir, ["commit", "-m", msg], check=False)
        branch = f"task/{wt_key}"
        ahead = _run_git(repo, ["rev-list", "--count", f"main..{branch}"], check=False).stdout.strip()
        if int(ahead or "0") <= 0:
            return None
        cp_branch = f"checkpoint/{_safe_segment(task_id)}"
        _run_git(repo, ["branch", "-f", cp_branch, branch], check=False)
        sha = _run_git(repo, ["rev-parse", "--short", cp_branch], check=False).stdout.strip()
        return sha or None

    def create_task_worktree(
        self,
        project_id: str,
        task_id: str,
        project_name: str = "",
        *,
        execution_id: str = "",
        resume_checkpoint: bool = False,
    ) -> tuple[Path, str]:
        repo = self.ensure_repo(project_id, project_name=project_name)
        wt_key = self._worktree_key(task_id, execution_id)
        wt_root = repo / ".worktrees"
        wt_root.mkdir(parents=True, exist_ok=True)
        wt_dir = wt_root / wt_key
        branch = f"task/{wt_key}"
        cp_branch = f"checkpoint/{_safe_segment(task_id)}"

        # Clean up any leftover worktree/branch for this exact execution key
        _run_git(repo, ["worktree", "prune"], check=False)
        if wt_dir.exists():
            _run_git(repo, ["worktree", "remove", "--force", str(wt_dir)], check=False)
            shutil.rmtree(wt_dir, ignore_errors=True)
        _run_git(repo, ["branch", "-D", branch], check=False)

        start_ref = "main"
        if resume_checkpoint and self.has_task_checkpoint(project_id, task_id):
            # Resume directly from checkpoint if `main` is still an ancestor (zero-conflict fast resume!)
            anc = _run_git(repo, ["merge-base", "--is-ancestor", "main", cp_branch], check=False)
            if anc.returncode == 0:
                start_ref = cp_branch

        _run_git(repo, ["worktree", "add", "-b", branch, str(wt_dir), start_ref])
        if resume_checkpoint and start_ref == "main" and self.has_task_checkpoint(project_id, task_id):
            # `main` moved forward since checkpoint -> try non-destructive merge of checkpoint edits
            m_res = _run_git(wt_dir, ["merge", "--no-ff", "--no-commit", cp_branch], check=False)
            if m_res.returncode != 0:
                _run_git(wt_dir, ["merge", "--abort"], check=False)
        rel_workdir = f"{_safe_segment(project_id)}/.worktrees/{wt_key}"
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

    def apply_patches(
        self,
        worktree_dir: Path,
        *,
        allowed_files: list[str],
        patches: list[dict[str, Any]],
        enforce_scope: bool = True,
        extra_allowed_files: list[str] | None = None,
    ) -> dict[str, Any]:
        """Apply targeted SEARCH/REPLACE patches (Phase 2) without rewriting full files."""
        patched: list[str] = []
        failed: list[str] = []
        violations: list[str] = []
        effective_allowed = list(allowed_files or []) + list(extra_allowed_files or [])

        for item in patches or []:
            raw_path = item.get("path", "")
            norm = normalize_rel_path(raw_path)
            if enforce_scope and not path_matches_scope(norm, effective_allowed):
                violations.append(norm)
                continue
            target = (worktree_dir / norm).resolve()
            if not str(target).startswith(str(worktree_dir.resolve())):
                raise ValueError(f"Path traversal blocked: {raw_path!r}")
            if not target.exists() or not target.is_file():
                failed.append(f"{norm}: tệp chưa tồn tại để vá cục bộ")
                continue
            original = target.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
            search_txt = str(item.get("search", "")).replace("\r\n", "\n")
            replace_txt = str(item.get("replace", "")).replace("\r\n", "\n")
            if not search_txt.strip():
                failed.append(f"{norm}: khối SEARCH rỗng")
                continue
            if search_txt in original:
                updated = original.replace(search_txt, replace_txt, 1)
                target.write_text(updated, encoding="utf-8")
                patched.append(norm)
                continue
            # Line-trimmed fallback if indentation/trailing spaces differ slightly
            orig_lines = original.splitlines(keepends=True)
            search_lines = [ln.strip() for ln in search_txt.splitlines()]
            matched_idx = -1
            if search_lines:
                win = len(search_lines)
                for idx in range(0, len(orig_lines) - win + 1):
                    if [ln.strip() for ln in orig_lines[idx : idx + win]] == search_lines:
                        matched_idx = idx
                        break
            if matched_idx >= 0:
                rep_block = replace_txt if replace_txt.endswith("\n") or not replace_txt else replace_txt + "\n"
                updated = "".join(orig_lines[:matched_idx]) + rep_block + "".join(orig_lines[matched_idx + len(search_lines) :])
                target.write_text(updated, encoding="utf-8")
                patched.append(norm)
            else:
                failed.append(f"{norm}: không tìm thấy đoạn SEARCH khớp")

        if violations:
            raise ValueError(
                f"Scope Guard chặn vá file ngoài phạm vi allowed_files ({', '.join(effective_allowed)}): {', '.join(violations)}"
            )
        return {"patched": patched, "failed": failed}

    def get_apk_info(self, project_id: str) -> dict[str, Any]:
        """Locate the newest built Android APK (Release from GitHub CI or Debug from Local Sandbox)."""
        repo = self.project_dir(project_id)
        candidates = [
            repo / ".artifacts" / "app-release.apk",
            repo / ".artifacts" / "app-debug.apk",
            repo / "build" / "app" / "outputs" / "flutter-apk" / "app-release.apk",
            repo / "build" / "app" / "outputs" / "flutter-apk" / "app-debug.apk",
        ]
        found = [p for p in candidates if p.exists() and p.is_file() and p.stat().st_size > 1000]
        if not found:
            return {"available": False, "path": "", "filename": "", "size_bytes": 0, "size_mb": 0.0}
        newest = max(found, key=lambda p: p.stat().st_mtime)
        sz = newest.stat().st_size
        meta: dict[str, Any] = {}
        meta_path = repo / ".artifacts" / "apk_meta.json"
        if meta_path.exists():
            try:
                raw = json.loads(meta_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict) and raw.get("filename") == newest.name:
                    meta = raw
            except Exception:
                pass
        return {
            "available": True,
            "path": str(newest),
            "filename": newest.name,
            "size_bytes": sz,
            "size_mb": round(sz / (1024 * 1024), 2),
            "source": meta.get("source") or "local_sandbox",
            "build_mode": meta.get("build_mode") or ("release" if "release" in newest.name else "debug"),
            "run_url": meta.get("run_url") or "",
            "built_at": meta.get("built_at") or "",
        }

    @staticmethod
    def get_worktree_changed_files(worktree_dir: Path) -> list[str]:
        """List individual untracked + modified files in a worktree (`-uall` expands new subdirectories)."""
        res = _run_git(worktree_dir, ["status", "--porcelain", "-uall"], check=False)
        out: list[str] = []
        for line in (res.stdout or "").splitlines():
            if len(line) > 3:
                entry = line[3:].strip().strip('"')
                if " -> " in entry:
                    entry = entry.split(" -> ", 1)[1].strip().strip('"')
                if entry:
                    out.append(entry)
        return out

    @staticmethod
    def get_head_sha(repo_dir: Path) -> str:
        res = _run_git(repo_dir, ["rev-parse", "HEAD"], check=False)
        return (res.stdout or "").strip()

    @staticmethod
    def list_dir_files(root_dir: Path) -> list[str]:
        if not root_dir.exists():
            return []
        files: list[str] = []
        for path in sorted(root_dir.rglob("*")):
            if path.is_dir():
                continue
            rel = path.relative_to(root_dir)
            if any(part in SKIP_DIRS for part in rel.parts):
                continue
            files.append(rel.as_posix())
        return files

    @staticmethod
    def get_tree_hash(worktree_dir: Path) -> str:
        """Deterministic SHA-256 over source/test/config files in worktree to detect hidden mutations during verify."""
        ignore_suffixes = (".db", ".sqlite", ".sqlite3", ".db-wal", ".db-shm", ".log", ".pyc")
        h = hashlib.sha256()
        for path in sorted(worktree_dir.rglob("*")):
            if not path.is_file() or path.is_symlink():
                continue
            rel = path.relative_to(worktree_dir)
            if any(part in SKIP_DIRS for part in rel.parts):
                continue
            if path.name == ".coverage" or path.suffix.lower() in ignore_suffixes:
                continue
            h.update(rel.as_posix().encode("utf-8"))
            h.update(b"\x00")
            try:
                h.update(path.read_bytes())
            except OSError:
                continue
            h.update(b"\x00")
        return h.hexdigest()

    @staticmethod
    def get_changed_files_since(worktree_dir: Path, base_sha: str) -> list[str]:
        """Return net modified, added, or deleted files relative to `base_sha` (excluding files only created then deleted in a resumed checkpoint)."""
        changed: set[str] = set()
        if base_sha:
            diff_res = _run_git(worktree_dir, ["diff", "--name-only", base_sha], check=False)
            for line in (diff_res.stdout or "").splitlines():
                s = line.strip().strip('"')
                if s:
                    changed.add(s)
            untracked_res = _run_git(worktree_dir, ["ls-files", "--others", "--exclude-standard"], check=False)
            for line in (untracked_res.stdout or "").splitlines():
                s = line.strip().strip('"')
                if s:
                    changed.add(s)
            return sorted(changed)
        st_res = _run_git(worktree_dir, ["status", "--porcelain", "-uall"], check=False)
        for line in (st_res.stdout or "").splitlines():
            if len(line) > 3:
                entry = line[3:].strip().strip('"')
                if " -> " in entry:
                    entry = entry.split(" -> ", 1)[1].strip().strip('"')
                if entry:
                    changed.add(entry)
        return sorted(changed)

    @staticmethod
    def revert_paths_to_base(worktree_dir: Path, base_sha: str, rel_paths: list[str]) -> dict[str, list[str]]:
        """Restore tracked files to `base_sha` or delete newly-created files inside `worktree_dir`."""
        restored: list[str] = []
        removed: list[str] = []
        seen: set[str] = set()
        for raw in rel_paths or []:
            try:
                rel = normalize_rel_path(raw)
            except ValueError:
                continue
            if rel in seen:
                continue
            seen.add(rel)
            existed_in_base = False
            if base_sha:
                probe = _run_git(worktree_dir, ["cat-file", "-e", f"{base_sha}:{rel}"], check=False)
                existed_in_base = probe.returncode == 0
            if existed_in_base:
                _run_git(worktree_dir, ["checkout", base_sha, "--", rel], check=False)
                restored.append(rel)
            else:
                _run_git(worktree_dir, ["rm", "-f", "--ignore-unmatch", "--", rel], check=False)
                target = worktree_dir / rel
                if target.is_dir():
                    shutil.rmtree(target, ignore_errors=True)
                elif target.exists() or target.is_symlink():
                    try:
                        target.unlink()
                    except OSError:
                        pass
                removed.append(rel)
        return {"restored": restored, "removed": removed}

    @staticmethod
    def get_diff_text_since(worktree_dir: Path, base_sha: str, *, max_chars: int = 28000) -> tuple[str, int]:
        """Return a prioritized unified diff of app source changes since `base_sha` plus changed app-code line count.

        Core backend/security/logic files (.py, .dart, .ts, .js, .sql) are always placed BEFORE docs
        (README.md, PROJECT_MAP.md) so truncation never hides critical business logic from PR reviewers.
        """
        skip_names = {"pubspec.lock", "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", ".flutter-plugins-dependencies"}
        skip_exts = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".ico", ".onnx", ".bin", ".apk", ".jar", ".zip", ".tar", ".bz2", ".gz", ".so")
        changed_files = ProjectWorkspaceManager.get_changed_files_since(worktree_dir, base_sha)
        review_files: list[str] = []
        for rel in changed_files:
            low = rel.lower()
            base = Path(rel).name.lower()
            if base in skip_names or low.endswith(skip_exts) or low.startswith((".qa_evidence/", ".artifacts/", "assets/models/")):
                continue
            review_files.append(rel)

        if not review_files:
            return "", 0

        def _diff_priority(rel: str) -> tuple[int, str]:
            low = rel.lower()
            base = Path(rel).name.lower()
            if base in ("readme.md", "project_map.md", "changelog.md") or low.endswith((".md", ".txt")):
                return (3, rel)
            if low.startswith(("tests/", "test/")) or "_test." in base or base.startswith("test_"):
                return (2, rel)
            if any(k in low for k in ("auth", "security", "db", "schema", "router", "service", "repo", "main.py", "app.py", "engine")):
                return (0, rel)
            if low.endswith((".py", ".dart", ".ts", ".tsx", ".js", ".jsx", ".sql", ".kt", ".swift")):
                return (1, rel)
            return (2, rel)

        review_files.sort(key=_diff_priority)

        chunks: list[str] = []
        changed_app_lines = 0
        used = 0

        # Tracked diff via git diff — iterate per-file in priority order so core logic is never truncated by docs
        if base_sha:
            for rel in review_files[:40]:
                diff_res = _run_git(worktree_dir, ["diff", "-U3", base_sha, "--", rel], check=False)
                raw_diff = diff_res.stdout or ""
                for line in raw_diff.splitlines():
                    if (line.startswith("+") and not line.startswith("+++")) or (line.startswith("-") and not line.startswith("---")):
                        changed_app_lines += 1
                if raw_diff.strip() and used < max_chars:
                    remain = max_chars - used
                    piece = raw_diff[:remain]
                    chunks.append(piece)
                    used += len(piece)

        # Include untracked new source files not covered by `git diff <base_sha>`
        if used < max_chars:
            untracked_res = _run_git(worktree_dir, ["ls-files", "--others", "--exclude-standard"], check=False)
            untracked_set = {ln.strip().strip('"') for ln in (untracked_res.stdout or "").splitlines() if ln.strip()}
            for rel in review_files:
                if rel not in untracked_set:
                    continue
                fp = worktree_dir / rel
                if not fp.is_file():
                    continue
                try:
                    txt = fp.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                lines = txt.splitlines()
                changed_app_lines += len(lines)
                header = f"\n+++ new file: {rel} ({len(lines)} lines)\n"
                budget = max_chars - used - len(header)
                if budget <= 120:
                    break
                body = "\n".join(f"+{ln}" for ln in lines)[:budget]
                chunks.append(header + body)
                used += len(header) + len(body)

        return "\n".join(chunks)[:max_chars], changed_app_lines

    def find_task_merge_commit(self, project_id: str, task_id: str, *, execution_id: str = "") -> str | None:
        """Check if `main` already has a merge commit for `(task_id, execution_id)` (Git-DB crash recovery)."""
        repo = self.project_dir(project_id)
        if not (repo / ".git").exists():
            return None
        res = _run_git(repo, ["log", "main", "-n", "60", "--format=%h %s"], check=False)
        lines = (res.stdout or "").splitlines()
        if execution_id:
            exec_needle = f"[exec:{execution_id}]"
            for line in lines:
                if exec_needle in line:
                    return line.split(" ", 1)[0].strip()
            return None
        needle = f"merge({task_id}):"
        for line in lines:
            if needle in line:
                return line.split(" ", 1)[0].strip()
        return None

    @staticmethod
    def count_test_cases(worktree_dir: Path) -> dict[str, int]:
        """Count Python/Dart/JS/TS test definitions across `tests/`, `test/`, and `tests_contract/` to detect test weakening."""
        total_funcs = 0
        total_asserts = 0
        seen: set[Path] = set()
        for folder in ("tests", "test", "tests_contract"):
            tdir = worktree_dir / folder
            if not tdir.exists():
                continue
            for p in sorted(tdir.rglob("*")):
                if p in seen or not p.is_file() or p.suffix not in (".py", ".dart", ".js", ".ts", ".jsx", ".tsx"):
                    continue
                seen.add(p)
                try:
                    txt = p.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                if p.suffix == ".py":
                    total_funcs += len(re.findall(r"^\s*(?:async\s+)?def\s+test_\w+\s*\(", txt, re.MULTILINE))
                    total_asserts += len(re.findall(r"\bassert\b", txt))
                elif p.suffix == ".dart":
                    total_funcs += len(re.findall(r"\b(?:test|testWidgets|blocTest)\s*\(", txt))
                    total_asserts += len(re.findall(r"\bexpect\s*\(", txt))
                else:
                    total_funcs += len(re.findall(r"\b(?:it|test)\s*\(", txt))
                    total_asserts += len(re.findall(r"\b(?:assert|expect)\b", txt))
        return {"test_funcs": total_funcs, "asserts": total_asserts}

    @staticmethod
    def union_merge_list_file(base_text: str, ours_text: str, theirs_text: str) -> str:
        """0-token order-preserving union merge for append-mostly list files (requirements.txt, .gitignore)."""
        seen: set[str] = set()
        merged: list[str] = []
        for block in (ours_text, theirs_text, base_text):
            for raw_line in (block or "").splitlines():
                stripped = raw_line.strip()
                if not stripped:
                    continue
                if stripped not in seen:
                    seen.add(stripped)
                    merged.append(raw_line.rstrip())
        return ("\n".join(merged) + "\n") if merged else ""

    def commit_and_merge_worktree(
        self,
        project_id: str,
        task_id: str,
        commit_message: str,
        *,
        execution_id: str = "",
        base_sha: str = "",
    ) -> dict[str, Any]:
        repo = self.project_dir(project_id)
        wt_key = self._worktree_key(task_id, execution_id)
        wt_dir = repo / ".worktrees" / wt_key
        branch = f"task/{wt_key}"
        exec_trailer = f" [exec:{execution_id}]" if execution_id else ""

        _run_git(wt_dir, ["add", "-A"])
        status = _run_git(wt_dir, ["status", "--porcelain"]).stdout.strip()
        if status:
            _run_git(wt_dir, ["commit", "-m", f"{commit_message}{exec_trailer}"])
        ahead = _run_git(repo, ["rev-list", "--count", f"main..{branch}"], check=False).stdout.strip()
        has_commits = int(ahead or "0") > 0
        changed_files = [
            ln.strip()
            for ln in (_run_git(repo, ["diff", "--name-only", f"main..{branch}"], check=False).stdout or "").splitlines()
            if ln.strip()
        ]
        diff_text = _run_git(repo, ["diff", f"main..{branch}"], check=False).stdout[:24000]

        main_before = _run_git(repo, ["rev-parse", "main"], check=False).stdout.strip()
        main_advanced = bool(base_sha and main_before and main_before != base_sha)

        union_merged_files: list[str] = []
        if has_commits:
            _run_git(repo, ["checkout", "main"])
            merge = _run_git(
                repo,
                ["merge", "--no-ff", branch, "-m", f"merge({task_id}): {commit_message}{exec_trailer}"],
                check=False,
            )
            if merge.returncode != 0:
                unmerged = [
                    ln.strip()
                    for ln in (_run_git(repo, ["diff", "--name-only", "--diff-filter=U"], check=False).stdout or "").splitlines()
                    if ln.strip()
                ]
                auto_list_files = {"requirements.txt", ".gitignore"}
                if unmerged and all(Path(f).name in auto_list_files and "/" not in f for f in unmerged):
                    for rel_f in unmerged:
                        base_t = _run_git(repo, ["show", f":1:{rel_f}"], check=False).stdout or ""
                        ours_t = _run_git(repo, ["show", f":2:{rel_f}"], check=False).stdout or ""
                        theirs_t = _run_git(repo, ["show", f":3:{rel_f}"], check=False).stdout or ""
                        resolved_t = self.union_merge_list_file(base_t, ours_t, theirs_t)
                        (repo / rel_f).write_text(resolved_t, encoding="utf-8")
                        _run_git(repo, ["add", rel_f], check=False)
                        union_merged_files.append(rel_f)
                    fin = _run_git(repo, ["commit", "--no-edit"], check=False)
                    if fin.returncode != 0:
                        _run_git(repo, ["merge", "--abort"], check=False)
                        raise RuntimeError(f"Union merge commit thất bại cho `{branch}`: {(fin.stderr or fin.stdout)[:400]}")
                else:
                    conflict_detail = (merge.stdout or merge.stderr or "").strip()[:500]
                    _run_git(repo, ["merge", "--abort"], check=False)
                    raise RuntimeError(
                        f"Merge conflict khi tích hợp nhánh `{branch}` vào `main` "
                        f"(files={', '.join(unmerged) or 'unknown'}; đã hủy merge an toàn): {conflict_detail}"
                    )

        # Preserve verified Flutter Web build artifact (`build/web`) into repo root when main didn't diverge,
        # so QA Playwright & Local Preview can reuse it immediately without rebuilding for 120s!
        synced_web_build = False
        wt_web_build = wt_dir / "build" / "web"
        if not main_advanced and (wt_web_build / "index.html").is_file():
            dst_web_build = repo / "build" / "web"
            try:
                if dst_web_build.exists():
                    shutil.rmtree(dst_web_build, ignore_errors=True)
                dst_web_build.parent.mkdir(parents=True, exist_ok=True)
                shutil.copytree(wt_web_build, dst_web_build)
                synced_web_build = True
            except OSError:
                synced_web_build = False

        head_sha = _run_git(repo, ["rev-parse", "HEAD"]).stdout.strip()
        commit_sha = head_sha[:7]
        self.cleanup_worktree(project_id, task_id, execution_id=execution_id)
        self.clear_task_checkpoint(project_id, task_id)
        return {
            "commit_sha": commit_sha,
            "head_sha": head_sha,
            "main_advanced": main_advanced,
            "synced_web_build": synced_web_build,
            "union_merged": union_merged_files,
            "changed_files": changed_files,
            "diff_text": diff_text,
            "file_tree": self.list_files(project_id),
        }

    def cleanup_worktree(self, project_id: str, task_id: str, *, execution_id: str = "") -> None:
        repo = self.project_dir(project_id)
        wt_key = self._worktree_key(task_id, execution_id)
        wt_dir = repo / ".worktrees" / wt_key
        branch = f"task/{wt_key}"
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

    def read_file_preview(
        self,
        project_id: str,
        rel_path: str,
        *,
        offset: int = 1,
        limit: int = 400,
        prefer_worktree: bool = True,
        if_mtime: float | None = None,
        mode: str = "content",
    ) -> dict[str, Any]:
        """Worktree-aware, binary-safe, windowed file preview & diff (O(1) memory for tail mode)."""
        repo = self.project_dir(project_id).resolve()
        raw_clean = str(rel_path or "").strip().replace("\\", "/")
        if raw_clean.startswith("./"):
            raw_clean = raw_clean[2:]
        norm = normalize_rel_path(raw_clean)
        eff_mode = "diff" if str(mode or "").lower() == "diff" else "content"

        def _safe_file(root: Path, rel: str) -> Path | None:
            cand = (root / rel).resolve()
            root_s = str(root.resolve())
            if (str(cand) == root_s or str(cand).startswith(root_s + os.sep)) and cand.is_file():
                return cand
            return None

        def _find_by_suffix(root: Path, needle: str) -> tuple[str, Path] | None:
            if not root.is_dir():
                return None
            base = needle.split("/")[-1]
            suffix = "/" + needle
            best_rel = ""
            best_path: Path | None = None
            best_mtime = -1.0
            for p in root.rglob(base):
                if not p.is_file():
                    continue
                try:
                    rel_parts = p.relative_to(root).parts
                except ValueError:
                    continue
                if any(part in SKIP_DIRS for part in rel_parts):
                    continue
                rel_posix = "/".join(rel_parts)
                if rel_posix == needle or rel_posix.endswith(suffix) or (base == needle and len(rel_parts) <= 6):
                    try:
                        mt = p.stat().st_mtime
                    except OSError:
                        continue
                    score = 1_000_000.0 if rel_posix.endswith(suffix) else 0.0
                    if score + mt > best_mtime:
                        best_mtime = score + mt
                        best_rel = rel_posix
                        best_path = p
            return (best_rel, best_path) if best_path else None

        main_path = _safe_file(repo, norm)
        resolved_rel = norm
        wt_candidates: list[tuple[float, str, Path, Path, str]] = []
        wt_root = repo / ".worktrees"
        if wt_root.is_dir():
            for wt_dir in wt_root.iterdir():
                if not wt_dir.is_dir():
                    continue
                wp = _safe_file(wt_dir, norm)
                if wp is not None:
                    try:
                        mt = wp.stat().st_mtime
                    except OSError:
                        continue
                    wt_label = re.sub(r"__[0-9a-f]{6,}$", "", wt_dir.name)
                    wt_candidates.append((mt, wt_label, wt_dir, wp, norm))

        # Suffix/basename fallback if exact path not found in main or worktrees
        if main_path is None and not wt_candidates:
            m_fb = _find_by_suffix(repo, norm)
            if m_fb is not None:
                resolved_rel, main_path = m_fb
            if wt_root.is_dir():
                for wt_dir in wt_root.iterdir():
                    if not wt_dir.is_dir():
                        continue
                    w_fb = _find_by_suffix(wt_dir, norm)
                    if w_fb is not None:
                        w_rel, wp = w_fb
                        try:
                            mt = wp.stat().st_mtime
                        except OSError:
                            continue
                        wt_label = re.sub(r"__[0-9a-f]{6,}$", "", wt_dir.name)
                        wt_candidates.append((mt, wt_label, wt_dir, wp, w_rel))

        wt_candidates.sort(key=lambda item: item[0], reverse=True)
        chosen: Path | None = main_path
        chosen_root: Path = repo
        source = "main"
        if wt_candidates:
            wt_mt, wt_label, wt_dir, wp, w_rel = wt_candidates[0]
            main_mt = main_path.stat().st_mtime if main_path else -1.0
            if main_path is None or (prefer_worktree and wt_mt > main_mt + 0.001):
                chosen = wp
                chosen_root = wt_dir
                resolved_rel = w_rel
                source = f"worktree:{wt_label}"

        if chosen is None:
            raise FileNotFoundError(f"Không tìm thấy file: {norm}")

        stat = chosen.stat()
        mtime = round(float(stat.st_mtime), 3)
        size_bytes = int(stat.st_size)
        exists_in_main = main_path is not None

        if if_mtime is not None and eff_mode == "content":
            try:
                if abs(mtime - float(if_mtime)) < 0.002:
                    return {
                        "unchanged": True,
                        "path": resolved_rel,
                        "source": source,
                        "mtime": mtime,
                        "size_bytes": size_bytes,
                    }
            except (TypeError, ValueError):
                pass

        # Binary check
        is_binary = chosen.suffix.lower() in BINARY_PREVIEW_EXTS
        if not is_binary and size_bytes > 0:
            try:
                with chosen.open("rb") as fb:
                    is_binary = b"\x00" in fb.read(2048)
            except OSError:
                is_binary = False
        if is_binary:
            return {
                "path": resolved_rel,
                "source": source,
                "mode": eff_mode,
                "is_binary": True,
                "content": "",
                "total_lines": 0,
                "start_line": 1,
                "end_line": 0,
                "has_more": False,
                "truncated_bytes": False,
                "size_bytes": size_bytes,
                "mtime": mtime,
                "exists_in_main": exists_in_main,
                "has_diff": False,
                "unchanged": False,
            }

        has_diff = False
        if source.startswith("worktree:"):
            if main_path is None:
                has_diff = True
            else:
                try:
                    m_stat = main_path.stat()
                    if m_stat.st_size != size_bytes:
                        has_diff = True
                    else:
                        has_diff = main_path.read_bytes() != chosen.read_bytes()
                except OSError:
                    has_diff = True

        if eff_mode == "diff":
            diff_text = ""
            if (chosen_root / ".git").exists():
                try:
                    proc = _run_git(chosen_root, ["diff", "--no-color", "--", resolved_rel], check=False)
                    if proc.returncode == 0 and proc.stdout.strip():
                        diff_text = proc.stdout
                except Exception:
                    diff_text = ""
            if not diff_text and source.startswith("worktree:"):
                try:
                    old_lines = (
                        main_path.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
                        if main_path is not None
                        else []
                    )
                    new_lines = chosen.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
                    from_name = f"main/{resolved_rel}" if main_path is not None else "/dev/null"
                    diff_text = "".join(
                        difflib.unified_diff(old_lines, new_lines, fromfile=from_name, tofile=f"{source}/{resolved_rel}")
                    )
                except OSError:
                    diff_text = ""
            truncated = len(diff_text) > MAX_PREVIEW_BYTES
            if truncated:
                diff_text = diff_text[:MAX_PREVIEW_BYTES] + "\n… [Diff đã cắt gọn ở 160 KB]"
            d_lines = diff_text.splitlines() if diff_text else []
            return {
                "path": resolved_rel,
                "source": source,
                "mode": "diff",
                "content": diff_text,
                "start_line": 1,
                "end_line": len(d_lines),
                "total_lines": len(d_lines),
                "has_more": False,
                "truncated_bytes": truncated,
                "size_bytes": size_bytes,
                "mtime": mtime,
                "is_binary": False,
                "exists_in_main": exists_in_main,
                "has_diff": has_diff,
                "unchanged": False,
            }

        eff_limit = max(50, min(1200, int(limit or 400)))
        eff_offset = int(offset if offset is not None else 1)
        hit_byte_cap = False
        collected: list[str] = []
        actual_start = 1
        actual_end = 0
        total_lines = 0

        if eff_offset == -1:
            tail_buf: deque[tuple[int, str]] = deque(maxlen=eff_limit)
            with chosen.open("r", encoding="utf-8", errors="replace") as fh:
                for line_no, line in enumerate(fh, start=1):
                    total_lines = line_no
                    tail_buf.append((line_no, line))
            if tail_buf:
                actual_start = tail_buf[0][0]
                used_b = 0
                for line_no, line in tail_buf:
                    lb = len(line.encode("utf-8", errors="replace"))
                    if used_b + lb > MAX_PREVIEW_BYTES and collected:
                        hit_byte_cap = True
                        break
                    collected.append(line)
                    used_b += lb
                    actual_end = line_no
            else:
                actual_start = 1
                actual_end = 0
        else:
            start_at = max(1, eff_offset)
            end_at = start_at + eff_limit - 1
            used_b = 0
            actual_start = start_at
            with chosen.open("r", encoding="utf-8", errors="replace") as fh:
                for line_no, line in enumerate(fh, start=1):
                    total_lines = line_no
                    if line_no < start_at:
                        continue
                    if line_no <= end_at and not hit_byte_cap:
                        lb = len(line.encode("utf-8", errors="replace"))
                        if used_b + lb > MAX_PREVIEW_BYTES and collected:
                            hit_byte_cap = True
                            continue
                        collected.append(line)
                        used_b += lb
                        actual_end = line_no
            if total_lines == 0:
                actual_start = 1
                actual_end = 0
            elif actual_end == 0 and start_at > total_lines:
                actual_start = total_lines
                actual_end = total_lines

        return {
            "path": resolved_rel,
            "content": "".join(collected),
            "source": source,
            "mode": "content",
            "start_line": actual_start,
            "end_line": actual_end,
            "total_lines": total_lines,
            "has_more": actual_end < total_lines,
            "truncated_bytes": hit_byte_cap,
            "size_bytes": size_bytes,
            "mtime": mtime,
            "is_binary": False,
            "exists_in_main": exists_in_main,
            "has_diff": has_diff,
            "unchanged": False,
        }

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
