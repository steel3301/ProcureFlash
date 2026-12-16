"""SQLAlchemy models for persistent memory and checkpoints."""
from __future__ import annotations

import json
from datetime import datetime
from enum import Enum as PyEnum
from typing import Any, Optional

from sqlalchemy import (
    JSON,
    BigInteger,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
    select,
)
from sqlalchemy.dialects.sqlite import JSON as SQLiteJSON
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    mapped_column,
    relationship,
    Session,
)

from procureflash.config import get_settings


class Base(DeclarativeBase):
    """Base class for all models."""
    pass


class NegotiationStatus(PyEnum):
    """Status of a negotiation session."""
    ACTIVE = "active"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    ARCHIVED = "archived"


class ActionType(PyEnum):
    """Types of actions in the action log."""
    EXTRACTION = "extraction"
    RETRIEVAL = "retrieval"
    VERDICT = "verdict"
    EMAIL_SEND = "email_send"
    SLACK_POST = "slack_post"
    BROWSER_ACTION = "browser_action"
    CHECKPOINT = "checkpoint"
    ESCALATION = "escalation"
    APPROVAL = "approval"
    COUNTER_OFFER = "counter_offer"
    PO_SUBMIT = "po_submit"
    AUDIT_EXPORT = "audit_export"


class VerdictStatus(PyEnum):
    """Compliance verdict status."""
    COMPLIANT = "compliant"
    VIOLATION = "violation"
    NEEDS_REVIEW = "needs_review"


class VerdictSeverity(PyEnum):
    """Severity of violation."""
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class NegotiationSession(Base):
    """A multi-day negotiation session with a vendor."""
    __tablename__ = "negotiation_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    vendor_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    vendor_name: Mapped[str] = mapped_column(String(256), nullable=False)
    status: Mapped[NegotiationStatus] = mapped_column(
        Enum(NegotiationStatus), default=NegotiationStatus.ACTIVE, nullable=False
    )
    current_round: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    metadata_: Mapped[dict[str, Any]] = mapped_column("metadata", SQLiteJSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now(), nullable=False
    )
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)

    # Relationships
    rounds: Mapped[list[NegotiationRound]] = relationship(
        back_populates="session", cascade="all, delete-orphan", lazy="selectin"
    )
    actions: Mapped[list[ActionLog]] = relationship(
        back_populates="session", cascade="all, delete-orphan", lazy="selectin"
    )
    checkpoints: Mapped[list[Checkpoint]] = relationship(
        back_populates="session", cascade="all, delete-orphan", lazy="selectin"
    )

    __table_args__ = (
        Index("ix_sessions_vendor_status", "vendor_id", "status"),
        Index("ix_sessions_created", "created_at"),
    )


class NegotiationRound(Base):
    """One exchange round in a negotiation (our action -> vendor response)."""
    __tablename__ = "negotiation_rounds"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("negotiation_sessions.id"), nullable=False, index=True)
    round_num: Mapped[int] = mapped_column(Integer, nullable=False)

    # Our action in this round
    our_action_id: Mapped[Optional[int]] = mapped_column(ForeignKey("action_log.id"), nullable=True)
    # Vendor's response
    vendor_response_id: Mapped[Optional[int]] = mapped_column(ForeignKey("action_log.id"), nullable=True)

    # Full state snapshot at end of round (JSON)
    state_snapshot: Mapped[dict[str, Any]] = mapped_column(SQLiteJSON, default=dict)

    # Latency metrics for this round
    total_latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    extraction_latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    retrieval_latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    verdict_latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    action_latency_ms: Mapped[int] = mapped_column(Integer, default=0)

    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)

    # Relationships
    session: Mapped[NegotiationSession] = relationship(back_populates="rounds")
    our_action: Mapped[Optional[ActionLog]] = relationship(
        foreign_keys=[our_action_id], back_populates="round_as_our_action"
    )
    vendor_response: Mapped[Optional[ActionLog]] = relationship(
        foreign_keys=[vendor_response_id], back_populates="round_as_vendor_response"
    )

    __table_args__ = (
        Index("ix_rounds_session_num", "session_id", "round_num", unique=True),
    )


