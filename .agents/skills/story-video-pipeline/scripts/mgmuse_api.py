"""MGMUSE.SITE OpenAI-compatible Muse Video 2 client with JPEG pre-compression and upload throttling."""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any, Iterator

import requests
from PIL import Image

SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPT_DIR.parent
LOCAL_CONFIG_PATH = SKILL_DIR / "config.local.json"

sys.path.insert(0, str(SCRIPT_DIR))
import pipeline_manager as pm  # noqa: E402

DEFAULT_BASE_URL = "https://mgmuse.site/v1"
_UPLOAD_SEM_LOCK = threading.Lock()
_UPLOAD_SEMAPHORES: dict[tuple[str, int], threading.Semaphore] = {}
_LIVE_SLOT_LOCK = threading.Lock()
_LIVE_SLOT_INPROC: set[tuple[str, int]] = set()


def is_content_policy_error(err_msg: str) -> bool:
    """Return True when MGMUSE rejects a prompt/image due to content/NSFW/safety moderation."""
    low = str(err_msg or "").lower()
    return any(
        tok in low
        for tok in (
            "moderation",
            "safety",
            "policy",
            "nsfw",
            "sensitive",
            "nhạy cảm",
            "kiểm duyệt",
            "vi phạm",
            "content filter",
            "prohibited",
            "inappropriate",
            "không tạo được video từ mô tả hoặc ảnh",
        )
    )


def is_infra_overload_error(err_msg: str) -> bool:
    """Return True when MGMUSE backend proxy/worker pool is overloaded (distinct from prompt policy)."""
    low = str(err_msg or "").lower()
    return any(
        tok in low
        for tok in (
            "proxy quốc tế",
            "(-130)",
            "muse live",
            "502/503",
            "quá tải",
            "http 502",
            "http 503",
            "http 504",
        )
    )


@contextlib.contextmanager
def try_acquire_live_slot(lock_dir: Path | None, max_slots: int) -> Iterator[int | None]:
    """Non-blocking cross-process + in-process live concurrency guard for MGMUSE (Hybrid Option B).

    Yields the acquired slot index (0..max_slots-1) if capacity is available, or None immediately
    when all max_slots are occupied so the caller can overflow in parallel to TopAI SV59.
    """
    cap = max(1, int(max_slots))
    dir_key = str(lock_dir.resolve()) if lock_dir is not None else "__inproc__"
    acquired_slot: int | None = None
    locked_fh = None

    if lock_dir is not None:
        lock_dir.mkdir(parents=True, exist_ok=True)

    with _LIVE_SLOT_LOCK:
        for slot in range(cap):
            if (dir_key, slot) in _LIVE_SLOT_INPROC:
                continue
            if lock_dir is not None and sys.platform == "win32":
                import msvcrt

                lf = lock_dir / f"slot_{slot:02d}.lock"
                fh = lf.open("a+b")
                try:
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                    _LIVE_SLOT_INPROC.add((dir_key, slot))
                    acquired_slot = slot
                    locked_fh = fh
                    break
                except OSError:
                    fh.close()
                    continue
            else:
                _LIVE_SLOT_INPROC.add((dir_key, slot))
                acquired_slot = slot
                break

    try:
        yield acquired_slot
    finally:
        if acquired_slot is not None:
            with _LIVE_SLOT_LOCK:
                _LIVE_SLOT_INPROC.discard((dir_key, acquired_slot))
                if locked_fh is not None:
                    try:
                        import msvcrt

                        locked_fh.seek(0)
                        msvcrt.locking(locked_fh.fileno(), msvcrt.LK_UNLCK, 1)
                    except OSError:
                        pass
                    try:
                        locked_fh.close()
                    except OSError:
                        pass


def load_mgmuse_api_keys() -> list[str]:
    """Load all configured MGMUSE API keys (env vars + config.local.json + config.json), deduplicated."""
    keys: list[str] = []

    def _add(val: Any) -> None:
        s = str(val or "").strip()
        if s and not s.startswith("YOUR_") and s not in keys:
            keys.append(s)

    env_multi = os.environ.get("MGMUSE_API_KEYS", "").strip()
    if env_multi:
        for item in env_multi.split(","):
            _add(item)
    _add(os.environ.get("MGMUSE_API_KEY", ""))

    if LOCAL_CONFIG_PATH.exists():
        data = json.loads(LOCAL_CONFIG_PATH.read_text(encoding="utf-8"))
        for item in data.get("mgmuse_api_keys", []) or []:
            _add(item)
        _add(data.get("mgmuse_api_key", ""))

    cfg = pm.load_config()
    mg_cfg = cfg.get("mgmuse", {})
    for item in mg_cfg.get("api_keys", []) or []:
        _add(item)
    _add(mg_cfg.get("api_key", ""))
    return keys


