"""QA Release Gate CLI: Post-Flight random sampling (default 5/195) & Scoped Canary runner.

Usage:
  .venv\\Scripts\\python.exe .agents\\skills\\story-video-pipeline\\scripts\\qa_gate.py post-flight --sample 5 --pool 195
  .venv\\Scripts\\python.exe .agents\\skills\\story-video-pipeline\\scripts\\qa_gate.py post-flight --sample 5 --pool 195 --run-audit
  .venv\\Scripts\\python.exe .agents\\skills\\story-video-pipeline\\scripts\\qa_gate.py canary --mode text-only --source-dirs "<d1>" "<d2>"
  .venv\\Scripts\\python.exe .agents\\skills\\story-video-pipeline\\scripts\\qa_gate.py canary --mode full --rows 71 105 120 132 173
"""

from __future__ import annotations

import argparse
import json
import random
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import requests

SCRIPT_DIR = Path(__file__).resolve().parent
REFS_DIR = SCRIPT_DIR.parent / "references"
CANARY_DIR = REFS_DIR / "canary_hooks"
CANARY_MANIFEST = CANARY_DIR / "manifest.json"
sys.path.insert(0, str(SCRIPT_DIR))
import openai_content as oc  # noqa: E402
import pipeline_manager as pm  # noqa: E402

USAGE_URL = "https://tuansieure.online/api/usage/check"


def _load_canary_manifest() -> list[dict[str, Any]]:
    """Load the 5 Golden Canary hook definitions from references/canary_hooks/manifest.json."""
    if not CANARY_MANIFEST.exists():
        return []
    try:
        data = json.loads(CANARY_MANIFEST.read_text(encoding="utf-8"))
        hooks = data.get("hooks") if isinstance(data, dict) else []
        return [h for h in (hooks or []) if isinstance(h, dict)]
    except Exception:
        return []


def _extract_story_num(folder_name: str) -> int:
    m = re.match(r"^(\d+)\.", folder_name)
    return int(m.group(1)) if m else -1


def _collect_completed_stories(base_dir: Path, pool_size: int) -> list[Path]:
    found: list[tuple[int, float, Path]] = []
    for p in base_dir.iterdir():
        if not p.is_dir():
            continue
        data_dir = p / "DATA"
        if (data_dir / "full_story.txt").exists():
            num = _extract_story_num(p.name)
            try:
                mtime = p.stat().st_mtime
            except Exception:
                mtime = 0.0
            found.append((num, mtime, p))
    # Sort newest story numbers / mtimes first and keep top `pool_size`
    found.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return [x[2] for x in found[: max(1, pool_size)]]


