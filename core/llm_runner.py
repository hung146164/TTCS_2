"""Unified structured JSON execution across Managed Docker CLI Workers and API providers."""
from __future__ import annotations

import asyncio
import contextvars
import json
import os
import random
import time
from typing import Any, Callable, TypeVar

import httpx
from pydantic import BaseModel

from .cli_adapters import normalize_usage_dict
from .contracts import compact_schema, parse_model_json
from .role_pools import MAX_FALLBACKS_PER_ROLE, is_failover_eligible_error

T = TypeVar("T", bound=BaseModel)

# Per-async-task callback invoked when a worker starts or fails over: (worker_name, model_used, attempt_idx, reason)
ACTIVE_WORKER_CALLBACK: contextvars.ContextVar[Callable[[str, str, int, str], None] | None] = contextvars.ContextVar(
    "ACTIVE_WORKER_CALLBACK", default=None
)
ACTIVE_EXECUTION_ID: contextvars.ContextVar[str] = contextvars.ContextVar(
    "ACTIVE_EXECUTION_ID", default=""
)
ACTIVE_LIVE_TRACE_CALLBACK: contextvars.ContextVar[Callable[[dict[str, Any]], None] | None] = contextvars.ContextVar(
    "ACTIVE_LIVE_TRACE_CALLBACK", default=None
)


async def _run_with_live_trace_poller(
    coro: Any,
    *,
    manager_url: str,
    endpoint: str,
    execution_id: str,
    conn_name: str,
    model: str,
) -> Any:
    """Poll worker `/live-trace/{execution_id}` every 1.5s while a managed CLI call is in flight."""
    cb = ACTIVE_LIVE_TRACE_CALLBACK.get()
    if not callable(cb) or not execution_id or not endpoint:
        return await coro

    try:
        cb({
            "active": True,
            "execution_id": execution_id,
            "worker_name": conn_name,
            "model": model,
            "status": f"Đang gửi yêu cầu tới {conn_name}…",
            "items": [],
            "chars_received": 0,
            "updated_at": time.time(),
        })
    except Exception:
        pass

    async def _poll() -> None:
        url = f"{manager_url}/api/workers/{endpoint}/live-trace/{execution_id}"
        try:
            async with httpx.AsyncClient(timeout=2.0) as poll_http:
                while True:
                    await asyncio.sleep(1.5)
                    try:
                        r = await poll_http.get(url)
                        if r.status_code == 200:
                            data = r.json()
                            if isinstance(data, dict) and (data.get("items") or data.get("status") or data.get("chars_received")):
                                cb(data)
                    except (httpx.HTTPError, ValueError):
                        pass
                    except Exception:
                        pass
        except asyncio.CancelledError:
            return

    poller = asyncio.create_task(_poll())
    try:
        return await coro
    finally:
        poller.cancel()
        try:
            await poller
        except asyncio.CancelledError:
            pass


class RoleNotAssignedError(RuntimeError):
    """Raised when a role has no AI connection assigned yet."""


class AgenticNotSupportedError(RuntimeError):
    """Raised when a role's connection does not support direct Agentic Workspace CLI execution."""


class StructuredRunResult(BaseModel):
    parsed: Any
    connection_name: str
    provider: str
    model: str


def _build_structured_prompt(system_prompt: str, user_prompt: str, output_type: type[BaseModel], repair_note: str = "") -> str:
    schema_text = compact_schema(output_type)
    parts = [
        system_prompt.strip(),
        "",
        "--- INPUT ---",
        user_prompt.strip(),
        "",
        "--- OUTPUT CONTRACT ---",
        "QUAN TRỌNG: KHÔNG gọi bất kỳ công cụ (tool) nào, KHÔNG tự tạo/ghi file hay artifact ngoài. Hãy trả lời TRỰC TIẾP bằng DUY NHẤT một đối tượng JSON hợp lệ khớp chính xác JSON Schema bên dưới. Không viết markdown fence, không thêm giải thích ngoài JSON.",
        schema_text,
    ]
    if repair_note:
        parts.extend(["", "--- REPAIR INSTRUCTION ---", repair_note])
    return "\n".join(parts)


def _normalize_usage(raw: dict[str, Any] | None) -> dict[str, int]:
    return normalize_usage_dict(raw)


def _merge_usage(a: dict[str, int], b: dict[str, int]) -> dict[str, int]:
    return {
        "input_tokens": int(a.get("input_tokens", 0)) + int(b.get("input_tokens", 0)),
        "output_tokens": int(a.get("output_tokens", 0)) + int(b.get("output_tokens", 0)),
        "thinking_tokens": int(a.get("thinking_tokens", 0)) + int(b.get("thinking_tokens", 0)),
        "cache_read_tokens": int(a.get("cache_read_tokens", 0)) + int(b.get("cache_read_tokens", 0)),
        "total_tokens": int(a.get("total_tokens", 0)) + int(b.get("total_tokens", 0)),
    }


def _load_inline_images(image_paths: list[str] | None) -> list[tuple[str, str]]:
    """Read up to 3 local PNG/JPEG screenshots into `(mime_type, base64_data)` pairs."""
    if not image_paths:
        return []
    import base64
    from pathlib import Path

    out: list[tuple[str, str]] = []
    for raw in image_paths[:3]:
        p = Path(str(raw))
        if not p.is_file():
            continue
        try:
            raw_bytes = p.read_bytes()
        except OSError:
            continue
        if not raw_bytes or len(raw_bytes) > 4 * 1024 * 1024:
            continue
        ext = p.suffix.lower()
        mime = "image/jpeg" if ext in (".jpg", ".jpeg") else ("image/webp" if ext == ".webp" else "image/png")
        out.append((mime, base64.b64encode(raw_bytes).decode("ascii")))
    return out