class ActionLog(Base):
    """Immutable log of all actions taken."""
    __tablename__ = "action_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("negotiation_sessions.id"), nullable=False, index=True)
    round_num: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    action_type: Mapped[ActionType] = mapped_column(Enum(ActionType), nullable=False)

    # Request/response payloads
    payload: Mapped[dict[str, Any]] = mapped_column(SQLiteJSON, default=dict)
    result: Mapped[dict[str, Any]] = mapped_column(SQLiteJSON, default=dict)

    # Metrics
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    success: Mapped[bool] = mapped_column(default=True, nullable=False)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # Retry info
    attempt: Mapped[int] = mapped_column(Integer, default=1)
    parent_action_id: Mapped[Optional[int]] = mapped_column(ForeignKey("action_log.id"), nullable=True)

    timestamp: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)

    # Relationships
    session: Mapped[NegotiationSession] = relationship(back_populates="actions")
    round_as_our_action: Mapped[Optional[NegotiationRound]] = relationship(
        foreign_keys=[NegotiationRound.our_action_id], back_populates="our_action"
    )
    round_as_vendor_response: Mapped[Optional[NegotiationRound]] = relationship(
        foreign_keys=[NegotiationRound.vendor_response_id], back_populates="vendor_response"
    )
    parent_action: Mapped[Optional[ActionLog]] = relationship(
        remote_side=[id], back_populates="retries"
    )
    retries: Mapped[list[ActionLog]] = relationship(back_populates="parent_action")

    __table_args__ = (
        Index("ix_actions_session_round", "session_id", "round_num"),
        Index("ix_actions_type_time", "action_type", "timestamp"),
    )


class ClauseMemory(Base):
    """Cross-session memory for clause patterns per vendor."""
    __tablename__ = "clause_memory"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    clause_hash: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    vendor_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)

    # Policy reference
    policy_id: Mapped[Optional[str]] = mapped_column(String(128), index=True, nullable=True)

    # Historical verdicts for this clause pattern
    historical_verdicts: Mapped[list[dict[str, Any]]] = mapped_column(SQLiteJSON, default=list)

    # Concession history (what we've given/accepted before)
    concession_history: Mapped[list[dict[str, Any]]] = mapped_column(SQLiteJSON, default=list)

    # Metadata
    first_seen: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)
    last_seen: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now(), nullable=False
    )
    occurrence_count: Mapped[int] = mapped_column(Integer, default=1)

    __table_args__ = (
        Index("ix_clause_memory_vendor_hash", "vendor_id", "clause_hash"),
        Index("ix_clause_memory_policy", "policy_id"),
    )


class Checkpoint(Base):
    """Crash recovery checkpoints."""
    __tablename__ = "checkpoints"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("negotiation_sessions.id"), nullable=False, index=True)
    round_num: Mapped[int] = mapped_column(Integer, nullable=False)

    # Full session state for recovery
    full_state: Mapped[dict[str, Any]] = mapped_column(SQLiteJSON, default=dict)

    # Compressed summary for quick loading
    summary: Mapped[str] = mapped_column(Text, default="")

    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)

    # Relationships
    session: Mapped[NegotiationSession] = relationship(back_populates="checkpoints")

    __table_args__ = (
        Index("ix_checkpoints_session_round", "session_id", "round_num", unique=True),
    )


class AuditExport(Base):
    """Record of audit trail exports."""
    __tablename__ = "audit_exports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("negotiation_sessions.id"), nullable=False, index=True)
    export_format: Mapped[str] = mapped_column(String(32), nullable=False)  # jsonl, pdf, both
    file_path: Mapped[str] = mapped_column(String(512), nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(BigInteger, default=0)
    rounds_included: Mapped[int] = mapped_column(Integer, default=0)
    generated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)


# ===========================================
# Repository / Data Access Layer
# ===========================================

