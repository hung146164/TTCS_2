# AI Orchestrator

> Nền tảng mã nguồn mở chạy cục bộ (**self-hosted**) điều phối đội ngũ đa tác tử AI phát triển phần mềm qua 5 giai đoạn, thực thi cách ly trên Docker Sandbox và phản biện chéo khác họ AI.

![Python](https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-Control%20Plane-009688?style=flat-square&logo=fastapi&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-17-4169E1?style=flat-square&logo=postgresql&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-Compose%20v2-2496ED?style=flat-square&logo=docker&logoColor=white)
![Version](https://img.shields.io/badge/Release-v1.2.0-0F766E?style=flat-square)

![AI Orchestrator Workspace](web/docs_assets/01-workspace.png)

![AI Orchestrator Workflow](web/docs_assets/00-workflow.png)

---

## 1. Triển khai

### Yêu cầu
- **Hệ điều hành:** Windows 10/11 (WSL2), Linux hoặc macOS.
- **Docker:** Docker Engine 24+ / Docker Desktop kèm Docker Compose v2 (`docker compose version`).
- **Tài nguyên:** Tối thiểu 8 GB RAM (khuyến nghị 16 GB khi chạy nhiều Worker và Playwright QA).

### Cài đặt & Khởi chạy

```bash
git clone https://github.com/hung146164/TTCS_2.git
cd TTCS_2
cp .env.example .env      # Windows: copy .env.example .env
```

- **Windows:** Mở Docker Desktop rồi nhấp đúp **`start-windows.bat`** (tắt bằng **`stop-windows.bat`**).
- **Linux / macOS:**

```bash
chmod +x scripts/*.sh cli-login.sh
bash scripts/setup.sh      # Khởi chạy 4 dịch vụ nền (postgres, docker-proxy, manager, web)
bash scripts/stop-all.sh   # Dừng hệ thống (giữ nguyên dữ liệu trong Docker volume)
```

> [!TIP]
> **Gặp lỗi `permission denied` với `/var/run/docker.sock` trên Linux?**
> Chạy ngay bằng quyền quản trị:
> ```bash
> sudo bash scripts/setup.sh
> ```
> *(Hoặc làm theo lệnh cấp quyền nhóm `docker` mà `setup.sh` tự nhận diện cho Docker Engine / Snap Docker / Docker Desktop.)*

- **Dựng thêm ảnh Worker & Sandbox nâng cao** *(lần chạy đầu `setup.sh` và `start-windows.bat` đã tự động build sẵn `codex`, `antigravity` và `sandbox` Python; chạy thêm lệnh sau nếu cần thêm `claude`, Node.js, Playwright QA hoặc Flutter)*:

```bash
# Đủ toàn bộ CLI Worker (thêm Claude Code) & Sandbox Web/Node/Playwright QA:
docker compose --profile images build

# Thêm cho dự án Mobile Flutter:
docker compose --profile mobile build sandbox-flutter
```

### Địa chỉ dịch vụ (chỉ lắng nghe nội bộ `127.0.0.1`)

| Dịch vụ | Địa chỉ | Chức năng |
|---|---|---|
| Web Dashboard | `http://127.0.0.1:8040` | Giao diện điều phối 5 giai đoạn, Kanban, Git Diff & `/docs` |
| Worker Manager | `http://127.0.0.1:8060` | Quản lý container CLI Worker, đăng nhập OAuth & GitHub CI |
| Local Preview | `http://127.0.0.1:8100-8199` | Container chạy thử sản phẩm Web sau Giai đoạn 5 |

---

## 2. Hướng dẫn sử dụng

### Bước 1: Xem nhanh trong 10 giây (không cần API Key)
1. Mở **`http://127.0.0.1:8040`**, bấm **Tạo dự án mới** → **Nạp Dự án Mẫu (0 cần API Key)**.
2. Mở lần lượt các tab **Hồ sơ & Sơ đồ**, **Bảng việc**, **Sự kiện** và **Bộ nhớ Công ty** để xem trọn bộ dữ liệu mẫu 5 giai đoạn.

### Bước 2: Kết nối tài khoản AI & Phân công 6 vai trò
1. Mở **`http://127.0.0.1:8060`**, tạo CLI Worker (`Codex`, `Antigravity` hoặc `Claude Code`), đăng nhập OAuth và chọn mô hình.
2. Tại **`http://127.0.0.1:8040`** → tab **Đội ngũ AI**, bấm **Đồng bộ Worker** (hoặc thêm API Key, tự mã hóa Fernet) rồi gán cho 6 vai trò (`PM`, `BA`, `Architect`, `Coding`, `QA`, `Deploy`).
3. Ghép 2 họ mô hình khác nhau giữa tác giả và người phản biện để bật **Cross-AI Review**, đồng thời có thể bật 2 đến 3 ghế Coding song song (`dev_1..dev_3`) và chuỗi dự phòng failover.

### Bước 3: Chạy dự án thực tế qua 5 giai đoạn
1. **Khởi tạo & Cổng 1 (GĐ 0-1):** Tạo dự án từ 4 mẫu stack (`FastAPI`, `React/Vite`, `Fullstack`, `Flutter`) hoặc **Nhập kho Git có sẵn**; chọn mức tự chủ (`Steer`, `Semi-Auto`, `Autonomous`), trao đổi với PM và duyệt `Requirement` tại Cổng 1.
2. **Thiết kế & Cổng 2 (GĐ 2):** Kiểm tra `ADR`, `API Contract`, `Task Contract (Wave DAG)` cùng điểm phủ `Spec-Kit` rồi duyệt Cổng 2 để mở khóa thi công.
3. **Thi công song song (GĐ 3):** Theo dõi tiến trình trên thanh **Live Flight Tracker** và **Kanban**; bấm thẳng mã commit trong `Source Code` để xem **Git Commit Diff** tô màu ngay trên trình duyệt.
4. **Kiểm thử & Cổng 3 (GĐ 4):** Đọc `Test Result` gồm unit test trong Sandbox khóa mạng (`--network none`), ảnh chụp Playwright 4 kích thước và Phiếu nghiệm thu Tầng 3, sau đó duyệt Cổng 3.
5. **Xem trước & Bàn giao (GĐ 5):** Bấm **Khởi chạy Preview** (`:81xx`), **Build APK CI** (với Flutter) hoặc **Tải Handover ZIP** để xuất mã nguồn sạch kèm toàn bộ hồ sơ.

---

Tài liệu kỹ thuật khác: [PROJECT_MAP.md](PROJECT_MAP.md) · [AGENTS.md](AGENTS.md) · [DOCKER_GUIDE.md](DOCKER_GUIDE.md) · Cổng tài liệu offline tại `http://127.0.0.1:8040/docs`.
