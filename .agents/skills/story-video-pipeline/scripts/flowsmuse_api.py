"""MuseFlows (flowsmuse.nexoratech.com.vn) API client for Muse Video 2 generation."""

from __future__ import annotations

import base64
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import requests

SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPT_DIR.parent
LOCAL_CONFIG_PATH = SKILL_DIR / "config.local.json"

sys.path.insert(0, str(SCRIPT_DIR))
import mgmuse_api  # noqa: E402
import pipeline_manager as pm  # noqa: E402

DEFAULT_BASE_URL = "https://flowsmuse.nexoratech.com.vn"


def _clean_origin(base_url: str) -> str:
    base = str(base_url or DEFAULT_BASE_URL).strip().rstrip("/")
    for suffix in ("/api/v1", "/v1"):
        if base.endswith(suffix):
            return base[: -len(suffix)]
    return base


def _headers(api_key: str, extra: dict[str, str] | None = None) -> dict[str, str]:
    h = {"Authorization": f"Bearer {api_key}"}
    if extra:
        h.update(extra)
    return h


def encode_jpeg_data_url(img_path: Path, quality: int = 90) -> str:
    """Encode an image as a base64 JPEG data URL as a fallback when URL fetch is unavailable."""
    jpg_bytes, _ = mgmuse_api.compress_to_jpeg_bytes(img_path, quality=quality)
    b64 = base64.b64encode(jpg_bytes).decode("ascii")
    return f"data:image/jpeg;base64,{b64}"


def load_flowsmuse_api_keys() -> list[str]:
    """Load configured MuseFlows API keys from env, config.local.json, and config.json."""
    keys: list[str] = []

    def _add(val: Any) -> None:
        s = str(val or "").strip()
        if s and not s.startswith("YOUR_") and s not in keys:
            keys.append(s)

    env_multi = os.environ.get("FLOWSMUSE_API_KEYS", "").strip()
    if env_multi:
        for item in env_multi.split(","):
            _add(item)
    _add(os.environ.get("FLOWSMUSE_API_KEY", ""))

    if LOCAL_CONFIG_PATH.exists():
        data = json.loads(LOCAL_CONFIG_PATH.read_text(encoding="utf-8"))
        for item in data.get("flowsmuse_api_keys", []) or []:
            _add(item)
        _add(data.get("flowsmuse_api_key", ""))

    cfg = pm.load_config()
    fm_cfg = cfg.get("flowsmuse", {})
    for item in fm_cfg.get("api_keys", []) or []:
        _add(item)
    _add(fm_cfg.get("api_key", ""))
    return keys


def is_flowsmuse_enabled(cfg: dict[str, Any] | None = None) -> bool:
    """Return True when flowsmuse.enabled is true and at least one API key is configured."""
    cfg_obj = cfg if cfg is not None else pm.load_config()
    fm = cfg_obj.get("flowsmuse", {})
    if not bool(fm.get("enabled", False)):
        return False
    return bool(load_flowsmuse_api_keys())


def is_content_policy_error(err_msg: str) -> bool:
    """Return True when MuseFlows rejects a prompt/image due to content moderation."""
    low = str(err_msg or "").lower()
    if "không tạo được ảnh/video cho mô tả" in low or "bị từ chối chính sách" in low:
        return True
    return mgmuse_api.is_content_policy_error(err_msg)


def is_concurrent_limit_error(err_msg: str) -> bool:
    """Return True when error indicates transient per-key concurrency or queue saturation."""
    low = str(err_msg or "").lower()
    return any(
        tok in low
        for tok in (
            "http 429",
            "rate limit",
            "concurrent",
            "hàng đợi",
            "max_queue",
            "max_concurrent",
            "luồng",
            "quá nhiều yêu cầu",
        )
    )


def is_balance_or_plan_error(err_msg: str) -> bool:
    """Return True when key lacks an API-enabled plan, has expired, or is out of credits."""
    low = str(err_msg or "").lower()
    return any(
        tok in low
        for tok in (
            "http 402",
            "http 403",
            "plan_api_required",
            "insufficient",
            "không đủ credit",
            "hết credit",
            "cần nạp thêm",
            "expired",
            "hết hạn",
            "invalid api key",
            "http 401",
        )
    )


def is_balance_or_rate_error(err_msg: str) -> bool:
    """Return True for key-level balance, plan, or concurrency/rate limits."""
    return is_balance_or_plan_error(err_msg) or is_concurrent_limit_error(err_msg)


