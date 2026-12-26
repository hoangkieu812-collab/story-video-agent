"""Cross-agent 9:16 Frame-0 image generator (TopAI SV3 GPT Image 2.6 Pro / OpenAI / ChatGPT Web)."""

from __future__ import annotations

import argparse
import base64
import io
import json
import os
import random
import re
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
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

DEFAULT_OUTFIT_POOL = [
    "short mini skirt and fitted top",
    "tailored mini shorts and silk spaghetti-strap camisole",
    "flared mini skirt and cropped fitted top",
    "tasteful micro mini dress",
    "chic preppy pleated mini skirt and fitted blouse",
    "glamorous spaghetti-strap satin mini dress",
    "stylish short cocktail dress",
    "sleek slit bodycon mini dress",
    "off-shoulder satin mini dress",
    "halter cutout mini dress",
]

DEFAULT_SCRIPT_IMAGE_TEMPLATE = (
    "Create ONE single vertical 9:16 photorealistic cinematic Frame-0 opening image "
    "(no collage, no split screen, no text or watermarks) matching the exact opening moment, "
    "camera framing, character placement, and setting of the script below.\n\n"
    "CHARACTERS:\n"
    "- Female lead: strikingly beautiful 20-year-old European woman, slim hourglass model figure, "
    "1.72m tall, wearing a glamorous short outfit suited to the story setting (such as {outfit_hint}; "
    "randomly varied among short mini skirt, mini shorts and spaghetti-strap camisole, flared mini skirt, "
    "micro mini dress, chic preppy mini outfit, spaghetti-strap mini dress, stylish short dress, or slit "
    "bodycon mini dress — must fit the exact room/space in the scene; tasteful PG-13 high-fashion glamour, no nudity).\n"
    "- Male lead(s): tall, broad-shouldered 30-year-old European man/men, 1.86m tall, wearing attire fitting "
    "the scene's space.\n"
    "- Natural interpersonal eyelines (characters look at each other or at the scene action, NEVER looking "
    "into the camera lens).\n\n"
    "COLOR & REALISM: Bright, vibrant, realistic colors; natural peach-pink skin; clear exposure; high-end "
    "American TV drama cinematography; ultra-realistic anatomy, skin, hair, clothing, and environment.\n\n"
    "OPENING FRAME 0 FOR SCRIPT {index}:\n"
    '"{script_text}"'
)


