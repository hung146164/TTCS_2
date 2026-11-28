# Domain Playbook: Realtime Audio / Voice / Camera / Game & On-Device AI

1. **Kiểm toán Ngân sách Độ trễ (Latency Budget — BẮT BUỘC):**
   - Tính tổng độ trễ vật lý: `thu âm/VAD + chuyển luồng + suy luận model AI + cập nhật UI`.
   - Với game/tương tác thời gian thực: KHÔNG ghép bộ giải mã batch `OfflineRecognizer` (trễ 1.5–2.5s) vào chướng ngại vật chạy liên tục không phanh — bắt buộc dùng **Streaming (`OnlineRecognizer`)** HOẶC thiết kế cơ chế game **tạm chậm / dừng chờ đọc tại vùng mục tiêu** để người dùng luôn kịp phản hồi.
2. **Vòng đời Phần cứng & Xin quyền bất đồng bộ:**
   - Xin quyền Micro/Camera theo chuẩn bất đồng bộ (`onRequestPermissionsResult` trên Android), chỉ báo từ chối khi người dùng thực sự chọn Từ chối.
   - Giải phóng toàn bộ tài nguyên native (`AudioRecord.release()`, `stream.free()`, `dispose()`) trong khối `finally`.
3. **Màn hình Chẩn đoán Phần cứng trên Home (Test Mic / Test Camera):**
   - Luôn có nút **Kiểm tra Phần cứng** ngay màn Home trước khi vào luồng chính (trạng thái quyền, cột sóng `rmsDb`/preview sống, thử nhận dạng 1 mẫu in nguyên văn + độ trễ ms + báo lỗi thật thay vì `catch (_)` im lặng).
