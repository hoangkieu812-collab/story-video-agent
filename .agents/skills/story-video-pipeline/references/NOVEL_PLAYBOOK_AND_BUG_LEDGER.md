# Novel Pipeline — Permanent Knowledge Backbone & Bug Ledger

> **SINGLE SOURCE OF TRUTH FOR SERIALIZED 6–10 CHAPTER NOVELS (NEVER FORGET).**
> Read this document BEFORE editing Blueprint/Novel prompts, tuning model/word budgets, or running `audit-novel`.
> Machine-enforced companion files:
> - Runtime Rule Memory (auto-injected into GPT API calls): [`novel_learned_rules.json`](./novel_learned_rules.json)
> - Engine & Prompts: [`scripts/openai_content.py`](../scripts/openai_content.py)
> - 2-Layer QA Skill: [`audit-novel/SKILL.md`](../../audit-novel/SKILL.md)
> - Automated Regression Tests: [`scripts/test_pipeline_backbone.py`](../scripts/test_pipeline_backbone.py)

---

## 1. Production Model & Budget Policy (Locked — Verified by A/B Test 2027-01-02)

| Step | Model | Reasoning Effort | Target / Notes |
| :--- | :--- | :--- | :--- |
| **Blueprint (`generate-blueprint`)** | `gpt-6.3-astra` | `high` | 6–10 chapters (default `8`), `pov_lock`, `macro_question`, Python 240-name pool (`_sample_blueprint_name_pool`). |
| **Full Novel (`generate-novel`)** | `gpt-6.3-astra` | `medium` | **`2,150 words/ch`** (`chapter_min_words: 2000`, `chapter_max_words: 2800`, hard ceiling `2,700w`). |
| **Audit (`audit-novel`)** | `gpt-6.3-astra` | `high` | Layer-1 Python Forensics (0 token) + Layer-2 10-Pillar Seam Audit (`--auto-fix` optional). |

### Empirical A/B Benchmark Summary (8 Completed Stories, Direct `tuansieure.online` Billing)
- **GPT (`gpt-6.3-astra`, n=5):** Avg **11m 53s**, **143,797 billed tokens** (`30.6k in + 37.7k out × 3`), **22,694 words**, Logic **7.0/10**, Retention **4.41 ★ / 5**, Overall **8.08/10**, **5/5** endings resolved, **0** fake-outs, **0** token spikes.
- **Claude (`claude-sonnet-5-5`, n=3):** Avg **13m 06s** (11m 10s excluding `08_580_claude` Blueprint spike), **158,498 billed tokens** (`08_580_claude` hit **22,696 out tokens / 411s** on Blueprint `high`), **19,400 words** (best length control at 2,425w/ch), but Logic **5.5/10** (**3/3 FAIL**), Overall **7.07/10**, 1 unresolved ending (`07_532_claude`).
- **Retention Upgrade Impact (Old 80-ch Audit → New 8-story A/B):**
  - Hook Payoff in Ch 1: **50% → 100%**.
  - Fake-out Cliffhangers: **3/8 stories → 0/8 (0/56 seams)**.
  - POV Flips / Sleepy Endings / `<30%` Dialogue Walls: **0/64 chapters**.
  - Avg Chapter Retention Score: **2.64 ★ → 4.31 ★ (+63%)**.

---

## 2. Master Novel Bug Ledger (`N-01`–`N-12`)

