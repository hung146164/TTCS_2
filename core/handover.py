"""
Domain: 1-Click Client Handover Pack Builder (Executive Report + SRS/ADR/API/QA Docs + Screenshots + Clean Source ZIP).
Public: build_client_handover_zip, build_executive_summary_markdown
Depends: datetime, io, json, os, pathlib, re, zipfile
CalledBy: routers.delivery_routes
"""
from __future__ import annotations

import io
import json
import os
import re
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from routers.schemas import _artifact_to_markdown

_HANDOVER_SKIP_DIRS = {
    ".git",
    ".worktrees",
    ".artifacts",
    ".qa_evidence",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    "build",
    ".dart_tool",
    ".gradle",
    "tests_qa_adversarial",
}

_HEAVY_EXTS = (".onnx", ".bin", ".tflite", ".gguf", ".pt", ".pth", ".tar.bz2", ".tar.gz", ".apk", ".so")


def _slug(name: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "_", (name or "project").strip()).strip("_").lower()
    return (s or "project")[:48]


def build_executive_summary_markdown(
    *,
    project: dict[str, Any],
    artifacts: list[dict[str, Any]],
    jobs: list[dict[str, Any]],
    events: list[dict[str, Any]],
    apk_meta: dict[str, Any] | None = None,
) -> str:
    """Build a polished client-ready HANDOVER_REPORT.md summarizing deliverables, AI audit trail & efficiency."""
    by_kind = {a["kind"]: a for a in artifacts}
    total_tokens = 0
    cache_tokens = 0
    wasted_tokens = 0
    zero_token_jobs = 0
    completed = 0
    failed = 0
    first_pass = 0
    cross_ai_reviews = 0
    pr_critical_prevented = 0

    for j in jobs:
        m = j.get("metrics_json") or {}
        st = j.get("status")
        if st == "completed":
            completed += 1
            if int(j.get("attempt") or 1) <= 1 and int(m.get("autofix_rounds") or 0) == 0:
                first_pass += 1
            tok = int(m.get("total_tokens") or 0)
            total_tokens += tok
            cache_tokens += int(m.get("cache_read_tokens") or 0)
            if tok == 0 and str(j.get("model_used") or m.get("model") or "").startswith("0-token"):
                zero_token_jobs += 1
        elif st in ("failed", "blocked", "cancelled"):
            failed += 1
            wasted_tokens += int(m.get("total_tokens") or 0)

    for ev in events:
        et = str(ev.get("event_type") or "")
        if et in ("architect.tech_review_passed", "architect.tech_review_issues", "coding.pr_review_passed", "coding.pr_review_changes_requested"):
            cross_ai_reviews += 1
        if et == "coding.pr_review_changes_requested":
            pr_critical_prevented += int((ev.get("payload_json") or {}).get("critical_count") or 1)

    first_pass_pct = round((first_pass / completed) * 100, 1) if completed else 0.0
    test_data = (by_kind.get("test_result") or {}).get("data_json") or {}
    dep_data = (by_kind.get("deployment_manifest") or {}).get("data_json") or {}
    preview_url = ((dep_data.get("preview") or {}).get("url")) or ""
    vis_score = test_data.get("visual_ux_score")
    policy = project.get("policy_json") or {}

    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        f"# Gói Bàn Giao Sản Phẩm — {project['name']}",
        f"- **Thời điểm xuất gói**: {now_str}",
        f"- **Loại sản phẩm**: {project.get('product_type', 'Web / App')} · **Runtime Stack**: `{policy.get('runtime_stack', 'python-fastapi')}`",
        f"- **Giai đoạn hiện tại**: Stage {project.get('stage', 0)}/5 · Trạng thái: `{project.get('status', 'active')}`",
        "",
        "## 1. Tóm tắt Sản phẩm",
        str(project.get("description") or "").strip(),
        "",
        "## 2. Chỉ số Chất lượng & Điều phối Đa-AI (AI Outsource Telemetry)",
        f"- **Tổng ticket hoàn tất**: `{completed}` (Tỷ lệ đạt ngay lượt đầu First-Pass: **{first_pass_pct}%** · Thất bại/Chặn: `{failed}`)",
        f"- **Kiểm duyệt chéo đa-AI (Cross-AI Tech + PR Review)**: `{cross_ai_reviews}` lượt · Chặn sớm `{pr_critical_prevented}` lỗi `CRITICAL` trước khi merge",
        f"- **Điểm thẩm mỹ & UX (Multimodal Visual QA)**: `{f'{vis_score}/10' if vis_score is not None else 'Chưa chấm'}`",
        f"- **Hiệu suất Token**: Tổng `{total_tokens:,}` tok · **Tiết kiệm KV-Cache `{cache_tokens:,}` tok** · Cổng **0-Token** `{zero_token_jobs}` lượt · Hao phí `{wasted_tokens:,}` tok",
        "",
        "## 3. Liên kết & Hướng dẫn Chạy Nhanh",
    ]
    if preview_url:
        lines.append(f"- **Docker Local Preview**: {preview_url}")
    if apk_meta and apk_meta.get("filename"):
        lines.append(f"- **Android Release APK**: `{apk_meta.get('filename')}` ({apk_meta.get('size_mb')} MB)" + (f" — GitHub CI Run: {apk_meta.get('run_url')}" if apk_meta.get("run_url") else ""))
    if dep_data.get("start_command"):
        lines.append(f"- **Lệnh khởi chạy**: `{dep_data.get('start_command')}`")
    if dep_data.get("run_instructions"):
        lines.append("")
        lines.append("### Hướng dẫn vận hành")
        for step in dep_data.get("run_instructions") or []:
            lines.append(f"- {step}")

    lines.extend([
        "",
        "## 4. Cấu trúc Gói Bàn Giao",
        "- `HANDOVER_REPORT.md` — Báo cáo tổng kết dự án & chỉ số chất lượng.",
        "- `docs/` — Toàn bộ hồ sơ đặc tả SRS, Kiến trúc ADR, API Contract, Báo cáo QA & Deployment Runbook (kèm sơ đồ Mermaid).",
        "- `qa_evidence/` — Ảnh chụp thực tế các màn hình từ Playwright Chromium QA.",
        "- `source_code/` — Mã nguồn sạch từ nhánh `main` (nếu dự án dùng trọng số AI > 10MB, chạy `bash tool/fetch_models.sh` để tải trọng số).",
    ])
    return "\n".join(lines) + "\n"