def save_png_9_16(raw_bytes: bytes, out_path: Path) -> tuple[int, int]:
    """Save image bytes as RGB PNG and gently center-crop to 9:16 if wider."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(io.BytesIO(raw_bytes)) as im:
        im = im.convert("RGB")
        w, h = im.size
        target_w = int(round(h * 9 / 16))
        if target_w > 0 and w > target_w:
            left = (w - target_w) // 2
            im = im.crop((left, 0, left + target_w, h))
            w, h = im.size
        im.save(out_path, format="PNG")
    return w, h


def extract_frame0_blueprint(script_text: str) -> str:
    """Extract only the FRAME 0 section (through FRAME 0 LOCK) when present, excluding 15s dialogue beats."""
    text = validators.repair_mojibake(script_text.strip())
    m_start = re.search(r"FRAME 0\s*[—–-]\s*REFERENCE IMAGE AND EYELINE LOCK:\s*", text, flags=re.IGNORECASE)
    if m_start:
        rest = text[m_start.end() :]
        m_end = re.search(r"\n\s*(?:15|20)-SECOND PERFORMANCE AND DIALOGUE\s*:", rest, flags=re.IGNORECASE)
        blueprint = rest[: m_end.start()] if m_end else rest
        blueprint = re.sub(r"\s*(?:→|->)\s*", " looking directly at ", blueprint)
        return blueprint.strip()
    # Legacy script fallback: strip SCRIPT XX and original photographs line
    lines = [
        ln for ln in text.splitlines()
        if not re.match(r"^(?:SCRIPT\s+\d+|The characters' appearances must be taken)", ln.strip(), re.IGNORECASE)
    ]
    return "\n".join(lines).strip()


def build_prompt_from_script(
    idx: str,
    script_text: str,
    cfg: dict[str, Any],
    outfit_hint: str,
) -> str:
    """Build a Frame-0 9:16 image prompt directly from script_XX.txt Frame-0 blueprint and config.json template."""
    img_cfg = cfg.get("topai_image", {})
    template = str(img_cfg.get("prompt_template") or DEFAULT_SCRIPT_IMAGE_TEMPLATE)
    frame0_text = extract_frame0_blueprint(script_text)
    return template.format(
        index=idx,
        outfit_hint=outfit_hint,
        script_text=frame0_text,
    )


def load_prompts(
    story_dir: Path,
    cfg: dict[str, Any] | None = None,
    *,
    from_scripts: bool = False,
    suffix: str = "",
) -> dict[str, str]:
    """Load prompts from image_prompts.json / image_prompt_XX.txt, or build from script_XX<suffix>.txt."""
    active_cfg = cfg or pm.load_config()
    scripts_dir = story_dir / "scripts"
    prompts: dict[str, str] = {}

    json_path = scripts_dir / "image_prompts.json"
    if not from_scripts and not suffix and json_path.exists():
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

    img_cfg = active_cfg.get("topai_image", {})
    outfit_pool = list(img_cfg.get("outfit_pool") or DEFAULT_OUTFIT_POOL)
    rng = random.Random(f"{story_dir.name}{suffix}")
    shuffled_outfits = list(outfit_pool)
    rng.shuffle(shuffled_outfits)

    built_from_scripts: dict[str, str] = {}
    for i in range(1, 11):
        k = f"{i:02d}"
        txt = scripts_dir / f"image_prompt_{k}{suffix}.txt"
        if not from_scripts and k not in prompts and txt.exists():
            prompts[k] = txt.read_text(encoding="utf-8").strip()
            continue
        if k not in prompts:
            script_file = scripts_dir / f"script_{k}{suffix}.txt"
            if script_file.exists():
                outfit_hint = shuffled_outfits[(i - 1) % len(shuffled_outfits)]
                built = build_prompt_from_script(
                    k,
                    script_file.read_text(encoding="utf-8"),
                    active_cfg,
                    outfit_hint,
                )
                prompts[k] = built
                built_from_scripts[k] = built

    if built_from_scripts:
        prompt_out = f"topai_image_prompts{suffix}.json"
        (scripts_dir / prompt_out).write_text(
            json.dumps(built_from_scripts, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    return prompts


def _build_topai_image_payload(model_id: str, server_id: str, prompt: str, aspect_ratio: str = "9:16") -> dict[str, Any]:
    if model_id.startswith("gpt-image-2.6-pro") or model_id.startswith("gpt-image-2.5-pro") or model_id == "gpt-image-2-pro":
        return {
            "model": model_id,
            "server": server_id or "sv3",
            "prompt": prompt,
            "aspect_ratio": aspect_ratio,
            "n": "1",
        }
    if model_id.startswith("gpt-image-"):
        return {
            "model": model_id,
            "server": server_id or "sv7",
            "prompt": prompt,
            "size": "1024x1536" if aspect_ratio == "9:16" else "1024x1024",
            "n": "1",
        }
    if model_id == "gemini-image":
        return {
            "model": model_id,
            "server": server_id or "sv7",
            "prompt": prompt,
            "size": aspect_ratio,
            "n": "1",
        }
    return {
        "model": model_id,
        "server": server_id or "sv4",
        "prompt": prompt,
        "aspect_ratio": aspect_ratio,
    }


def _soften_safety_prompt(prompt: str) -> str:
    """Soften outfit phrasing only if a safety filter rejects a frame prompt."""
    softened = re.sub(
        r"\bmicro mini dress\b|\bsexy preppy\b|\bsexy schoolgirl\b",
        "chic tasteful short cocktail dress",
        prompt,
        flags=re.IGNORECASE,
    )
    return softened


def generate_via_topai(
    api_key: str,
    prompt: str,
    out_path: Path,
    cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Generate a 9:16 PNG via TopAI image API using config.json model_chain (SV3 GPT Image 2.6 Pro first)."""
    active_cfg = cfg or pm.load_config()
    img_cfg = active_cfg.get("topai_image", {})
    aspect_ratio = str(img_cfg.get("aspect_ratio", "9:16"))
    chain = img_cfg.get("model_chain") or [
        {"model": "gpt-image-2.6-pro", "server": "sv3"},
        {"model": "gpt-image-2.6-pro/image-2", "server": "sv3"},
        {"model": "gpt-image-2.6-pro/image", "server": "sv3"},
        {"model": "gemini-image", "server": "sv7"},
    ]

    last_err: str | None = None
    for spec in chain:
        mid = str(spec["model"])
        srv = str(spec.get("server", "sv3"))
        current_prompt = prompt
        for safety_try in range(2):
            payload = _build_topai_image_payload(mid, srv, current_prompt, aspect_ratio=aspect_ratio)
            try:
                r = requests.post(
                    f"{BASE_URL}/v1/generations",
                    headers=topai_api.headers(
                        api_key,
                        {"Content-Type": "application/json", "Idempotency-Key": f"img-{uuid.uuid4()}"},
                    ),
                    json=payload,
                    timeout=30,
                )
                if r.status_code >= 400:
                    last_err = f"{mid} HTTP {r.status_code}: {r.text}"
                    if safety_try == 0 and any(k in r.text.lower() for k in ("safety", "policy", "moderation", "nsfw")):
                        current_prompt = _soften_safety_prompt(current_prompt)
                        continue
                    break
                gen = r.json()
                gen_id = gen.get("id")
                deadline = time.time() + 300
                while gen.get("status") in ("queued", "processing", "pending", None):
                    if time.time() > deadline:
                        raise TimeoutError(f"Image job {gen_id} timed out")
                    time.sleep(4)
                    pr = requests.get(f"{BASE_URL}/v1/generations/{gen_id}", headers=topai_api.headers(api_key), timeout=30)
                    if pr.status_code >= 500:
                        continue
                    pr.raise_for_status()
                    gen = pr.json()

                if gen.get("status") != "succeeded":
                    err_txt = str(gen.get("error") or "")
                    last_err = f"{mid} status={gen.get('status')}: {err_txt}"
                    if safety_try == 0 and any(k in err_txt.lower() for k in ("safety", "policy", "moderation", "nsfw")):
                        current_prompt = _soften_safety_prompt(current_prompt)
                        continue
                    break

                files = gen.get("output", {}).get("files", [])
                urls = [f.get("url") for f in files if f.get("url")]
                if not urls:
                    last_err = f"{mid} returned no file URLs"
                    break

                dl = requests.get(urls[0], timeout=60)
                dl.raise_for_status()
                w, h = save_png_9_16(dl.content, out_path)
                return {"model": mid, "server": srv, "cost": gen.get("cost"), "id": gen_id, "size": f"{w}x{h}"}
            except Exception as exc:
                last_err = f"{mid}: {exc}"
                break

    raise RuntimeError(f"All TopAI image models failed: {last_err}")


