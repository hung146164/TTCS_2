"""Unit & integration tests for Multi-Dev Parallel Coding Squad, Module Ownership, Owner-Routed Bugfix & Fast Verify."""
from __future__ import annotations

import pathlib
from typing import Any

from core.coding_squad import (
    can_reuse_coding_verify_for_qa,
    discover_coding_dev_seats,
    is_dart_fix_worth_running,
    is_native_only_diff,
    route_bugs_to_owners,
    select_parallel_ready_tasks,
    update_module_ownership,
)
from core.contracts import PRDefenseResponseEnvelope, PRLeadRulingEnvelope
from core.db import CoreStore, build_engine
from core.engine.dispatcher import OrchestrationEngine
from core.llm_runner import RoleLLMRunner


def _make_runner(mapping: dict[str, dict[str, Any]]) -> RoleLLMRunner:
    return RoleLLMRunner(lambda role_key: mapping.get(role_key))


def test_discover_coding_dev_seats_three_distinct_workers() -> None:
    runner = _make_runner(
        {
            "Coding": {"id": "c1", "worker_id": "w1", "name": "Worker 1"},
            "Coding:dev_1": {"id": "c1", "worker_id": "w1", "name": "Worker 1"},
            "Coding:dev_2": {"id": "c2", "worker_id": "w2", "name": "Worker 2"},
            "Coding:dev_3": {"id": "c3", "worker_id": "w3", "name": "Worker 3"},
        }
    )
    seats, conns = discover_coding_dev_seats(runner)
    assert seats == ["dev_1", "dev_2", "dev_3"]
    assert conns == {"dev_1": "w1", "dev_2": "w2", "dev_3": "w3"}


def test_discover_coding_dev_seats_deduplicates_fallback_and_same_worker() -> None:
    runner = _make_runner(
        {
            "Coding": {"id": "c1", "worker_id": "w1", "name": "Worker 1"},
            "Coding:dev_1": {"id": "c1", "worker_id": "w1", "name": "Worker 1"},
            # dev_2 accidentally assigned to same worker w1 -> must not pretend parallel!
            "Coding:dev_2": {"id": "c1", "worker_id": "w1", "name": "Worker 1"},
            # dev_3 unassigned -> falls back to Coding -> ignored
        }
    )
    seats, _ = discover_coding_dev_seats(runner)
    assert seats == ["dev_1"]


def test_select_parallel_ready_tasks_diamond_wave_and_domain_affinity() -> None:
    tasks = [
        {"id": "T-01", "wave": 1, "title": "Foundation models", "depends_on": [], "allowed_files": ["pubspec.yaml", "lib/models/*"]},
        {"id": "T-02", "wave": 2, "title": "UI Dino Game Screen", "depends_on": ["T-01"], "allowed_files": ["lib/ui/*", "lib/game/*"]},
        {"id": "T-03", "wave": 2, "title": "Android Kotlin Mic & ONNX", "depends_on": ["T-01"], "allowed_files": ["android/*", "lib/services/android_speech.dart"]},
        {"id": "T-04", "wave": 2, "title": "Core Scorer & Web API", "depends_on": ["T-01"], "allowed_files": ["lib/core/*", "lib/services/web_speech.dart"]},
        {"id": "T-05", "wave": 3, "title": "Main Wiring", "depends_on": ["T-02", "T-03", "T-04"], "allowed_files": ["lib/main.dart"]},
    ]
    seats = ["dev_1", "dev_2", "dev_3"]
    conns = {"dev_1": "w1", "dev_2": "w2", "dev_3": "w3"}

    # Wave 1: only T-01 is ready
    w1 = select_parallel_ready_tasks(tasks, completed_task_ids=set(), active_coding_jobs=[], available_seats=seats, seat_connections=conns)
    assert [t["id"] for t, _ in w1] == ["T-01"]

    # Wave 2: ALL 3 launch in parallel on distinct seats with domain alignment!
    w2 = select_parallel_ready_tasks(tasks, completed_task_ids={"T-01"}, active_coding_jobs=[], available_seats=seats, seat_connections=conns)
    picked = {t["id"]: seat for t, seat in w2}
    assert set(picked.keys()) == {"T-02", "T-03", "T-04"}
    assert len(set(picked.values())) == 3
    assert picked["T-02"] == "dev_1"  # UI/Game
    assert picked["T-03"] == "dev_2"  # Android/ONNX
    assert picked["T-04"] == "dev_3"  # Core/Web


