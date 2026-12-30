"""Structured contracts and deterministic validators for PM, BA, Architect, and Objections."""
from __future__ import annotations

import json
import re
from pathlib import PurePosixPath
from typing import Any, Literal

from pydantic import BaseModel, Field

from .diagram_standards import (
    MERMAID_HEADERS,
    build_grouped_wave_dag_mermaid,
    evaluate_diagram_quality,
    sanitize_mermaid,
)
from .harness_gates import DEFAULT_PROTECTED_PATHS, find_protected_path_conflicts


class MermaidDiagram(BaseModel):
    id: str = Field(min_length=1, max_length=60)
    title: str = Field(min_length=1, max_length=200)
    kind: Literal["flowchart", "stateDiagram-v2", "sequenceDiagram", "erDiagram", "classDiagram"] = "flowchart"
    source: str = Field(min_length=10, max_length=15000)


class RequirementItem(BaseModel):
    id: str = Field(min_length=2, max_length=32)
    priority: Literal["P0", "P1", "P2"] = "P0"
    title: str = Field(min_length=2, max_length=240)
    description: str = Field(default="", max_length=2000)
    acceptance_criteria: list[str] = Field(min_length=1, max_length=12)
    evidence_refs: list[str] = Field(default_factory=list)


class InterfaceItem(BaseModel):
    kind: str = Field(default="api", max_length=40)
    name: str = Field(min_length=1, max_length=200)
    summary: str = Field(default="", max_length=1000)
    requirement_ids: list[str] = Field(default_factory=list)


class OpenQuestion(BaseModel):
    id: str = Field(min_length=2, max_length=32)
    question: str = Field(min_length=4, max_length=600)
    blocking: bool = False
    suggested_default: str = Field(default="", max_length=400)


class ScreenBlueprintItem(BaseModel):
    """Structured wireframe blueprint for a primary UI screen shown to users before Gate #1 / Gate #2."""

    id: str = Field(default="SCR-01", min_length=2, max_length=32)
    name: str = Field(min_length=2, max_length=160)
    purpose: str = Field(default="", max_length=400)
    layout_zones: list[str] = Field(default_factory=list, max_length=8)
    primary_actions: list[str] = Field(default_factory=list, max_length=8)
    next_screens: list[str] = Field(default_factory=list, max_length=6)
    requirement_ids: list[str] = Field(default_factory=list)


class RequirementArtifact(BaseModel):
    schema_version: Literal["1.0"] = "1.0"
    product_type: str = Field(default="general", max_length=80)
    problem_statement: str = Field(min_length=5, max_length=2000)
    target_users: list[str] = Field(default_factory=list)
    in_scope: list[str] = Field(default_factory=list)
    out_of_scope: list[str] = Field(default_factory=list)
    requirements: list[RequirementItem] = Field(min_length=1, max_length=50)
    interfaces: list[InterfaceItem] = Field(default_factory=list)
    screen_blueprints: list[ScreenBlueprintItem] = Field(default_factory=list, max_length=12)
    constraints: list[str] = Field(default_factory=list)
    edge_cases: list[str] = Field(default_factory=list)
    open_questions: list[OpenQuestion] = Field(default_factory=list)
    diagrams: list[MermaidDiagram] = Field(default_factory=list)


class ObjectionOption(BaseModel):
    id: str = Field(min_length=1, max_length=16)
    title: str = Field(min_length=2, max_length=200)
    summary: str = Field(min_length=4, max_length=1000)
    recommended: bool = False


class ObjectionProposal(BaseModel):
    target_ref: str = Field(min_length=1, max_length=80)
    severity: Literal["advisory", "blocking"] = "blocking"
    reason: str = Field(min_length=5, max_length=1500)
    options: list[ObjectionOption] = Field(min_length=2, max_length=4)


class PMTurnResult(BaseModel):
    schema_version: Literal["1.0"] = "1.0"
    reply_to_user: str = Field(min_length=2, max_length=4000)
    intent: Literal[
        "clarify",
        "dispatch_ba",
        "request_approval",
        "ask_tech_constraints",
        "dispatch_architect",
        "dispatch_coding",
        "dispatch_qa",
        "dispatch_deploy",
        "escalate_objection",
        "note_only",
    ]
    scope_brief: str = Field(default="", max_length=3000)
    coding_instruction: str = Field(default="", max_length=3000)
    focus_points: list[str] = Field(default_factory=list, max_length=10)
    questions: list[str] = Field(default_factory=list, max_length=6)