def load_openai_api_key() -> str:
    """Load OpenAI API key from OPENAI_API_KEY env var or config.local.json."""
    env_key = os.environ.get("OPENAI_API_KEY", "").strip()
    if env_key:
        return env_key
    local_cfg_path = SCRIPT_DIR.parent / "config.local.json"
    if local_cfg_path.exists():
        data = json.loads(local_cfg_path.read_text(encoding="utf-8"))
        val = str(data.get("openai_api_key", "")).strip()
        if val and not val.startswith("YOUR_"):
            return val
    cfg = pm.load_config()
    val = str(cfg.get("openai", {}).get("api_key", "")).strip()
    if val:
        return val
    raise RuntimeError("Missing OpenAI API key (set OPENAI_API_KEY or openai_api_key in config.local.json).")


def generate_via_openai(prompt: str, out_path: Path, api_key: str | None = None) -> dict[str, Any]:
    """Generate a 9:16-compatible portrait PNG via OpenAI Images API."""
    key = api_key or load_openai_api_key()
    openai_cfg = pm.load_config().get("openai", {})
    base_url = str(openai_cfg.get("base_url", "https://api.openai.com/v1")).rstrip("/")
    model = str(openai_cfg.get("image_model", "gpt-image-2.6-sunburst"))
    size = str(openai_cfg.get("image_size", "1024x1536"))
    quality = str(openai_cfg.get("image_quality", "high"))

    r = requests.post(
        f"{base_url}/images/generations",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        json={"model": model, "prompt": prompt, "size": size, "quality": quality, "n": 1},
        timeout=120,
    )
    if r.status_code >= 400:
        raise RuntimeError(f"OpenAI Images API HTTP {r.status_code}: {r.text}")
    item = r.json()["data"][0]
    if "b64_json" in item:
        raw = base64.b64decode(item["b64_json"])
    else:
        dl = requests.get(item["url"], timeout=60)
        dl.raise_for_status()
        raw = dl.content
    w, h = save_png_9_16(raw, out_path)
    return {"model": model, "quality": quality, "size": f"{w}x{h}"}


