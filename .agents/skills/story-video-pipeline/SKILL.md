---
name: story-video-pipeline
description: >-
  Cross-agent (Antigravity & OpenAI Codex) automated pipeline for adapting opening story
  prompts from CSV/Google Sheets into a 650-750 word hook, 10 vertical 9:16 video scripts
  (--mode 15s default, or --mode 20s on request) via ChatGPT browser, 10 Frame-0 9:16 images
  via TopAI SV3 GPT Image 2.6 Pro, a full 6-9 chapter novel, publishing to CMS, and generating
  10 videos via TopAI API.
  Use when asked to run, resume, or process stories in the story-to-video pipeline.
---

# Story-to-Video & Web Publishing Pipeline (Antigravity + Codex)

Portable skill designed to run identically across multiple Windows/POSIX machines in **Antigravity** and **OpenAI Codex** using `.venv/Scripts/python.exe` (Windows) / `.venv/bin/python` (POSIX). All models, prompt templates, and priority chains are centralized in [config.json](./config.json), and machine secrets live only in gitignored `config.local.json`.

## On-Demand Reference Loading (Token Optimization)

To minimize token usage and prevent cross-mode rule bleed, **load ONLY the prompt reference needed for the active step and mode**:
- **Hook & Full Novel (shared):** [prompt_story_and_hook.md](./references/prompt_story_and_hook.md)
- **Video Scripts (ALWAYS use `--mode 15s` by default; only use `--mode 20s` if explicitly requested):**
  - `--mode 15s` (default, `3×SV58 + 3×SV59 + 4×SV62` Muse Video 2): [prompt_video_15s.md](./references/prompt_video_15s.md)
  - `--mode 20s` (archived/on-request only, `SV20` -> `SV4`): [prompt_video_20s.md](./references/prompt_video_20s.md)

## Shared Python Scripts

- Config (single source of truth): [config.json](./config.json) (secrets in gitignored `config.local.json`)
- Sheet & state manager: [pipeline_manager.py](./scripts/pipeline_manager.py)
- Content & image validators: [validators.py](./scripts/validators.py)
- Frame-0 image generator (TopAI `SV3 - GPT Image 2.6 Pro` default): [image_gen.py](./scripts/image_gen.py)
- Video generator (TopAI API N-tier chain `--mode 15s|20s`): [topai_api.py](./scripts/topai_api.py)
- CMS publisher (`htc1.danhngon.pro`): [cms_publisher.py](./scripts/cms_publisher.py)
- Optional API content generator (standby when `openai.enabled` is turned on): [openai_content.py](./scripts/openai_content.py)

---

## Execution Workflow (Per Story Loop)

### Step 0: Pick Hook from Google Sheet (`Content AI`) & Initialize Story Folder

```powershell
.venv\Scripts\python.exe .agents/skills/story-video-pipeline/scripts/pipeline_manager.py start-from-sheet --compact
```
*(Use `--compact` to omit bulky `state` dumps. If `sheet_update.ok` is `false`, run `gsheets mutate write <spreadsheet_id> "<range>" "<value>"`. For CSV: `import-csv --csv "<PATH>"` then `next --compact`.)*

---

### Step 1: Content & Frame-0 Images (Primary: OpenAI-Compatible API; Fallback: Browser)

Check `openai.enabled` in `config.json`:

#### Mode A — OpenAI-Compatible API (`openai.enabled == true`, default & lowest agent-token path)
Run the entire Part 1 + parallel Part 2 pipeline in ONE command (Hook → 10 Scripts → parallel Frame-0 Images + Blueprint/Novel; as soon as Frame-0 images finish, `--with-video` immediately launches `topai_api.py run-story --mode 15s --workers 10` in parallel with Full Novel / Audit / CMS Publish):
```powershell
.venv\Scripts\python.exe .agents/skills/story-video-pipeline/scripts/openai_content.py run-part1 --story-id "<story_id>" --mode 15s --publish --with-video --compact
```
*(Skip `prepare-browser-prompts` and do NOT `read_file` generated `hook.txt`, `script_*.txt`, or `full_story.txt` unless debugging an error. Omit `--with-video` only if the user asked to skip video generation.)*

