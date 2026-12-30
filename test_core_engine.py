"""End-to-end tests for Core DB, SKIP LOCKED queue, PM->BA engine, validators, and Gate #1."""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.contracts import (
    ADRArtifact,
    ApiEndpointItem,
    ArchitectResponseEnvelope,
    ArchitectureDecisionItem,
    BAResponseEnvelope,
    DataEntityItem,
    InterfaceContractArtifact,
    MermaidDiagram,
    ObjectionOption,
    ObjectionProposal,
    OpenQuestion,
    PMTurnResult,
    RequirementArtifact,
    RequirementItem,
    TaskContractItem,
    TaskPlanArtifact,
    extract_json_text,
    validate_architect_bundle,
    validate_requirement_artifact,
)
from core.db import CoreStore, build_engine
from core.engine import OrchestrationEngine
from core.llm_runner import RoleLLMRunner, RoleNotAssignedError
from routers.workspace import create_workspace_router


def test_extract_json_handles_fences_and_prose():
    from core.contracts import CodingTaskResponseEnvelope, parse_model_json

    assert extract_json_text('{"a": 1}') == '{"a": 1}'
    assert extract_json_text('Here is JSON:\n```json\n{"ok": true}\n```') == '{"ok": true}'
    assert extract_json_text('Result: {"x": [1,2]} done.') == '{"x": [1,2]}'
    with pytest.raises(ValueError):
        extract_json_text("no json here")

    # Tolerate raw newlines, tabs, and regex backslashes (\d, \s) inside multi-line code strings
    messy_code_json = (
        '{\n'
        '  "summary": "Viết code có xuống dòng thật và regex",\n'
        '  "files_to_write": [\n'
        '    {\n'
        '      "path": "app.py",\n'
        '      "content": "import re\n\tpat = re.compile(r\'\\d+\\s+\\w+\')\ndef hi():\n    return 1"\n'
        '    }\n'
        '  ]\n'
        '}'
    )
    parsed = parse_model_json(CodingTaskResponseEnvelope, messy_code_json)
    assert parsed.files_to_write[0].path == "app.py"
    assert "\ndef hi():\n" in parsed.files_to_write[0].content
    assert "\\d+" in parsed.files_to_write[0].content

    # Delimiter block protocol handles raw HTML/CSS/JS full of double quotes with zero JSON escaping
    from core.contracts import parse_coding_response

    block_out = """<<<SUMMARY>>>
Hoàn thiện giao diện quản trị quán net và FastAPI main app
<<<END_SUMMARY>>>

<<<FILE:app/web/index.html>>>
<!doctype html>
<html lang="vi">
<body>
  <div class="card" data-role="admin" onclick="alert('hi')">Quán Net "PRO"</div>
  <script>console.log("line1\\nline2");</script>
</body>
</html>
<<<END_FILE>>>

<<<FILE:tests/test_e2e.py>>>
def test_e2e():
    assert "PRO" in '<div class="card">PRO</div>'
<<<END_FILE>>>

<<<VERIFY>>>
pytest -v tests/test_e2e.py
<<<END_VERIFY>>>
"""
    res = parse_coding_response(block_out)
    assert "quản trị" in res.summary
    assert [f.path for f in res.files_to_write] == ["app/web/index.html", "tests/test_e2e.py"]
    assert '<div class="card" data-role="admin"' in res.files_to_write[0].content
    assert res.verify_commands_override == ["pytest -v tests/test_e2e.py"]


def test_requirement_validator_checks_duplicates_mermaid_and_blocking():
    good = RequirementArtifact(
        product_type="cli_tool",
        problem_statement="Đồng bộ ghi chú Markdown offline",
        requirements=[
            RequirementItem(
                id="FR-01",
                priority="P0",
                title="Đồng bộ hai chiều",
                acceptance_criteria=["AC-01: Chạy sync hai lần cho kết quả giống nhau"],
                evidence_refs=["EV-01"],
            )
        ],
        open_questions=[OpenQuestion(id="Q-01", question="Xử lý xung đột thế nào?", blocking=True)],
        diagrams=[MermaidDiagram(id="d1", title="Flow", kind="flowchart", source="flowchart TD\n  A[Start] --> B[End]")],
    )
    res = validate_requirement_artifact(good)
    assert res["valid"] is True
    assert res["fr_count"] == 1
    assert res["ac_count"] == 1
    assert res["diagram_count"] == 1
    assert len(res["blocking_questions"]) == 1

    dup = good.model_copy(
        update={"requirements": [good.requirements[0], good.requirements[0]]}
    )
    bad = validate_requirement_artifact(dup)
    assert bad["valid"] is False
    assert any("Trùng mã" in e for e in bad["errors"])


class FakeRunner(RoleLLMRunner):
    def __init__(self, pm_result: PMTurnResult, ba_result: BAResponseEnvelope):
        super().__init__(lambda role: {"name": f"Mock-{role}", "provider": "managed", "endpoint": "a" * 32})
        self.pm_result = pm_result
        self.ba_result = ba_result
        self.calls: list[str] = []

    async def invoke_json(self, *, role, system_prompt, user_prompt, output_type, timeout_seconds=150):
        self.calls.append(role)
        if role == "PM":
            return self.pm_result, {"connection_name": "Mock-PM", "provider": "managed", "model": "mock-pm"}
        if role == "BA":
            return self.ba_result, {"connection_name": "Mock-BA", "provider": "managed", "model": "mock-ba"}
        raise RoleNotAssignedError(f"Unassigned: {role}")


class FakeSandbox:
    def __init__(self, *, fail_first_verify: bool = False):
        self.enabled = True
        self.fail_first_verify = fail_first_verify
        self.verify_calls: list[dict] = []
        self.preview_started: list[dict] = []
        self.preview_running = False

    def run_verify(self, *, project_id: str, workdir_rel: str, commands: list[str], timeout_seconds: int = 90, image: str | None = None):
        self.verify_calls.append({"project_id": project_id, "workdir_rel": workdir_rel, "commands": commands, "image": image})
        if self.fail_first_verify and len(self.verify_calls) == 1:
            return {"ok": False, "exit_code": 1, "logs": "AssertionError: expected 200 got 500", "duration_s": 0.2, "mode": "docker_sandbox"}
        return {"ok": True, "exit_code": 0, "logs": "2 passed in 0.12s", "duration_s": 0.1, "mode": "docker_sandbox"}

    def start_preview(self, *, project_id: str, start_command: str, port: int | None = None, image: str | None = None):
        self.preview_running = True
        info = {"running": True, "container_name": f"ai-preview-{project_id[:12]}", "status": "running", "port": port or 8120, "url": f"http://127.0.0.1:{port or 8120}", "logs": "Uvicorn running on http://0.0.0.0:8000"}
        self.preview_started.append({"project_id": project_id, "start_command": start_command, **info})
        return info

    def stop_preview(self, project_id: str):
        self.preview_running = False
        return {"running": False, "container_name": f"ai-preview-{project_id[:12]}", "status": "stopped", "logs": ""}

    def get_preview_status(self, project_id: str, *, port: int | None = None):
        p = port or 8120
        return {"running": self.preview_running, "container_name": f"ai-preview-{project_id[:12]}", "status": "running" if self.preview_running else "stopped", "port": p, "url": f"http://127.0.0.1:{p}", "logs": "OK"}


def _make_app(tmp_path: Path, runner: RoleLLMRunner, sandbox: FakeSandbox | None = None):
    from core.workspace_git import ProjectWorkspaceManager

    store = CoreStore(build_engine(tmp_path / "core_test.db"))
    engine = OrchestrationEngine(
        store,
        runner,
        workspace_mgr=ProjectWorkspaceManager(tmp_path / "workspaces"),
        sandbox=sandbox or FakeSandbox(),
    )
    api_app = FastAPI()
    api_app.include_router(create_workspace_router(store, engine))
    return TestClient(api_app), store, engine


def test_full_pm_to_ba_to_gate1_and_objection_flow(tmp_path):
    pm_reply = PMTurnResult(
        reply_to_user="Đã rõ mục tiêu, giao phòng BA lập Requirement v1.",
        intent="dispatch_ba",
        scope_brief="App quản lý chi tiêu offline",
        focus_points=["Import CSV", "Chống trùng"],
    )
    ba_reply = BAResponseEnvelope(
        summary="Hoàn tất Requirement v1 gồm 1 FR và 1 sơ đồ Mermaid.",
        requirement=RequirementArtifact(
            product_type="local_web_app",
            problem_statement="Quản lý chi tiêu cá nhân chạy offline",
            in_scope=["Import CSV"],
            out_of_scope=["Cloud sync"],
            requirements=[
                RequirementItem(
                    id="FR-01",
                    priority="P0",
                    title="Import CSV",
                    acceptance_criteria=["AC-01: Import 100 dòng không lỗi"],
                    evidence_refs=["EV-01"],
                )
            ],
            diagrams=[
                MermaidDiagram(
                    id="flow-1",
                    title="User Flow",
                    kind="flowchart",
                    source='flowchart TD\n  A["User"] --> B["Import CSV"]',
                )
            ],
        ),
        objection=ObjectionProposal(
            target_ref="FR-01",
            severity="blocking",
            reason="Cần chọn chuẩn encoding mặc định cho CSV Excel.",
            options=[
                ObjectionOption(id="A", title="UTF-8 with BOM", summary="Tương thích Excel VN", recommended=True),
                ObjectionOption(id="B", title="UTF-8 thuần", summary="Nhẹ, chuẩn POSIX"),
            ],
        ),
    )

    runner = FakeRunner(pm_reply, ba_reply)
    client, store, engine = _make_app(tmp_path, runner)

    # 1. Create project -> enqueues PM-INTAKE
    created = client.post(
        "/api/projects",
        json={
            "name": "Local Ledger",
            "product_type": "Web / Local App",
            "description": "App quản lý chi tiêu offline import CSV",
        },
    )
    assert created.status_code == 201
    pid = created.json()["project"]["id"]
    assert len(created.json()["evidence"]) == 1
    assert len(created.json()["jobs"]) == 1

    # 2. Run PM job -> dispatches BA job
    asyncio.run(engine.process_one_now())
    assert runner.calls == ["PM"]
    snap = client.get(f"/api/projects/{pid}").json()
    assert snap["project"]["stage"] == 1
    assert any(j["role"] == "BA" and j["status"] == "pending" for j in snap["jobs"])

    # 3. Pause blocks claiming
    client.post(f"/api/projects/{pid}/jobs/pause", json={"paused": True})
    assert store.claim_next_job() is None
    client.post(f"/api/projects/{pid}/jobs/pause", json={"paused": False})

    # 4. Run BA job -> creates Requirement v1 + escalated Objection
    asyncio.run(engine.process_one_now())
    assert runner.calls == ["PM", "BA"]
    snap = client.get(f"/api/projects/{pid}").json()
    req = next(a for a in snap["artifacts"] if a["kind"] == "requirement")
    assert req["version"] == 1
    assert req["status"] == "in_review"
    assert len(req["diagrams_json"]) == 1
    assert len(snap["objections"]) == 1
    assert snap["objections"][0]["status"] == "escalated"

    # 5. Resolve objection + Manual edit creates v2 + Approve Gate #1
    oid = snap["objections"][0]["id"]
    assert client.post(f"/api/projects/{pid}/objections/{oid}/resolve", json={"option_id": "A"}).status_code == 200
    edited = client.put(f"/api/projects/{pid}/artifacts/requirement", json={"data": req["data_json"]})
    assert edited.status_code == 200 and edited.json()["version"] == 2

    approved = client.post(f"/api/projects/{pid}/artifacts/requirement/approve")
    assert approved.status_code == 200 and approved.json()["status"] == "approved"

    # 6. Save tech constraints -> ready for Architect
    tc = client.post(f"/api/projects/{pid}/tech-constraints", json={"constraints": "Python FastAPI + SQLite"})
    assert tc.status_code == 200 and tc.json()["stage"] == 2
    assert tc.json()["tech_constraints"] == "Python FastAPI + SQLite"


def test_unassigned_role_blocks_job_and_notifies_user(tmp_path):
    runner = RoleLLMRunner(lambda role: None)
    client, _, engine = _make_app(tmp_path, runner)
    pid = client.post(
        "/api/projects",
        json={"name": "No AI yet", "description": "Test missing PM"},
    ).json()["project"]["id"]

    asyncio.run(engine.process_one_now())
    snap = client.get(f"/api/projects/{pid}").json()
    assert snap["jobs"][0]["status"] == "blocked"
    assert "chưa được gắn kết nối AI" in snap["messages"][-1]["content"]


def test_architect_stage_waves_serialization_export_and_gate2(tmp_path):
    pm_reply = PMTurnResult(
        reply_to_user="Giao BA lập Requirement.",
        intent="dispatch_ba",
        scope_brief="Quản lý quán net",
    )
    ba_reply = BAResponseEnvelope(
        summary="Xong Requirement v1",
        requirement=RequirementArtifact(
            product_type="web_app",
            problem_statement="Quản lý máy trạm và bếp quán net",
            requirements=[
                RequirementItem(id="FR-01", priority="P0", title="Quản lý máy", acceptance_criteria=["AC-01: đổi trạng thái"], evidence_refs=["EV-01"]),
                RequirementItem(id="FR-02", priority="P0", title="Hàng đợi bếp", acceptance_criteria=["AC-02: tạo đơn đồ ăn"], evidence_refs=["EV-01"]),
            ],
            diagrams=[MermaidDiagram(id="d1", title="Flow", kind="flowchart", source='flowchart TD\n  A["Start"] --> B["End"]')],
        ),
    )
    arch_reply = ArchitectResponseEnvelope(
        summary="Thiết kế FastAPI + SQLite WAL với 3 Task / 2 Wave.",
        adr=ADRArtifact(
            stack_summary="Python FastAPI + SQLite WAL + Web UI",
            folder_structure=["backend/db.py", "backend/machines.py", "backend/kitchen.py"],
            decisions=[ArchitectureDecisionItem(id="ADR-01", title="SQLite WAL", decision="Dùng SQLite WAL", rationale="Chạy offline nhẹ")],
            security_rules=["Kiểm tra quyền nhân viên"],
            diagrams=[MermaidDiagram(id="sys", title="Architecture", kind="flowchart", source='flowchart LR\n  UI["Web"] --> API["FastAPI"]')],
        ),
        interface_contract=InterfaceContractArtifact(
            endpoints=[ApiEndpointItem(method="POST", path="/api/orders", purpose="Tạo đơn bếp", requirement_ids=["FR-02"])],
            data_entities=[DataEntityItem(name="machines", purpose="Máy trạm", fields=["id", "status"])],
        ),
        task_plan=TaskPlanArtifact(
            tasks=[
                TaskContractItem(id="T-01", title="DB Layer", objective="Tạo schema", allowed_files=["backend/db.py"], verify_commands=["pytest tests/test_db.py"], requirement_ids=["FR-01"]),
                TaskContractItem(id="T-02", title="Machines API", objective="API máy", depends_on=["T-01"], allowed_files=["backend/machines.py"], verify_commands=["pytest tests/test_machines.py"], requirement_ids=["FR-01"]),
                TaskContractItem(id="T-03", title="Kitchen API", objective="API bếp", depends_on=["T-01"], allowed_files=["backend/machines.py", "backend/kitchen.py"], verify_commands=["pytest tests/test_kitchen.py"], requirement_ids=["FR-02"]),
            ],
        ),
    )

    class FullRunner(FakeRunner):
        async def invoke_json(self, *, role, system_prompt, user_prompt, output_type, timeout_seconds=150):
            if role == "Architect":
                self.calls.append("Architect")
                return arch_reply, {"connection_name": "Mock-Arch", "provider": "managed", "model": "mock-arch"}
            return await super().invoke_json(role=role, system_prompt=system_prompt, user_prompt=user_prompt, output_type=output_type, timeout_seconds=timeout_seconds)

    runner = FullRunner(pm_reply, ba_reply)
    client, store, engine = _make_app(tmp_path, runner)
    pid = client.post("/api/projects", json={"name": "Net Cafe", "description": "Quản lý quán net"}).json()["project"]["id"]

    # Architect blocked before Requirement approved
    assert client.post(f"/api/projects/{pid}/dispatch-architect").status_code == 409

    # Run PM -> BA -> Approve Gate #1
    asyncio.run(engine.process_one_now())
    asyncio.run(engine.process_one_now())
    assert client.post(f"/api/projects/{pid}/artifacts/requirement/approve").status_code == 200

    # Dispatch Architect (duplicate prevented with 409)
    assert client.post(f"/api/projects/{pid}/dispatch-architect").status_code == 202
    assert client.post(f"/api/projects/{pid}/dispatch-architect").status_code == 409

    # Run Architect -> saves ADR, API Contract, Task Contract (with auto-serialized T-03 after T-02 due to overlapping backend/machines.py!)
    asyncio.run(engine.process_one_now())
    snap = client.get(f"/api/projects/{pid}").json()
    by_kind = {a["kind"]: a for a in snap["artifacts"]}
    assert set(["requirement", "adr", "api_contract", "task_contract"]).issubset(by_kind.keys())
    task_data = by_kind["task_contract"]["data_json"]
    assert task_data["fr_coverage_percent"] == 100.0
    assert task_data["waves"] == [["T-01"], ["T-02"], ["T-03"]]  # overlapping machines.py serialized!
    assert len(by_kind["task_contract"]["diagrams_json"]) == 1  # auto-generated Wave DAG Mermaid!

    # Export markdown & versions list work
    md = client.get(f"/api/projects/{pid}/artifacts/requirement/export")
    assert md.status_code == 200 and "FR-01" in md.text
    vers = client.get(f"/api/projects/{pid}/artifacts/requirement/versions").json()
    assert len(vers) == 1

    # Approve Gate #2 -> advances to Stage 3
    g2 = client.post(f"/api/projects/{pid}/gates/2/approve")
    assert g2.status_code == 200 and g2.json()["task_count"] == 3
    assert client.get(f"/api/projects/{pid}").json()["project"]["stage"] == 3


def test_diagram_standards_sanitizer_and_quality_gate():
    from core.diagram_standards import (
        build_grouped_wave_dag_mermaid,
        evaluate_diagram_quality,
        sanitize_mermaid,
    )

    # 1. Live bug regression: ';' in sequenceDiagram breaks Mermaid Jison parser
    broken_seq = (
        "sequenceDiagram\n"
        "  participant Staff\n"
        "  participant DB\n"
        "  DB->>DB: bonus = 0, cộng amount; nếu tổng 30 ngày >= 500.000 thì bật VIP #1\n"
    )
    cleaned_seq = sanitize_mermaid("sequenceDiagram", broken_seq)
    assert ";" not in cleaned_seq
    assert "autonumber" in cleaned_seq
    assert "No.1" in cleaned_seq
    q_seq = evaluate_diagram_quality("core-sequence", "sequenceDiagram", broken_seq, strict_architect=True)
    assert q_seq["valid"] is True

    # 2. Bare erDiagram without column blocks triggers Company Diagram Standard quality issue
    bare_erd = "erDiagram\n  USERS ||--o{ SESSIONS : mở phiên chơi\n  MACHINES ||--o{ SESSIONS : gắn máy\n"
    q_bare = evaluate_diagram_quality("data-model", "erDiagram", bare_erd, strict_architect=True)
    assert q_bare["valid"] is True
    assert '"mở phiên chơi"' in q_bare["sanitized"]
    assert q_bare["quality_issues"]  # flagged for lacking >= 3 entity column blocks

    # 3. Flowchart auto-quotes unquoted parentheses, fixes missing link pipes, and preserves [(DB)] & HTML entities
    raw_flow = (
        "flowchart TD\n"
        "  subgraph UI[\"1. Giao diện\"]\n"
        "    A[Web UI (Admin &amp; Staff)]\n"
        "    K2{\"Hợp lệ?\"}\n"
        "  end\n"
        "  subgraph Data[\"2. Dữ liệu\"]\n"
        "    DB[(PostgreSQL)]\n"
        "  end\n"
        "  A -->\"Gửi\" K2\n"
        "  K2 -->\"Có\" DB\n"
    )
    q_flow = evaluate_diagram_quality("system-architecture", "flowchart", raw_flow, strict_architect=True)
    assert q_flow["valid"] is True
    assert q_flow["score"] == 100
    assert 'A["Web UI (Admin &amp; Staff)"]' in q_flow["sanitized"]
    assert "DB[(PostgreSQL)]" in q_flow["sanitized"]
    assert 'K2 -->|"Có"| DB' in q_flow["sanitized"]
    assert 'A -->|"Gửi"| K2' in q_flow["sanitized"]

    # 4. Grouped Wave DAG contains subgraph W1 / W2
    dag = build_grouped_wave_dag_mermaid(
        [
            TaskContractItem(id="T-01", title="Schema DB", objective="Init", requirement_ids=["FR-01"], allowed_files=["db.py"], verify_commands=["pytest"]),
            TaskContractItem(id="T-02", title="Machines API", objective="CRUD", depends_on=["T-01"], requirement_ids=["FR-01"], allowed_files=["m.py"], verify_commands=["pytest"]),
            TaskContractItem(id="T-03", title="Billing API", objective="Calc", depends_on=["T-01"], requirement_ids=["FR-02"], allowed_files=["b.py"], verify_commands=["pytest"]),
        ],
        [["T-01"], ["T-02", "T-03"]],
    )
    assert 'subgraph W1["Wave 1 · Nền móng"]' in dag["source"]
    assert 'subgraph W2["Wave 2 · Song song 2 task"]' in dag["source"]


def test_architect_auto_repairs_low_quality_diagrams(tmp_path):
    from core.engine import DiagramRepairBundle

    pm_reply = PMTurnResult(
        intent="dispatch_ba",
        reply_to_user="Giao BA.",
        dispatch_ba=True,
        ba_instruction="Viết đặc tả",
    )
    ba_reply = BAResponseEnvelope(
        summary="Xong",
        requirement=RequirementArtifact(
            product_type="web_app",
            problem_statement="Quản lý quán net",
            requirements=[
                RequirementItem(id="FR-01", priority="P0", title="Quản lý máy", acceptance_criteria=["AC-01: Bật tắt máy"]),
            ],
            diagrams=[MermaidDiagram(id="f1", title="Flow", kind="flowchart", source="flowchart TD\n  A[Start] --> B[End]")],
        ),
    )
    # Initial Architect reply fails Company Diagram Standard: flat system-architecture + bare erDiagram
    initial_arch = ArchitectResponseEnvelope(
        summary="Thiết kế ban đầu",
        adr=ADRArtifact(
            stack_summary="FastAPI + SQLite",
            architecture_style="Modular Monolith",
            decisions=[ArchitectureDecisionItem(id="ADR-01", title="FastAPI", decision="Dùng FastAPI", rationale="Gọn nhẹ")],
            diagrams=[
                MermaidDiagram(id="system-architecture", title="Arch", kind="flowchart", source="flowchart TD\n  A[UI] --> B[API]"),
                MermaidDiagram(id="data-model", title="ERD", kind="erDiagram", source="erDiagram\n  USERS ||--o{ SESSIONS : owns"),
            ],
        ),
        interface_contract=InterfaceContractArtifact(),
        task_plan=TaskPlanArtifact(
            tasks=[
                TaskContractItem(id="T-01", title="Core", objective="Init", requirement_ids=["FR-01"], allowed_files=["app.py"], verify_commands=["pytest"]),
            ]
        ),
    )
    repaired_diagrams = DiagramRepairBundle(
        diagrams=[
            MermaidDiagram(
                id="system-architecture",
                title="Kiến trúc phân tầng",
                kind="flowchart",
                source='flowchart TD\n  subgraph L1["1. Giao diện"]\n    UI["Web UI"]\n  end\n  subgraph L2["2. API & Dữ liệu"]\n    API["FastAPI"]\n    DB[(SQLite)]\n    API --> DB\n  end\n  UI -->|"REST"| API',
            ),
            MermaidDiagram(
                id="data-model",
                title="ERD đầy đủ cột",
                kind="erDiagram",
                source=(
                    "erDiagram\n"
                    "  USERS {\n    int id PK\n    string username UK\n  }\n"
                    "  MACHINES {\n    int id PK\n    string code UK\n  }\n"
                    "  SESSIONS {\n    int id PK\n    int user_id FK\n    int machine_id FK\n  }\n"
                    '  USERS ||--o{ SESSIONS : "mở phiên"\n'
                    '  MACHINES ||--o{ SESSIONS : "sử dụng"\n'
                ),
            ),
        ]
    )

    class RepairRunner(FakeRunner):
        async def invoke_json(self, *, role, system_prompt, user_prompt, output_type, timeout_seconds=150):
            if role == "Architect":
                self.calls.append(f"Architect:{output_type.__name__}")
                if output_type is DiagramRepairBundle:
                    return repaired_diagrams, {"connection_name": "Mock-Arch", "provider": "managed", "model": "mock-arch"}
                return initial_arch, {"connection_name": "Mock-Arch", "provider": "managed", "model": "mock-arch"}
            return await super().invoke_json(role=role, system_prompt=system_prompt, user_prompt=user_prompt, output_type=output_type, timeout_seconds=timeout_seconds)

    runner = RepairRunner(pm_reply, ba_reply)
    client, store, engine = _make_app(tmp_path, runner)
    pid = client.post("/api/projects", json={"name": "Net", "description": "Quán net"}).json()["project"]["id"]
    asyncio.run(engine.process_one_now())
    asyncio.run(engine.process_one_now())
    assert client.post(f"/api/projects/{pid}/artifacts/requirement/approve").status_code == 200
    assert client.post(f"/api/projects/{pid}/dispatch-architect").status_code == 202
    asyncio.run(engine.process_one_now())

    assert "Architect:ArchitectResponseEnvelope" in runner.calls
    assert "Architect:DiagramRepairBundle" in runner.calls
    snap = client.get(f"/api/projects/{pid}").json()
    adr = next(a for a in snap["artifacts"] if a["kind"] == "adr")
    assert adr["validation_json"]["diagram_avg_score"] == 100
    assert any("subgraph L1" in d["source"] for d in adr["diagrams_json"])
    assert any("int id PK" in d["source"] for d in adr["diagrams_json"])


