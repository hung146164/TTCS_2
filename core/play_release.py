"""
Domain: Google Play Release Automation Toolkit (Preflight, Keystore, Store Pack, Signed AAB CI, Play API v3 Upload/Promote/Status).
Public: run_play_preflight, generate_upload_keystore, build_store_listing_pack,
        build_play_aab_workflow_yaml, patch_android_for_play_release,
        upload_aab_to_google_play, publish_store_pack_to_google_play,
        get_google_play_app_status, promote_google_play_track,
        build_privacy_policy_html, validate_store_listing_spec
Depends: stdlib (base64, json, os, re, shutil, subprocess, time, urllib), optional PIL & cryptography
CalledBy: tools/play_release.py, tests/test_play_release.py
"""
from __future__ import annotations

import base64
import hashlib
import html
import json
import os
import re
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _enable_ipv4_only_dns() -> None:
    """Prefer IPv4 for Google API requests so networks without IPv6 routing never hang on AAAA records."""
    orig = getattr(socket, "_play_orig_getaddrinfo", None)
    if orig is not None:
        return
    socket._play_orig_getaddrinfo = socket.getaddrinfo  # type: ignore[attr-defined]

    def _ipv4_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
        return socket._play_orig_getaddrinfo(host, port, socket.AF_INET, type, proto, flags)  # type: ignore[attr-defined]

    socket.getaddrinfo = _ipv4_getaddrinfo  # type: ignore[assignment]

PLAY_TITLE_MAX = 30
PLAY_SHORT_DESC_MAX = 80
PLAY_FULL_DESC_MAX = 4000
PLAY_MIN_SDK_RECOMMENDED = 23
PLAY_TARGET_SDK_REQUIRED = 35
GOOGLE_ADMOB_TEST_APP_ID = "ca-app-pub-3940256099942544~3347511713"
VALID_PLAY_TRACKS = ("internal", "alpha", "beta", "production")

_PACKAGE_ID_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*){2,}$")
_DEFAULT_TEMPLATE_IDS = ("com.example.", "com.aiorchestrator.app_template")


def _ascii_slug(value: str, fallback: str = "app") -> str:
    import unicodedata

    text = (value or "").replace("đ", "d").replace("Đ", "D")
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", text.lower()).strip("-_")
    return slug or fallback


# ---------------------------------------------------------------------------
# STEP 1: PREFLIGHT AUDIT
# ---------------------------------------------------------------------------

