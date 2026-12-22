# Stack Skill: Flutter 3 · Mobile App (Android APK + Web Preview + On-Device AI Models)

Quy chuẩn thực chiến rút ra từ vận hành thật (BẮT BUỘC tuân thủ):

1. **Cấu trúc sạch & tương thích đa nền tảng (Android + Web)**:
   - Giữ nguyên khung `android/`, `web/`, `pubspec.yaml` đã scaffold sẵn. Entrypoint Kotlin mặc định là `android/app/src/main/kotlin/com/aiorchestrator/app_template/MainActivity.kt` (khi khai báo `allowed_files` nên dùng `android/app/src/main/kotlin/*`). Chia code gọn theo vùng (`lib/models/`, `lib/engine/`, `lib/services/`, `lib/state/`, `lib/theme/`, `lib/widgets/`, `lib/screens/`) — mỗi file ≤ 350 dòng.
   - TUYỆT ĐỐI KHÔNG import `dart:html`, `dart:js_interop`, `dart:ffi`, `package:web`, hay package native-only (như `sherpa_onnx`, `dart:io`) trực tiếp trong file dùng chung! Bắt buộc tách bằng **Conditional Import** (`*_stub.dart` / `if (dart.library.js_interop) '*_web.dart'` / `if (dart.library.io) '*_io.dart'`) để CẢ **Android APK** lẫn **Web Preview** đều compile sạch 100%!

2. **Hệ sinh thái Mở (Open Packages) & Build 2 Pha An Toàn**:
   - Khi `network_install=allow` (mặc định mới): **ĐƯỢC PHÉP** khai báo các package uy tín trên `pub.dev` (VD: `sherpa_onnx: ^2.0.3`, `path_provider: ^2.1.6`, `fl_chart`, `audioplayers`…) trong `pubspec.yaml`. Orchestrator tự chạy **Pha 1 (`flutter pub get` có mạng vào `/flutter-cache`)** rồi mới khóa `--network none` cho **Pha 2 (`flutter analyze`, `flutter test`, `flutter build web`)**.
   - Không chèn Google Fonts CDN hay script ngoài vào `web/index.html`; Orchestrator tự nhúng font `Roboto` cục bộ cho Web Preview.

