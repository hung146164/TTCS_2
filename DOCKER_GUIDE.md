# Cài đặt và sử dụng AI Worker Manager

## 1. Cài môi trường

Cài Docker Engine hoặc Docker Desktop cùng Docker Compose v2: https://docs.docker.com/get-started/get-docker/.

Mở terminal tại thư mục chứa `compose.yaml`:

```bash
bash scripts/start.sh
docker compose ps
```

Script kiểm tra Docker/Compose và quyền kết nối Docker, build các image CLI rồi bật web. Host không cần cài Node.js, npm, Python hay CLI. Lần build đầu cần Internet và có thể mất vài phút. Những lần sau chỉ cần `docker compose up -d`.

- Orchestrator: http://127.0.0.1:8040
- Worker Manager: http://127.0.0.1:8060

Nếu cổng 8040 đang dùng:

```bash
WEB_PORT=8050 docker compose up -d
```

Sau đó dùng http://127.0.0.1:8050; Manager vẫn dùng 8060. Dùng cùng `WEB_PORT` khi bật lại.

## 2. Tạo worker và đăng nhập

1. Mở Worker Manager, nhập tên dễ nhận biết và chọn **Codex** hoặc **Antigravity**.
2. Tạo worker; chờ trạng thái đang chạy.
3. Bấm **Đăng nhập** để mở terminal của CLI.
4. Làm theo hướng dẫn của CLI trong terminal.
5. Sau khi CLI báo đăng nhập thành công, nhấn **Hoàn tất & kiểm tra**. Chờ worker kiểm tra phiên, hạn mức và gọi model thử; xem kết quả ngay trong hộp thoại.

**Codex:** mở URL và nhập mã mà CLI hiển thị, đăng nhập ChatGPT trên trang chính thức. Nếu tài khoản chưa cho phép device authentication, làm theo thông báo của nhà cung cấp.

**Antigravity:** Worker mở CLI chính thức `agy`. Hoàn thành thiết lập CLI nếu được hỏi. Trong môi trường không có trình duyệt, CLI hiển thị URL để bạn copy mở trên trình duyệt máy mình; đăng nhập Google và dán mã trở lại ô terminal nếu được yêu cầu. Có thể dùng mũi tên và Enter để chọn. Không dùng `/auth` của Gemini CLI cũ. Phiên Gemini CLI cũ không được chuyển tự động: cần đăng nhập Google lại. Sau khi đăng nhập, có thể nhấn **Xem /usage trong CLI** để xem số liệu quota do CLI cung cấp.

Người dùng tự xác nhận điều khoản, quyền tài khoản và trang đăng nhập. Không gửi mật khẩu tài khoản qua ô nhập terminal. Đóng hộp thoại chỉ ẩn phiên; dùng **Hoàn tất & kiểm tra** khi đã xong. Thao tác khởi động lại worker, giữ dữ liệu đăng nhập đã lưu rồi kiểm tra kết nối.

Worker đang chạy chỉ xác nhận container hoạt động. Dấu ✓ chỉ xuất hiện khi kiểm tra gọi model thành công; có thể tiêu tốn quota tài khoản. Nếu ✕, đọc lỗi về đăng nhập, quyền truy cập, quota hoặc kết nối mạng.

## 3. Gắn worker vào Orchestrator

1. Mở Orchestrator → **Quản lý AI → Thêm kết nối**.
2. Chọn loại kết nối **Worker được quản lý** (managed).
3. Chọn worker đã tạo; bấm tải lại danh sách nếu chưa xuất hiện.
4. Đặt tên, lưu và kiểm tra kết nối.
5. Gán kết nối cho role cần dùng.

Mỗi worker là một CLI với tài khoản riêng. Có thể tạo nhiều worker cùng loại để đăng nhập các tài khoản khác nhau. Kết nối API vẫn nhập key trực tiếp trong Orchestrator, không cần worker CLI.

## 4. Kiến trúc và dữ liệu

Các container chạy ngang hàng trên Docker Engine của máy, không chạy Docker lồng trong Docker. Worker chỉ mở API trong mạng Docker, không chiếm cổng host.

- Web Orchestrator: image nền `python:3.12-slim`, cổng host 8040.
- Worker Manager: image nền `python:3.12-slim`, cổng host 8060.
- Codex worker: image nền `node:22-bookworm-slim`, gồm Node/npm, Codex CLI, git, CA certificates và Python HTTP adapter.
- Antigravity worker: image nền `python:3.12-slim`, gồm Git, CA certificates, ripgrep, Python HTTP adapter và CLI `agy` chính thức phiên bản được cố định. Binary Google được kiểm tra SHA-512 khi build; không dùng gói Gemini CLI cũ.
- Các worker cùng provider dùng chung image; mỗi worker có container và volume đăng nhập riêng.
- Docker proxy giới hạn thao tác quản lý worker; chỉ proxy được mount Docker socket. Manager không nhận socket trực tiếp.

