"""Встроенные демонстрационные данные вместо FACEIT API.

Используются, когда FACEIT_API_KEY не задан: локальная разработка, тесты, защита.
Данные детерминированы - один и тот же ник всегда даёт одни и те же матчи.
Все профили вымышленные и помечены префиксом в faceit_id
"""

import random
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from app.clients.faceit import (
    HISTORY_LIMIT,
    FaceitMatch,
    FaceitPlayer,
    FaceitPlayerNotFoundError,
    FaceitUnavailableError,
    MatchHistory,
)

MAPS = ("de_mirage", "de_inferno", "de_nuke", "de_ancient", "de_anubis", "de_dust2", "de_train")
# Как у реальных игроков, одна карта основная: на ней хватает матчей для цели в контексте карты
MAP_WEIGHTS = (35, 12, 11, 11, 11, 11, 9)
# Фиксированная точка отсчёта: последний матч каждого демо-игрока завершён в это время
ANCHOR = datetime(2026, 10, 20, 18, 0, tzinfo=UTC)
MATCH_INTERVAL = timedelta(hours=9)


@dataclass(frozen=True)
class _Spec:
    match_count: int
    win_chance: float
    elo: int | None
    # Индексы матчей (0 - самый свежий) без данных об убийствах/смертях и без результата
    missing_kd: frozenset[int] = frozenset()
    missing_result: frozenset[int] = frozenset()


SPECS: dict[str, _Spec] = {
    # 120 матчей: история длиннее лимита API в 100, покрытие неполное
    "demo_player": _Spec(match_count=120, win_chance=0.55, elo=1850),
    # Пропуски данных среди последних 20 матчей (S02, критерий 4)
    "patchy_player": _Spec(
        match_count=30,
        win_chance=0.5,
        elo=1320,
        missing_kd=frozenset({3, 11}),
        missing_result=frozenset({7}),
    ),
    # Меньше 20 матчей (S02, критерий 2)
    "newbie_player": _Spec(match_count=8, win_chance=0.4, elo=900),
    # Профиль без матчей CS2 (S01, критерий 5)
    "no_cs2_player": _Spec(match_count=0, win_chance=0.0, elo=None),
}
# Детерминированные SteamID64 для тестовых профилей (demo_player = IMP-MOCE в sample-демке)
FIXTURE_STEAM_IDS: dict[str, str] = {
    "demo_player": "76561199545051966",
    "patchy_player": "76561198386265483",
    "newbie_player": "76561198000000101",
    "no_cs2_player": "76561198000000102",
}
_STEAM_TO_NICK: dict[str, str] = {sid: nick for nick, sid in FIXTURE_STEAM_IDS.items()}
# Ник, на котором демонстрируется недоступность источника (S01, критерий 4)
UNAVAILABLE_NICKNAME = "source_down"


