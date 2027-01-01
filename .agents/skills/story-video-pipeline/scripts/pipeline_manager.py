"""Pipeline state, manifest, Google Sheets selector/updater, and Documents\\VIDEO AI exporter."""

from __future__ import annotations

import argparse
import contextlib
import csv
import ctypes
import hashlib
import io
import json
import os
import random
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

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


def get_documents_dir() -> Path:
    """Resolve the current user's Documents directory reliably on Windows/POSIX."""
    if sys.platform == "win32":
        try:
            buf = ctypes.create_unicode_buffer(260)
            # CSIDL_PERSONAL = 5 (My Documents)
            if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0 and buf.value:
                return Path(buf.value)
        except Exception:
            pass
    return Path.home() / "Documents"


def get_video_ai_base_dir(cfg: dict[str, Any]) -> Path:
    """Return export VIDEO AI base directory with per-machine override and missing-drive fallback."""
    export_cfg = cfg.get("export", {})
    default_name = str(export_cfg.get("base_dir_name", "VIDEO AI"))

    # 1. Per-machine override via env var or gitignored config.local.json
    raw_base = os.environ.get("STORY_VIDEO_EXPORT_DIR", "").strip()
    if not raw_base:
        local_cfg_path = SKILL_DIR / "config.local.json"
        if local_cfg_path.exists():
            try:
                local_cfg = json.loads(local_cfg_path.read_text(encoding="utf-8"))
                raw_base = str(local_cfg.get("export_base_dir") or "").strip()
            except Exception:
                raw_base = ""

    # 2. Shared config.json base_dir (fall back to Documents\VIDEO AI if drive does not exist on this machine)
    if not raw_base:
        cfg_base = str(export_cfg.get("base_dir") or "").strip()
        if cfg_base:
            candidate = Path(cfg_base)
            if not candidate.anchor or Path(candidate.anchor).exists():
                raw_base = cfg_base

    base = Path(raw_base) if raw_base else (get_documents_dir() / default_name)
    base.mkdir(parents=True, exist_ok=True)
    return base


def safe_rename_dir(src: Path, dst: Path) -> tuple[Path, str | None]:
    """Rename directory with short retries; return (actual_path, warning) if locked by Explorer on Windows."""
    if src == dst:
        return src, None
    if dst.exists():
        return src, f"Target folder already exists: {dst}"
    last_err: Exception | None = None
    for delay in (0.0, 0.4, 0.8):
        if delay:
            time.sleep(delay)
        try:
            src.rename(dst)
            return dst, None
        except PermissionError as exc:
            last_err = exc
    return src, (
        f"Could not rename '{src.name}' -> '{dst.name}' because Windows is holding a handle on it "
        f"(close any open Explorer/preview window for this folder). Error: {last_err}"
    )


def create_story_export_dir(
    cfg: dict[str, Any],
    dt: datetime | None = None,
    story_id: str | None = None,
    hook_number: str | int | None = None,
) -> Path:
    """Create a unique per-story folder named [<N>.]DDMMHHmm[-<hook_stt>] inside VIDEO AI with imagine and DATA."""
    base = get_video_ai_base_dir(cfg)
    export_cfg = cfg.get("export", {})
    data_subdir = str(export_cfg.get("data_subdir", "DATA"))
    images_subdir = str(export_cfg.get("images_subdir", "imagine"))
    part1_suffix = str(export_cfg.get("part1_suffix", "-part 1"))
    part2_suffix = str(export_cfg.get("part2_suffix", "-part 2"))

    prefix = ""
    if story_id and export_cfg.get("prefix_folder_with_story_number", True):
        prefix = get_story_number_prefix(story_id, cfg)

    stamp = (dt or datetime.now()).strftime("%d%m%H%M")
    hook_str = re.sub(r"[^A-Za-z0-9]+", "", str(hook_number or "").strip())
    base_name = f"{prefix}{stamp}-{hook_str}" if hook_str else f"{prefix}{stamp}"
    candidate_name = base_name
    counter = 2
    while any(
        (base / f"{candidate_name}{sfx}").exists()
        for sfx in ("", part1_suffix, part2_suffix, f"{part1_suffix}{part2_suffix}")
    ):
        candidate_name = f"{base_name}_{counter}"
        counter += 1

    export_dir = base / candidate_name
    export_dir.mkdir(parents=True, exist_ok=True)
    if bool(export_cfg.get("export_images_folder", True)):
        (export_dir / images_subdir).mkdir(parents=True, exist_ok=True)
    (export_dir / data_subdir).mkdir(parents=True, exist_ok=True)
    return export_dir


def resolve_story_dir(
    cfg: dict[str, Any],
    runs_dir: Path,
    story_id: str,
    manifest: dict[str, Any] | None = None,
) -> Path:
    """Resolve technical DATA directory for a story (inside its Documents\\VIDEO AI folder when available)."""
    m = manifest if manifest is not None else load_manifest(runs_dir)
    data_subdir = str(cfg.get("export", {}).get("data_subdir", "DATA"))
    entry = next((s for s in m.get("stories", []) if s["story_id"] == story_id), None)
    if entry:
        if entry.get("export_dir"):
            return Path(entry["export_dir"]) / data_subdir
        if entry.get("data_dir"):
            return Path(entry["data_dir"])
    return runs_dir / story_id


def resolve_export_dir(
    cfg: dict[str, Any],
    runs_dir: Path,
    story_id: str,
    manifest: dict[str, Any] | None = None,
) -> Path | None:
    """Resolve the Documents\\VIDEO AI export folder for a story when available."""
    m = manifest if manifest is not None else load_manifest(runs_dir)
    data_subdir = str(cfg.get("export", {}).get("data_subdir", "DATA"))
    entry = next((s for s in m.get("stories", []) if s["story_id"] == story_id), None)
    if entry and entry.get("export_dir"):
        return Path(entry["export_dir"])

    story_dir = resolve_story_dir(cfg, runs_dir, story_id, m)
    state_path = story_dir / "state.json"
    if state_path.exists():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
            if state.get("export_dir"):
                return Path(state["export_dir"])
        except Exception:
            pass
    if story_dir.name == data_subdir and story_dir.parent.exists():
        return story_dir.parent
    return None


def get_story_number_prefix(story_id: str, cfg: dict[str, Any] | None = None) -> str:
    """Return '<N>.' prefix for exported text files when prefix_text_files_with_story_number is enabled."""
    active_cfg = cfg if cfg is not None else load_config()
    if not active_cfg.get("export", {}).get("prefix_text_files_with_story_number", True):
        return ""
    m = re.search(r"(\d+)$", str(story_id or "").strip())
    return f"{int(m.group(1))}." if m else ""


def resolve_export_text_filenames(
    story_id: str,
    title: str | None = None,
    cfg: dict[str, Any] | None = None,
) -> dict[str, str]:
    """Return the 3 prefixed text filenames (<N>.hook.txt, <N>.<TITLE>.txt, <N>.link.txt) and check.txt."""
    active_cfg = cfg if cfg is not None else load_config()
    prefix = get_story_number_prefix(story_id, active_cfg)
    check_name = str(active_cfg.get("export", {}).get("check_filename", "check.txt"))
    out = {
        "prefix": prefix,
        "hook": f"{prefix}hook.txt",
        "link": f"{prefix}link.txt",
        "check": check_name,
    }
    if title is not None:
        out["story"] = f"{prefix}{sanitize_filename(title)}.txt"
    return out


