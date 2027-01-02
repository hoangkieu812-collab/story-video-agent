# Bảng Tra Cứu Câu Lệnh Nhanh (`story-video-agent`)

> Mở nhanh bằng cách nhắn Agent: **`"mở bảng lệnh"`**.  
> Mọi lệnh terminal bên dưới chạy từ thư mục `G:\AntiGravity\story-video-agent` và **luôn dùng `.\.venv\Scripts\python.exe`** (không dùng `python` hệ thống).

---

## 1. Câu lệnh chat nhanh với Agent (không cần nhớ tên file)

| Lệnh / Câu bạn gõ | Khi nào dùng | Hệ thống làm gì |
| :--- | :--- | :--- |
| **`/meditate`** *(hoặc `"chạy meditate kiểm tra mâu thuẫn"`)* | Sau 1–2 tuần sửa nhiều rule, hoặc trước đợt nâng cấp lớn | Quét chéo 4 sổ cái, 2 JSON luật, `config.json`, `SKILL.md` và prompt để tìm quy tắc mâu thuẫn, lỗi thời (`SV58`, target cũ...), trùng lặp, hoặc phình token rồi đề xuất cắt tỉa. |
| **`/ruminate`** *(hoặc `"chạy ruminate đào log batch vừa rồi"`)* | Sau mỗi batch lớn (ví dụ 195 truyện) hoặc khi thấy `quarantine.json` tăng | Đào dữ liệu gọn (`batch_latest.json`, `quarantine.json`, `post_flight_latest.md`, `logic_audit.json`, `check.txt`) để phát hiện mẫu lỗi lặp lại âm thầm mà mắt thường bỏ sót. |
| **`/learn`** | Vừa sửa xong 1 lỗi hoặc chốt 1 kinh nghiệm mới muốn Agent nhớ | Chốt bài học theo chuẩn **Auto-Close Bug Protocol** vào đúng nơi lưu trữ. |
| **`"mở bảng lệnh"`** | Quên cú pháp lệnh hoặc đường dẫn | Mở lại chính file `COMMANDS_CHEATSHEET.md` này cho bạn. |
| **`"mở sơ đồ kiến trúc"`** | Muốn xem tổng thể luồng hoặc gửi cho người khác kiểm tra | Mở `docs/architecture/PIPELINE_ARCHITECTURE_ATLAS.html` (và 4 ảnh PNG `3040px`). |
| **`"audit novel cho truyện <ID/thư mục>"`** | Muốn kiểm tra chất lượng tiểu thuyết 6–10 chương | Chạy skill `audit-novel` (tầng 1 Python forensic `0đ` + tầng 2 LLM 10 tiêu chí mạch truyện). |
| **`"kiểm tra tag hook trên Sheet"`** | Khi thêm hook mới vào Google Sheet `Content AI` | Chạy `hook_classifier.py` phân loại theo đúng cảnh cao trào `15s` cuối. |

---

## 2. Lệnh QA & Kiểm thử an toàn (chạy trước/sau thay đổi lớn)

| Lệnh PowerShell | Mục đích & ghi chú chi phí |
| :--- | :--- |
| `.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\test_pipeline_backbone.py` | **Test xương sống (`0đ`)** — kiểm tra toàn bộ luật, name pool, cầu dao, 5 hook Canary, 2 skill mới. Chạy sau **mọi** lần sửa rule/prompt/script (bắt buộc `100% PASS`). |
| `.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\qa_gate.py canary --list` | **Xem danh sách 5 Golden Canary Hooks (`0đ`)** cố định đại diện 5 nhóm rủi ro (Standard, Door Reveal, Covert PA2, H3 Bed, Covert PA1/Novel). |
| `.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\qa_gate.py canary --mode text-only` | **Chạy thử Canary chỉ text (`0đ` ảnh/video/CMS)** — kiểm tra Hook, Script, Blueprint, Novel, Audit sau thay đổi prompt/logic. |
| `.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\qa_gate.py canary --mode full` | **Chạy full 5 hook Canary (tốn tiền bình thường)** — dùng sau thay đổi lớn trước khi thả full batch mới. Có thể thêm `--only 01,03` để chạy chọn lọc. |
| `.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\qa_gate.py post-flight --sample 5 --pool 195` | **Hậu kiểm ngẫu nhiên `5/195` truyện sau batch** — xuất báo cáo vào `runs/story_pipeline/post_flight_latest.md`. |
| `.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\openai_content.py run-part1 --story-id "<ID>" --mode 15s --text-only --compact` | **Chạy thử 1 truyện lẻ chế độ `--text-only`** (`0đ` ảnh, `0đ` video, không đẩy CMS). |
| `.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\post_batch_qa.py --latest-batch --vision --whisper` | **QA sâu 3 tầng** (FFmpeg + Whisper + Vision có chọn lọc) theo `qa_checklist.md`. |

---

## 3. Lệnh chạy sản xuất Batch & Cứu hộ song song