| Dữ liệu | Nơi lưu |
|---|---|
| Kết nối AI, phân vai, key mã hóa và khóa mã hóa | Volume `app-data` |
| Danh sách worker | Volume `manager-data`, SQLite `manager.db` |
| Phiên Codex | Volume `ai-worker-<id>-auth`, gắn vào `/home/node/.codex` |
| Phiên Antigravity | Volume `ai-worker-<id>-auth`, gắn toàn bộ `/home/node` để giữ cấu hình và credential riêng của CLI |

Volume Antigravity riêng bao gồm dữ liệu CLI dưới `.gemini`, `.config` và các vị trí lưu credential trong home do CLI sử dụng. Xóa worker sẽ xóa toàn bộ volume home đó. Không mount home của host.

Volumes Compose có tiền tố tên project trên máy. Credential host không được mount vào worker. Dữ liệu Docker độc lập với thư mục `data/` khi chạy Python trực tiếp.

Bản hiện tại dùng hai cổng web 8040 và 8060; chưa có Gateway gộp về một cổng. Chỉ bind loopback để demo trên máy cá nhân; chưa có lớp đăng nhập cho triển khai công khai.

## 5. Bật, tắt và xóa

- **Bật/Tắt worker:** giữ container và phiên đăng nhập.
- **Xóa worker:** nhập đúng tên xác nhận; xóa container và volume đăng nhập. Image chung được giữ lại. Worker tạo mới phải đăng nhập lại.
- **Gỡ kết nối trong Orchestrator:** gỡ cấu hình kết nối; muốn xóa worker cần sang Manager.

Tắt toàn bộ dịch vụ và worker do Manager tạo, giữ dữ liệu:

```bash
bash scripts/stop-all.sh
```

Bật lại web:

```bash
docker compose up -d
```

Sau đó vào Manager để bật các worker cần dùng. `docker compose down` không quản lý các worker tạo động; dùng script trên trước khi down.

Xem log dịch vụ:

```bash
docker compose logs --tail=100 web manager docker-proxy
```

Không dùng `docker compose down -v` nếu muốn giữ dữ liệu. Sao lưu volume dữ liệu cùng khóa mã hóa; không commit key, token hay log đăng nhập lên Git.

## Nguồn chính thức

- Codex authentication: https://developers.openai.com/codex/auth/
- Antigravity authentication: https://antigravity.google/docs/install?tab=cli
- Antigravity headless mode: https://antigravity.google/docs/cli/headless/
- Docker Compose: https://docs.docker.com/compose/


## Hạn mức và kết quả sau đăng nhập

- Nhấn **Hoàn tất & kiểm tra** sau khi nhập mã: web chờ worker sẵn sàng, đọc trạng thái/hạn mức, gọi một prompt kiểm tra rồi hiển thị kết quả.
- **Làm mới hạn mức** đọc dữ liệu tài khoản; Codex dùng `account/rateLimits/read` của app-server. Hiện phần trăm đã dùng, cửa sổ thời gian và thời điểm reset. Đây là quota tài khoản, có thể dùng chung giữa các worker, không phải số token riêng từng container. Không tự gọi model khi tải lại dashboard.
- Nếu nhà cung cấp không trả số liệu thì hiển thị chưa có dữ liệu, không suy diễn là không giới hạn. Snapshot có thời điểm cập nhật; nhấn làm mới để đọc lại.
- Google đã ngừng phục vụ Gemini CLI cho tài khoản cá nhân, gồm Google AI Pro/Ultra, từ **18/06/2026**. Dùng worker Antigravity mới; việc đăng nhập và quyền gọi model vẫn được xác nhận riêng. Gemini API được giữ nguyên. Nguồn: https://developers.googleblog.com/an-important-update-transitioning-gemini-cli-to-antigravity-cli/.
- Antigravity: nếu adapter chưa đọc được quota máy thì hiển thị chưa có dữ liệu, không ước tính. Mở Đăng nhập rồi nhấn **Xem /usage trong CLI** sau khi phiên đã sẵn sàng để xem hạn mức trực tiếp. Không chia sẻ link, mã hay log xác thực.