class ChatGPTWebSession:
    """Persistent browser session automating chatgpt.com image generation (legacy option)."""

    def __init__(self, cfg: dict[str, Any], browser_channel: str | None = None) -> None:
        web_cfg = cfg.get("chatgpt_web", {})
        workspace_root = SCRIPT_DIR.parent.parent.parent.parent
        raw_profile = Path(web_cfg.get("user_data_dir", ".playwright_chatgpt_profile"))
        self.profile_dir = raw_profile if raw_profile.is_absolute() else (workspace_root / raw_profile)
        self.url = str(web_cfg.get("url", "https://chatgpt.com/"))
        self.browser_channel = browser_channel or str(web_cfg.get("browser", "msedge"))
        self.timeout_seconds = int(web_cfg.get("timeout_seconds", 180))
        self.login_wait_seconds = int(web_cfg.get("login_wait_seconds", 300))
        self.new_chat_per_frame = bool(web_cfg.get("new_chat_per_frame", True))
        self.prompt_prefix = str(web_cfg.get("prompt_prefix", "")).strip()
        self._pw_ctx = None
        self._context = None
        self._page = None

    def __enter__(self) -> ChatGPTWebSession:
        from playwright.sync_api import sync_playwright

        self.profile_dir.mkdir(parents=True, exist_ok=True)
        self._pw_ctx = sync_playwright().start()
        self._context = self._pw_ctx.chromium.launch_persistent_context(
            user_data_dir=str(self.profile_dir),
            channel=self.browser_channel,
            headless=False,
            accept_downloads=True,
            viewport={"width": 1280, "height": 900},
        )
        self._page = self._context.pages[0] if self._context.pages else self._context.new_page()
        self._page.goto(self.url, wait_until="domcontentloaded", timeout=60000)
        self._wait_until_authenticated_and_ready()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if self._context is not None:
            self._context.close()
        if self._pw_ctx is not None:
            self._pw_ctx.stop()

    def _find_composer(self):
        page = self._page
        for sel in ("#prompt-textarea", "textarea[name='prompt-textarea']", "div[contenteditable='true']"):
            loc = page.locator(sel).first
            try:
                if loc.count() > 0 and loc.is_visible():
                    return loc
            except Exception:
                continue
        return None

    def _is_login_required(self) -> bool:
        page = self._page
        if "/auth" in page.url:
            return True
        for sel in ("[data-testid='login-button']", "button:has-text('Log in')", "a:has-text('Log in')"):
            try:
                loc = page.locator(sel).first
                if loc.count() > 0 and loc.is_visible():
                    return True
            except Exception:
                continue
        return False

    def _wait_until_authenticated_and_ready(self) -> None:
        deadline = time.time() + self.login_wait_seconds
        warned = False
        while time.time() < deadline:
            needs_login = self._is_login_required()
            composer = self._find_composer()
            if not needs_login and composer is not None:
                return
            if not warned:
                print(
                    "[chatgpt_web] Please sign in to ChatGPT (or complete verification) in the opened browser window...",
                    file=sys.stderr,
                    flush=True,
                )
                warned = True
            time.sleep(2)
        raise TimeoutError(f"ChatGPT login/composer was not ready within {self.login_wait_seconds}s.")

    def _snapshot_images(self) -> list[str]:
        return self._page.evaluate(
            """() => {
                const imgs = Array.from(document.querySelectorAll('article img, [data-message-author-role="assistant"] img'));
                return imgs
                    .filter(img => {
                        const src = img.getAttribute('src') || '';
                        if (!src || src.startsWith('data:image/svg')) return false;
                        return (img.naturalWidth || 0) >= 256 || src.includes('oaiusercontent') || src.includes('estuary/content');
                    })
                    .map(img => img.src);
            }"""
        )

    def _latest_assistant_text(self) -> str:
        return self._page.evaluate(
            """() => {
                const turns = document.querySelectorAll('[data-message-author-role="assistant"]');
                if (!turns.length) return '';
                return (turns[turns.length - 1].innerText || '').trim();
            }"""
        )

    def _is_generating(self) -> bool:
        try:
            stop_btn = self._page.locator("button[data-testid='stop-button'], button[aria-label*='Stop']").first
            return stop_btn.count() > 0 and stop_btn.is_visible()
        except Exception:
            return False

    def _download_image_bytes(self, img_src: str, prev_dl_count: int) -> bytes:
        page = self._page
        dl_buttons = page.locator("button[aria-label*='Download'], a[download]")
        try:
            count = dl_buttons.count()
            if count > prev_dl_count:
                with page.expect_download(timeout=15000) as dl_info:
                    dl_buttons.nth(count - 1).click()
                dl = dl_info.value
                dl_path = dl.path()
                if dl_path and Path(dl_path).exists():
                    return Path(dl_path).read_bytes()
        except Exception:
            pass

        b64 = page.evaluate(
            """async (url) => {
                const res = await fetch(url, { credentials: 'include' });
                if (!res.ok) throw new Error('HTTP ' + res.status);
                const buf = await res.arrayBuffer();
                const bytes = new Uint8Array(buf);
                let bin = '';
                const chunk = 0x8000;
                for (let i = 0; i < bytes.length; i += chunk) {
                    bin += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
                }
                return btoa(bin);
            }""",
            img_src,
        )
        return base64.b64decode(b64)

    def generate(self, prompt: str, out_path: Path, is_first: bool = False) -> dict[str, Any]:
        page = self._page
        if self.new_chat_per_frame and not is_first:
            page.goto(self.url, wait_until="domcontentloaded", timeout=60000)
            self._wait_until_authenticated_and_ready()

        full_prompt = f"{self.prompt_prefix}\n\n{prompt}" if self.prompt_prefix else prompt
        prev_srcs = set(self._snapshot_images())
        prev_dl_count = page.locator("button[aria-label*='Download'], a[download]").count()

        composer = self._find_composer()
        if composer is None:
            raise RuntimeError("ChatGPT composer element not found.")
        composer.click()
        try:
            composer.fill(full_prompt)
        except Exception:
            page.keyboard.insert_text(full_prompt)

        page.wait_for_timeout(400)
        send_btn = page.locator("button[data-testid='send-button'], button[aria-label*='Send']").first
        if send_btn.count() > 0 and send_btn.is_visible() and send_btn.is_enabled():
            send_btn.click()
        else:
            page.keyboard.press("Enter")

        deadline = time.time() + self.timeout_seconds
        seen_src: str | None = None
        stable_hits = 0
        idle_after_done_since: float | None = None

        while time.time() < deadline:
            time.sleep(2)
            current_srcs = self._snapshot_images()
            new_srcs = [s for s in current_srcs if s not in prev_srcs]
            generating = self._is_generating()

            if new_srcs:
                candidate = new_srcs[-1]
                if candidate == seen_src:
                    stable_hits += 1
                else:
                    seen_src = candidate
                    stable_hits = 1
                if not generating and stable_hits >= 2:
                    raw = self._download_image_bytes(candidate, prev_dl_count)
                    w, h = save_png_9_16(raw, out_path)
                    return {"model": "chatgpt_web", "size": f"{w}x{h}"}
            elif not generating:
                reply_txt = self._latest_assistant_text()
                if reply_txt:
                    if idle_after_done_since is None:
                        idle_after_done_since = time.time()
                    elif time.time() - idle_after_done_since > 8:
                        raise RuntimeError(f"ChatGPT replied without an image: {reply_txt[:220]}")
            else:
                idle_after_done_since = None

        raise TimeoutError(f"ChatGPT web image generation timed out after {self.timeout_seconds}s.")


