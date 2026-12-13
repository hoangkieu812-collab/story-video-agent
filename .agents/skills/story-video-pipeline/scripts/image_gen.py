"""Cross-agent 9:16 Frame-0 image generator (TopAI API / OpenAI Images) with auto-dedupe."""

from __future__ import annotations

import argparse
import base64
import io
import json
import os
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import requests
from PIL import Image

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import pipeline_manager as pm  # noqa: E402
import topai_api  # noqa: E402
import validators  # noqa: E402

BASE_URL = "https://topai.io.vn/api"


def load_prompts(story_dir: Path) -> dict[str, str]:
    """Load prompts from scripts/image_prompts.json or scripts/image_prompt_XX.txt."""
    scripts_dir = story_dir / "scripts"
    prompts: dict[str, str] = {}
    json_path = scripts_dir / "image_prompts.json"
    if json_path.exists():
        data = json.loads(json_path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            for k, v in data.items():
                prompts[str(k).zfill(2)] = str(v)
        elif isinstance(data, list):
            for idx, item in enumerate(data, start=1):
                if isinstance(item, dict):
                    k = str(item.get("index", idx)).zfill(2)
                    prompts[k] = str(item["prompt"])
                else:
                    prompts[f"{idx:02d}"] = str(item)

    for i in range(1, 11):
        k = f"{i:02d}"
        if k not in prompts:
            txt = scripts_dir / f"image_prompt_{k}.txt"
            if txt.exists():
                prompts[k] = txt.read_text(encoding="utf-8").strip()
    return prompts


def generate_via_topai(api_key: str, prompt: str, out_path: Path) -> dict[str, Any]:
    """Generate a 9:16 PNG via TopAI image API with fallback across healthy image models."""
    models_to_try = [
        {
            "model": "gemini-image",
            "server": "sv7",
            "payload": {"model": "gemini-image", "server": "sv7", "prompt": prompt, "size": "9:16", "n": "1"},
        },
        {
            "model": "nano-banana2-lowcost",
            "server": "sv4",
            "payload": {
                "model": "nano-banana2-lowcost",
                "server": "sv4",
                "prompt": prompt,
                "aspect_ratio": "9:16",
                "resolution": "1k",
            },
        },
        {
            "model": "studio-image-ai",
            "server": "sv4",
            "payload": {"model": "studio-image-ai", "server": "sv4", "prompt": prompt, "aspect_ratio": "9:16"},
        },
    ]

    last_err: str | None = None
    for spec in models_to_try:
        try:
            r = requests.post(
                f"{BASE_URL}/v1/generations",
                headers=topai_api.headers(
                    api_key,
                    {"Content-Type": "application/json", "Idempotency-Key": f"img-{uuid.uuid4()}"},
                ),
                json=spec["payload"],
                timeout=30,
            )
            if r.status_code >= 400:
                last_err = f"{spec['model']} HTTP {r.status_code}: {r.text}"
                continue
            gen = r.json()
            gen_id = gen.get("id")
            deadline = time.time() + 300
            while gen.get("status") in ("queued", "processing", "pending", None):
                if time.time() > deadline:
                    raise TimeoutError(f"Image job {gen_id} timed out")
                time.sleep(4)
                pr = requests.get(f"{BASE_URL}/v1/generations/{gen_id}", headers=topai_api.headers(api_key), timeout=30)
                pr.raise_for_status()
                gen = pr.json()

            if gen.get("status") != "succeeded":
                last_err = f"{spec['model']} status={gen.get('status')}: {gen.get('error')}"
                continue

            files = gen.get("output", {}).get("files", [])
            urls = [f.get("url") for f in files if f.get("url")]
            if not urls:
                last_err = f"{spec['model']} returned no file URLs"
                continue

            dl = requests.get(urls[0], timeout=60)
            dl.raise_for_status()
            out_path.parent.mkdir(parents=True, exist_ok=True)
            with Image.open(io.BytesIO(dl.content)) as im:
                im.convert("RGB").save(out_path, format="PNG")
            return {"model": spec["model"], "server": spec["server"], "cost": gen.get("cost"), "id": gen_id}
        except Exception as exc:
            last_err = f"{spec['model']}: {exc}"
            continue

    raise RuntimeError(f"All TopAI image models failed: {last_err}")


def generate_via_openai(prompt: str, out_path: Path) -> dict[str, Any]:
    """Generate a 9:16-compatible portrait PNG via OpenAI Images API (gpt-image-1)."""
    api_key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("Missing OPENAI_API_KEY environment variable.")
    r = requests.post(
        "https://api.openai.com/v1/images/generations",
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        json={"model": "gpt-image-1", "prompt": prompt, "size": "1024x1536", "quality": "high"},
        timeout=120,
    )
    r.raise_for_status()
    item = r.json()["data"][0]
    if "b64_json" in item:
        raw = base64.b64decode(item["b64_json"])
    else:
        raw = requests.get(item["url"], timeout=60).content
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(io.BytesIO(raw)) as im:
        # Center-crop gently to exact 9:16 (864x1536) so validators pass 9:16 ratio check
        w, h = im.size
        target_w = int(round(h * 9 / 16))
        if target_w < w:
            left = (w - target_w) // 2
            im = im.crop((left, 0, left + target_w, h))
        im.convert("RGB").save(out_path, format="PNG")
    return {"model": "gpt-image-1", "size": "9:16"}


def check_images_status(images_dir: Path) -> list[str]:
    """Return list of frame indices ('01'..'10') that fail validators."""
    cfg = pm.load_config()["validation"]
    target_ratio = cfg["image_aspect_target"]
    tol = cfg["image_aspect_tolerance"]
    max_hamming = cfg["image_duplicate_max_hamming"]

    bad: list[str] = []
    hashes: list[tuple[str, int]] = []
    for i in range(1, 11):
        k = f"{i:02d}"
        path = images_dir / f"frame_{k}.png"
        if not path.exists() or path.stat().st_size == 0:
            bad.append(k)
            continue
        try:
            with Image.open(path) as im:
                w, h = im.size
                ratio = w / h if h else 0.0
                if h < 512 or w >= h or abs(ratio - target_ratio) > tol:
                    bad.append(k)
                    continue
                dhash = validators.compute_dhash(im)
                if any(validators.hamming_distance(dhash, ph) <= max_hamming for _, ph in hashes):
                    bad.append(k)
                    continue
                hashes.append((k, dhash))
        except Exception:
            bad.append(k)
    return bad


def cmd_generate(args: argparse.Namespace) -> int:
    cfg = pm.load_config()
    runs_dir = pm.get_runs_dir(cfg)
    story_dir = runs_dir / args.story_id
    images_dir = story_dir / "images"
    images_dir.mkdir(parents=True, exist_ok=True)

    prompts = load_prompts(story_dir)
    if not prompts:
        print(json.dumps({"error": "No image prompts found in scripts/image_prompts.json or image_prompt_XX.txt"}))
        return 1

    api_key = topai_api.load_api_key() if args.provider == "topai" else ""
    max_retries = int(cfg["validation"].get("max_image_retries", 3))
    targets = [f"{int(x):02d}" for x in args.indices] if args.indices else [f"{i:02d}" for i in range(1, 11)]

    generated: dict[str, Any] = {}
    for k in targets:
        out_path = images_dir / f"frame_{k}.png"
        if out_path.exists() and not args.force:
            continue
        prompt = prompts.get(k)
        if not prompt:
            generated[k] = {"error": f"Missing prompt for {k}"}
            continue
        if args.provider == "topai":
            generated[k] = generate_via_topai(api_key, prompt, out_path)
        else:
            generated[k] = generate_via_openai(prompt, out_path)

    # Auto-repair loop for corrupt / wrong-ratio / duplicate frames
    for retry in range(1, max_retries + 1):
        bad = [k for k in check_images_status(images_dir) if k in targets]
        if not bad:
            break
        for k in bad:
            prompt = prompts.get(k, "")
            if not prompt:
                continue
            varied_prompt = f"{prompt} Distinct camera angle variation #{retry}, unique foreground framing and lighting contrast."
            out_path = images_dir / f"frame_{k}.png"
            if args.provider == "topai":
                generated[k] = generate_via_topai(api_key, varied_prompt, out_path)
            else:
                generated[k] = generate_via_openai(varied_prompt, out_path)

    remaining_bad = check_images_status(images_dir)
    print(
        json.dumps(
            {
                "ok": len(remaining_bad) == 0,
                "story_id": args.story_id,
                "provider": args.provider,
                "generated": generated,
                "remaining_issues": remaining_bad,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if not remaining_bad else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Generate 10 Frame-0 9:16 images for story-video-pipeline")
    sub = p.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("generate")
    g.add_argument("--story-id", required=True)
    g.add_argument("--provider", choices=["topai", "openai"], default="topai")
    g.add_argument("--indices", nargs="*")
    g.add_argument("--force", action="store_true")
    g.set_defaults(func=cmd_generate)
    return p


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
