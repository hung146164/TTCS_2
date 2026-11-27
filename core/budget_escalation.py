"""
Domain: Sprint 2B-1 — 0-Token Failure Classifier, Shared Task Budget Tracker & Ordered-Stage Escalation State Machine.
Public: STAGE_ORDER, classify_failure, TaskBudgetTracker, decide_next_coding_action
Depends: re, time, uuid, dataclasses
CalledBy: core.engine.stage_coding, core.db, benchmarks.run_pilot
"""
from __future__ import annotations

import re
import time
import uuid
from typing import Any

STAGE_ORDER: dict[str, int] = {
    "bootstrap": 0,
    "collect_build": 1,
    "execute": 2,
    "assertions": 3,
    "passed": 4,
}

_FAILED_PYTEST_RE = re.compile(r"^FAILED\s+([^\s]+)", re.MULTILINE)
_DART_TEST_FAIL_RE = re.compile(r"^\d+:\d+\s+\+\d+\s+-\d+:\s+([^\n\[]+?)\s+\[E\]", re.MULTILINE)
_JS_FAIL_RE = re.compile(r"^\s*(?:✕|×|FAIL)\s+(.+)$", re.MULTILINE)
_PY_ERR_RE = re.compile(
    r"\b(SyntaxError|IndentationError|ImportError|ModuleNotFoundError|NameError|TypeError|AttributeError|KeyError|ValueError|ZeroDivisionError|AssertionError|RuntimeError)\b(?::\s*([^\n]{0,120}))?"
)
_DART_ERR_RE = re.compile(r"(?:^|\n)\s*error\s*[•·-]\s*([^\n]+?)\s*[•·-]\s*([^\s:]+):(\d+):\d+", re.IGNORECASE)
_ORACLE_PATH_RE = re.compile(r"\b(?:tests_contract|tests_qa_adversarial|test/contract_)[/\\A-Za-z0-9._-]*")


def _normalize_target_path(raw: str) -> str:
    txt = (raw or "").strip().replace("\\", "/")
    txt = re.sub(r"^.*?\.worktrees/[^/]+/", "", txt)
    txt = re.sub(r"^/workspaces/[^/]+/", "", txt)
    txt = re.sub(r":\d+(?::\d+)?$", "", txt)
    return txt[:120]


