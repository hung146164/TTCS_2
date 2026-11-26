"""
Domain: 0-Token Deterministic Micro-Gates, Surgical Error Slicer & Failure Distiller (Harness v3).
Public: run_static_micro_gates, slice_sandbox_error, distill_failure_summary
Depends: ast, pathlib, re
CalledBy: core.engine.stage_coding
"""
from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any


_STUB_PATTERNS = [
    (re.compile(r"\braise\s+NotImplementedError\b"), "Còn `raise NotImplementedError` chưa hoàn thiện"),
    (re.compile(r"\bthrow\s+UnimplementedError\b"), "Còn `throw UnimplementedError` chưa hoàn thiện"),
    (re.compile(r"(?:#|//)\s*TODO\b", re.I), "Còn đánh dấu `TODO` chưa triển khai"),
]

_FLUTTER_WEB_ONLY_IMPORT = re.compile(r"""^\s*import\s+['"](?:dart:html|dart:js_interop|dart:js|package:web/)""", re.M)


def run_static_micro_gates(
    worktree_dir: Path,
    *,
    changed_files: list[str],
    supports_flutter: bool = False,
    supports_python: bool = True,
) -> dict[str, Any]:
    """
    Fast (<0.1s, 0 LLM tokens) mechanical checks executed immediately after Coding writes files:
    1. Python AST syntax check
    2. Unimplemented stub / TODO / empty HTML stub guard
    3. Flutter web-only import isolation check (must stay inside `*_web.dart`)
    """
    violations: list[str] = []
    checked = 0

    for rel in changed_files or []:
        norm = str(rel).strip().lstrip("./")
        if not norm:
            continue
        p = worktree_dir / norm
        if not p.is_file():
            continue
        checked += 1
        try:
            txt = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue

        low = norm.lower()
        is_test = low.startswith(("tests/", "test/", "tests_")) or "/test" in low or low.endswith("_test.dart")

        # 1. Python syntax check
        if low.endswith(".py") and supports_python:
            try:
                ast.parse(txt, filename=norm)
            except SyntaxError as exc:
                violations.append(f"`{norm}:{exc.lineno}`: Lỗi cú pháp Python ({exc.msg})")
                continue

        # 2. Stub / placeholder guard in non-test source files
        if not is_test and low.endswith((".py", ".dart", ".js", ".ts", ".jsx", ".tsx")):
            for pat, reason in _STUB_PATTERNS:
                m = pat.search(txt)
                if m:
                    lineno = txt[: m.start()].count("\n") + 1
                    violations.append(f"`{norm}:{lineno}`: {reason}")
                    break

        # 3. Empty HTML stub template guard (e.g. `<h1>Login</h1>` with no real content)
        if low.endswith((".html", ".htm")) and not low.endswith("web/index.html"):
            stripped = txt.strip()
            if 0 < len(stripped) < 180 and not re.search(r"<(?:form|input|main|section|table|ul|canvas|script)\b", stripped, re.I):
                violations.append(f"`{norm}`: File HTML quá ngắn ({len(stripped)} bytes) dạng stub rỗng — hãy viết giao diện hoàn chỉnh")

        # 4. Flutter cross-platform web-only import isolation guard
        if supports_flutter and low.endswith(".dart") and not is_test:
            fname = Path(low).name
            if "web" not in fname and _FLUTTER_WEB_ONLY_IMPORT.search(txt):
                violations.append(
                    f"`{norm}`: Import thư viện chỉ dành cho Web (`dart:html`/`dart:js_interop`/`package:web`) "
                    "trong file dùng chung Android! Hãy tách sang `*_web.dart` dùng Conditional Import."
                )

    return {
        "ok": len(violations) == 0,
        "checked_files": checked,
        "violations": violations[:12],
        "summary": "0-token Micro-Gates PASS" if not violations else f"0-token Micro-Gates chặn {len(violations)} lỗi cơ học:\n- " + "\n- ".join(violations[:12]),
    }


_LOC_PATTERNS = [
    # Python traceback: File "/workspaces/.../app/main.py", line 42
    re.compile(r'File\s+"([^"]+\.py)",\s+line\s+(\d+)'),
    # Pytest / Dart / JS: path/to/file.dart:112:15 or tests/test_a.py:18:
    re.compile(r'([A-Za-z0-9_./-]+\.(?:py|dart|js|ts|jsx|tsx)):(\d+)(?::\d+)?'),
]

_ERROR_LINE_RE = re.compile(
    r"(?:AssertionError|SyntaxError|ImportError|ModuleNotFoundError|NameError|TypeError|AttributeError|"
    r"ValueError|KeyError|RuntimeError|FAILED\s+|ERROR\s+|error\s+•|Error:|Exception:|Expected:|Actual:|"
    r"The following .* was thrown|Some tests failed)",
    re.I,
)