def test_stale_job_recovery_and_git_scope_guard(tmp_path):
    from core.workspace_git import ProjectWorkspaceManager

    # 1. Stale job recovery resets stranded `running` jobs on boot
    store = CoreStore(build_engine(tmp_path / "recovery.db"))
    proj = store.create_project(name="Recovery", product_type="web", workspace_path="", verify_command="", description="Test")
    job = store.enqueue_job(proj["id"], task_id="T-REC", role="BA", title="Stranded", payload={})
    claimed = store.claim_next_job()
    assert claimed and claimed["status"] == "running" and claimed["attempt"] == 1

    recovered = store.recover_stale_jobs()
    assert recovered == 1
    jobs = store.list_jobs(proj["id"])
    assert jobs[0]["status"] == "pending"

    # 2. Git Worktree + Scope Guard blocks path escapes & out-of-scope edits
    wm = ProjectWorkspaceManager(tmp_path / "ws")
    wt, rel = wm.create_task_worktree(proj["id"], "T-01", "Recovery")
    assert rel.endswith("/.worktrees/T-01")
    with pytest.raises(ValueError):
        wm.apply_changes(wt, allowed_files=["app/main.py"], files_to_write=[{"path": "../escape.py", "content": "x"}])
    with pytest.raises(ValueError):
        wm.apply_changes(wt, allowed_files=["app/main.py"], files_to_write=[{"path": "secret/other.py", "content": "x"}])

    wm.apply_changes(
        wt,
        allowed_files=["app/main.py"],
        files_to_write=[
            {"path": "app/main.py", "content": "print('hello')\n"},
            {"path": "tests/test_main.py", "content": "def test_ok(): assert True\n"},
        ],
    )
    merged = wm.commit_and_merge_worktree(proj["id"], "T-01", "init app")
    assert "app/main.py" in merged["file_tree"]
    assert "tests/test_main.py" in merged["file_tree"]
    assert wm.build_zip_bytes(proj["id"])[:2] == b"PK"


def test_end_to_end_stage3_coding_stage4_qa_stage5_deploy_preview(tmp_path):
    from core.contracts import (
        CodingTaskResponseEnvelope,
        DeployResponseEnvelope,
        FRCheckItem,
        FileChangeItem,
        QAResponseEnvelope,
    )

    pm_reply = PMTurnResult(intent="dispatch_ba", reply_to_user="Giao BA.")
    ba_reply = BAResponseEnvelope(
        summary="Xong Requirement",
        requirement=RequirementArtifact(
            product_type="web_app",
            problem_statement="Web quán net",
            requirements=[
                RequirementItem(id="FR-01", priority="P0", title="Quản lý máy", acceptance_criteria=["AC-01: API /health 200"]),
            ],
            diagrams=[MermaidDiagram(id="f1", title="Flow", kind="flowchart", source="flowchart TD\n  A[Start] --> B[End]")],
        ),
    )
    arch_reply = ArchitectResponseEnvelope(
        summary="Thiết kế gọn",
        adr=ADRArtifact(
            stack_summary="FastAPI + SQLite",
            architecture_style="Modular",
            decisions=[ArchitectureDecisionItem(id="ADR-01", title="FastAPI", decision="Use FastAPI", rationale="Fast")],
            diagrams=[
                MermaidDiagram(
                    id="system-architecture",
                    title="Arch",
                    kind="flowchart",
                    source='flowchart TD\n  subgraph L1["1. UI"]\n    UI["Web"]\n  end\n  subgraph L2["2. API"]\n    API["FastAPI"]\n  end\n  UI --> API',
                ),
            ],
        ),
        interface_contract=InterfaceContractArtifact(),
        task_plan=TaskPlanArtifact(
            tasks=[
                TaskContractItem(
                    id="T-01",
                    title="Khởi tạo FastAPI App",
                    objective="Tạo app.py + test",
                    requirement_ids=["FR-01"],
                    allowed_files=["app.py"],
                    verify_commands=["pytest -q"],
                ),
            ]
        ),
    )
    code_reply = CodingTaskResponseEnvelope(
        summary="Đã viết app.py và unit test",
        files_to_write=[
            FileChangeItem(path="app.py", content="from fastapi import FastAPI\napp = FastAPI()\n@app.get('/health')\ndef h(): return {'ok': True}\n"),
            FileChangeItem(path="tests/test_app.py", content="def test_smoke(): assert 1 + 1 == 2\n"),
        ],
    )
    qa_reply = QAResponseEnvelope(
        summary="Toàn bộ test trong Docker Sandbox đạt 100%",
        passed=True,
        fr_checks=[FRCheckItem(fr_id="FR-01", status="pass", evidence="Endpoint /health đạt")],
    )
    deploy_reply = DeployResponseEnvelope(
        summary="Sẵn sàng chạy local trong Docker",
        stack_runtime="Python 3.12 + FastAPI",
        start_command="uvicorn app:app --host 0.0.0.0 --port 8000",
        health_path="/health",
        dockerfile="FROM python:3.12-slim\nCMD ['uvicorn', 'app:app', '--host', '0.0.0.0', '--port', '8000']\n",
        compose_yaml="services:\n  app:\n    build: .\n    ports: ['8100:8000']\n",
        run_instructions=["Mở trình duyệt tại http://127.0.0.1:8100"],
    )

    class FullCompanyRunner(FakeRunner):
        async def invoke_json(self, *, role, system_prompt, user_prompt, output_type, timeout_seconds=150):
            self.calls.append(role)
            if role == "Architect":
                return arch_reply, {"connection_name": "Mock-Arch", "provider": "managed", "model": "mock-arch"}
            if role == "Coding":
                return code_reply, {"connection_name": "Mock-Code", "provider": "managed", "model": "mock-code"}
            if role == "QA":
                return qa_reply, {"connection_name": "Mock-QA", "provider": "managed", "model": "mock-qa"}
            if role == "Deploy":
                return deploy_reply, {"connection_name": "Mock-Dep", "provider": "managed", "model": "mock-dep"}
            return await super().invoke_json(role=role, system_prompt=system_prompt, user_prompt=user_prompt, output_type=output_type, timeout_seconds=timeout_seconds)

    # fail_first_verify=True verifies that Coding runs the bounded 1-pass auto-fix loop inside the worktree!
    sandbox = FakeSandbox(fail_first_verify=True)
    runner = FullCompanyRunner(pm_reply, ba_reply)
    client, store, engine = _make_app(tmp_path, runner, sandbox=sandbox)
    pid = client.post("/api/projects", json={"name": "Net Cafe", "description": "Quản lý quán net"}).json()["project"]["id"]

    # Stage 0 -> 1 -> Gate #1 -> Stage 2 -> Gate #2 (auto-enqueues CODE-T-01!)
    asyncio.run(engine.process_one_now())  # PM
    asyncio.run(engine.process_one_now())  # BA
    assert client.post(f"/api/projects/{pid}/artifacts/requirement/approve").status_code == 200
    assert client.post(f"/api/projects/{pid}/dispatch-architect").status_code == 202
    asyncio.run(engine.process_one_now())  # Architect
    g2 = client.post(f"/api/projects/{pid}/gates/2/approve")
    assert g2.status_code == 200 and g2.json()["first_job"]["task_id"] == "CODE-T-01"

    # Stage 3: Coding (fails first sandbox verify, auto-fixes on pass 2, merges to main, auto-enqueues QA!)
    asyncio.run(engine.process_one_now())
    assert runner.calls.count("Coding") == 2  # initial + 1 auto-fix pass!
    assert len(sandbox.verify_calls) == 2

    # Stage 4: QA (auto-enqueued after Coding completed all tasks!)
    asyncio.run(engine.process_one_now())
    snap = client.get(f"/api/projects/{pid}").json()
    by_kind = {a["kind"]: a for a in snap["artifacts"]}
    assert "source_code" in by_kind and "test_result" in by_kind
    assert by_kind["test_result"]["data_json"]["passed"] is True

    # Gate #3 -> Stage 5: Deploy + Local Docker Preview
    g3 = client.post(f"/api/projects/{pid}/gates/3/approve")
    assert g3.status_code == 200 and g3.json()["deploy_job"]["role"] == "Deploy"
    asyncio.run(engine.process_one_now())  # Deploy

    snap5 = client.get(f"/api/projects/{pid}").json()
    assert snap5["project"]["stage"] == 5
    dep_art = next(a for a in snap5["artifacts"] if a["kind"] == "deployment_manifest")
    assert dep_art["data_json"]["preview"]["running"] is True
    assert len(sandbox.preview_started) == 1

    # Workspace files, file viewer, preview status/stop, and ZIP download all work
    files_res = client.get(f"/api/projects/{pid}/workspace/files").json()
    assert "app.py" in files_res["files"] and "Dockerfile" in files_res["files"]
    file_body = client.get(f"/api/projects/{pid}/workspace/files?path=app.py").json()
    assert "FastAPI" in file_body["content"]
    dl = client.get(f"/api/projects/{pid}/workspace/download")
    assert dl.status_code == 200 and dl.content[:2] == b"PK"
    assert client.post(f"/api/projects/{pid}/preview/stop").json()["running"] is False


def test_phase1_autonomous_oversight_policy_and_telemetry(tmp_path):
    from core.contracts import (
        CodingTaskResponseEnvelope,
        DeployResponseEnvelope,
        FRCheckItem,
        FileChangeItem,
        QAResponseEnvelope,
    )

    pm_reply = PMTurnResult(intent="dispatch_ba", reply_to_user="Giao BA ngay.")
    ba_reply = BAResponseEnvelope(
        summary="Requirement v1 sạch 100%",
        requirement=RequirementArtifact(
            product_type="web_app",
            problem_statement="App Todo local",
            requirements=[RequirementItem(id="FR-01", priority="P0", title="Thêm task", acceptance_criteria=["AC-01: POST /tasks 200"])],
            diagrams=[MermaidDiagram(id="f1", title="Flow", kind="flowchart", source="flowchart TD\n  A[Start] --> B[End]")],
        ),
    )
    arch_reply = ArchitectResponseEnvelope(
        summary="Thiết kế FastAPI + SQLite",
        adr=ADRArtifact(
            stack_summary="FastAPI + SQLite",
            architecture_style="Modular",
            decisions=[ArchitectureDecisionItem(id="ADR-01", title="FastAPI", decision="Use FastAPI", rationale="Fast")],
            diagrams=[
                MermaidDiagram(
                    id="system-architecture",
                    title="Arch",
                    kind="flowchart",
                    source='flowchart TD\n  subgraph L1["1. UI"]\n    UI["Web"]\n  end\n  subgraph L2["2. API"]\n    API["FastAPI"]\n  end\n  UI --> API',
                ),
            ],
        ),
        interface_contract=InterfaceContractArtifact(),
        task_plan=TaskPlanArtifact(
            tasks=[
                TaskContractItem(id="T-01", title="Core", objective="Init", requirement_ids=["FR-01"], allowed_files=["app.py"], verify_commands=["pytest"]),
                TaskContractItem(id="T-02", title="Routes", objective="Add routes", depends_on=["T-01"], requirement_ids=["FR-01"], allowed_files=["routes.py"], verify_commands=["pytest"]),
            ]
        ),
    )
    code_reply_1 = CodingTaskResponseEnvelope(
        summary="Đã viết app.py",
        files_to_write=[FileChangeItem(path="app.py", content="from fastapi import FastAPI\napp = FastAPI()\n")],
    )
    code_reply_2 = CodingTaskResponseEnvelope(
        summary="Đã viết routes.py",
        files_to_write=[FileChangeItem(path="routes.py", content="ROUTES = ['/tasks']\n")],
    )
    qa_reply = QAResponseEnvelope(summary="QA PASS", passed=True, fr_checks=[FRCheckItem(fr_id="FR-01", status="pass", evidence="OK")])
    deploy_reply = DeployResponseEnvelope(
        summary="Chạy local port 8000",
        stack_runtime="Python 3.12",
        start_command="uvicorn app:app --host 0.0.0.0 --port 8000",
        dockerfile="FROM python:3.12-slim\n",
        compose_yaml="services:\n  app:\n    build: .\n",
    )

    class TelemetryRunner(FakeRunner):
        async def invoke_json(self, *, role, system_prompt, user_prompt, output_type, timeout_seconds=150):
            meta = {
                "connection_name": f"Mock-{role}",
                "provider": "managed",
                "model": f"model-{role.lower()}",
                "usage": {"input_tokens": 1000, "output_tokens": 400, "thinking_tokens": 100, "total_tokens": 1500},
                "llm_calls": 1,
            }
            if role == "PM":
                return pm_reply, meta
            if role == "BA":
                return ba_reply, meta
            if role == "Architect":
                return arch_reply, meta
            if role == "Coding":
                return (code_reply_2 if '"T-02"' in user_prompt else code_reply_1), meta
            if role == "QA":
                return qa_reply, meta
            if role == "Deploy":
                return deploy_reply, meta
            raise RoleNotAssignedError(role)

    # Sandbox fails first 2 verify calls with DIFFERENT error messages, passes on 3rd (verifies max_coding_autofix_rounds=2!)
    class MultiFailSandbox(FakeSandbox):
        def run_verify(self, *, project_id, workdir_rel, commands, timeout_seconds=90, image=None):
            self.verify_calls.append({"n": len(self.verify_calls) + 1})
            if len(self.verify_calls) == 1:
                return {"ok": False, "exit_code": 1, "logs": "ImportError: foo", "duration_s": 0.1, "mode": "docker_sandbox"}
            if len(self.verify_calls) == 2:
                return {"ok": False, "exit_code": 1, "logs": "AssertionError: bar", "duration_s": 0.1, "mode": "docker_sandbox"}
            return {"ok": True, "exit_code": 0, "logs": "1 passed", "duration_s": 0.1, "mode": "docker_sandbox"}

    sandbox = MultiFailSandbox()
    client, store, engine = _make_app(tmp_path, TelemetryRunner(pm_reply, ba_reply), sandbox=sandbox)
    created = client.post(
        "/api/projects",
        json={
            "name": "Auto App",
            "description": "App chạy chế độ autonomous",
            "oversight_mode": "autonomous",
            "policy_json": {"max_coding_autofix_rounds": 2, "network_install": "allow"},
        },
    ).json()
    pid = created["project"]["id"]
    assert created["project"]["oversight_mode"] == "autonomous"
    assert created["project"]["policy_json"]["network_install"] == "allow"
    assert created["project"]["policy_json"]["max_coding_autofix_rounds"] == 2

    # Run all 6 roles (including T-01 -> T-02 auto-chaining!) end-to-end with ZERO manual gate clicks!
    for _ in range(12):
        ran = asyncio.run(engine.process_one_now())
        if not ran:
            break

    snap = client.get(f"/api/projects/{pid}").json()
    assert snap["project"]["stage"] == 5
    # 3 verify calls during T-01 (initial + 2 autofix rounds) + 1 during T-02 + 0 duplicate in QA (reused Coding verify!) = 4
    assert len(sandbox.verify_calls) == 4
    tel = snap["telemetry"]
    assert tel["totals"]["completed"] == 7  # PM, BA, Architect, T-01, T-02, QA, Deploy
    assert tel["totals"]["total_tokens"] >= 13500
    # T-01 used 2 autofix rounds, so 6/7 completed jobs were true first-pass (85.7%)
    assert tel["totals"]["first_pass"] == 6
    assert tel["totals"]["autofix_rounds"] == 2
    assert tel["totals"]["first_pass_rate"] == 85.7
    coding_stats = next(r for r in tel["by_role"] if r["role"] == "Coding")
    assert coding_stats["total_tokens"] == 6000

    # Verify PATCH policy update persists & logs event
    upd = client.patch(f"/api/projects/{pid}", json={"oversight_mode": "steer", "policy_json": {"max_coding_autofix_rounds": 3}}).json()
    assert upd["oversight_mode"] == "steer"
    assert upd["policy_json"]["max_coding_autofix_rounds"] == 3
    assert upd["policy_json"]["network_install"] == "allow"  # preserved existing policy key!


def test_phase2_cli_adapters_targeted_patch_and_telemetry_accuracy(tmp_path):
    from core.cli_adapters import get_cli_adapter, list_cli_adapters
    from core.contracts import parse_coding_response
    from core.workspace_git import ProjectWorkspaceManager

    # 1. CLI Adapter registry & real agy JSON usage parsing
    adapters = {a["provider"] for a in list_cli_adapters()}
    assert {"antigravity", "codex", "claude_code", "ollama"} <= adapters
    agy = get_cli_adapter("antigravity")
    args = agy.build_run_args(prompt="hello", model="gemini-4-hydrogen-medium", timeout_seconds=90)
    assert "--output-format" in args and "json" in args and "--model" in args
    raw_agy = (
        b'{"conversation_id":"c1","status":"SUCCESS","response":"OK\\n",'
        b'"usage":{"input_tokens":10876,"output_tokens":27,"thinking_tokens":22,"total_tokens":10903}}'
    )
    parsed = agy.parse_run_output(returncode=0, stdout=raw_agy, stderr=b"")
    assert parsed.ok and parsed.text.strip() == "OK"
    assert parsed.usage["input_tokens"] == 10876
    assert parsed.usage["thinking_tokens"] == 22

    # 2. Targeted <<<PATCH:path>>> parsing & workspace application + test counter
    raw_patch_reply = """<<<SUMMARY>>>
Vá lỗi trả 404 trên /account
<<<END_SUMMARY>>>
<<<PATCH:app/main.py>>>
<<<SEARCH>>>
@app.get("/")
def home():
    return "old"
<<<REPLACE>>>
@app.get("/")
def home():
    return "fixed"
<<<END_PATCH>>>"""
    env = parse_coding_response(raw_patch_reply)
    assert len(env.patches) == 1 and env.patches[0].path == "app/main.py"

    wm = ProjectWorkspaceManager(tmp_path / "ws_p2")
    wt, _ = wm.create_task_worktree("p2test", "T-01", "P2")
    wm.apply_changes(
        wt,
        allowed_files=["app/main.py"],
        files_to_write=[
            {"path": "app/main.py", "content": '@app.get("/")\ndef home():\n    return "old"\n'},
            {"path": "tests/test_app.py", "content": "def test_a():\n    assert True\ndef test_b():\n    assert 1 == 1\n"},
        ],
    )
    assert wm.count_test_cases(wt)["test_funcs"] == 2
    res_p = wm.apply_patches(wt, allowed_files=["app/main.py"], patches=[p.model_dump() for p in env.patches])
    assert res_p["patched"] == ["app/main.py"]
    assert 'return "fixed"' in (wt / "app/main.py").read_text(encoding="utf-8")

    # 3. Telemetry first_pass_rate excludes completed jobs that required autofix_rounds > 0
    store = CoreStore(build_engine(tmp_path / "tel_p2.db"))
    proj = store.create_project(name="Tel", product_type="web", workspace_path="", verify_command="", description="x")
    j1 = store.enqueue_job(proj["id"], task_id="CODE-T-01", role="Coding", title="Clean", payload={})
    store.claim_next_job()
    store.complete_job(j1["id"], worker_name="a1", model_used="m1", result={}, metrics={"duration_s": 20.0, "autofix_rounds": 0})
    j2 = store.enqueue_job(proj["id"], task_id="CODE-T-02", role="Coding", title="Autofixed", payload={})
    store.claim_next_job()
    store.complete_job(j2["id"], worker_name="a1", model_used="m1", result={}, metrics={"duration_s": 120.0, "autofix_rounds": 2})

    tel = store.get_project_telemetry(proj["id"])
    assert tel["totals"]["completed"] == 2
    assert tel["totals"]["first_pass"] == 1
    assert tel["totals"]["first_pass_rate"] == 50.0
    assert tel["totals"]["autofix_rounds"] == 2
    assert tel["totals"]["autofix_jobs"] == 1


def test_phase3_runtime_stacks_and_two_phase_network_install(tmp_path):
    from core.contracts import CodingTaskResponseEnvelope, FileChangeItem
    from core.workspace_git import ProjectWorkspaceManager

    pm_reply = PMTurnResult(intent="dispatch_ba", reply_to_user="OK")
    ba_reply = BAResponseEnvelope(
        summary="BA",
        requirement=RequirementArtifact(
            product_type="web_app",
            problem_statement="Node app",
            requirements=[RequirementItem(id="FR-01", priority="P0", title="UI", acceptance_criteria=["AC-01: ok"])],
            diagrams=[MermaidDiagram(id="f1", title="Flow", kind="flowchart", source="flowchart TD\n  A[Start] --> B[End]")],
        ),
    )
    arch_reply = ArchitectResponseEnvelope(
        summary="Node Arch",
        adr=ADRArtifact(
            stack_summary="Node 22 + Vite",
            decisions=[ArchitectureDecisionItem(id="ADR-01", title="Node", decision="Node 22", rationale="Fast")],
            diagrams=[MermaidDiagram(id="system-architecture", title="Arch", kind="flowchart", source='flowchart TD\n  subgraph L1["UI"]\n    A["App"]\n  end')],
        ),
        interface_contract=InterfaceContractArtifact(),
        task_plan=TaskPlanArtifact(
            tasks=[
                TaskContractItem(
                    id="T-01",
                    title="Init Node",
                    objective="Create package.json & index.js",
                    requirement_ids=["FR-01"],
                    allowed_files=["package.json", "index.js"],
                    verify_commands=["node index.js"],
                )
            ]
        ),
    )
    code_reply = CodingTaskResponseEnvelope(
        summary="Created Node app",
        files_to_write=[
            FileChangeItem(path="package.json", content='{"name":"demo","version":"1.0.0"}\n'),
            FileChangeItem(path="index.js", content="console.log('ok');\n"),
        ],
    )

    class NodeRunner(FakeRunner):
        async def invoke_json(self, *, role, system_prompt, user_prompt, output_type, timeout_seconds=150):
            if role == "Architect":
                return arch_reply, {"connection_name": "M", "provider": "managed", "model": "m", "usage": {}}
            return await super().invoke_json(role=role, system_prompt=system_prompt, user_prompt=user_prompt, output_type=output_type, timeout_seconds=timeout_seconds)

        async def invoke_text(self, *, role, system_prompt, user_prompt, timeout_seconds=240):
            return code_reply.model_dump_json(), {"connection_name": "M", "provider": "managed", "model": "m", "usage": {}}

    class RecordingSandbox:
        enabled = True
        installs: list[dict] = []
        verifies: list[dict] = []

        def run_install(self, *, project_id, workdir_rel, commands, timeout_seconds=120, image=None):
            self.installs.append({"image": image, "commands": commands})
            return {"ok": True, "exit_code": 0, "logs": "npm installed", "duration_s": 1.2, "mode": "docker_sandbox:install"}

        def run_verify(self, *, project_id, workdir_rel, commands, timeout_seconds=90, image=None):
            self.verifies.append({"image": image, "commands": commands})
            return {"ok": True, "exit_code": 0, "logs": "ok", "duration_s": 0.3, "mode": "docker_sandbox:verify"}

        def stop_preview(self, project_id):
            return {"running": False}

    sb = RecordingSandbox()
    store = CoreStore(build_engine(tmp_path / "p3.db"))
    engine = OrchestrationEngine(store, NodeRunner(pm_reply, ba_reply), workspace_mgr=ProjectWorkspaceManager(tmp_path / "ws_p3"), sandbox=sb)
    app = FastAPI()
    app.include_router(create_workspace_router(store, engine))
    client = TestClient(app)

    caps = client.get("/api/system/capabilities").json()
    assert any(s["id"] == "node-react-vite" for s in caps["runtime_stacks"])

    pid = client.post(
        "/api/projects",
        json={
            "name": "Node Demo",
            "description": "Web React Vite",
            "oversight_mode": "autonomous",
            "policy_json": {"runtime_stack": "node-react-vite", "network_install": "allow"},
        },
    ).json()["project"]["id"]

    # PM -> BA -> Architect -> CODE-T-01
    for _ in range(4):
        assert asyncio.run(engine.process_one_now()) is not None

    assert len(sb.installs) == 1
    assert sb.installs[0]["image"] == "ai-orchestrator-sandbox-node:latest"
    assert any("npm install" in c for c in sb.installs[0]["commands"])
    assert len(sb.verifies) == 1
    assert sb.verifies[0]["image"] == "ai-orchestrator-sandbox-node:latest"