def _generate(nickname: str, spec: _Spec) -> list[FaceitMatch]:
    rng = random.Random(f"faceit-progress:{nickname}")  # noqa: S311 - не криптография
    matches = []
    for index in range(spec.match_count):
        won = rng.random() < spec.win_chance
        deaths = rng.randint(10, 24)
        kills = max(0, deaths + rng.randint(-6, 8) + (3 if won else -2))
        map_name = rng.choices(MAPS, weights=MAP_WEIGHTS)[0]
        # Дополнительные поля читаются отдельным генератором, чтобы не менять старые контрольные
        # значения won/kills/deaths/map в существующих тестах
        extra_rng = random.Random(f"faceit-progress-ext:{nickname}:{index}")  # noqa: S311
        loser_score = extra_rng.randint(4, 11)
        rounds = 13 + loser_score
        score = f"13 / {loser_score}" if won else f"{loser_score} / 13"
        assists = extra_rng.randint(1, 8)
        hs_ratio = extra_rng.uniform(0.32, 0.68)
        headshots = min(kills, round(kills * hs_ratio))
        headshots_pct = round(headshots / kills * 100, 1) if kills > 0 else 0.0
        damage = max(kills * 80, round(kills * extra_rng.uniform(95, 128)))
        adr = round(damage / rounds, 1)
        kr_ratio = round(kills / rounds, 2)
        mvps = extra_rng.randint(1, 5) if won else extra_rng.randint(0, 3)
        double_kills = extra_rng.randint(1, 5)
        triple_kills = extra_rng.randint(0, 2) if kills >= 15 else 0
        quadro_kills = 1 if kills >= 24 and extra_rng.random() < 0.35 else 0
        penta_kills = 1 if kills >= 28 and extra_rng.random() < 0.1 else 0

        missing_stats = index in spec.missing_kd
        matches.append(
            FaceitMatch(
                match_id=f"demo-{nickname}-{spec.match_count - index:04d}",
                finished_at=ANCHOR - MATCH_INTERVAL * index,
                map=map_name,
                won=None if index in spec.missing_result else won,
                kills=None if missing_stats else kills,
                deaths=None if missing_stats else deaths,
                assists=None if missing_stats else assists,
                headshots=None if missing_stats else headshots,
                headshots_pct=None if missing_stats else headshots_pct,
                damage=None if missing_stats else damage,
                rounds=None if missing_stats else rounds,
                adr=None if missing_stats else adr,
                kr_ratio=None if missing_stats else kr_ratio,
                mvps=None if missing_stats else mvps,
                double_kills=None if missing_stats else double_kills,
                triple_kills=None if missing_stats else triple_kills,
                quadro_kills=None if missing_stats else quadro_kills,
                penta_kills=None if missing_stats else penta_kills,
                score=None if index in spec.missing_result else score,
            )
        )
    return matches