def test_select_parallel_ready_tasks_overlap_guard_blocks_collision() -> None:
    tasks = [
        {"id": "T-02", "wave": 2, "title": "UI", "depends_on": [], "allowed_files": ["lib/ui/*", "lib/shared.dart"]},
        {"id": "T-03", "wave": 2, "title": "Logic", "depends_on": [], "allowed_files": ["lib/core/*", "lib/shared.dart"]},
        {"id": "T-04", "wave": 2, "title": "Android", "depends_on": [], "allowed_files": ["android/*"]},
    ]
    picked = select_parallel_ready_tasks(
        tasks,
        completed_task_ids=set(),
        active_coding_jobs=[],
        available_seats=["dev_1", "dev_2", "dev_3"],
        seat_connections={"dev_1": "w1", "dev_2": "w2", "dev_3": "w3"},
    )
    ids = [t["id"] for t, _ in picked]
    # T-02 and T-03 collide on lib/shared.dart -> T-03 is held back while T-04 still runs in parallel with T-02!
    assert ids == ["T-02", "T-04"]


def test_owner_routed_bugfix_single_parallel_and_cross_module() -> None:
    ownership: dict[str, Any] = {}
    ownership = update_module_ownership(
        ownership,
        task_id="T-02",
        title="Dino UI",
        owner_seat="dev_1",
        worker_id="w1",
        connection_name="Antigravity 1",
        cli_session_id="sess-ui-111",
        changed_files=["lib/ui/dino_screen.dart", "lib/game/dino_painter.dart"],
    )
    ownership = update_module_ownership(
        ownership,
        task_id="T-03",
        title="Android Mic",
        owner_seat="dev_2",
        worker_id="w2",
        connection_name="Antigravity 2",
        cli_session_id="sess-android-222",
        changed_files=["android/app/src/main/kotlin/MainActivity.kt", "lib/services/android_speech.dart"],
    )
    known = [
        "lib/ui/dino_screen.dart",
        "lib/game/dino_painter.dart",
        "android/app/src/main/kotlin/MainActivity.kt",
        "lib/services/android_speech.dart",
    ]

    # 1. Single user hotfix mentioning MainActivity.kt -> straight to dev_2 with hot session!
    r1 = route_bugs_to_owners(
        [{"id": "REQ-01", "title": "Fix mic reset in MainActivity.kt", "repro_steps": "MainActivity.kt session reset"}],
        ownership,
        user_instruction="Sửa reset highestSessionId trong MainActivity.kt",
        known_files=known,
        available_seats=["dev_1", "dev_2", "dev_3"],
    )
    assert len(r1) == 1
    assert r1[0]["seat"] == "dev_2"
    assert r1[0]["owner_cli_session_id"] == "sess-android-222"
    assert r1[0]["owner_task_id"] == "T-03"

    # 2. Multi-module QA ticket (1 UI bug + 1 Android bug) -> splits into 2 PARALLEL owner fixes!
    r2 = route_bugs_to_owners(
        [
            {"id": "BUG-01", "title": "Dino overlap", "affected_files": ["lib/ui/dino_screen.dart"]},
            {"id": "BUG-02", "title": "AudioRecord stops", "affected_files": ["android/app/src/main/kotlin/MainActivity.kt"]},
        ],
        ownership,
        known_files=known,
        available_seats=["dev_1", "dev_2", "dev_3"],
    )
    assert len(r2) == 2
    by_seat = {d["seat"]: d for d in r2}
    assert by_seat["dev_1"]["owner_cli_session_id"] == "sess-ui-111"
    assert by_seat["dev_2"]["owner_cli_session_id"] == "sess-android-222"

    # 3. Cross-module single bug touching BOTH dev_1 and dev_2 files -> escalates cleanly to Coding:lead!
    r3 = route_bugs_to_owners(
        [{"id": "BUG-03", "title": "Mismatch contract", "affected_files": ["lib/ui/dino_screen.dart", "android/app/src/main/kotlin/MainActivity.kt"]}],
        ownership,
        known_files=known,
        available_seats=["dev_1", "dev_2", "dev_3"],
    )
    assert len(r3) == 1
    assert r3[0]["seat"] == "lead"


