"""Regression tests for Ratchet OS: 0-token Gates #11-#17, Lessons Ledger, Spec-Kit auto-injection & Play AAB CI cache."""
from __future__ import annotations

from pathlib import Path

from core.harness_gates import run_static_micro_gates
from core.lessons_ledger import (
    CANONICAL_STUDIO_LESSONS,
    get_ledger_stats,
    load_lessons,
    record_lesson,
    render_lessons_block,
    select_lessons_for_context,
)
from core.play_release import build_play_aab_workflow_yaml, run_play_preflight
from core.spec_kit import render_constitution


def test_gate11_blocks_in_memory_cloud_archive_decode(tmp_path: Path):
    bad = tmp_path / "lib/services/cloud_model_cache_io.dart"
    bad.parent.mkdir(parents=True, exist_ok=True)
    bad.write_text(
        "import 'package:archive/archive.dart';\n"
        "void extract(List<int> b) { final tar = BZip2Decoder().decodeBytes(b); }\n",
        encoding="utf-8",
    )
    res = run_static_micro_gates(tmp_path, changed_files=["lib/services/cloud_model_cache_io.dart"], supports_flutter=True)
    assert not res["ok"]
    assert any("GATE-11" in v for v in res["violations"])

    # Streaming implementation passes cleanly
    bad.write_text(
        "import 'package:archive/archive_io.dart';\n"
        "void extract(String src, String dst) {\n"
        "  final inp = InputFileStream(src); final out = OutputFileStream(dst);\n"
        "  BZip2Decoder().decodeBuffer(inp, output: out);\n"
        "}\n",
        encoding="utf-8",
    )
    res_ok = run_static_micro_gates(tmp_path, changed_files=["lib/services/cloud_model_cache_io.dart"], supports_flutter=True)
    assert res_ok["ok"]


def test_gate12_and_gate13_admob_banner_and_rewarded_timeout(tmp_path: Path):
    ban = tmp_path / "lib/ads/banner_slot.dart"
    ban.parent.mkdir(parents=True, exist_ok=True)
    ban.write_text(
        "Future<void> load() async { final s = await AdSize.getLargeAnchoredAdaptiveBannerAdSize(360); }\n",
        encoding="utf-8",
    )
    rew = tmp_path / "lib/ads/admob_mobile_service.dart"
    rew.write_text(
        "Future<bool> showRewarded() async { return completer.future.timeout(const Duration(seconds: 60)); }\n",
        encoding="utf-8",
    )
    res = run_static_micro_gates(
        tmp_path,
        changed_files=["lib/ads/banner_slot.dart", "lib/ads/admob_mobile_service.dart"],
        supports_flutter=True,
    )
    assert not res["ok"]
    assert any("GATE-12" in v for v in res["violations"])
    assert any("GATE-13" in v for v in res["violations"])

    # Fixed versions pass
    ban.write_text(
        "Future<void> load() async { final s = await AdSize.getCurrentOrientationAnchoredAdaptiveBannerAdSize(360); }\n",
        encoding="utf-8",
    )
    rew.write_text(
        "Future<bool> showRewarded() async { return completer.future.timeout(const Duration(seconds: 180)); }\n",
        encoding="utf-8",
    )
    res_ok = run_static_micro_gates(
        tmp_path,
        changed_files=["lib/ads/banner_slot.dart", "lib/ads/admob_mobile_service.dart"],
        supports_flutter=True,
    )
    assert res_ok["ok"]


