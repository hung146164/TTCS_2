"""
Domain: 0-Token QA Tiering (T0..T3), Fail-Fast Bug Synthesis, Human UAT Checklist & Input Hash Cache.
Public: classify_ac_tier, build_human_uat_checklist, build_fail_fast_bugs, compute_input_hash
Depends: hashlib, json, pathlib, re, core.contracts, core.harness_gates
CalledBy: core.engine.stage_qa, core.engine.stage_pm_ba
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Literal

from .contracts import QABugItem
from .harness_gates import distill_failure_summary, slice_sandbox_error

VerifyTier = Literal["auto_unit", "auto_browser", "ai_visual", "human_uat"]

_HUMAN_UAT_RE = re.compile(
    r"(?:micro|mic\b|giọng nói|phát âm|speech|voice|loa|âm thanh|sfx|audio|camera|gps|rung|bluetooth|"
    r"điện thoại|apk|playtest|cảm giác|mượt|vui|nhịp đọc|tự nhiên|độ trễ thực tế|oauth|thanh toán thật|webhook)",
    re.I,
)
_VISUAL_RE = re.compile(
    r"(?:giao diện|đồ họa|bố cục|màu sắc|tương phản|thẩm mỹ|biểu cảm|hiệu ứng|animation|responsive|layout|canvas|ui\b|ux\b)",
    re.I,
)
_BROWSER_RE = re.compile(
    r"(?:trang|route|form|nút|button|đăng nhập|checkout|link|menu|chuyển màn|modal|hiển thị|trình duyệt|web)",
    re.I,
)


def compute_input_hash(*parts: Any) -> str:
    """Deterministic SHA-256 hash over arbitrary JSON-serializable inputs for 0-token step caching."""
    blob = json.dumps(parts, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()[:24]


def classify_ac_tier(text: str) -> VerifyTier:
    """Classify an Acceptance Criterion into T0 (auto_unit), T1 (auto_browser), T2 (ai_visual), or T3 (human_uat)."""
    s = (text or "").strip()
    if _HUMAN_UAT_RE.search(s):
        return "human_uat"
    if _VISUAL_RE.search(s):
        return "ai_visual"
    if _BROWSER_RE.search(s):
        return "auto_browser"
    return "auto_unit"


def build_human_uat_checklist(
    req_data: dict[str, Any] | None,
    *,
    is_flutter: bool = False,
    visual_capped: bool = False,
    visual_notes: str = "",
) -> list[dict[str, str]]:
    """
    Build a concise 2-minute Human UAT Checklist (T3) covering hardware/voice/audio/game-feel/native-APK
    items that headless Chromium cannot verify reliably. 100% deterministic, 0 LLM tokens.
    """
    items: list[dict[str, str]] = []
    seen: set[str] = set()
    reqs = (req_data or {}).get("requirements") or []

    for r in reqs:
        if not isinstance(r, dict):
            continue
        fr_id = str(r.get("id") or "FR")
        title = str(r.get("title") or "").strip()
        for ac in (r.get("acceptance_criteria") or []):
            ac_txt = str(ac or "").strip()
            if not ac_txt:
                continue
            if classify_ac_tier(f"{title} {ac_txt}") == "human_uat":
                key = ac_txt[:60].lower()
                if key in seen:
                    continue
                seen.add(key)
                items.append({
                    "id": f"UAT-{len(items) + 1:02d}",
                    "fr_id": fr_id,
                    "tier": "T3 · Human UAT",
                    "check": ac_txt[:220],
                })
                if len(items) >= 4:
                    break
        if len(items) >= 4:
            break

    if visual_capped:
        items.insert(0, {
            "id": "UAT-VIS",
            "fr_id": "UI/UX",
            "tier": "T3 · Quyết định thẩm mỹ",
            "check": (
                "AI đã chỉnh sửa giao diện 1 vòng — mời bạn mở bản Preview tự chấm thẩm mỹ & bố cục cuối cùng"
                + (f" (ghi chú AI: {visual_notes[:140]})" if visual_notes else "")
            ),
        })

    if is_flutter and not any("apk" in it["check"].lower() or "điện thoại" in it["check"].lower() for it in items):
        items.append({
            "id": f"UAT-{len(items) + 1:02d}",
            "fr_id": "APK",
            "tier": "T3 · Thiết bị thật",
            "check": "Cài file `app-release.apk` lên điện thoại Android thật: kiểm tra quyền phần cứng (mic/loa), âm thanh và độ mượt 60fps.",
        })

    if not items:
        items.append({
            "id": "UAT-01",
            "fr_id": "UX",
            "tier": "T3 · Nghiệm thu 2 phút",
            "check": "Mở bản Live Preview và bấm thử luồng người dùng chính từ đầu tới cuối để xác nhận đúng kỳ vọng nghiệp vụ.",
        })

    return items[:5]


def build_fail_fast_bugs(
    *,
    sandbox_res: dict[str, Any],
    browser_qa_run: dict[str, Any],
    commands: list[str],
    workdir: Path,
) -> list[QABugItem]:
    """Synthesize concrete Bug Tickets directly from deterministic T0 (Sandbox) or T1 (BrowserEnv) failures at 0 LLM tokens."""
    bugs: list[QABugItem] = []

    if not sandbox_res.get("ok"):
        raw_logs = str(sandbox_res.get("logs") or "")
        distilled = distill_failure_summary(raw_logs, exit_code=int(sandbox_res.get("exit_code") or 1), commands=commands)
        sliced = slice_sandbox_error(raw_logs, workdir) if workdir.is_dir() else {"files": [], "compact_text": raw_logs[-1200:]}
        bugs.append(
            QABugItem(
                id="BUG-01",
                severity="critical",
                title=f"Kiểm thử nền T0 thất bại (exit {sandbox_res.get('exit_code', 1)}): {commands[-1] if commands else 'sandbox verify'}"[:150],
                repro_steps=" && ".join(commands)[:400],
                expected="Toàn bộ lệnh kiểm thử nền (compile/analyze/unit test) PASS với exit_code=0",
                actual=(distilled + "\n" + str(sliced.get("compact_text") or ""))[:1400],
                affected_files=list(sliced.get("files") or [])[:8],
            )
        )

    for br_issue in (browser_qa_run.get("issues") or []):
        sev = str(br_issue.get("severity") or "high")
        if sev not in ("critical", "high", "medium", "low"):
            sev = "high"
        bugs.append(
            QABugItem(
                id=f"BUG-{len(bugs) + 1:02d}",
                severity=sev,  # type: ignore[arg-type]
                title=str(br_issue.get("title") or "Lỗi trình duyệt Playwright T1")[:150],
                repro_steps=f"Mở {br_issue.get('route', '/')} trong Playwright Chromium headless",
                expected="HTTP 200, giao diện đầy đủ, 0 lỗi JS console, không màn hình trắng hay đè chữ",
                actual=str(br_issue.get("detail") or "")[:900],
                affected_files=[],
            )
        )

    return bugs[:10]
