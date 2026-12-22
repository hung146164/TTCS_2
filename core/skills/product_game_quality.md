# Studio Product, Game Design & Behavioral Psychology Playbook

> **Mục tiêu:** Biến mọi ứng dụng/game từ mức *"chạy được & pass unit test"* lên mức **sản phẩm thương mại Production (4.7★+, giữ chân D1/D7 cao, kiếm tiền sạch không gây ức chế)**.

---

## 1. Tâm lý học Hành vi & Vòng lặp Giữ chân (Behavioral Psychology)

Áp dụng đồng thời 4 khung lý thuyết chuẩn ngành cho mọi sản phẩm mobile/game:

1. **Octalysis (Yu-kai Chou — 8 Động lực cốt lõi):**
   - *Accomplishment (Tiến bộ hữu hình):* Bản đồ hành trình theo chương/cấp độ, thanh tiến độ %, huy hiệu cột mốc.
   - *Ownership (Sở hữu & Nuôi dưỡng):* Mascot/Nhân vật lớn lên hoặc tiến hóa theo chuỗi ngày (Trứng → Bé → Trưởng Thành → Huyền Thoại), bộ sưu tập/bảo tàng mở khóa dần.
   - *Loss Aversion (Sợ mất thành quả):* Chuỗi ngày **Streak** + vật phẩm **Khiên giữ Streak (Streak Freeze)** đổi bằng Sao hoặc Rewarded Ad.
   - *Unpredictability (Phần thưởng bất ngờ):* Hộp quà ngày, hệ số Combo bùng nổ, sự kiện thử thách hằng ngày.
   - *Social Influence (Khoe thành tích):* Xuất **Thẻ Thành Tích PNG** đẹp (offline, không cần server) để chia sẻ Zalo/Facebook.
2. **Hooked Model (Nir Eyal):**
   - **Action ≤ 2 chạm:** Từ lúc mở app tới khi bắt đầu chơi/dùng tính năng chính không quá **2 lần chạm**.
   - **Variable Reward trong 30 giây đầu (FTUE):** Người mới phải nhận được chiến thắng & phần thưởng đầu tiên trong vòng 30 giây.
3. **Flow Theory & Dynamic Difficulty Adjustment (DDA):**
   - Sai 2 lượt liên tiếp → tự động nới nhẹ nhịp/tốc độ hoặc bật gợi ý hỗ trợ (tránh ức chế xóa app).
   - Đúng chuỗi 5 lượt → tăng tốc nhẹ + kích hoạt trạng thái hưng phấn (*Fever Mode* + đổi nền/nhạc).
4. **Peak-End Rule (Đỉnh cảm xúc):**
   - **TUYỆT ĐỐI KHÔNG** hỏi đánh giá 5★ lúc vừa mở app hay lúc vừa thua.
   - Chỉ kích hoạt **Google Play In-App Review** ngay sau một đỉnh cảm xúc (vừa phá Kỷ Lục mới, hoàn thành mốc 3 ngày Streak, hoặc mở khóa Skin mới).

---

## 2. Chuẩn UI/UX Mobile Game (Fitts's Law, Hick's Law & Ergonomics)

- **Hick's Law (Chống quá tải lựa chọn):**
  - Mỗi màn hình chỉ có **1 mục tiêu chính duy nhất**.
  - **CẤM** nhồi bảng cài đặt (chip độ khó, tốc độ, âm thanh, debug toggle) tràn lan trên màn Home — gom vào nút Filter/Settings gọn gàng.
  - Chuẩn hóa điều hướng bằng **Bottom Navigation Bar tối đa 4 Tab** rõ vai trò (ví dụ: `Chơi` · `Luyện tập/Lab` · `Nhân vật/Kho` · `Hồ sơ`).
- **Fitts's Law & Vùng Ngón Cái (Thumb Zone):**
  - Nút hành động chính (CTA: `CHƠI NGAY`, `BẮT ĐẦU`, `TIẾP TỤC`) đặt ở **1/3 dưới màn hình**, cao tối thiểu **56–64dp** (tương đương `84–96px` trên canvas `1080×1920`), nổi bật 3D có độ lún khi nhấn (`scale 0.94`).
  - Mọi nút phụ tối thiểu `48×48dp`, khoảng cách giữa 2 nút ≥ `8dp`.
  - Cỡ chữ đọc tối thiểu ≥ `14sp` (`~19–22px` trên `1080×1920`), tương phản WCAG AA ≥ `4.5:1`.
