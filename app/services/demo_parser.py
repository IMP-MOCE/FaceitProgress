"""Парсер CS2-демок (.dem / .dem.zst / .dem.gz) на demoparser2 + генератор тестовой демки.

Извлекает данные, которых нет в FACEIT API:
- counter-strafing %, trade kills / untraded deaths, смерти с гранатой в руках,
  ослеплённые враги vs тиммейты, точный урон гранатами;
- авто-эпизоды (хайлайты и ошибки) с раундом, временем и demo_gototick;
- heatmap киллов/смертей, траектории гранат и компактные кадры 2D-мини-реплея.
"""

from __future__ import annotations

import gzip
import hashlib
import logging
import math
import shutil
import tempfile
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO

import zstandard as zstd
from demoparser2 import DemoParser

from app.core.errors import InvalidInput
from app.services.map_meta import (
    classify_macro_zone,
    format_place_name,
    is_lower_level,
    is_spawn_place,
    nearest_callout_name,
    radar_meta_dict,
    world_to_radar,
)

logger = logging.getLogger("app.demo_parser")

SUPPORTED_EXTENSIONS = (".dem", ".dem.zst", ".dem.gz")
MAX_DEMO_UPLOAD_BYTES = 450 * 1024 * 1024
DEMO_MAGIC = b"PBDEMS2"
DEFAULT_TICK_RATE = 64
TRADE_WINDOW_SECONDS = 5.0
COUNTER_STRAFE_SPEED_LIMIT = 34.0
REPLAY_STEP_TICKS = 32  # ~0.5 с при 64 tick; браузер плавно интерполирует до 60 FPS
MAX_SHOTS_PER_ROUND = 600
SMOKE_DEFAULT_DURATION = 18.0
MOLOTOV_DEFAULT_DURATION = 7.0
FLASH_EFFECT_DURATION = 0.9
HE_EFFECT_DURATION = 0.8
SMOKE_RADIUS_UNITS = 144
MOLOTOV_RADIUS_UNITS = 125
FLASH_RADIUS_UNITS = 90
HE_RADIUS_UNITS = 110

_RIFLES_AND_PISTOLS = {
    "ak47",
    "m4a1",
    "m4a1_silencer",
    "awp",
    "galilar",
    "famas",
    "sg556",
    "aug",
    "ssg08",
    "deagle",
    "usp_silencer",
    "glock",
    "hkp2000",
    "p250",
    "fiveseven",
    "tec9",
    "cz75a",
}
_UTILITY_WEAPONS = {
    "hegrenade",
    "inferno",
    "molotov",
    "incgrenade",
    "flashbang",
    "smokegrenade",
    "decoy",
}
_HELD_NON_COMBAT = (
    "grenade",
    "flashbang",
    "molotov",
    "smoke",
    "decoy",
    "knife",
    "bayonet",
    "c4",
)


@dataclass(frozen=True)
class ParsedDemo:
    map_name: str
    tick_rate: int
    total_rounds: int
    score_ct: int
    score_t: int
    duration_seconds: int
    match_fingerprint: str
    analysis: dict[str, Any]


def compute_match_fingerprint(
    map_name: str, total_rounds: int, players: list[dict[str, Any]]
) -> str:
    """Устойчивый отпечаток матча для дедупликации одинаковых демок (.dem и .dem.zst)."""
    core = "|".join(
        f"{p.get('steamid', '')}:{p.get('kills', 0)}:{p.get('deaths', 0)}"
        for p in sorted(players, key=lambda x: str(x.get("steamid", "")))
        if p.get("steamid")
    )
    raw = f"{(map_name or 'unknown').lower()}|{total_rounds}|{core}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def _empty_positions() -> dict[str, Any]:
    return {
        "ct_rounds": 0,
        "t_rounds": 0,
        "ct_zones": {},
        "t_zones": {},
        "ct_places": {},
        "t_places": {},
    }


def _summarize_round_positions(
    map_name: str,
    player_count: int,
    samples_by_round: dict[int, dict[int, list[tuple[int, float, float, str]]]],
) -> list[dict[str, Any]]:
    """Считает привычные CT-позиции и T-направления по сэмплам (team, u, v, place) в раундах."""
    result = [_empty_positions() for _ in range(player_count)]
    for per_player in samples_by_round.values():
        for p_idx, samples in per_player.items():
            if not (0 <= p_idx < player_count) or not samples:
                continue
            teams = Counter(s[0] for s in samples if s[0] in (2, 3))
            if not teams:
                continue
            team = teams.most_common(1)[0][0]
            team_samples = [s for s in samples if s[0] == team]
            non_spawn = [s for s in team_samples if s[3] and not is_spawn_place(s[3])]
            chosen = non_spawn if non_spawn else team_samples

            zones = Counter(classify_macro_zone(map_name, s[3], s[1], s[2]) for s in chosen)
            places: Counter[str] = Counter()
            for _, u, v, raw_place in chosen:
                label = (
                    format_place_name(raw_place)
                    if (raw_place and not is_spawn_place(raw_place))
                    else (nearest_callout_name(map_name, u, v, include_spawns=False) or "")
                )
                if label:
                    places[label] += 1

            bucket = result[p_idx]
            side = "ct" if team == 3 else "t"
            bucket[f"{side}_rounds"] += 1
            if zones:
                top_zone = zones.most_common(1)[0][0]
                zmap: dict[str, int] = bucket[f"{side}_zones"]
                zmap[top_zone] = zmap.get(top_zone, 0) + 1
            if places:
                top_place = places.most_common(1)[0][0]
                pmap: dict[str, int] = bucket[f"{side}_places"]
                pmap[top_place] = pmap.get(top_place, 0) + 1
    return result


