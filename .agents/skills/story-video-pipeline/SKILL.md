---
name: story-video-pipeline
description: >-
  Automated 2-pipeline (Content Producer + Hybrid Global Video Pool) workflow adapting hooks
  from Google Sheets (Content AI) into a 650-750 word hook, 10 vertical 9:16 15s scripts,
  10 Frame-0 images (TopAI SV3 + A1 Vision Gate), an 8-chapter novel + Logic Audit, CMS publishing,
  10 videos via 3-step fallback (MuseFlows Priority 1 with wait gate -> TopAI SV59 only -> MiniMax H3 SV33),
  auto-disable MGMUSE when wallet exhausted, H3 priority for Rows 72/132 & caught-in-bed affairs,
  fixed 5 PA A + 5 PA C for Row 120 / #136, and split 2-tab Excel sync (Column C = STT Hook).
---

# Story-to-Video & Web Publishing Pipeline

Single source of truth: [config.json](./config.json) (secrets in gitignored `config.local.json`).
Run all scripts with `.venv\Scripts\python.exe`. **Never read long generated `.txt` files** (`hook.txt`, `full_story.txt`) into agent context unless debugging a failure; read only `--compact` stdout, `runs/story_pipeline/batch_latest.json`, or `DATA/check.txt`.

## Modular Domain Skills (Progressive Disclosure — Load ONLY What You Need)

| Domain Skill | Scope | Permanent Ledger / Runtime Rules |
| :--- | :--- | :--- |
| **[hook-script-visual](../hook-script-visual/SKILL.md)** | Hook rewrite, `hook_classifier.py`, 10 15s scripts, SV3 Frame-0 + A1 Gate | [HOOK_PLAYBOOK_AND_BUG_LEDGER.md](./references/HOOK_PLAYBOOK_AND_BUG_LEDGER.md) + `hook_tag_rules.json` + `custom_hooks/` |
| **[write-novel](../write-novel/SKILL.md)** | 6–10 ch Blueprint, 240-name pool, GPT `2,150w/ch` novel generation | [NOVEL_PLAYBOOK_AND_BUG_LEDGER.md](./references/NOVEL_PLAYBOOK_AND_BUG_LEDGER.md) + `novel_learned_rules.json` |
| **[audit-novel](../audit-novel/SKILL.md)** | 2-layer novel QA (Python forensics + 10-pillar seam audit + auto-fix) | [NOVEL_PLAYBOOK_AND_BUG_LEDGER.md](./references/NOVEL_PLAYBOOK_AND_BUG_LEDGER.md) + `novel_learned_rules.json` |
| **[video-render-qa](../video-render-qa/SKILL.md)** | MuseFlows 50w → SV59 → H3 SV33, FFmpeg BGM, 3-tier `post_batch_qa.py` | [VIDEO_PROVIDER_AND_QA_LEDGER.md](./references/VIDEO_PROVIDER_AND_QA_LEDGER.md) + `qa_checklist.md` |
| **[pipeline-ops](../pipeline-ops/SKILL.md)** | `batch_runner.py`, Google Sheet, CMS, Excel 2-tab, API billing/quota | [OPS_CMS_EXCEL_LEDGER.md](./references/OPS_CMS_EXCEL_LEDGER.md) + `config.json` |
| **[meditate-ledgers](../meditate-ledgers/SKILL.md)** | `/meditate`: audit & prune contradictions, stale rules, duplicates | All 4 `*_LEDGER.md` + 2 runtime JSONs + `config.json` |
| **[ruminate-batch](../ruminate-batch/SKILL.md)** | `/ruminate`: mine batch/quarantine/audit logs for missed failure patterns | `batch_latest.json`, `quarantine.json`, `post_flight_latest.md`, `logic_audit.json` |

## Vietnamese Command Cheatsheet & Architecture Atlas
- Quick command reference (Vietnamese): `COMMANDS_CHEATSHEET.md` (trigger: `"mở bảng lệnh"`).
- Interactive HTML & 4 high-res PNGs: `docs/architecture/PIPELINE_ARCHITECTURE_ATLAS.html` (regenerate with `docs/architecture/render_diagrams.py`).