def run_play_preflight(
    workspace_dir: Path,
    *,
    expected_app_id: str = "",
    expected_label: str = "",
    production_mode: bool = False,
) -> dict[str, Any]:
    """Audit a Flutter workspace against Google Play Console release requirements.

    When `production_mode=True`, enforces strict Production gates: blocks Google Test AdMob ID,
    blocks dead placeholder CTA strings ('chưa sẵn sàng') and tofu glyphs, and flags R8/DEX
    minification & Android 15 edge-to-edge readiness.
    """
    ws = Path(workspace_dir)
    checks: list[dict[str, Any]] = []

    def add_check(cid: str, title: str, status: str, detail: str, fix_hint: str = "") -> None:
        checks.append({
            "id": cid,
            "title": title,
            "status": status,  # "pass" | "warn" | "fail"
            "detail": detail,
            "fix_hint": fix_hint,
        })

    # 1. Gradle build file
    gradle_path = ws / "android/app/build.gradle.kts"
    if not gradle_path.is_file():
        gradle_path = ws / "android/app/build.gradle"
    gradle_text = gradle_path.read_text(encoding="utf-8", errors="ignore") if gradle_path.is_file() else ""

    if not gradle_text:
        add_check("gradle_exists", "Gradle Android config", "fail", "Không thấy android/app/build.gradle(.kts)")
    else:
        m_id = re.search(r'\bapplicationId\s*(?:=\s*|\s+)["\']([^"\']+)["\']', gradle_text)
        cur_id = (expected_app_id or (m_id.group(1) if m_id else "")).strip()
        if not cur_id:
            add_check("application_id", "Application ID", "fail", "Không tìm thấy applicationId trong build.gradle")
        elif any(cur_id.startswith(p) or cur_id == p for p in _DEFAULT_TEMPLATE_IDS) or re.search(r"\.v\d+$", cur_id):
            add_check(
                "application_id",
                "Application ID riêng cho Google Play",
                "warn",
                f"Đang dùng `{cur_id}` (mã mẫu/dev). Cần đổi sang mã riêng cố định khi đẩy CH Play.",
                "Truyền `--app-id com.tenstudio.tenapp` ở bước build-aab.",
            )
        elif not _PACKAGE_ID_RE.fullmatch(cur_id):
            add_check(
                "application_id",
                "Application ID",
                "fail",
                f"`{cur_id}` không đúng định dạng reverse-domain (vd: com.hungstudio.tet2027).",
            )
        else:
            add_check("application_id", "Application ID", "pass", f"Hợp lệ: `{cur_id}`")

        m_min = re.search(r"minSdk\s*=\s*(?:maxOf\([^,]+,\s*(\d+)\)|(\d+))", gradle_text)
        min_sdk = int(m_min.group(1) or m_min.group(2)) if m_min else 0
        if min_sdk >= PLAY_MIN_SDK_RECOMMENDED:
            add_check("min_sdk", "minSdk >= 23", "pass", f"minSdk = {min_sdk}")
        else:
            add_check("min_sdk", "minSdk >= 23", "warn", f"minSdk chưa rõ hoặc < 23 (tìm thấy: {min_sdk or 'mặc định'})")

        has_release_signing = "key.properties" in gradle_text or "PLAY_KEYSTORE" in gradle_text
        if has_release_signing:
            add_check("release_signing", "Ký số Release Keystore", "pass", "Gradle đã đọc cấu hình ký số release.")
        else:
            add_check(
                "release_signing",
                "Ký số Release Keystore",
                "warn",
                "Gradle đang dùng `signingConfigs.debug` (Google Play sẽ từ chối bản debug-signed).",
                "Bước `build-aab` sẽ tự động chèn signingConfigs.release từ GitHub Secrets.",
            )

    # 2. AndroidManifest.xml
    manifest_path = ws / "android/app/src/main/AndroidManifest.xml"
    manifest_text = manifest_path.read_text(encoding="utf-8", errors="ignore") if manifest_path.is_file() else ""
    if not manifest_text:
        add_check("manifest", "AndroidManifest.xml", "fail", "Thiếu android/app/src/main/AndroidManifest.xml")
    else:
        m_lbl = re.search(r'android:label="([^"]+)"', manifest_text)
        cur_lbl = (expected_label or (m_lbl.group(1) if m_lbl else "")).strip()
        if not cur_lbl or re.search(r"\(v\d+\)$", cur_lbl):
            add_check(
                "app_label",
                "Tên hiển thị (android:label)",
                "warn",
                f"Tên hiện tại `{cur_lbl}` còn hậu tố test.",
                "Truyền `--label` sạch ở bước build-aab.",
            )
        else:
            add_check("app_label", "Tên hiển thị (android:label)", "pass", f"`{cur_lbl}`")

        has_inet = "android.permission.INTERNET" in manifest_text
        add_check(
            "internet_perm",
            "Quyền INTERNET",
            "pass" if has_inet else "fail",
            "Đã khai báo INTERNET" if has_inet else "Thiếu quyền android.permission.INTERNET",
        )

        m_admob = re.search(
            r'com\.google\.android\.gms\.ads\.APPLICATION_ID"\s+android:value="([^"]+)"',
            manifest_text,
        )
        if m_admob:
            admob_val = m_admob.group(1)
            if admob_val == GOOGLE_ADMOB_TEST_APP_ID:
                add_check(
                    "admob_app_id",
                    "Google AdMob App ID",
                    "fail" if production_mode else "warn",
                    (
                        "CHẶN PRODUCTION: Vẫn đang gắn Google AdMob Test App ID (`ca-app-pub-3940256099942544~3347511713`)!"
                        if production_mode
                        else "Đang dùng AdMob Test App ID (tốt cho Closed Testing, cần thay App ID thật trước khi bấm Production!)."
                    ),
                    "Truyền `--admob-app-id ca-app-pub-XXXX~YYYY` thật và cập nhật `app-ads.txt` trước khi phát hành Production.",
                )
            else:
                add_check("admob_app_id", "Google AdMob App ID", "pass", f"Đã gắn AdMob App ID riêng: `{admob_val}`")
        else:
            add_check("admob_app_id", "Google AdMob App ID", "pass", "Không khai báo AdMob (hoặc không dùng quảng cáo).")

        uses_mic = "android.permission.RECORD_AUDIO" in manifest_text
        if uses_mic:
            add_check(
                "privacy_mic",
                "Khai báo Data Safety (Micro)",
                "warn",
                "App có quyền `RECORD_AUDIO` — cần khai báo rõ trong mục Data Safety & Privacy Policy (xử lý âm thanh offline trên máy, không gửi server).",
            )

    # 3. Launcher Icon check (detect default Flutter icon ~4-6KB vs real custom xxxhdpi icon)
    icon_xxxhdpi = ws / "android/app/src/main/res/mipmap-xxxhdpi/ic_launcher.png"
    if not icon_xxxhdpi.is_file():
        add_check("launcher_icon", "Android Launcher Icon", "fail", "Thiếu mipmap-xxxhdpi/ic_launcher.png")
    else:
        sz = icon_xxxhdpi.stat().st_size
        if sz < 12000:
            add_check(
                "launcher_icon",
                "Android Launcher Icon",
                "warn",
                f"mipmap-xxxhdpi/ic_launcher.png rất nhỏ ({sz} B) — có thể vẫn là icon Flutter mặc định.",
                "Nạp icon riêng (512/1024px) vào 5 thư mục mipmap-* trước khi build `.aab`.",
            )
        else:
            add_check("launcher_icon", "Android Launcher Icon", "pass", f"Đã có icon riêng ({sz // 1024} KB xxxhdpi)")

    # 4. pubspec.yaml version
    pubspec_path = ws / "pubspec.yaml"
    pub_text = pubspec_path.read_text(encoding="utf-8", errors="ignore") if pubspec_path.is_file() else ""
    m_ver = re.search(r"^version:\s*([0-9]+\.[0-9]+\.[0-9]+\+[0-9]+)", pub_text, re.MULTILINE)
    if m_ver:
        add_check("pubspec_version", "Phiên bản pubspec.yaml", "pass", f"version: `{m_ver.group(1)}`")
    else:
        add_check("pubspec_version", "Phiên bản pubspec.yaml", "warn", "Chưa thấy dòng `version: x.y.z+N` chuẩn trong pubspec.yaml")

    # 5. Proguard rules & R8/DEX minification
    pg_path = ws / "android/app/proguard-rules.pro"
    if pg_path.is_file():
        add_check("proguard", "proguard-rules.pro", "pass", "Đã có proguard-rules.pro bảo vệ AdMob/Billing.")
    else:
        add_check("proguard", "proguard-rules.pro", "warn", "Chưa có android/app/proguard-rules.pro")

    if production_mode:
        # 6. R8 / DEX optimization check (Google Play 2027 DEX warning)
        has_r8 = bool(re.search(r"\b(?:isMinifyEnabled\s*=\s*true|minifyEnabled\s+true)\b", gradle_text))
        add_check(
            "r8_minification",
            "R8 / DEX Optimization",
            "pass" if has_r8 else "warn",
            "Đã bật R8/DEX minification trong build.gradle." if has_r8 else "Chưa bật `isMinifyEnabled = true` trong release buildType (Google Play cảnh báo 0% DEX optimization).",
            "" if has_r8 else "Thêm `isMinifyEnabled = true` và `isShrinkResources = true` trong `buildTypes.release`.",
        )

        # 7. Android 15 Edge-to-Edge check
        kt_files = list((ws / "android/app/src/main").rglob("*.kt")) if (ws / "android/app/src/main").is_dir() else []
        kt_blob = "\n".join(p.read_text(encoding="utf-8", errors="ignore") for p in kt_files[:8])
        lib_dir = ws / "lib"
        dart_files = list(lib_dir.rglob("*.dart")) if lib_dir.is_dir() else []
        dart_blob = "\n".join(p.read_text(encoding="utf-8", errors="ignore") for p in dart_files[:80])
        has_e2e = (
            "enableEdgeToEdge" in kt_blob
            or "SystemUiMode.edgeToEdge" in dart_blob
            or "setDecorFitsSystemWindows" in kt_blob
        )
        add_check(
            "android15_edge_to_edge",
            "Android 15 Edge-to-Edge",
            "pass" if has_e2e else "warn",
            "Đã cấu hình Edge-to-Edge." if has_e2e else "Chưa thấy cấu hình `enableEdgeToEdge()` / `SystemUiMode.edgeToEdge` cho Android 15+.",
            "" if has_e2e else "Gọi `SystemChrome.setEnabledSystemUIMode(SystemUiMode.edgeToEdge)` kết hợp `SafeArea`.",
        )

        # 8. Dead CTA / Tofu glyph scan across lib/
        dead_cta_hits: list[str] = []
        tofu_hits: list[str] = []
        dead_re = re.compile(
            r"(?:chưa\s+(?:sẵn\s+sàng|khả\s+dụng)\s+trên\s+(?:môi\s+trường|nền\s+tảng)\s+này|"
            r"feature\s+not\s+available\s+on\s+this\s+(?:environment|platform))",
            re.I,
        )
        tofu_re = re.compile(r"[\uFFFD\u25A1□]")
        for dp in dart_files:
            rel = str(dp.relative_to(ws))
            txt = dp.read_text(encoding="utf-8", errors="ignore")
            if dead_re.search(txt):
                dead_cta_hits.append(rel)
            if tofu_re.search(txt):
                tofu_hits.append(rel)
        add_check(
            "zero_dead_cta",
            "Không có nút/CTA chết (VIP/Pro giả)",
            "pass" if not dead_cta_hits else "fail",
            "Không phát hiện thông báo nút chết trong lib/." if not dead_cta_hits else f"CHẶN PRODUCTION: Phát hiện nút chết 'chưa sẵn sàng' tại: {', '.join(dead_cta_hits[:5])}",
            "" if not dead_cta_hits else "Nối Google Play Billing thật hoặc chuyển sang mở khóa bằng Sao / Rewarded Ad.",
        )
        add_check(
            "zero_tofu_glyphs",
            "Zero-Tofu Glyph Audit",
            "pass" if not tofu_hits else "fail",
            "Không phát hiện ký tự lỗi font (□/\\uFFFD) trong lib/." if not tofu_hits else f"CHẶN PRODUCTION: Phát hiện ký tự lỗi font tại: {', '.join(tofu_hits[:5])}",
        )

        # 9. Production app label cleanliness (flags leftover dev/version suffixes like 'v2'/'v3'/'test')
        if manifest_path.is_file():
            lm = re.search(r'android:label="([^"]+)"', manifest_path.read_text(encoding="utf-8", errors="ignore"))
            raw_lbl = lm.group(1).strip() if lm else ""
            dirty_lbl = bool(raw_lbl and re.search(r"(?:\bv\d+\b|\btest\b|\bdev\b|\bdebug\b)", raw_lbl, re.I))
            add_check(
                "clean_prod_label",
                "Tên hiển thị Production sạch",
                "warn" if dirty_lbl else "pass",
                f"Tên hiển thị sạch: `{raw_lbl}`" if not dirty_lbl else f"Tên hiển thị đang còn hậu tố thử nghiệm (`{raw_lbl}`) — nên bỏ `v2/v3/test` trước khi phát hành chính thức.",
                "" if not dirty_lbl else "Truyền `--label` sạch khi chạy `play_release.py build-aab`.",
            )

    fails = sum(1 for c in checks if c["status"] == "fail")
    warns = sum(1 for c in checks if c["status"] == "warn")
    return {
        "passed": fails == 0,
        "blocking_count": fails,
        "warning_count": warns,
        "checks": checks,
    }


# ---------------------------------------------------------------------------
# STEP 2: UPLOAD KEYSTORE GENERATOR
# ---------------------------------------------------------------------------