class PMReviewEnvelope(BaseModel):
    schema_version: Literal["1.0"] = "1.0"
    verdict: Literal["approve", "revise"] = Field(
        ...,
        description="'approve' nếu hồ sơ đã khớp ý người dùng & chặt chẽ để trình Human chốt; 'revise' nếu cần BA/Architect sửa lại",
    )
    summary_for_human: str = Field(
        min_length=4,
        max_length=1600,
        description="Nhận xét chốt gọn bằng tiếng Việt gửi Human (hoặc tóm tắt lý do yêu cầu sửa)",
    )
    issues: list[str] = Field(default_factory=list, max_length=10, description="Các điểm lệch ý/hở hợp đồng cần chỉnh")
    revision_instruction: str = Field(default="", max_length=2500, description="Chỉ đạo sửa chi tiết cho BA/Architect khi verdict='revise'")
    suggested_options: list[str] = Field(default_factory=list, max_length=4)


class BAResponseEnvelope(BaseModel):
    schema_version: Literal["1.0"] = "1.0"
    summary: str = Field(min_length=2, max_length=1500)
    requirement: RequirementArtifact
    objection: ObjectionProposal | None = None


# ==================== STAGE 2: ARCHITECT CONTRACTS ====================

class ArchitectureDecisionItem(BaseModel):
    id: str = Field(min_length=2, max_length=32)
    title: str = Field(min_length=2, max_length=240)
    decision: str = Field(min_length=4, max_length=1500)
    rationale: str = Field(min_length=4, max_length=1500)
    tradeoffs: str = Field(default="", max_length=1200)


class ADRArtifact(BaseModel):
    schema_version: Literal["1.0"] = "1.0"
    stack_summary: str = Field(min_length=4, max_length=1200)
    architecture_style: str = Field(default="Modular Layered", max_length=200)
    folder_structure: list[str] = Field(default_factory=list, max_length=60)
    decisions: list[ArchitectureDecisionItem] = Field(min_length=1, max_length=20)
    security_rules: list[str] = Field(default_factory=list, max_length=20)
    data_strategy: str = Field(default="", max_length=1500)
    screen_blueprints: list[ScreenBlueprintItem] = Field(default_factory=list, max_length=12)
    diagrams: list[MermaidDiagram] = Field(default_factory=list)


class ApiEndpointItem(BaseModel):
    method: str = Field(default="GET", max_length=24)
    path: str = Field(min_length=1, max_length=240)
    purpose: str = Field(min_length=2, max_length=500)
    auth: str = Field(default="public", max_length=120)
    request_summary: str = Field(default="", max_length=800)
    response_summary: str = Field(default="", max_length=800)
    error_cases: list[str] = Field(default_factory=list, max_length=8)
    requirement_ids: list[str] = Field(default_factory=list)


