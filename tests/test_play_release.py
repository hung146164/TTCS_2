"""Unit tests for core.play_release (Preflight, Keystore, Store Pack, Signed AAB Patch/Workflow, Upload validation)."""
from __future__ import annotations

from pathlib import Path
import shutil
import pytest

from core.play_release import (
    build_play_aab_workflow_yaml,
    build_privacy_policy_html,
    build_store_listing_pack,
    generate_upload_keystore,
    patch_android_for_play_release,
    publish_store_pack_to_google_play,
    run_play_preflight,
    validate_store_listing_spec,
)


def _make_fake_flutter_ws(root: Path, *, app_id: str = "com.hungstudio.tet2027", label: str = "Ghép Mâm Cỗ Tết 2027") -> Path:
    (root / "android/app/src/main/res/mipmap-xxxhdpi").mkdir(parents=True, exist_ok=True)
    (root / "android/app/build.gradle.kts").write_text(
        f"""
android {{
    namespace = "com.aiorchestrator.app_template"
    defaultConfig {{
        applicationId = "{app_id}"
        minSdk = maxOf(flutter.minSdkVersion, 23)
        targetSdk = flutter.targetSdkVersion
    }}
    buildTypes {{
        release {{
            isMinifyEnabled = false
            signingConfig = signingConfigs.getByName("debug")
        }}
    }}
}}
""",
        encoding="utf-8",
    )
    (root / "android/app/src/main/AndroidManifest.xml").write_text(
        f"""<manifest xmlns:android="http://schemas.android.com/apk/res/android">
    <uses-permission android:name="android.permission.INTERNET" />
    <uses-permission android:name="android.permission.ACCESS_NETWORK_STATE" />
    <application android:label="{label}">
        <meta-data android:name="com.google.android.gms.ads.APPLICATION_ID" android:value="ca-app-pub-3940256099942544~3347511713" />
    </application>
</manifest>
""",
        encoding="utf-8",
    )
    (root / "android/app/proguard-rules.pro").write_text("-keep class com.google.android.gms.ads.** { *; }\n", encoding="utf-8")
    (root / "pubspec.yaml").write_text("name: app_template\nversion: 1.0.0+1\n", encoding="utf-8")
    (root / "android/app/src/main/res/mipmap-xxxhdpi/ic_launcher.png").write_bytes(b"\x89PNG" + b"0" * 20000)
    return root


def test_preflight_passes_clean_project_with_warnings_only(tmp_path: Path) -> None:
    ws = _make_fake_flutter_ws(tmp_path / "ws")
    res = run_play_preflight(ws)
    assert res["passed"] is True
    assert res["blocking_count"] == 0
    # Expect warning on debug signing and test AdMob ID
    ids = {c["id"]: c["status"] for c in res["checks"]}
    assert ids["application_id"] == "pass"
    assert ids["min_sdk"] == "pass"
    assert ids["launcher_icon"] == "pass"
    assert ids["release_signing"] == "warn"
    assert ids["admob_app_id"] == "warn"


def test_patch_android_for_play_release_preserves_namespace_and_adds_release_signing(tmp_path: Path) -> None:
    ws = _make_fake_flutter_ws(tmp_path / "ws", app_id="com.aiorchestrator.app_template", label="App (v2)")
    patch_android_for_play_release(
        ws,
        application_id="com.hungstudio.ghepmamcotet2027",
        app_label="Ghép Mâm Cỗ Tết 2027",
        admob_app_id="ca-app-pub-1234567890123456~1234567890",
    )
    gradle = (ws / "android/app/build.gradle.kts").read_text(encoding="utf-8")
    manifest = (ws / "android/app/src/main/AndroidManifest.xml").read_text(encoding="utf-8")
    assert 'namespace = "com.aiorchestrator.app_template"' in gradle
    assert 'applicationId = "com.hungstudio.ghepmamcotet2027"' in gradle
    assert "maxOf(flutter.targetSdkVersion, 35)" in gradle
    assert 'signingConfigs' in gradle and 'key.properties' in gradle
    assert 'android:label="Ghép Mâm Cỗ Tết 2027"' in manifest
    assert 'ca-app-pub-1234567890123456~1234567890' in manifest


def test_build_play_aab_workflow_yaml_contains_java21_and_aab_cmd() -> None:
    yml = build_play_aab_workflow_yaml(
        artifact_basename="ghep-mam-co-tet-2027",
        version_name="1.0.0",
        version_code=1,
        require_keystore=True,
        upload_track="internal",
        package_name="com.hungstudio.ghepmamcotet2027",
    )
    assert "java-version: '21'" in yml
    assert "flutter build appbundle --release --build-name=1.0.0 --build-number=1" in yml
    assert "PLAY_KEYSTORE_BASE64" in yml
    assert "r0adkll/upload-google-play@v1" in yml
    assert "track: internal" in yml


