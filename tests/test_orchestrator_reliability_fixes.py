from pathlib import Path
from core.coding_squad import is_solo_final_integration_task, select_parallel_ready_tasks
from core.company_memory import DEFAULT_SEED_LESSONS, select_relevant_lessons
from core.db import DEFAULT_PROJECT_POLICY, normalize_policy
from core.github_ci import _apply_android_build_suffix, _ensure_android_release_safe
from core.harness_gates import DEFAULT_PROTECTED_PATHS, check_pre_merge_paths
from core.plugin_registry import ensure_flutter_analysis_excludes_packages


def test_ensure_flutter_analysis_excludes_packages_existing_exclude(tmp_path: Path):
    ao = tmp_path / "analysis_options.yaml"
    ao.write_text(
        "include: package:flutter_lints/flutter.yaml\n\nanalyzer:\n  exclude:\n    - build/**\n    - web/**\n",
        encoding="utf-8",
    )
    assert ensure_flutter_analysis_excludes_packages(tmp_path) is True
    txt = ao.read_text(encoding="utf-8")
    assert "    - packages/**" in txt
    # Idempotent on second call
    assert ensure_flutter_analysis_excludes_packages(tmp_path) is False


def test_ensure_flutter_analysis_excludes_packages_no_analyzer_section(tmp_path: Path):
    ao = tmp_path / "analysis_options.yaml"
    ao.write_text("include: package:flutter_lints/flutter.yaml\n", encoding="utf-8")
    assert ensure_flutter_analysis_excludes_packages(tmp_path) is True
    txt = ao.read_text(encoding="utf-8")
    assert "analyzer:\n  exclude:\n    - packages/**" in txt


def test_apply_android_build_suffix_preserves_string_resource_ref(tmp_path: Path):
    app_dir = tmp_path / "android/app"
    res_dir = app_dir / "src/main/res/values"
    res_dir.mkdir(parents=True)
    (app_dir / "build.gradle.kts").write_text('android { defaultConfig { applicationId = "com.hung.demo" } }', encoding="utf-8")
    manifest = app_dir / "src/main/AndroidManifest.xml"
    manifest.write_text(
        '<manifest><application android:label="@string/app_name" android:name="${applicationName}"></application></manifest>',
        encoding="utf-8",
    )
    strings = res_dir / "strings.xml"
    strings.write_text('<resources><string name="app_name">Lịch Vạn Niên 2027</string></resources>', encoding="utf-8")

    info = _apply_android_build_suffix(tmp_path, 2, project_name="Lịch Vạn Niên 2027")
    assert info["application_id"] == "com.hung.demo.v2"
    assert info["app_label"] == "Lịch Vạn Niên 2027 (v2)"
    # Manifest MUST still hold valid @string/app_name (NOT broken "@string/app_name (v2)")!
    assert 'android:label="@string/app_name"' in manifest.read_text(encoding="utf-8")
    assert "<string name=\"app_name\">Lịch Vạn Niên 2027 (v2)</string>" in strings.read_text(encoding="utf-8")


def test_apply_android_build_suffix_string_ref_without_strings_xml_falls_back_to_literal(tmp_path: Path):
    app_dir = tmp_path / "android/app"
    (app_dir / "src/main").mkdir(parents=True)
    manifest = app_dir / "src/main/AndroidManifest.xml"
    manifest.write_text('<manifest><application android:label="@string/app_name"></application></manifest>', encoding="utf-8")

    info = _apply_android_build_suffix(tmp_path, 3, project_name="Lịch Vạn Niên 2027")
    assert info["app_label"] == "Lịch Vạn Niên 2027 (v3)"
    assert 'android:label="Lịch Vạn Niên 2027 (v3)"' in manifest.read_text(encoding="utf-8")