def classify_failure(
    exit_code: int,
    logs: str,
    *,
    commands: list[str] | None = None,
    is_frozen_oracle: bool = False,
) -> dict[str, Any]:
    """
    0-token deterministic failure classifier returning `(route, confidence, stage, fingerprint, evidence, retryability)`.
    Uses ordered execution stages: `bootstrap (0) -> collect_build (1) -> execute (2) -> assertions (3)`.
    Never guesses confidently when evidence is missing — emits `UNRESOLVED`.
    """
    text = (logs or "").strip()
    low = text.lower()
    failed_tests: list[str] = []
    for m in _FAILED_PYTEST_RE.finditer(text):
        tid = _normalize_target_path(m.group(1))
        if tid not in failed_tests:
            failed_tests.append(tid)
    for m in _DART_TEST_FAIL_RE.finditer(text):
        tid = m.group(1).strip()[:120]
        if tid not in failed_tests:
            failed_tests.append(tid)
    for m in _JS_FAIL_RE.finditer(text):
        tid = m.group(1).strip()[:120]
        if tid not in failed_tests:
            failed_tests.append(tid)

    # 1. Explicit timeout / OOM / Docker sandbox environment failures
    if exit_code == 124 or "vượt quá thời gian chờ" in low or "timed out" in low:
        return _cls_result(
            route="ENV_CHECK",
            confidence=0.65,
            stage="execute",
            category="timeout",
            target="sandbox_timeout",
            evidence=text[-400:] or f"exit_code={exit_code} timeout",
            retryability="env_retry",
            failed_test_ids=failed_tests,
        )
    if exit_code == 137 or "out of memory" in low or "oomkilled" in low:
        return _cls_result(
            route="ENV_CHECK",
            confidence=0.65,
            stage="execute",
            category="oom_killed",
            target="exit_137",
            evidence=text[-400:] or "exit_code=137 killed/OOM",
            retryability="env_retry",
            failed_test_ids=failed_tests,
        )
    if (
        "command not found" in low
        or "no space left on device" in low
        or "tạo docker sandbox" in low
        or "khởi chạy docker sandbox" in low
        or "temporary failure in name resolution" in low
        or "could not resolve host" in low
    ):
        cat = "network_offline" if ("name resolution" in low or "resolve host" in low) else "infra_env"
        return _cls_result(
            route="ENV_CHECK",
            confidence=0.85 if cat == "infra_env" else 0.70,
            stage="bootstrap",
            category=cat,
            target=cat,
            evidence=text[-400:],
            retryability="env_retry",
            failed_test_ids=failed_tests,
        )

    # 2. Oracle / adapter collection failures (do NOT force weak Dev to blindly patch app first!)
    oracle_hit = _ORACLE_PATH_RE.search(text)
    if (is_frozen_oracle or oracle_hit) and (
        "error collecting" in low
        or "importerror while importing test module" in low
        or "target of uri doesn't exist" in low
        or "cannot import name" in low
    ):
        target = _normalize_target_path(oracle_hit.group(0)) if oracle_hit else "frozen_oracle"
        return _cls_result(
            route="ORACLE_COLLECTION",
            confidence=0.85,
            stage="collect_build",
            category="oracle_collection_error",
            target=target,
            evidence=text[-500:],
            retryability="triage",
            failed_test_ids=failed_tests,
        )

    # 3. Micro-gate or syntax / compile / static analyze failures (`collect_build`)
    if "micro-gate" in low or "notimplementederror" in low or "unimplementederror" in low:
        return _cls_result(
            route="APP_FAIL",
            confidence=0.95,
            stage="collect_build",
            category="micro_gate",
            target="static_micro_gate",
            evidence=text[-500:],
            retryability="autofix",
            failed_test_ids=failed_tests,
        )
    dart_m = _DART_ERR_RE.search(text)
    if dart_m or "error •" in low or "error:" in low and ".dart" in low:
        target = _normalize_target_path(dart_m.group(2)) if dart_m else "dart_compile"
        msg = dart_m.group(1).strip()[:100] if dart_m else "dart_analyze_error"
        return _cls_result(
            route="APP_FAIL",
            confidence=0.90,
            stage="collect_build",
            category="dart_compile_or_analyze",
            target=f"{target}:{re.sub(r'[^a-zA-Z0-9_]+', '_', msg)[:50]}",
            evidence=text[-500:],
            retryability="autofix",
            failed_test_ids=failed_tests,
        )

    py_matches = list(_PY_ERR_RE.finditer(text))
    if py_matches:
        last_py = py_matches[-1]
        err_type = last_py.group(1)
        err_detail = (last_py.group(2) or "").strip()
        # Normalize symbol without volatile line numbers
        norm_sym = re.sub(r"\bline\s+\d+\b", "", err_detail)
        norm_sym = re.sub(r"0x[0-9a-fA-F]+", "0xADDR", norm_sym)[:60]
        if err_type in ("SyntaxError", "IndentationError", "ImportError", "ModuleNotFoundError"):
            stage = "collect_build"
            conf = 0.90
        elif err_type == "AssertionError":
            stage = "assertions"
            conf = 0.85
        else:
            stage = "execute"
            conf = 0.88
        target = failed_tests[0] if failed_tests else norm_sym or err_type
        return _cls_result(
            route="APP_FAIL",
            confidence=conf,
            stage=stage,
            category=err_type,
            target=target,
            evidence=f"{err_type}: {err_detail}" if err_detail else text[-400:],
            retryability="autofix",
            failed_test_ids=failed_tests,
        )

    # 4. Test runner assertion failures (pytest / flutter test / jest / vitest)
    if failed_tests or "expected:" in low or "assertion" in low or "some tests failed" in low:
        target = ",".join(failed_tests[:3]) if failed_tests else "test_assertions"
        return _cls_result(
            route="APP_FAIL",
            confidence=0.85,
            stage="assertions",
            category="test_assertion_failed",
            target=target,
            evidence=text[-500:],
            retryability="autofix",
            failed_test_ids=failed_tests,
        )

    # 5. Unclear / insufficient evidence -> explicit UNRESOLVED (do not pretend certainty)
    return _cls_result(
        route="UNRESOLVED",
        confidence=0.35,
        stage="execute",
        category=f"exit_{exit_code}",
        target=f"exit_{exit_code}",
        evidence=text[-400:] or f"exit_code={exit_code}",
        retryability="triage",
        failed_test_ids=failed_tests,
    )