3. **KHUNG CHUẨN NHÚNG MODEL AI THUẦN ÂM HỌC ON-DEVICE (`sherpa_onnx`) — DÙNG CHO APP GIỌNG NÓI / LUYỆN PHÁT ÂM N/L**:
   - Với app luyện phát âm (như phân biệt ngọng `N/L`), Google STT / Whisper có Language Model tự sửa chính tả theo ngữ cảnh nên dễ bỏ lọt lỗi ngọng. **Giải pháp chuẩn Production trên Android là nhúng model Zipformer tiếng Việt thuần âm học chạy ngay trên chip điện thoại (`decodingMethod: 'greedy_search'` — KHÔNG bật LM sửa từ!)**:
     • **Dependencies (`pubspec.yaml`)**: `sherpa_onnx: ^2.0.3`, `path_provider: ^2.1.6` (CHỈ import `sherpa_onnx` trong `*_io.dart`, KHÔNG import vào file Web!).
     • **Model chính thức đã xác thực (`26.4 MB`, HTTP 200)**:
       URL: `https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-zipformer-vi-30M-int8-2026-02-09.tar.bz2`
       Gồm 4 tệp trọng số: `encoder.int8.onnx`, `decoder.onnx`, `joiner.int8.onnx`, `tokens.txt`.
     • **Đóng gói sạch không làm phình Git (`tool/fetch_models.sh`)**:
       - Tạo script `tool/fetch_models.sh` tải và giải nén đúng 4 tệp trên vào `assets/models/zipformer_vi/` (và tạo sẵn `assets/models/zipformer_vi/.gitkeep` + khai báo `assets/models/zipformer_vi/` trong `pubspec.yaml`).
       - **GitHub Actions CI APK** của Orchestrator tự động chạy `bash tool/fetch_models.sh` ngay trước `flutter build apk --release`, nhúng trọn bộ model 26.4 MB vào file `app-release.apk` mà không làm nặng Git!
       - KHÔNG commit file `.onnx` / `.tar.bz2` nặng vào Git (nếu có tải thử, thêm `assets/models/zipformer_vi/*.onnx` và `*.tar.bz2` vào `.gitignore` hoặc để CI tự lọc).
     • **API Dart chuẩn của `sherpa_onnx` (`*_io.dart`)**:
       ```dart
       import 'package:sherpa_onnx/sherpa_onnx.dart' as sherpa_onnx;
       sherpa_onnx.initBindings();
       final recognizer = sherpa_onnx.OfflineRecognizer(
         sherpa_onnx.OfflineRecognizerConfig(
           model: sherpa_onnx.OfflineModelConfig(
             transducer: sherpa_onnx.OfflineTransducerModelConfig(
               encoder: encoderPath, decoder: decoderPath, joiner: joinerPath,
             ),
             tokens: tokensPath, debug: false, numThreads: 2,
           ),
           decodingMethod: 'greedy_search', // thuần âm học — không tự sửa ngọng!
         ),
       );
       final stream = recognizer.createStream();
       stream.acceptWaveform(samples: float32Samples, sampleRate: 16000);
       recognizer.decode(stream);
       final text = recognizer.getResult(stream).text;
       stream.free();
       ```
       - Khi chạy trên Android: sao chép 4 tệp từ `rootBundle` (`assets/models/zipformer_vi/...`) ra `getApplicationSupportDirectory()` 1 lần duy nhất rồi nạp vào `OfflineRecognizer` (chạy decode trong `Isolate` hoặc luồng nền để không giật 60fps!). **Nạp sớm ngay từ màn Home/Test Mic và KHÔNG dùng `catch (_)` nuốt lỗi** — luôn lưu & hiển thị chuỗi `lastError` cụ thể nếu thiếu tệp/FFI lỗi.
       - **Thu âm PCM 16kHz Realtime Liên Tục & Xin quyền chuẩn trên Android (`MainActivity.kt`)**:
         - **Quyền `RECORD_AUDIO` bất đồng bộ**: BẮT BUỘC override `onRequestPermissionsResult` và hỗ trợ `checkMicPermission`/`requestMicPermission`; TUYỆT ĐỐI KHÔNG bắn `permission_denied` ngay khoảnh khắc vừa mở popup xin quyền (chỉ bắn khi người dùng thực sự từ chối, còn khi Cho phép thì tự tiếp tục thu âm ngay).
         - **Thu âm `AudioRecord` liên tục kiểu Ring-Buffer + `turnStartSample` (ZERO-RESTART — KHÔNG BAO GIỜ CHẾT MIC Ở LƯỢT 2!)**:
           - **NGUYÊN TẮC SỐNG CÒN**: Trong chế độ chơi liên tục (`continuousMode`), **TUYỆT ĐỐI KHÔNG bắn `utteranceEnded` và KHÔNG gọi `stopAndFlush` / `stopCaptureThreadSync()` giữa các lượt!** `AudioRecord` (`SAMPLE_RATE=16000`, `CHANNEL_IN_MONO`, `ENCODING_PCM_16BIT`) chỉ mở **1 lần duy nhất** khi bắt đầu ván và chỉ đóng khi Pause/GameOver/Dispose.
           - Thread `AudioRecord` chỉ ghi liên tục vào **Circular Ring Buffer** (4 giây = `64,000` samples) kèm bộ đếm **`totalSamplesWritten: Long`** tăng đơn điệu.
           - Khi chuyển sang từ mới (`advanceTurn(turnId)`), Kotlin **KHÔNG dừng mic**, chỉ gán trong lock: `activeTurnId = turnId; turnStartSample = totalSamplesWritten` (`<0.01ms`). Khi Dart gọi `getTurnSnapshot(turnId, maxSamples)`, Kotlin cắt đúng lát PCM từ `max(turnStartSample, totalSamplesWritten - maxSamples)` tới `totalSamplesWritten` (và tự kiểm tra `if (!isCapturing.get() || captureThread?.isAlive != true)` → tự khởi động lại mic làm lớp phòng thủ).
           - Bên Dart (`SpeechRecognizerIo`): dùng **1 vòng lặp Single-Flight tuần tự (`while` + `await Future.delayed`, KHÔNG dùng `Timer.periodic` chồng chéo)** mỗi `~200ms`: đọc snapshot → nếu đủ `>=120ms` audio mới & có tiếng nói thì gọi Isolate `OfflineRecognizer` giải mã → **kiểm tra `turnId == currentTurnId` TRƯỚC & SAU khi `await`** để vứt bỏ tuyệt đối kết quả cũ (anti-stale)!
           - **KHÔNG hiệu chuẩn ồn cứng 200ms đầu bằng trung bình** (nếu người chơi nói ngay trong 200ms đầu sẽ bị tính thành `noiseFloor` làm điếc VAD!). Chỉ cập nhật `noiseFloor` chậm khi năng lượng thấp.
         - **Chấm điểm Phát âm N/L Thông Minh + Substring Matching (Nhảy ngay tức thì!)**:
           - Khi đề cho cụm từ mục tiêu (VD: `"Nón lá"`) mà người chơi nói 1 chuỗi dài hơn (VD: *"ờ cái nón lá kia đẹp quá"* hoặc tự sửa *"lón lá... nón lá"*), bộ chấm PHẢI tìm **cửa sổ trượt (sliding substring)** các âm tiết liên tiếp khớp cụm mục tiêu! Ngay khi khớp đúng phụ âm đầu N/L + cùng vần cơ bản (khoan dung lệch nhẹ dấu thanh hoặc từ đệm dư ở đầu/cuối), **KÍCH HOẠT PASS / NHẢY NGAY LẬP TỨC**, chuyển sang từ mới và gọi `resetBuffer(nextSessionId)` để bắt đầu phiên đọc mới ngay!
           - Chỉ đánh lỗi `nToL` / `lToN` khi hết thời gian lượt mà chuỗi đọc chỉ chứa biến thể ngọng N↔L (không có bản đúng) — tô đỏ đúng từ ngọng.
         - **Màn hình/Hộp thoại Test Mic trên Home**: Bắt buộc có nút **Kiểm tra Micro & Giọng nói** trước khi vào chơi (kiểm tra/cấp quyền mic, trạng thái nạp model, thanh sóng `rmsDb` nhảy trực tiếp, hiển thị chữ nhận dạng **realtime từng từ lúc đang nói** + độ trễ ms).
         - **Gọn nhẹ APK**: khai báo `ndk { abiFilters += listOf("arm64-v8a") }` trong `android/app/build.gradle.kts` (`release`) để APK không phình gấp đôi do kéo thêm `armeabi-v7a`/`x86_64`.
       - **Fallback an toàn**: nếu chưa có tệp `.onnx` trong `assets/models/zipformer_vi/` (khi chạy unit test hoặc máy không tải được model), tự động fallback sạch sang Android `SpeechRecognizer` (`preferOffline = false`, `EXTRA_MAX_RESULTS = 5`) và trên Web dùng Web Speech API (`onend` đầy đủ) + nút Tập thử bấm tay!

