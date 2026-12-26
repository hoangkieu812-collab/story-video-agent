"""OpenAI Responses API client for Hook, 10 Scripts + Frame-0 Image Prompts, and Full Novel."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import requests

SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPT_DIR.parent
REFS_DIR = SKILL_DIR / "references"
LOCAL_CONFIG_PATH = SKILL_DIR / "config.local.json"

sys.path.insert(0, str(SCRIPT_DIR))
import pipeline_manager as pm  # noqa: E402
import validators  # noqa: E402


def load_openai_api_key() -> str:
    """Load OpenAI API key from OPENAI_API_KEY env var, config.local.json, or config.json."""
    env_key = os.environ.get("OPENAI_API_KEY", "").strip()
    if env_key:
        return env_key
    if LOCAL_CONFIG_PATH.exists():
        data = json.loads(LOCAL_CONFIG_PATH.read_text(encoding="utf-8"))
        val = str(data.get("openai_api_key", "")).strip()
        if val and not val.startswith("YOUR_"):
            return val
    cfg = pm.load_config()
    val = str(cfg.get("openai", {}).get("api_key", "")).strip()
    if val:
        return val
    raise RuntimeError("Missing OpenAI API key (set OPENAI_API_KEY or openai_api_key in config.local.json).")


def extract_fenced_block_with_marker(md_path: Path, marker: str) -> str:
    """Extract the first fenced ```text ... ``` block in md_path containing marker."""
    content = md_path.read_text(encoding="utf-8")
    blocks = re.findall(r"```text\s*\n(.*?)\n```", content, flags=re.DOTALL)
    for block in blocks:
        if marker in block:
            return block.strip()
    raise RuntimeError(f"Could not find prompt template containing '{marker}' in {md_path}")


def extract_response_text(resp_json: dict[str, Any]) -> str:
    """Extract plain assistant text from OpenAI /v1/responses JSON."""
    if isinstance(resp_json.get("output_text"), str) and resp_json["output_text"]:
        return resp_json["output_text"].strip()
    parts: list[str] = []
    for item in resp_json.get("output", []):
        if item.get("type") == "message":
            for c in item.get("content", []):
                if c.get("type") in ("output_text", "text") and c.get("text"):
                    parts.append(str(c["text"]))
    return "\n".join(parts).strip()


def _fetch_provider_usage(api_key: str, base_url: str) -> dict[str, Any] | None:
    """Query provider quota endpoint (tuansieure.online /api/usage/check or GET <base_url>/usage)."""
    try:
        clean_base = base_url.rstrip("/")
        if "tuansieure.online" in clean_base:
            origin = clean_base[:-3] if clean_base.endswith("/v1") else clean_base
            r = requests.post(f"{origin}/api/usage/check", json={"api_key": api_key}, timeout=10)
            if r.status_code == 200:
                payload = r.json()
                key_info = payload.get("key") if isinstance(payload, dict) else None
                if isinstance(key_info, dict) and "token_used" in key_info:
                    return {
                        "tokens_total": int(key_info.get("token_limit") or 0),
                        "tokens_used": int(key_info.get("token_used") or 0),
                        "tokens_remaining": int(key_info.get("remaining_tokens") or 0),
                    }
            return None

        r = requests.get(f"{clean_base}/usage", headers={"Authorization": f"Bearer {api_key}"}, timeout=10)
        if r.status_code == 200:
            data = r.json()
            if isinstance(data, dict) and "tokens_used" in data:
                return {
                    "tokens_total": int(data.get("tokens_total") or 0),
                    "tokens_used": int(data.get("tokens_used") or 0),
                    "tokens_remaining": int(data.get("tokens_remaining") or 0),
                }
    except Exception:
        pass
    return None


def _parse_sse_response(resp: requests.Response) -> tuple[str, str, dict[str, Any]]:
    """Consume a Responses API SSE stream and return (response_id, output_text, completed_response_json)."""
    current_event = ""
    delta_chunks: list[str] = []
    completed_response: dict[str, Any] | None = None
    resp_id = ""
    stream_error: str | None = None

    for raw_bytes in resp.iter_lines(decode_unicode=False):
        if raw_bytes is None:
            continue
        raw_line = raw_bytes.decode("utf-8", errors="replace") if isinstance(raw_bytes, (bytes, bytearray)) else str(raw_bytes)
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("event:"):
            current_event = line[6:].strip()
            continue
        if not line.startswith("data:"):
            continue
        raw_data = line[5:].strip()
        if not raw_data:
            continue
        if raw_data == "[DONE]":
            break
        try:
            ev = json.loads(raw_data)
        except json.JSONDecodeError:
            continue
        if not isinstance(ev, dict):
            continue

        ev_type = str(ev.get("type") or current_event or "")
        resp_obj = ev.get("response")
        if isinstance(resp_obj, dict):
            if resp_obj.get("id"):
                resp_id = str(resp_obj["id"])
            status = str(resp_obj.get("status") or "")
            if ev_type in ("response.completed", "response.done") or status == "completed":
                completed_response = resp_obj
            elif ev_type == "response.failed" or status == "failed":
                err_obj = resp_obj.get("error") or ev.get("error") or resp_obj
                stream_error = json.dumps(err_obj, ensure_ascii=False)
        if ev_type == "response.output_text.delta" and isinstance(ev.get("delta"), str):
            delta_chunks.append(ev["delta"])
        elif ev_type in ("error", "response.error") or ev.get("error"):
            err_obj = ev.get("error") or ev
            stream_error = json.dumps(err_obj, ensure_ascii=False)

    if stream_error:
        raise RuntimeError(f"OpenAI stream error: {stream_error}")
    if completed_response is not None:
        text = extract_response_text(completed_response) or "".join(delta_chunks)
        return str(completed_response.get("id") or resp_id), validators.repair_mojibake(text), completed_response
    if delta_chunks:
        joined = validators.repair_mojibake("".join(delta_chunks))
        return resp_id, joined, {"id": resp_id, "output_text": joined}
    raise RuntimeError("OpenAI SSE stream ended without response.completed or text output")


def call_responses_api(
    api_key: str,
    cfg: dict[str, Any],
    prompt_text: str,
    *,
    model: str | None = None,
    reasoning_effort: str | None = None,
    previous_response_id: str | None = None,
    history: list[dict[str, str]] | None = None,
    use_previous_response_id: bool | None = None,
    max_output_tokens: int | None = None,
) -> tuple[str, str, dict[str, Any]]:
    """Call OpenAI /v1/responses with SSE streaming (anti-524), retries, and stateless input-history fallback."""
    oa_cfg = cfg.get("openai", {})
    base_url = str(oa_cfg.get("base_url", "https://api.openai.com/v1")).rstrip("/")
    chosen_model = str(model or oa_cfg.get("default_model", "gpt-6-luna"))
    effort = reasoning_effort if reasoning_effort is not None else str(oa_cfg.get("default_reasoning_effort", "medium"))
    timeout_sec = int(oa_cfg.get("timeout_seconds", 300))
    use_stream = bool(oa_cfg.get("stream", True))

    if use_previous_response_id is None:
        prefer_prev_id = base_url == "https://api.openai.com/v1"
    else:
        prefer_prev_id = use_previous_response_id

    use_prev_id_now = bool(previous_response_id and prefer_prev_id)

    def _build_payload(with_prev_id: bool) -> dict[str, Any]:
        p: dict[str, Any] = {"model": chosen_model, "stream": use_stream}
        if history and not with_prev_id:
            p["input"] = [*history, {"role": "user", "content": prompt_text}]
        else:
            p["input"] = prompt_text
            if with_prev_id and previous_response_id:
                p["previous_response_id"] = previous_response_id
        if effort:
            p["reasoning"] = {"effort": effort}
        if max_output_tokens is not None:
            p["max_output_tokens"] = max_output_tokens
        return p

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    track_quota = bool(oa_cfg.get("track_quota", False))
    env_tq = os.environ.get("OPENAI_TRACK_QUOTA", "").strip().lower()
    if env_tq in ("0", "false", "no"):
        track_quota = False
    elif env_tq in ("1", "true", "yes"):
        track_quota = True

    quota_before = _fetch_provider_usage(api_key, base_url) if track_quota else None
    last_err: Exception | None = None
    for attempt in range(5):
        payload = _build_payload(use_prev_id_now)
        try:
            with requests.post(
                f"{base_url}/responses",
                headers=headers,
                json=payload,
                stream=use_stream,
                timeout=timeout_sec,
            ) as r:
                if r.status_code >= 500 or r.status_code == 429:
                    err_txt = r.text
                    body_low = err_txt.lower()
                    if "credit_balance_exhausted" in body_low or "insufficient_quota" in body_low:
                        raise RuntimeError(f"OpenAI quota/credits exhausted (HTTP {r.status_code}): {err_txt}")
                    last_err = RuntimeError(f"OpenAI HTTP {r.status_code}: {err_txt[:400]}")
                    time.sleep(min(20, 3 * (attempt + 1)))
                    continue
                if r.status_code == 400:
                    err_txt = r.text
                    body_low = err_txt.lower()
                    if use_prev_id_now and history is not None:
                        # Stateless proxies reject previous_response_id; fall back immediately to full input history.
                        use_prev_id_now = False
                        last_err = RuntimeError(f"OpenAI HTTP 400 (fallback to input history): {err_txt[:400]}")
                        continue
                    if any(
                        m in body_low for m in ("quá tải", "overloaded", "please retry", "vui lòng retry", "try again")
                    ):
                        last_err = RuntimeError(f"OpenAI transient HTTP 400: {err_txt[:400]}")
                        time.sleep(min(20, 3 * (attempt + 1)))
                        continue
                    raise RuntimeError(f"OpenAI HTTP 400: {err_txt}")
                if r.status_code >= 400:
                    raise RuntimeError(f"OpenAI HTTP {r.status_code}: {r.text}")

                ct = (r.headers.get("content-type") or "").lower()
                if use_stream and "text/event-stream" in ct:
                    resp_id, text_out, data = _parse_sse_response(r)
                else:
                    if not r.encoding or r.encoding.lower() == "iso-8859-1":
                        r.encoding = "utf-8"
                    data = r.json()
                    resp_id = str(data.get("id", ""))
                    text_out = validators.repair_mojibake(extract_response_text(data))

            quota_after = _fetch_provider_usage(api_key, base_url) if track_quota else None
            if quota_before is not None and quota_after is not None:
                data["_quota_tracking"] = {
                    "tokens_before": quota_before["tokens_used"],
                    "tokens_after": quota_after["tokens_used"],
                    "quota_delta": max(0, quota_after["tokens_used"] - quota_before["tokens_used"]),
                    "tokens_remaining": quota_after["tokens_remaining"],
                }
            return resp_id, text_out, data
        except (requests.RequestException, RuntimeError) as exc:
            msg = str(exc)
            if "credit_balance_exhausted" in msg.lower() or "insufficient_quota" in msg.lower() or "OpenAI HTTP 400:" in msg:
                raise
            last_err = exc
            if attempt == 4:
                raise
            time.sleep(min(20, 3 * (attempt + 1)))

    raise RuntimeError(f"OpenAI API failed after retries: {last_err}")


def strip_single_fence(text: str) -> str:
    """Strip outer markdown ```...``` fence if present."""
    stripped = text.strip()
    m = re.match(r"^```[a-zA-Z0-9_-]*\s*\n(.*?)\n```\s*$", stripped, flags=re.DOTALL)
    if m:
        return m.group(1).strip()
    return stripped


def extract_first_code_block(text: str) -> str:
    """Extract the first fenced ```...``` block if present, else strip outer fences."""
    m = re.search(r"```(?:[a-zA-Z0-9_-]+)?\s*\n(.*?)\n```", text, flags=re.DOTALL)
    if m:
        return m.group(1).strip()
    m_open = re.search(r"```(?:[a-zA-Z0-9_-]+)?\s*\n(.*)", text, flags=re.DOTALL)
    if m_open:
        return m_open.group(1).strip()
    return strip_single_fence(text)


def parse_scripts_and_json(raw_text: str) -> tuple[dict[str, str], dict[str, str]]:
    """Parse 10 fenced ```text blocks (SCRIPT 01..10) and optional ```json block (IMAGE_PROMPTS_JSON)."""
    scripts: dict[str, str] = {}
    for block in re.findall(r"```(?:text)?\s*\n(.*?)\n```", raw_text, flags=re.DOTALL):
        cleaned = block.strip()
        m = re.match(r"^SCRIPT\s*(\d{1,2})\b", cleaned, flags=re.IGNORECASE)
        if m:
            idx = f"{int(m.group(1)):02d}"
            scripts[idx] = cleaned

    if len(scripts) < 10:
        # Fallback: split by SCRIPT XX headings if fences were omitted
        parts = re.split(r"(?m)(?=^SCRIPT\s+\d{1,2}\b)", raw_text)
        for part in parts:
            cleaned = part.strip()
            m = re.match(r"^SCRIPT\s*(\d{1,2})\b", cleaned, flags=re.IGNORECASE)
            if m:
                idx = f"{int(m.group(1)):02d}"
                if idx not in scripts:
                    scripts[idx] = cleaned.split("```")[0].strip()

    json_match = re.findall(r"```json\s*\n(.*?)\n```", raw_text, flags=re.DOTALL)
    image_prompts: dict[str, str] = {}
    if json_match:
        parsed = json.loads(json_match[-1].strip())
        if isinstance(parsed, dict):
            image_prompts = {str(k).zfill(2): str(v).strip() for k, v in parsed.items()}

    return scripts, image_prompts


def _extract_usage_metrics(raw_json: dict[str, Any]) -> dict[str, int]:
    usage = raw_json.get("usage") if isinstance(raw_json, dict) else {}
    if not isinstance(usage, dict):
        usage = {}
    in_det = usage.get("input_tokens_details") or {}
    cached = int(in_det.get("cached_tokens", usage.get("cache_tokens", 0)) or 0)
    in_tok = int(usage.get("input_tokens", usage.get("prompt_tokens", 0)) or 0)
    out_tok = int(usage.get("output_tokens", usage.get("completion_tokens", 0)) or 0)
    tot_tok = int(usage.get("total_tokens", in_tok + out_tok) or 0)
    return {
        "input_tokens": in_tok,
        "cached_tokens": cached,
        "output_tokens": out_tok,
        "total_tokens": tot_tok,
    }


def _record_api_usage(
    story_dir: Path,
    step: str,
    model: str,
    reasoning_effort: str,
    raw_json: dict[str, Any],
) -> dict[str, Any]:
    metrics = _extract_usage_metrics(raw_json)
    entry: dict[str, Any] = {
        "at": pm.now_iso(),
        "step": step,
        "model": model,
        "reasoning_effort": reasoning_effort,
        **metrics,
    }
    qt = raw_json.get("_quota_tracking") if isinstance(raw_json, dict) else None
    if isinstance(qt, dict):
        entry["quota_tokens_before"] = qt.get("tokens_before")
        entry["quota_tokens_after"] = qt.get("tokens_after")
        entry["quota_delta"] = qt.get("quota_delta")
        entry["quota_tokens_remaining"] = qt.get("tokens_remaining")
    usage_path = story_dir / "api_usage.json"
    existing: list[dict[str, Any]] = []
    if usage_path.exists():
        try:
            existing = json.loads(usage_path.read_text(encoding="utf-8"))
            if not isinstance(existing, list):
                existing = []
        except Exception:
            existing = []
    existing.append(entry)
    usage_path.write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8")
    return entry


def _summarize_api_usage(story_dir: Path) -> dict[str, Any]:
    usage_path = story_dir / "api_usage.json"
    if not usage_path.exists():
        return {"calls": 0, "input_tokens": 0, "cached_tokens": 0, "output_tokens": 0, "total_tokens": 0, "by_step": {}}
    try:
        items = json.loads(usage_path.read_text(encoding="utf-8"))
    except Exception:
        return {"calls": 0, "input_tokens": 0, "cached_tokens": 0, "output_tokens": 0, "total_tokens": 0, "by_step": {}}

    by_step: dict[str, dict[str, Any]] = {}
    totals = {"calls": 0, "input_tokens": 0, "cached_tokens": 0, "output_tokens": 0, "total_tokens": 0, "quota_delta": 0}
    first_before = None
    last_after = None
    last_remaining = None
    for it in items:
        step = str(it.get("step", "unknown"))
        bucket = by_step.setdefault(
            step,
            {
                "model": it.get("model"),
                "reasoning_effort": it.get("reasoning_effort"),
                "calls": 0,
                "input_tokens": 0,
                "cached_tokens": 0,
                "output_tokens": 0,
                "total_tokens": 0,
                "quota_delta": 0,
                "call_quota_deltas": [],
            },
        )
        bucket["calls"] += 1
        totals["calls"] += 1
        for k in ("input_tokens", "cached_tokens", "output_tokens", "total_tokens"):
            val = int(it.get(k, 0) or 0)
            bucket[k] += val
            totals[k] += val
        if it.get("quota_delta") is not None:
            qd = int(it["quota_delta"] or 0)
            bucket["quota_delta"] += qd
            bucket["call_quota_deltas"].append(qd)
            totals["quota_delta"] += qd
        if first_before is None and it.get("quota_tokens_before") is not None:
            first_before = int(it["quota_tokens_before"])
        if it.get("quota_tokens_after") is not None:
            last_after = int(it["quota_tokens_after"])
        if it.get("quota_tokens_remaining") is not None:
            last_remaining = int(it["quota_tokens_remaining"])
    if first_before is not None:
        totals["quota_tokens_before"] = first_before
    if last_after is not None:
        totals["quota_tokens_after"] = last_after
    if last_remaining is not None:
        totals["quota_tokens_remaining"] = last_remaining
    totals["by_step"] = by_step
    return totals


def write_gpt_models_report(
    cfg: dict[str, Any],
    runs_dir: Path,
    story_id: str,
) -> Path | None:
    """Write a human-readable txt report of GPT models used per pipeline step into DATA/ and <export_dir>/."""
    manifest = pm.load_manifest(runs_dir)
    story_dir = pm.resolve_story_dir(cfg, runs_dir, story_id, manifest)
    export_dir = pm.resolve_export_dir(cfg, runs_dir, story_id, manifest)
    if not story_dir.exists() and export_dir is None:
        return None

    state_path = story_dir / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
    title = state.get("title") or "UNTITLED STORY"
    oa_cfg = cfg.get("openai", {})
    summary = _summarize_api_usage(story_dir)
    by_step = summary.get("by_step", {})

    step_defs = [
        ("rewrite-hook", "1. Viết Hook (rewrite-hook)", "hook"),
        ("generate-scripts", "2. Tạo 10 Video Scripts (generate-scripts)", "scripts"),
        ("generate-blueprint", "3. Tạo Blueprint / Story Bible (generate-blueprint)", "blueprint"),
        ("generate-novel", "4. Viết Full Novel (generate-novel)", "novel"),
        ("audit-novel", "5. Kiểm tra Logic & Continuity (audit-novel)", "audit"),
    ]

    lines: list[str] = [
        f"GPT MODELS REPORT — {story_id} | {title}",
        f"Updated: {pm.now_iso()}",
        f"API Base URL: {oa_cfg.get('base_url', '')}",
        "=" * 72,
        "",
        "[CÁC MODEL GPT ĐÃ DÙNG THEO TỪNG QUY TRÌNH]",
    ]

    for step_key, label, cfg_prefix in step_defs:
        cfg_model, cfg_effort = _resolve_step_model(cfg, cfg_prefix)
        actual = by_step.get(step_key)
        if actual:
            q_info = ""
            if actual.get("call_quota_deltas"):
                deltas = actual["call_quota_deltas"]
                detail = f" ({' + '.join(str(x) for x in deltas)})" if len(deltas) > 1 else ""
                q_info = f" | quota_delta={actual.get('quota_delta', 0)}{detail}"
            lines.append(
                f"- {label}: model={actual.get('model')} | reasoning_effort={actual.get('reasoning_effort')} "
                f"| calls={actual.get('calls')} | tokens={actual.get('total_tokens')} "
                f"(in={actual.get('input_tokens')}, cached={actual.get('cached_tokens')}, out={actual.get('output_tokens')}){q_info}"
            )
        elif step_key == "audit-novel" and not bool(oa_cfg.get("audit_enabled", True)):
            lines.append(
                f"- {label}: status=đã bỏ qua (audit_enabled=false)"
            )
        else:
            lines.append(
                f"- {label}: model={cfg_model} | reasoning_effort={cfg_effort} | status=chưa ghi nhận cuộc gọi"
            )

    lines.extend(
        [
            "",
            "[TỔNG HỢP TOKEN GPT]",
            f"- Tổng số lượt gọi API: {summary.get('calls', 0)}",
            f"- Input tokens: {summary.get('input_tokens', 0)} (cached: {summary.get('cached_tokens', 0)})",
            f"- Output tokens: {summary.get('output_tokens', 0)}",
            f"- Tổng tokens (API usage): {summary.get('total_tokens', 0)}",
        ]
    )
    if summary.get("quota_tokens_remaining") is not None:
        lines.append(
            f"- Provider quota delta: {summary.get('quota_delta', 0)} | Remaining: {summary.get('quota_tokens_remaining')}"
        )

    lines.extend(
        [
            "",
            "[CẤU HÌNH ẢNH & VIDEO THAM KHẢO]",
            f"- Frame-0 Imagine (TopAI): {cfg.get('topai_image', {}).get('model_chain', [{}])[0].get('label', oa_cfg.get('image_model'))}",
            f"- Video 15s (TopAI): {', '.join(t.get('label', t.get('model', '')) for t in cfg.get('topai', {}).get('modes', {}).get('15s', {}).get('model_chain', []))}",
            "",
        ]
    )

    content = "\n".join(lines)
    prefix = pm.get_story_number_prefix(story_id, cfg)
    filename = f"{prefix}gpt_models.txt" if prefix else "gpt_models.txt"
    data_out = story_dir / filename
    if story_dir.exists():
        data_out.write_text(content, encoding="utf-8")
    if export_dir is not None and bool(cfg.get("export", {}).get("export_gpt_models_to_root", True)):
        export_dir.mkdir(parents=True, exist_ok=True)
        out_path = export_dir / filename
        out_path.write_text(content, encoding="utf-8")
        return out_path
    return data_out


def _run_validator(args_list: list[str]) -> tuple[bool, dict[str, Any]]:
    proc = subprocess.run(
        [sys.executable, str(SCRIPT_DIR / "validators.py"), *args_list],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    try:
        payload = json.loads(proc.stdout.strip() or "{}")
    except json.JSONDecodeError:
        payload = {"ok": False, "raw": proc.stdout, "stderr": proc.stderr}
    return proc.returncode == 0, payload


def _resolve_step_model(cfg: dict[str, Any], step: str) -> tuple[str, str]:
    oa_cfg = cfg.get("openai", {})
    d_model = str(oa_cfg.get("default_model", "gpt-6.2-sol"))
    d_eff = str(oa_cfg.get("default_reasoning_effort", "medium"))
    model = str(oa_cfg.get(f"{step}_model", d_model))
    effort = str(oa_cfg.get(f"{step}_reasoning_effort", d_eff))
    return model, effort


def cmd_check_models(args: argparse.Namespace) -> int:
    cfg = pm.load_config()
    oa_cfg = cfg.get("openai", {})
    api_key = load_openai_api_key()

    d_model, d_eff = _resolve_step_model(cfg, "hook")
    n_model, n_eff = _resolve_step_model(cfg, "novel")

    _, d_txt, _ = call_responses_api(
        api_key, cfg, "Reply with OK.", model=d_model, reasoning_effort=d_eff, max_output_tokens=16
    )
    _, n_txt, _ = call_responses_api(
        api_key, cfg, "Reply with OK.", model=n_model, reasoning_effort=n_eff, max_output_tokens=16
    )
    print(
        json.dumps(
            {
                "ok": True,
                "default": {"model": d_model, "reasoning_effort": d_eff, "reply": d_txt},
                "novel": {"model": n_model, "reasoning_effort": n_eff, "reply": n_txt},
                "image_model": oa_cfg.get("image_model"),
                "image_provider": oa_cfg.get("image_provider", "auto"),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def cmd_rewrite_hook(args: argparse.Namespace) -> int:
    cfg = pm.load_config()
    oa_cfg = cfg.get("openai", {})
    runs_dir = pm.get_runs_dir(cfg)
    story_dir = pm.resolve_story_dir(cfg, runs_dir, args.story_id)
    opening_path = story_dir / "opening.txt"
    hook_path = story_dir / "hook.txt"
    if not opening_path.exists():
        print(json.dumps({"ok": False, "error": f"Missing {opening_path}"}))
        return 1

    api_key = load_openai_api_key()
    model, effort = _resolve_step_model(cfg, "hook")
    rewrite_on_err = bool(oa_cfg.get("rewrite_on_validation_error", False))
    template = extract_fenced_block_with_marker(REFS_DIR / "prompt_story_and_hook.md", "<PASTE OPENING TEXT HERE>")
    prompt = template.replace("<PASTE OPENING TEXT HERE>", opening_path.read_text(encoding="utf-8").strip())

    prev_id: str | None = None
    history: list[dict[str, str]] = []
    val_res: dict[str, Any] = {}
    usages: list[dict[str, Any]] = []
    max_attempts = 3 if rewrite_on_err else 1

    for attempt in range(max_attempts):
        if attempt == 0:
            msg = prompt
        else:
            cur_words = int(val_res.get("words") or 0)
            len_hint = ""
            if cur_words > 780:
                len_hint = (
                    f" Your previous draft was TOO LONG ({cur_words} total words). "
                    f"Cut ~{max(60, cur_words - 710)} words while keeping the plot, 1 sentence per paragraph, and CTA."
                )
            elif 0 < cur_words < 620:
                len_hint = (
                    f" Your previous draft was TOO SHORT ({cur_words} total words). "
                    f"Expand by ~{max(60, 700 - cur_words)} words while keeping 1 sentence per paragraph and CTA."
                )
            msg = (
                f"Validation failed with issues: {json.dumps(val_res.get('issues', []), ensure_ascii=False)}.{len_hint} "
                "Output ONLY ONE ```text ... ``` block."
            )
        prev_id, raw_reply, raw_json = call_responses_api(
            api_key,
            cfg,
            msg,
            model=model,
            reasoning_effort=effort,
            previous_response_id=prev_id,
            history=history,
        )
        usages.append(_record_api_usage(story_dir, "rewrite-hook", model, effort, raw_json))
        history.extend([{"role": "user", "content": msg}, {"role": "assistant", "content": raw_reply}])

        hook_text = extract_first_code_block(raw_reply).strip()
        hook_path.write_text(hook_text + "\n", encoding="utf-8")
        ok, val_res = _run_validator(["validate-hook", str(hook_path)])
        if ok or not rewrite_on_err:
            break

    has_content = hook_path.exists() and bool(hook_path.read_text(encoding="utf-8").strip())
    out = {
        "ok": has_content,
        "validation_ok": bool(val_res.get("ok")),
        "story_id": args.story_id,
        "model": model,
        "reasoning_effort": effort,
        "hook_path": str(hook_path),
        "validation": val_res,
        "usage": usages,
    }
    print(json.dumps(out, ensure_ascii=False))
    return 0 if has_content else 1


def cmd_generate_scripts(args: argparse.Namespace) -> int:
    cfg = pm.load_config()
    oa_cfg = cfg.get("openai", {})
    runs_dir = pm.get_runs_dir(cfg)
    story_dir = pm.resolve_story_dir(cfg, runs_dir, args.story_id)
    hook_path = story_dir / "hook.txt"
    scripts_dir = story_dir / "scripts"
    scripts_dir.mkdir(parents=True, exist_ok=True)
    if not hook_path.exists():
        print(json.dumps({"ok": False, "error": f"Missing {hook_path}"}))
        return 1

    mode = str(args.mode or cfg["topai"].get("default_mode", "15s")).lower()
    prompt_file = REFS_DIR / ("prompt_video_20s.md" if mode == "20s" else "prompt_video_15s.md")
    template = extract_fenced_block_with_marker(prompt_file, "<PASTE HOOK HERE>")
    prompt = template.replace("<PASTE HOOK HERE>", hook_path.read_text(encoding="utf-8").strip())

    api_key = load_openai_api_key()
    model, effort = _resolve_step_model(cfg, "scripts")
    rewrite_on_err = bool(oa_cfg.get("rewrite_on_validation_error", False))
    prev_id: str | None = None
    history: list[dict[str, str]] = []
    val_res: dict[str, Any] = {}
    image_prompts: dict[str, str] = {}
    usages: list[dict[str, Any]] = []
    build_from_scripts = bool(cfg.get("topai_image", {}).get("build_from_scripts", False))
    require_image_json = (not build_from_scripts) and (mode != "15s")

    max_attempts = 3 if rewrite_on_err else 2
    for attempt in range(max_attempts):
        if attempt == 0:
            msg = prompt
        else:
            missing_idx = [f"{i:02d}" for i in range(1, 11) if not (scripts_dir / f"script_{i:02d}.txt").exists()]
            if not rewrite_on_err:
                if not missing_idx:
                    break
                msg = (
                    f"Only the following script numbers were missing from your previous output: {missing_idx}. "
                    "Output ONLY those missing scripts in separate ```text ... ``` blocks, keeping the exact same final cliffhanger."
                )
            else:
                bad = [s for s in val_res.get("scripts", []) if not s.get("ok")]
                bad_ids = [s.get("script") for s in bad if s.get("script")]
                cliff_note = ""
                if val_res.get("cliffhanger_mismatch"):
                    cliff_note = (
                        f" Unify the final spoken cliffhanger across ALL affected scripts: "
                        f"{json.dumps(val_res.get('cliffhanger_mismatch'), ensure_ascii=False)}."
                    )
                msg = (
                    f"Fix ONLY scripts {bad_ids or missing_idx} (issues: {json.dumps(bad, ensure_ascii=False)}).{cliff_note} "
                    "Output ONLY the revised ```text blocks (`SCRIPT XX`)."
                )
        prev_id, raw_reply, raw_json = call_responses_api(
            api_key,
            cfg,
            msg,
            model=model,
            reasoning_effort=effort,
            previous_response_id=prev_id,
            history=history,
        )
        usages.append(_record_api_usage(story_dir, "generate-scripts", model, effort, raw_json))
        history.extend([{"role": "user", "content": msg}, {"role": "assistant", "content": raw_reply}])

        scripts, parsed_imgs = parse_scripts_and_json(raw_reply)
        for idx, body in scripts.items():
            (scripts_dir / f"script_{idx}.txt").write_text(body.strip() + "\n", encoding="utf-8")
        if parsed_imgs:
            image_prompts.update(parsed_imgs)
            (scripts_dir / "image_prompts.json").write_text(
                json.dumps(image_prompts, ensure_ascii=False, indent=2), encoding="utf-8"
            )

        ok, val_res = _run_validator(["validate-scripts", str(scripts_dir), "--mode", mode])
        has_all_10 = all((scripts_dir / f"script_{i:02d}.txt").exists() for i in range(1, 11))
        has_all_imgs = (not require_image_json) or all(f"{i:02d}" in image_prompts for i in range(1, 11))
        if rewrite_on_err:
            if ok and has_all_imgs:
                break
        else:
            if has_all_10 and has_all_imgs:
                break

    has_all_10 = all((scripts_dir / f"script_{i:02d}.txt").exists() for i in range(1, 11))
    print(
        json.dumps(
            {
                "ok": has_all_10,
                "validation_ok": bool(val_res.get("ok")),
                "story_id": args.story_id,
                "mode": mode,
                "model": model,
                "reasoning_effort": effort,
                "scripts_dir": str(scripts_dir),
                "image_prompts_count": len(image_prompts),
                "validation": val_res,
                "usage": usages,
            },
            ensure_ascii=False,
        )
    )
    return 0 if has_all_10 else 1


def _extract_json_block(text: str) -> dict[str, Any]:
    m = re.search(r"```json\s*\n(.*?)\n```", text, flags=re.DOTALL | re.IGNORECASE)
    raw = m.group(1).strip() if m else strip_single_fence(text)
    try:
        obj = json.loads(raw)
        return obj if isinstance(obj, dict) else {}
    except Exception:
        m_brace = re.search(r"\{.*\}", raw, flags=re.DOTALL)
        if m_brace:
            try:
                obj = json.loads(m_brace.group(0))
                return obj if isinstance(obj, dict) else {}
            except Exception:
                pass
    return {}


def _build_blueprint_prompt(opening_text: str, hook_text: str, target_chapters: int = 8) -> str:
    return (
        f"You are a senior American drama story architect. Create a rock-solid Story Bible and an EXACT {target_chapters}-chapter Novel Blueprint "
        "in strict JSON based on <OPENING> and <HOOK>.\n\n"
        "CRITICAL LOGIC RULES:\n"
        "- Lock EVERY character's name, age, alive/dead status, relationship, and exact knowledge state (who knows what, and when they learn it).\n"
        "- Lock an explicit, contradiction-free timeline (past backstory years/ages -> wedding -> present day and hour-by-hour events).\n"
        "- Keep all original plot points, character names, and key objects consistent with <OPENING> and <HOOK> (do NOT contradict whether parents/relatives are alive or dead, or invent impossible seasonal/location details).\n"
        f"- Plan EXACTLY {target_chapters} chapters total (`target_chapters`: {target_chapters}). The FINAL chapter (Chapter {target_chapters}) MUST completely resolve all conflicts, expose/punish or resolve the antagonist, and establish clear closure for every main character — NEVER end on a cliffhanger.\n\n"
        "Output ONLY ONE ```json ... ``` block with this exact schema:\n"
        "{\n"
        '  "title": "UPPERCASE ENGLISH TITLE",\n'
        f'  "target_chapters": {target_chapters},\n'
        '  "timeline": ["...", "..."],\n'
        '  "characters": [\n'
        '    {"name": "...", "age": "...", "status": "alive|dead", "role": "...", "initial_knowledge": "..."}\n'
        "  ],\n"
        '  "clues_and_rules": ["...", "..."],\n'
        '  "chapters": [\n'
        '    {"chapter": 1, "title": "ALL CAPS CHAPTER TITLE", "goal": "...", "key_events": ["..."], "ending_state": "..."}\n'
        "  ]\n"
        "}\n\n"
        f"<OPENING>\n{opening_text}\n</OPENING>\n\n<HOOK>\n{hook_text}\n</HOOK>"
    )


def cmd_generate_blueprint(args: argparse.Namespace) -> int:
    cfg = pm.load_config()
    oa_cfg = cfg.get("openai", {})
    target_chapters = max(6, min(9, int(oa_cfg.get("novel_target_chapters") or 8)))
    runs_dir = pm.get_runs_dir(cfg)
    story_dir = pm.resolve_story_dir(cfg, runs_dir, args.story_id)
    hook_path = story_dir / "hook.txt"
    opening_path = story_dir / "opening.txt"
    if not hook_path.exists():
        print(json.dumps({"ok": False, "error": f"Missing {hook_path}"}))
        return 1

    opening_txt = opening_path.read_text(encoding="utf-8").strip() if opening_path.exists() else ""
    hook_txt = hook_path.read_text(encoding="utf-8").strip()
    model, effort = _resolve_step_model(cfg, "blueprint")
    api_key = load_openai_api_key()

    _, raw_reply, raw_json = call_responses_api(
        api_key,
        cfg,
        _build_blueprint_prompt(opening_txt, hook_txt, target_chapters=target_chapters),
        model=model,
        reasoning_effort=effort,
    )
    usage = _record_api_usage(story_dir, "generate-blueprint", model, effort, raw_json)
    bp = _extract_json_block(raw_reply)
    if not bp or not bp.get("chapters"):
        print(json.dumps({"ok": False, "error": "Failed to parse blueprint JSON", "raw_preview": raw_reply[:300]}))
        return 1

    title = str(bp.get("title") or "UNTITLED STORY").strip().strip("*# ").upper()
    bp["title"] = title
    (story_dir / "blueprint.json").write_text(json.dumps(bp, ensure_ascii=False, indent=2), encoding="utf-8")
    (story_dir / "title.txt").write_text(title, encoding="utf-8")

    print(
        json.dumps(
            {
                "ok": True,
                "story_id": args.story_id,
                "model": model,
                "reasoning_effort": effort,
                "title": title,
                "target_chapters": bp.get("target_chapters", len(bp.get("chapters", []))),
                "blueprint_path": str(story_dir / "blueprint.json"),
                "usage": usage,
            },
            ensure_ascii=False,
        )
    )
    return 0


def _split_chapters_and_facts(raw_reply: str) -> tuple[str, list[str]]:
    """Extract main ```text``` chapters block and optional ```facts``` update lines."""
    m_text = re.search(r"```text\s*\n(.*?)\n```", raw_reply, flags=re.DOTALL | re.IGNORECASE)
    if m_text:
        chapters_txt = m_text.group(1).strip()
    else:
        chapters_txt = extract_first_code_block(raw_reply)

    facts_lines: list[str] = []
    m_facts = re.search(r"```(?:facts|json)?\s*\n(.*?)\n```", raw_reply[m_text.end() :] if m_text else "", flags=re.DOTALL | re.IGNORECASE)
    if m_facts:
        raw_f = m_facts.group(1).strip()
        for ln in raw_f.splitlines():
            s = ln.strip()
            if s:
                facts_lines.append(s)
    else:
        m_tail = re.search(r"(?im)^FACTS_UPDATE\s*:\s*(.*)$", raw_reply, flags=re.DOTALL)
        if m_tail:
            for ln in m_tail.group(1).splitlines():
                s = ln.strip()
                if s and not s.startswith("```"):
                    facts_lines.append(s)
    return chapters_txt, facts_lines


def cmd_generate_novel(args: argparse.Namespace) -> int:
    cfg = pm.load_config()
    oa_cfg = cfg.get("openai", {})
    val_cfg = cfg.get("validation", {})
    ch_target_words = int(oa_cfg.get("novel_chapter_target_words") or 2500)
    ch_min = int(val_cfg.get("chapter_min_words", 2200))
    ch_max = int(val_cfg.get("chapter_max_words", 2800))
    runs_dir = pm.get_runs_dir(cfg)
    story_dir = pm.resolve_story_dir(cfg, runs_dir, args.story_id)
    hook_path = story_dir / "hook.txt"
    chapters_dir = story_dir / "chapters"
    chapters_dir.mkdir(parents=True, exist_ok=True)
    if not hook_path.exists():
        print(json.dumps({"ok": False, "error": f"Missing {hook_path}"}))
        return 1

    bp_path = story_dir / "blueprint.json"
    if not bp_path.exists():
        bp_rc = cmd_generate_blueprint(argparse.Namespace(story_id=args.story_id))
        if bp_rc != 0:
            return bp_rc
    bp = json.loads(bp_path.read_text(encoding="utf-8"))

    novel_model, novel_effort = _resolve_step_model(cfg, "novel")
    api_key = load_openai_api_key()
    hook_txt = hook_path.read_text(encoding="utf-8").strip()

    title_line = str(bp.get("title") or "UNTITLED STORY").strip().upper()
    bp_chapters = bp.get("chapters") or []
    target_total_ch = max(6, min(9, int(oa_cfg.get("novel_target_chapters") or bp.get("target_chapters") or len(bp_chapters) or 8)))

    bible_compact = json.dumps(
        {
            "title": title_line,
            "timeline": bp.get("timeline", []),
            "characters": bp.get("characters", []),
            "clues_and_rules": bp.get("clues_and_rules", []),
        },
        ensure_ascii=False,
    )

    def _clean_chapter_headers(txt: str) -> str:
        txt = re.sub(r"(?m)^\s*\*\*(CHAPTER\s+\d+:[^\n*]+)\*\*\s*$", r"\1", txt)
        txt = re.sub(r"(?m)^\s*#+\s*(CHAPTER\s+\d+:[^\n]+)\s*$", r"\1", txt)
        return txt.strip()

    def _chapter_stats(txt: str) -> list[dict[str, Any]]:
        parts = [c.strip() for c in re.split(r"(?m)(?=^CHAPTER\s+\d+:)", txt) if c.strip()]
        out: list[dict[str, Any]] = []
        for c in parts:
            hdr = c.splitlines()[0].strip() if c.splitlines() else ""
            if re.match(r"^CHAPTER\s+\d+:", hdr):
                w = len(c.split())
                out.append({"header": hdr, "words": w, "within_target": ch_min <= w <= ch_max})
        return out

    resume_mode = bool(getattr(args, "resume", False))
    facts_file = story_dir / "rolling_facts.txt"
    existing_facts_by_ch: dict[int, str] = {}
    if resume_mode and facts_file.exists():
        for ln in facts_file.read_text(encoding="utf-8").splitlines():
            m_f = re.match(r"^\[Ch\s+(\d+)(?:-(\d+))?\]\s*(.+)$", ln.strip())
            if m_f:
                c1 = int(m_f.group(1))
                c2 = int(m_f.group(2) or c1)
                for c in range(c1, c2 + 1):
                    existing_facts_by_ch[c] = ln.strip()
    else:
        for old_f in chapters_dir.glob("chapter_*.txt"):
            old_f.unlink()

    rolling_facts: list[str] = []
    tail_excerpt = ""
    saved_files: list[str] = []
    all_chapter_stats: list[dict[str, Any]] = []
    usages: list[dict[str, Any]] = []
    warnings: list[str] = []

    for ch_cursor in range(1, target_total_ch + 1):
        out_file = chapters_dir / f"chapter_{ch_cursor:02d}.txt"
        if resume_mode and out_file.exists():
            existing_raw = out_file.read_text(encoding="utf-8").strip()
            existing_body = re.sub(r"^#\s*\*\*[^\n]+\*\*\s*\n+", "", existing_raw).strip()
            if existing_body and len(existing_body.split()) >= 500 and f"CHAPTER {ch_cursor}:" in existing_body:
                stats_batch = _chapter_stats(existing_body)
                for st in stats_batch:
                    if not st["within_target"]:
                        warnings.append(f"{st['header']}: {st['words']} words (target {ch_min}-{ch_max})")
                all_chapter_stats.extend(stats_batch)
                saved_files.append(str(out_file))
                words_list = existing_body.split()
                tail_excerpt = " ".join(words_list[-260:]) if words_list else ""
                if ch_cursor in existing_facts_by_ch:
                    rolling_facts.append(existing_facts_by_ch[ch_cursor])
                elif stats_batch:
                    rolling_facts.append(f"[Ch {ch_cursor}] Completed: {', '.join(s['header'] for s in stats_batch)}")
                continue

        is_final_batch = ch_cursor >= target_total_ch
        batch_plan = [c for c in bp_chapters if int(c.get("chapter", 0) or 0) == ch_cursor]
        plan_txt = json.dumps(batch_plan, ensure_ascii=False)
        facts_txt = "\n".join(rolling_facts[-20:]) if rolling_facts else "(Initial chapter — start directly from HOOK/OPENING.)"

        if ch_cursor == 1:
            context_block = f"<HOOK>\n{hook_txt}\n</HOOK>"
            ch1_guard = (
                "- IMPORTANT FOR CHAPTER 1: `<HOOK>` is ONLY a short opening teaser (~700 words). "
                f"You MUST expand Chapter 1 into a full opening chapter of ~{ch_target_words} words "
                f"(strictly {ch_min}–{ch_max} words) with complete scenes, sensory detail, internal tension, and dialogue — "
                "NEVER summarize or stop at Hook length.\n"
            )
        else:
            context_block = (
                f"<FACTS_SO_FAR>\n{facts_txt}\n</FACTS_SO_FAR>\n\n"
                f"<PREVIOUS_CHAPTER_ENDING>\n{tail_excerpt}\n</PREVIOUS_CHAPTER_ENDING>"
            )
            ch1_guard = ""

        ending_rule = (
            "This is the FINAL chapter. Resolve ALL conflicts, villain accountability, and character fates completely "
            "before writing `THE END` as the final line inside the `text` block (NEVER end on a cliffhanger)."
            if is_final_batch
            else "Do NOT write `THE END` yet; end this chapter on a strong narrative hook."
        )

        batch_prompt = (
            "Write the requested chapter of an American English novel following <STORY_BIBLE> and <CHAPTER_PLAN> strictly. "
            "Never contradict character ages, alive/dead status, timeline facts, or clue rules.\n\n"
            "FORMATTING & LENGTH:\n"
            f"- Write ONLY CHAPTER {ch_cursor}.\n"
            f"- Target approximately {ch_target_words} words for this single chapter (strictly aim for {ch_min}–{ch_max} words; "
            f"do NOT underwrite below {ch_min} or pad beyond {ch_max}; develop each beat thoroughly with natural US English, short readable paragraphs, and vivid dialogue).\n"
            f"{ch1_guard}"
            "- Use exact single-line header: `CHAPTER N:ALL CAPS TITLE` (no `#`, no `*`, Arabic numerals, no space after colon).\n"
            f"- {ending_rule}\n\n"
            "OUTPUT FORMAT:\n"
            "1. First, output ONE ```text ... ``` block containing ONLY this chapter.\n"
            "2. Immediately after, output ONE concise ```facts ... ``` block (4–6 short bullet lines) recording "
            "new timeline updates, character locations/status changes, and revealed secrets for continuity.\n\n"
            f"<STORY_BIBLE>\n{bible_compact}\n</STORY_BIBLE>\n\n"
            f"<CHAPTER_PLAN>\n{plan_txt}\n</CHAPTER_PLAN>\n\n"
            f"{context_block}"
        )

        _, raw_reply, raw_json = call_responses_api(
            api_key,
            cfg,
            batch_prompt,
            model=novel_model,
            reasoning_effort=novel_effort,
        )
        usages.append(_record_api_usage(story_dir, "generate-novel", novel_model, novel_effort, raw_json))

        body_raw, new_facts = _split_chapters_and_facts(raw_reply)
        body_clean = _clean_chapter_headers(body_raw)
        if not is_final_batch:
            body_clean = re.sub(r"\n*\s*THE END\s*$", "", body_clean, flags=re.IGNORECASE).strip()

        stats_batch = _chapter_stats(body_clean)
        for st in stats_batch:
            if not st["within_target"]:
                warnings.append(f"{st['header']}: {st['words']} words (target {ch_min}-{ch_max})")
        all_chapter_stats.extend(stats_batch)

        content_to_write = f"# **{title_line}**\n\n{body_clean}\n" if ch_cursor == 1 else f"{body_clean}\n"
        out_file.write_text(content_to_write, encoding="utf-8")
        saved_files.append(str(out_file))

        words_list = body_clean.split()
        tail_excerpt = " ".join(words_list[-260:]) if words_list else ""
        if new_facts:
            rolling_facts.append(f"[Ch {ch_cursor}] " + " | ".join(f.lstrip("-* ") for f in new_facts[:6]))
        elif stats_batch:
            rolling_facts.append(f"[Ch {ch_cursor}] Completed: {', '.join(s['header'] for s in stats_batch)}")
        facts_file.write_text("\n".join(rolling_facts) + "\n", encoding="utf-8")

    facts_file.write_text("\n".join(rolling_facts) + "\n", encoding="utf-8")

    asm_cmd = [sys.executable, str(SCRIPT_DIR / "pipeline_manager.py"), "assemble-story", "--story-id", args.story_id, "--title", title_line, "--compact"]
    asm_proc = subprocess.run(asm_cmd, capture_output=True, text=True, encoding="utf-8")
    if asm_proc.returncode != 0:
        print(json.dumps({"ok": False, "error": asm_proc.stderr or asm_proc.stdout}))
        return 1

    print(
        json.dumps(
            {
                "ok": True,
                "story_id": args.story_id,
                "model": novel_model,
                "reasoning_effort": novel_effort,
                "chapter_files": saved_files,
                "chapter_stats": all_chapter_stats,
                "word_count_warnings": warnings,
                "assemble": json.loads(asm_proc.stdout.strip() or "{}"),
                "usage": usages,
            },
            ensure_ascii=False,
        )
    )
    return 0


def cmd_audit_novel(args: argparse.Namespace) -> int:
    cfg = pm.load_config()
    runs_dir = pm.get_runs_dir(cfg)
    story_dir = pm.resolve_story_dir(cfg, runs_dir, args.story_id)
    opening_path = story_dir / "opening.txt"
    hook_path = story_dir / "hook.txt"
    bp_path = story_dir / "blueprint.json"
    facts_path = story_dir / "rolling_facts.txt"
    full_path = story_dir / "full_story.txt"

    if not full_path.exists():
        print(json.dumps({"ok": False, "error": f"Missing {full_path}"}))
        return 1

    full_txt = full_path.read_text(encoding="utf-8").strip()
    full_words = full_txt.split()
    ending_excerpt = " ".join(full_words[-1000:])
    chs = [c.strip() for c in re.split(r"(?m)(?=^CHAPTER\s+\d+:)", full_txt) if c.strip().startswith("CHAPTER")]
    ch_summary = [{"header": c.splitlines()[0].strip(), "words": len(c.split())} for c in chs]

    audit_prompt = (
        "Perform a strict logic and continuity audit on this adapted novel using the compact story packet below.\n"
        "Check for:\n"
        "1. Character contradictions (alive vs dead, names, ages, relationships)\n"
        "2. Timeline, location, or seasonal contradictions\n"
        "3. Information leaks (characters knowing facts before they were revealed)\n"
        "4. Implausible actions or broken clue logic\n"
        "5. Ending completeness (did the final chapter genuinely resolve all main conflicts, or did it cut off on a cliffhanger with 'THE END'?)\n"
        "6. Fidelity to <OPENING> and <HOOK>\n\n"
        "Output ONLY ONE ```json ... ``` block:\n"
        "{\n"
        '  "verdict": "PASS" | "WARN" | "FAIL",\n'
        '  "ending_resolved": true,\n'
        '  "summary": "Brief assessment in Vietnamese and English key points",\n'
        '  "issues": [\n'
        '    {"severity": "high"|"medium"|"low", "chapter": "Ch N", "category": "...", "description": "..."}\n'
        "  ]\n"
        "}\n\n"
        f"<OPENING>\n{opening_path.read_text(encoding='utf-8').strip() if opening_path.exists() else ''}\n</OPENING>\n\n"
        f"<HOOK>\n{hook_path.read_text(encoding='utf-8').strip() if hook_path.exists() else ''}\n</HOOK>\n\n"
        f"<STORY_BIBLE>\n{bp_path.read_text(encoding='utf-8').strip() if bp_path.exists() else ''}\n</STORY_BIBLE>\n\n"
        f"<ROLLING_FACTS>\n{facts_path.read_text(encoding='utf-8').strip() if facts_path.exists() else ''}\n</ROLLING_FACTS>\n\n"
        f"<CHAPTER_WORD_COUNTS>\n{json.dumps(ch_summary, ensure_ascii=False)}\n</CHAPTER_WORD_COUNTS>\n\n"
        f"<FINAL_ENDING_EXCERPT>\n{ending_excerpt}\n</FINAL_ENDING_EXCERPT>"
    )

    model, effort = _resolve_step_model(cfg, "audit")
    api_key = load_openai_api_key()
    _, raw_reply, raw_json = call_responses_api(
        api_key,
        cfg,
        audit_prompt,
        model=model,
        reasoning_effort=effort,
    )
    usage = _record_api_usage(story_dir, "audit-novel", model, effort, raw_json)
    audit_obj = _extract_json_block(raw_reply)
    if not audit_obj:
        audit_obj = {"verdict": "WARN", "ending_resolved": None, "summary": raw_reply[:400], "issues": []}

    audit_payload = {
        "ok": True,
        "story_id": args.story_id,
        "model": model,
        "reasoning_effort": effort,
        "audit": audit_obj,
        "usage": usage,
    }
    (story_dir / "logic_audit.json").write_text(json.dumps(audit_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(audit_payload, ensure_ascii=False))
    return 0


def _parse_json_output(stdout_text: str, stderr_text: str) -> dict[str, Any]:
    lines = [ln.strip() for ln in (stdout_text or "").splitlines() if ln.strip()]
    for ln in reversed(lines):
        try:
            obj = json.loads(ln)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            continue
    try:
        return json.loads((stdout_text or "").strip() or "{}")
    except json.JSONDecodeError:
        return {"stdout": stdout_text, "stderr": stderr_text}


def cmd_run_part1(args: argparse.Namespace) -> int:
    cfg = pm.load_config()
    oa_cfg = cfg.get("openai", {})
    runs_dir = pm.get_runs_dir(cfg)
    story_dir = pm.resolve_story_dir(cfg, runs_dir, args.story_id)
    resume_mode = bool(getattr(args, "resume", False))
    usage_file = story_dir / "api_usage.json"
    if not resume_mode and usage_file.exists():
        usage_file.unlink()

    child_env = os.environ.copy()
    if getattr(args, "no_quota", False):
        child_env["OPENAI_TRACK_QUOTA"] = "0"

    mode = str(args.mode or cfg["topai"].get("default_mode", "15s")).lower()
    rewrite_on_err = bool(oa_cfg.get("rewrite_on_validation_error", False))
    report: dict[str, Any] = {"story_id": args.story_id, "mode": mode, "steps": {}}

    # Stage 1 & 2: rewrite-hook -> generate-scripts (with optional --resume skip when valid)
    hook_path = story_dir / "hook.txt"
    scripts_dir = story_dir / "scripts"

    hook_done = False
    if resume_mode and hook_path.exists() and hook_path.read_text(encoding="utf-8").strip():
        h_ok, h_val = _run_validator(["validate-hook", str(hook_path)])
        if h_ok or not rewrite_on_err:
            hook_done = True
            report["steps"]["rewrite-hook"] = {
                "ok": True,
                "resumed": True,
                "validation_ok": bool(h_val.get("ok")),
                "hook_path": str(hook_path),
                "validation": h_val,
            }

    if not hook_done:
        proc = subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), "rewrite-hook", "--story-id", args.story_id],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=child_env,
        )
        res_obj = _parse_json_output(proc.stdout, proc.stderr)
        report["steps"]["rewrite-hook"] = res_obj
        if proc.returncode != 0:
            report["ok"] = False
            report["failed_step"] = "rewrite-hook"
            report["error"] = res_obj.get("error") or (proc.stderr.strip()[-500:] if proc.stderr else f"exit {proc.returncode}")
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 1

    scripts_done = False
    if resume_mode and all((scripts_dir / f"script_{i:02d}.txt").exists() for i in range(1, 11)):
        s_ok, s_val = _run_validator(["validate-scripts", str(scripts_dir), "--mode", mode])
        if s_ok or not rewrite_on_err:
            scripts_done = True
            report["steps"]["generate-scripts"] = {
                "ok": True,
                "resumed": True,
                "validation_ok": bool(s_val.get("ok")),
                "scripts_dir": str(scripts_dir),
                "validation": s_val,
            }

    if not scripts_done:
        proc = subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), "generate-scripts", "--story-id", args.story_id, "--mode", mode],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=child_env,
        )
        res_obj = _parse_json_output(proc.stdout, proc.stderr)
        report["steps"]["generate-scripts"] = res_obj
        if proc.returncode != 0:
            report["ok"] = False
            report["failed_step"] = "generate-scripts"
            report["error"] = res_obj.get("error") or (proc.stderr.strip()[-500:] if proc.stderr else f"exit {proc.returncode}")
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 1

    # Stage 3 (parallel): Frame-0 images (TopAI SV3) + Blueprint & Full Novel (API).
    # As soon as Frame-0 images finish, optionally launch TopAI Video generation in parallel with Novel/Audit/CMS.
    import threading

    novel_result_box: dict[str, Any] = {}

    def _run_novel_chain() -> None:
        bp_path = story_dir / "blueprint.json"
        bp_obj: dict[str, Any] = {}
        bp_valid = False
        if resume_mode and bp_path.exists():
            try:
                bp_data = json.loads(bp_path.read_text(encoding="utf-8"))
                if isinstance(bp_data, dict) and bp_data.get("chapters"):
                    bp_valid = True
                    bp_obj = {"ok": True, "resumed": True, "title": bp_data.get("title"), "blueprint_path": str(bp_path)}
            except Exception:
                bp_valid = False

        if not bp_valid:
            bp_proc = subprocess.run(
                [sys.executable, str(Path(__file__).resolve()), "generate-blueprint", "--story-id", args.story_id],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=child_env,
            )
            bp_obj = _parse_json_output(bp_proc.stdout, bp_proc.stderr)
            if bp_proc.returncode != 0:
                novel_result_box["rc"] = bp_proc.returncode
                novel_result_box["error"] = bp_obj.get("error") or (bp_proc.stderr.strip()[-500:] if bp_proc.stderr else f"exit {bp_proc.returncode}")
                novel_result_box["bundle"] = {"blueprint": bp_obj}
                return

        nov_cmd = [sys.executable, str(Path(__file__).resolve()), "generate-novel", "--story-id", args.story_id]
        if resume_mode:
            nov_cmd.append("--resume")
        nov_proc = subprocess.run(
            nov_cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=child_env,
        )
        nov_obj = _parse_json_output(nov_proc.stdout, nov_proc.stderr)
        novel_result_box["rc"] = nov_proc.returncode
        if nov_proc.returncode != 0:
            novel_result_box["error"] = nov_obj.get("error") or (nov_proc.stderr.strip()[-500:] if nov_proc.stderr else f"exit {nov_proc.returncode}")
        novel_result_box["bundle"] = {"blueprint": bp_obj, "novel": nov_obj}

    img_proc = subprocess.Popen(
        [sys.executable, str(SCRIPT_DIR / "image_gen.py"), "generate", "--story-id", args.story_id, "--provider", "auto"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        env=child_env,
    )
    novel_thread = threading.Thread(target=_run_novel_chain, daemon=True)
    novel_thread.start()

    # Wait for Frame-0 images first so video generation can start immediately in parallel with the full novel!
    img_out, img_err = img_proc.communicate()
    report["steps"]["generate-images"] = _parse_json_output(img_out, img_err)

    video_proc: subprocess.Popen[str] | None = None
    if img_proc.returncode == 0 and getattr(args, "with_video", False):
        cfg_workers = int(cfg.get("topai", {}).get("parallel_workers", 10))
        workers = int(args.video_workers) if getattr(args, "video_workers", None) is not None else cfg_workers
        video_proc = subprocess.Popen(
            [
                sys.executable,
                str(SCRIPT_DIR / "topai_api.py"),
                "run-story",
                "--story-id",
                args.story_id,
                "--mode",
                mode,
                "--workers",
                str(max(1, workers)),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            env=child_env,
        )

    novel_thread.join()
    nov_rc = int(novel_result_box.get("rc", 1))
    nov_bundle = novel_result_box.get("bundle", {})
    report["steps"]["generate-blueprint"] = nov_bundle.get("blueprint", {})
    if "novel" in nov_bundle:
        report["steps"]["generate-novel"] = nov_bundle["novel"]

    if nov_rc != 0:
        if video_proc is not None:
            video_proc.wait()
        report["ok"] = False
        report["failed_step"] = "generate-novel" if "novel" in nov_bundle else "generate-blueprint"
        report["error"] = novel_result_box.get("error") or f"exit {nov_rc}"
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 1
    if img_proc.returncode != 0:
        if video_proc is not None:
            video_proc.wait()
        report["ok"] = False
        report["failed_step"] = "generate-images"
        report["error"] = report["steps"]["generate-images"].get("error") or (img_err.strip()[-500:] if img_err else f"exit {img_proc.returncode}")
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 1

    # Stage 4: Logic Audit (optional; skip when audit_enabled=false or --skip-audit)
    audit_enabled = bool(cfg.get("openai", {}).get("audit_enabled", True)) and not bool(getattr(args, "skip_audit", False))
    if audit_enabled:
        aud_proc = subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), "audit-novel", "--story-id", args.story_id],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        report["steps"]["audit-novel"] = _parse_json_output(aud_proc.stdout, aud_proc.stderr)
    else:
        report["steps"]["audit-novel"] = {
            "ok": True,
            "skipped": True,
            "audit": {
                "verdict": "SKIPPED",
                "ending_resolved": None,
                "summary": "Logic audit skipped (audit_enabled=false; free Python checks still executed).",
                "issues": [],
            },
        }

    # Stage 5: Export locally (-part 1) and only publish CMS when --publish is explicitly set
    if getattr(args, "publish", False):
        final_name = "publish-part1"
        final_cmd = [sys.executable, str(SCRIPT_DIR / "pipeline_manager.py"), "publish-part1", "--story-id", args.story_id]
    else:
        final_name = "complete-part1"
        final_cmd = [
            sys.executable,
            str(SCRIPT_DIR / "pipeline_manager.py"),
            "complete-part1",
            "--story-id",
            args.story_id,
            "--compact",
        ]
    fin_proc = subprocess.run(final_cmd, capture_output=True, text=True, encoding="utf-8")
    report["steps"][final_name] = _parse_json_output(fin_proc.stdout, fin_proc.stderr)
    if fin_proc.returncode != 0:
        report["ok"] = False
        report["failed_step"] = final_name
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 1

    latest_story_dir = pm.resolve_story_dir(cfg, runs_dir, args.story_id)
    validation_summary = {
        "story_id": args.story_id,
        "mode": mode,
        "hook_validation": report["steps"]["rewrite-hook"].get("validation"),
        "scripts_validation": {
            "ok": report["steps"]["generate-scripts"].get("validation", {}).get("ok"),
            "cliffhanger_mismatch": report["steps"]["generate-scripts"].get("validation", {}).get("cliffhanger_mismatch"),
            "scripts": [
                {"script": s.get("script"), "words": s.get("spoken_words"), "issues": s.get("issues")}
                for s in report["steps"]["generate-scripts"].get("validation", {}).get("scripts", [])
            ],
        },
        "images_ok": report["steps"]["generate-images"].get("ok"),
        "images_issues": report["steps"]["generate-images"].get("remaining_issues"),
        "novel_chapter_stats": report["steps"]["generate-novel"].get("chapter_stats"),
        "novel_word_warnings": report["steps"]["generate-novel"].get("word_count_warnings"),
        "logic_audit": report["steps"]["audit-novel"].get("audit"),
    }
    (latest_story_dir / "validation_summary.json").write_text(
        json.dumps(validation_summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    check_file = pm.write_story_check_report(cfg, runs_dir, args.story_id)
    models_file = write_gpt_models_report(cfg, runs_dir, args.story_id)

    if video_proc is not None:
        vid_out, vid_err = video_proc.communicate()
        report["steps"]["generate-videos"] = _parse_json_output(vid_out, vid_err)
        latest_story_dir = pm.resolve_story_dir(cfg, runs_dir, args.story_id)
        check_file = pm.write_story_check_report(cfg, runs_dir, args.story_id)
        models_file = write_gpt_models_report(cfg, runs_dir, args.story_id)

    usage_summary = _summarize_api_usage(latest_story_dir)
    report["ok"] = True
    report["check_file"] = str(check_file) if check_file else None
    report["models_file"] = str(models_file) if models_file else None
    report["api_usage_summary"] = usage_summary

    if getattr(args, "compact", False):
        compact_summary = {
            "ok": True,
            "story_id": args.story_id,
            "mode": mode,
            "published_to_cms": bool(getattr(args, "publish", False)),
            "with_video": bool(getattr(args, "with_video", False)),
            "check_file": str(check_file) if check_file else None,
            "models_file": str(models_file) if models_file else None,
            "hook_validation": validation_summary["hook_validation"],
            "scripts_validation": {
                "ok": validation_summary["scripts_validation"]["ok"],
                "cliffhanger_mismatch": validation_summary["scripts_validation"]["cliffhanger_mismatch"],
                "issues": validation_summary["scripts_validation"]["scripts"],
            },
            "images_ok": validation_summary["images_ok"],
            "images_issues": validation_summary["images_issues"],
            "novel_assemble": report["steps"]["generate-novel"].get("assemble"),
            "novel_chapter_stats": validation_summary["novel_chapter_stats"],
            "novel_word_warnings": validation_summary["novel_word_warnings"],
            "logic_audit": validation_summary["logic_audit"],
            "api_usage_summary": usage_summary,
            "final": report["steps"][final_name],
        }
        print(json.dumps(compact_summary, ensure_ascii=False, separators=(",", ":")))
    else:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="OpenAI API content generator for story-video-pipeline")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_chk = sub.add_parser("check-models", help="Verify OpenAI API connectivity")
    p_chk.set_defaults(func=cmd_check_models)

    p_h = sub.add_parser("rewrite-hook", help="Rewrite opening.txt into hook.txt")
    p_h.add_argument("--story-id", required=True)
    p_h.set_defaults(func=cmd_rewrite_hook)

    p_s = sub.add_parser("generate-scripts", help="Generate 10 scripts from hook.txt")
    p_s.add_argument("--story-id", required=True)
    p_s.add_argument("--mode", choices=["15s", "20s"], default=None)
    p_s.set_defaults(func=cmd_generate_scripts)

    p_bp = sub.add_parser("generate-blueprint", help="Create Story Bible and 7-8 chapter Blueprint")
    p_bp.add_argument("--story-id", required=True)
    p_bp.set_defaults(func=cmd_generate_blueprint)

    p_n = sub.add_parser("generate-novel", help="Generate full novel using Story Bible and Rolling Facts")
    p_n.add_argument("--story-id", required=True)
    p_n.add_argument("--resume", action="store_true", help="Skip already-generated valid chapters instead of wiping chapters/")
    p_n.set_defaults(func=cmd_generate_novel)

    p_aud = sub.add_parser("audit-novel", help="Run logic and continuity audit on generated novel")
    p_aud.add_argument("--story-id", required=True)
    p_aud.set_defaults(func=cmd_audit_novel)

    p_all = sub.add_parser("run-part1", help="Run full Part 1 (hook, scripts, parallel images+blueprint/novel, logic audit, local export)")
    p_all.add_argument("--story-id", required=True)
    p_all.add_argument("--mode", choices=["15s", "20s"], default=None)
    p_all.add_argument("--publish", action="store_true", help="Also publish Part 1 to CMS and verify link.txt")
    p_all.add_argument("--with-video", action="store_true", help="Start TopAI video generation immediately after Frame-0 images finish, in parallel with novel/CMS")
    p_all.add_argument("--video-workers", type=int, default=None, help="Override TopAI parallel video workers per story")
    p_all.add_argument("--no-quota", action="store_true", help="Disable per-call provider quota polling")
    p_all.add_argument("--skip-audit", action="store_true", help="Skip the API-based logic audit step while keeping all free Python validations")
    p_all.add_argument("--resume", action="store_true", help="Skip already-valid hook/scripts/blueprint/chapters when resuming")
    p_all.add_argument("--compact", action="store_true", help="Print minimal single-line JSON summary")
    p_all.set_defaults(func=cmd_run_part1)
    return p


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        return args.func(args)
    except Exception as exc:
        import traceback

        traceback.print_exc(file=sys.stderr)
        print(json.dumps({"ok": False, "cmd": getattr(args, "cmd", None), "error": str(exc)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