def test_store_listing_pack_and_privacy_policy_generation(tmp_path: Path) -> None:
    Image = pytest.importorskip("PIL.Image")

    icon_src = tmp_path / "src_icon.png"
    fg_src = tmp_path / "src_fg.png"
    ss_src = tmp_path / "screen1.png"
    Image.new("RGB", (1024, 1024), (200, 30, 30)).save(icon_src)
    Image.new("RGB", (1920, 1080), (240, 180, 40)).save(fg_src)
    Image.new("RGB", (390, 844), (255, 248, 230)).save(ss_src)

    spec = {
        "application_id": "com.hungstudio.ghepmamcotet2027",
        "developer_name": "Hung Studio",
        "contact_email": "support@hungstudio.vn",
        "category": "Games · Puzzle",
        "uses_ads": True,
        "uses_iap": True,
        "uses_microphone_offline": False,
        "vi": {
            "title": "Ghép Mâm Cỗ Tết 2027",
            "short_description": "Thả và ghép 11 món Tết cổ truyền 60fps, săn Mâm Ngũ Quả Hoàng Kim cực cuốn!",
            "full_description": "Mô tả chi tiết game Ghép Mâm Cỗ Tết 2027.",
            "tags": ["puzzle", "casual", "tet"],
        },
    }
    assert validate_store_listing_spec(spec) == []
    out = tmp_path / "export"
    res = build_store_listing_pack(
        out,
        spec=spec,
        icon_src=icon_src,
        feature_graphic_src=fg_src,
        screenshot_srcs=[ss_src],
    )
    assert (out / "icon_512.png").is_file()
    assert (out / "feature_graphic_1024x500.png").is_file()
    assert (out / "privacy_policy.html").is_file()
    assert (out / "listing_vi.md").is_file()
    assert (out / "play_console_checklist.md").is_file()
    with Image.open(out / "icon_512.png") as im:
        assert im.size == (512, 512)
    with Image.open(out / "feature_graphic_1024x500.png") as im:
        assert im.size == (1024, 500)
    assert res["count"] >= 6


def test_privacy_policy_mentions_offline_mic_when_enabled() -> None:
    html_text = build_privacy_policy_html(
        app_name="Khủng Long Luyện N/L",
        developer_name="Hung Studio",
        contact_email="test@example.com",
        uses_microphone_offline=True,
    )
    assert "RECORD_AUDIO" in html_text
    assert "100% ngoại tuyến" in html_text


@pytest.mark.skipif(not shutil.which("keytool"), reason="keytool not installed")
def test_generate_upload_keystore_creates_jks_and_secrets(tmp_path: Path) -> None:
    res = generate_upload_keystore(tmp_path / "keys", store_password="TestPassword2027")
    assert Path(res["keystore_path"]).is_file()
    assert Path(res["key_properties_path"]).is_file()
    assert Path(res["github_secrets_path"]).is_file()
    assert res["base64_length"] > 100


def test_publish_store_pack_to_google_play_uploads_text_graphics_and_aab(tmp_path: Path) -> None:
    import json

    pack = tmp_path / "pack"
    (pack / "screenshots").mkdir(parents=True)
    (pack / "play_spec.json").write_text(
        json.dumps({
            "application_id": "com.hung.ghepmamcotet2027",
            "vi": {
                "title": "Ghép Mâm Cỗ Tết 2027",
                "short_description": "Thả và ghép 11 món Tết 60fps cực cuốn!",
                "full_description": "Mô tả chi tiết Tết 2027.",
                "release_notes": "Ra mắt v1.0.0",
            },
            "en": {
                "title": "Tet 2027 Merge",
                "short_description": "Drop & merge 11 Vietnamese Tet treats!",
                "full_description": "Full English description.",
                "release_notes": "Launch v1.0.0",
            },
        }),
        encoding="utf-8",
    )
    (pack / "icon_512.png").write_bytes(b"\x89PNGicon")
    (pack / "feature_graphic_1024x500.png").write_bytes(b"\x89PNGfg")
    (pack / "screenshots/01_promo.png").write_bytes(b"\x89PNGss1")
    (pack / "screenshots/02_promo.png").write_bytes(b"\x89PNGss2")
    (pack / "app-v1-release.aab").write_bytes(b"PK\x03\x04aab")

    calls: list[tuple[str, str]] = []

    def fake_http(*, method: str, url: str, body: bytes | None = None, content_type: str = ""):
        calls.append((method, url))
        if url.endswith("/edits"):
            return {"id": "edit-123"}
        if "/bundles" in url:
            return {"versionCode": 1}
        return {}

    res = publish_store_pack_to_google_play(
        service_account_json=tmp_path / "unused.json",
        pack_dir=pack,
        track="alpha",
        release_status="draft",
        _http_client=fake_http,
    )
    assert res["ok"] is True
    assert res["version_code"] == 1
    assert res["listings_updated"] == ["vi", "en-US"]
    assert len(res["images_uploaded"]) == 4  # icon + fg + 2 screenshots
    assert any(m == "POST" and "/listings/vi/icon" in u for m, u in calls)
    assert any(m == "POST" and "/listings/vi/featureGraphic" in u for m, u in calls)
    assert sum(1 for m, u in calls if m == "POST" and "/listings/vi/phoneScreenshots" in u) == 2
    assert any(m == "POST" and "/bundles" in u for m, u in calls)
    assert any(m == "PUT" and "/tracks/alpha" in u for m, u in calls)
    assert calls[-1][0] == "POST" and calls[-1][1].endswith(":commit")