def test_apply_android_build_suffix_literal_label(tmp_path: Path):
    app_dir = tmp_path / "android/app"
    (app_dir / "src/main").mkdir(parents=True)
    manifest = app_dir / "src/main/AndroidManifest.xml"
    manifest.write_text('<manifest><application android:label="My App (v1)"></application></manifest>', encoding="utf-8")

    info = _apply_android_build_suffix(tmp_path, 4, project_name="My App")
    assert info["app_label"] == "My App (v4)"
    assert 'android:label="My App (v4)"' in manifest.read_text(encoding="utf-8")


def test_ensure_android_release_safe_disables_r8_and_creates_proguard(tmp_path: Path):
    app_dir = tmp_path / "android/app"
    app_dir.mkdir(parents=True)
    gradle = app_dir / "build.gradle.kts"
    gradle.write_text(
        'android {\n    namespace = "com.hung.lichvannien2027"\n    buildTypes {\n        release {\n            signingConfig = signingConfigs.getByName("debug")\n        }\n    }\n}\n',
        encoding="utf-8",
    )

    res = _ensure_android_release_safe(tmp_path)
    assert res["proguard_created"] is True
    assert res["gradle_patched"] is True

    gtxt = gradle.read_text(encoding="utf-8")
    assert "isMinifyEnabled = false" in gtxt
    assert "isShrinkResources = false" in gtxt
    assert "proguard-rules.pro" in gtxt
    assert 'abiFilters += listOf("arm64-v8a")' in gtxt

    pg = (app_dir / "proguard-rules.pro").read_text(encoding="utf-8")
    assert "-keep class io.flutter.** { *; }" in pg
    assert "-keep class com.hung.lichvannien2027.** { *; }" in pg
    assert "-keep class com.google.android.gms.ads.** { *; }" in pg

    # Idempotent second call
    res2 = _ensure_android_release_safe(tmp_path)
    assert res2 == {"proguard_created": False, "gradle_patched": False}


def test_company_memory_seeds_android_release_r8_lesson_and_retrieves_it():
    titles = [x["title"] for x in DEFAULT_SEED_LESSONS]
    assert any("Android Release APK" in t and "proguard-rules.pro" in t for t in titles)
    selected = select_relevant_lessons(
        DEFAULT_SEED_LESSONS,
        stack="flutter-mobile",
        query_text="Lịch Vạn Niên 2027 Android Widgets build.gradle.kts lib/features/today/*",
        limit=4,
    )
    top_titles = [x["title"] for x in selected]
    # Non-voice Flutter app MUST get Android R8/ProGuard + Flutter UI/Web lessons in top 4 (not crowded out by mic/ASR!)
    assert any("proguard-rules.pro" in t for t in top_titles)
    assert any("DropdownButtonFormField" in t for t in top_titles)
    assert any("ListTile/SwitchListTile" in t for t in top_titles)
    assert any("AssetManifest" in t for t in top_titles)


def test_default_project_policy_unlimited_task_max_tokens():
    assert DEFAULT_PROJECT_POLICY["task_max_tokens"] == 0
    assert normalize_policy({})["task_max_tokens"] == 0
    assert normalize_policy({"task_max_tokens": 0})["task_max_tokens"] == 0
    # Explicit positive user overrides remain respected
    assert normalize_policy({"task_max_tokens": 500_000})["task_max_tokens"] == 500_000