##### Batch Mode (Multiple Parallel Stories in 1 Conversation)
When the user asks to run multiple stories in parallel (e.g. `"Chạy batch 5 truyện, song song 3 truyện"`), run ONE command instead of looping `start-from-sheet` / `run-part1` manually:
```powershell
.venv\Scripts\python.exe .agents/skills/story-video-pipeline/scripts/batch_runner.py run --count 5 --parallel 3 --compact
```
*(Defaults to `--mode 15s`, `--publish`, `--with-video`, auto-scaled `--video-workers`, and skips per-call quota polling when `openai.track_quota` is `false`. Read only `runs/story_pipeline/batch_latest.json` or the compact stdout summary + `DATA/check.txt` if needed; never read long `.txt` story files.)*

#### Mode B — `chatgpt.com` Browser Fallback (`openai.enabled == false` or API down)

1. **Stage Prompts (`prepare-browser-prompts`):**
   ```powershell
   .venv\Scripts\python.exe .agents/skills/story-video-pipeline/scripts/pipeline_manager.py prepare-browser-prompts --story-id "<story_id>" --sandbox-ref-dir "<artifact_dir>/browser_sandbox/references"
   ```
2. **Short-Lived Browser Subagents (Separate `A1` Hook & `A2` Scripts on `6 High` → Novel Split `B`/`C` on `Instant`):**
   - **Subagent A1 (`6 High` — Hook, clean context):** Generate Hook on `chatgpt.com` (`6 High`), verify 100% 1 sentence/paragraph & 650–750 words (excl. CTA), export via Blob `.txt` download (`<story_id>_hook.txt`, NO text echo), and exit cleanly. Parent runs `import-browser-outputs --kind hook` and `prepare-browser-prompts`.
   - **Subagent A2 (`6 High` — 10 Scripts, fresh subagent):** Launch a **separate** browser subagent (never reuse A1 via `send_message`) in a fresh `6 High` chat to generate `SCRIPT 01..10`, verify `25–36` spoken words in `"..."` per script, export via Blob `.txt` download (`<story_id>_scripts.txt`), and exit cleanly.
   - Import & strict-validate via Python:
     ```powershell
     .venv\Scripts\python.exe .agents/skills/story-video-pipeline/scripts/pipeline_manager.py import-browser-outputs --story-id "<story_id>" --kind hook --files "<hook_txt_or_json>"
     .venv\Scripts\python.exe .agents/skills/story-video-pipeline/scripts/pipeline_manager.py import-browser-outputs --story-id "<story_id>" --kind scripts --files "<script_files...>"
     ```
   - **Token & Resilience Rules for ALL Browser Subagents:**
     - **NO text echo** back to parent: return ONLY saved Blob-downloaded `.txt` (or fallback `step_*.json`) paths, word/script counts, and chat `/c/<chat_id>` URL.
     - **Blob `.txt` download primary** (`<a download="<story_id>_*.txt">` from `pre code`, 1 file per turn/task) to avoid bloating subagent tool history with many `step_*.json` chunks; use `<= 7.5KB` `step_*.json` only as fallback.
     - **3-layer resilience:** 60–90s `wait` polling without screenshots (keeps subagents under ~35–50 turns; up to ~6m/turn for `6 High`), auto-click `Continue generating`, `Retry` (max 2x), or F5-reload `/c/<chat_id>`.
3. **Generate 10 Frame-0 Images (`SV3`) & Launch 10 Videos (`SV33`, `workers=10`) IN PARALLEL with Novel:**
   - Right after scripts pass validation, run `image_gen.py --story-id "<story_id>" --provider topai`, then immediately launch `topai_api.py run-story --story-id "<story_id>" --mode 15s --workers 10` in the background (runs concurrently with Novel Subagents B/C without path clashes).
4. **Split Full Novel on `chatgpt.com` (`Instant` — Subagent B `Turn 1–2` → Subagent C `Turn 3+`) & Run `publish-part1`:**
   - **Subagent B (`Instant` — clean context):** Open a New Chat on `https://chatgpt.com/`, select **`Instant`** (e.g. `6.2 Instant` / `Instant`), run `<story_id>_novel_turn1_prompt.txt` (Title + Chapters 1–2) and `<story_id>_novel_turn2_prompt.txt` (Chapters 3–4), save Turn 1–2 files, and exit cleanly (~25–35 turns) returning the `/c/<chat_id>` URL.
   - **Subagent C (`Instant` — clean context):** Open the **exact same `/c/<chat_id>` URL** from Subagent B, confirm **`Instant`** is active, run `<story_id>_novel_turn2_prompt.txt` for Turn 3+ (Chapters 5–9) until `THE END`, save Turn 3+ files, and exit cleanly (~25–35 turns).
   - Import & strict-validate ALL chunks from Subagent B + C in order, assemble, finalize Part 1 (`-part 1` + Sheet D), publish CMS (`link.txt` verified), and automatically finalize `-part 2` + Sheet E if videos finished first:
     ```powershell
     .venv\Scripts\python.exe .agents/skills/story-video-pipeline/scripts/pipeline_manager.py import-browser-outputs --story-id "<story_id>" --kind novel --files "<subB_files...>" "<subC_files...>"
     .venv\Scripts\python.exe .agents/skills/story-video-pipeline/scripts/pipeline_manager.py publish-part1 --story-id "<story_id>"
     ```