def is_mgmuse_enabled(cfg: dict[str, Any] | None = None) -> bool:
    """Return True when mgmuse.enabled is true and at least one MGMUSE API key is configured."""
    cfg_obj = cfg if cfg is not None else pm.load_config()
    mg = cfg_obj.get("mgmuse", {})
    if not bool(mg.get("enabled", False)):
        return False
    return bool(load_mgmuse_api_keys())


def is_balance_exhausted_error(err_msg: str) -> bool:
    """Return True strictly for wallet/balance/quota depletion (excludes 429 rate/concurrency limits)."""
    low = str(err_msg or "").lower()
    if any(tok in low for tok in ("http 429", "rate limit", "concurrent", "luồng", "quá nhiều yêu cầu")):
        return False
    return any(
        tok in low
        for tok in (
            "http 402",
            "insufficient",
            "không đủ",
            "hết token",
            "hết tiền",
            "balance",
            "quota",
            "credit",
        )
    )


def get_wallet_vnd(api_key: str, base_url: str = DEFAULT_BASE_URL) -> float | None:
    """Return remaining VND balance from /v1/me, or None if unreachable."""
    data = check_wallet_balance(api_key, base_url=base_url)
    if not isinstance(data, dict):
        return None
    for k in ("wallet_vnd", "balance_vnd", "actual_wallet_vnd", "wallet_balance_vnd"):
        val = data.get(k)
        if val is not None:
            try:
                return float(val)
            except (TypeError, ValueError):
                continue
    return None


def is_balance_or_rate_error(err_msg: str) -> bool:
    """Return True for key-level insufficient balance, token exhaustion, or rate-limit errors."""
    low = err_msg.lower()
    return any(
        tok in low
        for tok in (
            "http 402",
            "http 429",
            "insufficient",
            "không đủ",
            "hết token",
            "hết tiền",
            "balance",
            "quota",
            "rate limit",
            "luồng",
        )
    )


def _headers(api_key: str, extra: dict[str, str] | None = None) -> dict[str, str]:
    h = {"Authorization": f"Bearer {api_key}"}
    if extra:
        h.update(extra)
    return h


def check_wallet_balance(api_key: str, base_url: str = DEFAULT_BASE_URL) -> dict[str, Any] | None:
    """Query GET /v1/me to inspect remaining tokens and VND balance."""
    try:
        r = requests.get(f"{base_url.rstrip('/')}/me", headers=_headers(api_key), timeout=15)
        if r.status_code == 200:
            return r.json()
    except Exception:
        pass
    return None


def compress_to_jpeg_bytes(img_path: Path, quality: int = 90) -> tuple[bytes, str]:
    """Compress PNG/image to in-memory JPEG without resizing to avoid slow-tunnel upload timeouts."""
    with Image.open(img_path) as im:
        rgb = im.convert("RGB")
        buf = io.BytesIO()
        rgb.save(buf, format="JPEG", quality=max(75, min(95, int(quality))), optimize=True)
        return buf.getvalue(), f"{img_path.stem}.jpg"


def _get_upload_semaphore(concurrency: int, namespace: str = "mgmuse") -> threading.Semaphore:
    conc = max(1, int(concurrency))
    key = (namespace, conc)
    with _UPLOAD_SEM_LOCK:
        if key not in _UPLOAD_SEMAPHORES:
            _UPLOAD_SEMAPHORES[key] = threading.Semaphore(conc)
        return _UPLOAD_SEMAPHORES[key]


@contextlib.contextmanager
def _upload_slot_guard(
    lock_dir: Path | None,
    concurrency: int,
    slot_hint: int = 0,
    namespace: str = "mgmuse",
) -> Iterator[None]:
    """Limit concurrent uploads both in-process (Semaphore) and across batch worker processes (slot lock)."""
    conc = max(1, int(concurrency))
    sem = _get_upload_semaphore(conc, namespace=namespace)
    with sem:
        if lock_dir is None or sys.platform != "win32":
            yield
            return
        import msvcrt

        lock_dir.mkdir(parents=True, exist_ok=True)
        slot = abs(int(slot_hint)) % conc
        lock_file = lock_dir / f".{namespace}_upload_slot_{slot}.lock"
        fh = lock_file.open("a+b")
        locked = False
        try:
            while not locked:
                try:
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                    locked = True
                except OSError:
                    time.sleep(0.35)
            yield
        finally:
            if locked:
                try:
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
            fh.close()