class SessionRepository:
    """Data access for negotiation sessions."""

    def __init__(self, session: Session):
        self.session = session

    async def create(
        self,
        vendor_id: str,
        vendor_name: str,
        metadata: dict[str, Any] | None = None,
    ) -> NegotiationSession:
        """Create new negotiation session."""
        sess = NegotiationSession(
            vendor_id=vendor_id,
            vendor_name=vendor_name,
            metadata=metadata or {},
        )
        self.session.add(sess)
        await self.session.flush()
        return sess

    def get(self, session_id: int) -> Optional[NegotiationSession]:
        """Get session by ID."""
        return self.session.get(NegotiationSession, session_id)

    def get_active_by_vendor(self, vendor_id: str) -> Optional[NegotiationSession]:
        """Get active session for vendor."""
        stmt = select(NegotiationSession).where(
            NegotiationSession.vendor_id == vendor_id,
            NegotiationSession.status == NegotiationStatus.ACTIVE,
        )
        return self.session.execute(stmt).scalar_one_or_none()

    def update_status(self, session_id: int, status: NegotiationStatus) -> bool:
        """Update session status."""
        sess = self.get(session_id)
        if sess:
            sess.status = status
            if status in (NegotiationStatus.COMPLETED, NegotiationStatus.FAILED):
                sess.completed_at = datetime.utcnow()
            return True
        return False

    def increment_round(self, session_id: int) -> int:
        """Increment and return new round number."""
        sess = self.get(session_id)
        if sess:
            sess.current_round += 1
            return sess.current_round
        return 0


class RoundRepository:
    """Data access for negotiation rounds."""

    def __init__(self, session: Session):
        self.session = session

    async def create(
        self,
        session_id: int,
        round_num: int,
        state_snapshot: dict[str, Any],
    ) -> NegotiationRound:
        """Create new round."""
        rnd = NegotiationRound(
            session_id=session_id,
            round_num=round_num,
            state_snapshot=state_snapshot,
        )
        self.session.add(rnd)
        await self.session.flush()
        return rnd

    def get(self, session_id: int, round_num: int) -> Optional[NegotiationRound]:
        """Get specific round."""
        stmt = select(NegotiationRound).where(
            NegotiationRound.session_id == session_id,
            NegotiationRound.round_num == round_num,
        )
        return self.session.execute(stmt).scalar_one_or_none()

    def get_latest(self, session_id: int) -> Optional[NegotiationRound]:
        """Get latest round for session."""
        stmt = (
            select(NegotiationRound)
            .where(NegotiationRound.session_id == session_id)
            .order_by(NegotiationRound.round_num.desc())
            .limit(1)
        )
        return self.session.execute(stmt).scalar_one_or_none()

    def update_action_refs(
        self,
        session_id: int,
        round_num: int,
        our_action_id: int | None = None,
        vendor_response_id: int | None = None,
    ) -> bool:
        """Update action references for round."""
        rnd = self.get(session_id, round_num)
        if rnd:
            if our_action_id:
                rnd.our_action_id = our_action_id
            if vendor_response_id:
                rnd.vendor_response_id = vendor_response_id
            return True
        return False

    def update_latencies(
        self,
        session_id: int,
        round_num: int,
        total: int = 0,
        extraction: int = 0,
        retrieval: int = 0,
        verdict: int = 0,
        action: int = 0,
    ) -> bool:
        """Update latency metrics for round."""
        rnd = self.get(session_id, round_num)
        if rnd:
            rnd.total_latency_ms = total
            rnd.extraction_latency_ms = extraction
            rnd.retrieval_latency_ms = retrieval
            rnd.verdict_latency_ms = verdict
            rnd.action_latency_ms = action
            return True
        return False


class ActionRepository:
    """Data access for action log."""

    def __init__(self, session: Session):
        self.session = session

    async def log(
        self,
        session_id: int,
        round_num: int,
        action_type: ActionType,
        payload: dict[str, Any],
        result: dict[str, Any] | None = None,
        latency_ms: int = 0,
        success: bool = True,
        error: str | None = None,
        attempt: int = 1,
        parent_action_id: int | None = None,
    ) -> ActionLog:
        """Log an action."""
        action = ActionLog(
            session_id=session_id,
            round_num=round_num,
            action_type=action_type,
            payload=payload,
            result=result or {},
            latency_ms=latency_ms,
            success=success,
            error=error,
            attempt=attempt,
            parent_action_id=parent_action_id,
        )
        self.session.add(action)
        await self.session.flush()
        return action

    def get_by_session(self, session_id: int) -> list[ActionLog]:
        """Get all actions for session."""
        stmt = (
            select(ActionLog)
            .where(ActionLog.session_id == session_id)
            .order_by(ActionLog.timestamp)
        )
        return list(self.session.execute(stmt).scalars().all())

    def get_by_round(self, session_id: int, round_num: int) -> list[ActionLog]:
        """Get actions for specific round."""
        stmt = (
            select(ActionLog)
            .where(
                ActionLog.session_id == session_id,
                ActionLog.round_num == round_num,
            )
            .order_by(ActionLog.timestamp)
        )
        return list(self.session.execute(stmt).scalars().all())


