#!/usr/bin/env python3
r"""
Build & maintain the master 2-tab Excel review workbook (EN + VI) at:
    G:\VIDEO AI\TONG_HOP_SCRIPT.xlsx

Each story in G:\VIDEO AI is 1 row containing:
    STT | Story ID | STT Hook | Tên truyện | Tags | Video | Thư mục Video | CMS Link | Hook | Script 01 .. Script 10

- Tab 1: 'EN - Bản gốc'
- Tab 2: 'VI - Tiếng Việt' (cached per-story in DATA/review_vi.json so stories are never re-translated)
- Concurrency-safe & Windows Excel-lock safe (atomic temp file replace + fallback filename if Excel is open).
"""

from __future__ import annotations

import argparse
import concurrent.futures
import glob
import json
import os
import re
import sys
import threading
import time
from pathlib import Path
from typing import Any

import requests
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import pipeline_manager as pm  # noqa: E402
import openai_content as oac  # noqa: E402

_PRINT_LOCK = threading.Lock()


def _log(msg: str) -> None:
    with _PRINT_LOCK:
        print(msg, flush=True)


def _get_openai_settings(cfg: dict[str, Any]) -> tuple[str, list[str], str]:
    oa = cfg.get("openai", {})
    base_url = str(oa.get("base_url") or "https://tuansieure.online/v1").rstrip("/")
    model = str(oa.get("translate_model") or oa.get("novel_model") or oa.get("default_model") or "gpt-6.3-astra").strip()
    try:
        keys = oac.load_api_keys_for_model(model)
    except Exception:
        keys = []
    return base_url, keys, model


def _extract_cms_url(export_dir: Path, st: dict[str, Any]) -> str:
    for lf in export_dir.glob("*.link.txt"):
        txt = lf.read_text(encoding="utf-8", errors="ignore")
        m = re.search(r"https?://\S+", txt)
        if m:
            return m.group(0).strip()
    return str(st.get("story_url") or (st.get("cms") or {}).get("chapter1_url") or "").strip()


def discover_stories(base_dir: Path, story_ids: list[str] | None = None) -> list[dict[str, Any]]:
    """Scan G:\\VIDEO AI for all numbered story folders (and any explicitly requested IDs)."""
    wanted = {s.strip() for s in (story_ids or []) if s.strip()}
    found: dict[tuple[int, int], dict[str, Any]] = {}
    extra: list[dict[str, Any]] = []

    if not base_dir.exists():
        return []

    for entry in sorted(base_dir.iterdir()):
        if not entry.is_dir():
            continue
        name = entry.name
        m = re.match(r"^(\d+)\..*-part\s*[12](-fix)?$", name, re.I)
        if not m and not (wanted and any(w in name for w in wanted)):
            continue

        data_dir = entry / "DATA"
        if not data_dir.exists():
            continue

        st_path = data_dir / "state.json"
        st: dict[str, Any] = {}
        if st_path.exists():
            try:
                st = json.loads(st_path.read_text(encoding="utf-8"))
            except Exception:
                st = {}

        if m:
            s_num = int(m.group(1))
            is_fix = 1 if m.group(2) else 0
            sid = f"story_{s_num:03d}_fix" if is_fix else str(st.get("story_id") or f"story_{s_num:03d}")
        else:
            s_num = 999999
            is_fix = 0
            sid = str(st.get("story_id") or name)

        if wanted and sid not in wanted and str(s_num) not in wanted and name not in wanted:
            continue

        # Read Hook
        hook_path = data_dir / "hook.txt"
        if not hook_path.exists():
            h_cands = list(entry.glob("*.hook.txt"))
            hook_path = h_cands[0] if h_cands else hook_path
        hook_txt = hook_path.read_text(encoding="utf-8", errors="ignore").strip() if hook_path.exists() else ""

        # Read Scripts 01..10
        scripts: dict[str, str] = {}
        sc_dir = data_dir / "scripts"
        for i in range(1, 11):
            k = f"{i:02d}"
            sp = sc_dir / f"script_{k}.txt"
            if not sp.exists():
                sp = data_dir / f"script_{k}.txt"
            scripts[k] = sp.read_text(encoding="utf-8", errors="ignore").strip() if sp.exists() else ""

        # Title
        title = str(st.get("title") or "").strip()
        if not title:
            tp = data_dir / "title.txt"
            if tp.exists():
                title = tp.read_text(encoding="utf-8", errors="ignore").strip()

        tags_raw = st.get("hook_tags") or []
        tags_str = ", ".join(str(t).strip() for t in tags_raw if str(t).strip()) if isinstance(tags_raw, list) else str(tags_raw)
        mp4_count = len(list(entry.glob("*.mp4")))
        cms_url = _extract_cms_url(entry, st)

        # Sync Column C (STT Hook) with folder suffix <N>.<DDMMHHmm>-<hookSTT>-part 1/2
        hook_stt: int | str = ""
        m_hs = re.match(r"^\d+\.\d+-(\d+)-part\s*[12](?:-fix)?$", name, re.I)
        if m_hs:
            hook_stt = int(m_hs.group(1))
        else:
            raw_sn = str(st.get("sheet_number") or "").strip()
            if raw_sn:
                hook_stt = int(raw_sn) if raw_sn.isdigit() else raw_sn

        item = {
            "num": s_num,
            "story_id": sid,
            "hook_stt": hook_stt,
            "row_index": st.get("row_index") or "",
            "title": title,
            "tags": tags_str,
            "mp4_count": mp4_count,
            "export_dir": entry,
            "data_dir": data_dir,
            "cms_url": cms_url,
            "hook": hook_txt,
            "scripts": scripts,
        }
        if m:
            key = (s_num, is_fix)
            prev = found.get(key)
            if prev is None or (entry.name.lower().endswith("-part 2") and not prev["export_dir"].name.lower().endswith("-part 2")):
                found[key] = item
        else:
            extra.append(item)

    result = [found[k] for k in sorted(found.keys())] + extra
    return result


