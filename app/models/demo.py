from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.mixins import TimestampMixin

DEMO_STATUSES = ("ready", "failed")


class Demo(TimestampMixin, Base):
    """Загруженная и разобранная CS2-демка (.dem / .dem.zst / .dem.gz) пользователя."""

    __tablename__ = "demos"
    __table_args__ = (CheckConstraint(f"status IN {DEMO_STATUSES}", name="status_allowed"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    filename: Mapped[str] = mapped_column(String(255))
    map_name: Mapped[str | None] = mapped_column(String(64))
    match_fingerprint: Mapped[str | None] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(16), default="ready", server_default="ready")
    error_message: Mapped[str | None] = mapped_column(Text)
    tick_rate: Mapped[int] = mapped_column(Integer, default=64, server_default="64")
    total_rounds: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    score_ct: Mapped[int | None] = mapped_column(Integer)
    score_t: Mapped[int | None] = mapped_column(Integer)
    duration_seconds: Mapped[int | None] = mapped_column(Integer)
    file_size_bytes: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    analysis: Mapped[dict[str, Any] | None] = mapped_column(JSONB)


class DemoPlayerStat(TimestampMixin, Base):
    """Индекс показателей и позиций каждого из 10 игроков демки для привязки к профилям.

    Обезличенные агрегаты по steam_id_64 (с дедупликацией по match_fingerprint) пополняют
    общий пул метрик механики и позиций сразу для всех 10 участников матча.
    """

    __tablename__ = "demo_player_stats"
    __table_args__ = (
        UniqueConstraint("demo_id", "steam_id_64", name="uq_demo_player_stats_demo_steam"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    demo_id: Mapped[int] = mapped_column(ForeignKey("demos.id", ondelete="CASCADE"), index=True)
    steam_id_64: Mapped[str] = mapped_column(String(32), index=True)
    player_name: Mapped[str] = mapped_column(String(64))
    map_name: Mapped[str] = mapped_column(String(64), index=True)
    match_fingerprint: Mapped[str] = mapped_column(String(64), index=True)

    rounds: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    kills: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    deaths: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    assists: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    headshots: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    damage: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    utility_damage: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    flash_assists: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    enemies_flashed: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    teammates_flashed: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    trade_kills: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    untraded_deaths: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    deaths_with_grenade: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    entry_kills: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    entry_deaths: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    shots_checked: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    shots_counter_strafed: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    positions: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
