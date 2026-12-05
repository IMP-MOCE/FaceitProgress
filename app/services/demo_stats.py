"""Агрегация показателей механики и CT/T-позиций игроков из общего пула разобранных демок.

Ключевые принципы:
- 1 загруженная демка индексирует всех 10 участников в demo_player_stats по steam_id_64.
- Одинаковые матчи (один match_fingerprint) дедуплицируются, чтобы повторные загрузки
  не искажали Counter-Strafe % и позиции.
- В профиле игрока агрегаты (Counter-Strafe %, трейды, гранаты, CT/T-позиции) считаются
  по общему пулу, а ссылки на 2D-реплей (own_demos) отдаются только на личные демки пользователя.
"""

from collections import Counter, defaultdict
from typing import Any

from sqlalchemy.orm import Session

from app.models import Demo, DemoPlayerStat, Player
from app.repositories import demos as demos_repo
from app.schemas.demos import (
    MapPositionsOut,
    OwnDemoBriefOut,
    PlaceShareOut,
    PlayerDemoStatsOut,
    PositionShareOut,
)
from app.services import demo_parser


def _extract_stat_rows(demo: Demo) -> list[dict[str, Any]]:
    analysis = demo.analysis or {}
    players = analysis.get("players") or []
    if not players:
        return []
    map_name = (demo.map_name or "unknown").lower()
    total_rounds = int(demo.total_rounds or 0)
    fingerprint = demo.match_fingerprint or demo_parser.compute_match_fingerprint(
        map_name, total_rounds, players
    )
    if not demo.match_fingerprint:
        demo.match_fingerprint = fingerprint

    # Если у старой демки не были сохранены positions — восстанавливаем из кадров 2D-реплея
    has_positions = any(isinstance(p.get("positions"), dict) for p in players)
    inferred: list[dict[str, Any]] | None = None
    if not has_positions:
        inferred = demo_parser.infer_positions_from_frames(
            map_name, players, analysis.get("rounds") or []
        )

    rows: list[dict[str, Any]] = []
    seen_sids: set[str] = set()
    for idx, p in enumerate(players):
        sid = str(p.get("steamid") or "").strip()
        if not sid or sid in seen_sids:
            continue
        seen_sids.add(sid)
        pos = p.get("positions")
        if not isinstance(pos, dict) and inferred is not None and idx < len(inferred):
            pos = inferred[idx]
        rows.append(
            {
                "demo_id": demo.id,
                "steam_id_64": sid,
                "player_name": str(p.get("name") or sid)[:64],
                "map_name": map_name[:64],
                "match_fingerprint": fingerprint,
                "rounds": total_rounds,
                "kills": int(p.get("kills") or 0),
                "deaths": int(p.get("deaths") or 0),
                "assists": int(p.get("assists") or 0),
                "headshots": int(p.get("headshots") or 0),
                "damage": int(p.get("damage") or 0),
                "utility_damage": int(p.get("utility_damage") or 0),
                "flash_assists": int(p.get("flash_assists") or 0),
                "enemies_flashed": int(p.get("enemies_flashed") or 0),
                "teammates_flashed": int(p.get("teammates_flashed") or 0),
                "trade_kills": int(p.get("trade_kills") or 0),
                "untraded_deaths": int(p.get("untraded_deaths") or 0),
                "deaths_with_grenade": int(p.get("deaths_with_grenade") or 0),
                "entry_kills": int(p.get("entry_kills") or 0),
                "entry_deaths": int(p.get("entry_deaths") or 0),
                "shots_checked": int(p.get("shots_checked") or 0),
                "shots_counter_strafed": int(p.get("shots_counter_strafed") or 0),
                "positions": pos if isinstance(pos, dict) else None,
            }
        )
    return rows


def index_demo_players(db: Session, demo: Demo) -> None:
    """Сохраняет 10 строк demo_player_stats для разобранной демки."""
    rows = _extract_stat_rows(demo)
    demos_repo.replace_player_stats(db, demo, rows)


