"""
Domain: Rule-Based Context Elision — AST/Regex Skeleton extractor, Auto Repo GPS Index & Surgical Repo Context Builder.
Public: extract_file_skeleton, extract_gps_header, build_surgical_repo_context, generate_project_map
Depends: ast, fnmatch, pathlib, re
CalledBy: core.engine.stage_coding
"""
from __future__ import annotations

import ast
import fnmatch
import re
from pathlib import Path
from typing import Any

BINARY_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".ico", ".webp", ".ttf", ".otf", ".woff", ".woff2", ".wav", ".mp3", ".sqlite", ".db", ".lock", ".apk", ".zip", ".wasm", ".so")
NOISY_PREFIXES = ("android/gradle/", "android/.gradle/", "ios/", "macos/", "windows/", "linux/", "web/icons/", "web/canvaskit/")


def _py_skeleton(content: str) -> str:
    try:
        tree = ast.parse(content)
    except SyntaxError:
        return "\n".join(content.splitlines()[:35])

    lines: list[str] = []
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            lines.append(ast.unparse(node))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for dec in node.decorator_list:
                lines.append(f"@{ast.unparse(dec)}")
            prefix = "async def " if isinstance(node, ast.AsyncFunctionDef) else "def "
            ret = f" -> {ast.unparse(node.returns)}" if node.returns else ""
            lines.append(f"{prefix}{node.name}({ast.unparse(node.args)}){ret}: ...")
        elif isinstance(node, ast.ClassDef):
            for dec in node.decorator_list:
                lines.append(f"@{ast.unparse(dec)}")
            bases = ", ".join(ast.unparse(b) for b in node.bases)
            lines.append(f"class {node.name}({bases}):" if bases else f"class {node.name}:")
            members = 0
            for sub in node.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    for dec in sub.decorator_list:
                        lines.append(f"    @{ast.unparse(dec)}")
                    prefix = "async def " if isinstance(sub, ast.AsyncFunctionDef) else "def "
                    ret = f" -> {ast.unparse(sub.returns)}" if sub.returns else ""
                    lines.append(f"    {prefix}{sub.name}({ast.unparse(sub.args)}){ret}: ...")
                    members += 1
                elif isinstance(sub, ast.AnnAssign) and isinstance(sub.target, ast.Name):
                    val = f" = {ast.unparse(sub.value)}" if sub.value is not None else ""
                    lines.append(f"    {sub.target.id}: {ast.unparse(sub.annotation)}{val}")
                    members += 1
                elif isinstance(sub, ast.Assign):
                    for t in sub.targets:
                        if isinstance(t, ast.Name):
                            lines.append(f"    {t.id} = {ast.unparse(sub.value)[:80]}")
                            members += 1
            if members == 0:
                lines.append("    ...")
        elif isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name) and t.id.isupper():
                    lines.append(f"{t.id} = ...")
    return "\n".join(lines) if lines else "\n".join(content.splitlines()[:20])


_DART_DECL_RE = re.compile(
    r"^\s*(?:abstract\s+)?(?:class|enum|mixin|extension|typedef)\s+\w+.*|"
    r"^\s*(?:static\s+)?(?:Future<[^>]+>|Stream<[^>]+>|void|bool|int|double|String|Widget|List<[^>]+>|Map<[^>]+>|[A-Z]\w*(?:<[^>]+>)?\??)\s+(?:get\s+)?\w+\s*(?:\([^;{]*\))?\s*(?:async\s*)?(?:\{|=>|;)|"
    r"^\s*factory\s+\w+.*|"
    r"^\s*const\s+\w+.*|"
    r"^\s*final\s+[\w<>?,\s]+\s+\w+\s*;"
)

_JS_DECL_RE = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s+\w+\s*\([^)]*\)|"
    r"^\s*(?:export\s+)?class\s+\w+.*|"
    r"^\s*(?:export\s+)?const\s+\w+\s*=\s*(?:async\s*)?\([^)]*\)\s*=>|"
    r"^\s*(?:app|router)\.(?:get|post|put|patch|delete)\s*\([^)]*\)"
)


