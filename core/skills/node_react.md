# Stack Skill: Node 22 · React / Vite / Express (JS/TS)

Quy chuẩn thực chiến rút ra từ vận hành thật (BẮT BUỘC tuân thủ):

1. **Khởi chạy chuẩn cổng `8000` (`0.0.0.0`)**:
   - Lệnh `npm start` hoặc server Express/Vite preview BẮT BUỘC lắng nghe `process.env.PORT || 8000` trên `0.0.0.0`.
   - Không phụ thuộc CDN ngoài cho CSS/JS/font khi chạy offline.
2. **Module rõ ràng, không lẫn CommonJS & ESM**:
   - Nhất quán `"type": "module"` hoặc CommonJS xuyên suốt `package.json` và toàn bộ file `.js`/`.mjs`.
   - Tách gọn `src/routes/`, `src/services/`, `src/components/` — mỗi file ≤ 350 dòng.
3. **Kiểm thử & Cú pháp**:
   - Đảm bảo `node --check` sạch cho mọi file JS, có script `test` chạy được offline (`node --test` hoặc `vitest run`).
   - Không để placeholder `TODO`, `throw new Error("not implemented")` hay route trả JSON rỗng cho trang UI.
