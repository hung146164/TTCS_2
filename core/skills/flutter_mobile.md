# Stack Skill: Flutter 3 · Mobile App (Android APK + Web Preview)

Quy chuẩn thực chiến rút ra từ vận hành thật (BẮT BUỘC tuân thủ):

1. **Cấu trúc sạch & tương thích đa nền tảng (Android + Web)**:
   - Giữ nguyên khung `android/`, `web/`, `pubspec.yaml` đã scaffold sẵn. Entrypoint Kotlin mặc định là `android/app/src/main/kotlin/com/aiorchestrator/app_template/MainActivity.kt` (khi khai báo `allowed_files` nên dùng `android/app/src/main/kotlin/*`). Chia code gọn theo vùng (`lib/models/`, `lib/engine/`, `lib/services/`, `lib/state/`, `lib/theme/`, `lib/widgets/`, `lib/screens/`) — mỗi file ≤ 350 dòng.
   - TUYỆT ĐỐI KHÔNG import `dart:html`, `dart:js_interop`, hoặc `package:web` trực tiếp trong file dùng chung cho Android! Bắt buộc tách bằng **Conditional Import** (`*_stub.dart` / `if (dart.library.js_interop) '*_web.dart'` / `if (dart.library.io) '*_io.dart'`).

2. **Offline-First & Không dùng CDN ngoài**:
   - Không phụ thuộc mạng khi `network_install=block` (dùng thuần Flutter Material 3 / Cupertino).
   - Không chèn Google Fonts CDN hay script ngoài vào `web/index.html`; Orchestrator tự nhúng font `Roboto` cục bộ cho Web Preview.

3. **Nhận dạng Giọng nói (Android `SpeechRecognizer` + Web Speech API) — QUY TẮC SỐNG CÒN**:
   - **Android (`MainActivity.kt`)**:
     • **TUYỆT ĐỐI KHÔNG** bật cứng `RecognizerIntent.EXTRA_PREFER_OFFLINE = true` (hoặc default `preferOffline = true`)! Phần lớn điện thoại Android chưa tải gói tiếng Việt offline nên sẽ lập tức fail `ERROR_NO_MATCH` / `ERROR_NETWORK`. Mặc định `preferOffline = false` (ưu tiên online chính xác, chỉ bật offline nếu người dùng tự chọn trong Cài đặt).
     • Đặt `EXTRA_MAX_RESULTS = 5` và gửi đủ danh sách `alternatives` (`List<String>`) cùng `rmsDb` từ `onRmsChanged(rmsdB: Float)` về Flutter qua `EventChannel` để vẽ sóng âm (waveform) sống động theo thời gian thực.
     • **KHÔNG** gọi `speechRecognizer?.destroy()` rồi tạo mới liên tục < 500ms! Tái sử dụng cùng 1 instance `SpeechRecognizer`, chỉ gọi `cancel()` trước khi `startListening()`, debounce tự động nghe lại ≥ 600ms, và xử lý sạch `ERROR_RECOGNIZER_BUSY` (8).
     • Luôn có nút **Nhấn để nói / Tạm dừng mic** song song chế độ tự nghe liên tục.
   - **Web (`*_web.dart`)**:
     • BẮT BUỘC đăng ký ĐẦY ĐỦ cả 4 callback: `onstart`, `onresult`, `onerror`, VÀ **`onend`**! Khi Chrome tự ngắt sau lúc im lặng, `onend` phải thông báo về Flutter để cập nhật trạng thái nút Mic hoặc khởi động lại sạch — TUYỆT ĐỐI KHÔNG để UI kẹt vĩnh viễn ở `"Đang nghe"`.
     • Nếu trình duyệt không hỗ trợ `SpeechRecognition`/`webkitSpeechRecognition` hoặc chạy HTTP không có quyền mic: hiển thị thông báo thân thiện + cung cấp **nút Tập thử / Nhập câu hoặc Mô phỏng giọng nói** để người dùng vẫn trải nghiệm được đầy đủ gameplay.
   - **Chấm phát âm thông minh & Dữ liệu tự nhiên (CHỐNG APP ĐỒ CHƠI)**:
     • **LUÔN hiển thị nguyên văn chữ máy vừa nghe được** (cả partial lẫn final, kể cả khi `confidence < 0.65`) để người dùng biết máy nhận thành gì — TUYỆT ĐỐI KHÔNG xóa trắng transcript!
     • Khi chấm cặp âm dễ nhầm (như `N` vs `L` tiếng Việt): kiểm tra trên **top 3–5 `alternatives`** từ STT và chấm chính xác **âm đầu mục tiêu (`n` không phải `ng`/`nh` vs `l`)** kèm phản hồi trực quan ô nào đúng/sai, tránh đánh trượt oan vì nhiễu dấu thanh hoặc 1 từ đệm ngắn.
     • **BỘ DỮ LIỆU TIẾNG VIỆT PHẢI LÀ CỤM TỪ / CÂU CÓ NGHĨA TỰ NHIÊN** (VD: *"con nai vàng"*, *"nồi cơm nóng"*, *"làn gió mát"*, *"lung linh ánh nến"*, *"nắng lên lung linh"*), phân chia cấp độ theo độ dài 2–5 tiếng. **TUYỆT ĐỐI CẤM** sinh tổ hợp 1 âm tiết vô nghĩa kiểu `na`, `ná`, `nà`, `nạ` chỉ để đạt số lượng câu!

