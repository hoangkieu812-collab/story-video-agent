"""Cross-agent Playwright CMS publisher for htc1.danhngon.pro (Antigravity & Codex)."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import html
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import urljoin

SCRIPT_DIR = Path(__file__).resolve().parent
LOCAL_CONFIG_PATH = SCRIPT_DIR.parent / "config.local.json"
sys.path.insert(0, str(SCRIPT_DIR))
import pipeline_manager as pm  # noqa: E402


def load_cms_credentials(cms_cfg: dict[str, Any]) -> tuple[str, str]:
    """Load CMS username/password from env, config.local.json, or config.json."""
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
    """Convert plain story lines into clean TinyMCE <p> paragraphs."""
    paragraphs = [ln.strip() for ln in text.splitlines() if ln.strip()]
    return "".join(f"<p>{html.escape(p)}</p>" for p in paragraphs)


def ensure_title_before_chapters(full_story: str, title: str) -> str:
    """Ensure line 1 is the story title before CHAPTER 1 so CMS creates the series cleanly."""
    stripped = full_story.strip()
    first_line = next((ln.strip() for ln in stripped.splitlines() if ln.strip()), "")
    if re.match(r"^CHAPTER\s+1\b", first_line, flags=re.IGNORECASE):
        return f"{title}\n\n{stripped}"
    return stripped


def normalize_chapter_headings(text: str) -> str:
    """Fallback conversion from CHAPTER X:Title to CHAPTER X - Title when needed."""
    return re.sub(r"(?m)^(CHAPTER\s+\d+)\s*:\s*", r"\1 - ", text)


def resolve_story_inputs(
    cfg: dict[str, Any],
    runs_dir: Path,
    story_id: str,
    image_name: str,
    skip_image: bool = False,
) -> tuple[str, str, Path | None]:
    """Resolve (title, full_story_text, featured_image_path) from Documents\\VIDEO AI or DATA."""
    manifest = pm.load_manifest(runs_dir)
    story_dir = pm.resolve_story_dir(cfg, runs_dir, story_id, manifest)
    export_dir = pm.resolve_export_dir(cfg, runs_dir, story_id, manifest)

    state_path = story_dir / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
    entry = next((s for s in manifest.get("stories", []) if s["story_id"] == story_id), {})

    title_path = story_dir / "title.txt"
    title = (
        title_path.read_text(encoding="utf-8").strip()
        if title_path.exists()
        else str(state.get("title") or entry.get("title") or "").strip()
    )

    story_candidates: list[Path] = []
    if export_dir is not None:
        if title:
            names = pm.resolve_export_text_filenames(story_id, title=title, cfg=cfg)
            story_candidates.append(export_dir / names["story"])
            story_candidates.append(export_dir / f"{pm.sanitize_filename(title)}.txt")
        story_candidates.append(export_dir / "full.txt")
    story_candidates.append(story_dir / "full_story.txt")

    story_path = next((p for p in story_candidates if p.exists()), None)
    if story_path is None:
        raise FileNotFoundError(f"Missing full story file in {export_dir or story_dir}")

    raw_story = story_path.read_text(encoding="utf-8").strip()
    if not title:
        first_line = next((ln.strip() for ln in raw_story.splitlines() if ln.strip()), "")
        if first_line and not re.match(r"^CHAPTER\s+\d+\b", first_line, flags=re.IGNORECASE):
            title = first_line
        else:
            raise FileNotFoundError(f"Missing title.txt or title metadata for {story_id}")

    full_story = ensure_title_before_chapters(raw_story, title)

    if skip_image:
        return title, full_story, None

    export_cfg = cfg.get("export", {})
    images_subdir = str(export_cfg.get("images_subdir", "imagine"))
    image_prefix = str(export_cfg.get("image_prefix", "Script "))
    img_candidates: list[Path] = [story_dir / "images" / image_name]
    if export_dir is not None:
        img_candidates.append(export_dir / images_subdir / image_name)
        if image_name == "frame_01.png":
            img_candidates.append(export_dir / images_subdir / f"{image_prefix}01.png")

    img_path = next((p for p in img_candidates if p.exists()), None)
    if img_path is None:
        raise FileNotFoundError(f"Missing featured image '{image_name}' in {story_dir} or {export_dir}")
    return title, full_story, img_path


def _login_if_needed(page: Any, cms_cfg: dict[str, Any]) -> None:
    page.goto(cms_cfg["login_url"], wait_until="networkidle", timeout=60000)
    if "/login" not in page.url:
        return
    cms_user, cms_pwd = load_cms_credentials(cms_cfg)
    page.locator("input[type='text'], input[name='username'], input[name='email']").first.fill(cms_user)
    page.locator("input[type='password']").first.fill(cms_pwd)
    page.locator("button[type='submit']").first.click()
    page.wait_for_load_state("networkidle", timeout=30000)


_CHAPTERS_READY_JS = """() => Array.from(document.querySelectorAll('h2, h3, h4, div, span')).some(el => {
    const m = (el.textContent || '').trim().match(/^chapters\\s*\\((\\d+)\\)/i);
    return m && Number(m[1]) > 0;
})"""

_TITLE_SELECTOR = re.compile(r"^\s*Title\b", re.IGNORECASE)


def _open_new_post(page: Any, cms_cfg: dict[str, Any]) -> None:
    new_post_url = urljoin(cms_cfg["login_url"], "/admin/posts/new")
    page.goto(new_post_url, wait_until="networkidle", timeout=60000)
    page.get_by_label(_TITLE_SELECTOR).or_(page.locator("input[name='title']")).first.wait_for(
        state="visible", timeout=20000
    )


def _select_chapter_mode(page: Any) -> None:
    chapter_tab = page.get_by_role("tab", name="Chapter").first
    if chapter_tab.count() > 0:
        chapter_tab.click()
    else:
        mode_select = page.locator("select").filter(has_text="Chapter").first
        if mode_select.count() > 0:
            mode_select.select_option(label="Chapter")
        else:
            page.get_by_text("Chapter", exact=True).first.click()
    page.get_by_role("button", name="Analyze chapters").first.wait_for(state="visible", timeout=15000)


def _upload_featured_image(page: Any, img_path: Path) -> None:
    page.locator("input[type='file']").first.set_input_files(str(img_path))
    page.wait_for_function(
        """() => {
            const preview = document.querySelector("img[src*='assets/'], img[src*='igallery'], img[src*='storage']");
            if (preview) return true;
            const inp = document.querySelector("input[placeholder*='image URL' i]");
            return Boolean(inp && inp.value && inp.value.trim().length > 0);
        }""",
        timeout=30000,
    )


def _set_tinymce_content(page: Any, story_html: str) -> None:
    page.wait_for_function("() => window.tinymce && window.tinymce.activeEditor", timeout=20000)
    page.evaluate(
        """(contentHtml) => {
            const ed = window.tinymce.activeEditor;
            ed.setContent(contentHtml);
            ed.fire('change');
            ed.save();
            const target = ed.getElement();
            if (target) {
                target.dispatchEvent(new Event('input', { bubbles: true }));
                target.dispatchEvent(new Event('change', { bubbles: true }));
            }
        }""",
        story_html,
    )


def _wait_for_chapters_analyzed(page: Any, timeout: int = 15000) -> None:
    page.wait_for_function(_CHAPTERS_READY_JS, timeout=timeout)


def _has_analyzed_chapters(page: Any) -> bool:
    return bool(page.evaluate(_CHAPTERS_READY_JS))


def _analyze_chapters(page: Any, full_story: str, keep_chapter_name: bool) -> None:
    if keep_chapter_name:
        keep_lbl = page.locator("label").filter(has_text="Keep chapter name").first
        btn_cb = keep_lbl.locator("button[role='checkbox']").first
        inp_cb = keep_lbl.locator("input[type='checkbox']").first
        if btn_cb.count() > 0:
            if btn_cb.get_attribute("aria-checked") != "true":
                btn_cb.click()
        elif inp_cb.count() > 0:
            if not inp_cb.is_checked():
                inp_cb.check()
        else:
            keep_lbl.click()

    _set_tinymce_content(page, story_text_to_html(full_story))
    page.get_by_role("button", name="Analyze chapters").first.click()
    try:
        _wait_for_chapters_analyzed(page, timeout=15000)
    except Exception:
        if _has_analyzed_chapters(page):
            return
        normalized = normalize_chapter_headings(full_story)
        if normalized == full_story:
            raise
        _set_tinymce_content(page, story_text_to_html(normalized))
        page.get_by_role("button", name="Analyze chapters").first.click()
        _wait_for_chapters_analyzed(page, timeout=30000)


def _get_story_slug_prefix(story_id: str, cms_cfg: dict[str, Any]) -> str:
    """Return '<N>-' slug prefix for Chapter 1 URL when prefix_slug_with_story_number is enabled."""
    if not cms_cfg.get("prefix_slug_with_story_number", True):
        return ""
    m = re.search(r"(\d+)$", str(story_id or "").strip())
    return f"{int(m.group(1))}-" if m else ""


def _extract_chapter1_heading(full_story: str) -> str | None:
    """Extract Chapter 1 subtitle (e.g. 'TWENTY WITNESSES') from CHAPTER 1:... line."""
    m = re.search(r"(?m)^CHAPTER\s+1\s*[:\-]\s*(.+)$", full_story, flags=re.IGNORECASE)
    return m.group(1).strip() if m else None


def _find_chapter1_row(page: Any, title: str | None = None, ch1_heading: str | None = None) -> Any:
    """Locate the Chapter 1 row on /admin/posts, narrowing by series title and search box if needed."""
    ch1_re = re.compile(r"\bChapter\s+1\b", re.IGNORECASE)
    if title:
        scoped = page.locator("tr").filter(has_text=ch1_re).filter(has_text=title).first
        if scoped.count() > 0:
            scoped.wait_for(state="visible", timeout=15000)
            return scoped
        search_box = page.locator("input[type='search'], input[placeholder*='Search' i]").first
        if search_box.count() > 0:
            for query in [q for q in (ch1_heading, "Chapter 1") if q]:
                search_box.fill(query)
                search_box.press("Enter")
                page.wait_for_timeout(1800)
                scoped = page.locator("tr").filter(has_text=ch1_re).filter(has_text=title).first
                if scoped.count() > 0:
                    scoped.wait_for(state="visible", timeout=15000)
                    return scoped
            search_box.fill("")
            search_box.press("Enter")
            page.wait_for_timeout(1500)

    ch1_row = page.locator("tr").filter(has_text=ch1_re).first
    ch1_row.wait_for(state="visible", timeout=30000)
    return ch1_row


def _prefix_chapter1_slug(
    page: Any,
    slug_prefix: str,
    title: str | None = None,
    ch1_heading: str | None = None,
) -> None:
    """Edit Chapter 1 post slug on CMS to prepend '<N>-' (e.g., 19-chapter-1-...)."""
    if not slug_prefix:
        return
    ch1_row = _find_chapter1_row(page, title=title, ch1_heading=ch1_heading)
    edit_btn = ch1_row.locator("button:has(svg.lucide-pencil), a:has(svg.lucide-pencil)").first
    edit_btn.wait_for(state="visible", timeout=15000)
    edit_btn.click()
    page.wait_for_url(re.compile(r"/admin/posts/\d+/edit"), timeout=30000)
    page.wait_for_load_state("networkidle", timeout=30000)

    slug_input = page.get_by_label(re.compile(r"^\s*Slug\s*$", re.IGNORECASE)).first
    slug_input.wait_for(state="visible", timeout=15000)
    current_slug = slug_input.input_value().strip()
    if current_slug and not current_slug.startswith(slug_prefix):
        slug_input.fill(f"{slug_prefix}{current_slug}")
        page.get_by_role("button", name="Save").first.click()
        page.wait_for_url(re.compile(r"/admin/posts(?:\?|$)"), timeout=60000)
        page.wait_for_load_state("networkidle", timeout=30000)
    else:
        posts_url = urljoin(page.url, "/admin/posts")
        page.goto(posts_url, wait_until="networkidle", timeout=60000)


def _extract_chapter1_link(page: Any, title: str | None = None, ch1_heading: str | None = None) -> str:
    ch1_row = _find_chapter1_row(page, title=title, ch1_heading=ch1_heading)

    copy_btn = ch1_row.locator("button.tw-text-cyan-600").first
    if copy_btn.count() > 0:
        try:
            copy_btn.click()
            page.wait_for_timeout(800)
            clip_url = page.evaluate("() => navigator.clipboard.readText()")
            if clip_url and str(clip_url).strip().startswith("http"):
                return str(clip_url).strip()
        except Exception:
            pass

    view_link = ch1_row.locator("a[title='View post']").first
    if view_link.count() > 0:
        href = view_link.get_attribute("href")
        if href:
            return urljoin(page.url, href)

    raise RuntimeError("Could not extract a valid Chapter 1 link from the Posts table.")


@contextmanager
def _cms_publish_lock(runs_dir: Path, timeout_sec: float = 1200.0) -> Iterator[None]:
    """Serialize Playwright CMS publishing across parallel batch slots to prevent browser storms and row collisions."""
    runs_dir.mkdir(parents=True, exist_ok=True)
    lock_path = runs_dir / ".cms_publish.lock"
    deadline = time.monotonic() + timeout_sec
    while True:
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            try:
                os.write(fd, f"{os.getpid()}".encode("utf-8"))
            finally:
                os.close(fd)
            break
        except FileExistsError:
            try:
                if time.time() - lock_path.stat().st_mtime > 240.0:
                    lock_path.unlink(missing_ok=True)
                    continue
            except OSError:
                pass
            if time.monotonic() > deadline:
                raise TimeoutError(f"Timed out waiting for CMS publish lock after {timeout_sec}s: {lock_path}")
            time.sleep(0.5)
    try:
        yield
    finally:
        lock_path.unlink(missing_ok=True)


def publish_story(
    story_id: str,
    image_name: str = "frame_01.png",
    browser_channel: str = "msedge",
    headless: bool | None = None,
    skip_image: bool = False,
    update_slug_only: bool = False,
) -> dict[str, Any]:
    """Publish a full multi-chapter story via tinyMCE + Analyze chapters, prefix Chapter 1 slug, and save link."""
    from playwright.sync_api import sync_playwright

    cfg = pm.load_config()
    cms_cfg = cfg["cms"]
    runs_dir = pm.get_runs_dir(cfg)
    effective_headless = bool(cms_cfg.get("headless", False)) if headless is None else bool(headless)
    title, full_story, img_path = resolve_story_inputs(
        cfg, runs_dir, story_id, image_name, skip_image=(skip_image or update_slug_only)
    )
    slug_prefix = _get_story_slug_prefix(story_id, cms_cfg)
    ch1_heading = _extract_chapter1_heading(full_story)

    with _cms_publish_lock(runs_dir):
        with sync_playwright() as p:
            browser = p.chromium.launch(channel=browser_channel, headless=effective_headless)
            context = browser.new_context(permissions=["clipboard-read", "clipboard-write"])
            page = context.new_page()

            _login_if_needed(page, cms_cfg)
            if update_slug_only:
                page.goto(urljoin(cms_cfg["login_url"], "/admin/posts"), wait_until="networkidle", timeout=60000)
            else:
                _open_new_post(page, cms_cfg)
                _select_chapter_mode(page)

                if img_path is not None:
                    _upload_featured_image(page, img_path)

                page.get_by_label(_TITLE_SELECTOR).or_(page.locator("input[name='title']")).first.fill(title)
                _analyze_chapters(page, full_story, keep_chapter_name=bool(cms_cfg.get("keep_chapter_name", True)))

                if img_path is not None:
                    apply_btn = page.get_by_role("button", name="Apply image to all").first
                    if apply_btn.count() > 0:
                        apply_btn.click()
                        page.wait_for_timeout(1000)

                page.get_by_role("button", name="Save").first.click()
                page.wait_for_url(re.compile(r"/admin/posts(?:\?|$)"), timeout=60000)
                page.wait_for_load_state("networkidle", timeout=30000)

            if slug_prefix:
                _prefix_chapter1_slug(page, slug_prefix, title=title, ch1_heading=ch1_heading)

            short_link = _extract_chapter1_link(page, title=title, ch1_heading=ch1_heading)
            browser.close()

    return pm.record_story_link(cfg, runs_dir, story_id, short_link)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Publish full story to htc1.danhngon.pro via Playwright")
    p.add_argument("--story-id", required=True)
    p.add_argument("--image", default="frame_01.png")
    p.add_argument("--browser", choices=["msedge", "chrome"], default="msedge")
    p.add_argument("--headless", action="store_true", default=None)
    p.add_argument("--headed", action="store_true", help="Force visible browser window")
    p.add_argument("--skip-image", action="store_true")
    p.add_argument("--update-slug-only", action="store_true", help="Only prefix existing Chapter 1 slug on CMS and refresh link")
    return p


def main() -> int:
    args = build_parser().parse_args()
    headless_arg = False if getattr(args, "headed", False) else args.headless
    res = publish_story(
        args.story_id,
        args.image,
        args.browser,
        headless_arg,
        skip_image=args.skip_image,
        update_slug_only=args.update_slug_only,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
