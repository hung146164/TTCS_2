"""
Domain: 0-Token Deterministic Micro-Gates, PreMerge Path/Protected Guard, Surgical Error Slicer & Failure Distiller.
Public: DEFAULT_PROTECTED_PATHS, SACRED_PROTECTED_PATHS, AUTO_HEALABLE_PROTECTED_PATHS,
        find_protected_path_conflicts, classify_protected_hits,
        check_pre_merge_paths, run_static_micro_gates, slice_sandbox_error, distill_failure_summary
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

SACRED_PROTECTED_PATHS = (
    "tests_contract/*",
    "tests_qa_adversarial/*",
    "test/contract_*",
    ".github/*",
)

AUTO_HEALABLE_PROTECTED_PATHS = (
    "pytest.ini",
)

_HARD_STUB_PATTERNS = [
    (re.compile(r"\braise\s+NotImplementedError\b"), "Còn `raise NotImplementedError` chưa hoàn thiện"),
    (re.compile(r"\bthrow\s+UnimplementedError\b"), "Còn `throw UnimplementedError` chưa hoàn thiện"),
]
_TODO_PATTERN = re.compile(r"(?:#|//)\s*TODO\b", re.I)
_FLUTTER_WEB_ONLY_IMPORT = re.compile(r"""^\s*import\s+['"](?:dart:html|dart:js_interop|dart:js|package:web/)""", re.M)
_ANDROID_HARDCODED_OFFLINE_STT = re.compile(
    r"(?:EXTRA_PREFER_OFFLINE\s*,\s*true\b|preferOffline[\"']?\s*\)?\s*(?:\?:|=)\s*true\b)",
    re.I,
)
_WEB_SPEECH_RECOGNITION_RE = re.compile(r"(?:webkitSpeechRecognition|SpeechRecognition)", re.I)
_WEB_SPEECH_ONEND_RE = re.compile(r"(?:['\"]onend['\"]|\.onend\b|addEventListener\s*\(\s*['\"]end['\"])", re.I)

# Sweet-Spot Anti-God-File & 1-Way Flow Architecture Guard constants (0-token)
GOD_FILE_WARN_LINES = 400
GOD_FILE_HARD_LIMIT_LINES = 650
_JUNK_DRAWER_STEMS = frozenset({"utils", "util", "helpers", "helper", "misc", "common", "stuff"})
_SHARED_IMPORTS_FEATURES_RE = re.compile(
    r"(?:^\s*(?:from|import)\s+(?:[A-Za-z0-9_.]+\.)?features\b|"
    r"^\s*import\s+['\"][^'\"]*/features/|"
    r"require\(\s*['\"][^'\"]*/features/)",
    re.M,
)

# 0-token Product Craft Guards: Zero-Tofu glyphs & Dead Production CTA toasts
_BROKEN_GLYPH_RE = re.compile(r"[\uFFFD\u25A1\u25A0□]")
_DIGIT_ENDASH_TOFU_RE = re.compile(r"\d[\u2013\u2014]\d")
_DEAD_PRODUCTION_CTA_RE = re.compile(
    r"(?:chưa\s+(?:sẵn\s+sàng|khả\s+dụng)\s+trên\s+(?:môi\s+trường|nền\s+tảng)\s+này|"
    r"tính\s+năng\s+(?:đang\s+phát\s+triển|sắp\s+ra\s+mắt)|"
    r"feature\s+not\s+available\s+on\s+this\s+(?:environment|platform))",
    re.I,
)

# 0-token Ratchet OS Guards (#11-#17 forged from real-device & Play Production battle scars)
_CLOUD_ARCHIVE_DECODE_BYTES_RE = re.compile(r"\b(?:BZip2Decoder|TarDecoder)\s*\(\s*\)\s*\.decodeBytes\b")
_CLOUD_STREAMING_DECODE_RE = re.compile(r"\b(?:InputFileStream|OutputFileStream|decodeBuffer)\b")
_ADMOB_OVERSIZED_BANNER_RE = re.compile(r"\bgetLargeAnchoredAdaptiveBannerAdSize\b")
_REWARDED_SHORT_TIMEOUT_RE = re.compile(r"\.timeout\s*\(\s*(?:const\s+)?Duration\s*\(\s*seconds\s*:\s*(\d+)\s*\)")
_BOOT_UNAWAITED_WARMUP_RE = re.compile(r"\bunawaited\s*\([^)]*\.warmUp\s*\(")
_SHERPA_NATIVE_CALL_RE = re.compile(r"(?:\.acceptWaveform\s*\(|recognizer!?\.decode\s*\()")
_SHERPA_INPUT_GUARD_RE = re.compile(r"(?:prepareSafeModelInput|minSamples|3200|4000|4800|8000)")
_PARALLAX_WRAP_STUTTER_RE = re.compile(
    r"(?:shift|scrollOffset)\s*=\s*\(\s*runPhase\s*/\s*\(\s*2\s*\*\s*pi\s*\)\s*\)\s*\*",
    re.I,
)


def _norm_rel(path: str) -> str:
    """Normalize a workspace-relative path without stripping leading dots from dotfiles like `.github/`."""
    s = str(path or "").strip().replace("\\", "/")
    while s.startswith("./"):
        s = s[2:]
    return s.lstrip("/")


def _match_glob(rel_path: str, pattern: str) -> bool:
    pat = _norm_rel(pattern)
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


def find_protected_path_conflicts(
    paths: list[str],
    protected_paths: tuple[str, ...] = DEFAULT_PROTECTED_PATHS,
) -> list[str]:
    """Return unique normalized paths matching any protected glob pattern."""
    conflicts: list[str] = []
    seen: set[str] = set()
    for raw in paths or []:
        rel = _norm_rel(raw)
        if not rel or rel in seen:
            continue
        if any(_match_glob(rel, p) for p in protected_paths):
            seen.add(rel)
            conflicts.append(rel)
    return conflicts


def classify_protected_hits(protected_hits: list[str]) -> tuple[list[str], list[str]]:
    """Split protected hits into (sacred_hits, healable_hits). Unknown custom entries default to sacred."""
    sacred: list[str] = []
    healable: list[str] = []
    seen_s: set[str] = set()
    seen_h: set[str] = set()
    for raw in protected_hits or []:
        rel = _norm_rel(raw)
        if not rel:
            continue
        is_sacred = any(_match_glob(rel, p) for p in SACRED_PROTECTED_PATHS)
        is_healable = any(_match_glob(rel, p) for p in AUTO_HEALABLE_PROTECTED_PATHS)
        if is_sacred or not is_healable:
            if rel not in seen_s:
                seen_s.add(rel)
                sacred.append(rel)
        else:
            if rel not in seen_h:
                seen_h.add(rel)
                healable.append(rel)
    return sacred, healable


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
        "requirements.lock",
        "package.json",
        "package-lock.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        "pyproject.toml",
        "poetry.lock",
        ".env.example",
        "pubspec.yaml",
        "pubspec.lock",
        ".flutter-plugins",
        ".flutter-plugins-dependencies",
        ".metadata",
        "tool/fetch_models.sh",
        "assets/models/*",
        "packages/*",
        "vendor_plugins/*",
        "android/app/src/main/AndroidManifest.xml",
        "web/manifest.json",
    ]

    for raw in changed_files or []:
        rel = _norm_rel(raw)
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
    is_bugfix: bool = False,
) -> dict[str, Any]:
    """
    Fast (<0.1s, 0 LLM tokens) mechanical checks on changed files:
    - Hard violations: Python SyntaxError, NotImplementedError/UnimplementedError, empty/stub HTML (<180 bytes),
      God File (>650 LOC on non-bugfix source files), reverse `shared/ -> features/` dependency.
    - Non-blocking warnings: TODO comments, >400 LOC soft warning, generic `utils/helpers/misc` naming,
      Flutter web-only import heuristic.
    """
    violations: list[str] = []
    warnings: list[str] = []
    checked = 0

    for rel in changed_files or []:
        norm = _norm_rel(rel)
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

        # 5. Android SpeechRecognizer hardcoded EXTRA_PREFER_OFFLINE=true guard (fails on real devices without offline pack)
        if not is_test and low.endswith((".kt", ".java", ".dart")) and "speech" in (low + " " + txt[:1500].lower()):
            m_off = _ANDROID_HARDCODED_OFFLINE_STT.search(txt)
            if m_off:
                lineno = txt[: m_off.start()].count("\n") + 1
                violations.append(
                    f"`{norm}:{lineno}`: Đang ép cứng `EXTRA_PREFER_OFFLINE = true` / `preferOffline = true` cho SpeechRecognizer "
                    "(lỗi nhận dạng trên máy Android chưa tải gói offline tiếng Việt) — hãy đổi mặc định thành `false`."
                )

        # 6. Web Speech API missing `onend` handler guard (causes permanent stuck 'Đang nghe' lockup in Chrome)
        if not is_test and low.endswith((".dart", ".js", ".ts", ".tsx")) and _WEB_SPEECH_RECOGNITION_RE.search(txt):
            if ("onresult" in txt or "onerror" in txt) and not _WEB_SPEECH_ONEND_RE.search(txt):
                violations.append(
                    f"`{norm}`: Dùng Web Speech API (`SpeechRecognition`) nhưng thiếu handler `onend` — "
                    "khi trình duyệt tự ngắt mic sau lúc im lặng UI sẽ bị kẹt cứng ở trạng thái 'Đang nghe'."
                )

        # 7. Synthetic 1-syllable toy dataset guard (blocks `na, ná, nà, nạ` combinatorial spam in assets/*.json)
        if not is_test and low.endswith(".json") and ("assets/" in low or "sentence" in low or "phrase" in low):
            try:
                import json as _json

                parsed = _json.loads(txt)
                items = parsed.get("items") if isinstance(parsed, dict) else (parsed if isinstance(parsed, list) else None)
                if isinstance(items, list) and len(items) >= 50:
                    texts = [
                        str(it.get("text") or it.get("sentence") or it.get("phrase") or "").strip()
                        for it in items
                        if isinstance(it, dict)
                    ]
                    texts = [t for t in texts if t]
                    if len(texts) >= 50:
                        single_word_ratio = sum(1 for t in texts if len(t.split()) == 1) / len(texts)
                        if single_word_ratio >= 0.35:
                            violations.append(
                                f"`{norm}`: Bộ dữ liệu có {int(single_word_ratio * 100)}% ({sum(1 for t in texts if len(t.split()) == 1)}/{len(texts)}) "
                                "mục chỉ dài 1 tiếng đơn (dấu hiệu sinh tổ hợp âm tiết vô nghĩa như `na, ná, nà`). "
                                "Hãy dùng cụm từ / câu có nghĩa tự nhiên (2–5 tiếng) để Speech-to-Text nhận chính xác và chơi hay!"
                            )
            except Exception:
                pass

        # 8. Sweet-Spot Anti-God-File & 1-Way Flow Architecture Guard (0-token)
        is_code_src = low.endswith((".py", ".dart", ".js", ".ts", ".jsx", ".tsx", ".kt", ".java", ".swift"))
        is_generated = low.endswith((".g.dart", ".freezed.dart", ".min.js", ".generated.ts")) or "migrations/" in low
        if is_code_src and not is_test and not is_generated:
            line_count = txt.count("\n") + 1
            if line_count > GOD_FILE_HARD_LIMIT_LINES and not is_bugfix:
                violations.append(
                    f"`{norm}`: God File quá lớn ({line_count} dòng > ngưỡng {GOD_FILE_HARD_LIMIT_LINES}) — "
                    "hãy tách thành các module rõ vai trò (≤ 350 dòng/file) theo dòng chảy (UI / Service / Domain / Repo) "
                    "và cập nhật `PROJECT_MAP.md`."
                )
            elif line_count > GOD_FILE_WARN_LINES:
                warnings.append(
                    f"`{norm}`: File đang phình lớn ({line_count} dòng > {GOD_FILE_WARN_LINES}) — cân nhắc tách trách nhiệm."
                )

            stem = Path(low).stem
            if stem in _JUNK_DRAWER_STEMS:
                warnings.append(
                    f"`{norm}`: Tên file chung chung (`{stem}`) dễ biến thành bãi rác God File — nên đặt tên theo nghiệp vụ cụ thể."
                )

            if (low.startswith("shared/") or "/shared/" in low) and _SHARED_IMPORTS_FEATURES_RE.search(txt):
                violations.append(
                    f"`{norm}`: Vi phạm dòng chảy 1 chiều — module trong `shared/` KHÔNG được import ngược lên `features/`."
                )

        # 9. Zero-Tofu & Broken Glyph Guard (catches `▯` / `\uFFFD` & Flutter en-dash range `2–5` tofu risk)
        if not is_test and low.endswith((".dart", ".kt", ".java", ".ts", ".tsx", ".js", ".jsx", ".html")):
            m_tofu = _BROKEN_GLYPH_RE.search(txt)
            if m_tofu:
                lineno = txt[: m_tofu.start()].count("\n") + 1
                violations.append(
                    f"`{norm}:{lineno}`: Phát hiện ký tự lỗi font/tofu (`{m_tofu.group(0)}`) trong giao diện — hãy thay bằng ký tự chuẩn."
                )
            if supports_flutter and low.endswith(".dart"):
                m_dash = _DIGIT_ENDASH_TOFU_RE.search(txt)
                if m_dash:
                    lineno = txt[: m_dash.start()].count("\n") + 1
                    warnings.append(
                        f"`{norm}:{lineno}`: Dãy số dùng dấu gạch nối Unicode (`{m_dash.group(0)}`) dễ hiển thị thành ô vuông `▯` trên một số font Android — nên dùng dấu `-` ASCII."
                    )

        # 10. Dead / Unwired Production CTA Guard (blocks placeholder 'chưa sẵn sàng' user-facing buttons)
        if not is_test and low.endswith((".dart", ".kt", ".java", ".ts", ".tsx", ".js", ".jsx")):
            m_dead = _DEAD_PRODUCTION_CTA_RE.search(txt)
            if m_dead:
                lineno = txt[: m_dead.start()].count("\n") + 1
                violations.append(
                    f"`{norm}:{lineno}`: Phát hiện nút/CTA chết (`{m_dead.group(0)}`) — bản sản phẩm phải nối chức năng thật (hoặc ẩn/đổi sang mở khóa bằng Sao/Rewarded Ad), không để thông báo chết gây 1★!"
                )

        # 11. Cloud Archive OOM Guard (blocks in-memory BZip2/Tar decodeBytes on downloaded cloud packs)
        if not is_test and low.endswith(".dart") and any(k in low for k in ("cloud", "cache", "download", "model")):
            m_oom = _CLOUD_ARCHIVE_DECODE_BYTES_RE.search(txt)
            if m_oom and not _CLOUD_STREAMING_DECODE_RE.search(txt):
                lineno = txt[: m_oom.start()].count("\n") + 1
                violations.append(
                    f"`{norm}:{lineno}`: [GATE-11] Giải nén file Cloud bằng `{m_oom.group(0)}` tốn ~230 MB RAM dễ OOM trên máy 3-4 GB — "
                    "bắt buộc dùng giải nén Stream (`InputFileStream` + `OutputFileStream`)."
                )

        # 12. AdMob Oversized Banner Guard (blocks 100dp getLargeAnchoredAdaptiveBannerAdSize)
        if not is_test and low.endswith(".dart"):
            m_ban = _ADMOB_OVERSIZED_BANNER_RE.search(txt)
            if m_ban:
                lineno = txt[: m_ban.start()].count("\n") + 1
                violations.append(
                    f"`{norm}:{lineno}`: [GATE-12] Dùng Banner cỡ lớn 100dp (`getLargeAnchoredAdaptiveBannerAdSize`) gây che sân chơi — "
                    "hãy đổi sang `getCurrentOrientationAnchoredAdaptiveBannerAdSize` (~50-60dp) hoặc `AdSize.banner`."
                )

        # 13. Rewarded Ad Short Timeout Guard (prevents dropping x2 rewards on 60s+ multi-stage video ads)
        if not is_test and low.endswith(".dart") and ("showRewarded" in txt or "RewardedAd" in txt):
            for m_to in _REWARDED_SHORT_TIMEOUT_RE.finditer(txt):
                secs = int(m_to.group(1))
                if secs < 120:
                    lineno = txt[: m_to.start()].count("\n") + 1
                    violations.append(
                        f"`{norm}:{lineno}`: [GATE-13] Timeout `showRewarded` quá ngắn ({secs}s < 120s) sẽ làm hụt thưởng trên quảng cáo video >60s — "
                        "hãy đặt tối thiểu `Duration(seconds: 180)`."
                    )
                    break

        # 14. Boot AI Unawaited WarmUp Guard (blocks unlocking Lobby before AI finishes loading into RAM)
        if not is_test and low.endswith(".dart") and ("boot" in low or "intro" in low) and "loading" in low:
            m_wu = _BOOT_UNAWAITED_WARMUP_RE.search(txt)
            if m_wu:
                lineno = txt[: m_wu.start()].count("\n") + 1
                violations.append(
                    f"`{norm}:{lineno}`: [GATE-14] Không được gọi `unawaited(...warmUp())` trong màn hình Boot Loading — "
                    "phải `await recognizer.warmUp()` xong 100% rồi mới gọi `onReady()` mở Lobby."
                )

        # 15. Native ONNX / Sherpa Short-Input SIGABRT Guard (blocks uncaught C++ Ort::Exception {2,39})
        if not is_test and low.endswith(".dart") and "sherpa_onnx" in txt and _SHERPA_NATIVE_CALL_RE.search(txt):
            if not _SHERPA_INPUT_GUARD_RE.search(txt):
                violations.append(
                    f"`{norm}`: [GATE-15] Gọi `sherpa_onnx` native (`acceptWaveform`/`decode`) nhưng thiếu lớp lọc độ dài tối thiểu & zero-pad "
                    "(`prepareSafeModelInput`: chặn <3200 mẫu, đệm >=8000 mẫu, lọc NaN/Inf) — dễ crash C++ SIGABRT `Invalid input shape`!"
                )

        # 16. Android SoundPool Low-Latency SFX Guard (warns against per-tap AudioTrack allocation lag)
        if not is_test and low.endswith((".kt", ".java")) and "audio" in low and "playSfx" in txt:
            if "AudioTrack.Builder" in txt and "SoundPool" not in txt:
                warnings.append(
                    f"`{norm}`: [GATE-16] Phát SFX bằng tạo mới `AudioTrack.Builder` gây trễ 80-250ms & rò rỉ track — "
                    "nên nạp sẵn file `.ogg`/`.wav` vào `android.media.SoundPool` (<15ms)."
                )

        # 17. Endless Runner Parallax `% 2π` Wrap Stutter Guard (blocks 0.6s background snap-back bug)
        if not is_test and low.endswith(".dart") and ("painter" in low or "scene" in low):
            m_par = _PARALLAX_WRAP_STUTTER_RE.search(txt)
            if m_par:
                lineno = txt[: m_par.start()].count("\n") + 1
                violations.append(
                    f"`{norm}:{lineno}`: [GATE-17] Tính dịch chuyển nền Parallax từ `runPhase / (2 * pi)` sẽ bị giật lùi mỗi 0.6s khi pha quay vòng — "
                    "hãy dùng `worldDistance` tăng đơn điệu với lặp liền mạch (`seamless tiling`)."
                )

    return {
        "ok": len(violations) == 0,
        "checked_files": checked,
        "violations": violations[:12],
        "warnings": warnings[:12],
        "summary": "0-token Micro-Gates PASS" if not violations else f"0-token Micro-Gates chặn {len(violations)} lỗi cơ học:\n- " + "\n- ".join(violations[:12]),
    }


