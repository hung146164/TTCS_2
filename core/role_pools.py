"""
Domain: Per-Role Agent Pool Specs, Active/Fallback Boundary Compiler & Failover Error Classifier.
Public: ROLES, MAX_FALLBACKS_PER_ROLE, ROLE_POOL_SPECS, SQUAD_SEATS, FALLBACK_KEYS,
        ALL_ALLOWED_ASSIGNMENT_KEYS, build_role_pools_from_assignments,
        compile_role_pools_to_assignments, is_failover_eligible_error
Depends: none (pure stdlib)
CalledBy: app, core.llm_runner
"""
from __future__ import annotations

import asyncio
from typing import Any

ROLES: tuple[str, ...] = ("PM", "BA", "Architect", "Coding", "QA", "Deploy")
MAX_FALLBACKS_PER_ROLE: int = 5

CODING_DEV_SEAT_KEYS: tuple[str, ...] = (
    "Coding:dev_1",
    "Coding:dev_2",
    "Coding:dev_3",
)

ROLE_POOL_SPECS: dict[str, dict[str, Any]] = {
    "PM": {
        "role": "PM",
        "title": "PM — Quản lý dự án & Điều phối",
        "description": "Phân tích nhu cầu, điều phối 6 vai trò, phản biện đặc tả & kiến trúc, chốt tiến độ.",
        "min_active": 1,
        "max_active": 1,
        "default_active": 1,
        "max_fallbacks": MAX_FALLBACKS_PER_ROLE,
        "max_total": 1 + MAX_FALLBACKS_PER_ROLE,
        "active_slot_labels": ["Chạy chính (PM)"],
        "specialists": [],
    },
    "BA": {
        "role": "BA",
        "title": "BA — Phân tích nghiệp vụ & Đặc tả",
        "description": "Chuyển yêu cầu thành đặc tả nghiệp vụ, màn hình UX và tiêu chí chấp nhận (AC).",
        "min_active": 1,
        "max_active": 1,
        "default_active": 1,
        "max_fallbacks": MAX_FALLBACKS_PER_ROLE,
        "max_total": 1 + MAX_FALLBACKS_PER_ROLE,
        "active_slot_labels": ["Chạy chính (BA)"],
        "specialists": [
            {
                "seat": "BA:challenger",
                "label": "Phản biện đặc tả (BA:challenger)",
                "desc": "Kiểm tra chéo mâu thuẫn & AC chưa đo được song song với PM (bỏ trống = dùng chung BA).",
            },
        ],
    },
    "Architect": {
        "role": "Architect",
        "title": "Architect — Kiến trúc hệ thống & Chia Wave",
        "description": "Thiết kế ADR, Interface Contract, chia Wave song song và sơ đồ kiến trúc.",
        "min_active": 1,
        "max_active": 1,
        "default_active": 1,
        "max_fallbacks": MAX_FALLBACKS_PER_ROLE,
        "max_total": 1 + MAX_FALLBACKS_PER_ROLE,
        "active_slot_labels": ["Chạy chính (Architect)"],
        "specialists": [
            {
                "seat": "Architect:auditor",
                "label": "Kiểm toán kiến trúc (Architect:auditor)",
                "desc": "Rà dependency ngữ nghĩa & bootstrap convention song song với PM (bỏ trống = dùng chung Architect).",
            },
        ],
    },
    "Coding": {
        "role": "Coding",
        "title": "Coding — Đội lập trình thi công song song",
        "description": "Chạy 1–3 Dev song song trên các Git Worktree cô lập; model dưới ranh giới tự động thay thế khi Dev lỗi/hết quota.",
        "min_active": 1,
        "max_active": 3,
        "default_active": 1,
        "max_fallbacks": MAX_FALLBACKS_PER_ROLE,
        "max_total": 3 + MAX_FALLBACKS_PER_ROLE,
        "active_slot_labels": [
            "Dev #1 · UI / Game / Frontend",
            "Dev #2 · Native / AI / Hardware",
            "Dev #3 · Core / Backend / API",
        ],
        "specialists": [
            {
                "seat": "Coding:lead",
                "label": "Tech Lead cứu hộ & Trọng tài PR (Coding:lead)",
                "desc": "Cứu hộ khi Dev gặp bế tắc & làm Trọng tài chốt hạ PR khi chính chủ phản biện (khuyến nghị gắn model mạnh).",
            },
            {
                "seat": "Coding:reviewer",
                "label": "Peer Reviewer (Coding:reviewer)",
                "desc": "Rà diff + AC + bằng chứng kiểm thử độc lập (bỏ trống = tự chọn Cross-AI / Coding).",
            },
        ],
    },
    "QA": {
        "role": "QA",
        "title": "QA — Kiểm thử tự động & Trình duyệt",
        "description": "Chạy kiểm thử độc lập, Playwright Browser QA, chụp ảnh & báo cáo lỗi về đúng Dev phụ trách.",
        "min_active": 1,
        "max_active": 1,
        "default_active": 1,
        "max_fallbacks": MAX_FALLBACKS_PER_ROLE,
        "max_total": 1 + MAX_FALLBACKS_PER_ROLE,
        "active_slot_labels": ["Chạy chính (QA)"],
        "specialists": [
            {
                "seat": "QA:triage",
                "label": "Phân loại lỗi (QA:triage)",
                "desc": "Phân loại APP_FAIL / TEST_FAIL / ENV_FAIL tránh báo bug giả (bỏ trống = dùng chung QA).",
            },
        ],
    },
    "Deploy": {
        "role": "Deploy",
        "title": "Deploy — Đóng gói, Preview & Build APK",
        "description": "Kiểm tra cấu hình triển khai, mở bản xem trước Docker và đẩy build GitHub Actions CI.",
        "min_active": 1,
        "max_active": 1,
        "default_active": 1,
        "max_fallbacks": MAX_FALLBACKS_PER_ROLE,
        "max_total": 1 + MAX_FALLBACKS_PER_ROLE,
        "active_slot_labels": ["Chạy chính (Deploy)"],
        "specialists": [
            {
                "seat": "Deploy:reviewer",
                "label": "Chẩn đoán lỗi Build/CI (Deploy:reviewer)",
                "desc": "Chỉ kích hoạt chẩn đoán khi build/smoke FAIL (bỏ trống = dùng chung Deploy).",
            },
        ],
    },
}

