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


class PositionShareOut(ApiModel):
    zone: str
    rounds: int
    pct: float


class PlaceShareOut(ApiModel):
    place: str
    rounds: int
    pct: float


class MapPositionsOut(ApiModel):
    map_name: str
    demos_count: int
    ct_rounds: int
    t_rounds: int
    ct_zones: list[PositionShareOut] = Field(default_factory=list)
    t_zones: list[PositionShareOut] = Field(default_factory=list)
    ct_top_places: list[PlaceShareOut] = Field(default_factory=list)
    t_top_places: list[PlaceShareOut] = Field(default_factory=list)


class OwnDemoBriefOut(ApiModel):
    demo_id: int
    filename: str
    map_name: str
    score_ct: int | None
    score_t: int | None
    kills: int
    deaths: int
    adr: float | None
    counter_strafe_pct: float | None
    created_at: datetime


class PlayerDemoStatsOut(ApiModel):
    player_id: int
    steam_id_64: str | None
    map: str | None
    demos_count: int = Field(description="Уникальных матчей в общем пуле после дедупликации")
    rounds_total: int = 0
    counter_strafe_pct: float | None = None
    shots_checked: int = 0
    shots_counter_strafed: int = 0
    adr: float | None = None
    hs_pct: float | None = None
    trade_kills: int = 0
    untraded_deaths: int = 0
    untraded_death_pct: float | None = None
    deaths_with_grenade: int = 0
    deaths_with_grenade_per_match: float | None = None
    utility_damage_per_match: float | None = None
    utility_damage_per_round: float | None = None
    enemies_flashed_per_match: float | None = None
    teammates_flashed_per_match: float | None = None
    entry_kills: int = 0
    entry_deaths: int = 0
    entry_success_pct: float | None = None
    positions_by_map: list[MapPositionsOut] = Field(default_factory=list)
    own_demos: list[OwnDemoBriefOut] = Field(default_factory=list)
