from __future__ import annotations

from pathlib import Path

from core.harness_gates import run_static_micro_gates
from core.play_release import GOOGLE_ADMOB_TEST_APP_ID, run_play_preflight
from core.skills import load_product_quality_playbook, load_stack_skill
from core.spec_kit import render_constitution


def test_product_quality_playbook_loaded_into_flutter_stack_skill():
    playbook = load_product_quality_playbook()
    assert "Octalysis" in playbook
    assert "Acoustic Bullet-Time" in playbook
    assert "Rewarded Ads" in playbook

    flutter_skill = load_stack_skill("flutter-mobile")
    assert "Studio Product, Game Design & Behavioral Psychology Playbook" in flutter_skill
    assert "Fitts's Law" in flutter_skill


def test_spec_kit_constitution_includes_product_craft_and_4tab_articles():
    doc = render_constitution(stack_id="flutter-mobile", product_type="game")
    assert "ART-5" in doc
    assert "Hick's Law" in doc
    assert "PRE-FG-4" in doc
    assert "p95 <= 250ms" in doc


def test_harness_gates_blocks_tofu_glyphs_and_dead_production_cta(tmp_path: Path):
    f1 = tmp_path / "lib/screens/home_screen.dart"
    f1.parent.mkdir(parents=True, exist_ok=True)
    f1.write_text(
        "class Home {\n"
        "  final title = '2–5 tiếng tăng tốc';\n"
        "  final err = 'Gói VIP chưa sẵn sàng trên môi trường này.';\n"
        "}\n",
        encoding="utf-8",
    )
    res = run_static_micro_gates(
        tmp_path,
        changed_files=["lib/screens/home_screen.dart"],
        supports_flutter=True,
        supports_python=False,
    )
    assert res["ok"] is False
    assert any("CTA chết" in v for v in res["violations"])
    assert any("2–5" in w for w in res["warnings"])

    f2 = tmp_path / "lib/screens/bad_glyph.dart"
    f2.write_text("const broken = 'Luyện tập □ lỗi';\n", encoding="utf-8")
    res2 = run_static_micro_gates(
        tmp_path,
        changed_files=["lib/screens/bad_glyph.dart"],
        supports_flutter=True,
        supports_python=False,
    )
    assert res2["ok"] is False
    assert any("tofu" in v.lower() for v in res2["violations"])


def test_play_preflight_production_mode_blocks_test_admob_and_dead_cta(tmp_path: Path):
    (tmp_path / "android/app/src/main/res/mipmap-xxxhdpi").mkdir(parents=True, exist_ok=True)
    (tmp_path / "lib/screens").mkdir(parents=True, exist_ok=True)
    (tmp_path / "android/app/build.gradle.kts").write_text(
        'android { defaultConfig { applicationId = "com.hung.demo"; minSdk = 24 } }\n',
        encoding="utf-8",
    )
    (tmp_path / "android/app/src/main/AndroidManifest.xml").write_text(
        '<manifest xmlns:android="http://schemas.android.com/apk/res/android">'
        '<uses-permission android:name="android.permission.INTERNET"/>'
        '<application android:label="Demo App">'
        f'<meta-data android:name="com.google.android.gms.ads.APPLICATION_ID" android:value="{GOOGLE_ADMOB_TEST_APP_ID}"/>'
        "</application></manifest>\n",
        encoding="utf-8",
    )
    (tmp_path / "android/app/src/main/res/mipmap-xxxhdpi/ic_launcher.png").write_bytes(b"\x89PNG" + b"0" * 16000)
    (tmp_path / "pubspec.yaml").write_text("name: demo\nversion: 2.0.0+2\n", encoding="utf-8")
    (tmp_path / "lib/screens/home.dart").write_text(
        "const msg = 'Gói VIP chưa sẵn sàng trên môi trường này.';\n",
        encoding="utf-8",
    )

    closed_res = run_play_preflight(tmp_path, production_mode=False)
    assert closed_res["passed"] is True

    prod_res = run_play_preflight(tmp_path, production_mode=True)
    assert prod_res["passed"] is False
    by_id = {c["id"]: c for c in prod_res["checks"]}
    assert by_id["admob_app_id"]["status"] == "fail"
    assert by_id["zero_dead_cta"]["status"] == "fail"
    assert by_id["r8_minification"]["status"] == "warn"
    assert by_id["android15_edge_to_edge"]["status"] == "warn"
