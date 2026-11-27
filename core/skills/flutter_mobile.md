# Stack Skill: Flutter 3 · Mobile App (Android APK + Web Preview)

Quy chuẩn thực chiến rút ra từ vận hành thật (BẮT BUỘC tuân thủ):

1. **Cấu trúc sạch & tương thích đa nền tảng (Android + Web)**:
   - Giữ nguyên khung `android/`, `web/`, `pubspec.yaml` đã scaffold sẵn. Entrypoint Kotlin mặc định là `android/app/src/main/kotlin/com/aiorchestrator/app_template/MainActivity.kt` (khi khai báo `allowed_files` nên dùng `android/app/src/main/kotlin/*`). Chia code gọn theo vùng (`lib/models/`, `lib/engine/`, `lib/services/`, `lib/state/`, `lib/theme/`, `lib/widgets/`, `lib/screens/`) — mỗi file ≤ 350 dòng.
   - TUYỆT ĐỐI KHÔNG import `dart:html`, `dart:js_interop`, hoặc `package:web` trực tiếp trong file dùng chung cho Android! Bắt buộc tách bằng **Conditional Import** (`*_stub.dart` / `if (dart.library.js_interop) '*_web.dart'` / `if (dart.library.io) '*_io.dart'`).
2. **Offline-First & Không dùng CDN ngoài**:
   - Không phụ thuộc mạng khi `network_install=block` (dùng thuần Flutter Material 3 / Cupertino).
   - Không chèn Google Fonts CDN hay script ngoài vào `web/index.html`; Orchestrator tự nhúng font `Roboto` cục bộ cho Web Preview.
3. **Âm thanh native Android (`MainActivity.kt`) — Bài học bắt buộc**:
   - Nếu tổng hợp âm thanh bằng `AudioTrack` trong Kotlin: BẮT BUỘC dùng `sampleRate = 44100`, `AudioTrack.MODE_STREAM` (KHÔNG dùng `MODE_STATIC` dễ bị cắt hoặc nhỏ hơn `minBufferSize`), `bufferSize = max(byteCount, AudioTrack.getMinBufferSize(44100, CHANNEL_OUT_MONO, ENCODING_PCM_16BIT) * 2)`, `USAGE_GAME`, `amplitude` `0.75–0.85`, chèn `150ms` khoảng lặng cuối mảng PCM, gọi `play()` → `write()` → `Thread.sleep(durationMs + 220)` trước khi `stop()/release()`.
   - Trên Web (`*_web.dart`): dùng Web Audio API (`AudioContext`) an toàn sau thao tác người dùng.
4. **Kiểm thử & Phân tích tĩnh**:
   - Không để `TODO`, `UnimplementedError`, hoặc widget test chạm `context` sau `dispose()`.
   - Mọi tương tác bàn phím/cảm ứng phải hoạt động được cả trên màn hình mobile (`390×844`) lẫn Web Preview.