class DataEntityItem(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    purpose: str = Field(default="", max_length=500)
    fields: list[str] = Field(default_factory=list, max_length=40)
    constraints: list[str] = Field(default_factory=list, max_length=20)
    indexes: list[str] = Field(default_factory=list, max_length=20)


class InterfaceContractArtifact(BaseModel):
    schema_version: Literal["1.0"] = "1.0"
    endpoints: list[ApiEndpointItem] = Field(default_factory=list, max_length=80)
    data_entities: list[DataEntityItem] = Field(default_factory=list, max_length=40)
    events_or_jobs: list[str] = Field(default_factory=list, max_length=30)


class TaskContractItem(BaseModel):
    id: str = Field(min_length=2, max_length=32)
    title: str = Field(min_length=2, max_length=240)
    objective: str = Field(min_length=4, max_length=1500)
    depends_on: list[str] = Field(default_factory=list)
    allowed_files: list[str] = Field(min_length=1, max_length=30)
    read_only_paths: list[str] = Field(default_factory=lambda: [".git", ".env", "tests/acceptance"])
    verify_commands: list[str] = Field(min_length=1, max_length=8)
    requirement_ids: list[str] = Field(default_factory=list)
    acceptance_ids: list[str] = Field(default_factory=list)
    estimated_effort: Literal["S", "M", "L"] = "M"


class TaskPlanArtifact(BaseModel):
    schema_version: Literal["1.0"] = "1.0"
    tasks: list[TaskContractItem] = Field(min_length=1, max_length=30)
    diagrams: list[MermaidDiagram] = Field(default_factory=list)


class ArchitectResponseEnvelope(BaseModel):
    schema_version: Literal["1.0"] = "1.0"
    summary: str = Field(min_length=2, max_length=2000)
    adr: ADRArtifact
    interface_contract: InterfaceContractArtifact
    task_plan: TaskPlanArtifact
    objection: ObjectionProposal | None = None


def extract_json_text(raw: str) -> str:
    """Extract the outermost JSON object from raw model output (handling markdown fences)."""
    text = (raw or "").strip()
    if not text:
        raise ValueError("Model trả về nội dung rỗng")
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.DOTALL | re.IGNORECASE)
    if fence:
        return fence.group(1).strip()
    if text.startswith("{") and text.endswith("}"):
        return text
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        return text[start : end + 1]
    raise ValueError("Model không trả về JSON hợp lệ")


def repair_json_string_literals(text: str) -> str:
    """Repair raw control chars (newlines/tabs) and invalid backslash escapes inside JSON string literals."""
    out: list[str] = []
    in_str = False
    i = 0
    n = len(text)
    hex_chars = "0123456789abcdefABCDEF"
    while i < n:
        ch = text[i]
        if not in_str:
            out.append(ch)
            if ch == '"':
                in_str = True
            i += 1
            continue
        if ch == "\\":
            if i + 1 < n:
                nxt = text[i + 1]
                if nxt in '"\\/bfnrt':
                    out.append("\\")
                    out.append(nxt)
                    i += 2
                    continue
                if nxt == "u" and i + 5 < n and all(c in hex_chars for c in text[i + 2 : i + 6]):
                    out.append(text[i : i + 6])
                    i += 6
                    continue
            # Invalid escape inside JSON string (e.g. \d, \s, \w in Python/JS regexes) -> double the backslash
            out.append("\\\\")
            i += 1
            continue
        if ch == '"':
            in_str = False
            out.append(ch)
            i += 1
            continue
        if ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        elif ord(ch) < 0x20:
            out.append(f"\\u{ord(ch):04x}")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def parse_model_json(output_type: type[BaseModel], raw: str) -> Any:
    """Extract and validate JSON into a Pydantic model, tolerating raw newlines/regex escapes in code strings."""
    extracted = extract_json_text(raw)
    try:
        return output_type.model_validate_json(extracted)
    except Exception:
        pass
    try:
        data = json.loads(extracted, strict=False)
        return output_type.model_validate(data)
    except Exception:
        pass
    repaired = repair_json_string_literals(extracted)
    data = json.loads(repaired, strict=False)
    return output_type.model_validate(data)


