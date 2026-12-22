"""Tests for Sweet-Spot Codebase-as-a-Map rules, Auto Repo GPS Index, and 0-Token Anti-God-File Gate."""
from __future__ import annotations

from pathlib import Path

from core.context_slicer import build_surgical_repo_context, extract_gps_header, generate_project_map
from core.harness_gates import GOD_FILE_HARD_LIMIT_LINES, GOD_FILE_WARN_LINES, run_static_micro_gates

ROOT = Path(__file__).resolve().parent.parent


def test_workspace_rule_files_and_project_map_exist() -> None:
    agents_md = ROOT / "AGENTS.md"
    rule_md = ROOT / ".agents" / "rules" / "codebase-map-architecture.md"
    project_map = ROOT / "PROJECT_MAP.md"

    assert agents_md.is_file()
    assert rule_md.is_file()
    assert project_map.is_file()
    assert "Flow-First" in agents_md.read_text(encoding="utf-8")
    assert "trigger: always_on" in rule_md.read_text(encoding="utf-8")
    assert "core/coding_squad.py" in project_map.read_text(encoding="utf-8")


def test_extract_gps_header_and_auto_repo_gps_index(tmp_path: Path) -> None:
    with_hdr = (
        '"""\n'
        "Flow: Mic PCM -> RingBuffer -> SpeechResult\n"
        "Public: RingBuffer, read_window\n"
        "Depends: shared.audio_types\n"
        '"""\n'
        "class RingBuffer:\n    pass\n"
    )
    assert "Mic PCM -> RingBuffer -> SpeechResult" in extract_gps_header(with_hdr)
    assert "RingBuffer, read_window" in extract_gps_header(with_hdr)

    # Missing header returns empty string gracefully (never blocks!)
    assert extract_gps_header("def plain_func():\n    return 1\n") == ""

    (tmp_path / "features" / "audio").mkdir(parents=True)
    (tmp_path / "features" / "audio" / "ring_buffer.py").write_text(with_hdr, encoding="utf-8")
    (tmp_path / "features" / "audio" / "scorer.py").write_text("def score_nl(text: str) -> float:\n    return 1.0\n", encoding="utf-8")
    (tmp_path / "PROJECT_MAP.md").write_text("# Map\nEntry -> Audio\n", encoding="utf-8")

    files = ["PROJECT_MAP.md", "features/audio/ring_buffer.py", "features/audio/scorer.py"]
    gps = generate_project_map(tmp_path, files)
    assert "Mic PCM -> RingBuffer -> SpeechResult" in gps
    assert "score_nl" in gps

    ctx = build_surgical_repo_context(tmp_path, files, target_files=["features/audio/scorer.py"])
    assert "Entry -> Audio" in ctx["project_map"]
    assert "ring_buffer.py" in ctx["gps_index"]


def test_sweet_spot_anti_god_file_and_one_way_flow_gate(tmp_path: Path) -> None:
    (tmp_path / "features").mkdir()
    (tmp_path / "shared").mkdir()
    (tmp_path / "tests").mkdir()

    # 1. 420-line file -> SOFT WARNING only (PASS, never wastes an LLM retry!)
    med_file = tmp_path / "features" / "game_screen.py"
    med_file.write_text("\n".join(f"x_{i} = {i}" for i in range(GOD_FILE_WARN_LINES + 20)) + "\n", encoding="utf-8")
    res_warn = run_static_micro_gates(tmp_path, changed_files=["features/game_screen.py"])
    assert res_warn["ok"] is True
    assert any("phình lớn" in w for w in res_warn["warnings"])

    # 2. 700-line NEW feature file -> HARD BLOCK (God File!)
    god_file = tmp_path / "features" / "monster.py"
    god_file.write_text("\n".join(f"y_{i} = {i}" for i in range(GOD_FILE_HARD_LIMIT_LINES + 50)) + "\n", encoding="utf-8")
    res_block = run_static_micro_gates(tmp_path, changed_files=["features/monster.py"], is_bugfix=False)
    assert res_block["ok"] is False
    assert any("God File" in v for v in res_block["violations"])

    # 3. Same 700-line file during hotfix (`is_bugfix=True`) -> PASS with warning (never blocks legacy hotfix!)
    res_hotfix = run_static_micro_gates(tmp_path, changed_files=["features/monster.py"], is_bugfix=True)
    assert res_hotfix["ok"] is True
    assert any("phình lớn" in w for w in res_hotfix["warnings"])

    # 4. 700-line test file -> PASS (exempt from God File cap)
    big_test = tmp_path / "tests" / "test_everything.py"
    big_test.write_text("\n".join(f"z_{i} = {i}" for i in range(GOD_FILE_HARD_LIMIT_LINES + 50)) + "\n", encoding="utf-8")
    res_test = run_static_micro_gates(tmp_path, changed_files=["tests/test_everything.py"])
    assert res_test["ok"] is True

    # 5. Generic junk drawer name `utils.py` -> non-blocking warning
    junk = tmp_path / "features" / "utils.py"
    junk.write_text("def fmt(x):\n    return str(x)\n", encoding="utf-8")
    res_junk = run_static_micro_gates(tmp_path, changed_files=["features/utils.py"])
    assert res_junk["ok"] is True
    assert any("bãi rác" in w for w in res_junk["warnings"])

    # 6. Reverse dependency `shared/` importing `features/` -> HARD BLOCK!
    bad_shared = tmp_path / "shared" / "contracts.py"
    bad_shared.write_text("from features.game_screen import x_1\n", encoding="utf-8")
    res_rev = run_static_micro_gates(tmp_path, changed_files=["shared/contracts.py"])
    assert res_rev["ok"] is False
    assert any("dòng chảy 1 chiều" in v for v in res_rev["violations"])


def test_screen_blueprint_contracts_backward_compatible() -> None:
    from core.contracts import (
        ADRArtifact,
        ArchitectureDecisionItem,
        RequirementArtifact,
        RequirementItem,
        ScreenBlueprintItem,
    )

    scr = ScreenBlueprintItem(
        id="SCR-01",
        name="Màn chơi Khủng Long 2 làn",
        purpose="Chơi né Xương rồng dưới và Dơi trên bằng giọng nói N/L",
        layout_zones=["Header: Điểm + 3 Tim + Trạng thái AI", "Canvas 2 làn: Dơi trên / Xương rồng dưới", "2 Thẻ cụm từ BAY LÊN & BAY XUỐNG"],
        primary_actions=["Nói từ BAY LÊN", "Nói từ BAY XUỐNG", "Tạm dừng"],
        next_screens=["SCR-02 Tổng kết"],
        requirement_ids=["FR-01", "FR-02"],
    )
    req = RequirementArtifact(
        problem_statement="Luyện phát âm N/L qua game tương tác",
        requirements=[RequirementItem(id="FR-01", title="Ván chơi 2 làn", acceptance_criteria=["AC-01: bay lên/xuống < 200ms"])],
        screen_blueprints=[scr],
    )
    assert len(req.screen_blueprints) == 1
    assert req.screen_blueprints[0].name == "Màn chơi Khủng Long 2 làn"

    adr = ADRArtifact(
        stack_summary="Flutter 3 + sherpa-onnx",
        decisions=[ArchitectureDecisionItem(id="ADR-01", title="Ring Buffer", decision="Zero-restart PCM", rationale="Low latency")],
        screen_blueprints=[scr],
    )
    assert len(adr.screen_blueprints) == 1

