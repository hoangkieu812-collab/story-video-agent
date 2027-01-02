---
name: ruminate-batch
description: >-
  Use this skill whenever the user invokes /ruminate, "chạy ruminate", "đào lại lịch sử",
  "phân tích log batch", or asks to mine past batch runs, quarantine logs, post-flight reports,
  or logic audits for missed recurring failure patterns and new lessons.
---

# Ruminate Batch — Mine Execution Logs for Missed Failure Patterns

Goal: Turn silent, recurring production friction across large batches (e.g., 195-story runs) into concrete, deduplicated upgrades for ledgers, runtime JSONs, validators, and regression tests — **without dumping raw story text into context**.

## 1. Token-Safe Log Sources
**NEVER** read full `hook.txt`, `full_story.txt`, or raw novel chapters into agent context. Read only structured telemetry aggregated via a small read-only `.venv\Scripts\python.exe` script or targeted file reads:
- `runs/story_pipeline/batch_latest.json` (plus any recent batch JSON snapshots in `runs/story_pipeline/`)
- `runs/story_pipeline/quarantine.json` (clips isolated after `> 4` attempts)
- `runs/story_pipeline/post_flight_latest.md` (5/195 post-flight QA report)
- Compact per-story telemetry under `G:\VIDEO AI\` (read-only aggregation):
  - `DATA/check.txt`
  - `DATA/logic_audit.json`
  - `DATA/state.json`
  - `DATA/gpt_models.txt`
- Optional (only when the user explicitly asks to mine past chat corrections): conversation `transcript.jsonl`.

## 2. 5-Axis Pattern Mining
Aggregate and inspect counts across all 5 axes:
1. **Quarantine & Retry Clusters:** Group by hook STT, hook tag, video provider, and error signature. Flag any pattern appearing `>= 2` times.
2. **Recurring Novel Audit Triggers (`logic_audit.json`):** Track repeated failures on Hook Payoff in Ch 1, cliffhanger rotation/fake-outs, `2,700w` ceiling overruns, cliché character names, and POV/continuity drift.
3. **Token / Cost / Latency Outliers:** Flag stories approaching or breaching `300,000` billed tokens, or single calls exceeding `18,000` output tokens.
4. **Unexpected H3 `SV33` Spillover (`1.620đ/clip`):** Separate `originally_h3_priority` hooks from non-priority hooks that fell through to H3; flag any tag/row causing avoidable H3 spend.
5. **Ops / Sheet / CMS / Disk Friction:** Flag recurring Google Sheet sync errors, Playwright CMS timeouts, Excel lock errors, or free-disk warnings (`< 5.0 GB`).

## 3. Deduplicate Against Existing Ledgers
Cross-check every candidate pattern against the 4 permanent ledgers (`HOOK_PLAYBOOK_AND_BUG_LEDGER.md`, `NOVEL_PLAYBOOK_AND_BUG_LEDGER.md`, `VIDEO_PROVIDER_AND_QA_LEDGER.md`, `OPS_CMS_EXCEL_LEDGER.md`) and 2 runtime JSONs (`novel_learned_rules.json`, `hook_tag_rules.json`).
Surface ONLY:
- **Mẫu lỗi mới** (not yet logged or guarded), or
- **Lỗi tái phát** (previously marked fixed/closed, yet reappearing in recent logs).

## 4. Proposal & Auto-Close Path
Present a concise Vietnamese findings table ranked by impact/cost:

| Tần suất | Mẫu lỗi phát hiện | Rủi ro / Chi phí | Đề xuất nâng cấp (Ledger / JSON / Validator / Test) |
| :--- | :--- | :--- | :--- |

Once the user approves a finding, apply it through the **Auto-Close Bug Protocol** defined in `.agents/rules/story-video-backbone.md`:
1. Log/update in the matching `*_LEDGER.md`
2. Add the runtime rule to `novel_learned_rules.json` or `hook_tag_rules.json` (if applicable)
3. Add a regression assertion in `test_pipeline_backbone.py`
4. Run `.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\test_pipeline_backbone.py` and verify **100% PASS**.