## On-Demand References (Load ONLY When Editing Rules or Running QA)
- **Hook & Tag Backbone:** [HOOK_PLAYBOOK_AND_BUG_LEDGER.md](./references/HOOK_PLAYBOOK_AND_BUG_LEDGER.md)
- **Novel Backbone & Runtime Memory:** [NOVEL_PLAYBOOK_AND_BUG_LEDGER.md](./references/NOVEL_PLAYBOOK_AND_BUG_LEDGER.md) + [novel_learned_rules.json](./references/novel_learned_rules.json)
- **Video Provider & QA Ledger:** [VIDEO_PROVIDER_AND_QA_LEDGER.md](./references/VIDEO_PROVIDER_AND_QA_LEDGER.md) + [qa_checklist.md](./references/qa_checklist.md)
- **Ops, Billing, Sheet, CMS & Excel Ledger:** [OPS_CMS_EXCEL_LEDGER.md](./references/OPS_CMS_EXCEL_LEDGER.md)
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
.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\batch_runner.py run --count 195 --parallel 32 --buffer 100 --flowsmuse-workers 50 --mgmuse-workers 12 --topai-workers 0 --compact
```
- **Pipeline 1 (Content Producer):** `--parallel 32` (default), buffer `--buffer 100` stories ahead. Writes Hook → 10 Scripts → 10 Images (A1 Vision Gate) + 8-Chapter Novel → Logic Audit → CMS, then pushes 10 independent clip tasks into Pipeline 2 immediately (never waits on video renders).
- **Pipeline 2 (3-Step Streamlined Video Pool — Updated 2027-01-02):**
  - **Step 1 — MuseFlows (`flowsmuse_workers: 50`, `~160–187đ/clip`, `94.8%` pass):** Priority 1 with **strict first-attempt wait gate** (`strict_flowsmuse_first_attempt: true`): on outage/maintenance, PAUSES non-H3 queue and probes `/api/v1/me` every `60s` until MuseFlows recovers.
  - **MGMUSE (`mgmuse_workers: 12`):** Drains remaining wallet only; **auto-disables permanently (`-> 0`)** when balance `< 200đ` or quota exhausted (`allow_fallback_retry: false`).
  - **Step 2 — TopAI `SV59` ONLY (`muse-video-8`, `304đ/clip`, `71.7%` rescue):** `SV58` / `SV58-HD` dropped; `SV62` `emergency_only` when `SV59` down; max 1 `PROMPT_ADJUST_NOTE` retry on API policy error; **`image_soften_retry_on_policy: false`**.
  - **Step 3 — MiniMax H3 `SV33` (`minimax-h3-s8-720p`, `1.620đ/clip`, `8` workers, `100%` pass):** Priority for `h3_priority_rows: [72, 132]` + auto caught-in-bed affair hooks (`25–30` spoken words lock), and final emergency rescue.
  - **Special hook `row_120.md` (`#136`):** Fixed **5 PA A** (`DOOR_REVEAL`, angry/shocked Beat 4) + **5 PA C `_intense`** (`row_intense_clip_indices["120"] = ["01","02","03","06","07","08","09","10"]`, husband on lower stairs, wife blocking closed door facing husband, Beat 1 90° side-profile shout, subtle natural clues).
  - Automatically finalizes each story (`-part 1 → -part 2`, Sheet `Part 2`, `DATA/check.txt`) the instant `10/10` clips finish, and syncs split 200-story Excel chunks (Column C = **`STT Hook`**) every 10 stories + at completion.

### 2. Drain Pending Part-1 Videos Only
```powershell
.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\batch_runner.py drain-videos
```

### 2b. Parallel Recovery (Failed + Missing Stories — NEVER Wait Sequentially!)
- **Rule:** Never run content `--resume` sequentially before draining videos (a single slow image/story will stall the entire video pool). Always run recovery through `batch_runner.py run` using:
  - `--drain-story-ids` for already-completed Part-1 stories (enqueued into `GlobalVideoPool` immediately at second 0).
  - `--resume-story-ids` for failed/in-progress stories (resumed via `run-part1 --resume` in parallel).
  - `--rows` for unclaimed sheet rows (claimed and produced in parallel).
```powershell
.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\batch_runner.py run --drain-story-ids "story_1479,story_1488" --resume-story-ids "story_1499" --rows "37,40,152" --export-base-dir "G:\VIDEO AI\0.ĐIỀU CHỈNH 31-13" --parallel 32 --buffer 100 --flowsmuse-workers 50 --mgmuse-workers 12 --topai-workers 0 --compact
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