def check_images_status(images_dir: Path, suffix: str = "") -> list[str]:
    """Return list of frame indices ('01'..'10') that fail validators."""
    cfg = pm.load_config()["validation"]
    target_ratio = cfg["image_aspect_target"]
    tol = cfg["image_aspect_tolerance"]
    max_hamming = cfg["image_duplicate_max_hamming"]

    bad: list[str] = []
    hashes: list[tuple[str, int]] = []
    for i in range(1, 11):
        k = f"{i:02d}"
        path = images_dir / f"frame_{k}{suffix}.png"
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
    manifest = pm.load_manifest(runs_dir)
    story_dir = pm.resolve_story_dir(cfg, runs_dir, args.story_id, manifest)
    images_dir = story_dir / "images"
    images_dir.mkdir(parents=True, exist_ok=True)
    entry = next((s for s in manifest.get("stories", []) if s["story_id"] == args.story_id), None)
    export_dir = Path(entry["export_dir"]) if entry and entry.get("export_dir") else None

    suffix = str(getattr(args, "suffix", "") or "")
    prompts = load_prompts(story_dir, cfg, from_scripts=bool(getattr(args, "from_scripts", False)), suffix=suffix)
    if not prompts:
        print(json.dumps({"error": f"No script_XX{suffix}.txt or image_prompts.json found in scripts/"}))
        return 1

    max_retries = int(cfg["validation"].get("max_image_retries", 3))
    targets = [f"{int(x):02d}" for x in args.indices] if args.indices else [f"{i:02d}" for i in range(1, 11)]
    generated: dict[str, Any] = {}

    if args.provider == "chatgpt_web":
        with ChatGPTWebSession(cfg, browser_channel=args.browser) as session:
            first_call = True
            for k in targets:
                out_path = images_dir / f"frame_{k}{suffix}.png"
                if out_path.exists() and not args.force:
                    continue
                prompt = prompts.get(k)
                if not prompt:
                    generated[k] = {"error": f"Missing prompt for {k}"}
                    continue
                generated[k] = session.generate(prompt, out_path, is_first=first_call)
                first_call = False

            for retry in range(1, max_retries + 1):
                bad = [k for k in check_images_status(images_dir, suffix=suffix) if k in targets]
                if not bad:
                    break
                for k in bad:
                    prompt = prompts.get(k, "")
                    if not prompt:
                        continue
                    varied_prompt = f"{prompt} Distinct camera angle variation #{retry}, unique foreground framing and lighting contrast."
                    out_path = images_dir / f"frame_{k}{suffix}.png"
                    generated[k] = session.generate(varied_prompt, out_path, is_first=first_call)
                    first_call = False
    else:
        provider = args.provider
        if provider == "auto":
            provider = str(cfg.get("topai_image", {}).get("default_provider", "topai")).lower()
        openai_key: str | None = None
        topai_key: str | None = None
        if provider in ("openai", "auto"):
            try:
                openai_key = load_openai_api_key()
            except Exception:
                if provider == "openai":
                    raise
        if provider in ("topai", "auto"):
            topai_key = topai_api.load_api_key()

        use_topai_fallback = (
            provider == "auto"
            and str(cfg.get("openai", {}).get("image_provider_fallback", "topai")).lower() == "topai"
        )
        openai_blocked = False
        max_workers = max(
            1,
            min(
                int(args.workers if getattr(args, "workers", None) is not None else cfg.get("topai_image", {}).get("parallel_workers", 3)),
                10,
            ),
        )

        def _gen_single(p_text: str, dest: Path) -> dict[str, Any]:
            nonlocal openai_blocked
            if provider == "topai" or (openai_blocked and use_topai_fallback):
                if topai_key is None:
                    raise RuntimeError("Missing TopAI API key for image generation.")
                return generate_via_topai(topai_key, p_text, dest, cfg=cfg)
            if openai_key is not None and not openai_blocked:
                try:
                    return generate_via_openai(p_text, dest, api_key=openai_key)
                except Exception as exc:
                    err_low = str(exc).lower()
                    if use_topai_fallback and topai_key is not None and (
                        "credit_balance_exhausted" in err_low
                        or "insufficient_quota" in err_low
                        or "http 429" in err_low
                    ):
                        openai_blocked = True
                        return generate_via_topai(topai_key, p_text, dest, cfg=cfg)
                    raise
            if use_topai_fallback and topai_key is not None:
                return generate_via_topai(topai_key, p_text, dest, cfg=cfg)
            raise RuntimeError("No usable image provider available.")

        todo = [
            k for k in targets
            if not (images_dir / f"frame_{k}{suffix}.png").exists() or args.force
        ]
        if todo:
            with ThreadPoolExecutor(max_workers=min(max_workers, len(todo))) as pool:
                futs = {}
                for k in todo:
                    p_txt = prompts.get(k)
                    if not p_txt:
                        generated[k] = {"error": f"Missing prompt for {k}"}
                        continue
                    futs[pool.submit(_gen_single, p_txt, images_dir / f"frame_{k}{suffix}.png")] = k
                for fut in as_completed(futs):
                    k = futs[fut]
                    try:
                        generated[k] = fut.result()
                    except Exception as exc:
                        generated[k] = {"error": str(exc)}

        for retry in range(1, max_retries + 1):
            bad = [k for k in check_images_status(images_dir, suffix=suffix) if k in targets]
            if not bad:
                break
            for k in bad:
                prompt = prompts.get(k, "")
                if not prompt:
                    continue
                varied_prompt = f"{prompt}\nDistinct camera angle variation #{retry}, unique foreground framing and lighting contrast."
                try:
                    generated[k] = _gen_single(varied_prompt, images_dir / f"frame_{k}{suffix}.png")
                except Exception as exc:
                    generated[k] = {"error": str(exc)}

    remaining_bad = [k for k in check_images_status(images_dir, suffix=suffix) if k in targets]
    if export_dir is not None and bool(cfg.get("export", {}).get("export_images_folder", True)):
        if suffix:
            import shutil
            imagine_dir = export_dir / str(cfg.get("export", {}).get("images_subdir", "imagine"))
            image_prefix = str(cfg.get("export", {}).get("image_prefix", "Script "))
            imagine_dir.mkdir(parents=True, exist_ok=True)
            for k in targets:
                src = images_dir / f"frame_{k}{suffix}.png"
                if src.exists():
                    shutil.copy2(src, imagine_dir / f"{image_prefix}{k}{suffix}.png")
        else:
            pm.sync_images_to_export(cfg, story_dir, export_dir)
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
    g.add_argument("--provider", choices=["topai", "auto", "openai", "chatgpt_web"], default="topai")
    g.add_argument("--browser", choices=["msedge", "chrome"], default=None)
    g.add_argument("--workers", type=int, default=None, help="Parallel TopAI image workers (default 3)")
    g.add_argument("--from-scripts", action="store_true", help="Always build prompts from scripts/script_XX.txt")
    g.add_argument("--suffix", default="", help="Optional filename suffix e.g. '-ver 2'")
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