def translate_story_vi(
    item: dict[str, Any],
    base_url: str,
    keys: list[str],
    model: str,
    *,
    force: bool = False,
    key_offset: int = 0,
) -> tuple[str, dict[str, Any]]:
    """Translate 1 story's title + hook + 10 scripts into natural Vietnamese and cache in DATA/review_vi.json."""
    cache_path: Path = item["data_dir"] / "review_vi.json"
    if not force and cache_path.exists():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            if isinstance(cached, dict) and cached.get("scripts") and len(cached["scripts"]) >= 10:
                return "cached", cached
        except Exception:
            pass

    if not keys:
        return "no_key", {}

    payload_obj = {
        "title": item["title"],
        "hook": item["hook"],
        "scripts": item["scripts"],
    }
    sys_msg = (
        "Bạn là biên dịch viên kịch bản phim truyền hình Mỹ chuyên nghiệp (Anh -> Việt).\n"
        "Hãy dịch TOÀN BỘ nội dung JSON đầu vào (title, hook, và toàn bộ scripts '01'..'10') sang Tiếng Việt tự nhiên, "
        "rõ ràng, sát nghĩa để người biên tập dễ đọc đối chiếu với video.\n"
        "QUY TẮC BẮT BUỘC:\n"
        "- Giữ nguyên cấu trúc mốc thời gian (00.00-03.00s, 03.00-06.00s, 06.00-10.00s, 10.00-15.00s), tên riêng nhân vật, và ký hiệu [Tên A] -> [Tên B].\n"
        "- Dịch đầy đủ cả phần SCENE ANCHOR (bối cảnh/vị trí/ánh nhìn), chỉ dẫn diễn xuất, ghi chú giọng nói (giọng NAM/NỮ rõ ràng) và toàn bộ lời thoại trong ngoặc kép.\n"
        "- KHÔNG tóm tắt, KHÔNG bỏ bớt bất kỳ script nào.\n"
        '- Trả về DUY NHẤT 1 đối tượng JSON hợp lệ có đúng các khóa: {"title": "...", "hook": "...", "scripts": {"01": "...", "02": "...", ..., "10": "..."}}.'
    )

    prompt_full = (
        sys_msg
        + "\n\nINPUT JSON:\n```json\n"
        + json.dumps(payload_obj, ensure_ascii=False)
        + "\n```\nTrả về DUY NHẤT JSON hợp lệ (không giải thích thêm)."
    )

    rotated_keys = keys[key_offset % len(keys):] + keys[:key_offset % len(keys)]
    cfg_min = pm.load_config()
    last_err = ""
    for attempt in range(3):
        try:
            _resp_id, txt, _raw = oac.call_responses_api(
                rotated_keys,
                cfg_min,
                prompt_full,
                model=model,
                reasoning_effort="low",
                max_output_tokens=16000,
            )
            txt = str(txt or "").strip()
            txt_clean = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt, flags=re.I | re.S).strip()
            brace_idx = txt_clean.find("{")
            if brace_idx >= 0:
                parsed, _ = json.JSONDecoder().raw_decode(txt_clean[brace_idx:])
            else:
                parsed = json.loads(txt_clean)
            if not isinstance(parsed, dict) or not isinstance(parsed.get("scripts"), dict):
                last_err = "Invalid JSON schema"
                continue
            norm_scripts: dict[str, str] = {}
            for i in range(1, 11):
                k = f"{i:02d}"
                norm_scripts[k] = str(parsed["scripts"].get(k) or parsed["scripts"].get(str(i)) or "").strip()
            result = {
                "story_id": item["story_id"],
                "model": model,
                "title": str(parsed.get("title") or item["title"]).strip(),
                "hook": str(parsed.get("hook") or "").strip(),
                "scripts": norm_scripts,
            }
            tmp = cache_path.with_suffix(".tmp.json")
            tmp.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, cache_path)
            return "translated", result
        except Exception as exc:
            last_err = str(exc)[:180]
            time.sleep(2 * (attempt + 1))

    return f"error:{last_err}", {}