async def _call_api_provider(
    *,
    provider: str,
    endpoint: str,
    model: str,
    secret: str,
    system_prompt: str,
    user_prompt: str,
    timeout_seconds: int,
    json_mode: bool = True,
    image_paths: list[str] | None = None,
) -> tuple[str, dict[str, int]]:
    headers: dict[str, str] = {}
    inline_images = _load_inline_images(image_paths)
    url = endpoint.rstrip("/") + "/chat/completions"
    user_msg_content: Any = user_prompt
    if inline_images:
        user_msg_content = [{"type": "text", "text": user_prompt}] + [
            {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}}
            for mime, b64 in inline_images
        ]
    payload: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_msg_content},
        ],
        "temperature": 0.2,
    }
    if secret:
        headers["Authorization"] = f"Bearer {secret}"

    if provider == "openai":
        url = endpoint.rstrip("/") + "/responses"
        oai_input: Any = user_prompt
        if inline_images:
            oai_input = [{
                "role": "user",
                "content": [{"type": "input_text", "text": user_prompt}] + [
                    {"type": "input_image", "image_url": f"data:{mime};base64,{b64}"}
                    for mime, b64 in inline_images
                ],
            }]
        payload = {
            "model": model,
            "instructions": system_prompt,
            "input": oai_input,
            "store": False,
        }
    elif provider == "anthropic":
        url = endpoint.rstrip("/") + "/messages"
        headers = {"x-api-key": secret, "anthropic-version": "2023-06-01"}
        ant_content: Any = user_prompt
        if inline_images:
            ant_content = [{"type": "text", "text": user_prompt}] + [
                {"type": "image", "source": {"type": "base64", "media_type": mime, "data": b64}}
                for mime, b64 in inline_images
            ]
        payload = {
            "model": model,
            "system": system_prompt,
            "messages": [{"role": "user", "content": ant_content}],
            "max_tokens": 4096,
        }
    elif provider == "gemini":
        clean_model = model.strip().removeprefix("gemini/").removeprefix("models/")
        url = f"{endpoint.rstrip('/')}/models/{clean_model}:generateContent"
        headers = {"x-goog-api-key": secret}
        gen_cfg: dict[str, Any] = {"temperature": 0.2}
        if json_mode:
            gen_cfg["responseMimeType"] = "application/json"
        gem_parts: list[dict[str, Any]] = [{"text": user_prompt}]
        for mime, b64 in inline_images:
            gem_parts.append({"inline_data": {"mime_type": mime, "data": b64}})
        payload = {
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"parts": gem_parts}],
            "generationConfig": gen_cfg,
        }

    _RETRYABLE_HTTP_STATUSES = (429, 500, 502, 503, 529)
    max_retries = 2
    async with httpx.AsyncClient(timeout=timeout_seconds, follow_redirects=False) as client:
        response: httpx.Response | None = None
        for attempt in range(max_retries + 1):
            try:
                response = await client.post(url, headers=headers, json=payload)
            except httpx.TransportError:
                if attempt >= max_retries:
                    raise
                await asyncio.sleep((2.0 * (3 ** attempt)) + random.uniform(0.0, 0.75))
                continue
            if response.status_code in _RETRYABLE_HTTP_STATUSES and attempt < max_retries:
                ra = response.headers.get("retry-after")
                delay = 0.0
                if ra:
                    try:
                        delay = min(15.0, max(0.5, float(ra)))
                    except ValueError:
                        delay = 0.0
                if not delay:
                    delay = (2.0 * (3 ** attempt)) + random.uniform(0.0, 0.75)
                await asyncio.sleep(delay)
                continue
            break
        assert response is not None
        if response.status_code >= 300:
            detail = response.text[:700]
            if secret:
                detail = detail.replace(secret, "[REDACTED]")
            raise RuntimeError(f"{provider} HTTP {response.status_code}: {detail}")
        data = response.json()

    if provider == "openai":
        usage = _normalize_usage(data.get("usage"))
        if isinstance(data.get("output_text"), str) and data["output_text"].strip():
            return data["output_text"], usage
        chunks: list[str] = []
        for item in data.get("output") or []:
            for part in item.get("content") or []:
                if isinstance(part.get("text"), str):
                    chunks.append(part["text"])
        return "\n".join(chunks), usage
    if provider == "anthropic":
        usage = _normalize_usage(data.get("usage"))
        return "\n".join(
            part.get("text", "") for part in (data.get("content") or []) if part.get("type") == "text"
        ), usage
    if provider == "gemini":
        usage = _normalize_usage(data.get("usageMetadata"))
        candidates = data.get("candidates") or []
        if not candidates:
            raise RuntimeError("Gemini không trả về candidate nào")
        parts = (candidates[0].get("content") or {}).get("parts") or []
        return "\n".join(p.get("text", "") for p in parts if isinstance(p.get("text"), str)), usage
    usage = _normalize_usage(data.get("usage"))
    choices = data.get("choices") or []
    if not choices:
        raise RuntimeError("Provider không trả về choices nào")
    return str((choices[0].get("message") or {}).get("content") or ""), usage