_PY_TRACEBACK_FRAME_RE = re.compile(r'File\s+"([^"]+\.py)",\s+line\s+(\d+)')
_DIRECT_DIAG_RE = re.compile(r'([A-Za-z0-9_./:-]+\.(?:py|dart|js|ts|jsx|tsx))(?::|\s+)(\d+)(?::\d+)?')
_FLUTTER_COMPACT_PROGRESS_RE = re.compile(r"^\d{2}:\d{2}\s+\+\d+(?:\s+-\d+)?:")
_FLUTTER_BLOCK_HEADER_RE = re.compile(
    r"(?:The following .* was thrown|══╡\s*EXCEPTION CAUGHT|^\s*Expected:)",
    re.I,
)
_ERROR_LINE_RE = re.compile(
    r"(?:AssertionError|SyntaxError|ImportError|ModuleNotFoundError|NameError|TypeError|AttributeError|"
    r"ValueError|KeyError|RuntimeError|FAILED\s+|ERROR\s+|error\s+•|Error:|Exception:|Expected:|Actual:|Which:|"
    r"A RenderFlex overflowed|EXCEPTION CAUGHT|\[E\]|Failing tests:|"
    r"The following .* was thrown|Some tests failed)",
    re.I,
)


def _resolve_workspace_file(raw_path: str, worktree_dir: Path) -> tuple[str, Path] | None:
    clean = raw_path.strip().replace("\\", "/")
    if clean.startswith("package:") and "/" in clean:
        clean = "lib/" + clean.split("/", 1)[1]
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
    clean = _norm_rel(clean)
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


