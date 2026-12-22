# Flow: [Project/Artifacts/Bug Symptom -> Spec-Kit Constitution, Cross-Artifact Analyze, QA Convergence & Standalone Bugfix -> Engine & Routes]
# Public: resolve_preset, render_constitution, sync_workspace_constitution, analyze_cross_artifact_consistency, evaluate_qa_convergence, build_standalone_bugfix_brief, write_bugfix_verdict, list_bugfix_reports
# Depends: json, re, datetime, pathlib, typing
# CalledBy: core/engine/stage_pm_ba.py, core/engine/stage_architect.py, core/engine/stage_coding.py, core/engine/stage_qa.py, routers/delivery_routes.py

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

UNIVERSAL_CONSTITUTION_ARTICLES: tuple[dict[str, str], ...] = (
    {
        "id": "ART-1",
        "title": "Real-Lifecycle Testing (No Fake Happy-Path Shortcuts)",
        "rule": (
            "Every critical state transition (e.g. lost -> revive -> play -> 2nd loss, "
            "offline -> retry -> online, payment fail -> rollback) MUST be tested in its "
            "true runtime state. Never test a recovery command only in a pre-mocked active "
            "state, and never weaken assertions just to turn tests green."
        ),
    },
    {
        "id": "ART-2",
        "title": "State-Machine, DB Uniqueness & Dialog Safety",
        "rule": (
            "Cross-check every state transition against SQLite/DB UNIQUE & PRIMARY KEY "
            "constraints so re-entering an active state cannot cause DUPLICATE_KEY crashes. "
            "Never dismiss confirmation/revive dialogs before async commands succeed, and "
            "guard critical blocking dialogs against hardware Back dismissal."
        ),
    },
    {
        "id": "ART-3",
        "title": "Resilient External I/O & Timeouts",
        "rule": (
            "Every external SDK/network/ad call MUST enforce an explicit timeout, dispose "
            "late-arriving handles to prevent leaks, and surface retryable user-facing errors "
            "without freezing the UI."
        ),
    },
    {
        "id": "ART-4",
        "title": "Modularity, Contracts & Verification Discipline",
        "rule": (
            "Keep modules focused and within architecture LOC limits (<= 350 LOC per file when "
            "configured), honor typed interfaces/contracts strictly, never hardcode secrets, "
            "and ensure every code task carries executable verification commands."
        ),
    },
    {
        "id": "ART-5",
        "title": "Product Craft, Psychology & Zero-Friction UX",
        "rule": (
            "Design for real human joy before writing code: enforce 1 primary goal per screen "
            "(Hick's Law), thumb-zone tactile CTAs >= 56dp (Fitts's Law), zero tofu/broken glyphs, "
            "zero dead placeholder buttons ('chưa sẵn sàng'), ethical non-intrusive ads, and "
            "measurable latency/retention benchmarks."
        ),
    },
)