def _cls_result(
    *,
    route: str,
    confidence: float,
    stage: str,
    category: str,
    target: str,
    evidence: str,
    retryability: str,
    failed_test_ids: list[str],
) -> dict[str, Any]:
    clean_target = re.sub(r"\s+", "_", (target or "unknown").strip())[:100]
    fingerprint = f"{route}|{stage}|{category}|{clean_target}"
    return {
        "route": route,
        "confidence": round(float(confidence), 2),
        "stage": stage,
        "stage_rank": STAGE_ORDER.get(stage, 2),
        "category": category,
        "fingerprint": fingerprint,
        "evidence": (evidence or "")[:600],
        "retryability": retryability,
        "failed_test_ids": list(failed_test_ids),
    }


class TaskBudgetTracker:
    """
    Shared per-task budget surviving across autofix, escalation, and auto-retries.
    - Reserves upfront capacity for `Coding:lead` + final integration verify so escalation never starts starved.
    - Tracks `lifetime_usage` across ALL attempts (including failed / timed-out / unknown-cost calls).
    - Supports idempotent manual user top-up (`budget_grant`) without erasing historical cost.
    """

    def __init__(
        self,
        *,
        max_calls: int = 6,
        max_tokens: int = 1_500_000,
        max_wall_seconds: float = 1200.0,
        lead_reserve_calls: int = 1,
        lead_reserve_tokens: int = 25_000,
        lead_reserve_seconds: float = 120.0,
        lifetime_usage: dict[str, Any] | None = None,
        grants: list[dict[str, Any]] | None = None,
    ):
        self.base_calls = max(2, int(max_calls))
        # 0 means unlimited tokens (admission control still bounds calls & wall_seconds)
        raw_tok = int(max_tokens)
        self.base_tokens = 0 if raw_tok <= 0 else max(10_000, raw_tok)
        self.base_wall_seconds = max(60.0, float(max_wall_seconds))
        self.lead_reserve_calls = max(1, int(lead_reserve_calls))
        self.lead_reserve_tokens = 0 if self.base_tokens == 0 else max(0, int(lead_reserve_tokens))
        self.lead_reserve_seconds = max(0.0, float(lead_reserve_seconds))
        self.grants: list[dict[str, Any]] = list(grants or [])
        base_u = dict(lifetime_usage or {})
        self.lifetime_usage: dict[str, Any] = {
            "calls": int(base_u.get("calls", 0)),
            "input_tokens": int(base_u.get("input_tokens", 0)),
            "output_tokens": int(base_u.get("output_tokens", 0)),
            "thinking_tokens": int(base_u.get("thinking_tokens", 0)),
            "total_tokens": int(base_u.get("total_tokens", 0)),
            "wall_seconds": float(base_u.get("wall_seconds", 0.0)),
            "unknown_cost_events": int(base_u.get("unknown_cost_events", 0)),
        }

    @property
    def total_calls_limit(self) -> int:
        return self.base_calls + sum(int(g.get("added_calls", 0)) for g in self.grants)

    @property
    def total_tokens_limit(self) -> int:
        if self.base_tokens == 0:
            return 0
        return self.base_tokens + sum(int(g.get("added_tokens", 0)) for g in self.grants)

    @property
    def total_wall_limit(self) -> float:
        return self.base_wall_seconds + sum(float(g.get("added_wall_seconds", 0.0)) for g in self.grants)

    def record_attempt(
        self,
        *,
        calls: int = 1,
        usage: dict[str, Any] | None = None,
        wall_seconds: float = 0.0,
        unknown_cost: bool = False,
        estimated_unknown_tokens: int = 4000,
    ) -> None:
        self.lifetime_usage["calls"] += max(0, int(calls))
        self.lifetime_usage["wall_seconds"] = round(self.lifetime_usage["wall_seconds"] + max(0.0, float(wall_seconds)), 2)
        u = usage or {}
        inp = int(u.get("input_tokens") or 0)
        out = int(u.get("output_tokens") or 0)
        thk = int(u.get("thinking_tokens") or 0)
        tot = int(u.get("total_tokens") or (inp + out + thk))
        if unknown_cost and tot == 0:
            self.lifetime_usage["unknown_cost_events"] += 1
            tot = max(0, int(estimated_unknown_tokens))
        self.lifetime_usage["input_tokens"] += inp
        self.lifetime_usage["output_tokens"] += out
        self.lifetime_usage["thinking_tokens"] += thk
        self.lifetime_usage["total_tokens"] += tot

    def can_run_cheap_autofix(self) -> tuple[bool, str]:
        rem_calls = self.total_calls_limit - self.lifetime_usage["calls"]
        rem_wall = self.total_wall_limit - self.lifetime_usage["wall_seconds"]
        if rem_calls <= self.lead_reserve_calls:
            return False, f"Hết lượt gọi cục bộ ({self.lifetime_usage['calls']}/{self.total_calls_limit}; giữ {self.lead_reserve_calls} lượt cho Lead)"
        if self.total_tokens_limit > 0:
            rem_tokens = self.total_tokens_limit - self.lifetime_usage["total_tokens"]
            if rem_tokens <= self.lead_reserve_tokens:
                return False, f"Chạm ngưỡng dự trữ token cho Lead ({self.lifetime_usage['total_tokens']}/{self.total_tokens_limit})"
        if rem_wall <= self.lead_reserve_seconds:
            return False, f"Chạm ngưỡng dự trữ thời gian cho Lead ({self.lifetime_usage['wall_seconds']:.0f}s/{self.total_wall_limit:.0f}s)"
        return True, "ok"

    def can_run_lead(self) -> tuple[bool, str]:
        rem_calls = self.total_calls_limit - self.lifetime_usage["calls"]
        rem_wall = self.total_wall_limit - self.lifetime_usage["wall_seconds"]
        if rem_calls < 1:
            return False, f"Đã dùng hết tổng số lượt gọi ({self.lifetime_usage['calls']}/{self.total_calls_limit})"
        if self.total_tokens_limit > 0:
            rem_tokens = self.total_tokens_limit - self.lifetime_usage["total_tokens"]
            if rem_tokens <= 0:
                return False, f"Đã dùng hết tổng ngân sách token ({self.lifetime_usage['total_tokens']}/{self.total_tokens_limit})"
        if rem_wall <= 10.0:
            return False, f"Đã dùng hết ngân sách thời gian ({self.lifetime_usage['wall_seconds']:.0f}s/{self.total_wall_limit:.0f}s)"
        return True, "ok"

    def apply_manual_topup(
        self,
        *,
        idempotency_key: str,
        added_calls: int = 3,
        added_tokens: int = 500_000,
        added_wall_seconds: float = 600.0,
        reason: str = "Manual user retry top-up",
        granted_by: str = "User",
    ) -> dict[str, Any]:
        """Idempotently grant bounded extra budget on explicit manual retry while preserving lifetime_usage."""
        key = (idempotency_key or "").strip() or uuid.uuid4().hex
        for existing in self.grants:
            if existing.get("idempotency_key") == key:
                return {"applied": False, "grant": existing}
        grant = {
            "grant_id": uuid.uuid4().hex[:12],
            "idempotency_key": key,
            "granted_by": granted_by,
            "reason": reason,
            "added_calls": max(1, min(10, int(added_calls))),
            "added_tokens": max(5_000, min(5_000_000, int(added_tokens))),
            "added_wall_seconds": max(30.0, min(2400.0, float(added_wall_seconds))),
            "created_at": round(time.time(), 2),
        }
        self.grants.append(grant)
        return {"applied": True, "grant": grant}

    def to_dict(self) -> dict[str, Any]:
        return {
            "base_calls": self.base_calls,
            "base_tokens": self.base_tokens,
            "base_wall_seconds": self.base_wall_seconds,
            "lead_reserve_calls": self.lead_reserve_calls,
            "lead_reserve_tokens": self.lead_reserve_tokens,
            "lead_reserve_seconds": self.lead_reserve_seconds,
            "total_calls_limit": self.total_calls_limit,
            "total_tokens_limit": self.total_tokens_limit,
            "total_wall_limit": self.total_wall_limit,
            "lifetime_usage": dict(self.lifetime_usage),
            "grants": list(self.grants),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None, *, policy: dict[str, Any] | None = None) -> "TaskBudgetTracker":
        d = dict(data or {})
        p = dict(policy or {})
        # Policy override wins when explicitly raised or set to 0 (unlimited) so user UI edits apply immediately on Retry
        if "task_max_tokens" in p and p.get("task_max_tokens") is not None:
            pol_tok = int(p["task_max_tokens"])
            stored_tok = int(d["base_tokens"]) if "base_tokens" in d and d["base_tokens"] is not None else pol_tok
            eff_tokens = 0 if pol_tok <= 0 else max(pol_tok, stored_tok)
        elif "base_tokens" in d and d["base_tokens"] is not None:
            eff_tokens = int(d["base_tokens"])
        else:
            eff_tokens = 1_500_000
        return cls(
            max_calls=int(d.get("base_calls") or p.get("task_max_calls") or 6),
            max_tokens=eff_tokens,
            max_wall_seconds=float(d.get("base_wall_seconds") or p.get("task_max_wall_seconds") or 1200.0),
            lead_reserve_calls=int(d.get("lead_reserve_calls") or 1),
            lead_reserve_tokens=int(d.get("lead_reserve_tokens") or 25_000),
            lead_reserve_seconds=float(d.get("lead_reserve_seconds") or 120.0),
            lifetime_usage=d.get("lifetime_usage"),
            grants=d.get("grants"),
        )