def is_task_terminal_failure(err_msg: str) -> bool:
    """Return True when MuseFlows accepted and executed a task to terminal failed/error/cancelled state."""
    low = str(err_msg or "").lower()
    return any(
        tok in low
        for tok in (
            "ended with status=failed",
            "ended with status=error",
            "ended with status=cancelled",
            "ended with status=canceled",
        )
    )


def is_healthy_and_funded(
    api_key: str,
    base_url: str = DEFAULT_BASE_URL,
    min_credits: int = 10,
) -> tuple[bool, str]:
    """Probe GET /api/v1/me to confirm MuseFlows is online, enabled, and funded."""
    data = check_wallet_balance(api_key, base_url=base_url)
    if not isinstance(data, dict):
        return False, "unreachable_or_non200"
    cust = data.get("customer") if isinstance(data.get("customer"), dict) else data
    if not cust.get("enabled", False):
        return False, "account_disabled"
    if not cust.get("api_enabled", True):
        return False, "api_disabled"
    try:
        credits_val = float(cust.get("credits") or 0)
    except (TypeError, ValueError):
        credits_val = 0.0
    if credits_val < float(min_credits):
        return False, f"low_credits={credits_val:.0f}<{min_credits}"
    return True, f"credits={credits_val:.0f}"


def check_wallet_balance(api_key: str, base_url: str = DEFAULT_BASE_URL) -> dict[str, Any] | None:
    """Query GET /api/v1/me to inspect plan, remaining credits, and max_concurrent."""
    origin = _clean_origin(base_url)
    try:
        r = requests.get(f"{origin}/api/v1/me", headers=_headers(api_key), timeout=15)
        if r.status_code == 200:
            return r.json()
    except Exception:
        pass
    return None


def upload_image_jpeg(
    api_key: str,
    img_path: Path,
    *,
    base_url: str = DEFAULT_BASE_URL,
    quality: int = 90,
    attempts: int = 3,
    lock_dir: Path | None = None,
    upload_concurrency: int = 4,
    slot_hint: int = 0,
) -> str:
    """Compress Frame-0 image to JPEG and upload to POST /api/public/assets, returning asset URL."""
    jpg_bytes, jpg_name = mgmuse_api.compress_to_jpeg_bytes(img_path, quality=quality)
    origin = _clean_origin(base_url)
    last_exc: Exception | None = None

    for attempt in range(attempts):
        try:
            with mgmuse_api._upload_slot_guard(lock_dir, upload_concurrency, slot_hint=slot_hint + attempt, namespace="flowsmuse"):
                r = requests.post(
                    f"{origin}/api/public/assets",
                    headers=_headers(api_key),
                    files={"file": (jpg_name, jpg_bytes, "image/jpeg")},
                    timeout=60,
                )
            if r.status_code >= 500 or r.status_code == 429:
                raise RuntimeError(f"MuseFlows upload HTTP {r.status_code}: {r.text[:200]}")
            if r.status_code >= 400:
                raise RuntimeError(f"MuseFlows upload HTTP {r.status_code}: {r.text[:300]}")
            data = r.json()
            asset = data.get("asset") if isinstance(data.get("asset"), dict) else data
            asset_url = asset.get("url") or asset.get("path") or data.get("url")
            if not asset_url:
                raise RuntimeError(f"MuseFlows upload returned no asset url: {r.text[:250]}")
            url_str = str(asset_url)
            if url_str.startswith("/"):
                url_str = f"{origin}{url_str}"
            return url_str
        except (requests.RequestException, ValueError, RuntimeError) as exc:
            last_exc = exc
            if is_balance_or_plan_error(str(exc)):
                raise
            if attempt < attempts - 1:
                time.sleep(2 * (attempt + 1))

    raise RuntimeError(f"MuseFlows upload_image_jpeg failed after {attempts} attempts: {last_exc}")


