"""Pipeline state, manifest, CSV/Google Sheets importer, and story assembler."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

SKILL_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = SKILL_DIR / "config.json"

NOISE_SUBSTRINGS = (
    "bạn là trợ lý sáng tạo",
    "[truyện gốc]",
    "rewrite the english content below",
    "đã viết xong 10 kịch bản",
    "novel blueprint",
)


def now_iso() -> str:
    """Return current UTC ISO timestamp."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def load_config() -> dict[str, Any]:
    """Load pipeline configuration from config.json."""
    with CONFIG_PATH.open("r", encoding="utf-8") as f:
        return json.load(f)


def get_runs_dir(cfg: dict[str, Any]) -> Path:
    """Resolve runs directory relative to workspace root."""
    workspace_root = SKILL_DIR.parent.parent.parent
    runs_dir = Path(cfg.get("runs_dir", "runs/story_pipeline"))
    if not runs_dir.is_absolute():
        runs_dir = workspace_root / runs_dir
    runs_dir.mkdir(parents=True, exist_ok=True)
    return runs_dir


def load_manifest(runs_dir: Path) -> dict[str, Any]:
    """Load or initialize manifest.json."""
    manifest_path = runs_dir / "manifest.json"
    if manifest_path.exists():
        with manifest_path.open("r", encoding="utf-8") as f:
            return json.load(f)
    return {
        "created_at": now_iso(),
        "updated_at": now_iso(),
        "source": None,
        "stories": [],
    }


def save_manifest(runs_dir: Path, manifest: dict[str, Any]) -> None:
    """Atomically save manifest.json."""
    manifest["updated_at"] = now_iso()
    manifest_path = runs_dir / "manifest.json"
    tmp_path = runs_dir / "manifest.json.tmp"
    with tmp_path.open("w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    tmp_path.replace(manifest_path)


def is_valid_story_text(text: str) -> bool:
    """Filter out headers, short fragments, and embedded prompt templates."""
    cleaned = text.strip()
    if len(cleaned) < 150:
        return False
    lowered = cleaned.lower()
    if lowered in {"nội dung", "noi dung", "content", "story"}:
        return False
    return not any(marker in lowered for marker in NOISE_SUBSTRINGS)


def content_hash(text: str) -> str:
    """Compute stable hash over whitespace-normalized story text."""
    normalized = re.sub(r"\s+", " ", text.strip())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]


def init_story_dir(runs_dir: Path, entry: dict[str, Any]) -> Path:
    """Ensure per-story directory structure and state.json exist."""
    story_dir = runs_dir / entry["story_id"]
    for sub in ("scripts", "images", "videos", "chapters"):
        (story_dir / sub).mkdir(parents=True, exist_ok=True)

    opening_path = story_dir / "opening.txt"
    if not opening_path.exists():
        opening_path.write_text(entry["opening"], encoding="utf-8")

    state_path = story_dir / "state.json"
    if not state_path.exists():
        state = {
            "story_id": entry["story_id"],
            "row_index": entry.get("row_index"),
            "content_hash": entry["content_hash"],
            "status": entry.get("status", "pending"),
            "step": "initialized",
            "title": None,
            "story_url": None,
            "active_model": None,
            "last_priority_check_at": None,
            "videos": {f"{i:02d}": "pending" for i in range(1, 11)},
            "errors": [],
            "updated_at": now_iso(),
        }
        state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    return story_dir


def merge_entries(
    manifest: dict[str, Any],
    raw_rows: list[tuple[int, str]],
    dedupe: bool = True,
) -> tuple[int, int, int]:
    """Merge imported (row_index, text) tuples into manifest without clobbering progress."""
    existing_hashes = {s["content_hash"] for s in manifest["stories"]}
    next_num = len(manifest["stories"]) + 1
    added = 0
    skipped_noise = 0
    skipped_dupes = 0

    for row_idx, text in raw_rows:
        if not is_valid_story_text(text):
            skipped_noise += 1
            continue
        h = content_hash(text)
        if dedupe and h in existing_hashes:
            skipped_dupes += 1
            continue
        existing_hashes.add(h)
        story_id = f"story_{next_num:03d}"
        next_num += 1
        manifest["stories"].append(
            {
                "story_id": story_id,
                "row_index": row_idx,
                "content_hash": h,
                "status": "pending",
                "step": "initialized",
                "title": None,
                "story_url": None,
                "opening": text.strip(),
            }
        )
        added += 1

    return added, skipped_noise, skipped_dupes


