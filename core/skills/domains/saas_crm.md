# Domain Playbook: SaaS / CRM / Admin Dashboard (Chuẩn Outsource Enterprise)

1. **Phân quyền & Tài khoản mẫu (RBAC + Seed):**
   - Luôn có phân quyền rõ ràng (`admin`, `manager`/`staff`, `viewer`) bảo vệ ở cả API lẫn UI, mật khẩu hash chuẩn (PBKDF2/bcrypt — không lưu plaintext).
   - Tự động seed tối thiểu 2 tài khoản mẫu có dữ liệu thực tế (không để bảng trống trơn khi vừa khởi chạy) và in rõ tài khoản test trong màn đăng nhập + README.
2. **Nghiệp vụ CRUD & Bảng dữ liệu thật:**
   - Mọi danh sách chính phải hỗ trợ tìm kiếm (`q`), lọc trạng thái, phân trang và thông báo lỗi validation rõ ràng từng trường.
   - Ghi lịch sử thay đổi (`audit_logs`: ai sửa, sửa gì, lúc nào) cho các hành động tạo/sửa/xóa trọng yếu.
3. **Dashboard KPI & Biểu đồ trực quan:**
   - Trang tổng quan hiển thị 4 thẻ KPI tính trực tiếp từ DB (không hardcode số giả), biểu đồ xu hướng hoặc thanh phân bổ gọn gàng, bố cục responsive sạch đẹp không tràn ngang.
