from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.spec_kit import (
    analyze_cross_artifact_consistency,
    build_standalone_bugfix_brief,
    evaluate_qa_convergence,
    list_bugfix_reports,
    render_constitution,
    resolve_preset,
    sanitize_bug_slug,
    sync_workspace_constitution,
    write_bugfix_verdict,
)


def test_preset_resolution_and_constitution_override(tmp_path: Path) -> None:
    assert resolve_preset("flutter-mobile", "Game Xếp Khối Gốm") == "flutter_game"
    assert resolve_preset("flutter-mobile", "Ứng dụng ghi chú") == "flutter_app"
    assert resolve_preset("node-vite-react", "Dashboard") == "web_app"
    assert resolve_preset("python-fastapi", "API") == "backend_api"

    c_path = sync_workspace_constitution(
        tmp_path,
        stack_id="flutter-mobile",
        product_type="Puzzle Game",
        project_name="Hon Gom Viet",
    )
    assert c_path.is_file()
    original = c_path.read_text(encoding="utf-8")
    assert "ART-1" in original and "PRE-FG-2" in original

    # Add project override and ensure sync preserves it & render includes it
    c_path.write_text(original + "- **CUSTOM-1**: Always keep 8x8 ceramic board.\n", encoding="utf-8")
    sync_workspace_constitution(tmp_path, stack_id="flutter-mobile", product_type="Puzzle Game")
    rendered = render_constitution("flutter-mobile", product_type="Puzzle Game", workspace_dir=tmp_path)
    assert "CUSTOM-1" in rendered
    assert "Always keep 8x8 ceramic board." in rendered


def test_cross_artifact_analyze_catches_uncovered_fr_and_constitution_violation() -> None:
    req = {
        "requirements": [
            {
                "id": "FR-01",
                "priority": "must",
                "title": "Xếp khối và hồi sinh khi thua",
                "description": "Người chơi có thể hồi sinh 1 lần sau khi hết nước đi",
                "acceptance_criteria": ["Hồi sinh thành công sau khi thua", "Lưu điểm cuối khi thua lần 2"],
            },
            {
                "id": "FR-02",
                "priority": "must",
                "title": "Thanh toán bằng Xu",
                "description": "Trừ Xu TBD",
                "acceptance_criteria": ["Trừ Xu chính xác"],
            },
        ],
        "open_questions": [{"id": "Q1", "question": "Chưa rõ giá?", "blocking": True}],
    }
    adr = {"stack_summary": "Flutter 3", "decisions": []}
    api = {"endpoints": []}
    tasks = [
        {
            "id": "T-01",
            "title": "Build board",
            "requirement_ids": ["FR-01"],
            "allowed_files": ["lib/board.dart"],
            "verify_commands": ["flutter build apk --release"],
        }
    ]
    res = analyze_cross_artifact_consistency(req, adr, api, tasks, stack_id="flutter-mobile", product_type="Game")
    assert res["status"] == "fail"
    assert "FR-02" in res["fr_uncovered"]
    assert any("FR-02" in c for c in res["critical_findings"])
    assert any("blocking" in c for c in res["critical_findings"])
    assert any("PRE-FG-2" in c for c in res["constitution_violations"])
    assert res["ambiguity_hits"]
    assert res["lifecycle_risks"]


def test_cross_artifact_analyze_passes_when_consistent() -> None:
    req = {
        "requirements": [
            {
                "id": "FR-01",
                "priority": "must",
                "title": "Classic Revive",
                "description": "Allow revive once after game lost",
                "acceptance_criteria": ["Revive clears 3 center rows and resumes active state"],
            }
        ],
        "open_questions": [],
    }
    adr = {
        "stack_summary": "Flutter 3 + SQLite",
        "decisions": [{"id": "ADR-1", "decision": "Delete provisional lost result row on revive to avoid duplicate key"}],
    }
    api = {"endpoints": []}
    tasks = [
        {
            "id": "T-01",
            "title": "GameController & Revive test",
            "requirement_ids": ["FR-01"],
            "allowed_files": ["lib/game_controller.dart", "test/revive_after_loss_test.dart"],
            "verify_commands": ["flutter analyze && flutter test"],
        }
    ]
    res = analyze_cross_artifact_consistency(req, adr, api, tasks, stack_id="flutter-mobile", product_type="Game")
    assert res["status"] == "pass"
    assert res["score"] == 100
    assert res["critical_findings"] == []
    assert res["warnings"] == []