def _sanitize_excel_str(val: Any) -> str:
    s = str(val or "")
    # Strip illegal XML control characters rejected by openpyxl
    s = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", s)
    if len(s) > 32700:
        s = s[:32700] + "\n...[truncated]"
    return s


def write_excel_workbook(stories: list[dict[str, Any]], vi_map: dict[str, dict[str, Any]], out_path: Path) -> Path:
    """Write 2-tab Excel workbook (EN + VI) with compact smooth-scrolling layout and hyperlinks."""
    wb = Workbook()
    ws_en = wb.active
    ws_en.title = "EN - Bản gốc"
    ws_vi = wb.create_sheet(title="VI - Tiếng Việt")

    headers = [
        "STT",
        "Story ID",
        "STT Hook",
        "Tên truyện",
        "Tags",
        "Video",
        "Thư mục Video",
        "CMS Link",
        "Hook",
    ] + [f"Script {i:02d}" for i in range(1, 11)]

    header_fill_en = PatternFill("solid", fgColor="1E3A5F")
    header_fill_vi = PatternFill("solid", fgColor="1B5E20")
    zebra_fill = PatternFill("solid", fgColor="F7FAFC")
    header_font = Font(name="Arial", size=10, bold=True, color="FFFFFF")
    body_font = Font(name="Arial", size=9.5, color="111827")
    bold_font = Font(name="Arial", size=9.5, bold=True, color="111827")
    link_font = Font(name="Arial", size=9.5, color="1D4ED8", underline="single")
    thin = Side(border_style="thin", color="D1D5DB")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    align_center = Alignment(horizontal="center", vertical="top", wrap_text=True)
    align_top = Alignment(horizontal="left", vertical="top", wrap_text=True)

    col_widths = {
        1: 8,   # STT
        2: 13,  # Story ID
        3: 11,  # STT Hook
        4: 28,  # Title
        5: 22,  # Tags
        6: 9,   # Video
        7: 26,  # Folder
        8: 28,  # CMS Link
        9: 52,  # Hook
    }
    for ci in range(10, 20):
        col_widths[ci] = 44  # Script 01..10

    for ws, hfill in ((ws_en, header_fill_en), (ws_vi, header_fill_vi)):
        ws.append(headers)
        ws.row_dimensions[1].height = 28
        ws.freeze_panes = "E2"
        ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{max(2, len(stories) + 1)}"
        for ci in range(1, len(headers) + 1):
            cell = ws.cell(row=1, column=ci)
            cell.fill = hfill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            cell.border = border
            ws.column_dimensions[get_column_letter(ci)].width = col_widths[ci]

    for r_idx, item in enumerate(stories, start=2):
        sid = item["story_id"]
        vi = vi_map.get(sid) or {}
        vi_scripts = vi.get("scripts") if isinstance(vi.get("scripts"), dict) else {}

        folder_str = str(item["export_dir"])
        folder_uri = item["export_dir"].as_uri()
        cms_url = item["cms_url"]
        vid_label = f"{item['mp4_count']}/10"
        stt_val = item["num"] if item["num"] < 999999 else ""

        en_row = [
            stt_val,
            sid,
            item["hook_stt"],
            _sanitize_excel_str(item["title"]),
            _sanitize_excel_str(item["tags"]),
            vid_label,
            item["export_dir"].name,
            cms_url,
            _sanitize_excel_str(item["hook"]),
        ] + [_sanitize_excel_str(item["scripts"].get(f"{i:02d}", "")) for i in range(1, 11)]

        vi_row = [
            stt_val,
            sid,
            item["hook_stt"],
            _sanitize_excel_str(vi.get("title") or item["title"]),
            _sanitize_excel_str(item["tags"]),
            vid_label,
            item["export_dir"].name,
            cms_url,
            _sanitize_excel_str(vi.get("hook") or ""),
        ] + [_sanitize_excel_str(vi_scripts.get(f"{i:02d}", "")) for i in range(1, 11)]

        for ws, row_vals in ((ws_en, en_row), (ws_vi, vi_row)):
            ws.append(row_vals)
            ws.row_dimensions[r_idx].height = 54
            is_even = (r_idx % 2 == 0)
            for ci in range(1, len(headers) + 1):
                c = ws.cell(row=r_idx, column=ci)
                c.border = border
                if is_even:
                    c.fill = zebra_fill
                if ci in (1, 2, 3, 6):
                    c.alignment = align_center
                    c.font = bold_font if ci in (1, 2) else body_font
                elif ci == 7:
                    c.hyperlink = folder_uri
                    c.font = link_font
                    c.alignment = align_top
                elif ci == 8 and cms_url.startswith("http"):
                    c.hyperlink = cms_url
                    c.font = link_font
                    c.alignment = align_top
                else:
                    c.alignment = align_top
                    c.font = bold_font if ci == 4 else body_font

    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_name(f".{out_path.stem}.{os.getpid()}.tmp.xlsx")
    wb.save(tmp_path)
    try:
        os.replace(tmp_path, out_path)
        return out_path
    except PermissionError:
        fallback = out_path.with_name(f"{out_path.stem}_updated.xlsx")
        os.replace(tmp_path, fallback)
        return fallback


