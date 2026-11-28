"""
Domain: Pydantic request/response schemas & Markdown artifact exporter for Workspace API.
Public: ProjectCreate, ProjectUpdate, EvidenceCreate, MessageCreate, ArtifactManualEdit,
        TechConstraintsInput, ObjectionResolveInput, PauseInput, _artifact_to_markdown
Depends: pydantic
CalledBy: routers.projects_routes, routers.gates_routes, routers.delivery_routes
"""
from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel, Field

class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    product_type: str = Field(default="Web / Local App", max_length=80)
    workspace_path: str = Field(default="", max_length=500)
    verify_command: str = Field(default="", max_length=500)
    description: str = Field(min_length=1, max_length=6000)
    oversight_mode: str = Field(default="steer", max_length=24)
    policy_json: dict[str, Any] | None = None
    import_repo_url: str = Field(default="", max_length=600)
    import_repo_branch: str = Field(default="", max_length=120)


class RepoImportInput(BaseModel):
    repo_url: str = Field(min_length=8, max_length=600)
    branch: str = Field(default="", max_length=120)


class CompanyLessonCreate(BaseModel):
    title: str = Field(..., min_length=4, max_length=240)
    rule: str = Field(..., min_length=8, max_length=2000)
    stack: str = "general"
    category: str = "general"
    severity: str = "high"
    symptom: str = ""
    root_cause: str = ""
    source_project_id: str = ""


class CompanyLessonPatch(BaseModel):
    title: str | None = None
    rule: str | None = None
    stack: str | None = None
    category: str | None = None
    severity: str | None = None
    symptom: str | None = None
    root_cause: str | None = None
    active: bool | None = None


class ProjectUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    workspace_path: str | None = Field(default=None, max_length=500)
    verify_command: str | None = Field(default=None, max_length=500)
    description: str | None = Field(default=None, max_length=6000)
    oversight_mode: str | None = Field(default=None, max_length=24)
    policy_json: dict[str, Any] | None = None


class EvidenceCreate(BaseModel):
    kind: str = Field(default="Spec / Tài liệu", max_length=80)
    title: str = Field(min_length=1, max_length=240)
    content: str = Field(min_length=1, max_length=40000)


class MessageCreate(BaseModel):
    content: str = Field(min_length=1, max_length=12000)


class ArtifactManualEdit(BaseModel):
    data: dict[str, Any]
    diagrams: list[dict[str, Any]] | None = None


class TechConstraintsInput(BaseModel):
    constraints: str = Field(min_length=1, max_length=2000)


class ObjectionResolveInput(BaseModel):
    option_id: str = Field(min_length=1, max_length=32)
    note: str = Field(default="", max_length=1000)


class PauseInput(BaseModel):
    paused: bool


def _artifact_to_markdown(project_name: str, art: dict[str, Any]) -> str:
    d = art.get("data_json") or {}
    lines = [
        f"# {project_name} — {art['title']} (v{art['version']})",
        f"- **Trạng thái**: {art['status']}",
        f"- **Tạo bởi**: {art['created_by']}",
        "",
    ]
    kind = art["kind"]
    if kind == "requirement":
        if d.get("problem_statement"):
            lines.extend(["## Bài toán", d["problem_statement"], ""])
        if d.get("target_users"):
            lines.extend(["## Đối tượng sử dụng", *[f"- {u}" for u in d["target_users"]], ""])
        if d.get("in_scope"):
            lines.extend(["## Trong phạm vi (In Scope)", *[f"- {x}" for x in d["in_scope"]], ""])
        if d.get("out_of_scope"):
            lines.extend(["## Ngoài phạm vi (Out of Scope)", *[f"- {x}" for x in d["out_of_scope"]], ""])
        lines.append("## Yêu cầu chức năng")
        for r in d.get("requirements") or []:
            lines.append(f"### {r.get('id')} ({r.get('priority', 'P0')}) — {r.get('title')}")
            if r.get("description"):
                lines.append(r["description"])
            for ac in r.get("acceptance_criteria") or []:
                lines.append(f"- {ac}")
            if r.get("evidence_refs"):
                lines.append(f"- *Nguồn*: {', '.join(r['evidence_refs'])}")
            lines.append("")
        if d.get("interfaces"):
            lines.append("## Giao diện / Interfaces")
            for it in d["interfaces"]:
                lines.append(f"- **{it.get('name')}** (`{it.get('kind', '')}`): {it.get('summary', '')}")
            lines.append("")
        if d.get("constraints"):
            lines.extend(["## Ràng buộc & Phi chức năng", *[f"- {c}" for c in d["constraints"]], ""])
        if d.get("edge_cases"):
            lines.extend(["## Tình huống biên (Edge Cases)", *[f"- {c}" for c in d["edge_cases"]], ""])
    elif kind == "adr":
        lines.extend(["## Tóm tắt Stack", d.get("stack_summary", ""), ""])
        if d.get("decisions"):
            lines.append("## Quyết định Kiến trúc")
            for dec in d["decisions"]:
                lines.append(f"### {dec.get('id')} — {dec.get('title')}")
                lines.append(f"- **Quyết định**: {dec.get('decision')}")
                lines.append(f"- **Lý do**: {dec.get('rationale')}")
                if dec.get("tradeoffs"):
                    lines.append(f"- **Đánh đổi**: {dec.get('tradeoffs')}")
                lines.append("")
    elif kind == "task_contract":
        lines.append("## Kế hoạch Task & Wave")
        for t in d.get("tasks") or []:
            lines.append(f"### Wave {t.get('wave', 1)} · {t.get('id')} — {t.get('title')}")
            lines.append(f"- **Mục tiêu**: {t.get('objective')}")
            lines.append(f"- **Allowed files**: `{', '.join(t.get('allowed_files') or [])}`")
            lines.append(f"- **Verify**: `{'; '.join(t.get('verify_commands') or [])}`")
            lines.append("")
    else:
        lines.extend(["```json", json.dumps(d, ensure_ascii=False, indent=2), "```", ""])

    for diag in art.get("diagrams_json") or []:
        lines.extend([
            f"## Sơ đồ: {diag.get('title', diag.get('id', 'Mermaid'))}",
            "```mermaid",
            diag.get("source", ""),
            "```",
            "",
        ])
    return "\n".join(lines)

