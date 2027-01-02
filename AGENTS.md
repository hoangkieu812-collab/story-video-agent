# Agent Instructions — Story-to-Video & Web Publishing Pipeline

Workspace for the **Story-to-Video & Web Publishing Agent** (Antigravity & OpenAI Codex).

## Active Skills, Ledgers & Architecture
- **Orchestrator Skill:** `.agents/skills/story-video-pipeline/SKILL.md`
- **5 Modular Domain Skills (Progressive Disclosure):** `hook-script-visual`, `write-novel`, `audit-novel`, `video-render-qa`, `pipeline-ops` (under `.agents/skills/`).
- **4 Permanent Bug Ledgers + 2 Runtime Rule JSONs (under `.agents/skills/story-video-pipeline/references/`):**
  - `HOOK_PLAYBOOK_AND_BUG_LEDGER.md` + `hook_tag_rules.json` (+ `custom_hooks/row_*.md`)
  - `NOVEL_PLAYBOOK_AND_BUG_LEDGER.md` + `novel_learned_rules.json` (auto-injected into GPT calls in `openai_content.py`)
  - `VIDEO_PROVIDER_AND_QA_LEDGER.md` + `qa_checklist.md`
  - `OPS_CMS_EXCEL_LEDGER.md`
- **Visual Architecture Atlas (shareable HTML + 4 PNGs):** `docs/architecture/PIPELINE_ARCHITECTURE_ATLAS.html`
- Single source of truth: `.agents/skills/story-video-pipeline/config.json`
- Secrets (gitignored): `.agents/skills/story-video-pipeline/config.local.json` (`mgmuse_api_key`, `topai_api_keys`, `openai_api_key`, `cms_username`, `cms_password`).
- **Decoupled 2-Pipeline Batch Architecture (`batch_runner.py` — Updated 2027-01-02):**
  1. **Content Producer Pool** (`--parallel 32`, `--buffer 100`): OpenAI-compatible API (`openai_content.py`) + TopAI `SV3` Frame-0 images (`image_gen.py` + A1 Vision Gate) + 8-chapter Novel + Logic Audit + Playwright CMS publisher (`cms_publisher.py`).
  2. **3-Step Streamlined Video Pool:** **MuseFlows Priority 1** (`50` workers, `strict_flowsmuse_first_attempt: true` — pauses & probes every `60s` on outage) → **TopAI `SV59` only** (`SV58/SV58-HD` dropped, `SV62` emergency only, `image_soften_retry_on_policy: false`) → **MiniMax H3 `SV33`** (`8` workers, `100%` rescue + priority for `h3_priority_rows: [72, 132]` & caught-in-bed affairs). **MGMUSE** drains remaining balance only and auto-disables permanently (`-> 0`) on quota exhaustion.
  3. **Custom hook `#136` (`row_120.md`):** Locked **5 PA A** (angry/shocked Beat 4) + **5 PA C `_intense`** (`row_intense_clip_indices["120"]`).
- **Export root:** `G:\VIDEO AI\<N>.<DDMMHHmm>-<hookSTT>-part 1/2` + split 200-story 2-tab Excel `TONG_HOP_SCRIPT_*.xlsx` (Column C = **`STT Hook`** synced with folder suffix).
- **Token hygiene:** Always pass `--compact`; never read long `.txt` story files (`hook.txt`, `full_story.txt`) unless debugging a failure. Always run Python via `.venv\Scripts\python.exe`.