def test_gate14_gate15_gate16_gate17_boot_onnx_soundpool_parallax(tmp_path: Path):
    boot = tmp_path / "lib/screens/cloud_boot_loading_screen.dart"
    boot.parent.mkdir(parents=True, exist_ok=True)
    boot.write_text("void go() { unawaited(recognizer.warmUp()); widget.onReady(); }\n", encoding="utf-8")

    worker = tmp_path / "lib/services/speech_decode_worker_io.dart"
    worker.parent.mkdir(parents=True, exist_ok=True)
    worker.write_text(
        "import 'package:sherpa_onnx/sherpa_onnx.dart';\n"
        "void dec(dynamic r, dynamic s, dynamic pcm) { s.acceptWaveform(samples: pcm, sampleRate: 16000); r.decode(s); }\n",
        encoding="utf-8",
    )

    audio = tmp_path / "android/app/NativeAudioEngine.kt"
    audio.parent.mkdir(parents=True, exist_ok=True)
    audio.write_text(
        "class NativeAudioEngine { fun playSfx() { val t = AudioTrack.Builder().build() } }\n",
        encoding="utf-8",
    )

    painter = tmp_path / "lib/widgets/dino_scene_painter.dart"
    painter.parent.mkdir(parents=True, exist_ok=True)
    painter.write_text(
        "void draw(double runPhase) { final shift = (runPhase / (2 * pi)) * 46; }\n",
        encoding="utf-8",
    )

    res = run_static_micro_gates(
        tmp_path,
        changed_files=[
            "lib/screens/cloud_boot_loading_screen.dart",
            "lib/services/speech_decode_worker_io.dart",
            "android/app/NativeAudioEngine.kt",
            "lib/widgets/dino_scene_painter.dart",
        ],
        supports_flutter=True,
    )
    assert not res["ok"]
    assert any("GATE-14" in v for v in res["violations"])
    assert any("GATE-15" in v for v in res["violations"])
    assert any("GATE-17" in v for v in res["violations"])
    assert any("GATE-16" in w for w in res["warnings"])


def test_lessons_ledger_ratchet_persistence_and_spec_kit_injection(tmp_path: Path):
    base = load_lessons(tmp_path)
    assert len(base) == len(CANONICAL_STUDIO_LESSONS) >= 12
    stats = get_ledger_stats(tmp_path)
    assert stats["gate_enforced_count"] >= 6
    assert stats["ratchet_coverage_pct"] >= 50.0

    # Record a new lesson twice -> automatically flags escalation for 0-token gate!
    first = record_lesson(
        tmp_path,
        title="Custom Shader Memory Leak",
        rule="Always dispose FragmentShader instances in widget dispose().",
        tags=["flutter", "game"],
        source_project="TestApp",
    )
    assert first["id"].startswith("L-")
    assert first["occurrences"] == 1
    assert not first["needs_gate_escalation"]

    second = record_lesson(
        tmp_path,
        title="Custom Shader Memory Leak",
        rule="Always dispose FragmentShader instances in widget dispose().",
        tags=["flutter", "game"],
    )
    assert second["id"] == first["id"]
    assert second["occurrences"] == 2
    assert second["needs_gate_escalation"] is True

    # Context-filtered selection + Spec-Kit constitution auto-injection
    picked = select_lessons_for_context(stack_id="flutter-mobile", hint_text="khủng long voice sherpa", data_dir=tmp_path)
    assert len(picked) <= 6
    assert any(x["id"] == "L-005" for x in picked)

    block = render_lessons_block(stack_id="flutter-mobile", hint_text="khủng long voice", data_dir=tmp_path)
    assert "Ratchet OS" in block

    const_md = render_constitution("flutter-mobile", hint_text="game khủng long giọng nói", lessons_data_dir=tmp_path)
    assert "Institutional Battle-Scar Lessons (Ratchet OS)" in const_md


def test_play_release_aab_workflow_cache_and_dirty_label_check(tmp_path: Path):
    yml = build_play_aab_workflow_yaml(artifact_basename="khunglong", version_name="2.3.3", version_code=8)
    assert "/usr/local/lib/android/sdk/ndk/28.*" in yml
    assert "Cache Flutter Pub packages" in yml

    # Verify dirty production label warning
    manifest = tmp_path / "android/app/src/main/AndroidManifest.xml"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text('<manifest><application android:label="My Game v3"></application></manifest>', encoding="utf-8")
    (tmp_path / "pubspec.yaml").write_text("name: demo\nversion: 1.0.0+1\n", encoding="utf-8")
    res = run_play_preflight(tmp_path, production_mode=True)
    lbl_check = next(c for c in res["checks"] if c["id"] == "clean_prod_label")
    assert lbl_check["status"] == "warn"


