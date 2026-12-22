# Quy trình Đẩy App lên Google Play Console (Nhanh · Gọn · Chuẩn Tự Động)

> Tài liệu rút gọn từng bước để đẩy **Ghép Mâm Cỗ Tết 2027** và **Khủng Long Luyện N/L** (cùng mọi app Flutter sau này từ `ai-orchestrator`) lên Google Play bằng bộ tool tự động `tools/play_release.py`.

---

## Tổng quan 5 Nấc Tự Động

| Nấc | Việc làm | Cách chạy | Tần suất |
| :--- | :--- | :--- | :--- |
| **1. Preflight** | Soi tự động `applicationId`, `minSdk`, `icon`, `AdMob`, `proguard` | `python3 tools/play_release.py preflight --project <ID>` | Mỗi app |
| **2. Keystore** | Tạo khóa ký Release (`.jks`) + 4 biến dán GitHub Secrets | `python3 tools/play_release.py keystore --password "..."` | **1 lần duy nhất** (dùng chung cho nhiều app được) |
| **3. Store Pack** | Tự xuất Icon `512×512`, Banner `1024×500`, ảnh chụp, copy ASO, `privacy_policy.html` | `python3 tools/play_release.py store-pack ...` | **Đã chạy xong sẵn cho cả 2 app!** |
| **4. Build `.aab`** | GitHub Actions tự ký Release Keystore & xuất file `.aab` chuẩn CH Play | `python3 tools/play_release.py build-aab ...` | Mỗi phiên bản |
| **5. Đẩy CH Play** | Lần đầu kéo thả `.aab` trên web Play Console (luật Google); từ bản v2 trở đi đẩy tự động qua API | `python3 tools/play_release.py upload ...` | Tự động từ v2 |

---

## Bước chuẩn bị 1 lần duy nhất (5 phút — làm 1 lần dùng mãi mãi)

### 1. Tạo Upload Keystore & dán lên GitHub Secrets
Chạy 1 lệnh tại thư mục dự án `ai-orchestrator`:
```bash
python3 tools/play_release.py keystore --out-dir ~/Private --password "MatKhauAnToanCuaBan123"
```
- Mở tệp `~/Private/github_secrets.txt`, dán đúng **4 bí mật** vào GitHub repo `<github-user>/ai-mobile-builds` → **Settings → Secrets and variables → Actions → New repository secret**:
  - `PLAY_KEY_ALIAS`
  - `PLAY_KEYSTORE_PASS`
  - `PLAY_KEY_PASS`
  - `PLAY_KEYSTORE_BASE64`
- **Lưu ý**: Sao lưu tệp `~/Private/play-upload-keystore.jks` + mật khẩu ra Google Drive/USB riêng. (Thư mục `play_keys/` đã được `.gitignore` chặn tuyệt đối không đẩy lên Git.)

### 2. Bật URL Chính sách bảo mật (Privacy Policy) miễn phí
- Copy `privacy_policy.html` từ `play_exports/<tên-app>/privacy_policy.html` vào 1 repo GitHub công khai bật **GitHub Pages** → có ngay link dạng `https://<github-user>.github.io/privacy/app.html` để dán vào Play Console.

### 3. Thiết lập Google Play Developer API v3 (2 phút — làm 1 lần, đẩy tự động cả ảnh + mô tả + `.aab` mãi mãi!)
1. Mở https://console.cloud.google.com/apis/library/androidpublisher.googleapis.com → chọn/tạo 1 project (vd: `studio-play-release`) → bấm **Enable** (*Google Play Android Developer API*).
2. Vào **IAM & Admin → Service Accounts → Create Service Account** (đặt tên `play-publisher`, không cần role Cloud) → mở Service Account vừa tạo → tab **Keys → Add Key → Create new key → JSON** → lưu file tải về vào:
   `~/Private/service-account.json`
3. Copy **email của Service Account** (dạng `play-publisher@xxx.iam.gserviceaccount.com`) → vào **Play Console → Người dùng và quyền (`Users and permissions`) → Mời người dùng mới** → dán email → tab **Quyền của tài khoản** → tick:
   - *Xem thông tin ứng dụng và tải báo cáo hàng loạt*
   - *Quản lý bản phát hành thử nghiệm (Manage testing track releases)*
   - *Quản lý bản phát hành chính thức (Manage production releases)*
   - *Quản lý sự hiện diện trên Cửa hàng (Manage store presence — để tự đẩy Icon, Banner, Screenshots, Mô tả!)*
   → bấm **Mời người dùng**.

### 4. Đẩy 1 lệnh TRỌN BỘ thư mục Template chuẩn (`publish-pack`)
Chỉ cần chuẩn bị đúng cấu trúc thư mục template (tool `store-pack` + `build-aab` đã sinh sẵn y hệt):
```text
play_exports/<ten-app>/
├── play_spec.json                 # package, tiêu đề, mô tả ngắn/dài VI & EN, release notes
├── icon_512.png                   # 512×512 PNG
├── feature_graphic_1024x500.png   # 1024×500 PNG
├── screenshots/                   # 01_*.png .. 08_*.png (1080×1920)
└── <ten-app>-v<N>-release.aab     # File .aab đã ký Upload Keystore
```
Chạy **1 lệnh duy nhất** — tự đẩy sạch **Mô tả VI/EN + Icon 512 + Feature Graphic 1024×500 + toàn bộ Screenshots + `.aab` + Release Notes** qua Google Play Developer API v3 (KHÔNG mở trình duyệt!):
```bash
python3 tools/play_release.py publish-pack \
  --sa-json ~/Private/service-account.json \
  --pack-dir ./play_exports/ghep-mam-co-tet-2027 \
  --track alpha --status draft
```
*(Ghi chú: với app hoàn toàn mới ở trạng thái Draft, dùng `--status draft` hoặc nếu Google báo `404 Package not found` ở lần đầu tiên, chỉ cần thả file `.aab` đầu tiên 1 lần rồi chạy `publish-pack --skip-aab` để đẩy toàn bộ ảnh & mô tả tự động!)*

