from datetime import datetime
from typing import Any, Literal

from pydantic import Field

from app.schemas.common import ApiModel


class DemoSummaryOut(ApiModel):
    id: int
    filename: str
    map_name: str | None
    status: Literal["ready", "failed"]
    error_message: str | None
    tick_rate: int
    total_rounds: int
    score_ct: int | None
    score_t: int | None
    duration_seconds: int | None
    file_size_bytes: int
    created_at: datetime


class DemoPage(ApiModel):
    items: list[DemoSummaryOut]
    total: int
    limit: int
    offset: int


class DemoRoundBrief(ApiModel):
    round_num: int
    winner: str
    reason: str
    kills_count: int
    has_frames: bool


class DemoDetailOut(DemoSummaryOut):
    radar: dict[str, Any] = Field(default_factory=dict)
    players: list[dict[str, Any]] = Field(default_factory=list)
    episodes: list[dict[str, Any]] = Field(default_factory=list)
    heatmap: list[dict[str, Any]] = Field(default_factory=list)
    grenades: list[dict[str, Any]] = Field(default_factory=list)
    rounds: list[DemoRoundBrief] = Field(default_factory=list)


class DemoRoundReplayOut(ApiModel):
    demo_id: int
    round_num: int
    winner: str
    reason: str
    start_tick: int
    freeze_end_tick: int
    end_tick: int
    events: list[dict[str, Any]] = Field(default_factory=list)
    grenades: list[dict[str, Any]] = Field(default_factory=list)
    shots: list[list[Any]] = Field(default_factory=list)
    effects: list[dict[str, Any]] = Field(default_factory=list)
    blinds: list[list[Any]] = Field(default_factory=list)
    frames: list[dict[str, Any]] = Field(default_factory=list)
