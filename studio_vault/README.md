# Studio Asset Vault (Kho Tài nguyên Âm thanh & Đồ họa)

Thả các file đồ họa (`.png`, `.jpg`, `.svg`, `.webp`), âm thanh (`.ogg`, `.mp3`, `.wav`), font (`.ttf`, `.otf`) hoặc gói `.zip` vào thư mục `00_INBOX_THA_VAO_DAY/`.

Sau đó gọi `POST /api/vault/reindex` (hoặc nhờ AI tự phân loại) để tự động lập chỉ mục `catalog.json` cho toàn bộ các dự án trong AI Orchestrator dùng chung.

> Lưu ý: File media cá nhân trong thư mục này đã được chặn trong `.gitignore` để không làm phình Git repository.
