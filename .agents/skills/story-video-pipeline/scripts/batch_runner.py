"""Decoupled 2-Pipeline Batch Orchestrator (Content Producer Pool + Hybrid Global Video Pool).

Architecture:
  1. Pipeline 1 (Content Producer Pool, --parallel N, buffer --buffer 100):
     Claims rows from Google Sheet and runs `openai_content.py run-part1` (Hook -> 10 Scripts ->
     10 Frame-0 Images + 8-Chapter Novel -> Audit -> CMS) WITHOUT blocking on video renders.
     As soon as Part 1 finishes, pushes all 10 pending clips into the Global Video Pool.
  2. Pipeline 2 (Hybrid Global Video Pool, --mgmuse-workers 12 + --topai-workers 8):
     - 12 dedicated MGMUSE Priority Workers (170d/clip, 1500s timeout) stay 98-100% saturated.
     - K dedicated TopAI SV59 Overflow/Fallback Workers (304d/clip; SV62 K1 emergency rescue only)
       rescue MGMUSE failures immediately and drain overflow when main_q > mgmuse_workers
       (tail-conservation guard keeps the last <=12 clips on MGMUSE 170d).
     - Strict 2-tier fallback state machine:
         Pass 0 (original): MGMUSE -> TopAI SV59
         Pass 1 (PROMPT_ADJUST_NOTE): MGMUSE -> TopAI SV59 (or SV62 K1 if SV59 down)
     - Finalizes each story (-part 1 -> -part 2, Sheet Part 2, check.txt) the moment 10/10 clips finish.
"""

from __future__ import annotations

import argparse
import collections
import dataclasses
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import flowsmuse_api  # noqa: E402
import hook_classifier  # noqa: E402
import image_gen  # noqa: E402
import mgmuse_api  # noqa: E402
import pipeline_manager as pm  # noqa: E402
import topai_api  # noqa: E402

QUOTA_ERROR_MARKERS = (
    "credit_balance_exhausted",
    "insufficient_quota",
    "quota/credits exhausted",
    "quota exceeded",
)


def _log(msg: str) -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    print(f"[{ts}] {msg}", file=sys.stderr, flush=True)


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
        [json.dumps(payload, ensure_ascii=False), stderr_text or "", stdout_text or ""]
    ).lower()
    return any(marker in blob for marker in QUOTA_ERROR_MARKERS)


def _claim_next_story(
    *,
    force_new: bool,
    claim_lock: threading.Lock,
    claimed_ids: set[str],
    row_index: int | None = None,
) -> dict[str, Any]:
    def _invoke(use_force_new: bool) -> tuple[int, dict[str, Any], str]:
        cmd = [
            sys.executable,
            str(SCRIPT_DIR / "pipeline_manager.py"),
            "start-from-sheet",
            "--compact",
        ]
        if row_index is not None:
            cmd.extend(["--row-index", str(row_index)])
        if use_force_new:
            cmd.append("--force-new")
        elif claimed_ids:
            cmd.extend(["--exclude-ids", ",".join(sorted(claimed_ids))])
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
        return proc.returncode, _parse_last_json(proc.stdout), (proc.stderr.strip() or proc.stdout.strip())

    with claim_lock:
        rc, payload, raw_err = _invoke(force_new)
        sid = str(payload.get("story_id") or "")
        if rc == 0 and sid and sid in claimed_ids and not force_new:
            rc, payload, raw_err = _invoke(True)
            sid = str(payload.get("story_id") or "")
        if rc != 0 or not sid:
            return {"ok": False, "error": payload.get("error") or raw_err or f"exit {rc}"}
        claimed_ids.add(sid)
    return {"ok": True, **payload}


@dataclasses.dataclass
class ClipTask:
    story_id: str
    idx: str
    pass_idx: int = 0
    tried_mgmuse: bool = False
    tried_flowsmuse: bool = False
    tried_topai: bool = False
    saw_mgmuse_policy: bool = False
    saw_flowsmuse_policy: bool = False
    saw_topai_policy: bool = False
    mgmuse_frame0_blocked: bool = False
    flowsmuse_frame0_blocked: bool = False
    no_soften_on_policy: bool = False
    is_h3_priority: bool = False
    originally_h3_priority: bool = False
    total_attempts: int = 0
    image_softened: bool = False
    flowsmuse_task_retries: int = 0
    infra_retries: int = 0
    errors: list[str] = dataclasses.field(default_factory=list)


_QUARANTINE_LOCK = threading.Lock()


def _record_quarantine(runs_dir: Path, entry: dict[str, Any]) -> Path:
    """Persist quarantined clip/story records atomically to runs/story_pipeline/quarantine.json."""
    q_path = runs_dir / "quarantine.json"
    with _QUARANTINE_LOCK:
        existing: list[dict[str, Any]] = []
        if q_path.exists():
            try:
                raw = json.loads(q_path.read_text(encoding="utf-8"))
                if isinstance(raw, list):
                    existing = raw
            except Exception:
                existing = []
        existing.append({"at": pm.now_iso(), **entry})
        tmp = q_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(q_path)
    return q_path


def _check_export_disk_free_gb(cfg: dict[str, Any]) -> float:
    """Return free space in GB on the export directory volume (prevents 0-byte file truncation)."""
    base_dir = pm.get_video_ai_base_dir(cfg)
    usage = shutil.disk_usage(base_dir)
    return round(usage.free / (1024 ** 3), 2)