def infer_positions_from_frames(
    map_name: str, players: list[dict[str, Any]], rounds: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Восстанавливает CT/T-позиции из сохранённых кадров 2D-реплея (для бэкфила старых демок)."""
    samples_by_round: dict[int, dict[int, list[tuple[int, float, float, str]]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for rnd in rounds:
        rnum = int(rnd.get("round_num") or 0)
        for frame in rnd.get("frames") or []:
            t_s = float(frame.get("t") or 0.0)
            for row in frame.get("p") or []:
                if len(row) < 6:
                    continue
                p_idx, u, v, _yaw, hp, team = row[:6]
                if int(hp) <= 0 or team not in (2, 3):
                    continue
                if (team == 3 and 10.0 <= t_s <= 28.0) or (team == 2 and 8.0 <= t_s <= 26.0):
                    samples_by_round[rnum][int(p_idx)].append((int(team), float(u), float(v), ""))
    return _summarize_round_positions(map_name, len(players), samples_by_round)


def _clean_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    return None if (math.isnan(num) or math.isinf(num)) else num


def _clean_int(val: Any) -> int | None:
    num = _clean_float(val)
    return None if num is None else round(num)


def _clean_str(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, float) and math.isnan(val):
        return ""
    return str(val).strip()


def _team_label(num: Any) -> str:
    n = _clean_int(num)
    if n == 3:
        return "CT"
    if n == 2:
        return "T"
    return "?"


def _norm_weapon(raw: Any) -> str:
    text = _clean_str(raw).lower()
    for prefix in ("weapon_", "item_"):
        if text.startswith(prefix):
            text = text[len(prefix) :]
    return text


def _classify_grenade(raw: Any) -> str | None:
    text = _clean_str(raw).lower()
    if "smoke" in text:
        return "smoke"
    if "flash" in text:
        return "flash"
    if "molotov" in text or "incendiary" in text or "inferno" in text:
        return "molotov"
    if "he" in text:
        return "he"
    return None


def _safe_event(
    parser: DemoParser,
    name: str,
    *,
    player: list[str] | None = None,
    other: list[str] | None = None,
) -> list[dict[str, Any]]:
    try:
        df = parser.parse_event(name, player=player or [], other=other or [])
    except Exception:
        return []
    if df is None or len(df) == 0:
        return []
    records: list[dict[str, Any]] = df.to_dict("records")
    return records


def _extract_dem_to_path(filename: str, stream: BinaryIO, target_path: Path) -> int:
    lower = filename.lower()
    if not lower.endswith(SUPPORTED_EXTENSIONS):
        raise InvalidInput("Поддерживаются только файлы CS2-демок: .dem, .dem.zst, .dem.gz")

    raw_path = target_path.with_suffix(".upload")
    total = 0
    with raw_path.open("wb") as out:
        while chunk := stream.read(1024 * 1024):
            total += len(chunk)
            if total > MAX_DEMO_UPLOAD_BYTES:
                raise InvalidInput("Файл превышает предел 450 МБ")
            out.write(chunk)
    if total == 0:
        raise InvalidInput("Загружен пустой файл")

    try:
        if lower.endswith(".dem.zst"):
            dctx = zstd.ZstdDecompressor()
            with raw_path.open("rb") as src, target_path.open("wb") as dst:
                dctx.copy_stream(src, dst)
        elif lower.endswith(".dem.gz"):
            with gzip.open(raw_path, "rb") as src, target_path.open("wb") as dst:
                shutil.copyfileobj(src, dst)
        else:
            raw_path.replace(target_path)
    except Exception as exc:
        raise InvalidInput("Не удалось распаковать архив демки: файл повреждён") from exc
    finally:
        raw_path.unlink(missing_ok=True)

    with target_path.open("rb") as f:
        magic = f.read(len(DEMO_MAGIC))
    if magic != DEMO_MAGIC:
        raise InvalidInput(
            "Файл не похож на демку CS2 (Source 2, заголовок PBDEMS2). "
            "Демки CS:GO не поддерживаются"
        )
    return total


def _build_rounds(
    starts: list[dict[str, Any]],
    freezes: list[dict[str, Any]],
    ends: list[dict[str, Any]],
    deaths: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Выделяет соревновательные раунды, отбрасывая разминку."""
    if not ends:
        return []
    # После рестарта матча счётчик раундов может начаться заново — берём сегмент после последнего
    # длинного разрыва/рестарта, привязываясь к round_end
    ordered_ends = sorted(
        (e for e in ends if _clean_int(e.get("tick")) is not None),
        key=lambda e: int(e["tick"]),
    )
    ordered_starts = sorted(int(s["tick"]) for s in starts if _clean_int(s.get("tick")) is not None)
    ordered_freezes = sorted(
        int(f["tick"]) for f in freezes if _clean_int(f.get("tick")) is not None
    )

    rounds: list[dict[str, Any]] = []
    prev_end = 0
    for end_ev in ordered_ends:
        end_tick = int(end_ev["tick"])
        if end_tick <= prev_end:
            continue
        start_candidates = [t for t in ordered_starts if prev_end <= t < end_tick]
        start_tick = start_candidates[-1] if start_candidates else prev_end
        freeze_candidates = [t for t in ordered_freezes if start_tick <= t < end_tick]
        freeze_tick = freeze_candidates[0] if freeze_candidates else start_tick

        winner_raw = end_ev.get("winner")
        winner = (
            "CT"
            if str(winner_raw).upper() in {"3", "CT"}
            else "T"
            if str(winner_raw).upper() in {"2", "T"}
            else "?"
        )
        # Пропускаем пустые технические рестарты без победителя и без киллов
        has_kills = any(start_tick <= int(d.get("tick") or 0) <= end_tick for d in deaths)
        if winner == "?" and not has_kills:
            prev_end = end_tick
            continue

        rounds.append(
            {
                "round_num": len(rounds) + 1,
                "start_tick": start_tick,
                "freeze_end_tick": freeze_tick,
                "end_tick": end_tick,
                "winner": winner,
                "reason": _clean_str(end_ev.get("reason")) or "end",
            }
        )
        prev_end = end_tick
    return rounds


def _find_round(rounds: list[dict[str, Any]], tick: int) -> dict[str, Any] | None:
    for r in rounds:
        if r["start_tick"] <= tick <= r["end_tick"] + 320:
            return r
    return None


def _event_xyz(ev: dict[str, Any]) -> tuple[float | None, float | None, float | None]:
    x = _clean_float(ev.get("x") if ev.get("x") is not None else ev.get("X"))
    y = _clean_float(ev.get("y") if ev.get("y") is not None else ev.get("Y"))
    z = _clean_float(ev.get("z") if ev.get("z") is not None else ev.get("Z"))
    return x, y, z


def _event_entity_id(ev: dict[str, Any]) -> int | None:
    raw = ev.get("entityid") if ev.get("entityid") is not None else ev.get("entity_id")
    return _clean_int(raw)


def _extract_round_shots(
    rounds: list[dict[str, Any]],
    bullet_impacts: list[dict[str, Any]],
    fires: list[dict[str, Any]],
    map_name: str,
    tick_rate: int,
    steamid_to_idx: dict[str, int],
) -> dict[int, list[list[Any]]]:
    """Извлекает ориентировочные трассеры пуль по bullet_impact с фолбэком на weapon_fire."""
    # Дедупликация по (раунд, тик, игрок): для дробовика/прострелов оставляем самый дальний импакт
    best_per_tick: dict[tuple[int, int, str], tuple[float, list[Any]]] = {}
    rounds_with_impacts: set[int] = set()

    for ev in bullet_impacts:
        tick = _clean_int(ev.get("tick"))
        if tick is None:
            continue
        rnd = _find_round(rounds, tick)
        if rnd is None:
            continue
        sid = _clean_str(ev.get("user_steamid"))
        if not sid:
            continue
        t_s = round((tick - rnd["freeze_end_tick"]) / tick_rate, 2)
        if t_s < -0.5:
            continue
        u_pos = world_to_radar(
            map_name, _clean_float(ev.get("user_X")), _clean_float(ev.get("user_Y"))
        )
        imp_x, imp_y, _ = _event_xyz(ev)
        i_pos = world_to_radar(map_name, imp_x, imp_y)
        if u_pos is None or i_pos is None:
            continue
        dist = math.hypot(i_pos[0] - u_pos[0], i_pos[1] - u_pos[1])
        if dist < 0.004:
            continue
        rnum = rnd["round_num"]
        rounds_with_impacts.add(rnum)
        key = (rnum, tick, sid)
        prev = best_per_tick.get(key)
        if prev is None or dist > prev[0]:
            team_i = _clean_int(ev.get("user_team_num")) or 0
            p_idx = steamid_to_idx.get(sid, -1)
            best_per_tick[key] = (
                dist,
                [
                    t_s,
                    round(u_pos[0], 3),
                    round(u_pos[1], 3),
                    round(i_pos[0], 3),
                    round(i_pos[1], 3),
                    team_i,
                    p_idx,
                ],
            )

    shots_by_round: dict[int, list[list[Any]]] = defaultdict(list)
    for (rnum, _, _), (_, rec) in best_per_tick.items():
        shots_by_round[rnum].append(rec)

    # Фолбэк: если в раунде нет bullet_impact, строим короткий луч по weapon_fire + yaw
    for ev in fires:
        tick = _clean_int(ev.get("tick"))
        if tick is None:
            continue
        rnd = _find_round(rounds, tick)
        if rnd is None or rnd["round_num"] in rounds_with_impacts:
            continue
        weapon = _norm_weapon(ev.get("weapon") or ev.get("user_active_weapon_name"))
        if any(tok in weapon for tok in _HELD_NON_COMBAT):
            continue
        t_s = round((tick - rnd["freeze_end_tick"]) / tick_rate, 2)
        if t_s < -0.5:
            continue
        u_pos = world_to_radar(
            map_name, _clean_float(ev.get("user_X")), _clean_float(ev.get("user_Y"))
        )
        yaw = _clean_float(ev.get("user_yaw"))
        if u_pos is None or yaw is None:
            continue
        rad = math.radians(-yaw)
        ray_len = 0.14
        u2 = max(0.01, min(0.99, u_pos[0] + math.cos(rad) * ray_len))
        v2 = max(0.01, min(0.99, u_pos[1] + math.sin(rad) * ray_len))
        sid = _clean_str(ev.get("user_steamid"))
        team_i = _clean_int(ev.get("user_team_num")) or 0
        p_idx = steamid_to_idx.get(sid, -1)
        shots_by_round[rnd["round_num"]].append(
            [
                t_s,
                round(u_pos[0], 3),
                round(u_pos[1], 3),
                round(u2, 3),
                round(v2, 3),
                team_i,
                p_idx,
            ]
        )

    for rnum, slist in shots_by_round.items():
        slist.sort(key=lambda s: float(s[0]))
        if len(slist) > MAX_SHOTS_PER_ROUND:
            shots_by_round[rnum] = slist[:MAX_SHOTS_PER_ROUND]
    return shots_by_round


def _extract_round_effects(
    rounds: list[dict[str, Any]],
    smoke_detonates: list[dict[str, Any]],
    smoke_expires: list[dict[str, Any]],
    inferno_starts: list[dict[str, Any]],
    inferno_expires: list[dict[str, Any]],
    flash_detonates: list[dict[str, Any]],
    he_detonates: list[dict[str, Any]],
    map_name: str,
    tick_rate: int,
) -> dict[int, list[dict[str, Any]]]:
    """Собирает тайминги дымов, молотовых, флешек и HE для 2D-реплея."""
    effects_by_round: dict[int, list[dict[str, Any]]] = defaultdict(list)

    def _build_expire_map(events: list[dict[str, Any]]) -> dict[int, list[int]]:
        out: dict[int, list[int]] = defaultdict(list)
        for ev in events:
            eid = _event_entity_id(ev)
            tick = _clean_int(ev.get("tick"))
            if eid is not None and tick is not None:
                out[eid].append(tick)
        for ticks in out.values():
            ticks.sort()
        return out

    def _match_expire(
        expire_map: dict[int, list[int]], eid: int | None, start_tick: int, max_s: float
    ) -> int | None:
        if eid is None:
            return None
        limit = start_tick + int(max_s * tick_rate)
        for t in expire_map.get(eid, ()):
            if start_tick < t <= limit:
                return t
        return None

    smoke_exp_map = _build_expire_map(smoke_expires)
    inferno_exp_map = _build_expire_map(inferno_expires)

    def _append_effect(
        ev: dict[str, Any],
        etype: str,
        default_dur: float,
        radius_units: int,
        expire_map: dict[int, list[int]] | None = None,
        max_match_s: float = 0.0,
    ) -> None:
        tick = _clean_int(ev.get("tick"))
        if tick is None:
            return
        rnd = _find_round(rounds, tick)
        if rnd is None:
            return
        x, y, z = _event_xyz(ev)
        uv = world_to_radar(map_name, x, y)
        if uv is None:
            return
        t_start = max(0.0, round((tick - rnd["freeze_end_tick"]) / tick_rate, 2))
        end_tick = (
            _match_expire(expire_map, _event_entity_id(ev), tick, max_match_s)
            if expire_map is not None
            else None
        )
        if end_tick is not None:
            end_t = max(
                round(t_start + 1.0, 2),
                round((end_tick - rnd["freeze_end_tick"]) / tick_rate, 2),
            )
        else:
            end_t = round(t_start + default_dur, 2)
        effects_by_round[rnd["round_num"]].append(
            {
                "type": etype,
                "t": t_start,
                "end_t": end_t,
                "u": round(uv[0], 3),
                "v": round(uv[1], 3),
                "lvl": 1 if is_lower_level(map_name, z) else 0,
                "r_units": radius_units,
            }
        )

    for ev in smoke_detonates:
        _append_effect(
            ev,
            "smoke",
            SMOKE_DEFAULT_DURATION,
            SMOKE_RADIUS_UNITS,
            smoke_exp_map,
            25.0,
        )
    for ev in inferno_starts:
        _append_effect(
            ev,
            "molotov",
            MOLOTOV_DEFAULT_DURATION,
            MOLOTOV_RADIUS_UNITS,
            inferno_exp_map,
            12.0,
        )
    for ev in flash_detonates:
        _append_effect(ev, "flash", FLASH_EFFECT_DURATION, FLASH_RADIUS_UNITS)
    for ev in he_detonates:
        _append_effect(ev, "he", HE_EFFECT_DURATION, HE_RADIUS_UNITS)

    for elist in effects_by_round.values():
        elist.sort(key=lambda e: float(e["t"]))
    return effects_by_round


def parse_demo_file(filename: str, stream: BinaryIO) -> tuple[ParsedDemo, int]:
    """Распаковывает и полностью анализирует CS2-демку."""
    with tempfile.TemporaryDirectory(prefix="fp-demo-") as tmp:
        dem_path = Path(tmp) / "match.dem"
        upload_size = _extract_dem_to_path(filename, stream, dem_path)
        parsed = _analyze_dem_path(dem_path)
        return parsed, upload_size


def _analyze_dem_path(dem_path: Path) -> ParsedDemo:
    try:
        parser = DemoParser(str(dem_path))
        header = parser.parse_header() or {}
    except Exception as exc:
        raise InvalidInput(f"Не удалось прочитать заголовок демки CS2: {exc}") from exc

    map_name = _clean_str(header.get("map_name")) or "unknown"
    tick_rate = DEFAULT_TICK_RATE
    playback_ticks = _clean_int(header.get("playback_ticks")) or 0
    duration_seconds = round(playback_ticks / tick_rate) if playback_ticks > 0 else 0

    deaths = _safe_event(
        parser,
        "player_death",
        player=[
            "X",
            "Y",
            "yaw",
            "velocity_X",
            "velocity_Y",
            "active_weapon_name",
            "team_num",
        ],
    )
    hurts = _safe_event(parser, "player_hurt", player=["team_num"])
    blinds = _safe_event(parser, "player_blind", player=["team_num"])
    fires = _safe_event(
        parser,
        "weapon_fire",
        player=["X", "Y", "yaw", "team_num", "velocity_X", "velocity_Y", "active_weapon_name"],
    )
    bullet_impacts = _safe_event(parser, "bullet_impact", player=["X", "Y", "team_num"])
    smoke_detonates = _safe_event(parser, "smokegrenade_detonate")
    smoke_expires = _safe_event(parser, "smokegrenade_expired")
    inferno_starts = _safe_event(parser, "inferno_startburn")
    inferno_expires = _safe_event(parser, "inferno_expire")
    flash_detonates = _safe_event(parser, "flashbang_detonate")
    he_detonates = _safe_event(parser, "hegrenade_detonate")
    bomb_plants = _safe_event(parser, "bomb_planted")
    starts = _safe_event(parser, "round_start")
    freezes = _safe_event(parser, "round_freeze_end")
    ends = _safe_event(parser, "round_end")
    if not ends:
        ends = _safe_event(parser, "round_officially_ended")

    rounds = _build_rounds(starts, freezes, ends, deaths)
    total_rounds = len(rounds)
    score_ct = sum(1 for r in rounds if r["winner"] == "CT")
    score_t = sum(1 for r in rounds if r["winner"] == "T")

    # Инициализируем таблицу игроков из parse_player_info + событий
    players_map: dict[str, dict[str, Any]] = {}

    def ensure_player(steamid: str, name: str, team: str = "?") -> dict[str, Any]:
        entry = players_map.get(steamid)
        if entry is None:
            entry = {
                "steamid": steamid,
                "name": name or steamid,
                "team": team,
                "kills": 0,
                "deaths": 0,
                "assists": 0,
                "headshots": 0,
                "damage": 0,
                "utility_damage": 0,
                "flash_assists": 0,
                "enemies_flashed": 0,
                "teammates_flashed": 0,
                "trade_kills": 0,
                "untraded_deaths": 0,
                "deaths_with_grenade": 0,
                "deaths_flashed": 0,
                "entry_kills": 0,
                "entry_deaths": 0,
                "shots_checked": 0,
                "shots_counter_strafed": 0,
                "multi_kills": {"2k": 0, "3k": 0, "4k": 0, "5k": 0},
            }
            players_map[steamid] = entry
        else:
            if name and entry["name"] == steamid:
                entry["name"] = name
            if team in ("CT", "T") and entry["team"] == "?":
                entry["team"] = team
        return entry

    try:
        info_df = parser.parse_player_info()
        if info_df is not None and len(info_df) > 0:
            for row in info_df.to_dict("records"):
                sid = _clean_str(row.get("steamid"))
                if sid:
                    ensure_player(
                        sid, _clean_str(row.get("name")), _team_label(row.get("team_number"))
                    )
    except Exception as exc:
        logger.debug("parse_player_info skipped: %s", exc)

    # 1. Counter-strafing по выстрелам из винтовок и пистолетов
    min_round_tick = rounds[0]["start_tick"] if rounds else 0
    for ev in fires:
        tick = _clean_int(ev.get("tick"))
        if tick is None or tick < min_round_tick:
            continue
        weapon = _norm_weapon(ev.get("weapon") or ev.get("user_active_weapon_name"))
        if weapon not in _RIFLES_AND_PISTOLS:
            continue
        sid = _clean_str(ev.get("user_steamid"))
        if not sid:
            continue
        vx = _clean_float(ev.get("user_velocity_X"))
        vy = _clean_float(ev.get("user_velocity_Y"))
        if vx is None or vy is None:
            continue
        p = ensure_player(sid, _clean_str(ev.get("user_name")))
        p["shots_checked"] += 1
        if math.hypot(vx, vy) <= COUNTER_STRAFE_SPEED_LIMIT:
            p["shots_counter_strafed"] += 1

    # 2. Урон (общий и гранатами)
    for ev in hurts:
        tick = _clean_int(ev.get("tick"))
        if tick is None or tick < min_round_tick:
            continue
        att_sid = _clean_str(ev.get("attacker_steamid"))
        vic_sid = _clean_str(ev.get("user_steamid"))
        if not att_sid or att_sid == vic_sid:
            continue
        if _team_label(ev.get("attacker_team_num")) == _team_label(ev.get("user_team_num")):
            continue
        dmg = _clean_int(ev.get("dmg_health")) or 0
        if dmg <= 0:
            continue
        p = ensure_player(
            att_sid, _clean_str(ev.get("attacker_name")), _team_label(ev.get("attacker_team_num"))
        )
        p["damage"] += min(dmg, 100)
        if _norm_weapon(ev.get("weapon")) in _UTILITY_WEAPONS:
            p["utility_damage"] += min(dmg, 100)

    # 3. Ослепления (враги vs тиммейты) + эпизоды ослепления команды
    team_flashes_by_round: dict[tuple[int, str], int] = defaultdict(int)
    enemies_flashed_by_round: dict[tuple[int, str], int] = defaultdict(int)
    for ev in blinds:
        tick = _clean_int(ev.get("tick"))
        if tick is None or tick < min_round_tick:
            continue
        duration = _clean_float(ev.get("blind_duration")) or 0.0
        if duration < 1.0:
            continue
        att_sid = _clean_str(ev.get("attacker_steamid"))
        vic_sid = _clean_str(ev.get("user_steamid"))
        if not att_sid or att_sid == vic_sid:
            continue
        att_team = _team_label(ev.get("attacker_team_num"))
        vic_team = _team_label(ev.get("user_team_num"))
        p = ensure_player(att_sid, _clean_str(ev.get("attacker_name")), att_team)
        rnd = _find_round(rounds, tick)
        rnum = rnd["round_num"] if rnd else 0
        if att_team != "?" and att_team == vic_team:
            p["teammates_flashed"] += 1
            if rnum:
                team_flashes_by_round[(rnum, att_sid)] += 1
        else:
            p["enemies_flashed"] += 1
            if rnum:
                enemies_flashed_by_round[(rnum, att_sid)] += 1

    # 4. Киллы, смерти, трейды, хайлайты, ошибки и heatmap
    heatmap: list[dict[str, Any]] = []
    episodes: list[dict[str, Any]] = []
    kills_per_round: dict[int, list[dict[str, Any]]] = defaultdict(list)

    ordered_deaths = sorted(
        (d for d in deaths if (_clean_int(d.get("tick")) or 0) >= min_round_tick),
        key=lambda d: int(d["tick"]),
    )

    for ev in ordered_deaths:
        tick = int(ev["tick"])
        rnd = _find_round(rounds, tick)
        if rnd is None:
            continue
        rnum = rnd["round_num"]
        t_in_round = max(0, round((tick - rnd["freeze_end_tick"]) / tick_rate))
        att_sid = _clean_str(ev.get("attacker_steamid"))
        att_name = _clean_str(ev.get("attacker_name"))
        att_team = _team_label(ev.get("attacker_team_num"))
        vic_sid = _clean_str(ev.get("user_steamid"))
        vic_name = _clean_str(ev.get("user_name"))
        vic_team = _team_label(ev.get("user_team_num"))
        ass_sid = _clean_str(ev.get("assister_steamid"))
        ass_name = _clean_str(ev.get("assister_name"))
        weapon = _norm_weapon(ev.get("weapon"))
        hs = bool(ev.get("headshot"))
        assisted_flash = bool(ev.get("assistedflash"))
        held_weapon = _clean_str(ev.get("user_active_weapon_name")).lower()

        if att_sid and att_sid != vic_sid:
            kp = ensure_player(att_sid, att_name, att_team)
            kp["kills"] += 1
            if hs:
                kp["headshots"] += 1
        if vic_sid:
            vp = ensure_player(vic_sid, vic_name, vic_team)
            vp["deaths"] += 1
            if any(tok in held_weapon for tok in _HELD_NON_COMBAT):
                vp["deaths_with_grenade"] += 1
                vpos = world_to_radar(
                    map_name, _clean_float(ev.get("user_X")), _clean_float(ev.get("user_Y"))
                )
                episodes.append(
                    {
                        "id": f"ep-{len(episodes) + 1}",
                        "kind": "mistake",
                        "category": "grenade_death",
                        "round_num": rnum,
                        "tick": tick,
                        "time_in_round_s": t_in_round,
                        "player_steamid": vic_sid,
                        "player_name": vp["name"],
                        "title": (
                            f"Раунд {rnum}: смерть с неактивным оружием "
                            f"({held_weapon or 'граната'})"
                        ),
                        "explanation": (
                            f"Игрок погиб от {att_name or 'соперника'} ({weapon}), "
                            f"держа в руках {held_weapon or 'гранату'}."
                        ),
                        "action": (
                            "Проверить тайминг доставания гранаты и наличие укрытия перед броском."
                        ),
                        "console_cmd": f"demo_gototick {max(0, tick - 256)}",
                        "u": vpos[0] if vpos else None,
                        "v": vpos[1] if vpos else None,
                    }
                )
        if ass_sid and ass_sid != att_sid:
            ap = ensure_player(ass_sid, ass_name)
            ap["assists"] += 1
            if assisted_flash:
                ap["flash_assists"] += 1

        kpos = world_to_radar(
            map_name, _clean_float(ev.get("attacker_X")), _clean_float(ev.get("attacker_Y"))
        )
        vpos = world_to_radar(
            map_name, _clean_float(ev.get("user_X")), _clean_float(ev.get("user_Y"))
        )
        rec = {
            "round_num": rnum,
            "tick": tick,
            "t": t_in_round,
            "killer_steamid": att_sid,
            "killer_name": att_name,
            "killer_team": att_team,
            "victim_steamid": vic_sid,
            "victim_name": vic_name,
            "victim_team": vic_team,
            "weapon": weapon,
            "headshot": hs,
            "killer_u": kpos[0] if kpos else None,
            "killer_v": kpos[1] if kpos else None,
            "victim_u": vpos[0] if vpos else None,
            "victim_v": vpos[1] if vpos else None,
        }
        kills_per_round[rnum].append(rec)
        if kpos or vpos:
            heatmap.append(rec)

    # Анализ раундов: энтри, трейды, мультикиллы, хайлайты
    trade_ticks = int(TRADE_WINDOW_SECONDS * tick_rate)
    for rnd in rounds:
        rnum = rnd["round_num"]
        rkills = kills_per_round.get(rnum, [])
        if not rkills:
            continue
        # Первая дуэль раунда — энтри
        first = rkills[0]
        if first["killer_steamid"] in players_map:
            players_map[first["killer_steamid"]]["entry_kills"] += 1
        if first["victim_steamid"] in players_map:
            players_map[first["victim_steamid"]]["entry_deaths"] += 1

        # Трейды и untraded deaths
        for idx, ev in enumerate(rkills):
            killer_sid = ev["killer_steamid"]
            victim_sid = ev["victim_steamid"]
            if not killer_sid or not victim_sid:
                continue
            traded = False
            for nxt in rkills[idx + 1 :]:
                if nxt["tick"] - ev["tick"] > trade_ticks:
                    break
                if nxt["victim_steamid"] == killer_sid and nxt["killer_team"] == ev["victim_team"]:
                    traded = True
                    if nxt["killer_steamid"] in players_map:
                        players_map[nxt["killer_steamid"]]["trade_kills"] += 1
                    break
            if not traded and victim_sid in players_map:
                players_map[victim_sid]["untraded_deaths"] += 1

        # Мультикиллы за раунд → хайлайты
        by_killer: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for ev in rkills:
            if ev["killer_steamid"] and ev["killer_steamid"] != ev["victim_steamid"]:
                by_killer[ev["killer_steamid"]].append(ev)
        for sid, klist in by_killer.items():
            cnt = len(klist)
            if sid not in players_map:
                continue
            p = players_map[sid]
            if cnt == 2:
                p["multi_kills"]["2k"] += 1
            elif cnt == 3:
                p["multi_kills"]["3k"] += 1
            elif cnt == 4:
                p["multi_kills"]["4k"] += 1
            elif cnt >= 5:
                p["multi_kills"]["5k"] += 1
            if cnt >= 3:
                first_k = klist[0]
                episodes.append(
                    {
                        "id": f"ep-{len(episodes) + 1}",
                        "kind": "highlight",
                        "category": "multi_kill",
                        "round_num": rnum,
                        "tick": first_k["tick"],
                        "time_in_round_s": first_k["t"],
                        "player_steamid": sid,
                        "player_name": p["name"],
                        "title": f"Раунд {rnum}: {cnt}K от {p['name']} ({first_k['weapon']})",
                        "explanation": (
                            f"{p['name']} сделал {cnt} убийства в одном раунде, "
                            f"начав на {first_k['t']} с."
                        ),
                        "action": (
                            "Посмотреть позиционирование, выбор угла и перезарядки между дуэлями."
                        ),
                        "console_cmd": f"demo_gototick {max(0, first_k['tick'] - 256)}",
                        "u": first_k["killer_u"],
                        "v": first_k["killer_v"],
                    }
                )

        # Анти-эпизод: ослепил 2+ тиммейтов за раунд
        for (fr, sid), cnt in team_flashes_by_round.items():
            if fr == rnum and cnt >= 2 and sid in players_map:
                episodes.append(
                    {
                        "id": f"ep-{len(episodes) + 1}",
                        "kind": "mistake",
                        "category": "team_flash",
                        "round_num": rnum,
                        "tick": rnd["freeze_end_tick"] + 320,
                        "time_in_round_s": 5,
                        "player_steamid": sid,
                        "player_name": players_map[sid]["name"],
                        "title": f"Раунд {rnum}: ослеплено {cnt} тиммейта",
                        "explanation": (
                            f"Флешка {players_map[sid]['name']} ослепила {cnt} союзников на ≥ 1 с."
                        ),
                        "action": (
                            "Проверить траекторию флешки на 2D-радаре "
                            "и предупреждать команду голосом."
                        ),
                        "console_cmd": f"demo_gototick {rnd['freeze_end_tick']}",
                        "u": None,
                        "v": None,
                    }
                )

    # 5. Гранаты (траектории)
    grenades: list[dict[str, Any]] = []
    try:
        gdf = parser.parse_grenades()
        if gdf is not None and len(gdf) > 0:
            grouped: dict[int, list[dict[str, Any]]] = defaultdict(list)
            for row in gdf.to_dict("records"):
                eid = _clean_int(row.get("entity_id"))
                tick = _clean_int(row.get("tick"))
                if eid is None or tick is None or tick < min_round_tick:
                    continue
                grouped[eid].append(row)
            for pts in grouped.values():
                pts.sort(key=lambda r: int(r["tick"]))
                gtype = _classify_grenade(pts[0].get("grenade_type"))
                if gtype is None:
                    continue
                rnd = _find_round(rounds, int(pts[0]["tick"]))
                if rnd is None:
                    continue
                coords = []
                step = max(1, len(pts) // 8)
                sampled = pts[::step]
                if sampled[-1] is not pts[-1]:
                    sampled.append(pts[-1])
                for pt in sampled:
                    uv = world_to_radar(
                        map_name, _clean_float(pt.get("X")), _clean_float(pt.get("Y"))
                    )
                    if uv is not None:
                        coords.append([uv[0], uv[1]])
                if len(coords) < 2:
                    continue
                sid = _clean_str(pts[0].get("steamid"))
                pname = _clean_str(pts[0].get("name")) or (
                    players_map[sid]["name"] if sid in players_map else ""
                )
                team = players_map[sid]["team"] if sid in players_map else "?"
                grenades.append(
                    {
                        "round_num": rnd["round_num"],
                        "tick": int(pts[0]["tick"]),
                        "type": gtype,
                        "player_steamid": sid,
                        "player_name": pname,
                        "team": team,
                        "start_u": coords[0][0],
                        "start_v": coords[0][1],
                        "end_u": coords[-1][0],
                        "end_v": coords[-1][1],
                        "path": coords,
                    }
                )
    except Exception as exc:
        logger.debug("parse_grenades skipped: %s", exc)

    # 6. Финализируем таблицу игроков и индекс для 2D-реплея
    player_list = sorted(players_map.values(), key=lambda p: (p["team"], -p["kills"], p["name"]))
    steamid_to_idx = {p["steamid"]: idx for idx, p in enumerate(player_list)}
    for p in player_list:
        p["adr"] = round(p["damage"] / total_rounds, 1) if total_rounds > 0 else None
        p["hs_pct"] = round(p["headshots"] / p["kills"] * 100, 1) if p["kills"] > 0 else None
        p["counter_strafe_pct"] = (
            round(p["shots_counter_strafed"] / p["shots_checked"] * 100, 1)
            if p["shots_checked"] > 0
            else None
        )

    # 7. Кадры 2D-мини-реплея (каждые 32 тика ≈ 0.5 с) + трассеры, гранатные эффекты и ослепления
    shots_by_round = _extract_round_shots(
        rounds, bullet_impacts, fires, map_name, tick_rate, steamid_to_idx
    )
    effects_by_round = _extract_round_effects(
        rounds,
        smoke_detonates,
        smoke_expires,
        inferno_starts,
        inferno_expires,
        flash_detonates,
        he_detonates,
        map_name,
        tick_rate,
    )
    blinds_by_round: dict[int, list[list[Any]]] = defaultdict(list)
    for ev in blinds:
        tick = _clean_int(ev.get("tick"))
        if tick is None or tick < min_round_tick:
            continue
        duration = _clean_float(ev.get("blind_duration")) or 0.0
        if duration < 0.4:
            continue
        vic_sid = _clean_str(ev.get("user_steamid"))
        if vic_sid not in steamid_to_idx:
            continue
        rnd = _find_round(rounds, tick)
        if rnd is None:
            continue
        t_start = max(0.0, round((tick - rnd["freeze_end_tick"]) / tick_rate, 2))
        blinds_by_round[rnd["round_num"]].append(
            [steamid_to_idx[vic_sid], t_start, round(min(duration, 6.0), 2)]
        )

    plant_tick_by_round: dict[int, int] = {}
    for ev in bomb_plants:
        tick = _clean_int(ev.get("tick"))
        if tick is None:
            continue
        rnd = _find_round(rounds, tick)
        if rnd is not None and rnd["round_num"] not in plant_tick_by_round:
            plant_tick_by_round[rnd["round_num"]] = tick

    sample_ticks: list[int] = []
    tick_to_round_info: dict[int, tuple[int, float, int | None]] = {}
    for rnd in rounds:
        rnum = rnd["round_num"]
        plant_t = plant_tick_by_round.get(rnum)
        t = rnd["freeze_end_tick"]
        end_t = min(rnd["end_tick"], rnd["freeze_end_tick"] + 130 * tick_rate)
        while t <= end_t:
            sample_ticks.append(t)
            tick_to_round_info[t] = (rnum, (t - rnd["freeze_end_tick"]) / tick_rate, plant_t)
            t += REPLAY_STEP_TICKS

    frames_by_tick: dict[int, list[list[Any]]] = defaultdict(list)
    pos_samples_by_round: dict[int, dict[int, list[tuple[int, float, float, str]]]] = defaultdict(
        lambda: defaultdict(list)
    )
    if sample_ticks:
        tdf = None
        try:
            tdf = parser.parse_ticks(
                ["X", "Y", "Z", "yaw", "health", "is_alive", "team_num", "last_place_name"],
                ticks=sample_ticks,
            )
        except Exception as exc:
            logger.debug("parse_ticks with last_place_name failed, retrying without: %s", exc)
            try:
                tdf = parser.parse_ticks(
                    ["X", "Y", "Z", "yaw", "health", "is_alive", "team_num"],
                    ticks=sample_ticks,
                )
            except Exception as inner_exc:
                logger.debug("parse_ticks skipped: %s", inner_exc)

        if tdf is not None and len(tdf) > 0:
            for row in tdf.to_dict("records"):
                tick = _clean_int(row.get("tick"))
                sid = _clean_str(row.get("steamid"))
                if tick is None or sid not in steamid_to_idx:
                    continue
                uv = world_to_radar(
                    map_name, _clean_float(row.get("X")), _clean_float(row.get("Y"))
                )
                if uv is None:
                    continue
                alive = bool(row.get("is_alive"))
                hp = max(0, _clean_int(row.get("health")) or 0) if alive else 0
                yaw = _clean_int(row.get("yaw")) or 0
                team_i = _clean_int(row.get("team_num")) or 0
                lvl = 1 if is_lower_level(map_name, _clean_float(row.get("Z"))) else 0
                p_idx = steamid_to_idx[sid]
                frames_by_tick[tick].append(
                    [
                        p_idx,
                        round(uv[0], 3),
                        round(uv[1], 3),
                        yaw,
                        hp,
                        team_i,
                        lvl,
                    ]
                )
                # Собираем позиционирование до плента: CT-сетап (10–28 с) и T-направление (8–26 с)
                rinfo = tick_to_round_info.get(tick)
                if alive and hp > 0 and team_i in (2, 3) and rinfo is not None:
                    rnum, t_sec, plant_t = rinfo
                    if plant_t is not None and tick > plant_t:
                        continue
                    in_window = (team_i == 3 and 10.0 <= t_sec <= 28.0) or (
                        team_i == 2 and 8.0 <= t_sec <= 26.0
                    )
                    if in_window:
                        raw_place = _clean_str(row.get("last_place_name"))
                        pos_samples_by_round[rnum][p_idx].append((team_i, uv[0], uv[1], raw_place))

    pos_summaries = _summarize_round_positions(map_name, len(player_list), pos_samples_by_round)
    for p, pos in zip(player_list, pos_summaries, strict=False):
        p["positions"] = pos

    rounds_out: list[dict[str, Any]] = []
    for rnd in rounds:
        rnum = rnd["round_num"]
        rframes = []
        t = rnd["freeze_end_tick"]
        end_t = min(rnd["end_tick"], rnd["freeze_end_tick"] + 130 * tick_rate)
        while t <= end_t:
            frame_players = frames_by_tick.get(t)
            if frame_players:
                rframes.append(
                    {
                        "t": round((t - rnd["freeze_end_tick"]) / tick_rate, 1),
                        "tick": t,
                        "p": frame_players,
                    }
                )
            t += REPLAY_STEP_TICKS
        rkills = kills_per_round.get(rnum, [])
        rgrens = [g for g in grenades if g["round_num"] == rnum]
        rounds_out.append(
            {
                **rnd,
                "kills_count": len(rkills),
                "events": rkills,
                "grenades": rgrens,
                "shots": shots_by_round.get(rnum, []),
                "effects": effects_by_round.get(rnum, []),
                "blinds": blinds_by_round.get(rnum, []),
                "frames": rframes,
            }
        )

    episodes.sort(key=lambda e: (e["round_num"], e["tick"]))

    fingerprint = compute_match_fingerprint(map_name, total_rounds, player_list)

    return ParsedDemo(
        map_name=map_name,
        tick_rate=tick_rate,
        total_rounds=total_rounds,
        score_ct=score_ct,
        score_t=score_t,
        duration_seconds=duration_seconds,
        match_fingerprint=fingerprint,
        analysis={
            "radar": radar_meta_dict(map_name),
            "players": player_list,
            "episodes": episodes[:80],
            "heatmap": heatmap,
            "grenades": grenades[:400],
            "rounds": rounds_out,
        },
    )


def build_sample_demo() -> ParsedDemo:
    """Встроенная реалистичная демка de_mirage для мгновенного тест-драйва 2D-радара и реплея."""
    map_name = "de_mirage"
    players = [
        {
            "steamid": "76561199545051966",
            "name": "IMP-MOCE",
            "team": "CT",
            "kills": 21,
            "deaths": 15,
            "assists": 6,
            "headshots": 11,
            "damage": 1912,
            "adr": 86.9,
            "hs_pct": 52.4,
            "utility_damage": 168,
            "flash_assists": 3,
            "enemies_flashed": 14,
            "teammates_flashed": 2,
            "trade_kills": 5,
            "untraded_deaths": 7,
            "deaths_with_grenade": 2,
            "deaths_flashed": 3,
            "entry_kills": 4,
            "entry_deaths": 3,
            "shots_checked": 140,
            "shots_counter_strafed": 108,
            "counter_strafe_pct": 77.1,
            "multi_kills": {"2k": 3, "3k": 1, "4k": 0, "5k": 0},
        },
        {
            "steamid": "76561198000000002",
            "name": "Kira_CT",
            "team": "CT",
            "kills": 17,
            "deaths": 14,
            "assists": 5,
            "headshots": 8,
            "damage": 1620,
            "adr": 73.6,
            "hs_pct": 47.1,
            "utility_damage": 210,
            "flash_assists": 4,
            "enemies_flashed": 19,
            "teammates_flashed": 1,
            "trade_kills": 4,
            "untraded_deaths": 5,
            "deaths_with_grenade": 0,
            "deaths_flashed": 2,
            "entry_kills": 2,
            "entry_deaths": 2,
            "shots_checked": 122,
            "shots_counter_strafed": 98,
            "counter_strafe_pct": 80.3,
            "multi_kills": {"2k": 2, "3k": 0, "4k": 0, "5k": 0},
        },
        {
            "steamid": "76561198000000003",
            "name": "Vex_AWP",
            "team": "CT",
            "kills": 18,
            "deaths": 13,
            "assists": 2,
            "headshots": 4,
            "damage": 1690,
            "adr": 76.8,
            "hs_pct": 22.2,
            "utility_damage": 90,
            "flash_assists": 1,
            "enemies_flashed": 7,
            "teammates_flashed": 0,
            "trade_kills": 3,
            "untraded_deaths": 4,
            "deaths_with_grenade": 0,
            "deaths_flashed": 1,
            "entry_kills": 5,
            "entry_deaths": 2,
            "shots_checked": 64,
            "shots_counter_strafed": 56,
            "counter_strafe_pct": 87.5,
            "multi_kills": {"2k": 3, "3k": 1, "4k": 0, "5k": 0},
        },
        {
            "steamid": "76561198000000004",
            "name": "Niko_Anchor",
            "team": "CT",
            "kills": 14,
            "deaths": 16,
            "assists": 7,
            "headshots": 6,
            "damage": 1480,
            "adr": 67.3,
            "hs_pct": 42.9,
            "utility_damage": 240,
            "flash_assists": 5,
            "enemies_flashed": 22,
            "teammates_flashed": 1,
            "trade_kills": 3,
            "untraded_deaths": 6,
            "deaths_with_grenade": 1,
            "deaths_flashed": 2,
            "entry_kills": 1,
            "entry_deaths": 3,
            "shots_checked": 110,
            "shots_counter_strafed": 84,
            "counter_strafe_pct": 76.4,
            "multi_kills": {"2k": 1, "3k": 0, "4k": 0, "5k": 0},
        },
        {
            "steamid": "76561198000000005",
            "name": "Mirek_IGL",
            "team": "CT",
            "kills": 13,
            "deaths": 15,
            "assists": 8,
            "headshots": 5,
            "damage": 1390,
            "adr": 63.2,
            "hs_pct": 38.5,
            "utility_damage": 275,
            "flash_assists": 6,
            "enemies_flashed": 26,
            "teammates_flashed": 0,
            "trade_kills": 4,
            "untraded_deaths": 5,
            "deaths_with_grenade": 1,
            "deaths_flashed": 1,
            "entry_kills": 1,
            "entry_deaths": 2,
            "shots_checked": 105,
            "shots_counter_strafed": 86,
            "counter_strafe_pct": 81.9,
            "multi_kills": {"2k": 1, "3k": 0, "4k": 0, "5k": 0},
        },
        {
            "steamid": "76561198386265483",
            "name": "donk666",
            "team": "T",
            "kills": 27,
            "deaths": 14,
            "assists": 4,
            "headshots": 19,
            "damage": 2410,
            "adr": 109.5,
            "hs_pct": 70.4,
            "utility_damage": 195,
            "flash_assists": 2,
            "enemies_flashed": 16,
            "teammates_flashed": 0,
            "trade_kills": 6,
            "untraded_deaths": 3,
            "deaths_with_grenade": 0,
            "deaths_flashed": 1,
            "entry_kills": 7,
            "entry_deaths": 2,
            "shots_checked": 158,
            "shots_counter_strafed": 144,
            "counter_strafe_pct": 91.1,
            "multi_kills": {"2k": 4, "3k": 2, "4k": 1, "5k": 0},
        },
        {
            "steamid": "76561198000000007",
            "name": "Sh1ro_T",
            "team": "T",
            "kills": 16,
            "deaths": 16,
            "assists": 4,
            "headshots": 7,
            "damage": 1510,
            "adr": 68.6,
            "hs_pct": 43.8,
            "utility_damage": 140,
            "flash_assists": 2,
            "enemies_flashed": 11,
            "teammates_flashed": 1,
            "trade_kills": 3,
            "untraded_deaths": 6,
            "deaths_with_grenade": 0,
            "deaths_flashed": 2,
            "entry_kills": 2,
            "entry_deaths": 3,
            "shots_checked": 98,
            "shots_counter_strafed": 81,
            "counter_strafe_pct": 82.7,
            "multi_kills": {"2k": 2, "3k": 0, "4k": 0, "5k": 0},
        },
        {
            "steamid": "76561198000000008",
            "name": "Chopper_T",
            "team": "T",
            "kills": 12,
            "deaths": 18,
            "assists": 7,
            "headshots": 5,
            "damage": 1320,
            "adr": 60.0,
            "hs_pct": 41.7,
            "utility_damage": 230,
            "flash_assists": 5,
            "enemies_flashed": 24,
            "teammates_flashed": 1,
            "trade_kills": 2,
            "untraded_deaths": 8,
            "deaths_with_grenade": 1,
            "deaths_flashed": 2,
            "entry_kills": 1,
            "entry_deaths": 4,
            "shots_checked": 100,
            "shots_counter_strafed": 75,
            "counter_strafe_pct": 75.0,
            "multi_kills": {"2k": 1, "3k": 0, "4k": 0, "5k": 0},
        },
        {
            "steamid": "76561198000000009",
            "name": "Zont1x_T",
            "team": "T",
            "kills": 11,
            "deaths": 17,
            "assists": 5,
            "headshots": 6,
            "damage": 1290,
            "adr": 58.6,
            "hs_pct": 54.5,
            "utility_damage": 175,
            "flash_assists": 3,
            "enemies_flashed": 15,
            "teammates_flashed": 0,
            "trade_kills": 3,
            "untraded_deaths": 7,
            "deaths_with_grenade": 0,
            "deaths_flashed": 1,
            "entry_kills": 1,
            "entry_deaths": 3,
            "shots_checked": 92,
            "shots_counter_strafed": 74,
            "counter_strafe_pct": 80.4,
            "multi_kills": {"2k": 1, "3k": 0, "4k": 0, "5k": 0},
        },
        {
            "steamid": "76561198000000010",
            "name": "Magixx_T",
            "team": "T",
            "kills": 7,
            "deaths": 18,
            "assists": 6,
            "headshots": 3,
            "damage": 1040,
            "adr": 47.3,
            "hs_pct": 42.9,
            "utility_damage": 160,
            "flash_assists": 4,
            "enemies_flashed": 17,
            "teammates_flashed": 1,
            "trade_kills": 1,
            "untraded_deaths": 8,
            "deaths_with_grenade": 1,
            "deaths_flashed": 3,
            "entry_kills": 0,
            "entry_deaths": 2,
            "shots_checked": 88,
            "shots_counter_strafed": 65,
            "counter_strafe_pct": 73.9,
            "multi_kills": {"2k": 0, "3k": 0, "4k": 0, "5k": 0},
        },
    ]

    # Реалистичные траектории гранат на Mirage (смоки на A, смок в окно, поп-флешки, молотов)
    grenades = [
        {
            "round_num": 1,
            "tick": 14800,
            "type": "smoke",
            "player_steamid": "76561198386265483",
            "player_name": "donk666",
            "team": "T",
            "start_u": 0.84,
            "start_v": 0.41,
            "end_u": 0.37,
            "end_v": 0.45,
            "path": [[0.84, 0.41], [0.71, 0.42], [0.58, 0.43], [0.46, 0.44], [0.37, 0.45]],
        },
        {
            "round_num": 1,
            "tick": 15200,
            "type": "flash",
            "player_steamid": "76561198386265483",
            "player_name": "donk666",
            "team": "T",
            "start_u": 0.73,
            "start_v": 0.67,
            "end_u": 0.59,
            "end_v": 0.72,
            "path": [[0.73, 0.67], [0.68, 0.69], [0.63, 0.71], [0.59, 0.72]],
        },
        {
            "round_num": 1,
            "tick": 15400,
            "type": "smoke",
            "player_steamid": "76561198000000008",
            "player_name": "Chopper_T",
            "team": "T",
            "start_u": 0.80,
            "start_v": 0.65,
            "end_u": 0.48,
            "end_v": 0.71,
            "path": [[0.80, 0.65], [0.68, 0.68], [0.57, 0.70], [0.48, 0.71]],
        },
        {
            "round_num": 1,
            "tick": 15600,
            "type": "molotov",
            "player_steamid": "76561199545051966",
            "player_name": "IMP-MOCE",
            "team": "CT",
            "start_u": 0.52,
            "start_v": 0.79,
            "end_u": 0.71,
            "end_v": 0.69,
            "path": [[0.52, 0.79], [0.60, 0.75], [0.66, 0.72], [0.71, 0.69]],
        },
        {
            "round_num": 2,
            "tick": 29200,
            "type": "he",
            "player_steamid": "76561199545051966",
            "player_name": "IMP-MOCE",
            "team": "CT",
            "start_u": 0.43,
            "start_v": 0.61,
            "end_u": 0.54,
            "end_v": 0.49,
            "path": [[0.43, 0.61], [0.47, 0.56], [0.51, 0.52], [0.54, 0.49]],
        },
        {
            "round_num": 2,
            "tick": 29500,
            "type": "flash",
            "player_steamid": "76561198386265483",
            "player_name": "donk666",
            "team": "T",
            "start_u": 0.44,
            "start_v": 0.16,
            "end_u": 0.25,
            "end_v": 0.22,
            "path": [[0.44, 0.16], [0.37, 0.18], [0.31, 0.20], [0.25, 0.22]],
        },
        {
            "round_num": 2,
            "tick": 29800,
            "type": "smoke",
            "player_steamid": "76561198000000002",
            "player_name": "Kira_CT",
            "team": "CT",
            "start_u": 0.22,
            "start_v": 0.30,
            "end_u": 0.36,
            "end_v": 0.16,
            "path": [[0.22, 0.30], [0.28, 0.24], [0.32, 0.19], [0.36, 0.16]],
        },
        {
            "round_num": 3,
            "tick": 44100,
            "type": "flash",
            "player_steamid": "76561199545051966",
            "player_name": "IMP-MOCE",
            "team": "CT",
            "start_u": 0.50,
            "start_v": 0.80,
            "end_u": 0.66,
            "end_v": 0.72,
            "path": [[0.50, 0.80], [0.57, 0.77], [0.62, 0.74], [0.66, 0.72]],
        },
    ]

    r1_kills = [
        {
            "round_num": 1,
            "tick": 15800,
            "t": 18,
            "killer_steamid": "76561198386265483",
            "killer_name": "donk666",
            "killer_team": "T",
            "victim_steamid": "76561198000000005",
            "victim_name": "Mirek_IGL",
            "victim_team": "CT",
            "weapon": "ak47",
            "headshot": True,
            "killer_u": 0.66,
            "killer_v": 0.71,
            "victim_u": 0.55,
            "victim_v": 0.76,
        },
        {
            "round_num": 1,
            "tick": 16050,
            "t": 22,
            "killer_steamid": "76561198386265483",
            "killer_name": "donk666",
            "killer_team": "T",
            "victim_steamid": "76561199545051966",
            "victim_name": "IMP-MOCE",
            "victim_team": "CT",
            "weapon": "ak47",
            "headshot": True,
            "killer_u": 0.61,
            "killer_v": 0.74,
            "victim_u": 0.49,
            "victim_v": 0.78,
        },
        {
            "round_num": 1,
            "tick": 16300,
            "t": 26,
            "killer_steamid": "76561198386265483",
            "killer_name": "donk666",
            "killer_team": "T",
            "victim_steamid": "76561198000000003",
            "victim_name": "Vex_AWP",
            "victim_team": "CT",
            "weapon": "ak47",
            "headshot": True,
            "killer_u": 0.56,
            "killer_v": 0.77,
            "victim_u": 0.44,
            "victim_v": 0.64,
        },
    ]
    r2_kills = [
        {
            "round_num": 2,
            "tick": 30200,
            "t": 19,
            "killer_steamid": "76561199545051966",
            "killer_name": "IMP-MOCE",
            "killer_team": "CT",
            "victim_steamid": "76561198000000008",
            "victim_name": "Chopper_T",
            "victim_team": "T",
            "weapon": "m4a1_silencer",
            "headshot": True,
            "killer_u": 0.44,
            "killer_v": 0.60,
            "victim_u": 0.53,
            "victim_v": 0.48,
        },
        {
            "round_num": 2,
            "tick": 30520,
            "t": 24,
            "killer_steamid": "76561199545051966",
            "killer_name": "IMP-MOCE",
            "killer_team": "CT",
            "victim_steamid": "76561198000000009",
            "victim_name": "Zont1x_T",
            "victim_team": "T",
            "weapon": "m4a1_silencer",
            "headshot": False,
            "killer_u": 0.46,
            "killer_v": 0.55,
            "victim_u": 0.55,
            "victim_v": 0.44,
        },
        {
            "round_num": 2,
            "tick": 30900,
            "t": 30,
            "killer_steamid": "76561199545051966",
            "killer_name": "IMP-MOCE",
            "killer_team": "CT",
            "victim_steamid": "76561198386265483",
            "victim_name": "donk666",
            "victim_team": "T",
            "weapon": "m4a1_silencer",
            "headshot": True,
            "killer_u": 0.42,
            "killer_v": 0.51,
            "victim_u": 0.34,
            "victim_v": 0.25,
        },
    ]
    r3_kills = [
        {
            "round_num": 3,
            "tick": 44800,
            "t": 15,
            "killer_steamid": "76561198386265483",
            "killer_name": "donk666",
            "killer_team": "T",
            "victim_steamid": "76561199545051966",
            "victim_name": "IMP-MOCE",
            "victim_team": "CT",
            "weapon": "ak47",
            "headshot": True,
            "killer_u": 0.70,
            "killer_v": 0.69,
            "victim_u": 0.54,
            "victim_v": 0.78,
        },
        {
            "round_num": 3,
            "tick": 45100,
            "t": 20,
            "killer_steamid": "76561198000000002",
            "killer_name": "Kira_CT",
            "killer_team": "CT",
            "victim_steamid": "76561198386265483",
            "victim_name": "donk666",
            "victim_team": "T",
            "weapon": "m4a1_silencer",
            "headshot": True,
            "killer_u": 0.49,
            "killer_v": 0.74,
            "victim_u": 0.64,
            "victim_v": 0.73,
        },
    ]

    heatmap = [*r1_kills, *r2_kills, *r3_kills]

    episodes = [
        {
            "id": "ep-1",
            "kind": "highlight",
            "category": "multi_kill",
            "round_num": 1,
            "tick": 15800,
            "time_in_round_s": 18,
            "player_steamid": "76561198386265483",
            "player_name": "donk666",
            "title": "Раунд 1: 3K выход на A от donk666 (ak47)",
            "explanation": (
                "После смока в окно и поп-флешки на рампу donk666 забрал троих "
                "защитников A-сайта за 8 секунд с 100% HS."
            ),
            "action": (
                "Обратить внимание на паузу перед выходом под флешку "
                "и чистый counter-strafe на каждом пике."
            ),
            "console_cmd": "demo_gototick 15544",
            "u": 0.66,
            "v": 0.71,
        },
        {
            "id": "ep-2",
            "kind": "mistake",
            "category": "grenade_death",
            "round_num": 1,
            "tick": 16050,
            "time_in_round_s": 22,
            "player_steamid": "76561199545051966",
            "player_name": "IMP-MOCE",
            "title": "Раунд 1: смерть с молотовым в руках на A-сайте",
            "explanation": (
                "IMP-MOCE погиб от donk666 в открытой позиции, "
                "пытаясь откинуть ответный молотов без прикрытия."
            ),
            "action": (
                "Отходить за тикет/ящик перед выбором гранаты, "
                "если рампа уже под флешкой соперника."
            ),
            "console_cmd": "demo_gototick 15794",
            "u": 0.49,
            "v": 0.78,
        },
        {
            "id": "ep-3",
            "kind": "highlight",
            "category": "multi_kill",
            "round_num": 2,
            "tick": 30200,
            "time_in_round_s": 19,
            "player_steamid": "76561199545051966",
            "player_name": "IMP-MOCE",
            "title": "Раунд 2: 3K защита мида и ретейк от IMP-MOCE (m4a1_silencer)",
            "explanation": (
                "Грамотная HE в мид + два фрага из коннектора и закрытие фланга donk666 под B."
            ),
            "action": (
                "Закрепить тайминг HE в мид (14–16 с) и ротацию "
                "через шорт после первых двух фрагов."
            ),
            "console_cmd": "demo_gototick 29944",
            "u": 0.44,
            "v": 0.60,
        },
        {
            "id": "ep-4",
            "kind": "mistake",
            "category": "grenade_death",
            "round_num": 3,
            "tick": 44800,
            "time_in_round_s": 15,
            "player_steamid": "76561199545051966",
            "player_name": "IMP-MOCE",
            "title": "Раунд 3: ранняя смерть с флешкой в руках на A",
            "explanation": (
                "Повторный паттерн: попытка дать ответную флешку "
                "в тайминг быстрого выхода рампы (15 с)."
            ),
            "action": "Смещать тайминг флешки на 10–12 с либо играть от контакта с напарником.",
            "console_cmd": "demo_gototick 44544",
            "u": 0.54,
            "v": 0.78,
        },
    ]

    def _interp_round(
        rnum: int,
        winner: str,
        freeze_tick: int,
        end_tick: int,
        paths: list[tuple[int, int, list[tuple[float, float, float, int]]]],
        events: list[dict[str, Any]],
        *,
        shots: list[list[Any]] | None = None,
        effects: list[dict[str, Any]] | None = None,
        blinds_list: list[list[Any]] | None = None,
    ) -> dict[str, Any]:
        # paths: (player_idx, team_num, [(t_s, u, v, hp), ...])
        max_t = 32
        frames = []
        for step in range(max_t * 2 + 1):
            t_s = round(step * 0.5, 1)
            plist = []
            for p_idx, team_num, waypoints in paths:
                cur = waypoints[0]
                nxt = waypoints[-1]
                for i in range(len(waypoints) - 1):
                    if waypoints[i][0] <= t_s <= waypoints[i + 1][0]:
                        cur, nxt = waypoints[i], waypoints[i + 1]
                        break
                else:
                    if t_s >= waypoints[-1][0]:
                        cur = nxt = waypoints[-1]
                span = max(0.001, nxt[0] - cur[0])
                alpha = 0.0 if cur is nxt else max(0.0, min(1.0, (t_s - cur[0]) / span))
                u = round(cur[1] + (nxt[1] - cur[1]) * alpha, 3)
                v = round(cur[2] + (nxt[2] - cur[2]) * alpha, 3)
                dx = nxt[1] - cur[1]
                dy = cur[2] - nxt[2]
                yaw = (
                    round(math.degrees(math.atan2(dy, dx)))
                    if (dx or dy)
                    else (0 if team_num == 3 else 180)
                )
                hp = cur[3] if alpha < 0.99 else nxt[3]
                plist.append([p_idx, u, v, yaw, hp, team_num, 0])
            frames.append({"t": t_s, "tick": freeze_tick + int(t_s * 64), "p": plist})
        return {
            "round_num": rnum,
            "start_tick": freeze_tick - 640,
            "freeze_end_tick": freeze_tick,
            "end_tick": end_tick,
            "winner": winner,
            "reason": "elimination",
            "kills_count": len(events),
            "events": events,
            "grenades": [g for g in grenades if g["round_num"] == rnum],
            "shots": shots or [],
            "effects": effects or [],
            "blinds": blinds_list or [],
            "frames": frames,
        }

    rounds = [
        _interp_round(
            1,
            "T",
            14648,
            16700,
            [
                (0, 3, [(0, 0.28, 0.75, 100), (10, 0.50, 0.79, 100), (22, 0.49, 0.78, 0)]),
                (1, 3, [(0, 0.26, 0.72, 100), (12, 0.22, 0.28, 100), (26, 0.34, 0.52, 100)]),
                (
                    2,
                    3,
                    [
                        (0, 0.27, 0.73, 100),
                        (10, 0.38, 0.46, 100),
                        (20, 0.44, 0.64, 100),
                        (26, 0.44, 0.64, 0),
                    ],
                ),
                (3, 3, [(0, 0.25, 0.71, 100), (12, 0.20, 0.24, 100), (28, 0.32, 0.44, 100)]),
                (4, 3, [(0, 0.29, 0.76, 100), (10, 0.55, 0.76, 100), (18, 0.55, 0.76, 0)]),
                (
                    5,
                    2,
                    [
                        (0, 0.87, 0.38, 100),
                        (10, 0.75, 0.66, 100),
                        (18, 0.66, 0.71, 100),
                        (26, 0.56, 0.77, 100),
                    ],
                ),
                (6, 2, [(0, 0.88, 0.36, 100), (12, 0.73, 0.83, 100), (24, 0.62, 0.82, 100)]),
                (7, 2, [(0, 0.86, 0.39, 100), (12, 0.78, 0.65, 100), (24, 0.65, 0.73, 100)]),
                (8, 2, [(0, 0.89, 0.35, 100), (14, 0.56, 0.47, 100), (26, 0.48, 0.58, 100)]),
                (9, 2, [(0, 0.87, 0.37, 100), (14, 0.70, 0.84, 100), (26, 0.58, 0.80, 100)]),
            ],
            r1_kills,
            shots=[
                [17.4, 0.67, 0.71, 0.55, 0.76, 2, 5],
                [17.6, 0.66, 0.71, 0.55, 0.76, 2, 5],
                [17.8, 0.55, 0.76, 0.66, 0.71, 3, 4],
                [18.0, 0.66, 0.71, 0.55, 0.76, 2, 5],
                [21.4, 0.61, 0.74, 0.49, 0.78, 2, 5],
                [21.7, 0.61, 0.74, 0.49, 0.78, 2, 5],
                [22.0, 0.60, 0.74, 0.49, 0.78, 2, 5],
                [25.3, 0.56, 0.77, 0.44, 0.64, 2, 5],
                [25.6, 0.44, 0.64, 0.56, 0.77, 3, 2],
                [26.0, 0.56, 0.77, 0.44, 0.64, 2, 5],
            ],
            effects=[
                {
                    "type": "smoke",
                    "t": 11.5,
                    "end_t": 29.5,
                    "u": 0.43,
                    "v": 0.78,
                    "lvl": 0,
                    "r_units": 144,
                },
                {
                    "type": "smoke",
                    "t": 12.2,
                    "end_t": 30.2,
                    "u": 0.48,
                    "v": 0.67,
                    "lvl": 0,
                    "r_units": 144,
                },
                {
                    "type": "molotov",
                    "t": 15.0,
                    "end_t": 22.0,
                    "u": 0.55,
                    "v": 0.78,
                    "lvl": 0,
                    "r_units": 125,
                },
                {
                    "type": "flash",
                    "t": 16.5,
                    "end_t": 17.4,
                    "u": 0.62,
                    "v": 0.74,
                    "lvl": 0,
                    "r_units": 90,
                },
                {
                    "type": "flash",
                    "t": 20.4,
                    "end_t": 21.3,
                    "u": 0.57,
                    "v": 0.76,
                    "lvl": 0,
                    "r_units": 90,
                },
            ],
            blinds_list=[
                [4, 16.6, 2.4],
                [0, 20.5, 2.9],
            ],
        ),
        _interp_round(
            2,
            "CT",
            28984,
            31200,
            [
                (
                    0,
                    3,
                    [
                        (0, 0.28, 0.75, 100),
                        (10, 0.44, 0.60, 100),
                        (24, 0.46, 0.55, 100),
                        (30, 0.42, 0.51, 100),
                    ],
                ),
                (1, 3, [(0, 0.26, 0.72, 100), (12, 0.22, 0.29, 100), (28, 0.25, 0.24, 100)]),
                (2, 3, [(0, 0.27, 0.73, 100), (10, 0.37, 0.45, 100), (28, 0.38, 0.46, 100)]),
                (3, 3, [(0, 0.25, 0.71, 100), (12, 0.54, 0.78, 100), (28, 0.52, 0.76, 100)]),
                (4, 3, [(0, 0.29, 0.76, 100), (12, 0.20, 0.25, 100), (28, 0.22, 0.26, 100)]),
                (
                    5,
                    2,
                    [
                        (0, 0.87, 0.38, 100),
                        (14, 0.45, 0.16, 100),
                        (24, 0.34, 0.22, 100),
                        (30, 0.34, 0.25, 0),
                    ],
                ),
                (6, 2, [(0, 0.88, 0.36, 100), (14, 0.48, 0.18, 100), (28, 0.38, 0.20, 100)]),
                (7, 2, [(0, 0.86, 0.39, 100), (12, 0.55, 0.48, 100), (19, 0.53, 0.48, 0)]),
                (8, 2, [(0, 0.89, 0.35, 100), (14, 0.57, 0.45, 100), (24, 0.55, 0.44, 0)]),
                (9, 2, [(0, 0.87, 0.37, 100), (14, 0.68, 0.65, 100), (28, 0.66, 0.68, 100)]),
            ],
            r2_kills,
            shots=[
                [18.4, 0.45, 0.57, 0.53, 0.48, 3, 0],
                [18.7, 0.53, 0.48, 0.45, 0.57, 2, 7],
                [19.0, 0.45, 0.57, 0.53, 0.48, 3, 0],
                [23.5, 0.46, 0.55, 0.55, 0.44, 3, 0],
                [24.0, 0.46, 0.55, 0.55, 0.44, 3, 0],
                [29.4, 0.42, 0.51, 0.34, 0.25, 3, 0],
                [29.7, 0.34, 0.25, 0.42, 0.51, 2, 5],
                [30.0, 0.42, 0.51, 0.34, 0.25, 3, 0],
            ],
            effects=[
                {
                    "type": "smoke",
                    "t": 10.5,
                    "end_t": 28.5,
                    "u": 0.38,
                    "v": 0.46,
                    "lvl": 0,
                    "r_units": 144,
                },
                {
                    "type": "he",
                    "t": 15.2,
                    "end_t": 16.0,
                    "u": 0.53,
                    "v": 0.47,
                    "lvl": 0,
                    "r_units": 110,
                },
                {
                    "type": "flash",
                    "t": 17.8,
                    "end_t": 18.7,
                    "u": 0.49,
                    "v": 0.52,
                    "lvl": 0,
                    "r_units": 90,
                },
                {
                    "type": "molotov",
                    "t": 21.0,
                    "end_t": 28.0,
                    "u": 0.44,
                    "v": 0.16,
                    "lvl": 0,
                    "r_units": 125,
                },
            ],
            blinds_list=[
                [7, 17.9, 2.2],
                [8, 17.9, 1.5],
            ],
        ),
        _interp_round(
            3,
            "CT",
            43840,
            45600,
            [
                (0, 3, [(0, 0.28, 0.75, 100), (10, 0.54, 0.78, 100), (15, 0.54, 0.78, 0)]),
                (1, 3, [(0, 0.26, 0.72, 100), (12, 0.49, 0.74, 100), (22, 0.52, 0.73, 100)]),
                (2, 3, [(0, 0.27, 0.73, 100), (10, 0.38, 0.45, 100), (22, 0.44, 0.62, 100)]),
                (3, 3, [(0, 0.25, 0.71, 100), (12, 0.21, 0.26, 100), (24, 0.24, 0.28, 100)]),
                (4, 3, [(0, 0.29, 0.76, 100), (12, 0.45, 0.63, 100), (24, 0.50, 0.70, 100)]),
                (
                    5,
                    2,
                    [
                        (0, 0.87, 0.38, 100),
                        (10, 0.72, 0.68, 100),
                        (15, 0.70, 0.69, 100),
                        (20, 0.64, 0.73, 0),
                    ],
                ),
                (6, 2, [(0, 0.88, 0.36, 100), (12, 0.73, 0.83, 100), (24, 0.68, 0.82, 100)]),
                (7, 2, [(0, 0.86, 0.39, 100), (14, 0.56, 0.48, 100), (24, 0.52, 0.49, 100)]),
                (8, 2, [(0, 0.89, 0.35, 100), (14, 0.45, 0.17, 100), (24, 0.40, 0.19, 100)]),
                (9, 2, [(0, 0.87, 0.37, 100), (14, 0.78, 0.66, 100), (24, 0.74, 0.68, 100)]),
            ],
            r3_kills,
            shots=[
                [14.5, 0.70, 0.69, 0.54, 0.78, 2, 5],
                [14.8, 0.70, 0.69, 0.54, 0.78, 2, 5],
                [15.0, 0.70, 0.69, 0.54, 0.78, 2, 5],
                [19.5, 0.51, 0.73, 0.64, 0.73, 3, 1],
                [19.8, 0.64, 0.73, 0.51, 0.73, 2, 5],
                [20.0, 0.51, 0.73, 0.64, 0.73, 3, 1],
            ],
            effects=[
                {
                    "type": "flash",
                    "t": 13.8,
                    "end_t": 14.7,
                    "u": 0.64,
                    "v": 0.72,
                    "lvl": 0,
                    "r_units": 90,
                },
                {
                    "type": "smoke",
                    "t": 12.0,
                    "end_t": 30.0,
                    "u": 0.52,
                    "v": 0.67,
                    "lvl": 0,
                    "r_units": 144,
                },
            ],
            blinds_list=[
                [0, 13.9, 2.5],
            ],
        ),
    ]

    # Реалистичные CT/T позиции игроков на de_mirage для демо-разбора
    sample_positions = [
        # 0: IMP-MOCE (опорник A / коннектор, за T ходит Mid и A Ramp)
        {
            "ct_rounds": 12,
            "t_rounds": 10,
            "ct_zones": {"A": 7, "Mid": 4, "B": 1},
            "t_zones": {"Mid": 5, "A": 4, "B": 1},
            "ct_places": {"A Site": 5, "Connector": 4, "Stairs": 2, "B Site": 1},
            "t_places": {"Mid": 5, "A Ramp": 3, "Palace": 1, "B Apps": 1},
        },
        # 1: CT B-anchor
        {
            "ct_rounds": 12,
            "t_rounds": 10,
            "ct_zones": {"B": 9, "Mid": 2, "A": 1},
            "t_zones": {"B": 5, "Mid": 3, "A": 2},
            "ct_places": {"B Site": 7, "B Apps": 2, "Window": 2, "A Site": 1},
            "t_places": {"B Apps": 5, "Mid": 3, "Palace": 2},
        },
        # 2: CT Window/Mid
        {
            "ct_rounds": 12,
            "t_rounds": 10,
            "ct_zones": {"Mid": 9, "A": 2, "B": 1},
            "t_zones": {"Mid": 6, "A": 3, "B": 1},
            "ct_places": {"Window": 6, "Connector": 3, "A Site": 2, "B Site": 1},
            "t_places": {"Mid": 6, "A Ramp": 3, "B Apps": 1},
        },
        # 3: CT Short/B
        {
            "ct_rounds": 12,
            "t_rounds": 10,
            "ct_zones": {"B": 8, "Mid": 3, "A": 1},
            "t_zones": {"A": 5, "Mid": 3, "B": 2},
            "ct_places": {"B Site": 6, "Window": 3, "B Apps": 2, "A Site": 1},
            "t_places": {"Palace": 4, "Mid": 3, "B Apps": 2, "A Ramp": 1},
        },
        # 4: CT A-site
        {
            "ct_rounds": 12,
            "t_rounds": 10,
            "ct_zones": {"A": 9, "Mid": 3},
            "t_zones": {"A": 6, "Mid": 2, "B": 2},
            "ct_places": {"A Site": 7, "Connector": 3, "A Ramp": 2},
            "t_places": {"A Ramp": 5, "Mid": 2, "B Apps": 2, "Palace": 1},
        },
        # 5: donk666 (агрессивный рифлер: CT Mid/Connector, T A Ramp + Mid)
        {
            "ct_rounds": 10,
            "t_rounds": 12,
            "ct_zones": {"Mid": 6, "A": 3, "B": 1},
            "t_zones": {"A": 6, "Mid": 4, "B": 2},
            "ct_places": {"Connector": 4, "Window": 2, "A Site": 3, "B Site": 1},
            "t_places": {"A Ramp": 5, "Mid": 4, "B Apps": 2, "Palace": 1},
        },
        # 6..9: остальные игроки T
        {
            "ct_rounds": 10,
            "t_rounds": 12,
            "ct_zones": {"A": 7, "Mid": 2, "B": 1},
            "t_zones": {"A": 7, "Mid": 3, "B": 2},
            "ct_places": {"A Site": 6, "Connector": 2, "Palace": 1, "B Site": 1},
            "t_places": {"Palace": 6, "Mid": 3, "B Apps": 2, "A Ramp": 1},
        },
        {
            "ct_rounds": 10,
            "t_rounds": 12,
            "ct_zones": {"Mid": 7, "A": 2, "B": 1},
            "t_zones": {"Mid": 7, "A": 3, "B": 2},
            "ct_places": {"Window": 5, "Connector": 2, "A Site": 2, "B Site": 1},
            "t_places": {"Mid": 7, "A Ramp": 3, "B Apps": 2},
        },
        {
            "ct_rounds": 10,
            "t_rounds": 12,
            "ct_zones": {"B": 7, "Mid": 2, "A": 1},
            "t_zones": {"B": 7, "Mid": 3, "A": 2},
            "ct_places": {"B Site": 6, "Window": 2, "B Apps": 1, "A Site": 1},
            "t_places": {"B Apps": 7, "Mid": 3, "A Ramp": 2},
        },
        {
            "ct_rounds": 10,
            "t_rounds": 12,
            "ct_zones": {"B": 6, "A": 3, "Mid": 1},
            "t_zones": {"A": 6, "B": 4, "Mid": 2},
            "ct_places": {"B Site": 5, "A Site": 3, "B Apps": 1, "Connector": 1},
            "t_places": {"A Ramp": 4, "B Apps": 4, "Palace": 2, "Mid": 2},
        },
    ]
    for p, pos in zip(players, sample_positions, strict=False):
        p["positions"] = pos

    return ParsedDemo(
        map_name=map_name,
        tick_rate=64,
        total_rounds=22,
        score_ct=13,
        score_t=9,
        duration_seconds=2140,
        match_fingerprint=compute_match_fingerprint(map_name, 22, players),
        analysis={
            "radar": radar_meta_dict(map_name),
            "players": players,
            "episodes": episodes,
            "heatmap": heatmap,
            "grenades": grenades,
            "rounds": rounds,
        },
    )
