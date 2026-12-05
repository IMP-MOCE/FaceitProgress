"""Расширенные метрики матчей, стиль игры CS2 и флаг «мой профиль»

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "players",
        sa.Column("is_me", sa.Boolean(), server_default="false", nullable=False),
    )
    op.add_column(
        "players",
        sa.Column("extended_stats", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.create_index(
        "uq_players_one_me_per_user",
        "players",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("is_me = true"),
    )

    op.add_column("matches", sa.Column("assists", sa.Integer(), nullable=True))
    op.add_column("matches", sa.Column("headshots", sa.Integer(), nullable=True))
    op.add_column("matches", sa.Column("headshots_pct", sa.Float(), nullable=True))
    op.add_column("matches", sa.Column("damage", sa.Integer(), nullable=True))
    op.add_column("matches", sa.Column("rounds", sa.Integer(), nullable=True))
    op.add_column("matches", sa.Column("adr", sa.Float(), nullable=True))
    op.add_column("matches", sa.Column("kr_ratio", sa.Float(), nullable=True))
    op.add_column("matches", sa.Column("mvps", sa.Integer(), nullable=True))
    op.add_column("matches", sa.Column("double_kills", sa.Integer(), nullable=True))
    op.add_column("matches", sa.Column("triple_kills", sa.Integer(), nullable=True))
    op.add_column("matches", sa.Column("quadro_kills", sa.Integer(), nullable=True))
    op.add_column("matches", sa.Column("penta_kills", sa.Integer(), nullable=True))
    op.add_column("matches", sa.Column("score", sa.String(32), nullable=True))


def downgrade() -> None:
    for col in (
        "score",
        "penta_kills",
        "quadro_kills",
        "triple_kills",
        "double_kills",
        "mvps",
        "kr_ratio",
        "adr",
        "rounds",
        "damage",
        "headshots_pct",
        "headshots",
        "assists",
    ):
        op.drop_column("matches", col)

    op.drop_index("uq_players_one_me_per_user", table_name="players")
    op.drop_column("players", "extended_stats")
    op.drop_column("players", "is_me")
