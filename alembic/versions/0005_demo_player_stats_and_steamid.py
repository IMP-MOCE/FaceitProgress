"""Связка профилей с демками по steam_id_64 и индекс demo_player_stats (общий пул)

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-06
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.add_column("players", sa.Column("steam_id_64", sa.String(32), nullable=True))
    op.create_index("ix_players_steam_id_64", "players", ["steam_id_64"])

    op.add_column("demos", sa.Column("match_fingerprint", sa.String(64), nullable=True))
    op.create_index("ix_demos_match_fingerprint", "demos", ["match_fingerprint"])

    op.create_table(
        "demo_player_stats",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("demo_id", sa.Integer(), nullable=False),
        sa.Column("steam_id_64", sa.String(32), nullable=False),
        sa.Column("player_name", sa.String(64), nullable=False),
        sa.Column("map_name", sa.String(64), nullable=False),
        sa.Column("match_fingerprint", sa.String(64), nullable=False),
        sa.Column("rounds", sa.Integer(), server_default="0", nullable=False),
        sa.Column("kills", sa.Integer(), server_default="0", nullable=False),
        sa.Column("deaths", sa.Integer(), server_default="0", nullable=False),
        sa.Column("assists", sa.Integer(), server_default="0", nullable=False),
        sa.Column("headshots", sa.Integer(), server_default="0", nullable=False),
        sa.Column("damage", sa.Integer(), server_default="0", nullable=False),
        sa.Column("utility_damage", sa.Integer(), server_default="0", nullable=False),
        sa.Column("flash_assists", sa.Integer(), server_default="0", nullable=False),
        sa.Column("enemies_flashed", sa.Integer(), server_default="0", nullable=False),
        sa.Column("teammates_flashed", sa.Integer(), server_default="0", nullable=False),
        sa.Column("trade_kills", sa.Integer(), server_default="0", nullable=False),
        sa.Column("untraded_deaths", sa.Integer(), server_default="0", nullable=False),
        sa.Column("deaths_with_grenade", sa.Integer(), server_default="0", nullable=False),
        sa.Column("entry_kills", sa.Integer(), server_default="0", nullable=False),
        sa.Column("entry_deaths", sa.Integer(), server_default="0", nullable=False),
        sa.Column("shots_checked", sa.Integer(), server_default="0", nullable=False),
        sa.Column("shots_counter_strafed", sa.Integer(), server_default="0", nullable=False),
        sa.Column("positions", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", TS, server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", TS, server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_demo_player_stats"),
        sa.ForeignKeyConstraint(
            ["demo_id"],
            ["demos.id"],
            name="fk_demo_player_stats_demo_id_demos",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("demo_id", "steam_id_64", name="uq_demo_player_stats_demo_steam"),
    )
    op.create_index("ix_demo_player_stats_demo_id", "demo_player_stats", ["demo_id"])
    op.create_index("ix_demo_player_stats_steam_id_64", "demo_player_stats", ["steam_id_64"])
    op.create_index("ix_demo_player_stats_map_name", "demo_player_stats", ["map_name"])
    op.create_index(
        "ix_demo_player_stats_match_fingerprint", "demo_player_stats", ["match_fingerprint"]
    )


def downgrade() -> None:
    op.drop_table("demo_player_stats")
    op.drop_index("ix_demos_match_fingerprint", table_name="demos")
    op.drop_column("demos", "match_fingerprint")
    op.drop_index("ix_players_steam_id_64", table_name="players")
    op.drop_column("players", "steam_id_64")