def _chunk_latest_mtime(chunk: list[dict[str, Any]]) -> float:
    """Return latest mtime across folder, state.json, review_vi.json, and mp4s in a chunk."""
    latest = 0.0
    for item in chunk:
        for p in (item["export_dir"], item["data_dir"] / "state.json", item["data_dir"] / "review_vi.json"):
            try:
                if p.exists():
                    mt = p.stat().st_mtime
                    if mt > latest:
                        latest = mt
            except OSError:
                pass
        try:
            for mp4 in item["export_dir"].glob("*.mp4"):
                mt = mp4.stat().st_mtime
                if mt > latest:
                    latest = mt
        except OSError:
            pass
    return latest


def _group_stories_into_chunks(stories: list[dict[str, Any]], chunk_size: int) -> list[tuple[int, int, list[dict[str, Any]]]]:
    """Group numbered stories into fixed 200-story buckets (1-200, 201-400, ...), returning (first_num, last_num, items)."""
    if chunk_size <= 0:
        nums = [s["num"] for s in stories if s["num"] < 999999]
        return [(min(nums) if nums else 1, max(nums) if nums else len(stories), stories)]
    buckets: dict[int, list[dict[str, Any]]] = {}
    extra: list[dict[str, Any]] = []
    for s in stories:
        n = int(s["num"])
        if n < 999999 and n >= 1:
            b = (n - 1) // chunk_size
            buckets.setdefault(b, []).append(s)
        else:
            extra.append(s)
    out: list[tuple[int, int, list[dict[str, Any]]]] = []
    for b in sorted(buckets.keys()):
        items = buckets[b]
        first_n = int(items[0]["num"])
        last_n = int(items[-1]["num"])
        out.append((first_n, last_n, items))
    if extra:
        if out:
            f_n, l_n, items = out[-1]
            out[-1] = (f_n, l_n, items + extra)
        else:
            out.append((1, len(extra), extra))
    return out