def _resolve_workspace_file(raw_path: str, worktree_dir: Path) -> tuple[str, Path] | None:
    clean = raw_path.strip().replace("\\", "/")
    # Strip container workdir prefix like /workspaces/<pid>/.worktrees/T-01/
    wt_str = str(worktree_dir).replace("\\", "/")
    if clean.startswith(wt_str + "/"):
        clean = clean[len(wt_str) + 1 :]
    elif "/.worktrees/" in clean:
        parts = clean.split("/.worktrees/", 1)[1].split("/", 1)
        if len(parts) == 2:
            clean = parts[1]
    elif clean.startswith("/workspaces/"):
        parts = clean[len("/workspaces/") :].split("/", 1)
        if len(parts) == 2:
            clean = parts[1]
    clean = clean.lstrip("./")
    if not clean or clean.startswith(("/", "usr/", "opt/", "sdks/", "root/", "home/")):
        return None
    candidate = (worktree_dir / clean).resolve()
    try:
        wt_resolved = worktree_dir.resolve()
        if str(candidate).startswith(str(wt_resolved)) and candidate.is_file():
            return clean, candidate
    except OSError:
        return None
    return None


def _excerpt_lines(path: Path, target_line: int, radius: int = 12) -> str:
    try:
        all_lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    start = max(1, target_line - radius)
    end = min(len(all_lines), target_line + radius)
    out = []
    for ln in range(start, end + 1):
        marker = ">>" if ln == target_line else "  "
        out.append(f"{marker} {ln:4d} | {all_lines[ln - 1]}")
    return "\n".join(out)


def slice_sandbox_error(
    logs: str,
    worktree_dir: Path,
    *,
    context_radius: int = 12,
    max_snippets: int = 3,
) -> dict[str, Any]:
    """
    Surgical Error Slicer (Paper 2609.20804 Rule-Based Elision):
    Extracts exact `file:line` references + ±12 numbered code lines + distilled root errors,
    replacing 5,000-char noisy raw stacktraces with a laser-focused ~1,000-char error package.
    """
    text = logs or ""
    seen_locs: set[tuple[str, int]] = set()
    snippets: list[dict[str, Any]] = []

    for pat in _LOC_PATTERNS:
        for m in pat.finditer(text):
            raw_p, raw_ln = m.group(1), m.group(2)
            resolved = _resolve_workspace_file(raw_p, worktree_dir)
            if not resolved:
                continue
            rel, abs_p = resolved
            ln = int(raw_ln)
            key = (rel, ln)
            if key in seen_locs:
                continue
            seen_locs.add(key)
            excerpt = _excerpt_lines(abs_p, ln, radius=context_radius)
            if excerpt:
                snippets.append({"file": rel, "line": ln, "excerpt": excerpt})
            if len(snippets) >= max_snippets:
                break
        if len(snippets) >= max_snippets:
            break

    # Extract concise root-cause error lines (deduplicated)
    root_errors: list[str] = []
    seen_err: set[str] = set()
    for line in text.splitlines():
        s = line.strip()
        if not s or len(s) < 6:
            continue
        if _ERROR_LINE_RE.search(s):
            key = s[:140]
            if key not in seen_err:
                seen_err.add(key)
                root_errors.append(s[:260])
        if len(root_errors) >= 12:
            break

    if not root_errors:
        tail_lines = [ln.strip() for ln in text.splitlines() if ln.strip()][-10:]
        root_errors = [ln[:260] for ln in tail_lines]

    parts = ["=== LỖI GỐC ĐÃ LỌC (SURGICAL ERROR SLICE) ==="]
    parts.extend(f"- {e}" for e in root_errors)
    for sn in snippets:
        parts.append(f"\n--- {sn['file']}:{sn['line']} ---")
        parts.append(sn["excerpt"])

    return {
        "root_errors": root_errors,
        "code_snippets": snippets,
        "compact_text": "\n".join(parts)[:3200],
    }


def distill_failure_summary(logs: str, *, exit_code: int, commands: list[str]) -> str:
    """Experience Observability (Paper 2604.25850): 3-5 line human & AI readable root-cause summary."""
    lines = [ln.strip() for ln in (logs or "").splitlines() if ln.strip()]
    key_lines = [ln[:200] for ln in lines if _ERROR_LINE_RE.search(ln)]
    picked = list(dict.fromkeys(key_lines))[:4] or lines[-4:]
    cmd_str = " && ".join(commands[:3])
    head = f"Lệnh `{cmd_str}` dừng (exit {exit_code}). Nguyên nhân chính:"
    return head + "\n" + "\n".join(f"• {p}" for p in picked)