def clean_raw_verify_logs_tail(logs: str, max_chars: int = 4500) -> str:
    """Strip Flutter compact progress-bar spam lines and return the last `max_chars` characters."""
    text = (logs or "").replace("\r\n", "\n").replace("\r", "\n")
    kept: list[str] = []
    for line in text.splitlines():
        s = line.strip()
        if _FLUTTER_COMPACT_PROGRESS_RE.match(s) and "[E]" not in s:
            continue
        kept.append(line)
    cleaned = "\n".join(kept).strip()
    if len(cleaned) <= max_chars:
        return cleaned
    return cleaned[-max_chars:]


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
    - For compiler/Dart/JS/pytest diagnostics: picks direct `file:line` and space-separated Dart `file.dart line:col`
      references (including `package:<pkg>/...` URIs), strips Flutter compact progress spam, and preserves full
      assertion blocks (`The following ... was thrown`, `Expected`/`Actual`/`Which`, RenderFlex overflow).
    """
    text = (logs or "").replace("\r\n", "\n").replace("\r", "\n")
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

    # 2. Direct compiler / Dart (`file.dart:12` or `file.dart 12:7` or `package:app/...`) / pytest diagnostics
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
    lines = text.splitlines()
    max_root = 36

    def _push_err(s_line: str) -> None:
        if len(root_errors) >= max_root:
            return
        trimmed = s_line.strip()[:300]
        if not trimmed or len(trimmed) < 4:
            return
        key = trimmed[:140]
        if key not in seen_err:
            seen_err.add(key)
            root_errors.append(trimmed)

    i = 0
    while i < len(lines) and len(root_errors) < max_root:
        s = lines[i].strip()
        if not s or len(s) < 4:
            i += 1
            continue
        if _FLUTTER_COMPACT_PROGRESS_RE.match(s) and "[E]" not in s:
            i += 1
            continue
        if _FLUTTER_BLOCK_HEADER_RE.search(s):
            _push_err(s)
            captured = 0
            j = i + 1
            while j < len(lines) and captured < 10 and len(root_errors) < max_root:
                ns = lines[j].strip()
                j += 1
                if not ns:
                    continue
                if _FLUTTER_COMPACT_PROGRESS_RE.match(ns) and "[E]" not in ns:
                    continue
                _push_err(ns)
                captured += 1
            i = j
            continue
        if _ERROR_LINE_RE.search(s):
            _push_err(s)
        i += 1

    if not root_errors:
        tail_lines = [
            ln.strip()
            for ln in lines
            if ln.strip() and not (_FLUTTER_COMPACT_PROGRESS_RE.match(ln.strip()) and "[E]" not in ln.strip())
        ][-12:]
        root_errors = [ln[:300] for ln in tail_lines]

    parts = ["=== LỖI GỐC ĐÃ LỌC (SURGICAL ERROR SLICE) ==="]
    parts.extend(f"- {e}" for e in root_errors)
    for sn in snippets:
        parts.append(f"\n--- {sn['file']}:{sn['line']} ---")
        parts.append(sn["excerpt"])

    return {
        "root_errors": root_errors,
        "code_snippets": snippets,
        "compact_text": "\n".join(parts)[:5000],
    }


def distill_failure_summary(logs: str, *, exit_code: int, commands: list[str]) -> str:
    """Experience Observability (Paper 2604.25850): 3-5 line root-cause failure summary."""
    text = (logs or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = [
        ln.strip()
        for ln in text.splitlines()
        if ln.strip() and not (_FLUTTER_COMPACT_PROGRESS_RE.match(ln.strip()) and "[E]" not in ln.strip())
    ]
    preferred = [
        ln[:220]
        for ln in lines
        if re.search(
            r"(?:Expected:|Actual:|Which:|A RenderFlex overflowed|The following .* was thrown|\[E\]|AssertionError|SyntaxError|error\s+•)",
            ln,
            re.I,
        )
    ]
    key_lines = preferred or [ln[:200] for ln in lines if _ERROR_LINE_RE.search(ln)]
    picked = list(dict.fromkeys(key_lines))[:5] or lines[-5:]
    cmd_str = " && ".join(commands[:3])
    head = f"Lệnh `{cmd_str}` dừng (exit {exit_code}). Nguyên nhân chính:"
    return head + "\n" + "\n".join(f"• {p}" for p in picked)
