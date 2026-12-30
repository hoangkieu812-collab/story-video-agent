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


def load_openai_api_keys() -> list[str]:
    """Load all configured OpenAI API keys (env vars + config.local.json + config.json), deduplicated."""
    keys: list[str] = []

    def _add(val: Any) -> None:
        s = str(val or "").strip()
        if s and not s.startswith("YOUR_") and s not in keys:
            keys.append(s)

    env_multi = os.environ.get("OPENAI_API_KEYS", "").strip()
    if env_multi:
        for item in env_multi.split(","):
            _add(item)
    _add(os.environ.get("OPENAI_API_KEY", ""))

    if LOCAL_CONFIG_PATH.exists():
        data = json.loads(LOCAL_CONFIG_PATH.read_text(encoding="utf-8"))
        for item in data.get("openai_api_keys", []) or []:
            _add(item)
        _add(data.get("openai_api_key", ""))

    cfg = pm.load_config()
    for item in cfg.get("openai", {}).get("api_keys", []) or []:
        _add(item)
    _add(cfg.get("openai", {}).get("api_key", ""))

    if not keys:
        raise RuntimeError("Missing OpenAI API key (set OPENAI_API_KEY or openai_api_key/openai_api_keys in config.local.json).")
    return keys


def _story_key_offset(story_id: str | None, count: int) -> int:
    if not story_id or count <= 1:
        return 0
    m = re.search(r"(\d+)$", str(story_id))
    return (int(m.group(1)) % count) if m else 0


def select_openai_api_keys(story_id: str | None = None) -> list[str]:
    """Return configured OpenAI keys rotated deterministically by story_id for parallel load distribution."""
    keys = load_openai_api_keys()
    offset = _story_key_offset(story_id, len(keys))
    return keys[offset:] + keys[:offset]


def load_openai_api_key(story_id: str | None = None) -> str:
    """Load primary OpenAI API key (rotated by story_id when multiple keys are configured)."""
    return select_openai_api_keys(story_id)[0]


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
        resp_status = str(completed_response.get("status") or "completed").lower()
        if resp_status != "completed":
            raise RuntimeError(
                f"OpenAI response incomplete (status={resp_status}): "
                f"{completed_response.get('incomplete_details') or completed_response.get('error')}"
            )
        text = extract_response_text(completed_response) or "".join(delta_chunks)
        return str(completed_response.get("id") or resp_id), validators.repair_mojibake(text), completed_response
    raise RuntimeError(
        f"OpenAI SSE stream ended prematurely without response.completed (chunks={len(delta_chunks)})"
    )


