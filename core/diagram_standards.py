"""Company Diagram Standard v1: rules, sanitizer, quality gates, and structured DAG generator."""
from __future__ import annotations

import re
from typing import Any

MERMAID_HEADERS = (
    "flowchart ",
    "graph ",
    "stateDiagram-v2",
    "stateDiagram",
    "sequenceDiagram",
    "erDiagram",
    "classDiagram",
)

COMPANY_DIAGRAM_STANDARD_BA = """QUY TẮC SƠ ĐỒ CÔNG TY (EDITORIAL CLARITY — BẮT BUỘC TUÂN THỦ):
0. Mật độ sạch chuẩn Editorial (mật độ 4/10): mỗi sơ đồ tối ưu **5–9 node trọng tâm** (trên 10 node thì gộp bước thừa), nhãn ngắn gọn 3–6 chữ, chỉ vẽ mũi tên mang thông tin thật — không vẽ dây chằng chịt.
1. User Flow (`flowchart TD`):
   - Phải chia nhóm vai trò/tầng rõ ràng bằng `subgraph` (VD: `subgraph Khach["Khách hàng"]`, `subgraph NhanVien["Vận hành nội bộ"]`).
   - Mọi nhãn node có ký tự đặc biệt/dấu ngoặc PHẢI bọc trong ngoặc kép: `A["Mô tả rõ hành động"]`.
   - Mọi nhánh điều kiện `{...}` PHẢI có nhãn mũi tên rõ ràng (`-->|"Có"|`, `-->|"Không"|`).
   - CẤM dùng dấu chấm phẩy `;` bên trong nhãn.
2. State Diagram (`stateDiagram-v2`):
   - Mã trạng thái không dấu, viết liền (`Trong`, `DangChoi`, `BaoTri`).
   - Nhãn chuyển trạng thái sau dấu `:` viết ngắn gọn, KHÔNG bọc ngoặc kép, KHÔNG dùng dấu `;`."""

COMPANY_DIAGRAM_STANDARD_ARCHITECT = """QUY TẮC SƠ ĐỒ CÔNG TY (COMPANY DIAGRAM STANDARD v2 · EDITORIAL CLARITY — SẼ ĐƯỢC CHẤM ĐIỂM TỰ ĐỘNG):
0. Mật độ biên tập (4/10): giữ mỗi sơ đồ kiến trúc/sequence tinh gọn (**≤ 9 thành phần chính**), 1 dòng chảy đọc rõ từ trên xuống dưới / trái sang phải, không nhồi chữ dài vào node, không thêm `style` màu sặc sỡ rời rạc.
1. Sơ đồ Kiến trúc hệ thống (`id="system-architecture"`, `kind="flowchart"`):
   - BẮT BUỘC có ít nhất 2 `subgraph` phân tầng rõ ràng (VD: `subgraph Clients["1. Tầng Giao diện"]`, `subgraph API["2. Tầng API & Realtime"]`, `subgraph Domain["3. Tầng Nghiệp vụ"]`, `subgraph Data["4. Tầng Dữ liệu & Job nền"]`).
   - Ghi rõ giao thức trên mũi tên (`-->|"HTTP REST"|`, `<-->|"WebSocket"|`, `-->|"SQL"|`).
   - Mọi nhãn node đặt trong ngoặc kép `ID["Tên thành phần<br/>(Vai trò cụ thể)"]`. CẤM dấu `;` trong nhãn.
2. Sơ đồ Mô hình dữ liệu (`id="data-model"`, `kind="erDiagram"`):
   - BẮT BUỘC KHÔNG chỉ vẽ quan hệ suông: ít nhất 4 bảng chính PHẢI có khối định nghĩa cột `{ ... }` gồm kiểu dữ liệu đơn giản (`string`, `int`, `boolean`, `datetime`, `decimal`), khóa `PK`, `FK`, `UK`.
   - Trong tên kiểu dữ liệu KHÔNG dùng dấu ngoặc hay dấu cách (dùng `string`, `int`, không viết `varchar(255)`).
   - Nhãn quan hệ viết gọn không dấu hoặc bọc trong ngoặc kép `"chứa chi tiết"`.
3. Sơ đồ Tuần tự cốt lõi (`id="core-sequence"`, `kind="sequenceDiagram"`):
   - BẮT BUỘC có `autonumber` ở dòng thứ 2 để đánh số bước 1, 2, 3...
   - Có ít nhất 1 khối `alt ... else ... end` thể hiện nhánh thành công và nhánh lỗi/điều kiện nghiệp vụ quan trọng.
   - TUYỆT ĐỐI CẤM dấu chấm phẩy `;` trong nội dung tin nhắn, `alt`, `else`, hoặc `Note` (vì Mermaid coi `;` là ngắt lệnh gây lỗi cú pháp! Dùng dấu phẩy `,` hoặc ` - ` thay thế).
4. Sơ đồ Wave DAG (`task_plan.diagrams`):
   - Nhóm các task cùng Wave vào `subgraph Wave1["Wave 1 · Nền móng"]`, `subgraph Wave2["Wave 2 · Thi công song song"]`, ... để con người thấy rõ độ song song."""