PRESET_ARTICLES: dict[str, tuple[dict[str, str], ...]] = {
    "flutter_game": (
        {
            "id": "PRE-FG-1",
            "title": "Tactile Feel, Drag Precision & Audio Lifecycle",
            "rule": (
                "Drag-and-drop games MUST use shape-aligned hit/snap math (no inverted finger "
                "offset), paired haptics, and native audio lifecycle pause/resume on app background."
            ),
        },
        {
            "id": "PRE-FG-2",
            "title": "Google Play & CI Build Discipline",
            "rule": (
                "NEVER run local Gradle / `flutter build apk` / `flutter build appbundle` inside "
                "the sandbox; verify with `flutter analyze` and `flutter test` and build binaries "
                "via GitHub Actions CI. Use Google test AdMob IDs in debug/test modes and real "
                "production AdMob IDs + R8 minification + Android 15 edge-to-edge on production."
            ),
        },
        {
            "id": "PRE-FG-3",
            "title": "Offline-First SQLite Integrity",
            "rule": (
                "All gameplay progress, currency ledger, and leaderboard writes MUST commit "
                "atomically offline with idempotency protection and clean recovery on restart."
            ),
        },
        {
            "id": "PRE-FG-4",
            "title": "4-Tab Ergonomics, Game Feel Juice & Voice Low-Latency",
            "rule": (
                "Organize game hubs cleanly (<= 4 bottom tabs, never dump settings forms on Home), "
                "apply Octalysis/Hooked retention loops (Journey, Streak Freeze, Pet/Collection), "
                "use high-craft art/audio assets (no toy primitive mascot), and for voice games "
                "enforce early-exit partial matching (p95 <= 250ms) with acoustic bullet-time."
            ),
        },
    ),
    "flutter_app": (
        {
            "id": "PRE-FA-1",
            "title": "Responsive Material 3 & Offline Persistence",
            "rule": (
                "All interactive touch targets MUST be >= 48x48dp, safe across 360-430px viewports "
                "with zero RenderFlex overflow, and persist state cleanly across cold restarts."
            ),
        },
        {
            "id": "PRE-FA-2",
            "title": "CI-Only Android Packaging",
            "rule": (
                "Verify with `flutter analyze` + `flutter test` in Docker sandbox; package APK/AAB "
                "exclusively via GitHub Actions CI."
            ),
        },
    ),
    "web_app": (
        {
            "id": "PRE-WA-1",
            "title": "Accessible Responsive UI & Clean Runtime",
            "rule": (
                "Deliver responsive mobile + desktop layouts with keyboard/focus accessibility, "
                "zero uncaught console/runtime errors, and clear empty/loading/error states."
            ),
        },
    ),
    "backend_api": (
        {
            "id": "PRE-BA-1",
            "title": "Validated Contracts & Idempotent Mutations",
            "rule": (
                "Validate every request payload at API boundaries, return structured error codes "
                "(never raw stack traces), and enforce idempotency on state-mutating endpoints."
            ),
        },
    ),
}

_AMBIGUITY_RE = re.compile(
    r"\b(?:NEEDS\s+CLARIFICATION|TBD|TODO|FIXME|\?\?\?)\b",
    re.IGNORECASE,
)

_LIFECYCLE_PATTERNS: tuple[tuple[str, re.Pattern[str], re.Pattern[str]], ...] = (
    (
        "revive_after_loss",
        re.compile(r"\b(?:revive|hồi\s*sinh|continue\s+after\s+loss|second\s+chance)\b", re.IGNORECASE),
        re.compile(r"\b(?:lost|game_over|gameover|revive|hồi\s*sinh|duplicate|result)\b", re.IGNORECASE),
    ),
    (
        "offline_or_timeout_recovery",
        re.compile(r"\b(?:offline|ngoại\s*tuyến|timeout|retry|mất\s*mạng|reconnect)\b", re.IGNORECASE),
        re.compile(r"\b(?:offline|timeout|retry|fallback|error|unavailable|reconnect)\b", re.IGNORECASE),
    ),
    (
        "payment_or_reward_rollback",
        re.compile(r"\b(?:rewarded\s*ad|quảng\s*cáo|coin|xu|purchase|refund|payment|thanh\s*toán)\b", re.IGNORECASE),
        re.compile(r"\b(?:rollback|insufficient|receipt|idempoten|cancel|fail|unavailable|timeout)\b", re.IGNORECASE),
    ),
    (
        "pause_resume_lifecycle",
        re.compile(r"\b(?:pause|resume|background|tạm\s*dừng|khôi\s*phục|restart)\b", re.IGNORECASE),
        re.compile(r"\b(?:pause|resume|lifecycle|persist|restore|restart)\b", re.IGNORECASE),
    ),
)

_FORBIDDEN_SANDBOX_BUILD_RE = re.compile(
    r"\b(?:flutter\s+build\s+(?:apk|appbundle)|gradlew?\s+(?:assemble|bundle))\b",
    re.IGNORECASE,
)


def resolve_preset(
    stack_id: str | None,
    product_type: str = "",
    explicit_preset: str | None = None,
    hint_text: str = "",
) -> str:
    if explicit_preset and explicit_preset in PRESET_ARTICLES:
        return explicit_preset
    sid = (stack_id or "").strip().lower()
    blob = f"{product_type or ''} {hint_text or ''}".strip().lower()
    if "flutter" in sid or "dart" in sid or "android" in sid:
        if any(k in blob for k in ("game", "puzzle", "arcade", "trò chơi", "xếp khối", "gốm", "board", "chess", "match")):
            return "flutter_game"
        return "flutter_app"
    if any(k in sid for k in ("react", "vite", "next", "vue", "node", "web", "frontend")):
        return "web_app"
    return "backend_api"