def _dart_skeleton(content: str) -> str:
    out: list[str] = []
    for raw in content.splitlines():
        line = raw.rstrip()
        if not line.strip() or line.strip().startswith("//"):
            continue
        if _DART_DECL_RE.match(line):
            out.append(line[:140])
    return "\n".join(out[:60]) if out else "\n".join(content.splitlines()[:25])


def _js_skeleton(content: str) -> str:
    out: list[str] = []
    for raw in content.splitlines():
        line = raw.rstrip()
        if _JS_DECL_RE.match(line):
            out.append(line[:140])
    return "\n".join(out[:60]) if out else "\n".join(content.splitlines()[:25])


def _html_skeleton(content: str) -> str:
    links = sorted(set(re.findall(r'href="(/[^"]*)"', content)))[:20]
    forms = re.findall(r'<form[^>]*>', content, flags=re.I)[:8]
    ids = sorted(set(re.findall(r'\bid="([A-Za-z0-9_-]+)"', content)))[:25]
    parts = []
    if links:
        parts.append("links: " + ", ".join(links))
    if forms:
        parts.append("forms: " + " | ".join(f[:80] for f in forms))
    if ids:
        parts.append("ids: " + ", ".join(ids))
    return "\n".join(parts) if parts else content[:300]


def extract_file_skeleton(rel_path: str, content: str) -> str:
    """Rule-based deterministic skeleton extractor (Paper 2609.20804: Rule-based elision)."""
    low = rel_path.lower()
    if low.endswith(".py"):
        return _py_skeleton(content)
    if low.endswith(".dart"):
        return _dart_skeleton(content)
    if low.endswith((".js", ".mjs", ".cjs", ".ts", ".jsx", ".tsx")):
        return _js_skeleton(content)
    if low.endswith((".html", ".htm", ".jinja", ".jinja2")):
        return _html_skeleton(content)
    if low.endswith((".yaml", ".yml", ".json", ".toml", ".md")):
        return content[:900]
    return "\n".join(content.splitlines()[:20])


def _matches_any(rel_path: str, patterns: list[str]) -> bool:
    for pat in patterns:
        p = (pat or "").strip().lstrip("./")
        if not p:
            continue
        if p == "*":
            return False  # wildcard "*" does not force full-dump of every file in compact mode
        if fnmatch.fnmatch(rel_path, p) or rel_path == p or rel_path.startswith(p.rstrip("/*") + "/"):
            return True
    return False


_GPS_FIELD_RE = re.compile(r"^\s*(?://|#|/\*|\*)?\s*(Flow|Domain|Public)\s*:\s*(.+)$", re.I)


def extract_gps_header(content: str) -> str:
    """
    0-token reader for the 4-line GPS module header (`Flow:` / `Domain:` + `Public:`) in the first 16 lines.
    Returns empty string gracefully if absent (never fails or penalizes missing comments).
    """
    flow_txt = ""
    public_txt = ""
    for line in content.splitlines()[:16]:
        m = _GPS_FIELD_RE.match(line.strip())
        if not m:
            continue
        key = m.group(1).lower()
        val = m.group(2).strip().rstrip("*/").strip()
        if key in ("flow", "domain") and not flow_txt:
            flow_txt = val[:110]
        elif key == "public" and not public_txt:
            public_txt = val[:80]
    if flow_txt and public_txt:
        return f"{flow_txt} [Public: {public_txt}]"
    return flow_txt or (f"Public: {public_txt}" if public_txt else "")


def generate_project_map(repo_dir: Path, file_tree: list[str], *, max_files: int = 45) -> str:
    """Build a crisp 1-line-per-file Auto Repo GPS Index (reads 4-line GPS header if present, falls back to 0-token symbols)."""
    rows: list[str] = []
    for rel in file_tree:
        if rel.lower().endswith(BINARY_EXTS) or rel.startswith(NOISY_PREFIXES):
            continue
        p = repo_dir / rel
        if not p.is_file():
            continue
        try:
            txt = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        line_count = txt.count("\n") + 1
        gps = extract_gps_header(txt)
        if gps:
            rows.append(f"- `{rel}` ({line_count}L) — {gps}")
        else:
            syms = re.findall(r"(?:class|def|abstract class|enum|function|fun)\s+([A-Za-z_]\w*)", txt)
            top_syms = ", ".join(dict.fromkeys(syms))[:100]
            rows.append(f"- `{rel}` ({line_count}L)" + (f": {top_syms}" if top_syms else ""))
        if len(rows) >= max_files:
            break
    return "\n".join(rows)


