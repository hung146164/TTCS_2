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


class _AutoModeFakeRunner:
    def __init__(self, ba_envelope=None, arch_envelope=None):
        self.ba_envelope = ba_envelope
        self.arch_envelope = arch_envelope

    def resolve_seat(self, role: str, seat: str | None = None):
        return None, {"is_fallback": True}

    def available_coding_seats(self):
        return ["dev_1"], {"dev_1": "Mock-Coding"}

    async def invoke_json(self, *, role, system_prompt, user_prompt, output_type, timeout_seconds=150, seat=None, **kwargs):
        from core.contracts import PMReviewEnvelope, TechReviewEnvelope

        if output_type is PMReviewEnvelope:
            return (
                PMReviewEnvelope(verdict="approve", summary_for_human="Đã kiểm duyệt hợp lệ."),
                {"connection_name": f"Mock-{role}", "provider": "managed", "model": "mock-pm"},
            )
        if output_type is TechReviewEnvelope:
            return (
                TechReviewEnvelope(verdict="approved", summary_for_human="Kiến trúc khả thi."),
                {"connection_name": f"Mock-{role}", "provider": "managed", "model": "mock-rev"},
            )
        if role == "BA" and self.ba_envelope is not None:
            return self.ba_envelope, {"connection_name": "Mock-BA", "provider": "managed", "model": "mock-ba"}
        if role == "Architect" and self.arch_envelope is not None:
            return self.arch_envelope, {"connection_name": "Mock-Arch", "provider": "managed", "model": "mock-arch"}
        raise AssertionError(f"Unexpected invoke_json call: role={role}, output_type={output_type}")


def _sample_ba_envelope_with_blocking_q_and_obj():
    from core.contracts import (
        BAResponseEnvelope,
        MermaidDiagram,
        ObjectionOption,
        ObjectionProposal,
        OpenQuestion,
        RequirementArtifact,
        RequirementItem,
    )

    return BAResponseEnvelope(
        summary="Hoàn tất Requirement v1 kèm câu hỏi chặn và phản biện.",
        requirement=RequirementArtifact(
            product_type="local_web_app",
            problem_statement="Ứng dụng Pomodoro theo dõi thói quen offline",
            in_scope=["Timer Pomodoro", "Theo dõi thói quen"],
            out_of_scope=["Cloud sync"],
            requirements=[
                RequirementItem(
                    id="FR-01",
                    priority="P0",
                    title="Bộ đếm Pomodoro",
                    acceptance_criteria=["AC-01: Bắt đầu, tạm dừng, reset phiên 25 phút chính xác"],
                    evidence_refs=["EV-01"],
                )
            ],
            open_questions=[
                OpenQuestion(
                    id="Q-01",
                    question="Hết phiên tập trung có tự động chuyển sang nghỉ ngắn không?",
                    blocking=True,
                    suggested_default="Tự động chuyển sang nghỉ ngắn 5 phút và phát thông báo nhẹ.",
                )
            ],
            diagrams=[
                MermaidDiagram(
                    id="flow-1",
                    title="User Flow",
                    kind="flowchart",
                    source='flowchart TD\n  A["Bắt đầu"] --> B["Tập trung 25p"] --> C["Nghỉ 5p"]',
                )
            ],
        ),
        objection=ObjectionProposal(
            target_ref="FR-01",
            severity="blocking",
            reason="Cần chốt chính sách lưu lịch sử khi đóng app giữa chừng.",
            options=[
                ObjectionOption(id="A", title="Bỏ phiên dở", summary="Không cộng phút chưa hoàn tất"),
                ObjectionOption(
                    id="B",
                    title="Lưu phút thực tế",
                    summary="Cộng số phút đã tập trung hợp lệ >= 1 phút",
                    recommended=True,
                ),
            ],
        ),
    )


