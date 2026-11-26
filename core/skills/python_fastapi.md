# Stack Skill: Python 3.12 · FastAPI + SQLite WAL + SSR Web UI

Quy chuẩn thực chiến rút ra từ vận hành thật (BẮT BUỘC tuân thủ):

1. **Tách rõ API Router & HTML SSR Views**:
   - Các router API (`app/routers/*.py`) CHỈ khai báo endpoint `/api/*` trả JSON; TUYỆT ĐỐI KHÔNG tạo route HTML stub rỗng (`<h1>...</h1>`) che đè template Jinja2 thật.
   - Mọi `<a href="/...">` trong Header/Footer/Button phải trả HTTP 200 với template đầy đủ (có thật `<form>`/`<input>` cho trang đăng nhập, giỏ hàng, thanh toán, quản trị).
2. **Dữ liệu ban đầu & SQLite WAL**:
   - Bật `PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON;` và tự seed dữ liệu mẫu (kèm tài khoản demo rõ ràng) ngay khi khởi tạo DB nếu bảng trống.
   - SSR trang chủ `/` phải truyền đủ bộ đếm (`counts`) và dữ liệu ngay lần tải đầu, không để hiện `(0)` khi DB đã có bản ghi.
3. **Giao diện Studio-Grade 100% Offline**:
   - Không dùng CDN ngoài (`cdn.tailwindcss.com`, Google Fonts, FontAwesome CDN). Dùng CSS/SVG nội bộ sắc nét.
   - Hình ảnh/QR trong trang thanh toán phải khóa kích thước trong khung flex (`max-width: 180px; flex-shrink: 0`) để không đè chữ.
4. **Kiểm thử tự động**:
   - Viết `pytest` dùng `TestClient` + DB tạm (`tmp_path`), kiểm tra đủ luồng nghiệp vụ chính và xác nhận mọi route HTML chính không trả 404/500.
