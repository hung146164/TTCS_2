"""
Domain: Shared engine utilities (quota detection, transient network resilience, token usage merge, metrics builder).
Public: TransientNetworkError, _is_quota_error, _is_transient_network_error, check_internet_connectivity, compute_network_backoff_seconds, _merge_usage, _build_metrics
Depends: errno, socket, typing
CalledBy: core.engine.dispatcher, core.engine.stage_*, core.llm_runner
"""
from __future__ import annotations

import errno
import socket
from typing import Any


class TransientNetworkError(RuntimeError):
    """Raised when an operation fails due to temporary internet/DNS/transport outage (retryable without burning attempts)."""


_NETWORK_ERRNOS = {
    getattr(errno, name, -1)
    for name in (
        "ENETUNREACH",
        "EHOSTUNREACH",
        "ENETDOWN",
        "ECONNRESET",
        "ECONNABORTED",
        "ECONNREFUSED",
        "ETIMEDOUT",
        "EPIPE",
        "EAI_AGAIN",
    )
}

_NETWORK_ERROR_TOKENS = (
    "[network_error]",
    "temporary failure in name resolution",
    "failed host lookup",
    "name or service not known",
    "nodename nor servname provided",
    "getaddrinfo",
    "eai_again",
    "enotfound",
    "could not resolve host",
    "network is unreachable",
    "no route to host",
    "network unreachable",
    "connection reset",
    "connection refused",
    "connection aborted",
    "connection timed out",
    "connecttimeout",
    "connecterror",
    "readtimeout",
    "remoteprotocolerror",
    "remote end closed",
    "broken pipe",
    "econnreset",
    "etimedout",
    "econnrefused",
    "socketexception",
    "tls handshake",
    "ssl: unexpected_eof",
    "unexpected eof while reading",
    "stream disconnected",
    "http 502",
    "http 503",
    "http 504",
    "502 bad gateway",
    "503 service unavailable",
    "504 gateway timeout",
    "mất kết nối tới github actions",
    "fetch failed",
    "clientnetworkerror",
)


def _is_quota_error(message: str) -> bool:
    low = message.lower()
    return any(k in low for k in ("usage limit", "rate limit", "quota", "http 429", "too many requests", "insufficient_quota"))


def _is_transient_network_error(message: str, exc: BaseException | None = None) -> bool:
    """Detect transient internet/DNS/transport outages (strictly excluding quota/auth/code validation errors)."""
    if isinstance(exc, TransientNetworkError):
        return True
    low = (message or "").lower()
    if _is_quota_error(low):
        return False
    if any(k in low for k in ("401 unauthorized", "403 forbidden", "invalid api key", "premerge", "premergegate", "schema")):
        return False
    cur: BaseException | None = exc
    seen: set[int] = set()
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        cls_name = type(cur).__name__.lower()
        mod_name = (type(cur).__module__ or "").lower()
        if isinstance(cur, (socket.gaierror, ConnectionError, TimeoutError)):
            return True
        if isinstance(cur, OSError) and getattr(cur, "errno", None) in _NETWORK_ERRNOS:
            return True
        if "httpx" in mod_name and any(
            k in cls_name for k in ("connecterror", "connecttimeout", "readtimeout", "networkerror", "remoteprotocolerror", "pooltimeout")
        ):
            return True
        cur = cur.__cause__ or cur.__context__
    return any(tok in low for tok in _NETWORK_ERROR_TOKENS)


def compute_network_backoff_seconds(retries: int) -> int:
    """Bounded exponential backoff for network outage waiting (10s -> 20s -> 30s -> 45s -> 60s cap)."""
    schedule = (10, 20, 30, 45, 60)
    idx = max(0, min(int(retries), len(schedule) - 1))
    return schedule[idx]


def check_internet_connectivity(
    timeout: float = 3.0,
    endpoints: tuple[tuple[str, int], ...] = (
        ("1.1.1.1", 443),
        ("8.8.8.8", 443),
        ("generativelanguage.googleapis.com", 443),
    ),
) -> bool:
    """Fast TCP probe to verify outbound internet connectivity before waking network-paused jobs."""
    for host, port in endpoints:
        try:
            with socket.create_connection((host, port), timeout=timeout):
                return True
        except OSError:
            continue
    return False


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