def parse_coding_response(raw: str) -> CodingTaskResponseEnvelope:
    """Parse Coding AI output in `<<<FILE:path>>>` / `<<<PATCH:path>>>` block format (preferred) or JSON fallback."""
    text = (raw or "").replace("\r\n", "\n").strip()
    if not text:
        raise ValueError("Model trả về nội dung rỗng")

    file_matches = list(
        re.finditer(
            r"<<<FILE:\s*([^\n>]+?)\s*>>>\s*\n(.*?)\n?<<<END_FILE>>>",
            text,
            re.DOTALL,
        )
    )
    patch_matches = list(
        re.finditer(
            r"<<<PATCH:\s*([^\n>]+?)\s*>>>\s*\n<<<SEARCH>>>\s*\n(.*?)\n?<<<REPLACE>>>\s*\n(.*?)\n?<<<END_PATCH>>>",
            text,
            re.DOTALL,
        )
    )
    if file_matches or patch_matches:
        sum_match = re.search(r"<<<SUMMARY>>>\s*\n?(.*?)\n?<<<END_SUMMARY>>>", text, re.DOTALL)
        summary = (
            sum_match.group(1).strip()
            if sum_match
            else f"Đã cập nhật {len(file_matches)} tệp và {len(patch_matches)} bản vá cục bộ"
        )

        files_to_write: list[FileChangeItem] = []
        for m in file_matches:
            path = m.group(1).strip().strip("`\"'")
            content = m.group(2)
            # Strip accidental markdown code fence wrapping inside a file block
            fenced = re.match(r"^```[A-Za-z0-9_+-]*\n(.*)\n```$", content.strip(), re.DOTALL)
            if fenced:
                content = fenced.group(1)
            if path:
                files_to_write.append(FileChangeItem(path=path, content=content))

        patches: list[FilePatchItem] = []
        for m in patch_matches:
            path = m.group(1).strip().strip("`\"'")
            search_block = m.group(2)
            replace_block = m.group(3)
            if path and search_block.strip():
                patches.append(FilePatchItem(path=path, search=search_block, replace=replace_block))

        files_to_delete: list[str] = []
        del_match = re.search(r"<<<DELETE>>>\s*\n?(.*?)\n?<<<END_DELETE>>>", text, re.DOTALL)
        if del_match:
            files_to_delete = [
                ln.strip().strip("`\"'- ")
                for ln in del_match.group(1).splitlines()
                if ln.strip()
            ]

        verify_override: list[str] = []
        ver_match = re.search(r"<<<VERIFY>>>\s*\n?(.*?)\n?<<<END_VERIFY>>>", text, re.DOTALL)
        if ver_match:
            verify_override = [
                ln.strip().strip("`")
                for ln in ver_match.group(1).splitlines()
                if ln.strip() and not ln.strip().startswith("#")
            ]

        return CodingTaskResponseEnvelope(
            summary=summary,
            files_to_write=files_to_write,
            patches=patches,
            files_to_delete=files_to_delete,
            verify_commands_override=verify_override,
        )

    # Fallback: legacy JSON output
    return parse_model_json(CodingTaskResponseEnvelope, text)


def validate_mermaid_source(source: str, kind: str = "flowchart") -> list[str]:
    return evaluate_diagram_quality("diag", kind, source)["errors"]


def validate_requirement_artifact(artifact: RequirementArtifact) -> dict[str, Any]:
    """Deterministic validator: verifies IDs, ACs, citations, and Mermaid syntax."""
    errors: list[str] = []
    warnings: list[str] = []
    seen_ids: set[str] = set()

    for req in artifact.requirements:
        if req.id in seen_ids:
            errors.append(f"Trùng mã yêu cầu: {req.id}")
        seen_ids.add(req.id)
        non_empty_ac = [ac.strip() for ac in req.acceptance_criteria if ac.strip()]
        if not non_empty_ac:
            errors.append(f"{req.id} thiếu Acceptance Criteria kiểm thử được")
        if not req.evidence_refs:
            warnings.append(f"{req.id} chưa gắn mã nguồn Evidence")

    valid_diagrams = 0
    for diag in artifact.diagrams:
        check = evaluate_diagram_quality(diag.id, diag.kind, diag.source, strict_architect=False)
        diag.source = check["sanitized"]
        if check["errors"]:
            warnings.append(f"Sơ đồ {diag.id} có lỗi cú pháp: {'; '.join(check['errors'])}")
        else:
            valid_diagrams += 1
        warnings.extend(check["warnings"])

    blocking_questions = [q.model_dump() for q in artifact.open_questions if q.blocking]
    return {
        "valid": not errors,
        "errors": errors,
        "warnings": warnings,
        "blocking_questions": blocking_questions,
        "fr_count": len(artifact.requirements),
        "ac_count": sum(len(r.acceptance_criteria) for r in artifact.requirements),
        "diagram_count": valid_diagrams,
    }


def _path_overlap(a: str, b: str) -> bool:
    pa = PurePosixPath(a.replace("\\", "/").lstrip("./")).parts
    pb = PurePosixPath(b.replace("\\", "/").lstrip("./")).parts
    if not pa or not pb:
        return False
    # Strip trailing wildcard '*' segment for directory overlap comparison
    if pa[-1] == "*":
        pa = pa[:-1]
    if pb[-1] == "*":
        pb = pb[:-1]
    return pa == pb or pa == pb[: len(pa)] or pb == pa[: len(pb)]