def render_constitution(
    stack_id: str | None,
    *,
    product_type: str = "",
    hint_text: str = "",
    workspace_dir: Path | str | None = None,
    preset: str | None = None,
    max_chars: int = 5800,
    include_lessons: bool = True,
    lessons_data_dir: Path | str | None = None,
) -> str:
    """Render immutable Studio Constitution + Preset articles + Ratchet OS lessons + optional project-local override."""
    eff_preset = resolve_preset(stack_id, product_type, explicit_preset=preset, hint_text=hint_text)
    lines = [
        f"# Studio Constitution (Preset: `{eff_preset}`)",
        "",
        "## Universal Articles",
    ]
    for art in UNIVERSAL_CONSTITUTION_ARTICLES:
        lines.append(f"- **{art['id']} · {art['title']}**: {art['rule']}")

    preset_items = PRESET_ARTICLES.get(eff_preset, ())
    if preset_items:
        lines.extend(["", f"## Domain Preset Articles (`{eff_preset}`)"])
        for art in preset_items:
            lines.append(f"- **{art['id']} · {art['title']}**: {art['rule']}")

    if include_lessons:
        try:
            from core.lessons_ledger import render_lessons_block

            lessons_md = render_lessons_block(
                stack_id=stack_id,
                product_type=product_type,
                hint_text=hint_text,
                data_dir=lessons_data_dir,
                max_items=5,
            )
            if lessons_md:
                lines.extend(["", lessons_md])
        except Exception:
            pass

    if workspace_dir:
        custom_path = Path(workspace_dir) / ".specify" / "constitution.md"
        if custom_path.is_file():
            try:
                custom_text = custom_path.read_text(encoding="utf-8").strip()
                if custom_text and "## Project Overrides" in custom_text:
                    override_part = custom_text.split("## Project Overrides", 1)[1].strip()
                    if override_part:
                        lines.extend(["", "## Project Overrides", override_part])
            except Exception:
                pass

    rendered = "\n".join(lines).strip()
    if len(rendered) > max_chars:
        rendered = rendered[: max_chars - 24].rstrip() + "\n… (constitution trimmed)"
    return rendered


def sync_workspace_constitution(
    workspace_dir: Path | str,
    *,
    stack_id: str | None,
    product_type: str = "",
    project_name: str = "",
    preset: str | None = None,
) -> Path:
    """Create `<workspace>/.specify/constitution.md` if absent (preserves manual edits)."""
    ws = Path(workspace_dir)
    spec_dir = ws / ".specify"
    spec_dir.mkdir(parents=True, exist_ok=True)
    target = spec_dir / "constitution.md"
    if target.is_file():
        return target
    body = render_constitution(stack_id, product_type=product_type, preset=preset, max_chars=8000)
    header = f"<!-- Auto-generated by AI Orchestrator Spec-Kit for {project_name or ws.name} -->\n"
    footer = "\n\n## Project Overrides\n<!-- Add project-specific immutable rules below; preserved across syncs. -->\n"
    target.write_text(header + body + footer, encoding="utf-8")
    return target


