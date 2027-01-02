# Pipeline Operations, API Billing, Sheet, CMS & Excel — Permanent Ledger

> **SINGLE SOURCE OF TRUTH FOR ORCHESTRATION, QUOTAS, GOOGLE SHEETS, CMS, EXCEL & OS QUIRKS.**
> Companion scripts:
> - [`batch_runner.py`](../scripts/batch_runner.py)
> - [`pipeline_manager.py`](../scripts/pipeline_manager.py)
> - [`cms_publisher.py`](../scripts/cms_publisher.py)
> - [`export_review_excel.py`](../scripts/export_review_excel.py)
> - [`openai_content.py`](../scripts/openai_content.py)

---

## 1. Operational Invariants (Locked)

- **Export Directory Convention:** `G:\VIDEO AI\<N>.<DDMMHHmm>-<hookSTT>-part 1` (renames to `-part 2` at `10/10` videos).
  - Root deliverables: `<N>.hook.txt`, `<N>.<TITLE>.txt`, `<N>.link.txt`, `01.<MODEL>.mp4`..`10.<MODEL>.mp4`.
  - Technical artifacts live in `DATA/` (`scripts/`, `images/`, `videos_raw/`, `state.json`, `blueprint.json`, `rolling_facts.txt`, `logic_audit.json`, `check.txt`, `api_usage.json`, `review_vi.json`).
- **Google Sheet (`Content AI`):** Reads per-tag columns `I:T`; skips `SKIP_HOOK = X` or `ĐÁNH GIÁ HOOK ∈ {TẠM DỪNG, CẦN SỬA}`; **NEVER overwrites columns `F:U`**.
- **Master Review Excel:** Split 200-story 2-tab workbooks (`EN - Bản gốc` & `VI - Tiếng Việt`) synced periodically (`excel_sync_every_n_stories: 10`) to avoid rewrite contention. Column C is permanently **`STT Hook`** (synced with folder suffix).
- **CMS Publishing (`htc1.danhngon.pro`):** Playwright headless publisher, `content_mode: "chapter"`, `prefix_slug_with_story_number: true`.
- **Token Hygiene:** Always pass `--compact`; never read long `.txt` story files into agent context unless debugging a failure. Always run Python via `.venv\Scripts\python.exe`.
- **Secret Hygiene:** `config.local.json` and `runs/` are strictly gitignored — verify `git diff --cached --name-only` before every commit/push.

---

## 2. Ops, Billing & Platform Bug Ledger (`O-01`–`O-08`)

| ID | Defect / Trap Discovered | Real Evidence | Permanent Rule / Fix |
| :-: | :--- | :--- | :--- |
| **O-01** | **Gateway `3×` output token multiplier misread as 1×** | `tuansieure.online/api/usage/check` bills **`input + 3 × output`** (`output_multiplier: 3`). A story with `30k in + 38k out` bills **`~144k` tokens**, not `68k`. | Always verify real cost via `POST /api/usage/check` (`token_used`, `input_tokens_total`, `output_tokens_total`), not naive `in+out`. |
| **O-02** | **Claude `effort=high` Blueprint thinking spike** | `08_580_claude` burned **22,696 output tokens / 411.3s** (`~68k` billed tokens) on ONE Blueprint call. | Never use `effort=high` for Claude Blueprints; production uses **`gpt-6.3-astra`** (`high` BP/Audit, `medium` Novel). |
| **O-03** | **Cross-key failover contaminated A/B quota tests** | `call_responses_api` appended all pool keys even when given 1 key. | Added `--key-index` + `_select_keys_with_override()` so single-element key rings stay pinned during exact accounting runs. |
| **O-04** | **Excel Column C mismatch (`Row Sheet` vs folder suffix)** | Column C showed Google Sheet row instead of `hookSTT` suffix in folder name (`#44`). | `export_review_excel.py` permanently sets Column C = **`STT Hook`** (regression-tested in `test_pipeline_backbone.py`). |
| **O-05** | **Windows Explorer folder rename `PermissionError`** | Open preview/Explorer handle blocked `-part 1 → -part 2` rename. | `safe_rename_dir()` in `pipeline_manager.py` retries with backoff and emits explicit warning instead of crashing batch. |
| **O-06** | **PowerShell `python` vs `.venv` missing `requests`** | System `python` lacked `requests`/`playwright`, causing `ModuleNotFoundError`. | Always invoke `G:\AntiGravity\story-video-agent\.venv\Scripts\python.exe`. |
| **O-07** | **A/B tests overwriting live `G:\VIDEO AI\` or `manifest.json`** | Running test rewrites via `--story-id` mutated production exports. | Added standalone `--story-dir` + `_assemble_standalone_story()` in `openai_content.py` (never touches `G:\VIDEO AI\` or `manifest.json`). |
| **O-08** | **SSE proxy `previous_response_id` HTTP 400** | Stateless gateways reject `previous_response_id` on multi-turn calls. | `call_responses_api` automatically falls back to full `input` history on HTTP 400 and streams SSE (anti-524). |
| **O-09** | **Full `G:` disk (`0.00 GB` free) truncated `batch_runner.py` to 0 bytes** | In-place rewrite during zero free space on `G:` emptied file (recovered from Git HEAD `65ea5c1`). | Added `min_free_disk_gb: 5.0` circuit breaker (`_check_export_disk_free_gb()`) in `batch_runner.py` to pause new story claims before disk fills. |

---

## 3. How to Record & Auto-Close a New Operational Lesson
1. Document any new billing, Sheet, CMS, Excel, Playwright, or Windows trap as **`O-XX`** here.
2. Add config/code guardrails to `config.json`, `pipeline_manager.py`, or `batch_runner.py`.
3. Add a regression test to `test_pipeline_backbone.py` and auto-close once verified (no manual user reminder required).