def _compute_waves(tasks: list[TaskContractItem]) -> tuple[list[list[str]], list[str]]:
    by_id = {t.id: t.model_copy(deep=True) for t in tasks}
    if len(by_id) != len(tasks):
        raise ValueError("TaskPlan chứa mã Task bị trùng lặp")
    for t in by_id.values():
        t.depends_on = [d for d in dict.fromkeys(t.depends_on) if d in by_id and d != t.id]

    def topo() -> list[list[str]]:
        rem = set(by_id)
        done: set[str] = set()
        waves: list[list[str]] = []
        while rem:
            ready = sorted(tid for tid in rem if set(by_id[tid].depends_on) <= done)
            if not ready:
                raise ValueError(f"Task DAG có vòng lặp phụ thuộc: {', '.join(sorted(rem))}")
            waves.append(ready)
            done.update(ready)
            rem.difference_update(ready)
        return waves

    warnings: list[str] = []
    # Deterministically serialize overlapping writable file scopes within the same wave
    for _ in range(100):
        changed = False
        for wave in topo():
            for i, left_id in enumerate(wave):
                for right_id in wave[i + 1 :]:
                    left, right = by_id[left_id], by_id[right_id]
                    if any(_path_overlap(a, b) for a in left.allowed_files for b in right.allowed_files):
                        right.depends_on.append(left_id)
                        warnings.append(f"Tự động xếp tuần tự {right_id} sau {left_id} do trùng phạm vi file")
                        changed = True
                        break
                if changed:
                    break
            if changed:
                break
        if not changed:
            break

    final_waves = topo()
    # Sync updated depends_on back
    for orig in tasks:
        orig.depends_on = by_id[orig.id].depends_on
    return final_waves, warnings


def build_wave_dag_mermaid(tasks: list[TaskContractItem], waves: list[list[str]]) -> MermaidDiagram:
    return MermaidDiagram(**build_grouped_wave_dag_mermaid(tasks, waves))