def test_fast_verify_helpers() -> None:
    # dart fix guard
    assert is_dart_fix_worth_running("info • lib/a.dart:10 • 'withOpacity' is deprecated • deprecated_member_use") is True
    assert is_dart_fix_worth_running("error • lib/a.dart:10 • Undefined name 'Foo' • undefined_identifier") is False
    assert is_dart_fix_worth_running("error • Target of URI doesn't exist: 'package:foo/bar.dart'") is False

    # native-only diff detector
    assert is_native_only_diff(["android/app/src/main/kotlin/MainActivity.kt"]) is True
    assert is_native_only_diff(["android/app/build.gradle.kts", "tool/fetch_models.sh"]) is True
    assert is_native_only_diff(["android/app/src/main/kotlin/MainActivity.kt", "lib/main.dart"]) is False
    assert is_native_only_diff(["pubspec.yaml"]) is False
    assert is_native_only_diff([]) is False

    # QA verify reuse cache
    src_ok = {
        "latest_verify_head_sha": "abcdef1234567890",
        "latest_verify_reusable": True,
        "latest_verify": {"ok": True},
        "latest_native_only": False,
    }
    ok, _ = can_reuse_coding_verify_for_qa(src_ok, "abcdef1234567890", is_flutter=True, repo_has_web_build=True)
    assert ok is True
    # Missing build/web on non-native Flutter change -> must NOT skip!
    ok_missing, _ = can_reuse_coding_verify_for_qa(src_ok, "abcdef1234567890", is_flutter=True, repo_has_web_build=False)
    assert ok_missing is False
    # Native-only Flutter change -> safe to reuse even without rebuilding web!
    ok_native, _ = can_reuse_coding_verify_for_qa({**src_ok, "latest_native_only": True}, "abcdef1234567890", is_flutter=True, repo_has_web_build=False)
    assert ok_native is True
    # main advanced during parallel merge -> MUST run fresh integration verify!
    ok_adv, reason = can_reuse_coding_verify_for_qa({**src_ok, "latest_verify_reusable": False}, "abcdef1234567890", is_flutter=True, repo_has_web_build=True)
    assert ok_adv is False
    assert reason == "main_advanced_needs_integration_verify"


def test_pr_defense_and_lead_ruling_envelopes() -> None:
    d = PRDefenseResponseEnvelope(
        action="defend_with_evidence",
        summary="Giữ AudioRecord sống là có chủ đích để đạt độ trễ <150ms",
        defense_argument="ADR-02 quy định Zero-Restart Ring Buffer",
        evidence_refs=["MainActivity.kt:120", "test_turn2"],
    )
    assert d.action == "defend_with_evidence"
    r = PRLeadRulingEnvelope(ruling="uphold_owner", reason="Phản biện khớp ADR-02 và có test chứng minh.")
    assert r.ruling == "uphold_owner"


