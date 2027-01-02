---
name: pipeline-ops
description: >-
  Operate batch orchestration (batch_runner.py), Google Sheet intake/sync (Content AI),
  Playwright CMS publishing (htc1.danhngon.pro), 2-tab Excel review exports, Windows export hygiene,
  and direct tuansieure.online API quota/billing accounting. Use for batch runs, publishing, Excel
  sync, quota audits, or A/B benchmarking.
---

# `pipeline-ops` — Orchestration, Billing, Sheet, CMS & Excel Skill

Load **ONLY** this skill for running batches, syncing Google Sheets/Excel, publishing CMS, verifying API costs (`tuansieure.online`), or debugging OS/git hygiene.

## Permanent Memory (Read FIRST)
- **Ops, Billing & Platform Bug Ledger (`O-01`–`O-08`):** [OPS_CMS_EXCEL_LEDGER.md](../story-video-pipeline/references/OPS_CMS_EXCEL_LEDGER.md)
- **Shared Config (Single Source of Truth):** [config.json](../story-video-pipeline/config.json) (secrets in gitignored `config.local.json`)

## Core Commands
```powershell
.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\batch_runner.py run --count 80 --parallel 32 --compact
.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\pipeline_manager.py start-from-sheet --compact
.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\export_review_excel.py --no-translate
.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\qa_gate.py post-flight --sample 5 --pool 195
.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\qa_gate.py canary --list
.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\qa_gate.py canary --mode text-only
.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\qa_gate.py canary --mode full
.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\test_pipeline_backbone.py
```

## Non-Negotiable Rules & Learning Loop
1. Always bill-verify via `POST https://tuansieure.online/api/usage/check` (`billed = input + 3 × output`).
2. Never overwrite Google Sheet columns `F:U`; keep Excel Column C = **`STT Hook`**.
3. Pass `--compact`; never commit `config.local.json` or `runs/`.
4. **Learning Loop:** Record every new billing/CMS/Sheet/OS trap as `O-XX` in `OPS_CMS_EXCEL_LEDGER.md` + run `test_pipeline_backbone.py`.