def cmd_import_csv(args: argparse.Namespace) -> int:
    cfg = load_config()
    runs_dir = get_runs_dir(cfg)
    csv_path = Path(args.csv)
    if not csv_path.exists():
        print(json.dumps({"error": f"CSV not found: {csv_path}"}))
        return 1

    raw_text = None
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            raw_text = csv_path.read_text(encoding=enc)
            break
        except UnicodeDecodeError:
            continue
    if raw_text is None:
        print(json.dumps({"error": "Failed to decode CSV file"}))
        return 1

    rows: list[tuple[int, str]] = []
    reader = csv.reader(io.StringIO(raw_text, newline=""))
    content_col = 0
    for idx, row in enumerate(reader, start=1):
        if not row:
            continue
        if idx == 1:
            for c_i, col_name in enumerate(row):
                if col_name.strip().lower() in {"nội dung", "noi dung", "content"}:
                    content_col = c_i
                    break
            if row[content_col].strip().lower() in {"nội dung", "noi dung", "content"}:
                continue
        if content_col < len(row):
            rows.append((idx, row[content_col]))

    manifest = load_manifest(runs_dir)
    manifest["source"] = {"type": "csv", "path": str(csv_path.resolve())}
    added, skipped_noise, skipped_dupes = merge_entries(manifest, rows, dedupe=not args.keep_duplicates)
    save_manifest(runs_dir, manifest)

    print(
        json.dumps(
            {
                "ok": True,
                "added": added,
                "skipped_noise": skipped_noise,
                "skipped_duplicates": skipped_dupes,
                "total_stories": len(manifest["stories"]),
                "manifest": str(runs_dir / "manifest.json"),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def extract_rows_from_gsheet_json(payload: Any, sheet_name: str | None) -> list[list[Any]]:
    """Extract 2D cell matrix from gsheets CLI JSON output."""
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        if "values" in payload and isinstance(payload["values"], list):
            return payload["values"]
        if "sheets" in payload and isinstance(payload["sheets"], dict):
            sheets = payload["sheets"]
            if sheet_name and sheet_name in sheets:
                return sheets[sheet_name]
            first_key = next(iter(sheets), None)
            if first_key:
                return sheets[first_key]
        if sheet_name and sheet_name in payload and isinstance(payload[sheet_name], list):
            return payload[sheet_name]
        for v in payload.values():
            if isinstance(v, list) and v and isinstance(v[0], list):
                return v
    return []


def parse_gsheet_payload(raw_text: str, sheet_name: str | None) -> list[list[Any]]:
    """Parse JSON or '--- SheetName ---\\n[...]' output from gsheets CLI."""
    stripped = raw_text.lstrip("\ufeff \t\r\n")
    if stripped.startswith("---"):
        sections: dict[str, list[list[Any]]] = {}
        pattern = re.compile(r"^---\s*(.+?)\s*---\s*$", re.MULTILINE)
        matches = list(pattern.finditer(stripped))
        for idx, m in enumerate(matches):
            name = m.group(1).strip()
            start = m.end()
            end = matches[idx + 1].start() if idx + 1 < len(matches) else len(stripped)
            chunk = stripped[start:end].strip()
            if chunk:
                sections[name] = json.loads(chunk)
        if sheet_name and sheet_name in sections:
            return sections[sheet_name]
        first = next(iter(sections.values()), [])
        return first
    payload = json.loads(stripped)
    return extract_rows_from_gsheet_json(payload, sheet_name)


def cmd_import_json(args: argparse.Namespace) -> int:
    cfg = load_config()
    runs_dir = get_runs_dir(cfg)
    json_path = Path(args.json)
    if not json_path.exists():
        print(json.dumps({"error": f"JSON not found: {json_path}"}))
        return 1

    raw_text = json_path.read_text(encoding="utf-8-sig")
    matrix = parse_gsheet_payload(raw_text, args.sheet_name)
    content_col = 0
    rows: list[tuple[int, str]] = []
    for idx, row in enumerate(matrix, start=1):
        if not row:
            continue
        if idx == 1:
            for c_i, cell in enumerate(row):
                if str(cell).strip().lower() in {"nội dung", "noi dung", "content"}:
                    content_col = c_i
                    break
            if content_col < len(row) and str(row[content_col]).strip().lower() in {"nội dung", "noi dung", "content"}:
                continue
        if content_col < len(row):
            rows.append((idx, str(row[content_col])))

    manifest = load_manifest(runs_dir)
    manifest["source"] = {
        "type": "gsheet",
        "spreadsheet_id": args.spreadsheet_id,
        "sheet_name": args.sheet_name,
    }
    added, skipped_noise, skipped_dupes = merge_entries(manifest, rows, dedupe=not args.keep_duplicates)
    save_manifest(runs_dir, manifest)

    print(
        json.dumps(
            {
                "ok": True,
                "added": added,
                "skipped_noise": skipped_noise,
                "skipped_duplicates": skipped_dupes,
                "total_stories": len(manifest["stories"]),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def cmd_import_gsheet_url(args: argparse.Namespace) -> int:
    """Import Google Sheet URL via gsheets CLI (Antigravity) or CSV export (Codex/CLI)."""
    cfg = load_config()
    runs_dir = get_runs_dir(cfg)
    m = re.search(r"/spreadsheets/d/([a-zA-Z0-9_-]+)", args.url)
    if not m:
        print(json.dumps({"error": f"Invalid Google Sheets URL: {args.url}"}))
        return 1
    spreadsheet_id = m.group(1)
    gid_match = re.search(r"[?#&]gid=(\d+)", args.url)
    gid = gid_match.group(1) if gid_match else "0"

    rows: list[tuple[int, str]] = []
    source_method = None

    if shutil.which("gsheets") and not args.prefer_csv_export:
        proc = subprocess.run(
            ["gsheets", "readonly", "read-all", spreadsheet_id, "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        if proc.returncode == 0 and proc.stdout.strip():
            matrix = parse_gsheet_payload(proc.stdout, args.sheet_name)
            content_col = 0
            for idx, row in enumerate(matrix, start=1):
                if not row:
                    continue
                if idx == 1:
                    for c_i, cell in enumerate(row):
                        if str(cell).strip().lower() in {"nội dung", "noi dung", "content"}:
                            content_col = c_i
                            break
                    if content_col < len(row) and str(row[content_col]).strip().lower() in {"nội dung", "noi dung", "content"}:
                        continue
                if content_col < len(row):
                    rows.append((idx, str(row[content_col])))
            source_method = "gsheets_cli"

    if not rows:
        export_url = f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/export?format=csv&gid={gid}"
        resp = requests.get(export_url, timeout=30)
        if resp.status_code != 200 or "accounts.google.com" in resp.url:
            print(
                json.dumps(
                    {
                        "error": "Could not fetch Google Sheet via public CSV export (sheet may be private and gsheets CLI is unavailable).",
                        "status_code": resp.status_code,
                        "hint": "Share sheet as 'Anyone with the link can view' for Codex/CLI, or export CSV locally and run import-csv.",
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 1
        resp.encoding = "utf-8"
        reader = csv.reader(io.StringIO(resp.text, newline=""))
        content_col = 0
        for idx, row in enumerate(reader, start=1):
            if not row:
                continue
            if idx == 1:
                for c_i, col_name in enumerate(row):
                    if col_name.strip().lower() in {"nội dung", "noi dung", "content"}:
                        content_col = c_i
                        break
                if content_col < len(row) and row[content_col].strip().lower() in {"nội dung", "noi dung", "content"}:
                    continue
            if content_col < len(row):
                rows.append((idx, row[content_col]))
        source_method = "csv_export"

    manifest = load_manifest(runs_dir)
    manifest["source"] = {
        "type": "gsheet",
        "spreadsheet_id": spreadsheet_id,
        "gid": gid,
        "method": source_method,
    }
    added, skipped_noise, skipped_dupes = merge_entries(manifest, rows, dedupe=not args.keep_duplicates)
    save_manifest(runs_dir, manifest)

    print(
        json.dumps(
            {
                "ok": True,
                "method": source_method,
                "added": added,
                "skipped_noise": skipped_noise,
                "skipped_duplicates": skipped_dupes,
                "total_stories": len(manifest["stories"]),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def cmd_next(args: argparse.Namespace) -> int:
    cfg = load_config()
    runs_dir = get_runs_dir(cfg)
    manifest = load_manifest(runs_dir)

    target = None
    for status_priority in ("in_progress", "pending"):
        for s in manifest["stories"]:
            if s.get("status") == status_priority:
                target = s
                break
        if target:
            break

    if not target:
        print(json.dumps({"done": True, "message": "No pending or in_progress stories left."}))
        return 0

    if target["status"] == "pending":
        target["status"] = "in_progress"
        save_manifest(runs_dir, manifest)

    story_dir = init_story_dir(runs_dir, target)
    state_path = story_dir / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state["status"] = "in_progress"
    state["updated_at"] = now_iso()
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

    print(
        json.dumps(
            {
                "done": False,
                "story_id": target["story_id"],
                "row_index": target.get("row_index"),
                "dir": str(story_dir),
                "opening_file": str(story_dir / "opening.txt"),
                "state": state,
                "opening_preview": target["opening"][:260],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def cmd_update_state(args: argparse.Namespace) -> int:
    cfg = load_config()
    runs_dir = get_runs_dir(cfg)
    manifest = load_manifest(runs_dir)

    entry = next((s for s in manifest["stories"] if s["story_id"] == args.story_id), None)
    if not entry:
        print(json.dumps({"error": f"Unknown story_id: {args.story_id}"}))
        return 1

    story_dir = init_story_dir(runs_dir, entry)
    state_path = story_dir / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))

    if args.status:
        entry["status"] = args.status
        state["status"] = args.status
    if args.step:
        entry["step"] = args.step
        state["step"] = args.step
    if args.title:
        entry["title"] = args.title
        state["title"] = args.title
    if args.story_url:
        entry["story_url"] = args.story_url
        state["story_url"] = args.story_url
    if args.active_model:
        state["active_model"] = args.active_model
    if args.priority_checked_now:
        state["last_priority_check_at"] = now_iso()
    if args.video_status:
        for item in args.video_status:
            idx, st = item.split(":", 1)
            state.setdefault("videos", {})[idx.zfill(2)] = st
    if args.error:
        state.setdefault("errors", []).append({"at": now_iso(), "message": args.error})

    state["updated_at"] = now_iso()
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    save_manifest(runs_dir, manifest)

    print(json.dumps({"ok": True, "story_id": args.story_id, "state": state}, ensure_ascii=False, indent=2))
    return 0


def cmd_assemble_story(args: argparse.Namespace) -> int:
    cfg = load_config()
    runs_dir = get_runs_dir(cfg)
    story_dir = runs_dir / args.story_id
    chapters_dir = story_dir / "chapters"
    if not chapters_dir.exists():
        print(json.dumps({"error": f"Chapters dir not found: {chapters_dir}"}))
        return 1

    def chapter_sort_key(p: Path) -> int:
        m = re.search(r"(\d+)", p.stem)
        return int(m.group(1)) if m else 999

    chapter_files = sorted(chapters_dir.glob("chapter_*.txt"), key=chapter_sort_key)
    if not chapter_files:
        print(json.dumps({"error": "No chapter_*.txt files found."}))
        return 1

    parts = [p.read_text(encoding="utf-8").strip() for p in chapter_files]
    full_body = "\n\n".join(parts)
    if not full_body.rstrip().endswith("THE END"):
        full_body = full_body.rstrip() + "\n\nTHE END"

    clean_title = args.title.strip().strip("*# ").upper()
    (story_dir / "title.txt").write_text(clean_title, encoding="utf-8")
    (story_dir / "full_story.txt").write_text(full_body, encoding="utf-8")

    md_output = f"# **{clean_title}**\n\n```text\n{full_body}\n```\n"
    (story_dir / "full_story_output.md").write_text(md_output, encoding="utf-8")

    manifest = load_manifest(runs_dir)
    for s in manifest["stories"]:
        if s["story_id"] == args.story_id:
            s["title"] = clean_title
            s["step"] = "story_assembled"
            break
    save_manifest(runs_dir, manifest)

    state_path = story_dir / "state.json"
    if state_path.exists():
        state = json.loads(state_path.read_text(encoding="utf-8"))
        state["title"] = clean_title
        state["step"] = "story_assembled"
        state["updated_at"] = now_iso()
        state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

    print(
        json.dumps(
            {
                "ok": True,
                "story_id": args.story_id,
                "title": clean_title,
                "chapters": len(chapter_files),
                "total_words": len(full_body.split()),
                "full_story_path": str(story_dir / "full_story.txt"),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def cmd_write_link(args: argparse.Namespace) -> int:
    cfg = load_config()
    runs_dir = get_runs_dir(cfg)
    story_dir = runs_dir / args.story_id
    story_dir.mkdir(parents=True, exist_ok=True)

    header = cfg["cms"].get("link_file_header", "FULL STORY HERE 👇👇👇")
    link_file = story_dir / "story_link.txt"
    link_file.write_text(f"{header}\n{args.url.strip()}\n", encoding="utf-8")

    manifest = load_manifest(runs_dir)
    for s in manifest["stories"]:
        if s["story_id"] == args.story_id:
            s["story_url"] = args.url.strip()
            s["status"] = "published"
            s["step"] = "published"
            break
    save_manifest(runs_dir, manifest)

    state_path = story_dir / "state.json"
    if state_path.exists():
        state = json.loads(state_path.read_text(encoding="utf-8"))
        state["story_url"] = args.url.strip()
        state["status"] = "published"
        state["step"] = "published"
        state["updated_at"] = now_iso()
        state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps({"ok": True, "link_file": str(link_file), "url": args.url.strip()}, ensure_ascii=False))
    return 0


def cmd_status(_: argparse.Namespace) -> int:
    cfg = load_config()
    runs_dir = get_runs_dir(cfg)
    manifest = load_manifest(runs_dir)
    counts: dict[str, int] = {}
    for s in manifest["stories"]:
        st = s.get("status", "unknown")
        counts[st] = counts.get(st, 0) + 1
    print(json.dumps({"total": len(manifest["stories"]), "counts": counts}, ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Story-to-Video & Publishing Pipeline Manager")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_csv = sub.add_parser("import-csv", help="Import story openings from local CSV")
    p_csv.add_argument("--csv", required=True)
    p_csv.add_argument("--keep-duplicates", action="store_true")
    p_csv.set_defaults(func=cmd_import_csv)

    p_json = sub.add_parser("import-json", help="Import story openings from gsheets JSON output")
    p_json.add_argument("--json", required=True)
    p_json.add_argument("--spreadsheet-id", default=None)
    p_json.add_argument("--sheet-name", default=None)
    p_json.add_argument("--keep-duplicates", action="store_true")
    p_json.set_defaults(func=cmd_import_json)

    p_gurl = sub.add_parser("import-gsheet-url", help="Import directly from Google Sheets URL (gsheets CLI or CSV export)")
    p_gurl.add_argument("--url", required=True)
    p_gurl.add_argument("--sheet-name", default=None)
    p_gurl.add_argument("--prefer-csv-export", action="store_true")
    p_gurl.add_argument("--keep-duplicates", action="store_true")
    p_gurl.set_defaults(func=cmd_import_gsheet_url)

    p_next = sub.add_parser("next", help="Get/resume next story to process")
    p_next.set_defaults(func=cmd_next)

    p_upd = sub.add_parser("update-state", help="Update story state and manifest")
    p_upd.add_argument("--story-id", required=True)
    p_upd.add_argument("--status", choices=["pending", "in_progress", "published", "failed"])
    p_upd.add_argument("--step")
    p_upd.add_argument("--title")
    p_upd.add_argument("--story-url")
    p_upd.add_argument("--active-model")
    p_upd.add_argument("--priority-checked-now", action="store_true")
    p_upd.add_argument("--video-status", nargs="*", help="Pairs like 01:done 02:failed")
    p_upd.add_argument("--error")
    p_upd.set_defaults(func=cmd_update_state)

    p_asm = sub.add_parser("assemble-story", help="Assemble validated chapters into full_story.txt")
    p_asm.add_argument("--story-id", required=True)
    p_asm.add_argument("--title", required=True)
    p_asm.set_defaults(func=cmd_assemble_story)

    p_lnk = sub.add_parser("write-link", help="Save Chapter 1 short link to story_link.txt")
    p_lnk.add_argument("--story-id", required=True)
    p_lnk.add_argument("--url", required=True)
    p_lnk.set_defaults(func=cmd_write_link)

    p_st = sub.add_parser("status", help="Show overall pipeline progress")
    p_st.set_defaults(func=cmd_status)
    return p


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