def analyze_cross_artifact_consistency(
    requirement_data: dict[str, Any] | None,
    adr_data: dict[str, Any] | None,
    api_data: dict[str, Any] | None,
    task_rows: list[dict[str, Any]] | None,
    *,
    stack_id: str | None = "",
    product_type: str = "",
) -> dict[str, Any]:
    """Deterministic 0-token Spec-Kit `/speckit-analyze` gate across BA Spec <-> ADR <-> API <-> Tasks."""
    req_data = requirement_data or {}
    adr = adr_data or {}
    api = api_data or {}
    tasks = list(task_rows or [])
    eff_preset = resolve_preset(stack_id, product_type)

    critical_findings: list[str] = []
    warnings: list[str] = []

    reqs = [r for r in (req_data.get("requirements") or []) if isinstance(r, dict) and r.get("id")]
    expected_frs = {str(r["id"]) for r in reqs}
    tasks_by_fr: dict[str, list[str]] = {fr: [] for fr in expected_frs}
    ac_total = 0
    ac_covered_estimate = 0
    ac_matrix: list[dict[str, Any]] = []

    for t in tasks:
        tid = str(t.get("id") or "?")
        for fr in t.get("requirement_ids") or []:
            fr_s = str(fr)
            tasks_by_fr.setdefault(fr_s, []).append(tid)

    fr_uncovered: list[str] = []
    for r in reqs:
        fr_id = str(r["id"])
        acs = [str(a).strip() for a in (r.get("acceptance_criteria") or []) if str(a).strip()]
        ac_total += len(acs)
        mapped_tasks = tasks_by_fr.get(fr_id) or []
        if not mapped_tasks:
            fr_uncovered.append(fr_id)
        else:
            ac_covered_estimate += len(acs)
        ac_matrix.append(
            {
                "fr_id": fr_id,
                "priority": r.get("priority") or "must",
                "ac_count": len(acs),
                "mapped_tasks": mapped_tasks,
                "covered": bool(mapped_tasks),
            }
        )

    if fr_uncovered:
        must_uncovered = [
            row["fr_id"]
            for row in ac_matrix
            if (not row["covered"]) and str(row["priority"]).lower() in ("must", "p0", "high", "critical")
        ]
        if must_uncovered:
            critical_findings.append(
                f"FR bắt buộc chưa được ánh xạ vào bất kỳ Task nào: {', '.join(sorted(must_uncovered))}"
            )
        else:
            warnings.append(f"FR chưa có Task đảm nhận: {', '.join(sorted(fr_uncovered))}")

    # 2. Ambiguity & unresolved marker scan
    ambiguity_hits: list[str] = []
    blocking_questions = [
        q for q in (req_data.get("open_questions") or [])
        if isinstance(q, dict) and q.get("blocking")
    ]
    if blocking_questions:
        critical_findings.append(
            f"Còn {len(blocking_questions)} câu hỏi mở mức `blocking` trong Requirement chưa được làm rõ."
        )

    for r in reqs:
        blob = f"{r.get('title', '')} {r.get('description', '')} {' '.join(r.get('acceptance_criteria') or [])}"
        if _AMBIGUITY_RE.search(blob):
            ambiguity_hits.append(f"Requirement {r['id']} còn từ khóa chưa chốt (TBD/TODO/NEEDS CLARIFICATION)")
    for t in tasks:
        vtxt = " ".join(str(x) for x in (t.get("verify_commands") or []))
        blob = f"{t.get('title', '')} {t.get('goal', '')} {t.get('description', '')} {t.get('test_command', '')} {vtxt}"
        if _AMBIGUITY_RE.search(blob):
            ambiguity_hits.append(f"Task {t.get('id', '?')} còn từ khóa chưa chốt (TBD/TODO/NEEDS CLARIFICATION)")
    if ambiguity_hits:
        warnings.extend(ambiguity_hits[:6])

    # 3. Task verification & Constitution compliance checks
    constitution_violations: list[str] = []
    tasks_without_tests: list[str] = []
    for t in tasks:
        tid = str(t.get("id") or "?")
        vcmds = [str(c).strip() for c in (t.get("verify_commands") or []) if str(c).strip()]
        single_tcmd = str(t.get("test_command") or "").strip()
        if single_tcmd:
            vcmds.append(single_tcmd)
        tcmd_joined = " && ".join(vcmds)
        allowed = [str(p) for p in (t.get("allowed_files") or [])]
        if not vcmds:
            tasks_without_tests.append(tid)
        if eff_preset in ("flutter_game", "flutter_app") and _FORBIDDEN_SANDBOX_BUILD_RE.search(tcmd_joined):
            constitution_violations.append(
                f"{tid}: lệnh kiểm thử vi phạm PRE-FG-2 (cấm chạy local Gradle/build apk trong sandbox): `{tcmd_joined[:80]}`"
            )
        for p in allowed:
            norm = p.replace("\\", "/").strip()
            if norm.startswith("/") or ".." in norm.split("/"):
                constitution_violations.append(f"{tid}: đường dẫn `allowed_files` không an toàn (`{p}`)")

    if tasks_without_tests:
        warnings.append(
            f"ART-4: {len(tasks_without_tests)} task chưa khai báo `verify_commands` kiểm chứng: {', '.join(tasks_without_tests[:5])}"
        )
    if constitution_violations:
        critical_findings.extend(constitution_violations)

    # 4. State-Transition & Edge-Case Audit (the exact class of bug that caused Classic Revive failure!)
    req_blob = json.dumps(reqs, ensure_ascii=False)
    design_blob = json.dumps({"adr": adr, "api": api, "tasks": tasks}, ensure_ascii=False)
    has_test_files = any(
        any("test" in str(fp).lower() for fp in (t.get("allowed_files") or []))
        for t in tasks
    )
    lifecycle_risks: list[str] = []
    for tag, req_pat, design_pat in _LIFECYCLE_PATTERNS:
        if req_pat.search(req_blob):
            if not design_pat.search(design_blob):
                lifecycle_risks.append(
                    f"ART-1/ART-2 ({tag}): Requirement có yêu cầu vòng đời `{tag}` nhưng ADR/Task Contract chưa mô tả rõ trạng thái lỗi & khôi phục."
                )
            elif not has_test_files:
                lifecycle_risks.append(
                    f"ART-1 ({tag}): Cần ít nhất 1 task sở hữu file test thực tế để kiểm chứng luồng `{tag}`."
                )
    if lifecycle_risks:
        warnings.extend(lifecycle_risks)

    # Compute overall score & status
    penalty = len(critical_findings) * 25 + len(warnings) * 6
    score = max(0, min(100, 100 - penalty))
    if critical_findings:
        status = "fail"
    elif warnings:
        status = "warn"
    else:
        status = "pass"

    md_lines = [
        f"### Spec-Kit Cross-Artifact Analysis (`{status.upper()}` · {score}/100 · Preset `{eff_preset}`)",
        f"- **FR Traceability**: {len(expected_frs) - len(fr_uncovered)}/{len(expected_frs)} FR ánh xạ sang Task · {ac_covered_estimate}/{ac_total} AC có task đảm nhận.",
    ]
    if critical_findings:
        md_lines.append("- **Lỗi chặn (Critical)**:")
        for c in critical_findings:
            md_lines.append(f"  - ❌ {c}")
    if warnings:
        md_lines.append("- **Cảnh báo nhất quán & Hiến pháp (Warnings)**:")
        for w in warnings[:8]:
            md_lines.append(f"  - ⚠️ {w}")
    if not critical_findings and not warnings:
        md_lines.append("- ✅ Spec ↔ ADR ↔ Interface ↔ Task Plan nhất quán 100% và tuân thủ Hiến pháp Studio.")

    return {
        "status": status,
        "score": score,
        "preset": eff_preset,
        "fr_total": len(expected_frs),
        "fr_uncovered": sorted(fr_uncovered),
        "ac_total": ac_total,
        "ac_covered_estimate": ac_covered_estimate,
        "critical_findings": critical_findings,
        "warnings": warnings,
        "lifecycle_risks": lifecycle_risks,
        "ambiguity_hits": ambiguity_hits,
        "constitution_violations": constitution_violations,
        "ac_matrix": ac_matrix,
        "markdown_report": "\n".join(md_lines),
    }


