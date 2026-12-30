"""Shared database layer (PostgreSQL with SKIP LOCKED in Docker; SQLite fallback for local/tests)."""
from __future__ import annotations

import os
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
    create_engine,
    delete,
    desc,
    insert,
    inspect,
    or_,
    select,
    text,
    update,
)
from sqlalchemy.engine import Engine

from .runtime_stacks import DEFAULT_RUNTIME_STACK, normalize_runtime_stack

VALID_OVERSIGHT_MODES = ("steer", "semi_auto", "autonomous")

DEFAULT_PROJECT_POLICY: dict[str, Any] = {
    "network_install": "allow",         # allow | require_approval | block (Phase 1 install only; Phase 2 verify always --network none)
    "auto_merge_main": "allow",         # allow | require_approval
    "max_coding_autofix_rounds": 2,     # 0..3
    "max_qa_bugfix_cycles": 1,          # 0..2
    "allow_browser_qa": "allow",        # allow | block
    "qa_mode": "screen_only",           # screen_only (UI functional & non-functional) | adversarial_code
    "cross_ai_tech_review": "allow",    # allow | off (Principal Tech Reviewer cross-checks Architect before Gate #2)
    "pr_code_review": "auto",           # auto | always | off (Cross-AI PR Diff Review before merging to main)
    "runtime_stack": DEFAULT_RUNTIME_STACK,  # python-fastapi | node-react-vite | fullstack-py-node
    "task_max_tokens": 0,  # 0 = unlimited tokens (bounded by real worker quota, max_coding_autofix_rounds & wall time)
}


def normalize_oversight_mode(mode: str | None) -> str:
    val = (mode or "steer").strip().lower()
    return val if val in VALID_OVERSIGHT_MODES else "steer"


def normalize_policy(raw: dict[str, Any] | None) -> dict[str, Any]:
    merged = dict(DEFAULT_PROJECT_POLICY)
    if isinstance(raw, dict):
        if raw.get("network_install") in ("allow", "require_approval", "block"):
            merged["network_install"] = raw["network_install"]
        if raw.get("auto_merge_main") in ("allow", "require_approval"):
            merged["auto_merge_main"] = raw["auto_merge_main"]
        if raw.get("allow_browser_qa") in ("allow", "block"):
            merged["allow_browser_qa"] = raw["allow_browser_qa"]
        if raw.get("qa_mode") in ("screen_only", "adversarial_code"):
            merged["qa_mode"] = raw["qa_mode"]
        if raw.get("cross_ai_tech_review") in ("allow", "off"):
            merged["cross_ai_tech_review"] = raw["cross_ai_tech_review"]
        if raw.get("pr_code_review") in ("auto", "always", "off"):
            merged["pr_code_review"] = raw["pr_code_review"]
        if "runtime_stack" in raw:
            merged["runtime_stack"] = normalize_runtime_stack(raw.get("runtime_stack"))
        if "max_coding_autofix_rounds" in raw:
            try:
                merged["max_coding_autofix_rounds"] = max(0, min(3, int(raw["max_coding_autofix_rounds"])))
            except (TypeError, ValueError):
                pass
        if "max_qa_bugfix_cycles" in raw:
            try:
                merged["max_qa_bugfix_cycles"] = max(0, min(2, int(raw["max_qa_bugfix_cycles"])))
            except (TypeError, ValueError):
                pass
        if "task_max_tokens" in raw:
            try:
                v = int(raw["task_max_tokens"])
                merged["task_max_tokens"] = 0 if v <= 0 else max(50_000, min(20_000_000, v))
            except (TypeError, ValueError):
                pass
        if isinstance(raw.get("pm_session"), dict):
            sid = str(raw["pm_session"].get("session_id") or "").strip()[:128]
            wid = str(raw["pm_session"].get("worker_id") or "").strip()[:128]
            if sid:
                merged["pm_session"] = {"session_id": sid, "worker_id": wid}
    return merged


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def new_id() -> str:
    return uuid.uuid4().hex


metadata = MetaData()

projects = Table(
    "projects",
    metadata,
    Column("id", String(32), primary_key=True),
    Column("name", String(200), nullable=False),
    Column("product_type", String(80), nullable=False, default="Web / Local App"),
    Column("workspace_path", Text, nullable=False, default=""),
    Column("verify_command", Text, nullable=False, default=""),
    Column("description", Text, nullable=False, default=""),
    Column("stage", Integer, nullable=False, default=0),
    Column("status", String(40), nullable=False, default="active"),
    Column("paused", Boolean, nullable=False, default=False),
    Column("tech_constraints", Text, nullable=False, default=""),
    Column("oversight_mode", String(24), nullable=False, default="steer"),
    Column("policy_json", JSON, nullable=False, default=dict),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)

