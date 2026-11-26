# Bộ sơ đồ demo AI Orchestrator

Giải nén ZIP rồi mở index.html. Mỗi sơ đồ có ảnh JPG, bản vector SVG, mã .mmd, link Mermaid Live để xem và sửa.

Thứ tự trình bày: tổng quan → workflow → phân CLI → sequence → trạng thái job → CSDL.

## Kiến trúc tổng thể
Ba CSDL tách biệt. CLI workers và sandbox là các container ngang hàng. Proxy Docker nằm phía sau để giới hạn thao tác quản lý; sơ đồ tổng quan lược bỏ proxy và mạng nội bộ.

## Quy trình phát triển sản phẩm
PM điều phối các giai đoạn. Coding tự verify trong sandbox trước khi chuyển QA. Vòng QA → Coding thể hiện đường giao sửa lỗi sau review, không khẳng định tự lặp vô hạn. Cổng 3 hiện do người dùng duyệt, chưa cưỡng chế passed=true.

## Quét job và phân CLI
Python asyncio.Event đánh thức dispatcher ngay; khi không có tín hiệu thì kiểm tra lại sau tối đa2 giây. PostgreSQL FOR UPDATE SKIP LOCKED nhận job. roles → connections chọn worker cụ thể; chưa cân bằng tải theo worker rảnh.

## Sequence gọi CLI cho một job
Lookup roles/connections thực tế dùng SQLite. Mũi tên tự gọi ở Role Runner/Manager biểu diễn tra cấu hình, không phải LLM tự suy luận chọn worker. Không giữ transaction PostgreSQL trong suốt thời gian gọi model.

## Vòng đời job
Đúng các trạng thái trong execution_jobs. Dispatcher bỏ qua dự án paused. Recovery sau restart cũng có thể đưa running về pending hoặc failed theo số lần thử. Đây là trạng thái job, không phải trạng thái toàn bộ dự án.

## ERD workspace - PostgreSQL
Chỉ các trường chính của7 bảng nghiệp vụ. FK project_id có khai báo trong SQLAlchemy. artifacts chứa Requirement, ADR, API Contract, Task Contract, Source Code, Test Result, Bug Ticket, Deployment Manifest theo version.

## ERD cấu hình AI - hai SQLite
connections/roles nằm trong workspace.db. Ba bảng worker nằm trong manager.db. Các đường nét đứt là liên kết logic do code quản lý, không phải FK CSDL; connections.endpoint chỉ trỏ worker khi provider=managed. Phiên CLI nằm trong volume, API key mã hóa trong secret.