| ID | Defect Discovered | Real Example(s) | Root Cause | Permanent Fix |
| :-: | :--- | :--- | :--- | :--- |
| **N-01** | **Hook payoff delayed into Ch 2–4 (60% of old novels)** | `#127` Ch 3 (`9,556w`), `#487` Ch 4 (`13,643w`), `#580` Ch 4 (`12,557w`), `#1371` Ch 4 (`11,761w`) | Old Blueprint had no Hook timing lock or `arc_role` | `_build_blueprint_prompt` + `cmd_generate_novel`: Ch 1 reaches `<HOOK>` by 55–65%, advances **past** `<HOOK>` in final 35–45%. Verified **8/8** in Ch 1. |
| **N-02** | **Fake-out / bait-and-switch cliffhangers (40% of old novels)** | `#331` Ch 7→8 (spam pharmacy text), `#487` Ch 7→8 (`under review`), `#866` Ch 4→5 (delivery van), `#1371` Ch 4→5 (silenced phone) | Generic `"end on a hook"` with static `ending_state` forced fake last-line teasers | `next_chapter_payoff_contract` + `<PRIOR_PAYOFF_CONTRACT>` + `audit-novel` Pillar 7. Verified **0/56** fake-out seams. |
| **N-03** | **Sleepy / Monday / bureaucratic chapter endings** | `#580` Ch 1 (fell asleep), `#341` Ch 6 (turned off light), `#425` Ch 5 (call center M–F voicemail) | Static `ending_state` + missing negative constraints | Hard bans in Blueprint/Novel prompts + `_SLEEPY_OR_BUREAUCRATIC_END_RE` in Layer-1 forensics. |
| **N-04** | **Premature antagonist defeat in Ch 5–6** | `#341` Ch 7, `#290` Ch 7, `#580` Ch 5/7, `#866` Ch 7 | No escalation curve separating Act 2b counterattack from Ch N finale | Explicit `MIDPOINT_REVERSAL` (`floor(N/2)`), `COUNTERATTACK`, `ALL_IS_LOST`, `PENULTIMATE_CLIMAX`, `FINALE_RESOLUTION` roles. |
| **N-05** | **Chapter length bloat (96.2% old chapters >2,800w)** | Old avg `3,264w/ch` (max `4,345w` `#290` Ch 1); new GPT @ `2,350` target still averaged `2,837w/ch` | LLMs overshoot prose targets by ~15–20% | Lowered `config.json` `novel_chapter_target_words` to **`2150`**, `chapter_min_words` to **`2000`**, `HARD CEILING 2,700w`. |
| **N-06** | **Abrupt 1st→3rd POV flip mid-novel** | `#580` Ch 2 (`"Claire Bennett Mercer learned..."`) | No `pov_lock` field in Blueprint or Novel prompt | `pov_lock` in `bible_compact` + `_extract_narration_first_person_ratio()` in Layer-1 audit. |
| **N-07** | **Verbatim opening copy-paste across seams** | Old `#290` Ch 2 & Ch 4; new `01_341_gpt` Ch 3, `05_425_gpt` Ch 5, `07_532_claude` Ch 5 | Passing `<PREVIOUS_CHAPTER_ENDING>` made models echo final sentences | Explicit anti-repeat rule + 8-gram & sentence overlap detector in Layer-1 forensics (`copy_paste_opening`). |
| **N-08** | **Blueprint name monotony (`Daniel`/`Claire` → `Mercer`/`Tessa`)** | 200 unique hooks: `Daniel` 31→135 (+105 invented by Blueprint!), `Claire` 19→70 (+51); negative prompt alone shifted LLM to `Mercer` (7/8) & `Tessa` (4/8) | Negative phrasing alone shifts LLMs to a new attractor cluster | **Step A (Done):** `_sample_blueprint_name_pool()` picks 6M + 6F + 6 surnames per `story_id` from 240 curated cliché-free names (`<ASSIGNED_NEW_CHARACTER_NAME_POOL>`). |
| **N-09** | **Clock / travel-time contradictions & 2-min action packing** | `01_341_gpt` Ch 5 (packed 5 scenes in 2 mins), `02_127_gpt` (50-min drive vs 20-min ultimatum), `08_580_claude` (Ch 6 opened 13 min before Ch 5) | Blueprint & chapter turns didn't enforce monotonic clock math | Added `N-04`, `N-08`, and `A-01` to [`novel_learned_rules.json`](./novel_learned_rules.json) (auto-injected into all future calls). |
| **N-10** | **Secondary name drift & inaccurate US legal terms** | `06_487_claude` (sister `Dana` → `Leah` in Ch 7; unilateral Ohio dissolution petition) | Claude drifted on long-context tracking without inline rule reminder | Added `N-05`, `N-06`, `A-02`, `A-03` to `novel_learned_rules.json` + standardized production on `gpt-6.3-astra`. |
| **N-11** | **Dialogue saturation stripping grounding (`>80%` dialogue)** | `04_331_gpt` (82.3%), `05_425_gpt` (81.5%), `02_127_gpt` Ch 7 (88.4%) | Pushing `"45-70% dialogue"` without warning against talking-head saturation | Added `N-10` & `A-06` to `novel_learned_rules.json`. |
| **N-12** | **Retroactive recording lines & unresolved finale claims** | `07_532_claude` (Ch 8 replayed unrecorded line; loan claim left as `"intention"`, `ending_resolved=False`) | Final chapter summarized intent instead of executing resolution | Added `N-13` & `A-04` to `novel_learned_rules.json`. |

---

## 3. How to Record a New Novel Lesson (Closing the Learning Loop)
1. When `audit-novel` or human reading discovers a repeatable defect:
   - Add a **short, imperative rule** to [`novel_learned_rules.json`](./novel_learned_rules.json) (`blueprint_rules`, `chapter_rules`, or `audit_watch_rules`) — takes effect **immediately on the next API call**.
   - Log the full example, root cause, and fix as **`N-XX`** in this ledger.
   - If deterministically checkable, add a Python guard to `_run_deterministic_novel_checks()` in `openai_content.py`.
2. Run `.venv\Scripts\python.exe .agents\skills\story-video-pipeline\scripts\test_pipeline_backbone.py` to confirm zero regressions.