def _replace_semicolons(text: str, repl: str = " · ") -> str:
    """Replace raw semicolons while preserving HTML entities like &amp;."""
    return re.sub(
        r"&[A-Za-z0-9#]+;|;",
        lambda m: m.group(0) if m.group(0).startswith("&") else repl,
        text,
    )


def _auto_quote_flowchart_brackets(line: str) -> str:
    """Quote plain `[label]` nodes that contain parser-breaking chars like `(` `)` `:` `;`."""
    def _fix(m: re.Match[str]) -> str:
        prefix, inner = m.group(1), m.group(2)
        s = inner.strip()
        if not s:
            return m.group(0)
        # Preserve already-quoted labels and special Mermaid shapes: [(db)], [[sub]], [/trap/]
        if (
            (s.startswith('"') and s.endswith('"'))
            or (s.startswith("(") and s.endswith(")"))
            or (s.startswith("[") and s.endswith("]"))
            or (s[0] in "/\\" and s[-1] in "/\\")
        ):
            return m.group(0)
        if any(ch in s for ch in ("(", ")", ";", ":", "{", "}", "<", ">")):
            cleaned = _replace_semicolons(s).replace('"', "'")
            return f'{prefix}["{cleaned}"]'
        return m.group(0)

    return re.sub(r'([A-Za-z0-9_])\[([^\[\]\n]+)\]', _fix, line)