class ClauseMemoryRepository:
    """Data access for cross-session clause memory."""

    def __init__(self, session: Session):
        self.session = session

    async def get_or_create(
        self,
        clause_hash: str,
        vendor_id: str,
        policy_id: str | None = None,
    ) -> ClauseMemory:
        """Get existing or create new clause memory entry."""
        stmt = select(ClauseMemory).where(
            ClauseMemory.clause_hash == clause_hash,
            ClauseMemory.vendor_id == vendor_id,
        )
        mem = self.session.execute(stmt).scalar_one_or_none()

        if mem is None:
            mem = ClauseMemory(
                clause_hash=clause_hash,
                vendor_id=vendor_id,
                policy_id=policy_id,
            )
            self.session.add(mem)
            await self.session.flush()
        else:
            mem.occurrence_count += 1
            mem.last_seen = datetime.utcnow()
            if policy_id and not mem.policy_id:
                mem.policy_id = policy_id

        return mem

    async def add_verdict(
        self,
        clause_hash: str,
        vendor_id: str,
        verdict: dict[str, Any],
        policy_id: str | None = None,
    ) -> ClauseMemory:
        """Add a verdict to clause memory."""
        mem = await self.get_or_create(clause_hash, vendor_id, policy_id)
        mem.historical_verdicts.append({
            "verdict": verdict,
            "timestamp": datetime.utcnow().isoformat(),
        })
        # Keep last 50 verdicts
        if len(mem.historical_verdicts) > 50:
            mem.historical_verdicts = mem.historical_verdicts[-50:]
        await self.session.flush()
        return mem

    async def add_concession(
        self,
        clause_hash: str,
        vendor_id: str,
        concession: dict[str, Any],
    ) -> ClauseMemory:
        """Add a concession to clause memory."""
        mem = await self.get_or_create(clause_hash, vendor_id)
        mem.concession_history.append({
            "concession": concession,
            "timestamp": datetime.utcnow().isoformat(),
        })
        if len(mem.concession_history) > 50:
            mem.concession_history = mem.concession_history[-50:]
        await self.session.flush()
        return mem

    def get_history(
        self,
        clause_hash: str,
        vendor_id: str,
    ) -> Optional[ClauseMemory]:
        """Get clause memory for vendor."""
        stmt = select(ClauseMemory).where(
            ClauseMemory.clause_hash == clause_hash,
            ClauseMemory.vendor_id == vendor_id,
        )
        return self.session.execute(stmt).scalar_one_or_none()

    def get_vendor_patterns(self, vendor_id: str) -> list[ClauseMemory]:
        """Get all clause patterns for a vendor."""
        stmt = select(ClauseMemory).where(ClauseMemory.vendor_id == vendor_id)
        return list(self.session.execute(stmt).scalars().all())


class CheckpointRepository:
    """Data access for checkpoints."""

    def __init__(self, session: Session):
        self.session = session

    async def create(
        self,
        session_id: int,
        round_num: int,
        full_state: dict[str, Any],
        summary: str = "",
    ) -> Checkpoint:
        """Create checkpoint."""
        cp = Checkpoint(
            session_id=session_id,
            round_num=round_num,
            full_state=full_state,
            summary=summary,
        )
        self.session.add(cp)
        await self.session.flush()
        return cp

    def get_latest(self, session_id: int) -> Optional[Checkpoint]:
        """Get latest checkpoint for session."""
        stmt = (
            select(Checkpoint)
            .where(Checkpoint.session_id == session_id)
            .order_by(Checkpoint.round_num.desc())
            .limit(1)
        )
        return self.session.execute(stmt).scalar_one_or_none()

    def get_at_round(self, session_id: int, round_num: int) -> Optional[Checkpoint]:
        """Get checkpoint at specific round."""
        stmt = select(Checkpoint).where(
            Checkpoint.session_id == session_id,
            Checkpoint.round_num == round_num,
        )
        return self.session.execute(stmt).scalar_one_or_none()