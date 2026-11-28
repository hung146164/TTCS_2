# Domain Playbook: E-Commerce / Storefront / POS (Chuẩn Bán Hàng Thực Tế)

1. **Danh mục & Giỏ hàng nhất quán:**
   - Số lượng sản phẩm trên các tab danh mục (`Tất cả (N)`) phải tính từ dữ liệu thật (cấm hiển thị `(0)` khi vẫn có sản phẩm).
   - Giỏ hàng lưu bền vững (session/DB), tự tính lại tổng tiền, thuế/phí ship, tồn kho ở phía server (không tin tổng tiền client gửi lên).
2. **Luồng Thanh toán & Đơn hàng khép kín:**
   - Trang `/checkout`, `/login`, `/account`, `/admin` phải có form HTML/UI thực tế (cấm trang stub chỉ có tiêu đề).
   - Vòng đời đơn hàng rõ ràng (`pending` → `confirmed` → `shipping` → `completed` / `cancelled`) với kiểm tra chuyển trạng thái hợp lệ và trừ/hoàn tồn kho nhất quán.
3. **Trải nghiệm hình ảnh & dữ liệu thực tế:**
   - Dùng tên sản phẩm, mô tả, giá tiền thực tế (không Lorem Ipsum), mọi ảnh đều có fallback/SVG chuẩn không bao giờ hiện ảnh vỡ (`naturalWidth == 0`).