---

### Step 2: Generate 10 Videos via TopAI REST API (`--mode 15s` default)

```powershell
.venv\Scripts\python.exe .agents/skills/story-video-pipeline/scripts/topai_api.py run-story --story-id "<story_id>" --mode 15s
```
*(Or batch queue: `topai_api.py run-queue --mode 15s`. Omitting `--mode` also defaults to `15s`.)*

- **`--mode 15s` (default — 3×SV58 + 3×SV59 + 4×SV62):**
  1. `01–03`: primary `muse-video-7` (`sv58`, `SV58 - Muse Video 2`)
  2. `04–06`: primary `muse-video-8` (`sv59`, `SV59 - Muse Video 2`)
  3. `07–10`: primary `muse-video-9` (`sv62`, `SV62 - Muse Video 2`)
  - **Maintenance Redistribution Rule:** Before launching/retrying, check `SV58`/`SV59`/`SV62`; if any server is under maintenance/unavailable, redistribute the pending videos evenly across the remaining healthy servers (e.g., 5+5 across 2 servers, or 10 on 1 server).
  - **Cross-Model & Prompt-Adjust Fallback Rule:** If a video fails on its primary model, immediately try the other 2 Muse models with the original prompt. Only if **all 3 models** fail with the original prompt, append `"hãy tự chỉnh sửa video sao cho đảm bảo tiêu chuẩn tạo được video nhưng ít ảnh hưởng nhất tới yêu cầu của tôi"` (`PROMPT_ADJUST_NOTE`) to the prompt and retry across the 3 models.
- **`--mode 20s` (on-request only):** `minimax-h3-3` (`sv20`, `20s`) → `studio-video-ai` (`sv4`, `20s`, `<1,500đ`).
- **Unified Pause & Retry Policy (both modes):**
  - If **all** tiers in the active `model_chain` are unavailable / under maintenance → re-check every **10 minutes (`600s`)**.
  - On generation error → try remaining models first, then retry with `PROMPT_ADJUST_NOTE`; after **3 consecutive errors** → pause **20 minutes (`1,200s`)**, then resume until all 10 videos succeed.
  - While running on a fallback tier, re-check higher-priority tiers every **1 hour (`3,600s`)** (when not using fixed per-video `count` splits).
- **Export Naming, Folder, CMS Slug & Check Log Rules:**
  - Story export folder in `Documents\VIDEO AI` MUST be prefixed with `<N>.` (e.g. story 20: `20.<DD+MM+HH+mm>-part 1` / `-part 2`).
  - The 3 exported text files in `<export_dir>` MUST be prefixed with `<N>.` (e.g. story 21: `21.hook.txt`, `21.<TITLE>.txt`, `21.link.txt`).
  - Auxiliary outputs (`images/` / `imagine`, `check.txt`, `<N>.gpt_models.txt`) are kept inside `DATA/` only when `export_images_folder`, `export_check_to_root`, and `export_gpt_models_to_root` are `false` in `config.json`.
  - On CMS (`htc1.danhngon.pro`), Chapter 1 post slug MUST be prefixed with `<N>-` (e.g. `https://htc1.danhngon.pro/blog/19-chapter-1-twenty-witnesses`).
  - All validation/audit tests (`validate-hook`, `validate-scripts`, `validate-images`, novel chapter word counts, `audit-novel`, and video checks) still run without forcing rewrites (`rewrite_on_validation_error: false`), and every caught error/warning is recorded in `DATA/check.txt` (and `<N>.gpt_models.txt` records the GPT models/tokens used per step).
- Saves `01.<MODEL_NAME>.mp4` .. `10.<MODEL_NAME>.mp4`, renames `-part 1` -> `-part 2`, updates `PROGRESS.md`/`PROGRESS.csv` and Sheet Column `Part 2`.
- Check status anytime: `.venv\Scripts\python.exe .agents/skills/story-video-pipeline/scripts/pipeline_manager.py status`.
