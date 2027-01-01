"""Official TopAI REST API client supporting configurable N-tier model chains (--mode 15s: SV20->SV3(720p), --mode 20s: SV20->SV4)."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import struct
import sys
import threading
import time
import uuid
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, as_completed, wait
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests

SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPT_DIR.parent
LOCAL_CONFIG_PATH = SKILL_DIR / "config.local.json"
BASE_URL = "https://topai.io.vn/api"

sys.path.insert(0, str(SCRIPT_DIR))
import audio_bgm  # noqa: E402
import flowsmuse_api  # noqa: E402
import mgmuse_api  # noqa: E402
import pipeline_manager as pm  # noqa: E402
import validators  # noqa: E402


def load_api_keys() -> list[str]:
    """Load all configured TopAI API keys (env vars + config.local.json + config.json), deduplicated."""
    keys: list[str] = []

    def _add(val: Any) -> None:
        s = str(val or "").strip()
        if s and not s.startswith("YOUR_") and s not in keys:
            keys.append(s)

    env_multi = os.environ.get("TOPAI_API_KEYS", "").strip()
    if env_multi:
        for item in env_multi.split(","):
            _add(item)
    _add(os.environ.get("TOPAI_API_KEY", ""))

    if LOCAL_CONFIG_PATH.exists():
        data = json.loads(LOCAL_CONFIG_PATH.read_text(encoding="utf-8"))
        for item in data.get("topai_api_keys", []) or []:
            _add(item)
        _add(data.get("topai_api_key", ""))

    cfg = pm.load_config()
    for item in cfg.get("topai", {}).get("api_keys", []) or []:
        _add(item)
    _add(cfg.get("topai", {}).get("api_key", ""))

    if not keys:
        raise RuntimeError("Missing TopAI API key (set TOPAI_API_KEY or topai_api_key/topai_api_keys in config.local.json).")
    return keys


def load_api_key() -> str:
    return load_api_keys()[0]


def _is_key_balance_or_rate_error(err_msg: str) -> bool:
    low = err_msg.lower()
    return any(
        tok in low
        for tok in (
            "http 402",
            "http 429",
            "số dư tài khoản không đủ",
            "không đủ số dư",
            "insufficient balance",
            "too many requests",
            "rate limit",
        )
    )


def headers(api_key: str, extra: dict[str, str] | None = None) -> dict[str, str]:
    h = {"X-API-Key": api_key}
    if extra:
        h.update(extra)
    return h


def _is_retryable_status(status_code: int) -> bool:
    return status_code >= 500 or status_code == 429


def sync_models(api_key: str, attempts: int = 3) -> list[dict[str, Any]]:
    last_exc: Exception | None = None
    for attempt in range(attempts):
        try:
            r = requests.get(f"{BASE_URL}/v1/models/sync", headers=headers(api_key), timeout=30)
            if _is_retryable_status(r.status_code):
                raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
            r.raise_for_status()
            return r.json().get("active", [])
        except (requests.RequestException, ValueError, RuntimeError) as exc:
            last_exc = exc
            if attempt < attempts - 1:
                time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"sync_models failed after {attempts} attempts: {last_exc}")


def estimate_cost(api_key: str, payload: dict[str, Any]) -> int | None:
    try:
        r = requests.post(
            f"{BASE_URL}/v1/generations/estimate",
            headers=headers(api_key, {"Content-Type": "application/json"}),
            json=payload,
            timeout=20,
        )
        if r.status_code == 200:
            return int(r.json().get("cost", 999999))
    except Exception:
        return None
    return None


def upload_image(api_key: str, image_path: Path, attempts: int = 3) -> str:
    last_exc: Exception | None = None
    for attempt in range(attempts):
        try:
            with image_path.open("rb") as f:
                r = requests.post(
                    f"{BASE_URL}/account/ai/uploads",
                    headers=headers(api_key),
                    files={"file": (image_path.name, f, "image/png")},
                    timeout=60,
                )
            if _is_retryable_status(r.status_code):
                raise RuntimeError(f"Upload HTTP {r.status_code}: {r.text[:200]}")
            r.raise_for_status()
            url = r.json().get("url")
            if not url:
                raise RuntimeError(f"Upload returned no URL: {r.text}")
            return str(url)
        except (requests.RequestException, ValueError, RuntimeError) as exc:
            last_exc = exc
            if attempt < attempts - 1:
                time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"upload_image failed after {attempts} attempts: {last_exc}")


def sanitize_video_prompt(prompt: str) -> str:
    """Normalize SPEAKER -> LISTENER tags and strip internal Frame-0 metadata headers before sending to TopAI Video."""
    prompt = validators.repair_mojibake(prompt)
    cleaned_lines: list[str] = []
    skip_next_value = False
    for line in prompt.splitlines():
        s = line.strip()
        if skip_next_value:
            skip_next_value = False
            if s and not re.match(r"^(?:CAMERA|CHARACTER|FIRST|FRAME|15-SECOND|\d{2}\.\d{2})", s, re.IGNORECASE):
                continue
        if re.match(r"^SCRIPT\s+\d{1,2}\s*$", s, re.IGNORECASE):
            continue
        if re.match(r"^SCENE ANCHOR:\s*$", s, re.IGNORECASE):
            continue
        if re.match(r"^FRAME 0\s*[—–-]\s*REFERENCE IMAGE AND EYELINE LOCK:\s*$", s, re.IGNORECASE):
            continue
        if re.match(r"^(?:FIRST SPEAKER|FIRST LISTENER|FIRST DIALOGUE TARGET):\s*$", s, re.IGNORECASE):
            skip_next_value = True
            continue
        if re.match(r"^(?:FIRST SPEAKER|FIRST LISTENER|FIRST DIALOGUE TARGET):\s+.+$", s, re.IGNORECASE):
            continue
        if re.match(r"^FRAME 0 LOCK:\s*$", s, re.IGNORECASE):
            skip_next_value = True
            continue
        if re.match(r"^FRAME 0 LOCK:\s+.+$", s, re.IGNORECASE):
            continue
        # Normalize "SPEAKER → LISTENER:" or "SPEAKER -> LISTENER:" into natural prose
        m_arrow = re.match(r"^([A-Za-z0-9_ .,'’&/\-]+?)\s*(?:→|->)\s*([A-Za-z0-9_ .,'’&/\-]+?)\s*:\s*(.*)$", s)
        if not m_arrow:
            m_arrow = re.match(r"^([A-Za-z0-9_ .,'’&/\-]+?)\s*(?:→|->)\s*([A-Za-z0-9_ .,'’&/\-]+?)$", s)
            if m_arrow:
                spk, lst = m_arrow.group(1).strip(), m_arrow.group(2).strip()
                cleaned_lines.append(f"{spk} (speaking directly to {lst}):")
                continue
        if m_arrow:
            spk, lst, rest = m_arrow.group(1).strip(), m_arrow.group(2).strip(), m_arrow.group(3).strip()
            cleaned_lines.append(f"{spk} (speaking directly to {lst}): {rest}".rstrip())
        else:
            cleaned_lines.append(line)
    out = "\n".join(cleaned_lines)
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out.strip()


def _quick_auto_heal_check(mp4_path: Path, target_dur: float = 15.0) -> str | None:
    """A4: Fast ~0.4s FFmpeg check catching 100%-precision severe render failures (frame0_reset_loop, black_tail, short/corrupt)."""
    import subprocess

    try:
        import imageio_ffmpeg
        ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        ffmpeg_exe = "ffmpeg"
    try:
        import numpy as np
    except Exception:
        return None
    if not mp4_path.exists() or mp4_path.stat().st_size < 100_000:
        return "empty_or_tiny_file"
    try:
        ap = subprocess.run(
            [ffmpeg_exe, "-hide_banner", "-i", str(mp4_path), "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "pipe:1"],
            capture_output=True,
            timeout=20,
        )
        stderr = ap.stderr.decode("utf-8", errors="ignore")
        md = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", stderr)
        if md:
            dur = int(md.group(1)) * 3600 + int(md.group(2)) * 60 + float(md.group(3))
            if dur < max(8.0, float(target_dur) - 1.0):
                return f"short_duration({dur:.1f}s)"
        mr = re.search(r"Stream.*Video:.*?(\d{3,4})x(\d{3,4})", stderr)
        res_str = ""
        if mr:
            res_str = f"{mr.group(1)}x{mr.group(2)}"
            if res_str not in ("720x1280", "1080x1920", "768x1344"):
                return f"odd_resolution({res_str})"
        size_mb = mp4_path.stat().st_size / 1_000_000.0
        if res_str == "1080x1920" and size_mb < 10.0:
            return f"low_bitrate_static({size_mb:.2f}MB,1080p)"
        if res_str == "720x1280" and size_mb < 4.5:
            return f"low_bitrate_static({size_mb:.2f}MB,720p)"
        if len(ap.stdout) < 16000:
            return "no_audio_track"

        vp = subprocess.run(
            [ffmpeg_exe, "-hide_banner", "-loglevel", "error", "-i", str(mp4_path),
             "-vf", "fps=2,scale=96:170,format=gray", "-f", "rawvideo", "pipe:1"],
            capture_output=True,
            timeout=20,
        )
        fsize = 96 * 170
        nf = len(vp.stdout) // fsize
        if nf >= 10:
            frames = np.frombuffer(vp.stdout[: nf * fsize], dtype=np.uint8).reshape(nf, 170, 96).astype(np.float32)
            # 1) Pure frozen / static slideshow video (strict threshold so locked-off PA1/PA2 covert scenes never false-trigger)
            step_diffs = np.mean(np.abs(frames[1:] - frames[:-1]), axis=(1, 2))
            f0_diffs = np.mean(np.abs(frames - frames[0]), axis=(1, 2))
            if float(step_diffs.mean()) < 0.35 and float(f0_diffs.max()) < 3.0:
                return f"frozen_static_video(step_mean={float(step_diffs.mean()):.2f},f0_max={float(f0_diffs.max()):.2f})"
            # 2) Black screen at end of clip (e.g. story_259#05: mean_luma=0.0 at 14.0-14.5s)
            tail_luma = float(min(frames[-1].mean(), frames[-2].mean()))
            head_luma = float(frames[0].mean())
            if head_luma >= 20.0 and tail_luma < 5.0:
                return f"black_tail(luma={tail_luma:.1f})"
            # 3) Frame-0 hard reset loop (100% precision across batch 219-318: 242#08, 260#03, 318#05)
            if nf >= 22:
                mid_peak = float(np.max(f0_diffs[6:20]))
                late_min = float(np.min(f0_diffs[18:]))
                if mid_peak >= 45.0 and late_min <= 22.0:
                    return f"frame0_reset_loop(peak={mid_peak:.1f},late_min={late_min:.1f})"
    except Exception:
        return None
    return None


def _measure_frame0_fidelity(ref_img_path: Path, mp4_path: Path) -> tuple[str | None, dict[str, Any]]:
    """Measure Frame-0 fidelity metrics and enforce the strict drift/modesty-repaint gate.

    Calibrated on 80 real batch clips (451-458):
      - Tier A (full drop / scene or outfit replacement): global MAD >= 15.0 OR corr < 0.90 OR top2_cell_MAD >= 30.0
      - Tier B (localized modesty repaint, e.g. 457 S10 dress cover-up on identical room):
        top1_cell_MAD >= 23.0 AND top2_cell_MAD >= 19.0 AND top3_cell_MAD >= 17.5 AND min_cell_corr <= 0.72
    Returns (error_string_or_None, metrics_dict).
    """
    import io
    import subprocess

    if not ref_img_path.exists() or not mp4_path.exists():
        return None, {}
    try:
        import imageio_ffmpeg
        ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        ffmpeg_exe = "ffmpeg"
    try:
        import numpy as np
        from PIL import Image
    except Exception:
        return None, {}

    try:
        proc = subprocess.run(
            [
                ffmpeg_exe, "-hide_banner", "-loglevel", "error",
                "-i", str(mp4_path), "-vframes", "1",
                "-f", "image2pipe", "-vcodec", "png", "pipe:1",
            ],
            capture_output=True,
            timeout=15,
        )
        if proc.returncode != 0 or not proc.stdout:
            return None, {}

        w, h = 144, 256
        with Image.open(ref_img_path) as ref_im:
            a_full = np.asarray(ref_im.convert("RGB").resize((w, h), Image.Resampling.BILINEAR), dtype=np.float32)
        with Image.open(io.BytesIO(proc.stdout)) as vid_im:
            b_full = np.asarray(vid_im.convert("RGB").resize((w, h), Image.Resampling.BILINEAR), dtype=np.float32)

        # Allow ±4px camera-pan alignment on Frame 0 (e.g. SV58 HD subtle pan from Frame 0) without masking true drifts
        best_mad = float(np.mean(np.abs(a_full - b_full)))
        a, b = a_full, b_full
        best_dy, best_dx = 0, 0
        if best_mad > 8.0:
            for dy in range(-4, 5):
                for dx in range(-4, 5):
                    if dy == 0 and dx == 0:
                        continue
                    ys = slice(max(0, dy), h + min(0, dy))
                    xs = slice(max(0, dx), w + min(0, dx))
                    ry = slice(max(0, -dy), h + min(0, -dy))
                    rx = slice(max(0, -dx), w + min(0, -dx))
                    aa, bb = a_full[ry, rx], b_full[ys, xs]
                    m = float(np.mean(np.abs(aa - bb)))
                    if m < best_mad:
                        best_mad = m
                        a, b = aa, bb
                        best_dy, best_dx = dy, dx

        global_mad = best_mad
        af = a.reshape(-1) - float(a.mean())
        bf = b.reshape(-1) - float(b.mean())
        global_corr = float(np.dot(af, bf) / (float(np.linalg.norm(af)) * float(np.linalg.norm(bf)) + 1e-8))

        # 8x4 spatial grid (32 cells) for localized outfit/modesty repaint detection
        gy, gx = 8, 4
        ah, aw = a.shape[:2]
        ch, cw = ah // gy, aw // gx
        cell_mads: list[float] = []
        cell_corrs: list[float] = []
        for r in range(gy):
            for c in range(gx):
                pa = a[r * ch : (r + 1) * ch, c * cw : (c + 1) * cw]
                pb = b[r * ch : (r + 1) * ch, c * cw : (c + 1) * cw]
                cell_mads.append(float(np.mean(np.abs(pa - pb))))
                paf = pa.reshape(-1) - float(pa.mean())
                pbf = pb.reshape(-1) - float(pb.mean())
                denom = float(np.linalg.norm(paf)) * float(np.linalg.norm(pbf))
                cell_corrs.append(float(np.dot(paf, pbf) / (denom + 1e-8)) if denom > 500.0 else 1.0)

        cell_mads.sort(reverse=True)
        top1, top2, top3 = cell_mads[0], cell_mads[1], cell_mads[2]
        min_cc = min(cell_corrs)
        metrics: dict[str, Any] = {
            "global_mad": round(global_mad, 2),
            "global_corr": round(global_corr, 4),
            "shift_dy": best_dy,
            "shift_dx": best_dx,
            "top1": round(top1, 2),
            "top2": round(top2, 2),
            "top3": round(top3, 2),
            "min_cc": round(min_cc, 4),
        }

        if global_mad >= 15.0 or global_corr < 0.90 or top2 >= 30.0:
            return f"frame0_drift(mad={global_mad:.1f},corr={global_corr:.2f},top2={top2:.1f})", metrics
        if top1 >= 23.0 and top2 >= 19.0 and top3 >= 17.5 and min_cc <= 0.72:
            return f"frame0_modesty_repaint(top1={top1:.1f},top2={top2:.1f},top3={top3:.1f},min_cc={min_cc:.2f})", metrics
        return None, metrics
    except Exception:
        return None, {}


def _check_frame0_fidelity(ref_img_path: Path, mp4_path: Path) -> str | None:
    """Fast ~0.25s FFmpeg gate catching silent Frame-0 drops and localized modesty repaints."""
    err, _ = _measure_frame0_fidelity(ref_img_path, mp4_path)
    return err


_QUALITY_STATS_LOCK = threading.Lock()


def _append_quality_stat(runs_dir: Path, entry: dict[str, Any]) -> None:
    """Append a structured quality/gate telemetry record to provider_quality_stats.jsonl."""
    try:
        path = runs_dir / "provider_quality_stats.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps({"at": pm.now_iso(), **entry}, ensure_ascii=False) + "\n"
        with _QUALITY_STATS_LOCK:
            with path.open("a", encoding="utf-8") as f:
                f.write(line)
    except Exception:
        pass


def resolve_script_path(story_dir: Path, idx: str, suffix: str = "") -> Path:
    """Resolve script_XX<suffix>.txt inside the story scripts directory."""
    return story_dir / "scripts" / f"script_{idx}{suffix}.txt"


def get_mode_spec(cfg: dict[str, Any], mode: str | None) -> dict[str, Any]:
    """Resolve mode configuration ('15s' or '20s') with N-tier model_chain from config.json."""
    topai_cfg = cfg["topai"]
    chosen = str(mode or topai_cfg.get("default_mode", "15s")).lower()
    modes = topai_cfg.get("modes", {})
    if chosen in modes:
        raw = dict(modes[chosen])
        chain = raw.get("model_chain")
        if not chain:
            chain = [
                {"model": raw.get("priority_model", "minimax-h3-3"), "server": raw.get("priority_server", "sv20")},
                {"model": raw.get("fallback_model", "h3-max-768p"), "server": raw.get("fallback_server", "sv32")},
            ]
        raw["mode"] = chosen
        raw["model_chain"] = [dict(t) for t in chain]
        raw.setdefault("priority_model", raw["model_chain"][0]["model"])
        raw.setdefault("priority_server", raw["model_chain"][0]["server"])
        if len(raw["model_chain"]) > 1:
            raw.setdefault("fallback_model", raw["model_chain"][1]["model"])
            raw.setdefault("fallback_server", raw["model_chain"][1]["server"])
        return raw

    default_chain = [
        {"model": "minimax-h3-3", "server": "sv20", "label": "SV20 (15s)"},
        {"model": "minimax-h3-turbo", "server": "sv3", "label": "SV3 (720p)"},
    ]
    return {
        "mode": chosen,
        "duration_seconds": int(topai_cfg.get("duration_seconds", 15)),
        "model_chain": default_chain,
        "priority_model": default_chain[0]["model"],
        "priority_server": default_chain[0]["server"],
        "fallback_model": default_chain[1]["model"],
        "fallback_server": default_chain[1]["server"],
    }


def build_model_payload(
    model_id: str,
    server_id: str,
    prompt: str,
    image_url: str | None = None,
    duration: str = "20",
) -> dict[str, Any]:
    """Build generation payload uniformly for any supported 20s or 15s TopAI model."""
    dur = str(duration)
    if model_id == "minimax-h3-3":
        payload: dict[str, Any] = {
            "model": model_id,
            "server": server_id or "sv20",
            "prompt": prompt,
            "mode": "first_last" if image_url else "free_create",
            "audio_mode": "native",
            "aspect_ratio": "9:16",
            "resolution": "720",
            "duration": dur,
            "audio": True,
        }
        if image_url:
            payload["image_urls"] = [image_url]
        return payload

    if model_id == "muse-video-8":
        payload = {
            "model": model_id,
            "server": server_id or "sv59",
            "prompt": prompt,
            "aspect_ratio": "9:16",
            "duration": dur,
            "upscale4k": "goc",
        }
        if image_url:
            payload["image_url"] = image_url
        return payload

    if model_id == "muse-video-7":
        payload = {
            "model": model_id,
            "server": server_id or "sv58",
            "prompt": prompt,
            "aspect_ratio": "9:16",
            "duration": int(dur),
            "upscale4k": "goc",
        }
        if image_url:
            payload["image_urls"] = [image_url]
        return payload

    if model_id == "muse-video-hd":
        payload = {
            "model": model_id,
            "server": server_id or "sv58",
            "prompt": prompt,
            "aspect_ratio": "9:16",
            "duration": int(dur),
            "resolution": "1080p",
        }
        if image_url:
            payload["image_urls"] = [image_url]
        return payload

    if model_id == "muse-video-2":
        payload = {
            "model": model_id,
            "server": server_id or "sv47",
            "mode": "i2v" if image_url else "t2v",
            "prompt": prompt,
            "aspect_ratio": "9:16",
            "duration": int(dur),
            "length": int(dur),
            "style": "ai_generate",
            "upscale4k": "goc",
        }
        if image_url:
            payload["image_url"] = image_url
        return payload

    if model_id in ("muse-video-9", "muse-sv1", "muse-sv3"):
        payload = {
            "model": model_id,
            "server": server_id or "sv62",
            "prompt": prompt,
            "aspect_ratio": "9:16",
            "resolution": "1080p-upscale",
            "duration": dur,
        }
        if image_url:
            payload["image_url"] = image_url
        return payload

    if model_id == "muse-video-12":
        payload = {
            "model": model_id,
            "server": server_id or "sv15",
            "prompt": prompt,
            "aspect_ratio": "9:16",
            "duration": dur,
            "upscale4k": "goc",
        }
        if image_url:
            payload["reference_image_urls"] = [image_url]
        return payload

    if model_id == "minimax-h3-khuyen-mai":
        payload = {
            "model": model_id,
            "server": server_id or "sv57",
            "prompt": prompt,
            "aspect_ratio": "9:16",
            "resolution": "608p",
            "duration": dur,
        }
        if image_url:
            payload["image_urls"] = [image_url]
        return payload

    if model_id == "studio-video-ai":
        payload = {
            "model": model_id,
            "server": server_id or "sv4",
            "prompt": prompt,
            "duration": dur,
            "aspect_ratio": "9:16",
            "resolution": "720p",
            "enable_audio": "true",
        }
        if image_url:
            payload["image_url"] = image_url
        return payload

    if model_id in ("h3-max-768p", "h3-max-1080p", "h3-max-480p"):
        payload = {
            "model": model_id,
            "server": server_id or "sv32",
            "prompt": prompt,
            "aspect_ratio": "9:16",
            "duration": dur,
            "prompt_mode": "disabled",
            "upscale4k": "goc",
        }
        if image_url:
            payload["image_urls"] = [image_url]
        return payload

    if model_id in ("h3-max-turbo-768p", "h3-max-turbo-1080p", "h3-max-turbo-480p"):
        payload = {
            "model": model_id,
            "server": server_id or "sv32",
            "prompt": prompt,
            "aspect_ratio": "9:16",
            "duration": dur,
            "prompt_mode": "disabled",
            "upscale4k": "goc",
        }
        if image_url:
            payload["image_url"] = image_url
        return payload

    if model_id in ("minimax-h3-max-v2-720p", "minimax-h3-s8-720p"):
        payload = {
            "model": model_id,
            "server": server_id or "sv33",
            "prompt": prompt,
            "aspect_ratio": "9:16",
            "duration": dur,
            "upscale4k": "goc",
        }
        if image_url:
            payload["image_url"] = image_url
        return payload

    if model_id in ("h3-minimax-vip1", "minimax-h3-turbo"):
        payload = {
            "model": model_id,
            "server": server_id or "sv3",
            "prompt": prompt,
            "quality": "720p",
            "duration": dur,
            "aspect_ratio": "9:16",
            "n": "1",
        }
        if image_url:
            payload["image_urls"] = [image_url]
        return payload

    if model_id == "omni-flash-1-2":
        payload = {
            "model": model_id,
            "server": server_id or "sv25",
            "mode": "i2v" if image_url else "t2v",
            "prompt": prompt,
            "aspect_ratio": "9:16",
            "resolution": "720p",
            "duration": dur,
        }
        if image_url:
            payload["image_url"] = image_url
        return payload

    if model_id == "grok-imagine-video-1.5":
        payload = {
            "model": model_id,
            "server": server_id or "sv9",
            "mode": "15:i2v" if image_url else "15:t2v",
            "prompt": prompt,
            "aspect_ratio": "9:16",
            "duration": dur,
            "resolution": "1080p",
        }
        if image_url:
            payload["image_url"] = image_url
        return payload

    if model_id == "grok-video-15":
        payload = {
            "model": model_id,
            "server": server_id or "sv22",
            "mode": "i2v" if image_url else "t2v",
            "prompt": prompt,
            "aspect_ratio": "9:16",
            "seconds": dur,
            "resolution": "1080p",
        }
        if image_url:
            payload["image_url"] = image_url
        return payload

    if model_id == "grok-video":
        payload = {
            "model": model_id,
            "server": server_id or "sv53",
            "prompt": prompt,
            "aspect_ratio": "9:16",
            "duration": dur,
            "resolution": "1080p",
        }
        if image_url:
            payload["image_url"] = image_url
        return payload

    if model_id == "omni-flash-1-2-2":
        payload = {
            "model": model_id,
            "server": server_id or "sv39",
            "prompt": prompt,
            "aspect_ratio": "9:16",
            "resolution": "720p",
            "duration": dur,
        }
        if image_url:
            payload["image_url"] = image_url
        return payload

    if model_id == "kling-3-pro-1080p":
        payload = {
            "model": model_id,
            "server": server_id or "sv32",
            "prompt": prompt[:2500],
            "aspect_ratio": "9:16",
            "resolution": "1080p",
            "duration": dur,
        }
        if image_url:
            payload["image_url"] = image_url
        return payload

    if model_id == "minimax-h3-i2v":
        payload = {
            "model": model_id,
            "server": server_id or "sv4",
            "prompt": prompt,
            "aspect_ratio": "9:16",
            "duration": dur,
            "upscale4k": "goc",
        }
        if image_url:
            payload["image_url"] = image_url
        return payload

    if model_id == "gemini-omni-1.2-flash":
        payload = {
            "model": model_id,
            "server": server_id or "sv7",
            "prompt": prompt,
            "duration": dur,
            "size": "9:16",
            "resolution": "720p",
        }
        if image_url:
            payload["image_urls"] = [image_url]
        return payload

    raise ValueError(f"Unsupported TopAI model_id: {model_id}")


def get_mp4_duration_seconds(path: Path) -> float | None:
    """Read MP4 duration in seconds from the mvhd atom without external binaries."""
    try:
        data = path.read_bytes()
        idx = data.find(b"mvhd")
        if idx == -1:
            return None
        ver = data[idx + 4]
        if ver == 0:
            ts, dur = struct.unpack(">II", data[idx + 16 : idx + 24])
        else:
            ts, dur = struct.unpack(">IQ", data[idx + 24 : idx + 36])
        return round(dur / ts, 2) if ts else None
    except Exception:
        return None


def is_model_healthy(model: dict[str, Any] | None) -> bool:
    if not (
        model
        and model.get("type", "video") == "video"
        and model.get("enabled")
        and not model.get("maintenance")
        and model.get("server_status") in ("healthy", "active", None)
    ):
        return False
    queue = model.get("queue")
    if isinstance(queue, dict):
        proc = int(queue.get("processing") or 0)
        wait = int(queue.get("waiting") or 0)
        if proc == 0 and wait >= 3:
            return False
    return True


def find_eligible_model(
    api_key: str,
    active_models: list[dict[str, Any]],
    model_id: str,
    target_dur: str,
    max_price: int | None = None,
) -> tuple[dict[str, Any] | None, int | None]:
    """Find a healthy TopAI video model supporting target_dur & 9:16 (and cost < max_price if set)."""
    m = next((item for item in active_models if item.get("id") == model_id), None)
    if not is_model_healthy(m):
        return None, None
    params = {p.get("name"): p for p in m.get("params", [])}
    dur_opts = {str(o.get("value")) for o in params.get("duration", {}).get("options", [])}
    ar_opts = {str(o.get("value")) for o in params.get("aspect_ratio", {}).get("options", [])}
    if (dur_opts and target_dur not in dur_opts) or (ar_opts and "9:16" not in ar_opts):
        return None, None

    cost = estimate_cost(api_key, build_model_payload(model_id, str(m.get("server_id") or ""), "test", None, target_dur))
    if max_price is not None and (cost is None or cost >= max_price):
        return None, cost
    return m, cost


def should_check_priority(state: dict[str, Any], interval_sec: int) -> bool:
    last = state.get("last_priority_check_at")
    if not last:
        return True
    try:
        dt = datetime.fromisoformat(last.replace("Z", "+00:00"))
        elapsed = (datetime.now(timezone.utc) - dt).total_seconds()
        return elapsed >= interval_sec
    except Exception:
        return True


def _extract_reopen_at(err_msg: str) -> datetime | None:
    m = re.search(r'"reopen_at"\s*:\s*"([^"]+)"', err_msg)
    if not m:
        return None
    try:
        return datetime.fromisoformat(m.group(1).replace("Z", "+00:00"))
    except Exception:
        return None


PROMPT_ADJUST_NOTE = (
    "hãy tự chỉnh sửa video sao cho đảm bảo tiêu chuẩn tạo được video nhưng ít ảnh hưởng nhất tới yêu cầu của tôi"
)


def is_prompt_or_image_rejection(err_msg: str) -> bool:
    lowered = err_msg.lower()
    return any(
        tok in lowered
        for tok in (
            "không tạo được video từ mô tả hoặc ảnh",
            "mô tả hoặc ảnh",
            "đổi ảnh hoặc mô tả",
            "từ chối tạo",
            "sửa mô tả",
            "đổi ảnh tham chiếu",
            "moderation",
            "safety",
            "policy",
            "nsfw",
        )
    )


def _is_quota_or_unavailable_error(err_msg: str) -> bool:
    lowered = err_msg.lower()
    return any(
        tok in lowered
        for tok in (
            "h3_long_sold_out",
            "sold out",
            "maintenance",
            "bảo trì",
            "hết suất",
            "server_stalled_maintenance",
            "stalled in queued",
        )
    )


def try_cancel_generation(api_key: str, gen_id: str) -> dict[str, Any]:
    """Call POST /v1/generations/{id}/cancel to cancel & refund a still-queued job before switching servers.

    Returns dict with:
      - cancelled: True if cancelled & refunded (or already failed/cancelled)
      - already_dispatched: True if HTTP 409 and job is still running upstream (do NOT abandon/double-spend)
      - gen: latest generation JSON dict when available
      - message: short reason
    """
    if not gen_id:
        return {"cancelled": False, "already_dispatched": False, "gen": None, "message": "missing_id"}
    try:
        r = requests.post(
            f"{BASE_URL}/v1/generations/{gen_id}/cancel",
            headers=headers(api_key),
            timeout=15,
        )
        if r.status_code in (200, 201):
            data = r.json() if r.content else {}
            st = str(data.get("status") or "").lower()
            if st in ("cancelled", "failed") or bool(data.get("refunded")):
                return {"cancelled": True, "already_dispatched": False, "gen": data, "message": f"cancelled:{st}"}
        elif r.status_code == 409:
            try:
                gr = requests.get(f"{BASE_URL}/v1/generations/{gen_id}", headers=headers(api_key), timeout=15)
                if gr.status_code == 200:
                    latest = gr.json()
                    lst = str(latest.get("status") or "").lower()
                    if lst == "succeeded":
                        return {"cancelled": False, "already_dispatched": False, "gen": latest, "message": "already_succeeded"}
                    if lst in ("failed", "cancelled"):
                        return {"cancelled": True, "already_dispatched": False, "gen": latest, "message": f"already_{lst}"}
                    return {"cancelled": False, "already_dispatched": True, "gen": latest, "message": "http_409_dispatched"}
            except Exception:
                pass
            return {"cancelled": False, "already_dispatched": True, "gen": None, "message": f"http_409:{r.text[:120]}"}
        else:
            return {"cancelled": False, "already_dispatched": False, "gen": None, "message": f"http_{r.status_code}:{r.text[:120]}"}
    except Exception as exc:
        return {"cancelled": False, "already_dispatched": False, "gen": None, "message": f"cancel_exc:{exc}"}

    try:
        gr = requests.get(f"{BASE_URL}/v1/generations/{gen_id}", headers=headers(api_key), timeout=15)
        if gr.status_code == 200:
            latest = gr.json()
            lst = str(latest.get("status") or "").lower()
            if lst in ("cancelled", "failed"):
                return {"cancelled": True, "already_dispatched": False, "gen": latest, "message": f"verified_{lst}"}
            if lst == "succeeded":
                return {"cancelled": False, "already_dispatched": False, "gen": latest, "message": "already_succeeded"}
            return {"cancelled": False, "already_dispatched": (latest.get("cancellable") is False), "gen": latest, "message": f"status_{lst}"}
    except Exception:
        pass
    return {"cancelled": False, "already_dispatched": False, "gen": None, "message": "unknown"}


def create_and_poll(
    api_key: str,
    payload: dict[str, Any],
    out_path: Path,
    poll_interval: int = 8,
    max_wait: int = 1800,
    queued_max_wait: int = 600,
) -> dict[str, Any]:
    idem_key = f"story-vid-{uuid.uuid4()}"
    gen: dict[str, Any] | None = None
    last_post_exc: Exception | None = None
    for attempt in range(3):
        try:
            r = requests.post(
                f"{BASE_URL}/v1/generations",
                headers=headers(api_key, {"Content-Type": "application/json", "Idempotency-Key": idem_key}),
                json=payload,
                timeout=30,
            )
            if _is_retryable_status(r.status_code):
                raise RuntimeError(f"HTTP {r.status_code}: {r.text[:300]}")
            if r.status_code >= 400:
                raise RuntimeError(f"HTTP {r.status_code}: {r.text}")
            gen = r.json()
            break
        except (requests.RequestException, ValueError) as exc:
            last_post_exc = exc
        except RuntimeError as exc:
            # Retry only transient 5xx/429 errors; fail fast on 4xx client/quota errors.
            if not any(code in str(exc) for code in ("HTTP 5", "HTTP 429")):
                raise
            last_post_exc = exc
        if attempt < 2:
            time.sleep(3 * (attempt + 1))

    if gen is None:
        raise RuntimeError(f"POST /v1/generations failed after retries: {last_post_exc}")

    gen_id = gen.get("id")
    if not gen_id:
        raise RuntimeError(f"Unexpected generation response: {gen}")

    deadline = time.time() + max_wait
    queued_since: float | None = time.time() if gen.get("status") in ("queued", "pending", None) else None
    uncancellable_dispatched = False
    while gen.get("status") in ("queued", "processing", "pending", None):
        now = time.time()
        if now > deadline:
            c_res = try_cancel_generation(api_key, str(gen_id))
            if c_res.get("gen") and c_res["gen"].get("status") == "succeeded":
                gen = c_res["gen"]
                break
            raise TimeoutError(f"Generation {gen_id} timed out after {max_wait}s ({c_res.get('message')})")
        st_now = gen.get("status")
        if st_now in ("queued", "pending", None) and not uncancellable_dispatched:
            if queued_since is None:
                queued_since = now
            elif queued_max_wait > 0 and (now - queued_since) > queued_max_wait:
                c_res = try_cancel_generation(api_key, str(gen_id))
                if c_res.get("gen") and c_res["gen"].get("status") == "succeeded":
                    gen = c_res["gen"]
                    break
                if c_res.get("cancelled"):
                    raise TimeoutError(
                        f"Generation {gen_id} stalled in queued status for >{queued_max_wait}s -> cancelled & refunded (server_stalled_maintenance)"
                    )
                if c_res.get("already_dispatched"):
                    # Already dispatched to upstream GPU and paid; keep polling up to max_wait instead of double-paying!
                    uncancellable_dispatched = True
                    queued_since = None
                    if c_res.get("gen"):
                        gen = c_res["gen"]
                    continue
                raise TimeoutError(
                    f"Generation {gen_id} stalled in queued status for >{queued_max_wait}s ({c_res.get('message')}, server_stalled_maintenance)"
                )
        else:
            queued_since = None
        time.sleep(poll_interval)
        try:
            pr = requests.get(f"{BASE_URL}/v1/generations/{gen_id}", headers=headers(api_key), timeout=30)
            if pr.status_code >= 500 or pr.status_code == 429:
                continue
            pr.raise_for_status()
            gen = pr.json()
        except (requests.RequestException, ValueError):
            continue

    if gen.get("status") != "succeeded":
        raise RuntimeError(f"Generation {gen_id} ended with status={gen.get('status')}: {gen.get('error')}")

    files = gen.get("output", {}).get("files", [])
    video_urls = [f.get("url") for f in files if f.get("url")]
    if not video_urls:
        raise RuntimeError(f"Succeeded job {gen_id} returned no file URLs: {gen}")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix(".mp4.tmp")
    for attempt in range(4):
        try:
            dl = requests.get(video_urls[0], stream=True, timeout=120)
            dl.raise_for_status()
            with tmp.open("wb") as f:
                for chunk in dl.iter_content(chunk_size=65536):
                    if chunk:
                        f.write(chunk)
            break
        except requests.RequestException:
            tmp.unlink(missing_ok=True)
            if attempt == 3:
                raise
            time.sleep(4)
    if tmp.stat().st_size == 0:
        tmp.unlink(missing_ok=True)
        raise RuntimeError("Downloaded video file was empty (0 bytes)")
    tmp.replace(out_path)
    return {"id": gen_id, "cost": gen.get("cost"), "model": payload["model"], "server": payload["server"]}


def cmd_check_models(args: argparse.Namespace) -> int:
    cfg = pm.load_config()
    spec = get_mode_spec(cfg, getattr(args, "mode", None))
    target_dur = str(spec["duration_seconds"])
    max_price = int(cfg["topai"].get("fallback_max_price_vnd", 1500))

    api_key = load_api_key()
    active = sync_models(api_key)

    chain_report: list[dict[str, Any]] = []
    for tier_idx, tier in enumerate(spec["model_chain"]):
        mid = tier["model"]
        raw_m = next((m for m in active if m.get("id") == mid), None)
        cap = None if tier_idx == 0 else max_price
        ok_m, cost = find_eligible_model(api_key, active, mid, target_dur, max_price=cap)
        chain_report.append(
            {
                "priority": tier_idx + 1,
                "label": tier.get("label", mid),
                "id": mid,
                "server": raw_m.get("server_id") if raw_m else tier.get("server"),
                "healthy": is_model_healthy(raw_m),
                "eligible": ok_m is not None,
                "status": raw_m.get("server_status") if raw_m else "not_found",
                "maintenance": bool(raw_m.get("maintenance")) if raw_m else None,
                "cost": cost,
            }
        )

    out: dict[str, Any] = {
        "mode": spec["mode"],
        "target_duration_seconds": int(target_dur),
        "chain": chain_report,
    }
    if mgmuse_api.is_mgmuse_enabled(cfg):
        mg_cfg = cfg.get("mgmuse", {})
        mg_keys = mgmuse_api.load_mgmuse_api_keys()
        mg_me = mgmuse_api.check_wallet_balance(mg_keys[0], str(mg_cfg.get("base_url") or mgmuse_api.DEFAULT_BASE_URL))
        out["mgmuse"] = {
            "enabled": True,
            "primary_for_video": True,
            "model": mg_cfg.get("model", "muse_video_2"),
            "resolution": mg_cfg.get("resolution", "720p"),
            "fallback_to_topai": bool(mg_cfg.get("fallback_to_topai", True)),
            "keys_count": len(mg_keys),
            "remaining_tokens": (mg_me or {}).get("remaining_tokens"),
            "wallet_vnd": (mg_me or {}).get("wallet_vnd"),
        }
    if chain_report:
        out["priority_model"] = chain_report[0]
    if len(chain_report) > 1:
        out["fallback_model"] = chain_report[1]

    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def resolve_video_output_path(state: dict[str, Any], story_dir: Path, idx: str, model_name: str) -> Path:
    """Save video as <idx>.<MODEL_NAME>.mp4 directly inside the story folder alongside hook.txt."""
    safe_model = pm.sanitize_filename(model_name.replace("·", "-"))
    filename = f"{idx}.{safe_model}.mp4"
    raw_export = state.get("export_dir")
    if raw_export:
        return Path(raw_export) / filename
    return story_dir / "videos" / filename


def find_existing_video_path(story_dir: Path, state: dict[str, Any], idx: str) -> Path | None:
    """Find an already-completed video file for index idx (supports 01.<model>.mp4)."""
    recorded = state.get("video_files", {}).get(idx)
    raw_export = state.get("export_dir")
    search_dirs = [Path(raw_export)] if raw_export else []
    search_dirs.append(story_dir / "videos")
    if recorded:
        p = Path(recorded)
        if p.exists() and p.stat().st_size > 0:
            return p
        for d in search_dirs:
            cand = d / p.name
            if cand.exists() and cand.stat().st_size > 0:
                return cand
    for d in search_dirs:
        if d.exists():
            matches = sorted(d.glob(f"{idx}.*.mp4"))
            if matches and matches[0].stat().st_size > 0:
                return matches[0]
    return None


def update_story_video_progress(cfg: dict[str, Any], runs_dir: Path, story_id: str) -> dict[str, Any]:
    """Update manifest/state video_status and finalize Part 2 folder + Sheet column E when 10/10 done."""
    manifest = pm.load_manifest(runs_dir)
    entry = next((s for s in manifest["stories"] if s["story_id"] == story_id), None)
    story_dir = pm.resolve_story_dir(cfg, runs_dir, story_id, manifest)
    state_path = story_dir / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))

    vmap = state.get("videos", {})
    done_count = sum(1 for i in range(1, 11) if vmap.get(f"{i:02d}") == "done")
    failed_count = sum(1 for i in range(1, 11) if vmap.get(f"{i:02d}") == "failed")
    all_done = done_count == 10

    sheet_update = None
    waiting_part1 = False
    if all_done:
        part1_ready = state.get("content_status") == "done" and state.get("step") in ("part1_done", "published", "part2_done")
        if not part1_ready:
            waiting_part1 = True
            state["video_status"] = "done"
            if entry:
                entry["video_status"] = "done"
        else:
            export_cfg = cfg.get("export", {})
            data_subdir = str(export_cfg.get("data_subdir", "DATA"))
            part1_suffix = str(export_cfg.get("part1_suffix", "-part 1"))
            part2_suffix = str(export_cfg.get("part2_suffix", "-part 2"))
            replace_p1 = bool(export_cfg.get("replace_part1_with_part2", True))

            raw_export = state.get("export_dir") or (entry.get("export_dir") if entry else None)
            if raw_export:
                export_dir = Path(raw_export)
                if export_dir.exists() and not export_dir.name.endswith(part2_suffix):
                    if replace_p1 and export_dir.name.endswith(part1_suffix):
                        new_name = export_dir.name[: -len(part1_suffix)] + part2_suffix
                    else:
                        new_name = f"{export_dir.name}{part2_suffix}"
                    renamed = export_dir.parent / new_name
                    export_dir, _ = pm.safe_rename_dir(export_dir, renamed)
                candidate_data = export_dir / data_subdir
                if candidate_data.exists():
                    story_dir = candidate_data
                    state_path = story_dir / "state.json"
                    state["data_dir"] = str(story_dir)
                    if entry:
                        entry["data_dir"] = str(story_dir)
                state["export_dir"] = str(export_dir)
                if entry:
                    entry["export_dir"] = str(export_dir)

            state["video_status"] = "done"
            state["status"] = "done"
            state["step"] = "part2_done"
            if entry:
                entry["video_status"] = "done"
                entry["status"] = "done"
                entry["step"] = "part2_done"

            spreadsheet_id = state.get("spreadsheet_id") or cfg.get("sheet", {}).get("spreadsheet_id")
            sheet_name = state.get("sheet_name") or cfg.get("sheet", {}).get("sheet_name", "Content AI")
            row_index = state.get("row_index") or (entry.get("row_index") if entry else None)
            used_time = state.get("used_time") if state.get("used_time") is not None else (entry.get("used_time") if entry else None)
            if spreadsheet_id and row_index and used_time is not None:
                sheet_update = pm.gsheets_write_cell(spreadsheet_id, sheet_name, f"E{row_index}", str(used_time))
    else:
        vs = "partial" if (done_count > 0 or failed_count > 0) else "in_progress"
        state["video_status"] = vs
        if entry:
            entry["video_status"] = vs

    state["updated_at"] = pm.now_iso()
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    with pm.manifest_lock(runs_dir):
        latest_m = pm.load_manifest(runs_dir)
        latest_entry = next((s for s in latest_m["stories"] if s["story_id"] == story_id), None)
        if latest_entry and entry:
            for k in ("export_dir", "data_dir", "video_status", "status", "step"):
                if k in entry:
                    latest_entry[k] = entry[k]
        pm.save_manifest(runs_dir, latest_m)
        pm.write_story_check_report(cfg, runs_dir, story_id, latest_m)
    return {
        "all_done": all_done,
        "done_count": done_count,
        "waiting_part1": waiting_part1,
        "video_status": state.get("video_status"),
        "export_dir": state.get("export_dir"),
        "sheet_update": sheet_update,
    }


def build_ordered_tiers_for_index(
    idx: str,
    eval_tiers: list[tuple[int, dict[str, Any], dict[str, Any] | None]],
    *,
    pending_indices: list[str] | None = None,
    exhausted: dict[str, bool] | None = None,
) -> list[tuple[int, dict[str, Any], dict[str, Any] | None]]:
    """Assign per-video primary model: configured 'count' quotas when all healthy, or even split across remaining healthy servers."""
    has_counts = any(int(t.get("count") or 0) > 0 for _, t, _ in eval_tiers)
    if not has_counts or len(eval_tiers) <= 1:
        return eval_tiers

    exhausted_map = exhausted or {}
    healthy_tiers = [
        (t_idx, tier, m_obj)
        for (t_idx, tier, m_obj) in eval_tiers
        if m_obj is not None and not exhausted_map.get(str(tier.get("model") or ""))
    ]
    if not healthy_tiers:
        return eval_tiers

    if len(healthy_tiers) == len(eval_tiers):
        slots: list[int] = []
        for pos, (_, tier, _) in enumerate(eval_tiers):
            cnt = max(0, int(tier.get("count") or 0))
            slots.extend([pos] * cnt)
        if not slots:
            return eval_tiers
        try:
            zero_based = max(0, int(idx) - 1)
        except ValueError:
            zero_based = 0
        primary_pos = slots[zero_based % len(slots)]
        return [eval_tiers[(primary_pos + offset) % len(eval_tiers)] for offset in range(len(eval_tiers))]

    # At least one configured model is in maintenance/unavailable: split remaining videos evenly across healthy models.
    n_healthy = len(healthy_tiers)
    if pending_indices and idx in pending_indices:
        rank = pending_indices.index(idx)
        total_items = len(pending_indices)
    else:
        try:
            rank = max(0, int(idx) - 1)
        except ValueError:
            rank = 0
        total_items = max(10, n_healthy)

    q, r = divmod(max(n_healthy, total_items), n_healthy)
    even_slots: list[int] = []
    for pos in range(n_healthy):
        even_slots.extend([pos] * (q + (1 if pos < r else 0)))
    primary_pos = even_slots[rank % len(even_slots)]
    ordered_healthy = [healthy_tiers[(primary_pos + offset) % n_healthy] for offset in range(n_healthy)]
    healthy_ids = {t_idx for t_idx, _, _ in healthy_tiers}
    down_tiers = [item for item in eval_tiers if item[0] not in healthy_ids]
    return ordered_healthy + down_tiers


def _save_state_atomic(state_path: Path, state: dict[str, Any]) -> None:
    tmp = state_path.parent / f"{state_path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    pm.atomic_replace(tmp, state_path)


def _shared_server_health_path(runs_dir: Path) -> Path:
    return runs_dir / "shared_server_health.json"


def _load_shared_server_health(runs_dir: Path) -> dict[str, datetime]:
    """Read active cross-process server cooldowns (e.g. 30m stall cooldown shared across parallel batch stories)."""
    path = _shared_server_health_path(runs_dir)
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(raw, dict):
        return {}
    now_utc = datetime.now(timezone.utc)
    active: dict[str, datetime] = {}
    for mid, info in raw.items():
        if not isinstance(info, dict):
            continue
        reopen_s = str(info.get("reopen_at") or "").strip()
        if not reopen_s:
            continue
        try:
            dt = datetime.fromisoformat(reopen_s.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            if dt > now_utc:
                active[str(mid)] = dt
        except Exception:
            continue
    return active


def _mark_shared_server_cooldown(
    runs_dir: Path,
    model_id: str,
    reopen_dt: datetime | None,
    reason: str = "",
    cooldown_schedule_sec: list[int] | None = None,
) -> datetime:
    """Persist progressive server cooldown (e.g. 1h -> 2h -> 3h) to shared_server_health.json across all batch workers."""
    path = _shared_server_health_path(runs_dir)
    now_utc = datetime.now(timezone.utc)
    schedule = [int(x) for x in (cooldown_schedule_sec or [3600, 7200, 10800]) if int(x) > 0] or [3600, 7200, 10800]
    chosen_reopen = reopen_dt
    if chosen_reopen is not None and chosen_reopen.tzinfo is None:
        chosen_reopen = chosen_reopen.replace(tzinfo=timezone.utc)
    try:
        with pm.manifest_lock(runs_dir):
            data: dict[str, Any] = {}
            if path.exists():
                try:
                    loaded = json.loads(path.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        data = loaded
                except Exception:
                    data = {}
            # Retain active cooldowns and recent strike history (<24h) so repeated stalls escalate 1h -> 2h -> 3h
            cleaned: dict[str, Any] = {}
            for k, v in data.items():
                if not isinstance(v, dict):
                    continue
                try:
                    marked = datetime.fromisoformat(str(v.get("marked_at") or v.get("reopen_at") or "").replace("Z", "+00:00"))
                    if marked.tzinfo is None:
                        marked = marked.replace(tzinfo=timezone.utc)
                    if (now_utc - marked).total_seconds() < 86400:
                        cleaned[k] = v
                except Exception:
                    continue
            prev_entry = cleaned.get(model_id) if isinstance(cleaned.get(model_id), dict) else None
            prev_dt: datetime | None = None
            prev_strikes = 0
            if prev_entry:
                prev_strikes = int(prev_entry.get("strikes") or 1)
                try:
                    prev_dt = datetime.fromisoformat(str(prev_entry.get("reopen_at") or "").replace("Z", "+00:00"))
                    if prev_dt.tzinfo is None:
                        prev_dt = prev_dt.replace(tzinfo=timezone.utc)
                except Exception:
                    prev_dt = None
            # Only escalate strike count if previous cooldown already expired (avoid concurrent workers double-bumping same wave)
            if prev_dt is not None and prev_dt > now_utc:
                strikes = max(1, prev_strikes)
            else:
                strikes = min(len(schedule), prev_strikes + 1)
            dur_sec = schedule[min(strikes - 1, len(schedule) - 1)]
            computed_reopen = now_utc + timedelta(seconds=dur_sec)
            if chosen_reopen is None or computed_reopen > chosen_reopen:
                chosen_reopen = computed_reopen
            if prev_dt is None or chosen_reopen > prev_dt:
                cleaned[model_id] = {
                    "reopen_at": chosen_reopen.isoformat(),
                    "marked_at": now_utc.isoformat(),
                    "strikes": strikes,
                    "cooldown_seconds": dur_sec,
                    "reason": str(reason or "")[:240],
                }
            else:
                chosen_reopen = prev_dt
            tmp = path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(cleaned, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(path)
    except Exception:
        if chosen_reopen is None:
            chosen_reopen = now_utc + timedelta(seconds=schedule[0])
    return chosen_reopen


def _reset_shared_server_strikes(runs_dir: Path, model_id: str) -> None:
    """Reset consecutive stall strikes for a server once a generation succeeds cleanly."""
    path = _shared_server_health_path(runs_dir)
    if not path.exists():
        return
    try:
        with pm.manifest_lock(runs_dir):
            if not path.exists():
                return
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and model_id in data:
                data.pop(model_id, None)
                tmp = path.with_suffix(".json.tmp")
                tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
                tmp.replace(path)
    except Exception:
        pass


def _sleep_with_deadline(seconds: int, deadline: float | None) -> bool:
    """Sleep for `seconds` (or until `deadline` if set). Returns False if deadline was reached."""
    if deadline is not None:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(seconds, max(0.0, remaining)))
        return time.monotonic() < deadline
    time.sleep(seconds)
    return True


def _log_status(msg: str) -> None:
    print(f"[{pm.now_iso()}] {msg}", file=sys.stderr, flush=True)


def run_single_story(
    cfg: dict[str, Any],
    runs_dir: Path,
    story_id: str,
    indices: list[str],
    force: bool,
    api_key: str | list[str],
    workers: int = 2,
    mode: str | None = None,
    max_runtime_seconds: int | None = None,
    override_model: str | None = None,
    suffix: str = "",
    out_dir: Path | str | None = None,
    video_suffix: str = "",
) -> dict[str, Any]:
    """Generate videos across N-tier model_chain with 10m maintenance wait, 20m error cooldown, and multi-key rotation."""
    if isinstance(api_key, (list, tuple)):
        key_ring = [str(k).strip() for k in api_key if str(k).strip()]
    else:
        key_ring = [str(api_key).strip()] if str(api_key or "").strip() else []
        try:
            for extra_k in load_api_keys():
                if extra_k not in key_ring:
                    key_ring.append(extra_k)
        except Exception:
            pass
    mgmuse_cfg = cfg.get("mgmuse", {})
    use_mgmuse = mgmuse_api.is_mgmuse_enabled(cfg) and (
        not override_model or override_model == str(mgmuse_cfg.get("model") or "muse_video_2")
    )
    fallback_to_topai = bool(mgmuse_cfg.get("fallback_to_topai", True))
    if not key_ring and not use_mgmuse:
        raise RuntimeError("Missing TopAI API key (and MGMUSE is disabled).")
    primary_api_key = key_ring[0] if key_ring else ""
    mgmuse_keys = mgmuse_api.load_mgmuse_api_keys() if use_mgmuse else []
    m_sid = re.search(r"(\d+)$", str(story_id))
    story_num = int(m_sid.group(1)) if m_sid else 0

    def _keys_for_video(idx: str) -> list[str]:
        if len(key_ring) <= 1:
            return key_ring
        try:
            v_num = int(idx)
        except ValueError:
            v_num = 0
        offset = (story_num + v_num) % len(key_ring)
        return key_ring[offset:] + key_ring[:offset]

    def _mgmuse_keys_for_video(idx: str) -> list[str]:
        if len(mgmuse_keys) <= 1:
            return mgmuse_keys
        try:
            v_num = int(idx)
        except ValueError:
            v_num = 0
        offset = (story_num + v_num) % len(mgmuse_keys)
        return mgmuse_keys[offset:] + mgmuse_keys[:offset]

    story_dir = pm.resolve_story_dir(cfg, runs_dir, story_id)
    state_path = story_dir / "state.json"
    if not state_path.exists():
        return {"story_id": story_id, "error": f"state.json not found for {story_id}"}
    resolved_out_dir = Path(out_dir) if out_dir else None
    if resolved_out_dir is not None:
        resolved_out_dir.mkdir(parents=True, exist_ok=True)
    isolated_state: dict[str, Any] = {"active_model": "", "last_priority_check_at": None}

    started_mono = time.monotonic()
    topai_cfg = cfg["topai"]
    spec = get_mode_spec(cfg, mode)
    target_dur = str(spec["duration_seconds"])
    if override_model:
        model_chain: list[dict[str, Any]] = [{"model": override_model, "server": "", "label": override_model}]
    else:
        model_chain = spec["model_chain"]
    top_priority_id = model_chain[0]["model"]

    max_price = int(topai_cfg.get("fallback_max_price_vnd", 1500))
    recheck_sec = int(topai_cfg.get("priority_recheck_interval_seconds", 3600))
    maint_wait_sec = int(topai_cfg.get("maintenance_recheck_interval_seconds", 600))
    err_limit = int(topai_cfg.get("consecutive_error_limit", 3))
    err_cooldown_sec = int(topai_cfg.get("error_cooldown_seconds", 1200))
    stall_cooldown_sec = int(topai_cfg.get("server_stall_cooldown_seconds", 3600))
    stall_cooldown_schedule = [
        int(x) for x in (topai_cfg.get("server_stall_cooldown_schedule_seconds") or [stall_cooldown_sec, stall_cooldown_sec * 2, stall_cooldown_sec * 3])
        if int(x) > 0
    ]
    max_workers = max(1, min(int(workers), 15))
    deadline = (started_mono + max_runtime_seconds) if (max_runtime_seconds and max_runtime_seconds > 0) else None

    state_lock = threading.Lock()
    uploaded_urls: dict[str, str] = {}
    mgmuse_uploaded_ids: dict[str, str] = {}
    mgmuse_upload_lock = threading.Lock()
    results_map: dict[str, dict[str, Any]] = {}

    tier_exhausted: dict[str, bool] = {}
    tier_reopen_at: dict[str, datetime] = {}
    consecutive_errors = 0

    stage_dir = runs_dir / "_video_stage" / story_id
    stage_dir.mkdir(parents=True, exist_ok=True)

    def _load_live_state() -> tuple[Path, Path, dict[str, Any]]:
        for attempt in range(4):
            try:
                cur_dir = pm.resolve_story_dir(cfg, runs_dir, story_id)
                cur_st_path = cur_dir / "state.json"
                return cur_dir, cur_st_path, json.loads(cur_st_path.read_text(encoding="utf-8"))
            except (FileNotFoundError, OSError, ValueError):
                if attempt == 3:
                    raise
                time.sleep(0.5)
        raise RuntimeError("Unreachable")

    def _get_image_url(idx: str, img_path: Path) -> str:
        if idx not in uploaded_urls:
            last_up_exc: Exception | None = None
            for k_cand in _keys_for_video(idx):
                try:
                    uploaded_urls[idx] = upload_image(k_cand, img_path)
                    break
                except Exception as exc:
                    last_up_exc = exc
                    if _is_key_balance_or_rate_error(str(exc)):
                        continue
                    raise
            if idx not in uploaded_urls and last_up_exc is not None:
                raise last_up_exc
        return uploaded_urls[idx]

    def _get_mgmuse_file_id(idx: str, img_path: Path) -> str:
        with mgmuse_upload_lock:
            cached = mgmuse_uploaded_ids.get(idx)
        if cached:
            return cached
        mg_base = str(mgmuse_cfg.get("base_url") or mgmuse_api.DEFAULT_BASE_URL)
        mg_q = int(mgmuse_cfg.get("jpeg_quality", 90))
        mg_conc = int(mgmuse_cfg.get("upload_concurrency", 3))
        try:
            v_num = int(idx)
        except ValueError:
            v_num = 0
        last_up_exc: Exception | None = None
        for k_cand in _mgmuse_keys_for_video(idx):
            try:
                fid = mgmuse_api.upload_image_jpeg(
                    k_cand,
                    img_path,
                    base_url=mg_base,
                    quality=mg_q,
                    lock_dir=runs_dir,
                    upload_concurrency=mg_conc,
                    slot_hint=story_num * 10 + v_num,
                )
                with mgmuse_upload_lock:
                    mgmuse_uploaded_ids[idx] = fid
                return fid
            except Exception as exc:
                last_up_exc = exc
                if mgmuse_api.is_balance_or_rate_error(str(exc)):
                    continue
                raise
        assert last_up_exc is not None
        raise last_up_exc

    def _record_success(
        idx: str,
        tmp_video: Path,
        model_display_name: str,
        model_label: str,
        meta: dict[str, Any],
        is_top_priority: bool,
    ) -> dict[str, Any]:
        with state_lock:
            if resolved_out_dir is not None:
                safe_model = pm.sanitize_filename(model_display_name.replace("·", "-"))
                final_video = resolved_out_dir / f"{idx}.{safe_model}{video_suffix}.mp4"
                final_video.parent.mkdir(parents=True, exist_ok=True)
                if not override_model and not video_suffix:
                    for old_match in resolved_out_dir.glob(f"{idx}.*.mp4"):
                        if old_match != final_video:
                            old_match.unlink(missing_ok=True)
                shutil.move(str(tmp_video), str(final_video))
                dur_sec = get_mp4_duration_seconds(final_video)
                isolated_state["active_model"] = model_label
                if is_top_priority:
                    isolated_state["last_priority_check_at"] = None
                item: dict[str, Any] = {
                    "status": "done",
                    "path": str(final_video),
                    "model_name": model_display_name,
                    "duration_sec": dur_sec,
                    **meta,
                }
                min_expected = max(8.0, float(target_dur) - 4.0)
                if dur_sec is not None and dur_sec < min_expected:
                    item["duration_warning"] = (
                        f"Video {idx} rendered {dur_sec}s (<{min_expected}s) despite duration='{target_dur}'."
                    )
                return item

            for attempt_mv in range(2):
                cur_story_dir, cur_state_path, state = _load_live_state()
                final_video = resolve_video_output_path(state, cur_story_dir, idx, model_display_name)
                final_video.parent.mkdir(parents=True, exist_ok=True)
                for old_match in final_video.parent.glob(f"{idx}.*.mp4"):
                    if old_match != final_video:
                        old_match.unlink(missing_ok=True)
                try:
                    shutil.move(str(tmp_video), str(final_video))
                    break
                except FileNotFoundError:
                    if attempt_mv == 1:
                        raise
                    time.sleep(0.5)
            dur_sec = get_mp4_duration_seconds(final_video)
            state.setdefault("videos", {})[idx] = "done"
            state.setdefault("video_files", {})[idx] = final_video.name
            if dur_sec is not None:
                state.setdefault("video_durations", {})[idx] = dur_sec
            state["active_model"] = model_label
            state["video_mode"] = spec["mode"]
            if is_top_priority:
                state["last_priority_check_at"] = None
            item = {
                "status": "done",
                "path": str(final_video),
                "model_name": model_display_name,
                "duration_sec": dur_sec,
                **meta,
            }
            min_expected = max(8.0, float(target_dur) - 4.0)
            if dur_sec is not None and dur_sec < min_expected:
                warn_msg = f"Video {idx} rendered {dur_sec}s (<{min_expected}s) despite duration='{target_dur}'."
                item["duration_warning"] = warn_msg
                state.setdefault("errors", []).append({"at": pm.now_iso(), "video": idx, "message": warn_msg})
            state["updated_at"] = pm.now_iso()
            _save_state_atomic(cur_state_path, state)
        return item

    def _record_event(idx: str, msg: str) -> None:
        if resolved_out_dir is not None:
            return
        with state_lock:
            _, cur_state_path, state = _load_live_state()
            state.setdefault("video_events", []).append({"at": pm.now_iso(), "video": idx, "message": msg})
            state["updated_at"] = pm.now_iso()
            _save_state_atomic(cur_state_path, state)

    def _record_failure(idx: str, err_msg: str) -> None:
        if resolved_out_dir is not None:
            return
        with state_lock:
            _, cur_state_path, state = _load_live_state()
            state.setdefault("videos", {})[idx] = "failed"
            state.setdefault("errors", []).append({"at": pm.now_iso(), "video": idx, "message": err_msg})
            state["updated_at"] = pm.now_iso()
            _save_state_atomic(cur_state_path, state)

    pending: list[str] = []
    initial_state = json.loads(state_path.read_text(encoding="utf-8"))
    for idx in indices:
        if resolved_out_dir is not None:
            glob_pat = f"{idx}.*{video_suffix}.mp4" if video_suffix else f"{idx}.*.mp4"
            matches = sorted(resolved_out_dir.glob(glob_pat))
            existing_video = matches[0] if (matches and matches[0].stat().st_size > 0) else None
            is_done_already = existing_video is not None and not force
        else:
            existing_video = find_existing_video_path(story_dir, initial_state, idx)
            is_done_already = initial_state.get("videos", {}).get(idx) == "done" and existing_video is not None and not force

        if is_done_already and existing_video is not None:
            results_map[idx] = {
                "status": "already_done",
                "path": str(existing_video),
                "duration_sec": get_mp4_duration_seconds(existing_video),
            }
        else:
            img_path = story_dir / "images" / f"frame_{idx}{suffix}.png"
            script_path = resolve_script_path(story_dir, idx, suffix=suffix)
            if not img_path.exists() or not script_path.exists():
                results_map[idx] = {"status": "missing_input"}
            else:
                pending.append(idx)

    while pending:
        if deadline is not None and time.monotonic() >= deadline:
            break

        now_utc = datetime.now(timezone.utc)
        for mid, reopen_dt in list(tier_reopen_at.items()):
            if now_utc >= reopen_dt:
                tier_exhausted.pop(mid, None)
                tier_reopen_at.pop(mid, None)
        # Merge active cross-process cooldowns from shared_server_health.json
        for mid, reopen_dt in _load_shared_server_health(runs_dir).items():
            tier_exhausted[mid] = True
            prev_dt = tier_reopen_at.get(mid)
            if prev_dt is None or reopen_dt > prev_dt:
                tier_reopen_at[mid] = reopen_dt

        mgmuse_active = use_mgmuse and not tier_exhausted.get("mgmuse")
        evaluated_tiers: list[tuple[int, dict[str, Any], dict[str, Any] | None]] = []
        if primary_api_key and (not mgmuse_active or fallback_to_topai):
            try:
                active_models = sync_models(primary_api_key)
                for t_idx, tier in enumerate(model_chain):
                    cap = None if t_idx == 0 else max_price
                    m_obj, _ = find_eligible_model(primary_api_key, active_models, tier["model"], target_dur, max_price=cap)
                    evaluated_tiers.append((t_idx, tier, m_obj))
            except Exception as exc:
                if not mgmuse_active:
                    _log_status(f"[{spec['mode']}] sync_models failed ({exc}); retrying in {maint_wait_sec}s.")
                    if not _sleep_with_deadline(maint_wait_sec, deadline):
                        break
                    continue
                _log_status(f"[{spec['mode']}] TopAI sync_models warning ({exc}); continuing with MGMUSE primary.")

        usable = [(i, t, m) for (i, t, m) in evaluated_tiers if m is not None and not tier_exhausted.get(t["model"])]
        if not usable and not mgmuse_active:
            chain_desc = " -> ".join(f"{t['model']}({t['server']})" for t in model_chain)
            _log_status(
                f"[{spec['mode']}] All tiers [{chain_desc}] (and MGMUSE) are unavailable/maintenance. "
                f"Re-checking in {maint_wait_sec}s (10m)..."
            )
            if not _sleep_with_deadline(maint_wait_sec, deadline):
                break
            continue

        pending_snapshot = list(pending)
        down_tiers = [
            f"{t.get('server', '').upper()}({t['model']})"
            for (_, t, m) in evaluated_tiers
            if m is None or tier_exhausted.get(t["model"])
        ]
        if down_tiers and any(int(t.get("count") or 0) > 0 for _, t, _ in evaluated_tiers):
            up_tiers = [f"{t.get('server', '').upper()}({t['model']})" for (_, t, _) in usable]
            _log_status(
                f"[{spec['mode']}] Maintenance/unavailable servers {down_tiers}; "
                f"redistributing {len(pending_snapshot)} videos evenly across {up_tiers}."
            )

        round_lock = threading.Lock()
        round_ctrl: dict[str, Any] = {
            "pause_for_cooldown": False,
            "pause_for_maintenance": False,
            "tier_exhausted": dict(tier_exhausted),
            "tier_reopen_at": dict(tier_reopen_at),
        }

        def _try_video_once(idx: str) -> tuple[str, str, dict[str, Any] | None, str | None]:
            """Try generating one video across ordered model_chain tiers. Returns (idx, outcome, res, err)."""
            with round_lock:
                if round_ctrl["pause_for_cooldown"] or round_ctrl["pause_for_maintenance"]:
                    return idx, "deferred", None, None
            with state_lock:
                if resolved_out_dir is not None:
                    cur_story_dir = story_dir
                    st = dict(isolated_state)
                else:
                    cur_story_dir, _, st = _load_live_state()

            active_model_str = str(st.get("active_model") or "")
            active_tier_idx = 0
            if active_model_str:
                matched = next(
                    (i for i, t in enumerate(model_chain) if t["model"] in active_model_str),
                    None,
                )
                if matched is not None:
                    active_tier_idx = matched

            img_path = cur_story_dir / "images" / f"frame_{idx}{suffix}.png"
            script_path = resolve_script_path(cur_story_dir, idx, suffix=suffix)
            prompt = sanitize_video_prompt(script_path.read_text(encoding="utf-8").strip())
            image_url: str | None = None

            tmp_video = stage_dir / f".tmp_{idx}_{uuid.uuid4().hex[:6]}.mp4"

            ordered_tiers = build_ordered_tiers_for_index(
                idx,
                evaluated_tiers,
                pending_indices=pending_snapshot,
                exhausted=tier_exhausted,
            )
            has_counts = any(int(t.get("count") or 0) > 0 for _, t, _ in ordered_tiers)
            cross_model_first = bool(spec.get("cross_model_fallback_before_prompt_adjust", True))

            last_err: str | None = None
            non_quota_error = False
            attempt_errors: list[str] = []

            if cross_model_first:
                # Rule: try primary model; on error try the other models with original prompt;
                # only if ALL models fail, append PROMPT_ADJUST_NOTE and retry across models.
                prompt_passes: list[tuple[bool, str]] = [(False, prompt)]
                if PROMPT_ADJUST_NOTE not in prompt:
                    prompt_passes.append((True, f"{prompt}\n\n{PROMPT_ADJUST_NOTE}"))

                for pass_idx, (used_adjust_note, pass_prompt) in enumerate(prompt_passes):
                    if pass_idx > 0 and not non_quota_error:
                        break
                    if used_adjust_note:
                        _log_status(
                            f"[{spec['mode']}] Video {idx} failed across all models on original prompt; "
                            "retrying across models with PROMPT_ADJUST_NOTE..."
                        )
                        _record_event(
                            idx,
                            f"Tất cả model lỗi với prompt gốc ({'; '.join(attempt_errors)}); thêm PROMPT_ADJUST_NOTE để thử lại.",
                        )

                    # Hybrid Option B: try MGMUSE (muse_video_2) first when a slot within max_concurrent_budget (12)
                    # is free — on BOTH Pass 0 (original prompt) and Pass 1 (after PROMPT_ADJUST_NOTE when enabled).
                    # If all 12 MGMUSE slots are busy and overflow_to_topai is enabled, immediately route to TopAI SV59
                    # in parallel without blocking or overloading MGMUSE's proxy pool.
                    retry_mg_pass2 = bool(mgmuse_cfg.get("retry_mgmuse_after_prompt_adjust", True))
                    mg_overflow_topai = bool(mgmuse_cfg.get("overflow_to_topai", True))
                    mg_budget = max(1, int(mgmuse_cfg.get("max_concurrent_budget", 12)))
                    mg_slot_dir = runs_dir / ".mgmuse_live_slots"
                    should_try_mgmuse = use_mgmuse and (pass_idx == 0 or retry_mg_pass2)
                    if should_try_mgmuse:
                        shared_cd = _load_shared_server_health(runs_dir)
                        if "mgmuse" in shared_cd:
                            with round_lock:
                                round_ctrl["tier_exhausted"]["mgmuse"] = True
                                round_ctrl["tier_reopen_at"]["mgmuse"] = shared_cd["mgmuse"]
                        with round_lock:
                            mg_skip = bool(round_ctrl["tier_exhausted"].get("mgmuse"))
                        if not mg_skip:
                            if deadline is not None and time.monotonic() >= deadline:
                                return idx, "deferred", None, None
                            with mgmuse_api.try_acquire_live_slot(mg_slot_dir, mg_budget) as mg_slot:
                                if mg_slot is None and mg_overflow_topai and fallback_to_topai and ordered_tiers:
                                    _log_status(
                                        f"[{spec['mode']}] Video {idx} (pass {pass_idx}): "
                                        f"MGMUSE {mg_budget}/{mg_budget} slots busy → overflow parallel sang TopAI."
                                    )
                                    _record_event(
                                        idx,
                                        f"MGMUSE đang đủ {mg_budget}/{mg_budget} luồng → định tuyến song song sang TopAI.",
                                    )
                                else:
                                    # If overflow is disabled (MGMUSE-only mode), wait briefly for a slot before proceeding
                                    mg_base = str(mgmuse_cfg.get("base_url") or mgmuse_api.DEFAULT_BASE_URL)
                                    mg_model = str(mgmuse_cfg.get("model") or "muse_video_2")
                                    mg_res = str(mgmuse_cfg.get("resolution") or "720p")
                                    mg_ar = str(mgmuse_cfg.get("aspect_ratio") or "9:16")
                                    mg_display = str(mgmuse_cfg.get("label") or "MGMUSE - Muse Video 2")
                                    mg_label = f"{mg_display} ({mg_model} · mgmuse)"
                                    mg_max_wait = int(mgmuse_cfg.get("generation_max_wait_seconds", 1500))
                                    mg_q_wait = int(mgmuse_cfg.get("queued_max_wait_seconds", 480))
                                    if deadline is not None:
                                        rem = int(deadline - time.monotonic())
                                        if rem <= 30:
                                            return idx, "deferred", None, None
                                        mg_max_wait = min(mg_max_wait, max(60, rem))
                                        mg_q_wait = min(mg_q_wait, max(45, rem))
                                    try:
                                        mg_file_id = _get_mgmuse_file_id(idx, img_path)
                                        mg_meta = None
                                        last_mg_exc: Exception | None = None
                                        for k_cand in _mgmuse_keys_for_video(idx):
                                            try:
                                                mg_meta = mgmuse_api.create_and_poll(
                                                    k_cand,
                                                    base_url=mg_base,
                                                    model=mg_model,
                                                    prompt=pass_prompt,
                                                    file_id=mg_file_id,
                                                    out_path=tmp_video,
                                                    duration=int(target_dur),
                                                    aspect_ratio=mg_ar,
                                                    resolution=mg_res,
                                                    max_wait=mg_max_wait,
                                                    queued_max_wait=mg_q_wait,
                                                )
                                                break
                                            except Exception as k_exc:
                                                last_mg_exc = k_exc
                                                if mgmuse_api.is_balance_or_rate_error(str(k_exc)):
                                                    continue
                                                raise
                                        if mg_meta is None and last_mg_exc is not None:
                                            raise last_mg_exc
                                        if bool(topai_cfg.get("auto_heal_enabled", True)):
                                            heal_max = int(topai_cfg.get("auto_heal_max_retries", 1))
                                            heal_used = int(round_ctrl.setdefault("auto_heal_used", {}).get(idx, 0))
                                            heal_err = _quick_auto_heal_check(tmp_video, float(target_dur))
                                            if not heal_err and bool(mgmuse_cfg.get("frame0_fidelity_gate_enabled", True)):
                                                heal_err = _check_frame0_fidelity(img_path, tmp_video)
                                            if heal_err and heal_used < heal_max:
                                                with round_lock:
                                                    round_ctrl["auto_heal_used"][idx] = heal_used + 1
                                                tmp_video.unlink(missing_ok=True)
                                                _log_status(f"[{spec['mode']}] Video {idx} MGMUSE Auto-Heal triggered ({heal_err}); falling back to TopAI...")
                                                _record_event(idx, f"MGMUSE Auto-Heal phát hiện lỗi {heal_err} → fallback sang TopAI.")
                                                attempt_errors.append(f"MGMUSE ({mg_model}) auto-heal: {heal_err}")
                                                non_quota_error = True
                                                raise RuntimeError(f"Auto-Heal triggered ({heal_err})")
                                        if used_adjust_note:
                                            _record_event(idx, f"Thành công lại với MGMUSE ({mg_model}) [đã thêm PROMPT_ADJUST_NOTE].")
                                        res = _record_success(
                                            idx,
                                            tmp_video,
                                            mg_display,
                                            mg_label,
                                            mg_meta,
                                            is_top_priority=True,
                                        )
                                        _reset_shared_server_strikes(runs_dir, "mgmuse")
                                        return idx, "done", res, None
                                    except Exception as exc:
                                        tmp_video.unlink(missing_ok=True)
                                        err_s = str(exc)
                                        err_txt = f"MGMUSE ({mg_model}) error: {err_s}"
                                        last_err = err_txt
                                        if err_txt not in attempt_errors:
                                            attempt_errors.append(err_txt)
                                        _log_status(f"[{spec['mode']}] Video {idx} MGMUSE failed ({err_s}); fallback_to_topai={fallback_to_topai}")
                                        _record_event(idx, f"MGMUSE ({mg_model}) lỗi, chuyển fallback sang TopAI: {err_s}")
                                        # Never cool down MGMUSE on per-video content/policy rejections; only cool down
                                        # on account balance/token exhaustion (not transient 429).
                                        if (
                                            not mgmuse_api.is_content_policy_error(err_s)
                                            and mgmuse_api.is_balance_or_rate_error(err_s)
                                            and "429" not in err_s
                                        ):
                                            cd_sec = int(mgmuse_cfg.get("cooldown_seconds", 600))
                                            reopen = _mark_shared_server_cooldown(
                                                runs_dir, "mgmuse", None, err_s, cooldown_schedule_sec=[cd_sec]
                                            )
                                            with round_lock:
                                                round_ctrl["tier_exhausted"]["mgmuse"] = True
                                                round_ctrl["tier_reopen_at"]["mgmuse"] = reopen
                                        else:
                                            non_quota_error = True
                                        if not fallback_to_topai:
                                            break

                    for pos_in_order, (t_idx, tier, m_obj) in enumerate(ordered_tiers):
                        if m_obj is None:
                            continue
                        if deadline is not None and time.monotonic() >= deadline:
                            return idx, "deferred", None, None
                        mid = tier["model"]
                        shared_cd = _load_shared_server_health(runs_dir)
                        if mid in shared_cd:
                            with round_lock:
                                round_ctrl["tier_exhausted"][mid] = True
                                round_ctrl["tier_reopen_at"][mid] = shared_cd[mid]
                        with round_lock:
                            if round_ctrl["tier_exhausted"].get(mid):
                                continue
                        if not has_counts and t_idx < active_tier_idx and not (force or should_check_priority(st, recheck_sec)):
                            continue

                        srv = str(m_obj.get("server_id") or tier.get("server", ""))
                        raw_name = str(m_obj.get("name") or mid)
                        model_display_name = (
                            f"{srv.upper()} - {raw_name}"
                            if srv and srv.upper() not in raw_name.upper()
                            else raw_name
                        )
                        model_label = f"{model_display_name} ({mid} · {srv})"
                        if image_url is None:
                            image_url = _get_image_url(idx, img_path)
                        payload = build_model_payload(mid, srv, pass_prompt, image_url, duration=target_dur)
                        eff_max_wait = int(topai_cfg.get("generation_max_wait_seconds", 1800))
                        eff_q_wait = int(topai_cfg.get("queued_max_wait_seconds", 240))
                        if deadline is not None:
                            rem = int(deadline - time.monotonic())
                            if rem <= 30:
                                return idx, "deferred", None, None
                            eff_max_wait = min(eff_max_wait, max(60, rem))
                            eff_q_wait = min(eff_q_wait, max(45, rem))
                        try:
                            meta = None
                            last_key_exc: Exception | None = None
                            for k_cand in _keys_for_video(idx):
                                try:
                                    meta = create_and_poll(
                                        k_cand,
                                        payload,
                                        tmp_video,
                                        max_wait=eff_max_wait,
                                        queued_max_wait=eff_q_wait,
                                    )
                                    break
                                except Exception as k_exc:
                                    last_key_exc = k_exc
                                    if _is_key_balance_or_rate_error(str(k_exc)):
                                        continue
                                    raise
                            if meta is None and last_key_exc is not None:
                                raise last_key_exc
                            # A4: Fast 0.4s FFmpeg Auto-Heal check before accepting MP4
                            if bool(topai_cfg.get("auto_heal_enabled", True)):
                                heal_max = int(topai_cfg.get("auto_heal_max_retries", 1))
                                heal_used = int(round_ctrl.setdefault("auto_heal_used", {}).get(idx, 0))
                                heal_err = _quick_auto_heal_check(tmp_video, float(target_dur))
                                if heal_err and heal_used < heal_max:
                                    with round_lock:
                                        round_ctrl["auto_heal_used"][idx] = heal_used + 1
                                    tmp_video.unlink(missing_ok=True)
                                    _log_status(f"[{spec['mode']}] Video {idx} Auto-Heal triggered ({heal_err}) on {srv.upper()}/{mid}; retrying on next healthy model...")
                                    _record_event(idx, f"Auto-Heal phát hiện lỗi {heal_err} trên {srv.upper()} ({mid}) → tự regen sang model khác.")
                                    attempt_errors.append(f"{srv.upper()} ({mid}) auto-heal: {heal_err}")
                                    non_quota_error = True
                                    continue
                            if pos_in_order > 0 or used_adjust_note:
                                _record_event(
                                    idx,
                                    f"Thành công với {srv.upper()} ({mid})"
                                    + (" [đã thêm PROMPT_ADJUST_NOTE]" if used_adjust_note else " [fallback sang model khác]"),
                                )
                            res = _record_success(
                                idx,
                                tmp_video,
                                model_display_name,
                                model_label,
                                meta,
                                is_top_priority=(mid == top_priority_id),
                            )
                            _reset_shared_server_strikes(runs_dir, mid)
                            return idx, "done", res, None
                        except Exception as exc:
                            tmp_video.unlink(missing_ok=True)
                            err_txt = f"{srv.upper()} ({mid}) error: {exc}"
                            last_err = err_txt
                            attempt_errors.append(err_txt)
                            _log_status(f"[{spec['mode']}] Video {idx} failed on {srv.upper()}/{mid}: {exc}")
                            if pos_in_order == 0 and not used_adjust_note:
                                _record_event(idx, f"Model chính {srv.upper()} ({mid}) lỗi, chuyển thử model khác: {exc}")
                            if _is_quota_or_unavailable_error(str(exc)):
                                reopen = _extract_reopen_at(str(exc))
                                reopen = _mark_shared_server_cooldown(
                                    runs_dir, mid, reopen, str(exc), cooldown_schedule_sec=stall_cooldown_schedule
                                )
                                with round_lock:
                                    round_ctrl["tier_exhausted"][mid] = True
                                    round_ctrl["tier_reopen_at"][mid] = reopen
                            else:
                                non_quota_error = True

                if non_quota_error:
                    return idx, "error", None, " | ".join(attempt_errors) if attempt_errors else (last_err or "Generation error")

                with round_lock:
                    round_ctrl["pause_for_maintenance"] = True
                return idx, "maintenance", None, last_err or "All servers unavailable"

            for t_idx, tier, m_obj in ordered_tiers:
                if m_obj is None:
                    continue
                mid = tier["model"]
                with round_lock:
                    if round_ctrl["tier_exhausted"].get(mid):
                        continue
                if not has_counts and t_idx < active_tier_idx and not (force or should_check_priority(st, recheck_sec)):
                    continue

                srv = str(m_obj.get("server_id") or tier.get("server", ""))
                raw_name = str(m_obj.get("name") or mid)
                model_display_name = (
                    f"{srv.upper()} - {raw_name}"
                    if srv and srv.upper() not in raw_name.upper()
                    else raw_name
                )
                model_label = f"{model_display_name} ({mid} · {srv})"
                attempt_prompt = prompt
                retried_with_note = False
                while True:
                    if image_url is None:
                        image_url = _get_image_url(idx, img_path)
                    payload = build_model_payload(mid, srv, attempt_prompt, image_url, duration=target_dur)
                    try:
                        meta = None
                        last_key_exc = None
                        for k_cand in _keys_for_video(idx):
                            try:
                                meta = create_and_poll(
                                    k_cand,
                                    payload,
                                    tmp_video,
                                    max_wait=int(topai_cfg.get("generation_max_wait_seconds", 1800)),
                                    queued_max_wait=int(topai_cfg.get("queued_max_wait_seconds", 600)),
                                )
                                break
                            except Exception as k_exc:
                                last_key_exc = k_exc
                                if _is_key_balance_or_rate_error(str(k_exc)):
                                    continue
                                raise
                        if meta is None and last_key_exc is not None:
                            raise last_key_exc
                        res = _record_success(
                            idx,
                            tmp_video,
                            model_display_name,
                            model_label,
                            meta,
                            is_top_priority=(mid == top_priority_id),
                        )
                        _reset_shared_server_strikes(runs_dir, mid)
                        return idx, "done", res, None
                    except Exception as exc:
                        tmp_video.unlink(missing_ok=True)
                        if not retried_with_note and is_prompt_or_image_rejection(str(exc)):
                            retried_with_note = True
                            if PROMPT_ADJUST_NOTE not in attempt_prompt:
                                attempt_prompt = f"{prompt}\n\n{PROMPT_ADJUST_NOTE}"
                            _log_status(f"[{spec['mode']}] Video {idx} rejected on {srv}/{mid}; retrying once with safe-edit note...")
                            continue
                        last_err = f"{srv.upper()} error: {exc}"
                        if t_idx < len(model_chain) - 1:
                            with state_lock:
                                if resolved_out_dir is not None:
                                    isolated_state["last_priority_check_at"] = pm.now_iso()
                                else:
                                    _, cur_st_p, st_now = _load_live_state()
                                    st_now["last_priority_check_at"] = pm.now_iso()
                                    _save_state_atomic(cur_st_p, st_now)
                        if _is_quota_or_unavailable_error(str(exc)):
                            reopen = _extract_reopen_at(str(exc))
                            reopen = _mark_shared_server_cooldown(
                                runs_dir, mid, reopen, str(exc), cooldown_schedule_sec=stall_cooldown_schedule
                            )
                            with round_lock:
                                round_ctrl["tier_exhausted"][mid] = True
                                round_ctrl["tier_reopen_at"][mid] = reopen
                        else:
                            non_quota_error = True
                        break

            if non_quota_error:
                return idx, "error", None, last_err or "Generation error"

            with round_lock:
                round_ctrl["pause_for_maintenance"] = True
            return idx, "maintenance", None, last_err or "All servers unavailable"

        # Sliding-window queue: submit up to max_workers initially, and immediately push
        # the next pending video whenever any in-flight video finishes (so one slow HD clip
        # never stalls the remaining clips in the story).
        queue = list(pending)
        with ThreadPoolExecutor(max_workers=max(1, min(max_workers, len(queue)))) as pool:
            in_flight: dict[Any, str] = {}

            def _refill_window() -> None:
                while len(in_flight) < max_workers and queue:
                    with round_lock:
                        if round_ctrl["pause_for_cooldown"] or round_ctrl["pause_for_maintenance"]:
                            return
                    if deadline is not None and time.monotonic() >= deadline:
                        return
                    next_idx = queue.pop(0)
                    in_flight[pool.submit(_try_video_once, next_idx)] = next_idx

            _refill_window()
            while in_flight:
                done_set, _ = wait(list(in_flight.keys()), return_when=FIRST_COMPLETED)
                for fut in done_set:
                    idx = in_flight.pop(fut)
                    try:
                        _, outcome, res, err = fut.result()
                    except Exception as exc:
                        outcome, res, err = "error", None, str(exc)

                    if outcome == "done" and res is not None:
                        results_map[idx] = res
                        if idx in pending:
                            pending.remove(idx)
                        consecutive_errors = 0
                    elif outcome == "deferred":
                        pass
                    elif outcome == "error":
                        consecutive_errors += 1
                        _record_failure(idx, err or "Unknown generation error")
                        results_map[idx] = {"status": "failed", "error": err}
                        _log_status(
                            f"[{spec['mode']}] Video {idx} failed ({consecutive_errors}/{err_limit} consecutive errors): {err}"
                        )
                        if consecutive_errors >= err_limit:
                            with round_lock:
                                round_ctrl["pause_for_cooldown"] = True
                    elif outcome == "maintenance":
                        results_map[idx] = {"status": "failed", "error": err}
                        with round_lock:
                            round_ctrl["pause_for_maintenance"] = True
                _refill_window()

        tier_exhausted = dict(round_ctrl["tier_exhausted"])
        tier_reopen_at = dict(round_ctrl["tier_reopen_at"])

        if round_ctrl["pause_for_maintenance"]:
            _log_status(
                f"[{spec['mode']}] All configured servers unavailable/maintenance. Sleeping {maint_wait_sec}s (10m)..."
            )
            if not _sleep_with_deadline(maint_wait_sec, deadline):
                break
        elif consecutive_errors >= err_limit:
            _log_status(
                f"[{spec['mode']}] Reached {consecutive_errors} consecutive errors. Resting {err_cooldown_sec}s (20m)..."
            )
            consecutive_errors = 0
            if not _sleep_with_deadline(err_cooldown_sec, deadline):
                break

    for idx in pending:
        if idx not in results_map:
            results_map[idx] = {"status": "timed_out_not_started", "error": "Max runtime reached before completion."}

    return {
        "story_id": story_id,
        "mode": spec["mode"],
        "workers": max_workers,
        "suffix": suffix,
        "out_dir": str(resolved_out_dir) if resolved_out_dir else None,
        "results": {idx: results_map[idx] for idx in indices},
        "elapsed_seconds": round(time.monotonic() - started_mono, 1),
        "part2": (
            {"skipped": True, "out_dir": str(resolved_out_dir)}
            if resolved_out_dir is not None
            else update_story_video_progress(cfg, runs_dir, story_id)
        ),
    }


def execute_single_clip_task(
    cfg: dict[str, Any],
    runs_dir: Path,
    story_id: str,
    idx: str,
    *,
    provider: str,
    use_adjust_note: bool = False,
    mode: str = "15s",
    story_lock: threading.Lock,
    topai_key_ring: list[str],
    mgmuse_keys: list[str],
    flowsmuse_keys: list[str] | None = None,
    topai_models_cache: list[dict[str, Any]] | None = None,
    mgmuse_upload_cache: dict[tuple[str, str, str], str] | None = None,
    flowsmuse_upload_cache: dict[tuple[str, str, str], str] | None = None,
    topai_upload_cache: dict[tuple[str, str], str] | None = None,
    upload_cache_lock: threading.Lock | None = None,
    mgmuse_worker_slot: int | None = None,
    flowsmuse_worker_slot: int | None = None,
    topai_worker_slot: int | None = None,
    prefer_strict_frame0: bool = False,
) -> dict[str, Any]:
    """Execute one (story_id, clip_idx) render on a specific provider ('mgmuse', 'flowsmuse', or 'topai') for Global Video Pool.

    Returns a structured dict with status in:
      - 'done'              : clip saved & state.json updated
      - 'policy_error'      : content/NSFW/safety moderation rejection (never cools down server)
      - 'infra_error'       : transient proxy/timeout/502/auto-heal failure (re-queue to alternate tier)
      - 'provider_cooldown' : provider exhausted/maintenance/balance depleted (worker should pause/yield)
    """
    topai_cfg = cfg["topai"]
    mgmuse_cfg = cfg.get("mgmuse", {})
    spec = get_mode_spec(cfg, mode)
    target_dur = str(spec["duration_seconds"])
    m_sid = re.search(r"(\d+)$", str(story_id))
    story_num = int(m_sid.group(1)) if m_sid else 0
    v_num = int(idx) if idx.isdigit() else 0

    def _load_st() -> tuple[Path, Path, dict[str, Any]]:
        for att in range(4):
            try:
                cur_dir = pm.resolve_story_dir(cfg, runs_dir, story_id)
                cur_sp = cur_dir / "state.json"
                return cur_dir, cur_sp, json.loads(cur_sp.read_text(encoding="utf-8"))
            except (FileNotFoundError, OSError, ValueError):
                if att == 3:
                    raise
                time.sleep(0.4)
        raise RuntimeError("Unreachable")

    def _log_ev(msg: str) -> None:
        try:
            with story_lock:
                _, sp, st_cur = _load_st()
                st_cur.setdefault("video_events", []).append({"at": pm.now_iso(), "video": idx, "message": msg})
                st_cur["updated_at"] = pm.now_iso()
                _save_state_atomic(sp, st_cur)
        except Exception:
            pass

    def _save_done(
        tmp_vid: Path,
        display_name: str,
        label: str,
        meta: dict[str, Any],
        is_top: bool,
        quality_metrics: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with story_lock:
            cur_dir0, _, st_pre = _load_st()
            hook_tags_pre = st_pre.get("hook_tags") or []
            tags_u_pre = {str(t).strip().upper() for t in hook_tags_pre if str(t).strip()}
            # Per-clip script-aware covert detection (supports hybrid hooks like Row 58 / #69
            # where individual clips freely choose covert eavesdrop vs direct confrontation!)
            script_anchor_pre = ""
            try:
                sp_pre = cur_dir0 / "scripts" / f"script_{idx}.txt"
                if sp_pre.exists():
                    s_txt_pre = sp_pre.read_text(encoding="utf-8", errors="ignore")
                    m_sa_pre = re.search(r"SCENE ANCHOR:\s*(.*?)(?:\n\s*15-SECOND|\n\s*20-SECOND|\Z)", s_txt_pre, re.S | re.I)
                    script_anchor_pre = (m_sa_pre.group(1) if m_sa_pre else s_txt_pre[:500]).lower()
            except Exception:
                script_anchor_pre = ""
            is_script_covert = bool(
                re.search(
                    r"\b(?:back-of-head|silhouette|telephoto\s+voyeur|hiding\s+behind|eavesdrop\w*|hidden\s+observer)\b",
                    script_anchor_pre,
                )
            )
            is_covert_clip = bool(tags_u_pre & {"COVERT_PA1", "COVERT_PA2"}) or is_script_covert
            row_idx_str = str(st_pre.get("row_index") or "").strip()
            row_intense_map = topai_cfg.get("row_intense_clip_indices") if isinstance(topai_cfg.get("row_intense_clip_indices"), dict) else {}
            raw_intense_list = row_intense_map.get(row_idx_str) or topai_cfg.get("intense_clip_indices") or ["01", "02", "03"]
            intense_ids_cfg = {f"{int(x):02d}" for x in raw_intense_list}
            is_intense_clip = (idx in intense_ids_cfg) and not is_covert_clip
            eff_display_name = (
                f"{display_name}_intense"
                if (is_intense_clip and "_intense" not in display_name)
                else display_name
            )
            for att_mv in range(2):
                cur_dir, cur_sp, st_cur = _load_st()
                final_vid = resolve_video_output_path(st_cur, cur_dir, idx, eff_display_name)
                final_vid.parent.mkdir(parents=True, exist_ok=True)
                for old_m in final_vid.parent.glob(f"{idx}.*.mp4"):
                    if old_m != final_vid:
                        old_m.unlink(missing_ok=True)
                try:
                    shutil.move(str(tmp_vid), str(final_vid))
                    break
                except FileNotFoundError:
                    if att_mv == 1:
                        raise
                    time.sleep(0.4)
            bgm_info = ""
            if bool(topai_cfg.get("auto_bgm_mix", True)):
                bgm_ok, bgm_msg = audio_bgm.mix_bgm_in_place(
                    final_vid,
                    hook_tags=hook_tags_pre,
                    story_num=story_num,
                    clip_idx=v_num,
                    is_intense=is_intense_clip,
                    is_covert_override=is_covert_clip,
                    raw_backup_dir=cur_dir / "videos_raw",
                )
                bgm_info = bgm_msg if bgm_ok else f"bgm_skip:{bgm_msg}"
            dur_sec = get_mp4_duration_seconds(final_vid)
            st_cur.setdefault("videos", {})[idx] = "done"
            st_cur.setdefault("video_files", {})[idx] = final_vid.name
            if dur_sec is not None:
                st_cur.setdefault("video_durations", {})[idx] = dur_sec
            if quality_metrics is not None or bgm_info:
                qm_save = dict(quality_metrics or {})
                if bgm_info:
                    qm_save["bgm"] = bgm_info
                qm_save["intense"] = is_intense_clip
                st_cur.setdefault("video_quality", {})[idx] = qm_save
            st_cur["active_model"] = label
            st_cur["video_mode"] = spec["mode"]
            if is_top:
                st_cur["last_priority_check_at"] = None
            st_cur["updated_at"] = pm.now_iso()
            _save_state_atomic(cur_sp, st_cur)
        return {
            "status": "done",
            "provider": provider,
            "story_id": story_id,
            "idx": idx,
            "path": str(final_vid),
            "model_name": eff_display_name,
            "duration_sec": dur_sec,
            "quality_metrics": quality_metrics or {},
            **meta,
        }

    # Check if already completed
    with story_lock:
        story_dir, _, st0 = _load_st()
        if st0.get("videos", {}).get(idx) == "done":
            existing_name = (st0.get("video_files") or {}).get(idx)
            export_dir = Path(st0["export_dir"]) if st0.get("export_dir") else story_dir.parent
            if existing_name and (export_dir / existing_name).exists():
                return {"status": "done", "skipped": True, "provider": provider, "story_id": story_id, "idx": idx}

    script_path = story_dir / "scripts" / f"script_{idx}.txt"
    img_path = story_dir / "images" / f"frame_{idx}.png"
    if not script_path.exists() or not img_path.exists():
        return {"status": "infra_error", "provider": provider, "error": f"Missing script_{idx}.txt or frame_{idx}.png"}

    prompt = sanitize_video_prompt(script_path.read_text(encoding="utf-8").strip())
    if use_adjust_note and PROMPT_ADJUST_NOTE not in prompt:
        prompt = f"{prompt}\n\n{PROMPT_ADJUST_NOTE}"

    stage_dir = runs_dir / "_video_stage" / story_id
    stage_dir.mkdir(parents=True, exist_ok=True)
    tmp_video = stage_dir / f"video_{idx}_{provider}_{int(time.time()*1000) % 100000}.tmp.mp4"

    # === PROVIDER 0: MINIMAX H3 SV33 (Dedicated High-CTR Sensitive-Costume Priority, e.g. Row 72 / Hook #87) ===
    if provider == "h3_sv33":
        if not topai_key_ring:
            return {"status": "provider_cooldown", "provider": "h3_sv33", "error": "No TopAI API key configured for H3 SV33"}
        offset_h3 = (story_num + v_num) % len(topai_key_ring)
        k_order_h3 = topai_key_ring[offset_h3:] + topai_key_ring[:offset_h3]
        t_submit0 = time.monotonic()
        h3_meta: dict[str, Any] | None = None
        last_h3_exc: Exception | None = None
        try:
            for k in k_order_h3:
                try:
                    cache_key = (k[:16], str(img_path))
                    img_url: str | None = None
                    if topai_upload_cache is not None and upload_cache_lock is not None:
                        with upload_cache_lock:
                            img_url = topai_upload_cache.get(cache_key)
                    if not img_url:
                        img_url = upload_image(k, img_path, attempts=3)
                        if topai_upload_cache is not None and upload_cache_lock is not None:
                            with upload_cache_lock:
                                topai_upload_cache[cache_key] = img_url
                    payload = build_model_payload("minimax-h3-s8-720p", "sv33", prompt, image_url=img_url, duration=target_dur)
                    h3_meta = create_and_poll(k, payload, tmp_video, poll_interval=10, max_wait=1500, queued_max_wait=480)
                    break
                except Exception as exc_h3:
                    last_h3_exc = exc_h3
                    if is_key_level_quota_error(str(exc_h3)):
                        continue
                    raise
            if h3_meta is None:
                raise last_h3_exc or RuntimeError("H3 SV33 generation failed")
            elapsed_gen = round(time.monotonic() - t_submit0, 1)
            if bool(topai_cfg.get("auto_heal_enabled", True)):
                heal_err = _quick_auto_heal_check(tmp_video, float(target_dur))
                if heal_err:
                    tmp_video.unlink(missing_ok=True)
                    _log_ev(f"H3 SV33 Auto-Heal ({heal_err}) → retry.")
                    return {"status": "infra_error", "provider": "h3_sv33", "error": f"Auto-Heal: {heal_err}"}
            q_info = {
                "provider": "h3_sv33",
                "server": "sv33",
                "model": "minimax-h3-s8-720p",
                "elapsed_sec": elapsed_gen,
                "size_mb": round(tmp_video.stat().st_size / 1_000_000.0, 2) if tmp_video.exists() else None,
            }
            _append_quality_stat(runs_dir, {"story_id": story_id, "idx": idx, "status": "pass", **q_info})
            return _save_done(
                tmp_video,
                "SV33 - MiniMax H3 S8",
                "SV33 - MiniMax H3 S8 (minimax-h3-s8-720p · sv33)",
                h3_meta,
                is_top=True,
                quality_metrics=q_info,
            )
        except Exception as exc:
            tmp_video.unlink(missing_ok=True)
            err_s = str(exc)
            _log_ev(f"H3 SV33 (minimax-h3-s8-720p) lỗi: {err_s[:220]}")
            return {"status": "infra_error", "provider": "h3_sv33", "error": err_s}

    # === PROVIDER 1A / 1B: MGMUSE & MUSEFLOWS (uniform muse2api-class flow) ===
    if provider in ("mgmuse", "flowsmuse"):
        is_fm = provider == "flowsmuse"
        prov_mod: Any = flowsmuse_api if is_fm else mgmuse_api
        prov_keys = (
            (flowsmuse_keys if flowsmuse_keys is not None else flowsmuse_api.load_flowsmuse_api_keys())
            if is_fm
            else mgmuse_keys
        )
        prov_cfg = cfg.get("flowsmuse", {}) if is_fm else mgmuse_cfg
        prov_name = "MuseFlows" if is_fm else "MGMUSE"
        if not prov_keys:
            return {"status": "provider_cooldown", "provider": provider, "error": f"No {prov_name} API key configured"}
        shared_cd = _load_shared_server_health(runs_dir)
        if provider in shared_cd:
            return {
                "status": "provider_cooldown",
                "provider": provider,
                "error": f"{prov_name} in cooldown until {shared_cd[provider]}",
            }

        p_base = str(prov_cfg.get("base_url") or prov_mod.DEFAULT_BASE_URL)
        p_model = str(prov_cfg.get("model") or ("muse-video" if is_fm else "muse_video_2"))
        p_res = str(prov_cfg.get("resolution") or "720p")
        p_ar = str(prov_cfg.get("aspect_ratio") or "9:16")
        p_display = str(prov_cfg.get("label") or ("MuseFlows - Muse Video 2" if is_fm else "MGMUSE - Muse Video 2"))
        p_label = f"{p_display} ({p_model} · {provider})"
        p_max_wait = int(prov_cfg.get("generation_max_wait_seconds", 1500))
        p_q_wait = int(prov_cfg.get("queued_max_wait_seconds", 480))
        p_q = int(prov_cfg.get("jpeg_quality", 90))
        p_up_conc = int(prov_cfg.get("upload_concurrency", 4 if is_fm else 3))
        p_slot = flowsmuse_worker_slot if is_fm else mgmuse_worker_slot
        p_cache = flowsmuse_upload_cache if is_fm else mgmuse_upload_cache
        offset = (int(p_slot) % len(prov_keys)) if p_slot is not None else ((story_num + v_num) % len(prov_keys))
        k_order = prov_keys[offset:] + prov_keys[:offset]

        try:
            primary_key = k_order[0]
            cache_key = (story_id, idx, primary_key[:12])
            img_ref = None
            if p_cache is not None and upload_cache_lock is not None:
                with upload_cache_lock:
                    img_ref = p_cache.get(cache_key)
            if not img_ref:
                last_u_exc: Exception | None = None
                for k_c in k_order:
                    try:
                        img_ref = prov_mod.upload_image_jpeg(
                            k_c, img_path, base_url=p_base, quality=p_q,
                            lock_dir=runs_dir, upload_concurrency=p_up_conc, slot_hint=story_num + v_num,
                        )
                        primary_key = k_c
                        break
                    except Exception as u_exc:
                        last_u_exc = u_exc
                        if prov_mod.is_balance_or_rate_error(str(u_exc)):
                            continue
                        raise
                if not img_ref:
                    raise last_u_exc or RuntimeError(f"{prov_name} image upload failed")
                if p_cache is not None and upload_cache_lock is not None:
                    with upload_cache_lock:
                        p_cache[(story_id, idx, primary_key[:12])] = img_ref

            prov_meta = None
            last_g_exc: Exception | None = None
            gen_key_order = [primary_key] + [k for k in k_order if k != primary_key]
            t_submit0 = time.monotonic()
            for k_c in gen_key_order:
                try:
                    cur_ref = img_ref
                    if k_c != primary_key:
                        cur_ref = prov_mod.upload_image_jpeg(
                            k_c, img_path, base_url=p_base, quality=p_q,
                            lock_dir=runs_dir, upload_concurrency=p_up_conc, slot_hint=story_num + v_num,
                        )
                    ref_kw = {"image_ref": cur_ref} if is_fm else {"file_id": cur_ref}
                    prov_meta = prov_mod.create_and_poll(
                        k_c, base_url=p_base, model=p_model, prompt=prompt,
                        out_path=tmp_video, duration=int(target_dur), aspect_ratio=p_ar,
                        resolution=p_res, max_wait=p_max_wait, queued_max_wait=p_q_wait,
                        **ref_kw,
                    )
                    break
                except Exception as g_exc:
                    last_g_exc = g_exc
                    if prov_mod.is_balance_or_rate_error(str(g_exc)):
                        continue
                    raise
            if prov_meta is None:
                raise last_g_exc or RuntimeError(f"{prov_name} generation failed")
            elapsed_gen = round(time.monotonic() - t_submit0, 1)

            f0_metrics: dict[str, Any] = {}
            if bool(topai_cfg.get("auto_heal_enabled", True)):
                heal_err = _quick_auto_heal_check(tmp_video, float(target_dur))
                if heal_err:
                    _append_quality_stat(runs_dir, {
                        "story_id": story_id, "idx": idx, "provider": provider, "server": provider, "model": p_model,
                        "status": "auto_heal_fail", "reason": heal_err, "elapsed_sec": elapsed_gen,
                    })
                    tmp_video.unlink(missing_ok=True)
                    _log_ev(f"{prov_name} Auto-Heal ({heal_err}) → đẩy sang hàng đợi dự phòng.")
                    return {"status": "auto_heal_fail", "provider": provider, "error": f"Auto-Heal: {heal_err}"}
                if bool(prov_cfg.get("frame0_fidelity_gate_enabled", True)):
                    f0_err, f0_metrics = _measure_frame0_fidelity(img_path, tmp_video)
                    if f0_err:
                        _append_quality_stat(runs_dir, {
                            "story_id": story_id, "idx": idx, "provider": provider, "server": provider, "model": p_model,
                            "status": "frame0_fail", "reason": f0_err, "elapsed_sec": elapsed_gen, **f0_metrics,
                        })
                        tmp_video.unlink(missing_ok=True)
                        _log_ev(f"{prov_name} Frame-0 Gate ({f0_err}) → đẩy thẳng sang TopAI (First-Frame Lock, giữ nguyên prompt gốc).")
                        return {"status": "frame0_drift", "provider": provider, "error": f"Frame-0 Gate: {f0_err}"}

            q_info = {
                "provider": provider,
                "server": provider,
                "model": p_model,
                "elapsed_sec": elapsed_gen,
                "size_mb": round(tmp_video.stat().st_size / 1_000_000.0, 2) if tmp_video.exists() else None,
                **f0_metrics,
            }
            _append_quality_stat(runs_dir, {"story_id": story_id, "idx": idx, "status": "pass", **q_info})
            if use_adjust_note:
                _log_ev(f"Thành công với {prov_name} ({p_model}) [đã thêm PROMPT_ADJUST_NOTE].")
            res = _save_done(tmp_video, p_display, p_label, prov_meta, is_top=True, quality_metrics=q_info)
            _reset_shared_server_strikes(runs_dir, provider)
            return res
        except Exception as exc:
            tmp_video.unlink(missing_ok=True)
            err_s = str(exc)
            _log_ev(f"{prov_name} ({p_model}) lỗi{' [Pass 2]' if use_adjust_note else ''}: {err_s[:220]}")
            if not is_fm:
                if not prov_mod.is_content_policy_error(err_s) and prov_mod.is_balance_exhausted_error(err_s):
                    return {"status": "quota_exhausted", "provider": provider, "error": err_s}
                if prov_mod.is_content_policy_error(err_s) or is_prompt_or_image_rejection(err_s):
                    return {"status": "policy_error", "provider": provider, "error": err_s}
                if any(tok in err_s.lower() for tok in ("http 429", "rate limit", "concurrent", "luồng", "quá nhiều yêu cầu")):
                    return {"status": "rate_limited", "provider": provider, "error": err_s}
                return {"status": "infra_error", "provider": provider, "error": err_s}

            # MuseFlows strict error classification (distinguish outage vs policy vs task failure)
            if prov_mod.is_balance_or_plan_error(err_s):
                return {"status": "provider_cooldown", "provider": provider, "error": err_s}
            if prov_mod.is_content_policy_error(err_s) or is_prompt_or_image_rejection(err_s):
                return {"status": "policy_error", "provider": provider, "error": err_s}
            if prov_mod.is_concurrent_limit_error(err_s):
                return {"status": "rate_limited", "provider": provider, "error": err_s}
            if prov_mod.is_task_terminal_failure(err_s):
                return {"status": "task_failed", "provider": provider, "error": err_s}
            return {"status": "server_unavailable", "provider": provider, "error": err_s}

    # === PROVIDER 2: TOPAI (weighted SV59/SV58/SV58HD primary load-balancing; SV62 K1 HD emergency only) ===
    if not topai_key_ring:
        return {"status": "provider_cooldown", "provider": "topai", "error": "No TopAI API key configured"}

    stall_sched = [
        int(x) for x in (topai_cfg.get("server_stall_cooldown_schedule_seconds") or [3600, 7200, 10800])
        if int(x) > 0
    ]
    max_price = int(topai_cfg.get("fallback_max_price_vnd", 1500))
    eff_max_wait = int(topai_cfg.get("generation_max_wait_seconds", 1800))
    eff_q_wait = int(topai_cfg.get("queued_max_wait_seconds", 360))
    offset = (story_num + v_num) % len(topai_key_ring)
    k_order = topai_key_ring[offset:] + topai_key_ring[:offset]

    models = topai_models_cache
    if models is None:
        try:
            models = sync_models(k_order[0])
        except Exception as exc:
            return {"status": "infra_error", "provider": "topai", "error": f"sync_models failed: {exc}"}

    shared_cd = _load_shared_server_health(runs_dir)
    chain = spec["model_chain"]
    usable_tiers: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for t_idx, tier in enumerate(chain):
        mid = tier["model"]
        if mid in shared_cd:
            continue
        cap = None if t_idx == 0 else max_price
        m_obj, _ = find_eligible_model(k_order[0], models, mid, target_dur, max_price=cap)
        if m_obj is not None:
            usable_tiers.append((tier, m_obj))

    if not usable_tiers:
        return {"status": "provider_cooldown", "provider": "topai", "error": "All TopAI tiers unavailable/cooling down"}

    # Weighted smooth round-robin across top N primary servers (e.g. SV59/SV58/SV58HD), keeping SV62 last;
    # for Frame-0 drift rescues (prefer_strict_frame0=True), keep chain[0] (SV59) first.
    lb_n = int(spec.get("load_balance_primary_tiers") or 1)
    if lb_n > 1 and not prefer_strict_frame0:
        n_pri = min(lb_n, len(usable_tiers))
        if n_pri > 1:
            pri = usable_tiers[:n_pri]
            rest = usable_tiers[n_pri:]
            weights = [max(1, int(t.get("weight", 1))) for t, _ in pri]
            total_w = sum(weights)
            cur_w = [0] * n_pri
            sched: list[int] = []
            for _ in range(min(100, total_w)):
                for i in range(n_pri):
                    cur_w[i] += weights[i]
                best_i = max(range(n_pri), key=lambda i: (cur_w[i], -i))
                cur_w[best_i] -= total_w
                sched.append(best_i)
            slot_seed = topai_worker_slot if topai_worker_slot is not None else (story_num * 10 + v_num)
            chosen_i = sched[abs(int(slot_seed)) % len(sched)] if sched else 0
            usable_tiers = [pri[chosen_i]] + [p for i, p in enumerate(pri) if i != chosen_i] + rest

    # Upload Frame-0 image once per (story_id, idx)
    cache_key = (story_id, idx)
    image_url = None
    if topai_upload_cache is not None and upload_cache_lock is not None:
        with upload_cache_lock:
            image_url = topai_upload_cache.get(cache_key)
    if not image_url:
        last_up_exc: Exception | None = None
        for k_c in k_order:
            try:
                image_url = upload_image(k_c, img_path)
                break
            except Exception as exc:
                last_up_exc = exc
                if _is_key_balance_or_rate_error(str(exc)):
                    continue
                break
        if not image_url:
            return {"status": "infra_error", "provider": "topai", "error": f"TopAI image upload failed: {last_up_exc}"}
        if topai_upload_cache is not None and upload_cache_lock is not None:
            with upload_cache_lock:
                topai_upload_cache[cache_key] = image_url

    # Try healthy tiers in order; on policy rejection or quota/unavailable/frame0_gate, continue to remaining tiers
    # so every TopAI server (SV59 / SV58 / SV58-HD / SV62 K1) gets a chance before returning policy_error.
    last_err = ""
    saw_policy_any = False
    saw_frame0_any = False
    cross_fb = bool(spec.get("cross_model_fallback_before_prompt_adjust", True))
    for tier, m_obj in usable_tiers:
        mid = tier["model"]
        srv = str(m_obj.get("server_id") or tier.get("server", ""))
        raw_name = str(m_obj.get("name") or mid)
        disp = f"{srv.upper()} - {raw_name}" if srv and srv.upper() not in raw_name.upper() else raw_name
        label = f"{disp} ({mid} · {srv})"
        payload = build_model_payload(mid, srv, prompt, image_url, duration=target_dur)
        try:
            t_submit0 = time.monotonic()
            meta = None
            last_k_exc: Exception | None = None
            for k_c in k_order:
                try:
                    meta = create_and_poll(k_c, payload, tmp_video, max_wait=eff_max_wait, queued_max_wait=eff_q_wait)
                    break
                except Exception as k_exc:
                    last_k_exc = k_exc
                    if _is_key_balance_or_rate_error(str(k_exc)):
                        continue
                    raise
            if meta is None:
                raise last_k_exc or RuntimeError("TopAI generation failed")
            elapsed_gen = round(time.monotonic() - t_submit0, 1)

            f0_metrics: dict[str, Any] = {}
            if bool(topai_cfg.get("auto_heal_enabled", True)):
                heal_err = _quick_auto_heal_check(tmp_video, float(target_dur))
                if heal_err:
                    _append_quality_stat(runs_dir, {
                        "story_id": story_id, "idx": idx, "provider": "topai", "server": srv, "model": mid,
                        "status": "auto_heal_fail", "reason": heal_err, "elapsed_sec": elapsed_gen,
                    })
                    tmp_video.unlink(missing_ok=True)
                    _log_ev(f"TopAI {srv.upper()} Auto-Heal ({heal_err}).")
                    last_err = f"Auto-Heal ({srv.upper()}): {heal_err}"
                    return {"status": "auto_heal_fail", "provider": "topai", "error": last_err}
                if bool(tier.get("frame0_gate", False)):
                    f0_err, f0_metrics = _measure_frame0_fidelity(img_path, tmp_video)
                    if f0_err:
                        _append_quality_stat(runs_dir, {
                            "story_id": story_id, "idx": idx, "provider": "topai", "server": srv, "model": mid,
                            "status": "frame0_fail", "reason": f0_err, "elapsed_sec": elapsed_gen, **f0_metrics,
                        })
                        tmp_video.unlink(missing_ok=True)
                        _log_ev(f"TopAI {srv.upper()} Frame-0 Gate ({f0_err}) → trả kết quả (không thử SV58/SV62).")
                        last_err = f"Frame-0 Gate ({srv.upper()}): {f0_err}"
                        return {"status": "frame0_drift", "provider": "topai", "error": last_err}

            q_info = {
                "provider": "topai",
                "server": srv,
                "model": mid,
                "elapsed_sec": elapsed_gen,
                "size_mb": round(tmp_video.stat().st_size / 1_000_000.0, 2) if tmp_video.exists() else None,
                **f0_metrics,
            }
            _append_quality_stat(runs_dir, {"story_id": story_id, "idx": idx, "status": "pass", **q_info})
            if use_adjust_note:
                _log_ev(f"Thành công với {srv.upper()} ({mid}) [đã thêm PROMPT_ADJUST_NOTE].")
            res = _save_done(tmp_video, disp, label, meta, is_top=(mid == chain[0]["model"]), quality_metrics=q_info)
            _reset_shared_server_strikes(runs_dir, mid)
            return res
        except Exception as exc:
            tmp_video.unlink(missing_ok=True)
            err_s = str(exc)
            last_err = f"{srv.upper()} ({mid}): {err_s}"
            _log_ev(f"{srv.upper()} ({mid}) lỗi{' [Pass 2]' if use_adjust_note else ''}: {err_s[:220]}")
            if _is_quota_or_unavailable_error(err_s):
                reopen = _extract_reopen_at(err_s)
                _mark_shared_server_cooldown(runs_dir, mid, reopen, err_s, cooldown_schedule_sec=stall_sched)
                continue  # try next server tier
            if is_prompt_or_image_rejection(err_s) or mgmuse_api.is_content_policy_error(err_s):
                saw_policy_any = True
                if cross_fb:
                    continue  # try remaining TopAI servers (SV59/SV58/SV58-HD/SV62) before declaring TopAI policy fail
                return {"status": "policy_error", "provider": "topai", "error": last_err}
            return {"status": "infra_error", "provider": "topai", "error": last_err}

    if saw_policy_any:
        return {"status": "policy_error", "provider": "topai", "error": last_err or "All TopAI tiers rejected by content policy"}
    if saw_frame0_any:
        return {"status": "infra_error", "provider": "topai", "error": last_err or "All TopAI tiers failed Frame-0 gate"}
    return {"status": "provider_cooldown", "provider": "topai", "error": last_err or "TopAI tiers exhausted"}


def finalize_story_if_complete(cfg: dict[str, Any], runs_dir: Path, story_id: str) -> dict[str, Any]:
    """Finalize Part 2 (-part 1 -> -part 2, Sheet Part 2, check.txt, manifest) once a story finishes all clips."""
    part2 = update_story_video_progress(cfg, runs_dir, story_id)
    try:
        pm.write_story_check_report(cfg, runs_dir, story_id)
    except Exception:
        pass
    return part2


def cmd_run_story(args: argparse.Namespace) -> int:
    cfg = pm.load_config()
    runs_dir = pm.get_runs_dir(cfg)
    story_dir = pm.resolve_story_dir(cfg, runs_dir, args.story_id)
    if not (story_dir / "state.json").exists():
        print(json.dumps({"error": f"state.json not found for {args.story_id}"}))
        return 1

    try:
        api_keys = load_api_keys()
    except Exception:
        if not mgmuse_api.is_mgmuse_enabled(cfg):
            raise
        api_keys = []
    workers = int(args.workers if args.workers is not None else cfg["topai"].get("parallel_workers", 2))
    indices = [f"{int(x):02d}" for x in args.indices] if args.indices else [f"{i:02d}" for i in range(1, 11)]

    summary = run_single_story(
        cfg,
        runs_dir,
        args.story_id,
        indices,
        args.force,
        api_keys,
        workers=workers,
        mode=getattr(args, "mode", None),
        max_runtime_seconds=getattr(args, "max_runtime", None),
        override_model=getattr(args, "model", None),
        suffix=getattr(args, "suffix", "") or "",
        out_dir=getattr(args, "out_dir", None),
        video_suffix=getattr(args, "video_suffix", "") or "",
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def cmd_run_queue(args: argparse.Namespace) -> int:
    """Process all Part-1-completed stories whose Part-2 videos are not finished yet."""
    cfg = pm.load_config()
    runs_dir = pm.get_runs_dir(cfg)
    manifest = pm.load_manifest(runs_dir)

    queue = [
        s["story_id"]
        for s in manifest.get("stories", [])
        if s.get("content_status") == "done" and s.get("video_status") != "done"
    ]
    if not queue:
        print(json.dumps({"ok": True, "processed": [], "message": "No Part-1 completed stories waiting for videos."}))
        return 0

    try:
        api_keys = load_api_keys()
    except Exception:
        if not mgmuse_api.is_mgmuse_enabled(cfg):
            raise
        api_keys = []
    workers = int(args.workers if args.workers is not None else cfg["topai"].get("parallel_workers", 2))
    indices = [f"{i:02d}" for i in range(1, 11)]

    processed = [
        run_single_story(
            cfg,
            runs_dir,
            sid,
            indices,
            args.force,
            api_keys,
            workers=workers,
            mode=getattr(args, "mode", None),
            max_runtime_seconds=getattr(args, "max_runtime", None),
        )
        for sid in queue
    ]

    print(json.dumps({"ok": True, "processed": processed}, ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="TopAI API video generator for story-video-pipeline")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_chk = sub.add_parser("check-models", help="Check priority & fallback model availability for --mode")
    p_chk.add_argument("--mode", choices=["20s", "15s"], default=None, help="Video duration mode (default from config.json)")
    p_chk.set_defaults(func=cmd_check_models)

    p_run = sub.add_parser("run-story", help="Generate videos 01..10 via TopAI API and finalize Part 2")
    p_run.add_argument("--story-id", required=True)
    p_run.add_argument("--mode", choices=["20s", "15s"], default=None, help="15s (default, SV20->SV3) or 20s (SV20->SV4)")
    p_run.add_argument("--model", default=None, help="Optional single-model override e.g. minimax-h3-turbo")
    p_run.add_argument("--suffix", default="", help="Optional script/image filename suffix e.g. '-ver 2'")
    p_run.add_argument("--out-dir", default=None, help="Optional custom output folder (skips state.json/Part2 mutation)")
    p_run.add_argument("--video-suffix", default="", help="Optional suffix appended before .mp4 when using --out-dir e.g. '-fix'")
    p_run.add_argument("--indices", nargs="*", help="Optional subset e.g. 05 10")
    p_run.add_argument("--workers", type=int, default=None, help="Parallel video workers")
    p_run.add_argument("--max-runtime", type=int, default=None, help="Optional max runtime seconds (0=unlimited)")
    p_run.add_argument("--force", action="store_true")
    p_run.set_defaults(func=cmd_run_story)

    p_q = sub.add_parser("run-queue", help="Generate videos for all Part-1 completed stories waiting on Part 2")
    p_q.add_argument("--mode", choices=["20s", "15s"], default=None, help="15s (default, SV20->SV3) or 20s (SV20->SV4)")
    p_q.add_argument("--workers", type=int, default=None, help="Parallel video workers")
    p_q.add_argument("--max-runtime", type=int, default=None, help="Optional max runtime seconds (0=unlimited)")
    p_q.add_argument("--force", action="store_true")
    p_q.set_defaults(func=cmd_run_queue)
    return p


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