def evaluate_qa_convergence(
    requirement_data: dict[str, Any] | None,
    qa_res_dict: dict[str, Any] | None,
    *,
    sandbox_ok: bool,
    adversarial_ok: bool,
    browser_ok: bool,
    visual_ok: bool,
    bug_list: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Deterministic 0-token Spec-Kit `/speckit-converge` gate for QA."""
    req_data = requirement_data or {}
    qa_data = qa_res_dict or {}
    bugs = list(bug_list or [])

    reqs = [r for r in (req_data.get("requirements") or []) if isinstance(r, dict) and r.get("id")]
    expected_frs = {str(r["id"]) for r in reqs}
    fr_checks = [c for c in (qa_data.get("fr_checks") or []) if isinstance(c, dict) and c.get("fr_id")]

    def _is_fr_pass(item: dict[str, Any]) -> bool:
        if "status" in item:
            return str(item.get("status") or "").strip().lower() == "pass"
        return bool(item.get("passed"))

    checked_map = {str(c["fr_id"]): _is_fr_pass(c) for c in fr_checks}

    missing_frs = sorted(expected_frs - set(checked_map.keys())) if expected_frs else []
    failed_frs = sorted(fr for fr, ok in checked_map.items() if (not ok) and (not expected_frs or fr in expected_frs))
    blocking_bugs = [b for b in bugs if str(b.get("severity", "")).lower() in ("critical", "high")]

    blocking_reasons: list[str] = []
    warnings: list[str] = []

    if not sandbox_ok:
        blocking_reasons.append("Kiểm thử tự động trong Docker Sandbox thất bại.")
    if not adversarial_ok:
        blocking_reasons.append("Kiểm thử phản biện (Adversarial QA) phát hiện lỗi.")
    if not browser_ok:
        blocking_reasons.append("Kiểm thử trình duyệt (Browser QA) phát hiện lỗi.")
    if not visual_ok:
        blocking_reasons.append("Chấm điểm thẩm mỹ UI/UX chưa đạt ngưỡng.")
    if blocking_bugs:
        blocking_reasons.append(f"Còn {len(blocking_bugs)} lỗi mức critical/high chưa được sửa.")
    if failed_frs:
        blocking_reasons.append(f"FR kiểm thử chưa đạt: {', '.join(failed_frs)}")
    if missing_frs:
        if len(expected_frs) > 0 and len(missing_frs) / len(expected_frs) > 0.25:
            blocking_reasons.append(
                f"QA bỏ sót kiểm tra >25% yêu cầu BA ({len(missing_frs)}/{len(expected_frs)} FR): {', '.join(missing_frs[:8])}"
            )
        else:
            warnings.append(f"QA chưa ghi kết quả tường minh cho FR: {', '.join(missing_frs[:6])}")

    # Check if stateful lifecycle requirements have negative/edge-case test evidence
    req_blob = json.dumps(reqs, ensure_ascii=False)
    qa_evidence_blob = json.dumps(fr_checks, ensure_ascii=False) + " " + str(qa_data.get("summary") or "")
    for tag, req_pat, design_pat in _LIFECYCLE_PATTERNS:
        if req_pat.search(req_blob) and not design_pat.search(qa_evidence_blob):
            warnings.append(
                f"ART-1 ({tag}): Chưa thấy bằng chứng QA test rõ nhánh lỗi/khôi phục cho `{tag}`."
            )

    if not blocking_reasons:
        verdict = "Converged"
    elif (not sandbox_ok) or len(blocking_bugs) >= 3:
        verdict = "Blocked"
    else:
        verdict = "Needs-Work"

    fr_passed = sum(1 for fr in expected_frs if checked_map.get(fr) is True) if expected_frs else sum(
        1 for ok in checked_map.values() if ok
    )
    fr_total = len(expected_frs) if expected_frs else len(checked_map)

    summary = (
        f"Spec-Kit Convergence: **{verdict}** ({fr_passed}/{fr_total} FR đạt"
        + (f", thiếu {len(missing_frs)} FR" if missing_frs else "")
        + (f", {len(blocking_reasons)} lý do chặn" if blocking_reasons else "")
        + ")"
    )
    return {
        "verdict": verdict,
        "converged": verdict == "Converged",
        "fr_total": fr_total,
        "fr_passed": fr_passed,
        "missing_frs": missing_frs,
        "failed_frs": failed_frs,
        "blocking_reasons": blocking_reasons,
        "warnings": warnings,
        "summary": summary,
    }


def sanitize_bug_slug(raw: str, fallback: str = "bugfix") -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (raw or "").strip().lower()).strip("-")
    return (slug[:48].strip("-")) or fallback


def build_standalone_bugfix_brief(
    symptom: str,
    *,
    slug: str,
    severity: str = "high",
    repro_steps: str = "",
    expected: str = "",
    actual: str = "",
    affected_files: list[str] | None = None,
    stack_id: str | None = "",
) -> str:
    """Build Spec-Kit 3-step standalone bugfix instructions (bug-assess -> bug-fix -> bug-test)."""
    eff_preset = resolve_preset(stack_id)
    lines = [
        f"## 🩺 SPEC-KIT STANDALONE BUGFIX PROTOCOL (slug: `{slug}` · severity: `{severity}` · preset: `{eff_preset}`)",
        f"- **Triệu chứng thực tế (Symptom)**: {symptom.strip()}",
    ]
    if repro_steps.strip():
        lines.append(f"- **Cách tái hiện**: {repro_steps.strip()}")
    if expected.strip():
        lines.append(f"- **Kỳ vọng**: {expected.strip()}")
    if actual.strip():
        lines.append(f"- **Thực tế**: {actual.strip()}")
    if affected_files:
        lines.append(f"- **Gợi ý file liên quan**: {', '.join(affected_files)}")
    lines.extend(
        [
            "",
            "BẮT BUỘC thực hiện đủ 3 bước kỷ luật Spec-Kit:",
            "1. **BUG-ASSESS (Truy tận gốc)**: Đọc mã nguồn thật để xác định nguyên nhân gốc VÀ kiểm tra các lỗi kéo theo (vd: constraint SQLite/UNIQUE, dialog đóng sớm, timeout, stale flags).",
            "2. **BUG-TEST (Tái hiện bằng Regression Test thật)**: Viết/bổ sung test tái hiện đúng trạng thái lỗi thật (cấm mock bỏ qua trạng thái lỗi theo ART-1).",
            "3. **BUG-FIX & VERIFY**: Sửa gọn đúng phạm vi, chạy sạch toàn bộ lệnh kiểm thử trong Sandbox (exit 0) và tóm tắt rõ root cause + test đã thêm.",
        ]
    )
    return "\n".join(lines)


def write_bugfix_verdict(
    workspace_dir: Path | str,
    *,
    slug: str,
    symptom: str,
    verdict: str,
    commit_sha: str,
    changed_files: list[str],
    sandbox_passed: bool,
    summary: str,
    regression_tests: list[str] | None = None,
) -> dict[str, Any]:
    """Persist Spec-Kit bug report + structured verdict under `<workspace>/.specify/bugs/<slug>/`."""
    safe_slug = sanitize_bug_slug(slug)
    bug_dir = Path(workspace_dir) / ".specify" / "bugs" / safe_slug
    bug_dir.mkdir(parents=True, exist_ok=True)
    reg_tests = list(regression_tests or [])
    record = {
        "slug": safe_slug,
        "symptom": symptom,
        "verdict": verdict,
        "sandbox_passed": bool(sandbox_passed),
        "commit_sha": commit_sha,
        "changed_files": list(changed_files),
        "regression_tests": reg_tests,
        "summary": summary,
        "recorded_at": datetime.now(timezone.utc).isoformat(),
    }
    (bug_dir / "verdict.json").write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    report_md = "\n".join(
        [
            f"# Bugfix Report · `{safe_slug}`",
            "",
            f"- **Verdict**: `{verdict}`",
            f"- **Sandbox Verify**: `{'PASS' if sandbox_passed else 'FAIL'}`",
            f"- **Commit**: `{commit_sha}`",
            f"- **Symptom**: {symptom}",
            f"- **Regression Tests**: {', '.join(reg_tests) if reg_tests else '(none detected)'}",
            f"- **Changed Files**: {', '.join(changed_files) if changed_files else '(none)'}",
            "",
            "## Summary",
            summary.strip() or "(no summary)",
            "",
        ]
    )
    (bug_dir / "report.md").write_text(report_md, encoding="utf-8")
    return record


def list_bugfix_reports(workspace_dir: Path | str | None) -> list[dict[str, Any]]:
    if not workspace_dir:
        return []
    bugs_root = Path(workspace_dir) / ".specify" / "bugs"
    if not bugs_root.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for verdict_file in sorted(bugs_root.glob("*/verdict.json")):
        try:
            out.append(json.loads(verdict_file.read_text(encoding="utf-8")))
        except Exception:
            continue
    out.sort(key=lambda x: str(x.get("recorded_at") or ""), reverse=True)
    return out