def build_client_handover_zip(
    *,
    project: dict[str, Any],
    artifacts: list[dict[str, Any]],
    jobs: list[dict[str, Any]],
    events: list[dict[str, Any]],
    workspace_dir: Path,
) -> tuple[bytes, str]:
    """Assemble a clean client-ready ZIP archive in memory and return `(zip_bytes, filename)`."""
    apk_meta: dict[str, Any] | None = None
    meta_path = workspace_dir / ".artifacts" / "apk_meta.json"
    if meta_path.is_file():
        try:
            apk_meta = json.loads(meta_path.read_text(encoding="utf-8", errors="replace"))
        except Exception:
            apk_meta = None

    buf = io.BytesIO()
    by_kind = {a["kind"]: a for a in artifacts}
    doc_map = [
        ("requirement", "docs/01_REQUIREMENT_SRS.md"),
        ("adr", "docs/02_ARCHITECTURE_ADR.md"),
        ("api_contract", "docs/03_API_CONTRACT.md"),
        ("task_contract", "docs/04_TASK_PLAN.md"),
        ("test_result", "docs/05_QA_REPORT.md"),
        ("deployment_manifest", "docs/06_DEPLOYMENT_RUNBOOK.md"),
    ]

    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "HANDOVER_REPORT.md",
            build_executive_summary_markdown(
                project=project,
                artifacts=artifacts,
                jobs=jobs,
                events=events,
                apk_meta=apk_meta,
            ),
        )
        for kind, arc_name in doc_map:
            art = by_kind.get(kind)
            if art:
                zf.writestr(arc_name, _artifact_to_markdown(project["name"], art))

        # Include Playwright evidence screenshots
        ev_dir = workspace_dir / ".qa_evidence"
        if ev_dir.is_dir():
            for png in sorted(ev_dir.glob("*.png"))[:12]:
                if png.is_file() and png.stat().st_size <= 5 * 1024 * 1024:
                    zf.write(png, f"qa_evidence/{png.name}")

        # Include clean source tree (excluding caches & heavy >15MB model binaries)
        if workspace_dir.is_dir():
            files_added = 0
            for root, dirs, files in os.walk(workspace_dir):
                dirs[:] = sorted(d for d in dirs if d not in _HANDOVER_SKIP_DIRS)
                rel_root = Path(root).relative_to(workspace_dir)
                for fname in sorted(files):
                    fpath = Path(root) / fname
                    if fpath.is_symlink() or not fpath.is_file():
                        continue
                    try:
                        sz = fpath.stat().st_size
                    except OSError:
                        continue
                    if sz > 15 * 1024 * 1024 or (sz > 5 * 1024 * 1024 and fname.lower().endswith(_HEAVY_EXTS)):
                        continue
                    rel = (rel_root / fname) if str(rel_root) != "." else Path(fname)
                    zf.write(fpath, f"source_code/{str(rel).replace(os.sep, '/')}")
                    files_added += 1
                    if files_added >= 1000:
                        break
                if files_added >= 1000:
                    break

    fname = f"{_slug(project['name'])}-handover.zip"
    return buf.getvalue(), fname