def test_engine_parallel_wave_enqueue_and_owner_bugfix_integration(tmp_path: pathlib.Path) -> None:
    store = CoreStore(build_engine(tmp_path / "test_squad.db"))
    runner = _make_runner(
        {
            "Coding": {"id": "c1", "worker_id": "w1", "name": "Dev 1"},
            "Coding:dev_1": {"id": "c1", "worker_id": "w1", "name": "Dev 1"},
            "Coding:dev_2": {"id": "c2", "worker_id": "w2", "name": "Dev 2"},
            "Coding:dev_3": {"id": "c3", "worker_id": "w3", "name": "Dev 3"},
        }
    )
    engine = OrchestrationEngine(store, runner)
    proj = store.create_project(
        name="SquadTest",
        product_type="Mobile App",
        description="Test 3 parallel devs",
        workspace_path=str(tmp_path / "ws"),
        verify_command="pytest -q",
    )
    pid = proj["id"]

    # Seed approved task_contract with 1 completed Wave 1 + 3 disjoint Wave 2 tasks
    store.save_artifact(
        pid,
        kind="task_contract",
        title="Task Plan",
        stage_label="Giai đoạn 2",
        owner_role="Architect",
        status="approved",
        data={
            "tasks": [
                {"id": "T-01", "wave": 1, "title": "Base", "depends_on": [], "allowed_files": ["lib/models/*"]},
                {"id": "T-02", "wave": 2, "title": "UI Screen", "depends_on": ["T-01"], "allowed_files": ["lib/ui/*"]},
                {"id": "T-03", "wave": 2, "title": "Android Audio", "depends_on": ["T-01"], "allowed_files": ["android/*"]},
                {"id": "T-04", "wave": 2, "title": "Core Logic", "depends_on": ["T-01"], "allowed_files": ["lib/core/*"]},
            ]
        },
        diagrams=[],
        validation={"valid": True},
        created_by="Architect",
    )
    store.save_artifact(
        pid,
        kind="source_code",
        title="Source Code",
        stage_label="Giai đoạn 3",
        owner_role="Coding",
        status="in_review",
        data={
            "completed_tasks": [{"task_id": "T-01"}],
            "file_tree": ["lib/ui/home.dart", "android/MainActivity.kt"],
            "module_ownership": {
                "T-02": {
                    "task_id": "T-02",
                    "owner_seat": "dev_1",
                    "worker_id": "w1",
                    "cli_session_id": "s-ui",
                    "owned_files": ["lib/ui/home.dart"],
                },
                "T-03": {
                    "task_id": "T-03",
                    "owner_seat": "dev_2",
                    "worker_id": "w2",
                    "cli_session_id": "s-android",
                    "owned_files": ["android/MainActivity.kt"],
                },
            },
        },
        diagrams=[],
        validation={"valid": True},
        created_by="Coding",
    )

    jobs = engine.enqueue_ready_coding_tasks(pid)
    assert len(jobs) == 3
    seats_assigned = {(j["payload_json"] or {}).get("task_id"): (j["payload_json"] or {}).get("seat") for j in jobs}
    assert seats_assigned == {"T-02": "dev_1", "T-03": "dev_2", "T-04": "dev_3"}

    # Owner-routed parallel bugfix test
    bf_jobs = engine.enqueue_owner_routed_bugfixes(
        pid,
        bugs=[
            {"id": "BUG-1", "title": "Home crash", "affected_files": ["lib/ui/home.dart"]},
            {"id": "BUG-2", "title": "Mic dead", "affected_files": ["android/MainActivity.kt"]},
        ],
    )
    assert len(bf_jobs) == 2
    bf_by_seat = {(j["payload_json"] or {}).get("seat"): j["payload_json"] for j in bf_jobs}
    assert bf_by_seat["dev_1"]["owner_cli_session_id"] == "s-ui"
    assert bf_by_seat["dev_2"]["owner_cli_session_id"] == "s-android"