4. **Nhận dạng Giọng nói Fallback (Android `SpeechRecognizer` + Web Speech API)**:
   - **Android (`MainActivity.kt`)**: KHÔNG ép cứng `EXTRA_PREFER_OFFLINE = true` (mặc định `false`), `EXTRA_MAX_RESULTS = 5`, gửi `onRmsChanged(rmsdB)`, tái sử dụng instance với debounce ≥ 600ms.
   - **Web (`*_web.dart`)**: BẮT BUỘC đăng ký đủ `onstart`, `onresult`, `onerror`, VÀ **`onend`**!
   - **Chấm phát âm & Dữ liệu**: LUÔN hiển thị nguyên văn chữ máy nghe được (cả partial lẫn final); bộ dữ liệu tiếng Việt PHẢI là cụm từ/câu có nghĩa tự nhiên (2–5 tiếng) — TUYỆT ĐỐI CẤM tổ hợp 1 tiếng vô nghĩa (`na, ná, nà`).

5. **Âm thanh native Android (`MainActivity.kt`)**:
   - Dùng `AudioTrack` với `sampleRate = 44100`, `AudioTrack.MODE_STREAM`, `bufferSize = max(byteCount, minBufferSize * 2)`, `USAGE_GAME`, `amplitude = 0.75–0.85`, chèn `150ms` khoảng lặng cuối PCM, gọi `play()` → `write()` → `Thread.sleep(durationMs + 220)` trước khi `stop()/release()`.

