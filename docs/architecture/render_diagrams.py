"""Render 4 crisp 2x-Retina PNG architecture diagrams from PIPELINE_ARCHITECTURE_ATLAS.html via Playwright."""

from __future__ import annotations

from pathlib import Path
from playwright.sync_api import sync_playwright

ARCH_DIR = Path(__file__).resolve().parent
HTML_PATH = ARCH_DIR / "PIPELINE_ARCHITECTURE_ATLAS.html"

PANELS = [
    ("view-e2e", "01_end_to_end_pipeline.png"),
    ("view-brain", "02_skills_and_ledgers_map.png"),
    ("view-loop", "03_self_improving_loop.png"),
    ("view-novel", "04_novel_retention_audit_engine.png"),
]


def main() -> int:
    url = HTML_PATH.as_uri()
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(headless=True)
        except Exception:
            try:
                browser = p.chromium.launch(channel="msedge", headless=True)
            except Exception:
                browser = p.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width": 1600, "height": 1080}, device_scale_factor=2)
        page.goto(url, wait_until="networkidle")
        page.wait_for_timeout(300)

        for panel_id, filename in PANELS:
            out_path = ARCH_DIR / filename
            el = page.locator(f"#{panel_id}")
            el.scroll_into_view_if_needed()
            el.screenshot(path=str(out_path))
            print(f"Rendered {out_path} ({out_path.stat().st_size:,} bytes)")

        browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
