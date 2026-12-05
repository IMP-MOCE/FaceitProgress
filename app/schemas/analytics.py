from datetime import datetime
from typing import Literal

from pydantic import Field, computed_field

from app.schemas.common import ApiModel
from app.schemas.demos import MapPositionsOut
from app.schemas.players import StyleStatsOut
from app.schemas.stats import MetricValue, faceit_room_url


class MatchBrief(ApiModel):
    faceit_match_id: str
    finished_at: datetime
    map: str | None
    won: bool | None
    kills: int | None
    deaths: int | None
    assists: int | None = None
    adr: float | None = None
    headshots_pct: float | None = None
    kr_ratio: float | None = None
    mvps: int | None = None
    double_kills: int | None = None
    triple_kills: int | None = None
    quadro_kills: int | None = None
    penta_kills: int | None = None
    score: str | None = None

    @computed_field
    def match_url(self) -> str | None:
        return faceit_room_url(self.faceit_match_id)


class GroupOut(ApiModel):
    matches_count: int
    period_from: datetime
    period_to: datetime
    win_rate: MetricValue
    kd: MetricValue
    adr: MetricValue
    hs_pct: MetricValue
    kr_ratio: MetricValue
    match_ids: list[str]


class MetricChange(ApiModel):
    change: float | None = Field(
        description="win_rate и hs_pct - в п.п., kd и kr - числом, adr - уроном за раунд"
    )
    unit: Literal["pp", "ratio", "number"]
    complete: bool = Field(
        description="Метрика известна во всех матчах каждой группы; "
        "иначе значения показаны с фактическим покрытием, но вывод о динамике не делается"
    )


class CompareOut(ApiModel):
    player_id: int
    formula_version: str
    map: str | None
    group_size: int = Field(description="Размер каждой сравниваемой группы (10 или 20)")
    status: Literal["ready", "insufficient_data"]
    message: str | None
    required: int = Field(description="Нужно матчей для сравнения (2 × group_size)")
    available: int = Field(description="Подходящих матчей в загруженной истории")
    recent: GroupOut | None = Field(description="Последние N матчей")
    previous: GroupOut | None = Field(description="Предыдущие N матчей")
    win_rate: MetricChange | None
    kd: MetricChange | None
    adr: MetricChange | None = None
    hs_pct: MetricChange | None = None
    kr_ratio: MetricChange | None = None


class MapStatsOut(ApiModel):
    map: str
    matches: int
    win_rate: MetricValue
    kd: MetricValue
    adr: MetricValue
    hs_pct: MetricValue
    kr_ratio: MetricValue
    enough_data: bool = Field(description="Матчей с известным результатом не меньше порога")


class MapsOut(ApiModel):
    player_id: int
    matches_total: int
    min_matches: int
    unknown_map_matches: int = Field(description="Матчи без карты в разбивку не входят")
    items: list[MapStatsOut]


class InsightOut(ApiModel):
    rule_id: Literal["A01", "A02", "A03"]
    metric: Literal["win_rate", "kd"]
    map: str | None
    title: str = Field(description="Наблюдение со значениями")
    limitation: str = Field(description="Ограничение вывода")
    action: str = Field(description="Действие для самостоятельной работы")
    before: float | None = Field(description="Значение в предыдущей группе; null для A03")
    after: float | None
    change: float | None
    unit: Literal["pp", "ratio"]
    period_from: datetime
    period_to: datetime
    sample_size: int
    review_match_ids: list[str] = Field(description="Матчи, с которых начать разбор")
    evidence: list[MatchBrief] = Field(description="Исходные матчи основания")


class InsightsOut(ApiModel):
    player_id: int
    rules_version: str
    status: Literal["ready", "no_signals", "insufficient_data"]
    message: str | None
    items: list[InsightOut] = Field(max_length=3)


class StudyPlayerBrief(ApiModel):
    id: int
    nickname: str
    elo: int | None
    skill_level: int | None
    faceit_url: str | None
    matches_count: int


class StudyMetricRow(ApiModel):
    key: str
    label: str
    category: Literal["recent", "style", "demo"]
    unit: Literal["pct", "ratio", "number"]
    my_value: float | None
    target_value: float | None
    diff: float | None = Field(description="target_value - my_value")
    hint: str | None = None


class StudyGap(ApiModel):
    key: str
    label: str
    summary: str
    my_value: float
    target_value: float
    diff: float
    unit: Literal["pct", "ratio", "number"]


class StudyOut(ApiModel):
    status: Literal["ready", "no_my_profile", "same_player"]
    message: str | None
    map: str | None
    me: StudyPlayerBrief | None
    target: StudyPlayerBrief
    my_style: StyleStatsOut | None
    target_style: StyleStatsOut | None
    target_positions: list[MapPositionsOut] = Field(default_factory=list)
    comparison: list[StudyMetricRow]
    gaps: list[StudyGap]
    top_matches: list[MatchBrief]
