# AGENTS.md — Quy tắc Kiến trúc "Bản đồ Dòng chảy" (Codebase-as-a-Map · Sweet Spot)

Mọi AI Agent (Antigravity, Codex, Claude Code, Cursor, và các agent bên trong `ai-orchestrator`) làm việc trên repository này hoặc sinh mã nguồn cho dự án mới PHẢI tuân thủ bộ quy tắc dưới đây để mã nguồn luôn rõ ràng như một tấm bản đồ dễ đi và ít God File nhất.

## 1. Cấu trúc Thư mục theo Dòng chảy 1 chiều (Flow-First Grammar)
Tổ chức mã nguồn theo đúng **3 lớp dòng chảy 1 chiều** (tối đa 3 cấp thư mục, không xé vụn):
- **Entry (`app.py`, `main.*`, `routers/`):** Mỏng (≤ 150 dòng/file), chỉ nhận input/request, kiểm tra cơ bản và điều hướng — **không** chứa business logic nặng.
- **Features / Modules (`features/<tính_năng>/` hoặc `core/engine/`):** Mỗi tính năng/miền nghiệp vụ là 1 vùng độc lập (`ui/routes → service/controller → domain logic → repo`), để nhiều Dev chạy song song trên các Git Worktree mà **không conflict**.
- **Shared & Infra (`shared/`, `infra/`, `core/`):**
  - `shared/` chỉ chứa contracts, types, schemas, constants, design tokens — **CẤM** import ngược lên `features/` hoặc nhét logic tạp nham.
  - `infra/` chứa adapter ra thế giới ngoài (DB, HTTP, Docker, Audio/ONNX, GitHub CI).

## 2. Biển chỉ đường GPS 4 dòng ở đầu mỗi file code mới
Mọi file mã nguồn mới nên bắt đầu bằng khối header ngắn 4 dòng:
```text
Flow: [Input/Trigger] -> [1 trách nhiệm duy nhất của file] -> [Output/Bước tiếp theo]
Public: <các hàm/class chính được phép gọi từ ngoài>
Depends: <module mà file này phụ thuộc>
CalledBy: <module gọi tới file này>
```
*(Không bắt buộc với file config/test siêu nhỏ; mục tiêu là giúp AI và người mới đọc 5 dòng đầu hiểu ngay vị trí file trong dòng chảy.)*

## 3. Ngân sách chống God File (Sweet Spot — Không cứng nhắc, không chia vụn)
- **Mức chuẩn đẹp:** ≤ 250–300 dòng/file, ≤ 40–60 dòng/hàm, đúng **1 lý do thay đổi**.
- **Ngưỡng cảnh báo (Warn):** > 400 dòng/file → cân nhắc tách theo vai trò trước khi phình thêm.
- **Ngưỡng chặn cứng (Hard Limit cho file mới):** > **650 dòng/file** (trừ file test, migration hoặc file sinh tự động) → **bắt buộc tách module**.
- **Cấm file "bãi rác" chung chung:** Không tạo `utils.*`, `helpers.*`, `misc.*`, `common.*` ôm đủ thứ — đặt tên đúng nghiệp vụ (VD: `date_format.py`, `pcm_ring_buffer.kt`, `coding_squad.py`).
- **Cấm chia vụn quá mức (Anti-Fragmentation):** Không tách thành hàng chục file 10–15 dòng gây khó lần theo luồng. Chỉ tách khi file vượt ~300 dòng **hoặc** trộn 2 tầng khác nhau (UI vs Logic thuần vs Hardware/DB).
- **Quy tắc cho file Legacy đã lớn** (VD trong repo này: `core/engine/stage_coding.py`, `core/db.py`): Hotfix nhỏ sửa trực tiếp cho nhanh; **tính năng mới tuyệt đối tách ra module mới** rồi gọi vào thay vì nhét thêm hàng trăm dòng vào file cũ.

## 4. Tấm bản đồ cấp 0 (`PROJECT_MAP.md`)
- Luôn duy trì `PROJECT_MAP.md` (gọn ≤ 80 dòng) ở gốc dự án: sơ đồ dòng chảy tổng thể + bảng mục lục file chính.
- Khi **thêm, xóa hoặc tách module mới**, luôn cập nhật 1 dòng tương ứng trong `PROJECT_MAP.md` để bản đồ không bao giờ lỗi thời.