4. **Âm thanh native Android (`MainActivity.kt`) — Bài học bắt buộc**:
   - Nếu tổng hợp âm thanh bằng `AudioTrack` trong Kotlin: BẮT BUỘC dùng `sampleRate = 44100`, `AudioTrack.MODE_STREAM` (KHÔNG dùng `MODE_STATIC` dễ bị cắt hoặc nhỏ hơn `minBufferSize`), `bufferSize = max(byteCount, AudioTrack.getMinBufferSize(44100, CHANNEL_OUT_MONO, ENCODING_PCM_16BIT) * 2)`, `USAGE_GAME`, `amplitude` `0.75–0.85`, chèn `150ms` khoảng lặng cuối mảng PCM, gọi `play()` → `write()` → `Thread.sleep(durationMs + 220)` trước khi `stop()/release()`.
   - Trên Web (`*_web.dart`): dùng Web Audio API (`AudioContext`) an toàn sau thao tác người dùng.

5. **Đồ họa Game & UI Mobile Chuẩn Studio (Không "bài tập mẫu")**:
   - Mọi nhân vật/chướng ngại vật vẽ bằng `CustomPainter` PHẢI có chiều sâu thị giác: bầu trời gradient nhiều tầng, đồi núi/cỏ parallax, bóng đổ mềm tiếp đất, viền outline & highlight ánh sáng trên nhân vật, biểu cảm khuôn mặt thay đổi theo trạng thái (chạy, nhảy vui, vấp buồn), và hiệu ứng hạt (bụi chân / ngôi sao / confetti) khi ghi điểm.
   - **Bố cục cụm từ mục tiêu**: đặt các ô tiếng trên **1 hàng ngang cân đối** (`FittedBox` / `Row` / `Wrap` với padding gọn), TUYỆT ĐỐI KHÔNG để 2 từ bị ép rớt thành 2 dòng dọc lơ lửng trong một thẻ trắng khổng lồ!
   - Đầy đủ vòng đời màn hình: Màn Home / Chọn chế độ & Cấp độ + Màn Chơi chính (HUD điểm/combo/mạng tim, nút tạm dừng, sóng mic động, chữ máy nghe được, nút bỏ qua/nghe mẫu) + Màn Tổng kết & Thống kê lỗi hay sai.

6. **Kiểm thử & Phân tích tĩnh**:
   - Không để `TODO`, `UnimplementedError`, hoặc widget test chạm `context` sau `dispose()`.
   - Mọi tương tác bàn phím/cảm ứng phải hoạt động được cả trên màn hình mobile (`390×844`) lẫn Web Preview.