def validate_architect_bundle(
    envelope: ArchitectResponseEnvelope,
    requirement_data: dict[str, Any] | None,
    *,
    expected_stack: str | None = None,
) -> dict[str, Any]:
    """Validate DAG, serialize file collisions, check FR coverage, protected paths, stack lock, and Diagram Standards."""
    errors: list[str] = []
    warnings: list[str] = []
    diagram_quality_issues: list[str] = []
    waves: list[list[str]] = []
    protected_path_conflicts: list[str] = []
    stack_mismatch = False

    try:
        waves, wave_warnings = _compute_waves(envelope.task_plan.tasks)
        warnings.extend(wave_warnings)
    except ValueError as exc:
        errors.append(str(exc))

    for task in envelope.task_plan.tasks:
        for raw_path in task.allowed_files:
            norm = raw_path.replace("\\", "/").strip()
            if norm.startswith("/") or ".." in norm.split("/"):
                errors.append(f"{task.id}: đường dẫn không an toàn ({raw_path})")
        for hit in find_protected_path_conflicts(task.allowed_files, DEFAULT_PROTECTED_PATHS):
            protected_path_conflicts.append(f"{task.id}:{hit}")
            errors.append(
                f"{task.id}: allowed_files chứa tệp bị PreMergeGate khóa cứng ({hit}) "
                "— KHÔNG được giao Coding tạo/sửa; nếu cần cấu hình pytest hãy dùng pyproject.toml hoặc cờ CLI"
            )
        if "pytest.ini" in (task.objective or "").lower():
            warnings.append(
                f"{task.id}: objective nhắc tới pytest.ini (thuộc protected_paths) — nên chuyển sang pyproject.toml"
            )

    if expected_stack:
        exp = str(expected_stack).strip().lower()
        corpus_parts: list[str] = [
            envelope.adr.stack_summary or "",
            *(envelope.adr.folder_structure or []),
        ]
        for task in envelope.task_plan.tasks:
            corpus_parts.extend(task.allowed_files or [])
            corpus_parts.extend(task.verify_commands or [])
        corpus = " ".join(corpus_parts).lower()
        has_py = any(tok in corpus for tok in (".py", "fastapi", "uvicorn", "pytest", "requirements.txt", "python"))
        has_node = any(
            tok in corpus for tok in ("package.json", ".tsx", ".jsx", ".ts", "express", "nestjs", "next.js", "vite", "npm ", "node ")
        )
        has_flutter = any(tok in corpus for tok in ("pubspec.yaml", ".dart", "lib/", "flutter"))
        if exp == "python-fastapi" and (not has_py) and has_node:
            stack_mismatch = True
            errors.append(
                "Thiết kế lệch stack: dự án đã khóa `python-fastapi` nhưng Architect lại thiết kế Node/JS mà không có mã nguồn Python FastAPI"
            )
        elif exp == "node-react-vite" and (not has_node) and has_py:
            stack_mismatch = True
            errors.append(
                "Thiết kế lệch stack: dự án đã khóa `node-react-vite` nhưng Architect lại thiết kế Python thay vì Node/JS/TS"
            )
        elif exp == "flutter-mobile" and (not has_flutter):
            stack_mismatch = True
            errors.append(
                "Thiết kế lệch stack: dự án đã khóa `flutter-mobile` nhưng thiết kế không có cấu trúc Flutter/Dart"
            )

    expected_frs = {r.get("id") for r in (requirement_data or {}).get("requirements", []) if r.get("id")}
    covered_frs = {fr for t in envelope.task_plan.tasks for fr in t.requirement_ids}
    uncovered_frs = sorted(expected_frs - covered_frs)
    if uncovered_frs:
        warnings.append("FR chưa được gán vào Task nào: " + ", ".join(uncovered_frs))

    valid_diagrams = 0
    scores: dict[str, int] = {}
    for diag in [*envelope.adr.diagrams, *envelope.task_plan.diagrams]:
        check = evaluate_diagram_quality(diag.id, diag.kind, diag.source, strict_architect=True)
        diag.source = check["sanitized"]
        scores[diag.id] = check["score"]
        if check["errors"]:
            diagram_quality_issues.append(f"Sơ đồ `{diag.id}` lỗi cú pháp: {'; '.join(check['errors'])}")
        else:
            valid_diagrams += 1
        for qi in check["quality_issues"]:
            diagram_quality_issues.append(f"Sơ đồ `{diag.id}`: {qi}")
        warnings.extend(check["warnings"])

    coverage_pct = round(100 * (len(expected_frs) - len(uncovered_frs)) / len(expected_frs), 1) if expected_frs else 100.0
    avg_score = round(sum(scores.values()) / len(scores), 1) if scores else 100.0
    return {
        "valid": not errors,
        "errors": errors,
        "warnings": warnings,
        "diagram_quality_issues": diagram_quality_issues,
        "diagram_scores": scores,
        "diagram_avg_score": avg_score,
        "waves": waves,
        "wave_count": len(waves),
        "task_count": len(envelope.task_plan.tasks),
        "endpoint_count": len(envelope.interface_contract.endpoints),
        "entity_count": len(envelope.interface_contract.data_entities),
        "fr_coverage_percent": coverage_pct,
        "uncovered_frs": uncovered_frs,
        "diagram_count": valid_diagrams,
        "protected_path_conflicts": protected_path_conflicts,
        "stack_mismatch": stack_mismatch,
    }


# ---------- Stage 3 (Coding) · Stage 4 (QA) · Stage 5 (Deploy) Contracts ----------
class FileChangeItem(BaseModel):
    path: str = Field(..., description="Đường dẫn tương đối trong repo, VD: backend/app/main.py")
    content: str = Field(..., description="Toàn bộ nội dung tệp tin (không viết rút gọn '...' hay placeholder)")
    description: str = Field(default="", description="Tóm tắt ngắn vai trò tệp tin")


class FilePatchItem(BaseModel):
    path: str = Field(..., description="Đường dẫn tương đối tệp cần vá cục bộ")
    search: str = Field(..., description="Đoạn code gốc cần thay thế (khớp chính xác trong tệp hiện tại)")
    replace: str = Field(..., description="Đoạn code mới thay thế")


