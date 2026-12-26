"""Parallel batch orchestrator for story-video-pipeline (low agent-token batch mode)."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import pipeline_manager as pm  # noqa: E402

QUOTA_ERROR_MARKERS = (
    "credit_balance_exhausted",
    "insufficient_quota",
    "quota/credits exhausted",
    "quota exceeded",
)


def _parse_last_json(stdout_text: str) -> dict[str, Any]:
    for line in reversed((stdout_text or "").splitlines()):
        stripped = line.strip()
        if not stripped:
            continue
        try:
            obj = json.loads(stripped)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            continue
    try:
        obj = json.loads((stdout_text or "").strip() or "{}")
        return obj if isinstance(obj, dict) else {}
    except json.JSONDecodeError:
        return {}


def _is_quota_error(payload: dict[str, Any], stderr_text: str, stdout_text: str) -> bool:
    blob = " ".join(
        [
            json.dumps(payload, ensure_ascii=False),
            stderr_text or "",
            stdout_text or "",
        ]
    ).lower()
    return any(marker in blob for marker in QUOTA_ERROR_MARKERS)


def _claim_next_story(
    *,
    force_new: bool,
    claim_lock: threading.Lock,
    claimed_ids: set[str],
) -> dict[str, Any]:
    def _invoke(use_force_new: bool) -> tuple[int, dict[str, Any], str]:
        cmd = [
            sys.executable,
            str(SCRIPT_DIR / "pipeline_manager.py"),
            "start-from-sheet",
            "--compact",
        ]
        if use_force_new:
            cmd.append("--force-new")
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
        return proc.returncode, _parse_last_json(proc.stdout), (proc.stderr.strip() or proc.stdout.strip())

    with claim_lock:
        rc, payload, raw_err = _invoke(force_new)
        sid = str(payload.get("story_id") or "")
        if rc == 0 and sid and sid in claimed_ids and not force_new:
            # Another parallel slot already claimed this active story; claim a fresh row instead.
            rc, payload, raw_err = _invoke(True)
            sid = str(payload.get("story_id") or "")
        if rc != 0 or not sid:
            return {
                "ok": False,
                "error": payload.get("error") or raw_err or f"exit {rc}",
            }
        claimed_ids.add(sid)
    return {"ok": True, **payload}


def _collect_story_summary(
    cfg: dict[str, Any],
    runs_dir: Path,
    story_id: str,
    run_payload: dict[str, Any],
    returncode: int,
    elapsed_sec: float,
    stderr_text: str,
) -> dict[str, Any]:
    story_dir = pm.resolve_story_dir(cfg, runs_dir, story_id)
    export_dir = pm.resolve_export_dir(cfg, runs_dir, story_id)
    state_path = story_dir / "state.json"
    state: dict[str, Any] = {}
    if state_path.exists():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except Exception:
            state = {}

    vmap = state.get("videos", {}) if isinstance(state.get("videos"), dict) else {}
    videos_done = sum(1 for i in range(1, 11) if vmap.get(f"{i:02d}") == "done")
    videos_failed = sum(1 for i in range(1, 11) if vmap.get(f"{i:02d}") == "failed")

    hook_val = run_payload.get("hook_validation") or {}
    scripts_val = run_payload.get("scripts_validation") or {}
    novel_asm = run_payload.get("novel_assemble") or {}
    check_file = run_payload.get("check_file") or str(story_dir / str(cfg.get("export", {}).get("check_filename", "check.txt")))

    ok = returncode == 0 and bool(run_payload.get("ok"))
    item: dict[str, Any] = {
        "story_id": story_id,
        "title": state.get("title") or novel_asm.get("title"),
        "row_index": state.get("row_index"),
        "ok": ok,
        "elapsed_sec": round(elapsed_sec, 1),
        "content_status": state.get("content_status"),
        "video_status": state.get("video_status"),
        "videos_done": f"{videos_done}/10",
        "videos_failed": videos_failed,
        "hook_ok": hook_val.get("ok"),
        "hook_words": hook_val.get("words"),
        "scripts_ok": scripts_val.get("ok"),
        "images_ok": run_payload.get("images_ok"),
        "novel_words": novel_asm.get("total_words"),
        "novel_word_warnings": run_payload.get("novel_word_warnings") or [],
        "export_dir": str(export_dir) if export_dir else state.get("export_dir"),
        "check_file": check_file,
    }
    if not ok:
        failed_step = run_payload.get("failed_step")
        step_err = None
        steps = run_payload.get("steps")
        if isinstance(steps, dict) and failed_step and isinstance(steps.get(failed_step), dict):
            step_err = steps[failed_step].get("error")
        item["failed_step"] = failed_step
        item["error"] = (
            run_payload.get("error")
            or step_err
            or (stderr_text.strip()[-500:] if stderr_text else f"exit {returncode}")
        )
    return item


def _run_one_slot(
    slot_idx: int,
    *,
    mode: str,
    publish: bool,
    with_video: bool,
    video_workers: int,
    force_new: bool,
    claim_lock: threading.Lock,
    claimed_ids: set[str],
    stop_event: threading.Event,
) -> dict[str, Any]:
    if stop_event.is_set():
        return {"slot": slot_idx, "skipped": True, "reason": "stopped_due_to_quota_or_abort"}

    claimed = _claim_next_story(force_new=force_new, claim_lock=claim_lock, claimed_ids=claimed_ids)
    if not claimed.get("ok"):
        return {
            "slot": slot_idx,
            "ok": False,
            "story_id": None,
            "failed_step": "start-from-sheet",
            "error": claimed.get("error"),
        }

    story_id = str(claimed["story_id"])
    cmd = [
        sys.executable,
        str(SCRIPT_DIR / "openai_content.py"),
        "run-part1",
        "--story-id",
        story_id,
        "--mode",
        mode,
        "--video-workers",
        str(video_workers),
        "--no-quota",
        "--compact",
    ]
    if claimed.get("resumed") or not force_new:
        cmd.append("--resume")
    if publish:
        cmd.append("--publish")
    if with_video:
        cmd.append("--with-video")

    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    env["OPENAI_TRACK_QUOTA"] = "0"

    t0 = time.monotonic()
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", env=env)
    elapsed = time.monotonic() - t0
    payload = _parse_last_json(proc.stdout)
    if _is_quota_error(payload, proc.stderr, proc.stdout):
        stop_event.set()

    cfg = pm.load_config()
    runs_dir = pm.get_runs_dir(cfg)
    summary = _collect_story_summary(cfg, runs_dir, story_id, payload, proc.returncode, elapsed, proc.stderr)
    summary["slot"] = slot_idx
    if _is_quota_error(payload, proc.stderr, proc.stdout):
        summary["quota_exhausted"] = True
    return summary


def _write_batch_reports(
    runs_dir: Path,
    report: dict[str, Any],
    *,
    write_stamped: bool = True,
) -> tuple[Path, Path]:
    latest_json = runs_dir / "batch_latest.json"
    latest_md = runs_dir / "batch_latest.md"

    text_json = json.dumps(report, ensure_ascii=False, indent=2)
    if write_stamped:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        json_path = runs_dir / f"batch_{stamp}.json"
        json_path.write_text(text_json, encoding="utf-8")
    latest_json.write_text(text_json, encoding="utf-8")

    md_lines = [
        "# Batch Run Summary",
        "",
        f"- Started: `{report['started_at']}` | Finished: `{report['finished_at']}` | Elapsed: `{report['elapsed_sec']}s`",
        f"- Requested: `{report['count']}` | Parallel: `{report['parallel']}` | Video workers/story: `{report['video_workers']}` | Mode: `{report['mode']}`",
        f"- Result: **{report['succeeded']}/{report['attempted']} succeeded** (skipped: {report['skipped']}, quota_stopped: {report['quota_stopped']})",
        "",
        "| Story ID | Title | OK | Hook | Scripts | Images | Novel Words | Videos | Elapsed | Export Dir |",
        "| --- | --- | --- | --- | --- | --- | ---: | ---: | ---: | --- |",
    ]
    for s in report["stories"]:
        if s.get("skipped"):
            continue
        md_lines.append(
            f"| `{s.get('story_id') or '-'}` | {s.get('title') or '-'} | {'PASS' if s.get('ok') else 'FAIL'} "
            f"| {s.get('hook_ok')} ({s.get('hook_words') or '-'}) | {s.get('scripts_ok')} | {s.get('images_ok')} "
            f"| {s.get('novel_words') or '-'} | {s.get('videos_done') or '-'} | {s.get('elapsed_sec', '-')}s "
            f"| `{s.get('export_dir') or '-'}` |"
        )
    latest_md.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    return latest_json, latest_md


def cmd_run(args: argparse.Namespace) -> int:
    cfg = pm.load_config()
    runs_dir = pm.get_runs_dir(cfg)

    count = max(1, int(args.count))
    parallel = max(1, min(count, int(args.parallel)))
    mode = str(args.mode or cfg.get("topai", {}).get("default_mode", "15s")).lower()
    cfg_video_workers = int(cfg.get("topai", {}).get("parallel_workers", 10))
    if args.video_workers is not None:
        video_workers = max(1, int(args.video_workers))
    elif parallel > 1:
        video_workers = max(3, min(cfg_video_workers, 15 // parallel))
    else:
        video_workers = cfg_video_workers

    publish = not bool(args.no_publish)
    with_video = not bool(args.no_video)
    force_new = not bool(args.resume_existing)

    claim_lock = threading.Lock()
    claimed_ids: set[str] = set()
    stop_event = threading.Event()
    started_at = pm.now_iso()
    t0 = time.monotonic()

    results: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=parallel) as pool:
        futures = [
            pool.submit(
                _run_one_slot,
                idx,
                mode=mode,
                publish=publish,
                with_video=with_video,
                video_workers=video_workers,
                force_new=force_new,
                claim_lock=claim_lock,
                claimed_ids=claimed_ids,
                stop_event=stop_event,
            )
            for idx in range(1, count + 1)
        ]
        for fut in as_completed(futures):
            results.append(fut.result())
            partial_sorted = sorted(results, key=lambda x: int(x.get("slot", 999)))
            partial_att = [r for r in partial_sorted if not r.get("skipped")]
            partial_ok = sum(1 for r in partial_att if r.get("ok"))
            partial_skip = sum(1 for r in partial_sorted if r.get("skipped"))
            _write_batch_reports(
                runs_dir,
                {
                    "ok": False,
                    "in_progress": True,
                    "started_at": started_at,
                    "finished_at": pm.now_iso(),
                    "elapsed_sec": round(time.monotonic() - t0, 1),
                    "count": count,
                    "parallel": parallel,
                    "video_workers": video_workers,
                    "mode": mode,
                    "publish": publish,
                    "with_video": with_video,
                    "attempted": len(partial_att),
                    "succeeded": partial_ok,
                    "failed": len(partial_att) - partial_ok,
                    "skipped": partial_skip,
                    "quota_stopped": stop_event.is_set(),
                    "stories": partial_sorted,
                },
                write_stamped=False,
            )

    results.sort(key=lambda x: int(x.get("slot", 999)))
    attempted = [r for r in results if not r.get("skipped")]
    succeeded = sum(1 for r in attempted if r.get("ok"))
    skipped = sum(1 for r in results if r.get("skipped"))
    failed = len(attempted) - succeeded

    report = {
        "ok": failed == 0 and succeeded > 0 and not stop_event.is_set(),
        "started_at": started_at,
        "finished_at": pm.now_iso(),
        "elapsed_sec": round(time.monotonic() - t0, 1),
        "count": count,
        "parallel": parallel,
        "video_workers": video_workers,
        "mode": mode,
        "publish": publish,
        "with_video": with_video,
        "attempted": len(attempted),
        "succeeded": succeeded,
        "failed": failed,
        "skipped": skipped,
        "quota_stopped": stop_event.is_set(),
        "stories": results,
    }
    latest_json, latest_md = _write_batch_reports(runs_dir, report)
    report["batch_report_json"] = str(latest_json)
    report["batch_report_md"] = str(latest_md)

    if getattr(args, "compact", False):
        print(json.dumps(report, ensure_ascii=False, separators=(",", ":")))
    else:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Parallel batch runner for story-video-pipeline")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="Claim and run N stories in parallel")
    r.add_argument("--count", type=int, default=5, help="Total stories to create (default: 5)")
    r.add_argument("--parallel", type=int, default=2, help="Max concurrent stories (default: 2)")
    r.add_argument("--mode", choices=["15s", "20s"], default=None, help="Video duration mode (default from config.json)")
    r.add_argument("--video-workers", type=int, default=None, help="TopAI video workers per story (default: auto-scaled by --parallel)")
    r.add_argument("--no-publish", action="store_true", help="Skip CMS publishing")
    r.add_argument("--no-video", action="store_true", help="Skip TopAI video generation")
    r.add_argument("--resume-existing", action="store_true", help="Allow first slot to resume an existing in_progress story instead of --force-new")
    r.add_argument("--compact", action="store_true", help="Print compact single-line JSON summary")
    r.set_defaults(func=cmd_run)
    return p


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