def sanitize_mermaid(kind: str, source: str) -> str:
    """Clean known Mermaid parser landmines while preserving author intent."""
    text = (source or "").replace("\r\n", "\n").strip()
    if not text:
        return text

    # Strip accidental markdown fences
    fence = re.match(r"^```(?:mermaid)?\s*\n(.*)\n```$", text, re.DOTALL | re.IGNORECASE)
    if fence:
        text = fence.group(1).strip()

    lines = text.splitlines()
    if not lines:
        return text

    header = lines[0].strip()

    if kind == "sequenceDiagram" or header.startswith("sequenceDiagram"):
        cleaned: list[str] = [lines[0]]
        has_autonumber = any(l.strip() == "autonumber" for l in lines[1:4])
        if not has_autonumber:
            cleaned.append("  autonumber")
        for line in lines[1:]:
            # In sequenceDiagram, ';' terminates a statement and breaks parsing!
            fixed = _replace_semicolons(line, " · ")
            # Also avoid bare '#' which can trigger entity parsing edge cases in labels
            if ":" in fixed and not fixed.strip().startswith("%%"):
                left, right = fixed.split(":", 1)
                right = right.replace("#", "No.")
                fixed = f"{left}:{right}"
            cleaned.append(fixed)
        return "\n".join(cleaned)

    if kind == "stateDiagram-v2" or header.startswith("stateDiagram"):
        cleaned = [lines[0]]
        for line in lines[1:]:
            fixed = _replace_semicolons(line, ",")
            # Remove outer quotes right after ':' on transition labels
            fixed = re.sub(r'(:\s*)"([^"]+)"\s*$', r"\1\2", fixed)
            cleaned.append(fixed)
        return "\n".join(cleaned)

    if kind == "erDiagram" or header.startswith("erDiagram"):
        cleaned = [lines[0]]
        in_block = False
        for line in lines[1:]:
            stripped = line.strip()
            if stripped.endswith("{"):
                in_block = True
                cleaned.append(line)
                continue
            if stripped == "}":
                in_block = False
                cleaned.append(line)
                continue
            if in_block and stripped and not stripped.startswith("%%"):
                # Convert e.g. `varchar(255) name PK` -> `varchar name PK`
                fixed = re.sub(r"^(\s*)([A-Za-z_][A-Za-z0-9_]*)\([^)]*\)", r"\1\2", line)
                fixed = _replace_semicolons(fixed, "")
                cleaned.append(fixed)
            else:
                # Quote Vietnamese/spaced relationship labels after ':' if unquoted
                if ":" in line and not stripped.startswith("%%"):
                    left, right = line.split(":", 1)
                    label = _replace_semicolons(right.strip(), ",")
                    if label and not (label.startswith('"') and label.endswith('"')) and not re.fullmatch(r"[A-Za-z0-9_-]+", label):
                        line = f'{left}: "{label}"'
                cleaned.append(line)
        return "\n".join(cleaned)

    if kind == "flowchart" or header.startswith(("flowchart", "graph")):
        cleaned = [lines[0]]
        for line in lines[1:]:
            fixed = line
            if not fixed.strip().startswith(("classDef ", "style ", "linkStyle ", "%%")):
                # Fix missing pipes on quoted link labels: `K2 -->"Có" K3` -> `K2 -->|"Có"| K3`
                fixed = re.sub(
                    r'(<-->|-->|-\.->|==>|---|-\.-|===)\s*"([^"\n]+)"\s*(?=[A-Za-z0-9_])',
                    r'\1|"\2"| ',
                    fixed,
                )
                # Replace semicolons inside quoted strings so Mermaid doesn't split statements
                fixed = re.sub(r'"[^"]*"', lambda m: _replace_semicolons(m.group(0), " · "), fixed)
                fixed = _auto_quote_flowchart_brackets(fixed)
            cleaned.append(fixed)
        return "\n".join(cleaned)

    return text


