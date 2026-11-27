"""
Domain: 0-Token Deterministic Micro-Gates, PreMerge Path/Protected Guard, Surgical Error Slicer & Failure Distiller.
Public: DEFAULT_PROTECTED_PATHS, check_pre_merge_paths, run_static_micro_gates, slice_sandbox_error, distill_failure_summary
Depends: ast, fnmatch, pathlib, re
CalledBy: core.engine.stage_coding
"""
from __future__ import annotations

import ast
import fnmatch
import re
from pathlib import Path
from typing import Any

DEFAULT_PROTECTED_PATHS = (
    "tests_contract/*",
    "tests_qa_adversarial/*",
    "test/contract_*",
    "pytest.ini",
    ".github/*",
)

_HARD_STUB_PATTERNS = [
    (re.compile(r"\braise\s+NotImplementedError\b"), "Còn `raise NotImplementedError` chưa hoàn thiện"),
    (re.compile(r"\bthrow\s+UnimplementedError\b"), "Còn `throw UnimplementedError` chưa hoàn thiện"),
]
_TODO_PATTERN = re.compile(r"(?:#|//)\s*TODO\b", re.I)
_FLUTTER_WEB_ONLY_IMPORT = re.compile(r"""^\s*import\s+['"](?:dart:html|dart:js_interop|dart:js|package:web/)""", re.M)


def _match_glob(rel_path: str, pattern: str) -> bool:
    pat = (pattern or "").strip().lstrip("./").replace("\\", "/")
    if not pat:
        return False
    if pat in ("*", "**"):
        return True
    if fnmatch.fnmatch(rel_path, pat) or rel_path == pat:
        return True
    if pat.endswith("/*") and rel_path.startswith(pat[:-1]):
        return True
    if pat.endswith("/") and rel_path.startswith(pat):
        return True
    # Flutter scaffold package-name resilience: Architect often guesses `com/example/<app>/MainActivity.kt`
    # while the pre-warmed template uses `com/aiorchestrator/app_template/MainActivity.kt`.
    kt_prefix = "android/app/src/main/kotlin/"
    if rel_path.startswith(kt_prefix) and pat.startswith(kt_prefix):
        if Path(rel_path).name == Path(pat).name:
            return True
    return False


def check_pre_merge_paths(
    changed_files: list[str],
    *,
    allowed_files: list[str],
    protected_paths: tuple[str, ...] = DEFAULT_PROTECTED_PATHS,
    enforce_scope: bool = True,
    extra_allowed_files: list[str] | None = None,
) -> dict[str, Any]:
    """
    Unified PreMergeGate path policy enforced identically for BOTH Agentic CLI and File/Patch paths:
    1. Protected paths (contract tests, adversarial tests, CI/runner configs) are ALWAYS forbidden.
    2. When `enforce_scope=True`, every changed file must match `allowed_files` (plus test/init helpers & traceback escalations).
    """
    protected_hits: list[str] = []
    scope_violations: list[str] = []

    eff_allowed = list(allowed_files or [])
    if extra_allowed_files:
        eff_allowed.extend(extra_allowed_files)
    # Standard safe test/package/manifest metadata helpers allowed during normal tasks (NEVER overrides protected_paths!)
    safe_helpers = [
        "tests/*",
        "test/*",
        "**/__init__.py",
        "__init__.py",
        "PROJECT_MAP.md",
        "README.md",
        "requirements.txt",
        "package.json",
        "pyproject.toml",
        ".env.example",
        "pubspec.yaml",
        "android/app/src/main/AndroidManifest.xml",
        "web/manifest.json",
    ]

    for raw in changed_files or []:
        rel = str(raw).strip().lstrip("./").replace("\\", "/")
        if not rel:
            continue
        if any(_match_glob(rel, p) for p in protected_paths):
            protected_hits.append(rel)
            continue
        if enforce_scope and eff_allowed and "*" not in eff_allowed:
            if not any(_match_glob(rel, p) for p in eff_allowed + safe_helpers):
                scope_violations.append(rel)

    reasons: list[str] = []
    if protected_hits:
        reasons.append(f"Chạm vào tệp được bảo vệ (protected_paths): {', '.join(protected_hits)}")
    if scope_violations:
        reasons.append(f"Chỉnh sửa tệp ngoài phạm vi allowed_files ({', '.join(eff_allowed[:8])}): {', '.join(scope_violations)}")
    return {
        "ok": not reasons,
        "protected_hits": protected_hits,
        "scope_violations": scope_violations,
        "summary": "PreMerge path gate PASS" if not reasons else "PreMerge path gate CHẶN:\n- " + "\n- ".join(reasons),
    }


