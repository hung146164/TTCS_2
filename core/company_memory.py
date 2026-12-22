"""
Domain: Company Memory — Persistent Organizational Lessons Learned, 0-Token Top-K Retrieval & Post-Mortem Auto-Extractor.
Public: DEFAULT_SEED_LESSONS, select_relevant_lessons, format_lessons_for_prompt, extract_lesson_from_bugfix, extract_lesson_from_pr_finding
Depends: re, typing
CalledBy: core.db, core.engine.stage_architect, core.engine.stage_coding, routers.projects_routes
"""
from __future__ import annotations

import re
from typing import Any

VALID_LESSON_CATEGORIES = (
    "realtime_latency",
    "hardware_permission",
    "security",
    "ui_ux",
    "testing",
    "architecture",
    "ci_build",
    "general",
)

VALID_LESSON_SEVERITIES = ("critical", "high", "medium")

DEFAULT_SEED_LESSONS: list[dict[str, Any]] = [
    {
        "title": "Android RECORD_AUDIO phải đợi onRequestPermissionsResult, cấm bắn permission_denied khi popup đang mở",
        "stack": "flutter-mobile",
        "category": "hardware_permission",
        "severity": "critical",
        "symptom": "Lần đầu mở app xin quyền Micro, game lập tức chuyển sang chế độ bấm tay dù người dùng bấm Cho phép.",
        "root_cause": "MainActivity gọi ActivityCompat.requestPermissions rồi bắn ngay sự kiện permission_denied trước khi người dùng trả lời và không override onRequestPermissionsResult.",
        "rule": "BẮT BUỘC override onRequestPermissionsResult + cung cấp checkMicPermission/requestMicPermission; chỉ phát permission_denied khi grantResults thực sự từ chối, và tự nối tiếp thu âm ngay khi được cấp quyền.",
    },
    {
        "title": "Kiểm tra ngân sách độ trễ (Latency Budget) trước khi ghép Offline Batch ASR vào game tốc độ cao",
        "stack": "flutter-mobile",
        "category": "realtime_latency",
        "severity": "critical",
        "symptom": "App nhận dạng giọng nói bị trễ 1.5–2.5 giây sau khi dứt lời khiến nhân vật game không nhảy kịp trước chướng ngại vật.",
        "root_cause": "OfflineRecognizer giải mã theo câu hoàn chỉnh (đợi VAD im lặng 400ms + decode CPU 600–1200ms) không khớp với vòng lặp chướng ngại vật chạy liên tục 2–3 giây.",
        "rule": "Với ứng dụng/game phản hồi giọng nói thời gian thực: hoặc dùng Streaming OnlineRecognizer (trả chữ từng lát 100ms), hoặc thiết kế cơ chế game khớp độ trễ (tạm chậm/chờ đọc tại vùng mục tiêu) — TUYỆT ĐỐI không ghép batch Offline ASR với chướng ngại vật chạy đâm sầm không phanh.",
    },
    {
        "title": "Cấm dùng catch (_) nuốt lỗi nạp model/FFI và luôn có hộp thoại Test Mic / Chẩn đoán phần cứng trên Home",
        "stack": "flutter-mobile",
        "category": "hardware_permission",
        "severity": "high",
        "symptom": "Nói vào mic không có phản hồi gì trên máy thật, người dùng không biết lỗi do quyền mic, do thiếu tệp .onnx hay do ngưỡng VAD.",
        "root_cause": "Khối init model/audio dùng catch (_) nuốt exception im lặng và app không có màn hình kiểm tra phần cứng trước khi vào luồng chính.",
        "rule": "Luôn lưu & hiển thị chuỗi lastError/fallbackReason rõ ràng; với app dùng mic/camera/AI on-device, bắt buộc cung cấp nút Test phần cứng ngay trên Home (cấp quyền sớm, thanh sóng rmsDb sống, thử giải mã 1 câu và in nguyên văn + độ trễ ms).",
    },
    {
        "title": "Không ép cứng Android EXTRA_PREFER_OFFLINE=true và bắt buộc đăng ký Web Speech onend",
        "stack": "flutter-mobile",
        "category": "hardware_permission",
        "severity": "high",
        "symptom": "Android SpeechRecognizer báo lỗi ERROR_NETWORK/NO_MATCH trên máy thiếu gói ngôn ngữ offline; trình duyệt Web bị treo trạng thái đang nghe mãi.",
        "root_cause": "Ép cứng EXTRA_PREFER_OFFLINE=true trên Android và quên gán handler onend cho SpeechRecognition trên Web.",
        "rule": "Khi dùng Android SpeechRecognizer fallback, mặc định preferOffline=false và EXTRA_MAX_RESULTS=5; trên Web (*_web.dart) bắt buộc đăng ký đủ onstart, onresult, onerror và onend.",
    },
    {
        "title": "Dữ liệu học tập/ngôn ngữ phải là cụm từ tự nhiên, cấm sinh mảng 1 tiếng vô nghĩa",
        "stack": "general",
        "category": "ui_ux",
        "severity": "high",
        "symptom": "Người dùng thấy bài tập chỉ gồm các tổ hợp vô nghĩa như 'na, ná, nà' thay vì cụm từ/câu có nghĩa thực tế.",
        "root_cause": "Coding tự sinh vòng lặp tổ hợp âm tiết để nhanh đủ số lượng item trong JSON.",
        "rule": "Mọi bộ dữ liệu luyện đọc/học tập phải dùng cụm từ/câu có nghĩa tự nhiên (2–5 tiếng) gắn ngữ cảnh thực tế; cấm dữ liệu placeholder hoặc ghép tổ hợp máy móc.",
    },
    {
        "title": "Coding không tự tạo .github/workflows/*.yml và luôn dùng tool/fetch_models.sh cho trọng số >10MB",
        "stack": "general",
        "category": "ci_build",
        "severity": "medium",
        "symptom": "Task Coding bị PreMergeGate chặn vì chạm tệp được bảo vệ .github/* hoặc git push vượt giới hạn 100MB của GitHub.",
        "root_cause": "Coding viết lại file CI workflow hoặc commit thẳng file .onnx/.bin lớn vào git.",
        "rule": "KHÔNG chạm `.github/*` (Orchestrator CI tự sinh workflow và tự chạy `bash tool/fetch_models.sh`); thêm trọng số >10MB vào `.gitignore` và tải sạch qua `tool/fetch_models.sh`.",
    },
    {
        "title": "Android Release APK bắt buộc tắt R8 hoặc có proguard-rules.pro + abiFilters arm64-v8a & cấm kéo purchases_flutter thừa",
        "stack": "flutter-mobile",
        "category": "ci_build",
        "severity": "critical",
        "symptom": "APK release build xanh nhưng mở lên điện thoại thật bị crash ngay lập tức (FlutterActivity/AdMob/Billing/MethodChannel bị R8 xóa hoặc lệch ABI).",
        "root_cause": "android/app/build.gradle.kts để trống buildTypes.release (AGP 8+ tự bật R8 full-mode), thiếu proguard-rules.pro, thiếu ndk abiFilters arm64-v8a, hoặc nhét thừa purchases_flutter vào pubspec.yaml.",
        "rule": "BẮT BUỘC khai báo trong `buildTypes.release` của `android/app/build.gradle.kts`: `isMinifyEnabled = false`, `isShrinkResources = false`, `proguardFiles(getDefaultProguardFile(\"proguard-android-optimize.txt\"), \"proguard-rules.pro\")`, `ndk { abiFilters += listOf(\"arm64-v8a\") }`, tạo `android/app/proguard-rules.pro` giữ `io.flutter.**`, AdMob, Billing, DataStore và `namespace.**`; KHÔNG thêm `purchases_flutter`/`flutter_monetization_kit_revenuecat` nếu app không dùng RevenueCat.",
    },
    {
        "title": "Flutter DropdownButtonFormField bắt buộc isExpanded: true",
        "stack": "flutter-mobile",
        "category": "ui_ux",
        "severity": "high",
        "symptom": "Widget test và màn hình mobile 390px bị RenderFlex overflow ngang khi Dropdown chứa tên/nhãn dài.",
        "root_cause": "DropdownButtonFormField mặc định isExpanded=false nên Row bên trong vượt chiều rộng khung cha.",
        "rule": "Mọi DropdownButtonFormField và DropdownButton trong Flutter UI BẮT BUỘC đặt `isExpanded: true` kèm `Text(..., overflow: TextOverflow.ellipsis)` cho từng item.",
    },
    {
        "title": "Flutter ListTile/SwitchListTile trong khung nền phải bọc Material",
        "stack": "flutter-mobile",
        "category": "ui_ux",
        "severity": "high",
        "symptom": "Flutter 3.24+ nổ assertion 'ListTile background color or ink splashes may be invisible' làm fail widget test và mất hiệu ứng chạm.",
        "root_cause": "Bọc ListTile / SwitchListTile / CheckboxListTile bên trong Container/DecoratedBox có BoxDecoration(color: ...).",
        "rule": "KHÔNG bọc ListTile/SwitchListTile/CheckboxListTile trong Container(BoxDecoration(color: ...)); bắt buộc dùng `Material(color: ..., shape: RoundedRectangleBorder(...), child: ...)`.",
    },
    {
        "title": "Flutter Web kiểm tra asset tùy chọn qua AssetManifest trước khi rootBundle.load",
        "stack": "flutter-mobile",
        "category": "ci_build",
        "severity": "high",
        "symptom": "Unit test Dart VM pass nhưng mở Flutter Web Chromium bị nhiều lỗi HTTP 404 Console khi dò asset audio/image chưa đóng gói.",
        "root_cause": "Gọi thẳng `rootBundle.load(path)` để dò file tồn tại khiến trình duyệt Web phát HTTP fetch 404.",
        "rule": "Khi kiểm tra asset tùy chọn (audio/image fallback), BẮT BUỘC đọc danh sách asset từ `AssetManifest.loadFromAssetBundle(rootBundle)` trước khi gọi `rootBundle.load(path)`.",
    },
]