def test_autonomous_gate1_auto_accepts_blocking_questions_and_objection(tmp_path: Path):
    import asyncio
    from core.db import CoreStore, build_engine
    from core.engine import OrchestrationEngine
    from core.workspace_git import ProjectWorkspaceManager

    store = CoreStore(build_engine(tmp_path / "auto_g1.db"))
    engine = OrchestrationEngine(
        store,
        _AutoModeFakeRunner(ba_envelope=_sample_ba_envelope_with_blocking_q_and_obj()),
        workspace_mgr=ProjectWorkspaceManager(tmp_path / "ws"),
    )
    proj = store.create_project(
        name="AutoApp",
        product_type="local_web_app",
        workspace_path="./workspaces/auto-app",
        verify_command="",
        description="App Pomodoro và thói quen offline",
        oversight_mode="autonomous",
    )
    store.enqueue_job(
        proj["id"],
        task_id="BA-REQ-01",
        role="BA",
        title="Lập đặc tả Requirement v1",
        payload={"kind": "generate_requirement", "scope_brief": proj["description"]},
    )
    claimed = store.claim_next_job(dispatcher_id="test")
    assert claimed is not None

    asyncio.run(engine._run_ba_job(claimed))

    req = store.get_latest_artifact(proj["id"], "requirement")
    assert req is not None and req["status"] == "approved"

    updated_proj = store.get_project(proj["id"])
    assert updated_proj["stage"] >= 2

    evidences = store.list_evidence(proj["id"])
    assert any("Autonomous" in e["title"] and "Q-01" in e["content"] for e in evidences)

    objs = store.list_objections(proj["id"])
    assert len(objs) == 1
    assert objs[0]["status"] == "resolved"
    assert objs[0]["resolution_json"]["option_id"] == "B"
    assert objs[0]["resolution_json"]["decided_by"] == "Autonomous"

    jobs = store.list_jobs(proj["id"])
    assert any(j["role"] == "Architect" and j["status"] == "pending" for j in jobs)


def test_steer_and_semi_auto_still_pause_on_blocking_questions(tmp_path: Path):
    import asyncio
    from core.db import CoreStore, build_engine
    from core.engine import OrchestrationEngine
    from core.workspace_git import ProjectWorkspaceManager

    for mode in ("steer", "semi_auto"):
        store = CoreStore(build_engine(tmp_path / f"pause_{mode}.db"))
        engine = OrchestrationEngine(
            store,
            _AutoModeFakeRunner(ba_envelope=_sample_ba_envelope_with_blocking_q_and_obj()),
            workspace_mgr=ProjectWorkspaceManager(tmp_path / f"ws_{mode}"),
        )
        proj = store.create_project(
            name=f"App-{mode}",
            product_type="local_web_app",
            workspace_path=f"./workspaces/app-{mode}",
            verify_command="",
            description="App Pomodoro và thói quen offline",
            oversight_mode=mode,
        )
        store.enqueue_job(
            proj["id"],
            task_id="BA-REQ-01",
            role="BA",
            title="Lập đặc tả Requirement v1",
            payload={"kind": "generate_requirement", "scope_brief": proj["description"]},
        )
        claimed = store.claim_next_job(dispatcher_id="test")
        assert claimed is not None

        asyncio.run(engine._run_ba_job(claimed))

        req = store.get_latest_artifact(proj["id"], "requirement")
        assert req is not None and req["status"] == "in_review"
        objs = store.list_objections(proj["id"])
        assert len(objs) == 1 and objs[0]["status"] != "resolved"
        jobs = store.list_jobs(proj["id"])
        assert not any(j["role"] == "Architect" for j in jobs)


