"""
Domain: Multi-Dev Parallel Coding Squad, Wave Overlap Guard, Module Ownership & Owner-Routed Bugfix.
Public: CODING_DEV_SEATS, discover_coding_dev_seats, select_parallel_ready_tasks,
        update_module_ownership, route_bugs_to_owners, is_dart_fix_worth_running,
        is_native_only_diff, can_reuse_coding_verify_for_qa
Depends: core.contracts (_path_overlap)
CalledBy: core.engine.stage_coding, core.engine.stage_qa, core.engine.stage_pm_ba, routers.gates_routes
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from .contracts import _path_overlap

CODING_DEV_SEATS: tuple[str, ...] = ("dev_1", "dev_2", "dev_3")

# Domain keyword affinities when multiple dev seats are configured
_SEAT_DOMAIN_HINTS: dict[str, tuple[str, ...]] = {
    "dev_1": ("ui", "frontend", "widget", "screen", "template", "css", "game", "canvas", "ux", "layout", "home"),
    "dev_2": ("android", "ios", "native", "kotlin", "swift", "mic", "audio", "onnx", "model", "ai", "hardware", "speech"),
    "dev_3": ("backend", "api", "core", "scorer", "logic", "service", "db", "database", "auth", "web", "router"),
}

_NATIVE_ONLY_PREFIXES: tuple[str, ...] = (
    "android/",
    "ios/",
    "tool/",
    "macos/",
    "linux/",
    "windows/",
)

_NATIVE_ONLY_SUFFIXES: tuple[str, ...] = (
    ".kt",
    ".kts",
    ".java",
    ".gradle",
    ".swift",
    ".m",
    ".mm",
    ".h",
    ".c",
    ".cpp",
    ".xml",
    ".sh",
    ".plist",
    ".pro",
)

_FILE_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_./-])([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+\.(?:dart|py|kt|kts|java|ts|tsx|js|jsx|html|css|sql|json|yaml|yml|xml|sh|swift|gradle))"
)
_BASENAME_RE = re.compile(
    r"(?<![A-Za-z0-9_.-])([A-Za-z0-9_-]+\.(?:dart|py|kt|kts|java|ts|tsx|js|jsx|html|css|sql|yaml|yml|xml|sh|swift|gradle))(?![A-Za-z0-9_.-])"
)

# Fatal compile / unresolved symbol errors that `dart fix --apply` CANNOT fix
_UNFIXABLE_DART_PATTERNS: tuple[str, ...] = (
    "undefined_identifier",
    "undefined_class",
    "undefined_method",
    "undefined_getter",
    "undefined_setter",
    "undefined_function",
    "undefined_named_parameter",
    "uri_does_not_exist",
    "target of uri doesn't exist",
    "isn't defined for the type",
    "isn't defined for the class",
    "error: method not found",
    "error: getter not found",
    "error: the getter",
    "error: the method",
    "error: couldn't resolve the package",
    "missing_required_argument",
    "non_abstract_class_inherits_abstract_member",
    "expected to find ';'",
    "expected an identifier",
)

# Mechanical lint/warning patterns that `dart fix --apply` CAN genuinely fix
_FIXABLE_DART_PATTERNS: tuple[str, ...] = (
    "deprecated_member_use",
    "prefer_const",
    "unused_import",
    "unnecessary_import",
    "unnecessary_new",
    "unnecessary_const",
    "unnecessary_this",
    "unnecessary_cast",
    "unnecessary_null_",
    "prefer_final_",
    "prefer_single_quotes",
    "sort_child_properties_last",
    "use_super_parameters",
    "use_key_in_widget_constructors",
    "avoid_unnecessary_containers",
)


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_path(p: str) -> str:
    return str(p or "").replace("\\", "/").strip().lstrip("./")


def _scopes_overlap(files_a: list[str], files_b: list[str]) -> bool:
    """Return True if two allowed_files scopes could touch any common file (wildcards treated conservatively)."""
    norm_a = [_normalize_path(x) for x in (files_a or []) if _normalize_path(x)] or ["*"]
    norm_b = [_normalize_path(x) for x in (files_b or []) if _normalize_path(x)] or ["*"]
    for a in norm_a:
        if a in ("*", "**", "**/*"):
            return True
    for b in norm_b:
        if b in ("*", "**", "**/*"):
            return True
    for a in norm_a:
        for b in norm_b:
            if _path_overlap(a, b):
                return True
    return False


def _is_orchestrator_capable_connection(conn: dict[str, Any] | None) -> bool:
    """Return True for multi-agent Orchestrator-class CLI models that can safely drive 3 isolated worktree slots."""
    if not isinstance(conn, dict):
        return False
    if conn.get("multi_slot") is True:
        return True
    model_str = str(conn.get("model") or "").lower()
    return "orchestrator" in model_str


def discover_coding_dev_seats(runner: Any) -> tuple[list[str], dict[str, str]]:
    """
    Discover configured dev seats (`dev_1`, `dev_2`, `dev_3`) on the runner.
    Returns `(seats, seat_to_connection_id)`.
    - For standard workers: deduplicated by underlying connection/worker ID so parallel coding only runs across distinct workers.
    - For Orchestrator-class CLI models (e.g. `gemini-pro-orchestrator-*`) when only 1 active seat is configured:
      automatically exposes 3 parallel virtual slots (`dev_1`, `dev_2`, `dev_3`) on isolated Git worktrees while preserving per-module sessions.
    Always returns at least `["dev_1"]`.
    """
    seats: list[str] = []
    seat_conn: dict[str, str] = {}
    seen_conns: set[str] = set()
    first_conn_obj: dict[str, Any] | None = None

    resolve_fn = getattr(runner, "resolve_seat", None)
    if not callable(resolve_fn):
        return ["dev_1"], {"dev_1": "default"}

    for seat in CODING_DEV_SEATS:
        try:
            conn, meta = resolve_fn("Coding", seat)
        except Exception:
            continue
        if not conn:
            continue
        if seat == "dev_1":
            first_conn_obj = conn
        if conn.get("provider") == "managed":
            conn_id = str(
                conn.get("worker_id")
                or conn.get("endpoint")
                or conn.get("id")
                or (meta or {}).get("connection_id")
                or conn.get("name")
                or seat
            ).strip()
        else:
            conn_id = str(
                conn.get("worker_id")
                or conn.get("id")
                or (meta or {}).get("connection_id")
                or conn.get("name")
                or conn.get("endpoint")
                or seat
            ).strip()
        # Only count extra dev seats (`dev_2`, `dev_3`) when explicitly assigned to a distinct connection/worker
        is_fallback = bool((meta or {}).get("is_fallback"))
        if seat != "dev_1" and is_fallback:
            continue
        if conn_id and conn_id in seen_conns:
            continue
        seen_conns.add(conn_id or seat)
        seats.append(seat)
        seat_conn[seat] = conn_id or seat

    if len(seats) == 1 and _is_orchestrator_capable_connection(first_conn_obj):
        base_id = seat_conn.get("dev_1", "orchestrator")
        seats = ["dev_1", "dev_2", "dev_3"]
        seat_conn = {
            "dev_1": base_id,
            "dev_2": base_id,
            "dev_3": base_id,
        }

    if not seats:
        seats = ["dev_1"]
        seat_conn["dev_1"] = "default"
    return seats, seat_conn


def is_solo_final_integration_task(task: dict[str, Any] | None, all_tasks: list[dict[str, Any]] | None) -> bool:
    """
    Return True when `task` is the sole task in the final wave (wave == max_wave > 1) of a multi-wave
    Task Contract. Because no parallel sibling worktrees execute alongside it, relaxing `enforce_scope`
    lets the integration engineer fix cross-module wiring mismatches (while `DEFAULT_PROTECTED_PATHS`
    remains strictly blocked).
    """
    if not task or not all_tasks:
        return False
    waves = [int(t.get("wave") or 1) for t in all_tasks if isinstance(t, dict)]
    if not waves:
        return False
    max_wave = max(waves)
    if max_wave <= 1:
        return False
    task_wave = int(task.get("wave") or 1)
    if task_wave < max_wave:
        return False
    same_wave_count = sum(1 for w in waves if w == task_wave)
    return same_wave_count == 1


def _pick_best_seat_for_task(
    task: dict[str, Any],
    free_seats: list[str],
    *,
    seat_usage_counts: dict[str, int] | None = None,
) -> str:
    """
    Pick the best idle dev seat for a task:
    1. Honor explicit `owner_seat`/`seat` if idle.
    2. When `seat_usage_counts` is provided, prefer the least-used idle seat(s) first so all
       configured Coding workers (dev_1, dev_2, dev_3) share token quota evenly instead of
       repeatedly hammering dev_1 while dev_3 sits at 100%.
    3. Break ties using domain keyword affinity, then deterministic seat order.
    """
    if len(free_seats) <= 1:
        return free_seats[0]
    explicit_seat = str(task.get("owner_seat") or task.get("seat") or "").strip()
    if explicit_seat in free_seats:
        return explicit_seat

    candidates = list(free_seats)
    if seat_usage_counts is not None:
        min_usage = min(int(seat_usage_counts.get(s, 0) or 0) for s in candidates)
        candidates = [s for s in candidates if int(seat_usage_counts.get(s, 0) or 0) == min_usage]
        if len(candidates) == 1:
            return candidates[0]

    haystack = " ".join(
        [
            str(task.get("title") or ""),
            str(task.get("description") or ""),
            str(task.get("owner_domain") or ""),
            " ".join(str(f) for f in (task.get("allowed_files") or [])),
        ]
    ).lower()

    best_seat = candidates[0]
    best_score = -1
    for seat in candidates:
        hints = _SEAT_DOMAIN_HINTS.get(seat, ())
        score = sum(1 for kw in hints if kw in haystack)
        if score > best_score:
            best_score = score
            best_seat = seat
    return best_seat


def select_parallel_ready_tasks(
    tasks: list[dict[str, Any]],
    *,
    completed_task_ids: set[str],
    active_coding_jobs: list[dict[str, Any]],
    available_seats: list[str],
    seat_connections: dict[str, str] | None = None,
    seat_usage_counts: dict[str, int] | None = None,
) -> list[tuple[dict[str, Any], str]]:
    """
    Select up to `len(available_seats)` dependency-ready Coding tasks that can execute IN PARALLEL safely:
    1. Respects `depends_on <= completed_task_ids`.
    2. Never schedules a task already running/pending.
    3. Enforces 0-token `allowed_files` non-overlap against BOTH currently active coding jobs AND
       other tasks selected in this batch (wildcard `"*"` tasks always run solo).
    4. Assigns each selected task to a distinct free dev seat / worker connection.
    """
    if not tasks or not available_seats:
        return []

    conn_map = seat_connections or {s: s for s in available_seats}

    # If a bugfix job (wildcard scope) is currently active, never start parallel feature tasks alongside it
    active_task_ids: set[str] = set()
    active_scopes: list[list[str]] = []
    busy_seats: set[str] = set()
    busy_conns: set[str] = set()

    for aj in active_coding_jobs or []:
        payload = aj.get("payload_json") or {}
        kind = str(payload.get("kind") or "")
        if kind == "fix_bugs":
            return []
        tid = str(payload.get("task_id") or "").strip()
        if not tid:
            raw_tid = str(aj.get("task_id") or "")
            tid = raw_tid[5:] if raw_tid.startswith("CODE-") else raw_tid
        if tid:
            active_task_ids.add(tid)
        task_obj = payload.get("task") or {}
        scope = list(task_obj.get("allowed_files") or payload.get("allowed_files") or ["*"])
        active_scopes.append(scope)
        seat = str(payload.get("seat") or "dev_1").strip()
        busy_seats.add(seat)
        if seat in conn_map:
            busy_conns.add(conn_map[seat])

    free_seats = [
        s for s in available_seats
        if s not in busy_seats and conn_map.get(s, s) not in busy_conns
    ]
    if not free_seats:
        return []

    ordered = sorted(tasks, key=lambda t: (int(t.get("wave") or 1), str(t.get("id") or "")))
    selected: list[tuple[dict[str, Any], str]] = []
    selected_scopes: list[list[str]] = list(active_scopes)
    usage_map = dict(seat_usage_counts) if seat_usage_counts is not None else None

    for task in ordered:
        if not free_seats:
            break
        tid = str(task.get("id") or "").strip()
        if not tid or tid in completed_task_ids or tid in active_task_ids:
            continue
        deps = {str(d).strip() for d in (task.get("depends_on") or []) if str(d).strip()}
        if not (deps <= completed_task_ids):
            continue
        scope = list(task.get("allowed_files") or ["*"])
        # 0-token Overlap Guard: reject concurrent launch if file scopes intersect any active/selected task
        if any(_scopes_overlap(scope, existing) for existing in selected_scopes):
            continue

        chosen_seat = _pick_best_seat_for_task(task, free_seats, seat_usage_counts=usage_map)
        selected.append((task, chosen_seat))
        selected_scopes.append(scope)
        active_task_ids.add(tid)
        if usage_map is not None:
            usage_map[chosen_seat] = int(usage_map.get(chosen_seat, 0) or 0) + 1
        chosen_conn = conn_map.get(chosen_seat, chosen_seat)
        free_seats = [s for s in free_seats if s != chosen_seat and conn_map.get(s, s) != chosen_conn]

    return selected


def update_module_ownership(
    prev_ownership: dict[str, Any] | None,
    *,
    task_id: str,
    title: str,
    owner_seat: str,
    worker_id: str,
    connection_name: str,
    cli_session_id: str,
    changed_files: list[str],
    rationale: str = "",
) -> dict[str, Any]:
    """
    Maintain the project's `module_ownership` map (stored inside `source_code` artifact).
    Tracks which dev seat + CLI session owns each module/file for fast owner-routed bugfixing & PR defense.
    """
    ownership = dict(prev_ownership or {})
    clean_files = sorted({_normalize_path(f) for f in (changed_files or []) if _normalize_path(f)})
    existing = dict(ownership.get(task_id) or {})
    merged_files = sorted(set(existing.get("owned_files") or []) | set(clean_files))
    ownership[task_id] = {
        "task_id": task_id,
        "title": str(title or existing.get("title") or task_id)[:140],
        "owner_seat": str(owner_seat or existing.get("owner_seat") or "dev_1"),
        "worker_id": str(worker_id or existing.get("worker_id") or ""),
        "connection_name": str(connection_name or existing.get("connection_name") or ""),
        "cli_session_id": str(cli_session_id or existing.get("cli_session_id") or ""),
        "owned_files": merged_files,
        "rationale": str(rationale or existing.get("rationale") or "")[:300],
        "updated_at": _utc_iso(),
    }
    return ownership


def extract_file_hints(
    bugs: list[dict[str, Any]] | None = None,
    *,
    qa_logs: str = "",
    user_instruction: str = "",
    known_files: list[str] | None = None,
) -> list[str]:
    """0-token extractor of file paths mentioned in bug tickets, stacktraces, or user messages."""
    known_norm = [_normalize_path(f) for f in (known_files or []) if _normalize_path(f)]
    by_basename: dict[str, list[str]] = {}
    for kf in known_norm:
        base = kf.rsplit("/", 1)[-1].lower()
        by_basename.setdefault(base, []).append(kf)

    found: list[str] = []
    seen: set[str] = set()

    def _add(path_str: str) -> None:
        norm = _normalize_path(path_str)
        if norm and norm not in seen:
            seen.add(norm)
            found.append(norm)

    texts: list[str] = []
    for b in bugs or []:
        for af in (b.get("affected_files") or []):
            _add(str(af))
        for fld in ("title", "repro_steps", "actual", "expected"):
            if b.get(fld):
                texts.append(str(b[fld]))
    if user_instruction:
        texts.append(str(user_instruction))
    if qa_logs:
        texts.append(str(qa_logs)[-6000:])

    blob = "\n".join(texts)
    for m in _FILE_PATH_RE.findall(blob):
        norm = _normalize_path(m)
        # Prefer exact known path match if suffix matches
        matched_known = [kf for kf in known_norm if kf == norm or kf.endswith("/" + norm)]
        if matched_known:
            for mk in matched_known[:2]:
                _add(mk)
        else:
            _add(norm)

    for base_m in _BASENAME_RE.findall(blob):
        matches = by_basename.get(base_m.lower()) or []
        if len(matches) == 1:
            _add(matches[0])

    return found


def _match_owner_for_files(
    file_hints: list[str],
    ownership_map: dict[str, Any],
) -> tuple[dict[str, Any] | None, bool]:
    """
    Return `(best_owner_record, is_cross_module)` for a set of file hints.
    `is_cross_module=True` when hints clearly span files owned by >= 2 different dev seats.
    """
    if not file_hints or not ownership_map:
        return None, False

    seat_scores: dict[str, int] = {}
    seat_records: dict[str, dict[str, Any]] = {}

    for rec in ownership_map.values():
        if not isinstance(rec, dict):
            continue
        seat = str(rec.get("owner_seat") or "").strip()
        owned = [_normalize_path(f) for f in (rec.get("owned_files") or []) if _normalize_path(f)]
        if not seat or not owned:
            continue
        score = 0
        for hint in file_hints:
            h_norm = _normalize_path(hint)
            if not h_norm:
                continue
            if h_norm in owned:
                score += 10
            else:
                h_dir = h_norm.rsplit("/", 1)[0] if "/" in h_norm else ""
                if h_dir and any(o.startswith(h_dir + "/") for o in owned):
                    score += 3
        if score > 0:
            prev_score = seat_scores.get(seat, 0)
            if score > prev_score:
                seat_scores[seat] = score
                seat_records[seat] = rec

    if not seat_scores:
        return None, False

    ranked = sorted(seat_scores.items(), key=lambda kv: (-kv[1], kv[0]))
    top_seat, top_score = ranked[0]
    # Cross-module only if a SECOND distinct seat also has a strong exact-file hit (>= 10)
    is_cross_module = len(ranked) >= 2 and ranked[1][1] >= 10 and top_score >= 10
    return seat_records[top_seat], is_cross_module


def route_bugs_to_owners(
    bugs: list[dict[str, Any]],
    ownership_map: dict[str, Any] | None,
    *,
    qa_logs: str = "",
    user_instruction: str = "",
    known_files: list[str] | None = None,
    available_seats: list[str] | None = None,
) -> list[dict[str, Any]]:
    """
    Route QA bugs or user hotfix instructions directly to the dev seat(s) that authored the affected modules!
    - Single-owner bugs -> routed to that exact `owner_seat` + `cli_session_id` (hot KV-Cache resume!).
    - Multi-owner bug list (e.g. BUG-01 in UI owned by dev_1, BUG-02 in Android owned by dev_2) ->
      split into PARALLEL per-owner bugfix dispatches when >= 2 distinct seats are available and their
      owned files don't overlap!
    - Cross-module bug touching >= 2 owners' files -> escalated cleanly to `lead` (or `dev_1` if single-seat).
    """
    avail = list(available_seats or ["dev_1"])
    ownership = ownership_map or {}
    clean_bugs = list(bugs or [])

    if not clean_bugs:
        return [
            {
                "seat": avail[0],
                "owner_task_id": "",
                "owner_cli_session_id": "",
                "owner_worker_id": "",
                "bugs": [],
                "affected_files": [],
                "routing_reason": "default_seat",
            }
        ]

    # Single user change-request (`user_instruction` set): treat as one atomic request routed to best owner (or lead if cross-module)
    if user_instruction or len(clean_bugs) == 1:
        hints = extract_file_hints(
            clean_bugs,
            qa_logs=qa_logs,
            user_instruction=user_instruction,
            known_files=known_files,
        )
        owner_rec, is_cross = _match_owner_for_files(hints, ownership)
        if is_cross and len(avail) >= 2:
            return [
                {
                    "seat": "lead",
                    "owner_task_id": "",
                    "owner_cli_session_id": "",
                    "owner_worker_id": "",
                    "bugs": clean_bugs,
                    "affected_files": hints,
                    "routing_reason": "cross_module_escalated_to_lead",
                }
            ]
        if owner_rec:
            seat = str(owner_rec.get("owner_seat") or avail[0])
            return [
                {
                    "seat": seat,
                    "owner_task_id": str(owner_rec.get("task_id") or ""),
                    "owner_cli_session_id": str(owner_rec.get("cli_session_id") or ""),
                    "owner_worker_id": str(owner_rec.get("worker_id") or ""),
                    "bugs": clean_bugs,
                    "affected_files": hints or list(owner_rec.get("owned_files") or []),
                    "routing_reason": f"owner_matched({owner_rec.get('task_id')}:{seat})",
                }
            ]
        return [
            {
                "seat": avail[0],
                "owner_task_id": "",
                "owner_cli_session_id": "",
                "owner_worker_id": "",
                "bugs": clean_bugs,
                "affected_files": hints,
                "routing_reason": "no_owner_match_fallback",
            }
        ]

    # Multiple QA bugs: try grouping by module owner so disjoint owners fix IN PARALLEL!
    grouped: dict[str, dict[str, Any]] = {}
    unmatched_bugs: list[dict[str, Any]] = []
    cross_bugs: list[dict[str, Any]] = []

    for bug in clean_bugs:
        hints = extract_file_hints([bug], qa_logs="", user_instruction="", known_files=known_files)
        owner_rec, is_cross = _match_owner_for_files(hints, ownership)
        if is_cross:
            cross_bugs.append(bug)
        elif owner_rec:
            seat = str(owner_rec.get("owner_seat") or avail[0])
            bucket = grouped.setdefault(
                seat,
                {
                    "seat": seat,
                    "owner_task_id": str(owner_rec.get("task_id") or ""),
                    "owner_cli_session_id": str(owner_rec.get("cli_session_id") or ""),
                    "owner_worker_id": str(owner_rec.get("worker_id") or ""),
                    "bugs": [],
                    "affected_files": set(),
                    "routing_reason": f"owner_matched({owner_rec.get('task_id')}:{seat})",
                },
            )
            bucket["bugs"].append(bug)
            bucket["affected_files"].update(hints or list(owner_rec.get("owned_files") or []))
        else:
            unmatched_bugs.append(bug)

    # If there are cross-module bugs OR fewer than 2 distinct seats available, keep a single coordinated ticket
    if cross_bugs or len(avail) < 2 or len(grouped) <= 1:
        all_hints = extract_file_hints(clean_bugs, qa_logs=qa_logs, known_files=known_files)
        if cross_bugs and len(avail) >= 2:
            return [
                {
                    "seat": "lead",
                    "owner_task_id": "",
                    "owner_cli_session_id": "",
                    "owner_worker_id": "",
                    "bugs": clean_bugs,
                    "affected_files": all_hints,
                    "routing_reason": "cross_module_escalated_to_lead",
                }
            ]
        if len(grouped) == 1:
            only = next(iter(grouped.values()))
            only["bugs"] = clean_bugs
            only["affected_files"] = sorted(only["affected_files"] | set(all_hints))
            return [only]
        return [
            {
                "seat": avail[0],
                "owner_task_id": "",
                "owner_cli_session_id": "",
                "owner_worker_id": "",
                "bugs": clean_bugs,
                "affected_files": all_hints,
                "routing_reason": "default_single_bugfix",
            }
        ]

    # Attach any unmatched minor bugs to the first owner bucket; finalize parallel dispatches if scopes are disjoint
    dispatches: list[dict[str, Any]] = []
    for bucket in grouped.values():
        dispatches.append(
            {
                **bucket,
                "affected_files": sorted(bucket["affected_files"]),
            }
        )
    if unmatched_bugs and dispatches:
        dispatches[0]["bugs"].extend(unmatched_bugs)

    # Verify disjointness across parallel buckets — if any two overlap, merge back into a single lead/dev_1 job
    for i in range(len(dispatches)):
        for j in range(i + 1, len(dispatches)):
            if _scopes_overlap(dispatches[i]["affected_files"], dispatches[j]["affected_files"]):
                all_hints = extract_file_hints(clean_bugs, qa_logs=qa_logs, known_files=known_files)
                return [
                    {
                        "seat": "lead" if len(avail) >= 2 else avail[0],
                        "owner_task_id": "",
                        "owner_cli_session_id": "",
                        "owner_worker_id": "",
                        "bugs": clean_bugs,
                        "affected_files": all_hints,
                        "routing_reason": "overlapping_bug_scopes_serialized",
                    }
                ]

    return dispatches


def is_dart_fix_worth_running(logs: str) -> bool:
    """
    Only run `dart fix --apply` when analyzer output does NOT contain unresolved-symbol / missing-URI /
    syntax-broken compile errors (saving ~50-55s wasted Docker container runs on hard compile failures).
    """
    low = str(logs or "").lower()
    if not low.strip():
        return False
    if any(pat in low for pat in _UNFIXABLE_DART_PATTERNS):
        return False
    return True


def is_native_only_diff(changed_files: list[str] | None) -> bool:
    """
    Return True when `changed_files` is non-empty and ONLY modifies native mobile/desktop/tooling files
    (e.g. `android/**/*.kt`, `ios/**/*.swift`, `tool/*.sh`) with ZERO Dart/Web/Asset/pubspec changes.
    """
    clean = [_normalize_path(f) for f in (changed_files or []) if _normalize_path(f)]
    if not clean:
        return False
    for f in clean:
        low = f.lower()
        if low.endswith(".dart") or low.startswith("lib/") or low.startswith("web/") or low.startswith("test/") or low.startswith("assets/") or low == "pubspec.yaml" or low == "pubspec.lock":
            return False
        if not (low.startswith(_NATIVE_ONLY_PREFIXES) or low.endswith(_NATIVE_ONLY_SUFFIXES)):
            return False
    return True


def can_reuse_coding_verify_for_qa(
    src_data: dict[str, Any] | None,
    git_head_sha: str,
    *,
    is_flutter: bool,
    repo_has_web_build: bool,
) -> tuple[bool, str]:
    """
    Determine whether QA can safely reuse Coding's just-completed Docker Sandbox verification on the exact
    same `git_head_sha` (Code QA lives in Coding; QA focuses 100% on On-Screen Functional & Non-Functional testing).
    - Applies across ALL stacks (Flutter, Python, Node) when Coding verified the exact same HEAD commit cleanly.
    - NEVER reuses if `main` moved between worktree base and merge (`latest_verify_reusable=False`).
    """
    if not src_data or not git_head_sha:
        return False, "no_head_sha"
    verified_sha = str(src_data.get("latest_verify_head_sha") or "").strip()
    if not verified_sha or verified_sha != git_head_sha:
        return False, "sha_mismatch"
    if not bool(src_data.get("latest_verify_reusable")):
        return False, "main_advanced_needs_integration_verify"
    latest_verify = src_data.get("latest_verify") or {}
    if not bool(latest_verify.get("ok")):
        return False, "coding_verify_not_ok"
    native_only = bool(src_data.get("latest_native_only"))
    if is_flutter and not repo_has_web_build and not native_only:
        return False, "missing_web_build_artifact"
    return True, "coding_verify_sha_match"