class GlobalVideoPool:
    """Thread-safe Hybrid Global Video Pool (MGMUSE + MuseFlows Priority Workers + TopAI SV59 Overflow/Rescue)."""

    def __init__(
        self,
        cfg: dict[str, Any],
        runs_dir: Path,
        *,
        mode: str = "15s",
        mgmuse_workers: int = 12,
        flowsmuse_workers: int = 10,
        topai_workers: int = 8,
        buffer_sem: threading.Semaphore | None = None,
        on_story_finalized: Any = None,
        stop_event: threading.Event | None = None,
    ) -> None:
        self.cfg = cfg
        self.runs_dir = runs_dir
        self.mode = mode
        self.mgmuse_enabled = mgmuse_api.is_mgmuse_enabled(cfg)
        self.mgmuse_keys = mgmuse_api.load_mgmuse_api_keys() if self.mgmuse_enabled else []
        self.flowsmuse_enabled = flowsmuse_api.is_flowsmuse_enabled(cfg)
        self.flowsmuse_keys = flowsmuse_api.load_flowsmuse_api_keys() if self.flowsmuse_enabled else []
        try:
            self.topai_keys = topai_api.load_api_keys()
        except Exception:
            self.topai_keys = []

        self.mgmuse_workers = max(0, int(mgmuse_workers)) if self.mgmuse_keys else 0
        self.flowsmuse_workers = max(0, int(flowsmuse_workers)) if self.flowsmuse_keys else 0
        self.topai_overflow_workers = max(0, int(topai_workers)) if self.topai_keys else 0
        self.h3_workers = max(0, int(cfg.get("batch", {}).get("h3_workers", 8))) if self.topai_keys else 0
        self.h3_emergency_fallback = bool(cfg.get("batch", {}).get("h3_emergency_fallback_after_muse_exhausted", True))
        self.image_soften_retry_enabled = bool(cfg.get("batch", {}).get("image_soften_retry_on_policy", False))
        self.strict_flowsmuse_first_attempt = bool(cfg.get("batch", {}).get("strict_flowsmuse_first_attempt", True))
        self.mgmuse_auto_disable = bool(cfg.get("batch", {}).get("mgmuse_auto_disable_on_exhausted", True))
        self.flowsmuse_recovery_poll_sec = max(15, int(cfg.get("flowsmuse", {}).get("recovery_poll_interval_seconds", 60)))
        self.flowsmuse_min_credits = int(cfg.get("flowsmuse", {}).get("min_credits_required", 10))
        self.mgmuse_exhausted = False
        self.flowsmuse_waiting_recovery = False
        self.flowsmuse_consec_outage = 0
        self.flowsmuse_probe_in_progress = False
        self.flowsmuse_last_probe_at = 0.0

        # Auto-disable MGMUSE immediately on startup if wallet balance is exhausted (< 200 VND)
        if self.mgmuse_workers > 0 and self.mgmuse_auto_disable:
            try:
                mg_bal = mgmuse_api.get_wallet_vnd(
                    self.mgmuse_keys[0],
                    base_url=str(cfg.get("mgmuse", {}).get("base_url") or mgmuse_api.DEFAULT_BASE_URL),
                )
                if mg_bal is not None and mg_bal < 200.0:
                    self.mgmuse_exhausted = True
                    self.mgmuse_workers = 0
                    _log(f"[VideoPool] MGMUSE wallet exhausted ({mg_bal:.0f} VND < 200 VND) -> permanently disabled (0 workers).")
            except Exception:
                pass
        # Even in economy mode (topai_workers=0), keep fallback-only threads to rescue cheap-tier failures
        fallback_only_cfg = max(2, int(cfg.get("batch", {}).get("topai_fallback_only_workers", 6)))
        self.topai_fallback_only_workers = (
            fallback_only_cfg if (self.topai_overflow_workers == 0 and self.topai_keys and (self.mgmuse_workers + self.flowsmuse_workers) > 0) else 0
        )
        if self.mgmuse_workers == 0 and self.flowsmuse_workers == 0 and self.topai_overflow_workers == 0 and self.topai_keys:
            self.topai_overflow_workers = 8

        self.buffer_sem = buffer_sem
        self.on_story_finalized = on_story_finalized
        self.stop_event = stop_event or threading.Event()

        self.cv = threading.Condition()
        self.mgmuse_retry_q: collections.deque[ClipTask] = collections.deque()
        self.flowsmuse_retry_q: collections.deque[ClipTask] = collections.deque()
        self.main_q: collections.deque[ClipTask] = collections.deque()
        self.topai_q: collections.deque[ClipTask] = collections.deque()
        self.h3_q: collections.deque[ClipTask] = collections.deque()

        self.in_flight = 0
        self.mgmuse_active = 0
        self.flowsmuse_active = 0
        self.topai_active = 0
        self.h3_active = 0
        self.producer_done = False

        # Adaptive concurrency caps (AIMD) to prevent 429 / concurrency-limit bursts cascading into TopAI
        self.flowsmuse_effective_cap = self.flowsmuse_workers
        self.flowsmuse_cap_floor = min(10, self.flowsmuse_workers)
        self.flowsmuse_throttle_until = 0.0
        self.flowsmuse_ok_streak = 0
        self.mgmuse_effective_cap = self.mgmuse_workers
        self.mgmuse_cap_floor = min(4, self.mgmuse_workers)
        self.mgmuse_throttle_until = 0.0
        self.mgmuse_ok_streak = 0

        self.story_locks: dict[str, threading.Lock] = {}
        self.story_remaining: dict[str, int] = {}
        self.story_done_clips: dict[str, int] = {}
        self.story_failed_clips: dict[str, int] = {}
        self.enqueued_stories: set[str] = set()
        self.no_buffer_release_stories: set[str] = set()

        self.mgmuse_upload_cache: dict[tuple[str, str, str], str] = {}
        self.flowsmuse_upload_cache: dict[tuple[str, str, str], str] = {}
        self.topai_upload_cache: dict[tuple[str, str], str] = {}
        self.upload_cache_lock = threading.Lock()
        self.topai_models_cache: list[dict[str, Any]] | None = None
        self.topai_models_lock = threading.Lock()
        self.topai_models_synced_at = 0.0

        self.stats = {
            "clips_enqueued": 0,
            "clips_done": 0,
            "clips_failed": 0,
            "clips_quarantined": 0,
            "mgmuse_done": 0,
            "flowsmuse_done": 0,
            "topai_done": 0,
            "h3_done": 0,
            "image_softened": 0,
            "stories_finalized": 0,
            "non_h3_clips_completed": 0,
            "non_h3_clips_escalated_to_h3": 0,
            "non_h3_clips_failed": 0,
            "video_breaker_tripped": False,
            "video_breaker_reason": "",
        }
        cb_cfg = cfg.get("circuit_breakers", {}) or {}
        self.cb_enabled = bool(cb_cfg.get("enabled", True))
        self.max_attempts_per_clip = max(2, int(cb_cfg.get("max_attempts_per_clip", 4) or 4))
        self.early_gate_min_non_h3_clips = max(10, int(cb_cfg.get("early_gate_min_non_h3_clips", 30) or 30))
        self.early_gate_max_unexpected_h3_rate = float(cb_cfg.get("early_gate_max_unexpected_h3_rate", 0.30) or 0.30)
        self.early_gate_max_clip_fail_rate = float(cb_cfg.get("early_gate_max_clip_fail_rate", 0.30) or 0.30)
        self._threads: list[threading.Thread] = []

    def _get_topai_models(self) -> list[dict[str, Any]] | None:
        if not self.topai_keys:
            return None
        with self.topai_models_lock:
            now = time.monotonic()
            if self.topai_models_cache is None or (now - self.topai_models_synced_at) > 300:
                try:
                    self.topai_models_cache = topai_api.sync_models(self.topai_keys[0])
                    self.topai_models_synced_at = now
                except Exception:
                    pass
            return self.topai_models_cache

    def _is_mgmuse_in_cooldown(self) -> bool:
        if self.mgmuse_exhausted or not self.mgmuse_keys or self.mgmuse_workers <= 0:
            return True
        return "mgmuse" in topai_api._load_shared_server_health(self.runs_dir)

    def _is_flowsmuse_in_cooldown(self) -> bool:
        if not self.flowsmuse_keys or self.flowsmuse_workers <= 0:
            return True
        if self.flowsmuse_waiting_recovery:
            return True
        return "flowsmuse" in topai_api._load_shared_server_health(self.runs_dir)

    def _disable_mgmuse_locked(self, reason: str) -> None:
        if not self.mgmuse_exhausted:
            self.mgmuse_exhausted = True
            self.mgmuse_workers = 0
            while self.mgmuse_retry_q:
                t = self.mgmuse_retry_q.popleft()
                self.main_q.append(t)
            _log(
                f"[VideoPool] MGMUSE quota exhausted -> permanently disabled ({str(reason)[:160]}); "
                "routing remaining clips to MuseFlows."
            )

    def _enter_flowsmuse_recovery_locked(self, reason: str) -> None:
        if not self.flowsmuse_waiting_recovery:
            self.flowsmuse_waiting_recovery = True
            self.flowsmuse_last_probe_at = time.monotonic()
            _log(
                f"[VideoPool] MuseFlows unavailable ({str(reason)[:180]}). "
                f"PAUSING non-H3 queue and waiting for MuseFlows to recover "
                f"(probing every {self.flowsmuse_recovery_poll_sec}s)..."
            )

    def _clear_flowsmuse_shared_cooldown(self) -> None:
        try:
            topai_api._reset_shared_server_strikes(self.runs_dir, "flowsmuse")
        except Exception:
            pass
        hp = self.runs_dir / "shared_server_health.json"
        if hp.exists():
            try:
                data = json.loads(hp.read_text(encoding="utf-8"))
                changed = False
                for sect in ("cooldowns", "servers"):
                    if isinstance(data.get(sect), dict) and "flowsmuse" in data[sect]:
                        del data[sect]["flowsmuse"]
                        changed = True
                if "flowsmuse" in data:
                    del data["flowsmuse"]
                    changed = True
                if changed:
                    topai_api._save_state_atomic(hp, data)
            except Exception:
                pass

    def _probe_flowsmuse_recovery(self) -> None:
        fm_base = str(self.cfg.get("flowsmuse", {}).get("base_url") or flowsmuse_api.DEFAULT_BASE_URL)
        ok = False
        info = "no_key"
        for k in self.flowsmuse_keys:
            try:
                ok, info = flowsmuse_api.is_healthy_and_funded(k, base_url=fm_base, min_credits=self.flowsmuse_min_credits)
                if ok:
                    break
            except Exception as exc:
                info = str(exc)[:120]
        with self.cv:
            self.flowsmuse_probe_in_progress = False
            self.flowsmuse_last_probe_at = time.monotonic()
            if ok:
                self._clear_flowsmuse_shared_cooldown()
                self.flowsmuse_waiting_recovery = False
                self.flowsmuse_consec_outage = 0
                _log(f"[VideoPool] MuseFlows RECOVERED ({info}) -> resuming generation!")
                self.cv.notify_all()
            else:
                _log(f"[VideoPool] MuseFlows still unavailable ({info}); retrying probe in {self.flowsmuse_recovery_poll_sec}s...")

    def _escalate_to_h3(self, task: ClipTask, provider: str) -> None:
        if self.h3_emergency_fallback and self.h3_workers > 0 and not task.is_h3_priority:
            task.is_h3_priority = True
            task.infra_retries = 0
            if not task.originally_h3_priority:
                with self.cv:
                    self.stats["non_h3_clips_escalated_to_h3"] += 1
                    self._check_video_early_breaker_locked()
            _log(f"[VideoPool] Final Emergency H3 SV33 Rescue: {task.story_id} #{task.idx} after Muse + prompt/image soften exhausted.")
            with self.cv:
                self.h3_q.append(task)
                self.cv.notify_all()
            return
        self._mark_clip_terminal(task, succeeded=False, provider=provider, err_msg=" | ".join(task.errors))

    def _check_video_early_breaker_locked(self) -> None:
        """Pipeline 2 early-batch breaker: ONLY evaluates non-H3-priority clips (excludes pre-designated H3 rows)."""
        if not self.cb_enabled or self.stats.get("video_breaker_tripped"):
            return
        n = int(self.stats.get("non_h3_clips_completed", 0))
        if n < self.early_gate_min_non_h3_clips:
            return
        esc = int(self.stats.get("non_h3_clips_escalated_to_h3", 0))
        fl = int(self.stats.get("non_h3_clips_failed", 0))
        esc_rate = esc / max(1, n)
        fail_rate = fl / max(1, n)
        reason = ""
        if esc_rate > self.early_gate_max_unexpected_h3_rate:
            reason = f"unexpected_h3_fallback_rate={esc_rate:.1%} ({esc}/{n}) > {self.early_gate_max_unexpected_h3_rate:.0%}"
        elif fail_rate > self.early_gate_max_clip_fail_rate:
            reason = f"non_h3_clip_fail_rate={fail_rate:.1%} ({fl}/{n}) > {self.early_gate_max_clip_fail_rate:.0%}"
        if reason:
            self.stats["video_breaker_tripped"] = True
            self.stats["video_breaker_reason"] = reason
            self.stop_event.set()
            _log(f"[CIRCUIT BREAKER][VIDEO_EARLY_GATE] {reason} -> stopping NEW story claims (in-flight work continues cleanly).")

    def start(self) -> None:
        for i in range(self.mgmuse_workers):
            t = threading.Thread(target=self._cheap_worker_loop, args=("mgmuse", i + 1), daemon=True, name=f"mgmuse-{i+1:02d}")
            self._threads.append(t)
            t.start()
        for i in range(self.flowsmuse_workers):
            t = threading.Thread(target=self._cheap_worker_loop, args=("flowsmuse", i + 1), daemon=True, name=f"flowsmuse-{i+1:02d}")
            self._threads.append(t)
            t.start()
        for i in range(self.topai_overflow_workers):
            t = threading.Thread(target=self._topai_worker_loop, args=(i + 1, True), daemon=True, name=f"topai-{i+1:02d}")
            self._threads.append(t)
            t.start()
        for i in range(self.topai_fallback_only_workers):
            t = threading.Thread(target=self._topai_worker_loop, args=(i + 1, False), daemon=True, name=f"topai-fb-{i+1:02d}")
            self._threads.append(t)
            t.start()
        for i in range(self.h3_workers):
            t = threading.Thread(target=self._h3_worker_loop, args=(i + 1,), daemon=True, name=f"h3sv33-{i+1:02d}")
            self._threads.append(t)
            t.start()
        _log(
            f"[VideoPool] Started: {self.mgmuse_workers} MGMUSE + {self.flowsmuse_workers} MuseFlows priority workers + "
            f"{self.topai_overflow_workers} TopAI Muse hybrid workers "
            f"(+{self.topai_fallback_only_workers} fallback-only) + {self.h3_workers} H3 SV33 priority workers"
        )

    def enqueue_story(self, story_id: str, *, release_buffer: bool = True) -> int:
        """Scan story_id for pending clips 01..10 and push them into GlobalVideoPool."""
        story_dir = pm.resolve_story_dir(self.cfg, self.runs_dir, story_id)
        st_path = story_dir / "state.json"
        if not st_path.exists():
            if release_buffer and self.buffer_sem is not None:
                self.buffer_sem.release()
            return 0
        st = json.loads(st_path.read_text(encoding="utf-8"))
        export_dir = Path(st["export_dir"]) if st.get("export_dir") else story_dir.parent
        vmap = st.get("videos", {}) if isinstance(st.get("videos"), dict) else {}
        vfiles = st.get("video_files", {}) if isinstance(st.get("video_files"), dict) else {}

        pending: list[str] = []
        already_done = 0
        for i in range(1, 11):
            idx = f"{i:02d}"
            fname = vfiles.get(idx)
            if vmap.get(idx) == "done" and fname and (export_dir / fname).exists():
                already_done += 1
                continue
            if vmap.get(idx) == "stopped_policy_no_soften":
                continue
            if (story_dir / "scripts" / f"script_{idx}.txt").exists() and (story_dir / "images" / f"frame_{idx}.png").exists():
                pending.append(idx)

        # Detect H3-priority rows (e.g. Row 72 / Hook #87 maid+blindfold, Row 132 / Hook #151 caught-in-bed)
        # and auto-detect caught-in-bed affair hooks / bare-shoulders-under-sheet Frame-0 prompts
        batch_cfg = self.cfg.get("batch", {})
        h3_priority_rows = {int(x) for x in (batch_cfg.get("h3_priority_rows") or [72, 132])}
        is_h3_priority = False
        try:
            if int(st.get("row_index") or 0) in h3_priority_rows:
                is_h3_priority = True
        except (TypeError, ValueError):
            pass

        no_soften_rows = {int(x) for x in (batch_cfg.get("no_soften_policy_rows") or [72, 132])}
        no_soften_kws = [
            str(k).strip().lower()
            for k in (batch_cfg.get("no_soften_policy_keywords") or ["blindfold", "french maid", "maid costume", "dressed as a maid"])
            if str(k).strip()
        ]
        is_no_soften = False
        try:
            if int(st.get("row_index") or 0) in no_soften_rows:
                is_no_soften = True
        except (TypeError, ValueError):
            pass
        probe_txt = f"{st.get('source_hook') or ''} {st.get('title') or ''}"
        for p_name in ("opening.txt", "hook.txt"):
            pf = story_dir / p_name
            if pf.exists():
                try:
                    probe_txt += " " + pf.read_text(encoding="utf-8", errors="ignore")[:1200]
                except Exception:
                    pass
        probe_low = probe_txt.lower()
        if not is_no_soften and no_soften_kws and any(kw in probe_low for kw in no_soften_kws):
            is_no_soften = True

        bed_auto = bool(batch_cfg.get("h3_priority_bed_affair_auto", True))
        if bed_auto and not is_h3_priority:
            if hook_classifier.is_caught_in_bed_affair_hook(probe_txt):
                is_h3_priority = True
                is_no_soften = True
                _log(f"[VideoPool] Auto-routed {story_id} to H3 SV33 (caught-in-bed affair hook).")
            else:
                for ip_name in ("image_prompts.json", "topai_image_prompts.json"):
                    ip_f = story_dir / "scripts" / ip_name
                    if ip_f.exists():
                        try:
                            ip_data = json.loads(ip_f.read_text(encoding="utf-8"))
                            if isinstance(ip_data, dict) and any(
                                isinstance(v, str) and hook_classifier.is_bed_bare_shoulders_image_prompt(v)
                                for v in ip_data.values()
                            ):
                                is_h3_priority = True
                                is_no_soften = True
                                _log(f"[VideoPool] Auto-routed {story_id} to H3 SV33 (bed+bare-shoulders Frame-0 in {ip_name}).")
                                break
                        except Exception:
                            pass

        with self.cv:
            if story_id in self.enqueued_stories:
                return 0
            self.enqueued_stories.add(story_id)
            if not release_buffer:
                self.no_buffer_release_stories.add(story_id)
            self.story_locks.setdefault(story_id, threading.Lock())
            self.story_done_clips[story_id] = already_done
            self.story_failed_clips[story_id] = 0
            self.story_remaining[story_id] = len(pending)
            for idx in pending:
                t_obj = ClipTask(
                    story_id=story_id,
                    idx=idx,
                    no_soften_on_policy=is_no_soften,
                    is_h3_priority=(is_h3_priority and self.h3_workers > 0),
                    originally_h3_priority=(is_h3_priority and self.h3_workers > 0),
                )
                if t_obj.is_h3_priority:
                    self.h3_q.append(t_obj)
                else:
                    self.main_q.append(t_obj)
                self.stats["clips_enqueued"] += 1
            self.cv.notify_all()

        if not pending:
            self._finalize_story(story_id)
        else:
            _log(
                f"[VideoPool] Enqueued {story_id}: {len(pending)} clips "
                f"(queue={len(self.main_q) + len(self.mgmuse_retry_q) + len(self.flowsmuse_retry_q) + len(self.topai_q)})"
            )
        return len(pending)

    def mark_producer_done(self) -> None:
        with self.cv:
            self.producer_done = True
            self.cv.notify_all()

    def wait_until_drained(self) -> None:
        for t in self._threads:
            t.join()

    def snapshot(self) -> dict[str, Any]:
        with self.cv:
            return {
                **self.stats,
                "mgmuse_active": self.mgmuse_active,
                "flowsmuse_active": self.flowsmuse_active,
                "mgmuse_effective_cap": self.mgmuse_effective_cap,
                "flowsmuse_effective_cap": self.flowsmuse_effective_cap,
                "topai_active": self.topai_active,
                "queue_main": len(self.main_q),
                "queue_mgmuse_retry": len(self.mgmuse_retry_q),
                "queue_flowsmuse_retry": len(self.flowsmuse_retry_q),
                "queue_topai_fallback": len(self.topai_q),
                "in_flight": self.in_flight,
            }

    def _all_work_finished_locked(self) -> bool:
        return (
            self.producer_done
            and self.in_flight == 0
            and not self.mgmuse_retry_q
            and not self.flowsmuse_retry_q
            and not self.main_q
            and not self.topai_q
            and not self.h3_q
        )

    def _mark_clip_terminal(
        self,
        task: ClipTask,
        *,
        succeeded: bool,
        provider: str,
        err_msg: str = "",
        status_override: str = "failed",
    ) -> None:
        sid = task.story_id
        if not succeeded:
            # Record permanent clip failure (or no-soften policy stop) in state.json
            slock = self.story_locks.get(sid)
            if slock is not None:
                try:
                    with slock:
                        sdir = pm.resolve_story_dir(self.cfg, self.runs_dir, sid)
                        sp = sdir / "state.json"
                        st = json.loads(sp.read_text(encoding="utf-8"))
                        st.setdefault("videos", {})[task.idx] = status_override
                        st.setdefault("errors", []).append({"at": pm.now_iso(), "video": task.idx, "message": err_msg[:300]})
                        if status_override == "stopped_policy_no_soften":
                            st.setdefault("video_events", []).append(
                                {"at": pm.now_iso(), "video": task.idx, "message": err_msg[:300]}
                            )
                        st["updated_at"] = pm.now_iso()
                        topai_api._save_state_atomic(sp, st)
                except Exception:
                    pass

        finalize_now = False
        with self.cv:
            if succeeded:
                self.stats["clips_done"] += 1
                self.story_done_clips[sid] = self.story_done_clips.get(sid, 0) + 1
                if provider == "mgmuse":
                    self.stats["mgmuse_done"] += 1
                elif provider == "flowsmuse":
                    self.stats["flowsmuse_done"] += 1
                elif provider == "h3_sv33":
                    self.stats["h3_done"] += 1
                else:
                    self.stats["topai_done"] += 1
            else:
                self.stats["clips_failed"] += 1
                if status_override == "quarantined":
                    self.stats["clips_quarantined"] += 1
                self.story_failed_clips[sid] = self.story_failed_clips.get(sid, 0) + 1
            if not task.originally_h3_priority:
                self.stats["non_h3_clips_completed"] += 1
                if not succeeded:
                    self.stats["non_h3_clips_failed"] += 1
                self._check_video_early_breaker_locked()
            self.story_remaining[sid] = max(0, self.story_remaining.get(sid, 1) - 1)
            if self.story_remaining[sid] == 0:
                finalize_now = True

        if finalize_now:
            self._finalize_story(sid)

    def _finalize_story(self, story_id: str) -> None:
        try:
            topai_api.finalize_story_if_complete(self.cfg, self.runs_dir, story_id)
        except Exception as exc:
            _log(f"[VideoPool] WARN finalize {story_id}: {exc}")
        with self.cv:
            self.stats["stories_finalized"] += 1
            done_c = self.story_done_clips.get(story_id, 0)
            fail_c = self.story_failed_clips.get(story_id, 0)
            skip_buf = story_id in self.no_buffer_release_stories
        if self.buffer_sem is not None and not skip_buf:
            self.buffer_sem.release()
        _log(f"[VideoPool] Story {story_id} finalized: {done_c}/10 done, {fail_c} failed")
        if callable(self.on_story_finalized):
            try:
                self.on_story_finalized(story_id, done_c, fail_c)
            except Exception:
                pass

    def _try_soften_frame0_image(self, task: ClipTask) -> bool:
        """Tier-2 automatic Frame-0 image softening: ONLY runs after ALL Muse tiers reject/drift a clip.
        Preserves full alluring glamour at Pass 0; softens only bare-chest/side-boob/daybed triggers on failure.
        """
        if not self.image_soften_retry_enabled or task.image_softened or task.no_soften_on_policy or not self.topai_keys:
            return False
        story_dir = pm.resolve_story_dir(self.cfg, self.runs_dir, task.story_id)
        ip_path = story_dir / "scripts" / "image_prompts.json"
        img_path = story_dir / "images" / f"frame_{task.idx}.png"
        if not ip_path.exists():
            return False
        try:
            prompts = json.loads(ip_path.read_text(encoding="utf-8"))
            orig_p = str(prompts.get(task.idx) or "").strip()
            if not orig_p:
                return False
            soft_p = re.sub(r"\bdaybeds?\b", "cushioned beach lounger", orig_p, flags=re.IGNORECASE)
            soft_p = re.sub(
                r"\bunbuttoned\s+([a-z-]+(?:\s+[a-z-]+){0,2})\s+linen\s+shirt(?:\s+revealing\s+his\s+tanned\s+chest)?",
                r"relaxed \1 linen beach shirt with top two buttons undone",
                soft_p,
                flags=re.IGNORECASE,
            )
            soft_p = re.sub(r"\bplunging\s+(satin|linen|silk|cocktail)\b", r"fitted sweetheart-neck \1", soft_p, flags=re.IGNORECASE)
            soft_p = re.sub(r"\bone\s+hand\s+on\s+his\s+open\s+chest\b", "one hand resting lightly on his shoulder", soft_p, flags=re.IGNORECASE)
            if "no backless or side cutouts" not in soft_p.lower():
                soft_p = soft_p.rstrip(".") + ", tasteful PG-13 glamour, no backless or side cutouts, no nudity."

            slock = self.story_locks.get(task.story_id)
            key = self.topai_keys[int(task.idx) % len(self.topai_keys)]
            _log(f"[VideoPool] Tier-2 Image Soften: regenerating {task.story_id} frame_{task.idx}.png via SV3 after Muse policy/drift...")
            image_gen.generate_via_topai(key, soft_p, img_path, cfg=self.cfg)
            if not img_path.exists() or img_path.stat().st_size < 10_000:
                return False

            if slock is not None:
                with slock:
                    prompts[task.idx] = soft_p
                    ip_path.write_text(json.dumps(prompts, indent=2, ensure_ascii=False), encoding="utf-8")
                    sp = story_dir / "state.json"
                    if sp.exists():
                        st = json.loads(sp.read_text(encoding="utf-8"))
                        st.setdefault("video_events", []).append(
                            {"at": pm.now_iso(), "video": task.idx, "message": "Tier-2 Image Soften: tạo lại Frame-0 nhẹ hơn qua SV3 sau khi Muse từ chối/drift."}
                        )
                        topai_api._save_state_atomic(sp, st)

            # Evict stale upload caches for this image path so Muse uploads the new softened image
            img_s = str(img_path)
            with self.upload_cache_lock:
                for ck in [k for k in self.mgmuse_upload_cache if img_s in k]:
                    del self.mgmuse_upload_cache[ck]
                for ck in [k for k in self.flowsmuse_upload_cache if img_s in k]:
                    del self.flowsmuse_upload_cache[ck]
                for ck in [k for k in self.topai_upload_cache if img_s in k]:
                    del self.topai_upload_cache[ck]

            task.image_softened = True
            task.pass_idx = 0
            task.tried_mgmuse = False
            task.tried_flowsmuse = False
            task.tried_topai = False
            task.mgmuse_frame0_blocked = False
            task.flowsmuse_frame0_blocked = False
            task.saw_mgmuse_policy = False
            task.saw_flowsmuse_policy = False
            task.saw_topai_policy = False
            task.infra_retries = 0
            with self.cv:
                self.stats["image_softened"] += 1
                self.main_q.append(task)
                self.cv.notify_all()
            _log(f"[VideoPool] Tier-2 Image Soften OK for {task.story_id} #{task.idx} -> re-queued to MGMUSE/MuseFlows!")
            return True
        except Exception as exc:
            _log(f"[VideoPool] Tier-2 Image Soften failed for {task.story_id} #{task.idx}: {str(exc)[:160]}")
            return False

    def _h3_worker_loop(self, worker_id: int) -> None:
        while True:
            with self.cv:
                while True:
                    if self.stop_event.is_set() and not self.h3_q:
                        return
                    if self._all_work_finished_locked():
                        return
                    if self.h3_q:
                        task = self.h3_q.popleft()
                        break
                    self.cv.wait(timeout=2.0)
                self.in_flight += 1
                self.h3_active += 1

            try:
                res = topai_api.execute_single_clip_task(
                    self.cfg,
                    self.runs_dir,
                    task.story_id,
                    task.idx,
                    provider="h3_sv33",
                    use_adjust_note=False,
                    mode=self.mode,
                    story_lock=self.story_locks[task.story_id],
                    topai_key_ring=self.topai_keys,
                    mgmuse_keys=self.mgmuse_keys,
                    flowsmuse_keys=self.flowsmuse_keys,
                    topai_models_cache=self._get_topai_models(),
                    mgmuse_upload_cache=self.mgmuse_upload_cache,
                    flowsmuse_upload_cache=self.flowsmuse_upload_cache,
                    topai_upload_cache=self.topai_upload_cache,
                    upload_cache_lock=self.upload_cache_lock,
                    topai_worker_slot=worker_id - 1,
                )
            except Exception as exc:
                res = {"status": "infra_error", "provider": "h3_sv33", "error": str(exc)}
            finally:
                with self.cv:
                    self.in_flight -= 1
                    self.h3_active -= 1
                    self.cv.notify_all()

            if str(res.get("status") or "") == "done":
                self._mark_clip_terminal(task, succeeded=True, provider="h3_sv33")
            elif task.infra_retries < 2:
                task.infra_retries += 1
                task.errors.append(f"h3_sv33[try{task.infra_retries}]: {str(res.get('error') or '')[:140]}")
                time.sleep(5.0)
                with self.cv:
                    self.h3_q.append(task)
                    self.cv.notify_all()
            else:
                task.errors.append(f"h3_sv33: {str(res.get('error') or '')[:140]}")
                self._mark_clip_terminal(task, succeeded=False, provider="h3_sv33", err_msg=" | ".join(task.errors))

    def _handle_result(self, task: ClipTask, provider: str, res: dict[str, Any]) -> None:
        status = str(res.get("status") or "infra_error")
        err = str(res.get("error") or "")
        if status == "done":
            if provider in ("mgmuse", "flowsmuse"):
                with self.cv:
                    if provider == "flowsmuse":
                        self.flowsmuse_consec_outage = 0
                        self.flowsmuse_ok_streak += 1
                        if self.flowsmuse_ok_streak >= 5 and self.flowsmuse_effective_cap < self.flowsmuse_workers:
                            self.flowsmuse_effective_cap += 1
                            self.flowsmuse_ok_streak = 0
                            self.cv.notify_all()
                    else:
                        self.mgmuse_ok_streak += 1
                        if self.mgmuse_ok_streak >= 5 and self.mgmuse_effective_cap < self.mgmuse_workers:
                            self.mgmuse_effective_cap += 1
                            self.mgmuse_ok_streak = 0
                            self.cv.notify_all()
            self._mark_clip_terminal(task, succeeded=True, provider=provider)
            return

        if err:
            task.errors.append(f"{provider}[p{task.pass_idx}]: {err[:160]}")

        # Count real clip failures (exclude provider outages & rate-limit waits) toward Retry Storm Quarantine.
        if status not in ("provider_cooldown", "server_unavailable", "rate_limited", "quota_exhausted"):
            task.total_attempts += 1
            if self.cb_enabled and task.total_attempts >= self.max_attempts_per_clip:
                q_msg = (
                    f"[QUARANTINED_RETRY_STORM] Exceeded max {self.max_attempts_per_clip} attempts "
                    f"({task.total_attempts}) -> isolated to quarantine.json. " + " | ".join(task.errors[-4:])
                )
                _log(f"[CIRCUIT BREAKER][QUARANTINE] {task.story_id} #{task.idx}: {task.total_attempts} attempts -> quarantine.json")
                _record_quarantine(
                    self.runs_dir,
                    {
                        "story_id": task.story_id,
                        "clip_idx": task.idx,
                        "provider": provider,
                        "attempts": task.total_attempts,
                        "originally_h3_priority": task.originally_h3_priority,
                        "errors": task.errors[-6:],
                    },
                )
                self._mark_clip_terminal(
                    task,
                    succeeded=False,
                    provider=provider,
                    err_msg=q_msg,
                    status_override="quarantined",
                )
                return

        has_topai = bool(self.topai_keys) and (self.topai_overflow_workers + self.topai_fallback_only_workers) > 0
        has_flowsmuse_cfg = bool(self.flowsmuse_keys) and self.flowsmuse_workers > 0

        # =====================================================================
        # STREAMLINED 3-STEP FALLBACK:
        #   Step 1: MuseFlows (Priority 1; wait on outage if strict_flowsmuse_first_attempt)
        #           (MGMUSE drains remaining quota on main_q only; never used for fallback retry)
        #   Step 2: TopAI SV59 ONLY (SV62 emergency_only if SV59 down)
        #   Step 3: MiniMax H3 SV33 (100% rescue; NO Image Soften, NO SV58/SV58-HD)
        # =====================================================================
        if provider == "mgmuse":
            if status in ("quota_exhausted", "provider_cooldown"):
                with self.cv:
                    self._disable_mgmuse_locked(err)
                    self.main_q.append(task)
                    self.cv.notify_all()
                return
            if status == "rate_limited":
                with self.cv:
                    if not self.mgmuse_exhausted:
                        self.main_q.append(task)
                        old_cap = self.mgmuse_effective_cap
                        drop = max(2, int(old_cap * 0.2))
                        new_cap = max(self.mgmuse_cap_floor, old_cap - drop)
                        self.mgmuse_effective_cap = new_cap
                        self.mgmuse_ok_streak = 0
                        self.mgmuse_throttle_until = max(self.mgmuse_throttle_until, time.monotonic() + 12.0)
                        _log(
                            f"[VideoPool] MGMUSE rate-limited -> adaptive cap {old_cap}->{new_cap}, "
                            f"pause 12s (re-queued {task.story_id} #{task.idx})"
                        )
                    else:
                        self.main_q.append(task)
                    self.cv.notify_all()
                return

            # Never retry MGMUSE after any failure (5.9% rescue rate).
            task.tried_mgmuse = True
            if status == "policy_error":
                task.saw_mgmuse_policy = True
            elif status == "frame0_drift":
                task.mgmuse_frame0_blocked = True
            with self.cv:
                if has_flowsmuse_cfg and not task.tried_flowsmuse:
                    self.flowsmuse_retry_q.append(task)
                    self.cv.notify_all()
                    return
                if has_topai:
                    self.topai_q.append(task)
                    self.cv.notify_all()
                    return
            self._escalate_to_h3(task, provider)
            return

        if provider == "flowsmuse":
            if status in ("provider_cooldown", "server_unavailable"):
                err_low = err.lower()
                is_bal_out = flowsmuse_api.is_balance_or_plan_error(err)
                hard_outage = (
                    status == "provider_cooldown"
                    or is_bal_out
                    or any(tok in err_low for tok in ("http 50", "connection", "timed out", "stalled", "unreachable", "sslerror", "read timed"))
                )
                with self.cv:
                    self.flowsmuse_consec_outage += 1
                    self.flowsmuse_retry_q.append(task)
                    if is_bal_out:
                        self._enter_flowsmuse_recovery_locked(err)
                        if not self.stop_event.is_set():
                            self.stop_event.set()
                            _log(
                                "[VideoPool] MuseFlows CREDITS/TOKENS EXHAUSTED -> PAUSING ENTIRE BATCH "
                                "(Content Producer stopped; Video Pool paused without falling back to TopAI)."
                            )
                    elif hard_outage or self.flowsmuse_consec_outage >= 3:
                        self._enter_flowsmuse_recovery_locked(err)
                    self.cv.notify_all()
                if not hard_outage and not self.flowsmuse_waiting_recovery:
                    time.sleep(10.0)
                return

            if status == "rate_limited":
                with self.cv:
                    self.flowsmuse_retry_q.append(task)
                    old_cap = self.flowsmuse_effective_cap
                    drop = max(2, int(old_cap * 0.2))
                    new_cap = max(self.flowsmuse_cap_floor, old_cap - drop)
                    self.flowsmuse_effective_cap = new_cap
                    self.flowsmuse_ok_streak = 0
                    self.flowsmuse_throttle_until = max(self.flowsmuse_throttle_until, time.monotonic() + 12.0)
                    self.cv.notify_all()
                _log(
                    f"[VideoPool] MuseFlows rate-limited -> adaptive cap {old_cap}->{new_cap}, "
                    f"pause 12s (re-queued {task.story_id} #{task.idx})"
                )
                return

            if status == "task_failed":
                with self.cv:
                    self.flowsmuse_consec_outage = 0
                if task.flowsmuse_task_retries < 1:
                    task.flowsmuse_task_retries += 1
                    with self.cv:
                        self.flowsmuse_retry_q.append(task)
                        self.cv.notify_all()
                    return
                task.tried_flowsmuse = True
                if has_topai:
                    with self.cv:
                        self.topai_q.append(task)
                        self.cv.notify_all()
                    return
                self._escalate_to_h3(task, provider)
                return

            # frame0_drift / auto_heal_fail / policy_error / other -> Step 2 (TopAI SV59) directly!
            with self.cv:
                self.flowsmuse_consec_outage = 0
            task.tried_flowsmuse = True
            if status == "policy_error":
                task.saw_flowsmuse_policy = True
            elif status == "frame0_drift":
                task.flowsmuse_frame0_blocked = True
            if has_topai:
                with self.cv:
                    self.topai_q.append(task)
                    self.cv.notify_all()
                return
            self._escalate_to_h3(task, provider)
            return

        # provider == "topai" (Step 2 = SV59 only, SV62 emergency_only if SV59 down)
        if status == "provider_cooldown":
            with self.cv:
                self.topai_q.append(task)
                self.cv.notify_all()
            return

        task.tried_topai = True
        if status == "policy_error":
            task.saw_topai_policy = True
            if task.pass_idx == 0:
                if task.no_soften_on_policy:
                    stop_msg = (
                        "[NO_SOFTEN_POLICY_STOP] Video models rejected original prompt under safety policy; "
                        "stopped without softening for morning QA review. " + " | ".join(task.errors)
                    )
                    self._mark_clip_terminal(
                        task,
                        succeeded=False,
                        provider=provider,
                        err_msg=stop_msg,
                        status_override="stopped_policy_no_soften",
                    )
                    return
                # Max 1 PROMPT_ADJUST_NOTE retry on SV59
                task.pass_idx = 1
                task.tried_topai = False
                with self.cv:
                    self.topai_q.append(task)
                    self.cv.notify_all()
                return
            self._escalate_to_h3(task, provider)
            return

        if status in ("frame0_drift", "auto_heal_fail"):
            # NO Muse retries, NO Image Soften -> straight to Step 3 (H3 SV33)
            self._escalate_to_h3(task, provider)
            return

        # Pure infra_error: 1 retry on SV59, then straight to H3 SV33
        if task.infra_retries < 1:
            task.infra_retries += 1
            task.tried_topai = False
            with self.cv:
                self.topai_q.append(task)
                self.cv.notify_all()
            return
        self._escalate_to_h3(task, provider)

    def _cheap_worker_loop(self, provider: str, worker_id: int) -> None:
        is_fm = provider == "flowsmuse"
        retry_q = self.flowsmuse_retry_q if is_fm else self.mgmuse_retry_q
        blocked_attr = "flowsmuse_frame0_blocked" if is_fm else "mgmuse_frame0_blocked"
        tried_attr = "tried_flowsmuse" if is_fm else "tried_mgmuse"
        is_cd = self._is_flowsmuse_in_cooldown if is_fm else self._is_mgmuse_in_cooldown

        while True:
            task: ClipTask | None = None
            with self.cv:
                while True:
                    if (
                        self.stop_event.is_set()
                        and self.in_flight == 0
                        and not self.mgmuse_retry_q
                        and not self.flowsmuse_retry_q
                        and not self.main_q
                        and not self.topai_q
                    ):
                        return
                    if self._all_work_finished_locked():
                        return
                    if not is_fm and self.mgmuse_exhausted:
                        return
                    if not is_fm and self.strict_flowsmuse_first_attempt and self.flowsmuse_waiting_recovery:
                        self.cv.wait(timeout=10.0)
                        continue
                    if is_fm and (self.flowsmuse_waiting_recovery or self._is_flowsmuse_in_cooldown()):
                        should_probe = False
                        now_p = time.monotonic()
                        if not self.flowsmuse_probe_in_progress and (now_p - self.flowsmuse_last_probe_at) >= self.flowsmuse_recovery_poll_sec:
                            self.flowsmuse_probe_in_progress = True
                            should_probe = True
                        if should_probe:
                            # Release self.cv before HTTP probe
                            task = None
                            break
                        self.cv.wait(timeout=10.0)
                        continue
                    if is_cd():
                        self.cv.wait(timeout=15.0)
                        continue
                    now_m = time.monotonic()
                    throttle_until = self.flowsmuse_throttle_until if is_fm else self.mgmuse_throttle_until
                    if now_m < throttle_until:
                        self.cv.wait(timeout=min(5.0, throttle_until - now_m))
                        continue
                    active_now = self.flowsmuse_active if is_fm else self.mgmuse_active
                    eff_cap = self.flowsmuse_effective_cap if is_fm else self.mgmuse_effective_cap
                    if active_now >= eff_cap:
                        self.cv.wait(timeout=2.0)
                        continue
                    if retry_q:
                        task = retry_q.popleft()
                        break
                    if self.main_q:
                        cand = self.main_q[0]
                        if (getattr(cand, blocked_attr) or getattr(cand, tried_attr)) and len(self.main_q) == 1:
                            if not is_fm and not self._is_flowsmuse_in_cooldown():
                                self.cv.wait(timeout=1.0)
                                continue
                            if is_fm and not self._is_mgmuse_in_cooldown():
                                self.cv.wait(timeout=1.0)
                                continue
                        task = self.main_q.popleft()
                        break
                    self.cv.wait(timeout=2.0)
                if task is None:
                    # Probe path (cv lock released immediately after this block)
                    pass
                else:
                    self.in_flight += 1
                    if is_fm:
                        self.flowsmuse_active += 1
                    else:
                        self.mgmuse_active += 1

            if task is None:
                self._probe_flowsmuse_recovery()
                continue

            try:
                res = topai_api.execute_single_clip_task(
                    self.cfg,
                    self.runs_dir,
                    task.story_id,
                    task.idx,
                    provider=provider,
                    use_adjust_note=(task.pass_idx > 0),
                    mode=self.mode,
                    story_lock=self.story_locks[task.story_id],
                    topai_key_ring=self.topai_keys,
                    mgmuse_keys=self.mgmuse_keys,
                    flowsmuse_keys=self.flowsmuse_keys,
                    mgmuse_upload_cache=self.mgmuse_upload_cache,
                    flowsmuse_upload_cache=self.flowsmuse_upload_cache,
                    topai_upload_cache=self.topai_upload_cache,
                    upload_cache_lock=self.upload_cache_lock,
                    mgmuse_worker_slot=(worker_id - 1) if not is_fm else None,
                    flowsmuse_worker_slot=(worker_id - 1) if is_fm else None,
                )
            except Exception as exc:
                res = {"status": "infra_error", "provider": provider, "error": str(exc)}
            finally:
                with self.cv:
                    self.in_flight -= 1
                    if is_fm:
                        self.flowsmuse_active -= 1
                    else:
                        self.mgmuse_active -= 1
                    self.cv.notify_all()

            self._handle_result(task, provider, res)

    def _topai_worker_loop(self, worker_id: int, allow_overflow: bool) -> None:
        while True:
            task: ClipTask | None = None
            with self.cv:
                while True:
                    if (
                        self.stop_event.is_set()
                        and self.in_flight == 0
                        and not self.mgmuse_retry_q
                        and not self.flowsmuse_retry_q
                        and not self.main_q
                        and not self.topai_q
                    ):
                        return
                    if self._all_work_finished_locked():
                        return
                    if self.topai_q:
                        task = self.topai_q.popleft()
                        break
                    # Strict MuseFlows first-attempt wait gate: never pull untested clips from main_q/retry_q onto TopAI!
                    if self.strict_flowsmuse_first_attempt and self.flowsmuse_workers > 0:
                        self.cv.wait(timeout=2.0)
                        continue
                    # Hybrid overflow: pull from main_q ONLY when main_q exceeds cheap active worker capacity
                    # (tail-conservation guard keeps the last <= cheap_cap clips on MGMUSE/MuseFlows ~160-187d)
                    cheap_cap = (
                        (0 if self._is_mgmuse_in_cooldown() else self.mgmuse_workers)
                        + (0 if self._is_flowsmuse_in_cooldown() else self.flowsmuse_workers)
                    )
                    if allow_overflow and self.main_q and (cheap_cap == 0 or len(self.main_q) > cheap_cap):
                        task = self.main_q.popleft()
                        break
                    if allow_overflow and self.mgmuse_retry_q and self._is_mgmuse_in_cooldown():
                        task = self.mgmuse_retry_q.popleft()
                        break
                    if allow_overflow and self.flowsmuse_retry_q and self._is_flowsmuse_in_cooldown():
                        task = self.flowsmuse_retry_q.popleft()
                        break
                    self.cv.wait(timeout=2.0)
                self.in_flight += 1
                self.topai_active += 1

            try:
                res = topai_api.execute_single_clip_task(
                    self.cfg,
                    self.runs_dir,
                    task.story_id,
                    task.idx,
                    provider="topai",
                    use_adjust_note=(task.pass_idx > 0),
                    mode=self.mode,
                    story_lock=self.story_locks[task.story_id],
                    topai_key_ring=self.topai_keys,
                    mgmuse_keys=self.mgmuse_keys,
                    flowsmuse_keys=self.flowsmuse_keys,
                    topai_models_cache=self._get_topai_models(),
                    mgmuse_upload_cache=self.mgmuse_upload_cache,
                    flowsmuse_upload_cache=self.flowsmuse_upload_cache,
                    topai_upload_cache=self.topai_upload_cache,
                    upload_cache_lock=self.upload_cache_lock,
                    topai_worker_slot=worker_id - 1,
                    prefer_strict_frame0=(task.pass_idx > 0 or task.mgmuse_frame0_blocked or task.flowsmuse_frame0_blocked),
                )
            except Exception as exc:
                res = {"status": "infra_error", "provider": "topai", "error": str(exc)}
            finally:
                with self.cv:
                    self.in_flight -= 1
                    self.topai_active -= 1
                    self.cv.notify_all()

            if res.get("status") == "provider_cooldown":
                time.sleep(30.0)
            self._handle_result(task, "topai", res)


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
    videos_failed = sum(1 for i in range(1, 11) if vmap.get(f"{i:02d}") in ("failed", "stopped_policy_no_soften"))
    videos_stopped_no_soften = [f"{i:02d}" for i in range(1, 11) if vmap.get(f"{i:02d}") == "stopped_policy_no_soften"]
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
        "videos_stopped_no_soften": videos_stopped_no_soften,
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
        steps = run_payload.get("steps")
        step_err = steps.get(failed_step, {}).get("error") if (isinstance(steps, dict) and failed_step and isinstance(steps.get(failed_step), dict)) else None
        item["failed_step"] = failed_step
        item["error"] = run_payload.get("error") or step_err or (stderr_text.strip()[-500:] if stderr_text else f"exit {returncode}")
    return item


