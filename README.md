# Story-to-Video & Web Publishing Agent (Antigravity + OpenAI Codex)

Thư mục độc lập chứa toàn bộ Agent chuyển thể truyện mở đầu từ CSV / Google Sheets thành:
1. Hook rút gọn (650–750 từ) trên **ChatGPT Browser (`6 High`)**
2. 10 kịch bản video dọc `9:16` dài `15s` (`FRAME 0 — REFERENCE IMAGE AND EYELINE LOCK:` + `15-SECOND PERFORMANCE AND DIALOGUE:`, `25–38` từ thoại, viết trên **ChatGPT Browser `6 High`**; vẫn giữ bộ skill `20s` riêng để dùng khi cần) + 10 ảnh Frame 0 (`9:16`) trích từ phần `FRAME 0` của từng script bằng **TopAI `SV3 - GPT Image 2.6 Pro` (`65đ`/ảnh)** qua `image_gen.py --provider topai`, tự kiểm định & chống trùng lặp
3. Truyện hoàn chỉnh 6–9 chương (`2.000–2.500` từ/chương) trên **ChatGPT Browser (`Instant`)** (tách Subagent B `Turn 1–2` và Subagent C nối tiếp `Turn 3+` trên cùng `/c/<chat_id>`) — hoàn tất **Part 1** xuất ra `Documents\VIDEO AI\<N>.<DD+MM+HH+mm>-part 1\` (`DATA\` chứa toàn bộ file kỹ thuật, `imagine\Script 01..10.png`, `<N>.hook.txt`, `<N>.<TITLE>.txt`, `<N>.link.txt`, cùng `check.txt` ghi toàn bộ lỗi/cảnh báo từ các bài test kiểm tra) và cập nhật cột `Part 1` trên Google Sheet; chạy `cms_publisher.py` để tự động đăng truyện lên `htc1.danhngon.pro`, gắn tiền tố `<N>-` vào slug Chương 1 (`https://htc1.danhngon.pro/blog/<N>-chapter-1-...`) và lưu link Chapter 1 vào `<N>.link.txt`
4. 10 video `15s` qua TopAI REST API dùng **3 × `SV58` (`muse-video-7`) + 3 × `SV59` (`muse-video-8`) + 4 × `SV62` (`muse-video-9`)** (`workers=10`; lỗi model này tự động thử 2 model còn lại với prompt gốc, nếu lỗi cả 3 mới thêm text chỉnh sửa prompt `PROMPT_ADJUST_NOTE` rồi thử lại; tự động chờ 10 phút nếu bảo trì hoặc nghỉ 20 phút sau mỗi 3 lỗi liên tiếp), lưu thẳng `01.<MODEL_NAME>.mp4` … `10.<MODEL_NAME>.mp4` vào thư mục truyện, cập nhật `check.txt`, đổi tên `-part 1` thành `-part 2` và cập nhật cột `Part 2`
5. Theo dõi tiến độ 2 luồng tại `runs/story_pipeline/PROGRESS.md`, `PROGRESS.csv` và lệnh `pipeline_manager.py status`

## Cài đặt & Đồng bộ trên nhiều máy (Windows)

1. Kéo/chép thư mục `story-video-agent` về máy mới (hoặc `git pull` khi cập nhật code mới) rồi chạy:
   ```powershell
   .\setup.ps1
   ```
   *(Script tự tạo `.venv`, cài `requirements.txt` và tạo sẵn `.agents/skills/story-video-pipeline/config.local.json` từ file mẫu nếu chưa có.)*
2. Điền API key & tài khoản vào `.agents/skills/story-video-pipeline/config.local.json` (file này được `.gitignore` loại trừ nên khi `git pull` cập nhật Agent ở các máy sẽ **không bị ghi đè mất key**):
   ```json
   {
     "topai_api_key": "YOUR_TOPAI_API_KEY",
     "openai_api_key": "YOUR_OPENAI_API_KEY",
     "cms_username": "YOUR_CMS_USERNAME",
     "cms_password": "YOUR_CMS_PASSWORD"
   }
   ```
3. Toàn bộ cấu hình model (`SV3 - GPT Image 2.6 Pro`, template prompt tạo ảnh, video `SV33 720p`) nằm tập trung tại `.agents/skills/story-video-pipeline/config.json` để dễ cập nhật đồng bộ.
4. Mở thư mục `story-video-agent` trong **Antigravity** (cài thêm plugin `Google Sheets` nếu dùng Sheet riêng tư) hoặc **OpenAI Codex**, ra lệnh: *"Dùng skill story-video-pipeline chạy truyện tiếp theo."*
