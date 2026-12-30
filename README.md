# AI Orchestrator

> Nền tảng mã nguồn mở chạy cục bộ (**self-hosted**) điều phối đội ngũ đa tác tử AI phát triển phần mềm qua 5 giai đoạn, thực thi cách ly trên Docker Sandbox và phản biện chéo khác họ AI.

![Python](https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-Control%20Plane-009688?style=flat-square&logo=fastapi&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-17-4169E1?style=flat-square&logo=postgresql&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-Compose%20v2-2496ED?style=flat-square&logo=docker&logoColor=white)
![Version](https://img.shields.io/badge/Release-v1.2.0-0F766E?style=flat-square)

![AI Orchestrator Workspace](web/docs_assets/01-workspace.png)

```mermaid
flowchart LR
    A[GĐ 0-1: PM & BA] --> G1{Cổng 1}
    G1 --> B[GĐ 2: Architect & Spec-Kit]
    B --> G2{Cổng 2}
    G2 --> C[GĐ 3: 2-3 Dev Song song<br/>Git Worktree & 17 Gates]
    C --> D[GĐ 4: QA Độc lập<br/>Sandbox & Playwright]
    D --> G3{Cổng 3}
    G3 --> E[GĐ 5: Docker Preview<br/>CI APK & Handover ZIP]
```

---

## 1. Triển khai từng bước

### Chuẩn bị trước khi chạy
- **Docker:** Cài sẵn **Docker Desktop** (Windows/macOS) hoặc **Docker Engine + Compose v2** (Linux).
- **Phần cứng:** Tối thiểu **8 GB RAM** (khuyến nghị 16 GB nếu chạy nhiều Worker và Playwright QA) và **10 GB** ổ cứng trống.

### Bước 1: Tải mã nguồn về máy
```bash
git clone https://github.com/hung146164/TTCS_2.git
cd TTCS_2
```
*(Nếu dùng gói `.zip`, chỉ cần giải nén ra thư mục không có dấu tiếng Việt, ví dụ `C:\ai-orchestrator` hoặc `~/ai-orchestrator`.)*

### Bước 2: Khởi chạy hệ thống
Lần chạy đầu script sẽ **tự tạo tệp `.env` từ `.env.example`**, tự build sẵn 3 ảnh lõi (`codex`, `antigravity`, `sandbox`) và khởi động 4 dịch vụ nền (`postgres`, `docker-proxy`, `manager`, `web`). Quá trình build lần đầu mất khoảng **3 đến 8 phút** tùy tốc độ mạng (các lần bật lại sau chỉ mất **~5 giây**).

- **Trên Windows:**
  1. Mở **Docker Desktop** và chờ biểu tượng Docker báo **Running**.
  2. Nhấp đúp tệp **`start-windows.bat`** trong thư mục gốc.
  3. Khi muốn dừng hệ thống (giữ nguyên dữ liệu): nhấp đúp **`stop-windows.bat`**.

- **Trên Linux / macOS:**
```bash
chmod +x scripts/*.sh cli-login.sh
bash scripts/setup.sh
```

> [!TIP]
> **Gặp lỗi `permission denied` với `/var/run/docker.sock` trên Linux (thường gặp khi cài Docker qua Snap hoặc chưa thêm nhóm `docker`)?**
> Chạy ngay bằng lệnh:
> ```bash
> sudo bash scripts/setup.sh
> ```
> *(Khi muốn dừng hệ thống: `bash scripts/stop-all.sh` hoặc `sudo bash scripts/stop-all.sh`.)*

### Bật / Tắt nhanh cho các lần dùng sau (chỉ ~3 giây, KHÔNG tải lại)
Sau lần chạy đầu, **Docker tự lưu toàn bộ image (cache)** cùng **toàn bộ dữ liệu dự án, PostgreSQL và tài khoản AI (Docker volumes)** ngay trên máy. Các lần dùng sau không cần tải hay build lại từ đầu:

| Thao tác | Windows | Linux / macOS |
|---|---|---|
| **Bật lại nhanh (không tải, không build)** | Nhấp đúp **`start-windows.bat`** *(hoặc `docker compose up -d`)* | `bash scripts/setup.sh` *(hoặc `docker compose up -d`)* |
| **Tắt hệ thống (giữ nguyên dữ liệu & image)** | Nhấp đúp **`stop-windows.bat`** | `bash scripts/stop-all.sh` *(hoặc `docker compose stop`)* |
| **Cập nhật sau khi `git pull` mã nguồn mới** | `start-windows.bat --rebuild` *(hoặc `docker compose up -d --build`)* | `bash scripts/setup.sh --rebuild` |

> [!WARNING]
> **KHÔNG chạy `docker compose down -v`** hoặc xóa các Docker volume (`pg-data`, `ai-orchestrator-workspaces`, `ai-worker-*-auth`) nếu bạn muốn giữ nguyên dữ liệu dự án, lịch sử kiểm thử và phiên đăng nhập AI.

### Bước 3: Kiểm tra hệ thống đã chạy thành công
Mở trình duyệt truy cập các địa chỉ cục bộ (chỉ mở trên `127.0.0.1`, không mở ra mạng ngoài):

| Dịch vụ | Địa chỉ | Kết quả khi chạy đúng |
|---|---|---|
| **Web Dashboard** | `http://127.0.0.1:8040` | Hiện giao diện chính 7 tab, hỗ trợ chuyển Sáng/Tối |
| **Worker Manager** | `http://127.0.0.1:8060` | Hiện giao diện quản lý CLI Worker & GitHub CI |
| **Tài liệu offline** | `http://127.0.0.1:8040/docs` | Hiện hướng dẫn vận hành tích hợp (tìm nhanh `Ctrl+K`) |
| **Local Preview** | `http://127.0.0.1:8100-8199` | Tự mở khi chạy xem trước ứng dụng Web ở Giai đoạn 5 |

*(Tùy chọn nâng cao: nếu cần thêm Claude Code, Node.js, Playwright QA hoặc Flutter Mobile, chạy thêm lệnh sau:)*
```bash
docker compose --profile images build                # Thêm claude, sandbox-node, sandbox-qa
docker compose --profile mobile build sandbox-flutter # Thêm cho dự án Flutter Mobile
```

---

## 2. Hướng dẫn sử dụng từng bước

### Bước 1: Dùng thử ngay trong 10 giây (không cần API Key)
1. Mở **`http://127.0.0.1:8040`**.
2. Bấm **Tạo dự án mới** (hoặc thanh hướng dẫn đầu trang) → chọn **Nạp Dự án Mẫu (0 cần API Key)**.
3. Mở lần lượt các tab bên trái (**Hồ sơ & Sơ đồ**, **Bảng việc**, **Sự kiện**, **Bộ nhớ Công ty**) để xem trọn bộ dữ liệu mẫu 5 giai đoạn, sơ đồ Mermaid cục bộ và báo cáo kiểm thử QA.

### Bước 2: Tạo & đăng nhập CLI Worker (để chạy sinh mã thật)
1. Mở **`http://127.0.0.1:8060`**, bấm **Tạo Worker**, đặt tên và chọn nhà cung cấp (**OpenAI Codex** hoặc **Google Antigravity**).
2. Bấm **Đăng nhập** ngay trên thẻ Worker vừa tạo và làm theo hướng dẫn OAuth hiện trong cửa sổ terminal.
3. Chọn mô hình muốn sử dụng cho Worker đó và kiểm tra trạng thái chuyển sang **Sẵn sàng (OK)**.

### Bước 3: Phân công Đội ngũ AI cho 6 phòng ban
1. Quay lại **`http://127.0.0.1:8040`** → mở tab **Đội ngũ AI**.
2. Bấm **Đồng bộ Worker** để nạp danh sách Worker từ cổng `:8060` (hoặc nhập thêm **API Key**; hệ thống tự mã hóa Fernet trước khi lưu).
3. Gán tài khoản cho 6 vai trò (**PM**, **BA**, **Architect**, **Coding**, **QA**, **Deploy**):
   - Muốn bật **Phản biện chéo Cross-AI**: ghép 2 họ khác nhau giữa vai trò viết và vai trò phản biện/QA (ví dụ Codex viết mã, Antigravity thẩm định/QA).
   - Muốn chạy song song nhiều Dev: bật thêm ghế `Coding:dev_1..dev_3` và kéo thả thứ tự dự phòng failover.

### Bước 4: Tạo dự án và vận hành trọn 5 giai đoạn
1. **Khởi tạo & Duyệt Cổng 1 (GĐ 0-1):** Bấm **Tạo dự án mới**, chọn 1 trong 4 mẫu stack (`FastAPI`, `React/Vite`, `Fullstack`, `Flutter`) hoặc **Nhập kho Git có sẵn**; chọn mức tự chủ (`Steer`, `Semi-Auto`, `Autonomous`). Trao đổi chốt yêu cầu với **PM**, xem hồ sơ `Requirement` tại tab **Hồ sơ & Sơ đồ** và bấm **Phê duyệt Cổng 1**.
2. **Thiết kế kiến trúc & Duyệt Cổng 2 (GĐ 2):** Kiểm tra bộ `ADR`, `API Contract`, `Task Contract (Wave DAG)` cùng điểm độ phủ **Spec-Kit** (0-100), sau đó bấm **Phê duyệt Cổng 2** để mở khóa thi công.
3. **Theo dõi thi công song song & Xem Git Diff (GĐ 3):** Quan sát tiến độ trực tiếp trên thanh **Live Flight Tracker** và tab **Bảng việc (Kanban)**; bấm trực tiếp vào mã commit trong hồ sơ `Source Code` để xem **Git Commit Diff** tô màu xanh/đỏ ngay trên trình duyệt.
4. **Kiểm thử tự động & Duyệt Cổng 3 (GĐ 4):** Mở hồ sơ `Test Result` để xem kết quả unit test trong Sandbox khóa mạng (`--network none`), ảnh chụp Playwright trên 4 kích thước màn hình và Phiếu nghiệm thu Tầng 3, rồi bấm **Phê duyệt Cổng 3**.
5. **Xem trước & Bàn giao sản phẩm (GĐ 5):** Bấm **Khởi chạy Preview** (mở ứng dụng Web tại `http://127.0.0.1:81xx`), **Build APK CI** (với dự án Flutter) hoặc **Tải Handover ZIP** để xuất trọn bộ mã nguồn sạch kèm hồ sơ kỹ thuật.

---

Tài liệu kỹ thuật tham khảo thêm: [PROJECT_MAP.md](PROJECT_MAP.md) · [AGENTS.md](AGENTS.md) · [DOCKER_GUIDE.md](DOCKER_GUIDE.md) · Cổng tài liệu offline tại `http://127.0.0.1:8040/docs`.
