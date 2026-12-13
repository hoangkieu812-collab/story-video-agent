"""Cross-agent Playwright CMS publisher for htc1.danhngon.pro (Antigravity & Codex)."""

from __future__ import annotations

import argparse
import html
import json
import os
import sys
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
LOCAL_CONFIG_PATH = SCRIPT_DIR.parent / "config.local.json"
sys.path.insert(0, str(SCRIPT_DIR))
import pipeline_manager as pm  # noqa: E402


def load_cms_credentials(cms_cfg: dict[str, Any]) -> tuple[str, str]:
    user = os.environ.get("CMS_USERNAME", "").strip()
    pwd = os.environ.get("CMS_PASSWORD", "").strip()
    if user and pwd:
        return user, pwd
    if LOCAL_CONFIG_PATH.exists():
        local = json.loads(LOCAL_CONFIG_PATH.read_text(encoding="utf-8"))
        user = user or str(local.get("cms_username", "")).strip()
        pwd = pwd or str(local.get("cms_password", "")).strip()
    user = user or str(cms_cfg.get("username", "")).strip()
    pwd = pwd or str(cms_cfg.get("password", "")).strip()
    if not user or not pwd:
        raise RuntimeError("Missing CMS credentials (set CMS_USERNAME/CMS_PASSWORD or config.local.json).")
    return user, pwd


def story_text_to_html(text: str) -> str:
    """Convert plain full_story.txt lines into clean TinyMCE <p> paragraphs."""
    paragraphs = [ln.strip() for ln in text.splitlines() if ln.strip()]
    return "".join(f"<p>{html.escape(p)}</p>" for p in paragraphs)


def publish_story(
    story_id: str,
    image_name: str = "frame_01.png",
    browser_channel: str = "msedge",
    headless: bool = False,
) -> dict[str, Any]:
    from playwright.sync_api import sync_playwright

    cfg = pm.load_config()
    cms_cfg = cfg["cms"]
    runs_dir = pm.get_runs_dir(cfg)
    story_dir = runs_dir / story_id

    title_path = story_dir / "title.txt"
    story_path = story_dir / "full_story.txt"
    img_path = story_dir / "images" / image_name

    if not title_path.exists() or not story_path.exists():
        raise FileNotFoundError(f"Missing title.txt or full_story.txt in {story_dir}")
    if not img_path.exists():
        raise FileNotFoundError(f"Missing featured image: {img_path}")

    title = title_path.read_text(encoding="utf-8").strip()
    full_story = story_path.read_text(encoding="utf-8").strip()
    story_html = story_text_to_html(full_story)

    with sync_playwright() as p:
        browser = p.chromium.launch(channel=browser_channel, headless=headless)
        context = browser.new_context(permissions=["clipboard-read", "clipboard-write"])
        page = context.new_page()

        page.goto(cms_cfg["login_url"], wait_until="networkidle", timeout=60000)
        if "/login" in page.url:
            cms_user, cms_pwd = load_cms_credentials(cms_cfg)
            page.locator("input[type='text'], input[name='username'], input[name='email']").first.fill(cms_user)
            page.locator("input[type='password']").first.fill(cms_pwd)
            page.locator("button[type='submit']").first.click()
            page.wait_for_load_state("networkidle", timeout=30000)

        page.get_by_role("link", name="Posts").first.click()
        page.wait_for_load_state("networkidle", timeout=30000)
        page.get_by_role("link", name="New post").or_(page.get_by_role("button", name="New post")).first.click()
        page.wait_for_load_state("networkidle", timeout=30000)

        # Upload featured image
        file_input = page.locator("input[type='file']").first
        file_input.set_input_files(str(img_path))
        page.wait_for_timeout(3000)

        # Title & Content mode
        page.get_by_label("Title").or_(page.locator("input[name='title']")).first.fill(title)
        mode_select = page.locator("select").filter(has_text="Chapter").first
        if mode_select.count() > 0:
            mode_select.select_option(label="Chapter")
        else:
            page.get_by_text("Chapter", exact=True).first.click()

        # Insert full story into TinyMCE directly in one call
        page.wait_for_function("() => window.tinymce && window.tinymce.activeEditor", timeout=20000)
        page.evaluate(
            """(contentHtml) => {
                const ed = window.tinymce.activeEditor;
                ed.setContent(contentHtml);
                ed.fire('change');
                ed.save();
            }""",
            story_html,
        )

        # Keep chapter name -> Analyze chapters -> Apply image to all -> Save
        keep_cb = page.get_by_text("Keep chapter name").locator("..").locator("input[type='checkbox']").first
        if not keep_cb.is_checked():
            keep_cb.check()

        page.get_by_role("button", name="Analyze chapters").first.click()
        page.wait_for_function(
            """() => {
                const h = Array.from(document.querySelectorAll('h3')).find(el => el.textContent.includes('Chapters ('));
                return h && !h.textContent.includes('Chapters (0)');
            }""",
            timeout=30000,
        )

        page.get_by_role("button", name="Apply image to all").first.click()
        page.wait_for_timeout(1000)
        page.get_by_role("button", name="Save").first.click()
        page.wait_for_load_state("networkidle", timeout=60000)

        # Copy Chapter 1 short link from Posts table
        ch1_row = page.locator("tr").filter(has_text="Chapter 1:").first
        ch1_row.wait_for(state="visible", timeout=30000)
        copy_btn = ch1_row.locator("button, a").nth(1)
        copy_btn.click()
        page.wait_for_timeout(1000)
        short_link = page.evaluate("() => navigator.clipboard.readText()")
        browser.close()

    if not short_link or not str(short_link).startswith("http"):
        raise RuntimeError(f"Clipboard did not contain a valid Chapter 1 link: {short_link!r}")

    header = cms_cfg.get("link_file_header", "FULL STORY HERE 👇👇👇")
    link_file = story_dir / "story_link.txt"
    link_file.write_text(f"{header}\n{short_link.strip()}\n", encoding="utf-8")

    # Update state & manifest
    manifest = pm.load_manifest(runs_dir)
    for s in manifest["stories"]:
        if s["story_id"] == story_id:
            s["story_url"] = short_link.strip()
            s["status"] = "published"
            s["step"] = "published"
            break
    pm.save_manifest(runs_dir, manifest)

    state_path = story_dir / "state.json"
    if state_path.exists():
        state = json.loads(state_path.read_text(encoding="utf-8"))
        state["story_url"] = short_link.strip()
        state["status"] = "published"
        state["step"] = "published"
        state["updated_at"] = pm.now_iso()
        state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

    return {"ok": True, "story_id": story_id, "short_link": short_link.strip(), "link_file": str(link_file)}


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Publish full story to htc1.danhngon.pro via Playwright")
    p.add_argument("--story-id", required=True)
    p.add_argument("--image", default="frame_01.png")
    p.add_argument("--browser", choices=["msedge", "chrome"], default="msedge")
    p.add_argument("--headless", action="store_true")
    return p


def main() -> int:
    args = build_parser().parse_args()
    res = publish_story(args.story_id, args.image, args.browser, args.headless)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