_REPORT_WRITE_LOCK = threading.Lock()


def _write_batch_reports(
    runs_dir: Path,
    report: dict[str, Any],
    *,
    write_stamped: bool = True,
) -> tuple[Path, Path]:
    latest_json = runs_dir / "batch_latest.json"
    latest_md = runs_dir / "batch_latest.md"
    text_json = json.dumps(report, ensure_ascii=False, indent=2)
    vp = report.get("video_pool") or {}
    md_lines = [
        "# Batch Run Summary (2-Pipeline Hybrid)",
        "",
        f"- Started: `{report['started_at']}` | Updated: `{report['finished_at']}` | Elapsed: `{report['elapsed_sec']}s`",
        f"- Requested: `{report['count']}` | Content Parallel: `{report['parallel']}` | Buffer: `{report.get('buffer_stories', 100)}` | "
        f"MGMUSE Workers: `{report.get('mgmuse_workers')}` | MuseFlows Workers: `{report.get('flowsmuse_workers', 0)}` | TopAI SV59 Workers: `{report.get('topai_workers')}`",
        f"- Content: **{report['succeeded']}/{report['attempted']} OK** | Videos: **{vp.get('clips_done', 0)}/{vp.get('clips_enqueued', 0)}** "
        f"(MGMUSE={vp.get('mgmuse_done', 0)}, MuseFlows={vp.get('flowsmuse_done', 0)}, TopAI={vp.get('topai_done', 0)}, fail={vp.get('clips_failed', 0)})",
        "",
        "| Story ID | Title | Content | Videos | Elapsed | Export Dir |",
        "| --- | --- | --- | ---: | ---: | --- |",
    ]
    for s in report["stories"]:
        if s.get("skipped"):
            continue
        md_lines.append(
            f"| `{s.get('story_id') or '-'}` | {s.get('title') or '-'} | {'PASS' if s.get('ok') else 'FAIL'} "
            f"| {s.get('videos_done') or '-'} | {s.get('elapsed_sec', '-')}s | `{s.get('export_dir') or '-'}` |"
        )
    text_md = "\n".join(md_lines) + "\n"
    with _REPORT_WRITE_LOCK:
        if write_stamped:
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            (runs_dir / f"batch_{stamp}.json").write_text(text_json, encoding="utf-8")
        tmp_j = runs_dir / f"batch_latest.json.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
        tmp_j.write_text(text_json, encoding="utf-8")
        pm.atomic_replace(tmp_j, latest_json)
        tmp_m = runs_dir / f"batch_latest.md.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
        tmp_m.write_text(text_md, encoding="utf-8")
        pm.atomic_replace(tmp_m, latest_md)
    return latest_json, latest_md