def generate_upload_keystore(
    out_dir: Path,
    *,
    keystore_name: str = "play-upload-keystore.jks",
    alias: str = "upload",
    store_password: str,
    key_password: str = "",
    dname: str = "CN=Hung Studio, OU=Mobile, O=Hung Studio, L=Hanoi, ST=Hanoi, C=VN",
    overwrite: bool = False,
) -> dict[str, Any]:
    """Generate a Google Play Upload Keystore (.jks) + key.properties + GitHub Secrets snippet."""
    if len(store_password) < 6:
        raise ValueError("Mật khẩu keystore phải dài tối thiểu 6 ký tự.")
    kp = key_password or store_password
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    jks_path = out / keystore_name
    if jks_path.exists():
        if not overwrite:
            raise FileExistsError(f"Keystore đã tồn tại tại {jks_path} (dùng --overwrite nếu thực sự muốn tạo lại).")
        jks_path.unlink()

    keytool_bin = shutil.which("keytool")
    if not keytool_bin:
        raise RuntimeError("Không tìm thấy `keytool` trên máy (cài OpenJDK hoặc chạy trong container JDK).")

    cmd = [
        keytool_bin,
        "-genkeypair",
        "-v",
        "-keystore", str(jks_path),
        "-keyalg", "RSA",
        "-keysize", "2048",
        "-validity", "10000",
        "-alias", alias,
        "-storepass", store_password,
        "-keypass", kp,
        "-dname", dname,
        "-storetype", "JKS",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0 or not jks_path.is_file():
        raise RuntimeError(f"keytool thất bại: {(proc.stderr or proc.stdout)[-400:]}")

    os.chmod(jks_path, 0o600)

    # Extract SHA-1 / SHA-256 fingerprints for Play App Signing / Firebase / AdMob reference
    fp_proc = subprocess.run(
        [keytool_bin, "-list", "-v", "-keystore", str(jks_path), "-alias", alias, "-storepass", store_password],
        capture_output=True,
        text=True,
        check=False,
    )
    sha1 = ""
    sha256 = ""
    for line in (fp_proc.stdout or "").splitlines():
        s = line.strip()
        if s.startswith("SHA1:"):
            sha1 = s.split(":", 1)[1].strip()
        elif s.startswith("SHA256:"):
            sha256 = s.split(":", 1)[1].strip()

    b64 = base64.b64encode(jks_path.read_bytes()).decode("ascii")
    key_props = out / "key.properties"
    key_props.write_text(
        f"storePassword={store_password}\n"
        f"keyPassword={kp}\n"
        f"keyAlias={alias}\n"
        f"storeFile={jks_path.resolve()}\n",
        encoding="utf-8",
    )
    os.chmod(key_props, 0o600)

    gh_secrets_file = out / "github_secrets.txt"
    gh_secrets_file.write_text(
        "# Dán 4 bí mật này vào GitHub Repo -> Settings -> Secrets and variables -> Actions\n"
        "# (TUYỆT ĐỐI KHÔNG COMMIT THƯ MỤC NÀY LÊN GIT!)\n\n"
        f"PLAY_KEY_ALIAS={alias}\n"
        f"PLAY_KEYSTORE_PASS={store_password}\n"
        f"PLAY_KEY_PASS={kp}\n"
        f"PLAY_KEYSTORE_BASE64={b64}\n",
        encoding="utf-8",
    )
    os.chmod(gh_secrets_file, 0o600)

    return {
        "keystore_path": str(jks_path.resolve()),
        "key_properties_path": str(key_props.resolve()),
        "github_secrets_path": str(gh_secrets_file.resolve()),
        "alias": alias,
        "sha1": sha1,
        "sha256": sha256,
        "base64_length": len(b64),
    }


# ---------------------------------------------------------------------------
# STEP 3: STORE LISTING PACK + PRIVACY POLICY HTML
# ---------------------------------------------------------------------------

def validate_store_listing_spec(spec: dict[str, Any]) -> list[str]:
    """Validate Google Play character limits for title, short description, and full description."""
    errors: list[str] = []
    for lang in ("vi", "en"):
        block = spec.get(lang) or {}
        if not block:
            continue
        title = str(block.get("title") or "").strip()
        short_d = str(block.get("short_description") or "").strip()
        full_d = str(block.get("full_description") or "").strip()
        if not title:
            errors.append(f"[{lang}] Thiếu title")
        elif len(title) > PLAY_TITLE_MAX:
            errors.append(f"[{lang}] title quá {PLAY_TITLE_MAX} ký tự ({len(title)}): `{title}`")
        if not short_d:
            errors.append(f"[{lang}] Thiếu short_description")
        elif len(short_d) > PLAY_SHORT_DESC_MAX:
            errors.append(f"[{lang}] short_description quá {PLAY_SHORT_DESC_MAX} ký tự ({len(short_d)})")
        if not full_d:
            errors.append(f"[{lang}] Thiếu full_description")
        elif len(full_d) > PLAY_FULL_DESC_MAX:
            errors.append(f"[{lang}] full_description quá {PLAY_FULL_DESC_MAX} ký tự ({len(full_d)})")
    return errors


def build_privacy_policy_html(
    *,
    app_name: str,
    developer_name: str,
    contact_email: str,
    uses_ads: bool = True,
    uses_iap: bool = True,
    uses_microphone_offline: bool = False,
    effective_date: str = "",
) -> str:
    """Render a clean, bilingual (VI + EN) Google Play-compliant Privacy Policy HTML page."""
    eff = effective_date or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    esc_app = html.escape(app_name)
    esc_dev = html.escape(developer_name)
    esc_mail = html.escape(contact_email)

    mic_vi = (
        "<li><strong>Quyền Micro (RECORD_AUDIO):</strong> Chỉ dùng để nhận diện phát âm L/N trực tiếp "
        "<em>100% ngoại tuyến ngay trên thiết bị</em> bằng mô hình AI tích hợp sẵn. Ứng dụng <strong>không ghi âm lưu trữ</strong> "
        "và <strong>không gửi giọng nói</strong> lên bất kỳ máy chủ nào.</li>"
        if uses_microphone_offline
        else ""
    )
    mic_en = (
        "<li><strong>Microphone Permission (RECORD_AUDIO):</strong> Used solely for real-time on-device offline speech "
        "pronunciation feedback. Audio is processed locally in RAM and is <strong>never recorded, stored, or uploaded</strong> to any server.</li>"
        if uses_microphone_offline
        else ""
    )
    ads_vi = (
        "<li><strong>Quảng cáo (Google AdMob):</strong> Ứng dụng hiển thị quảng cáo từ Google AdMob. "
        "Google có thể sử dụng Mã nhận dạng quảng cáo (Advertising ID) theo "
        '<a href="https://policies.google.com/privacy" target="_blank" rel="noopener">Chính sách quyền riêng tư của Google</a>.</li>'
        if uses_ads
        else ""
    )
    ads_en = (
        "<li><strong>Advertising (Google AdMob):</strong> The app displays ads via Google AdMob, which may use device "
        "Advertising ID subject to <a href=\"https://policies.google.com/privacy\" target=\"_blank\" rel=\"noopener\">Google's Privacy Policy</a>.</li>"
        if uses_ads
        else ""
    )
    iap_vi = (
        "<li><strong>Mua hàng trong ứng dụng (Google Play Billing):</strong> Các giao dịch nâng cấp VIP / gỡ quảng cáo "
        "được xử lý hoàn toàn bảo mật bởi Google Play. Nhà phát triển không thu thập thông tin thẻ thanh toán.</li>"
        if uses_iap
        else ""
    )
    iap_en = (
        "<li><strong>In-App Purchases (Google Play Billing):</strong> Optional VIP / ad-free purchases are processed "
        "exclusively by Google Play. We never access your payment card details.</li>"
        if uses_iap
        else ""
    )

    return f"""<!DOCTYPE html>
<html lang="vi">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Chính sách Bảo mật / Privacy Policy — {esc_app}</title>
  <style>
    body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; max-width: 780px; margin: 0 auto; padding: 28px 18px; line-height: 1.65; color: #1e293b; background: #f8fafc; }}
    .card {{ background: #ffffff; border: 1px solid #e2e8f0; border-radius: 14px; padding: 28px; box-shadow: 0 2px 10px rgba(15,23,42,.04); }}
    h1 {{ margin-top: 0; font-size: 1.55rem; color: #0f172a; }}
    h2 {{ margin-top: 24px; font-size: 1.12rem; color: #b91c1c; border-bottom: 1px solid #f1f5f9; padding-bottom: 6px; }}
    ul {{ padding-left: 20px; }}
    li {{ margin-bottom: 8px; }}
    .meta {{ color: #64748b; font-size: 0.9rem; margin-bottom: 18px; }}
    hr {{ border: 0; border-top: 1px solid #e2e8f0; margin: 28px 0; }}
  </style>
</head>
<body>
  <div class="card">
    <h1>Chính sách Quyền riêng tư — {esc_app}</h1>
    <p class="meta">Nhà phát triển: <strong>{esc_dev}</strong> · Ngày hiệu lực: {eff}</p>

    <h2>1. Thông tin chúng tôi thu thập (Tiếng Việt)</h2>
    <p>Ứng dụng <strong>{esc_app}</strong> tôn trọng tối đa quyền riêng tư của người dùng và <strong>không yêu cầu đăng ký tài khoản</strong> hay thu thập thông tin định danh cá nhân (họ tên, số điện thoại, địa chỉ).</p>
    <ul>
      <li><strong>Dữ liệu cục bộ trên thiết bị:</strong> Điểm số, kỷ lục, cài đặt âm thanh và tiến độ chơi được lưu trực tiếp trong bộ nhớ cục bộ của điện thoại (SharedPreferences) và sẽ bị xóa hoàn toàn khi bạn gỡ cài đặt ứng dụng.</li>
      {mic_vi}
      {ads_vi}
      {iap_vi}
    </ul>

    <h2>2. Quyền riêng tư trẻ em & Liên hệ</h2>
    <p>Chúng tôi không cố ý thu thập dữ liệu cá nhân từ trẻ em dưới 13 tuổi. Nếu có thắc mắc hoặc yêu cầu hỗ trợ về quyền riêng tư, vui lòng liên hệ: <a href="mailto:{esc_mail}">{esc_mail}</a>.</p>

    <hr />

    <h1>Privacy Policy — {esc_app}</h1>
    <p class="meta">Developer: <strong>{esc_dev}</strong> · Effective Date: {eff}</p>

    <h2>1. Information We Collect (English)</h2>
    <p><strong>{esc_app}</strong> respects your privacy and does <strong>not require account registration</strong> or collect personally identifiable information (name, phone number, address).</p>
    <ul>
      <li><strong>Local Device Storage:</strong> High scores, preferences, and progress are stored locally on your device and removed when you uninstall the app.</li>
      {mic_en}
      {ads_en}
      {iap_en}
    </ul>

    <h2>2. Children's Privacy & Contact</h2>
    <p>We do not knowingly collect personal data from children under 13. For any privacy questions, contact us at <a href="mailto:{esc_mail}">{esc_mail}</a>.</p>
  </div>
</body>
</html>
"""


def _save_resized_png(src_path: Path, dst_path: Path, target_size: tuple[int, int], *, cover_crop: bool = True) -> None:
    from PIL import Image, ImageOps

    resample = getattr(Image, "Resampling", Image).LANCZOS
    with Image.open(src_path) as im:
        im = im.convert("RGBA")
        if cover_crop:
            fitted = ImageOps.fit(im, target_size, method=resample, centering=(0.5, 0.5))
        else:
            fitted = im.resize(target_size, resample=resample)
        dst_path.parent.mkdir(parents=True, exist_ok=True)
        fitted.save(dst_path, format="PNG", optimize=True)


def build_store_listing_pack(
    export_dir: Path,
    *,
    spec: dict[str, Any],
    icon_src: Path | None = None,
    feature_graphic_src: Path | None = None,
    screenshot_srcs: list[Path] | None = None,
) -> dict[str, Any]:
    """Assemble a complete Google Play Store Listing Pack (512 icon, 1024x500 banner, screenshots, copy, privacy policy)."""
    errors = validate_store_listing_spec(spec)
    if errors:
        raise ValueError("Store listing spec lỗi giới hạn Google Play:\n- " + "\n- ".join(errors))

    out = Path(export_dir)
    out.mkdir(parents=True, exist_ok=True)
    generated: list[str] = []

    if icon_src and Path(icon_src).is_file():
        dst_icon = out / "icon_512.png"
        _save_resized_png(Path(icon_src), dst_icon, (512, 512), cover_crop=True)
        generated.append(str(dst_icon))

    if feature_graphic_src and Path(feature_graphic_src).is_file():
        dst_fg = out / "feature_graphic_1024x500.png"
        _save_resized_png(Path(feature_graphic_src), dst_fg, (1024, 500), cover_crop=True)
        generated.append(str(dst_fg))

    if screenshot_srcs:
        ss_dir = out / "screenshots"
        ss_dir.mkdir(parents=True, exist_ok=True)
        for idx, s in enumerate(screenshot_srcs, start=1):
            sp = Path(s)
            if not sp.is_file():
                continue
            dst_ss = ss_dir / f"{idx:02d}_{_ascii_slug(sp.stem, f'screen_{idx}')}.png"
            shutil.copy2(sp, dst_ss)
            generated.append(str(dst_ss))

    # Write listing_vi.md and listing_en.md
    for lang, label in (("vi", "Tiếng Việt (vi-VN)"), ("en", "English (en-US)")):
        blk = spec.get(lang)
        if not blk:
            continue
        md_path = out / f"listing_{lang}.md"
        title = blk["title"]
        short_d = blk["short_description"]
        full_d = blk["full_description"]
        tags = ", ".join(blk.get("tags") or [])
        md_path.write_text(
            f"# Google Play Store Listing — {label}\n\n"
            f"- **Package ID đề xuất**: `{spec.get('application_id', '')}`\n"
            f"- **Danh mục (Category)**: {spec.get('category', 'Games · Puzzle')}\n"
            f"- **Tags**: {tags}\n"
            f"- **Email liên hệ**: `{spec.get('contact_email', '')}`\n\n"
            f"## 1. Tên ứng dụng (App Name — {len(title)}/{PLAY_TITLE_MAX} ký tự)\n"
            f"```\n{title}\n```\n\n"
            f"## 2. Mô tả ngắn (Short Description — {len(short_d)}/{PLAY_SHORT_DESC_MAX} ký tự)\n"
            f"```\n{short_d}\n```\n\n"
            f"## 3. Mô tả chi tiết (Full Description — {len(full_d)}/{PLAY_FULL_DESC_MAX} ký tự)\n"
            f"```text\n{full_d}\n```\n\n"
            f"## 4. Ghi chú phát hành (Release Notes v1.0.0)\n"
            f"```\n{blk.get('release_notes', 'Phiên bản đầu tiên chính thức ra mắt!')}\n```\n",
            encoding="utf-8",
        )
        generated.append(str(md_path))

    # Write Data Safety + Content Rating + Closed Testing cheat sheet
    ds_path = out / "play_console_checklist.md"
    uses_mic = bool(spec.get("uses_microphone_offline", False))
    uses_ads = bool(spec.get("uses_ads", True))
    uses_iap = bool(spec.get("uses_iap", True))
    ds_path.write_text(
        f"# Bảng điền nhanh Play Console — {spec.get('vi', {}).get('title', 'App')}\n\n"
        f"## 1. Data Safety (An toàn dữ liệu)\n"
        f"- **App có thu thập/chia sẻ dữ liệu người dùng không?**: `{'Có (Device/Advertising ID qua Google AdMob)' if uses_ads else 'Không'}`\n"
        f"- **Mã hóa khi truyền (Encrypted in transit)**: `Có` (HTTPS mặc định của AdMob/Google Play)\n"
        f"- **Có yêu cầu tạo tài khoản không?**: `Không`\n"
        + (
            "- **Quyền Micro (RECORD_AUDIO)**: Chọn `Không thu thập / Không chia sẻ` — ghi chú xử lý 100% offline trên máy bằng Sherpa-ONNX.\n"
            if uses_mic
            else ""
        )
        + f"\n## 2. Quảng cáo & Mua hàng (Ads & IAP)\n"
        f"- **Contains ads**: `{'Yes, my app contains ads' if uses_ads else 'No'}`\n"
        f"- **In-app products**: `{'Tạo sản phẩm 1 lần: vip_remove_ads (Gỡ quảng cáo trọn đời)' if uses_iap else 'Không'}`\n\n"
        f"## 3. Content Rating (IARC) & Đối tượng mục tiêu\n"
        f"- Không bạo lực, không cờ bạc ăn tiền thật, không nội dung người lớn → đạt nhãn **Mọi lứa tuổi (3+ / Everyone)**.\n"
        f"- **Target Audience**: Nếu gắn AdMob tiêu chuẩn (không bật chế độ Families riêng), chọn **13+ / 16+ / 18+** để tránh bị yêu cầu kiểm duyệt *Designed for Families* gắt hơn (hoặc nếu hướng trẻ em dưới 13 tuổi thì bắt buộc bật `tagForChildDirectedTreatment` trong AdMob).\n\n"
        f"## 4. Cấu hình Closed Testing 14 ngày (Mặc định dùng Google Group cộng đồng)\n"
        f"- **Tab Quốc gia/Khu vực**: Chọn **Tất cả các quốc gia và khu vực (178/178)**.\n"
        f"- **Tab Nhân viên kiểm thử (Testers)**: Chọn radio **Nhóm Google (Google Groups)** → thêm:\n"
        f"  - `testers-community@googlegroups.com`\n"
        f"- **Gửi thay đổi để xét duyệt** (Publishing Overview → Send changes for review).\n"
        f"- **Chỉ add app vào Testers Community SAU KHI Google duyệt Closed Testing sang trạng thái `Đang hoạt động`** (tránh mất Moons).\n\n"
        f"### Thẻ điền nhanh 10 giây vào app Testers Community\n"
        f"- **App Icon**: `icon_512.png`\n"
        f"- **App Name**: `{spec.get('vi', {}).get('title', '')}`\n"
        f"- **Developer Name**: `{spec.get('developer_name', 'Huforree')}`\n"
        f"- **Play Store Link**: `https://play.google.com/store/apps/details?id={spec.get('application_id', '')}`\n"
        f"- **Web Opt-in Link**: `https://play.google.com/apps/testing/{spec.get('application_id', '')}`\n",
        encoding="utf-8",
    )
    generated.append(str(ds_path))

    # Write privacy_policy.html
    pp_path = out / "privacy_policy.html"
    pp_path.write_text(
        build_privacy_policy_html(
            app_name=spec.get("vi", {}).get("title") or spec.get("en", {}).get("title") or "Mobile App",
            developer_name=spec.get("developer_name") or "Hung Studio",
            contact_email=spec.get("contact_email") or "support@example.com",
            uses_ads=uses_ads,
            uses_iap=uses_iap,
            uses_microphone_offline=uses_mic,
        ),
        encoding="utf-8",
    )
    generated.append(str(pp_path))

    # Save spec json for reproducibility
    spec_path = out / "play_spec.json"
    spec_path.write_text(json.dumps(spec, indent=2, ensure_ascii=False), encoding="utf-8")
    generated.append(str(spec_path))

    return {"export_dir": str(out.resolve()), "files": generated, "count": len(generated)}


# ---------------------------------------------------------------------------
# STEP 4: SIGNED .AAB GITHUB ACTIONS WORKFLOW & STAGING PATCHER
# ---------------------------------------------------------------------------

def patch_android_for_play_release(
    stage_dir: Path,
    *,
    application_id: str,
    app_label: str,
    admob_app_id: str = "",
    min_target_sdk: int = PLAY_TARGET_SDK_REQUIRED,
) -> dict[str, Any]:
    """Patch staging snapshot for production Google Play `.aab` release (never alters namespace)."""
    if not _PACKAGE_ID_RE.fullmatch(application_id):
        raise ValueError(f"application_id không hợp lệ: `{application_id}`")

    changes: dict[str, Any] = {"application_id": application_id, "app_label": app_label}

    # 1. Patch build.gradle.kts (applicationId, targetSdk >= 35, release signing from key.properties)
    gradle_kts = stage_dir / "android/app/build.gradle.kts"
    if gradle_kts.is_file():
        raw = gradle_kts.read_text(encoding="utf-8")
        # Ensure java.util.Properties & FileInputStream imports
        if "import java.util.Properties" not in raw:
            raw = "import java.io.FileInputStream\nimport java.util.Properties\n\n" + raw

        # Replace applicationId
        raw = re.sub(
            r'(\bapplicationId\s*=\s*)["\'][^"\']+["\']',
            rf'\1"{application_id}"',
            raw,
            count=1,
        )
        # Ensure targetSdk >= 35
        raw = re.sub(
            r"\btargetSdk\s*=\s*flutter\.targetSdkVersion",
            f"targetSdk = maxOf(flutter.targetSdkVersion, {min_target_sdk})",
            raw,
            count=1,
        )
        # Inject signingConfigs.release reading android/key.properties if present
        if "keystoreProperties" not in raw:
            signing_block = (
                '    val keystorePropertiesFile = rootProject.file("key.properties")\n'
                "    val keystoreProperties = Properties()\n"
                "    if (keystorePropertiesFile.exists()) {\n"
                "        keystoreProperties.load(FileInputStream(keystorePropertiesFile))\n"
                "    }\n\n"
                "    signingConfigs {\n"
                '        create("release") {\n'
                '            if (keystorePropertiesFile.exists()) {\n'
                '                keyAlias = keystoreProperties.getProperty("keyAlias")\n'
                '                keyPassword = keystoreProperties.getProperty("keyPassword")\n'
                '                storeFile = file(keystoreProperties.getProperty("storeFile"))\n'
                '                storePassword = keystoreProperties.getProperty("storePassword")\n'
                "            }\n"
                "        }\n"
                "    }\n\n"
                "    buildTypes {"
            )
            raw = raw.replace("    buildTypes {", signing_block, 1)
            raw = raw.replace(
                'signingConfig = signingConfigs.getByName("debug")',
                'signingConfig = if (keystorePropertiesFile.exists()) signingConfigs.getByName("release") else signingConfigs.getByName("debug")',
            )
        gradle_kts.write_text(raw, encoding="utf-8")
        changes["gradle_patched"] = True

    # 2. Patch AndroidManifest.xml (clean label + optional production AdMob App ID)
    manifest_path = stage_dir / "android/app/src/main/AndroidManifest.xml"
    if manifest_path.is_file():
        mraw = manifest_path.read_text(encoding="utf-8")
        if app_label:
            mraw = re.sub(r'android:label="[^"]+"', f'android:label="{app_label}"', mraw, count=1)
        if admob_app_id.strip():
            mraw = re.sub(
                r'(com\.google\.android\.gms\.ads\.APPLICATION_ID"\s+android:value=")[^"]+(")',
                rf"\1{admob_app_id.strip()}\2",
                mraw,
                count=1,
            )
            changes["admob_app_id"] = admob_app_id.strip()
        manifest_path.write_text(mraw, encoding="utf-8")
        changes["manifest_patched"] = True

    return changes


def build_play_aab_workflow_yaml(
    *,
    artifact_basename: str,
    version_name: str = "1.0.0",
    version_code: int = 1,
    require_keystore: bool = True,
    upload_track: str = "",
    package_name: str = "",
) -> str:
    """Generate GitHub Actions workflow to build a signed Google Play `.aab` (and optionally upload via Play API)."""
    safe_base = _ascii_slug(artifact_basename, "app")
    out_name = f"{safe_base}-v{version_code}-release.aab"
    strict_check = (
        '          if [ -z "$PLAY_KEYSTORE_BASE64" ]; then\n'
        '            echo "::error::Missing PLAY_KEYSTORE_BASE64 GitHub Secret! Cannot sign Google Play AAB."\n'
        "            exit 1\n"
        "          fi\n"
        if require_keystore
        else ""
    )

    upload_step = ""
    if upload_track and package_name:
        if upload_track not in VALID_PLAY_TRACKS:
            raise ValueError(f"Track không hợp lệ: {upload_track} (chọn: {VALID_PLAY_TRACKS})")
        upload_step = f"""
      - name: Upload signed AAB to Google Play ({upload_track})
        if: ${{{{ secrets.PLAY_SERVICE_ACCOUNT_JSON != '' }}}}
        uses: r0adkll/upload-google-play@v1
        with:
          serviceAccountJsonPlainText: ${{{{ secrets.PLAY_SERVICE_ACCOUNT_JSON }}}}
          packageName: {package_name}
          releaseFiles: dist/{out_name}
          track: {upload_track}
          status: draft
"""

    return f"""name: Google Play Release AAB ({safe_base})

on:
  push:
    branches:
      - 'play-release/**'

concurrency:
  group: aab-${{{{ github.ref }}}}
  cancel-in-progress: true

jobs:
  build-play-aab:
    runs-on: ubuntu-latest
    timeout-minutes: 18
    steps:
      - name: Checkout Play release snapshot
        uses: actions/checkout@v4

      - name: Setup Java 21
        uses: actions/setup-java@v4
        with:
          distribution: temurin
          java-version: '21'

      - name: Setup Flutter (cached)
        uses: subosito/flutter-action@v2
        with:
          channel: stable
          cache: true

      - name: Setup Gradle cache
        uses: gradle/actions/setup-gradle@v4

      - name: Cache Android NDK 28 & CMake (saves ~5 min per build)
        uses: actions/cache@v4
        with:
          path: |
            /usr/local/lib/android/sdk/ndk/28.*
            /usr/local/lib/android/sdk/cmake/3.22.1
          key: android-ndk28-cmake-v2-${{{{ hashFiles('android/app/build.gradle*', 'android/build.gradle*') }}}}
          restore-keys: |
            android-ndk28-cmake-v2-

      - name: Cache Flutter Pub packages
        uses: actions/cache@v4
        with:
          path: ~/.pub-cache
          key: pub-cache-${{{{ runner.os }}}}-${{{{ hashFiles('pubspec.lock', 'pubspec.yaml') }}}}
          restore-keys: |
            pub-cache-${{{{ runner.os }}}}-

      - name: Decode Release Upload Keystore
        env:
          PLAY_KEYSTORE_BASE64: ${{{{ secrets.PLAY_KEYSTORE_BASE64 }}}}
          PLAY_KEYSTORE_PASS: ${{{{ secrets.PLAY_KEYSTORE_PASS }}}}
          PLAY_KEY_ALIAS: ${{{{ secrets.PLAY_KEY_ALIAS }}}}
          PLAY_KEY_PASS: ${{{{ secrets.PLAY_KEY_PASS }}}}
        run: |
{strict_check}          if [ -n "$PLAY_KEYSTORE_BASE64" ]; then
            echo "$PLAY_KEYSTORE_BASE64" | base64 --decode > android/app/upload-keystore.jks
            cat <<EOF > android/key.properties
          storePassword=$PLAY_KEYSTORE_PASS
          keyPassword=${{PLAY_KEY_PASS:-$PLAY_KEYSTORE_PASS}}
          keyAlias=${{PLAY_KEY_ALIAS:-upload}}
          storeFile=upload-keystore.jks
          EOF
            sed -i 's/^          //' android/key.properties
            echo "Release Upload Keystore configured."
          else
            echo "WARNING: Building unsigned/debug-signed draft AAB (PLAY_KEYSTORE_BASE64 not set)."
          fi

      - name: Fetch on-device AI models (optional)
        run: |
          if [ -f tool/fetch_models.sh ]; then
            chmod +x tool/fetch_models.sh
            bash tool/fetch_models.sh
          fi

      - name: Install pub dependencies
        run: flutter pub get

      - name: Build Signed Android App Bundle (.aab)
        env:
          ADMOB_ANDROID_BANNER_ID: ${{{{ secrets.ADMOB_ANDROID_BANNER_ID }}}}
          ADMOB_ANDROID_INTERSTITIAL_ID: ${{{{ secrets.ADMOB_ANDROID_INTERSTITIAL_ID }}}}
          ADMOB_ANDROID_REWARDED_ID: ${{{{ secrets.ADMOB_ANDROID_REWARDED_ID }}}}
          ADMOB_ANDROID_APP_OPEN_ID: ${{{{ secrets.ADMOB_ANDROID_APP_OPEN_ID }}}}
          REVENUECAT_ANDROID_API_KEY: ${{{{ secrets.REVENUECAT_ANDROID_API_KEY }}}}
        run: |
          DART_DEFINES=""
          for K in ADMOB_ANDROID_BANNER_ID ADMOB_ANDROID_INTERSTITIAL_ID ADMOB_ANDROID_REWARDED_ID ADMOB_ANDROID_APP_OPEN_ID REVENUECAT_ANDROID_API_KEY; do
            V="${{!K}}"
            if [ -n "$V" ]; then
              DART_DEFINES="$DART_DEFINES --dart-define=$K=$V"
            fi
          done
          flutter build appbundle --release --build-name={version_name} --build-number={version_code} $DART_DEFINES
          mkdir -p dist
          cp -f build/app/outputs/bundle/release/app-release.aab dist/{out_name}
          ls -lh dist/{out_name}

      - name: Upload AAB artifact
        uses: actions/upload-artifact@v4
        with:
          name: android-aab
          path: dist/{out_name}
          retention-days: 14
{upload_step}"""


# ---------------------------------------------------------------------------
# STEP 5: GOOGLE PLAY DEVELOPER API v3 DIRECT UPLOADER (ZERO FASTLANE NEEDED)
# ---------------------------------------------------------------------------

def _get_google_oauth_token(service_account_json_path: Path) -> str:
    """Mint an OAuth2 access token for androidpublisher scope using a Service Account JSON key."""
    _enable_ipv4_only_dns()
    sa = json.loads(Path(service_account_json_path).read_text(encoding="utf-8"))
    client_email = sa["client_email"]
    private_key_pem = sa["private_key"]
    token_uri = sa.get("token_uri") or "https://oauth2.googleapis.com/token"

    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding

    def _b64url(data: bytes) -> str:
        return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")

    now = int(time.time())
    header = _b64url(json.dumps({"alg": "RS256", "typ": "JWT"}).encode("utf-8"))
    claim = _b64url(json.dumps({
        "iss": client_email,
        "scope": "https://www.googleapis.com/auth/androidpublisher",
        "aud": token_uri,
        "iat": now,
        "exp": now + 3600,
    }).encode("utf-8"))
    signing_input = f"{header}.{claim}".encode("ascii")
    key = serialization.load_pem_private_key(private_key_pem.encode("utf-8"), password=None)
    sig = key.sign(signing_input, padding.PKCS1v15(), hashes.SHA256())
    assertion = f"{header}.{claim}.{_b64url(sig)}"

    body = urllib.parse.urlencode({
        "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
        "assertion": assertion,
    }).encode("utf-8")
    req = urllib.request.Request(token_uri, data=body, headers={"Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return data["access_token"]


def upload_aab_to_google_play(
    *,
    service_account_json: Path,
    package_name: str,
    aab_path: Path,
    track: str = "internal",
    release_status: str = "draft",
    release_notes_vi: str = "",
    release_notes_en: str = "",
) -> dict[str, Any]:
    """Upload a signed `.aab` directly to Google Play Developer API v3 (internal/alpha/beta/production)."""
    if track not in VALID_PLAY_TRACKS:
        raise ValueError(f"Track không hợp lệ: `{track}`. Chọn 1 trong {VALID_PLAY_TRACKS}")
    if release_status not in ("draft", "completed", "halted", "inProgress"):
        raise ValueError(f"release_status không hợp lệ: `{release_status}`")
    aab = Path(aab_path)
    if not aab.is_file():
        raise FileNotFoundError(f"Không tìm thấy file .aab: {aab}")

    token = _get_google_oauth_token(service_account_json)
    base_api = f"https://androidpublisher.googleapis.com/androidpublisher/v3/applications/{package_name}"
    upload_api = f"https://androidpublisher.googleapis.com/upload/androidpublisher/v3/applications/{package_name}"
    auth_headers = {"Authorization": f"Bearer {token}"}

    def _json_req(method: str, url: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        hdrs = dict(auth_headers)
        if data is not None:
            hdrs["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="ignore")
            if exc.code == 404 and "Package not found" in err_body:
                raise RuntimeError(
                    f"Google Play báo 404 (Package `{package_name}` chưa tồn tại). "
                    "Theo quy định bắt buộc của Google, bản `.aab` ĐẦU TIÊN của app mới phải được bấm Create app + kéo thả 1 lần duy nhất trên web Play Console; từ bản thứ 2 trở đi lệnh `upload` sẽ chạy tự động 100%!"
                ) from exc
            raise RuntimeError(f"Google Play API HTTP {exc.code}: {err_body[:400]}") from exc

    # 1. Create Edit
    edit = _json_req("POST", f"{base_api}/edits", {})
    edit_id = edit["id"]

    # 2. Upload AAB binary
    aab_bytes = aab.read_bytes()
    up_req = urllib.request.Request(
        f"{upload_api}/edits/{edit_id}/bundles?uploadType=media",
        data=aab_bytes,
        headers={**auth_headers, "Content-Type": "application/octet-stream"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(up_req, timeout=300) as resp:
            bundle_res = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Upload AAB thất bại (HTTP {exc.code}): {exc.read().decode('utf-8', errors='ignore')[:400]}") from exc

    version_code = bundle_res["versionCode"]

    # 3. Assign bundle to Track
    notes = []
    if release_notes_vi:
        notes.append({"language": "vi-VN", "text": release_notes_vi[:500]})
    if release_notes_en:
        notes.append({"language": "en-US", "text": release_notes_en[:500]})
    release_obj: dict[str, Any] = {
        "versionCodes": [str(version_code)],
        "status": release_status,
    }
    if notes:
        release_obj["releaseNotes"] = notes

    _json_req("PUT", f"{base_api}/edits/{edit_id}/tracks/{track}", {"track": track, "releases": [release_obj]})

    # 4. Commit Edit
    _json_req("POST", f"{base_api}/edits/{edit_id}:commit", {})

    return {
        "ok": True,
        "package_name": package_name,
        "version_code": version_code,
        "track": track,
        "status": release_status,
        "edit_id": edit_id,
        "aab_size_mb": round(len(aab_bytes) / (1024 * 1024), 2),
    }


def publish_store_pack_to_google_play(
    *,
    service_account_json: Path,
    pack_dir: Path,
    package_name: str = "",
    track: str = "alpha",
    release_status: str = "draft",
    default_language: str = "vi",
    upload_aab: bool = True,
    upload_graphics: bool = True,
    preserve_live_full_desc: bool = False,
    aab_path: Path | None = None,
    _http_client: Any = None,
) -> dict[str, Any]:
    """One-command template publisher via Google Play Developer API v3.

    Reads a standardized Store Pack folder (`play_spec.json`, `icon_512.png`,
    `feature_graphic_1024x500.png`, `screenshots/*.png`, `*.aab`) and atomically
    updates listing text, uploads all store graphics, uploads the signed `.aab`,
    assigns it to the target track, and commits the Edit.
    """
    if track not in VALID_PLAY_TRACKS:
        raise ValueError(f"Track không hợp lệ: `{track}`. Chọn 1 trong {VALID_PLAY_TRACKS}")
    if release_status not in ("draft", "completed", "halted", "inProgress"):
        raise ValueError(f"release_status không hợp lệ: `{release_status}`")

    pdir = Path(pack_dir).expanduser().resolve()
    spec_file = pdir / "play_spec.json"
    if not spec_file.is_file():
        raise FileNotFoundError(f"Không thấy `play_spec.json` trong thư mục template: {pdir}")
    spec = json.loads(spec_file.read_text(encoding="utf-8"))
    pkg = (package_name or spec.get("application_id") or "").strip()
    if not pkg:
        raise ValueError("Thiếu package_name (không có trong --package hay play_spec.json).")

    resolved_aab: Path | None = None
    if upload_aab:
        if aab_path:
            resolved_aab = Path(aab_path).expanduser().resolve()
        else:
            candidates = sorted(pdir.glob("*.aab"), key=lambda p: p.stat().st_mtime, reverse=True)
            if not candidates:
                raise FileNotFoundError(f"Không thấy file `.aab` nào trong {pdir} (truyền --skip-aab nếu chỉ cập nhật ảnh/chữ).")
            resolved_aab = candidates[0]
        if not resolved_aab.is_file():
            raise FileNotFoundError(f"Không thấy file `.aab`: {resolved_aab}")

    def _log(msg: str) -> None:
        if _http_client is None:
            print(msg, flush=True)

    _log(f"[1/5] Đang lấy OAuth2 token từ {service_account_json} ...")
    token = "mock-token" if _http_client is not None else _get_google_oauth_token(service_account_json)
    base_api = f"https://androidpublisher.googleapis.com/androidpublisher/v3/applications/{pkg}"
    upload_api = f"https://androidpublisher.googleapis.com/upload/androidpublisher/v3/applications/{pkg}"
    auth_headers = {"Authorization": f"Bearer {token}"}

    def _call(method: str, url: str, body: bytes | None = None, content_type: str = "", timeout: int = 45) -> dict[str, Any]:
        if _http_client is not None:
            return _http_client(method=method, url=url, body=body, content_type=content_type)
        hdrs = dict(auth_headers)
        if content_type:
            hdrs["Content-Type"] = content_type
        req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="ignore")
            if exc.code == 404 and "Package not found" in err_body:
                raise RuntimeError(
                    f"Google Play báo 404 (Package `{pkg}` chưa sẵn sàng cho API). "
                    "App mới cần kéo thả `.aab` lần đầu 1 lần trên Play Console (hoặc chờ ~1 phút sau khi tạo app); từ đó về sau `publish-pack` tự động 100%!"
                ) from exc
            if exc.code == 403:
                raise RuntimeError(
                    f"Google Play báo 403 (Thiếu quyền API cho `{pkg}`): {err_body[:300]} — "
                    "Bật quyền Quản trị viên (hoặc chờ ~5 phút đồng bộ quyền) trong Play Console -> Người dùng và quyền."
                ) from exc
            raise RuntimeError(f"Google Play API HTTP {exc.code} [{method} {url}]: {err_body[:450]}") from exc

    # 1. Create atomic Edit
    _log(f"[2/5] Mở phiên Edit trên Google Play cho `{pkg}` ...")
    edit_id = _call("POST", f"{base_api}/edits", b"{}", "application/json")["id"]
    _log(f"      -> edit_id = {edit_id}")
    summary: dict[str, Any] = {
        "ok": True,
        "package_name": pkg,
        "edit_id": edit_id,
        "track": track,
        "status": release_status,
        "listings_updated": [],
        "images_uploaded": [],
        "version_code": None,
    }

    # 2. Update Store Listing Text & Graphics (default_language -> 'vi', optional 'en-US')
    lang_map = [("vi", default_language)]
    if spec.get("en"):
        lang_map.append(("en", "en-US"))

    icon_file = pdir / "icon_512.png"
    fg_file = pdir / "feature_graphic_1024x500.png"
    ss_dir = pdir / "screenshots"
    ss_files = sorted(ss_dir.glob("*.png"))[:8] if ss_dir.is_dir() else []

    for spec_key, play_lang in lang_map:
        blk = spec.get(spec_key)
        if not blk:
            continue
        full_desc = str(blk.get("full_description") or "")
        if preserve_live_full_desc or not full_desc.strip():
            try:
                live_l = _call("GET", f"{base_api}/edits/{edit_id}/listings/{play_lang}")
                live_fd = str(live_l.get("fullDescription") or "").strip()
                if live_fd:
                    full_desc = live_fd
            except RuntimeError:
                pass
        listing_payload = {
            "language": play_lang,
            "title": str(blk["title"])[:PLAY_TITLE_MAX],
            "shortDescription": str(blk["short_description"])[:PLAY_SHORT_DESC_MAX],
            "fullDescription": full_desc[:PLAY_FULL_DESC_MAX],
        }
        _log(f"[3/5] Cập nhật chữ Store Listing ({play_lang}) ...")
        _call(
            "PUT",
            f"{base_api}/edits/{edit_id}/listings/{play_lang}",
            json.dumps(listing_payload, ensure_ascii=False).encode("utf-8"),
            "application/json",
        )
        summary["listings_updated"].append(play_lang)

        # Upload graphics onto default language (and reuse across locales automatically)
        if upload_graphics and spec_key == "vi":
            if icon_file.is_file():
                _log(f"      -> Upload Icon ({icon_file.name}) ...")
                _call(
                    "POST",
                    f"{upload_api}/edits/{edit_id}/listings/{play_lang}/icon?uploadType=media",
                    icon_file.read_bytes(),
                    "image/png",
                    timeout=60,
                )
                summary["images_uploaded"].append(f"{play_lang}:icon:{icon_file.name}")
            if fg_file.is_file():
                _log(f"      -> Upload Feature Graphic ({fg_file.name}) ...")
                _call(
                    "POST",
                    f"{upload_api}/edits/{edit_id}/listings/{play_lang}/featureGraphic?uploadType=media",
                    fg_file.read_bytes(),
                    "image/png",
                    timeout=60,
                )
                summary["images_uploaded"].append(f"{play_lang}:featureGraphic:{fg_file.name}")
            if ss_files:
                # Clear existing phone screenshots first so re-runs stay idempotent
                try:
                    _call("DELETE", f"{base_api}/edits/{edit_id}/listings/{play_lang}/phoneScreenshots")
                except RuntimeError:
                    pass
                for sf in ss_files:
                    _log(f"      -> Upload Screenshot ({sf.name}) ...")
                    _call(
                        "POST",
                        f"{upload_api}/edits/{edit_id}/listings/{play_lang}/phoneScreenshots?uploadType=media",
                        sf.read_bytes(),
                        "image/png",
                        timeout=60,
                    )
                    summary["images_uploaded"].append(f"{play_lang}:phoneScreenshots:{sf.name}")

    # 3. Upload Signed `.aab` & Assign Track
    if resolved_aab is not None:
        aab_bytes = resolved_aab.read_bytes()
        _log(f"[4/5] Đang upload .aab ({round(len(aab_bytes)/(1024*1024), 2)} MB): {resolved_aab.name} ...")
        bundle_res = _call(
            "POST",
            f"{upload_api}/edits/{edit_id}/bundles?uploadType=media",
            aab_bytes,
            "application/octet-stream",
            timeout=180,
        )
        version_code = bundle_res["versionCode"]
        _log(f"      -> Google Play đã nhận bundle versionCode={version_code}!")
        summary["version_code"] = version_code
        summary["aab_size_mb"] = round(len(aab_bytes) / (1024 * 1024), 2)

        notes = []
        if spec.get("vi", {}).get("release_notes"):
            notes.append({"language": default_language, "text": str(spec["vi"]["release_notes"])[:500]})
        if spec.get("en", {}).get("release_notes"):
            notes.append({"language": "en-US", "text": str(spec["en"]["release_notes"])[:500]})
        rel_obj: dict[str, Any] = {
            "versionCodes": [str(version_code)],
            "status": release_status,
        }
        if notes:
            rel_obj["releaseNotes"] = notes
        _log(f"      -> Gắn versionCode={version_code} vào kênh `{track}` (status={release_status}) ...")
        _call(
            "PUT",
            f"{base_api}/edits/{edit_id}/tracks/{track}",
            json.dumps({"track": track, "releases": [rel_obj]}, ensure_ascii=False).encode("utf-8"),
            "application/json",
        )

    # 4. Commit Edit
    _log(f"[5/5] Đang Commit Edit `{edit_id}` lên Google Play Console ...")
    _call("POST", f"{base_api}/edits/{edit_id}:commit", b"{}", "application/json")
    _log("      -> COMMIT THÀNH CÔNG!")
    return summary


def get_google_play_app_status(
    *,
    service_account_json: Path,
    package_name: str,
    _http_client: Any = None,
) -> dict[str, Any]:
    """Read live track releases and store listings (text + image counts) via Play Developer API v3."""
    pkg = (package_name or "").strip()
    if not pkg:
        raise ValueError("Thiếu package_name.")
    token = "mock-token" if _http_client is not None else _get_google_oauth_token(service_account_json)
    base_api = f"https://androidpublisher.googleapis.com/androidpublisher/v3/applications/{pkg}"
    auth_headers = {"Authorization": f"Bearer {token}"}

    def _call(method: str, url: str, body: bytes | None = None, content_type: str = "") -> dict[str, Any]:
        if _http_client is not None:
            return _http_client(method=method, url=url, body=body, content_type=content_type)
        hdrs = dict(auth_headers)
        if content_type:
            hdrs["Content-Type"] = content_type
        req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw else {}

    edit_id = _call("POST", f"{base_api}/edits", b"{}", "application/json")["id"]
    try:
        tracks_res = _call("GET", f"{base_api}/edits/{edit_id}/tracks")
        listings_res = _call("GET", f"{base_api}/edits/{edit_id}/listings")
        tracks_out: dict[str, Any] = {}
        for t in tracks_res.get("tracks", []):
            tracks_out[t["track"]] = [
                {
                    "name": r.get("name", ""),
                    "status": r.get("status", ""),
                    "versionCodes": r.get("versionCodes", []),
                    "userFraction": r.get("userFraction"),
                }
                for r in t.get("releases", [])
            ]
        listings_out: list[dict[str, Any]] = []
        for l in listings_res.get("listings", []):
            lang = l["language"]
            fg_cnt = 0
            ss_cnt = 0
            try:
                fg_cnt = len(_call("GET", f"{base_api}/edits/{edit_id}/listings/{lang}/featureGraphic").get("images", []))
            except Exception:
                pass
            try:
                ss_cnt = len(_call("GET", f"{base_api}/edits/{edit_id}/listings/{lang}/phoneScreenshots").get("images", []))
            except Exception:
                pass
            listings_out.append({
                "language": lang,
                "title": l.get("title", ""),
                "shortDescription": l.get("shortDescription", ""),
                "fullDescriptionLen": len(l.get("fullDescription", "")),
                "featureGraphicCount": fg_cnt,
                "phoneScreenshotsCount": ss_cnt,
            })
        return {
            "ok": True,
            "package_name": pkg,
            "tracks": tracks_out,
            "listings": listings_out,
        }
    finally:
        try:
            _call("DELETE", f"{base_api}/edits/{edit_id}")
        except Exception:
            pass


def promote_google_play_track(
    *,
    service_account_json: Path,
    package_name: str,
    from_track: str = "alpha",
    to_track: str = "production",
    release_status: str = "completed",
    user_fraction: float | None = None,
    release_notes_vi: str = "",
    release_notes_en: str = "",
    _http_client: Any = None,
) -> dict[str, Any]:
    """Promote the latest release from one track (e.g. internal/alpha) to another (e.g. production) via Play API v3."""
    if from_track not in VALID_PLAY_TRACKS or to_track not in VALID_PLAY_TRACKS:
        raise ValueError(f"Track không hợp lệ: {from_track} -> {to_track}")
    if from_track == to_track:
        raise ValueError("from_track và to_track phải khác nhau.")
    if release_status not in ("draft", "completed", "halted", "inProgress"):
        raise ValueError(f"release_status không hợp lệ: {release_status}")
    if release_status == "inProgress":
        if user_fraction is None or not (0.0 < user_fraction < 1.0):
            raise ValueError("Khi status=inProgress, cần truyền user_fraction trong khoảng (0, 1), vd: 0.2.")

    pkg = (package_name or "").strip()
    token = "mock-token" if _http_client is not None else _get_google_oauth_token(service_account_json)
    base_api = f"https://androidpublisher.googleapis.com/androidpublisher/v3/applications/{pkg}"
    auth_headers = {"Authorization": f"Bearer {token}"}

    def _call(method: str, url: str, body: bytes | None = None, content_type: str = "") -> dict[str, Any]:
        if _http_client is not None:
            return _http_client(method=method, url=url, body=body, content_type=content_type)
        hdrs = dict(auth_headers)
        if content_type:
            hdrs["Content-Type"] = content_type
        req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
        with urllib.request.urlopen(req, timeout=45) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw else {}

    edit_id = _call("POST", f"{base_api}/edits", b"{}", "application/json")["id"]
    src_track = _call("GET", f"{base_api}/edits/{edit_id}/tracks/{from_track}")
    releases = src_track.get("releases") or []
    if not releases:
        raise RuntimeError(f"Kênh nguồn `{from_track}` không có bản phát hành nào để nâng cấp.")
    latest = releases[0]
    version_codes = [str(v) for v in (latest.get("versionCodes") or [])]
    if not version_codes:
        raise RuntimeError(f"Bản phát hành trên `{from_track}` không có versionCodes.")

    notes = list(latest.get("releaseNotes") or [])
    if release_notes_vi or release_notes_en:
        notes = []
        if release_notes_vi:
            notes.append({"language": "vi", "text": release_notes_vi[:500]})
        if release_notes_en:
            notes.append({"language": "en-US", "text": release_notes_en[:500]})

    new_rel: dict[str, Any] = {
        "versionCodes": version_codes,
        "status": release_status,
    }
    if latest.get("name"):
        new_rel["name"] = latest["name"]
    if release_status == "inProgress" and user_fraction is not None:
        new_rel["userFraction"] = round(float(user_fraction), 4)
    if notes:
        new_rel["releaseNotes"] = notes

    _call(
        "PUT",
        f"{base_api}/edits/{edit_id}/tracks/{to_track}",
        json.dumps({"track": to_track, "releases": [new_rel]}, ensure_ascii=False).encode("utf-8"),
        "application/json",
    )
    _call("POST", f"{base_api}/edits/{edit_id}:commit", b"{}", "application/json")
    return {
        "ok": True,
        "package_name": pkg,
        "edit_id": edit_id,
        "from_track": from_track,
        "to_track": to_track,
        "version_codes": version_codes,
        "status": release_status,
        "user_fraction": new_rel.get("userFraction"),
    }