def _check_provider_health(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """Read-only quota & 24h error-rate summary across configured GPT keys (never prints raw keys)."""
    out: list[dict[str, Any]] = []
    try:
        keys = oc.load_openai_api_keys()
    except Exception:
        return out
    for idx, k in enumerate(keys[:9]):
        try:
            r = requests.post(USAGE_URL, json={"api_key": k}, timeout=10)
            if r.status_code == 200:
                ki = r.json().get("key", {}) or {}
                s24 = ki.get("stats_24h", {}) or {}
                out.append({
                    "key_index": idx,
                    "prefix": ki.get("key_prefix"),
                    "status": ki.get("status"),
                    "remaining_short": ki.get("remaining_tokens_short"),
                    "remaining_tokens": ki.get("remaining_tokens"),
                    "requests_24h": s24.get("requests"),
                    "success_rate_24h": s24.get("success_rate"),
                    "error_count_24h": s24.get("error_count"),
                })
        except Exception as exc:
            out.append({"key_index": idx, "status": "check_error", "error": str(exc)[:120]})
    return out


def cmd_post_flight(args: argparse.Namespace) -> int:
    cfg = pm.load_config()
    cb_cfg = cfg.get("circuit_breakers", {}) or {}
    val_cfg = cfg.get("validation", {}) or {}
    runs_dir = pm.get_runs_dir(cfg)
    base_dir = pm.get_video_ai_base_dir(cfg)

    pool_size = int(args.pool or cb_cfg.get("post_flight_default_pool", 195))
    sample_size = int(args.sample or cb_cfg.get("post_flight_default_sample", 5))
    ch_min = int(val_cfg.get("chapter_min_words", 2000))
    ch_max = int(val_cfg.get("chapter_max_words", 2800))

    pool = _collect_completed_stories(base_dir, pool_size)
    if not pool:
        print(json.dumps({"ok": False, "error": f"No completed stories found in {base_dir}"}))
        return 1

    seed_val = args.seed if args.seed is not None else int(time.time())
    rng = random.Random(seed_val)
    picked = rng.sample(pool, min(sample_size, len(pool)))
    picked.sort(key=lambda p: _extract_story_num(p.name))

    disk = shutil.disk_usage(base_dir)
    disk_free_gb = round(disk.free / (1024 ** 3), 2)
    disk_ok = disk_free_gb >= float(cb_cfg.get("min_free_disk_gb", 5.0))

    stories_report: list[dict[str, Any]] = []
    for p in picked:
        data_dir = p / "DATA"
        full_txt = (data_dir / "full_story.txt").read_text(encoding="utf-8", errors="replace").strip()
        bp_obj: dict[str, Any] = {}
        bp_path = data_dir / "blueprint.json"
        if bp_path.exists():
            try:
                bp_obj = json.loads(bp_path.read_text(encoding="utf-8", errors="replace"))
            except Exception:
                bp_obj = {}

        det = oc._run_deterministic_novel_checks(full_txt, bp_obj, ch_min=ch_min, ch_max=ch_max)

        # Optional live LLM audit
        audit_verdict = None
        audit_overall = None
        hook_payoff_ch = None
        if args.run_audit:
            proc = subprocess.run(
                [sys.executable, str(SCRIPT_DIR / "openai_content.py"), "audit-novel", "--story-dir", str(data_dir)],
                capture_output=True, text=True, encoding="utf-8",
            )
            if proc.returncode == 0:
                for ln in reversed(proc.stdout.splitlines()):
                    try:
                        la = json.loads(ln.strip())
                        a = la.get("audit", {})
                        audit_verdict = a.get("verdict")
                        audit_overall = (a.get("scores") or {}).get("overall")
                        hook_payoff_ch = a.get("hook_payoff_chapter")
                        break
                    except Exception:
                        continue
        elif (data_dir / "logic_audit.json").exists():
            try:
                la = json.loads((data_dir / "logic_audit.json").read_text(encoding="utf-8", errors="replace"))
                a = la.get("audit", {}) or {}
                audit_verdict = a.get("verdict")
                audit_overall = (a.get("scores") or {}).get("overall")
                hook_payoff_ch = a.get("hook_payoff_chapter")
            except Exception:
                pass

        # Video check at story root
        mp4s = sorted(p.glob("*.mp4"))
        low_mb = [m.name for m in mp4s if m.stat().st_size < 5.0 * 1024 * 1024]

        # Local estimated billed tokens
        est_billed = 0
        if (data_dir / "api_usage.json").exists():
            try:
                calls = json.loads((data_dir / "api_usage.json").read_text(encoding="utf-8", errors="replace"))
                if isinstance(calls, list):
                    est_billed = sum(int(c.get("input_tokens") or 0) + 3 * int(c.get("output_tokens") or 0) for c in calls)
            except Exception:
                est_billed = 0

        stories_report.append({
            "folder": p.name,
            "path": str(p),
            "title": bp_obj.get("title"),
            "chapters": det.get("chapters_count"),
            "total_words": det.get("total_words"),
            "avg_words_per_ch": det.get("avg_words_per_chapter"),
            "avg_dialogue_pct": det.get("avg_dialogue_pct"),
            "det_high_flags": det.get("high_flags_count"),
            "det_med_flags": det.get("medium_flags_count"),
            "det_flag_categories": sorted({f.get("category", "") for f in (det.get("flags") or [])}),
            "audit_verdict": audit_verdict,
            "audit_overall": audit_overall,
            "hook_payoff_chapter": hook_payoff_ch,
            "mp4_count": len(mp4s),
            "low_mb_mp4s": low_mb,
            "est_billed_tokens": est_billed,
            "over_300k_token_breaker": est_billed > int(cb_cfg.get("max_billed_tokens_per_story", 300000)),
        })

    api_health = [] if args.no_api_health else _check_provider_health(cfg)
    report = {
        "ok": True,
        "generated_at": pm.now_iso(),
        "base_dir": str(base_dir),
        "pool_size": len(pool),
        "sample_size": len(stories_report),
        "seed": seed_val,
        "disk_free_gb": disk_free_gb,
        "disk_ok": disk_ok,
        "stories": stories_report,
        "gpt_keys_health": api_health,
    }

    out_json = runs_dir / "post_flight_latest.json"
    out_md = runs_dir / "post_flight_latest.md"
    out_json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    md_lines = [
        f"# Post-Flight QA Report ({len(stories_report)}/{len(pool)} random sample)",
        f"- Generated: `{report['generated_at']}` | Seed: `{seed_val}` | Disk free (`G:`): **`{disk_free_gb} GB`** (`ok={disk_ok}`)",
        "",
        "| Story | Ch | Avg w/ch | Dlg % | Det Flags (H/M) | Audit | Hook Ch | MP4 (LowMB) | Est Billed Tok |",
        "| :--- | :-: | :-: | :-: | :-: | :-: | :-: | :-: | :-: |",
    ]
    for s in stories_report:
        md_lines.append(
            f"| `{s['folder']}` | {s['chapters']} | {s['avg_words_per_ch']} | {s['avg_dialogue_pct']}% | "
            f"{s['det_high_flags']}/{s['det_med_flags']} | {s['audit_verdict'] or '-'} ({s['audit_overall'] or '-'}) | "
            f"{s['hook_payoff_chapter'] or '-'} | {s['mp4_count']}/10 ({len(s['low_mb_mp4s'])}) | {s['est_billed_tokens']:,} |"
        )
    if api_health:
        md_lines.extend(["", "## GPT Key Pool Health (`tuansieure.online`)"])
        for h in api_health:
            md_lines.append(
                f"- Key[{h['key_index']}] `{h.get('prefix')}`: rem=**{h.get('remaining_short')}**, "
                f"24h req={h.get('requests_24h')}, ok={h.get('success_rate_24h')}%, err={h.get('error_count_24h')}"
            )
    out_md.write_text("\n".join(md_lines) + "\n", encoding="utf-8")

    print(json.dumps({
        "ok": True,
        "report_json": str(out_json),
        "report_md": str(out_md),
        "disk_free_gb": disk_free_gb,
        "pool_size": len(pool),
        "sample_size": len(stories_report),
        "high_det_stories": sum(1 for s in stories_report if s["det_high_flags"] > 0),
        "low_mb_total": sum(len(s["low_mb_mp4s"]) for s in stories_report),
        "incomplete_mp4_stories": sum(1 for s in stories_report if s["mp4_count"] < 10),
        "token_breaker_hits": sum(1 for s in stories_report if s["over_300k_token_breaker"]),
    }, ensure_ascii=False, indent=2))
    return 0


def cmd_canary(args: argparse.Namespace) -> int:
    cfg = pm.load_config()
    runs_dir = pm.get_runs_dir(cfg)
    manifest_hooks = _load_canary_manifest()

    if getattr(args, "list", False):
        print(f"Golden Canary Hooks ({len(manifest_hooks)} entries) — {CANARY_MANIFEST}")
        print("-" * 88)
        for h in manifest_hooks:
            d = CANARY_DIR / str(h.get("dir") or "")
            ok_files = (d / "opening.txt").exists() and (d / "hook.txt").exists()
            print(
                f"  [{h.get('index')}] Row {h.get('row')} / Hook #{h.get('hook_stt')} | {h.get('archetype')} | "
                f"tags={','.join(h.get('tags') or [])} | files_ok={ok_files}"
            )
            print(f"      tests: {h.get('what_it_tests')}")
        return 0

    only_set = {int(x) for x in (args.only or [])} if getattr(args, "only", None) else None
    selected_hooks = [h for h in manifest_hooks if (only_set is None or int(h.get("index") or 0) in only_set)]
    mode = str(args.mode).lower()

    if mode == "full":
        rows = [int(r) for r in args.rows] if args.rows else [int(h["row"]) for h in selected_hooks if h.get("row")]
        if not rows:
            print(json.dumps({"ok": False, "error": "No rows resolved for --mode full."}))
            return 1
        cmd = [
            sys.executable,
            str(SCRIPT_DIR / "batch_runner.py"),
            "run",
            "--rows",
            ",".join(str(r) for r in rows),
            "--compact",
        ]
        if args.publish:
            cmd.append("--publish")
        proc = subprocess.run(cmd)
        return proc.returncode

    # mode == "text-only": isolated 0d image/video dry-run (Blueprint + Novel + Audit)
    if args.source_dirs:
        src_dirs = [Path(d) for d in args.source_dirs]
    else:
        src_dirs = [CANARY_DIR / str(h["dir"]) for h in selected_hooks if h.get("dir")]
    if not src_dirs:
        print(json.dumps({
            "ok": False,
            "error": "No canary hooks found. Check references/canary_hooks/manifest.json or pass --source-dirs.",
        }, ensure_ascii=False, indent=2))
        return 1

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    canary_root = runs_dir / "canary_gate" / stamp
    canary_root.mkdir(parents=True, exist_ok=True)
    summary: list[dict[str, Any]] = []

    for i, src in enumerate(src_dirs, 1):
        data_src = src / "DATA" if (src / "DATA").exists() else src
        dst = canary_root / f"canary_{i:02d}_{src.name[:24]}"
        dst.mkdir(parents=True, exist_ok=True)
        for fn in ("opening.txt", "hook.txt"):
            if (data_src / fn).exists():
                shutil.copy2(data_src / fn, dst / fn)

        bp_p = subprocess.run([sys.executable, str(SCRIPT_DIR / "openai_content.py"), "generate-blueprint", "--story-dir", str(dst)], capture_output=True, text=True, encoding="utf-8")
        nv_p = subprocess.run([sys.executable, str(SCRIPT_DIR / "openai_content.py"), "generate-novel", "--story-dir", str(dst)], capture_output=True, text=True, encoding="utf-8")
        au_p = subprocess.run([sys.executable, str(SCRIPT_DIR / "openai_content.py"), "audit-novel", "--story-dir", str(dst)], capture_output=True, text=True, encoding="utf-8")

        verdict = "ERROR"
        overall = None
        if (dst / "logic_audit.json").exists():
            try:
                la = json.loads((dst / "logic_audit.json").read_text(encoding="utf-8"))
                verdict = str((la.get("audit") or {}).get("verdict") or "UNKNOWN")
                overall = ((la.get("audit") or {}).get("scores") or {}).get("overall")
            except Exception:
                pass
        tb = oc._check_story_token_budget(cfg, dst)
        summary.append({
            "canary": dst.name,
            "bp_ok": bp_p.returncode == 0,
            "novel_ok": nv_p.returncode == 0,
            "audit_verdict": verdict,
            "audit_overall": overall,
            "est_billed_tokens": tb["estimated_billed_tokens"],
            "token_breaker_tripped": tb["tripped"],
        })

    out_path = canary_root / "canary_summary.json"
    out_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    all_ok = all(s["bp_ok"] and s["novel_ok"] and s["audit_verdict"] != "FAIL" and not s["token_breaker_tripped"] for s in summary)
    print(json.dumps({"ok": all_ok, "canary_dir": str(canary_root), "summary_path": str(out_path), "results": summary}, ensure_ascii=False, indent=2))
    return 0 if all_ok else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="QA Release Gate (Post-Flight 5/195 & Scoped Canary)")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_pf = sub.add_parser("post-flight", help="Randomly audit N/M latest completed stories in VIDEO AI (default 5/195)")
    p_pf.add_argument("--sample", type=int, default=None, help="Sample size (default from config: 5)")
    p_pf.add_argument("--pool", type=int, default=None, help="Pool of latest stories (default from config: 195)")
    p_pf.add_argument("--seed", type=int, default=None, help="Optional random seed for reproducible sampling")
    p_pf.add_argument("--run-audit", action="store_true", help="Run live LLM audit-novel on each sampled story")
    p_pf.add_argument("--no-api-health", action="store_true", help="Skip read-only tuansieure.online key health check")
    p_pf.set_defaults(func=cmd_post_flight)

    p_c = sub.add_parser("canary", help="Run Scoped Canary gate (--mode text-only or --mode full)")
    p_c.add_argument("--list", action="store_true", help="List the 5 saved Golden Canary hooks (0 API calls)")
    p_c.add_argument("--only", nargs="*", type=int, default=None, help="Run only specific canary indices (e.g. --only 1 2)")
    p_c.add_argument("--mode", choices=["text-only", "full"], default="text-only")
    p_c.add_argument("--rows", nargs="*", type=int, default=None, help="Override Google Sheet row numbers for --mode full")
    p_c.add_argument("--source-dirs", nargs="*", default=None, help="Override source dirs for isolated --mode text-only")
    p_c.add_argument("--publish", action="store_true", help="Publish passing --mode full canary stories to CMS")
    p_c.set_defaults(func=cmd_canary)
    return p


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