_WORD_RE = re.compile(r"[a-zA-Z0-9_\u00C0-\u024F\u1E00-\u1EFF]{2,}", re.UNICODE)

_SEVERITY_WEIGHT = {"critical": 4.0, "high": 2.5, "medium": 1.2}


def _tokenize(text: str) -> set[str]:
    return {m.group(0).lower() for m in _WORD_RE.finditer(text or "")}


_HARDWARE_NICHE_TOKENS = frozenset(
    {"record_audio", "mic", "micro", "microphone", "asr", "sherpa", "onnx", "stt", "vad", "speech", "speechrecognizer", "voice", "giọng", "thu"}
)


def select_relevant_lessons(
    lessons: list[dict[str, Any]],
    *,
    stack: str = "",
    product_type: str = "",
    query_text: str = "",
    limit: int = 8,
) -> list[dict[str, Any]]:
    """0-token deterministic Top-K lesson selector scored by stack match, keyword overlap, and severity.

    Ensures critical stack-wide build/UI rules are never crowded out by niche hardware/ASR lessons
    when the current project/task does not involve microphone/speech hardware.
    """
    norm_stack = (stack or "").strip().lower()
    q_tokens = _tokenize(f"{stack} {product_type} {query_text}")
    query_uses_niche_hw = bool(q_tokens & _HARDWARE_NICHE_TOKENS)
    scored: list[tuple[float, dict[str, Any]]] = []

    for item in lessons or []:
        if not item or not item.get("active", True):
            continue
        item_stack = str(item.get("stack") or "general").strip().lower()
        # Exclude lessons dedicated to an unrelated stack
        if item_stack not in ("", "general", "all") and norm_stack and item_stack != norm_stack:
            if not (
                (norm_stack == "fullstack-py-node" and item_stack in ("python-fastapi", "node-react-vite"))
                or (item_stack in norm_stack)
            ):
                continue

        sev = str(item.get("severity") or "medium").lower()
        cat = str(item.get("category") or "general").lower()
        score = _SEVERITY_WEIGHT.get(sev, 1.0)
        if item_stack == norm_stack and norm_stack:
            score += 5.0
        elif item_stack in ("general", "all", ""):
            score += 1.5

        lesson_tokens = _tokenize(
            " ".join(
                str(item.get(k) or "")
                for k in ("title", "category", "symptom", "root_cause", "rule")
            )
        )
        overlap = len(q_tokens & lesson_tokens)
        score += min(overlap, 10) * 1.4

        # Down-rank niche mic/ASR hardware lessons on projects that do not use mic/voice
        # so universal ci_build & ui_ux critical rules always win the top slots!
        if not query_uses_niche_hw and (cat in ("hardware_permission", "realtime_latency") or bool(lesson_tokens & _HARDWARE_NICHE_TOKENS)):
            score -= 6.5
        elif item_stack == norm_stack and cat in ("ci_build", "ui_ux") and sev in ("critical", "high"):
            score += 2.5

        # Slight boost for proven recurring lessons
        score += min(int(item.get("times_applied") or 0), 20) * 0.05
        scored.append((score, item))

    scored.sort(key=lambda pair: (-pair[0], str(pair[1].get("id") or "")))
    return [item for _, item in scored[: max(1, min(limit, 12))]]