class CodingTaskResponseEnvelope(BaseModel):
    summary: str = Field(..., description="Tóm tắt tiếng Việt ngắn gọn những gì đã lập trình cho Task này")
    files_to_write: list[FileChangeItem] = Field(default_factory=list)
    patches: list[FilePatchItem] = Field(default_factory=list)
    files_to_delete: list[str] = Field(default_factory=list)
    verify_commands_override: list[str] = Field(
        default_factory=list,
        description="Chỉ điền nếu lệnh verify gốc cần điều chỉnh nhỏ để chạy được trong sandbox (VD: pytest -q)",
    )
    notes: str = Field(default="")


class BrowserCheckSpec(BaseModel):
    """Optional Playwright E2E check emitted by Adversarial QA."""

    name: str = Field(..., max_length=120)
    path: str = Field(default="/", max_length=240)
    expect_status: int = Field(default=200)
    expect_selector: str = Field(default="", max_length=240)
    expect_text: str = Field(default="", max_length=240)
    forbid_text: str = Field(default="", max_length=240)
    require_form: bool = Field(default=False)


class AdversarialQAPlanEnvelope(BaseModel):
    """Output of Phase 4 Adversarial QA Verifier before running independent tests & Playwright."""

    summary: str = Field(default="", max_length=1200)
    test_file_content: str = Field(
        default="",
        description="Nội dung file pytest phản biện độc lập (tests_qa_adversarial/test_adversarial_qa.py)",
    )
    start_command: str = Field(
        default="",
        description="Lệnh khởi chạy web app trên 0.0.0.0:8000 cho Playwright BrowserEnv (VD: uvicorn app.main:app --host 0.0.0.0 --port 8000)",
    )
    routes_to_audit: list[str] = Field(default_factory=list, max_length=20)
    browser_checks: list[BrowserCheckSpec] = Field(default_factory=list, max_length=16)


class FRCheckItem(BaseModel):
    fr_id: str = Field(..., description="Mã FR, VD: FR-01")
    status: Literal["pass", "fail", "partial"] = "pass"
    evidence: str = Field(..., description="Bằng chứng từ code/test thực tế")


class QABugItem(BaseModel):
    id: str = Field(..., description="Mã lỗi: BUG-01, BUG-02")
    severity: Literal["critical", "high", "medium", "low"] = "high"
    title: str
    repro_steps: str = Field(..., description="Các bước tái hiện hoặc lỗi test cụ thể")
    expected: str = ""
    actual: str = ""
    affected_files: list[str] = Field(default_factory=list)


class QAResponseEnvelope(BaseModel):
    summary: str = Field(..., description="Báo cáo tổng kết kiểm thử tiếng Việt")
    passed: bool = Field(..., description="True nếu đạt tiêu chuẩn chất lượng, False nếu có lỗi critical/high")
    fr_checks: list[FRCheckItem] = Field(default_factory=list)
    bugs: list[QABugItem] = Field(default_factory=list)
    recommendations: list[str] = Field(default_factory=list)
    visual_ux_score: int | None = Field(
        default=None,
        ge=1,
        le=10,
        description="Điểm chất lượng giao diện & trải nghiệm người dùng (1-10) dựa trên ảnh chụp thật & bố cục; < 6 phải fail",
    )
    visual_ux_notes: str = Field(
        default="",
        max_length=1200,
        description="Nhận xét trực tiếp về thẩm mỹ, bố cục, độ chi tiết đồ họa, chất lượng nội dung & UX",
    )