def test_is_solo_final_integration_task_and_protected_path_enforcement():
    tasks = [
        {"id": "T-01", "wave": 1, "allowed_files": ["pubspec.yaml", "lib/core/*"]},
        {"id": "T-02", "wave": 2, "allowed_files": ["lib/features/word/*"]},
        {"id": "T-03", "wave": 2, "allowed_files": ["lib/features/arena/*"]},
        {"id": "T-04", "wave": 3, "allowed_files": ["lib/main.dart", "lib/features/home/*"]},
    ]
    assert is_solo_final_integration_task(tasks[0], tasks) is False  # Wave 1
    assert is_solo_final_integration_task(tasks[1], tasks) is False  # Parallel Wave 2
    assert is_solo_final_integration_task(tasks[2], tasks) is False  # Parallel Wave 2
    assert is_solo_final_integration_task(tasks[3], tasks) is True   # Solo final Wave 3

    # Single-wave or multi-task final wave MUST stay strictly scoped
    assert is_solo_final_integration_task(tasks[0], [tasks[0]]) is False
    two_final = tasks + [{"id": "T-05", "wave": 3, "allowed_files": ["lib/features/profile/*"]}]
    assert is_solo_final_integration_task(tasks[3], two_final) is False

    # Relaxed enforce_scope on solo final integration still allows cross-module Dart wiring
    # while ALWAYS blocking protected files (.env, secrets, workflows)!
    ok_gate = check_pre_merge_paths(
        ["lib/main.dart", "lib/features/arena/arena_screen.dart"],
        allowed_files=tasks[3]["allowed_files"],
        protected_paths=DEFAULT_PROTECTED_PATHS,
        enforce_scope=False,
    )
    assert ok_gate["ok"] is True

    blocked_gate = check_pre_merge_paths(
        ["lib/main.dart", ".github/workflows/ci.yml", "test/contract_api.dart"],
        allowed_files=tasks[3]["allowed_files"],
        protected_paths=DEFAULT_PROTECTED_PATHS,
        enforce_scope=False,
    )
    assert blocked_gate["ok"] is False
    assert ".github/workflows/ci.yml" in blocked_gate["protected_hits"]
    assert "test/contract_api.dart" in blocked_gate["protected_hits"]


def test_select_parallel_ready_tasks_balances_least_used_seats():
    tasks = [
        {"id": "T-01", "wave": 1, "title": "Foundation Audio", "depends_on": [], "allowed_files": ["lib/core/*"]},
        {"id": "T-02", "wave": 2, "title": "Word Game UI Screen", "depends_on": ["T-01"], "allowed_files": ["lib/word/*"]},
        {"id": "T-03", "wave": 2, "title": "Arena Audio Kotlin", "depends_on": ["T-01"], "allowed_files": ["lib/arena/*"]},
        {"id": "T-04", "wave": 3, "title": "Home UI Integration Layout", "depends_on": ["T-02", "T-03"], "allowed_files": ["lib/main.dart"]},
    ]
    seats = ["dev_1", "dev_2", "dev_3"]
    conns = {"dev_1": "alex", "dev_2": "hung", "dev_3": "join"}

    # Wave 1: all 0 -> audio domain picks dev_2
    usage = {"dev_1": 0, "dev_2": 0, "dev_3": 0}
    w1 = select_parallel_ready_tasks(
        tasks, completed_task_ids=set(), active_coding_jobs=[], available_seats=seats, seat_connections=conns, seat_usage_counts=usage
    )
    assert len(w1) == 1 and w1[0][1] == "dev_2"
    usage[w1[0][1]] += 1

    # Wave 2 (2 tasks): dev_1 (0) and dev_3 (0) MUST be picked so dev_3 (join) is NOT starved while dev_2 rests!
    w2 = select_parallel_ready_tasks(
        tasks, completed_task_ids={"T-01"}, active_coding_jobs=[], available_seats=seats, seat_connections=conns, seat_usage_counts=usage
    )
    w2_seats = {t["id"]: s for t, s in w2}
    assert set(w2_seats.values()) == {"dev_1", "dev_3"}
    assert w2_seats["T-02"] == "dev_1"  # UI affinity among tied least-used seats
    assert w2_seats["T-03"] == "dev_3"  # Balances quota to dev_3 instead of overloading dev_2!

    # Solo Wave 3 when dev_1=2, dev_2=1, dev_3=0 -> MUST pick dev_3 regardless of "Home UI" keywords!
    w3 = select_parallel_ready_tasks(
        tasks,
        completed_task_ids={"T-01", "T-02", "T-03"},
        active_coding_jobs=[],
        available_seats=seats,
        seat_connections=conns,
        seat_usage_counts={"dev_1": 2, "dev_2": 1, "dev_3": 0},
    )
    assert len(w3) == 1 and w3[0][0]["id"] == "T-04" and w3[0][1] == "dev_3"
