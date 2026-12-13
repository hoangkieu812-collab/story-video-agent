# Story-to-Video & Web Publishing Agent (Antigravity + OpenAI Codex)

Thư mục độc lập chứa toàn bộ Agent chuyển thể truyện mở đầu từ CSV / Google Sheets thành:
1. Hook rút gọn (650–750 từ)
2. 10 kịch bản video dọc `9:16` dài `20s` + 10 ảnh Frame 0 (`9:16`, tự kiểm định & chống trùng lặp)
3. Truyện hoàn chỉnh 6–9 chương (`2.000–2.500` từ/chương)
4. 10 video `20s` qua TopAI REST API (ưu tiên `minimax-h3-3` SV20, tự fallback `< 1.500đ/vid` như `studio-video-ai` SV4 `180đ`, kiểm tra lại mỗi 1 giờ)
5. Đăng bài tự động lên `htc1.danhngon.pro` qua Playwright và lưu `story_link.txt`

## Cài đặt nhanh trên máy mới (Windows)

1. Mở PowerShell tại thư mục này và chạy:
   ```powershell
   .\setup.ps1
   ```
   *(Hoặc chạy tay: `python -m venv .venv` rồi `.venv\Scripts\python.exe -m pip install -r requirements.txt`.)*
2. Đảm bảo có file `.agents/skills/story-video-pipeline/config.local.json`:
   ```json
   {
     "topai_api_key": "YOUR_TOPAI_API_KEY"
   }
   ```
3. Mở thư mục `story-video-agent` trong **Antigravity** (cài thêm plugin `Google Sheets` nếu dùng Sheet riêng tư) hoặc **OpenAI Codex** (nếu dùng link Google Sheet công khai hoặc file CSV).
4. Ra lệnh: *"Dùng skill story-video-pipeline nạp `<link Google Sheet hoặc CSV>` và chạy truyện tiếp theo."*