def test_autonomous_gate2_auto_resolves_architect_objection(tmp_path: Path):
    import asyncio
    from core.contracts import (
        ADRArtifact,
        ApiEndpointItem,
        ArchitectResponseEnvelope,
        ArchitectureDecisionItem,
        DataEntityItem,
        InterfaceContractArtifact,
        MermaidDiagram,
        ObjectionOption,
        ObjectionProposal,
        RequirementArtifact,
        RequirementItem,
        TaskContractItem,
        TaskPlanArtifact,
    )
    from core.db import CoreStore, build_engine
    from core.engine import OrchestrationEngine
    from core.workspace_git import ProjectWorkspaceManager

    store = CoreStore(build_engine(tmp_path / "auto_g2.db"))
    proj = store.create_project(
        name="AutoArch",
        product_type="local_web_app",
        workspace_path="./workspaces/auto-arch",
        verify_command="python3 -m pytest -q",
        description="App FastAPI quản lý tác vụ offline",
        oversight_mode="autonomous",
        policy_json={"runtime_stack": "python-fastapi", "cross_ai_tech_review": "off"},
    )
    req_data = RequirementArtifact(
        product_type="local_web_app",
        problem_statement="Quản lý tác vụ cá nhân offline",
        requirements=[
            RequirementItem(
                id="FR-01",
                priority="P0",
                title="Quản lý tác vụ",
                acceptance_criteria=["AC-01: Tạo và liệt kê tác vụ thành công"],
                evidence_refs=["EV-01"],
            )
        ],
    ).model_dump(mode="json")
    store.save_artifact(
        proj["id"],
        kind="requirement",
        title="Requirement",
        stage_label="Giai đoạn 1",
        owner_role="BA",
        status="approved",
        data=req_data,
        diagrams=[],
        validation={"valid": True, "fr_count": 1, "ac_count": 1, "diagram_count": 0},
        created_by="BA",
    )
    arch_env = ArchitectResponseEnvelope(
        summary="Hoàn tất thiết kế ADR, Contract và Task Plan.",
        adr=ADRArtifact(
            stack_summary="Python FastAPI + SQLite + HTML/CSS/JS thuần",
            architecture_style="Modular Layered",
            folder_structure=["app/main.py", "app/db.py", "tests/test_api.py"],
            decisions=[
                ArchitectureDecisionItem(
                    id="ADR-01",
                    title="Dùng SQLite WAL",
                    decision="Lưu dữ liệu vào SQLite WAL",
                    rationale="Nhẹ, chạy hoàn toàn offline",
                )
            ],
            diagrams=[
                MermaidDiagram(
                    id="arch-1",
                    title="Kiến trúc tổng thể",
                    kind="flowchart",
                    source='flowchart LR\n  UI["Web UI"] --> API["FastAPI"] --> DB["SQLite"]',
                )
            ],
        ),
        interface_contract=InterfaceContractArtifact(
            endpoints=[
                ApiEndpointItem(
                    method="GET",
                    path="/health",
                    purpose="Kiểm tra sức khỏe dịch vụ",
                    requirement_ids=["FR-01"],
                )
            ],
            data_entities=[
                DataEntityItem(name="tasks", purpose="Lưu danh sách tác vụ", fields=["id", "title"])
            ],
        ),
        task_plan=TaskPlanArtifact(
            tasks=[
                TaskContractItem(
                    id="T-01",
                    title="Dựng backend FastAPI & API health",
                    objective="Tạo app/main.py, app/db.py và tests/test_api.py",
                    allowed_files=["app/*", "tests/test_api.py", "requirements.txt"],
                    verify_commands=["python3 -m compileall -q app && python3 -m pytest -q tests/test_api.py"],
                    requirement_ids=["FR-01"],
                    acceptance_ids=["AC-01"],
                )
            ],
            diagrams=[
                MermaidDiagram(
                    id="dag-1",
                    title="Wave DAG",
                    kind="flowchart",
                    source='flowchart LR\n  T01["T-01: Backend"]',
                )
            ],
        ),
        objection=ObjectionProposal(
            target_ref="FR-01",
            severity="blocking",
            reason="Cần chốt cơ chế lưu trữ mặc định cho bản offline.",
            options=[
                ObjectionOption(id="A", title="In-memory", summary="Nhanh nhưng mất khi restart"),
                ObjectionOption(
                    id="B",
                    title="SQLite file",
                    summary="Bền vững qua các lần khởi động lại",
                    recommended=True,
                ),
            ],
        ),
    )
    engine = OrchestrationEngine(
        store,
        _AutoModeFakeRunner(arch_envelope=arch_env),
        workspace_mgr=ProjectWorkspaceManager(tmp_path / "ws_arch"),
    )
    store.enqueue_job(
        proj["id"],
        task_id="ARCH-01",
        role="Architect",
        title="Thiết kế ADR + Interface Contract + Task DAG v1",
        payload={"kind": "design_architecture", "focus_points": []},
    )
    claimed = store.claim_next_job(dispatcher_id="test")
    assert claimed is not None

    asyncio.run(engine._run_architect_job(claimed))

    objs = store.list_objections(proj["id"])
    assert len(objs) == 1
    assert objs[0]["status"] == "resolved"
    assert objs[0]["resolution_json"]["option_id"] == "B"
    assert objs[0]["resolution_json"]["decided_by"] == "Autonomous"

    for k in ("adr", "api_contract", "task_contract"):
        art = store.get_latest_artifact(proj["id"], k)
        assert art is not None and art["status"] == "approved"

    assert store.get_project(proj["id"])["stage"] == 3
    jobs = store.list_jobs(proj["id"])
    assert any(j["role"] == "Coding" and j["status"] == "pending" for j in jobs)