def test_qa_convergence_gate_enforces_fr_coverage_and_verdicts() -> None:
    req = {
        "requirements": [
            {"id": "FR-01", "title": "Core board", "description": "Place blocks"},
            {"id": "FR-02", "title": "Classic revive", "description": "Revive after lost"},
            {"id": "FR-03", "title": "Leaderboard", "description": "Top 10 scores"},
            {"id": "FR-04", "title": "Audio", "description": "BGM/SFX"},
        ]
    }
    # Missing >25% of FRs -> Needs-Work even if sandbox passed!
    conv_missing = evaluate_qa_convergence(
        req,
        {"summary": "All good", "fr_checks": [{"fr_id": "FR-01", "status": "pass", "evidence": "ok"}]},
        sandbox_ok=True,
        adversarial_ok=True,
        browser_ok=True,
        visual_ok=True,
        bug_list=[],
    )
    assert conv_missing["verdict"] == "Needs-Work"
    assert conv_missing["converged"] is False
    assert len(conv_missing["missing_frs"]) == 3

    # Full pass with recovery evidence -> Converged!
    conv_ok = evaluate_qa_convergence(
        req,
        {
            "summary": "Verified lost -> revive -> 2nd loss duplicate result handling",
            "fr_checks": [
                {"fr_id": "FR-01", "status": "pass", "evidence": "board test pass"},
                {"fr_id": "FR-02", "status": "pass", "evidence": "revive after lost test pass"},
                {"fr_id": "FR-03", "status": "pass", "evidence": "top 10 test pass"},
                {"fr_id": "FR-04", "status": "pass", "evidence": "audio test pass"},
            ],
        },
        sandbox_ok=True,
        adversarial_ok=True,
        browser_ok=True,
        visual_ok=True,
        bug_list=[],
    )
    assert conv_ok["verdict"] == "Converged"
    assert conv_ok["converged"] is True
    assert conv_ok["fr_passed"] == 4

    # Sandbox fail -> Blocked
    conv_blocked = evaluate_qa_convergence(
        req,
        {"summary": "fail", "fr_checks": []},
        sandbox_ok=False,
        adversarial_ok=True,
        browser_ok=True,
        visual_ok=True,
        bug_list=[{"id": "BUG-1", "severity": "critical", "title": "crash"}],
    )
    assert conv_blocked["verdict"] == "Blocked"


def test_standalone_bugfix_protocol_and_verdict_persistence(tmp_path: Path) -> None:
    slug = sanitize_bug_slug("Lỗi Không Hồi Sinh Được!!")
    assert slug == "l-i-kh-ng-h-i-sinh-c"

    brief = build_standalone_bugfix_brief(
        "Hết nước đi bấm hồi sinh không được",
        slug="classic-revive-bug",
        severity="critical",
        affected_files=["lib/features/play/game_controller.dart"],
        stack_id="flutter-mobile",
    )
    assert "BUG-ASSESS" in brief and "BUG-TEST" in brief and "BUG-FIX" in brief

    rec = write_bugfix_verdict(
        tmp_path,
        slug="classic-revive-bug",
        symptom="Hết nước đi bấm hồi sinh không được",
        verdict="verified",
        commit_sha="1eeeb65",
        changed_files=["lib/features/play/game_controller.dart", "test/core/revive_after_loss_test.dart"],
        sandbox_passed=True,
        summary="Allowed revive on GameStatus.lost and cleared provisional result row.",
        regression_tests=["test/core/revive_after_loss_test.dart"],
    )
    assert rec["verdict"] == "verified"
    assert (tmp_path / ".specify" / "bugs" / "classic-revive-bug" / "report.md").is_file()

    listed = list_bugfix_reports(tmp_path)
    assert len(listed) == 1
    assert listed[0]["slug"] == "classic-revive-bug"
    assert listed[0]["commit_sha"] == "1eeeb65"
