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
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPT_DIR.parent
LOCAL_CONFIG_PATH = SKILL_DIR / "config.local.json"
BASE_URL = "https://topai.io.vn/api"

sys.path.insert(0, str(SCRIPT_DIR))
import pipeline_manager as pm  # noqa: E402
import validators  # noqa: E402


def load_api_key() -> str:
    env_key = os.environ.get("TOPAI_API_KEY", "").strip()
    if env_key:
        return env_key
    if LOCAL_CONFIG_PATH.exists():
        data = json.loads(LOCAL_CONFIG_PATH.read_text(encoding="utf-8"))
        if data.get("topai_api_key"):
            return str(data["topai_api_key"]).strip()
    cfg = pm.load_config()
    if cfg.get("topai", {}).get("api_key"):
        return str(cfg["topai"]["api_key"]).strip()
    raise RuntimeError("Missing TopAI API key (set TOPAI_API_KEY or config.local.json).")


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

    if model_id == "muse-video-9":
        payload = {
            "model": model_id,
            "server": server_id or "sv62",
            "prompt": prompt,
            "aspect_ratio": "9:16",
            "resolution": "720p",
            "duration": dur,
        }
        if image_url:
            payload["image_url"] = image_url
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
    return bool(
        model
        and model.get("type", "video") == "video"
        and model.get("enabled")
        and not model.get("maintenance")
        and model.get("server_status") in ("healthy", "active", None)
    )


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
        for tok in ("h3_long_sold_out", "sold out", "maintenance", "bảo trì", "hết suất")
    )


def create_and_poll(
    api_key: str,
    payload: dict[str, Any],
    out_path: Path,
    poll_interval: int = 8,
    max_wait: int = 5400,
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
    while gen.get("status") in ("queued", "processing", "pending", None):
        if time.time() > deadline:
            raise TimeoutError(f"Generation {gen_id} timed out after {max_wait}s")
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
    tmp = state_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(state_path)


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
    api_key: str,
    workers: int = 2,
    mode: str | None = None,
    max_runtime_seconds: int | None = None,
    override_model: str | None = None,
    suffix: str = "",
    out_dir: Path | str | None = None,
    video_suffix: str = "",
) -> dict[str, Any]:
    """Generate videos across N-tier model_chain with 10m maintenance wait & 20m error cooldown."""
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
    max_workers = max(1, min(int(workers), 15))
    deadline = (started_mono + max_runtime_seconds) if (max_runtime_seconds and max_runtime_seconds > 0) else None

    state_lock = threading.Lock()
    uploaded_urls: dict[str, str] = {}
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
            uploaded_urls[idx] = upload_image(api_key, img_path)
        return uploaded_urls[idx]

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

        try:
            active_models = sync_models(api_key)
            evaluated_tiers: list[tuple[int, dict[str, Any], dict[str, Any] | None]] = []
            for t_idx, tier in enumerate(model_chain):
                cap = None if t_idx == 0 else max_price
                m_obj, _ = find_eligible_model(api_key, active_models, tier["model"], target_dur, max_price=cap)
                evaluated_tiers.append((t_idx, tier, m_obj))
        except Exception as exc:
            _log_status(f"[{spec['mode']}] sync_models failed ({exc}); retrying in {maint_wait_sec}s.")
            if not _sleep_with_deadline(maint_wait_sec, deadline):
                break
            continue

        usable = [(i, t, m) for (i, t, m) in evaluated_tiers if m is not None and not tier_exhausted.get(t["model"])]
        if not usable:
            chain_desc = " -> ".join(f"{t['model']}({t['server']})" for t in model_chain)
            _log_status(
                f"[{spec['mode']}] All tiers [{chain_desc}] are unavailable/maintenance. "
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
            image_url = _get_image_url(idx, img_path)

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

                    for pos_in_order, (t_idx, tier, m_obj) in enumerate(ordered_tiers):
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
                        payload = build_model_payload(mid, srv, pass_prompt, image_url, duration=target_dur)
                        try:
                            meta = create_and_poll(
                                api_key,
                                payload,
                                tmp_video,
                                max_wait=int(topai_cfg.get("generation_max_wait_seconds", 5400)),
                            )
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
                                with round_lock:
                                    round_ctrl["tier_exhausted"][mid] = True
                                    reopen = _extract_reopen_at(str(exc))
                                    if reopen:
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
                    payload = build_model_payload(mid, srv, attempt_prompt, image_url, duration=target_dur)
                    try:
                        meta = create_and_poll(
                            api_key,
                            payload,
                            tmp_video,
                            max_wait=int(topai_cfg.get("generation_max_wait_seconds", 5400)),
                        )
                        res = _record_success(
                            idx,
                            tmp_video,
                            model_display_name,
                            model_label,
                            meta,
                            is_top_priority=(mid == top_priority_id),
                        )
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
                            with round_lock:
                                round_ctrl["tier_exhausted"][mid] = True
                                reopen = _extract_reopen_at(str(exc))
                                if reopen:
                                    round_ctrl["tier_reopen_at"][mid] = reopen
                        else:
                            non_quota_error = True
                        break

            if non_quota_error:
                return idx, "error", None, last_err or "Generation error"

            with round_lock:
                round_ctrl["pause_for_maintenance"] = True
            return idx, "maintenance", None, last_err or "All servers unavailable"

        batch_size = max_workers
        batch = pending[:batch_size]
        with ThreadPoolExecutor(max_workers=len(batch)) as pool:
            futures = {pool.submit(_try_video_once, idx): idx for idx in batch}
            for fut in as_completed(futures):
                idx = futures[fut]
                try:
                    _, outcome, res, err = fut.result()
                except Exception as exc:
                    outcome, res, err = "error", None, str(exc)

                if outcome == "done" and res is not None:
                    results_map[idx] = res
                    if idx in pending:
                        pending.remove(idx)
                    consecutive_errors = 0
                elif outcome == "error":
                    consecutive_errors += 1
                    _record_failure(idx, err or "Unknown generation error")
                    results_map[idx] = {"status": "failed", "error": err}
                    _log_status(
                        f"[{spec['mode']}] Video {idx} failed ({consecutive_errors}/{err_limit} consecutive errors): {err}"
                    )
                    if consecutive_errors >= err_limit:
                        round_ctrl["pause_for_cooldown"] = True
                elif outcome == "maintenance":
                    results_map[idx] = {"status": "failed", "error": err}
                    round_ctrl["pause_for_maintenance"] = True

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


def cmd_run_story(args: argparse.Namespace) -> int:
    cfg = pm.load_config()
    runs_dir = pm.get_runs_dir(cfg)
    story_dir = pm.resolve_story_dir(cfg, runs_dir, args.story_id)
    if not (story_dir / "state.json").exists():
        print(json.dumps({"error": f"state.json not found for {args.story_id}"}))
        return 1

    api_key = load_api_key()
    workers = int(args.workers if args.workers is not None else cfg["topai"].get("parallel_workers", 2))
    indices = [f"{int(x):02d}" for x in args.indices] if args.indices else [f"{i:02d}" for i in range(1, 11)]

    summary = run_single_story(
        cfg,
        runs_dir,
        args.story_id,
        indices,
        args.force,
        api_key,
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

    api_key = load_api_key()
    workers = int(args.workers if args.workers is not None else cfg["topai"].get("parallel_workers", 2))
    indices = [f"{i:02d}" for i in range(1, 11)]

    processed = [
        run_single_story(
            cfg,
            runs_dir,
            sid,
            indices,
            args.force,
            api_key,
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
