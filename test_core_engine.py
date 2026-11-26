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

    def run_verify(self, *, project_id: str, workdir_rel: str, commands: list[str], timeout_seconds: int = 90):
        self.verify_calls.append({"project_id": project_id, "workdir_rel": workdir_rel, "commands": commands})
        if self.fail_first_verify and len(self.verify_calls) == 1:
            return {"ok": False, "exit_code": 1, "logs": "AssertionError: expected 200 got 500", "duration_s": 0.2, "mode": "docker_sandbox"}
        return {"ok": True, "exit_code": 0, "logs": "2 passed in 0.12s", "duration_s": 0.1, "mode": "docker_sandbox"}

    def start_preview(self, *, project_id: str, start_command: str, port: int | None = None):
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
        def run_verify(self, *, project_id, workdir_rel, commands, timeout_seconds=90):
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
    # 3 verify calls during T-01 (initial + 2 autofix rounds) + 1 during T-02 + 1 during QA = 5
    assert len(sandbox.verify_calls) == 5
    tel = snap["telemetry"]
    assert tel["totals"]["completed"] == 7  # PM, BA, Architect, T-01, T-02, QA, Deploy
    # PM(1500) + BA(1500) + Arch(1500) + T-01(4500) + T-02(1500) + QA(1500) + Deploy(1500) = 13500 tokens!
    assert tel["totals"]["total_tokens"] == 13500
    assert tel["totals"]["first_pass_rate"] == 100.0
    coding_stats = next(r for r in tel["by_role"] if r["role"] == "Coding")
    assert coding_stats["total_tokens"] == 6000

    # Verify PATCH policy update persists & logs event
    upd = client.patch(f"/api/projects/{pid}", json={"oversight_mode": "steer", "policy_json": {"max_coding_autofix_rounds": 3}}).json()
    assert upd["oversight_mode"] == "steer"
    assert upd["policy_json"]["max_coding_autofix_rounds"] == 3
    assert upd["policy_json"]["network_install"] == "allow"  # preserved existing policy key!
