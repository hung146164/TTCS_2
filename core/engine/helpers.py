"""
Domain: Shared engine utilities (quota detection, token usage merge, metrics builder).
Public: _is_quota_error, _merge_usage, _build_metrics
Depends: typing
CalledBy: core.engine.dispatcher, core.engine.stage_*
"""
from __future__ import annotations

from typing import Any

def _is_quota_error(message: str) -> bool:
    low = message.lower()
    return any(k in low for k in ("usage limit", "rate limit", "quota", "http 429", "too many requests", "insufficient_quota"))


def _merge_usage(a: dict[str, Any] | None, b: dict[str, Any] | None) -> dict[str, int]:
    aa = a if isinstance(a, dict) else {}
    bb = b if isinstance(b, dict) else {}
    return {
        "input_tokens": int(aa.get("input_tokens") or 0) + int(bb.get("input_tokens") or 0),
        "output_tokens": int(aa.get("output_tokens") or 0) + int(bb.get("output_tokens") or 0),
        "thinking_tokens": int(aa.get("thinking_tokens") or 0) + int(bb.get("thinking_tokens") or 0),
        "cache_read_tokens": int(aa.get("cache_read_tokens") or 0) + int(bb.get("cache_read_tokens") or 0),
        "total_tokens": int(aa.get("total_tokens") or 0) + int(bb.get("total_tokens") or 0),
    }


def _build_metrics(meta: dict[str, Any], duration_s: float, *, extra: dict[str, Any] | None = None, usage_override: dict[str, int] | None = None) -> dict[str, Any]:
    usage = usage_override if usage_override is not None else _merge_usage(meta.get("usage"), None)
    out: dict[str, Any] = {
        "duration_s": round(float(duration_s), 1),
        "llm_calls": int(meta.get("llm_calls") or 1),
        **usage,
    }
    if extra:
        out.update(extra)
    return out