def test_live_progress_endpoint_reports_steps_and_apk_status(tmp_path: Path):
    from fastapi import APIRouter, FastAPI
    from fastapi.testclient import TestClient

    from routers.delivery_routes import register_delivery_routes

    class _FakeWsMgr:
        def __init__(self, root: Path):
            self.root = root

        def _safe_id(self, pid: str) -> str:
            return pid

        def get_apk_info(self, pid: str):
            return {
                "available": True,
                "filename": "app-release.apk",
                "size_bytes": 48 * 1024 * 1024,
                "path": str(self.root / pid / "app-release.apk"),
            }

    class _FakeStore:
        def list_jobs(self, pid: str):
            return [
                {
                    "id": "job-1",
                    "task_id": "TASK-07",
                    "role": "Coding",
                    "title": "Fix parallax stutter",
                    "status": "running",
                    "worker_name": "Andre",
                    "started_at": "2026-12-21T14:00:00+00:00",
                },
                {
                    "id": "job-0",
                    "task_id": "CI-APK-05",
                    "role": "Deploy",
                    "title": "Build APK",
                    "status": "completed",
                    "finished_at": "2026-12-21T13:50:00+00:00",
                },
            ]

        def list_events(self, pid: str, limit: int = 80):
            return [
                {
                    "seq": 10,
                    "event_type": "job.micro_gate",
                    "summary": "TASK-07 passed 17 micro_gate checks",
                    "payload_json": {"job_id": "job-1"},
                    "created_at": "2026-12-21T14:01:00+00:00",
                }
            ]

    class _FakeEngine:
        workspace_mgr = _FakeWsMgr(tmp_path)
        sandbox = None
        github_ci_store = None

    app = FastAPI()
    router = APIRouter(prefix="/api")
    proj = {"id": "p1", "name": "DemoFlutter", "policy_json": {"runtime_stack": "flutter-mobile"}}
    register_delivery_routes(router, _FakeStore(), _FakeEngine(), lambda pid: proj)
    app.include_router(router)

    client = TestClient(app)
    resp = client.get("/api/projects/p1/live-progress")
    assert resp.status_code == 200
    body = resp.json()
    assert body["is_flutter"] is True
    assert body["has_apk"] is True
    assert body["apk_size_mb"] == 48.0
    assert body["apk_download_url"] == "/api/projects/p1/artifacts/apk/download"
    assert len(body["active_jobs"]) == 1
    active = body["active_jobs"][0]
    assert active["task_id"] == "TASK-07"
    assert active["current_step"] == "17 Gate 0-token"
    assert len(active["steps"]) == 5
    assert body["last_completed"]["task_id"] == "CI-APK-05"


def test_seed_demo_project_is_idempotent_and_populates_5_stages(tmp_path: Path, monkeypatch):
    from fastapi import APIRouter, FastAPI
    from fastapi.testclient import TestClient

    from core.db import CoreStore, build_engine
    from routers.delivery_routes import register_delivery_routes

    monkeypatch.delenv("DATABASE_URL", raising=False)
    store = CoreStore(build_engine(tmp_path / "demo_test.db"))

    class _DummyEngine:
        workspace_mgr = type("W", (), {"root": tmp_path})()
        sandbox = None
        github_ci_store = None

    app = FastAPI()
    router = APIRouter(prefix="/api")
    register_delivery_routes(router, store, _DummyEngine(), lambda pid: store.get_project(pid))
    app.include_router(router)

    client = TestClient(app)
    r1 = client.post("/api/projects/seed-demo")
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["created"] is True
    pid = d1["project"]["id"]
    assert d1["project"]["stage"] == 5
    arts = store.list_latest_artifacts(pid)
    assert len(arts) == 7
    diag_count = 0
    for art in arts:
        for d in art.get("diagrams_json") or []:
            assert d.get("kind") == "flowchart"
            assert str(d.get("source") or "").startswith("flowchart ")
            diag_count += 1
    assert diag_count == 3
    assert len(store.list_jobs(pid)) == 7

    # Calling a second time is idempotent (reuses existing demo project)
    r2 = client.post("/api/projects/seed-demo")
    assert r2.status_code == 200
    d2 = r2.json()
    assert d2["created"] is False
    assert d2["project"]["id"] == pid