def test_parallel_architect_auditor_and_focused_v2_recheck(tmp_path: pathlib.Path) -> None:
    import asyncio
    from core.contracts import (
        ADRArtifact,
        ArchitectResponseEnvelope,
        ArchitectureDecisionItem,
        InterfaceContractArtifact,
        PMReviewEnvelope,
        TaskContractItem,
        TaskPlanArtifact,
        TechReviewEnvelope,
        TechReviewFinding,
    )

    store = CoreStore(build_engine(tmp_path / "test_par_arch.db"))
    proj = store.create_project(
        name="ParArch",
        product_type="Mobile App",
        description="Test parallel auditor + PM",
        workspace_path=str(tmp_path / "ws"),
        verify_command="pytest -q",
    )
    pid = proj["id"]
    store.save_artifact(
        pid,
        kind="requirement",
        title="Req",
        stage_label="Stage 1",
        owner_role="BA",
        status="approved",
        data={
            "problem_statement": "Build test app",
            "requirements": [{"id": "FR-01", "title": "Core", "acceptance_criteria": ["AC-01: works"]}],
        },
        diagrams=[],
        validation={"valid": True},
        created_by="BA",
    )

    calls: list[tuple[str, str | None, int]] = []
    auditor_round = 0

    class ParallelReviewRunner(RoleLLMRunner):
        supports_pm_review = True

        def __init__(self) -> None:
            mapping = {
                "Architect": {"id": "c_arch", "worker_id": "w1", "name": "ArchWorker"},
                "Architect:auditor": {"id": "c_aud", "worker_id": "w2", "name": "AuditorWorker"},
                "PM": {"id": "c_pm", "worker_id": "w3", "name": "PMWorker"},
            }
            super().__init__(lambda k: mapping.get(k))

        async def invoke_json(self, *, role, system_prompt, user_prompt, output_type, timeout_seconds=180, seat=None, **kw):
            nonlocal auditor_round
            if output_type is ArchitectResponseEnvelope:
                return (
                    ArchitectResponseEnvelope(
                        summary="ADR ok",
                        adr=ADRArtifact(
                            stack_summary="Python FastAPI",
                            folder_structure=["app/main.py"],
                            decisions=[ArchitectureDecisionItem(id="ADR-01", title="FastAPI", decision="Use FastAPI", rationale="Fast")],
                            diagrams=[],
                        ),
                        interface_contract=InterfaceContractArtifact(),
                        task_plan=TaskPlanArtifact(
                            tasks=[
                                TaskContractItem(
                                    id="T-01",
                                    title="Build app",
                                    objective="Build core",
                                    allowed_files=["app/*"],
                                    verify_commands=["pytest -q"],
                                    requirement_ids=["FR-01"],
                                )
                            ]
                        ),
                    ),
                    {"connection_name": "ArchWorker", "model": "m1", "usage": {"total_tokens": 500}},
                )
            if output_type is TechReviewEnvelope:
                auditor_round += 1
                calls.append((role, seat, auditor_round))
                if auditor_round == 1:
                    return (
                        TechReviewEnvelope(
                            verdict="revise",
                            summary_for_human="Cần sửa blocker độ trễ",
                            findings=[TechReviewFinding(severity="blocker", dimension="latency_physics", title="Latency", detail="Quá chậm", recommendation="Dùng streaming")],
                            revision_instructions="Dùng streaming",
                        ),
                        {"connection_name": "AuditorWorker", "model": "m2", "usage": {"total_tokens": 300}},
                    )
                return (
                    TechReviewEnvelope(verdict="approved", summary_for_human="Blocker đã vá sạch", findings=[]),
                    {"connection_name": "AuditorWorker", "model": "m2", "usage": {"total_tokens": 200}},
                )
            if output_type is PMReviewEnvelope:
                calls.append((role, seat, 0))
                return (
                    PMReviewEnvelope(verdict="approve", summary_for_human="PM duyệt phạm vi FR đủ 100%"),
                    {"connection_name": "PMWorker", "model": "m3", "usage": {"total_tokens": 200}},
                )
            raise AssertionError(f"Unexpected output_type: {output_type}")

    eng = OrchestrationEngine(store, ParallelReviewRunner())
    # Drain the initial PM-INTAKE job created by create_project
    while True:
        pre = store.claim_next_job()
        if not pre:
            break
        store.complete_job(pre["id"], worker_name="skip", model_used="skip", result={})
    store.enqueue_job(pid, task_id="ARCH-01", role="Architect", title="Design", payload={"kind": "design_architecture"})

    # Run ARCH-01 (v1): BOTH Architect:auditor AND PM run -> auditor requests revise, PM approves -> enqueues ARCH-REV
    j1 = asyncio.run(eng.process_one_now())
    assert j1 is not None and j1["task_id"] == "ARCH-01"
    # Run ARCH-REV (v2): Focused re-check -> ONLY Architect:auditor runs again (PM is NOT re-called!)
    j2 = asyncio.run(eng.process_one_now())
    assert j2 is not None and j2["task_id"].startswith("ARCH-REV-")

    auditor_calls = [c for c in calls if c[0] == "Architect" and c[1] == "auditor"]
    pm_calls = [c for c in calls if c[0] == "PM"]
    assert len(auditor_calls) == 2
    assert len(pm_calls) == 1, f"Expected PM called only once (focused v2 re-check skips already-approved PM), got {pm_calls}"