class DeployResponseEnvelope(BaseModel):
    summary: str = Field(..., description="Tóm tắt phương án đóng gói & chạy thử local trong Docker")
    stack_runtime: str = Field(..., description="VD: Python 3.12 + FastAPI + Uvicorn + SQLite")
    start_command: str = Field(
        ...,
        description="Lệnh chạy trực tiếp trong container sandbox lắng nghe 0.0.0.0:8000 (VD: uvicorn backend.main:app --host 0.0.0.0 --port 8000)",
    )
    health_path: str = Field(default="/", description="Đường dẫn kiểm tra ứng dụng chạy (VD: / hoặc /docs)")
    container_port: int = Field(default=8000)
    dockerfile: str = Field(..., description="Nội dung Dockerfile hoàn chỉnh")
    compose_yaml: str = Field(..., description="Nội dung compose.yaml hoàn chỉnh")
    env_example: str = Field(default="", description="Nội dung .env.example nếu cần")
    run_instructions: list[str] = Field(default_factory=list, description="Hướng dẫn chạy lại local cho người dùng")
    extra_files: list[FileChangeItem] = Field(
        default_factory=list,
        description="Tệp tin hỗ trợ bổ sung nếu cần (VD: scripts/start.sh hoặc sửa nhỏ entrypoint để phục vụ port 8000)",
    )


class TechReviewFinding(BaseModel):
    severity: Literal["blocker", "warning"] = "warning"
    dimension: Literal["latency_physics", "hardware_lifecycle", "security_data", "buildability", "contract"] = "contract"
    title: str = Field(..., min_length=3, max_length=200)
    detail: str = Field(..., min_length=5, max_length=600)
    recommendation: str = Field(default="", max_length=500)


class TechReviewEnvelope(BaseModel):
    verdict: Literal["approved", "revise"] = Field(
        ...,
        description="'approved' nếu kiến trúc khả thi vật lý & an toàn; 'revise' CHỈ khi có ít nhất 1 lỗi severity='blocker'",
    )
    summary_for_human: str = Field(..., min_length=5, max_length=700)
    findings: list[TechReviewFinding] = Field(default_factory=list, max_length=8)
    revision_instructions: str = Field(
        default="",
        max_length=1500,
        description="Hướng dẫn kỹ thuật ngắn gọn để Architect sửa đúng lỗi blocker (nếu verdict='revise')",
    )


class PRReviewFinding(BaseModel):
    severity: Literal["critical", "warning"] = "warning"
    file_path: str = Field(default="", max_length=200)
    title: str = Field(..., min_length=3, max_length=200)
    detail: str = Field(..., min_length=5, max_length=600)
    fix_instruction: str = Field(default="", max_length=500)


class PRReviewEnvelope(BaseModel):
    verdict: Literal["approved", "request_changes"] = Field(
        ...,
        description="'approved' nếu không có lỗi nghiêm trọng; 'request_changes' CHỈ khi có lỗi severity='critical'",
    )
    summary: str = Field(..., min_length=5, max_length=600)
    findings: list[PRReviewFinding] = Field(default_factory=list, max_length=8)


class PRDefenseResponseEnvelope(BaseModel):
    """Structured 1-round response from the module owner (`owner_seat`) to Cross-AI PR Review findings."""

    action: Literal["accept_and_fix", "defend_with_evidence"] = Field(
        ...,
        description="'accept_and_fix' nếu công nhận lỗi thật để tự sửa ngay; 'defend_with_evidence' CHỈ khi code có chủ đích thiết kế & có bằng chứng chứng minh Reviewer hiểu nhầm.",
    )
    summary: str = Field(..., min_length=5, max_length=500)
    defense_argument: str = Field(
        default="",
        max_length=1200,
        description="Lập luận kỹ thuật & dẫn chứng ADR/test/hiệu năng nếu chọn 'defend_with_evidence'",
    )
    evidence_refs: list[str] = Field(default_factory=list, max_length=6)


class PRLeadRulingEnvelope(BaseModel):
    """Final 1-round tie-breaker ruling by `Coding:lead` when a module owner defends against PR Review."""

    ruling: Literal["uphold_owner", "override_fix"] = Field(
        ...,
        description="'uphold_owner' nếu phản biện của chính chủ có bằng chứng thuyết phục (cho merge); 'override_fix' nếu lỗi thật cần bắt buộc vá.",
    )
    reason: str = Field(..., min_length=5, max_length=700)
    fix_directive: str = Field(
        default="",
        max_length=1000,
        description="Chỉ thị sửa chính xác nếu ruling='override_fix'",
    )


def compact_schema(model_cls: type[BaseModel]) -> str:
    return json.dumps(model_cls.model_json_schema(), ensure_ascii=False)