def backfill_unindexed_demos(db: Session) -> int:
    """Доиндексирует ранее загруженные демки без записей в demo_player_stats."""
    pending = demos_repo.list_unindexed_demos(db)
    if not pending:
        return 0
    for demo in pending:
        index_demo_players(db, demo)
    db.commit()
    return len(pending)


def _dedupe_by_fingerprint(rows: list[DemoPlayerStat]) -> list[DemoPlayerStat]:
    """Оставляет по одной (самой свежей) записи на каждый уникальный матч."""
    seen: set[str] = set()
    unique: list[DemoPlayerStat] = []
    for row in rows:
        fp = row.match_fingerprint or f"demo-{row.demo_id}"
        if fp in seen:
            continue
        seen.add(fp)
        unique.append(row)
    return unique


def _zone_shares(counts: Counter[str], total_rounds: int) -> list[PositionShareOut]:
    if total_rounds <= 0 or not counts:
        return []
    order = {"A": 0, "Mid": 1, "B": 2, "Other": 3}
    items = [
        PositionShareOut(
            zone=zone,
            rounds=cnt,
            pct=round(cnt / total_rounds * 100, 1),
        )
        for zone, cnt in counts.items()
        if cnt > 0
    ]
    items.sort(key=lambda x: (-x.rounds, order.get(x.zone, 9)))
    return items


def _place_shares(counts: Counter[str], total_rounds: int, limit: int = 4) -> list[PlaceShareOut]:
    if total_rounds <= 0 or not counts:
        return []
    return [
        PlaceShareOut(
            place=place,
            rounds=cnt,
            pct=round(cnt / total_rounds * 100, 1),
        )
        for place, cnt in counts.most_common(limit)
        if cnt > 0
    ]


def _aggregate_positions_by_map(unique_rows: list[DemoPlayerStat]) -> list[MapPositionsOut]:
    grouped: dict[str, list[DemoPlayerStat]] = defaultdict(list)
    for row in unique_rows:
        grouped[row.map_name].append(row)

    result: list[MapPositionsOut] = []
    for map_name, mrows in grouped.items():
        ct_rounds = 0
        t_rounds = 0
        ct_zones: Counter[str] = Counter()
        t_zones: Counter[str] = Counter()
        ct_places: Counter[str] = Counter()
        t_places: Counter[str] = Counter()

        for r in mrows:
            pos = r.positions or {}
            ct_rounds += int(pos.get("ct_rounds") or 0)
            t_rounds += int(pos.get("t_rounds") or 0)
            for k, v in (pos.get("ct_zones") or {}).items():
                ct_zones[str(k)] += int(v or 0)
            for k, v in (pos.get("t_zones") or {}).items():
                t_zones[str(k)] += int(v or 0)
            for k, v in (pos.get("ct_places") or {}).items():
                ct_places[str(k)] += int(v or 0)
            for k, v in (pos.get("t_places") or {}).items():
                t_places[str(k)] += int(v or 0)

        if ct_rounds == 0 and t_rounds == 0:
            continue
        result.append(
            MapPositionsOut(
                map_name=map_name,
                demos_count=len(mrows),
                ct_rounds=ct_rounds,
                t_rounds=t_rounds,
                ct_zones=_zone_shares(ct_zones, ct_rounds),
                t_zones=_zone_shares(t_zones, t_rounds),
                ct_top_places=_place_shares(ct_places, ct_rounds),
                t_top_places=_place_shares(t_places, t_rounds),
            )
        )
    result.sort(key=lambda m: (-m.demos_count, m.map_name))
    return result