class RoleLLMRunner:
    """Resolves a role's assigned AI connection and executes a schema-validated JSON call."""

    def __init__(self, resolve_role_connection: Callable[[str], dict[str, Any] | None]):
        self.resolve_role_connection = resolve_role_connection
        self._conn_locks: dict[str, asyncio.Lock] = {}
        self._active_exec_conns: dict[str, dict[str, Any]] = {}
        self._conn_cooldowns: dict[str, tuple[float, str]] = {}

    def mark_connection_unhealthy(self, conn: dict[str, Any], reason: str = "", *, cooldown_seconds: float | None = None) -> None:
        ident = self._conn_identity(conn)
        if not ident:
            return
        if cooldown_seconds is None:
            low = str(reason or "").lower()
            is_q = any(k in low for k in ("quota", "rate limit", "429", "resource_exhausted", "limit exceeded"))
            cooldown_seconds = 300.0 if is_q else 90.0
        cooldowns = getattr(self, "_conn_cooldowns", None)
        if cooldowns is None:
            cooldowns = {}
            self._conn_cooldowns = cooldowns
        cooldowns[ident] = (time.monotonic() + max(1.0, float(cooldown_seconds)), str(reason or "")[:200])

    def clear_connection_cooldown(self, conn: dict[str, Any]) -> None:
        ident = self._conn_identity(conn)
        cooldowns = getattr(self, "_conn_cooldowns", None)
        if ident and isinstance(cooldowns, dict):
            cooldowns.pop(ident, None)

    def _is_connection_in_cooldown(self, conn: dict[str, Any]) -> bool:
        ident = self._conn_identity(conn)
        cooldowns = getattr(self, "_conn_cooldowns", None)
        if not ident or not isinstance(cooldowns, dict):
            return False
        entry = cooldowns.get(ident)
        if not entry:
            return False
        if time.monotonic() >= entry[0]:
            cooldowns.pop(ident, None)
            return False
        return True

    def _lock_for(self, conn_key: str) -> asyncio.Lock:
        lock = self._conn_locks.get(conn_key)
        if lock is None:
            lock = asyncio.Lock()
            self._conn_locks[conn_key] = lock
        return lock

    @staticmethod
    def _conn_identity(conn: dict[str, Any]) -> str:
        return str(
            conn.get("id")
            or conn.get("worker_id")
            or f"{conn.get('provider','')}|{conn.get('endpoint','')}|{conn.get('model','')}|{conn.get('name','')}"
        ).strip()

    def resolve_failover_chain(
        self,
        role: str,
        seat: str | None = None,
    ) -> list[tuple[dict[str, Any], dict[str, Any]]]:
        """
        Return ordered deduplicated `[(conn, seat_meta), ...]` for `(role, seat)`:
        1. Primary resolved seat (`role:seat` or base `role`).
        2. If `seat` is a specialist (not `dev_1/2/3`) and distinct from base `role`, base `role`.
        3. Ordered role fallback slots `role:fallback_1` .. `role:fallback_N`.
        """
        resolver = getattr(self, "resolve_role_connection", None)
        chain: list[tuple[dict[str, Any], dict[str, Any]]] = []
        seen: set[str] = set()

        primary_conn, primary_meta = self.resolve_seat(role, seat)
        if primary_conn:
            ident = self._conn_identity(primary_conn)
            if ident:
                seen.add(ident)
            chain.append((primary_conn, primary_meta))

        if not callable(resolver):
            return chain

        seat_clean = (seat or "").strip()
        if seat_clean and seat_clean not in ("dev_1", "dev_2", "dev_3") and primary_meta.get("resolved_seat") != role:
            base_conn = resolver(role)
            if base_conn:
                ident = self._conn_identity(base_conn)
                if ident and ident not in seen:
                    seen.add(ident)
                    chain.append((
                        base_conn,
                        {
                            "requested_seat": primary_meta.get("requested_seat") or f"{role}:{seat_clean}",
                            "resolved_seat": role,
                            "is_fallback": True,
                            "distinct_from_base_role": False,
                            "connection_id": str(base_conn.get("id") or base_conn.get("name") or ""),
                        },
                    ))

        for idx in range(1, MAX_FALLBACKS_PER_ROLE + 1):
            fb_key = f"{role}:fallback_{idx}"
            fb_conn = resolver(fb_key)
            if not fb_conn:
                continue
            ident = self._conn_identity(fb_conn)
            if ident and ident in seen:
                continue
            if ident:
                seen.add(ident)
            chain.append((
                fb_conn,
                {
                    "requested_seat": primary_meta.get("requested_seat") or (f"{role}:{seat_clean}" if seat_clean else role),
                    "resolved_seat": fb_key,
                    "is_fallback": True,
                    "distinct_from_base_role": True,
                    "connection_id": str(fb_conn.get("id") or fb_conn.get("name") or ""),
                },
            ))

        # Sibling-seat spillover for parallel Coding seats (`dev_1`, `dev_2`, `dev_3`)
        if role == "Coding" and seat_clean in ("dev_1", "dev_2", "dev_3"):
            for sib in ("dev_1", "dev_2", "dev_3"):
                if sib == seat_clean:
                    continue
                sib_key = f"Coding:{sib}"
                sib_conn = resolver(sib_key)
                if not sib_conn:
                    continue
                ident = self._conn_identity(sib_conn)
                if ident and ident in seen:
                    continue
                if ident:
                    seen.add(ident)
                chain.append((
                    sib_conn,
                    {
                        "requested_seat": primary_meta.get("requested_seat") or f"Coding:{seat_clean}",
                        "resolved_seat": sib_key,
                        "is_fallback": True,
                        "distinct_from_base_role": True,
                        "connection_id": str(sib_conn.get("id") or sib_conn.get("name") or ""),
                    },
                ))

        # Circuit breaker: stably prioritize healthy (non-cooled-down) connections ahead of cooled-down ones
        healthy = [item for item in chain if not self._is_connection_in_cooldown(item[0])]
        cooled = [item for item in chain if self._is_connection_in_cooldown(item[0])]
        return healthy + cooled

    def resolve_seat(self, role: str, seat: str | None = None) -> tuple[dict[str, Any] | None, dict[str, Any]]:
        """
        Resolve `(role, seat)` with transparent fallback:
        `f"{role}:{seat}"` -> base `role`.
        Always returns explicit fallback metadata so UI & telemetry never confuse fallback with true escalation.
        """
        resolver = getattr(self, "resolve_role_connection", None)
        if not callable(resolver):
            return None, {
                "requested_seat": f"{role}:{seat}" if seat else role,
                "resolved_seat": "",
                "is_fallback": bool(seat),
                "distinct_from_base_role": False,
                "connection_id": "",
            }
        seat_clean = (seat or "").strip()
        if seat_clean:
            seat_key = f"{role}:{seat_clean}"
            seat_conn = resolver(seat_key)
            base_conn = resolver(role)
            if seat_conn:
                base_id = (base_conn or {}).get("id") or (base_conn or {}).get("name") or ""
                seat_id = seat_conn.get("id") or seat_conn.get("name") or ""
                distinct = bool(seat_id and seat_id != base_id)
                return seat_conn, {
                    "requested_seat": seat_key,
                    "resolved_seat": seat_key,
                    "is_fallback": False,
                    "distinct_from_base_role": distinct,
                    "connection_id": seat_id,
                }
            if base_conn:
                base_id = base_conn.get("id") or base_conn.get("name") or ""
                return base_conn, {
                    "requested_seat": seat_key,
                    "resolved_seat": role,
                    "is_fallback": True,
                    "distinct_from_base_role": False,
                    "connection_id": base_id,
                }
            return None, {
                "requested_seat": seat_key,
                "resolved_seat": "",
                "is_fallback": True,
                "distinct_from_base_role": False,
                "connection_id": "",
            }
        base_conn = resolver(role)
        base_id = (base_conn or {}).get("id") or (base_conn or {}).get("name") or ""
        return base_conn, {
            "requested_seat": role,
            "resolved_seat": role if base_conn else "",
            "is_fallback": False,
            "distinct_from_base_role": False,
            "connection_id": base_id,
        }

    def resolve_cross_ai_reviewer_role(
        self,
        author_role: str,
        preferred_roles: tuple[str, ...] = ("PM", "QA", "Architect", "Coding"),
    ) -> tuple[str, dict[str, Any]]:
        """
        Pick a reviewer role backed by a DIFFERENT AI provider / CLI / worker than `author_role` whenever available
        (true Cross-AI Peer Review, e.g. Codex reviewing Antigravity/Gemini or Claude reviewing Codex).
        Falls back gracefully to the first available preferred role if only one connection is configured.
        """
        resolver = getattr(self, "resolve_role_connection", None)
        if not callable(resolver):
            fallback = next((r for r in preferred_roles if r != author_role), preferred_roles[0])
            return fallback, {
                "author_role": author_role,
                "reviewer_role": fallback,
                "cross_provider": False,
                "author_connection": "",
                "reviewer_connection": "",
            }

        author_conn = resolver(author_role) or {}
        author_id = str(author_conn.get("id") or author_conn.get("name") or "")
        author_sig = (
            str(author_conn.get("provider") or "").lower(),
            str(author_conn.get("cli_tool") or "").lower(),
            str(author_conn.get("model") or "").lower(),
            str(author_conn.get("worker_id") or "").lower(),
        )

        # Pass 1: Prefer truly different provider/CLI/model
        same_provider_distinct_conn: tuple[str, dict[str, Any]] | None = None
        first_available: tuple[str, dict[str, Any]] | None = None
        for cand_role in preferred_roles:
            if cand_role == author_role:
                continue
            cand_conn = resolver(cand_role)
            if not cand_conn:
                continue
            cand_id = str(cand_conn.get("id") or cand_conn.get("name") or "")
            cand_sig = (
                str(cand_conn.get("provider") or "").lower(),
                str(cand_conn.get("cli_tool") or "").lower(),
                str(cand_conn.get("model") or "").lower(),
                str(cand_conn.get("worker_id") or "").lower(),
            )
            if first_available is None:
                first_available = (cand_role, cand_conn)
            # True cross-AI: different provider/CLI/model family
            if author_conn and (cand_sig[0] != author_sig[0] or cand_sig[1] != author_sig[1] or cand_sig[2] != author_sig[2]):
                return cand_role, {
                    "author_role": author_role,
                    "reviewer_role": cand_role,
                    "cross_provider": True,
                    "author_connection": str(author_conn.get("name") or author_id),
                    "reviewer_connection": str(cand_conn.get("name") or cand_id),
                }
            if same_provider_distinct_conn is None and cand_id and cand_id != author_id:
                same_provider_distinct_conn = (cand_role, cand_conn)

        picked = same_provider_distinct_conn or first_available
        if picked:
            p_role, p_conn = picked
            return p_role, {
                "author_role": author_role,
                "reviewer_role": p_role,
                "cross_provider": bool(same_provider_distinct_conn),
                "author_connection": str(author_conn.get("name") or author_id),
                "reviewer_connection": str(p_conn.get("name") or p_conn.get("id") or ""),
            }
        fallback = next((r for r in preferred_roles if r != author_role), author_role)
        return fallback, {
            "author_role": author_role,
            "reviewer_role": fallback,
            "cross_provider": False,
            "author_connection": str(author_conn.get("name") or author_id),
            "reviewer_connection": "",
        }

    async def cancel_execution(self, *, role: str, seat: str | None = None, execution_id: str = "") -> bool:
        """Ask the managed worker controlling `(role, seat)` (or active failover worker) to stop `execution_id`."""
        if not execution_id:
            return True
        active_map = getattr(self, "_active_exec_conns", None)
        conn = active_map.get(execution_id) if isinstance(active_map, dict) else None
        if not conn:
            conn, _ = self.resolve_seat(role, seat)
        if not conn or conn.get("provider") != "managed":
            return True
        endpoint = conn.get("endpoint") or ""
        if not endpoint:
            return True
        manager_url = os.environ.get("WORKER_MANAGER_URL", "http://127.0.0.1:8060").rstrip("/")
        try:
            async with httpx.AsyncClient(timeout=12) as http:
                res = await http.post(f"{manager_url}/api/workers/{endpoint}/cancel/{execution_id}")
                if res.status_code == 200:
                    return bool(res.json().get("stopped", True))
                return False
        except Exception:
            return False

    async def invoke_json(
        self,
        *,
        role: str,
        system_prompt: str,
        user_prompt: str,
        output_type: type[T],
        timeout_seconds: int = 180,
        seat: str | None = None,
        execution_id: str = "",
        image_paths: list[str] | None = None,
        image_rels: list[str] | None = None,
        session_id: str = "",
    ) -> tuple[T, dict[str, Any]]:
        chain = self.resolve_failover_chain(role, seat)
        if not chain:
            requested = f"{role}:{seat}" if seat else role
            raise RoleNotAssignedError(
                f"Vai trò {requested} chưa được gắn kết nối AI. Hãy vào tab Đội ngũ AI để gán kết nối (API hoặc Worker) cho {role}."
            )

        primary_name = str(chain[0][0].get("name") or role)
        first_failover_reason = ""
        active_map = getattr(self, "_active_exec_conns", None)
        eff_exec_id = execution_id or ACTIVE_EXECUTION_ID.get() or ""

        for idx, (conn, seat_meta) in enumerate(chain):
            provider = conn["provider"]
            model = conn.get("model") or ""
            endpoint = conn.get("endpoint") or ""
            secret = conn.get("secret") or ""
            conn_name = conn.get("name") or role
            lock_key = str(conn.get("worker_id") or conn.get("id") or conn_name)
            try:
                async with self._lock_for(lock_key):
                    cb = ACTIVE_WORKER_CALLBACK.get()
                    if callable(cb):
                        try:
                            cb(conn_name, model, idx, first_failover_reason if idx > 0 else "")
                        except Exception:
                            pass
                    if eff_exec_id and isinstance(active_map, dict):
                        active_map[eff_exec_id] = conn
                    try:
                        parsed, meta = await self._invoke_json_locked(
                            role=role,
                            provider=provider,
                            model=model,
                            endpoint=endpoint,
                            secret=secret,
                            conn_name=conn_name,
                            conn=conn,
                            system_prompt=system_prompt,
                            user_prompt=user_prompt,
                            output_type=output_type,
                            timeout_seconds=timeout_seconds,
                            execution_id=eff_exec_id,
                            image_paths=image_paths,
                            image_rels=image_rels,
                            session_id=session_id if idx == 0 else "",
                        )
                    finally:
                        if eff_exec_id and isinstance(active_map, dict):
                            active_map.pop(eff_exec_id, None)
                    meta["seat"] = seat_meta
                    meta["worker_id"] = str(conn.get("worker_id") or endpoint or "")
                    self.clear_connection_cooldown(conn)
                    if idx > 0:
                        meta["failover"] = {
                            "used": True,
                            "from_connection": primary_name,
                            "to_connection": conn_name,
                            "fallback_slot": str(seat_meta.get("resolved_seat") or ""),
                            "reason": first_failover_reason[:240],
                            "attempts": idx + 1,
                        }
                    return parsed, meta
            except Exception as exc:
                if is_failover_eligible_error(exc):
                    self.mark_connection_unhealthy(conn, str(exc))
                    if idx < len(chain) - 1:
                        if not first_failover_reason:
                            first_failover_reason = str(exc)
                        continue
                raise

        raise RuntimeError(f"Gọi AI cho role {role} thất bại trên toàn bộ model chính và dự phòng.")

    async def _invoke_json_locked(
        self,
        *,
        role: str,
        provider: str,
        model: str,
        endpoint: str,
        secret: str,
        conn_name: str,
        conn: dict[str, Any],
        system_prompt: str,
        user_prompt: str,
        output_type: type[T],
        timeout_seconds: int,
        execution_id: str = "",
        image_paths: list[str] | None = None,
        image_rels: list[str] | None = None,
        session_id: str = "",
    ) -> tuple[T, dict[str, Any]]:

        repair_note = ""
        last_error: Exception | None = None
        acc_usage = _normalize_usage(None)
        returned_sid = session_id
        resumed_flag = False
        for attempt in range(2):
            full_prompt = _build_structured_prompt(system_prompt, user_prompt, output_type, repair_note)
            try:
                if provider == "managed":
                    manager_url = os.environ.get("WORKER_MANAGER_URL", "http://127.0.0.1:8060").rstrip("/")
                    run_payload: dict[str, Any] = {
                        "prompt": full_prompt,
                        "timeout_seconds": timeout_seconds,
                        "execution_id": execution_id,
                        "reasoning_effort": "medium",
                    }
                    if image_rels:
                        run_payload["image_rels"] = list(image_rels[:3])
                    if returned_sid:
                        run_payload["session_id"] = returned_sid

                    async def _do_post_json() -> dict[str, Any]:
                        async with httpx.AsyncClient(timeout=timeout_seconds + 25) as http:
                            res = await http.post(
                                f"{manager_url}/api/workers/{endpoint}/run",
                                json=run_payload,
                            )
                            if res.status_code != 200:
                                try:
                                    detail = res.json().get("detail", res.text[:500])
                                except ValueError:
                                    detail = res.text[:500]
                                raise RuntimeError(f"Worker {conn_name}: {detail}")
                            return res.json()

                    body = await _run_with_live_trace_poller(
                        _do_post_json(),
                        manager_url=manager_url,
                        endpoint=endpoint,
                        execution_id=execution_id,
                        conn_name=conn_name,
                        model=model,
                    )
                    raw_text = str(body.get("text") or "")
                    used_model = str(body.get("model") or model or "CLI default")
                    acc_usage = _merge_usage(acc_usage, _normalize_usage(body.get("usage")))
                    if body.get("session_id"):
                        returned_sid = str(body.get("session_id") or "")
                    resumed_flag = bool(body.get("resumed"))
                elif provider in ("openai", "gemini", "anthropic", "groq", "compatible"):
                    tcb = ACTIVE_LIVE_TRACE_CALLBACK.get()
                    if callable(tcb):
                        try:
                            tcb({
                                "active": True,
                                "worker_name": conn_name,
                                "model": model,
                                "status": f"Đang chờ phản hồi từ {conn_name} ({model})…",
                                "items": [],
                                "chars_received": 0,
                                "updated_at": time.time(),
                            })
                        except Exception:
                            pass
                    schema_user = (
                        f"{user_prompt}\n\nTrả về DUY NHẤT 1 đối tượng JSON hợp lệ khớp JSON Schema:\n"
                        f"{compact_schema(output_type)}"
                        + (f"\n\nLần trước lỗi schema, hãy sửa lại toàn bộ JSON:\n{repair_note}" if repair_note else "")
                    )
                    raw_text, call_usage = await _call_api_provider(
                        provider=provider,
                        endpoint=endpoint,
                        model=model,
                        secret=secret,
                        system_prompt=system_prompt,
                        user_prompt=schema_user,
                        timeout_seconds=timeout_seconds,
                        image_paths=image_paths,
                    )
                    used_model = model
                    acc_usage = _merge_usage(acc_usage, call_usage)
                else:
                    raise RuntimeError(
                        f"Kết nối {conn_name} dùng loại {provider} không hỗ trợ chạy trong Docker. Hãy dùng Worker được quản lý hoặc API."
                    )

                parsed = parse_model_json(output_type, raw_text)
                return parsed, {
                    "connection_name": conn_name,
                    "provider": provider,
                    "model": used_model,
                    "usage": acc_usage,
                    "llm_calls": attempt + 1,
                    "session_id": returned_sid,
                    "resumed": resumed_flag,
                }
            except Exception as exc:
                last_error = exc
                err_str = str(exc)
                if secret:
                    err_str = err_str.replace(secret, "[REDACTED]")
                # Only retry automatically on JSON/schema parsing failures, not auth/quota errors
                if attempt == 0 and isinstance(exc, (ValueError, json.JSONDecodeError)):
                    repair_note = (
                        f"Output trước không hợp lệ ({err_str[:400]}). "
                        "TUYỆT ĐỐI KHÔNG gọi tool hay tạo file ngoài — hãy in TRỰC TIẾP DUY NHẤT 1 đối tượng JSON hợp lệ đúng schema."
                    )
                    continue
                raise RuntimeError(err_str) from exc

        raise RuntimeError(f"Gọi AI cho role {role} thất bại: {last_error}")

    async def invoke_text(
        self,
        *,
        role: str,
        system_prompt: str,
        user_prompt: str,
        timeout_seconds: int = 240,
        seat: str | None = None,
        execution_id: str = "",
    ) -> tuple[str, dict[str, Any]]:
        """Execute a raw text completion with automatic failover down the role's fallback chain."""
        chain = self.resolve_failover_chain(role, seat)
        if not chain:
            requested = f"{role}:{seat}" if seat else role
            raise RoleNotAssignedError(
                f"Vai trò {requested} chưa được gắn kết nối AI. Hãy vào tab Đội ngũ AI để gán kết nối (API hoặc Worker) cho {role}."
            )

        primary_name = str(chain[0][0].get("name") or role)
        first_failover_reason = ""
        active_map = getattr(self, "_active_exec_conns", None)
        eff_exec_id = execution_id or ACTIVE_EXECUTION_ID.get() or ""

        for idx, (conn, seat_meta) in enumerate(chain):
            provider = conn["provider"]
            model = conn.get("model") or ""
            endpoint = conn.get("endpoint") or ""
            secret = conn.get("secret") or ""
            conn_name = conn.get("name") or role
            lock_key = str(conn.get("worker_id") or conn.get("id") or conn_name)
            try:
                async with self._lock_for(lock_key):
                    cb = ACTIVE_WORKER_CALLBACK.get()
                    if callable(cb):
                        try:
                            cb(conn_name, model, idx, first_failover_reason if idx > 0 else "")
                        except Exception:
                            pass
                    if eff_exec_id and isinstance(active_map, dict):
                        active_map[eff_exec_id] = conn
                    try:
                        acc_usage = _normalize_usage(None)
                        used_model = model
                        for attempt in range(2):
                            retry_hint = (
                                "\n\nLƯU Ý QUAN TRỌNG: Lần gọi trước trả về nội dung rỗng. "
                                "KHÔNG gọi tool, hãy in TRỰC TIẾP các khối <<<SUMMARY>>> và <<<PATCH:...>>> hoặc <<<FILE:...>>> ngay bây giờ."
                                if attempt > 0
                                else ""
                            )
                            full_prompt = f"{system_prompt.strip()}\n\n--- INPUT ---\n{user_prompt.strip()}{retry_hint}"
                            if provider == "managed":
                                manager_url = os.environ.get("WORKER_MANAGER_URL", "http://127.0.0.1:8060").rstrip("/")

                                async def _do_post_text() -> dict[str, Any]:
                                    async with httpx.AsyncClient(timeout=timeout_seconds + 25) as http:
                                        res = await http.post(
                                            f"{manager_url}/api/workers/{endpoint}/run",
                                            json={"prompt": full_prompt, "timeout_seconds": timeout_seconds, "execution_id": eff_exec_id},
                                        )
                                        if res.status_code != 200:
                                            try:
                                                detail = res.json().get("detail", res.text[:500])
                                            except ValueError:
                                                detail = res.text[:500]
                                            raise RuntimeError(f"Worker {conn_name}: {detail}")
                                        return res.json()

                                body = await _run_with_live_trace_poller(
                                    _do_post_text(),
                                    manager_url=manager_url,
                                    endpoint=endpoint,
                                    execution_id=eff_exec_id,
                                    conn_name=conn_name,
                                    model=model,
                                )
                                raw_text = str(body.get("text") or "")
                                used_model = str(body.get("model") or model or "CLI default")
                                acc_usage = _merge_usage(acc_usage, _normalize_usage(body.get("usage")))
                            elif provider in ("openai", "gemini", "anthropic", "groq", "compatible"):
                                tcb = ACTIVE_LIVE_TRACE_CALLBACK.get()
                                if callable(tcb):
                                    try:
                                        tcb({
                                            "active": True,
                                            "worker_name": conn_name,
                                            "model": model,
                                            "status": f"Đang chờ phản hồi từ {conn_name} ({model})…",
                                            "items": [],
                                            "chars_received": 0,
                                            "updated_at": time.time(),
                                        })
                                    except Exception:
                                        pass
                                raw_text, call_usage = await _call_api_provider(
                                    provider=provider,
                                    endpoint=endpoint,
                                    model=model,
                                    secret=secret,
                                    system_prompt=system_prompt,
                                    user_prompt=user_prompt + retry_hint,
                                    timeout_seconds=timeout_seconds,
                                    json_mode=False,
                                )
                                used_model = model
                                acc_usage = _merge_usage(acc_usage, call_usage)
                            else:
                                raise RuntimeError(
                                    f"Kết nối {conn_name} dùng loại {provider} không hỗ trợ chạy trong Docker."
                                )
                            if raw_text.strip():
                                self.clear_connection_cooldown(conn)
                                meta: dict[str, Any] = {
                                    "connection_name": conn_name,
                                    "provider": provider,
                                    "model": used_model,
                                    "usage": acc_usage,
                                    "llm_calls": attempt + 1,
                                    "seat": seat_meta,
                                }
                                if idx > 0:
                                    meta["failover"] = {
                                        "used": True,
                                        "from_connection": primary_name,
                                        "to_connection": conn_name,
                                        "fallback_slot": str(seat_meta.get("resolved_seat") or ""),
                                        "reason": first_failover_reason[:240],
                                        "attempts": idx + 1,
                                    }
                                return raw_text, meta
                        raise ValueError("Model trả về nội dung rỗng")
                    finally:
                        if eff_exec_id and isinstance(active_map, dict):
                            active_map.pop(eff_exec_id, None)
            except Exception as exc:
                if is_failover_eligible_error(exc):
                    self.mark_connection_unhealthy(conn, str(exc))
                    if idx < len(chain) - 1:
                        if not first_failover_reason:
                            first_failover_reason = str(exc)
                        continue
                raise

        raise RuntimeError(f"Gọi AI text cho role {role} thất bại trên toàn bộ model chính và dự phòng.")

    async def invoke_agentic_workspace(
        self,
        *,
        role: str,
        prompt: str,
        workdir_rel: str,
        timeout_seconds: int = 1800,
        seat: str | None = None,
        execution_id: str = "",
        session_id: str = "",
        allow_network: bool = False,
    ) -> tuple[str, dict[str, Any]]:
        """Run a multi-turn Agentic CLI coding session inside an isolated worktree, with failover across managed fallbacks."""
        chain = self.resolve_failover_chain(role, seat)
        if not chain:
            requested = f"{role}:{seat}" if seat else role
            raise RoleNotAssignedError(
                f"Vai trò {requested} chưa được gắn kết nối AI. Hãy vào tab Đội ngũ AI để gán kết nối (API hoặc Worker) cho {role}."
            )

        managed_chain = [(c, m) for (c, m) in chain if c.get("provider") == "managed"]
        has_api_fallback = any(c.get("provider") != "managed" for (c, _m) in chain)
        if not managed_chain:
            provider = chain[0][0].get("provider") or "unknown"
            raise AgenticNotSupportedError(f"Provider {provider} không hỗ trợ Agentic Workspace trực tiếp")

        primary_name = str(managed_chain[0][0].get("name") or role)
        first_failover_reason = ""
        active_map = getattr(self, "_active_exec_conns", None)
        eff_exec_id = execution_id or ACTIVE_EXECUTION_ID.get() or ""

        for idx, (conn, seat_meta) in enumerate(managed_chain):
            provider = conn["provider"]
            model = conn.get("model") or ""
            endpoint = conn.get("endpoint") or ""
            conn_name = conn.get("name") or role
            worker_id = str(conn.get("worker_id") or endpoint or "")
            lock_key = str(conn.get("worker_id") or conn.get("id") or conn_name)
            try:
                async with self._lock_for(lock_key):
                    cb = ACTIVE_WORKER_CALLBACK.get()
                    if callable(cb):
                        try:
                            cb(conn_name, model, idx, first_failover_reason if idx > 0 else "")
                        except Exception:
                            pass
                    if eff_exec_id and isinstance(active_map, dict):
                        active_map[eff_exec_id] = conn
                    try:
                        manager_url = os.environ.get("WORKER_MANAGER_URL", "http://127.0.0.1:8060").rstrip("/")
                        agentic_payload: dict[str, Any] = {
                            "prompt": prompt,
                            "workdir_rel": workdir_rel,
                            "timeout_seconds": timeout_seconds,
                            "execution_id": eff_exec_id,
                            "allow_network": bool(allow_network),
                        }
                        if session_id and idx == 0:
                            agentic_payload["session_id"] = session_id

                        async def _do_post_agentic() -> dict[str, Any]:
                            async with httpx.AsyncClient(timeout=timeout_seconds + 30) as http:
                                res = await http.post(
                                    f"{manager_url}/api/workers/{endpoint}/run-agentic",
                                    json=agentic_payload,
                                )
                                if res.status_code in (404, 501):
                                    raise AgenticNotSupportedError(f"Worker {conn_name} chưa hỗ trợ Agentic Workspace ({res.status_code})")
                                if res.status_code != 200:
                                    try:
                                        detail = res.json().get("detail", res.text[:500])
                                    except ValueError:
                                        detail = res.text[:500]
                                    raise RuntimeError(f"Worker {conn_name}: {detail}")
                                return res.json()

                        body = await _run_with_live_trace_poller(
                            _do_post_agentic(),
                            manager_url=manager_url,
                            endpoint=endpoint,
                            execution_id=eff_exec_id,
                            conn_name=conn_name,
                            model=model,
                        )
                    finally:
                        if eff_exec_id and isinstance(active_map, dict):
                            active_map.pop(eff_exec_id, None)
                    summary = str(body.get("text") or "").strip() or "Agentic Coding đã cập nhật mã nguồn trong worktree."
                    used_model = str(body.get("model") or model or "CLI default")
                    usage = _normalize_usage(body.get("usage"))
                    meta: dict[str, Any] = {
                        "connection_name": conn_name,
                        "provider": provider,
                        "model": used_model,
                        "usage": usage,
                        "llm_calls": 1,
                        "num_turns": int(body.get("num_turns") or 1),
                        "mode": "agentic_workspace",
                        "seat": seat_meta,
                        "session_id": str(body.get("session_id") or (session_id if idx == 0 else "") or ""),
                        "resumed": bool(body.get("resumed")),
                        "worker_id": worker_id,
                    }
                    self.clear_connection_cooldown(conn)
                    if idx > 0:
                        meta["failover"] = {
                            "used": True,
                            "from_connection": primary_name,
                            "to_connection": conn_name,
                            "fallback_slot": str(seat_meta.get("resolved_seat") or ""),
                            "reason": first_failover_reason[:240],
                            "attempts": idx + 1,
                        }
                    return summary, meta
            except Exception as exc:
                if is_failover_eligible_error(exc):
                    self.mark_connection_unhealthy(conn, str(exc))
                    if not first_failover_reason:
                        first_failover_reason = str(exc)
                    if idx < len(managed_chain) - 1:
                        continue
                    if has_api_fallback:
                        # All managed workers failed; signal stage_coding to seamlessly fall back to text/API fallback chain
                        raise AgenticNotSupportedError(
                            f"Tất cả managed worker cho {role} lỗi ({first_failover_reason[:160]}); chuyển sang API fallback."
                        ) from exc
                raise

        raise RuntimeError(f"Agentic Workspace cho role {role} thất bại.")
