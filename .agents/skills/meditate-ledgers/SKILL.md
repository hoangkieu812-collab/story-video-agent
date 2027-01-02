---
name: meditate-ledgers
description: >-
  Use this skill whenever the user invokes /meditate, "chạy meditate", "kiểm toán sổ cái",
  "cắt tỉa mâu thuẫn", or asks to audit, deduplicate, or prune stale/conflicting rules across
  story-video-agent ledgers, runtime JSONs, prompts, skills, and config.json.
---

# Meditate Ledgers — Audit, Deduplicate & Prune Contradictions

Goal: Keep `story-video-agent`'s permanent memory lean, contradiction-free, and synchronized with locked production code (`config.json` + scripts + tests). Always audit **read-only first**, report findings concisely in Vietnamese, and prune/update only after user confirmation (unless the user explicitly asks to auto-apply).

## 1. Audit Scope (Read-Only First)
Inspect these sources of truth:
- `.agents/rules/story-video-backbone.md`
- `.agents/skills/story-video-pipeline/config.json`
- The 4 permanent ledgers under `.agents/skills/story-video-pipeline/references/`:
  - `HOOK_PLAYBOOK_AND_BUG_LEDGER.md`
  - `NOVEL_PLAYBOOK_AND_BUG_LEDGER.md`
  - `VIDEO_PROVIDER_AND_QA_LEDGER.md`
  - `OPS_CMS_EXCEL_LEDGER.md`
- The 2 runtime rule JSONs:
  - `.agents/skills/story-video-pipeline/references/novel_learned_rules.json`
  - `.agents/skills/story-video-pipeline/references/hook_tag_rules.json`
- Supporting prompts & docs:
  - `.agents/skills/story-video-pipeline/references/qa_checklist.md`
  - `.agents/skills/story-video-pipeline/references/prompt_story_and_hook.md`
  - `.agents/skills/story-video-pipeline/references/prompt_video_15s.md`
  - `README.md`
  - `COMMANDS_CHEATSHEET.md`
- All `SKILL.md` files under `.agents/skills/*/SKILL.md`

## 2. 5-Check Contradiction & Staleness Matrix
1. **Dropped / Superseded Tech Drift (Active Instructions Only):**
   - Flag *active* instructions (NOT historical changelog entries) that still reference:
     - Dropped `SV58` / `SV58-HD` as active fallback tiers
     - `image_soften_retry_on_policy: true` (must be `false`)
     - Old `Claude` default for novel/blueprint (locked to `gpt-6.3-astra`)
     - Old `2,300w` target (locked to `2,150w`, floor `2,000`, ceiling `2,700`)
     - Old `--mgmuse-workers 12 --topai-workers 8` as primary pool (now `MuseFlows 50w` priority 1, `MGMUSE` wallet-drain only, `SV59` step 2, `H3 SV33` step 3)
2. **Config-vs-Doc Mismatch:**
   - Verify docs match `config.json`:
     - `circuit_breakers`: `max_billed_tokens_per_story: 300000`, `max_single_call_output_tokens: 18000`, `max_attempts_per_clip: 4`, `min_free_disk_gb: 5.0`, `post_flight_default_pool: 195`, `post_flight_default_sample: 5`
     - `h3_priority_rows: [72, 132]`
     - `novel_chapter_target_words: 2150`
3. **Cross-Ledger & Runtime JSON Conflicts / Duplicates:**
   - Compare `HOOK_PLAYBOOK_AND_BUG_LEDGER.md` ↔ `hook_tag_rules.json` ↔ `references/custom_hooks/row_*.md`
   - Compare `NOVEL_PLAYBOOK_AND_BUG_LEDGER.md` ↔ `novel_learned_rules.json`
   - Flag duplicate bug IDs, conflicting wording (e.g., `PHONE_CALL` vs `COVERT` exemption), or rules fixed in prose without being reflected in runtime JSON.
4. **Token Bloat Check:**
   - Flag any `SKILL.md` exceeding **150 lines** or any bloated section inside `.agents/rules/story-video-backbone.md`.
   - Recommend moving bulky reference tables into `references/` to preserve progressive disclosure.
5. **Promotion Candidates (Prose → Code/Test):**
   - Identify recurring prose-only rules in the 4 ledgers that are ready to be promoted into `novel_learned_rules.json`, `hook_tag_rules.json`, `validators.py`, or `test_pipeline_backbone.py`.

## 3. Report & Confirm
Present a concise Vietnamese summary table:

| Mục | File | Loại vấn đề | Đề xuất xử lý |
| :--- | :--- | :--- | :--- |

Categorize each finding cleanly (`Mâu thuẫn` / `Lỗi thời` / `Trùng lặp` / `Phình token` / `Nên nâng cấp thành code/test`). Wait for confirmation before pruning or rewriting major rules unless the user explicitly asked to apply fixes immediately.

## 4. Mandatory Verification Gate
After applying any edits, always run:
```powershell
.\.venv\Scripts\python.exe .\.agents\skills\story-video-pipeline\scripts\test_pipeline_backbone.py
```
Confirm **100% PASS** before finishing.