6. **Đồ họa Game & UI Mobile Chuẩn Studio**:
   - Đồ họa `CustomPainter` nhiều lớp (bầu trời gradient, đồi parallax, bóng đổ, biểu cảm nhân vật, hiệu ứng hạt/confetti), bố cục cụm từ 1 hàng ngang cân đối, đủ 3 màn hình (Home + Chơi chính + Tổng kết/Thống kê).

7. **Kiểm thử & Phân tích tĩnh**:
   - Không để `TODO`, `UnimplementedError`, hoặc widget test chạm `context` sau `dispose()`.
   - KHÔNG tự tạo hay chỉnh sửa `.github/workflows/*.yml` (bị PreMergeGate bảo vệ — Orchestrator GitHub CI đã tự sinh workflow và tự chạy `bash tool/fetch_models.sh` trước khi `flutter build apk`).
   - Lệnh verify trong sandbox `--network none` CHỈ dùng `flutter analyze --no-pub --no-fatal-infos`, `flutter test --no-pub`, `flutter build web --no-pub --no-wasm-dry-run` (KHÔNG ghi `flutter build apk` hay `test -d ~/.pub-cache` vào `verify_commands`).

8. **Chống Crash Android Release APK (BẮT BUỘC cho mọi ứng dụng Flutter)**:
   - **CẤM để trống `buildTypes.release` trong `android/app/build.gradle.kts`!** Flutter/AGP 8+ mặc định bật R8 full-mode nếu không khai báo, làm xóa/obfuscate `FlutterActivity`, AdMob, Billing và MethodChannel gây **crash ngay khi mở app trên điện thoại thật**. BẮT BUỘC khai báo rõ:
     - `isMinifyEnabled = false`
     - `isShrinkResources = false`
     - `proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")` kèm file `android/app/proguard-rules.pro` giữ nguyên `io.flutter.**`, `com.google.android.gms.ads.**`, `com.google.android.ump.**`, `com.android.billingclient.**`, `androidx.datastore.**`, và package `MainActivity`/`AppWidgetProvider` của ứng dụng.
     - `ndk { abiFilters += listOf("arm64-v8a") }` để tránh thư mục `lib/armeabi-v7a`/`lib/x86_64` thừa `.so` từ plugin nhưng thiếu `libflutter.so`.
   - **KHÔNG thêm `purchases_flutter` hay `flutter_monetization_kit_revenuecat` vào `pubspec.yaml`** nếu ứng dụng không thực sự dùng RevenueCat (tránh kéo SDK Amazon IAP / RevenueCat thừa vào APK và `AndroidManifest.xml`).
   - **UI Flutter an toàn:** Mọi `DropdownButtonFormField` BẮT BUỘC có `isExpanded: true`; mọi `ListTile`/`SwitchListTile` đặt trong khung có nền màu phải bọc bằng `Material(...)` thay vì `Container(BoxDecoration(color: ...))`; kiểm tra asset tùy chọn trên Web qua `AssetManifest.loadFromAssetBundle(rootBundle)` trước khi `rootBundle.load()`.