---

## Quy trình đẩy từng App (áp dụng ngay cho 2 app của bạn)

### App 1: Ghép Mâm Cỗ Tết 2027 (`53c085044b00494eaeb792a537156ec3`)
- **Hồ sơ Store Pack đã xuất sẵn**: `play_exports/ghep-mam-co-tet-2027/`
  - `icon_512.png`, `feature_graphic_1024x500.png`, `screenshots/`, `listing_vi.md`, `listing_en.md`, `privacy_policy.html`, `play_console_checklist.md`
- **Build `.aab` ký số chuẩn CH Play** (sau khi dán 4 GitHub Secrets):
  ```bash
  python3 tools/play_release.py build-aab \
    --project 53c085044b00494eaeb792a537156ec3 \
    --app-id com.hungstudio.ghepmamcotet2027 \
    --label "Ghép Mâm Cỗ Tết 2027" \
    --version-name 1.0.0 --version-code 1
  ```
  *(Khi đã tạo AdMob App ID thật trên AdMob, thêm cờ `--admob-app-id ca-app-pub-XXXX~YYYY` và nạp 3 Unit ID vào GitHub Secrets `ADMOB_ANDROID_BANNER_ID`, `ADMOB_ANDROID_INTERSTITIAL_ID`, `ADMOB_ANDROID_REWARDED_ID`.)*

### App 2: Khủng Long Luyện N/L (`3c41226e35974e3bb857fc13442d88cc`)
- **Hồ sơ Store Pack đã xuất sẵn**: `play_exports/khung-long-luyen-nl/`
- **Build `.aab` ký số + tự nạp icon Khủng Long 5 cỡ mipmap**:
  ```bash
  python3 tools/play_release.py build-aab \
    --project 3c41226e35974e3bb857fc13442d88cc \
    --app-id com.hungstudio.khunglongluyennl \
    --label "Khủng Long Luyện N/L" \
    --icon play_exports/khung-long-luyen-nl/icon_512.png \
    --version-name 1.0.0 --version-code 1
  ```

---

## Thao tác trên Google Play Console (5 phút/app)

1. Mở https://play.google.com/console → **Create app** (điền tên app, Tiếng Việt mặc định, Free).
2. Vào **Dashboard** hoàn tất danh sách bắt buộc (toàn bộ nội dung đã soạn sẵn trong `play_console_checklist.md` & `listing_vi.md` — chỉ copy/paste & kéo thả ảnh):
   - **Privacy Policy**: dán URL GitHub Pages.
   - **App access**: Toàn bộ tính năng dùng ngay, không cần đăng nhập.
   - **Ads**: Chọn **Yes, my app contains ads**.
   - **Content rating (IARC)**: Trả lời "Không" các mục bạo lực/cờ bạc → tự ra nhãn **3+**.
   - **Target audience**: Chọn **13+ / 16+ / 18+** (trừ khi bạn cấu hình riêng AdMob Families cho trẻ dưới 13 tuổi).
   - **Data safety**: Khai báo đúng mẫu trong `play_console_checklist.md` (riêng *Khủng Long Luyện N/L* ghi rõ Micro xử lý 100% offline trên thiết bị).
   - **Main store listing**: Kéo `icon_512.png`, `feature_graphic_1024x500.png`, thư mục `screenshots/` và dán text từ `listing_vi.md`.
3. **Upload bản `.aab` lần đầu**:
   - Nếu tài khoản Cá nhân lập **từ 13/11/2023 trở đi**: vào **Test and release → Closed testing → Create new release** → kéo thả file `.aab` từ `play_exports/<app>/` → gửi Google duyệt.
   - Nếu tài khoản **Doanh nghiệp (Organization)** hoặc lập **trước 13/11/2023**: đẩy thẳng vào **Production**!
4. **Cập nhật tự động từ bản v2 trở đi (1 lệnh)**:
   ```bash
   python3 tools/play_release.py upload \
     --sa-json ~/Private/service-account.json \
     --package com.hungstudio.ghepmamcotet2027 \
     --aab ./play_exports/ghep-mam-co-tet-2027/ghep-mam-co-tet-2027-v2-release.aab \
     --track alpha --status completed
   ```

---

## Mẹo vượt ải 12 Tester × 14 ngày gọn & an toàn nhất
- **Tạo 1 Google Group duy nhất** (vd: `hungstudio-testers@googlegroups.com`) và gom sẵn **15–20 người thật** (bạn bè + nhóm test chéo dev thật — dư 3–8 người phòng ai đó rời nhóm giữa chừng).
- **Dùng chung đúng 1 Google Group đó** cho cả *Ghép Mâm Cỗ Tết 2027* lẫn *Khủng Long Luyện N/L* → gửi mẫu tin nhắn trong `play_console_checklist.md` để mọi người bấm opt-in **chạy song song 14 ngày cùng lúc**!
- Đồng hồ 14 ngày bắt đầu chạy **khi bản Closed Testing được duyệt "Available to testers" VÀ có đủ ≥ 12 người đã bấm Opt-in** (không phải lúc mới upload `.aab`).
- **Tuyệt đối không** dùng tool clone/fake 12 tài khoản trên cùng máy/IP để tránh Google khóa vĩnh viễn tài khoản Play Developer.
