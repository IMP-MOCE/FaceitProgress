"""Таблица разобранных CS2-демок (R4: парсинг .dem, эпизоды, гранаты, 2D-радар)

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "demos",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("map_name", sa.String(64), nullable=True),
        sa.Column("status", sa.String(16), server_default="ready", nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("tick_rate", sa.Integer(), server_default="64", nullable=False),
        sa.Column("total_rounds", sa.Integer(), server_default="0", nullable=False),
        sa.Column("score_ct", sa.Integer(), nullable=True),
        sa.Column("score_t", sa.Integer(), nullable=True),
        sa.Column("duration_seconds", sa.Integer(), nullable=True),
        sa.Column("file_size_bytes", sa.Integer(), server_default="0", nullable=False),
        sa.Column("analysis", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", TS, server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", TS, server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_demos"),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_demos_user_id_users", ondelete="CASCADE"
        ),
        sa.CheckConstraint("status IN ('ready', 'failed')", name="ck_demos_status_allowed"),
    )
    op.create_index("ix_demos_user_id", "demos", ["user_id"])


def downgrade() -> None:
    op.drop_table("demos")