evidence_items = Table(
    "evidence_items",
    metadata,
    Column("id", String(32), primary_key=True),
    Column("project_id", String(32), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("code", String(24), nullable=False),
    Column("kind", String(80), nullable=False),
    Column("title", String(240), nullable=False),
    Column("content", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    UniqueConstraint("project_id", "code", name="uq_project_evidence_code"),
)

messages = Table(
    "messages",
    metadata,
    Column("id", String(32), primary_key=True),
    Column("project_id", String(32), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("sender", String(20), nullable=False),  # 'user' | 'pm' | 'system'
    Column("role", String(32), nullable=False, default="PM"),
    Column("content", Text, nullable=False),
    Column("actions_json", JSON, nullable=False, default=list),
    Column("created_at", DateTime(timezone=True), nullable=False),
)

artifacts = Table(
    "artifacts",
    metadata,
    Column("id", String(32), primary_key=True),
    Column("project_id", String(32), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("kind", String(48), nullable=False, index=True),  # requirement, adr, api_contract, ...
    Column("version", Integer, nullable=False),
    Column("status", String(24), nullable=False, default="draft"),  # draft | in_review | approved | superseded
    Column("title", String(240), nullable=False),
    Column("stage_label", String(60), nullable=False, default="Giai đoạn 1"),
    Column("owner_role", String(32), nullable=False, default="BA"),
    Column("data_json", JSON, nullable=False),
    Column("diagrams_json", JSON, nullable=False, default=list),
    Column("validation_json", JSON, nullable=False, default=dict),
    Column("created_by", String(200), nullable=False, default="BA"),
    Column("approved_at", DateTime(timezone=True), nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    UniqueConstraint("project_id", "kind", "version", name="uq_project_artifact_version"),
)

objections = Table(
    "objections",
    metadata,
    Column("id", String(32), primary_key=True),
    Column("project_id", String(32), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("code", String(32), nullable=False),
    Column("raised_by", String(32), nullable=False),
    Column("target_artifact", String(48), nullable=False),
    Column("target_ref", String(80), nullable=False),
    Column("severity", String(20), nullable=False, default="blocking"),
    Column("reason", Text, nullable=False),
    Column("options_json", JSON, nullable=False, default=list),
    Column("debate_round", Integer, nullable=False, default=0),
    Column("pm_response", Text, nullable=False, default=""),
    Column("status", String(32), nullable=False, default="escalated"),  # open | pm_replied | escalated | resolved
    Column("resolution_json", JSON, nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("resolved_at", DateTime(timezone=True), nullable=True),
)

execution_jobs = Table(
    "execution_jobs",
    metadata,
    Column("id", String(32), primary_key=True),
    Column("project_id", String(32), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("task_id", String(64), nullable=False),
    Column("wave", Integer, nullable=False, default=0),
    Column("role", String(32), nullable=False, index=True),
    Column("title", String(240), nullable=False),
    Column("status", String(24), nullable=False, default="pending", index=True),  # pending|running|blocked|completed|failed
    Column("payload_json", JSON, nullable=False, default=dict),
    Column("result_json", JSON, nullable=True),
    Column("metrics_json", JSON, nullable=False, default=dict),
    Column("worker_name", String(120), nullable=False, default=""),
    Column("model_used", String(160), nullable=False, default=""),
    Column("attempt", Integer, nullable=False, default=0),
    Column("max_attempts", Integer, nullable=False, default=2),
    Column("execution_id", String(64), nullable=True),
    Column("lease_token", String(64), nullable=True),
    Column("lease_expires_at", DateTime(timezone=True), nullable=True),
    Column("last_error", Text, nullable=False, default=""),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("started_at", DateTime(timezone=True), nullable=True),
    Column("finished_at", DateTime(timezone=True), nullable=True),
)
Index("ix_exec_jobs_claim", execution_jobs.c.status, execution_jobs.c.created_at)

domain_events = Table(
    "domain_events",
    metadata,
    Column("seq", Integer, primary_key=True, autoincrement=True),
    Column("id", String(32), nullable=False, unique=True),
    Column("project_id", String(32), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("role", String(64), nullable=False),
    Column("event_type", String(80), nullable=False, index=True),
    Column("summary", Text, nullable=False),
    Column("payload_json", JSON, nullable=False, default=dict),
    Column("created_at", DateTime(timezone=True), nullable=False),
)

company_lessons = Table(
    "company_lessons",
    metadata,
    Column("id", String(32), primary_key=True),
    Column("title", String(240), nullable=False),
    Column("stack", String(64), nullable=False, default="general", index=True),
    Column("category", String(48), nullable=False, default="general", index=True),
    Column("severity", String(20), nullable=False, default="high"),
    Column("symptom", Text, nullable=False, default=""),
    Column("root_cause", Text, nullable=False, default=""),
    Column("rule", Text, nullable=False),
    Column("source_project_id", String(32), nullable=False, default=""),
    Column("source_job_id", String(64), nullable=False, default=""),
    Column("times_applied", Integer, nullable=False, default=0),
    Column("active", Boolean, nullable=False, default=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)


def _ensure_schema_migrations(engine: Engine) -> None:
    """Safely add new v2 columns to existing PostgreSQL / SQLite databases without losing data."""
    insp = inspect(engine)
    is_pg = engine.dialect.name == "postgresql"
    json_default = "'{}'::json" if is_pg else "'{}'"
    with engine.begin() as conn:
        if insp.has_table("projects"):
            p_cols = {c["name"] for c in insp.get_columns("projects")}
            if "oversight_mode" not in p_cols:
                conn.execute(text("ALTER TABLE projects ADD COLUMN oversight_mode VARCHAR(24) NOT NULL DEFAULT 'steer'"))
            if "policy_json" not in p_cols:
                conn.execute(text(f"ALTER TABLE projects ADD COLUMN policy_json JSON NOT NULL DEFAULT {json_default}"))
        if insp.has_table("execution_jobs"):
            j_cols = {c["name"] for c in insp.get_columns("execution_jobs")}
            if "metrics_json" not in j_cols:
                conn.execute(text(f"ALTER TABLE execution_jobs ADD COLUMN metrics_json JSON NOT NULL DEFAULT {json_default}"))
            if "execution_id" not in j_cols:
                conn.execute(text("ALTER TABLE execution_jobs ADD COLUMN execution_id VARCHAR(64)"))


def build_engine(default_sqlite_path: Path) -> Engine:
    url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        default_sqlite_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        url = f"sqlite:///{default_sqlite_path}"
    connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
    engine = create_engine(url, pool_pre_ping=True, future=True, connect_args=connect_args)
    if url.startswith("postgresql"):
        # Wait briefly for Postgres container startup if booting concurrently.
        deadline = time.monotonic() + 20
        while True:
            try:
                metadata.create_all(engine)
                _ensure_schema_migrations(engine)
                break
            except Exception:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.6)
    else:
        metadata.create_all(engine)
        _ensure_schema_migrations(engine)
    return engine


def iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


class CoreStore:
    """Repository & durable SKIP LOCKED job queue backed by PostgreSQL (or SQLite in tests)."""

    def __init__(self, engine: Engine):
        self.engine = engine
        self.is_postgres = engine.dialect.name == "postgresql"
        try:
            self.seed_default_company_lessons()
        except Exception:
            pass

    # ---------- Projects ----------
    def list_projects(self) -> list[dict[str, Any]]:
        with self.engine.begin() as conn:
            rows = conn.execute(select(projects).order_by(desc(projects.c.updated_at))).mappings().all()
            return [self._ser_project(r) for r in rows]

    def get_project(self, project_id: str) -> dict[str, Any] | None:
        with self.engine.begin() as conn:
            row = conn.execute(select(projects).where(projects.c.id == project_id)).mappings().first()
            return self._ser_project(row) if row else None

    def create_project(
        self,
        *,
        name: str,
        product_type: str,
        workspace_path: str,
        verify_command: str,
        description: str,
        oversight_mode: str = "steer",
        policy_json: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        now = utc_now()
        pid = new_id()
        mode = normalize_oversight_mode(oversight_mode)
        policy = normalize_policy(policy_json)
        with self.engine.begin() as conn:
            conn.execute(
                insert(projects).values(
                    id=pid,
                    name=name.strip(),
                    product_type=product_type.strip() or "Web / Local App",
                    workspace_path=workspace_path.strip(),
                    verify_command=verify_command.strip(),
                    description=description.strip(),
                    stage=0,
                    status="active",
                    paused=False,
                    tech_constraints="",
                    oversight_mode=mode,
                    policy_json=policy,
                    created_at=now,
                    updated_at=now,
                )
            )
            self._append_event(
                conn,
                pid,
                "User",
                "project.created",
                f"Khởi tạo dự án: {name.strip()} (chế độ {mode})",
                {"product_type": product_type, "workspace_path": workspace_path, "oversight_mode": mode},
            )
        return self.get_project(pid)  # type: ignore[return-value]

    def update_project(self, project_id: str, **fields: Any) -> dict[str, Any] | None:
        if "oversight_mode" in fields:
            fields["oversight_mode"] = normalize_oversight_mode(fields["oversight_mode"])
        if "policy_json" in fields:
            existing = self.get_project(project_id)
            base = dict((existing or {}).get("policy_json") or DEFAULT_PROJECT_POLICY)
            if isinstance(fields["policy_json"], dict):
                base.update(fields["policy_json"])
            fields["policy_json"] = normalize_policy(base)
        fields["updated_at"] = utc_now()
        with self.engine.begin() as conn:
            conn.execute(update(projects).where(projects.c.id == project_id).values(**fields))
        return self.get_project(project_id)

    def delete_project(self, project_id: str) -> None:
        with self.engine.begin() as conn:
            for tbl in (domain_events, execution_jobs, objections, artifacts, messages, evidence_items):
                conn.execute(delete(tbl).where(tbl.c.project_id == project_id))
            conn.execute(delete(projects).where(projects.c.id == project_id))

    # ---------- Evidence ----------
    def list_evidence(self, project_id: str) -> list[dict[str, Any]]:
        with self.engine.begin() as conn:
            rows = conn.execute(
                select(evidence_items).where(evidence_items.c.project_id == project_id).order_by(evidence_items.c.created_at)
            ).mappings().all()
            return [self._ser_row(r) for r in rows]

    def add_evidence(self, project_id: str, *, kind: str, title: str, content: str) -> dict[str, Any]:
        now = utc_now()
        eid = new_id()
        with self.engine.begin() as conn:
            existing = conn.execute(
                select(evidence_items.c.code).where(evidence_items.c.project_id == project_id)
            ).scalars().all()
            next_num = len(existing) + 1
            code = f"EV-{next_num:02d}"
            while code in existing:
                next_num += 1
                code = f"EV-{next_num:02d}"
            conn.execute(
                insert(evidence_items).values(
                    id=eid,
                    project_id=project_id,
                    code=code,
                    kind=kind.strip(),
                    title=title.strip(),
                    content=content.strip(),
                    created_at=now,
                )
            )
            self._append_event(
                conn,
                project_id,
                "User",
                "evidence.added",
                f"Nạp bằng chứng {code}: {title.strip()}",
                {"code": code, "kind": kind, "title": title},
            )
            row = conn.execute(select(evidence_items).where(evidence_items.c.id == eid)).mappings().first()
            return self._ser_row(row)

    # ---------- Messages ----------
    def list_messages(self, project_id: str) -> list[dict[str, Any]]:
        with self.engine.begin() as conn:
            rows = conn.execute(
                select(messages).where(messages.c.project_id == project_id).order_by(messages.c.created_at)
            ).mappings().all()
            return [self._ser_row(r) for r in rows]

    def add_message(
        self,
        project_id: str,
        *,
        sender: str,
        role: str,
        content: str,
        actions: list[str] | None = None,
    ) -> dict[str, Any]:
        now = utc_now()
        mid = new_id()
        with self.engine.begin() as conn:
            conn.execute(
                insert(messages).values(
                    id=mid,
                    project_id=project_id,
                    sender=sender,
                    role=role,
                    content=content,
                    actions_json=actions or [],
                    created_at=now,
                )
            )
            conn.execute(update(projects).where(projects.c.id == project_id).values(updated_at=now))
            row = conn.execute(select(messages).where(messages.c.id == mid)).mappings().first()
            return self._ser_row(row)

    # ---------- Artifacts ----------
    def list_latest_artifacts(self, project_id: str) -> list[dict[str, Any]]:
        with self.engine.begin() as conn:
            rows = conn.execute(
                select(artifacts)
                .where(artifacts.c.project_id == project_id)
                .order_by(artifacts.c.kind, desc(artifacts.c.version))
            ).mappings().all()
            latest: dict[str, dict[str, Any]] = {}
            for r in rows:
                if r["kind"] not in latest:
                    latest[r["kind"]] = self._ser_row(r)
            return list(latest.values())

    def get_latest_artifact(self, project_id: str, kind: str) -> dict[str, Any] | None:
        with self.engine.begin() as conn:
            row = conn.execute(
                select(artifacts)
                .where(artifacts.c.project_id == project_id, artifacts.c.kind == kind)
                .order_by(desc(artifacts.c.version))
                .limit(1)
            ).mappings().first()
            return self._ser_row(row) if row else None

    def list_artifact_versions(self, project_id: str, kind: str) -> list[dict[str, Any]]:
        with self.engine.begin() as conn:
            rows = conn.execute(
                select(artifacts)
                .where(artifacts.c.project_id == project_id, artifacts.c.kind == kind)
                .order_by(desc(artifacts.c.version))
            ).mappings().all()
            return [self._ser_row(r) for r in rows]

    def has_active_job(self, project_id: str, role: str, *, exclude_job_id: str | None = None) -> dict[str, Any] | None:
        with self.engine.begin() as conn:
            stmt = select(execution_jobs).where(
                execution_jobs.c.project_id == project_id,
                execution_jobs.c.role == role,
                execution_jobs.c.status.in_(["pending", "running"]),
            )
            if exclude_job_id:
                stmt = stmt.where(execution_jobs.c.id != exclude_job_id)
            row = conn.execute(stmt.limit(1)).mappings().first()
            return self._ser_row(row) if row else None

    def list_active_jobs(
        self,
        project_id: str,
        role: str | None = None,
        *,
        exclude_job_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """List all pending/running jobs for a project (optionally filtered by role) for parallel Wave scheduling."""
        with self.engine.begin() as conn:
            stmt = select(execution_jobs).where(
                execution_jobs.c.project_id == project_id,
                execution_jobs.c.status.in_(["pending", "running"]),
            )
            if role:
                stmt = stmt.where(execution_jobs.c.role == role)
            if exclude_job_id:
                stmt = stmt.where(execution_jobs.c.id != exclude_job_id)
            rows = conn.execute(stmt.order_by(execution_jobs.c.created_at)).mappings().all()
            return [self._ser_row(r) for r in rows]

    def cancel_job(self, project_id: str, job_id: str) -> dict[str, Any] | None:
        now = utc_now()
        with self.engine.begin() as conn:
            row = conn.execute(
                select(execution_jobs).where(execution_jobs.c.id == job_id, execution_jobs.c.project_id == project_id)
            ).mappings().first()
            if not row or row["status"] not in ("pending", "running"):
                return None
            conn.execute(
                update(execution_jobs)
                .where(execution_jobs.c.id == job_id)
                .values(status="blocked", last_error="Đã hủy bởi người dùng", lease_token=None, lease_expires_at=None, finished_at=now)
            )
            self._append_event(
                conn,
                project_id,
                "User",
                "job.cancelled",
                f"Người dùng hủy ticket {row['task_id']}",
                {"job_id": job_id, "task_id": row["task_id"]},
            )
            updated = conn.execute(select(execution_jobs).where(execution_jobs.c.id == job_id)).mappings().first()
            return self._ser_row(updated)

    def save_artifact(
        self,
        project_id: str,
        *,
        kind: str,
        title: str,
        stage_label: str,
        owner_role: str,
        status: str,
        data: dict[str, Any],
        diagrams: list[dict[str, Any]] | None = None,
        validation: dict[str, Any] | None = None,
        created_by: str = "BA",
    ) -> dict[str, Any]:
        now = utc_now()
        aid = new_id()
        with self.engine.begin() as conn:
            prev = conn.execute(
                select(artifacts.c.id, artifacts.c.version)
                .where(artifacts.c.project_id == project_id, artifacts.c.kind == kind)
                .order_by(desc(artifacts.c.version))
                .limit(1)
            ).first()
            version = (prev.version + 1) if prev else 1
            if prev:
                conn.execute(
                    update(artifacts)
                    .where(artifacts.c.project_id == project_id, artifacts.c.kind == kind, artifacts.c.status != "approved")
                    .values(status="superseded")
                )
            conn.execute(
                insert(artifacts).values(
                    id=aid,
                    project_id=project_id,
                    kind=kind,
                    version=version,
                    status=status,
                    title=title,
                    stage_label=stage_label,
                    owner_role=owner_role,
                    data_json=data,
                    diagrams_json=diagrams or [],
                    validation_json=validation or {},
                    created_by=created_by[:200],
                    approved_at=now if status == "approved" else None,
                    created_at=now,
                )
            )
            event_role = "User" if created_by.startswith("User") else owner_role
            self._append_event(
                conn,
                project_id,
                event_role,
                "artifact.created",
                f"Lưu hồ sơ {title} (v{version})",
                {"kind": kind, "version": version, "status": status, "created_by": created_by, "validation": validation or {}},
            )
            row = conn.execute(select(artifacts).where(artifacts.c.id == aid)).mappings().first()
            return self._ser_row(row)

    def approve_artifact(
        self,
        project_id: str,
        kind: str,
        *,
        actor: str = "User",
        auto_mode: str = "",
    ) -> dict[str, Any] | None:
        now = utc_now()
        with self.engine.begin() as conn:
            row = conn.execute(
                select(artifacts)
                .where(artifacts.c.project_id == project_id, artifacts.c.kind == kind)
                .order_by(desc(artifacts.c.version))
                .limit(1)
            ).mappings().first()
            if not row:
                return None
            conn.execute(
                update(artifacts).where(artifacts.c.id == row["id"]).values(status="approved", approved_at=now)
            )
            ev_role = "System" if auto_mode else (actor or "User")
            summary = (
                f"Hệ thống tự động duyệt hồ sơ {row['title']} (v{row['version']} · chế độ {auto_mode})"
                if auto_mode
                else f"Người dùng duyệt hồ sơ {row['title']} (v{row['version']})"
            )
            self._append_event(
                conn,
                project_id,
                ev_role,
                "artifact.approved",
                summary,
                {"kind": kind, "version": row["version"], "auto_mode": auto_mode or None},
            )
            match_conds = [objections.c.target_artifact == kind]
            if kind == "requirement":
                match_conds.append(objections.c.raised_by == "BA")
            elif kind in ("adr", "api_contract", "task_contract"):
                match_conds.append(objections.c.raised_by == "Architect")
            stale_rows = conn.execute(
                select(objections.c.id, objections.c.code).where(
                    objections.c.project_id == project_id,
                    objections.c.status != "resolved",
                    or_(*match_conds),
                )
            ).mappings().all()
            if stale_rows:
                stale_ids = [r["id"] for r in stale_rows]
                codes = [r["code"] for r in stale_rows]
                conn.execute(
                    update(objections)
                    .where(objections.c.id.in_(stale_ids))
                    .values(
                        status="resolved",
                        resolved_at=now,
                        resolution_json={
                            "option_id": "APPROVED_AT_GATE",
                            "note": f"Tự động đóng khi duyệt hồ sơ {row['title']} (v{row['version']})",
                            "decided_by": ev_role,
                        },
                    )
                )
                self._append_event(
                    conn,
                    project_id,
                    ev_role,
                    "objection.auto_resolved",
                    f"Tự động đóng {len(stale_rows)} phiếu phản biện đã qua cổng ({', '.join(codes)})",
                    {"codes": codes, "kind": kind, "version": row["version"]},
                )
            updated = conn.execute(select(artifacts).where(artifacts.c.id == row["id"])).mappings().first()
            return self._ser_row(updated)

    # ---------- Objections ----------
    def list_objections(self, project_id: str) -> list[dict[str, Any]]:
        with self.engine.begin() as conn:
            rows = conn.execute(
                select(objections).where(objections.c.project_id == project_id).order_by(desc(objections.c.created_at))
            ).mappings().all()
            return [self._ser_row(r) for r in rows]

    def create_objection(
        self,
        project_id: str,
        *,
        raised_by: str,
        target_artifact: str,
        target_ref: str,
        severity: str,
        reason: str,
        options: list[dict[str, Any]],
        debate_round: int = 1,
    ) -> dict[str, Any]:
        now = utc_now()
        oid = new_id()
        with self.engine.begin() as conn:
            count = len(
                conn.execute(select(objections.c.id).where(objections.c.project_id == project_id)).all()
            )
            code = f"OBJ-{count + 1:02d}"
            # Max 1 internal debate round; escalate directly to user once debate_round >= 1
            status = "escalated" if debate_round >= 1 else "open"
            conn.execute(
                insert(objections).values(
                    id=oid,
                    project_id=project_id,
                    code=code,
                    raised_by=raised_by,
                    target_artifact=target_artifact,
                    target_ref=target_ref,
                    severity=severity,
                    reason=reason,
                    options_json=options,
                    debate_round=debate_round,
                    pm_response="",
                    status=status,
                    resolution_json=None,
                    created_at=now,
                    resolved_at=None,
                )
            )
            self._append_event(
                conn,
                project_id,
                raised_by,
                "objection.raised",
                f"Phiếu phản biện {code} ({target_ref}): {reason[:120]}",
                {"code": code, "target_ref": target_ref, "severity": severity, "debate_round": debate_round},
            )
            row = conn.execute(select(objections).where(objections.c.id == oid)).mappings().first()
            return self._ser_row(row)

    def resolve_objection(
        self,
        project_id: str,
        objection_id: str,
        *,
        option_id: str,
        note: str = "",
        decided_by: str = "User",
    ) -> dict[str, Any] | None:
        now = utc_now()
        actor = (decided_by or "User").strip() or "User"
        with self.engine.begin() as conn:
            row = conn.execute(
                select(objections).where(objections.c.id == objection_id, objections.c.project_id == project_id)
            ).mappings().first()
            if not row:
                return None
            resolution = {"option_id": option_id, "note": note.strip(), "decided_by": actor}
            conn.execute(
                update(objections)
                .where(objections.c.id == objection_id)
                .values(status="resolved", resolution_json=resolution, resolved_at=now)
            )
            summary = (
                f"Autonomous tự chốt {row['code']} → Option {option_id}"
                if actor == "Autonomous"
                else f"Người dùng chốt {row['code']} → Option {option_id}"
            )
            self._append_event(
                conn,
                project_id,
                actor,
                "objection.resolved",
                summary,
                {"code": row["code"], **resolution},
            )
            updated = conn.execute(select(objections).where(objections.c.id == objection_id)).mappings().first()
            return self._ser_row(updated)

    # ---------- Execution Jobs (SKIP LOCKED Queue) ----------
    def enqueue_job(
        self,
        project_id: str,
        *,
        task_id: str,
        role: str,
        title: str,
        payload: dict[str, Any],
        wave: int = 0,
        max_attempts: int = 2,
    ) -> dict[str, Any]:
        now = utc_now()
        jid = new_id()
        with self.engine.begin() as conn:
            conn.execute(
                insert(execution_jobs).values(
                    id=jid,
                    project_id=project_id,
                    task_id=task_id,
                    wave=wave,
                    role=role,
                    title=title,
                    status="pending",
                    payload_json=payload,
                    result_json=None,
                    worker_name="",
                    model_used="",
                    attempt=0,
                    max_attempts=max_attempts,
                    lease_token=None,
                    lease_expires_at=None,
                    last_error="",
                    created_at=now,
                    started_at=None,
                    finished_at=None,
                )
            )
            self._append_event(
                conn,
                project_id,
                "System",
                "job.enqueued",
                f"Tạo ticket {task_id} giao phòng {role}: {title}",
                {"job_id": jid, "task_id": task_id, "role": role, "wave": wave},
            )
            row = conn.execute(select(execution_jobs).where(execution_jobs.c.id == jid)).mappings().first()
            return self._ser_row(row)

    def list_jobs(self, project_id: str) -> list[dict[str, Any]]:
        with self.engine.begin() as conn:
            rows = conn.execute(
                select(execution_jobs)
                .where(execution_jobs.c.project_id == project_id)
                .order_by(desc(execution_jobs.c.created_at))
            ).mappings().all()
            return [self._ser_row(r) for r in rows]

    def recover_stale_jobs(
        self,
        *,
        expired_only: bool = False,
        exclude_job_ids: set[str] | None = None,
    ) -> int:
        """Recover stranded `running` jobs. On startup (`expired_only=False`), reclaim all running jobs;
        during periodic sweeps (`expired_only=True`), ONLY reclaim jobs whose lease truly expired and aren't active in-process."""
        now = utc_now()
        excluded = set(exclude_job_ids or ())
        recovered = 0
        with self.engine.begin() as conn:
            stmt = select(execution_jobs).where(execution_jobs.c.status == "running")
            if expired_only:
                stmt = stmt.where(
                    execution_jobs.c.lease_expires_at.is_not(None),
                    execution_jobs.c.lease_expires_at < now,
                )
            rows = conn.execute(stmt).mappings().all()
            for row in rows:
                if row["id"] in excluded:
                    continue
                refunded_attempt = max(0, int(row["attempt"] or 1) - 1)
                next_status = "pending"
                last_err = (
                    "Ticket hết hạn lease khi đang chạy — tự động xếp hàng lại."
                    if expired_only
                    else "Hệ thống vừa khởi động lại khi ticket đang chạy — tự động xếp hàng lại (không trừ lượt thử)."
                )
                ev_msg = (
                    f"Tự động thu hồi ticket {row['task_id']} do hết hạn lease ({next_status})"
                    if expired_only
                    else f"Tự động thu hồi ticket {row['task_id']} sau khi khởi động lại ({next_status})"
                )
                conn.execute(
                    update(execution_jobs)
                    .where(execution_jobs.c.id == row["id"])
                    .values(
                        status=next_status,
                        attempt=refunded_attempt,
                        lease_token=None,
                        lease_expires_at=None,
                        started_at=None,
                        finished_at=None,
                        last_error=last_err,
                    )
                )
                self._append_event(
                    conn,
                    row["project_id"],
                    "System",
                    "job.recovered",
                    ev_msg,
                    {"job_id": row["id"], "task_id": row["task_id"], "next_status": next_status, "expired_only": expired_only},
                )
                recovered += 1
        return recovered

    def extend_job_lease(self, job_id: str, *, lease_token: str | None = None, lease_seconds: int = 900) -> bool:
        """Heartbeat: extend an active running job's lease so long Coding/Flutter/CI tasks are never falsely reclaimed."""
        now = utc_now()
        expires = now + timedelta(seconds=lease_seconds)
        with self.engine.begin() as conn:
            conds = [execution_jobs.c.id == job_id, execution_jobs.c.status == "running"]
            if lease_token:
                conds.append(execution_jobs.c.lease_token == lease_token)
            res = conn.execute(
                update(execution_jobs).where(*conds).values(lease_expires_at=expires)
            )
            return res.rowcount == 1

    @staticmethod
    def _parse_iso_utc(raw: Any) -> datetime | None:
        if not raw:
            return None
        try:
            dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
        except (ValueError, TypeError):
            return None

    def claim_next_job(
        self,
        *,
        dispatcher_id: str = "dispatcher-1",
        lease_seconds: int = 900,
        active_job_ids: set[str] | None = None,
        allow_network_wait: bool = True,
    ) -> dict[str, Any] | None:
        """Atomically claim one pending job whose project is not paused (PostgreSQL SKIP LOCKED).

        Respects `metrics_json['network_wait_until']` so jobs waiting for internet recovery
        are never claimed early or while outbound connectivity is still down.
        """
        now = utc_now()
        with self.engine.begin() as conn:
            # Recover expired leases first — NEVER reclaim a job that is still actively executing in-process!
            expire_conds = [
                execution_jobs.c.status == "running",
                execution_jobs.c.lease_expires_at.is_not(None),
                execution_jobs.c.lease_expires_at < now,
            ]
            if active_job_ids:
                expire_conds.append(execution_jobs.c.id.notin_(list(active_job_ids)))
            conn.execute(
                update(execution_jobs)
                .where(*expire_conds)
                .values(status="pending", lease_token=None, lease_expires_at=None, last_error="Lease expired; re-queued")
            )
            stmt = (
                select(execution_jobs)
                .join(projects, projects.c.id == execution_jobs.c.project_id)
                .where(execution_jobs.c.status == "pending", projects.c.paused.is_(False))
                .order_by(execution_jobs.c.created_at)
                .limit(25)
            )
            if self.is_postgres:
                stmt = stmt.with_for_update(skip_locked=True)
            rows = conn.execute(stmt).mappings().all()
            # Serialize PM jobs per project so PM-INTAKE and user PM-TURN never execute concurrently on the same project
            running_pm_projects = {
                r[0]
                for r in conn.execute(
                    select(execution_jobs.c.project_id).where(
                        execution_jobs.c.status == "running",
                        execution_jobs.c.role == "PM",
                    )
                ).all()
            }
            row = None
            was_network_waiting = False
            for cand in rows:
                if cand["role"] == "PM" and cand["project_id"] in running_pm_projects:
                    continue
                c_metrics = dict(cand["metrics_json"] or {})
                wait_until = self._parse_iso_utc(c_metrics.get("network_wait_until"))
                if wait_until is not None:
                    if not allow_network_wait or wait_until > now:
                        continue
                    was_network_waiting = True
                row = cand
                break
            if not row:
                return None
            lease_token = new_id()
            execution_id = new_id()
            expires = now + timedelta(seconds=lease_seconds)
            next_metrics = dict(row["metrics_json"] or {})
            prev_net_retries = int(next_metrics.get("network_retries") or 0)
            if was_network_waiting:
                next_metrics.pop("network_wait_until", None)
                next_metrics.pop("network_wait_started_at", None)
                next_metrics.pop("network_retries", None)
                next_metrics.pop("network_last_error", None)
            res = conn.execute(
                update(execution_jobs)
                .where(execution_jobs.c.id == row["id"], execution_jobs.c.status == "pending")
                .values(
                    status="running",
                    attempt=row["attempt"] + 1,
                    execution_id=execution_id,
                    lease_token=lease_token,
                    lease_expires_at=expires,
                    started_at=now,
                    last_error="",
                    metrics_json=next_metrics,
                )
            )
            if res.rowcount != 1:
                return None
            if was_network_waiting:
                self._append_event(
                    conn,
                    row["project_id"],
                    row["role"],
                    "job.network_resumed",
                    f"Mạng đã phục hồi — tự động chạy tiếp ticket {row['task_id']} sau {prev_net_retries} lần chờ mạng!",
                    {"job_id": row["id"], "task_id": row["task_id"], "network_retries": prev_net_retries},
                )
            self._append_event(
                conn,
                row["project_id"],
                row["role"],
                "job.claimed",
                f"Phòng {row['role']} nhận ticket {row['task_id']} (lần {row['attempt'] + 1}/{row['max_attempts']})",
                {"job_id": row["id"], "task_id": row["task_id"], "execution_id": execution_id, "dispatcher": dispatcher_id},
            )
            claimed = conn.execute(select(execution_jobs).where(execution_jobs.c.id == row["id"])).mappings().first()
            return self._ser_row(claimed)

    def has_due_network_wait_jobs(self) -> bool:
        """Return True if at least one non-paused pending job is waiting on network recovery and due for a probe."""
        now = utc_now()
        with self.engine.begin() as conn:
            rows = conn.execute(
                select(execution_jobs.c.metrics_json)
                .join(projects, projects.c.id == execution_jobs.c.project_id)
                .where(execution_jobs.c.status == "pending", projects.c.paused.is_(False))
                .limit(50)
            ).mappings().all()
            for r in rows:
                wait_until = self._parse_iso_utc((r["metrics_json"] or {}).get("network_wait_until"))
                if wait_until is not None and wait_until <= now:
                    return True
            return False

    def postpone_due_network_wait_jobs(
        self,
        *,
        delay_seconds: int = 60,
        max_wait_seconds: int = 7200,
    ) -> dict[str, int]:
        """Push due network-paused jobs forward when outbound connectivity is still down (fail only if > max_wait_seconds)."""
        now = utc_now()
        postponed = 0
        expired = 0
        with self.engine.begin() as conn:
            rows = conn.execute(
                select(execution_jobs)
                .join(projects, projects.c.id == execution_jobs.c.project_id)
                .where(execution_jobs.c.status == "pending", projects.c.paused.is_(False))
                .limit(50)
            ).mappings().all()
            for row in rows:
                metrics = dict(row["metrics_json"] or {})
                wait_until = self._parse_iso_utc(metrics.get("network_wait_until"))
                if wait_until is None or wait_until > now:
                    continue
                started = self._parse_iso_utc(metrics.get("network_wait_started_at")) or now
                elapsed = (now - started).total_seconds()
                if elapsed >= max_wait_seconds:
                    metrics.pop("network_wait_until", None)
                    conn.execute(
                        update(execution_jobs)
                        .where(execution_jobs.c.id == row["id"], execution_jobs.c.status == "pending")
                        .values(
                            status="failed",
                            metrics_json=metrics,
                            last_error=f"Mất kết nối mạng kéo dài quá {int(max_wait_seconds // 60)} phút — đã giữ Git checkpoint, bấm Thử lại khi có mạng.",
                            finished_at=now,
                        )
                    )
                    self._append_event(
                        conn,
                        row["project_id"],
                        row["role"],
                        "job.failed",
                        f"Ticket {row['task_id']} dừng sau {int(elapsed // 60)} phút mất mạng (đã bảo toàn Git checkpoint).",
                        {"job_id": row["id"], "task_id": row["task_id"], "network_outage_s": round(elapsed, 1)},
                    )
                    expired += 1
                else:
                    retries = int(metrics.get("network_retries") or 1) + 1
                    metrics["network_retries"] = retries
                    metrics["network_wait_until"] = (now + timedelta(seconds=delay_seconds)).isoformat()
                    conn.execute(
                        update(execution_jobs)
                        .where(execution_jobs.c.id == row["id"], execution_jobs.c.status == "pending")
                        .values(metrics_json=metrics)
                    )
                    if retries % 5 == 0:
                        self._append_event(
                            conn,
                            row["project_id"],
                            row["role"],
                            "job.network_wait",
                            f"Vẫn mất mạng ({int(elapsed // 60)} phút) — tiếp tục giữ ticket {row['task_id']} (không trừ lượt, thử dò lại sau {delay_seconds}s).",
                            {"job_id": row["id"], "task_id": row["task_id"], "network_retries": retries, "elapsed_s": round(elapsed, 1)},
                        )
                    postponed += 1
        return {"postponed": postponed, "expired": expired}

    def defer_job_for_network(
        self,
        job_id: str,
        *,
        error: str,
        delay_seconds: int = 15,
        max_wait_seconds: int = 7200,
        lease_token: str | None = None,
        worker_name: str = "",
    ) -> dict[str, Any] | None:
        """Return a job to `pending` with a future `network_wait_until` WITHOUT consuming a retry attempt."""
        now = utc_now()
        with self.engine.begin() as conn:
            row = conn.execute(select(execution_jobs).where(execution_jobs.c.id == job_id)).mappings().first()
            if not row:
                return None
            metrics = dict(row["metrics_json"] or {})
            started = self._parse_iso_utc(metrics.get("network_wait_started_at")) or now
            elapsed = (now - started).total_seconds()
            if elapsed >= max_wait_seconds:
                return None
            retries = int(metrics.get("network_retries") or 0) + 1
            metrics["network_wait_started_at"] = started.isoformat()
            metrics["network_wait_until"] = (now + timedelta(seconds=delay_seconds)).isoformat()
            metrics["network_retries"] = retries
            metrics["network_last_error"] = (error or "")[:800]
            conds = [execution_jobs.c.id == job_id]
            if lease_token:
                conds.extend([execution_jobs.c.status == "running", execution_jobs.c.lease_token == lease_token])
            res = conn.execute(
                update(execution_jobs)
                .where(*conds)
                .values(
                    status="pending",
                    attempt=max(0, int(row["attempt"] or 1) - 1),
                    worker_name=worker_name or row["worker_name"],
                    metrics_json=metrics,
                    last_error=f"[Chờ mạng hồi · lần {retries}] {error[:1800]}",
                    lease_token=None,
                    lease_expires_at=None,
                    finished_at=None,
                )
            )
            if res.rowcount != 1:
                return None
            if retries == 1 or retries % 5 == 0:
                self._append_event(
                    conn,
                    row["project_id"],
                    row["role"],
                    "job.network_wait",
                    f"Mất kết nối mạng ở {row['task_id']} — giữ nguyên checkpoint & không trừ lượt retry, tự chạy tiếp sau {delay_seconds}s khi có mạng.",
                    {
                        "job_id": job_id,
                        "task_id": row["task_id"],
                        "network_retries": retries,
                        "delay_seconds": delay_seconds,
                        "error": error[:600],
                    },
                )
            updated = conn.execute(select(execution_jobs).where(execution_jobs.c.id == job_id)).mappings().first()
            return self._ser_row(updated)

    def verify_job_lease(self, job_id: str, lease_token: str | None) -> bool:
        """Fencing check: confirm this worker still owns `job_id` in `running` state before Git merge or DB publish."""
        if not lease_token:
            return True
        with self.engine.begin() as conn:
            row = conn.execute(
                select(execution_jobs.c.status, execution_jobs.c.lease_token).where(execution_jobs.c.id == job_id)
            ).mappings().first()
            return bool(row and row["status"] == "running" and row["lease_token"] == lease_token)

    def list_running_jobs(self) -> list[dict[str, Any]]:
        with self.engine.begin() as conn:
            rows = conn.execute(select(execution_jobs).where(execution_jobs.c.status == "running")).mappings().all()
            return [self._ser_row(r) for r in rows]

    def set_job_runtime_info(self, job_id: str, *, worker_name: str = "", model_used: str = "") -> None:
        """Record live executing worker/model right after claim so Live Flight Tracker never shows blank worker."""
        patch: dict[str, Any] = {}
        if worker_name:
            patch["worker_name"] = worker_name[:200]
        if model_used:
            patch["model_used"] = model_used[:200]
        if not patch:
            return
        with self.engine.begin() as conn:
            conn.execute(update(execution_jobs).where(execution_jobs.c.id == job_id).values(**patch))

    def complete_job(
        self,
        job_id: str,
        *,
        worker_name: str,
        model_used: str,
        result: dict[str, Any],
        metrics: dict[str, Any] | None = None,
        lease_token: str | None = None,
    ) -> dict[str, Any] | None:
        now = utc_now()
        clean_metrics = dict(metrics or {})
        if "duration_s" not in clean_metrics and isinstance(result, dict) and "duration_s" in result:
            clean_metrics["duration_s"] = result["duration_s"]
        with self.engine.begin() as conn:
            row = conn.execute(select(execution_jobs).where(execution_jobs.c.id == job_id)).mappings().first()
            if not row:
                return None
            # Prefer true wall-clock duration (includes challenger/PR review rounds) while keeping llm_duration_s
            started_dt = row.get("started_at")
            if started_dt is not None:
                if getattr(started_dt, "tzinfo", None) is None:
                    started_dt = started_dt.replace(tzinfo=timezone.utc)
                wall_s = round(max(0.0, (now - started_dt).total_seconds()), 1)
                reported_s = float(clean_metrics.get("duration_s") or 0.0)
                if wall_s > reported_s + 1.0:
                    if reported_s > 0:
                        clean_metrics.setdefault("llm_duration_s", reported_s)
                    clean_metrics["duration_s"] = wall_s
            conds = [execution_jobs.c.id == job_id]
            if lease_token:
                conds.extend([execution_jobs.c.status == "running", execution_jobs.c.lease_token == lease_token])
            res = conn.execute(
                update(execution_jobs)
                .where(*conds)
                .values(
                    status="completed",
                    worker_name=worker_name,
                    model_used=model_used,
                    result_json=result,
                    metrics_json=clean_metrics,
                    lease_token=None,
                    lease_expires_at=None,
                    finished_at=now,
                    last_error="",
                )
            )
            if res.rowcount != 1:
                return None
            self._append_event(
                conn,
                row["project_id"],
                row["role"],
                "job.completed",
                f"Hoàn tất {row['task_id']} ({worker_name or row['role']})",
                {
                    "job_id": job_id,
                    "task_id": row["task_id"],
                    "worker": worker_name,
                    "model": model_used,
                    "metrics": clean_metrics,
                },
            )
            updated = conn.execute(select(execution_jobs).where(execution_jobs.c.id == job_id)).mappings().first()
            return self._ser_row(updated)

    def get_project_telemetry(self, project_id: str) -> dict[str, Any]:
        """Aggregate token, latency, and first-pass metrics overall and per role."""
        roles_order = ("PM", "BA", "Architect", "Coding", "QA", "Deploy")
        by_role: dict[str, dict[str, Any]] = {
            r: {
                "role": r,
                "jobs": 0,
                "completed": 0,
                "failed": 0,
                "first_pass": 0,
                "autofix_jobs": 0,
                "autofix_rounds": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "thinking_tokens": 0,
                "total_tokens": 0,
                "duration_s": 0.0,
            }
            for r in roles_order
        }
        totals = {
            "jobs": 0,
            "completed": 0,
            "failed": 0,
            "first_pass": 0,
            "autofix_jobs": 0,
            "autofix_rounds": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "thinking_tokens": 0,
            "total_tokens": 0,
            "wasted_tokens": 0,
            "duration_s": 0.0,
        }
        with self.engine.begin() as conn:
            rows = conn.execute(
                select(execution_jobs).where(execution_jobs.c.project_id == project_id)
            ).mappings().all()
        for r in rows:
            role = r["role"] if r["role"] in by_role else "PM"
            bucket = by_role[role]
            m = r["metrics_json"] or {}
            res = r["result_json"] or {}
            b_usage = ((m.get("budget") or {}).get("lifetime_usage") or {}) if isinstance(m.get("budget"), dict) else {}
            dur = float(m.get("duration_s") or res.get("duration_s") or b_usage.get("wall_seconds") or 0.0)
            in_tok = int(m.get("input_tokens") or b_usage.get("input_tokens") or 0)
            out_tok = int(m.get("output_tokens") or b_usage.get("output_tokens") or 0)
            think_tok = int(m.get("thinking_tokens") or b_usage.get("thinking_tokens") or 0)
            tot_tok = int(m.get("total_tokens") or b_usage.get("total_tokens") or (in_tok + out_tok))
            autofix_r = int(m.get("autofix_rounds") or 0)

            for target in (bucket, totals):
                target["jobs"] += 1
                if r["status"] == "completed":
                    target["completed"] += 1
                    if int(r["attempt"] or 1) == 1 and autofix_r == 0:
                        target["first_pass"] += 1
                    if autofix_r > 0:
                        target["autofix_jobs"] += 1
                        target["autofix_rounds"] += autofix_r
                elif r["status"] in ("failed", "blocked"):
                    target["failed"] += 1
                    target["wasted_tokens"] = target.get("wasted_tokens", 0) + tot_tok
                target["input_tokens"] += in_tok
                target["output_tokens"] += out_tok
                target["thinking_tokens"] += think_tok
                target["total_tokens"] += tot_tok
                target["duration_s"] = round(target["duration_s"] + dur, 1)

        role_rows = []
        for r in roles_order:
            b = by_role[r]
            b["avg_duration_s"] = round(b["duration_s"] / b["completed"], 1) if b["completed"] else 0.0
            b["first_pass_rate"] = round(100.0 * b["first_pass"] / b["completed"], 1) if b["completed"] else 0.0
            role_rows.append(b)
        totals["avg_duration_s"] = round(totals["duration_s"] / totals["completed"], 1) if totals["completed"] else 0.0
        totals["first_pass_rate"] = round(100.0 * totals["first_pass"] / totals["completed"], 1) if totals["completed"] else 0.0
        return {"totals": totals, "by_role": role_rows}

    def update_job_metrics(self, job_id: str, patch: dict[str, Any]) -> None:
        """Persist incremental telemetry/budget state on a running or failed job (never drops lifetime_usage)."""
        if not patch:
            return
        with self.engine.begin() as conn:
            row = conn.execute(select(execution_jobs.c.metrics_json).where(execution_jobs.c.id == job_id)).mappings().first()
            if not row:
                return
            merged = dict(row["metrics_json"] or {})
            merged.update(patch)
            conn.execute(update(execution_jobs).where(execution_jobs.c.id == job_id).values(metrics_json=merged))

    def fail_job(
        self,
        job_id: str,
        *,
        error: str,
        worker_name: str = "",
        block: bool = False,
        lease_token: str | None = None,
        metrics: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        now = utc_now()
        with self.engine.begin() as conn:
            row = conn.execute(select(execution_jobs).where(execution_jobs.c.id == job_id)).mappings().first()
            if not row:
                return None
            if block:
                next_status = "blocked"
            elif row["attempt"] < row["max_attempts"]:
                next_status = "pending"
            else:
                next_status = "failed"
            conds = [execution_jobs.c.id == job_id]
            if lease_token:
                conds.extend([execution_jobs.c.status == "running", execution_jobs.c.lease_token == lease_token])
            merged_metrics = dict(row["metrics_json"] or {})
            if metrics:
                merged_metrics.update(metrics)
            res = conn.execute(
                update(execution_jobs)
                .where(*conds)
                .values(
                    status=next_status,
                    worker_name=worker_name or row["worker_name"],
                    metrics_json=merged_metrics,
                    last_error=error[:2000],
                    lease_token=None,
                    lease_expires_at=None,
                    finished_at=now if next_status in ("failed", "blocked") else None,
                )
            )
            if res.rowcount != 1:
                return None
            self._append_event(
                conn,
                row["project_id"],
                row["role"],
                f"job.{next_status}",
                f"Ticket {row['task_id']} {next_status}: {error[:160]}",
                {
                    "job_id": job_id,
                    "task_id": row["task_id"],
                    "execution_id": row.get("execution_id") or "",
                    "error": error[:1000],
                    "attempt": row["attempt"],
                },
            )
            updated = conn.execute(select(execution_jobs).where(execution_jobs.c.id == job_id)).mappings().first()
            return self._ser_row(updated)

    def supersede_failed_jobs_for_task(self, project_id: str, task_id: str, *, new_job_id: str = "") -> int:
        """Mark stale failed/blocked jobs for the same `task_id` as superseded once a newer job exists."""
        now = utc_now()
        with self.engine.begin() as conn:
            conds = [
                execution_jobs.c.project_id == project_id,
                execution_jobs.c.task_id == task_id,
                execution_jobs.c.status.in_(("blocked", "failed")),
            ]
            if new_job_id:
                conds.append(execution_jobs.c.id != new_job_id)
            res = conn.execute(
                update(execution_jobs)
                .where(*conds)
                .values(status="superseded", finished_at=now, lease_token=None, lease_expires_at=None)
            )
            return int(res.rowcount or 0)

    def retry_job(
        self,
        project_id: str,
        job_id: str,
        *,
        idempotency_key: str = "",
        topup_calls: int = 3,
        topup_tokens: int = 500_000,
        topup_wall_seconds: float = 600.0,
        reason: str = "Manual user retry",
    ) -> dict[str, Any] | None:
        from .budget_escalation import TaskBudgetTracker

        with self.engine.begin() as conn:
            row = conn.execute(
                select(execution_jobs).where(execution_jobs.c.id == job_id, execution_jobs.c.project_id == project_id)
            ).mappings().first()
            if not row or row["status"] not in ("failed", "blocked"):
                return None
            dup = conn.execute(
                select(execution_jobs.c.id)
                .where(
                    execution_jobs.c.project_id == project_id,
                    execution_jobs.c.task_id == row["task_id"],
                    execution_jobs.c.id != job_id,
                    execution_jobs.c.status.in_(("pending", "running", "completed")),
                )
                .limit(1)
            ).first()
            if dup:
                return None
            proj_row = conn.execute(select(projects.c.policy_json).where(projects.c.id == project_id)).mappings().first()
            proj_policy = normalize_policy((proj_row or {}).get("policy_json"))
            cur_metrics = dict(row["metrics_json"] or {})
            budget = TaskBudgetTracker.from_dict(cur_metrics.get("budget"), policy=proj_policy)
            idem = (idempotency_key or "").strip() or f"retry:{job_id}:{len(budget.grants) + 1}"
            topup = budget.apply_manual_topup(
                idempotency_key=idem,
                added_calls=topup_calls,
                added_tokens=topup_tokens,
                added_wall_seconds=topup_wall_seconds,
                reason=reason,
            )
            cur_metrics["budget"] = budget.to_dict()
            conn.execute(
                update(execution_jobs)
                .where(execution_jobs.c.id == job_id)
                .values(
                    status="pending",
                    attempt=0,
                    last_error="",
                    finished_at=None,
                    lease_token=None,
                    lease_expires_at=None,
                    metrics_json=cur_metrics,
                )
            )
            if topup["applied"]:
                self._append_event(
                    conn,
                    project_id,
                    "User",
                    "budget.manual_topup",
                    f"Cấp thêm ngân sách cho {row['task_id']} (+{topup['grant']['added_calls']} lượt, +{topup['grant']['added_tokens']} tokens)",
                    {"job_id": job_id, "task_id": row["task_id"], "grant": topup["grant"]},
                )
            self._append_event(
                conn,
                project_id,
                "User",
                "job.retried",
                f"Người dùng cho chạy lại ticket {row['task_id']}",
                {"job_id": job_id, "task_id": row["task_id"], "idempotency_key": idem},
            )
            updated = conn.execute(select(execution_jobs).where(execution_jobs.c.id == job_id)).mappings().first()
            return self._ser_row(updated)

    # ---------- Domain Events ----------
    def add_event(self, project_id: str, role: str, event_type: str, summary: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        with self.engine.begin() as conn:
            seq = self._append_event(conn, project_id, role, event_type, summary, payload or {})
            row = conn.execute(select(domain_events).where(domain_events.c.seq == seq)).mappings().first()
            return self._ser_row(row)

    def list_events(self, project_id: str, *, after_seq: int = 0, limit: int = 200) -> list[dict[str, Any]]:
        with self.engine.begin() as conn:
            stmt = select(domain_events).where(domain_events.c.project_id == project_id)
            if after_seq > 0:
                stmt = stmt.where(domain_events.c.seq > after_seq).order_by(domain_events.c.seq).limit(limit)
            else:
                stmt = stmt.order_by(desc(domain_events.c.seq)).limit(limit)
            rows = conn.execute(stmt).mappings().all()
            return [self._ser_row(r) for r in rows]

    def _append_event(
        self,
        conn: Any,
        project_id: str,
        role: str,
        event_type: str,
        summary: str,
        payload: dict[str, Any],
    ) -> int:
        res = conn.execute(
            insert(domain_events).values(
                id=new_id(),
                project_id=project_id,
                role=(role or "System")[:64],
                event_type=event_type[:80],
                summary=summary,
                payload_json=payload,
                created_at=utc_now(),
            )
        )
        return int(res.inserted_primary_key[0])

    # ---------- Company Memory (Organizational Lessons Learned) ----------
    def seed_default_company_lessons(self) -> int:
        from .company_memory import DEFAULT_SEED_LESSONS
        with self.engine.begin() as conn:
            existing_titles = {
                str(r[0]).strip()
                for r in conn.execute(select(company_lessons.c.title)).all()
                if r and r[0]
            }
            now = utc_now()
            count = 0
            for item in DEFAULT_SEED_LESSONS:
                title = str(item["title"])[:240].strip()
                if title in existing_titles:
                    continue
                conn.execute(
                    insert(company_lessons).values(
                        id=new_id(),
                        title=title,
                        stack=str(item.get("stack") or "general")[:64],
                        category=str(item.get("category") or "general")[:48],
                        severity=str(item.get("severity") or "high")[:20],
                        symptom=str(item.get("symptom") or ""),
                        root_cause=str(item.get("root_cause") or ""),
                        rule=str(item["rule"]),
                        source_project_id="seed",
                        source_job_id="seed",
                        times_applied=0,
                        active=True,
                        created_at=now,
                        updated_at=now,
                    )
                )
                existing_titles.add(title)
                count += 1
            return count

    def list_company_lessons(
        self,
        *,
        stack: str | None = None,
        active_only: bool = False,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        with self.engine.begin() as conn:
            stmt = select(company_lessons)
            if active_only:
                stmt = stmt.where(company_lessons.c.active.is_(True))
            if stack and stack.strip().lower() not in ("", "all"):
                st = stack.strip().lower()
                stmt = stmt.where(company_lessons.c.stack.in_([st, "general"]))
            stmt = stmt.order_by(desc(company_lessons.c.updated_at)).limit(limit)
            rows = conn.execute(stmt).mappings().all()
            return [self._ser_row(r) for r in rows]

    def add_company_lesson(
        self,
        *,
        title: str,
        rule: str,
        stack: str = "general",
        category: str = "general",
        severity: str = "high",
        symptom: str = "",
        root_cause: str = "",
        source_project_id: str = "",
        source_job_id: str = "",
        active: bool = True,
    ) -> dict[str, Any]:
        clean_title = (title or "").strip()[:240]
        clean_rule = (rule or "").strip()
        if not clean_title or not clean_rule:
            raise ValueError("Bài học cần có đầy đủ tiêu đề và quy tắc áp dụng")
        norm_key = clean_title.lower()
        now = utc_now()
        with self.engine.begin() as conn:
            existing_rows = conn.execute(select(company_lessons)).mappings().all()
            for ex in existing_rows:
                if str(ex["title"] or "").strip().lower() == norm_key:
                    conn.execute(
                        update(company_lessons)
                        .where(company_lessons.c.id == ex["id"])
                        .values(
                            rule=clean_rule,
                            symptom=symptom or ex["symptom"],
                            root_cause=root_cause or ex["root_cause"],
                            active=True,
                            updated_at=now,
                        )
                    )
                    row = conn.execute(select(company_lessons).where(company_lessons.c.id == ex["id"])).mappings().first()
                    return self._ser_row(row)
            lid = new_id()
            conn.execute(
                insert(company_lessons).values(
                    id=lid,
                    title=clean_title,
                    stack=(stack or "general").strip().lower()[:64] or "general",
                    category=(category or "general").strip().lower()[:48] or "general",
                    severity=(severity or "high").strip().lower()[:20] or "high",
                    symptom=(symptom or "").strip(),
                    root_cause=(root_cause or "").strip(),
                    rule=clean_rule,
                    source_project_id=(source_project_id or "")[:32],
                    source_job_id=(source_job_id or "")[:64],
                    times_applied=0,
                    active=bool(active),
                    created_at=now,
                    updated_at=now,
                )
            )
            row = conn.execute(select(company_lessons).where(company_lessons.c.id == lid)).mappings().first()
            return self._ser_row(row)

    def update_company_lesson(self, lesson_id: str, **fields: Any) -> dict[str, Any] | None:
        allowed = {"title", "stack", "category", "severity", "symptom", "root_cause", "rule", "active"}
        patch = {k: v for k, v in fields.items() if k in allowed and v is not None}
        if not patch:
            with self.engine.begin() as conn:
                row = conn.execute(select(company_lessons).where(company_lessons.c.id == lesson_id)).mappings().first()
                return self._ser_row(row) if row else None
        patch["updated_at"] = utc_now()
        with self.engine.begin() as conn:
            conn.execute(update(company_lessons).where(company_lessons.c.id == lesson_id).values(**patch))
            row = conn.execute(select(company_lessons).where(company_lessons.c.id == lesson_id)).mappings().first()
            return self._ser_row(row) if row else None

    def delete_company_lesson(self, lesson_id: str) -> bool:
        with self.engine.begin() as conn:
            res = conn.execute(delete(company_lessons).where(company_lessons.c.id == lesson_id))
            return bool(res.rowcount)

    def record_lesson_applications(self, lesson_ids: list[str]) -> None:
        ids = [str(x).strip() for x in (lesson_ids or []) if str(x).strip()]
        if not ids:
            return
        with self.engine.begin() as conn:
            conn.execute(
                update(company_lessons)
                .where(company_lessons.c.id.in_(ids))
                .values(times_applied=company_lessons.c.times_applied + 1)
            )

    @staticmethod
    def _ser_project(row: Any) -> dict[str, Any]:
        out = CoreStore._ser_row(row)
        out["oversight_mode"] = normalize_oversight_mode(out.get("oversight_mode"))
        out["policy_json"] = normalize_policy(out.get("policy_json"))
        return out

    @staticmethod
    def _ser_row(row: Any) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k, v in dict(row).items():
            out[k] = iso(v) if isinstance(v, datetime) else v
        return out