def _trigger_excel_sync(workers: int = 4) -> None:
    excel_script = SCRIPT_DIR / "export_review_excel.py"
    if not excel_script.exists():
        return
    try:
        subprocess.run(
            [sys.executable, str(excel_script), "--workers", str(max(1, workers))],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=600,
        )
    except Exception:
        pass


def cmd_run(args: argparse.Namespace) -> int:
    if getattr(args, "export_base_dir", None):
        os.environ["STORY_VIDEO_EXPORT_DIR"] = str(args.export_base_dir).strip()
    cfg = pm.load_config()
    runs_dir = pm.get_runs_dir(cfg)
    batch_cfg = cfg.get("batch", {})
    topai_cfg = cfg.get("topai", {})

    rows_list: list[int] = []
    if getattr(args, "rows", None):
        rows_list = [int(x.strip()) for x in str(args.rows).split(",") if x.strip().isdigit()]
    resume_sids = [x.strip() for x in str(getattr(args, "resume_story_ids", None) or "").split(",") if x.strip()]
    drain_sids = [x.strip() for x in str(getattr(args, "drain_story_ids", None) or "").split(",") if x.strip()]

    producer_tasks: list[tuple[str, Any]] = [("resume", sid) for sid in resume_sids] + [("row", r) for r in rows_list]
    if producer_tasks:
        count = len(producer_tasks)
    elif drain_sids:
        count = 0
    else:
        count = max(1, int(args.count))
    parallel = max(1, min(count, int(args.parallel or batch_cfg.get("content_parallel", 6)))) if count > 0 else 1
    mode = str(args.mode or topai_cfg.get("default_mode", "15s")).lower()
    buffer_stories = max(1, int(args.buffer if args.buffer is not None else batch_cfg.get("buffer_stories", 100)))
    mgmuse_workers = int(args.mgmuse_workers if args.mgmuse_workers is not None else batch_cfg.get("mgmuse_workers", 12))
    flowsmuse_workers = int(args.flowsmuse_workers if args.flowsmuse_workers is not None else batch_cfg.get("flowsmuse_workers", 10))
    topai_workers = int(args.topai_workers if args.topai_workers is not None else batch_cfg.get("topai_workers", 8))
    excel_every = max(1, int(batch_cfg.get("excel_sync_every_n_stories", 10)))

    publish = not bool(args.no_publish)
    with_video = not bool(args.no_video)
    force_new = not bool(args.resume_existing)

    claim_lock = threading.Lock()
    claimed_ids: set[str] = set()
    stop_event = threading.Event()
    results_lock = threading.Lock()
    results: list[dict[str, Any]] = []
    started_at = pm.now_iso()
    t0 = time.monotonic()

    buffer_sem = threading.Semaphore(buffer_stories) if with_video else None
    excel_pool = ThreadPoolExecutor(max_workers=1)
    excel_fut: Any = None
    finalized_counter = {"n": 0}
    cb_cfg = cfg.get("circuit_breakers", {}) or {}
    cb_enabled = bool(cb_cfg.get("enabled", True))
    cb_min_stories = max(3, int(cb_cfg.get("early_gate_min_content_stories", 5) or 5))
    cb_max_audit_fail_rate = float(cb_cfg.get("early_gate_max_audit_fail_rate", 0.40) or 0.40)
    cb_max_img_fail_rate = float(cb_cfg.get("early_gate_max_image_fail_rate", 0.20) or 0.20)
    cb_min_free_gb = float(cb_cfg.get("min_free_disk_gb", 5.0) or 5.0)
    content_breaker_state: dict[str, Any] = {"tripped": False, "reason": ""}

    def _refresh_report(in_progress: bool = True, write_stamped: bool = False) -> tuple[Path, Path]:
        with results_lock:
            snap_stories = sorted(results, key=lambda x: int(x.get("slot", 999)))
        att = [r for r in snap_stories if not r.get("skipped")]
        ok_cnt = sum(1 for r in att if r.get("ok"))
        skip_cnt = sum(1 for r in snap_stories if r.get("skipped"))
        vp_snap = video_pool.snapshot() if video_pool is not None else {}
        cb_tripped = bool(content_breaker_state.get("tripped") or vp_snap.get("video_breaker_tripped"))
        cb_reason = content_breaker_state.get("reason") or vp_snap.get("video_breaker_reason") or ""
        rep = {
            "ok": (not in_progress) and (len(att) - ok_cnt == 0) and ok_cnt > 0 and not stop_event.is_set(),
            "in_progress": in_progress,
            "started_at": started_at,
            "finished_at": pm.now_iso(),
            "elapsed_sec": round(time.monotonic() - t0, 1),
            "count": count,
            "parallel": parallel,
            "buffer_stories": buffer_stories,
            "mgmuse_workers": mgmuse_workers if with_video else 0,
            "flowsmuse_workers": flowsmuse_workers if with_video else 0,
            "topai_workers": topai_workers if with_video else 0,
            "mode": mode,
            "publish": publish,
            "with_video": with_video,
            "attempted": len(att),
            "succeeded": ok_cnt,
            "failed": len(att) - ok_cnt,
            "skipped": skip_cnt,
            "quota_stopped": stop_event.is_set() and not cb_tripped,
            "circuit_breaker_tripped": cb_tripped,
            "circuit_breaker_reason": cb_reason,
            "video_pool": vp_snap,
            "stories": snap_stories,
        }
        return _write_batch_reports(runs_dir, rep, write_stamped=write_stamped)

    def _on_story_finalized(sid: str, done_c: int, fail_c: int) -> None:
        nonlocal excel_fut
        exp_dir = pm.resolve_export_dir(cfg, runs_dir, sid)
        with results_lock:
            for item in results:
                if item.get("story_id") == sid:
                    item["videos_done"] = f"{done_c}/10"
                    item["videos_failed"] = fail_c
                    item["video_status"] = "done" if done_c == 10 else "in_progress"
                    if exp_dir:
                        item["export_dir"] = str(exp_dir)
            finalized_counter["n"] += 1
            n_fin = finalized_counter["n"]
        _refresh_report(in_progress=True, write_stamped=False)
        if n_fin % excel_every == 0 and (excel_fut is None or excel_fut.done()):
            excel_fut = excel_pool.submit(_trigger_excel_sync, 4)

    video_pool: GlobalVideoPool | None = None
    if with_video:
        video_pool = GlobalVideoPool(
            cfg,
            runs_dir,
            mode=mode,
            mgmuse_workers=mgmuse_workers,
            flowsmuse_workers=flowsmuse_workers,
            topai_workers=topai_workers,
            buffer_sem=buffer_sem,
            on_story_finalized=_on_story_finalized,
            stop_event=stop_event,
        )
        video_pool.start()
        if drain_sids:
            enq_drain = 0
            for dsid in drain_sids:
                claimed_ids.add(dsid)
                video_pool.enqueue_story(dsid, release_buffer=False)
                enq_drain += 1
            _log(f"[VideoPool] Enqueued {enq_drain} completed Part-1 stories immediately for parallel video rendering.")
        if not force_new:
            # When --resume-existing is active, also drain existing valid Part-1 stories whose videos were interrupted
            manifest0 = pm.load_manifest(runs_dir)
            pending_p1: list[str] = []
            for s in manifest0.get("stories", []):
                if s.get("content_status") != "done" or s.get("video_status") == "done":
                    continue
                ed_raw = s.get("export_dir")
                if not ed_raw or not Path(ed_raw).exists():
                    continue
                sdir0 = pm.resolve_story_dir(cfg, runs_dir, s["story_id"])
                if not (sdir0 / "state.json").exists():
                    continue
                pending_p1.append(s["story_id"])
            for p1_sid in pending_p1:
                claimed_ids.add(p1_sid)
                video_pool.enqueue_story(p1_sid, release_buffer=False)
            if pending_p1:
                _log(f"[VideoPool] Auto-resumed {len(pending_p1)} existing Part-1 stories into video pool: {', '.join(pending_p1[:8])}{'...' if len(pending_p1) > 8 else ''}")

    def _produce_one(slot_idx: int) -> dict[str, Any]:
        if stop_event.is_set():
            return {"slot": slot_idx, "skipped": True, "reason": "stopped_due_to_quota"}
        if cb_enabled:
            try:
                free_gb = _check_export_disk_free_gb(cfg)
                if free_gb < cb_min_free_gb:
                    with results_lock:
                        if not content_breaker_state["tripped"]:
                            content_breaker_state["tripped"] = True
                            content_breaker_state["reason"] = f"disk_free_gb={free_gb:.2f}GB < min={cb_min_free_gb:.1f}GB"
                            stop_event.set()
                            _log(
                                f"[CIRCUIT BREAKER][DISK_SPACE_LOW] {content_breaker_state['reason']} "
                                "-> stopping NEW story claims to prevent 0-byte file truncation."
                            )
                    return {"slot": slot_idx, "skipped": True, "reason": "stopped_due_to_low_disk"}
            except Exception:
                pass
        if buffer_sem is not None:
            while not buffer_sem.acquire(timeout=1.0):
                if stop_event.is_set():
                    return {"slot": slot_idx, "skipped": True, "reason": "stopped_due_to_quota"}

        task_spec = producer_tasks[slot_idx - 1] if (producer_tasks and slot_idx - 1 < len(producer_tasks)) else None
        is_explicit_resume = False
        if task_spec is not None and task_spec[0] == "resume":
            sid = str(task_spec[1])
            with claim_lock:
                claimed_ids.add(sid)
            claimed = {"ok": True, "story_id": sid, "resumed": True}
            is_explicit_resume = True
        else:
            target_row = int(task_spec[1]) if (task_spec is not None and task_spec[0] == "row") else None
            claimed = _claim_next_story(
                force_new=(True if target_row is not None else force_new),
                claim_lock=claim_lock,
                claimed_ids=claimed_ids,
                row_index=target_row,
            )
            if not claimed.get("ok"):
                if buffer_sem is not None:
                    buffer_sem.release()
                return {"slot": slot_idx, "ok": False, "story_id": None, "failed_step": "start-from-sheet", "error": claimed.get("error")}
            sid = str(claimed["story_id"])

        cmd = [
            sys.executable,
            str(SCRIPT_DIR / "openai_content.py"),
            "run-part1",
            "--story-id",
            sid,
            "--mode",
            mode,
            "--no-quota",
            "--skip-excel",
            "--compact",
        ]
        if is_explicit_resume or claimed.get("resumed") or not force_new:
            cmd.append("--resume")
        if publish:
            cmd.append("--publish")

        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUNBUFFERED"] = "1"
        env["OPENAI_TRACK_QUOTA"] = "0"

        st0 = time.monotonic()
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", env=env)
        elapsed = time.monotonic() - st0
        payload = _parse_last_json(proc.stdout)
        if _is_quota_error(payload, proc.stderr, proc.stdout):
            stop_event.set()

        summary = _collect_story_summary(cfg, runs_dir, sid, payload, proc.returncode, elapsed, proc.stderr)
        summary["slot"] = slot_idx
        if _is_quota_error(payload, proc.stderr, proc.stdout):
            summary["quota_exhausted"] = True

        with results_lock:
            results.append(summary)
            # Pipeline 1 (Content) independent early-batch breaker (never triggers on video failures)
            if cb_enabled and not content_breaker_state["tripped"]:
                att_c = [r for r in results if not r.get("skipped")]
                aud_checked = [r for r in att_c if str(r.get("audit_verdict") or "").upper() in ("PASS", "WARN", "FAIL")]
                if len(aud_checked) >= cb_min_stories:
                    aud_fails = sum(1 for r in aud_checked if str(r.get("audit_verdict") or "").upper() == "FAIL")
                    aud_rate = aud_fails / max(1, len(aud_checked))
                    if aud_rate > cb_max_audit_fail_rate:
                        content_breaker_state["tripped"] = True
                        content_breaker_state["reason"] = f"audit_fail_rate={aud_rate:.1%} ({aud_fails}/{len(aud_checked)}) > {cb_max_audit_fail_rate:.0%}"
                img_checked = [r for r in att_c if r.get("images_ok") in (True, False)]
                if not content_breaker_state["tripped"] and len(img_checked) >= cb_min_stories:
                    img_fails = sum(1 for r in img_checked if r.get("images_ok") is False)
                    img_rate = img_fails / max(1, len(img_checked))
                    if img_rate > cb_max_img_fail_rate:
                        content_breaker_state["tripped"] = True
                        content_breaker_state["reason"] = f"image_fail_rate={img_rate:.1%} ({img_fails}/{len(img_checked)}) > {cb_max_img_fail_rate:.0%}"
                if content_breaker_state["tripped"]:
                    stop_event.set()
                    _log(
                        f"[CIRCUIT BREAKER][CONTENT_EARLY_GATE] {content_breaker_state['reason']} "
                        "-> stopping NEW story claims (in-flight stories & video pool continue cleanly)."
                    )

        # Immediately push 10 clips into Pipeline 2 (Global Video Pool) without waiting!
        if video_pool is not None:
            if summary.get("ok") and summary.get("content_status") == "done":
                video_pool.enqueue_story(sid)
            elif buffer_sem is not None:
                buffer_sem.release()

        _refresh_report(in_progress=True, write_stamped=False)
        return summary

    try:
        if count > 0:
            with ThreadPoolExecutor(max_workers=parallel) as content_pool:
                futs = [content_pool.submit(_produce_one, i) for i in range(1, count + 1)]
                for f in as_completed(futs):
                    try:
                        f.result()
                    except Exception as exc:
                        _log(f"[Producer] Worker exception: {exc}")

        if video_pool is not None:
            video_pool.mark_producer_done()
            _log("[Batch] All Content Producer jobs finished; waiting for Global Video Pool to drain...")
            video_pool.wait_until_drained()

        if excel_fut is not None:
            try:
                excel_fut.result()
            except Exception:
                pass
        _trigger_excel_sync(workers=8)
    finally:
        excel_pool.shutdown(wait=False)

    latest_json, latest_md = _refresh_report(in_progress=False, write_stamped=True)
    report = json.loads(latest_json.read_text(encoding="utf-8"))
    report["batch_report_json"] = str(latest_json)
    report["batch_report_md"] = str(latest_md)
    if getattr(args, "compact", False):
        print(json.dumps(report, ensure_ascii=False, separators=(",", ":")))
    else:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