def call_responses_api(
    api_key: str | list[str],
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
    """Call OpenAI /v1/responses with SSE streaming (anti-524), multi-key rotation/failover, and history fallback."""
    oa_cfg = cfg.get("openai", {})
    base_url = str(oa_cfg.get("base_url", "https://api.openai.com/v1")).rstrip("/")
    chosen_model = str(model or oa_cfg.get("default_model", "gpt-6-luna"))
    effort = reasoning_effort if reasoning_effort is not None else str(oa_cfg.get("default_reasoning_effort", "medium"))
    timeout_sec = int(oa_cfg.get("timeout_seconds", 300))
    use_stream = bool(oa_cfg.get("stream", True))

    if isinstance(api_key, (list, tuple)):
        key_ring = [str(k).strip() for k in api_key if str(k).strip()]
    else:
        key_ring = [str(api_key).strip()]
        try:
            for extra_k in load_openai_api_keys():
                if extra_k not in key_ring:
                    key_ring.append(extra_k)
        except Exception:
            pass
    if not key_ring:
        raise RuntimeError("No OpenAI API key available.")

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

    track_quota = bool(oa_cfg.get("track_quota", False))
    env_tq = os.environ.get("OPENAI_TRACK_QUOTA", "").strip().lower()
    if env_tq in ("0", "false", "no"):
        track_quota = False
    elif env_tq in ("1", "true", "yes"):
        track_quota = True

    exhausted_keys: set[str] = set()
    key_cursor = 0
    last_err: Exception | None = None
    max_attempts = max(5, len(key_ring) * 3)
    for attempt in range(max_attempts):
        available_keys = [k for k in key_ring if k not in exhausted_keys]
        if not available_keys:
            raise RuntimeError(f"OpenAI quota/credits exhausted on all {len(key_ring)} keys: {last_err}")
        active_key = available_keys[key_cursor % len(available_keys)]
        headers = {
            "Authorization": f"Bearer {active_key}",
            "Content-Type": "application/json",
        }
        quota_before = _fetch_provider_usage(active_key, base_url) if track_quota else None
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
                        exhausted_keys.add(active_key)
                        last_err = RuntimeError(f"OpenAI quota/credits exhausted (HTTP {r.status_code}): {err_txt}")
                        if len(exhausted_keys) < len(key_ring):
                            continue
                        raise last_err
                    last_err = RuntimeError(f"OpenAI HTTP {r.status_code}: {err_txt[:400]}")
                    key_cursor += 1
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
                        key_cursor += 1
                        time.sleep(min(20, 3 * (attempt + 1)))
                        continue
                    raise RuntimeError(f"OpenAI HTTP 400: {err_txt}")
                if r.status_code == 401 or r.status_code == 403 or r.status_code == 402:
                    err_txt = r.text
                    body_low = err_txt.lower()
                    if "credit_balance_exhausted" in body_low or "insufficient_quota" in body_low or r.status_code == 402:
                        exhausted_keys.add(active_key)
                        last_err = RuntimeError(f"OpenAI quota/credits exhausted (HTTP {r.status_code}): {err_txt}")
                        if len(exhausted_keys) < len(key_ring):
                            continue
                        raise last_err
                    raise RuntimeError(f"OpenAI HTTP {r.status_code}: {err_txt}")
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

            quota_after = _fetch_provider_usage(active_key, base_url) if track_quota else None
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
            msg_low = msg.lower()
            if "credit_balance_exhausted" in msg_low or "insufficient_quota" in msg_low:
                exhausted_keys.add(active_key)
                last_err = exc
                if len(exhausted_keys) < len(key_ring):
                    continue
                raise
            if "OpenAI HTTP 400:" in msg:
                raise
            last_err = exc
            key_cursor += 1
            if attempt == max_attempts - 1:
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
    """Parse 10 fenced ```text blocks (SCRIPT 01..10) and ```json block (IMAGE_PROMPTS_JSON)."""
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

    json_matches = re.findall(r"```json\s*\n(.*?)\n```", raw_text, flags=re.DOTALL | re.IGNORECASE)
    image_prompts: dict[str, str] = {}
    for jm in reversed(json_matches):
        try:
            parsed = json.loads(jm.strip())
        except Exception:
            continue
        if isinstance(parsed, dict):
            if "image_prompts" in parsed and isinstance(parsed["image_prompts"], dict):
                parsed = parsed["image_prompts"]
            for k, v in parsed.items():
                mk = re.search(r"(\d{1,2})", str(k))
                if mk and isinstance(v, str) and v.strip():
                    image_prompts[f"{int(mk.group(1)):02d}"] = v.strip()
            if image_prompts:
                break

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

    api_key = select_openai_api_keys(args.story_id)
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
    outfit_pool = list(cfg.get("topai_image", {}).get("outfit_pool") or [])
    if "<OUTFIT_POOL_HINT>" in template:
        outfit_hint_str = "; ".join(outfit_pool) if outfit_pool else "varied chic short dresses, mini skirts, and fitted tops"
        template = template.replace("<OUTFIT_POOL_HINT>", outfit_hint_str)

    # A2: Inject ONLY active tag-scoped rules (or a dedicated per-hook custom prompt from references/custom_hooks/)
    hook_tags: list[str] = ["STANDARD"]
    row_index_val: str = ""
    sheet_number_val: str = ""
    st_path = story_dir / "state.json"
    if st_path.exists():
        try:
            st_obj = json.loads(st_path.read_text(encoding="utf-8"))
            raw_ht = st_obj.get("hook_tags")
            if isinstance(raw_ht, list) and raw_ht:
                hook_tags = [str(t).strip().upper() for t in raw_ht if str(t).strip()]
            if st_obj.get("row_index") is not None:
                row_index_val = str(st_obj.get("row_index")).strip()
            if st_obj.get("sheet_number") is not None:
                sheet_number_val = str(st_obj.get("sheet_number")).strip()
        except Exception:
            pass

    custom_hook_used: str | None = None
    custom_hooks_dir = REFS_DIR / "custom_hooks"
    custom_candidates: list[Path] = []
    if row_index_val:
        custom_candidates.append(custom_hooks_dir / f"row_{row_index_val}.md")
    if sheet_number_val:
        custom_candidates.append(custom_hooks_dir / f"hook_{sheet_number_val}.md")

    tag_video_block = ""
    tag_image_block = ""
    for cand in custom_candidates:
        if cand.exists():
            raw_custom = cand.read_text(encoding="utf-8")
            full_blocks = re.findall(r"```text\s*\n(.*?)\n```", raw_custom, flags=re.DOTALL)
            full_override = next((b.strip() for b in full_blocks if "<PASTE HOOK HERE>" in b), None)
            if full_override:
                template = full_override
                if "<OUTFIT_POOL_HINT>" in template:
                    outfit_hint_str = "; ".join(outfit_pool) if outfit_pool else "varied chic short dresses, mini skirts, and fitted tops"
                    template = template.replace("<OUTFIT_POOL_HINT>", outfit_hint_str)
            else:
                m_v = re.search(r"```video_rules\s*\n(.*?)\n```", raw_custom, flags=re.DOTALL | re.IGNORECASE)
                m_i = re.search(r"```image_rules\s*\n(.*?)\n```", raw_custom, flags=re.DOTALL | re.IGNORECASE)
                if m_v:
                    tag_video_block = f"\n### 5. DEDICATED CUSTOM HOOK VIDEO RULES ({cand.stem.upper()})\n{m_v.group(1).strip()}\n"
                if m_i:
                    tag_image_block = f"\n5. **DEDICATED CUSTOM HOOK FRAME-0 IMAGE RULES ({cand.stem.upper()}):**\n{m_i.group(1).strip()}\n"
            custom_hook_used = cand.name
            break

    tag_rules_path = REFS_DIR / "hook_tag_rules.json"
    active_non_std = [t for t in hook_tags if t != "STANDARD"]
    if not custom_hook_used and active_non_std and tag_rules_path.exists():
        try:
            tr = json.loads(tag_rules_path.read_text(encoding="utf-8")).get("tags", {})
            v_lines: list[str] = []
            i_lines: list[str] = []
            for t in active_non_std:
                spec = tr.get(t)
                if not isinstance(spec, dict):
                    continue
                for r_line in spec.get("video_rules") or []:
                    v_lines.append(f"- [{t}] {r_line}")
                for r_line in spec.get("image_rules") or []:
                    i_lines.append(f"- [{t}] {r_line}")
            if v_lines:
                tag_video_block = "\n### 5. ACTIVE HOOK-SPECIFIC VIDEO RULES (" + ", ".join(active_non_std) + ")\n" + "\n".join(v_lines) + "\n"
            if i_lines:
                tag_image_block = "\n5. **ACTIVE HOOK-SPECIFIC FRAME-0 IMAGE RULES (" + ", ".join(active_non_std) + "):**\n" + "\n".join(f"   {ln}" for ln in i_lines) + "\n"
        except Exception:
            pass
    template = template.replace("<ACTIVE_TAG_VIDEO_RULES>", tag_video_block)
    template = template.replace("<ACTIVE_TAG_IMAGE_RULES>", tag_image_block)
    prompt = template.replace("<PASTE HOOK HERE>", hook_path.read_text(encoding="utf-8").strip())

    api_key = select_openai_api_keys(args.story_id)
    model, effort = _resolve_step_model(cfg, "scripts")
    rewrite_on_err = bool(oa_cfg.get("rewrite_on_validation_error", False))
    prev_id: str | None = None
    history: list[dict[str, str]] = []
    val_res: dict[str, Any] = {}
    image_prompts: dict[str, str] = {}
    usages: list[dict[str, Any]] = []
    build_from_scripts = bool(cfg.get("topai_image", {}).get("build_from_scripts", False))
    require_image_json = not build_from_scripts

    max_attempts = 3 if rewrite_on_err else 2
    for attempt in range(max_attempts):
        if attempt == 0:
            msg = prompt
        else:
            missing_idx = [f"{i:02d}" for i in range(1, 11) if not (scripts_dir / f"script_{i:02d}.txt").exists()]
            missing_img_idx = [f"{i:02d}" for i in range(1, 11) if f"{i:02d}" not in image_prompts] if require_image_json else []
            img_issues = val_res.get("image_prompts_issues") or []
            bad_img_ids = sorted(set(missing_img_idx + [x.get("index") for x in img_issues if isinstance(x, dict) and x.get("index")]))
            if not rewrite_on_err:
                if not missing_idx and not bad_img_ids:
                    break
                parts_req: list[str] = []
                if missing_idx:
                    parts_req.append(f"missing ```text scripts {missing_idx} (keeping the exact same final cliffhanger)")
                if bad_img_ids:
                    parts_req.append(f"missing/invalid IMAGE_PROMPTS_JSON entries {bad_img_ids} inside one ```json block")
                msg = "Output ONLY the " + " and ".join(parts_req) + "."
            else:
                bad = [s for s in val_res.get("scripts", []) if not s.get("ok")]
                bad_ids = [s.get("script") for s in bad if s.get("script")]
                cliff_note = ""
                if val_res.get("cliffhanger_mismatch"):
                    cliff_note = (
                        f" Unify the final spoken cliffhanger across ALL affected scripts: "
                        f"{json.dumps(val_res.get('cliffhanger_mismatch'), ensure_ascii=False)}."
                    )
                div_issues = val_res.get("dialogue_diversity_issues") or []
                div_note = (
                    f" DIALOGUE DIVERSITY FAILURE: {json.dumps(div_issues, ensure_ascii=False)} "
                    "Rewrite Beats 1-3 across the duplicated scripts so EVERY script has fresh, distinct spoken wording while keeping Beat 4 identical."
                    if div_issues
                    else ""
                )
                req_bits: list[str] = []
                if bad_ids or missing_idx or div_issues or val_res.get("cliffhanger_mismatch"):
                    target_note = f"scripts {bad_ids or missing_idx}" if (bad_ids or missing_idx) else "all affected scripts"
                    req_bits.append(
                        f"Fix {target_note} (issues: {json.dumps(bad, ensure_ascii=False)}).{cliff_note}{div_note} "
                        "Output the revised ```text blocks (`SCRIPT XX`). "
                        "CRITICAL: If you change which characters are visibly present in Frame 0 / SCENE ANCHOR (or swap positions/genders), "
                        "you MUST ALSO output the updated matching keys inside ONE ```json IMAGE_PROMPTS_JSON block so Frame-0 images stay 1:1 synced with the scripts."
                    )
                if bad_img_ids or img_issues:
                    req_bits.append(
                        f"Fix/supply IMAGE_PROMPTS_JSON keys {bad_img_ids} (issues: {json.dumps(img_issues, ensure_ascii=False)}) "
                        "in ONE ```json block with pure-visual Frame-0 prompts matching the revised scripts."
                    )
                msg = " ".join(req_bits) or "Output ONLY the missing scripts and IMAGE_PROMPTS_JSON."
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
                "custom_hook_prompt": custom_hook_used,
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
    api_key = select_openai_api_keys(args.story_id)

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


def _clean_chapter_headers(txt: str) -> str:
    txt = re.sub(r"(?m)^\s*\*\*(CHAPTER\s+\d+:[^\n*]+)\*\*\s*$", r"\1", txt)
    txt = re.sub(r"(?m)^\s*#+\s*(CHAPTER\s+\d+:[^\n]+)\s*$", r"\1", txt)
    return txt.strip()


def _chapter_stats(txt: str, ch_min: int = 2200, ch_max: int = 2800) -> list[dict[str, Any]]:
    parts = [c.strip() for c in re.split(r"(?m)(?=^CHAPTER\s+\d+:)", txt) if c.strip()]
    out: list[dict[str, Any]] = []
    for c in parts:
        hdr = c.splitlines()[0].strip() if c.splitlines() else ""
        if re.match(r"^CHAPTER\s+\d+:", hdr):
            w = len(c.split())
            out.append({"header": hdr, "words": w, "within_target": ch_min <= w <= ch_max})
    return out


def _validate_chapter_completeness(
    txt: str,
    ch_num: int,
    *,
    is_final: bool,
    min_words: int = 1500,
    has_closed_block: bool = True,
) -> list[str]:
    """Detect truncated or incomplete chapters (over-target length is allowed; cutoffs must be fixed)."""
    issues: list[str] = []
    if not has_closed_block:
        issues.append(f"Chapter {ch_num} missing closing ``` fence (stream truncated)")
    if not re.search(rf"(?m)^CHAPTER\s+{ch_num}:", txt):
        issues.append(f"Chapter {ch_num} missing expected CHAPTER {ch_num}: header")
    words = len(txt.split())
    if words < min_words:
        issues.append(f"Chapter {ch_num} too short ({words} words < {min_words}) — incomplete/truncated")
    non_empty = [ln.strip() for ln in txt.splitlines() if ln.strip()]
    if is_final:
        if not non_empty or not re.match(r"^THE END$", non_empty[-1], flags=re.IGNORECASE):
            issues.append(f"Final Chapter {ch_num} missing 'THE END' line")
        narrative_last = (
            non_empty[-2]
            if len(non_empty) >= 2 and re.match(r"^THE END$", non_empty[-1], flags=re.IGNORECASE)
            else (non_empty[-1] if non_empty else "")
        )
    else:
        narrative_last = non_empty[-1] if non_empty else ""
    if not narrative_last or not re.search(r"[.!?\"”’'…)]$", narrative_last):
        tail_preview = narrative_last[-60:] if narrative_last else "<empty>"
        issues.append(f"Chapter {ch_num} ends mid-sentence/mid-word ({tail_preview!r})")
    return issues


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
    api_key = select_openai_api_keys(args.story_id)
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
        is_final_batch = ch_cursor >= target_total_ch
        if resume_mode and out_file.exists():
            existing_raw = out_file.read_text(encoding="utf-8").strip()
            existing_body = re.sub(r"^#\s*\*\*[^\n]+\*\*\s*\n+", "", existing_raw).strip()
            resume_issues = _validate_chapter_completeness(
                existing_body,
                ch_cursor,
                is_final=is_final_batch,
                min_words=1500,
                has_closed_block=True,
            )
            if existing_body and not resume_issues:
                stats_batch = _chapter_stats(existing_body, ch_min=ch_min, ch_max=ch_max)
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

        body_clean = ""
        new_facts: list[str] = []
        last_comp_issues: list[str] = []
        for ch_attempt in range(3):
            attempt_prompt = batch_prompt
            if ch_attempt > 0 and last_comp_issues:
                attempt_prompt = (
                    f"{batch_prompt}\n\n"
                    f"<COMPLETION_CORRECTION>\n"
                    f"Previous draft was rejected as incomplete/truncated: {'; '.join(last_comp_issues)}.\n"
                    f"Write the ENTIRE CHAPTER {ch_cursor} completely ({ch_target_words} words, >=1500 words), "
                    f"ending on a full finished sentence inside a closed ```text ... ``` block"
                    + (" followed by `THE END`." if is_final_batch else ".")
                    + "\n</COMPLETION_CORRECTION>"
                )
            _, raw_reply, raw_json = call_responses_api(
                api_key,
                cfg,
                attempt_prompt,
                model=novel_model,
                reasoning_effort=novel_effort,
            )
            usages.append(_record_api_usage(story_dir, "generate-novel", novel_model, novel_effort, raw_json))

            has_closed_text = bool(re.search(r"```(?:text)?\s*\n.*?\n```", raw_reply, flags=re.DOTALL | re.IGNORECASE))
            body_raw, new_facts = _split_chapters_and_facts(raw_reply)
            body_clean = _clean_chapter_headers(body_raw)
            if not is_final_batch:
                body_clean = re.sub(r"\n*\s*THE END\s*$", "", body_clean, flags=re.IGNORECASE).strip()

            last_comp_issues = _validate_chapter_completeness(
                body_clean,
                ch_cursor,
                is_final=is_final_batch,
                min_words=1500,
                has_closed_block=has_closed_text,
            )
            if not last_comp_issues:
                break
            print(
                f"[generate-novel] Chapter {ch_cursor} incomplete on attempt {ch_attempt + 1}/3: {last_comp_issues}",
                file=sys.stderr,
                flush=True,
            )

        if last_comp_issues:
            print(
                json.dumps(
                    {
                        "ok": False,
                        "story_id": args.story_id,
                        "error": f"Chapter {ch_cursor} failed completeness check after 3 attempts: {'; '.join(last_comp_issues)}",
                    },
                    ensure_ascii=False,
                )
            )
            return 1

        stats_batch = _chapter_stats(body_clean, ch_min=ch_min, ch_max=ch_max)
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


def _run_single_audit_pass(
    cfg: dict[str, Any],
    story_dir: Path,
    story_id: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    opening_path = story_dir / "opening.txt"
    hook_path = story_dir / "hook.txt"
    bp_path = story_dir / "blueprint.json"
    facts_path = story_dir / "rolling_facts.txt"
    full_path = story_dir / "full_story.txt"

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
    api_key = select_openai_api_keys(story_id)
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
    return audit_obj, usage


def _rewrite_failed_chapters_from_audit(
    cfg: dict[str, Any],
    story_dir: Path,
    story_id: str,
    audit_obj: dict[str, Any],
) -> dict[str, Any]:
    """Automatically rewrite only the specific chapters flagged in a FAIL audit, then re-assemble full_story.txt."""
    oa_cfg = cfg.get("openai", {})
    val_cfg = cfg.get("validation", {})
    ch_target_words = int(oa_cfg.get("novel_chapter_target_words") or 2500)
    ch_min = int(val_cfg.get("chapter_min_words", 2200))
    ch_max = int(val_cfg.get("chapter_max_words", 2800))

    chapters_dir = story_dir / "chapters"
    chapter_files = sorted(chapters_dir.glob("chapter_*.txt"))
    total_ch = len(chapter_files)
    if total_ch == 0:
        return {"applied": False, "reason": "No chapter files found."}

    bp_path = story_dir / "blueprint.json"
    bp = json.loads(bp_path.read_text(encoding="utf-8")) if bp_path.exists() else {}
    title_line = str(bp.get("title") or (story_dir / "title.txt").read_text(encoding="utf-8").strip() or "UNTITLED STORY").strip().upper()
    bp_chapters = bp.get("chapters") or []
    bible_compact = json.dumps(
        {
            "title": title_line,
            "timeline": bp.get("timeline", []),
            "characters": bp.get("characters", []),
            "clues_and_rules": bp.get("clues_and_rules", []),
        },
        ensure_ascii=False,
    )

    issues = audit_obj.get("issues") or []
    target_nums: list[int] = []
    for iss in issues:
        if not isinstance(iss, dict):
            continue
        sev = str(iss.get("severity") or "").lower()
        if sev == "low":
            continue
        m_num = re.search(r"(\d+)", str(iss.get("chapter") or ""))
        if m_num:
            num = int(m_num.group(1))
            if 1 <= num <= total_ch and num not in target_nums:
                target_nums.append(num)
    if audit_obj.get("ending_resolved") is False and total_ch not in target_nums:
        target_nums.append(total_ch)
    target_nums = sorted(target_nums)[:3]
    if not target_nums:
        return {"applied": False, "reason": "No specific failing chapter numbers identified."}

    facts_file = story_dir / "rolling_facts.txt"
    facts_by_ch: dict[int, str] = {}
    if facts_file.exists():
        for ln in facts_file.read_text(encoding="utf-8").splitlines():
            m_f = re.match(r"^\[Ch\s+(\d+)\]\s*(.+)$", ln.strip())
            if m_f:
                facts_by_ch[int(m_f.group(1))] = ln.strip()

    novel_model, novel_effort = _resolve_step_model(cfg, "novel")
    api_key = select_openai_api_keys(story_id)
    hook_txt = (story_dir / "hook.txt").read_text(encoding="utf-8").strip() if (story_dir / "hook.txt").exists() else ""

    rewritten: list[int] = []
    fix_usages: list[dict[str, Any]] = []
    for ch_num in target_nums:
        is_final = ch_num >= total_ch
        ch_issues = [
            iss for iss in issues
            if isinstance(iss, dict)
            and (
                str(ch_num) in re.findall(r"\d+", str(iss.get("chapter") or ""))
                or (is_final and audit_obj.get("ending_resolved") is False)
            )
        ]
        prev_tail = ""
        if ch_num == 1:
            prev_ctx = f"<HOOK>\n{hook_txt}\n</HOOK>"
        else:
            prev_path = chapters_dir / f"chapter_{ch_num - 1:02d}.txt"
            if prev_path.exists():
                prev_words = prev_path.read_text(encoding="utf-8").split()
                prev_tail = " ".join(prev_words[-260:])
            prev_facts = "\n".join(facts_by_ch[c] for c in sorted(facts_by_ch) if c < ch_num)
            prev_ctx = (
                f"<FACTS_BEFORE_CH_{ch_num}>\n{prev_facts}\n</FACTS_BEFORE_CH_{ch_num}>\n\n"
                f"<PREVIOUS_CHAPTER_ENDING>\n{prev_tail}\n</PREVIOUS_CHAPTER_ENDING>"
            )

        next_head = ""
        if not is_final:
            next_path = chapters_dir / f"chapter_{ch_num + 1:02d}.txt"
            if next_path.exists():
                next_head = " ".join(next_path.read_text(encoding="utf-8").split()[:220])
        next_ctx = f"\n\n<NEXT_CHAPTER_OPENING_FOR_CONTINUITY>\n{next_head}\n</NEXT_CHAPTER_OPENING_FOR_CONTINUITY>" if next_head else ""

        plan_txt = json.dumps([c for c in bp_chapters if int(c.get("chapter", 0) or 0) == ch_num], ensure_ascii=False)
        ending_rule = (
            "This is the FINAL chapter. Resolve ALL conflicts, villain accountability, and character fates completely "
            "before writing `THE END` as the final line inside the `text` block."
            if is_final
            else "Do NOT write `THE END` yet; bridge naturally into <NEXT_CHAPTER_OPENING_FOR_CONTINUITY>."
        )

        fix_prompt = (
            f"Rewrite ONLY CHAPTER {ch_num} of the novel to fix ALL logic/continuity defects listed in <AUDIT_ISSUES_TO_FIX> "
            "while obeying <STORY_BIBLE> and <CHAPTER_PLAN> strictly.\n\n"
            f"- Target approximately {ch_target_words} words (strictly aim for {ch_min}–{ch_max} words; never truncate).\n"
            "- Use exact single-line header: `CHAPTER N:ALL CAPS TITLE` (no `#`, no `*`, Arabic numerals, no space after colon).\n"
            f"- {ending_rule}\n\n"
            "OUTPUT FORMAT:\n"
            "1. First, ONE closed ```text ... ``` block containing ONLY the corrected CHAPTER.\n"
            "2. Immediately after, ONE concise ```facts ... ``` block (4–6 short bullet lines).\n\n"
            f"<AUDIT_ISSUES_TO_FIX>\n{json.dumps(ch_issues, ensure_ascii=False, indent=2)}\n</AUDIT_ISSUES_TO_FIX>\n\n"
            f"<STORY_BIBLE>\n{bible_compact}\n</STORY_BIBLE>\n\n"
            f"<CHAPTER_PLAN>\n{plan_txt}\n</CHAPTER_PLAN>\n\n"
            f"{prev_ctx}{next_ctx}"
        )

        body_clean = ""
        new_facts: list[str] = []
        last_comp: list[str] = []
        for attempt in range(2):
            _, raw_reply, raw_json = call_responses_api(
                api_key, cfg, fix_prompt, model=novel_model, reasoning_effort=novel_effort
            )
            fix_usages.append(_record_api_usage(story_dir, "audit-autofix", novel_model, novel_effort, raw_json))
            has_closed = bool(re.search(r"```(?:text)?\s*\n.*?\n```", raw_reply, flags=re.DOTALL | re.IGNORECASE))
            body_raw, new_facts = _split_chapters_and_facts(raw_reply)
            body_clean = _clean_chapter_headers(body_raw)
            if not is_final:
                body_clean = re.sub(r"\n*\s*THE END\s*$", "", body_clean, flags=re.IGNORECASE).strip()
            last_comp = _validate_chapter_completeness(
                body_clean, ch_num, is_final=is_final, min_words=1500, has_closed_block=has_closed
            )
            if not last_comp:
                break

        if not last_comp:
            out_file = chapters_dir / f"chapter_{ch_num:02d}.txt"
            content_to_write = f"# **{title_line}**\n\n{body_clean}\n" if ch_num == 1 else f"{body_clean}\n"
            out_file.write_text(content_to_write, encoding="utf-8")
            if new_facts:
                facts_by_ch[ch_num] = f"[Ch {ch_num}] " + " | ".join(f.lstrip("-* ") for f in new_facts[:6])
            rewritten.append(ch_num)

    if rewritten:
        if facts_by_ch:
            facts_file.write_text("\n".join(facts_by_ch[c] for c in sorted(facts_by_ch)) + "\n", encoding="utf-8")
        asm_cmd = [
            sys.executable, str(SCRIPT_DIR / "pipeline_manager.py"),
            "assemble-story", "--story-id", story_id, "--title", title_line, "--compact",
        ]
        subprocess.run(asm_cmd, capture_output=True, text=True, encoding="utf-8")

    return {"applied": bool(rewritten), "rewritten_chapters": rewritten, "usages": fix_usages}


def cmd_audit_novel(args: argparse.Namespace) -> int:
    cfg = pm.load_config()
    runs_dir = pm.get_runs_dir(cfg)
    story_dir = pm.resolve_story_dir(cfg, runs_dir, args.story_id)
    full_path = story_dir / "full_story.txt"

    if not full_path.exists():
        print(json.dumps({"ok": False, "error": f"Missing {full_path}"}))
        return 1

    model, effort = _resolve_step_model(cfg, "audit")
    audit_obj, usage = _run_single_audit_pass(cfg, story_dir, args.story_id)
    auto_fix_info: dict[str, Any] = {"applied": False}

    verdict = str(audit_obj.get("verdict") or "").upper()
    if getattr(args, "auto_fix", False) and (verdict == "FAIL" or audit_obj.get("ending_resolved") is False):
        initial_audit = dict(audit_obj)
        auto_fix_info = _rewrite_failed_chapters_from_audit(cfg, story_dir, args.story_id, audit_obj)
        if auto_fix_info.get("applied"):
            audit_obj, re_usage = _run_single_audit_pass(cfg, story_dir, args.story_id)
            auto_fix_info["initial_audit"] = initial_audit
            auto_fix_info["reaudit_usage"] = re_usage

    audit_payload = {
        "ok": True,
        "story_id": args.story_id,
        "model": model,
        "reasoning_effort": effort,
        "audit": audit_obj,
        "auto_fix": auto_fix_info,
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

    # Stage 3a: Generate Blueprint FIRST so character ages/roles in blueprint.json are ready for Frame-0 image prompts.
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
            report["steps"]["generate-blueprint"] = bp_obj
            report["ok"] = False
            report["failed_step"] = "generate-blueprint"
            report["error"] = bp_obj.get("error") or (bp_proc.stderr.strip()[-500:] if bp_proc.stderr else f"exit {bp_proc.returncode}")
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 1

    report["steps"]["generate-blueprint"] = bp_obj

    # Stage 3b (parallel): Frame-0 images (TopAI SV3, now with blueprint.json character ages) + Full Novel (API).
    # As soon as Frame-0 images finish, optionally launch TopAI Video generation in parallel with Novel/Audit/CMS.
    import threading

    novel_result_box: dict[str, Any] = {}

    def _run_novel_chain() -> None:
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
        vid_cmd = [
            sys.executable,
            str(SCRIPT_DIR / "topai_api.py"),
            "run-story",
            "--story-id",
            args.story_id,
            "--mode",
            mode,
            "--workers",
            str(max(1, workers)),
        ]
        vid_max_rt = getattr(args, "video_max_runtime", None)
        if vid_max_rt is not None and int(vid_max_rt) > 0:
            vid_cmd.extend(["--max-runtime", str(int(vid_max_rt))])
        video_proc = subprocess.Popen(
            vid_cmd,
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

    # Stage 4: Logic Audit + auto-rewrite failing chapters when audit_enabled=true
    audit_enabled = bool(cfg.get("openai", {}).get("audit_enabled", True)) and not bool(getattr(args, "skip_audit", False))
    if audit_enabled:
        aud_proc = subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), "audit-novel", "--story-id", args.story_id, "--auto-fix"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=child_env,
        )
        report["steps"]["audit-novel"] = _parse_json_output(aud_proc.stdout, aud_proc.stderr)
        if report["steps"]["audit-novel"].get("auto_fix", {}).get("applied"):
            full_re_txt = (story_dir / "full_story.txt").read_text(encoding="utf-8") if (story_dir / "full_story.txt").exists() else ""
            val_cfg = cfg.get("validation", {})
            c_min = int(val_cfg.get("chapter_min_words", 2200))
            c_max = int(val_cfg.get("chapter_max_words", 2800))
            re_stats = _chapter_stats(full_re_txt, ch_min=c_min, ch_max=c_max)
            report["steps"]["generate-novel"]["chapter_stats"] = re_stats
            report["steps"]["generate-novel"]["word_count_warnings"] = [
                f"{st['header']}: {st['words']} words (target {c_min}-{c_max})"
                for st in re_stats
                if not st["within_target"]
            ]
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

    # Auto-translate Hook + 10 Scripts to VI and update master G:\VIDEO AI\TONG_HOP_SCRIPT.xlsx
    # In decoupled batch mode (--skip-excel), batch_runner.py syncs Excel periodically to avoid rewrite contention.
    excel_script = SCRIPT_DIR / "export_review_excel.py"
    if excel_script.exists() and not bool(getattr(args, "skip_excel", False)):
        try:
            subprocess.run(
                [sys.executable, str(excel_script), "--story-id", args.story_id, "--workers", "1"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=240,
            )
        except Exception:
            pass

    if video_proc is not None:
        vid_out, vid_err = video_proc.communicate()
        report["steps"]["generate-videos"] = _parse_json_output(vid_out, vid_err)
        latest_story_dir = pm.resolve_story_dir(cfg, runs_dir, args.story_id)
        check_file = pm.write_story_check_report(cfg, runs_dir, args.story_id)
        models_file = write_gpt_models_report(cfg, runs_dir, args.story_id)
        if excel_script.exists():
            try:
                subprocess.run(
                    [sys.executable, str(excel_script), "--no-translate"],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    timeout=60,
                )
            except Exception:
                pass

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
    p_aud.add_argument("--auto-fix", action="store_true", help="Automatically rewrite failing chapters when verdict is FAIL")
    p_aud.set_defaults(func=cmd_audit_novel)

    p_all = sub.add_parser("run-part1", help="Run full Part 1 (hook, scripts, parallel images+blueprint/novel, logic audit, local export)")
    p_all.add_argument("--story-id", required=True)
    p_all.add_argument("--mode", choices=["15s", "20s"], default=None)
    p_all.add_argument("--publish", action="store_true", help="Also publish Part 1 to CMS and verify link.txt")
    p_all.add_argument("--with-video", action="store_true", help="Start TopAI video generation immediately after Frame-0 images finish, in parallel with novel/CMS")
    p_all.add_argument("--video-workers", type=int, default=None, help="Override TopAI parallel video workers per story")
    p_all.add_argument("--video-max-runtime", type=int, default=None, help="Soft max runtime seconds for video phase (0=unlimited; allows batch straggler defer)")
    p_all.add_argument("--no-quota", action="store_true", help="Disable per-call provider quota polling")
    p_all.add_argument("--skip-audit", action="store_true", help="Skip the API-based logic audit step while keeping all free Python validations")
    p_all.add_argument("--skip-excel", action="store_true", help="Skip per-story Excel workbook rebuild (used by decoupled batch_runner)")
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
