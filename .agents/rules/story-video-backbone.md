# Story-Video Pipeline — Permanent Knowledge Backbone Rule

Whenever working inside `story-video-agent`, load ONLY the relevant domain skill and its permanent ledger so context stays lean and NO API call starts as a blank page:

1. **4 Permanent Ledgers (Source of Truth):**
   - Hook / Script / Frame-0: `.agents/skills/story-video-pipeline/references/HOOK_PLAYBOOK_AND_BUG_LEDGER.md` (+ runtime `hook_tag_rules.json` & `custom_hooks/`)
   - Novel / Blueprint / Audit: `.agents/skills/story-video-pipeline/references/NOVEL_PLAYBOOK_AND_BUG_LEDGER.md` (+ runtime `novel_learned_rules.json` auto-injected into `openai_content.py`)
   - Video Pool / BGM / Post-QA: `.agents/skills/story-video-pipeline/references/VIDEO_PROVIDER_AND_QA_LEDGER.md` (+ `qa_checklist.md`)
   - Batch Ops / Billing / Sheet / CMS / Excel: `.agents/skills/story-video-pipeline/references/OPS_CMS_EXCEL_LEDGER.md`
2. **Use `hook_classifier.py` for ALL new hooks & Sheet tag audits** (classify strictly by the **15-second climax scene**, never opening backstory alone).
3. **Preserve locked production invariants:**
   - **Content & Novel:** All 5 GPT steps use `gpt-6.3-astra` (`high` hook/scripts/bp/audit, `medium` novel), `2,150w/ch` target (`2,000–2,800`, ceiling `2,700`), Python 240-name pool, Hook payoff in Ch 1, 0 fake-outs, runtime `<LEARNED_NOVEL_RULES>` injection.
   - **Video Pool:** `MuseFlows (50w, ~160–187đ, 60s wait-gate) → TopAI SV59 (~304đ) → MiniMax H3 SV33 (1,620đ, 8w, priority rows [72, 132] & caught-in-bed)`. `MGMUSE` drains remaining balance & auto-disables (`-> 0`). `SV58/SV58-HD` dropped; `image_soften_retry_on_policy: false`.
   - **Visual/Audio Locks:** Anti-Wax-Statue Crowd (`4–6` blurred guests), NO 1-person solo man phone call (exempt `COVERT`), Single-Location Parked-Car, Open-Door No-Knock, Knocked-Down One-Knee Bare-Ground, ban `daybed`, far-shoulder outer-deltoid `SHOULDER_TOUCH`, sidechain BGM (`0.11` covert / `0.21` natural / `0.22` `_intense`).
4. **Auto-Close Bug Protocol (Never Wait for Manual Reminder):** Whenever a bug is fixed and verified/confirmed by the user or live test, automatically (a) log/close it in the matching `*_LEDGER.md`, (b) add its rule to the runtime JSON (`novel_learned_rules.json` / `hook_tag_rules.json`) if applicable, (c) add a regression test to `test_pipeline_backbone.py`, and (d) run the test suite to 100% PASS.
5. **QA Release Gates & Circuit Breakers:** Respect `config.json -> circuit_breakers` (`300k` billed token spike, `>4` clip attempts → `quarantine.json`, `<5.0 GB` free disk on export volume, decoupled P1/P2 early-batch breakers excluding `originally_h3_priority`), use `qa_gate.py post-flight --sample 5 --pool 195` after batches, and use `--text-only` / `qa_gate.py canary` after major changes.
6. **Always run the backbone regression test after editing rules, prompts, ledgers, or scripts:**
   `.venv\Scripts\python.exe .agents\skills\story-video-pipeline\scripts\test_pipeline_backbone.py`
7. **Self-Maintenance Skills & Command Cheatsheet:**
   - `/meditate` (`meditate-ledgers`): audit & prune contradictions, stale rules, duplicates, and token bloat across all 4 ledgers, 2 runtime JSONs, `config.json`, prompts, and `SKILL.md` files.
   - `/ruminate` (`ruminate-batch`): mine `batch_latest.json`, `quarantine.json`, `post_flight_latest.md`, and `DATA/logic_audit.json` for missed recurring failure patterns.
   - `"mở bảng lệnh"`: open `COMMANDS_CHEATSHEET.md` at the repo root (Vietnamese quick reference for all Agent triggers, QA gates, and production commands).