def evaluate_diagram_quality(
    diag_id: str,
    kind: str,
    source: str,
    *,
    strict_architect: bool = False,
) -> dict[str, Any]:
    """Validate Mermaid syntax AND enforce Company Diagram Standard readability rules."""
    errors: list[str] = []
    warnings: list[str] = []
    quality_issues: list[str] = []

    sanitized = sanitize_mermaid(kind, source)
    lines = [l.strip() for l in sanitized.splitlines() if l.strip() and not l.strip().startswith("%%")]
    if not lines:
        return {"valid": False, "errors": ["Sơ đồ Mermaid rỗng"], "warnings": [], "quality_issues": [], "sanitized": sanitized, "score": 0}

    if not any(lines[0].startswith(h) for h in MERMAID_HEADERS):
        errors.append(f"Dòng đầu Mermaid không hợp lệ: {lines[0][:60]}")
    if len(lines) < 2:
        errors.append("Sơ đồ quá ngắn (< 2 dòng)")
    elif strict_architect and len(lines) < 4:
        quality_issues.append("Sơ đồ còn quá sơ sài (< 4 dòng), cần chi tiết hóa để con người đọc hiểu rõ luồng/cấu trúc.")
    if "<script" in sanitized.lower():
        errors.append("Sơ đồ chứa thẻ HTML không an toàn")

    # Balanced subgraph / alt / end checks
    if kind == "flowchart" or lines[0].startswith(("flowchart", "graph")):
        sub_count = sum(1 for l in lines if l.startswith("subgraph "))
        end_count = sum(1 for l in lines if l == "end")
        if sub_count != end_count:
            errors.append(f"Số lượng subgraph ({sub_count}) không khớp số lượng end ({end_count})")
        if strict_architect and diag_id == "system-architecture" and sub_count < 2:
            quality_issues.append(
                "Sơ đồ System Architecture cần chia tối thiểu 2 tầng bằng `subgraph` (VD: Giao diện / API / Nghiệp vụ / Dữ liệu) để dễ đọc."
            )

    if kind == "erDiagram" or lines[0].startswith("erDiagram"):
        open_braces = sum(1 for l in lines if l.endswith("{"))
        close_braces = sum(1 for l in lines if l == "}")
        if open_braces != close_braces:
            errors.append(f"Số dấu '{{' ({open_braces}) không khớp '}}' ({close_braces}) trong erDiagram")
        if strict_architect and open_braces < 3:
            quality_issues.append(
                "Sơ đồ erDiagram chỉ có đường nối quan hệ, thiếu khối định nghĩa cột `{ type field PK/FK }` cho các bảng chính (>= 3 bảng)."
            )

    if kind == "sequenceDiagram" or lines[0].startswith("sequenceDiagram"):
        block_opens = sum(1 for l in lines if re.match(r"^(alt|opt|loop|par|critical|break)\b", l))
        block_ends = sum(1 for l in lines if l == "end")
        if block_opens != block_ends:
            errors.append(f"Khối alt/opt/loop ({block_opens}) không khớp số lượng end ({block_ends}) trong sequenceDiagram")
        if strict_architect and not any(l.startswith("alt ") for l in lines):
            warnings.append("sequenceDiagram nên có khối `alt / else` thể hiện nhánh điều kiện hoặc xử lý lỗi.")

    score = 100
    score -= len(errors) * 40
    score -= len(quality_issues) * 20
    score -= len(warnings) * 5
    return {
        "valid": not errors,
        "errors": errors,
        "warnings": warnings,
        "quality_issues": quality_issues,
        "sanitized": sanitized,
        "score": max(0, score),
    }


def build_grouped_wave_dag_mermaid(tasks: list[Any], waves: list[list[str]]) -> dict[str, str]:
    """Build a readable, company-standard Wave DAG grouped by subgraph Wave 1..N."""
    by_id = {t.id: t for t in tasks}
    lines = [
        "flowchart LR",
        "  classDef foundation fill:#f4f4f2,stroke:#18181b,stroke-width:1.5px,color:#18181b",
        "  classDef parallel fill:#f0fdfa,stroke:#0f766e,stroke-width:1.3px,color:#18181b",
        "  classDef integration fill:#fffbeb,stroke:#b45309,stroke-width:1.3px,color:#18181b",
    ]
    for w_idx, wave in enumerate(waves, start=1):
        mode = "Nền móng" if w_idx == 1 else (f"Song song {len(wave)} task" if len(wave) > 1 else "Tích hợp")
        lines.append(f'  subgraph W{w_idx}["Wave {w_idx} · {mode}"]')
        for tid in wave:
            t = by_id[tid]
            nid = re.sub(r"[^A-Za-z0-9_]", "_", tid)
            safe_title = t.title.replace('"', "'").replace(";", " · ")[:48]
            frs = ", ".join(t.requirement_ids[:3])
            sub = f"<br/>({frs})" if frs else ""
            lines.append(f'    {nid}["{tid}: {safe_title}{sub}"]')
        lines.append("  end")

    for t in tasks:
        target = re.sub(r"[^A-Za-z0-9_]", "_", t.id)
        for dep in t.depends_on:
            src = re.sub(r"[^A-Za-z0-9_]", "_", dep)
            lines.append(f"  {src} --> {target}")

    for w_idx, wave in enumerate(waves, start=1):
        cls = "foundation" if w_idx == 1 else ("parallel" if len(wave) > 1 else "integration")
        nids = ",".join(re.sub(r"[^A-Za-z0-9_]", "_", tid) for tid in wave)
        if nids:
            lines.append(f"  class {nids} {cls}")

    return {
        "id": "task-wave-dag",
        "title": "Task Execution Wave DAG · Lịch chạy song song đa CLI",
        "kind": "flowchart",
        "source": "\n".join(lines),
    }