def _build_extended(nickname: str, spec: _Spec) -> dict[str, Any] | None:
    if spec.match_count == 0:
        return None
    matches = _generate(nickname, spec)
    rng = random.Random(f"faceit-progress-style:{nickname}")  # noqa: S311
    elo_factor = ((spec.elo or 1200) - 900) / 1000.0  # 0..1+

    def block(items: list[FaceitMatch], include_streak: bool = False) -> dict[str, Any]:
        known = [m for m in items if m.won is not None]
        wins = sum(1 for m in known if m.won)
        complete_kd = [m for m in items if m.kills is not None and m.deaths is not None]
        kills = sum(m.kills or 0 for m in complete_kd)
        deaths = sum(m.deaths or 0 for m in complete_kd)
        dmg_games = [m for m in items if m.damage is not None and m.rounds]
        dmg = sum(m.damage or 0 for m in dmg_games)
        rounds = sum(m.rounds or 0 for m in dmg_games)
        hs_games = [m for m in items if m.headshots is not None and m.kills is not None]
        hs = sum(m.headshots or 0 for m in hs_games)
        hs_kills = sum(m.kills or 0 for m in hs_games)

        entry_count = max(1, len(items) * 2)
        entry_success = round(min(75.0, max(35.0, 48.0 + elo_factor * 14 + rng.uniform(-5, 5))), 1)
        entry_wins = round(entry_count * entry_success / 100)
        c1_count = max(1, len(items))
        c1_rate = round(min(70.0, max(25.0, 34.0 + elo_factor * 14 + rng.uniform(-5, 5))), 1)
        c1_wins = round(c1_count * c1_rate / 100)
        c2_count = max(1, len(items) // 2)
        c2_rate = round(min(45.0, max(10.0, 16.0 + elo_factor * 10 + rng.uniform(-4, 4))), 1)
        c2_wins = round(c2_count * c2_rate / 100)

        recent = ["1" if m.won else "0" for m in known[:5]] if include_streak else None
        streak = 0
        if include_streak:
            for m in known:
                if m.won:
                    streak += 1
                else:
                    break

        return {
            "matches": len(items),
            "wins": wins,
            "win_rate": round(wins / len(known) * 100, 1) if known else None,
            "kd": round(kills / deaths, 2) if deaths > 0 else None,
            "kr": round(kills / rounds, 2) if rounds > 0 else None,
            "adr": round(dmg / rounds, 1) if rounds > 0 else None,
            "hs_pct": round(hs / hs_kills * 100, 1) if hs_kills > 0 else None,
            "entry_rate": round(min(28.0, max(8.0, 12.0 + rng.uniform(-2, 4))), 1),
            "entry_success": entry_success,
            "entry_wins": entry_wins,
            "entry_count": entry_count,
            "clutch_1v1_rate": c1_rate,
            "clutch_1v1_wins": c1_wins,
            "clutch_1v1_count": c1_count,
            "clutch_1v2_rate": c2_rate,
            "clutch_1v2_wins": c2_wins,
            "clutch_1v2_count": c2_count,
            "flashes_per_round": round(
                max(0.05, 0.14 + elo_factor * 0.14 + rng.uniform(-0.03, 0.03)), 2
            ),
            "flash_success": round(
                min(75.0, max(35.0, 48.0 + elo_factor * 12 + rng.uniform(-4, 4))), 1
            ),
            "enemies_flashed_per_round": round(
                max(0.04, 0.10 + elo_factor * 0.12 + rng.uniform(-0.02, 0.02)), 2
            ),
            "utility_per_round": round(
                max(0.06, 0.14 + elo_factor * 0.15 + rng.uniform(-0.03, 0.03)), 2
            ),
            "utility_damage_per_round": round(
                max(0.8, 2.2 + elo_factor * 2.8 + rng.uniform(-0.5, 0.5)), 2
            ),
            "utility_success": round(
                min(65.0, max(25.0, 34.0 + elo_factor * 10 + rng.uniform(-4, 4))), 1
            ),
            "sniper_kill_rate": round(max(2.0, 9.0 + rng.uniform(-4, 6)), 1),
            "current_win_streak": streak if include_streak else None,
            "longest_win_streak": max(streak, 4) if include_streak else None,
            "recent_results": recent,
        }

    by_map: dict[str, list[FaceitMatch]] = {}
    for m in matches:
        if m.map:
            by_map.setdefault(m.map, []).append(m)

    return {
        "lifetime": block(matches, include_streak=True),
        "maps": {name: block(items) for name, items in by_map.items()},
    }


class FixtureFaceitClient:
    def find_player(self, nickname: str) -> FaceitPlayer:
        key = nickname.lower()
        if key == UNAVAILABLE_NICKNAME:
            raise FaceitUnavailableError("fixture: source is down")
        spec = SPECS.get(key)
        if spec is None:
            raise FaceitPlayerNotFoundError(nickname)
        return FaceitPlayer(
            faceit_id=f"demo-{key}",
            nickname=key,
            country="ru",
            faceit_url=f"https://www.faceit.com/en/players/{key}",
            elo=spec.elo,
            skill_level=None if spec.elo is None else min(10, max(1, spec.elo // 200)),
            steam_id_64=FIXTURE_STEAM_IDS.get(key),
        )

    def find_player_by_steam_id(self, steam_id_64: str) -> FaceitPlayer:
        nick = _STEAM_TO_NICK.get(steam_id_64.strip())
        if nick is None:
            raise FaceitPlayerNotFoundError(steam_id_64)
        return self.find_player(nick)

    def get_player(self, faceit_id: str) -> FaceitPlayer:
        return self.find_player(faceit_id.removeprefix("demo-"))

    def get_match_history(self, faceit_id: str, limit: int | None = None) -> MatchHistory:
        effective = HISTORY_LIMIT if limit is None else limit
        nickname = faceit_id.removeprefix("demo-")
        spec = SPECS.get(nickname)
        if spec is None:
            raise FaceitPlayerNotFoundError(faceit_id)
        matches = _generate(nickname, spec)
        return MatchHistory(matches=matches[:effective], reached_end=len(matches) <= effective)

    def get_extended_stats(self, faceit_id: str) -> dict[str, Any] | None:
        nickname = faceit_id.removeprefix("demo-")
        spec = SPECS.get(nickname)
        if spec is None:
            return None
        return _build_extended(nickname, spec)