SPECIALIST_SEATS: tuple[str, ...] = tuple(
    spec_item["seat"]
    for role in ROLES
    for spec_item in ROLE_POOL_SPECS[role]["specialists"]
)

SQUAD_SEATS: list[str] = [
    "BA:challenger",
    "Architect:auditor",
    "Coding:dev_1",
    "Coding:dev_2",
    "Coding:dev_3",
    "Coding:lead",
    "Coding:reviewer",
    "QA:triage",
    "Deploy:reviewer",
]

FALLBACK_KEYS: tuple[str, ...] = tuple(
    f"{role}:fallback_{idx}"
    for role in ROLES
    for idx in range(1, MAX_FALLBACKS_PER_ROLE + 1)
)

ALL_ALLOWED_ASSIGNMENT_KEYS: set[str] = set(ROLES) | set(SQUAD_SEATS) | set(FALLBACK_KEYS)

_FAILOVER_ERROR_MARKERS: tuple[str, ...] = (
    "429",
    "too many requests",
    "rate limit",
    "rate_limit",
    "quota",
    "resource_exhausted",
    "hạn mức",
    "hết quota",
    "credit",
    "billing",
    "insufficient_quota",
    "http 500",
    "http 502",
    "http 503",
    "http 504",
    "502 bad gateway",
    "503 service unavailable",
    "504 gateway timeout",
    "overloaded",
    "service unavailable",
    "bad gateway",
    "gateway timeout",
    "timed out",
    "timeout",
    "quá thời gian",
    "quá hạn",
    "quá 60 giây",
    "connection refused",
    "connection reset",
    "connection error",
    "connecterror",
    "readerror",
    "remoteprotocolerror",
    "mất kết nối",
    "chưa sẵn sàng",
    "không khả dụng",
    "không phản hồi",
    "container",
    "not running",
    "exited",
    "crashed",
    "http 401",
    "http 403",
    "unauthorized",
    "unauthenticated",
    "đăng nhập",
    "worker ",
)


def _clamp(val: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, int(val)))


def build_role_pools_from_assignments(
    assignments: dict[str, str],
    active_limits: dict[str, int] | None = None,
) -> dict[str, dict[str, Any]]:
    """Convert flat `roles` table assignments + optional `active_limits` into structured per-role pools."""
    limits = active_limits or {}
    pools: dict[str, dict[str, Any]] = {}

    for role in ROLES:
        spec = ROLE_POOL_SPECS[role]
        min_a = int(spec["min_active"])
        max_a = int(spec["max_active"])

        if role == "Coding":
            d1 = (assignments.get("Coding:dev_1") or assignments.get("Coding") or "").strip()
            d2 = (assignments.get("Coding:dev_2") or "").strip()
            d3 = (assignments.get("Coding:dev_3") or "").strip()
            raw_active = [cid for cid in (d1, d2, d3) if cid]
            inferred_limit = max(len(raw_active), min_a)
            stored_limit = limits.get(role)
            active_limit = _clamp(
                stored_limit if stored_limit is not None else inferred_limit,
                min_a,
                max_a,
            )
            if len(raw_active) > active_limit:
                active_limit = _clamp(len(raw_active), min_a, max_a)
            active_list = raw_active[:active_limit]
        else:
            primary = (assignments.get(role) or "").strip()
            active_limit = 1
            active_list = [primary] if primary else []

        fallback_list: list[str] = []
        for idx in range(1, MAX_FALLBACKS_PER_ROLE + 1):
            fb_cid = (assignments.get(f"{role}:fallback_{idx}") or "").strip()
            if fb_cid:
                fallback_list.append(fb_cid)

        specialists_map: dict[str, str] = {}
        for sp in spec["specialists"]:
            seat_key = sp["seat"]
            specialists_map[seat_key] = (assignments.get(seat_key) or "").strip()

        pools[role] = {
            "role": role,
            "active_limit": active_limit,
            "min_active": min_a,
            "max_active": max_a,
            "max_fallbacks": MAX_FALLBACKS_PER_ROLE,
            "max_total": int(spec["max_total"]),
            "active": active_list,
            "fallback": fallback_list,
            "specialists": specialists_map,
        }

    return pools


