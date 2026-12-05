from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Integer, String, Text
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
    status: Mapped[str] = mapped_column(String(16), default="ready", server_default="ready")
    error_message: Mapped[str | None] = mapped_column(Text)
    tick_rate: Mapped[int] = mapped_column(Integer, default=64, server_default="64")
    total_rounds: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    score_ct: Mapped[int | None] = mapped_column(Integer)
    score_t: Mapped[int | None] = mapped_column(Integer)
    duration_seconds: Mapped[int | None] = mapped_column(Integer)
    file_size_bytes: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    analysis: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