def test_flutter_surgical_error_slicer_preserves_assertion_and_dart_stack(tmp_path: Path):
    from core.harness_gates import clean_raw_verify_logs_tail, slice_sandbox_error

    stats_test = tmp_path / "test/features/stats/stats_screen_test.dart"
    stats_test.parent.mkdir(parents=True)
    stats_test.write_text(
        "\n".join(f"// line {i}" for i in range(1, 55)),
        encoding="utf-8",
    )
    stats_src = tmp_path / "lib/features/stats/stats_screen.dart"
    stats_src.parent.mkdir(parents=True)
    stats_src.write_text(
        "\n".join(f"// src line {i}" for i in range(1, 30)),
        encoding="utf-8",
    )

    progress_spam = "\n".join(
        f"00:0{i % 9} +{i} -1: /workspaces/p/.worktrees/T-04/test/features/habits/habits_screen_test.dart: test {i}"
        for i in range(1, 20)
    )
    raw_logs = (
        progress_spam
        + "\n"
        + "══╡ EXCEPTION CAUGHT BY FLUTTER TEST FRAMEWORK ╞════════════════════\n"
        + "The following TestFailure was thrown running a test:\n"
        + "Expected: contains 'toggleHabitToday:sample-2'\n"
        + "  Actual: []\n"
        + "   Which: does not contain 'toggleHabitToday:sample-2'\n"
        + "A RenderFlex overflowed by 24 pixels on the right.\n"
        + "test/features/stats/stats_screen_test.dart 42:7  main.<fn>\n"
        + "package:app_template/features/stats/stats_screen.dart 12:5  StatsScreen.build\n"
    )

    sliced = slice_sandbox_error(raw_logs, tmp_path)
    joined = "\n".join(sliced["root_errors"])
    assert "Expected: contains 'toggleHabitToday:sample-2'" in joined
    assert "Actual: []" in joined
    assert "A RenderFlex overflowed by 24 pixels" in joined
    assert not any("habits_screen_test.dart: test 1" in e for e in sliced["root_errors"])

    snippet_files = {sn["file"] for sn in sliced["code_snippets"]}
    assert "test/features/stats/stats_screen_test.dart" in snippet_files
    assert "lib/features/stats/stats_screen.dart" in snippet_files

    cleaned_tail = clean_raw_verify_logs_tail(raw_logs, max_chars=2000)
    assert "habits_screen_test.dart: test 1" not in cleaned_tail
    assert "Expected: contains 'toggleHabitToday:sample-2'" in cleaned_tail