def cmd_drain_videos(args: argparse.Namespace) -> int:
    """Drain all existing Part-1 stories in manifest.json using the Hybrid Global Video Pool."""
    cfg = pm.load_config()
    runs_dir = pm.get_runs_dir(cfg)
    batch_cfg = cfg.get("batch", {})
    mode = str(args.mode or cfg.get("topai", {}).get("default_mode", "15s")).lower()
    mgmuse_workers = int(args.mgmuse_workers if args.mgmuse_workers is not None else batch_cfg.get("mgmuse_workers", 12))
    flowsmuse_workers = int(args.flowsmuse_workers if args.flowsmuse_workers is not None else batch_cfg.get("flowsmuse_workers", 10))
    topai_workers = int(args.topai_workers if args.topai_workers is not None else batch_cfg.get("topai_workers", 8))

    manifest = pm.load_manifest(runs_dir)
    if args.story_ids:
        targets = list(args.story_ids)
    else:
        targets = [
            s["story_id"]
            for s in manifest.get("stories", [])
            if s.get("content_status") == "done" and s.get("video_status") != "done"
        ]
    if not targets:
        print(json.dumps({"ok": True, "drained": [], "message": "No pending Part-1 stories need videos."}))
        return 0

    pool = GlobalVideoPool(
        cfg,
        runs_dir,
        mode=mode,
        mgmuse_workers=mgmuse_workers,
        flowsmuse_workers=flowsmuse_workers,
        topai_workers=topai_workers,
    )
    pool.start()
    for sid in targets:
        pool.enqueue_story(sid)
    pool.mark_producer_done()
    pool.wait_until_drained()
    _trigger_excel_sync(workers=8)
    out = {"ok": True, "drained": targets, "video_pool": pool.snapshot()}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Decoupled 2-Pipeline Batch Orchestrator (Content Producer + Hybrid Global Video Pool)")
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="Run N stories across decoupled Content Producer + Hybrid Global Video Pool")
    r.add_argument("--count", type=int, default=5, help="Total stories to create (default: 5)")
    r.add_argument("--rows", default=None, help="Optional comma-separated Content AI row indices to run (e.g. '72,132,182')")
    r.add_argument("--resume-story-ids", default=None, help="Optional comma-separated existing story_ids to resume via run-part1 --resume in parallel with --rows")
    r.add_argument("--drain-story-ids", default=None, help="Optional comma-separated completed Part-1 story_ids to enqueue directly into GlobalVideoPool immediately")
    r.add_argument("--export-base-dir", default=None, help="Optional export base directory override (sets STORY_VIDEO_EXPORT_DIR)")
    r.add_argument("--parallel", type=int, default=None, help="Content Producer concurrency (default from config.json: 6)")
    r.add_argument("--buffer", type=int, default=None, help="Max stories buffered ahead of video pool (default: 100)")
    r.add_argument("--mgmuse-workers", type=int, default=None, help="MGMUSE priority workers (default: 12)")
    r.add_argument("--flowsmuse-workers", type=int, default=None, help="MuseFlows priority workers (default: 10)")
    r.add_argument("--topai-workers", type=int, default=None, help="TopAI SV59 hybrid workers (default: 8; 0=cheap-tiers+fallback)")
    r.add_argument("--mode", choices=["15s"], default="15s", help="Video duration mode (15s)")
    r.add_argument("--no-publish", action="store_true", help="Skip CMS publishing")
    r.add_argument("--no-video", action="store_true", help="Skip video generation (Content Producer only)")
    r.add_argument("--resume-existing", action="store_true", help="Allow resuming existing in_progress story")
    r.add_argument("--compact", action="store_true", help="Print compact single-line JSON summary")
    r.set_defaults(func=cmd_run)

    d = sub.add_parser("drain-videos", help="Drain pending Part-1 stories through the Hybrid Global Video Pool")
    d.add_argument("--story-ids", nargs="*", default=None, help="Optional specific story IDs to drain")
    d.add_argument("--mgmuse-workers", type=int, default=None, help="MGMUSE priority workers (default: 12)")
    d.add_argument("--flowsmuse-workers", type=int, default=None, help="MuseFlows priority workers (default: 10)")
    d.add_argument("--topai-workers", type=int, default=None, help="TopAI SV59 hybrid workers (default: 8; 0=cheap-tiers+fallback)")
    d.add_argument("--mode", choices=["15s"], default="15s")
    d.set_defaults(func=cmd_drain_videos)
    return p


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