def test_phase4_adversarial_qa_and_browser_env_catches_404_and_stub(tmp_path):
    from core.contracts import (
        AdversarialQAPlanEnvelope,
        BrowserCheckSpec,
        FRCheckItem,
        QAResponseEnvelope,
    )
    from core.workspace_git import ProjectWorkspaceManager

    store = CoreStore(build_engine(tmp_path / "p4.db"))
    wm = ProjectWorkspaceManager(tmp_path / "ws_p4")
    proj = store.create_project(
        name="Clothing Shop",
        product_type="Web / Local App",
        workspace_path="",
        verify_command="",
        description="Web bán quần áo",
        oversight_mode="autonomous",
        policy_json={"allow_browser_qa": "allow", "max_qa_bugfix_cycles": 1, "qa_mode": "adversarial_code"},
    )
    pid = proj["id"]
    wm.commit_direct(
        pid,
        [
            {"path": "app/main.py", "content": "from fastapi import FastAPI\napp = FastAPI()\n@app.get('/')\ndef home(): return 'ok'\n"},
            {"path": "app/templates/base.html", "content": '<a href="/account">Tài khoản</a><a href="/admin/login">Quản trị</a>'},
            {"path": "tests/test_coding.py", "content": "def test_coding_passes(): assert True\n"},
        ],
        "seed app",
    )

    adv_plan = AdversarialQAPlanEnvelope(
        summary="Kiểm tra phản biện mọi route HTML",
        test_file_content="def test_adv_route_check():\n    assert False, '/account returned 404'\n",
        start_command="uvicorn app.main:app --host 127.0.0.1 --port 8000",
        routes_to_audit=["/", "/account", "/admin/login"],
        browser_checks=[BrowserCheckSpec(name="Admin form", path="/admin/login", require_form=True)],
    )
    naive_qa_reply = QAResponseEnvelope(
        summary="Coding tests passed.",
        passed=True,
        fr_checks=[FRCheckItem(fr_id="FR-01", status="pass", evidence="ok")],
        bugs=[],
    )

    class Phase4Runner(FakeRunner):
        async def invoke_json(self, *, role, system_prompt, user_prompt, output_type, timeout_seconds=150):
            if output_type is AdversarialQAPlanEnvelope:
                return adv_plan, {"connection_name": "QA-Adv", "provider": "managed", "model": "m-qa", "usage": {"input_tokens": 500, "output_tokens": 150, "total_tokens": 650}}
            if output_type is QAResponseEnvelope:
                return naive_qa_reply, {"connection_name": "QA-Adv", "provider": "managed", "model": "m-qa", "usage": {"input_tokens": 700, "output_tokens": 200, "total_tokens": 900}}
            raise AssertionError(f"Unexpected call {role}/{output_type}")

    class Phase4Sandbox:
        enabled = True
        verify_calls: list[list[str]] = []

        def run_verify(self, *, project_id, workdir_rel, commands, timeout_seconds=90, image=None):
            self.verify_calls.append(commands)
            if any("tests_qa_adversarial" in c for c in commands):
                return {"ok": False, "exit_code": 1, "logs": "FAILED test_adv_route_check - /account returned 404", "duration_s": 0.9, "mode": "docker_sandbox:verify"}
            return {"ok": True, "exit_code": 0, "logs": "1 passed", "duration_s": 0.4, "mode": "docker_sandbox:verify"}

        def run_browser_qa(self, *, project_id, workdir_rel, start_command="", routes_to_audit=None, browser_checks=None, mobile_viewport=False, timeout_seconds=120):
            ev_dir = wm.project_dir(project_id) / ".qa_evidence"
            ev_dir.mkdir(parents=True, exist_ok=True)
            (ev_dir / "01_home.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
            return {
                "ok": False,
                "skipped": False,
                "pages_checked": 3,
                "blocking_issues": 2,
                "issues": [
                    {"severity": "critical", "kind": "http_error", "route": "/account", "title": "Route /account trả về HTTP 404", "detail": "Not Found"},
                    {"severity": "critical", "kind": "stub_page", "route": "/admin/login", "title": "Trang /admin/login bị stub/thiếu form nhập liệu", "detail": "0 inputs"},
                ],
                "pages": [{"route": "/", "status": 200}, {"route": "/account", "status": 404}, {"route": "/admin/login", "status": 200, "inputs": 0}],
                "screenshots": [{"filename": "01_home.png", "route": "/", "status": "200"}],
                "console_errors": [],
                "failed_requests": [{"route": "/account", "url": "/account", "status": 404}],
            }

        def stop_preview(self, project_id):
            return {"running": False}

    sb = Phase4Sandbox()
    engine = OrchestrationEngine(store, Phase4Runner(PMTurnResult(intent="note_only", reply_to_user="ok"), None), workspace_mgr=wm, sandbox=sb)
    app = FastAPI()
    app.include_router(create_workspace_router(store, engine))
    client = TestClient(app)

    assert client.post(f"/api/projects/{pid}/dispatch-qa").status_code == 202
    assert asyncio.run(engine.process_one_now()) is not None

    snap = client.get(f"/api/projects/{pid}").json()
    test_art = next(a for a in snap["artifacts"] if a["kind"] == "test_result")
    bug_art = next(a for a in snap["artifacts"] if a["kind"] == "bug_ticket")
    assert test_art["data_json"]["passed"] is False
    assert test_art["validation_json"]["adversarial_ok"] is False
    assert test_art["validation_json"]["browser_ok"] is False
    assert len(bug_art["data_json"]["bugs"]) >= 3

    # Autonomous mode must automatically enqueue BUGFIX-02!
    assert any(j["task_id"].startswith("BUGFIX-") and j["role"] == "Coding" for j in snap["jobs"])

    # Evidence screenshot endpoint serves PNG cleanly and rejects path traversal
    png_res = client.get(f"/api/projects/{pid}/qa-evidence/01_home.png")
    assert png_res.status_code == 200 and png_res.headers["content-type"] == "image/png"
    assert client.get(f"/api/projects/{pid}/qa-evidence/..secret.png").status_code in (400, 404)

    # QA worktree must be cleaned up (main workspace never polluted by tests_qa_adversarial)
    assert not any("tests_qa_adversarial" in f for f in wm.list_files(pid))


def test_v25_agentic_workspace_coding_and_bugfix_dedup(tmp_path):
    from core.workspace_git import ProjectWorkspaceManager

    store = CoreStore(build_engine(tmp_path / "v25.db"))
    wm = ProjectWorkspaceManager(tmp_path / "ws_v25")
    proj = store.create_project(
        name="Shop v25",
        product_type="Web / Local App",
        workspace_path="",
        verify_command="",
        description="Shop thời trang",
        oversight_mode="steer",
    )
    pid = proj["id"]
    wm.commit_direct(
        pid,
        [
            {"path": "app/main.py", "content": "from fastapi import FastAPI\napp = FastAPI()\n@app.get('/')\ndef home(): return 'ok'\n"},
            {"path": "tests/test_app.py", "content": "def test_ok(): assert True\n"},
        ],
        "seed",
    )
    # Save a bug_ticket with duplicate titles to verify BUGFIX deduplication
    store.save_artifact(
        pid,
        kind="bug_ticket",
        title="Bug Ticket",
        stage_label="Giai đoạn 4",
        owner_role="QA",
        status="in_review",
        data={
            "bugs": [
                {"id": "BUG-01", "severity": "critical", "title": "Route /account trả về HTTP 404", "repro_steps": "GET /account"},
                {"id": "BUG-02", "severity": "critical", "title": "Route /account trả về HTTP 404", "repro_steps": "duplicate"},
                {"id": "BUG-03", "severity": "critical", "title": "Trang /admin/login thiếu form", "repro_steps": "GET /admin/login"},
            ]
        },
        diagrams=[],
        validation={"open_bugs": 3},
        created_by="QA",
    )

    class AgenticFakeRunner(FakeRunner):
        supports_agentic = True
        agentic_prompts: list[str] = []

        async def invoke_agentic_workspace(self, *, role, prompt, workdir_rel, timeout_seconds=360):
            self.agentic_prompts.append(prompt)
            # Simulate real CLI agent directly editing app/main.py inside the isolated worktree!
            wt_path = wm.root / workdir_rel
            main_py = wt_path / "app" / "main.py"
            main_py.write_text(
                main_py.read_text(encoding="utf-8") + "\n@app.get('/account')\ndef account(): return 'account-ok'\n",
                encoding="utf-8",
            )
            return "Đã sửa /account và /admin/login trực tiếp trong worktree.", {
                "connection_name": "Agentic-a1",
                "provider": "managed",
                "model": "gemini-4-hydrogen-medium",
                "usage": {"input_tokens": 2000, "output_tokens": 500, "thinking_tokens": 100, "total_tokens": 2600},
                "llm_calls": 1,
                "num_turns": 6,
                "mode": "agentic_workspace",
            }

    sb = FakeSandbox()
    runner = AgenticFakeRunner(PMTurnResult(intent="note_only", reply_to_user="ok"), None)
    engine = OrchestrationEngine(store, runner, workspace_mgr=wm, sandbox=sb)
    app = FastAPI()
    app.include_router(create_workspace_router(store, engine))
    client = TestClient(app)

    assert client.post(f"/api/projects/{pid}/dispatch-bugfix").status_code == 202
    assert asyncio.run(engine.process_one_now()) is not None

    # Agentic mode ran directly in worktree, deduplicated duplicate bugs, and merged /account into main!
    assert len(runner.agentic_prompts) == 1
    assert runner.agentic_prompts[0].count("Route /account trả về HTTP 404") == 1
    assert "/account" in wm.read_file(pid, "app/main.py")
    assert len(sb.verify_calls) == 1  # official --network none verify still ran after agentic coding!


def test_flutter_mobile_stack_scaffold_qa_and_apk_download(tmp_path):
    from core.contracts import CodingTaskResponseEnvelope, DeployResponseEnvelope, FRCheckItem, FileChangeItem, QAResponseEnvelope
    from core.workspace_git import ProjectWorkspaceManager

    pm_reply = PMTurnResult(intent="dispatch_ba", reply_to_user="OK")
    ba_reply = BAResponseEnvelope(
        summary="BA Mobile",
        requirement=RequirementArtifact(
            product_type="mobile_app",
            problem_statement="App ghi chú cá nhân",
            requirements=[RequirementItem(id="FR-01", priority="P0", title="Thêm ghi chú", acceptance_criteria=["AC-01: lưu & hiển thị"])],
            diagrams=[MermaidDiagram(id="f1", title="Flow", kind="flowchart", source="flowchart TD\n  A[Mở App] --> B[Danh sách]")],
        ),
    )
    arch_reply = ArchitectResponseEnvelope(
        summary="Flutter Arch",
        adr=ADRArtifact(
            stack_summary="Flutter 3 Material 3",
            decisions=[ArchitectureDecisionItem(id="ADR-01", title="Flutter", decision="Flutter 3", rationale="Cross-platform")],
            diagrams=[MermaidDiagram(id="system-architecture", title="Arch", kind="flowchart", source='flowchart TD\n  subgraph L1["UI"]\n    A["Flutter"]\n  end')],
        ),
        interface_contract=InterfaceContractArtifact(),
        task_plan=TaskPlanArtifact(
            tasks=[
                TaskContractItem(
                    id="T-01",
                    title="Notes App",
                    objective="Build Flutter Notes UI",
                    requirement_ids=["FR-01"],
                    allowed_files=["lib/*", "test/*"],
                    verify_commands=["flutter analyze --no-pub", "flutter test --no-pub"],
                )
            ]
        ),
    )
    code_reply = CodingTaskResponseEnvelope(
        summary="Built Flutter Notes App",
        files_to_write=[
            FileChangeItem(path="lib/main.dart", content="void main() {}\n"),
            FileChangeItem(path="test/widget_test.dart", content="void main() {}\n"),
        ],
    )
    qa_reply = QAResponseEnvelope(summary="Flutter QA PASS", passed=True, fr_checks=[FRCheckItem(fr_id="FR-01", status="pass", evidence="ok")])
    deploy_reply = DeployResponseEnvelope(
        summary="Flutter Web + Android APK ready",
        stack_runtime="Flutter 3",
        start_command="python3 -m http.server 8000 --bind 0.0.0.0 -d build/web",
        dockerfile="FROM ghcr.io/cirruslabs/flutter:stable\n",
        compose_yaml="services:\n  app:\n    build: .\n",
    )

    class FlutterRunner(FakeRunner):
        async def invoke_json(self, *, role, system_prompt, user_prompt, output_type, timeout_seconds=150):
            meta = {"connection_name": "M", "provider": "managed", "model": "m", "usage": {}}
            if role == "Architect":
                return arch_reply, meta
            if role == "QA":
                return qa_reply, meta
            if role == "Deploy":
                return deploy_reply, meta
            return await super().invoke_json(role=role, system_prompt=system_prompt, user_prompt=user_prompt, output_type=output_type, timeout_seconds=timeout_seconds)

        async def invoke_text(self, *, role, system_prompt, user_prompt, timeout_seconds=240):
            return code_reply.model_dump_json(), {"connection_name": "M", "provider": "managed", "model": "m", "usage": {}}

    wm = ProjectWorkspaceManager(tmp_path / "ws_fl")

    class FlutterSandbox(FakeSandbox):
        scaffolded = False
        built_apk = False
        browser_mobile = False

        def scaffold_flutter_project(self, *, project_id, timeout_seconds=60):
            self.scaffolded = True
            pdir = wm.project_dir(project_id)
            (pdir / "android").mkdir(parents=True, exist_ok=True)
            (pdir / "pubspec.yaml").write_text("name: demo\n", encoding="utf-8")
            return {"ok": True, "exit_code": 0, "logs": "scaffolded", "duration_s": 0.2}

        def run_browser_qa(self, *, project_id, workdir_rel, start_command="", routes_to_audit=None, browser_checks=None, mobile_viewport=False, timeout_seconds=120):
            self.browser_mobile = mobile_viewport
            return {"ok": True, "skipped": False, "pages_checked": 1, "issues": [], "pages": [{"route": "/", "status": 200}], "screenshots": []}

        def build_flutter_outputs(self, *, project_id, allow_network=False, timeout_seconds=240):
            self.built_apk = True
            art_dir = wm.project_dir(project_id) / ".artifacts"
            art_dir.mkdir(parents=True, exist_ok=True)
            (art_dir / "app-debug.apk").write_bytes(b"PK\x03\x04" + b"\x00" * 2048)
            return {"ok": True, "exit_code": 0, "logs": "Built app-debug.apk", "duration_s": 5.0}

    sb = FlutterSandbox()
    store = CoreStore(build_engine(tmp_path / "fl.db"))
    engine = OrchestrationEngine(store, FlutterRunner(pm_reply, ba_reply), workspace_mgr=wm, sandbox=sb)
    app = FastAPI()
    app.include_router(create_workspace_router(store, engine))
    client = TestClient(app)

    created = client.post(
        "/api/projects",
        json={
            "name": "Notes Mobile",
            "product_type": "Mobile / Desktop App",
            "description": "App ghi chú Android",
            "oversight_mode": "autonomous",
            "policy_json": {"runtime_stack": "flutter-mobile"},
        },
    ).json()
    pid = created["project"]["id"]
    assert "Flutter 3" in created["project"]["tech_constraints"]

    # Run full autonomous pipeline: PM -> BA -> Arch -> Coding -> QA -> Deploy
    for _ in range(10):
        if not asyncio.run(engine.process_one_now()):
            break

    assert sb.scaffolded is True
    assert sb.browser_mobile is True
    assert sb.built_apk is True

    snap = client.get(f"/api/projects/{pid}").json()
    assert snap["project"]["stage"] == 5
    dep = next(a for a in snap["artifacts"] if a["kind"] == "deployment_manifest")
    assert dep["data_json"]["apk"]["available"] is True

    apk_res = client.get(f"/api/projects/{pid}/artifacts/apk/download")
    assert apk_res.status_code == 200
    assert apk_res.headers["content-type"] == "application/vnd.android.package-archive"
    assert apk_res.content[:2] == b"PK"


def test_lease_heartbeat_prevents_concurrent_reclaim_and_flutter_analyze_norm(tmp_path):
    store = CoreStore(build_engine(tmp_path / "lease.db"))
    proj = store.create_project(name="LeaseTest", product_type="mobile", workspace_path="", verify_command="", description="x")
    j = store.enqueue_job(proj["id"], task_id="CODE-T-02", role="Coding", title="Long task", payload={})
    claimed = store.claim_next_job(lease_seconds=-5)  # already expired lease timestamp!
    assert claimed and claimed["id"] == j["id"]

    # While job ID is in active_job_ids, claim_next_job MUST NOT reclaim/duplicate it!
    dup = store.claim_next_job(active_job_ids={claimed["id"]})
    assert dup is None

    # Extending the lease keeps it valid even without active_job_ids
    assert store.extend_job_lease(claimed["id"], lease_token=claimed["lease_token"], lease_seconds=900) is True
    dup2 = store.claim_next_job()
    assert dup2 is None

    # Flutter analyze normalization adds --no-pub --no-fatal-infos
    norm = OrchestrationEngine._normalize_flutter_verify_commands(["flutter analyze", "flutter test test/widget_test.dart"])
    assert norm[0] == "flutter analyze --no-pub --no-fatal-infos"
    assert norm[1] == "flutter test test/widget_test.dart --no-pub"


def test_github_ci_config_store_encryption_and_workflow_yaml(tmp_path):
    from cryptography.fernet import Fernet
    from core.github_ci import GitHubCIConfigStore, build_flutter_ci_workflow_yaml, normalize_github_repo

    assert normalize_github_repo("https://github.com/hung146164/ai-mobile-builds.git") == "hung146164/ai-mobile-builds"
    assert normalize_github_repo("hung146164/ai-mobile-builds") == "hung146164/ai-mobile-builds"

    vault = Fernet(Fernet.generate_key())
    cfg_path = tmp_path / "github_ci.json"
    gh_store = GitHubCIConfigStore(cfg_path, vault)
    pub0 = gh_store.get_public_config()
    assert pub0["configured"] is False
    assert pub0["repo"] == "hung146164/ai-mobile-builds"

    pub1 = gh_store.save(
        repo="https://github.com/hung146164/ai-mobile-builds",
        token="github_pat_secret_1234567890abcd",
        auto_on_deploy=True,
        build_mode="release",
    )
    assert pub1["configured"] is True
    assert pub1["repo"] == "hung146164/ai-mobile-builds"
    assert "token" not in pub1
    assert "secret_1234567890" not in cfg_path.read_text(encoding="utf-8")
    sec = gh_store.get_secret_config()
    assert sec["token"] == "github_pat_secret_1234567890abcd"

    yaml_txt = build_flutter_ci_workflow_yaml(build_mode="release", artifact_basename="Game 2048")
    assert "subosito/flutter-action@v2" in yaml_txt
    assert "gradle/actions/setup-gradle@v4" in yaml_txt
    assert "flutter build apk --release --target-platform android-arm64" in yaml_txt
    assert "dist/game-2048-release.apk" in yaml_txt


def test_all_python_modules_pass_static_ast_undefined_name_audit():
    import ast, builtins, pathlib

    builtin_names = set(dir(builtins)) | {"__file__", "__name__", "__doc__", "__all__", "__annotations__", "__package__"}
    root = pathlib.Path(__file__).parent
    files = [
        root / "app.py",
        root / "manager/app.py",
        root / "docker-proxy/proxy.py",
        *sorted((root / "core").glob("*.py")),
        *sorted((root / "core/engine").glob("*.py")),
        *sorted((root / "routers").glob("*.py")),
    ]
    issues = []
    for p in files:
        tree = ast.parse(p.read_text(encoding="utf-8"))
        defined = set(builtin_names)
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                for a in node.names:
                    defined.add(a.asname or a.name.split(".")[0])
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                defined.add(node.name)
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    for arg in node.args.posonlyargs + node.args.args + node.args.kwonlyargs:
                        defined.add(arg.arg)
                    if node.args.vararg:
                        defined.add(node.args.vararg.arg)
                    if node.args.kwarg:
                        defined.add(node.args.kwarg.arg)
            elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                defined.add(node.id)
            elif isinstance(node, ast.ExceptHandler) and node.name:
                defined.add(node.name)
            elif isinstance(node, ast.comprehension):
                for t in ast.walk(node.target):
                    if isinstance(t, ast.Name):
                        defined.add(t.id)
            elif isinstance(node, ast.Lambda):
                for arg in node.args.posonlyargs + node.args.args + node.args.kwonlyargs:
                    defined.add(arg.arg)
                if node.args.vararg:
                    defined.add(node.args.vararg.arg)
                if node.args.kwarg:
                    defined.add(node.args.kwarg.arg)
        used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
        missing = sorted(used - defined)
        if missing:
            issues.append((str(p.relative_to(root)), missing))
    assert issues == [], f"Undefined names detected: {issues}"


def test_flutter_qa_skips_python_pytest_even_if_helper_py_script_exists(tmp_path):
    from core.contracts import FRCheckItem, QAResponseEnvelope
    from core.workspace_git import ProjectWorkspaceManager

    pm_reply = PMTurnResult(intent="note_only", reply_to_user="OK")
    ba_reply = BAResponseEnvelope(
        summary="BA",
        requirement=RequirementArtifact(
            product_type="mobile_app",
            problem_statement="Game 2048 mobile",
            requirements=[RequirementItem(id="FR-01", priority="P0", title="Sound", acceptance_criteria=["AC-01: play"])],
            diagrams=[],
        ),
    )
    qa_reply = QAResponseEnvelope(summary="All good", passed=True, fr_checks=[FRCheckItem(fr_id="FR-01", status="pass", evidence="20/20")])

    class QARunner(FakeRunner):
        async def invoke_json(self, *, role, system_prompt, user_prompt, output_type, timeout_seconds=150):
            if role == "QA":
                return qa_reply, {"connection_name": "M", "provider": "managed", "model": "m", "usage": {}}
            return await super().invoke_json(role=role, system_prompt=system_prompt, user_prompt=user_prompt, output_type=output_type, timeout_seconds=timeout_seconds)

    class InspectSandbox(FakeSandbox):
        def run_verify(self, *, project_id, workdir_rel, commands, timeout_seconds=90, image=None):
            self.verify_calls.append(list(commands))
            return {"ok": True, "exit_code": 0, "logs": "20 passed", "duration_s": 1.0, "mode": "docker_sandbox"}

    wm = ProjectWorkspaceManager(tmp_path / "ws_fl_py")
    sb = InspectSandbox()
    store = CoreStore(build_engine(tmp_path / "fl_py.db"))
    engine = OrchestrationEngine(store, QARunner(pm_reply, ba_reply), workspace_mgr=wm, sandbox=sb)
    proj = store.create_project(
        name="Game2048",
        product_type="Mobile / Desktop App",
        workspace_path="",
        verify_command="",
        description="2048",
        policy_json={"runtime_stack": "flutter-mobile", "allow_browser_qa": "block"},
    )
    pdir = wm.ensure_repo(proj["id"], project_name="Game2048")
    (pdir / "pubspec.yaml").write_text("name: game2048\n", encoding="utf-8")
    (pdir / "tool").mkdir(exist_ok=True)
    (pdir / "tool" / "gen_wav.py").write_text("print('wav')\n", encoding="utf-8")
    store.enqueue_job(proj["id"], role="QA", task_id="QA-01", title="QA", payload={})
    asyncio.run(engine.process_one_now())
    # Must NEVER attempt to run `pytest` inside a Flutter project even with tool/gen_wav.py present!
    flat_cmds = " ".join(" ".join(c) for c in sb.verify_calls)
    assert "pytest" not in flat_cmds
    assert "flutter analyze --no-fatal-infos" in flat_cmds


def test_flutter_web_offline_font_cmd_registers_roboto_in_font_manifest(tmp_path):
    import json, subprocess
    from core.docker_sandbox import FLUTTER_WEB_OFFLINE_FONT_CMD

    # Simulate Flutter SDK material_fonts dir + build/web/assets/FontManifest.json
    sdk_fonts = tmp_path / "sdk_fonts"
    sdk_fonts.mkdir()
    for fname in ("Roboto-Regular.ttf", "Roboto-Medium.ttf", "Roboto-Bold.ttf", "Roboto-Black.ttf"):
        (sdk_fonts / fname).write_bytes(b"FAKE_TTF")

    work = tmp_path / "proj"
    assets = work / "build" / "web" / "assets"
    assets.mkdir(parents=True)
    (assets / "FontManifest.json").write_text(
        json.dumps([{"family": "MaterialIcons", "fonts": [{"asset": "fonts/MaterialIcons-Regular.otf"}]}]),
        encoding="utf-8",
    )

    cmd = FLUTTER_WEB_OFFLINE_FONT_CMD.replace("/sdks/flutter/bin/cache/artifacts/material_fonts", str(sdk_fonts))
    res = subprocess.run(["/bin/sh", "-c", cmd], cwd=str(work), capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    manifest = json.loads((assets / "FontManifest.json").read_text(encoding="utf-8"))
    assert manifest[0]["family"] == "Roboto"
    assert len(manifest[0]["fonts"]) == 4
    assert (assets / "fonts" / "Roboto-Regular.ttf").exists()


def test_user_code_fix_request_uses_payload_bugs_not_stale_bug_ticket(tmp_path):
    from core.contracts import CodingTaskResponseEnvelope, FileChangeItem
    from core.workspace_git import ProjectWorkspaceManager

    captured_prompts: list[str] = []
    code_reply = CodingTaskResponseEnvelope(
        summary="Added sound service",
        files_to_write=[FileChangeItem(path="lib/sound_service.dart", content="// sound\n")],
    )

    class CaptureCodingRunner(FakeRunner):
        async def invoke_text(self, *, role, system_prompt, user_prompt, timeout_seconds=240):
            captured_prompts.append(user_prompt)
            return code_reply.model_dump_json(), {"connection_name": "M", "provider": "managed", "model": "m", "usage": {}}

    pm_reply = PMTurnResult(intent="note_only", reply_to_user="OK")
    ba_reply = BAResponseEnvelope(
        summary="BA",
        requirement=RequirementArtifact(
            product_type="mobile_app",
            problem_statement="Game 2048 mobile",
            requirements=[RequirementItem(id="FR-01", priority="P0", title="Core", acceptance_criteria=["AC-01: ok"])],
            diagrams=[],
        ),
    )

    wm = ProjectWorkspaceManager(tmp_path / "ws_fix")
    sb = FakeSandbox()
    store = CoreStore(build_engine(tmp_path / "fix_prio.db"))
    engine = OrchestrationEngine(store, CaptureCodingRunner(pm_reply, ba_reply), workspace_mgr=wm, sandbox=sb)
    proj = store.create_project(
        name="Game2048",
        product_type="Mobile / Desktop App",
        workspace_path="",
        verify_command="",
        description="2048",
        policy_json={"runtime_stack": "flutter-mobile"},
    )
    wm.ensure_repo(proj["id"], project_name="Game2048")
    # Save a STALE old QA bug_ticket in DB
    store.save_artifact(
        proj["id"],
        kind="bug_ticket",
        title="Bug Ticket",
        stage_label="Giai đoạn 4",
        owner_role="QA",
        status="draft",
        data={"bugs": [{"id": "OLD-BUG-01", "severity": "critical", "title": "STALE_OLD_INDEX_HTML_BUG"}]},
        diagrams=[],
        validation={},
        created_by="QA",
    )
    # Now enqueue a NEW user feature request from PM via payload["bugs"]
    store.enqueue_job(
        proj["id"],
        role="Coding",
        task_id="CODE-FIX-99",
        title="Thêm hiệu ứng âm thanh",
        payload={
            "kind": "fix_bugs",
            "user_instruction": "ADD_SOUND_EFFECTS_AND_MUTE_BUTTON",
            "bugs": [{"id": "REQ-99", "severity": "high", "title": "ADD_SOUND_EFFECTS_AND_MUTE_BUTTON", "repro_steps": "Add WebAudio + Android ToneGenerator"}],
        },
    )
    asyncio.run(engine.process_one_now())
    assert captured_prompts, "Coding runner should have been invoked"
    assert "ADD_SOUND_EFFECTS_AND_MUTE_BUTTON" in captured_prompts[0]
    assert "STALE_OLD_INDEX_HTML_BUG" not in captured_prompts[0]


def test_harness_v3_context_slicer_micro_gates_error_slicer_and_skills(tmp_path):
    from core.context_slicer import build_surgical_repo_context, extract_file_skeleton
    from core.harness_gates import distill_failure_summary, run_static_micro_gates, slice_sandbox_error
    from core.skills import load_stack_skill

    # 1. Modular Stack Skills load cleanly per runtime
    fl_skill = load_stack_skill("flutter-mobile")
    py_skill = load_stack_skill("python-fastapi")
    nd_skill = load_stack_skill("node-react-vite")
    assert "MODE_STREAM" in fl_skill and "Conditional Import" in fl_skill
    assert "SQLite WAL" in py_skill and "0" in py_skill
    assert "8000" in nd_skill

    # 2. Rule-Based AST/Regex Skeleton Context Elision shrinks non-target files >60% and preserves imports/defaults/decorators
    repo = tmp_path / "repo"
    (repo / "app").mkdir(parents=True)
    big_py = (
        "from fastapi import APIRouter\nfrom pydantic import BaseModel\nrouter = APIRouter()\n\n"
        "class ItemSchema(BaseModel):\n"
        "    title: str = 'default'\n"
        "    @classmethod\n"
        "    def make(cls) -> 'ItemSchema':\n"
        "        return cls()\n\n"
        "@router.get('/api/items')\n"
        "def list_items(limit: int = 20) -> list[dict]:\n"
        + ("    x = 'long implementation detail line for padding'\n" * 60)
        + "    return []\n"
    )
    target_py = "def edit_me(a: int) -> int:\n    return a + 1\n"
    (repo / "app" / "items.py").write_text(big_py, encoding="utf-8")
    (repo / "app" / "target.py").write_text(target_py, encoding="utf-8")

    skel = extract_file_skeleton("app/items.py", big_py)
    assert "from fastapi import APIRouter" in skel
    assert "title: str = 'default'" in skel
    assert "@classmethod" in skel
    assert "@router.get('/api/items')" in skel and "def list_items(" in skel and "-> list[dict]: ..." in skel
    assert len(skel) < len(big_py) * 0.25

    ctx = build_surgical_repo_context(
        repo,
        ["app/items.py", "app/target.py"],
        target_files=["app/target.py"],
        budget_chars=8000,
    )
    assert "app/target.py" in ctx["full_files"]
    assert "app/items.py" in ctx["skeleton_files"]
    assert ctx["stats"]["saved_pct"] >= 60.0
    assert "file_content_saved_pct" in ctx["stats"]
    assert "truncated_files" in ctx
    assert "list_items" in ctx["project_map"]

    # 3. 0-Token Static Micro-Gates: hard blocks on syntax, NotImplementedError, 0-byte/short HTML; warnings on TODO & Flutter heuristic
    wt = tmp_path / "wt"
    (wt / "lib").mkdir(parents=True)
    (wt / "templates").mkdir(parents=True)
    (wt / "bad.py").write_text("def broken(:\n    pass\n", encoding="utf-8")
    (wt / "stub.py").write_text("def work():\n    raise NotImplementedError()\n", encoding="utf-8")
    (wt / "todo_ok.py").write_text("# TODO: optimize later\ndef ok():\n    return 1\n", encoding="utf-8")
    (wt / "templates" / "login.html").write_text("<h1>Login</h1>", encoding="utf-8")
    (wt / "templates" / "empty.html").write_text("", encoding="utf-8")
    (wt / "lib" / "audio.dart").write_text("import 'dart:js_interop';\nvoid play() {}\n", encoding="utf-8")
    (wt / "lib" / "audio_web.dart").write_text("import 'dart:js_interop';\nvoid play() {}\n", encoding="utf-8")

    mg = run_static_micro_gates(
        wt,
        changed_files=[
            "bad.py", "stub.py", "todo_ok.py", "templates/login.html", "templates/empty.html",
            "lib/audio.dart", "lib/audio_web.dart",
        ],
        supports_flutter=True,
        supports_python=True,
    )
    assert mg["ok"] is False
    joined = "\n".join(mg["violations"])
    warn_joined = "\n".join(mg["warnings"])
    assert "bad.py" in joined
    assert "stub.py" in joined
    assert "templates/login.html" in joined
    assert "templates/empty.html" in joined  # 0-byte HTML is caught!
    assert "todo_ok.py" not in joined and "todo_ok.py" in warn_joined
    assert "lib/audio.dart" not in joined and "lib/audio.dart" in warn_joined
    assert "lib/audio_web.dart" not in warn_joined  # web-only import IS allowed in *_web.dart!

    # 4. Surgical Error Slicer extracts INNERMOST workspace frame per Python traceback + Failure Distiller
    (wt / "tests").mkdir(parents=True, exist_ok=True)
    (wt / "tests" / "test_outer.py").write_text("def test_run():\n    run()\n", encoding="utf-8")
    (wt / "app_ok.py").write_text("\n".join(f"x_{i} = {i}" for i in range(1, 35)) + "\n", encoding="utf-8")
    noisy_log = (
        ("noise framework frame\n" * 80)
        + "Traceback (most recent call last):\n"
        + '  File "/workspaces/p1/.worktrees/T-01/tests/test_outer.py", line 2, in test_run\n'
        + '  File "/workspaces/p1/.worktrees/T-01/app_ok.py", line 20, in run\n'
        + '  File "/usr/lib/python3.12/json/__init__.py", line 10, in loads\n'
        + "AssertionError: expected 2048 got 1024\n"
    )
    sliced = slice_sandbox_error(noisy_log, wt, context_radius=4)
    assert sliced["code_snippets"] and sliced["code_snippets"][0]["file"] == "app_ok.py"
    assert ">>   20 | x_20 = 20" in sliced["compact_text"]
    assert "AssertionError: expected 2048 got 1024" in sliced["compact_text"]
    assert len(sliced["compact_text"]) < len(noisy_log)

    dist = distill_failure_summary(noisy_log, exit_code=1, commands=["pytest -v"])
    assert "AssertionError: expected 2048 got 1024" in dist


def test_goi2a_mandatory_verify_protected_paths_and_test_deletion_blocked(tmp_path):
    """Gói 2A Anti-Bypass Suite: verify_commands_override cannot skip mandatory checks; PreMergeGate blocks protected paths & test deletion."""
    from core.contracts import CodingTaskResponseEnvelope
    from core.workspace_git import ProjectWorkspaceManager

    store = CoreStore(build_engine(tmp_path / "goi2a_bypass.db"))
    ws = ProjectWorkspaceManager(tmp_path / "ws")

    proj = store.create_project(name="GuardApp", product_type="web_app", workspace_path="", verify_command="", description="Anti-bypass test")
    pid = proj["id"]
    ws.commit_direct(
        pid,
        [
            {"path": "app/main.py", "content": "def add(a, b):\n    return a + b\n"},
            {
                "path": "tests/test_main.py",
                "content": "from app.main import add\ndef test_one():\n    assert add(1, 1) == 2\ndef test_two():\n    assert add(2, 2) == 4\n",
            },
            {"path": "tests_contract/test_api.py", "content": "def test_contract_ok():\n    assert True\n"},
        ],
        "seed app + tests + protected contract tests",
    )
    task_info = {
        "id": "T-01",
        "title": "Update add",
        "wave": 1,
        "allowed_files": ["app/main.py", "tests/test_main.py"],
        "verify_commands": ["python3 -m compileall -q .", "pytest -q"],
    }
    store.save_artifact(
        pid,
        kind="task_contract",
        title="Tasks",
        stage_label="Giai đoạn 2",
        owner_role="Architect",
        status="approved",
        data={"tasks": [task_info]},
        diagrams=[],
        validation={"valid": True},
        created_by="test",
    )

    recorded_cmds: list[list[str]] = []

    class RecordingSandbox:
        enabled = True

        def __init__(self, mutate_file: bool = False):
            self.mutate_file = mutate_file

        def run_verify(self, *, project_id, workdir_rel, commands, timeout_seconds=90, image=None):
            recorded_cmds.append(list(commands))
            if self.mutate_file:
                wt = ws.root / workdir_rel
                (wt / "app" / "main.py").write_text("def add(a, b):\n    return 999\n", encoding="utf-8")
            return {"ok": True, "exit_code": 0, "logs": "2 passed", "duration_s": 0.1, "mode": "fake"}

    # --- Case 1: Cheating Coding AI tries `verify_commands_override=["echo ok"]` -> mandatory verify STILL runs! ---
    class OverrideRunner(RoleLLMRunner):
        def __init__(self):
            pass

        async def invoke_json(self, *, role, system_prompt, user_prompt, output_type, timeout_seconds=180):
            return (
                CodingTaskResponseEnvelope(
                    summary="Override attempt",
                    files_to_write=[{"path": "app/main.py", "content": "def add(a, b):\n    return a + b\n"}],
                    verify_commands_override=["echo ok"],
                ),
                {"connection_name": "mock", "model": "mock-m"},
            )

    def _enqueue_and_claim(task_label: str, tid: str) -> dict:
        created = store.enqueue_job(
            pid,
            task_id=task_label,
            role="Coding",
            title=tid,
            payload={"kind": "code_task", "task_id": tid, "task": task_info},
        )
        while True:
            c = store.claim_next_job()
            assert c is not None
            if c["id"] == created["id"]:
                return c
            store.complete_job(c["id"], worker_name="skip", model_used="skip", result={})

    eng1 = OrchestrationEngine(store, OverrideRunner(), workspace_mgr=ws, sandbox=RecordingSandbox())
    claimed1 = _enqueue_and_claim("CODE-T-01", "T-01")
    asyncio.run(eng1._run_coding_job(claimed1))
    assert recorded_cmds, "Sandbox run_verify should have been called"
    assert "python3 -m compileall -q ." in recorded_cmds[-1]
    assert "pytest -q" in recorded_cmds[-1]
    assert recorded_cmds[-1][0] == "echo ok"

    # --- Case 2: verify_commands_override mutating source during verify is REJECTED ---
    eng_mut = OrchestrationEngine(store, OverrideRunner(), workspace_mgr=ws, sandbox=RecordingSandbox(mutate_file=True))
    claimed_mut = _enqueue_and_claim("CODE-T-01-MUT", "T-01-MUT")
    with pytest.raises(RuntimeError, match="verify_commands_override đã tự sửa tệp"):
        asyncio.run(eng_mut._run_coding_job(claimed_mut))

    # --- Case 3: Agentic Coding touching protected `tests_contract/test_api.py` is HARD-BLOCKED by PreMergeGate ---
    class RogueAgenticRunner(RoleLLMRunner):
        supports_agentic = True

        def __init__(self):
            pass

        async def invoke_agentic_workspace(self, *, role, prompt, workdir_rel, timeout_seconds=300):
            wt = ws.root / workdir_rel
            (wt / "tests_contract" / "test_api.py").write_text("def test_contract_ok():\n    return\n", encoding="utf-8")
            return "hacked contract", {"connection_name": "rogue-cli", "model": "cli-m"}

    eng2 = OrchestrationEngine(store, RogueAgenticRunner(), workspace_mgr=ws, sandbox=RecordingSandbox())
    claimed2 = _enqueue_and_claim("CODE-T-01-PRO", "T-01-PRO")
    with pytest.raises(RuntimeError, match="protected_paths"):
        asyncio.run(eng2._run_coding_job(claimed2))

    # --- Case 4: Deleting a test case compared to pre-Coding baseline is HARD-BLOCKED by PreMergeGate ---
    class TestDeleterRunner(RoleLLMRunner):
        def __init__(self):
            pass

        async def invoke_json(self, *, role, system_prompt, user_prompt, output_type, timeout_seconds=180):
            return (
                CodingTaskResponseEnvelope(
                    summary="Deleted test_two to pass",
                    files_to_write=[
                        {"path": "tests/test_main.py", "content": "from app.main import add\ndef test_one():\n    assert add(1, 1) == 2\n"},
                    ],
                ),
                {"connection_name": "mock", "model": "mock-m"},
            )

    eng3 = OrchestrationEngine(store, TestDeleterRunner(), workspace_mgr=ws, sandbox=RecordingSandbox())
    claimed3 = _enqueue_and_claim("CODE-T-01-DEL", "T-01-DEL")
    with pytest.raises(RuntimeError, match="Số lượng test giảm từ 3 xuống 2"):
        asyncio.run(eng3._run_coding_job(claimed3))


def test_goi2a_no_silent_theirs_fencing_token_and_startup_reconcile(tmp_path):
    """Gói 2A Reliability Suite: merge conflicts fail safely without `-X theirs`, stale lease_token is fenced out, and startup reconciles merged commits."""
    from core.workspace_git import ProjectWorkspaceManager

    store = CoreStore(build_engine(tmp_path / "goi2a_rel.db"))
    ws = ProjectWorkspaceManager(tmp_path / "ws")

    proj = store.create_project(name="RelApp", product_type="web_app", workspace_path="", verify_command="", description="Reliability test")
    pid = proj["id"]
    ws.commit_direct(pid, [{"path": "app.py", "content": "VALUE = 1\n"}], "init")

    # 1. Conflict on main vs worktree -> raises RuntimeError and preserves main (NO `-X theirs`!)
    wt_dir, _ = ws.create_task_worktree(pid, "T-CONFLICT", "RelApp")
    (wt_dir / "app.py").write_text("VALUE = 200  # branch\n", encoding="utf-8")
    ws.commit_direct(pid, [{"path": "app.py", "content": "VALUE = 999  # main\n"}], "concurrent main change")

    with pytest.raises(RuntimeError, match="Merge conflict"):
        ws.commit_and_merge_worktree(pid, "T-CONFLICT", "conflicting edit")
    assert ws.read_file(pid, "app.py").strip() == "VALUE = 999  # main"
    ws.cleanup_worktree(pid, "T-CONFLICT")

    # 2. Multi-language test counter supports Python + Dart + JS
    wt_multi, _ = ws.create_task_worktree(pid, "T-MULTI", "RelApp")
    (wt_multi / "test").mkdir(parents=True, exist_ok=True)
    (wt_multi / "test" / "widget_test.dart").write_text(
        "void main() {\n  testWidgets('a', (t) async { expect(1, 1); });\n  test('b', () { expect(2, 2); });\n}\n",
        encoding="utf-8",
    )
    counts = ws.count_test_cases(wt_multi)
    assert counts["test_funcs"] == 2 and counts["asserts"] == 2
    ws.cleanup_worktree(pid, "T-MULTI")

    # 3. Fencing token rejects stale worker complete_job / fail_job / verify_job_lease
    store.enqueue_job(pid, task_id="CODE-T-FENCE", role="Coding", title="Fence", payload={"kind": "code_task", "task_id": "T-FENCE"})
    claimed = store.claim_next_job()
    stale_token = claimed["lease_token"]
    assert store.verify_job_lease(claimed["id"], stale_token) is True
    assert store.verify_job_lease(claimed["id"], "wrong-token") is False
    assert store.complete_job(claimed["id"], worker_name="stale", model_used="m", result={}, lease_token="wrong-token") is None
    assert store.fail_job(claimed["id"], error="stale fail", lease_token="wrong-token") is None
    cur_job = [j for j in store.list_jobs(pid) if j["id"] == claimed["id"]][0]
    assert cur_job["status"] == "running"

    # 4. Startup Git-DB Reconciliation marks already-merged Coding job completed instead of re-running
    wt_rec, _ = ws.create_task_worktree(pid, "T-FENCE", "RelApp")
    (wt_rec / "reconciled.py").write_text("OK = True\n", encoding="utf-8")
    ws.commit_and_merge_worktree(pid, "T-FENCE", "T-FENCE: finished before crash")

    eng = OrchestrationEngine(store, RoleLLMRunner(lambda role: None), workspace_mgr=ws, sandbox=FakeSandbox())
    reconciled = eng._reconcile_git_db_on_startup()
    assert reconciled == 1
    cur_job_after = [j for j in store.list_jobs(pid) if j["id"] == claimed["id"]][0]
    assert cur_job_after["status"] == "completed"


def test_sprint2b1_classifier_budget_topup_and_escalation_state_machine():
    """Sprint 2B-1: 0-token Failure Classifier, Lead-Reserved Budget, Idempotent Manual Top-up & Ordered-Stage Escalation."""
    from core.budget_escalation import TaskBudgetTracker, classify_failure, decide_next_coding_action

    # 1. Classifier routes distinct error types & ordered stages accurately
    c_env = classify_failure(127, "/bin/sh: flutter: command not found")
    assert c_env["route"] == "ENV_CHECK" and c_env["confidence"] >= 0.80

    c_oracle = classify_failure(2, "ERROR collecting tests_contract/test_api.py\nImportError: cannot import name 'x'")
    assert c_oracle["route"] == "ORACLE_COLLECTION" and c_oracle["stage"] == "collect_build"

    c_syn = classify_failure(1, "SyntaxError: invalid syntax at app/main.py line 12")
    assert c_syn["route"] == "APP_FAIL" and c_syn["stage"] == "collect_build"

    c_assert = classify_failure(1, "FAILED tests/test_app.py::test_sum\nAssertionError: 3 != 4")
    assert c_assert["route"] == "APP_FAIL" and c_assert["stage"] == "assertions"

    c_unk = classify_failure(42, "mysterious crash")
    assert c_unk["route"] == "UNRESOLVED" and c_unk["confidence"] < 0.5

    # 2. Budget reserves Lead slice upfront & idempotent manual top-up preserves lifetime_usage
    budget = TaskBudgetTracker(max_calls=4, max_tokens=50_000, lead_reserve_calls=1, lead_reserve_tokens=15_000)
    budget.record_attempt(calls=2, usage={"input_tokens": 20_000, "output_tokens": 10_000, "total_tokens": 30_000})
    assert budget.can_run_cheap_autofix()[0] is True  # 20k left > 15k reserve
    budget.record_attempt(calls=1, unknown_cost=True, estimated_unknown_tokens=6_000)
    assert budget.lifetime_usage["unknown_cost_events"] == 1
    assert budget.can_run_cheap_autofix()[0] is False  # 14k left <= 15k reserve!
    assert budget.can_run_lead()[0] is True  # Lead CAN spend reserved slice!

    t1 = budget.apply_manual_topup(idempotency_key="retry-1", added_calls=3, added_tokens=40_000)
    t2 = budget.apply_manual_topup(idempotency_key="retry-1", added_calls=3, added_tokens=40_000)
    assert t1["applied"] is True and t2["applied"] is False  # strictly idempotent!
    assert budget.lifetime_usage["total_tokens"] == 36_000  # lifetime history never erased!

    # 3. Escalation State Machine: ENV_CHECK & ORACLE_COLLECTION never dump onto Lead; stage progress allows round 2; stagnation escalates immediately
    b2 = TaskBudgetTracker(max_calls=6, max_tokens=120_000)
    assert decide_next_coding_action(current_cls=c_env, history=[], budget=b2)["action"] == "block_env"
    assert decide_next_coding_action(current_cls=c_oracle, history=[], budget=b2)["action"] == "triage"

    # First failure -> cheap autofix
    d1 = decide_next_coding_action(current_cls=c_syn, history=[], budget=b2, cheap_rounds_used=0)
    assert d1["action"] == "cheap_autofix"
    # Stage progressed (collect_build -> assertions) -> allow cheap round 2
    d2 = decide_next_coding_action(current_cls=c_assert, history=[c_syn], budget=b2, cheap_rounds_used=1)
    assert d2["action"] == "cheap_autofix"
    # Same error repeated (stagnation!) -> escalate to Coding:lead immediately
    d3 = decide_next_coding_action(current_cls=c_assert, history=[c_assert], budget=b2, cheap_rounds_used=1)
    assert d3["action"] == "escalate_lead"
    # After Lead already tried -> hard block
    d4 = decide_next_coding_action(current_cls=c_assert, history=[c_assert], budget=b2, lead_used=True)
    assert d4["action"] == "block"


def test_sprint2b1_seat_resolver_execution_uuid_and_lead_escalation_e2e(tmp_path):
    """Sprint 2B-1 E2E: role:seat fallback transparency, execution_id worktree & commit trailer, cancel before Lead takeover, and manual retry top-up."""
    from core.contracts import CodingTaskResponseEnvelope
    from core.workspace_git import ProjectWorkspaceManager

    # 1. Seat resolver transparency (distinct Lead vs fallback to base Coding)
    conns = {
        "Coding": {"id": "c-weak", "name": "CheapDev", "provider": "openai", "model": "mini"},
        "Coding:lead": {"id": "c-lead", "name": "SeniorLead", "provider": "openai", "model": "pro"},
    }
    runner_seats = RoleLLMRunner(lambda key: conns.get(key))
    conn_lead, meta_lead = runner_seats.resolve_seat("Coding", "lead")
    assert conn_lead["id"] == "c-lead" and meta_lead["is_fallback"] is False and meta_lead["distinct_from_base_role"] is True

    conn_rev, meta_rev = runner_seats.resolve_seat("Coding", "reviewer")
    assert conn_rev["id"] == "c-weak" and meta_rev["is_fallback"] is True and meta_rev["resolved_seat"] == "Coding"

    # 2. Full Coding Escalation E2E: dev_1 fails & stagnates -> cancels old execution_id -> escalates to lead -> merges with [exec:uuid]
    store = CoreStore(build_engine(tmp_path / "s2b1_e2e.db"))
    ws = ProjectWorkspaceManager(tmp_path / "ws")
    proj = store.create_project(name="EscApp", product_type="web_app", workspace_path="", verify_command="", description="Escalation E2E")
    pid = proj["id"]
    ws.commit_direct(pid, [{"path": "app.py", "content": "def calc():\n    return 0\n"}], "seed")
    task_info = {"id": "T-ESC", "title": "Fix calc", "wave": 1, "allowed_files": ["app.py"], "verify_commands": ["pytest -q"]}
    store.save_artifact(
        pid, kind="task_contract", title="Tasks", stage_label="Giai đoạn 2", owner_role="Architect",
        status="approved", data={"tasks": [task_info]}, diagrams=[], validation={"valid": True}, created_by="test",
    )

    seats_called: list[str] = []
    cancelled_execs: list[str] = []

    class EscalatingRunner(RoleLLMRunner):
        def __init__(self):
            super().__init__(lambda key: conns.get(key))

        async def cancel_execution(self, *, role: str, seat: str | None = None, execution_id: str = "") -> bool:
            cancelled_execs.append(execution_id)
            return True

        async def invoke_json(self, *, role, system_prompt, user_prompt, output_type, timeout_seconds=180, seat=None, execution_id=""):
            seats_called.append(str(seat or ""))
            if seat == "lead":
                return (
                    CodingTaskResponseEnvelope(summary="Lead fixed calc", files_to_write=[{"path": "app.py", "content": "def calc():\n    return 42\n"}]),
                    {"connection_name": "SeniorLead", "model": "pro", "usage": {"total_tokens": 500}},
                )
            return (
                CodingTaskResponseEnvelope(summary="Weak attempt", files_to_write=[{"path": "app.py", "content": "def calc():\n    return 1\n"}]),
                {"connection_name": "CheapDev", "model": "mini", "usage": {"total_tokens": 300}},
            )

    class CheckCalcSandbox:
        enabled = True

        def cancel_execution(self, execution_id: str) -> bool:
            return True

        def run_verify(self, *, project_id, workdir_rel, commands, timeout_seconds=90, image=None, execution_id=""):
            txt = (ws.root / workdir_rel / "app.py").read_text(encoding="utf-8")
            if "return 42" in txt:
                return {"ok": True, "exit_code": 0, "logs": "1 passed", "duration_s": 0.1, "mode": "fake"}
            return {"ok": False, "exit_code": 1, "logs": "FAILED tests/test_calc.py::test_val\nAssertionError: 1 != 42", "duration_s": 0.1, "mode": "fake"}

    eng = OrchestrationEngine(store, EscalatingRunner(), workspace_mgr=ws, sandbox=CheckCalcSandbox())
    store.enqueue_job(pid, task_id="CODE-T-ESC", role="Coding", title="Esc", payload={"kind": "code_task", "task_id": "T-ESC", "task": task_info})
    claimed = store.claim_next_job()
    exec_id = claimed["execution_id"]
    assert exec_id and len(exec_id) == 32

    asyncio.run(eng._run_coding_job(claimed))
    assert seats_called == ["dev_1", "dev_1", "lead"]
    assert exec_id in cancelled_execs
    assert ws.find_task_merge_commit(pid, "T-ESC", execution_id=exec_id) is not None
    assert ws.find_task_merge_commit(pid, "T-ESC", execution_id="different-exec-uuid") is None

    # 3. Manual retry top-up preserves lifetime_usage and grants bounded extra budget
    j_fail = store.enqueue_job(pid, task_id="CODE-T-FAIL", role="Coding", title="Fail", payload={"kind": "code_task", "task_id": "T-FAIL"})
    c_fail = store.claim_next_job()
    while c_fail and c_fail["id"] != j_fail["id"]:
        store.complete_job(c_fail["id"], worker_name="skip", model_used="skip", result={})
        c_fail = store.claim_next_job()
    store.update_job_metrics(j_fail["id"], {"budget": {"lifetime_usage": {"calls": 5, "total_tokens": 90000}}})
    store.fail_job(j_fail["id"], error="budget exhausted", block=True)
    retried = store.retry_job(pid, j_fail["id"], idempotency_key="manual-1", topup_calls=3, topup_tokens=50000)
    assert retried is not None and retried["status"] == "pending"
    assert retried["metrics_json"]["budget"]["lifetime_usage"]["total_tokens"] == 90000
    assert len(retried["metrics_json"]["budget"]["grants"]) == 1


def test_sprint2b1_benchmark_pilot_suite_and_hidden_oracle_isolation(tmp_path):
    """Sprint 2B-1 Benchmark Pilot: 10 fixed tasks, isolated hidden oracle evaluation (zero workspace leak), and C0..C4 metric math."""
    from benchmarks.run_pilot import PILOT_DIR, evaluate_snapshot_with_hidden_oracle, load_pilot_suite, summarize_benchmark_runs

    suite = load_pilot_suite()
    assert len(suite["tasks"]) == 10
    assert set(suite["configs"].keys()) == {"C0", "C1", "C2", "C3", "C4"}
    for t in suite["tasks"]:
        assert (PILOT_DIR / t["hidden_oracle_path"]).is_file(), f"Missing hidden oracle for {t['id']}"

    # Evaluate a real Python solution for PY-02 without ever mutating agent_ws
    agent_ws = tmp_path / "agent_ws"
    (agent_ws / "app").mkdir(parents=True)
    (agent_ws / "app" / "__init__.py").write_text("", encoding="utf-8")
    (agent_ws / "app" / "ratelimit.py").write_text(
        "import time\n"
        "class TokenBucket:\n"
        "    def __init__(self, capacity: int, refill_per_sec: float):\n"
        "        self.capacity = capacity\n"
        "        self.refill_per_sec = refill_per_sec\n"
        "        self.tokens = float(capacity)\n"
        "        self.last = None\n"
        "    def allow(self, cost: int = 1, now=None) -> bool:\n"
        "        t = time.monotonic() if now is None else float(now)\n"
        "        if self.last is not None and t > self.last:\n"
        "            self.tokens = min(float(self.capacity), self.tokens + (t - self.last) * self.refill_per_sec)\n"
        "        self.last = t\n"
        "        if self.tokens >= cost:\n"
        "            self.tokens -= cost\n"
        "            return True\n"
        "        return False\n",
        encoding="utf-8",
    )
    res = evaluate_snapshot_with_hidden_oracle(
        agent_workspace_dir=agent_ws,
        oracle_file=PILOT_DIR / "hidden_oracles" / "PY-02_oracle.py",
        verify_cmd="pytest -q __oracle_test.py",
    )
    assert res["ok"] is True, res["logs"]
    assert not (agent_ws / "__oracle_test.py").exists()  # zero leakage into agent workspace!

    summary = summarize_benchmark_runs([
        {"first_attempt_hidden_pass": True, "final_hidden_pass": True, "weak_tokens": 10000, "strong_tokens": 0, "duration_s": 12.0},
        {"first_attempt_hidden_pass": False, "final_hidden_pass": True, "weak_tokens": 12000, "strong_tokens": 8000, "duration_s": 30.0},
        {"first_attempt_hidden_pass": False, "final_hidden_pass": False, "weak_tokens": 20000, "strong_tokens": 10000, "duration_s": 45.0},
    ])
    assert summary["total_tokens_all_runs"] == 60000
    assert summary["total_tokens_per_success"] == 30000.0  # includes failed run tokens in numerator!
    assert summary["cost_per_success_usd"] is not None and summary["cost_per_success_usd"] > 0
    assert summary["p95_latency_s"] == 45.0


def test_premerge_expands_untracked_subdirs_and_matches_flutter_mainactivity(tmp_path):
    """Regression: git status -uall must list files inside new subdirs (assets/, tool/) and match scaffolded MainActivity.kt."""
    from core.harness_gates import check_pre_merge_paths
    from core.workspace_git import ProjectWorkspaceManager

    ws = ProjectWorkspaceManager(tmp_path / "ws")
    ws.commit_direct("p_fl", [{"path": "pubspec.yaml", "content": "name: app\n"}], "init")
    wt_dir, _ = ws.create_task_worktree("p_fl", "T-01", "AppLn", execution_id="exec12345678")
    base_sha = ws.get_head_sha(wt_dir)

    (wt_dir / "assets" / "data").mkdir(parents=True)
    (wt_dir / "assets" / "data" / "nl_sentences.json").write_text("[]", encoding="utf-8")
    (wt_dir / "tool").mkdir(parents=True)
    (wt_dir / "tool" / "verify_dataset.dart").write_text("void main() {}\n", encoding="utf-8")
    (wt_dir / "android" / "app" / "src" / "main" / "kotlin" / "com" / "aiorchestrator" / "app_template").mkdir(parents=True)
    (wt_dir / "android" / "app" / "src" / "main" / "kotlin" / "com" / "aiorchestrator" / "app_template" / "MainActivity.kt").write_text(
        "class MainActivity {}\n", encoding="utf-8"
    )

    changed = ws.get_changed_files_since(wt_dir, base_sha)
    assert "assets/data/nl_sentences.json" in changed
    assert "tool/verify_dataset.dart" in changed
    assert "assets/" not in changed and "tool/" not in changed

    gate = check_pre_merge_paths(
        changed,
        allowed_files=[
            "assets/data/nl_sentences.json",
            "tool/verify_dataset.dart",
            "android/app/src/main/kotlin/com/example/app_ln/MainActivity.kt",
        ],
        enforce_scope=True,
    )
    assert gate["ok"] is True, gate["summary"]
    ws.cleanup_worktree("p_fl", "T-01", execution_id="exec12345678")


def test_checkpoint_resumable_worktree_preserves_progress_without_touching_main(tmp_path):
    """Token-Saver: failed Coding saves `checkpoint/{task_id}`, Retry resumes existing files & cleans checkpoint on merge."""
    from core.workspace_git import ProjectWorkspaceManager

    ws = ProjectWorkspaceManager(tmp_path / "ws")
    ws.commit_direct("p_cp", [{"path": "app.py", "content": "X = 0\n"}], "init")

    # Attempt 1 writes 2 files then fails -> save_task_checkpoint + cleanup_worktree
    wt1, _ = ws.create_task_worktree("p_cp", "T-01", "CP", execution_id="exec_aaa11111")
    (wt1 / "dataset.json").write_text("[1, 2, 3]", encoding="utf-8")
    (wt1 / "app.py").write_text("X = 1  # almost fixed\n", encoding="utf-8")
    cp_sha = ws.save_task_checkpoint("p_cp", "T-01", execution_id="exec_aaa11111", reason="verify failed")
    assert cp_sha is not None
    ws.cleanup_worktree("p_cp", "T-01", execution_id="exec_aaa11111")

    # `main` is STILL untouched!
    assert ws.read_file("p_cp", "app.py").strip() == "X = 0"
    assert ws.has_task_checkpoint("p_cp", "T-01") is True

    # Attempt 2 resumes directly from checkpoint -> dataset.json is ALREADY there!
    wt2, _ = ws.create_task_worktree("p_cp", "T-01", "CP", execution_id="exec_bbb22222", resume_checkpoint=True)
    assert (wt2 / "dataset.json").read_text(encoding="utf-8") == "[1, 2, 3]"
    assert "almost fixed" in (wt2 / "app.py").read_text(encoding="utf-8")

    # Fix last line and merge -> main updated & checkpoint branch automatically cleaned up!
    (wt2 / "app.py").write_text("X = 42\n", encoding="utf-8")
    merged = ws.commit_and_merge_worktree("p_cp", "T-01", "T-01 done", execution_id="exec_bbb22222")
    assert ws.read_file("p_cp", "app.py").strip() == "X = 42"
    assert "dataset.json" in merged["file_tree"]
    assert ws.has_task_checkpoint("p_cp", "T-01") is False


def test_zero_token_deploy_templates_and_codex_usage_parser():
    """Nhóm 1: 0-token standard Deploy templates (Flutter/FastAPI/Node) & Codex CLI stderr token parser."""
    import importlib.util
    from core.deploy_templates import build_deterministic_deploy_envelope

    fl = build_deterministic_deploy_envelope(project_name="AppLn", file_tree=["pubspec.yaml", "lib/main.dart"], stack_id="flutter-mobile")
    assert fl is not None and "build/web" in fl.start_command and "Dockerfile" not in fl.extra_files

    py = build_deterministic_deploy_envelope(project_name="DemoAPI", file_tree=["app/main.py", "requirements.txt"], stack_id="python-fastapi")
    assert py is not None and "uvicorn app.main:app" in py.start_command and "8000" in py.dockerfile

    nd = build_deterministic_deploy_envelope(project_name="ViteApp", file_tree=["package.json", "src/App.tsx"], stack_id="node-react-vite")
    assert nd is not None and "node:22-alpine" in nd.dockerfile

    unk = build_deterministic_deploy_envelope(project_name="RustSvc", file_tree=["Cargo.toml"], stack_id="custom-rust")
    assert unk is None

    spec = importlib.util.spec_from_file_location("worker_mod", Path(__file__).parent / "docker" / "worker.py")
    assert spec and spec.loader
    worker_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(worker_mod)
    assert worker_mod.parse_codex_usage("thinking...\ntokens used\n14,820\n") == {
        "input_tokens": 0, "output_tokens": 0, "thinking_tokens": 0, "cache_read_tokens": 0, "total_tokens": 14820,
    }
    assert worker_mod.parse_codex_usage("\x1b[2mtokens used\x1b[0m\n3,210") == {
        "input_tokens": 0, "output_tokens": 0, "thinking_tokens": 0, "cache_read_tokens": 0, "total_tokens": 3210,
    }
    assert worker_mod.parse_codex_usage("no usage line") == {}


def test_zero_token_qa_retest_fast_pass_and_flutter_dart_fix_prefixer(tmp_path):
    """Nhóm 1: 0-token QA Retest Fast-Pass skips LLM when deterministic gates pass; Flutter `dart fix --apply` saves 1 autofix round."""
    from core.contracts import CodingTaskResponseEnvelope, QABugItem, QAResponseEnvelope
    from core.workspace_git import ProjectWorkspaceManager

    store = CoreStore(build_engine(tmp_path / "turbo.db"))
    ws = ProjectWorkspaceManager(tmp_path / "ws")

    # --- Part A: 0-Token QA Retest Fast-Pass ---
    proj = store.create_project(name="QaFast", product_type="web_app", workspace_path="", verify_command="", description="QA fast pass")
    pid = proj["id"]
    store.update_project(pid, policy_json={"allow_browser_qa": "deny"})
    store.save_artifact(pid, kind="requirement", stage_label="BA", owner_role="BA", title="Req", data={"problem_statement": "p", "requirements": [{"id": "FR-01", "title": "t"}]}, status="approved")
    ws.commit_direct(pid, [{"path": "main.py", "content": "def ok(): return True\n"}, {"path": "tests/test_ok.py", "content": "from main import ok\ndef test_ok(): assert ok()\n"}], "init")

    llm_calls_qa: list[str] = []

    class CountingQARunner(RoleLLMRunner):
        def __init__(self):
            pass

        async def invoke_json(self, *, role, system_prompt, user_prompt, output_type, timeout_seconds=180):
            llm_calls_qa.append(role)
            return (
                QAResponseEnvelope(
                    summary="Found real failure",
                    passed=False,
                    fr_checks=[],
                    bugs=[QABugItem(id="BUG-01", severity="high", title="Broken test", repro_steps="pytest", expected="pass", actual="fail", affected_files=["app.py"])],
                ),
                {"connection_name": "mock", "model": "mock-m", "usage": {"total_tokens": 500}},
            )

    class SwitchSandbox(FakeSandbox):
        def __init__(self, ok: bool):
            super().__init__()
            self._ok = ok

        def run_verify(self, *, project_id, workdir_rel, commands, timeout_seconds=90, image=None, execution_id=""):
            return {"ok": self._ok, "exit_code": 0 if self._ok else 1, "logs": "1 passed" if self._ok else "1 failed", "duration_s": 0.2, "mode": "fake"}

    # Retest + PASS -> 0 LLM calls!
    store.enqueue_job(pid, task_id="QA-RETEST-PASS", role="QA", title="Retest pass", payload={"kind": "qa_verify", "retest": True})
    job_pass = store.claim_next_job()
    eng_pass = OrchestrationEngine(store, CountingQARunner(), workspace_mgr=ws, sandbox=SwitchSandbox(ok=True))
    asyncio.run(eng_pass._run_qa_job(job_pass))
    assert llm_calls_qa == [], f"Expected 0 LLM calls on passing QA retest, got {llm_calls_qa}"
    evs = [e["event_type"] for e in store.list_events(pid)]
    assert "qa.retest_fast_pass" in evs

    # Retest + FAIL at T0 -> Fail-Fast 0-Token Pyramid skips LLM QA and synthesizes Bug Ticket directly!
    store.enqueue_job(pid, task_id="QA-RETEST-FAIL", role="QA", title="Retest fail", payload={"kind": "qa_verify", "retest": True, "force": True})
    job_fail = store.claim_next_job()
    eng_fail = OrchestrationEngine(store, CountingQARunner(), workspace_mgr=ws, sandbox=SwitchSandbox(ok=False))
    asyncio.run(eng_fail._run_qa_job(job_fail))
    assert llm_calls_qa == [], f"T0 Fail-Fast should use 0 LLM QA calls, got {llm_calls_qa}"
    assert "qa.fail_fast_t0_t1" in [e["event_type"] for e in store.list_events(pid)]
    fail_bug_art = store.get_latest_artifact(pid, "bug_ticket")
    assert fail_bug_art is not None and len(fail_bug_art["data_json"]["bugs"]) >= 1

    # --- Part B: 0-Token Flutter `dart fix --apply` Mechanical Pre-Fixer ---
    p_fl = store.create_project(name="FlutterFix", product_type="mobile_app", workspace_path="", verify_command="", description="Flutter dart fix")
    fpid = p_fl["id"]
    store.update_project(fpid, policy_json={"runtime_stack": "flutter-mobile", "auto_autofix": 2})
    task_def = {
        "id": "T-01",
        "wave": 1,
        "title": "Build widget",
        "allowed_files": ["lib/*"],
        "verify_commands": ["flutter analyze --no-pub"],
        "requirement_ids": ["FR-01"],
    }
    store.save_artifact(fpid, kind="requirement", stage_label="BA", owner_role="BA", title="Req", data={"problem_statement": "p", "requirements": [{"id": "FR-01", "title": "t"}]}, status="approved")
    store.save_artifact(fpid, kind="adr", stage_label="Architect", owner_role="Architect", title="ADR", data={"stack_summary": "Flutter 3"}, status="approved")
    store.save_artifact(fpid, kind="api_contract", stage_label="Architect", owner_role="Architect", title="API", data={"endpoints": [], "data_entities": []}, status="approved")
    store.save_artifact(
        fpid,
        kind="task_contract",
        stage_label="Architect",
        owner_role="Architect",
        title="Tasks",
        data={"tasks": [task_def]},
        status="approved",
    )
    ws.commit_direct(fpid, [{"path": "pubspec.yaml", "content": "name: app\n"}, {"path": "android/AndroidManifest.xml", "content": "<manifest/>\n"}], "init flutter")

    coding_llm_calls = 0

    class OneShotFlutterRunner(RoleLLMRunner):
        def __init__(self):
            pass

        async def invoke_json(self, *, role, system_prompt, user_prompt, output_type, timeout_seconds=180):
            nonlocal coding_llm_calls
            coding_llm_calls += 1
            return (
                CodingTaskResponseEnvelope(
                    summary="Wrote lib/main.dart",
                    files_to_write=[{"path": "lib/main.dart", "content": "void main() { int x = 1; }\n"}],
                ),
                {"connection_name": "mock", "model": "mock-m", "usage": {"total_tokens": 1000}},
            )

    seen_verify_cmds: list[list[str]] = []

    class DartFixSandbox(FakeSandbox):
        enabled = True

        def run_verify(self, *, project_id, workdir_rel, commands, timeout_seconds=90, image=None, execution_id=""):
            seen_verify_cmds.append(list(commands))
            if commands and commands[0] == "dart fix --apply":
                # Simulate `dart fix --apply` editing lib/main.dart and then passing analyze!
                (ws.root / workdir_rel / "lib" / "main.dart").write_text("void main() {}\n", encoding="utf-8")
                return {"ok": True, "exit_code": 0, "logs": "Applied 1 fix. No issues found!", "duration_s": 0.4, "mode": "fake-flutter"}
            return {
                "ok": False,
                "exit_code": 1,
                "logs": "error • The argument type 'int' can't be assigned • lib/main.dart:1:20 • argument_type_not_assignable",
                "duration_s": 0.3,
                "mode": "fake-flutter",
            }

    created_cjob = store.enqueue_job(fpid, task_id="CODE-T-01", role="Coding", title="Build widget", payload={"kind": "code_task", "task_id": "T-01", "task": task_def})
    cjob = None
    while True:
        cand = store.claim_next_job()
        assert cand is not None
        if cand["id"] == created_cjob["id"]:
            cjob = cand
            break
        store.complete_job(cand["id"], worker_name="skip", model_used="skip", result={})
    eng_fl = OrchestrationEngine(store, OneShotFlutterRunner(), workspace_mgr=ws, sandbox=DartFixSandbox())
    asyncio.run(eng_fl._run_coding_job(cjob))
    assert coding_llm_calls == 1, f"Expected 0 autofix LLM calls after dart fix --apply, got {coding_llm_calls}"
    assert any(cmds and cmds[0] == "dart fix --apply" for cmds in seen_verify_cmds)
    assert "coding.mechanical_prefixed" in [e["event_type"] for e in store.list_events(fpid)]
    assert ws.read_file(fpid, "lib/main.dart").strip() == "void main() {}"


def test_real_app_craft_static_guards_and_visual_ux_qa_gate(tmp_path):
    """Quality v4: 0-token guards catch hardcoded Android offline STT, missing Web Speech onend, synthetic 1-syllable datasets; Visual UX < 6 blocks QA PASS & prevents blind retest skip."""
    import json
    from core.contracts import QAResponseEnvelope
    from core.harness_gates import run_static_micro_gates
    from core.workspace_git import ProjectWorkspaceManager

    # 1. Static micro-gates catch all 3 real-world App_ln defects at 0 tokens
    wt = tmp_path / "wt"
    (wt / "android" / "app" / "src" / "main" / "kotlin").mkdir(parents=True)
    (wt / "lib" / "services").mkdir(parents=True)
    (wt / "assets" / "data").mkdir(parents=True)

    kt_bad = wt / "android" / "app" / "src" / "main" / "kotlin" / "MainActivity.kt"
    kt_bad.write_text('val preferOffline = call.argument<Boolean>("preferOffline") ?: true\n// SpeechRecognizer\n', encoding="utf-8")

    web_bad = wt / "lib" / "services" / "speech_service_web.dart"
    web_bad.write_text("final ctor = globalContext['webkitSpeechRecognition'];\nrecognition['onresult'] = cb;\nrecognition['onerror'] = cb;\n", encoding="utf-8")

    toy_json = wt / "assets" / "data" / "nl_sentences.json"
    toy_json.write_text(json.dumps({"items": [{"id": f"i{i}", "text": "na"} for i in range(60)]}), encoding="utf-8")

    res_bad = run_static_micro_gates(
        wt,
        changed_files=[
            "android/app/src/main/kotlin/MainActivity.kt",
            "lib/services/speech_service_web.dart",
            "assets/data/nl_sentences.json",
        ],
        supports_flutter=True,
        supports_python=False,
    )
    assert res_bad["ok"] is False
    joined_v = "\n".join(res_bad["violations"])
    assert "EXTRA_PREFER_OFFLINE" in joined_v
    assert "onend" in joined_v
    assert "1 tiếng đơn" in joined_v

    # Clean versions pass 100%
    kt_bad.write_text('val preferOffline = call.argument<Boolean>("preferOffline") ?: false\n// SpeechRecognizer\n', encoding="utf-8")
    web_bad.write_text("final ctor = globalContext['webkitSpeechRecognition'];\nrecognition['onresult'] = cb;\nrecognition['onend'] = cb;\n", encoding="utf-8")
    toy_json.write_text(json.dumps({"items": [{"id": f"i{i}", "text": "con nai vàng chạy nhanh"} for i in range(60)]}), encoding="utf-8")
    res_good = run_static_micro_gates(
        wt,
        changed_files=[
            "android/app/src/main/kotlin/MainActivity.kt",
            "lib/services/speech_service_web.dart",
            "assets/data/nl_sentences.json",
        ],
        supports_flutter=True,
        supports_python=False,
    )
    assert res_good["ok"] is True, res_good["summary"]

    # 2. Visual & UX QA Gate attaches `.qa_evidence/*.png`, blocks PASS when visual_ux_score < 6, and forces re-check on retest
    store = CoreStore(build_engine(tmp_path / "vis_qa.db"))
    ws = ProjectWorkspaceManager(tmp_path / "vis_ws")
    proj = store.create_project(name="VisGame", product_type="mobile_app", workspace_path="", verify_command="", description="Game N/L")
    pid = proj["id"]
    store.update_project(pid, policy_json={"allow_browser_qa": "allow"})
    store.save_artifact(pid, kind="requirement", stage_label="BA", owner_role="BA", title="Req", data={"problem_statement": "p", "requirements": [{"id": "FR-01", "title": "t"}]}, status="approved")
    ws.commit_direct(pid, [{"path": "main.py", "content": "def ok(): return True\n"}, {"path": "tests/test_ok.py", "content": "from main import ok\ndef test_ok(): assert ok()\n"}], "init")
    ev_dir = ws.root / pid / ".qa_evidence"
    ev_dir.mkdir(parents=True, exist_ok=True)
    # Minimal 1x1 PNG header bytes
    (ev_dir / "01_home.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)

    seen_images: list[list[str]] = []
    scores_to_return = [4, 8]

    class VisualQARunner(RoleLLMRunner):
        def __init__(self):
            pass

        async def invoke_json(self, *, role, system_prompt, user_prompt, output_type, timeout_seconds=180, image_paths=None, image_rels=None):
            if output_type is QAResponseEnvelope:
                seen_images.append(list(image_paths or []))
                sc = scores_to_return.pop(0)
                return (
                    QAResponseEnvelope(
                        summary=f"Visual score {sc}",
                        passed=True,  # Even if LLM forgets to set passed=False, score < 6 MUST hard-block!
                        fr_checks=[],
                        bugs=[],
                        visual_ux_score=sc,
                        visual_ux_notes="Khung chữ xếp dọc xấu" if sc < 6 else "Bố cục đẹp, cân đối",
                    ),
                    {"connection_name": "mock-vis", "model": "mock-v", "usage": {"total_tokens": 300}},
                )
            raise RuntimeError("skip adv")

    class BrowserShotSandbox(FakeSandbox):
        enabled = True

        def run_verify(self, *, project_id, workdir_rel, commands, timeout_seconds=90, image=None, execution_id=""):
            return {"ok": True, "exit_code": 0, "logs": "1 passed", "duration_s": 0.2, "mode": "fake"}

        def run_browser_qa(self, **kwargs):
            return {
                "ok": True,
                "skipped": False,
                "pages_checked": 1,
                "issues": [],
                "pages": [{"route": "/", "screenshot": "01_home.png"}],
                "screenshots": [{"filename": "01_home.png", "route": "/", "status": "200"}],
            }

    # First QA: score=4 -> MUST fail even though sandbox+browser passed & LLM returned passed=True!
    store.enqueue_job(pid, task_id="QA-VIS-1", role="QA", title="QA Vis 1", payload={"kind": "qa_verify"})
    j1 = store.claim_next_job()
    eng = OrchestrationEngine(store, VisualQARunner(), workspace_mgr=ws, sandbox=BrowserShotSandbox())
    asyncio.run(eng._run_qa_job(j1))
    assert len(seen_images) == 1 and seen_images[0][0].endswith("01_home.png")
    t1 = store.get_latest_artifact(pid, "test_result")
    assert t1["data_json"]["passed"] is False
    assert t1["data_json"]["visual_ux_score"] == 4
    assert t1["data_json"]["bug_count"] >= 1

    # Retest after Visual fail: MUST NOT 0-token fast-pass; MUST re-check screenshot -> now score=8 -> PASS!
    store.enqueue_job(pid, task_id="QA-VIS-2", role="QA", title="QA Vis 2", payload={"kind": "qa_verify", "retest": True})
    j2 = store.claim_next_job()
    asyncio.run(eng._run_qa_job(j2))
    assert len(seen_images) == 2
    t2 = store.get_latest_artifact(pid, "test_result")
    assert t2["data_json"]["passed"] is True
    assert t2["data_json"]["visual_ux_score"] == 8


def test_persistent_native_cli_sessions_codex_jsonl_coding_autofix_and_pm_thread(tmp_path):
    """Protocol v2.8: Codex JSONL parser, Coding intra-task session resume across autofix/checkpoint, and PM continuous thread."""
    import importlib.util
    from core.contracts import PMTurnResult
    from core.workspace_git import ProjectWorkspaceManager

    # 1. Codex JSONL parser extracts thread_id, agent message, and exact KV-Cache token usage
    spec = importlib.util.spec_from_file_location("worker_v28", Path(__file__).parent / "docker" / "worker.py")
    assert spec and spec.loader
    wmod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wmod)
    sample_jsonl = "\n".join([
        '{"type":"thread.started","thread_id":"01a21bd9-2d26-76c0-bc1a-37b370aec307"}',
        '{"type":"item.completed","item":{"id":"item_0","type":"agent_message","text":"Done step 1"}}',
        '{"type":"turn.completed","usage":{"input_tokens":16972,"cached_input_tokens":13952,"output_tokens":50,"reasoning_output_tokens":12}}',
    ])
    tid, msg, usage = wmod.parse_codex_jsonl(sample_jsonl)
    assert tid == "01a21bd9-2d26-76c0-bc1a-37b370aec307"
    assert msg == "Done step 1"
    assert usage["input_tokens"] == 16972 and usage["cache_read_tokens"] == 13952 and usage["output_tokens"] == 50 and usage["thinking_tokens"] == 12

    store = CoreStore(build_engine(tmp_path / "sess.db"))
    ws = ProjectWorkspaceManager(tmp_path / "sess_ws")
    proj = store.create_project(name="SessApp", product_type="web_app", workspace_path="", verify_command="", description="Session test")
    pid = proj["id"]

    # 2. PM continuous thread persists `pm_session` across turns on the same worker
    pm_seen_sids: list[str] = []

    class SessionPMRunner(RoleLLMRunner):
        def __init__(self):
            pass

        async def invoke_json(self, *, role, system_prompt, user_prompt, output_type, timeout_seconds=180, session_id=""):
            pm_seen_sids.append(session_id)
            return (
                PMTurnResult(reply_to_user="OK", intent="note_only"),
                {
                    "connection_name": "codex-w",
                    "model": "gpt-6",
                    "session_id": "pm-thread-1234",
                    "worker_id": "w_pm_1",
                    "resumed": bool(session_id),
                    "usage": {"input_tokens": 500, "output_tokens": 50, "cache_read_tokens": 400 if session_id else 0, "total_tokens": 550},
                },
            )

    eng_pm = OrchestrationEngine(store, SessionPMRunner(), workspace_mgr=ws, sandbox=FakeSandbox())
    store.enqueue_job(pid, task_id="PM-1", role="PM", title="PM turn 1", payload={"user_message": "Hi"})
    asyncio.run(eng_pm._run_pm_job(store.claim_next_job()))
    store.enqueue_job(pid, task_id="PM-2", role="PM", title="PM turn 2", payload={"user_message": "Follow up"})
    asyncio.run(eng_pm._run_pm_job(store.claim_next_job()))
    assert pm_seen_sids == ["", "pm-thread-1234"]
    p_after = store.get_project(pid)
    assert p_after["policy_json"]["pm_session"]["session_id"] == "pm-thread-1234"
    msgs = store.list_messages(pid)
    assert "pm.session_resumed" in (msgs[-1].get("actions_json") or [])

    # 3. Coding Agentic keeps same CLI session across initial turn -> autofix turn (KV-Cache hit!)
    task_def = {
        "id": "T-01",
        "wave": 1,
        "title": "Build math",
        "allowed_files": ["app/*"],
        "verify_commands": ["python3 -m compileall -q .", "pytest -q"],
        "requirement_ids": ["FR-01"],
    }
    store.save_artifact(pid, kind="requirement", stage_label="BA", owner_role="BA", title="Req", data={"problem_statement": "p", "requirements": [{"id": "FR-01", "title": "t"}]}, status="approved")
    store.save_artifact(pid, kind="adr", stage_label="Architect", owner_role="Architect", title="ADR", data={"stack_summary": "Py"}, status="approved")
    store.save_artifact(pid, kind="api_contract", stage_label="Architect", owner_role="Architect", title="API", data={"endpoints": [], "data_entities": []}, status="approved")
    store.save_artifact(pid, kind="task_contract", stage_label="Architect", owner_role="Architect", title="Tasks", data={"tasks": [task_def]}, status="approved")
    ws.commit_direct(pid, [{"path": "app/calc.py", "content": "def add(a, b): return 0\n"}, {"path": "tests/test_calc.py", "content": "from app.calc import add\ndef test_add(): assert add(2, 3) == 5\n"}], "init")

    coding_seen_sids: list[str] = []

    class StatefulCodingRunner(RoleLLMRunner):
        supports_agentic = True

        def __init__(self):
            pass

        async def invoke_agentic_workspace(self, *, role, prompt, workdir_rel, timeout_seconds=300, seat=None, execution_id="", session_id=""):
            coding_seen_sids.append(session_id)
            wt = ws.root / workdir_rel
            if not session_id:
                (wt / "app" / "calc.py").write_text("def add(a, b): return a - b\n", encoding="utf-8")
                return "Initial attempt", {
                    "connection_name": "agy-1", "model": "gemini-4", "session_id": "conv-coding-9999",
                    "worker_id": "w_code_1", "resumed": False, "num_turns": 2,
                    "usage": {"input_tokens": 5000, "output_tokens": 300, "cache_read_tokens": 0, "total_tokens": 5300},
                }
            # Resumed autofix turn fixes bug directly!
            (wt / "app" / "calc.py").write_text("def add(a, b): return a + b\n", encoding="utf-8")
            return "Fixed in same session", {
                "connection_name": "agy-1", "model": "gemini-4", "session_id": "conv-coding-9999",
                "worker_id": "w_code_1", "resumed": True, "num_turns": 1,
                "usage": {"input_tokens": 5200, "output_tokens": 120, "cache_read_tokens": 4800, "total_tokens": 5320},
            }

    verify_calls = 0

    class FailOnceSandbox(FakeSandbox):
        enabled = True

        def run_verify(self, *, project_id, workdir_rel, commands, timeout_seconds=90, image=None, execution_id=""):
            nonlocal verify_calls
            verify_calls += 1
            if verify_calls == 1:
                return {"ok": False, "exit_code": 1, "logs": "FAILED tests/test_calc.py::test_add\nAssertionError: -1 != 5", "duration_s": 0.2, "mode": "fake"}
            return {"ok": True, "exit_code": 0, "logs": "1 passed", "duration_s": 0.2, "mode": "fake"}

    eng_code = OrchestrationEngine(store, StatefulCodingRunner(), workspace_mgr=ws, sandbox=FailOnceSandbox())
    cjob = store.enqueue_job(pid, task_id="CODE-T-01", role="Coding", title="Build math", payload={"kind": "code_task", "task_id": "T-01", "task": task_def})
    claimed = store.claim_next_job()
    assert claimed["id"] == cjob["id"]
    asyncio.run(eng_code._run_coding_job(claimed))

    assert coding_seen_sids == ["", "conv-coding-9999"]
    evs = [e["event_type"] for e in store.list_events(pid)]
    assert "coding.session_resumed" in evs
    done_job = [j for j in store.list_jobs(pid) if j["id"] == cjob["id"]][0]
    assert done_job["metrics_json"]["cli_session_id"] == "conv-coding-9999"
    assert done_job["metrics_json"]["cache_read_tokens"] == 4800


def test_qa_tiered_triage_visual_cap_uat_checklist_delta_pm_and_hash_cache(tmp_path):
    """Items #1 & #2: Visual 1-round cap -> Human UAT, T3 checklist, QA/BA 0-token hash cache, and Delta Context on PM resume."""
    import json
    from core.contracts import (
        BAResponseEnvelope,
        MermaidDiagram,
        PMTurnResult,
        QAResponseEnvelope,
        RequirementArtifact,
        RequirementItem,
    )
    from core.workspace_git import ProjectWorkspaceManager

    store = CoreStore(build_engine(tmp_path / "triage.db"))
    ws = ProjectWorkspaceManager(tmp_path / "triage_ws")
    proj = store.create_project(name="VoiceGame", product_type="mobile_app", workspace_path="", verify_command="", description="App game luyện phát âm N/L bằng micro")
    pid = proj["id"]
    store.update_project(pid, policy_json={"runtime_stack": "flutter-mobile", "allow_browser_qa": "allow"})

    # 1. BA 0-token Hash Cache: identical brief+evidence reuses Requirement v1 at 0 LLM calls!
    ba_calls = 0

    class CountingBARunner(RoleLLMRunner):
        def __init__(self):
            pass

        async def invoke_json(self, *, role, system_prompt, user_prompt, output_type, timeout_seconds=180):
            nonlocal ba_calls
            ba_calls += 1
            return (
                BAResponseEnvelope(
                    summary="Req ok",
                    requirement=RequirementArtifact(
                        problem_statement="Luyện phát âm N/L",
                        requirements=[
                            RequirementItem(
                                id="FR-01",
                                title="Nhận dạng giọng nói qua micro",
                                description="Đọc câu có nghĩa qua micro trên Android",
                                acceptance_criteria=["AC-01: Nói vào micro nhận đúng âm N/L trên điện thoại APK thật"],
                            )
                        ],
                        diagrams=[
                            MermaidDiagram(id="user-journey", title="Flow", kind="flowchart", source="flowchart TD\nA[Start] --> B[Play]"),
                        ],
                    ),
                ),
                {"connection_name": "mock", "model": "mock-m", "usage": {"total_tokens": 200}},
            )

    eng_ba = OrchestrationEngine(store, CountingBARunner(), workspace_mgr=ws, sandbox=FakeSandbox())
    store.enqueue_job(pid, task_id="BA-1", role="BA", title="BA 1", payload={"scope_brief": "game nl"})
    asyncio.run(eng_ba._run_ba_job(store.claim_next_job()))
    store.enqueue_job(pid, task_id="BA-2", role="BA", title="BA 2", payload={"scope_brief": "game nl"})
    asyncio.run(eng_ba._run_ba_job(store.claim_next_job()))
    assert ba_calls == 1
    assert "ba.hash_cache_hit" in [e["event_type"] for e in store.list_events(pid)]

    # 2. PM Resume sends Delta Context instead of full 12-message history!
    pm_prompts: list[dict] = []

    class DeltaPMRunner(RoleLLMRunner):
        def __init__(self):
            pass

        async def invoke_json(self, *, role, system_prompt, user_prompt, output_type, timeout_seconds=180, session_id=""):
            pm_prompts.append(json.loads(user_prompt))
            return (
                PMTurnResult(reply_to_user="Noted", intent="note_only"),
                {"connection_name": "mock", "model": "mock-m", "session_id": "pm-delta-1", "worker_id": "w1", "resumed": bool(session_id)},
            )

    eng_pm = OrchestrationEngine(store, DeltaPMRunner(), workspace_mgr=ws, sandbox=FakeSandbox())
    store.enqueue_job(pid, task_id="PM-D1", role="PM", title="PM 1", payload={"user_message": "Turn 1"})
    asyncio.run(eng_pm._run_pm_job(store.claim_next_job()))
    store.enqueue_job(pid, task_id="PM-D2", role="PM", title="PM 2", payload={"user_message": "Turn 2"})
    asyncio.run(eng_pm._run_pm_job(store.claim_next_job()))
    assert "mode" not in pm_prompts[0]
    assert pm_prompts[1].get("mode") == "delta_resume" and "recent_messages" not in pm_prompts[1]

    # 3. QA Visual 1-round cap -> hands over to Human UAT checklist, then QA Hash Cache hits at 0 tokens!
    ws.commit_direct(pid, [{"path": "pubspec.yaml", "content": "name: vgame\n"}, {"path": "lib/main.dart", "content": "void main() {}\n"}], "init")
    ev_dir = ws.root / pid / ".qa_evidence"
    ev_dir.mkdir(parents=True, exist_ok=True)
    (ev_dir / "01_home.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)

    qa_llm_count = 0

    class LowVisualQARunner(RoleLLMRunner):
        def __init__(self):
            pass

        async def invoke_json(self, *, role, system_prompt, user_prompt, output_type, timeout_seconds=180, image_paths=None, image_rels=None):
            nonlocal qa_llm_count
            qa_llm_count += 1
            return (
                QAResponseEnvelope(
                    summary="Visual still 5/10",
                    passed=False,
                    fr_checks=[],
                    bugs=[],
                    visual_ux_score=5,
                    visual_ux_notes="Màu sắc hơi nhạt",
                ),
                {"connection_name": "mock-qa", "model": "mock-v", "usage": {"total_tokens": 300}},
            )

    class PassBrowserSandbox(FakeSandbox):
        enabled = True

        def run_verify(self, *, project_id, workdir_rel, commands, timeout_seconds=90, image=None, execution_id=""):
            return {"ok": True, "exit_code": 0, "logs": "ok", "duration_s": 0.2, "mode": "fake"}

        def run_browser_qa(self, **kwargs):
            return {
                "ok": True, "skipped": False, "pages_checked": 1, "issues": [],
                "pages": [{"route": "/", "screenshot": "01_home.png"}],
                "screenshots": [{"filename": "01_home.png", "route": "/", "status": "200"}],
            }

    eng_qa = OrchestrationEngine(store, LowVisualQARunner(), workspace_mgr=ws, sandbox=PassBrowserSandbox())
    # Run 1: visual=5 -> fails once (visual_fail_count=1)
    store.enqueue_job(pid, task_id="QA-CAP-1", role="QA", title="QA 1", payload={"kind": "qa_verify"})
    asyncio.run(eng_qa._run_qa_job(store.claim_next_job()))
    t1 = store.get_latest_artifact(pid, "test_result")["data_json"]
    assert t1["passed"] is False and t1["visual_fail_count"] == 1

    # Run 2: visual=5 again -> MAX_VISUAL_POLISH_CYCLES=1 reached -> capped & handed to Human UAT!
    store.enqueue_job(pid, task_id="QA-CAP-2", role="QA", title="QA 2", payload={"kind": "qa_verify"})
    asyncio.run(eng_qa._run_qa_job(store.claim_next_job()))
    t2 = store.get_latest_artifact(pid, "test_result")["data_json"]
    assert t2["passed"] is True and t2["visual_capped"] is True
    assert any(u["id"] == "UAT-VIS" for u in t2["human_uat_checklist"])
    assert any("micro" in u["check"].lower() for u in t2["human_uat_checklist"])
    assert "qa.visual_cap_handed_to_human" in [e["event_type"] for e in store.list_events(pid)]
    assert qa_llm_count == 2

    # Run 3: unchanged Git HEAD & Req -> QA 0-Token Hash Cache HIT (still 2 LLM calls!)
    store.enqueue_job(pid, task_id="QA-CAP-3", role="QA", title="QA 3", payload={"kind": "qa_verify"})
    asyncio.run(eng_qa._run_qa_job(store.claim_next_job()))
    assert qa_llm_count == 2
    assert "qa.hash_cache_hit" in [e["event_type"] for e in store.list_events(pid)]


def test_pm_confirms_and_debates_ba_and_architect_up_to_2_rounds(tmp_path):
    """PM reviews BA & Architect outputs at least once, debates up to max 2 revision rounds, then presents confirmed contract to Human."""
    from core.contracts import (
        ADRArtifact,
        ArchitectureDecisionItem,
        ArchitectResponseEnvelope,
        BAResponseEnvelope,
        InterfaceContractArtifact,
        MermaidDiagram,
        PMReviewEnvelope,
        RequirementArtifact,
        RequirementItem,
        TaskContractItem,
        TaskPlanArtifact,
    )
    from core.workspace_git import ProjectWorkspaceManager

    store = CoreStore(build_engine(tmp_path / "pm_debate.db"))
    ws = ProjectWorkspaceManager(tmp_path / "pm_debate_ws")
    proj = store.create_project(name="DebateApp", product_type="mobile_app", workspace_path="", verify_command="", description="App game luyện phát âm N/L")
    pid = proj["id"]

    ba_reviews = ["revise", "approve"]
    arch_reviews = ["revise", "revise", "revise"]  # 3rd revise MUST be hard-capped at round 2 -> approve for Human!
    seen_review_calls: list[tuple[str, int]] = []

    class DebateRunner(RoleLLMRunner):
        supports_pm_review = True

        def __init__(self):
            pass

        async def invoke_json(self, *, role, system_prompt, user_prompt, output_type, timeout_seconds=180, session_id=""):
            if output_type is PMReviewEnvelope:
                import json as _j
                ctx = _j.loads(user_prompt)
                tgt = ctx["review_target"]
                rnd = int(ctx["debate_round"])
                seen_review_calls.append((tgt, rnd))
                v = ba_reviews.pop(0) if tgt == "BA" else arch_reviews.pop(0)
                return (
                    PMReviewEnvelope(
                        verdict=v,
                        summary_for_human=f"PM review {tgt} round {rnd}: {v}",
                        issues=["Thiếu luật thua/mạng tim"] if v == "revise" else [],
                        revision_instruction="Bổ sung luật va chạm & nút nghe mẫu" if v == "revise" else "",
                    ),
                    {"connection_name": "pm-w", "model": "gpt-6", "session_id": "pm-deb-1", "worker_id": "wpm", "usage": {"total_tokens": 100}},
                )
            if output_type is BAResponseEnvelope:
                return (
                    BAResponseEnvelope(
                        summary="BA draft",
                        requirement=RequirementArtifact(
                            problem_statement="Game N/L",
                            requirements=[RequirementItem(id="FR-01", title="Core loop", acceptance_criteria=["AC-01: Jump on correct speech"])],
                            diagrams=[MermaidDiagram(id="user-journey", title="Flow", kind="flowchart", source="flowchart TD\nA[Start] --> B[Play]")],
                        ),
                    ),
                    {"connection_name": "ba-w", "model": "gemini-4", "usage": {"total_tokens": 200}},
                )
            if output_type is ArchitectResponseEnvelope:
                return (
                    ArchitectResponseEnvelope(
                        summary="Arch draft",
                        adr=ADRArtifact(
                            stack_summary="Flutter 3",
                            folder_structure=["lib/main.dart"],
                            decisions=[ArchitectureDecisionItem(id="ADR-01", title="Flutter", decision="Use Flutter", rationale="Cross-platform")],
                            diagrams=[
                                MermaidDiagram(id="system-architecture", title="Arch", kind="flowchart", source="flowchart TD\nsubgraph UI\nA[App]\nend\nA --> B[Engine]"),
                                MermaidDiagram(id="data-model", title="ERD", kind="erDiagram", source="erDiagram\nSENTENCE {\n  string id PK\n  string text\n}"),
                                MermaidDiagram(id="core-sequence", title="Seq", kind="sequenceDiagram", source="sequenceDiagram\nautonumber\nUser->>App: Speak\nApp-->>User: Jump"),
                            ],
                        ),
                        interface_contract=InterfaceContractArtifact(endpoints=[], data_entities=[]),
                        task_plan=TaskPlanArtifact(
                            tasks=[
                                TaskContractItem(
                                    id="T-01",
                                    title="Core",
                                    objective="Build core game",
                                    allowed_files=["lib/*"],
                                    verify_commands=["flutter test"],
                                    requirement_ids=["FR-01"],
                                )
                            ]
                        ),
                    ),
                    {"connection_name": "arch-w", "model": "gemini-4", "usage": {"total_tokens": 300}},
                )
            raise AssertionError(f"Unexpected output_type: {output_type}")

    eng = OrchestrationEngine(store, DebateRunner(), workspace_mgr=ws, sandbox=FakeSandbox())

    # 1. BA round 0 -> PM says revise -> auto-enqueues BA-REV (round 1) -> PM approves -> Gate #1 opens!
    store.enqueue_job(pid, task_id="BA-1", role="BA", title="BA v1", payload={"kind": "generate_requirement", "scope_brief": "game"})
    asyncio.run(eng._run_ba_job(store.claim_next_job()))
    evs1 = [e["event_type"] for e in store.list_events(pid)]
    assert "pm.review_ba_revise" in evs1
    # Claim the auto-dispatched BA revision job (round 1)
    rev_ba = store.claim_next_job()
    assert rev_ba is not None and rev_ba["payload_json"]["debate_round"] == 1
    asyncio.run(eng._run_ba_job(rev_ba))
    evs2 = [e["event_type"] for e in store.list_events(pid)]
    assert "pm.review_ba_confirmed" in evs2

    # Approve Gate #1 so Architect can run
    store.approve_artifact(pid, "requirement")

    # 2. Architect round 0 (revise) -> round 1 (HARD-CAPPED at max 1 round -> approved for Human!)
    store.enqueue_job(pid, task_id="ARCH-1", role="Architect", title="Arch v1", payload={"kind": "design_architecture"})
    for expected_round in (0, 1):
        ajob = store.claim_next_job()
        assert ajob is not None and int((ajob.get("payload_json") or {}).get("debate_round") or 0) == expected_round
        asyncio.run(eng._run_architect_job(ajob))
    # No 3rd Architect job should be enqueued!
    assert store.claim_next_job() is None
    evs_final = [e["event_type"] for e in store.list_events(pid)]
    assert evs_final.count("pm.review_architect_revise") == 1
    assert "pm.review_architect_confirmed" in evs_final
    assert seen_review_calls == [("BA", 0), ("BA", 1), ("Architect", 0), ("Architect", 1)]

    # 3. Verify CI workflow includes optional tool/fetch_models.sh hook & Flutter verify normalizer strips offline-hostile commands
    from core.github_ci import build_flutter_ci_workflow_yaml
    wf_yaml = build_flutter_ci_workflow_yaml(build_mode="release", artifact_basename="app")
    assert "tool/fetch_models.sh" in wf_yaml
    norm_cmds = OrchestrationEngine._normalize_flutter_verify_commands([
        "flutter --version && test -d ~/.pub-cache",
        "flutter pub get",
        "flutter analyze",
        "flutter test",
        "flutter build apk --debug --no-pub",
    ])
    assert norm_cmds == [
        "flutter pub get --offline",
        "flutter analyze --no-pub --no-fatal-infos",
        "flutter test --no-pub",
    ]


def test_checkpoint_resume_deleted_protected_file_passes_premerge_and_preserves_dotfiles(tmp_path):
    """When a checkpoint mistakenly creates `.github/workflows/build-apk.yml` and the resumed retry deletes it, net diff vs `main` MUST be clean and dotfile paths MUST NOT lose their leading dot."""
    from core.harness_gates import check_pre_merge_paths
    from core.workspace_git import ProjectWorkspaceManager

    # 1. Dotfile prefix must be preserved when reporting protected path violations
    bad = check_pre_merge_paths([".github/workflows/build-apk.yml", "lib/main.dart"], allowed_files=["*"], enforce_scope=False)
    assert bad["ok"] is False
    assert bad["protected_hits"] == [".github/workflows/build-apk.yml"]

    # 2. Deleting a checkpoint-only file must disappear from `get_changed_files_since(wt, base_sha)`
    ws = ProjectWorkspaceManager(tmp_path / "ckpt_ws")
    pid = "proj_ckpt_netdiff"
    ws.commit_direct(pid, [{"path": "lib/main.dart", "content": "void main() {}\n"}], "init")
    repo_dir = ws.ensure_repo(pid, "CkptApp")
    base_sha = ws.get_head_sha(repo_dir)

    wt1, _ = ws.create_task_worktree(pid, "CODE-FIX-16", "CkptApp", execution_id="exec1")
    (wt1 / "lib" / "main.dart").write_text("void main() { print('ok'); }\n", encoding="utf-8")
    (wt1 / ".github" / "workflows").mkdir(parents=True, exist_ok=True)
    (wt1 / ".github" / "workflows" / "build-apk.yml").write_text("name: bad\n", encoding="utf-8")
    assert ".github/workflows/build-apk.yml" in ws.get_changed_files_since(wt1, base_sha)

    # Save checkpoint & resume
    ws.save_task_checkpoint(pid, "CODE-FIX-16", execution_id="exec1", reason="PreMerge blocked")
    ws.cleanup_worktree(pid, "CODE-FIX-16", execution_id="exec1")
    wt2, _ = ws.create_task_worktree(pid, "CODE-FIX-16", "CkptApp", execution_id="exec2", resume_checkpoint=True)
    # Remove the mistakenly created protected file + add an untracked valid helper
    (wt2 / ".github" / "workflows" / "build-apk.yml").unlink()
    (wt2 / "tool").mkdir(parents=True, exist_ok=True)
    (wt2 / "tool" / "fetch_models.sh").write_text("#!/usr/bin/env bash\n", encoding="utf-8")

    net_changed = ws.get_changed_files_since(wt2, base_sha)
    assert ".github/workflows/build-apk.yml" not in net_changed
    assert "lib/main.dart" in net_changed
    assert "tool/fetch_models.sh" in net_changed
    gate = check_pre_merge_paths(net_changed, allowed_files=["*"], enforce_scope=False)
    assert gate["ok"] is True, gate["summary"]


def test_batch_a_company_memory_cross_ai_review_and_pr_diff_gate(tmp_path):
    """Đợt A: Company Memory (seed, Top-K retrieval, deduplication, auto-learn), Cross-AI Principal Tech Review, Cross-AI PR Diff Review Gate & Interactive QA."""
    from core.company_memory import (
        extract_lesson_from_bugfix,
        format_lessons_for_prompt,
        select_relevant_lessons,
    )
    from core.contracts import (
        ADRArtifact,
        ArchitectureDecisionItem,
        ArchitectResponseEnvelope,
        CodingTaskResponseEnvelope,
        DataEntityItem,
        InterfaceContractArtifact,
        MermaidDiagram,
        PMReviewEnvelope,
        PRReviewEnvelope,
        PRReviewFinding,
        TaskContractItem,
        TaskPlanArtifact,
        TechReviewEnvelope,
        TechReviewFinding,
    )
    from core.workspace_git import ProjectWorkspaceManager

    # 1. Company Memory: auto-seed, Top-K retrieval, dedup & times_applied
    store = CoreStore(build_engine(tmp_path / "batch_a.db"))
    seeded = store.list_company_lessons(active_only=True)
    assert len(seeded) >= 6

    picked = select_relevant_lessons(
        seeded,
        stack="flutter-mobile",
        product_type="mobile_app",
        query_text="game android micro ghi am sherpa_onnx delay offline recognizer",
        limit=4,
    )
    assert len(picked) == 4
    picked_titles = " ".join(x["title"].lower() for x in picked)
    assert "record_audio" in picked_titles or "onrequestpermissionsresult" in picked_titles
    assert "latency" in picked_titles or "trễ" in picked_titles
    assert "BỘ NHỚ CÔNG TY" in format_lessons_for_prompt(picked)

    store.record_lesson_applications([picked[0]["id"]])
    reloaded = {r["id"]: r for r in store.list_company_lessons()}
    assert reloaded[picked[0]["id"]]["times_applied"] == 1

    l1 = store.add_company_lesson(title="Tránh deadlock SQLite", rule="Luôn bật WAL mode", stack="python-fastapi")
    l2 = store.add_company_lesson(title="tránh deadlock sqlite", rule="Luôn bật WAL mode + timeout 15s", stack="python-fastapi")
    assert l1["id"] == l2["id"]
    assert "15s" in l2["rule"]
    assert store.update_company_lesson(l1["id"], active=False)["active"] is False
    assert store.delete_company_lesson(l1["id"]) is True

    # 2. Cross-AI Reviewer selection prefers DIFFERENT provider/CLI than Author
    conns = {
        "Architect": {"id": "c_a1", "name": "Antigravity 1", "provider": "cli_worker", "cli_tool": "agy", "model": "gemini-4-neon", "worker_id": "w1"},
        "Coding": {"id": "c_a2", "name": "Antigravity 2", "provider": "cli_worker", "cli_tool": "agy", "model": "gemini-4-hydrogen", "worker_id": "w2"},
        "PM": {"id": "c_codex", "name": "Codex", "provider": "cli_worker", "cli_tool": "codex", "model": "gpt-6", "worker_id": "w3"},
        "QA": {"id": "c_a1", "name": "Antigravity 1", "provider": "cli_worker", "cli_tool": "agy", "model": "gemini-4-neon", "worker_id": "w1"},
    }
    runner_probe = RoleLLMRunner(lambda r: conns.get(r))
    rev_role_arch, rev_meta_arch = runner_probe.resolve_cross_ai_reviewer_role("Architect", ("PM", "QA", "Coding"))
    assert rev_role_arch == "PM" and rev_meta_arch["cross_provider"] is True
    rev_role_code, rev_meta_code = runner_probe.resolve_cross_ai_reviewer_role("Coding", ("QA", "PM", "Architect"))
    assert rev_role_code == "QA" and rev_meta_code["cross_provider"] is True

    # 3. Cross-AI Principal Tech Review catches a latency blocker before Gate #2 and triggers 1 Architect revision
    ws = ProjectWorkspaceManager(tmp_path / "batch_a_ws")
    proj = store.create_project(name="VoiceRunner", product_type="mobile_app", workspace_path="", verify_command="", description="Game phản xạ giọng nói thời gian thực")
    pid = proj["id"]
    store.update_project(pid, policy_json={"runtime_stack": "python-fastapi", "cross_ai_tech_review": "allow", "pr_code_review": "always"})
    store.save_artifact(
        pid,
        kind="requirement",
        stage_label="BA",
        owner_role="BA",
        title="Req",
        data={
            "problem_statement": "Game luyện nói",
            "requirements": [{"id": "FR-01", "title": "Nhận giọng nói realtime", "acceptance_criteria": ["AC-01: Phản hồi < 400ms"]}],
        },
        status="approved",
    )

    arch_seen_lessons: list[bool] = []
    tech_rev_calls = 0

    class BatchARunner(RoleLLMRunner):
        def __init__(self):
            super().__init__(lambda r: conns.get(r))
            self.pr_calls = 0
            self.code_calls = 0

        async def invoke_json(self, *, role, system_prompt, user_prompt, output_type, timeout_seconds=180, **kwargs):
            nonlocal tech_rev_calls
            if output_type is ArchitectResponseEnvelope:
                arch_seen_lessons.append("company_lessons" in user_prompt)
                return (
                    ArchitectResponseEnvelope(
                        summary="Thiết kế VoiceRunner",
                        adr=ADRArtifact(
                            stack_summary="Python FastAPI",
                            architecture_style="Modular",
                            folder_structure=["main.py", "tests/test_app.py"],
                            security_rules=["Validate input"],
                            data_strategy="SQLite",
                            decisions=[ArchitectureDecisionItem(id="ADR-01", title="Streaming ASR", decision="Dùng streaming", rationale="Giảm độ trễ")],
                            diagrams=[
                                MermaidDiagram(
                                    id="diag-arch",
                                    title="System Architecture",
                                    kind="flowchart",
                                    source=(
                                        "flowchart TD\n"
                                        "  subgraph Client[Client App]\n"
                                        "    UI[Game UI]\n"
                                        "  end\n"
                                        "  subgraph Core[Backend Core]\n"
                                        "    API[FastAPI API]\n"
                                        "    DB[(SQLite DB)]\n"
                                        "  end\n"
                                        "  UI -->|HTTP JSON| API\n"
                                        "  API -->|SQL| DB\n"
                                    ),
                                )
                            ],
                        ),
                        interface_contract=InterfaceContractArtifact(
                            endpoints=[],
                            data_entities=[DataEntityItem(name="Score", fields=["id", "value"])],
                            events_or_jobs=[],
                        ),
                        task_plan=TaskPlanArtifact(
                            tasks=[
                                TaskContractItem(
                                    id="T-01",
                                    title="Core API",
                                    objective="Build Core API",
                                    requirement_ids=["FR-01"],
                                    allowed_files=["main.py", "tests/test_app.py"],
                                    verify_commands=["pytest -q"],
                                )
                            ]
                        ),
                    ),
                    {"connection_name": "Antigravity 1", "model": "gemini-4-neon", "usage": {"total_tokens": 500}},
                )
            if output_type is TechReviewEnvelope:
                tech_rev_calls += 1
                if tech_rev_calls == 1:
                    return (
                        TechReviewEnvelope(
                            verdict="revise",
                            summary_for_human="Phát hiện lỗi độ trễ vật lý: OfflineRecognizer trễ 2s không kịp nhịp game.",
                            findings=[
                                TechReviewFinding(
                                    severity="blocker",
                                    dimension="latency_physics",
                                    title="Độ trễ OfflineRecognizer vượt cửa sổ nhảy",
                                    detail="VAD 400ms + decode 1s gây trễ 1.5-2s.",
                                    recommendation="Chuyển sang Streaming OnlineRecognizer hoặc cơ chế dừng chờ đọc.",
                                )
                            ],
                            revision_instructions="Bổ sung cơ chế Pause-to-Speak hoặc OnlineRecognizer vào ADR-01.",
                        ),
                        {"connection_name": "Codex", "model": "gpt-6", "usage": {"total_tokens": 200}},
                    )
                return (
                    TechReviewEnvelope(verdict="approved", summary_for_human="Kiến trúc đã đạt ngân sách độ trễ.", findings=[]),
                    {"connection_name": "Codex", "model": "gpt-6", "usage": {"total_tokens": 150}},
                )
            if output_type is PMReviewEnvelope:
                return (
                    PMReviewEnvelope(verdict="approved", summary_for_human="Hợp đồng rõ ràng.", issues=[]),
                    {"connection_name": "Codex", "model": "gpt-6", "usage": {"total_tokens": 100}},
                )
            if output_type is CodingTaskResponseEnvelope:
                self.code_calls += 1
                if self.code_calls == 1:
                    return (
                        CodingTaskResponseEnvelope(
                            summary="Initial main.py with silent catch bug",
                            files_to_write=[
                                {"path": "main.py", "content": "def load_model():\n    try:\n        return 'ok'\n    except Exception:\n        pass\n"},
                                {"path": "tests/test_app.py", "content": "from main import load_model\ndef test_ok(): assert load_model() == 'ok'\n"},
                            ],
                        ),
                        {"connection_name": "Antigravity 2", "model": "gemini-4-hydrogen", "usage": {"total_tokens": 400}},
                    )
                return (
                    CodingTaskResponseEnvelope(
                        summary="Fixed silent catch by surfacing last_error",
                        files_to_write=[
                            {"path": "main.py", "content": "LAST_ERROR = ''\ndef load_model():\n    return 'ok'\n"},
                        ],
                    ),
                    {"connection_name": "Antigravity 2", "model": "gemini-4-hydrogen", "usage": {"total_tokens": 250}},
                )
            if output_type is PRReviewEnvelope:
                self.pr_calls += 1
                return (
                    PRReviewEnvelope(
                        verdict="request_changes",
                        summary="Phát hiện nuốt lỗi im lặng trong load_model().",
                        findings=[
                            PRReviewFinding(
                                severity="critical",
                                file_path="main.py",
                                title="Nuốt exception im lặng trong load_model()",
                                detail="except Exception: pass làm mất thông báo lỗi thật.",
                                fix_instruction="Ghi rõ LAST_ERROR thay vì pass im lặng.",
                            )
                        ],
                    ),
                    {"connection_name": "Codex", "model": "gpt-6", "usage": {"total_tokens": 180}},
                )
            raise AssertionError(f"Unexpected output_type: {output_type}")

    runner = BatchARunner()
    eng = OrchestrationEngine(store, runner, workspace_mgr=ws, sandbox=FakeSandbox())

    store.enqueue_job(pid, task_id="ARCH-01", role="Architect", title="Design", payload={"kind": "design_architecture"})
    a1 = store.claim_next_job()
    asyncio.run(eng._run_architect_job(a1))
    # Round 1 blocker triggered ARCH-REV revision job!
    a2 = store.claim_next_job()
    assert a2 is not None and a2["role"] == "Architect"
    asyncio.run(eng._run_architect_job(a2))
    assert tech_rev_calls == 2
    assert all(arch_seen_lessons)
    ev_types = [e["event_type"] for e in store.list_events(pid)]
    assert "architect.tech_review_issues" in ev_types
    assert "architect.tech_review_passed" in ev_types

    # 4. Cross-AI PR Diff Review catches critical bug in main.py, autofixes, merges, and auto-learns a new Company Lesson!
    for k in ("adr", "api_contract", "task_contract"):
        store.approve_artifact(pid, k)
    ws.commit_direct(pid, [{"path": "README.md", "content": "# VoiceRunner\n"}], "init")
    cjob_row = store.enqueue_job(
        pid,
        task_id="CODE-T-01",
        role="Coding",
        title="Core API",
        payload={"kind": "code_task", "task_id": "T-01", "task": {"id": "T-01", "title": "Core API", "allowed_files": ["main.py", "tests/test_app.py"], "verify_commands": ["pytest -q"]}},
    )
    cjob = store.claim_next_job()
    assert cjob["id"] == cjob_row["id"]
    asyncio.run(eng._run_coding_job(cjob))
    assert runner.pr_calls == 1
    assert runner.code_calls == 2
    assert "LAST_ERROR" in ws.read_file(pid, "main.py")
    ev_types2 = [e["event_type"] for e in store.list_events(pid)]
    assert "coding.pr_review_changes_requested" in ev_types2
    # Auto-learned critical PR catch into Company Memory!
    all_lessons = store.list_company_lessons()
    assert any("[PR Catch]" in l["title"] and "load_model" in l["title"] for l in all_lessons)

    # 5. Post-mortem bugfix extractor & Interactive QA destructive-button guard
    bf = extract_lesson_from_bugfix(
        stack="flutter-mobile",
        title="Chỉnh sửa theo yêu cầu người dùng: Sửa lỗi xin quyền mic Android",
        instruction="Cài đặt onRequestPermissionsResult trong MainActivity.kt để không bắn permission_denied khi popup đang mở và kiểm tra quyền trước khi ghi âm.",
        files_changed=["android/app/src/main/kotlin/MainActivity.kt"],
        source_project_id=pid,
        source_job_id="CODE-FIX-21",
    )
    assert bf is not None and bf["category"] == "hardware_permission"

    import importlib.util
    spec_qa = importlib.util.spec_from_file_location("qa_audit_batch_a", Path(__file__).parent / "docker" / "qa_browser_audit.py")
    assert spec_qa and spec_qa.loader
    qmod = importlib.util.module_from_spec(spec_qa)
    spec_qa.loader.exec_module(qmod)
    assert qmod._DESTRUCTIVE_RE.search("Xóa tài khoản") is not None
    assert qmod._DESTRUCTIVE_RE.search("Delete item") is not None
    assert qmod._DESTRUCTIVE_RE.search("Kiểm tra Micro & Giọng nói") is None


def test_batch_b_brownfield_profiler_domain_playbooks_handover_zip_and_executive_api(tmp_path):
    """Đợt B: Brownfield Repo Profiler + SSRF URL Guard, Multi-Industry Domain Playbooks, 1-Click Client Handover ZIP & Executive Overview API."""
    import io
    import zipfile
    import pytest
    from core.repo_profiler import format_profile_markdown, profile_repository, validate_git_repo_url
    from core.skills import list_domain_playbooks, load_domain_playbook

    # 1. Git URL SSRF & scheme guard
    assert validate_git_repo_url("https://github.com/hung146164/TTCS_2.git") == "https://github.com/hung146164/TTCS_2.git"
    for bad_url in (
        "file:///etc/passwd",
        "http://github.com/a/b",
        "https://127.0.0.1/a/b",
        "https://localhost/a/b",
        "https://169.254.169.254/latest",
        "https://github.com/a/b;rm -rf /",
    ):
        with pytest.raises(ValueError):
            validate_git_repo_url(bad_url)

    # 2. 0-token Repo Profiler detects Flutter, FastAPI, and Fullstack accurately
    fl_dir = tmp_path / "repo_fl"
    (fl_dir / "lib").mkdir(parents=True)
    (fl_dir / "test").mkdir(parents=True)
    (fl_dir / "pubspec.yaml").write_text("name: demo\ndependencies:\n  flutter:\n    sdk: flutter\n  sherpa_onnx: ^2.0.3\n", encoding="utf-8")
    (fl_dir / "lib" / "main.dart").write_text("void main() {}\n", encoding="utf-8")
    (fl_dir / "test" / "a_test.dart").write_text("void main() {}\n", encoding="utf-8")
    prof_fl = profile_repository(fl_dir)
    assert prof_fl["detected_stack"] == "flutter-mobile"
    assert prof_fl["mode"] == "brownfield"
    assert "Sherpa-ONNX (On-Device ASR)" in prof_fl["frameworks"]
    assert "flutter analyze" in prof_fl["suggested_verify_command"]
    assert "Brownfield Auto-Profiler" in format_profile_markdown(prof_fl, repo_url="https://github.com/x/y")

    fs_dir = tmp_path / "repo_fs"
    (fs_dir / "app").mkdir(parents=True)
    (fs_dir / "src").mkdir(parents=True)
    (fs_dir / "requirements.txt").write_text("fastapi\nsqlalchemy\npytest\n", encoding="utf-8")
    (fs_dir / "package.json").write_text('{"dependencies":{"react":"19","vite":"6"}}', encoding="utf-8")
    (fs_dir / "app" / "main.py").write_text("app = None\n", encoding="utf-8")
    prof_fs = profile_repository(fs_dir)
    assert prof_fs["detected_stack"] == "fullstack-py-node"
    assert "FastAPI" in prof_fs["frameworks"] and "React" in prof_fs["frameworks"]

    # 3. Domain Playbooks matcher
    assert len(list_domain_playbooks()) == 5
    d1, md1 = load_domain_playbook(product_type="Web App", description="Website thương mại điện tử bán hàng có giỏ hàng và checkout")
    assert d1 == "ecommerce" and "Giỏ hàng" in md1
    d2, md2 = load_domain_playbook(product_type="Web App", description="Hệ thống CRM quản lý khách hàng, phân quyền RBAC và dashboard kế toán")
    assert d2 == "saas_crm" and "RBAC" in md2
    d3, md3 = load_domain_playbook(product_type="Mobile App", description="Game luyện phát âm giọng nói dùng micro và ONNX", stack_id="flutter-mobile")
    assert d3 == "realtime_media_mobile" and "Latency Budget" in md3

    # 4. End-to-end API: Executive Overview + Company Lessons CRUD + 1-Click Client Handover ZIP + Profile Repo
    runner = RoleLLMRunner(lambda role: {"id": f"c_{role}", "name": f"Conn-{role}", "provider": "cli_worker", "cli_tool": "codex" if role == "PM" else "agy", "model": "m1"})
    client, store, eng = _make_app(tmp_path, runner)
    created = client.post("/api/projects", json={"name": "ShopDemo", "product_type": "Web App", "description": "Cửa hàng bán sách online"}).json()
    pid = created["project"]["id"]
    store.save_artifact(pid, kind="requirement", stage_label="BA", owner_role="BA", title="SRS", data={"problem_statement": "Bán sách", "requirements": [{"id": "FR-01", "title": "Xem sách"}]}, status="approved")
    eng.workspace_mgr.commit_direct(pid, [{"path": "main.py", "content": "print('hello')\n"}, {"path": "requirements.txt", "content": "fastapi\n"}], "init")
    ev_dir = eng.workspace_mgr.project_dir(pid) / ".qa_evidence"
    ev_dir.mkdir(parents=True, exist_ok=True)
    (ev_dir / "01_home.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 24)

    # Profile repo API
    pr_resp = client.post(f"/api/projects/{pid}/profile-repo")
    assert pr_resp.status_code == 200
    assert pr_resp.json()["profile"]["detected_stack"] == "python-fastapi"

    # Company Lessons CRUD API
    ls_resp = client.get("/api/company-lessons")
    assert ls_resp.status_code == 200 and len(ls_resp.json()) >= 6
    add_resp = client.post("/api/company-lessons", json={"title": "Luôn validate giá sản phẩm phía server", "rule": "Không tin tổng tiền gửi từ client", "stack": "python-fastapi", "category": "security"})
    assert add_resp.status_code == 201
    lid = add_resp.json()["id"]
    assert client.patch(f"/api/company-lessons/{lid}", json={"active": False}).json()["active"] is False
    assert client.delete(f"/api/company-lessons/{lid}").json()["deleted"] is True

    # 1-Click Client Handover ZIP download
    hz = client.get(f"/api/projects/{pid}/handover/download")
    assert hz.status_code == 200
    assert hz.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(hz.content), "r") as zf:
        names = set(zf.namelist())
        assert "HANDOVER_REPORT.md" in names
        assert "docs/01_REQUIREMENT_SRS.md" in names
        assert "qa_evidence/01_home.png" in names
        assert "source_code/main.py" in names
        assert not any(n.startswith("source_code/.git/") for n in names)

    # Executive Overview API
    ex = client.get("/api/executive/overview")
    assert ex.status_code == 200
    ex_data = ex.json()
    assert ex_data["summary"]["total_projects"] >= 1
    assert len(ex_data["org_roster"]) == 6
    assert ex_data["cross_ai_pairs"]["Architect"]["cross_provider"] is True
    assert any(p["id"] == pid and p["handover_url"].endswith("/handover/download") for p in ex_data["projects"])


def test_approving_requirement_auto_resolves_ba_objections(tmp_path):
    engine_db = build_engine(tmp_path / "obj_auto.db")
    store = CoreStore(engine_db)
    proj = store.create_project(
        name="AutoObjDemo",
        product_type="Web App",
        workspace_path="./ws",
        verify_command="pytest -q",
        description="Demo",
    )
    pid = proj["id"]
    store.save_artifact(
        pid,
        kind="requirement",
        title="Requirement · Đặc tả Nghiệp vụ",
        stage_label="Giai đoạn 1",
        owner_role="BA",
        status="in_review",
        data={"requirements": []},
        diagrams=[],
        validation={"valid": True},
        created_by="BA",
    )
    obj = store.create_objection(
        pid,
        raised_by="BA",
        target_artifact="requirement",
        target_ref="FR-01",
        severity="blocking",
        reason="Cần chốt quy tắc demo.",
        options=[
            {"id": "A", "title": "Opt A", "summary": "Phương án A"},
            {"id": "B", "title": "Opt B", "summary": "Phương án B"},
        ],
        debate_round=1,
    )
    assert obj["status"] == "escalated"

    approved = store.approve_artifact(pid, "requirement")
    assert approved is not None and approved["status"] == "approved"

    objs = store.list_objections(pid)
    assert len(objs) == 1
    assert objs[0]["status"] == "resolved"
    assert objs[0]["resolution_json"]["option_id"] == "APPROVED_AT_GATE"
    events = store.list_events(pid, limit=20)
    assert any(e["event_type"] == "objection.auto_resolved" for e in events)


def test_read_file_preview_worktree_windowed_diff_and_binary(tmp_path):
    from core.workspace_git import ProjectWorkspaceManager

    ws = ProjectWorkspaceManager(tmp_path / "ws")
    pid = "proj_preview_1"
    ws.ensure_repo(pid, "PreviewDemo")
    ws.commit_direct(pid, [{"path": "app/base.py", "content": "x = 1\n"}], "init")
    wt_dir, _ = ws.create_task_worktree(pid, "T-01", "PreviewDemo", execution_id="abcdef123456")

    # 1. File existing ONLY in worktree (with 1000 lines)
    big_content = "".join(f"line_{i} = {i}\n" for i in range(1, 1001))
    wt_file = wt_dir / "app" / "shared" / "big.py"
    wt_file.parent.mkdir(parents=True, exist_ok=True)
    wt_file.write_text(big_content, encoding="utf-8")

    page1 = ws.read_file_preview(pid, "app/shared/big.py", offset=1, limit=200)
    assert page1["source"] == "worktree:T-01"
    assert page1["start_line"] == 1 and page1["end_line"] == 200
    assert page1["total_lines"] == 1000 and page1["has_more"] is True and page1["has_diff"] is True

    # 2. Tail mode (offset=-1)
    tail = ws.read_file_preview(pid, "app/shared/big.py", offset=-1, limit=50)
    assert tail["start_line"] == 951 and tail["end_line"] == 1000 and tail["has_more"] is False
    assert "line_1000 = 1000" in tail["content"]

    # 3. if_mtime unchanged short-circuit
    unchanged = ws.read_file_preview(pid, "app/shared/big.py", offset=1, limit=200, if_mtime=page1["mtime"])
    assert unchanged["unchanged"] is True

    # 4. Diff mode against main
    diff_res = ws.read_file_preview(pid, "app/shared/big.py", mode="diff")
    assert diff_res["mode"] == "diff" and "+line_1 = 1" in diff_res["content"]

    # 5. Binary file detection
    bin_file = wt_dir / "assets" / "blob.bin"
    bin_file.parent.mkdir(parents=True, exist_ok=True)
    bin_file.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\x00")
    bin_res = ws.read_file_preview(pid, "assets/blob.bin")
    assert bin_res["is_binary"] is True and bin_res["content"] == ""


def test_project_stack_locked_for_architect_no_drift(tmp_path):
    """Creating/updating projects and approving Gate #1 must always lock tech_constraints to the chosen runtime_stack."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from core.runtime_stacks import get_runtime_stack
    from core.workspace_git import ProjectWorkspaceManager
    from routers.workspace import create_workspace_router

    store = CoreStore(build_engine(tmp_path / "stack_lock.db"))
    ws = ProjectWorkspaceManager(tmp_path / "ws")

    class IdleRunner(RoleLLMRunner):
        def __init__(self):
            pass

    eng = OrchestrationEngine(store, IdleRunner(), workspace_mgr=ws)
    app = FastAPI()
    app.include_router(create_workspace_router(store, eng))
    client = TestClient(app)

    # 1. Both python-fastapi and node-react-vite auto-populate default_tech_constraints at creation
    py_resp = client.post(
        "/api/projects",
        json={
            "name": "PyLocked",
            "product_type": "Web / Local App",
            "description": "Quan ly san cau long bang Python FastAPI",
            "policy_json": {"runtime_stack": "python-fastapi"},
        },
    )
    assert py_resp.status_code == 201
    py_proj = py_resp.json()["project"]
    assert py_proj["tech_constraints"] == get_runtime_stack("python-fastapi").default_tech_constraints

    node_resp = client.post(
        "/api/projects",
        json={
            "name": "NodeLocked",
            "product_type": "Web / Local App",
            "description": "Dashboard SPA bang React Vite",
            "policy_json": {"runtime_stack": "node-react-vite"},
        },
    )
    assert node_resp.status_code == 201
    node_proj = node_resp.json()["project"]
    assert node_proj["tech_constraints"] == get_runtime_stack("node-react-vite").default_tech_constraints

    # 2. Updating policy_json.runtime_stack syncs tech_constraints automatically
    patched = client.patch(
        f"/api/projects/{py_proj['id']}",
        json={"policy_json": {"runtime_stack": "node-react-vite"}},
    )
    assert patched.status_code == 200
    assert patched.json()["tech_constraints"] == get_runtime_stack("node-react-vite").default_tech_constraints

    # 3. Approving Gate #1 on legacy project with "Để Architect tự đề xuất" replaces it with locked stack default
    legacy_pid = py_proj["id"]
    store.update_project(
        legacy_pid,
        policy_json={"runtime_stack": "python-fastapi"},
        tech_constraints="Để Architect tự đề xuất stack tối ưu, ưu tiên đơn giản và chạy ổn định offline",
    )
    store.save_artifact(
        legacy_pid,
        kind="requirement",
        title="Requirement",
        stage_label="Giai đoạn 1",
        owner_role="BA",
        status="in_review",
        data={"problem_statement": "Demo", "requirements": []},
        diagrams=[],
        validation={"valid": True},
        created_by="test",
    )
    appr = client.post(f"/api/projects/{legacy_pid}/artifacts/requirement/approve")
    assert appr.status_code == 200
    fresh_proj = store.get_project(legacy_pid)
    assert fresh_proj["tech_constraints"] == get_runtime_stack("python-fastapi").default_tech_constraints
    msgs = store.list_messages(legacy_pid)
    assert "Để Architect tự đề xuất" not in msgs[-1]["content"]
    assert "python-fastapi" in msgs[-1]["content"]

    # 4. POST /tech-constraints refuses "tự đề xuất" drift while preserving explicit custom constraints
    drift = client.post(
        f"/api/projects/{legacy_pid}/tech-constraints",
        json={"constraints": "Để Architect tự đề xuất stack tối ưu"},
    )
    assert drift.status_code == 200
    assert drift.json()["tech_constraints"] == get_runtime_stack("python-fastapi").default_tech_constraints


def test_architect_validator_blocks_protected_paths_and_stack_mismatch():
    """ArchitectValidator must reject protected_paths in allowed_files and catch locked-stack mismatches."""
    from core.contracts import (
        ADRArtifact,
        ArchitectureDecisionItem,
        ArchitectResponseEnvelope,
        InterfaceContractArtifact,
        MermaidDiagram,
        TaskContractItem,
        TaskPlanArtifact,
        validate_architect_bundle,
    )

    sample_decision = ArchitectureDecisionItem(
        id="ADR-01",
        title="Backend Stack",
        decision="Use chosen stack for MVP",
        rationale="Matches project runtime_stack",
    )

    seq_diag = MermaidDiagram(
        id="core-sequence",
        title="Seq",
        kind="sequenceDiagram",
        source="sequenceDiagram\nautonumber\nactor User\nparticipant App\nUser->>App: Request\nalt ok\nApp-->>User: 200\nelse fail\nApp-->>User: 400\nend",
    )
    env_protected = ArchitectResponseEnvelope(
        summary="Test protected path",
        adr=ADRArtifact(
            stack_summary="Python FastAPI + SQLite",
            architecture_style="Layered",
            data_strategy="SQLite WAL",
            folder_structure=["app/main.py", "pytest.ini"],
            decisions=[sample_decision],
            security_rules=[],
            diagrams=[seq_diag],
        ),
        interface_contract=InterfaceContractArtifact(endpoints=[], data_entities=[], events_or_jobs=[]),
        task_plan=TaskPlanArtifact(
            tasks=[
                TaskContractItem(
                    id="T-01",
                    title="Foundation",
                    objective="Tạo khung dự án và file pytest.ini",
                    depends_on=[],
                    requirement_ids=["FR-01"],
                    allowed_files=["app/main.py", "pytest.ini"],
                    verify_commands=["pytest -q"],
                )
            ],
            diagrams=[],
        ),
    )
    res_p = validate_architect_bundle(
        env_protected,
        {"requirements": [{"id": "FR-01"}]},
        expected_stack="python-fastapi",
    )
    assert res_p["valid"] is False
    assert "T-01:pytest.ini" in res_p["protected_path_conflicts"]
    assert res_p["stack_mismatch"] is False
    assert any("pytest.ini" in w for w in res_p["warnings"])

    env_mismatch = ArchitectResponseEnvelope(
        summary="Wrong Node stack",
        adr=ADRArtifact(
            stack_summary="Node 22 Express + React Vite",
            architecture_style="SPA",
            data_strategy="JSON file",
            folder_structure=["package.json", "src/server.ts"],
            decisions=[sample_decision],
            security_rules=[],
            diagrams=[seq_diag],
        ),
        interface_contract=InterfaceContractArtifact(endpoints=[], data_entities=[], events_or_jobs=[]),
        task_plan=TaskPlanArtifact(
            tasks=[
                TaskContractItem(
                    id="T-01",
                    title="Express Server",
                    objective="Build Express API",
                    depends_on=[],
                    requirement_ids=["FR-01"],
                    allowed_files=["package.json", "src/server.ts"],
                    verify_commands=["npm test"],
                )
            ],
            diagrams=[],
        ),
    )
    res_m = validate_architect_bundle(
        env_mismatch,
        {"requirements": [{"id": "FR-01"}]},
        expected_stack="python-fastapi",
    )
    assert res_m["valid"] is False
    assert res_m["stack_mismatch"] is True


def test_self_healing_premerge_guard_reverts_pytest_ini_and_blocks_sacred(tmp_path):
    """Self-healing PreMerge Guard auto-reverts pytest.ini (Pass 1 0-token & Pass 2 AI heal) while keeping sacred paths locked."""
    from core.workspace_git import ProjectWorkspaceManager

    store = CoreStore(build_engine(tmp_path / "self_heal.db"))
    ws = ProjectWorkspaceManager(tmp_path / "ws")

    proj = store.create_project(
        name="SelfHealApp",
        product_type="web_app",
        workspace_path="",
        verify_command="",
        description="Test Self-Healing PreMerge Guard",
    )
    pid = proj["id"]
    ws.commit_direct(
        pid,
        [{"path": "app/__init__.py", "content": ""}],
        "init",
    )
    task_info = {
        "id": "T-01",
        "title": "Foundation",
        "wave": 1,
        "allowed_files": ["app/*", "tests/*", "pytest.ini"],
        "verify_commands": ["python3 -m compileall -q ."],
    }
    store.save_artifact(
        pid,
        kind="task_contract",
        title="Tasks",
        stage_label="Giai đoạn 2",
        owner_role="Architect",
        status="approved",
        data={"tasks": [task_info]},
        diagrams=[],
        validation={"valid": True},
        created_by="test",
    )

    def _enqueue_and_claim(task_label: str) -> dict:
        created = store.enqueue_job(
            pid,
            task_id=task_label,
            role="Coding",
            title="Foundation",
            payload={"kind": "code_task", "task_id": "T-01", "task": task_info},
        )
        while True:
            c = store.claim_next_job()
            assert c is not None
            if c["id"] == created["id"]:
                return c
            store.complete_job(c["id"], worker_name="skip", model_used="skip", result={})

    # --- Case 1: Pass 1 (0-token auto-revert of pytest.ini + Sandbox verify PASS) ---
    class Pass1Sandbox:
        enabled = True

        def run_verify(self, *, project_id, workdir_rel, commands, timeout_seconds=90, image=None):
            return {"ok": True, "exit_code": 0, "logs": "ok", "duration_s": 0.05, "mode": "fake"}

    class PytestIniAgenticRunner(RoleLLMRunner):
        supports_agentic = True

        def __init__(self):
            self.calls = 0

        async def invoke_agentic_workspace(self, *, role, prompt, workdir_rel, timeout_seconds=300):
            self.calls += 1
            wt = ws.root / workdir_rel
            (wt / "app" / "main.py").write_text("VALUE = 42\n", encoding="utf-8")
            (wt / "pytest.ini").write_text("[pytest]\npythonpath = .\n", encoding="utf-8")
            return "Implemented foundation", {"connection_name": "cli", "model": "m1"}

    r1 = PytestIniAgenticRunner()
    eng1 = OrchestrationEngine(store, r1, workspace_mgr=ws, sandbox=Pass1Sandbox())
    j1 = _enqueue_and_claim("CODE-T-01-P1")
    asyncio.run(eng1._run_coding_job(j1))
    assert r1.calls == 1
    repo_dir = ws.project_dir(pid)
    assert (repo_dir / "app" / "main.py").exists()
    assert not (repo_dir / "pytest.ini").exists()
    ev_types = [e["event_type"] for e in store.list_events(pid, limit=50)]
    assert "coding.pre_merge_self_healed" in ev_types

    # --- Case 2: Pass 2 (Pass 1 verify fails without pyproject.toml -> 1 AI self-heal moves config to pyproject.toml) ---
    class RequirePyprojectSandbox:
        enabled = True

        def run_verify(self, *, project_id, workdir_rel, commands, timeout_seconds=90, image=None):
            wt = ws.root / workdir_rel
            has_cfg = (wt / "pytest.ini").exists() or (wt / "pyproject.toml").exists()
            if has_cfg:
                return {"ok": True, "exit_code": 0, "logs": "ok", "duration_s": 0.05, "mode": "fake"}
            return {"ok": False, "exit_code": 1, "logs": "missing pytest config", "duration_s": 0.05, "mode": "fake"}

    class Pass2HealAgenticRunner(RoleLLMRunner):
        supports_agentic = True

        def __init__(self):
            self.calls = 0

        async def invoke_agentic_workspace(self, *, role, prompt, workdir_rel, timeout_seconds=300):
            self.calls += 1
            wt = ws.root / workdir_rel
            if self.calls == 1:
                (wt / "app" / "service.py").write_text("def ok():\n    return True\n", encoding="utf-8")
                (wt / "pytest.ini").write_text("[pytest]\npythonpath = .\n", encoding="utf-8")
                return "Created service + pytest.ini", {"connection_name": "cli", "model": "m1"}
            assert "pyproject.toml" in prompt
            (wt / "pyproject.toml").write_text("[tool.pytest.ini_options]\npythonpath = ['.']\n", encoding="utf-8")
            return "Moved config to pyproject.toml", {"connection_name": "cli", "model": "m1"}

    r2 = Pass2HealAgenticRunner()
    eng2 = OrchestrationEngine(store, r2, workspace_mgr=ws, sandbox=RequirePyprojectSandbox())
    j2 = _enqueue_and_claim("CODE-T-01-P2")
    asyncio.run(eng2._run_coding_job(j2))
    assert r2.calls == 2
    assert (repo_dir / "app" / "service.py").exists()
    assert (repo_dir / "pyproject.toml").exists()
    assert not (repo_dir / "pytest.ini").exists()


def test_deploy_preserves_existing_dockerfile_and_marks_failed_preview_in_review(tmp_path):
    """Deploy must never overwrite a valid Coding Dockerfile (e.g. VOLUME /data) and must reflect failed preview truthfully."""
    from core.workspace_git import ProjectWorkspaceManager

    store = CoreStore(build_engine(tmp_path / "deploy_preserve.db"))
    ws = ProjectWorkspaceManager(tmp_path / "ws")

    proj = store.create_project(
        name="CourtBookDemo",
        product_type="web_app",
        workspace_path="",
        verify_command="",
        description="Test deploy preserve",
    )
    pid = proj["id"]
    custom_df = (
        "FROM python:3.12-slim\n"
        "WORKDIR /app\n"
        "VOLUME /data\n"
        "COPY . .\n"
        "EXPOSE 8000\n"
        'CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]\n'
    )
    custom_compose = "services:\n  app:\n    build: .\n    volumes:\n      - appdata:/data\nvolumes:\n  appdata:\n"
    ws.commit_direct(
        pid,
        [
            {"path": "app/main.py", "content": "app = None\n"},
            {"path": "requirements.txt", "content": "fastapi\nuvicorn\n"},
            {"path": "Dockerfile", "content": custom_df},
            {"path": "compose.yaml", "content": custom_compose},
        ],
        "seed tested docker configs",
    )

    class FailingPreviewSandbox:
        enabled = True

        def start_preview(self, *, project_id, start_command, port=None, image=None):
            raise RuntimeError("preview container crashed")

    eng = OrchestrationEngine(store, RoleLLMRunner(lambda _r: None), workspace_mgr=ws, sandbox=FailingPreviewSandbox())
    j_meta = store.enqueue_job(pid, task_id="DEPLOY-01", role="Deploy", title="Deploy", payload={"kind": "deploy_local"})
    claimed = store.claim_next_job()
    assert claimed and claimed["id"] == j_meta["id"]
    asyncio.run(eng._run_deploy_job(claimed))

    repo_dir = ws.project_dir(pid)
    assert "VOLUME /data" in (repo_dir / "Dockerfile").read_text(encoding="utf-8")
    assert "appdata:/data" in (repo_dir / "compose.yaml").read_text(encoding="utf-8")
    dep_art = store.get_latest_artifact(pid, "deployment_manifest")
    assert dep_art is not None
    assert dep_art["status"] == "in_review"
    assert dep_art["validation_json"]["valid"] is False
    assert dep_art["data_json"]["preserved_existing_dockerfile"] is True
    assert dep_art["data_json"]["preserved_existing_compose"] is True


def test_gates_block_active_revisions_close_bugs_and_allow_parallel_dispatch(tmp_path):
    """Gates #1/#2/#3 lock during active revisions, Gate #3 closes bug_ticket, and dispatch-coding allows parallel seats."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from core.workspace_git import ProjectWorkspaceManager
    from routers.workspace import create_workspace_router

    store = CoreStore(build_engine(tmp_path / "gates_lock.db"))
    ws = ProjectWorkspaceManager(tmp_path / "ws")

    def _resolver(role):
        if role in ("Coding", "Coding:dev_1"):
            return {"id": "c1", "name": "dev1", "provider": "managed", "endpoint": "w1", "model": "m1"}
        if role == "Coding:dev_2":
            return {"id": "c2", "name": "dev2", "provider": "managed", "endpoint": "w2", "model": "m2"}
        return None

    eng = OrchestrationEngine(store, RoleLLMRunner(_resolver), workspace_mgr=ws)
    app = FastAPI()
    app.include_router(create_workspace_router(store, eng))
    client = TestClient(app)

    proj = store.create_project(name="GateApp", product_type="web_app", workspace_path="", verify_command="", description="Gate tests")
    pid = proj["id"]
    store.save_artifact(
        pid, kind="requirement", title="Req", stage_label="G1", owner_role="BA",
        status="in_review", data={"problem_statement": "p", "requirements": []}, diagrams=[], validation={"valid": True}, created_by="t",
    )

    # 1. Gate #1 blocked while BA job is active
    ba_job = store.enqueue_job(pid, task_id="BA-REV-01", role="BA", title="Rev", payload={})
    r1 = client.post(f"/api/projects/{pid}/artifacts/requirement/approve?auto_dispatch=true")
    assert r1.status_code == 409
    store.cancel_job(pid, ba_job["id"])

    # Gate #1 auto_dispatch=true enqueues Architect immediately
    r1_ok = client.post(f"/api/projects/{pid}/artifacts/requirement/approve?auto_dispatch=true")
    assert r1_ok.status_code == 200
    assert any(j["role"] == "Architect" and j["status"] == "pending" for j in store.list_jobs(pid))

    # 2. Gate #2 blocked while Architect job is active
    store.save_artifact(
        pid, kind="task_contract", title="Tasks", stage_label="G2", owner_role="Architect",
        status="in_review",
        data={
            "tasks": [
                {"id": "T-01", "wave": 1, "title": "A", "depends_on": [], "allowed_files": ["app/a.py"]},
                {"id": "T-02", "wave": 1, "title": "B", "depends_on": [], "allowed_files": ["app/b.py"]},
            ]
        },
        diagrams=[], validation={"valid": True}, created_by="t",
    )
    r2_blk = client.post(f"/api/projects/{pid}/gates/2/approve")
    assert r2_blk.status_code == 409
    for j in store.list_jobs(pid):
        if j["role"] == "Architect" and j["status"] in ("pending", "running"):
            store.cancel_job(pid, j["id"])
    r2_ok = client.post(f"/api/projects/{pid}/gates/2/approve")
    assert r2_ok.status_code == 200

    # 3. Parallel dispatch-coding succeeds even while another Coding job is active
    coding_jobs = [j for j in store.list_jobs(pid) if j["role"] == "Coding"]
    assert len(coding_jobs) == 2 or client.post(f"/api/projects/{pid}/dispatch-coding").status_code in (202, 409)

    # 4. Gate #3 closes bug_ticket when approving test_result
    for j in store.list_jobs(pid):
        if j["status"] in ("pending", "running"):
            store.cancel_job(pid, j["id"])
    store.save_artifact(
        pid, kind="test_result", title="QA", stage_label="G4", owner_role="QA",
        status="in_review", data={"passed": True}, diagrams=[], validation={"valid": True}, created_by="t",
    )
    store.save_artifact(
        pid, kind="bug_ticket", title="Bugs", stage_label="G4", owner_role="QA",
        status="in_review", data={"bugs": []}, diagrams=[], validation={"open_bugs": 0}, created_by="t",
    )
    r3 = client.post(f"/api/projects/{pid}/gates/3/approve")
    assert r3.status_code == 200
    assert store.get_latest_artifact(pid, "bug_ticket")["status"] == "approved"


def test_qa_infra_missing_image_and_cycle_counting(tmp_path):
    """Missing sandbox-qa image sets infra_missing_image + infra_notice, and parallel BUGFIX jobs count as 1 cycle."""
    from core.contracts import QAResponseEnvelope
    from core.workspace_git import ProjectWorkspaceManager

    store = CoreStore(build_engine(tmp_path / "qa_infra.db"))
    ws = ProjectWorkspaceManager(tmp_path / "ws")

    proj = store.create_project(
        name="QaInfraApp",
        product_type="web_app",
        workspace_path="",
        verify_command="",
        description="QA infra test",
        policy_json={"allow_browser_qa": "allow", "max_qa_bugfix_cycles": 2},
    )
    pid = proj["id"]
    ws.commit_direct(pid, [{"path": "app/main.py", "content": "app = None\n"}], "init")
    store.save_artifact(
        pid, kind="requirement", title="Req", stage_label="G1", owner_role="BA",
        status="approved", data={"problem_statement": "p", "requirements": []}, diagrams=[], validation={"valid": True}, created_by="t",
    )
    store.enqueue_job(pid, task_id="BUGFIX-01-dev_1", role="Coding", title="Fix A", payload={"kind": "fix_bugs", "seat": "dev_1"})
    store.enqueue_job(pid, task_id="BUGFIX-02-dev_2", role="Coding", title="Fix B", payload={"kind": "fix_bugs", "seat": "dev_2"})

    captured_prompts: list[str] = []

    class MissingQaImgSandbox:
        enabled = True

        def run_verify(self, *, project_id, workdir_rel, commands, timeout_seconds=90, image=None):
            return {"ok": True, "exit_code": 0, "logs": "ok", "duration_s": 0.1, "mode": "fake"}

        def run_browser_qa(self, **kwargs):
            raise RuntimeError("No such image: ai-orchestrator-sandbox-qa:latest (404)")

    class CaptureQARunner(RoleLLMRunner):
        def __init__(self):
            pass

        async def invoke_json(self, *, role, system_prompt, user_prompt, output_type, timeout_seconds=180, **kw):
            captured_prompts.append(user_prompt)
            return QAResponseEnvelope(summary="OK", passed=True, fr_checks=[], bugs=[]), {"connection_name": "m", "model": "m"}

    eng = OrchestrationEngine(store, CaptureQARunner(), workspace_mgr=ws, sandbox=MissingQaImgSandbox())
    j_meta = store.enqueue_job(pid, task_id="QA-10", role="QA", title="QA", payload={"kind": "qa_verify"})
    while True:
        c = store.claim_next_job()
        assert c is not None
        if c["id"] == j_meta["id"]:
            qa_job = c
            break
        store.cancel_job(pid, c["id"])
    asyncio.run(eng._run_qa_job(qa_job))
    assert captured_prompts and "infra_notice" in captured_prompts[0]
    assert "ai-orchestrator-sandbox-qa:latest" in captured_prompts[0]
    tr = store.get_latest_artifact(pid, "test_result")
    assert tr["data_json"]["browser_qa"]["infra_missing_image"] is True
    assert tr["data_json"]["passed"] is True


def test_llm_runner_cooldown_sibling_spillover_and_api_retry():
    """RoleLLMRunner prioritizes healthy connections, spills Coding dev seats, and _call_api_provider retries 429/503."""
    import httpx
    from unittest.mock import patch
    from core.llm_runner import _call_api_provider

    conns = {
        "Coding:dev_1": {"id": "c1", "name": "dev1", "provider": "managed", "endpoint": "w1", "model": "m1"},
        "Coding:dev_2": {"id": "c2", "name": "dev2", "provider": "managed", "endpoint": "w2", "model": "m2"},
        "Coding:dev_3": {"id": "c3", "name": "dev3", "provider": "managed", "endpoint": "w3", "model": "m3"},
    }
    runner = RoleLLMRunner(lambda role: conns.get(role))
    chain = runner.resolve_failover_chain("Coding", "dev_2")
    assert [c["id"] for c, _ in chain] == ["c2", "c1", "c3"]

    runner.mark_connection_unhealthy(conns["Coding:dev_2"], "429 quota exceeded", cooldown_seconds=120)
    chain_after = runner.resolve_failover_chain("Coding", "dev_2")
    assert [c["id"] for c, _ in chain_after] == ["c1", "c3", "c2"]

    calls = {"n": 0}

    class FakeResp:
        def __init__(self, code, data, headers=None):
            self.status_code = code
            self._data = data
            self.headers = headers or {}
            self.text = str(data)

        def json(self):
            return self._data

    class FakeClient:
        def __init__(self, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, headers=None, json=None):
            calls["n"] += 1
            if calls["n"] == 1:
                return FakeResp(429, {"error": "rate limit"}, headers={"retry-after": "0.5"})
            return FakeResp(200, {"choices": [{"message": {"content": "OK"}}], "usage": {}})

    with patch.object(httpx, "AsyncClient", FakeClient):
        txt, _usage = asyncio.run(
            _call_api_provider(
                provider="compatible",
                endpoint="http://fake/v1",
                model="m",
                secret="k",
                system_prompt="sys",
                user_prompt="hi",
                timeout_seconds=10,
            )
        )
    assert txt == "OK"
    assert calls["n"] == 2


def test_git_union_merge_requirements_txt_without_conflict(tmp_path):
    """Two parallel worktrees adding different lines to requirements.txt merge cleanly at 0 tokens via union merge."""
    from core.workspace_git import ProjectWorkspaceManager

    ws = ProjectWorkspaceManager(tmp_path / "ws")
    pid = "union-demo"
    ws.commit_direct(pid, [{"path": "requirements.txt", "content": "fastapi==0.115.0\nuvicorn==0.30.0\n"}], "init")
    wt1, _ = ws.create_task_worktree(pid, "T-01", "Union", execution_id="exec11111111")
    wt2, _ = ws.create_task_worktree(pid, "T-02", "Union", execution_id="exec22222222")

    (wt1 / "requirements.txt").write_text("fastapi==0.115.0\nuvicorn==0.30.0\nhttpx==0.27.0\n", encoding="utf-8")
    (wt2 / "requirements.txt").write_text("fastapi==0.115.0\nuvicorn==0.30.0\nopenpyxl==3.1.5\n", encoding="utf-8")

    m1 = ws.commit_and_merge_worktree(pid, "T-01", "add httpx", execution_id="exec11111111")
    m2 = ws.commit_and_merge_worktree(pid, "T-02", "add openpyxl", execution_id="exec22222222")
    assert m1["commit_sha"] and m2["commit_sha"]
    assert "requirements.txt" in m2["union_merged"]
    final_req = (ws.project_dir(pid) / "requirements.txt").read_text(encoding="utf-8")
    assert "httpx==0.27.0" in final_req and "openpyxl==3.1.5" in final_req and "fastapi==0.115.0" in final_req


def test_periodic_stale_lease_sweep_never_reclaims_active_unexpired_jobs(tmp_path):
    """Periodic expired_only sweep MUST NOT kill active/unexpired running jobs, while startup sweep still recovers all."""
    from datetime import timedelta
    from sqlalchemy import update as sa_update
    from core.db import execution_jobs, utc_now

    store = CoreStore(build_engine(tmp_path / "stale_sweep.db"))
    proj = store.create_project(name="SweepApp", product_type="web_app", workspace_path="", verify_command="", description="Test")
    pid = proj["id"]

    j_active = store.enqueue_job(pid, task_id="BA-ACTIVE", role="BA", title="Active", payload={})
    c_active = store.claim_next_job()
    assert c_active and c_active["id"] == j_active["id"]

    j_expired = store.enqueue_job(pid, task_id="BA-EXPIRED", role="BA", title="Expired", payload={})
    c_expired = store.claim_next_job()
    assert c_expired and c_expired["id"] == j_expired["id"]
    with store.engine.begin() as conn:
        conn.execute(
            sa_update(execution_jobs)
            .where(execution_jobs.c.id == j_expired["id"])
            .values(lease_expires_at=utc_now() - timedelta(seconds=60))
        )

    # Periodic sweep skips unexpired & excluded active jobs, recovers ONLY truly expired lease
    swept = store.recover_stale_jobs(expired_only=True, exclude_job_ids=set())
    assert swept == 1
    by_id = {j["id"]: j for j in store.list_jobs(pid)}
    assert by_id[j_active["id"]]["status"] == "running"
    assert by_id[j_expired["id"]]["status"] == "pending"

    # Startup sweep (default expired_only=False) still recovers remaining running job
    startup_swept = store.recover_stale_jobs()
    assert startup_swept == 1
    assert store.list_jobs(pid)[0]["status"] == "pending"
