- **Safe Area, Multi-Size & Zero-Tofu:**
  - Luôn bọc `SafeArea` + chừa khoảng đệm riêng cho Banner AdMob (tuyệt đối không để Banner hay thanh gesture Android 15 Edge-to-Edge đè nút bấm).
  - Kiểm tra trên 3 cỡ màn hình (`360×640`, `390×844`, `412×915`) và `textScaleFactor = 1.3` với **0 RenderFlex overflow**.
  - **Zero-Tofu:** Dùng dấu gạch ngang ASCII `-` hoặc khoảng trắng chuẩn trong font Việt, cấm ký tự gây ô vuông `□` / `\uFFFD`.
  - **Zero Dead CTA:** Cấm tuyệt đối gắn nút `VIP` / `Pro` / `Mua ngay` dẫn tới thông báo chết *"chưa sẵn sàng trên môi trường này"*.

---

## 3. Kỹ thuật Game Feel ("Juice") & Low-Latency Engineering

- **Vòng lặp Phản hồi 300ms (Micro-Juice):**
  - *Anticipation* → *Action* → *Hit-stop (`25–35ms`)* → *Particle/Confetti Burst* → *Pitch-Escalating SFX* (`C5 → D5 → E5 → G5` theo Combo) → *Haptic Feedback* (`lightImpact` / `mediumImpact`).
- **Chuẩn Low-Latency cho Game Giọng nói / Real-Time:**
  - **Early-Exit Partial Match:** Khớp đúng âm tiết mục tiêu từ partial stream là kích hoạt hành động ngay (`p95 ≤ 250ms`), KHÔNG chờ hết im lặng 2.5 giây.
  - **Acoustic Bullet-Time (`0.35×`):** Ngay khi VAD phát hiện người chơi bắt đầu phát âm trước vật cản, làm chậm nhẹ thời gian để tuyệt đối **không chết oan do trễ nhận diện**.
  - **Live Visual Feedback:** Luôn hiển thị **Sóng âm (Waveform)** + **Live Transcript tô màu xanh/đỏ từng âm tiết** để người chơi thấy ngay mình đọc đúng hay sai ở tiếng nào.
- **Asset-First Art & Audio Pipeline:**
  - Không dùng hình tròn/tam giác `CustomPainter` sơ sài cho nhân vật chính ở bản Production — phải có Mascot/Sprite/Illustration biểu cảm rõ ràng (*idle, jump, celebrate, oops*) + nền parallax nhiều lớp + giọng đọc mẫu / BGM / SFX đóng gói sẵn offline.

---

## 4. Monetization "Sạch" chuẩn Production (Doanh thu cao · 0 Khó chịu)

- **Honeymoon Period:** **0 quảng cáo Interstitial** trong 3 ván đầu tiên của người chơi mới.
- **Rewarded Ads là nguồn thu chính (70%+ doanh thu):** Người chơi tự nguyện xem để *Hồi sinh*, *Nhân đôi phần thưởng x2*, *Mở khóa Skin*, *Lấy Khiên giữ Streak*.
- **Banner Adaptive:** Đặt gọn ở Lobby / Summary có khoảng đệm riêng; tránh đặt chen ngang giữa khu vực thao tác nhạy cảm trong lúc chơi căng thẳng.
- **Interstitial Frequency Cap:** Tối đa 1 lần sau mỗi `3` ván hoàn thành VÀ cách nhau tối thiểu `180` giây; chỉ hiện sau màn tổng kết ván.
- **Kỹ thuật Production bắt buộc:**
  - Thay hoàn toàn Google Test Ad ID (`ca-app-pub-3940256099942544~3347511713`) bằng **AdMob Production App ID & Unit ID thật**.
  - Bật **UMP Consent (GDPR)**, xuất bản `app-ads.txt` trên domain developer, bật **R8/DEX optimization (`isMinifyEnabled = true`)** và **Android 15 Edge-to-Edge**.