def format_lessons_for_prompt(lessons: list[dict[str, Any]], *, max_chars: int = 3600) -> str:
    """Format selected Company Memory lessons into a compact, actionable block for Architect/Coding/Review prompts."""
    if not lessons:
        return ""
    lines = [
        "=== BỘ NHỚ CÔNG TY (BÀI HỌC THỰC CHIẾN TỪ CÁC DỰ ÁN TRƯỚC — BẮT BUỘC TUÂN THỦ) ===",
    ]
    used = len(lines[0])
    for idx, item in enumerate(lessons, start=1):
        sev = str(item.get("severity") or "high").upper()
        cat = str(item.get("category") or "general")
        title = str(item.get("title") or "").strip()
        rule = str(item.get("rule") or "").strip()
        entry = f"{idx}. [{sev} · {cat}] {title}\n   → Quy tắc bắt buộc: {rule}"
        if used + len(entry) + 2 > max_chars and idx > 1:
            break
        lines.append(entry)
        used += len(entry) + 2
    return "\n".join(lines)


def _infer_category(text: str) -> str:
    low = (text or "").lower()
    if any(k in low for k in ("delay", "latency", "trễ", "realtime", "stream", "vad", "fps", "isolate")):
        return "realtime_latency"
    if any(k in low for k in ("permission", "quyền", "mic", "audio", "camera", "speech", "android", "onend")):
        return "hardware_permission"
    if any(k in low for k in ("auth", "token", "secret", "xss", "sql", "csrf", "security", "bảo mật", "password")):
        return "security"
    if any(k in low for k in ("ci", "github", "apk", "gradle", "docker", "build", "pubspec", "workflow")):
        return "ci_build"
    if any(k in low for k in ("ui", "ux", "layout", "overflow", "modal", "dialog", "css", "màn hình", "nút")):
        return "ui_ux"
    if any(k in low for k in ("test", "pytest", "assert", "mock", "widget")):
        return "testing"
    return "architecture"