def player_demo_profile(
    db: Session,
    user_id: int,
    player: Player,
    map_name: str | None = None,
) -> PlayerDemoStatsOut:
    """Возвращает агрегированную механику и CT/T-позиции игрока из общего пула демок."""
    # Ленивый бэкфил старых демок (выполняется 0 раз, когда все демки уже проиндексированы)
    backfill_unindexed_demos(db)

    if not player.steam_id_64:
        return PlayerDemoStatsOut(
            player_id=player.id,
            steam_id_64=None,
            map=map_name,
            demos_count=0,
        )

    raw_rows = demos_repo.list_stats_for_steam_id(db, player.steam_id_64, map_name=map_name)
    unique = _dedupe_by_fingerprint(raw_rows)

    own_pairs = demos_repo.list_own_demos_for_steam_id(
        db, user_id, player.steam_id_64, map_name=map_name, limit=10
    )
    own_demos = [
        OwnDemoBriefOut(
            demo_id=demo.id,
            filename=demo.filename,
            map_name=stat.map_name,
            score_ct=demo.score_ct,
            score_t=demo.score_t,
            kills=stat.kills,
            deaths=stat.deaths,
            adr=round(stat.damage / stat.rounds, 1) if stat.rounds > 0 else None,
            counter_strafe_pct=(
                round(stat.shots_counter_strafed / stat.shots_checked * 100, 1)
                if stat.shots_checked > 0
                else None
            ),
            created_at=demo.created_at,
        )
        for demo, stat in own_pairs
    ]

    if not unique:
        return PlayerDemoStatsOut(
            player_id=player.id,
            steam_id_64=player.steam_id_64,
            map=map_name,
            demos_count=0,
            own_demos=own_demos,
        )

    demos_count = len(unique)
    rounds_total = sum(r.rounds for r in unique)
    kills = sum(r.kills for r in unique)
    deaths = sum(r.deaths for r in unique)
    headshots = sum(r.headshots for r in unique)
    damage = sum(r.damage for r in unique)
    utility_damage = sum(r.utility_damage for r in unique)
    enemies_flashed = sum(r.enemies_flashed for r in unique)
    teammates_flashed = sum(r.teammates_flashed for r in unique)
    trade_kills = sum(r.trade_kills for r in unique)
    untraded_deaths = sum(r.untraded_deaths for r in unique)
    deaths_with_grenade = sum(r.deaths_with_grenade for r in unique)
    entry_kills = sum(r.entry_kills for r in unique)
    entry_deaths = sum(r.entry_deaths for r in unique)
    shots_checked = sum(r.shots_checked for r in unique)
    shots_counter_strafed = sum(r.shots_counter_strafed for r in unique)
    entry_total = entry_kills + entry_deaths

    return PlayerDemoStatsOut(
        player_id=player.id,
        steam_id_64=player.steam_id_64,
        map=map_name,
        demos_count=demos_count,
        rounds_total=rounds_total,
        counter_strafe_pct=(
            round(shots_counter_strafed / shots_checked * 100, 1) if shots_checked > 0 else None
        ),
        shots_checked=shots_checked,
        shots_counter_strafed=shots_counter_strafed,
        adr=round(damage / rounds_total, 1) if rounds_total > 0 else None,
        hs_pct=round(headshots / kills * 100, 1) if kills > 0 else None,
        trade_kills=trade_kills,
        untraded_deaths=untraded_deaths,
        untraded_death_pct=round(untraded_deaths / deaths * 100, 1) if deaths > 0 else None,
        deaths_with_grenade=deaths_with_grenade,
        deaths_with_grenade_per_match=round(deaths_with_grenade / demos_count, 2),
        utility_damage_per_match=round(utility_damage / demos_count, 1),
        utility_damage_per_round=(
            round(utility_damage / rounds_total, 2) if rounds_total > 0 else None
        ),
        enemies_flashed_per_match=round(enemies_flashed / demos_count, 1),
        teammates_flashed_per_match=round(teammates_flashed / demos_count, 1),
        entry_kills=entry_kills,
        entry_deaths=entry_deaths,
        entry_success_pct=round(entry_kills / entry_total * 100, 1) if entry_total > 0 else None,
        positions_by_map=_aggregate_positions_by_map(unique),
        own_demos=own_demos,
    )
