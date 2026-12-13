"""Official TopAI REST API client with automatic fallback (<1500 VND, 20s) and 1h priority re-check."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPT_DIR.parent
CONFIG_PATH = SKILL_DIR / "config.json"
LOCAL_CONFIG_PATH = SKILL_DIR / "config.local.json"
BASE_URL = "https://topai.io.vn/api"

sys.path.insert(0, str(SCRIPT_DIR))
import pipeline_manager as pm  # noqa: E402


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


def sync_models(api_key: str) -> list[dict[str, Any]]:
    r = requests.get(f"{BASE_URL}/v1/models/sync", headers=headers(api_key), timeout=30)
    r.raise_for_status()
    return r.json().get("active", [])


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


def upload_image(api_key: str, image_path: Path) -> str:
    with image_path.open("rb") as f:
        r = requests.post(
            f"{BASE_URL}/account/ai/uploads",
            headers=headers(api_key),
            files={"file": (image_path.name, f, "image/png")},
            timeout=60,
        )
    r.raise_for_status()
    url = r.json().get("url")
    if not url:
        raise RuntimeError(f"Upload returned no URL: {r.text}")
    return str(url)


def build_priority_payload(prompt: str, image_url: str | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "model": "minimax-h3-3",
        "server": "sv20",
        "prompt": prompt,
        "mode": "free_create",
        "audio_mode": "native",
        "aspect_ratio": "9:16",
        "resolution": "720",
        "duration": "20",
        "audio": True,
    }
    if image_url:
        payload["image_urls"] = [image_url]
    return payload


def build_studio_fallback_payload(model_id: str, server_id: str, prompt: str, image_url: str | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "model": model_id,
        "server": server_id,
        "prompt": prompt,
        "duration": "20",
        "aspect_ratio": "9:16",
        "resolution": "720p",
        "enable_audio": "true",
    }
    if image_url:
        payload["image_url"] = image_url
    return payload


def find_eligible_fallbacks(api_key: str, active_models: list[dict[str, Any]], max_price: int) -> list[dict[str, Any]]:
    """Find healthy video models supporting 20s + 9:16 + reference image under max_price VND."""
    preferred_order = ("studio-video-ai", "video-doc-quyen-1080p-toi-da-30s")
    candidates: list[dict[str, Any]] = []

    for m in active_models:
        if m.get("type") != "video" or not m.get("enabled") or m.get("maintenance"):
            continue
        if m.get("server_status") not in ("healthy", "active", None):
            continue
        if m.get("id") == "minimax-h3-3":
            continue
        params = {p.get("name"): p for p in m.get("params", [])}
        dur_opts = {str(o.get("value")) for o in params.get("duration", {}).get("options", [])}
        ar_opts = {str(o.get("value")) for o in params.get("aspect_ratio", {}).get("options", [])}
        if "20" not in dur_opts or "9:16" not in ar_opts:
            continue
        if "image_url" not in params and "first_image_url" not in params and "image_urls" not in params:
            continue

        # Estimate exact 20s 9:16 720p cost
        test_payload = build_studio_fallback_payload(m["id"], m.get("server_id", "auto"), "test", "")
        test_payload.pop("image_url", None)
        cost = estimate_cost(api_key, test_payload)
        if cost is not None and cost < max_price:
            rank = preferred_order.index(m["id"]) if m["id"] in preferred_order else 99
            candidates.append({"model": m, "cost": cost, "rank": rank})

    candidates.sort(key=lambda c: (c["rank"], c["cost"]))
    return candidates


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


def create_and_poll(
    api_key: str,
    payload: dict[str, Any],
    out_path: Path,
    poll_interval: int = 8,
    max_wait: int = 1200,
) -> dict[str, Any]:
    idem_key = f"story-vid-{uuid.uuid4()}"
    r = requests.post(
        f"{BASE_URL}/v1/generations",
        headers=headers(api_key, {"Content-Type": "application/json", "Idempotency-Key": idem_key}),
        json=payload,
        timeout=30,
    )
    if r.status_code >= 400:
        raise RuntimeError(f"HTTP {r.status_code}: {r.text}")

    gen = r.json()
    gen_id = gen.get("id")
    if not gen_id:
        raise RuntimeError(f"Unexpected generation response: {gen}")

    deadline = time.time() + max_wait
    while gen.get("status") in ("queued", "processing", "pending", None):
        if time.time() > deadline:
            raise TimeoutError(f"Generation {gen_id} timed out after {max_wait}s")
        time.sleep(poll_interval)
        pr = requests.get(f"{BASE_URL}/v1/generations/{gen_id}", headers=headers(api_key), timeout=30)
        pr.raise_for_status()
        gen = pr.json()

    if gen.get("status") != "succeeded":
        raise RuntimeError(f"Generation {gen_id} ended with status={gen.get('status')}: {gen.get('error')}")

    files = gen.get("output", {}).get("files", [])
    video_urls = [f.get("url") for f in files if f.get("url")]
    if not video_urls:
        raise RuntimeError(f"Succeeded job {gen_id} returned no file URLs: {gen}")

    dl = requests.get(video_urls[0], stream=True, timeout=120)
    dl.raise_for_status()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix(".mp4.tmp")
    with tmp.open("wb") as f:
        for chunk in dl.iter_content(chunk_size=65536):
            if chunk:
                f.write(chunk)
    if tmp.stat().st_size == 0:
        tmp.unlink(missing_ok=True)
        raise RuntimeError("Downloaded video file was empty (0 bytes)")
    tmp.replace(out_path)
    return {"id": gen_id, "cost": gen.get("cost"), "model": payload["model"], "server": payload["server"]}


def cmd_check_models(args: argparse.Namespace) -> int:
    cfg = pm.load_config()
    api_key = load_api_key()
    active = sync_models(api_key)
    max_price = int(cfg["topai"].get("fallback_max_price_vnd", 1500))
    fallbacks = find_eligible_fallbacks(api_key, active, max_price)
    sv20 = next((m for m in active if m.get("id") == "minimax-h3-3"), None)
    print(
        json.dumps(
            {
                "priority_model": {
                    "id": "minimax-h3-3",
                    "server": "sv20",
                    "status": sv20.get("server_status") if sv20 else "not_found",
                    "cost_20s_720p": estimate_cost(api_key, build_priority_payload("test", "")),
                },
                "eligible_fallbacks": [
                    {"id": c["model"]["id"], "server": c["model"].get("server_id"), "name": c["model"].get("name"), "cost_20s_720p": c["cost"]}
                    for c in fallbacks
                ],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def cmd_run_story(args: argparse.Namespace) -> int:
    cfg = pm.load_config()
    runs_dir = pm.get_runs_dir(cfg)
    story_dir = runs_dir / args.story_id
    state_path = story_dir / "state.json"
    if not state_path.exists():
        print(json.dumps({"error": f"state.json not found for {args.story_id}"}))
        return 1

    api_key = load_api_key()
    max_price = int(cfg["topai"].get("fallback_max_price_vnd", 1500))
    recheck_sec = int(cfg["topai"].get("priority_recheck_interval_seconds", 3600))
    max_retries = int(cfg["topai"].get("max_retries_per_video", 3))

    indices = [f"{int(x):02d}" for x in args.indices] if args.indices else [f"{i:02d}" for i in range(1, 11)]
    active_models = sync_models(api_key)
    fallbacks = find_eligible_fallbacks(api_key, active_models, max_price)

    summary: dict[str, Any] = {"story_id": args.story_id, "results": {}}

    for idx in indices:
        state = json.loads(state_path.read_text(encoding="utf-8"))
        out_video = story_dir / "videos" / f"video_{idx}.mp4"
        if state.get("videos", {}).get(idx) == "done" and out_video.exists() and out_video.stat().st_size > 0 and not args.force:
            summary["results"][idx] = {"status": "already_done", "path": str(out_video)}
            continue

        img_path = story_dir / "images" / f"frame_{idx}.png"
        script_path = story_dir / "scripts" / f"script_{idx}.txt"
        if not img_path.exists() or not script_path.exists():
            summary["results"][idx] = {"status": "missing_input"}
            continue

        prompt = script_path.read_text(encoding="utf-8").strip()
        image_url = upload_image(api_key, img_path)

        # Hourly priority check: try priority SV20 if never checked or >= 1h elapsed
        try_priority = should_check_priority(state, recheck_sec)
        last_err: str | None = None
        succeeded_meta: dict[str, Any] | None = None

        for attempt in range(1, max_retries + 1):
            payload = None
            model_label = None

            if try_priority:
                payload = build_priority_payload(prompt, image_url)
                model_label = "H3 Minimax VIP · SV20 (minimax-h3-3)"
                state["last_priority_check_at"] = pm.now_iso()
                state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
                try:
                    succeeded_meta = create_and_poll(api_key, payload, out_video)
                    state["active_model"] = model_label
                    break
                except Exception as exc:
                    last_err = str(exc)
                    # Priority failed (e.g. 20s daily quota sold out); do not keep retrying priority this hour
                    try_priority = False

            if not fallbacks:
                raise RuntimeError(f"Priority model failed ({last_err}) and no eligible <{max_price} VND 20s fallback model found.")

            fb = fallbacks[0]["model"]
            payload = build_studio_fallback_payload(fb["id"], fb.get("server_id", "auto"), prompt, image_url)
            model_label = f"{fb.get('name')} ({fb['id']} · {fb.get('server_id')})"
            try:
                succeeded_meta = create_and_poll(api_key, payload, out_video)
                state["active_model"] = model_label
                break
            except Exception as exc:
                last_err = str(exc)
                time.sleep(5)

        state = json.loads(state_path.read_text(encoding="utf-8"))
        if succeeded_meta:
            state.setdefault("videos", {})[idx] = "done"
            state["active_model"] = model_label
            summary["results"][idx] = {"status": "done", "path": str(out_video), **succeeded_meta}
        else:
            state.setdefault("videos", {})[idx] = "failed"
            state.setdefault("errors", []).append({"at": pm.now_iso(), "video": idx, "message": last_err})
            summary["results"][idx] = {"status": "failed", "error": last_err}

        state["updated_at"] = pm.now_iso()
        state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

    # Update step if all 10 videos done
    final_state = json.loads(state_path.read_text(encoding="utf-8"))
    if all(final_state.get("videos", {}).get(f"{i:02d}") == "done" for i in range(1, 11)):
        final_state["step"] = "videos_done"
        final_state["updated_at"] = pm.now_iso()
        state_path.write_text(json.dumps(final_state, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="TopAI API video generator for story-video-pipeline")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_chk = sub.add_parser("check-models", help="List priority & eligible <1500 VND 20s fallback models")
    p_chk.set_defaults(func=cmd_check_models)

    p_run = sub.add_parser("run-story", help="Generate videos 01..10 via TopAI API")
    p_run.add_argument("--story-id", required=True)
    p_run.add_argument("--indices", nargs="*", help="Optional subset e.g. 05 10")
    p_run.add_argument("--force", action="store_true")
    p_run.set_defaults(func=cmd_run_story)
    return p


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
