"""Initial schema for ProcureFlash memory layer.

Revision ID: 0001
Revises:
Create Date: 2026-12-16
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import sqlite

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    # negotiation_sessions
    op.create_table(
        "negotiation_sessions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("vendor_id", sa.String(128), nullable=False, index=True),
        sa.Column("vendor_name", sa.String(256), nullable=False),
        sa.Column(
            "status",
            sa.Enum("active", "paused", "completed", "failed", "archived", name="negotiationstatus"),
            nullable=False,
            server_default="active",
        ),
        sa.Column("current_round", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("metadata", sqlite.JSON(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_sessions_vendor_status", "negotiation_sessions", ["vendor_id", "status"])
    op.create_index("ix_sessions_created", "negotiation_sessions", ["created_at"])

    # negotiation_rounds
    op.create_table(
        "negotiation_rounds",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("session_id", sa.Integer(), sa.ForeignKey("negotiation_sessions.id"), nullable=False, index=True),
        sa.Column("round_num", sa.Integer(), nullable=False),
        sa.Column("our_action_id", sa.Integer(), sa.ForeignKey("action_log.id"), nullable=True),
        sa.Column("vendor_response_id", sa.Integer(), sa.ForeignKey("action_log.id"), nullable=True),
        sa.Column("state_snapshot", sqlite.JSON(), nullable=False, server_default="{}"),
        sa.Column("total_latency_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("extraction_latency_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("retrieval_latency_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("verdict_latency_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("action_latency_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_rounds_session_num", "negotiation_rounds", ["session_id", "round_num"], unique=True)

    # action_log
    op.create_table(
        "action_log",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("session_id", sa.Integer(), sa.ForeignKey("negotiation_sessions.id"), nullable=False, index=True),
        sa.Column("round_num", sa.Integer(), nullable=False, index=True),
        sa.Column(
            "action_type",
            sa.Enum(
                "extraction",
                "retrieval",
                "verdict",
                "email_send",
                "slack_post",
                "browser_action",
                "checkpoint",
                "escalation",
                "approval",
                "counter_offer",
                "po_submit",
                "audit_export",
                name="actiontype",
            ),
            nullable=False,
        ),
        sa.Column("payload", sqlite.JSON(), nullable=False, server_default="{}"),
        sa.Column("result", sqlite.JSON(), nullable=False, server_default="{}"),
        sa.Column("latency_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("success", sa.Boolean(), nullable=False, server_default="1"),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("parent_action_id", sa.Integer(), sa.ForeignKey("action_log.id"), nullable=True),
        sa.Column("timestamp", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_actions_session_round", "action_log", ["session_id", "round_num"])
    op.create_index("ix_actions_type_time", "action_log", ["action_type", "timestamp"])

    # clause_memory
    op.create_table(
        "clause_memory",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("clause_hash", sa.String(64), nullable=False, index=True),
        sa.Column("vendor_id", sa.String(128), nullable=False, index=True),
        sa.Column("policy_id", sa.String(128), nullable=True, index=True),
        sa.Column("historical_verdicts", sqlite.JSON(), nullable=False, server_default="[]"),
        sa.Column("concession_history", sqlite.JSON(), nullable=False, server_default="[]"),
        sa.Column("first_seen", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("last_seen", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("occurrence_count", sa.Integer(), nullable=False, server_default="1"),
    )
    op.create_index("ix_clause_memory_vendor_hash", "clause_memory", ["vendor_id", "clause_hash"])
    op.create_index("ix_clause_memory_policy", "clause_memory", ["policy_id"])

    # checkpoints
    op.create_table(
        "checkpoints",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("session_id", sa.Integer(), sa.ForeignKey("negotiation_sessions.id"), nullable=False, index=True),
        sa.Column("round_num", sa.Integer(), nullable=False),
        sa.Column("full_state", sqlite.JSON(), nullable=False, server_default="{}"),
        sa.Column("summary", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_checkpoints_session_round", "checkpoints", ["session_id", "round_num"], unique=True)

    # audit_exports
    op.create_table(
        "audit_exports",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("session_id", sa.Integer(), sa.ForeignKey("negotiation_sessions.id"), nullable=False, index=True),
        sa.Column("export_format", sa.String(32), nullable=False),
        sa.Column("file_path", sa.String(512), nullable=False),
        sa.Column("file_size_bytes", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("rounds_included", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("generated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )


def downgrade() -> None:
    op.drop_table("audit_exports")
    op.drop_table("checkpoints")
    op.drop_table("clause_memory")
    op.drop_table("action_log")
    op.drop_table("negotiation_rounds")
    op.drop_table("negotiation_sessions")