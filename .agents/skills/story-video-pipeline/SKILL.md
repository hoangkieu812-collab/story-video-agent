---
name: story-video-pipeline
description: >-
  Automated 2-pipeline (Content Producer + Hybrid Global Video Pool) workflow adapting hooks
  from Google Sheets (Content AI) into a 650-750 word hook, 10 vertical 9:16 15s scripts,
  10 Frame-0 images (TopAI SV3 + A1 Vision Gate), an 8-chapter novel + Logic Audit, CMS publishing,
  10 videos via Hybrid MGMUSE (12 workers, 170d) + TopAI SV59 (8 workers, 304d) with 2-tier fallback,
  and master 2-tab Excel sync (TONG_HOP_SCRIPT.xlsx).
---

# Story-to-Video & Web Publishing Pipeline

Single source of truth: [config.json](./config.json) (secrets in gitignored `config.local.json`).
Run all scripts with `.venv\Scripts\python.exe`. **Never read long generated `.txt` files** (`hook.txt`, `full_story.txt`) into agent context unless debugging a failure; read only `--compact` stdout, `runs/story_pipeline/batch_latest.json`, or `DATA/check.txt`.

## On-Demand References (Load ONLY When Editing Rules or Running QA)
- **MASTER KNOWLEDGE BACKBONE (Read FIRST before tagging new hooks or changing rules):** [HOOK_PLAYBOOK_AND_BUG_LEDGER.md](./references/HOOK_PLAYBOOK_AND_BUG_LEDGER.md)
- Hook & Novel rules: [prompt_story_and_hook.md](./references/prompt_story_and_hook.md)
- 15s Video Scripts rules: [prompt_video_15s.md](./references/prompt_video_15s.md)
- Per-tag rules (`DOOR_REVEAL`, `COVERT_PA2`, `COVERT_PA1`, etc.): [hook_tag_rules.json](./references/hook_tag_rules.json) + `references/custom_hooks/row_*.md`
- 30-Pattern Post-Batch QA checklist: [qa_checklist.md](./references/qa_checklist.md)

## Core Scripts
- `hook_classifier.py` — **Automated Hook Classifier, Risk Detector & Sheet Tag Auditor** (`classify` / `audit-sheet`)
- `test_pipeline_backbone.py` — **Automated Pipeline Backbone & Validator Regression Test Suite**
- `batch_runner.py` — **Decoupled 2-Pipeline Batch Orchestrator** (`run` + `drain-videos`)
- `openai_content.py` — OpenAI-compatible API content generator (`run-part1`: Hook, 10 Scripts, parallel Frame-0 Images + Blueprint/Novel, Logic Audit, CMS Publish)
- `image_gen.py` — TopAI `SV3` Frame-0 image generator + **A1 Vision Gate**
- `mgmuse_api.py` + `topai_api.py` — Hybrid Video Pool clients (**MGMUSE `muse_video_2` `170đ`** + **TopAI `SV59` `304đ`**, emergency `SV62 K1`, **A4 Auto-Heal**)
- `pipeline_manager.py` — Google Sheet (`Content AI` + `Truyện đã tạo`), `SKIP_HOOK` filter, folder naming `<N>.<DDMMHHmm>-<hookSTT>-part 1/2`, `DATA/check.txt`
- `cms_publisher.py` — Playwright CMS publisher (`htc1.danhngon.pro`, slug `<N>-...`)
- `export_review_excel.py` — 2-tab EN/VI master workbook (`G:\VIDEO AI\TONG_HOP_SCRIPT.xlsx`)
- `post_batch_qa.py` — 3-tier QA (`FFmpeg` + `faster-whisper` + selective Vision)

---

## Primary Commands

### 1. Batch Mode (Recommended — Decoupled 2-Pipeline Hybrid)
```powershell
.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\batch_runner.py run --count 80 --parallel 6 --compact
```
- **Pipeline 1 (Content Producer):** `--parallel 6` (default), buffer `--buffer 100` stories ahead. Writes Hook → 10 Scripts → 10 Images (A1 Vision Gate) + 8-Chapter Novel → Logic Audit → CMS, then pushes 10 independent clip tasks into Pipeline 2 immediately (never waits on video renders).
- **Pipeline 2 (Hybrid Global Video Pool):**
  - `--mgmuse-workers 12`: 12 dedicated MGMUSE Priority Workers (`170đ/clip`, `max_wait=1500s`, `queued_max_wait=480s`) kept ~98–100% saturated.
  - `--topai-workers 8`: 8 dedicated TopAI `SV59` Hybrid Workers (`304đ/clip`, pass `0` for MGMUSE-only economy + 2 fallback-only rescuers). Tail-conservation guard protects the last `<=12` clips for MGMUSE `170đ`.
  - **2-Tier Fallback State Machine:** Pass 0 (`MGMUSE → SV59`) → if both block/fail, append `PROMPT_ADJUST_NOTE` → Pass 1 (`MGMUSE → SV59`, emergency `SV62 K1` only if `SV59` is down/maintenance). Content-policy blocks never cool down servers.
  - Automatically finalizes each story (`-part 1 → -part 2`, Sheet `Part 2`, `DATA/check.txt`) the instant `10/10` clips finish, and syncs `TONG_HOP_SCRIPT.xlsx` every 10 stories + at completion.

### 2. Drain Pending Part-1 Videos Only
```powershell
.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\batch_runner.py drain-videos
```

### 3. Single Story Mode
```powershell
.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\pipeline_manager.py start-from-sheet --compact
.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\openai_content.py run-part1 --story-id "<story_id>" --mode 15s --publish --with-video --compact
```

### 4. Deep Post-Batch QA (3-Tier, on demand)
Consult [qa_checklist.md](./references/qa_checklist.md) first, then run:
```powershell
.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\post_batch_qa.py --latest-batch --vision --whisper
```

---

## Export & Sheet Conventions
- **Export root:** `G:\VIDEO AI\<N>.<DDMMHHmm>-<hookSTT>-part 1` (renames to `-part 2` at `10/10` videos).
- **Root files:** `<N>.hook.txt`, `<N>.<TITLE>.txt`, `<N>.link.txt`, `01.<MODEL>.mp4`..`10.<MODEL>.mp4`. Technical artifacts (`scripts/`, `images/`, `state.json`, `check.txt`, `<N>.gpt_models.txt`, `review_vi.json`) stay in `DATA/`.
- **Google Sheet (`Content AI`):** Reads per-tag columns `I:T`, auto-skips `SKIP_HOOK = X` or `ĐÁNH GIÁ HOOK ∈ {TẠM DỪNG, CẦN SỬA}`, and never overwrites columns `F:U`.
- **Master Excel:** `G:\VIDEO AI\TONG_HOP_SCRIPT.xlsx` (tabs `EN - Bản gốc` & `VI - Tiếng Việt`, cached per story in `DATA/review_vi.json`).