---

## 5. Observability, Benchmark & ASO

- **Benchmark định lượng:** Tính năng lõi (nhận diện giọng nói, FPS vật lý, thời gian khởi động) phải có benchmark tự động trước khi phát hành (`60fps`, speech `p95 ≤ 250ms`, `N/L accuracy ≥ 90%`).
- **Telemetry & Crash Reporting:** Ghi nhận crash native/Dart và 6 sự kiện phễu cốt lõi (`app_open`, `permission_result`, `first_play_start`, `first_play_complete`, `rewarded_ad_completed`, `streak_milestone`), khai báo minh bạch 100% trong Data Safety.
- **Song ngữ & ASO:** Hỗ trợ tối thiểu **Tiếng Việt + English** cho UI/Store Listing, ảnh chụp Store đồng bộ bản mới nhất.

---

## 6. Design-First (Figma MCP) & Ma trận Chọn Model theo Vai trò

- **Design-First:** Mọi dự án mới / nâng cấp lớn phải dựng **Design Tokens + màn hình khung trên Figma (qua Figma MCP)** để Product Director duyệt trực quan trước khi Coding Squad thi công.
- **Ma trận Chọn Model tối ưu theo thế mạnh:**
  - **PM & BA (Product Psychology, Spec-Kit, ASO):** Model suy luận chiến lược & viết sắc nét (`GPT-5.x / GPT-6.x` hoặc `Claude Opus/Sonnet`).
  - **Architect & Cross-AI Reviewer:** Model tư duy hệ thống & bắt lỗi logic sâu khác họ với Coding (`GPT-5.x/6.x` review chéo `Gemini/Claude`).
  - **UI/UX Designer (Figma MCP) & Frontend Polish:** Model mạnh về bố cục thẩm mỹ, design system & CSS/Flutter UI (`Claude Sonnet/Opus` hoặc `Gemini Pro/High`).
  - **Art & Visual Assets (Icon, Mascot, Parallax, Sprites):** Model chuyên sinh ảnh chất lượng cao (`GPT-Image / Imagen / Nano Banana` chuyên biệt, KHÔNG bắt LLM text tự vẽ Canvas hình tròn).
  - **Coding Squad (`dev_1/2/3`, `lead`):** Model context dài, tốc độ nhanh, bám chặt contract (`Gemini High/Pro` hoặc `Claude Sonnet`, leo thang `lead` lên model đầu bảng).
  - **QA, Benchmark & Deploy:** Model phản biện kỹ lưỡng, đọc log & kiểm thử hình ảnh đa phương thức (`Gemini High` có vision mạnh để chấm screenshot QA).

---

## 7. 12 Luật Thép Thực Chiến (Ratchet OS — Rút từ Production Thực Tế)

> **Nguyên tắc Bánh Cóc (*Ratchet Rule*):** Mọi lỗi thực tế trên máy thật hay cảnh báo Google Play chỉ được phép xảy ra **1 LẦN duy nhất** — sau đó bị khóa vĩnh viễn bằng 0-token Gate + Playbook này.