def run_static_micro_gates(
    worktree_dir: Path,
    *,
    changed_files: list[str],
    supports_flutter: bool = False,
    supports_python: bool = True,
) -> dict[str, Any]:
    """
    Fast (<0.1s, 0 LLM tokens) mechanical checks on changed files:
    - Hard violations: Python SyntaxError, NotImplementedError/UnimplementedError, empty/stub HTML (<180 bytes including 0 bytes).
    - Non-blocking warnings: TODO comments, Flutter web-only import heuristic (Android build remains authoritative).
    """
    violations: list[str] = []
    warnings: list[str] = []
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

        # 1. Python AST syntax check (hard block)
        if low.endswith(".py") and supports_python:
            try:
                ast.parse(txt, filename=norm)
            except SyntaxError as exc:
                violations.append(f"`{norm}:{exc.lineno}`: Lỗi cú pháp Python ({exc.msg})")
                continue

        # 2. Unimplemented stub check (hard block) + TODO (warning only to avoid false positives)
        if not is_test and low.endswith((".py", ".dart", ".js", ".ts", ".jsx", ".tsx")):
            for pat, reason in _HARD_STUB_PATTERNS:
                m = pat.search(txt)
                if m:
                    lineno = txt[: m.start()].count("\n") + 1
                    violations.append(f"`{norm}:{lineno}`: {reason}")
                    break
            tm = _TODO_PATTERN.search(txt)
            if tm:
                lineno = txt[: tm.start()].count("\n") + 1
                warnings.append(f"`{norm}:{lineno}`: Có comment TODO (cảnh báo nhẹ)")

        # 3. Empty or stub HTML template guard (catches 0-byte HTML too!)
        if low.endswith((".html", ".htm")) and not low.endswith("web/index.html"):
            stripped = txt.strip()
            if len(stripped) < 180 and not re.search(r"<(?:form|input|main|section|table|ul|canvas|script)\b", stripped, re.I):
                violations.append(f"`{norm}`: File HTML rỗng hoặc stub quá ngắn ({len(stripped)} bytes) — hãy viết giao diện hoàn chỉnh")

        # 4. Flutter web-only import heuristic (early warning — Android build/compiler is authoritative)
        if supports_flutter and low.endswith(".dart") and not is_test:
            fname = Path(low).name
            if "web" not in fname and _FLUTTER_WEB_ONLY_IMPORT.search(txt):
                warnings.append(
                    f"`{norm}`: Nghi vấn import thư viện chỉ dành cho Web (`dart:html`/`dart:js_interop`/`package:web`) "
                    "trong file không phải `*_web.dart` — hãy kiểm tra Conditional Import."
                )

    return {
        "ok": len(violations) == 0,
        "checked_files": checked,
        "violations": violations[:12],
        "warnings": warnings[:12],
        "summary": "0-token Micro-Gates PASS" if not violations else f"0-token Micro-Gates chặn {len(violations)} lỗi cơ học:\n- " + "\n- ".join(violations[:12]),
    }


_PY_TRACEBACK_FRAME_RE = re.compile(r'File\s+"([^"]+\.py)",\s+line\s+(\d+)')
_DIRECT_DIAG_RE = re.compile(r'([A-Za-z0-9_./-]+\.(?:py|dart|js|ts|jsx|tsx)):(\d+)(?::\d+)?')
_ERROR_LINE_RE = re.compile(
    r"(?:AssertionError|SyntaxError|ImportError|ModuleNotFoundError|NameError|TypeError|AttributeError|"
    r"ValueError|KeyError|RuntimeError|FAILED\s+|ERROR\s+|error\s+•|Error:|Exception:|Expected:|Actual:|"
    r"The following .* was thrown|Some tests failed|00:\d+\s+\+\d+\s+-\d+:)",
    re.I,
)


def _resolve_workspace_file(raw_path: str, worktree_dir: Path) -> tuple[str, Path] | None:
    clean = raw_path.strip().replace("\\", "/")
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
    Surgical Error Slicer:
    - For Python tracebacks: picks the INNERMOST (last) workspace frame per traceback block (actual failure line!).
    - For compiler/Dart/JS/pytest diagnostics: picks direct `file:line` references + preserves test names & Expected/Actual.
    """
    text = logs or ""
    ordered_locs: list[tuple[str, int, Path]] = []
    seen_locs: set[tuple[str, int]] = set()

    def _add_loc(rel: str, ln: int, abs_p: Path) -> None:
        key = (rel, ln)
        if key not in seen_locs:
            seen_locs.add(key)
            ordered_locs.append((rel, ln, abs_p))

    # 1. Per-traceback-block innermost workspace frame (Python prints outermost -> innermost)
    tb_blocks = re.split(r"(?=Traceback \(most recent call last\):|^_{3,}\s+.*?\s+_{3,}$)", text, flags=re.M)
    for block in tb_blocks:
        frames = []
        for m in _PY_TRACEBACK_FRAME_RE.finditer(block):
            res = _resolve_workspace_file(m.group(1), worktree_dir)
            if res:
                frames.append((res[0], int(m.group(2)), res[1]))
        if frames:
            rel, ln, abs_p = frames[-1]  # INNERMOST workspace frame!
            _add_loc(rel, ln, abs_p)

    # 2. Direct compiler / Dart / pytest `file:line` diagnostics
    for m in _DIRECT_DIAG_RE.finditer(text):
        res = _resolve_workspace_file(m.group(1), worktree_dir)
        if res:
            _add_loc(res[0], int(m.group(2)), res[1])
        if len(ordered_locs) >= max_snippets * 2:
            break

    snippets: list[dict[str, Any]] = []
    for rel, ln, abs_p in ordered_locs[:max_snippets]:
        excerpt = _excerpt_lines(abs_p, ln, radius=context_radius)
        if excerpt:
            snippets.append({"file": rel, "line": ln, "excerpt": excerpt})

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
        if len(root_errors) >= 14:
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
    """Experience Observability (Paper 2604.25850): 3-5 line root-cause failure summary."""
    lines = [ln.strip() for ln in (logs or "").splitlines() if ln.strip()]
    key_lines = [ln[:200] for ln in lines if _ERROR_LINE_RE.search(ln)]
    picked = list(dict.fromkeys(key_lines))[:4] or lines[-4:]
    cmd_str = " && ".join(commands[:3])
    head = f"Lệnh `{cmd_str}` dừng (exit {exit_code}). Nguyên nhân chính:"
    return head + "\n" + "\n".join(f"• {p}" for p in picked)