def test_get_google_play_app_status_and_promote_track(tmp_path: Path):
    from core.play_release import get_google_play_app_status, promote_google_play_track

    calls: list[tuple[str, str, bytes | None]] = []

    def fake_http(*, method: str, url: str, body=None, content_type: str = ""):
        calls.append((method, url, body))
        if url.endswith("/edits"):
            return {"id": "edit-99"}
        if url.endswith("/tracks"):
            return {
                "tracks": [
                    {"track": "alpha", "releases": [{"name": "2.3.2", "status": "completed", "versionCodes": ["7"]}]},
                    {"track": "production", "releases": [{"name": "2.3.2", "status": "completed", "versionCodes": ["7"]}]},
                ]
            }
        if url.endswith("/tracks/alpha"):
            return {"track": "alpha", "releases": [{"name": "2.4.0", "status": "completed", "versionCodes": ["8"], "releaseNotes": [{"language": "vi", "text": "Bản mới"}]}]}
        if url.endswith("/listings"):
            return {"listings": [{"language": "vi", "title": "Game Test", "shortDescription": "Short", "fullDescription": "Full desc"}]}
        if url.endswith("/featureGraphic"):
            return {"images": [{"id": "fg1"}]}
        if url.endswith("/phoneScreenshots"):
            return {"images": [{"id": f"s{i}"} for i in range(7)]}
        return {}

    st = get_google_play_app_status(
        service_account_json=tmp_path / "unused.json",
        package_name="com.hung.testapp",
        _http_client=fake_http,
    )
    assert st["ok"] is True
    assert st["tracks"]["production"][0]["versionCodes"] == ["7"]
    assert st["listings"][0]["phoneScreenshotsCount"] == 7
    assert any(m == "DELETE" and u.endswith("/edits/edit-99") for m, u, _ in calls)

    calls.clear()
    pr = promote_google_play_track(
        service_account_json=tmp_path / "unused.json",
        package_name="com.hung.testapp",
        from_track="alpha",
        to_track="production",
        release_status="inProgress",
        user_fraction=0.25,
        _http_client=fake_http,
    )
    assert pr["ok"] is True
    assert pr["version_codes"] == ["8"]
    assert pr["user_fraction"] == 0.25
    assert any(m == "PUT" and u.endswith("/tracks/production") for m, u, _ in calls)
    assert calls[-1][0] == "POST" and calls[-1][1].endswith(":commit")


def test_publish_pack_preserve_live_full_desc(tmp_path: Path):
    import json
    from core.play_release import publish_store_pack_to_google_play

    pack = tmp_path / "pack"
    pack.mkdir()
    (pack / "play_spec.json").write_text(
        json.dumps({"application_id": "com.hung.keepdesc", "vi": {"title": "App Mới", "short_description": "Mô tả ngắn mới", "full_description": ""}}),
        encoding="utf-8",
    )
    sent_listing: dict = {}

    def fake_http(*, method: str, url: str, body=None, content_type: str = ""):
        if url.endswith("/edits"):
            return {"id": "edit-55"}
        if method == "GET" and url.endswith("/listings/vi"):
            return {"language": "vi", "fullDescription": "Mô tả đầy đủ v2.3.2 giữ nguyên trên chợ!"}
        if method == "PUT" and url.endswith("/listings/vi"):
            sent_listing.update(json.loads(body.decode("utf-8")))
            return {}
        return {}

    res = publish_store_pack_to_google_play(
        service_account_json=tmp_path / "unused.json",
        pack_dir=pack,
        upload_aab=False,
        upload_graphics=False,
        preserve_live_full_desc=True,
        _http_client=fake_http,
    )
    assert res["ok"] is True
    assert sent_listing["title"] == "App Mới"
    assert sent_listing["fullDescription"] == "Mô tả đầy đủ v2.3.2 giữ nguyên trên chợ!"