```powershell
# 1. Chạy batch mới (2 dây chuyền tách biệt: Content 32w + MuseFlows 50w)
.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\batch_runner.py run --count 195 --parallel 32 --buffer 100 --flowsmuse-workers 50 --mgmuse-workers 12 --topai-workers 0 --compact

# 2. Chỉ xả video cho các truyện Part 1 đang chờ
.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\batch_runner.py drain-videos

# 3. Cứu hộ song song (KHÔNG chạy tuần tự để tránh kẹt hồ video!)
#    --drain-story-ids  : truyện đã xong Part 1, chỉ còn thiếu video
#    --resume-story-ids : truyện lỗi/dở dang cần chạy tiếp Part 1
#    --rows             : các dòng Sheet chưa claim cần sản xuất mới
.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\batch_runner.py run --drain-story-ids "story_1479,story_1488" --resume-story-ids "story_1499" --rows "37,40,152" --parallel 32 --buffer 100 --flowsmuse-workers 50 --mgmuse-workers 12 --topai-workers 0 --compact

# 4. Chạy lẻ 1 truyện từ Google Sheet
.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\pipeline_manager.py start-from-sheet --compact
.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\openai_content.py run-part1 --story-id "<story_id>" --mode 15s --publish --with-video --compact
```

---

## 4. Lệnh phân loại Hook, xuất Excel & Sơ đồ kiến trúc

| Lệnh PowerShell | Ghi chú tiếng Việt |
| :--- | :--- |
| `.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\hook_classifier.py classify --text "<hook>"` | Phân loại 1 hook mới theo cảnh cao trào `15s` cuối và phát hiện tag rủi ro. |
| `.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\hook_classifier.py audit-sheet` | Quét kiểm tra cột tag trên Google Sheet `Content AI` để phát hiện gắn sai tag. |
| `.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\export_review_excel.py` | Đồng bộ 2 tab EN/VI vào `G:\VIDEO AI\TONG_HOP_SCRIPT.xlsx`. |
| `.\.venv\Scripts\python.exe .\docs\architecture\render_diagrams.py` | Tái tạo 4 ảnh sơ đồ kiến trúc `3040px` sau khi sửa thiết kế pipeline. |

---

## 5. Bản đồ nhanh: 8 Skill, 4 Sổ Cái & Ngưỡng Cầu Dao Đang Khóa

### 8 Skill trong `.agents/skills/` (nơi lưu "não" của Agent)
| Skill | Đường dẫn | Vai trò ngắn gọn |
| :--- | :--- | :--- |
| `story-video-pipeline` | `.agents/skills/story-video-pipeline/SKILL.md` | Nhạc trưởng điều phối tổng thể toàn bộ pipeline. |
| `hook-script-visual` | `.agents/skills/hook-script-visual/SKILL.md` | Viết lại Hook, phân loại tag, 10 Script `15s`, ảnh Frame-0 (`SV3` + A1 Gate). |
| `write-novel` | `.agents/skills/write-novel/SKILL.md` | Dàn ý Blueprint 6–10 chương, pool 240 tên, viết novel `gpt-6.3-astra` `2,150w/ch`. |
| `audit-novel` | `.agents/skills/audit-novel/SKILL.md` | Kiểm lỗi novel 2 tầng (Python `0đ` + LLM 10 tiêu chí) & tự viết lại chương lỗi. |
| `video-render-qa` | `.agents/skills/video-render-qa/SKILL.md` | Hồ video 3 bước (`MuseFlows 50w → SV59 → H3 SV33`), BGM, QA 3 tầng. |
| `pipeline-ops` | `.agents/skills/pipeline-ops/SKILL.md` | Vận hành `batch_runner.py`, Sheet, CMS, Excel, chi phí/quota, `qa_gate.py`. |
| **`meditate-ledgers`** | `.agents/skills/meditate-ledgers/SKILL.md` | **`/meditate`** — Kiểm toán & cắt tỉa mâu thuẫn giữa 4 sổ cái, JSON và code. |
| **`ruminate-batch`** | `.agents/skills/ruminate-batch/SKILL.md` | **`/ruminate`** — Đào log batch/quarantine/audit tìm mẫu lỗi bị bỏ sót. |

### 4 Sổ cái vĩnh viễn + 2 JSON luật tự nạp vào API
- Hook / Script / Frame-0: `references/HOOK_PLAYBOOK_AND_BUG_LEDGER.md` + `references/hook_tag_rules.json`
- Novel / Blueprint / Audit: `references/NOVEL_PLAYBOOK_AND_BUG_LEDGER.md` + `references/novel_learned_rules.json` *(tự nạp vào mỗi lần gọi GPT)*
- Video Pool / BGM / QA: `references/VIDEO_PROVIDER_AND_QA_LEDGER.md` + `references/qa_checklist.md`
- Vận hành / Billing / Sheet / CMS / Excel: `references/OPS_CMS_EXCEL_LEDGER.md`

### Ngưỡng Cầu Dao (`config.json -> circuit_breakers`)
- **Token Spike:** Dừng cảnh báo nếu 1 truyện vượt **`300,000` billed tokens** (hoặc 1 call output `> 18,000` tokens).
- **Retry Storm:** Clip lỗi **`> 4` lượt** → tự cách ly vào `runs/story_pipeline/quarantine.json` để các truyện khác chạy tiếp.
- **Bảo vệ ổ đĩa:** Chặn ghi nếu ổ xuất file trống **`< 5.0 GB`** (chống lỗi trắng file `O-09`).
- **Tách riêng P1/P2:** Không báo lỗi giả do trộn truyện và video; loại trừ hook chỉ định sẵn H3 (`originally_h3_priority`) khi tính tỷ lệ rơi H3.
- **Hậu kiểm mặc định:** Rút ngẫu nhiên **`5/195`** truyện sau batch.