def _cleanup_stale_chunk_files(base_dir: Path, stem_prefix: str, first_n: int, keep_path: Path, bucket_start: int, bucket_end: int) -> None:
    """Remove older TONG_HOP_SCRIPT_<start>-<old_end>.xlsx files belonging to the same 200-story bucket."""
    pat = re.compile(rf"^{re.escape(stem_prefix)}_(\d+)-(\d+)\.xlsx$", re.I)
    for cand in base_dir.glob(f"{stem_prefix}_*-*.xlsx"):
        if cand.resolve() == keep_path.resolve():
            continue
        m = pat.match(cand.name)
        if not m:
            continue
        c_first, c_last = int(m.group(1)), int(m.group(2))
        if c_first >= bucket_start and c_last <= bucket_end and (c_first == first_n or (c_first <= bucket_end and c_last < bucket_end)):
            try:
                cand.unlink(missing_ok=True)
            except OSError:
                pass


def sync_story_and_workbook(
    story_id: str | None = None,
    *,
    translate: bool = True,
    workers: int = 12,
    force_translate: bool = False,
    out_file: Path | None = None,
    only_ids: list[str] | None = None,
    chunk_size: int | None = None,
    force_rebuild: bool = False,
) -> dict[str, Any]:
    cfg = pm.load_config()
    base_dir = pm.get_video_ai_base_dir(cfg)
    eff_chunk_size = int(
        chunk_size
        if chunk_size is not None
        else (0 if out_file is not None else cfg.get("export", {}).get("excel_chunk_size", 200))
    )
    base_url, keys, model = _get_openai_settings(cfg)

    all_stories = discover_stories(base_dir, story_ids=only_ids)
    to_translate = all_stories if not story_id else [s for s in all_stories if s["story_id"] == story_id]

    vi_map: dict[str, dict[str, Any]] = {}
    # Preload any already-cached VI translations for all rows
    for item in all_stories:
        cp = item["data_dir"] / "review_vi.json"
        if cp.exists():
            try:
                vi_map[item["story_id"]] = json.loads(cp.read_text(encoding="utf-8"))
            except Exception:
                pass

    translated_now = 0
    cached_cnt = 0
    errors: list[str] = []

    if translate and to_translate:
        t0 = time.time()
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
            futs = {
                ex.submit(
                    translate_story_vi,
                    it,
                    base_url,
                    keys,
                    model,
                    force=force_translate,
                    key_offset=idx,
                ): it
                for idx, it in enumerate(to_translate)
            }
            done_n = 0
            for fut in concurrent.futures.as_completed(futs):
                it = futs[fut]
                done_n += 1
                status, res = fut.result()
                if status == "cached":
                    cached_cnt += 1
                    vi_map[it["story_id"]] = res
                elif status == "translated":
                    translated_now += 1
                    vi_map[it["story_id"]] = res
                else:
                    errors.append(f"{it['story_id']}:{status}")
                if done_n % 25 == 0 or done_n == len(to_translate):
                    _log(f"[Excel VI] Progress {done_n}/{len(to_translate)} | translated={translated_now}, cached={cached_cnt}, errs={len(errors)} ({time.time()-t0:.1f}s)")

    # Write workbook(s) under manifest lock so parallel batch workers never collide
    runs_dir = pm.get_runs_dir(cfg)
    saved_paths: list[str] = []
    rebuilt_paths: list[str] = []
    with pm.manifest_lock(runs_dir):
        if out_file is not None or eff_chunk_size <= 0:
            target_xlsx = out_file or (base_dir / "TONG_HOP_SCRIPT.xlsx")
            saved_path = write_excel_workbook(all_stories, vi_map, target_xlsx)
            saved_paths.append(str(saved_path))
            rebuilt_paths.append(str(saved_path))
        else:
            chunks = _group_stories_into_chunks(all_stories, eff_chunk_size)
            for first_n, last_n, items in chunks:
                bucket_idx = max(0, (first_n - 1) // eff_chunk_size)
                b_start = bucket_idx * eff_chunk_size + 1
                b_end = (bucket_idx + 1) * eff_chunk_size
                target_xlsx = base_dir / f"TONG_HOP_SCRIPT_{first_n:03d}-{last_n:03d}.xlsx"
                # Skip rewriting unchanged historical chunks for fast batch syncing
                need_write = force_rebuild or not target_xlsx.exists()
                if not need_write:
                    try:
                        xlsx_mt = target_xlsx.stat().st_mtime
                        if _chunk_latest_mtime(items) > xlsx_mt + 1.0:
                            need_write = True
                    except OSError:
                        need_write = True
                if need_write:
                    saved_path = write_excel_workbook(items, vi_map, target_xlsx)
                    _cleanup_stale_chunk_files(base_dir, "TONG_HOP_SCRIPT", first_n, saved_path, b_start, b_end)
                    saved_paths.append(str(saved_path))
                    rebuilt_paths.append(str(saved_path))
                else:
                    saved_paths.append(str(target_xlsx))

    return {
        "ok": True,
        "total_stories": len(all_stories),
        "vi_populated": sum(1 for s in all_stories if s["story_id"] in vi_map and vi_map[s["story_id"]].get("hook")),
        "translated_now": translated_now,
        "cached": cached_cnt,
        "errors_count": len(errors),
        "errors_sample": errors[:10],
        "chunk_size": eff_chunk_size,
        "output_xlsx": saved_paths[-1] if saved_paths else "",
        "output_xlsx_files": saved_paths,
        "rebuilt_xlsx_files": rebuilt_paths,
        "model": model,
    }


def main() -> int:
    p = argparse.ArgumentParser(description="Export master 2-tab (EN + VI) review Excel workbook(s) for G:\\VIDEO AI (split every 200 stories)")
    p.add_argument("--story-id", default="", help="Only translate this single story ID before rebuilding the workbook")
    p.add_argument("--only-ids", nargs="*", default=None, help="Include ONLY these story IDs in the workbook")
    p.add_argument("--no-translate", action="store_true", help="Skip GPT Vietnamese translation (use existing cache only)")
    p.add_argument("--force-translate", action="store_true", help="Re-translate even if DATA/review_vi.json exists")
    p.add_argument("--force-rebuild", action="store_true", help="Force rewrite all split Excel chunks even if unchanged")
    p.add_argument("--chunk-size", type=int, default=None, help="Stories per Excel file (default from config.json: 200; 0=single file)")
    p.add_argument("--workers", type=int, default=12, help="Parallel GPT translation workers (default: 12)")
    p.add_argument("--out", default="", help="Optional custom single output .xlsx path")
    args = p.parse_args()

    res = sync_story_and_workbook(
        story_id=args.story_id or None,
        translate=not args.no_translate,
        workers=args.workers,
        force_translate=args.force_translate,
        out_file=Path(args.out) if args.out else None,
        only_ids=args.only_ids,
        chunk_size=args.chunk_size,
        force_rebuild=args.force_rebuild,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