def build_surgical_repo_context(
    repo_dir: Path,
    file_tree: list[str],
    *,
    target_files: list[str],
    budget_chars: int = 16000,
    max_full_file_chars: int = 8000,
) -> dict[str, Any]:
    """
    Build a token-efficient repo view:
    - Full content for files matching `target_files` (being edited or in traceback)
    - Deterministic AST/Regex Skeleton for all other source files
    - Compact auto-generated `project_map`
    """
    full_files: dict[str, str] = {}
    skeleton_files: dict[str, str] = {}
    truncated_files: dict[str, dict[str, int]] = {}
    raw_chars = 0
    used_chars = 0

    clean_targets = [t for t in (target_files or []) if t and t.strip() != "*"]
    eligible = [
        rel for rel in file_tree
        if not rel.lower().endswith(BINARY_EXTS) and not rel.startswith(NOISY_PREFIXES)
    ]

    # Pass 1: Target files get priority with full content (with explicit truncation metadata if sliced)
    for rel in eligible:
        if clean_targets and not _matches_any(rel, clean_targets):
            continue
        if not clean_targets and not rel.endswith((".py", ".dart", ".js", ".ts", ".html", ".yaml")):
            continue
        p = repo_dir / rel
        if not p.is_file():
            continue
        try:
            txt = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        raw_chars += len(txt)
        if not clean_targets and len(txt) > 2500:
            skel = extract_file_skeleton(rel, txt)
            if used_chars + len(skel) <= budget_chars:
                skeleton_files[rel] = skel
                used_chars += len(skel)
            continue
        chunk = txt[:max_full_file_chars]
        if used_chars + len(chunk) <= budget_chars:
            full_files[rel] = chunk
            used_chars += len(chunk)
            if len(txt) > len(chunk):
                truncated_files[rel] = {
                    "shown_chars": len(chunk),
                    "total_chars": len(txt),
                    "shown_lines": chunk.count("\n") + 1,
                    "total_lines": txt.count("\n") + 1,
                }
        else:
            skel = extract_file_skeleton(rel, txt)
            if used_chars + len(skel) <= budget_chars:
                skeleton_files[rel] = skel
                used_chars += len(skel)

    # Pass 2: Non-target files always get compact AST/Regex Skeletons
    for rel in eligible:
        if rel in full_files or rel in skeleton_files:
            continue
        p = repo_dir / rel
        if not p.is_file():
            continue
        try:
            txt = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        raw_chars += len(txt)
        skel = extract_file_skeleton(rel, txt)
        if not skel.strip():
            continue
        if used_chars + len(skel) <= budget_chars:
            skeleton_files[rel] = skel
            used_chars += len(skel)

    saved_pct = round((1.0 - (used_chars / raw_chars)) * 100.0, 1) if raw_chars > 0 else 0.0
    auto_gps_index = generate_project_map(repo_dir, eligible)
    pmap_path = repo_dir / "PROJECT_MAP.md"
    project_map = (
        pmap_path.read_text(encoding="utf-8", errors="replace")[:2400]
        if pmap_path.is_file()
        else auto_gps_index
    )
    return {
        "file_tree": file_tree,
        "project_map": project_map,
        "gps_index": auto_gps_index[:2800],
        "full_files": full_files,
        "skeleton_files": skeleton_files,
        "truncated_files": truncated_files,
        "stats": {
            "full_count": len(full_files),
            "skeleton_count": len(skeleton_files),
            "truncated_count": len(truncated_files),
            "raw_chars": raw_chars,
            "sliced_chars": used_chars,
            "file_content_saved_pct": max(0.0, saved_pct),
            "saved_pct": max(0.0, saved_pct),
        },
    }