def test_normalize_flutter_verify_commands_adds_expanded_reporter():
    from core.engine.stage_coding import CodingStageMixin

    norm = CodingStageMixin._normalize_flutter_verify_commands(
        [
            "flutter test --no-pub",
            "flutter pub get && flutter analyze && flutter test test/features/habits",
            "flutter test --reporter compact --no-pub",
            "flutter test -r json --no-pub",
        ]
    )
    assert norm[0] == "flutter test --reporter expanded --no-pub"
    assert norm[1] == "flutter pub get && flutter analyze && flutter test --reporter expanded test/features/habits"
    assert norm[2] == "flutter test --reporter compact --no-pub"
    assert norm[3] == "flutter test -r json --no-pub"


def test_retry_job_blocks_duplicate_active_task_and_enqueue_supersedes_stale(tmp_path: Path):
    from core.db import CoreStore, build_engine

    store = CoreStore(build_engine(tmp_path / "dup_retry.db"))
    proj = store.create_project(
        name="DupRetry",
        product_type="mobile_app",
        workspace_path="./workspaces/dup-retry",
        verify_command="",
        description="Test duplicate retry guard",
    )
    old_job = store.enqueue_job(
        proj["id"],
        task_id="CODE-T-04",
        role="Coding",
        title="Thi công T-04 cũ",
        payload={"kind": "code_task", "task_id": "T-04", "seat": "dev_1"},
    )
    claimed_old = store.claim_next_job(dispatcher_id="test")
    assert claimed_old is not None
    store.fail_job(old_job["id"], error="blocked error", block=True, lease_token=claimed_old["lease_token"])

    new_job = store.enqueue_job(
        proj["id"],
        task_id="CODE-T-04",
        role="Coding",
        title="Thi công T-04 mới",
        payload={"kind": "code_task", "task_id": "T-04", "seat": "dev_2"},
    )
    # Trying to retry old_job while new_job is pending MUST be rejected atomically!
    assert store.retry_job(proj["id"], old_job["id"]) is None

    # Superseding old_job marks it `superseded` and leaves new_job untouched
    count = store.supersede_failed_jobs_for_task(proj["id"], "CODE-T-04", new_job_id=new_job["id"])
    assert count == 1
    jobs = {j["id"]: j for j in store.list_jobs(proj["id"])}
    assert jobs[old_job["id"]]["status"] == "superseded"
    assert jobs[new_job["id"]]["status"] == "pending"

    # Also verify retrying a blocked job is refused if another job for the same task_id is completed
    third_old = store.enqueue_job(
        proj["id"],
        task_id="CODE-T-05",
        role="Coding",
        title="Thi công T-05 cũ",
        payload={"kind": "code_task", "task_id": "T-05", "seat": "dev_1"},
    )
    c3 = store.claim_next_job(dispatcher_id="test")
    store.fail_job(third_old["id"], error="err", block=True, lease_token=c3["lease_token"])
    # Complete new_job first to drain queue, then enqueue & complete CODE-T-05
    c_new = store.claim_next_job(dispatcher_id="test")
    store.complete_job(new_job["id"], worker_name="w", model_used="m", result={}, metrics={}, lease_token=c_new["lease_token"])
    t5_done = store.enqueue_job(
        proj["id"],
        task_id="CODE-T-05",
        role="Coding",
        title="Thi công T-05 mới",
        payload={"kind": "code_task", "task_id": "T-05", "seat": "dev_2"},
    )
    c5 = store.claim_next_job(dispatcher_id="test")
    store.complete_job(t5_done["id"], worker_name="w", model_used="m", result={}, metrics={}, lease_token=c5["lease_token"])
    assert store.retry_job(proj["id"], third_old["id"]) is None
