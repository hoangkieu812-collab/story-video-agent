---
name: story-video-pipeline
description: >-
  Cross-agent (Antigravity & OpenAI Codex) automated pipeline for adapting opening story
  prompts from CSV/Google Sheets into a 650-750 word hook, 10 vertical 9:16 20s video
  scripts, 10 Frame-0 9:16 images, a full 6-9 chapter novel (2,000-2,500 words/chapter),
  generating 10 videos via TopAI API, and publishing the full story on htc1.danhngon.pro.
  Use when asked to run, resume, or process stories in the story-to-video pipeline.
---

# Story-to-Video & Web Publishing Pipeline (Antigravity + Codex)

Portable skill designed to run identically in **Antigravity** and **OpenAI Codex** using the workspace Python venv (`.venv/Scripts/python.exe` on Windows, `.venv/bin/python` on macOS/Linux).

## Files & Scripts

- Config: [config.json](./config.json) (and local secrets in `config.local.json`)
- Prompt rules: [docx_prompts.md](./references/docx_prompts.md)
- Studio & CMS guide: [cms_and_studio_guide.md](./references/cms_and_studio_guide.md)
- Sheet & state manager: [pipeline_manager.py](./scripts/pipeline_manager.py)
- Content & image validators: [validators.py](./scripts/validators.py)
- Image generator (TopAI / OpenAI): [image_gen.py](./scripts/image_gen.py)
- Video generator (TopAI API): [topai_api.py](./scripts/topai_api.py)
- CMS publisher (Playwright): [cms_publisher.py](./scripts/cms_publisher.py)

---

## Execution Workflow (Per Story Loop)

### Step 0: Load Input & Resume Checkpoint

1. **Google Sheets URL** (works in both Antigravity via `gsheets` CLI and Codex via CSV export):
   ```powershell
   .venv\Scripts\python.exe .agents/skills/story-video-pipeline/scripts/pipeline_manager.py import-gsheet-url --url "<SHEET_URL>"
   ```
   *(If the sheet is private in Codex, export CSV locally or share read-only link; in Antigravity you can also use `gsheets readonly read-all` -> `import-json`.)*
2. **Local CSV**:
   ```powershell
   .venv\Scripts\python.exe .agents/skills/story-video-pipeline/scripts/pipeline_manager.py import-csv --csv "<PATH_TO_CSV>"
   ```
3. **Pick or resume next story**:
   ```powershell
   .venv\Scripts\python.exe .agents/skills/story-video-pipeline/scripts/pipeline_manager.py next
   ```

---

### Step 1: Content & Image Generation (DOCX Rules)

Read [docx_prompts.md](./references/docx_prompts.md) before writing.

1. **Hook Rewrite** -> `runs/story_pipeline/<story_id>/hook.txt` (650–750 words, 1 sentence/paragraph, CTA at end):
   ```powershell
   .venv\Scripts\python.exe .agents/skills/story-video-pipeline/scripts/validators.py validate-hook runs/story_pipeline/<story_id>/hook.txt
   ```
2. **10 Video Scripts + 10 Frame-0 Image Prompts**:
   - Write `runs/story_pipeline/<story_id>/scripts/script_01.txt` ... `script_10.txt` (35–45 spoken words each, `"Ngoại hình các nhân vật phải lấy từ ảnh gốc."`, no clothing/appearance in video script, identical story cliffhanger).
   - Write `runs/story_pipeline/<story_id>/scripts/image_prompts.json` (`{"01": "...", ..., "10": "..."}`) matching Frame 0 of each script with 10 distinct outfits/appearances/locations/color grades.
   - Validate scripts:
     ```powershell
     .venv\Scripts\python.exe .agents/skills/story-video-pipeline/scripts/validators.py validate-scripts runs/story_pipeline/<story_id>/scripts
     ```
3. **Generate & Validate 10 Frame-0 Images (9:16)**:
   - **Universal (Codex & Antigravity):**
     ```powershell
     .venv\Scripts\python.exe .agents/skills/story-video-pipeline/scripts/image_gen.py generate --story-id "<story_id>" --provider topai
     ```
     *(Supports `--provider openai` if `OPENAI_API_KEY` is set. Automatically runs ratio/corruption/duplicate validation and regenerates failed frames up to 3 times. In Antigravity, you may alternatively use `image-generator` subagent + convert `.jpg` to `images/frame_XX.png`.)*
   - Final image verification:
     ```powershell
     .venv\Scripts\python.exe .agents/skills/story-video-pipeline/scripts/validators.py validate-images runs/story_pipeline/<story_id>/images
     ```
4. **Write Full Novel (6–9 Chapters, 2,000–2,500 words/chapter)**:
   - Plan silent Novel Blueprint internally; write `chapters/chapter_01.txt` ... `chapter_NN.txt` one by one (`CHAPTER <N>:<ALL CAPS TITLE>`, final chapter ending with `THE END`).
   - Validate each chapter:
     ```powershell
     .venv\Scripts\python.exe .agents/skills/story-video-pipeline/scripts/validators.py validate-chapter runs/story_pipeline/<story_id>/chapters/chapter_01.txt
     ```
   - Assemble story files (`title.txt`, `full_story.txt`, `full_story_output.md`):
     ```powershell
     .venv\Scripts\python.exe .agents/skills/story-video-pipeline/scripts/pipeline_manager.py assemble-story --story-id "<story_id>" --title "<UPPERCASE TITLE>"
     .venv\Scripts\python.exe .agents/skills/story-video-pipeline/scripts/pipeline_manager.py update-state --story-id "<story_id>" --step content_done
     ```

---

### Step 2: Generate 10 Videos via TopAI REST API

```powershell
.venv\Scripts\python.exe .agents/skills/story-video-pipeline/scripts/topai_api.py run-story --story-id "<story_id>"
```
- Tries priority model `minimax-h3-3` (`sv20`, `H3 Minimax VIP · SV20`, `20s`, `9:16`, `720p`, `AI tự sinh thoại & âm`, `950đ`).
- On failure/quota limit, falls back automatically to the best healthy `20s` + `9:16` model `< 1,500đ/video` (`studio-video-ai` `sv4` at `180đ/video`).
- Re-checks `minimax-h3-3` once every **1 hour** (`3,600s`).
- Retries up to 3 times per video with `Idempotency-Key` and downloads `videos/video_01.mp4` ... `video_10.mp4`.

---

### Step 3: Publish Full Story & Save Chapter 1 Short Link

```powershell
.venv\Scripts\python.exe .agents/skills/story-video-pipeline/scripts/cms_publisher.py --story-id "<story_id>"
```
- Uses Playwright with locally installed Edge (`--browser msedge`, default) or Chrome (`--browser chrome`).
- Logs into `https://htc1.danhngon.pro/login`, uploads `frame_01.png`, fills Title + `Chapter` mode + `full_story.txt`, ticks `Keep chapter name`, clicks `Analyze chapters` -> `Apply image to all` -> `Save`, copies Chapter 1's short link, saves `story_link.txt` (`FULL STORY HERE 👇👇👇\n<url>`), and updates `state.json` / `manifest.json` (`status = "published"`).
- In Antigravity, if the sheet was loaded via `gsheets`, optionally write `story_url` back to the Google Sheet row.
