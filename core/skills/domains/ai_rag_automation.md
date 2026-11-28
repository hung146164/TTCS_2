# Domain Playbook: AI Tool / RAG / Workflow Automation

1. **Minh bạch nguồn & Chống bịa (Grounding & Citations):**
   - Mọi câu trả lời tổng hợp tài liệu/RAG phải trích dẫn rõ nguồn (`[Doc #1]`, đoạn gốc) và tách biệt phần dữ liệu lấy từ tài liệu với phần suy luận.
2. **Bảo vệ chi phí, Timeout & Fallback:**
   - Đặt giới hạn kích thước đầu vào, timeout rõ ràng, xử lý lỗi rate-limit/mất mạng thân thiện (không crash 500), và có chế độ chạy thử cục bộ/mock có kiểm soát để QA xác minh toàn luồng trong sandbox `--network none`.
3. **Lịch sử phiên & Quản trị Prompt:**
   - Lưu lịch sử chạy (thời gian, trạng thái, kết quả, token nếu có) và cho phép người dùng xuất kết quả ra Markdown/JSON/CSV.
