"""Tests for Screen-Only Functional & Non-Functional QA (Code QA merged into Coding)."""
from __future__ import annotations

import asyncio

from core.coding_squad import can_reuse_coding_verify_for_qa
from core.contracts import FRCheckItem, QAResponseEnvelope
from core.db import CoreStore, build_engine
from core.engine import OrchestrationEngine
from core.llm_runner import RoleLLMRunner
from core.workspace_git import ProjectWorkspaceManager


def test_coding_verify_reuse_works_across_all_stacks():
    src = {
        "latest_verify_head_sha": "abc1234",
        "latest_verify_reusable": True,
        "latest_verify": {"ok": True, "exit_code": 0, "logs": "5 passed"},
        "latest_native_only": False,
    }
    # Python/Node now reuses Coding's verified HEAD SHA too (Code QA lives in Coding)
    ok_py, reason_py = can_reuse_coding_verify_for_qa(src, "abc1234", is_flutter=False, repo_has_web_build=False)
    assert ok_py is True and reason_py == "coding_verify_sha_match"

    # Flutter still requires build/web unless native-only
    ok_fl_miss, reason_fl_miss = can_reuse_coding_verify_for_qa(src, "abc1234", is_flutter=True, repo_has_web_build=False)
    assert ok_fl_miss is False and reason_fl_miss == "missing_web_build_artifact"
    ok_fl, _ = can_reuse_coding_verify_for_qa(src, "abc1234", is_flutter=True, repo_has_web_build=True)
    assert ok_fl is True


def test_screen_only_qa_skips_code_adversarial_and_inspects_retest_screenshots(tmp_path):
    store = CoreStore(build_engine(tmp_path / "screen_qa.db"))
    ws = ProjectWorkspaceManager(tmp_path / "ws_screen_qa")
    proj = store.create_project(
        name="ScreenQAApp",
        product_type="web_app",
        workspace_path="",
        verify_command="",
        description="App kiểm thử màn hình",
        policy_json={"allow_browser_qa": "allow"},
    )
    pid = proj["id"]
    store.save_artifact(
        pid,
        kind="requirement",
        stage_label="Giai đoạn 1",
        owner_role="BA",
        title="Req",
        data={"problem_statement": "Test screen QA", "requirements": [{"id": "FR-01", "title": "Lobby"}]},
        status="approved",
    )
    ws.commit_direct(
        pid,
        [
            {"path": "app/main.py", "content": "from fastapi import FastAPI\napp = FastAPI()\n@app.get('/')\ndef hi(): return 'ok'\n"},
            {"path": "tests/test_ok.py", "content": "def test_ok(): assert True\n"},
        ],
        "seed",
    )
    head_sha = ws.get_head_sha(ws.project_dir(pid))
    store.save_artifact(
        pid,
        kind="source_code",
        stage_label="Giai đoạn 3",
        owner_role="Coding",
        title="Code",
        data={
            "latest_verify_head_sha": head_sha,
            "latest_verify_reusable": True,
            "latest_verify": {"ok": True, "exit_code": 0, "logs": "1 passed"},
        },
        status="approved",
    )

    seen_calls: list[tuple[str, int]] = []

    class ScreenQARunner(RoleLLMRunner):
        def __init__(self):
            pass

        async def invoke_json(self, *, role, system_prompt, user_prompt, output_type, timeout_seconds=180, image_paths=None, image_rels=None):
            seen_calls.append((output_type.__name__, len(image_paths or [])))
            return (
                QAResponseEnvelope(
                    summary="Đã kiểm thử thực tế trên màn hình: đủ nút chức năng & bố cục đẹp 9/10.",
                    passed=True,
                    visual_ux_score=9,
                    visual_ux_notes="Bố cục cân đối, rõ nét, phản hồi mượt.",
                    fr_checks=[FRCheckItem(fr_id="FR-01", status="pass", evidence="Lobby hiển thị rõ trên 01_home.png")],
                    bugs=[],
                ),
                {"connection_name": "QA-Screen", "provider": "managed", "model": "m-qa", "usage": {"total_tokens": 300}},
            )

    class ScreenSandbox:
        enabled = True
        verify_calls: list[list[str]] = []

        def run_verify(self, *, project_id, workdir_rel, commands, timeout_seconds=90, image=None):
            self.verify_calls.append(commands)
            return {"ok": True, "exit_code": 0, "logs": "1 passed", "duration_s": 0.1, "mode": "fake"}

        def run_browser_qa(self, *, project_id, workdir_rel, start_command="", routes_to_audit=None, browser_checks=None, mobile_viewport=False, timeout_seconds=120):
            ev_dir = ws.project_dir(project_id) / ".qa_evidence"
            ev_dir.mkdir(parents=True, exist_ok=True)
            (ev_dir / "01_lobby.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
            return {
                "ok": True,
                "skipped": False,
                "pages_checked": 1,
                "issues": [],
                "pages": [{"route": "/", "status": 200}],
                "interactions": {"flows_run": 2, "flows_passed": 2},
                "screenshots": [{"filename": "01_lobby.png", "route": "/", "status": "200"}],
                "console_errors": [],
                "failed_requests": [],
            }

        def stop_preview(self, project_id):
            return {"running": False}

    sb = ScreenSandbox()
    # Even on retest=True, when new screenshots are captured on screen, QA AI inspects them (functional + non-functional)!
    store.enqueue_job(pid, task_id="QA-RETEST-SCREEN", role="QA", title="QA Screen Retest", payload={"kind": "qa_verify", "retest": True})
    job = store.claim_next_job()
    eng = OrchestrationEngine(store, ScreenQARunner(), workspace_mgr=ws, sandbox=sb)
    asyncio.run(eng._run_qa_job(job))

    # 1. Zero duplicate code verify calls (reused Coding's verified HEAD!)
    assert sb.verify_calls == []
    # 2. Zero AdversarialQAPlanEnvelope calls (code QA merged into Coding); 1 QAResponseEnvelope call WITH 1 screenshot!
    assert seen_calls == [("QAResponseEnvelope", 1)]
    test_art = store.get_latest_artifact(pid, "test_result")
    assert test_art is not None
    assert test_art["data_json"]["passed"] is True
    assert test_art["data_json"]["visual_ux_score"] == 9
    assert "Màn hình" in test_art["title"]