def create_and_poll(
    api_key: str,
    *,
    base_url: str = DEFAULT_BASE_URL,
    model: str = "muse-video",
    prompt: str,
    image_ref: str,
    out_path: Path,
    duration: int = 15,
    aspect_ratio: str = "9:16",
    resolution: str = "720p",
    poll_interval: int = 8,
    max_wait: int = 1500,
    queued_max_wait: int = 480,
) -> dict[str, Any]:
    """Submit POST /api/v1/videos/generate, poll GET /api/v1/tasks/{task_id}, and download MP4."""
    origin = _clean_origin(base_url)
    payload: dict[str, Any] = {
        "prompt": prompt,
        "aspect_ratio": aspect_ratio,
        "duration": int(duration),
        "resolution": resolution,
        "model": model,
        "image": image_ref,
    }

    gen: dict[str, Any] | None = None
    last_post_exc: Exception | None = None
    for attempt in range(4):
        try:
            r = requests.post(
                f"{origin}/api/v1/videos/generate",
                headers=_headers(api_key, {"Content-Type": "application/json"}),
                json=payload,
                timeout=45,
            )
            if r.status_code >= 500 or r.status_code == 429:
                raise RuntimeError(f"HTTP {r.status_code}: {r.text[:300]}")
            if r.status_code >= 400:
                raise RuntimeError(f"HTTP {r.status_code}: {r.text[:400]}")
            gen = r.json()
            break
        except (requests.RequestException, ValueError) as exc:
            last_post_exc = exc
        except RuntimeError as exc:
            if not any(code in str(exc) for code in ("HTTP 5", "HTTP 429")):
                raise
            last_post_exc = exc
        if attempt < 3:
            time.sleep(4 * (attempt + 1))

    if gen is None:
        raise RuntimeError(f"POST {origin}/api/v1/videos/generate failed after retries: {last_post_exc}")

    task_obj = gen.get("task") if isinstance(gen.get("task"), dict) else gen
    task_id = task_obj.get("id") or task_obj.get("task_id") or gen.get("id") or gen.get("task_id")
    if not task_id:
        raise RuntimeError(f"Unexpected MuseFlows generation response: {gen}")

    status = str(task_obj.get("status") or gen.get("status") or "queued").lower()
    progress = int(task_obj.get("progress") or gen.get("progress") or 0)
    cost = task_obj.get("cost") if task_obj.get("cost") is not None else gen.get("cost")

    deadline = time.time() + max_wait
    queued_since: float | None = time.time() if status in ("queued", "pending", "") else None
    cur_data: dict[str, Any] = task_obj

    while status in ("queued", "processing", "pending", "running", ""):
        now = time.time()
        if now > deadline:
            raise TimeoutError(f"MuseFlows task {task_id} timed out after {max_wait}s")
        if status in ("queued", "pending", "") or (status in ("processing", "running") and progress <= 14):
            if queued_since is None:
                queued_since = now
            elif queued_max_wait > 0 and (now - queued_since) > queued_max_wait:
                raise TimeoutError(
                    f"MuseFlows task {task_id} stalled at status={status} progress={progress}% for >{queued_max_wait}s"
                )
        else:
            queued_since = None

        time.sleep(poll_interval)
        try:
            pr = requests.get(f"{origin}/api/v1/tasks/{task_id}", headers=_headers(api_key), timeout=30)
            if pr.status_code >= 500 or pr.status_code == 429:
                continue
            pr.raise_for_status()
            raw = pr.json()
            cur_data = raw.get("task") if isinstance(raw.get("task"), dict) else raw
            status = str(cur_data.get("status") or "").lower()
            progress = int(cur_data.get("progress") or 0)
        except (requests.RequestException, ValueError):
            continue

    if status != "completed":
        err_detail = cur_data.get("error") or cur_data.get("message") or cur_data
        raise RuntimeError(f"MuseFlows task {task_id} ended with status={status}: {err_detail}")

    content_url = f"{origin}/api/v1/tasks/{task_id}/content"
    fallback_url = cur_data.get("url") or cur_data.get("result_url") or cur_data.get("video_url")
    if fallback_url and str(fallback_url).startswith("/"):
        fallback_url = f"{origin}{fallback_url}"
    dl_urls = [content_url] + ([str(fallback_url)] if fallback_url and str(fallback_url) != content_url else [])

    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix(".mp4.tmp")
    last_dl_exc: Exception | None = None
    downloaded = False
    for attempt in range(4):
        target_url = dl_urls[min(attempt, len(dl_urls) - 1)]
        try:
            dl = requests.get(target_url, headers=_headers(api_key), stream=True, timeout=120)
            dl.raise_for_status()
            with tmp.open("wb") as f:
                for chunk in dl.iter_content(chunk_size=65536):
                    if chunk:
                        f.write(chunk)
            if tmp.stat().st_size > 0:
                downloaded = True
                break
            tmp.unlink(missing_ok=True)
            last_dl_exc = RuntimeError(f"Downloaded MuseFlows video was 0 bytes from {target_url}")
        except requests.RequestException as exc:
            tmp.unlink(missing_ok=True)
            last_dl_exc = exc
        if attempt < 3:
            time.sleep(3)

    if not downloaded:
        raise RuntimeError(f"Failed to download MuseFlows task {task_id}: {last_dl_exc}")

    tmp.replace(out_path)
    return {
        "id": task_id,
        "cost": cost,
        "model": model,
        "server": "flowsmuse",
        "provider": "flowsmuse",
        "resolution": resolution,
    }