def record_story_link(
    cfg: dict[str, Any],
    runs_dir: Path,
    story_id: str,
    url: str,
    manifest: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Persist published Chapter 1 link to export_dir/<N>.link.txt, DATA/story_link.txt, state.json, and manifest.json."""
    clean_url = url.strip()
    m = manifest if manifest is not None else load_manifest(runs_dir)
    story_dir = resolve_story_dir(cfg, runs_dir, story_id, m)
    export_dir = resolve_export_dir(cfg, runs_dir, story_id, m)
    story_dir.mkdir(parents=True, exist_ok=True)

    header = cfg.get("cms", {}).get("link_file_header", "FULL STORY HERE 👇👇👇")
    payload = f"{header}\n{clean_url}\n"

    data_link_file = story_dir / "story_link.txt"
    data_link_file.write_text(payload, encoding="utf-8")

    export_link_file: Path | None = None
    if export_dir is not None:
        export_dir.mkdir(parents=True, exist_ok=True)
        link_name = resolve_export_text_filenames(story_id, cfg=cfg)["link"]
        export_link_file = export_dir / link_name
        export_link_file.write_text(payload, encoding="utf-8")
        legacy_link = export_dir / "link.txt"
        if legacy_link.exists() and legacy_link.name.lower() != link_name.lower():
            legacy_link.unlink()

    with manifest_lock(runs_dir):
        latest_m = load_manifest(runs_dir)
        for s in latest_m["stories"]:
            if s["story_id"] == story_id:
                s["story_url"] = clean_url
                s["status"] = "published"
                s["step"] = "published"
                break
        save_manifest(runs_dir, latest_m)

    state_path = story_dir / "state.json"
    if state_path.exists():
        state = json.loads(state_path.read_text(encoding="utf-8"))
        state["story_url"] = clean_url
        state["status"] = "published"
        state["step"] = "published"
        state["updated_at"] = now_iso()
        state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

    return {
        "ok": True,
        "story_id": story_id,
        "url": clean_url,
        "link_file": str(export_link_file or data_link_file),
        "data_link_file": str(data_link_file),
    }


def sync_images_to_export(cfg: dict[str, Any], story_dir: Path, export_dir: Path) -> None:
    """Copy available Frame-0 images from DATA/images/frame_XX.png to <export_dir>/imagine/Script XX.png when enabled."""
    export_cfg = cfg.get("export", {})
    if not bool(export_cfg.get("export_images_folder", True)):
        return
    images_subdir = str(export_cfg.get("images_subdir", "imagine"))
    image_prefix = str(export_cfg.get("image_prefix", "Script "))
    imagine_dir = export_dir / images_subdir
    imagine_dir.mkdir(parents=True, exist_ok=True)
    for i in range(1, 11):
        src_img = story_dir / "images" / f"frame_{i:02d}.png"
        if src_img.exists():
            shutil.copy2(src_img, imagine_dir / f"{image_prefix}{i:02d}.png")


_MANIFEST_THREAD_LOCK = threading.RLock()


def atomic_replace(tmp_path: Path, target_path: Path, retries: int = 25) -> None:
    """Replace target_path with tmp_path atomically, retrying transient Windows Access Denied / sharing errors."""
    last_exc: Exception | None = None
    for attempt in range(retries):
        try:
            tmp_path.replace(target_path)
            return
        except (PermissionError, OSError) as exc:
            last_exc = exc
            if attempt + 1 >= retries:
                break
            time.sleep(min(0.25, 0.04 * (attempt + 1)) + random.uniform(0.0, 0.03))
    try:
        tmp_path.unlink(missing_ok=True)
    except OSError:
        pass
    if last_exc is not None:
        raise last_exc


@contextlib.contextmanager
def manifest_lock(runs_dir: Path, timeout_sec: float = 180.0) -> Iterator[None]:
    """Acquire an inter-thread + inter-process exclusive lock on manifest.lock inside runs_dir."""
    runs_dir.mkdir(parents=True, exist_ok=True)
    lock_path = runs_dir / "manifest.lock"
    with _MANIFEST_THREAD_LOCK:
        fh = lock_path.open("a+b")
        acquired = False
        deadline = time.monotonic() + timeout_sec
        try:
            while True:
                try:
                    if sys.platform == "win32":
                        import msvcrt

                        fh.seek(0)
                        msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    acquired = True
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError(f"Timed out waiting for manifest lock: {lock_path}")
                    time.sleep(0.05)
            yield
        finally:
            if acquired:
                try:
                    if sys.platform == "win32":
                        import msvcrt

                        fh.seek(0)
                        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
            fh.close()


def load_manifest(runs_dir: Path) -> dict[str, Any]:
    """Load or initialize manifest.json."""
    manifest_path = runs_dir / "manifest.json"
    if manifest_path.exists():
        for attempt in range(5):
            try:
                with manifest_path.open("r", encoding="utf-8") as f:
                    return json.load(f)
            except (PermissionError, json.JSONDecodeError):
                if attempt == 4:
                    raise
                time.sleep(0.05)
    return {
        "created_at": now_iso(),
        "updated_at": now_iso(),
        "source": None,
        "stories": [],
    }


def export_progress_reports(runs_dir: Path, manifest: dict[str, Any]) -> tuple[Path, Path]:
    """Write human-readable PROGRESS.md and PROGRESS.csv across both GPT and TopAI lanes."""
    cfg = load_config()
    stories = manifest.get("stories", [])
    rows: list[dict[str, Any]] = []
    for s in stories:
        story_dir = resolve_story_dir(cfg, runs_dir, s["story_id"], manifest)
        state_path = story_dir / "state.json"
        videos_done = 0
        videos_failed = 0
        export_dir = s.get("export_dir") or ""
        used_time = s.get("used_time")
        if state_path.exists():
            try:
                st = json.loads(state_path.read_text(encoding="utf-8"))
                vmap = st.get("videos", {})
                videos_done = sum(1 for v in vmap.values() if v == "done")
                videos_failed = sum(1 for v in vmap.values() if v == "failed")
                export_dir = st.get("export_dir") or export_dir
                if st.get("used_time") is not None:
                    used_time = st.get("used_time")
            except Exception:
                pass
        rows.append(
            {
                "story_id": s["story_id"],
                "sheet_row": s.get("row_index") or "",
                "used_time": used_time if used_time is not None else "",
                "title": s.get("title") or "",
                "content_status": s.get("content_status") or s.get("status") or "pending",
                "video_status": s.get("video_status") or "pending",
                "videos_done": f"{videos_done}/10",
                "videos_failed": videos_failed,
                "export_dir": export_dir,
            }
        )

    csv_path = runs_dir / "PROGRESS.csv"
    csv_tmp = runs_dir / f"PROGRESS.csv.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
    with csv_tmp.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "story_id",
                "sheet_row",
                "used_time",
                "title",
                "content_status",
                "video_status",
                "videos_done",
                "videos_failed",
                "export_dir",
            ],
        )
        writer.writeheader()
        writer.writerows(rows)
    atomic_replace(csv_tmp, csv_path)

    md_lines = [
        "# Story Pipeline Progress",
        "",
        f"Updated: `{manifest.get('updated_at', now_iso())}` | Total stories: **{len(rows)}**",
        "",
        "| Story ID | Sheet Row | Used Time | Title | Part 1 (Content) | Part 2 (Video) | Videos | Export Folder |",
        "| --- | ---: | ---: | --- | --- | --- | ---: | --- |",
    ]
    for r in rows:
        md_lines.append(
            f"| `{r['story_id']}` | {r['sheet_row']} | {r['used_time']} | {r['title'] or '-'} | "
            f"`{r['content_status']}` | `{r['video_status']}` | {r['videos_done']} | `{r['export_dir']}` |"
        )
    md_path = runs_dir / "PROGRESS.md"
    md_tmp = runs_dir / f"PROGRESS.md.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
    md_tmp.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    atomic_replace(md_tmp, md_path)
    return md_path, csv_path


def save_manifest(runs_dir: Path, manifest: dict[str, Any]) -> None:
    """Atomically save manifest.json and refresh progress reports."""
    manifest["updated_at"] = now_iso()
    manifest_path = runs_dir / "manifest.json"
    tmp_path = runs_dir / f"manifest.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
    with tmp_path.open("w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    atomic_replace(tmp_path, manifest_path)
    try:
        export_progress_reports(runs_dir, manifest)
    except OSError:
        pass


def is_valid_story_text(text: str) -> bool:
    """Filter out headers, short fragments, and embedded prompt templates."""
    cleaned = text.strip()
    if len(cleaned) < 100:
        return False
    lowered = cleaned.lower()
    if lowered in {"nội dung", "noi dung", "content", "story", "hook"}:
        return False
    return not any(marker in lowered for marker in NOISE_SUBSTRINGS)


def content_hash(text: str) -> str:
    """Compute stable hash over whitespace-normalized story text."""
    normalized = re.sub(r"\s+", " ", text.strip())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]


def init_story_dir(runs_dir: Path, entry: dict[str, Any], cfg: dict[str, Any] | None = None) -> Path:
    """Ensure per-story technical DATA directory structure and state.json exist."""
    active_cfg = cfg or load_config()
    data_subdir = str(active_cfg.get("export", {}).get("data_subdir", "DATA"))
    if entry.get("export_dir"):
        story_dir = Path(entry["export_dir"]) / data_subdir
    elif entry.get("data_dir"):
        story_dir = Path(entry["data_dir"])
    else:
        story_dir = runs_dir / entry["story_id"]

    for sub in ("scripts", "images", "chapters"):
        (story_dir / sub).mkdir(parents=True, exist_ok=True)

    opening_path = story_dir / "opening.txt"
    if not opening_path.exists():
        opening_path.write_text(entry["opening"], encoding="utf-8")

    state_path = story_dir / "state.json"
    if not state_path.exists():
        state = {
            "story_id": entry["story_id"],
            "row_index": entry.get("row_index"),
            "sheet_number": entry.get("sheet_number"),
            "used_time": entry.get("used_time"),
            "hook_tags": entry.get("hook_tags") or ["STANDARD"],
            "spreadsheet_id": entry.get("spreadsheet_id"),
            "sheet_name": entry.get("sheet_name"),
            "export_dir": entry.get("export_dir"),
            "data_dir": str(story_dir),
            "content_hash": entry["content_hash"],
            "status": entry.get("status", "pending"),
            "content_status": entry.get("content_status", "pending"),
            "video_status": entry.get("video_status", "pending"),
            "step": "initialized",
            "title": None,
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
                "content_status": "pending",
                "video_status": "pending",
                "step": "initialized",
                "title": None,
                "used_time": None,
                "export_dir": None,
                "opening": text.strip(),
            }
        )
        added += 1

    return added, skipped_noise, skipped_dupes


def gsheets_read_matrix(spreadsheet_id: str, sheet_name: str, gid: str | None = None) -> tuple[list[list[str]], str]:
    """Read 2D cell matrix from Google Sheet via gsheets CLI or public CSV export fallback."""
    gsheets_bin = shutil.which("gsheets")
    if gsheets_bin:
        proc = subprocess.run(
            [gsheets_bin, "readonly", "read", spreadsheet_id, f"{sheet_name}!A1:Z", "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        if proc.returncode == 0 and proc.stdout.strip():
            payload = json.loads(proc.stdout)
            matrix = extract_rows_from_gsheet_json(payload, sheet_name)
            if matrix:
                return [[str(c) for c in row] for row in matrix], "gsheets_cli"

    if gid:
        export_url = f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/export?format=csv&gid={gid}"
        resp = requests.get(export_url, timeout=30)
        if resp.status_code == 200 and "accounts.google.com" not in resp.url:
            resp.encoding = "utf-8"
            reader = csv.reader(io.StringIO(resp.text, newline=""))
            return [row for row in reader], "csv_export"

    raise RuntimeError(f"Failed to read sheet '{sheet_name}' from spreadsheet {spreadsheet_id}.")


def gsheets_write_cell(spreadsheet_id: str, sheet_name: str, cell_a1: str, value: str) -> dict[str, Any]:
    """Write a single cell value via gsheets CLI with retries; returns status dict without crashing if sandbox blocks."""
    target_range = f"{sheet_name}!{cell_a1}"
    gsheets_bin = shutil.which("gsheets")
    if not gsheets_bin:
        return {"ok": False, "range": target_range, "value": value, "error": "gsheets CLI not found on PATH"}
    err = ""
    for attempt in range(3):
        proc = subprocess.run(
            [gsheets_bin, "mutate", "write", spreadsheet_id, target_range, str(value)],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        if proc.returncode == 0:
            return {"ok": True, "range": target_range, "value": str(value)}
        err = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()
        if attempt < 2:
            time.sleep(1.5 * (attempt + 1))
    return {"ok": False, "range": target_range, "value": str(value), "error": err}


def parse_used_time(val: Any) -> int:
    """Parse USED TIME integer cell (blank/invalid defaults to 0)."""
    txt = str(val or "").strip()
    if not txt:
        return 0
    m = re.search(r"-?\d+", txt)
    return int(m.group(0)) if m else 0


def cmd_start_from_sheet(args: argparse.Namespace) -> int:
    """Pick a random hook with the lowest USED TIME, increment USED TIME +1, and initialize folder."""
    cfg = load_config()
    runs_dir = get_runs_dir(cfg)
    with manifest_lock(runs_dir):
        return _start_from_sheet_locked(args, cfg, runs_dir)


def _start_from_sheet_locked(args: argparse.Namespace, cfg: dict[str, Any], runs_dir: Path) -> int:
    manifest = load_manifest(runs_dir)

    if not args.force_new:
        excluded = {
            x.strip()
            for x in str(getattr(args, "exclude_ids", "") or "").split(",")
            if x.strip()
        }
        existing_active = next(
            (
                s
                for s in manifest["stories"]
                if s.get("content_status") == "in_progress" and s.get("story_id") not in excluded
            ),
            None,
        )
        if existing_active:
            story_dir = init_story_dir(runs_dir, existing_active)
            state = json.loads((story_dir / "state.json").read_text(encoding="utf-8"))
            payload: dict[str, Any] = {
                "resumed": True,
                "story_id": existing_active["story_id"],
                "row_index": existing_active.get("row_index"),
                "used_time": state.get("used_time"),
                "dir": str(story_dir),
                "data_dir": str(story_dir),
                "export_dir": state.get("export_dir"),
                "opening_file": str(story_dir / "opening.txt"),
            }
            if not getattr(args, "compact", False):
                payload["state"] = state
                print(json.dumps(payload, ensure_ascii=False, indent=2))
            else:
                print(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
            return 0

    sheet_cfg = cfg.get("sheet", {})
    spreadsheet_id = args.spreadsheet_id or sheet_cfg.get("spreadsheet_id")
    sheet_name = args.sheet_name or sheet_cfg.get("sheet_name", "Content AI")
    gid = args.gid or sheet_cfg.get("gid")
    if args.url:
        m = re.search(r"/spreadsheets/d/([a-zA-Z0-9_-]+)", args.url)
        if m:
            spreadsheet_id = m.group(1)
        gm = re.search(r"[?#&]gid=(\d+)", args.url)
        if gm:
            gid = gm.group(1)
    if not spreadsheet_id:
        print(json.dumps({"error": "Missing spreadsheet_id"}))
        return 1

    matrix, source_method = gsheets_read_matrix(spreadsheet_id, sheet_name, gid)
    if len(matrix) < 2:
        print(json.dumps({"error": "Spreadsheet has no data rows."}))
        return 1

    headers = [str(c).strip().lower() for c in matrix[0]]
    headers_upper = [str(c).strip().upper() for c in matrix[0]]
    col_num = headers.index("number") if "number" in headers else 0
    col_hook = next((i for i, h in enumerate(headers) if h in {"hook", "nội dung", "noi dung", "content"}), 1)
    col_used = next((i for i, h in enumerate(headers) if "used" in h), 2)
    col_eval = next((i for i, h in enumerate(headers) if "đánh giá" in h or "danh gia" in h or "status" in h), None)
    col_skip = next((i for i, h in enumerate(headers_upper) if h in {"SKIP_HOOK", "KHÔNG DÙNG", "KHONG DUNG"}), None)
    col_tags = next((i for i, h in enumerate(headers) if h in {"tags", "tag", "nhóm hook", "nhom hook"}), None)

    known_tag_names = {
        "STANDARD", "COVERT_PA2", "COVERT_PA1", "SHOULDER_TOUCH", "DOOR_REVEAL",
        "BIG_SCREEN", "PHONE_PROOF", "PHONE_CALL", "CAR_SCENE", "CHILD_MINOR", "SENIOR", "INNER_VO",
    }
    per_tag_cols = [(i, h) for i, h in enumerate(headers_upper) if h in known_tag_names]

    candidates: list[dict[str, Any]] = []
    for row_idx, row in enumerate(matrix[1:], start=2):
        hook_text = str(row[col_hook]).strip() if col_hook < len(row) else ""
        if not is_valid_story_text(hook_text):
            continue
        if col_eval is not None and col_eval < len(row):
            ev_val = str(row[col_eval]).strip().upper()
            if ev_val in {"TẠM DỪNG", "TAM DUNG", "CẦN SỬA", "CAN SUA", "SKIP", "SKIP_HOOK", "DISABLED"}:
                continue
        if col_skip is not None and col_skip < len(row):
            if str(row[col_skip]).strip().upper() in {"X", "1", "TRUE", "YES", "✓", "✔"}:
                continue
        used_val = parse_used_time(row[col_used] if col_used < len(row) else 0)
        sheet_number = str(row[col_num]).strip() if col_num < len(row) else str(row_idx - 1)
        parsed_tags: list[str] = []
        # 1) Read individual 1-column-per-tag marks (X / 1 / TRUE / YES) if present
        for ci, tname in per_tag_cols:
            if ci < len(row) and str(row[ci]).strip().upper() in {"X", "1", "TRUE", "YES", "✓", "✔"}:
                if tname not in parsed_tags:
                    parsed_tags.append(tname)
        # 2) Fallback / union with summary TAGS column if per-tag columns weren't ticked
        if not parsed_tags and col_tags is not None and col_tags < len(row):
            raw_tags = str(row[col_tags]).strip()
            for t in re.split(r"[;,|\s]+", raw_tags):
                tu = t.strip().upper()
                if tu and not tu.startswith("#") and tu not in parsed_tags:
                    parsed_tags.append(tu)
        if "SKIP_HOOK" in parsed_tags:
            continue
        if len(parsed_tags) > 1 and "STANDARD" in parsed_tags:
            parsed_tags = [t for t in parsed_tags if t != "STANDARD"]
        candidates.append(
            {
                "row_index": row_idx,
                "sheet_number": sheet_number,
                "hook": hook_text,
                "used_time": used_val,
                "hook_tags": parsed_tags or ["STANDARD"],
            }
        )

    if not candidates:
        print(json.dumps({"error": "No valid hook rows found in sheet."}))
        return 1

    target_row_idx = getattr(args, "row_index", None)
    if target_row_idx is not None:
        chosen_match = next((c for c in candidates if int(c["row_index"]) == int(target_row_idx)), None)
        if chosen_match is None:
            print(json.dumps({"error": f"Requested --row-index {target_row_idx} not found or skipped in sheet."}))
            return 1
        chosen = chosen_match
        min_used = chosen["used_time"]
        lowest_pool = [chosen]
    else:
        min_used = min(c["used_time"] for c in candidates)
        lowest_pool = [c for c in candidates if c["used_time"] == min_used]
        chosen = random.choice(lowest_pool)
    new_used_time = chosen["used_time"] + 1

    if args.dry_run:
        print(
            json.dumps(
                {
                    "dry_run": True,
                    "source_method": source_method,
                    "total_valid_rows": len(candidates),
                    "min_used_time": min_used,
                    "lowest_pool_size": len(lowest_pool),
                    "chosen_row": chosen["row_index"],
                    "chosen_number": chosen["sheet_number"],
                    "new_used_time": new_used_time,
                    "hook_preview": chosen["hook"][:220],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    col_letter = chr(ord("A") + col_used)
    sheet_update = gsheets_write_cell(spreadsheet_id, sheet_name, f"{col_letter}{chosen['row_index']}", str(new_used_time))

    next_num = len(manifest["stories"]) + 1
    story_id = f"story_{next_num:03d}"
    export_dir = create_story_export_dir(
        cfg,
        story_id=story_id,
        hook_number=chosen.get("sheet_number") or chosen.get("row_index"),
    )
    data_subdir = str(cfg.get("export", {}).get("data_subdir", "DATA"))
    data_dir = export_dir / data_subdir

    entry = {
        "story_id": story_id,
        "row_index": chosen["row_index"],
        "sheet_number": chosen["sheet_number"],
        "used_time": new_used_time,
        "hook_tags": chosen.get("hook_tags") or ["STANDARD"],
        "spreadsheet_id": spreadsheet_id,
        "sheet_name": sheet_name,
        "export_dir": str(export_dir),
        "data_dir": str(data_dir),
        "content_hash": content_hash(chosen["hook"]),
        "status": "in_progress",
        "content_status": "in_progress",
        "video_status": "pending",
        "step": "initialized",
        "title": None,
        "opening": chosen["hook"],
    }
    manifest["source"] = {
        "type": "gsheet",
        "spreadsheet_id": spreadsheet_id,
        "sheet_name": sheet_name,
        "gid": gid,
        "method": source_method,
    }
    manifest["stories"].append(entry)
    story_dir = init_story_dir(runs_dir, entry, cfg)
    save_manifest(runs_dir, manifest)

    start_payload: dict[str, Any] = {
        "ok": True,
        "story_id": story_id,
        "row_index": chosen["row_index"],
        "sheet_number": chosen["sheet_number"],
        "used_time": new_used_time,
        "data_dir": str(story_dir),
        "export_dir": str(export_dir),
        "opening_file": str(story_dir / "opening.txt"),
        "sheet_update": sheet_update,
    }
    if not getattr(args, "compact", False):
        start_payload["previous_used_time"] = chosen["used_time"]
        start_payload["lowest_pool_size"] = len(lowest_pool)
        start_payload["dir"] = str(story_dir)
        print(json.dumps(start_payload, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(start_payload, ensure_ascii=False, separators=(",", ":")))
    return 0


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
                if col_name.strip().lower() in {"hook", "nội dung", "noi dung", "content"}:
                    content_col = c_i
                    break
            if row[content_col].strip().lower() in {"hook", "nội dung", "noi dung", "content"}:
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
            block = stripped[start:end].strip()
            try:
                sections[name] = json.loads(block)
            except json.JSONDecodeError:
                continue
        if sheet_name and sheet_name in sections:
            return sections[sheet_name]
        if sections:
            return next(iter(sections.values()))
        return []
    payload = json.loads(stripped)
    return extract_rows_from_gsheet_json(payload, sheet_name)


def cmd_import_json(args: argparse.Namespace) -> int:
    cfg = load_config()
    runs_dir = get_runs_dir(cfg)
    raw = Path(args.json).read_text(encoding="utf-8")
    matrix = parse_gsheet_payload(raw, args.sheet_name)

    rows: list[tuple[int, str]] = []
    content_col = 0
    for idx, row in enumerate(matrix, start=1):
        if not row:
            continue
        if idx == 1:
            for c_i, cell in enumerate(row):
                if str(cell).strip().lower() in {"hook", "nội dung", "noi dung", "content"}:
                    content_col = c_i
                    break
            if content_col < len(row) and str(row[content_col]).strip().lower() in {"hook", "nội dung", "noi dung", "content"}:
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
                        if str(cell).strip().lower() in {"hook", "nội dung", "noi dung", "content"}:
                            content_col = c_i
                            break
                    if content_col < len(row) and str(row[content_col]).strip().lower() in {"hook", "nội dung", "noi dung", "content"}:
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
                    if col_name.strip().lower() in {"hook", "nội dung", "noi dung", "content"}:
                        content_col = c_i
                        break
                if content_col < len(row) and row[content_col].strip().lower() in {"hook", "nội dung", "noi dung", "content"}:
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
    """Get or resume the next story needing Part 1 (content & images) without waiting on Part 2 videos."""
    cfg = load_config()
    runs_dir = get_runs_dir(cfg)
    with manifest_lock(runs_dir):
        manifest = load_manifest(runs_dir)

        target = None
        for status_priority in ("in_progress", "pending"):
            for s in manifest["stories"]:
                c_status = s.get("content_status") or s.get("status")
                if c_status == status_priority:
                    target = s
                    break
            if target:
                break

        if not target:
            print(json.dumps({"done": True, "message": "No pending or in_progress Part-1 stories left."}))
            return 0

        data_subdir = str(cfg.get("export", {}).get("data_subdir", "DATA"))
        if not target.get("export_dir"):
            target["export_dir"] = str(
                create_story_export_dir(
                    cfg,
                    story_id=target["story_id"],
                    hook_number=target.get("sheet_number") or target.get("row_index"),
                )
            )
        target["data_dir"] = str(Path(target["export_dir"]) / data_subdir)
        if (target.get("content_status") or target.get("status")) == "pending":
            target["status"] = "in_progress"
            target["content_status"] = "in_progress"
            save_manifest(runs_dir, manifest)

        story_dir = init_story_dir(runs_dir, target, cfg)
    state_path = story_dir / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state["status"] = "in_progress"
    state["content_status"] = "in_progress"
    state["export_dir"] = target["export_dir"]
    state["data_dir"] = str(story_dir)
    state["updated_at"] = now_iso()
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

    next_payload: dict[str, Any] = {
        "done": False,
        "story_id": target["story_id"],
        "row_index": target.get("row_index"),
        "used_time": state.get("used_time"),
        "data_dir": str(story_dir),
        "export_dir": state.get("export_dir"),
        "opening_file": str(story_dir / "opening.txt"),
    }
    if not getattr(args, "compact", False):
        next_payload["dir"] = str(story_dir)
        next_payload["state"] = state
        next_payload["opening_preview"] = target["opening"][:260]
        print(json.dumps(next_payload, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(next_payload, ensure_ascii=False, separators=(",", ":")))
    return 0


def cmd_update_state(args: argparse.Namespace) -> int:
    cfg = load_config()
    runs_dir = get_runs_dir(cfg)
    with manifest_lock(runs_dir):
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
        if args.content_status:
            entry["content_status"] = args.content_status
            state["content_status"] = args.content_status
        if args.video_status_overall:
            entry["video_status"] = args.video_status_overall
            state["video_status"] = args.video_status_overall
        if args.export_dir:
            entry["export_dir"] = args.export_dir
            state["export_dir"] = args.export_dir
        if args.step:
            entry["step"] = args.step
            state["step"] = args.step
        if args.title:
            entry["title"] = args.title
            state["title"] = args.title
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

    if getattr(args, "compact", False):
        print(
            json.dumps(
                {"ok": True, "story_id": args.story_id, "step": state.get("step"), "status": state.get("status")},
                ensure_ascii=False,
                separators=(",", ":"),
            )
        )
    else:
        print(json.dumps({"ok": True, "story_id": args.story_id, "state": state}, ensure_ascii=False, indent=2))
    return 0


def sanitize_filename(name: str) -> str:
    """Sanitize a story title into a valid Windows/POSIX filename without extension."""
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", name)
    cleaned = re.sub(r"\s+", " ", cleaned).strip().rstrip(". ")
    return cleaned or "FULL"


def extract_title_and_body(raw_text: str, explicit_title: str | None = None) -> tuple[str, str]:
    """Extract clean UPPERCASE title and story body starting at CHAPTER 1:... from raw ChatGPT output."""
    text = raw_text.strip()
    # Strip markdown code fences if ChatGPT wrapped the chapters in a Copy Code block
    text = re.sub(r"```[a-zA-Z0-9_-]*\s*\n", "", text)
    text = text.replace("```", "").strip()

    m_ch = re.search(r"(?m)^\s*(?:\*\*)?(?:#+\s*)?(CHAPTER\s+1\b.*)", text)
    title_candidate = ""
    if m_ch:
        preamble = text[: m_ch.start()].strip()
        body = text[m_ch.start() :].strip()
        if preamble:
            first_nonempty = next((ln.strip() for ln in preamble.splitlines() if ln.strip()), "")
            title_candidate = re.sub(r"^(?:TITLE\s*:\s*|#+\s*)", "", first_nonempty, flags=re.IGNORECASE)
            title_candidate = title_candidate.strip().strip("*# ").upper()
    else:
        body = text

    clean_title = (explicit_title or title_candidate or "UNTITLED STORY").strip().strip("*# ").upper()
    # Clean stray bold markers around CHAPTER headers if any
    body = re.sub(r"(?m)^\s*\*\*(CHAPTER\s+\d+:[^\n*]+)\*\*\s*$", r"\1", body)
    body = re.sub(r"(?m)^\s*#+\s*(CHAPTER\s+\d+:[^\n]+)\s*$", r"\1", body)
    if not body.rstrip().endswith("THE END"):
        body = body.rstrip() + "\n\nTHE END"
    return clean_title, body


def cmd_assemble_story(args: argparse.Namespace) -> int:
    cfg = load_config()
    runs_dir = get_runs_dir(cfg)
    manifest = load_manifest(runs_dir)
    story_dir = resolve_story_dir(cfg, runs_dir, args.story_id, manifest)

    chapter_count = 0
    if args.raw_file:
        raw_path = Path(args.raw_file)
        if not raw_path.exists():
            print(json.dumps({"error": f"Raw story file not found: {raw_path}"}))
            return 1
        raw_text = raw_path.read_text(encoding="utf-8")
        clean_title, full_body = extract_title_and_body(raw_text, explicit_title=args.title)
        chapter_count = len(re.findall(r"(?m)^CHAPTER\s+\d+:", full_body))
    else:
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
        trunc_errors: list[str] = []
        for idx_p, ch_path in enumerate(chapter_files):
            ch_txt = parts[idx_p]
            ch_words = len(ch_txt.split())
            if ch_words < 1500:
                trunc_errors.append(f"{ch_path.name} too short ({ch_words} words < 1500)")
            lines = [ln.strip() for ln in ch_txt.splitlines() if ln.strip()]
            is_last = idx_p == len(chapter_files) - 1
            if is_last:
                if not lines or not re.match(r"^THE END$", lines[-1], flags=re.IGNORECASE):
                    trunc_errors.append(f"{ch_path.name} missing 'THE END'")
                last_narr = lines[-2] if len(lines) >= 2 and re.match(r"^THE END$", lines[-1], flags=re.IGNORECASE) else (lines[-1] if lines else "")
            else:
                last_narr = lines[-1] if lines else ""
            if not last_narr or not re.search(r"[.!?\"”’'…)]$", last_narr):
                trunc_errors.append(f"{ch_path.name} truncated mid-sentence ({last_narr[-50:]!r})")
        if trunc_errors:
            print(json.dumps({"ok": False, "error": f"Incomplete/truncated chapters detected: {'; '.join(trunc_errors)}"}, ensure_ascii=False))
            return 1

        body_only = "\n\n".join(parts)
        fallback_title = args.title
        if not fallback_title and (story_dir / "title.txt").exists():
            t_txt = (story_dir / "title.txt").read_text(encoding="utf-8").strip()
            if t_txt and t_txt.upper() != "UNTITLED STORY":
                fallback_title = t_txt
        clean_title, full_body = extract_title_and_body(body_only, explicit_title=fallback_title)
        chapter_count = len(chapter_files)

    full_with_title = f"{clean_title}\n\n{full_body}"
    (story_dir / "title.txt").write_text(clean_title, encoding="utf-8")
    (story_dir / "full_story.txt").write_text(full_with_title, encoding="utf-8")

    md_output = f"# **{clean_title}**\n\n```text\n{full_body}\n```\n"
    (story_dir / "full_story_output.md").write_text(md_output, encoding="utf-8")

    with manifest_lock(runs_dir):
        latest_m = load_manifest(runs_dir)
        for s in latest_m["stories"]:
            if s["story_id"] == args.story_id:
                s["title"] = clean_title
                s["step"] = "story_assembled"
                break
        save_manifest(runs_dir, latest_m)

    state_path = story_dir / "state.json"
    if state_path.exists():
        state = json.loads(state_path.read_text(encoding="utf-8"))
        state["title"] = clean_title
        state["step"] = "story_assembled"
        state["updated_at"] = now_iso()
        state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

    asm_payload = {
        "ok": True,
        "story_id": args.story_id,
        "title": clean_title,
        "chapters": chapter_count,
        "total_words": len(full_body.split()),
        "full_story_path": str(story_dir / "full_story.txt"),
    }
    if getattr(args, "compact", False):
        print(json.dumps(asm_payload, ensure_ascii=False, separators=(",", ":")))
    else:
        print(json.dumps(asm_payload, ensure_ascii=False, indent=2))
    return 0


def cmd_complete_part1(args: argparse.Namespace) -> int:
    """Export hook.txt, <TITLE>.txt (with title on line 1), empty link.txt, imagine/Script 01..10.png, rename -part 1, and update Sheet Part 1."""
    cfg = load_config()
    export_cfg = cfg.get("export", {})
    data_subdir = str(export_cfg.get("data_subdir", "DATA"))
    runs_dir = get_runs_dir(cfg)
    manifest = load_manifest(runs_dir)

    entry = next((s for s in manifest["stories"] if s["story_id"] == args.story_id), None)
    if not entry:
        print(json.dumps({"error": f"Unknown story_id: {args.story_id}"}))
        return 1

    story_dir = resolve_story_dir(cfg, runs_dir, args.story_id, manifest)
    state_path = story_dir / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))

    hook_path = story_dir / "hook.txt"
    full_path = story_dir / "full_story.txt"
    if not hook_path.exists() or not full_path.exists():
        print(json.dumps({"error": "Missing hook.txt or full_story.txt before completing Part 1."}))
        return 1

    missing_imgs = [f"{i:02d}" for i in range(1, 11) if not (story_dir / "images" / f"frame_{i:02d}.png").exists()]
    if missing_imgs:
        print(json.dumps({"error": "Missing Frame-0 images", "missing_frames": missing_imgs}))
        return 1

    title_path = story_dir / "title.txt"
    raw_title = (
        title_path.read_text(encoding="utf-8").strip()
        if title_path.exists()
        else str(state.get("title") or entry.get("title") or "")
    )
    raw_full = full_path.read_text(encoding="utf-8").strip()
    clean_title, body_only = extract_title_and_body(raw_full, explicit_title=raw_title or None)
    full_with_title = f"{clean_title}\n\n{body_only}"
    names = resolve_export_text_filenames(args.story_id, title=clean_title, cfg=cfg)
    hook_filename = names["hook"]
    full_filename = names["story"]
    link_filename = names["link"]

    raw_export = state.get("export_dir") or entry.get("export_dir")
    export_dir = (
        Path(raw_export)
        if raw_export
        else create_story_export_dir(
            cfg,
            story_id=args.story_id,
            hook_number=state.get("sheet_number") or entry.get("sheet_number") or state.get("row_index"),
        )
    )
    export_dir.mkdir(parents=True, exist_ok=True)

    shutil.copy2(hook_path, export_dir / hook_filename)
    legacy_hook = export_dir / "hook.txt"
    if legacy_hook.exists() and legacy_hook.name.lower() != hook_filename.lower():
        legacy_hook.unlink()

    (export_dir / full_filename).write_text(full_with_title, encoding="utf-8")
    for legacy_name in ("full.txt", f"{sanitize_filename(clean_title)}.txt"):
        legacy_full = export_dir / legacy_name
        if legacy_full.exists() and legacy_full.name.lower() != full_filename.lower():
            legacy_full.unlink()

    link_file = export_dir / link_filename
    legacy_link = export_dir / "link.txt"
    if not link_file.exists():
        if legacy_link.exists() and legacy_link.name.lower() != link_filename.lower():
            link_file.write_text(legacy_link.read_text(encoding="utf-8"), encoding="utf-8")
            legacy_link.unlink()
        else:
            link_file.write_text("", encoding="utf-8")
    elif legacy_link.exists() and legacy_link.name.lower() != link_filename.lower():
        legacy_link.unlink()

    sync_images_to_export(cfg, story_dir, export_dir)

    part1_suffix = str(export_cfg.get("part1_suffix", "-part 1"))
    part2_suffix = str(export_cfg.get("part2_suffix", "-part 2"))
    rename_warning = None
    if not export_dir.name.endswith(part1_suffix) and not export_dir.name.endswith(part2_suffix):
        renamed_dir = export_dir.parent / f"{export_dir.name}{part1_suffix}"
        export_dir, rename_warning = safe_rename_dir(export_dir, renamed_dir)
        if rename_warning:
            state["pending_rename"] = str(renamed_dir)
            entry["pending_rename"] = str(renamed_dir)
        else:
            state.pop("pending_rename", None)
            entry.pop("pending_rename", None)

    # Re-resolve DATA path inside the renamed folder before writing state.json
    story_dir = export_dir / data_subdir
    state_path = story_dir / "state.json"
    if state_path.exists():
        # Reload latest state so concurrent video updates (videos/video_files/video_durations) are never clobbered.
        latest_state = json.loads(state_path.read_text(encoding="utf-8"))
        for k in ("videos", "video_files", "video_durations", "video_events", "video_status", "video_mode", "active_model", "last_priority_check_at", "errors"):
            if k in latest_state:
                state[k] = latest_state[k]
    entry["export_dir"] = str(export_dir)
    entry["data_dir"] = str(story_dir)
    entry["content_status"] = "done"
    entry["step"] = "part1_done"
    state["export_dir"] = str(export_dir)
    state["data_dir"] = str(story_dir)
    state["content_status"] = "done"
    state["step"] = "part1_done"

    sheet_update = None
    spreadsheet_id = state.get("spreadsheet_id") or cfg.get("sheet", {}).get("spreadsheet_id")
    sheet_name = state.get("sheet_name") or cfg.get("sheet", {}).get("sheet_name", "Content AI")
    row_index = state.get("row_index") or entry.get("row_index")
    used_time = state.get("used_time") if state.get("used_time") is not None else entry.get("used_time")
    if spreadsheet_id and row_index and used_time is not None:
        sheet_update = gsheets_write_cell(spreadsheet_id, sheet_name, f"D{row_index}", str(used_time))

    state["updated_at"] = now_iso()
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    with manifest_lock(runs_dir):
        latest_m = load_manifest(runs_dir)
        latest_entry = next((s for s in latest_m["stories"] if s["story_id"] == args.story_id), None)
        if latest_entry:
            latest_entry["export_dir"] = str(export_dir)
            latest_entry["data_dir"] = str(story_dir)
            latest_entry["content_status"] = "done"
            latest_entry["step"] = "part1_done"
            latest_entry.pop("pending_rename", None)
            if rename_warning:
                latest_entry["pending_rename"] = entry.get("pending_rename")
        save_manifest(runs_dir, latest_m)

    p1_payload = {
        "ok": True,
        "story_id": args.story_id,
        "export_dir": str(export_dir),
        "used_time": used_time,
        "sheet_update": sheet_update,
        "rename_warning": rename_warning,
    }
    if getattr(args, "compact", False):
        print(json.dumps(p1_payload, ensure_ascii=False, separators=(",", ":")))
    else:
        print(json.dumps(p1_payload, ensure_ascii=False, indent=2))
    return 0


def _extract_fenced_after_heading(md_text: str, heading_pattern: str) -> str:
    """Extract the first ```text ... ``` fenced code block following a Markdown heading."""
    m_head = re.search(heading_pattern, md_text, flags=re.IGNORECASE | re.MULTILINE)
    if not m_head:
        raise ValueError(f"Heading matching '{heading_pattern}' not found in prompt reference.")
    rest = md_text[m_head.end() :]
    m_block = re.search(r"```(?:text)?\s*\r?\n(.*?)\r?\n```", rest, flags=re.DOTALL)
    if not m_block:
        raise ValueError(f"No fenced code block found after '{heading_pattern}'.")
    return m_block.group(1).strip()


def cmd_prepare_browser_prompts(args: argparse.Namespace) -> int:
    """Stage verbatim ready-to-paste ChatGPT prompts in browser_sandbox/references/."""
    cfg = load_config()
    runs_dir = get_runs_dir(cfg)
    manifest = load_manifest(runs_dir)
    story_dir = resolve_story_dir(cfg, runs_dir, args.story_id, manifest)
    ref_dir = Path(args.sandbox_ref_dir)
    ref_dir.mkdir(parents=True, exist_ok=True)

    refs_root = SKILL_DIR / "references"
    hook_novel_md = (refs_root / "prompt_story_and_hook.md").read_text(encoding="utf-8")
    mode = str(args.mode or cfg.get("topai", {}).get("default_mode", "15s")).lower()
    vid_md_name = "prompt_video_20s.md" if mode == "20s" else "prompt_video_15s.md"
    vid_md = (refs_root / vid_md_name).read_text(encoding="utf-8")

    staged: dict[str, str] = {}
    opening_path = story_dir / "opening.txt"
    if opening_path.exists():
        hook_tpl = _extract_fenced_after_heading(hook_novel_md, r"^##\s+Stage 1:")
        hook_prompt = hook_tpl.replace("<PASTE OPENING TEXT HERE>", opening_path.read_text(encoding="utf-8").strip())
        out_hook = ref_dir / f"{args.story_id}_hook_prompt.txt"
        out_hook.write_text(hook_prompt, encoding="utf-8")
        staged["hook_prompt"] = str(out_hook)

    turn2_tpl = _extract_fenced_after_heading(hook_novel_md, r"^###\s+Turn 2\+")
    out_t2 = ref_dir / f"{args.story_id}_novel_turn2_prompt.txt"
    out_t2.write_text(turn2_tpl, encoding="utf-8")
    staged["novel_turn2_prompt"] = str(out_t2)

    hook_path = story_dir / "hook.txt"
    if hook_path.exists():
        hook_txt = hook_path.read_text(encoding="utf-8").strip()
        scripts_tpl = _extract_fenced_after_heading(vid_md, r"^##\s+ChatGPT.*Prompt Template")
        scripts_prompt = scripts_tpl.replace("<PASTE HOOK HERE>", hook_txt)
        out_scripts = ref_dir / f"{args.story_id}_scripts_prompt.txt"
        out_scripts.write_text(scripts_prompt, encoding="utf-8")
        staged["scripts_prompt"] = str(out_scripts)

        turn1_tpl = _extract_fenced_after_heading(hook_novel_md, r"^###\s+Turn 1")
        turn1_prompt = turn1_tpl.replace("<PASTE REWRITTEN HOOK HERE>", hook_txt)
        out_t1 = ref_dir / f"{args.story_id}_novel_turn1_prompt.txt"
        out_t1.write_text(turn1_prompt, encoding="utf-8")
        staged["novel_turn1_prompt"] = str(out_t1)

    print(json.dumps({"ok": True, "story_id": args.story_id, "mode": mode, "files": staged}, ensure_ascii=False))
    return 0


def _read_browser_payload(path: Path) -> Any:
    raw = path.read_text(encoding="utf-8").strip()
    if path.suffix.lower() == ".json":
        obj = json.loads(raw)
        return obj.get("value", obj) if isinstance(obj, dict) else obj
    return raw


def _collect_strings_from_payload(val: Any) -> list[str]:
    if isinstance(val, str):
        return [val] if val.strip() else []
    if isinstance(val, list):
        out: list[str] = []
        for item in val:
            out.extend(_collect_strings_from_payload(item))
        return out
    if isinstance(val, dict):
        for k, v in val.items():
            if str(k).lower().startswith("script") and isinstance(v, list):
                return [str(x) for x in v if str(x).strip()]
        for k in ("codeInnerText", "content", "text", "hook"):
            if k in val and isinstance(val[k], str) and val[k].strip():
                return [val[k]]
    return []


def _run_validator_cmd(args_list: list[str]) -> tuple[bool, dict[str, Any]]:
    py_exe = str(Path(sys.executable))
    val_script = str(Path(__file__).resolve().parent / "validators.py")
    proc = subprocess.run([py_exe, val_script, *args_list], capture_output=True, text=True, encoding="utf-8")
    try:
        data = json.loads(proc.stdout.strip() or "{}")
    except Exception:
        data = {"ok": False, "stdout": proc.stdout, "stderr": proc.stderr}
    return proc.returncode == 0 and bool(data.get("ok")), data


def cmd_import_browser_outputs(args: argparse.Namespace) -> int:
    """Import hook, 10 scripts, or novel chapters from sandbox JSON/TXT files with strict validation."""
    cfg = load_config()
    runs_dir = get_runs_dir(cfg)
    manifest = load_manifest(runs_dir)
    story_dir = resolve_story_dir(cfg, runs_dir, args.story_id, manifest)
    mode = str(args.mode or cfg.get("topai", {}).get("default_mode", "15s")).lower()

    paths = [Path(p) for p in args.files]
    missing = [str(p) for p in paths if not p.exists()]
    if missing:
        print(json.dumps({"ok": False, "error": "Missing input files", "missing": missing}, ensure_ascii=False))
        return 1

    if args.kind == "hook":
        texts: list[str] = []
        for p in paths:
            texts.extend(_collect_strings_from_payload(_read_browser_payload(p)))
        joined = "\n\n".join(t.strip() for t in texts if t.strip()).strip()
        joined = re.sub(r"^```(?:text)?\s*\r?\n", "", joined)
        joined = re.sub(r"\r?\n```\s*$", "", joined).strip()
        hook_path = story_dir / "hook.txt"
        hook_path.write_text(joined, encoding="utf-8")
        ok, vdata = _run_validator_cmd(["validate-hook", str(hook_path)])
        print(json.dumps({"ok": ok, "kind": "hook", "path": str(hook_path), "validation": vdata}, ensure_ascii=False))
        return 0 if ok else 1

    if args.kind == "scripts":
        raw_blocks: list[str] = []
        for p in paths:
            for item in _collect_strings_from_payload(_read_browser_payload(p)):
                clean = re.sub(r"^```(?:text)?\s*\r?\n", "", item.strip())
                clean = re.sub(r"\r?\n```\s*$", "", clean).strip()
                splits = re.split(r"(?m)(?=^SCRIPT\s+\d{1,2}\b)", clean)
                for sp in splits:
                    if sp.strip():
                        raw_blocks.append(sp.strip())

        by_idx: dict[str, str] = {}
        for blk in raw_blocks:
            m = re.match(r"^SCRIPT\s+(\d{1,2})\b", blk, flags=re.IGNORECASE)
            if m:
                by_idx[f"{int(m.group(1)):02d}"] = blk

        missing_idx = [f"{i:02d}" for i in range(1, 11) if f"{i:02d}" not in by_idx]
        if missing_idx:
            print(json.dumps({"ok": False, "kind": "scripts", "error": "Missing scripts", "missing": missing_idx}, ensure_ascii=False))
            return 1

        scripts_dir = story_dir / "scripts"
        scripts_dir.mkdir(parents=True, exist_ok=True)
        for i in range(1, 11):
            idx = f"{i:02d}"
            (scripts_dir / f"script_{idx}.txt").write_text(by_idx[idx], encoding="utf-8")

        ok, vdata = _run_validator_cmd(["validate-scripts", str(scripts_dir), "--mode", mode])
        compact_scores = [
            {"script": s.get("script"), "ok": s.get("ok"), "words": s.get("spoken_words"), "issues": s.get("issues")}
            for s in vdata.get("scripts", [])
        ]
        print(json.dumps({"ok": ok, "kind": "scripts", "mode": mode, "scripts": compact_scores}, ensure_ascii=False))
        return 0 if ok else 1

    # kind == "novel": stitch chunks/turns cleanly and enforce strict chapter count, word floor, and THE END
    title_line = ""
    buf = ""
    for p in paths:
        val = _read_browser_payload(p)
        if isinstance(val, dict) and not title_line and val.get("titleOutsideCodeBlock"):
            title_line = str(val["titleOutsideCodeBlock"]).strip()
        piece = "".join(_collect_strings_from_payload(val))
        if not piece:
            continue
        is_continuation = isinstance(val, dict) and int(val.get("start", 0) or 0) > 0
        if not buf:
            buf = piece
        elif is_continuation:
            buf += piece
        else:
            buf = buf.rstrip() + "\n\n" + piece.lstrip()

    buf = buf.strip()
    if title_line and not buf.startswith("#"):
        buf = f"{title_line}\n\n{buf}"

    clean_title, body_only = extract_title_and_body(buf)
    raw_no_end_fix = buf
    if not raw_no_end_fix.rstrip().endswith("THE END"):
        print(json.dumps({"ok": False, "kind": "novel", "error": "Novel does not end with 'THE END'."}, ensure_ascii=False))
        return 1

    chapters = [c.strip() for c in re.split(r"(?m)(?=^CHAPTER\s+\d+:)", body_only) if c.strip()]
    val_cfg = cfg.get("validation", {})
    min_ch = int(val_cfg.get("min_chapters", 6))
    max_ch = int(val_cfg.get("max_chapters", 9))
    issues: list[str] = []
    ch_stats: list[dict[str, Any]] = []
    if not (min_ch <= len(chapters) <= max_ch):
        issues.append(f"Chapter count {len(chapters)} outside [{min_ch}, {max_ch}].")

    for expected_num, ch_txt in enumerate(chapters, 1):
        first_ln = ch_txt.splitlines()[0].strip() if ch_txt.splitlines() else ""
        words = len(ch_txt.split())
        ch_stats.append({"chapter": expected_num, "header": first_ln, "words": words})
        if not first_ln.startswith(f"CHAPTER {expected_num}:"):
            issues.append(f"Expected CHAPTER {expected_num}:..., got '{first_ln}'.")
        if words < 1800:
            issues.append(f"Chapter {expected_num} too short ({words} words < 1800).")

    if issues:
        print(json.dumps({"ok": False, "kind": "novel", "title": clean_title, "issues": issues, "chapters": ch_stats}, ensure_ascii=False))
        return 1

    ch_dir = story_dir / "chapters"
    ch_dir.mkdir(parents=True, exist_ok=True)
    for old_f in ch_dir.glob("chapter_*.txt"):
        old_f.unlink()
    for i in range(0, len(chapters), 2):
        pair = chapters[i : i + 2]
        n1 = i + 1
        n2 = i + len(pair)
        fname = f"chapter_{n1:02d}_{n2:02d}.txt" if len(pair) == 2 else f"chapter_{n1:02d}.txt"
        content = "\n\n".join(pair)
        if i == 0:
            content = f"# **{clean_title}**\n\n{content}"
        (ch_dir / fname).write_text(content, encoding="utf-8")

    print(
        json.dumps(
            {
                "ok": True,
                "kind": "novel",
                "title": clean_title,
                "total_chapters": len(chapters),
                "total_words": len(body_only.split()),
                "chapters": ch_stats,
            },
            ensure_ascii=False,
        )
    )
    return 0


def cmd_publish_part1(args: argparse.Namespace) -> int:
    """Idempotently assemble story, finalize Part 1 (-part 1 + Sheet D), and publish to CMS."""
    cfg = load_config()
    runs_dir = get_runs_dir(cfg)
    manifest = load_manifest(runs_dir)
    story_dir = resolve_story_dir(cfg, runs_dir, args.story_id, manifest)
    state_path = story_dir / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}

    if not (story_dir / "full_story.txt").exists():
        asm_rc = cmd_assemble_story(argparse.Namespace(story_id=args.story_id, title=None, raw_file=None, compact=True))
        if asm_rc != 0:
            return asm_rc

    manifest = load_manifest(runs_dir)
    story_dir = resolve_story_dir(cfg, runs_dir, args.story_id, manifest)
    state = json.loads((story_dir / "state.json").read_text(encoding="utf-8"))
    if state.get("content_status") != "done":
        p1_rc = cmd_complete_part1(argparse.Namespace(story_id=args.story_id, compact=True))
        if p1_rc != 0:
            return p1_rc

    manifest = load_manifest(runs_dir)
    export_dir = resolve_export_dir(cfg, runs_dir, args.story_id, manifest)
    py_exe = str(Path(sys.executable))
    cms_script = str(Path(__file__).resolve().parent / "cms_publisher.py")
    cms_cmd = [py_exe, cms_script, "--story-id", args.story_id]
    if getattr(args, "skip_image", False):
        cms_cmd.append("--skip-image")

    proc = subprocess.run(cms_cmd, capture_output=True, text=True, encoding="utf-8")
    link_name = resolve_export_text_filenames(args.story_id, cfg=cfg)["link"]
    link_file = (export_dir / link_name) if export_dir else None
    if link_file is not None and not link_file.exists() and (export_dir / "link.txt").exists():
        link_file = export_dir / "link.txt"
    link_text = link_file.read_text(encoding="utf-8").strip() if (link_file and link_file.exists()) else ""
    url_ok = "http" in link_text

    if proc.returncode != 0 or not url_ok:
        print(
            json.dumps(
                {
                    "ok": False,
                    "story_id": args.story_id,
                    "cms_returncode": proc.returncode,
                    "stdout": proc.stdout,
                    "stderr": proc.stderr,
                    "link_verified": url_ok,
                },
                ensure_ascii=False,
            )
        )
        return 1

    part2_result = None
    latest_story_dir = resolve_story_dir(cfg, runs_dir, args.story_id)
    latest_state = json.loads((latest_story_dir / "state.json").read_text(encoding="utf-8"))
    if latest_state.get("video_status") == "done":
        import topai_api as ta  # noqa: E402
        part2_result = ta.update_story_video_progress(cfg, runs_dir, args.story_id)

    print(
        json.dumps(
            {
                "ok": True,
                "story_id": args.story_id,
                "export_dir": str(part2_result.get("export_dir") if part2_result else export_dir),
                "link_file": str(link_file),
                "cms_output": proc.stdout.strip(),
                "part2_finalized": part2_result,
            },
            ensure_ascii=False,
        )
    )
    return 0


def detect_story_sheet_risks(
    story_dir: Path,
    state: dict[str, Any],
    val_sum: dict[str, Any],
    audit_obj: dict[str, Any],
) -> list[str]:
    """Detect review-worthy visual/pacing/audit risks so batch runs can flag row with 'X' on Google Sheet."""
    risks: list[str] = []

    h_val = val_sum.get("hook_validation") or {}
    if h_val and not h_val.get("ok"):
        risks.append("hook_fail")

    s_val = val_sum.get("scripts_validation") or {}
    if s_val and not s_val.get("ok"):
        risks.append("scripts_fail")

    if "images_ok" in val_sum and not val_sum.get("images_ok"):
        risks.append("images_fail")

    verdict = str((audit_obj or {}).get("verdict") or "").upper()
    if verdict == "FAIL":
        risks.append("audit_check")

    # 1) Senior character (55+) in blueprint + hook whose elderly age guard never fired in Frame-0 prompts
    bp_path = story_dir / "blueprint.json"
    hook_path = story_dir / "hook.txt"
    ip_path = story_dir / "scripts" / "topai_image_prompts.json"
    if bp_path.exists() and ip_path.exists():
        try:
            bp = json.loads(bp_path.read_text(encoding="utf-8"))
            hook_low = hook_path.read_text(encoding="utf-8").lower() if hook_path.exists() else ""
            ip_blob = ip_path.read_text(encoding="utf-8").lower()
            scripts_blob = ""
            for si in range(1, 11):
                sp_p = story_dir / "scripts" / f"script_{si:02d}.txt"
                if sp_p.exists():
                    scripts_blob += "\n" + sp_p.read_text(encoding="utf-8", errors="replace").lower()
            ctx_low = hook_low + "\n" + scripts_blob
            senior_missing = False
            for ch in bp.get("characters", []) or []:
                if not isinstance(ch, dict):
                    continue
                age_raw = str(ch.get("age") or "").lower()
                if any(t in age_raw for t in ("at death", "deceased", "passed away", "late ")):
                    continue
                age_m = re.search(r"\d+", age_raw)
                age_num = int(age_m.group(0)) if age_m else None
                role_low = str(ch.get("role") or "").lower()
                if any(t in role_low for t in ("deceased", "late mother", "late father", "late grandfather", "late grandmother")):
                    continue
                # Exclude job-title "senior" (e.g., "senior events director"); require explicit elderly role or age >= 55.
                is_sen = (age_num is not None and age_num >= 55) or any(
                    t in role_low for t in ("grandma", "grandmother", "grandpa", "grandfather", "elderly", "senior citizen", "mother-in-law", "father-in-law")
                )
                if not is_sen:
                    continue
                first_tok = str(ch.get("name") or "").split()[0].lower() if ch.get("name") else ""
                role_cues = [
                    (["chief executive officer", "ceo"], ["ceo", "chief executive"]),
                    (["boss", "employer", "director"], ["boss", "director"]),
                    (["grandma", "grandmother", "nana"], ["grandma", "grandmother", "nana"]),
                    (["grandpa", "grandfather"], ["grandpa", "grandfather"]),
                    (["mother-in-law"], ["mother-in-law"]),
                    (["father-in-law"], ["father-in-law"]),
                    (["father", "dad"], ["father", "dad"]),
                    (["mother", "mom"], ["mother", "mom"]),
                ]
                role_matched = any(
                    any(rt in role_low for rt in r_toks) and any(re.search(rf"\b{re.escape(ht)}\b", ctx_low) for ht in h_toks)
                    for r_toks, h_toks in role_cues
                )
                appears_in_scene = bool(first_tok and re.search(rf"\b{re.escape(first_tok)}\b", ctx_low)) or role_matched
                if appears_in_scene and "elderly / senior characters" not in ip_blob:
                    senior_missing = True
                    break
            if not senior_missing and re.search(r"\b(?:[5-9]\d-year-old|elderly|aging)\b", hook_low) and "elderly / senior characters" not in ip_blob:
                senior_missing = True
            if senior_missing:
                risks.append("senior_age")
        except Exception:
            pass

    # 2) Per-script video pacing & motion risks (movement/back-turning, spoken words >= 38, covert spy proximity)
    # Note: Empirically calibrated over 1,288 MP4s (2026-12-27):
    # - thoai 33-37w ~= baseline (4-10% tail cut) vs >=38w = 24.3% (3x risk).
    # - do_tay_cuoi_clip had 4.2% static tail / 0% confirmed defect -> dropped from X flag.
    # - spy_proximity hit 42/130 stories (32%) and caused real unnatural proximity (e.g. story 120, 127).
    move_ids: list[str] = []
    long_word_ids: list[str] = []
    spy_ids: list[str] = []
    scripts_dir = story_dir / "scripts"
    move_re = re.compile(
        r"\b(?:steps?\s+into|walks?\s+(?:into|across|toward|away|past|out)|turns?\s+(?:away|around|her\s+back|his\s+back)|crosses?\s+the\s+(?:room|kitchen|hall|floor))\b",
        re.IGNORECASE,
    )
    spy_re = re.compile(
        r"\b(?:balcony|distant\s+(?:balcony|house|window|figure)|watching\s+from|watches?\s+from|through\s+the\s+(?:crack|half-closed\s+door)|peeks?|self-directed|roadside\s+mailboxes)\b",
        re.IGNORECASE,
    )

    for i in range(1, 11):
        idx = f"{i:02d}"
        sp = scripts_dir / f"script_{idx}.txt"
        if not sp.exists():
            continue
        txt = sp.read_text(encoding="utf-8", errors="replace").replace("“", '"').replace("”", '"')
        non_spoken = re.sub(r'"[^"]*"', " ", txt)
        if move_re.search(non_spoken):
            move_ids.append(idx)
        quotes = re.findall(r'"([^"]+)"', txt)
        spoken_words = sum(len(re.findall(r"\b[\w'’-]+\b", q)) for q in quotes)
        if spoken_words >= 38:
            long_word_ids.append(idx)
        if spy_re.search(non_spoken):
            spy_ids.append(idx)

    if spy_ids:
        risks.append(f"spy_proximity({'+'.join(spy_ids)})")
    if move_ids:
        risks.append(f"quay_lung_di_chuyen({'+'.join(move_ids)})")
    if long_word_ids:
        risks.append(f"thoai>=38tu({'+'.join(long_word_ids)})")

    vmap = state.get("videos") or {}
    if vmap and any(v == "failed" for v in vmap.values()):
        bad_v = [f"{i:02d}" for i in range(1, 11) if vmap.get(f"{i:02d}") == "failed"]
        risks.append(f"video_fail({'+'.join(bad_v)})")

    return risks


def write_story_check_report(
    cfg: dict[str, Any],
    runs_dir: Path,
    story_id: str,
    manifest: dict[str, Any] | None = None,
) -> Path | None:
    """Compile Part 1 validation/audit findings and Part 2 video events/errors into <export_dir>/check.txt."""
    m = manifest if manifest is not None else load_manifest(runs_dir)
    story_dir = resolve_story_dir(cfg, runs_dir, story_id, m)
    export_dir = resolve_export_dir(cfg, runs_dir, story_id, m)
    if not story_dir.exists() and export_dir is None:
        return None

    state_path = story_dir / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
    val_path = story_dir / "validation_summary.json"
    val_sum = json.loads(val_path.read_text(encoding="utf-8")) if val_path.exists() else {}
    audit_path = story_dir / "logic_audit.json"
    audit_data = json.loads(audit_path.read_text(encoding="utf-8")) if audit_path.exists() else {}

    title = state.get("title") or "UNTITLED STORY"
    check_filename = str(cfg.get("export", {}).get("check_filename", "check.txt"))

    lines: list[str] = [
        f"CHECK REPORT — {story_id} | {title}",
        f"Updated: {now_iso()}",
        "=" * 72,
        "",
    ]

    # [1] Hook
    lines.append("[1] HOOK VALIDATION")
    h_val = val_sum.get("hook_validation") or {}
    if not h_val:
        lines.append("- Chưa có dữ liệu validation hook.")
    else:
        h_issues = h_val.get("issues") or []
        lines.append(
            f"- Status: {'PASS' if h_val.get('ok') else 'FAIL'} | Words: {h_val.get('words')} | Paragraphs: {h_val.get('paragraphs')} | CTA: {h_val.get('has_cta')}"
        )
        for iss in h_issues:
            lines.append(f"  * ERROR: {iss}")
        for lp in h_val.get("long_paragraphs") or []:
            lines.append(f"  * Line {lp.get('line')} ({lp.get('sentences')} sentences): {lp.get('preview')}")
    lines.append("")

    # [2] Scripts
    lines.append("[2] VIDEO SCRIPTS VALIDATION")
    s_val = val_sum.get("scripts_validation") or {}
    if not s_val:
        lines.append("- Chưa có dữ liệu validation scripts.")
    else:
        lines.append(f"- Overall: {'PASS' if s_val.get('ok') else 'FAIL'}")
        if s_val.get("cliffhanger_mismatch"):
            lines.append(f"  * CLIFFHANGER MISMATCH: {json.dumps(s_val['cliffhanger_mismatch'], ensure_ascii=False)}")
        bad_scripts = [s for s in (s_val.get("scripts") or s_val.get("issues") or []) if s.get("issues")]
        if not bad_scripts and s_val.get("ok"):
            lines.append("- 10/10 scripts PASS.")
        for s in bad_scripts:
            sc_id = s.get("script")
            w_cnt = s.get("words") if s.get("words") is not None else s.get("spoken_words")
            lines.append(f"  * Script {sc_id} (spoken_words={w_cnt}):")
            for iss in s.get("issues") or []:
                lines.append(f"    - {iss}")
    lines.append("")

    # [3] Images
    lines.append("[3] FRAME-0 IMAGES VALIDATION")
    if "images_ok" not in val_sum:
        lines.append("- Chưa có dữ liệu validation ảnh.")
    else:
        img_issues = val_sum.get("images_issues") or []
        lines.append(f"- Status: {'PASS' if val_sum.get('images_ok') else 'FAIL'} | Remaining issues: {img_issues or 'None'}")
    lines.append("")

    # [4] Novel Chapters
    lines.append("[4] NOVEL CHAPTERS WORD COUNT")
    ch_stats = val_sum.get("novel_chapter_stats") or []
    ch_warns = val_sum.get("novel_word_warnings") or []
    if not ch_stats:
        lines.append("- Chưa có dữ liệu kiểm tra số từ chương.")
    else:
        for ch in ch_stats:
            flag = "OK" if ch.get("within_target") else "OUT_OF_TARGET"
            lines.append(f"- {ch.get('header')}: {ch.get('words')} words [{flag}]")
        for w in ch_warns:
            lines.append(f"  * WARNING: {w}")
    lines.append("")

    # [5] Logic Audit
    lines.append("[5] LOGIC & CONTINUITY AUDIT")
    audit_obj = audit_data.get("audit") or val_sum.get("logic_audit") or {}
    if not audit_obj:
        lines.append("- Chưa có kết quả logic audit.")
    else:
        lines.append(f"- Verdict: {audit_obj.get('verdict')} | Ending resolved: {audit_obj.get('ending_resolved')}")
        if audit_obj.get("summary"):
            lines.append(f"- Summary: {audit_obj.get('summary')}")
        issues = audit_obj.get("issues") or []
        if not issues:
            lines.append("- Issues: None")
        for iss in issues:
            lines.append(
                f"  * [{iss.get('severity', 'unknown')}] {iss.get('chapter', '?')} ({iss.get('category', '')}): {iss.get('description', '')}"
            )
    lines.append("")

    # [6] Video Generation
    lines.append("[6] VIDEO GENERATION CHECK")
    vmap = state.get("videos") or {}
    vfiles = state.get("video_files") or {}
    vdurs = state.get("video_durations") or {}
    vevents = state.get("video_events") or []
    verrors = state.get("errors") or []
    if not vmap:
        lines.append("- Chưa chạy tạo video.")
    else:
        done_cnt = sum(1 for i in range(1, 11) if vmap.get(f"{i:02d}") == "done")
        lines.append(f"- Completed: {done_cnt}/10 | Mode: {state.get('video_mode') or '-'}")
        for i in range(1, 11):
            k = f"{i:02d}"
            lines.append(f"  * Video {k}: {vmap.get(k, 'pending')} | file={vfiles.get(k, '-')} | duration={vdurs.get(k, '-')}s")
    if vevents:
        lines.append("- Fallback / Prompt-Adjust Events:")
        for ev in vevents:
            lines.append(f"  * [{ev.get('at', '')}] Video {ev.get('video', '?')}: {ev.get('message', '')}")
    if verrors:
        lines.append("- Errors Recorded:")
        for err in verrors:
            if isinstance(err, dict):
                lines.append(f"  * [{err.get('at', '')}] Video {err.get('video', '-')}: {err.get('message', '')}")
            else:
                lines.append(f"  * {err}")
    lines.append("")

    risks = detect_story_sheet_risks(story_dir, state, val_sum, audit_obj)
    lines.append("[7] RISK FLAGS FOR SHEET REVIEW")
    if not risks:
        lines.append("- Status: CLEAN (no X flag)")
    else:
        lines.append(f"- Flag: X | Risks: {'; '.join(risks)}")
    lines.append("")

    # Sync per-story QA log to dedicated TAB 'Truyện đã tạo' (Content AI cols F/G are now user hook review & notes — never overwrite them)
    if manifest is None and story_dir.exists():
        sp_id = state.get("spreadsheet_id") or cfg.get("sheet", {}).get("spreadsheet_id")
        r_idx = state.get("row_index")
        sig = "; ".join(risks)
        state_dirty = False

        # Auto-log/update row in dedicated TAB 'Truyện đã tạo' (row = story_num + 1)
        log_tab = cfg.get("sheet", {}).get("stories_log_sheet_name")
        m_num = re.search(r"(\d+)$", str(story_id))
        if sp_id and r_idx and log_tab and m_num:
            s_num = int(m_num.group(1))
            log_row = s_num + 1
            err_cat = "; ".join(sorted({rk.split("(")[0] for rk in risks})) if risks else ""
            v_status = str(state.get("video_status") or "pending")
            status_lbl = (
                "CẢNH BÁO - CẦN KIỂM TRA" if risks
                else ("OK (Đã xong 10/10 video)" if v_status == "done" else f"Đang chạy ({v_status})")
            )
            row_vals = [
                str(s_num),
                str(story_id),
                str(title),
                str(state.get("sheet_number") or ""),
                str(r_idx),
                str(export_dir) if export_dir else str(state.get("export_dir") or ""),
                status_lbl,
                err_cat,
                sig,
                "",
            ]
            log_sig = json.dumps(row_vals, ensure_ascii=False)
            if state.get("stories_log_row_sig") != log_sig:
                gsheets_bin = shutil.which("gsheets")
                if gsheets_bin:
                    tmp_ops = story_dir / "_stories_log_ops.json"
                    try:
                        tmp_ops.write_text(
                            json.dumps(
                                [{"op": "write", "range": f"'{log_tab}'!A{log_row}:J{log_row}", "data": [row_vals]}],
                                ensure_ascii=False,
                            ),
                            encoding="utf-8",
                        )
                        proc = subprocess.run(
                            [gsheets_bin, "mutate", "batch", sp_id, "-f", str(tmp_ops)],
                            capture_output=True,
                            text=True,
                            encoding="utf-8",
                        )
                        if proc.returncode == 0:
                            state["stories_log_row_sig"] = log_sig
                            state_dirty = True
                    finally:
                        tmp_ops.unlink(missing_ok=True)
        if state_dirty and state_path.exists():
            state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

    content = "\n".join(lines)
    data_out = story_dir / check_filename
    if story_dir.exists():
        data_out.write_text(content, encoding="utf-8")
    if export_dir is not None and bool(cfg.get("export", {}).get("export_check_to_root", True)):
        export_dir.mkdir(parents=True, exist_ok=True)
        out_path = export_dir / check_filename
        out_path.write_text(content, encoding="utf-8")
        return out_path
    return data_out


def cmd_write_check(args: argparse.Namespace) -> int:
    cfg = load_config()
    runs_dir = get_runs_dir(cfg)
    out_path = write_story_check_report(cfg, runs_dir, args.story_id)
    print(json.dumps({"ok": out_path is not None, "story_id": args.story_id, "check_file": str(out_path) if out_path else None}, ensure_ascii=False))
    return 0 if out_path is not None else 1


def cmd_write_link(args: argparse.Namespace) -> int:
    cfg = load_config()
    runs_dir = get_runs_dir(cfg)
    result = record_story_link(cfg, runs_dir, args.story_id, args.url)
    print(json.dumps(result, ensure_ascii=False))
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    cfg = load_config()
    runs_dir = get_runs_dir(cfg)
    manifest = load_manifest(runs_dir)
    md_path, csv_path = export_progress_reports(runs_dir, manifest)

    content_counts: dict[str, int] = {}
    video_counts: dict[str, int] = {}
    items: list[dict[str, Any]] = []
    for s in manifest["stories"]:
        cs = s.get("content_status") or s.get("status") or "pending"
        vs = s.get("video_status") or "pending"
        content_counts[cs] = content_counts.get(cs, 0) + 1
        video_counts[vs] = video_counts.get(vs, 0) + 1

        story_dir = resolve_story_dir(cfg, runs_dir, s["story_id"], manifest)
        state_path = story_dir / "state.json"
        v_done = 0
        if state_path.exists():
            st = json.loads(state_path.read_text(encoding="utf-8"))
            v_done = sum(1 for v in st.get("videos", {}).values() if v == "done")
        items.append(
            {
                "story_id": s["story_id"],
                "row": s.get("row_index"),
                "used_time": s.get("used_time"),
                "title": s.get("title"),
                "part1": cs,
                "part2": vs,
                "videos": f"{v_done}/10",
                "export_dir": s.get("export_dir"),
            }
        )

    status_payload: dict[str, Any] = {
        "total": len(manifest["stories"]),
        "part1_counts": content_counts,
        "part2_counts": video_counts,
        "progress_md": str(md_path),
        "progress_csv": str(csv_path),
    }
    if not getattr(args, "compact", False):
        status_payload["stories"] = items
        print(json.dumps(status_payload, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(status_payload, ensure_ascii=False, separators=(",", ":")))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Story-to-Video Pipeline Manager (2-Lane Part 1 + Part 2)")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_start = sub.add_parser(
        "start-from-sheet",
        help="Pick random lowest USED TIME hook from Content AI sheet, +1 USED TIME, create VIDEO AI folder",
    )
    p_start.add_argument("--url", default=None)
    p_start.add_argument("--spreadsheet-id", default=None)
    p_start.add_argument("--sheet-name", default=None)
    p_start.add_argument("--gid", default=None)
    p_start.add_argument("--force-new", action="store_true", help="Start a new story even if one Part-1 story is in_progress")
    p_start.add_argument("--row-index", type=int, default=None, help="Optional specific Content AI sheet row index to claim")
    p_start.add_argument("--exclude-ids", default="", help="Comma-separated story_ids to skip when resuming in_progress stories")
    p_start.add_argument("--dry-run", action="store_true", help="Inspect random selection without mutating sheet or disk")
    p_start.add_argument("--compact", action="store_true", help="Print minimal single-line JSON to save agent tokens")
    p_start.set_defaults(func=cmd_start_from_sheet)

    p_p1 = sub.add_parser(
        "complete-part1",
        help="Export hook.txt, full.txt, empty link.txt, imagine/Script 01..10.png, rename -part 1, update Sheet Part 1",
    )
    p_p1.add_argument("--story-id", required=True)
    p_p1.add_argument("--compact", action="store_true", help="Print minimal single-line JSON")
    p_p1.set_defaults(func=cmd_complete_part1)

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

    p_next = sub.add_parser("next", help="Get/resume next story needing Part 1 (content & images)")
    p_next.add_argument("--compact", action="store_true", help="Print minimal single-line JSON")
    p_next.set_defaults(func=cmd_next)

    p_next_c = sub.add_parser("next-content", help="Alias for next (Part 1 lane)")
    p_next_c.add_argument("--compact", action="store_true", help="Print minimal single-line JSON")
    p_next_c.set_defaults(func=cmd_next)

    p_upd = sub.add_parser("update-state", help="Update story state and manifest")
    p_upd.add_argument("--story-id", required=True)
    p_upd.add_argument("--status", choices=["pending", "in_progress", "published", "failed", "done"])
    p_upd.add_argument("--content-status", choices=["pending", "in_progress", "done", "failed"])
    p_upd.add_argument("--video-status-overall", choices=["pending", "in_progress", "partial", "done", "failed"])
    p_upd.add_argument("--export-dir")
    p_upd.add_argument("--step")
    p_upd.add_argument("--title")
    p_upd.add_argument("--active-model")
    p_upd.add_argument("--priority-checked-now", action="store_true")
    p_upd.add_argument("--video-status", nargs="*", help="Pairs like 01:done 02:failed")
    p_upd.add_argument("--error")
    p_upd.add_argument("--compact", action="store_true", help="Print minimal single-line JSON")
    p_upd.set_defaults(func=cmd_update_state)

    p_asm = sub.add_parser("assemble-story", help="Assemble chapters or raw ChatGPT output into full_story.txt")
    p_asm.add_argument("--story-id", required=True)
    p_asm.add_argument("--title", default=None)
    p_asm.add_argument("--raw-file", default=None, help="Optional raw ChatGPT novel output file")
    p_asm.add_argument("--compact", action="store_true", help="Print minimal single-line JSON")
    p_asm.set_defaults(func=cmd_assemble_story)

    p_lnk = sub.add_parser("write-link", help="Save Chapter 1 link to export link.txt and DATA/story_link.txt")
    p_lnk.add_argument("--story-id", required=True)
    p_lnk.add_argument("--url", required=True)
    p_lnk.set_defaults(func=cmd_write_link)

    p_st = sub.add_parser("status", help="Show overall 2-lane pipeline progress and refresh PROGRESS.md/csv")
    p_st.add_argument("--compact", action="store_true", help="Print minimal single-line JSON")
    p_st.set_defaults(func=cmd_status)

    p_prep = sub.add_parser("prepare-browser-prompts", help="Stage verbatim ChatGPT prompts into browser_sandbox/references")
    p_prep.add_argument("--story-id", required=True)
    p_prep.add_argument("--sandbox-ref-dir", required=True)
    p_prep.add_argument("--mode", choices=["15s", "20s"], default=None)
    p_prep.set_defaults(func=cmd_prepare_browser_prompts)

    p_imp = sub.add_parser("import-browser-outputs", help="Import hook, scripts, or novel from sandbox files with strict validation")
    p_imp.add_argument("--story-id", required=True)
    p_imp.add_argument("--kind", choices=["hook", "scripts", "novel"], required=True)
    p_imp.add_argument("--files", nargs="+", required=True)
    p_imp.add_argument("--mode", choices=["15s", "20s"], default=None)
    p_imp.set_defaults(func=cmd_import_browser_outputs)

    p_pub = sub.add_parser("publish-part1", help="Assemble story, complete Part 1 idempotently, and publish to CMS")
    p_pub.add_argument("--story-id", required=True)
    p_pub.add_argument("--skip-image", action="store_true")
    p_pub.set_defaults(func=cmd_publish_part1)

    p_chk = sub.add_parser("write-check", help="Write/update check.txt summarizing caught errors and warnings")
    p_chk.add_argument("--story-id", required=True)
    p_chk.set_defaults(func=cmd_write_check)
    return p


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