def compile_role_pools_to_assignments(
    role_pools: dict[str, dict[str, Any]],
) -> tuple[dict[str, str], dict[str, int]]:
    """
    Validate and compile structured per-role pools back into flat `roles` table assignments
    plus `active_limits` metadata. Raises `ValueError` on invalid role or limit violations.
    """
    flat: dict[str, str] = {}
    limits: dict[str, int] = {}

    for role, cfg in role_pools.items():
        if role not in ROLE_POOL_SPECS:
            raise ValueError(f"Vai trò không hợp lệ: {role}")
        spec = ROLE_POOL_SPECS[role]
        min_a = int(spec["min_active"])
        max_a = int(spec["max_active"])
        max_fb = int(spec["max_fallbacks"])

        raw_active = [str(c or "").strip() for c in (cfg.get("active") or []) if str(c or "").strip()]
        raw_fallback = [str(c or "").strip() for c in (cfg.get("fallback") or []) if str(c or "").strip()]

        if len(raw_active) > max_a:
            raise ValueError(f"Vai trò {role} chỉ cho phép tối đa {max_a} model chạy chính cùng lúc.")
        if len(raw_fallback) > max_fb:
            raise ValueError(f"Vai trò {role} chỉ cho phép tối đa {max_fb} model dự phòng (fallback).")

        req_limit = cfg.get("active_limit")
        if req_limit is None:
            active_limit = _clamp(max(len(raw_active), min_a), min_a, max_a)
        else:
            active_limit = _clamp(int(req_limit), min_a, max_a)
        if len(raw_active) > active_limit:
            active_limit = _clamp(len(raw_active), min_a, max_a)
        limits[role] = active_limit

        if role == "Coding":
            flat["Coding"] = raw_active[0] if len(raw_active) >= 1 else ""
            flat["Coding:dev_1"] = raw_active[0] if len(raw_active) >= 1 else ""
            flat["Coding:dev_2"] = raw_active[1] if len(raw_active) >= 2 else ""
            flat["Coding:dev_3"] = raw_active[2] if len(raw_active) >= 3 else ""
        else:
            flat[role] = raw_active[0] if len(raw_active) >= 1 else ""

        for idx in range(1, MAX_FALLBACKS_PER_ROLE + 1):
            flat[f"{role}:fallback_{idx}"] = raw_fallback[idx - 1] if len(raw_fallback) >= idx else ""

        allowed_specialists = {sp["seat"] for sp in spec["specialists"]}
        specialists_in = cfg.get("specialists") or {}
        if isinstance(specialists_in, dict):
            for seat_key, cid in specialists_in.items():
                if seat_key not in allowed_specialists:
                    raise ValueError(f"Vai trò phụ không hợp lệ cho {role}: {seat_key}")
                flat[seat_key] = str(cid or "").strip()

    return flat, limits


def is_failover_eligible_error(exc: BaseException) -> bool:
    """
    Return True when an execution failure is caused by provider/worker outage, quota exhaustion,
    rate limit, timeout, auth expiry, or transport error — and should fail over to the next fallback model.
    Never swallows cancellation, missing-assignment errors, or pure JSON schema validation errors.
    """
    if isinstance(exc, (asyncio.CancelledError, KeyboardInterrupt)):
        return False
    cls_name = type(exc).__name__
    if cls_name in ("RoleNotAssignedError", "AgenticNotSupportedError", "ValidationError", "JSONDecodeError"):
        return False
    if isinstance(exc, (TimeoutError, ConnectionError, OSError)):
        return True
    # httpx transport/timeout errors without importing httpx here
    mod_name = type(exc).__module__ or ""
    if mod_name.startswith("httpx"):
        return True
    msg = str(exc or "").lower()
    if not msg:
        return False
    return any(marker in msg for marker in _FAILOVER_ERROR_MARKERS)
