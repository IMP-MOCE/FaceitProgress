from datetime import datetime

from pydantic import Field

from app.schemas.common import ApiModel


class PlayerCreate(ApiModel):
    query: str = Field(
        min_length=1,
        max_length=255,
        description="Ник FACEIT или ссылка на профиль",
        examples=["demo_player", "https://www.faceit.com/ru/players/demo_player"],
    )
    note: str | None = Field(default=None, max_length=500)


class PlayerUpdate(ApiModel):
    note: str | None = Field(default=None, max_length=500)
    is_me: bool | None = Field(
        default=None,
        description="Отметить как «Мой профиль» для сравнения с другими игроками",
    )


class CoverageOut(ApiModel):
    history_complete: bool = Field(description="Загружена вся история игрока")
    coverage_from: datetime | None = Field(
        description="Все матчи, завершённые с этого момента, есть в загруженной истории"
    )


class StyleStatsOut(ApiModel):
    """Расширенная статистика стиля игры из FACEIT /players/{id}/stats/cs2."""

    matches: int | None = None
    wins: int | None = None
    win_rate: float | None = None
    kd: float | None = None
    kr: float | None = None
    adr: float | None = None
    hs_pct: float | None = None
    entry_rate: float | None = None
    entry_success: float | None = None
    entry_wins: int | None = None
    entry_count: int | None = None
    clutch_1v1_rate: float | None = None
    clutch_1v1_wins: int | None = None
    clutch_1v1_count: int | None = None
    clutch_1v2_rate: float | None = None
    clutch_1v2_wins: int | None = None
    clutch_1v2_count: int | None = None
    flashes_per_round: float | None = None
    flash_success: float | None = None
    enemies_flashed_per_round: float | None = None
    utility_per_round: float | None = None
    utility_damage_per_round: float | None = None
    utility_success: float | None = None
    sniper_kill_rate: float | None = None
    current_win_streak: int | None = None
    longest_win_streak: int | None = None
    recent_results: list[str] | None = None


class ExtendedStatsOut(ApiModel):
    lifetime: StyleStatsOut
    maps: dict[str, StyleStatsOut] = Field(default_factory=dict)


class PlayerOut(ApiModel):
    id: int
    faceit_id: str
    steam_id_64: str | None = None
    nickname: str
    country: str | None
    faceit_url: str | None
    elo: int | None = Field(description="Текущий ELO в CS2; null, если данных нет")
    skill_level: int | None
    note: str | None
    is_me: bool = False
    extended_stats: ExtendedStatsOut | None = None
    synced_at: datetime | None = Field(description="Время последнего успешного обновления")
    history_complete: bool
    coverage_from: datetime | None
    created_at: datetime


class PlayerPage(ApiModel):
    items: list[PlayerOut]
    total: int
    limit: int
    offset: int