def decide_next_coding_action(
    *,
    current_cls: dict[str, Any],
    history: list[dict[str, Any]],
    budget: TaskBudgetTracker,
    lead_used: bool = False,
    max_cheap_autofix: int = 2,
    cheap_rounds_used: int = 0,
    micro_gate_repeated: bool = False,
    dispute_test_ac_id: str = "",
) -> dict[str, Any]:
    """
    Deterministic Escalation State Machine (Sprint 2B-1):
    - Routes `ENV_CHECK` (high confidence), `ORACLE_COLLECTION`, and `SPEC_AMBIGUOUS` away from Coding Lead.
    - Measures real progress strictly across ordered stages (`bootstrap -> collect_build -> execute -> assertions`)
      and normalized fingerprints (ignoring volatile line numbers).
    - Escalates to `Coding:lead` immediately on stagnation or when cheap budget hits the reserved Lead slice.
    - Grants `Coding:lead` at most 1 rescue turn; if still failing, blocks with structured evidence.
    """
    route = current_cls.get("route", "UNRESOLVED")
    conf = float(current_cls.get("confidence", 0.0))

    if route == "ENV_CHECK" and conf >= 0.80:
        return {
            "action": "block_env",
            "reason": f"Lỗi môi trường/hạ tầng ({current_cls.get('category')}) — không đẩy sang Coding Lead để tránh đốt quota.",
            "classification": current_cls,
        }
    if route == "ORACLE_COLLECTION" or (dispute_test_ac_id and route in ("TEST_FAIL", "UNRESOLVED")):
        return {
            "action": "triage",
            "reason": f"Phát hiện lỗi collection/tranh chấp ở oracle ({current_cls.get('fingerprint')}) — chuyển QA:triage kiểm tra.",
            "classification": current_cls,
        }
    if route == "SPEC_AMBIGUOUS":
        return {
            "action": "block_spec",
            "reason": "Đặc tả mâu thuẫn/chưa rõ — cần PM/PO quyết định.",
            "classification": current_cls,
        }

    # Lead already attempted its single rescue turn -> stop and block cleanly with evidence
    if lead_used:
        return {
            "action": "block",
            "reason": f"Coding:lead đã chạy lượt cứu hộ tối đa nhưng vẫn lỗi ({current_cls.get('fingerprint')}).",
            "classification": current_cls,
        }

    can_cheap, cheap_reason = budget.can_run_cheap_autofix()
    can_lead, lead_reason = budget.can_run_lead()

    # Check progress vs previous round(s)
    stagnated = False
    progressed = False
    if history:
        prev = history[-1]
        prev_rank = int(prev.get("stage_rank", 0))
        cur_rank = int(current_cls.get("stage_rank", 0))
        same_fp = current_cls.get("fingerprint") == prev.get("fingerprint")
        prev_failed = set(prev.get("failed_test_ids") or [])
        cur_failed = set(current_cls.get("failed_test_ids") or [])
        if cur_rank > prev_rank:
            progressed = True
        elif cur_rank == prev_rank and not same_fp and prev_failed and len(cur_failed) < len(prev_failed):
            progressed = True
        elif cur_rank == prev_rank and not same_fp and not prev_failed:
            progressed = True
        else:
            stagnated = True

    if micro_gate_repeated:
        stagnated = True

    # First failure -> allow 1 cheap autofix if budget outside Lead reserve permits
    if not history:
        if route == "UNRESOLVED" and conf < 0.5 and can_lead and cheap_rounds_used >= 1:
            return {
                "action": "escalate_lead",
                "reason": "Lỗi chưa rõ nguyên nhân (UNRESOLVED) — leo thang sang Coding:lead.",
                "classification": current_cls,
            }
        if can_cheap and cheap_rounds_used < max_cheap_autofix and not micro_gate_repeated:
            return {
                "action": "cheap_autofix",
                "reason": f"Lỗi lần đầu ({current_cls.get('stage')}/{current_cls.get('category')}) — Dev tự sửa vòng {cheap_rounds_used + 1}.",
                "classification": current_cls,
            }
        if can_lead:
            return {
                "action": "escalate_lead",
                "reason": f"Chạm ngưỡng ngân sách cục bộ ({cheap_reason}) — leo thang ngay sang Coding:lead.",
                "classification": current_cls,
            }
        return {
            "action": "block_budget",
            "reason": f"Hết ngân sách task ({lead_reason}).",
            "classification": current_cls,
        }

    # Subsequent failure -> escalate immediately on stagnation, budget hit, or max cheap rounds reached
    if stagnated or not progressed or not can_cheap or cheap_rounds_used >= max_cheap_autofix:
        if can_lead:
            why = (
                f"Stagnation ({current_cls.get('fingerprint')} lặp lại / không tiến pha)"
                if stagnated
                else (cheap_reason if not can_cheap else f"Đã hết {max_cheap_autofix} vòng autofix rẻ")
            )
            return {
                "action": "escalate_lead",
                "reason": f"{why} — dừng Dev cũ và chuyển quyền cứu hộ sang Coding:lead.",
                "classification": current_cls,
            }
        return {
            "action": "block_budget",
            "reason": f"Không thể leo thang vì hết ngân sách ({lead_reason}).",
            "classification": current_cls,
        }

    return {
        "action": "cheap_autofix",
        "reason": f"Có tiến bộ thực ({history[-1].get('stage')} → {current_cls.get('stage')}) — cho Dev tự sửa vòng {cheap_rounds_used + 1}.",
        "classification": current_cls,
    }