def upload_image_jpeg(
    api_key: str,
    img_path: Path,
    *,
    base_url: str = DEFAULT_BASE_URL,
    quality: int = 90,
    attempts: int = 3,
    lock_dir: Path | None = None,
    upload_concurrency: int = 3,
    slot_hint: int = 0,
) -> str:
    """Compress Frame-0 image to JPEG and upload to POST /v1/files, returning server file_id."""
    jpg_bytes, jpg_name = compress_to_jpeg_bytes(img_path, quality=quality)
    clean_base = base_url.rstrip("/")
    last_exc: Exception | None = None

    for attempt in range(attempts):
        try:
            with _upload_slot_guard(lock_dir, upload_concurrency, slot_hint=slot_hint + attempt):
                r = requests.post(
                    f"{clean_base}/files",
                    headers=_headers(api_key),
                    files={"file": (jpg_name, jpg_bytes, "image/jpeg")},
                    data={"purpose": "user_data"},
                    timeout=60,
                )
            if r.status_code >= 500 or r.status_code == 429:
                raise RuntimeError(f"MGMUSE upload HTTP {r.status_code}: {r.text[:200]}")
            if r.status_code >= 400:
                raise RuntimeError(f"MGMUSE upload HTTP {r.status_code}: {r.text[:300]}")
            data = r.json()
            fid = data.get("id")
            if not fid:
                raise RuntimeError(f"MGMUSE upload returned no file id: {r.text[:250]}")
            return str(fid)
        except (requests.RequestException, ValueError, RuntimeError) as exc:
            last_exc = exc
            if is_balance_or_rate_error(str(exc)) and "429" not in str(exc):
                raise
            if attempt < attempts - 1:
                time.sleep(2 * (attempt + 1))

    raise RuntimeError(f"MGMUSE upload_image_jpeg failed after {attempts} attempts: {last_exc}")


def create_and_poll(
    api_key: str,
    *,
    base_url: str = DEFAULT_BASE_URL,
    model: str = "muse_video_2",
    prompt: str,
    file_id: str,
    out_path: Path,
    duration: int = 15,
    aspect_ratio: str = "9:16",
    resolution: str = "720p",
    poll_interval: int = 8,
    max_wait: int = 900,
    queued_max_wait: int = 300,
) -> dict[str, Any]:
    """Submit POST /v1/videos/generations, poll GET /v1/videos/{taskId}, and download MP4."""
    clean_base = base_url.rstrip("/")
    origin = clean_base[:-3] if clean_base.endswith("/v1") else clean_base
    payload = {
        "model": model,
        "prompt": prompt,
        "aspect_ratio": aspect_ratio,
        "duration": int(duration),
        "resolution": resolution,
        "reference_images": [file_id],
    }

    gen: dict[str, Any] | None = None
    last_post_exc: Exception | None = None
    for attempt in range(3):
        try:
            r = requests.post(
                f"{clean_base}/videos/generations",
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
        if attempt < 2:
            time.sleep(3 * (attempt + 1))

    if gen is None:
        raise RuntimeError(f"POST {clean_base}/videos/generations failed after retries: {last_post_exc}")

    task_id = gen.get("id") or gen.get("task_id")
    if not task_id:
        raise RuntimeError(f"Unexpected MGMUSE generation response: {gen}")

    deadline = time.time() + max_wait
    queued_since: float | None = time.time() if gen.get("status") in ("queued", "pending", None) else None
    while gen.get("status") in ("queued", "processing", "pending", None):
        now = time.time()
        if now > deadline:
            raise TimeoutError(f"MGMUSE task {task_id} timed out after {max_wait}s")
        st_now = gen.get("status")
        prog_now = int(gen.get("progress") or 0)
        if st_now in ("queued", "pending", None) or (st_now == "processing" and prog_now <= 14):
            if queued_since is None:
                queued_since = now
            elif queued_max_wait > 0 and (now - queued_since) > queued_max_wait:
                raise TimeoutError(
                    f"MGMUSE task {task_id} stalled at status={st_now} progress={prog_now}% for >{queued_max_wait}s"
                )
        else:
            queued_since = None

        time.sleep(poll_interval)
        try:
            pr = requests.get(f"{clean_base}/videos/{task_id}", headers=_headers(api_key), timeout=30)
            if pr.status_code >= 500 or pr.status_code == 429:
                continue
            pr.raise_for_status()
            gen = pr.json()
        except (requests.RequestException, ValueError):
            continue

    if gen.get("status") != "completed":
        err_obj = gen.get("error")
        err_detail = err_obj.get("message") if isinstance(err_obj, dict) else (err_obj or gen)
        raise RuntimeError(f"MGMUSE task {task_id} ended with status={gen.get('status')}: {err_detail}")

    video_url = (
        gen.get("video_url")
        or gen.get("media_url")
        or gen.get("url")
        or (gen.get("output") or {}).get("video_url")
        or ((gen.get("data") or [{}])[0] or {}).get("url")
    )
    if not video_url:
        raise RuntimeError(f"Completed MGMUSE task {task_id} returned no video_url: {gen}")
    if str(video_url).startswith("/"):
        video_url = f"{origin}{video_url}"

    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix(".mp4.tmp")
    for attempt in range(4):
        try:
            dl = requests.get(str(video_url), headers=_headers(api_key), stream=True, timeout=120)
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
        raise RuntimeError("Downloaded MGMUSE video file was empty (0 bytes)")
    tmp.replace(out_path)
    return {
        "id": task_id,
        "cost": None,
        "model": model,
        "server": "mgmuse",
        "provider": "mgmuse",
        "resolution": resolution,
    }