def extract_lesson_from_bugfix(
    *,
    stack: str,
    title: str,
    instruction: str,
    files_changed: list[str] | None = None,
    source_project_id: str = "",
    source_job_id: str = "",
) -> dict[str, Any] | None:
    """0-token post-mortem lesson candidate extracted after a substantial real-world CODE-FIX succeeds."""
    clean_title = re.sub(r"\s+", " ", (title or "").strip())
    clean_instr = re.sub(r"\s+", " ", (instruction or "").strip())
    if len(clean_instr) < 40:
        return None
    # Strip boilerplate prefix from auto-generated titles
    clean_title = re.sub(r"^(?:Chỉnh sửa theo yêu cầu người dùng:\s*|Sửa lỗi[^:]*:\s*)", "", clean_title, flags=re.I).strip()
    if len(clean_title) < 12:
        clean_title = clean_instr[:110]
    clean_title = clean_title[:140]
    cat = _infer_category(f"{clean_title} {clean_instr}")
    files_note = ", ".join((files_changed or [])[:5])
    rule = clean_instr[:360] + (f" (Tệp liên quan: {files_note})" if files_note else "")
    return {
        "title": clean_title,
        "stack": (stack or "general").strip().lower() or "general",
        "category": cat,
        "severity": "high" if cat in ("hardware_permission", "realtime_latency", "security") else "medium",
        "symptom": f"Phát sinh yêu cầu sửa lỗi thực tế ở job `{source_job_id or 'CODE-FIX'}`.",
        "root_cause": clean_instr[:260],
        "rule": rule,
        "source_project_id": source_project_id,
        "source_job_id": source_job_id,
    }


def extract_lesson_from_pr_finding(
    *,
    stack: str,
    finding: dict[str, Any],
    source_project_id: str = "",
    source_job_id: str = "",
) -> dict[str, Any] | None:
    """0-token post-mortem lesson extracted when Cross-AI PR Review catches & fixes a CRITICAL defect."""
    sev = str(finding.get("severity") or "").lower()
    if sev != "critical":
        return None
    title = str(finding.get("title") or "").strip()[:140]
    detail = str(finding.get("detail") or "").strip()[:280]
    fix_hint = str(finding.get("fix_instruction") or "").strip()[:320]
    if not title or not (detail or fix_hint):
        return None
    return {
        "title": f"[PR Catch] {title}"[:140],
        "stack": (stack or "general").strip().lower() or "general",
        "category": _infer_category(f"{title} {detail} {fix_hint}"),
        "severity": "critical",
        "symptom": detail or title,
        "root_cause": detail or title,
        "rule": fix_hint or detail,
        "source_project_id": source_project_id,
        "source_job_id": source_job_id,
    }