1. **Parallax 4 tầng mượt 60fps (Cấm `% 2π`):** Tách biến `worldDistance` tăng đơn điệu (không bao giờ reset!) với lặp liền mạch (*seamless modulo tiling*) cho Mây (`0.08x`) → Đồi xa/Núi lửa (`0.18x`) → Dương xỉ (`0.42x`) → Mặt đường (`1.0x` khớp vận tốc vật cản); cô lập `RepaintBoundary` riêng cho Canvas để không rebuild cả `Scaffold` 60fps.
2. **Android `SoundPool` (`<15ms`) cho mọi nút bấm & SFX:** Cấm tạo mới `AudioTrack` trên từng cú bấm; nạp sẵn file `.ogg`/`.wav` ngắn vào `SoundPool` (`maxStreams=8`) và gắn đủ tiếng click cho mọi nút + chuyển tab.
3. **Chuẩn hóa độ to âm thanh (*Loudness Mastering*):** Mọi âm thanh nạp vào app bắt buộc cân bằng đồng đều theo 4 tầng: BGM `-18 LUFS`, UI Click `-15.5 dB`, Gameplay SFX `-13.5 dB`, Giọng đọc Nam–Nữ ngang nhau `-12.5 dB` (có bù +2.5 dB @ 2.4 kHz cho giọng Nam trầm trên loa điện thoại).
4. **BGM lặp vô tận chống lỗi máy hãng:** Đặt `player.isLooping = true` KÈM `setOnCompletionListener { seekTo(0); start() }` (tránh lỗi dừng sau 1 vòng trên Samsung Android 13) + tự phát tiếp trong `MainActivity.onResume()` sau khi đóng quảng cáo.
5. **Chống Crash Native C++ (`SIGABRT`) trước mọi lệnh gọi ONNX/Sherpa:** Không tin `try/catch` của Dart trước C++ abort; bắt buộc có `prepareSafeModelInput()` lọc `NaN/Inf`, chặn đầu vào `<3200` mẫu (`<200ms`), zero-pad `<8000` mẫu lên `8000` (`0.50s`), giới hạn tối đa `8s`.
6. **Cloud Cache 2 tầng + Giải nén Stream nhẹ RAM (`<30 MB`):** Giữ asset nhỏ (`<10 MB`) trong app để phản hồi tức thì; đẩy model nặng (`>15 MB`) lên Cloud CDN công khai và **bắt buộc giải nén Stream (`InputFileStream` + `OutputFileStream`)** vào `ApplicationSupportDirectory` (cấm `decodeBytes()` gây văng OOM ~230 MB RAM!).
7. **Màn Loading Intro 2 lớp chặn & Câu giới thiệu xoay 5s:** Chặn tại `CloudBootLoadingScreen` cho đến khi **CẢ tải Cloud LẪN `await recognizer.warmUp()` vào RAM đều xong 100%** (kèm lớp chặn phụ nếu bấm Chơi khi AI chưa sẵn sàng); xoay vòng câu giới thiệu thân thiện mỗi 5s, cấm hiện chữ kỹ thuật *"Đang giải nén..."*.
8. **Chấm điểm ngữ âm mở rộng được (`Focus Profile`):** Chấm chặt 100% âm đích (`N/L`), đồng nhất các cặp đồng âm ASR (`ch↔tr`, `s↔x`, `r↔d↔gi`) ở từ đệm bằng enum mở rộng được (`PronunciationFocus`).
9. **Tâm lý UX 30 giây đầu & Không chồng hộp thoại:** Tab 0 Trang chủ có nút **"▶ CHƠI NGAY"** to nổi bật + Tab Chơi ở chính giữa; nút hành động chính (Cấp quyền Micro) luôn tô xanh đặt **Ở TRÊN** nút phụ; luôn đóng dialog cha TRƯỚC khi mở popup Pháo hoa; luôn có **2 thanh Slider BGM & SFX** trong Cài đặt.
10. **Giữ đúng độ thử thách & Cảnh báo trực quan:** Không highlight gợi ý sẵn đáp án lúc đang chơi; tăng viền/tương phản cho nhân vật & chướng ngại vật; báo trước chướng ngại vật ~0.8s bằng dấu **`!` đỏ nhấp nháy** theo đúng tầng trên/dưới.
11. **AdMob sạch chuẩn Production:** Dùng Banner cỡ mảnh (`getCurrentOrientationAnchoredAdaptiveBannerAdSize`, `~50–60dp` — cấm `getLargeAnchoredAdaptiveBannerAdSize` 100dp); timeout `showRewarded >= 180s`; khai báo đầy đủ Ads + Advertising ID + `app-ads.txt`.
12. **Play Store sạch 0 cảnh báo & CI siêu tốc:** Chuẩn hóa tên app (bỏ `v2/v3/test`), nạp icon 5 cỡ `mipmap-*`, bật R8 (`isMinifyEnabled = true` + `proguard-rules.pro`) + Android 15 `enableEdgeToEdge()`, và cache CI hẹp đúng đường dẫn (`/ndk/28.*`, `/cmake/3.22.1`, `~/.pub-cache`).
