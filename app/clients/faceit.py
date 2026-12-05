"""Клиент FACEIT Data API v4.

Разбор сделан терпимым к пропускам: отсутствующее или нечисловое поле даёт None, а не 0.
История матчей загружается страницами по 100 (по умолчанию до 300 матчей для живого API),
а расширенный профиль стиля игры (энтри, клатчи, гранаты, флешки) — одним запросом /stats/cs2.
"""

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

import httpx

HISTORY_PAGE_SIZE = 100
HISTORY_LIMIT = 100
LIVE_HISTORY_LIMIT = 300
GAME_ID = "cs2"
_MAP_SLUG_RE = re.compile(r"[^a-z0-9_]+")


@dataclass(frozen=True)
class FaceitPlayer:
    faceit_id: str
    nickname: str
    country: str | None
    faceit_url: str | None
    elo: int | None
    skill_level: int | None
    steam_id_64: str | None = None


@dataclass(frozen=True)
class FaceitMatch:
    match_id: str
    finished_at: datetime
    map: str | None
    won: bool | None
    kills: int | None
    deaths: int | None
    assists: int | None = None
    headshots: int | None = None
    headshots_pct: float | None = None
    damage: int | None = None
    rounds: int | None = None
    adr: float | None = None
    kr_ratio: float | None = None
    mvps: int | None = None
    double_kills: int | None = None
    triple_kills: int | None = None
    quadro_kills: int | None = None
    penta_kills: int | None = None
    score: str | None = None


@dataclass(frozen=True)
class MatchHistory:
    matches: list[FaceitMatch]
    # True - получена вся история игрока (матчей меньше лимита страницы)
    reached_end: bool


class FaceitPlayerNotFoundError(Exception):
    pass


class FaceitUnavailableError(Exception):
    pass


class FaceitClient(Protocol):
    def find_player(self, nickname: str) -> FaceitPlayer: ...

    def find_player_by_steam_id(self, steam_id_64: str) -> FaceitPlayer: ...

    def get_player(self, faceit_id: str) -> FaceitPlayer: ...

    def get_match_history(self, faceit_id: str, limit: int | None = None) -> MatchHistory: ...

    def get_extended_stats(self, faceit_id: str) -> dict[str, Any] | None: ...


def _to_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(str(value).strip())
    except ValueError:
        return None


def _to_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(str(value).strip().replace(",", "."))
    except ValueError:
        return None


def _rate_to_pct(value: Any) -> float | None:
    """FACEIT отдаёт доли вроде Entry Success Rate в виде 0..1 (например 0.64 → 64.0%)."""
    num = _to_float(value)
    if num is None:
        return None
    pct = num * 100.0 if num <= 1.0 else num
    return round(pct, 1)


def _to_won(value: Any) -> bool | None:
    raw = str(value).strip().lower() if value is not None else ""
    if raw in {"1", "win", "true"}:
        return True
    if raw in {"0", "loss", "lose", "false"}:
        return False
    return None


def _to_datetime(value: Any) -> datetime | None:
    stamp = _to_int(value)
    if stamp is not None:
        # FACEIT отдаёт время то в секундах, то в миллисекундах
        if stamp > 10**11:
            stamp //= 1000
        return datetime.fromtimestamp(stamp, tz=UTC)
    if isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
            return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)
        except ValueError:
            return None
    return None


def _normalize_map_label(label: str | None) -> str | None:
    if not label:
        return None
    slug = _MAP_SLUG_RE.sub("", label.strip().lower())
    if not slug:
        return None
    return slug if slug.startswith(("de_", "cs_")) else f"de_{slug}"


def parse_player(data: dict[str, Any]) -> FaceitPlayer:
    cs2 = (data.get("games") or {}).get(GAME_ID) or {}
    url = data.get("faceit_url")
    raw_steam = data.get("steam_id_64") or cs2.get("game_player_id")
    steam_id_64 = str(raw_steam).strip() if raw_steam not in (None, "") else None
    return FaceitPlayer(
        faceit_id=str(data["player_id"]),
        nickname=str(data["nickname"]),
        country=data.get("country"),
        faceit_url=url.replace("{lang}", "en") if isinstance(url, str) else None,
        elo=_to_int(cs2.get("faceit_elo")),
        skill_level=_to_int(cs2.get("skill_level")),
        steam_id_64=steam_id_64,
    )


def parse_match(stats: dict[str, Any]) -> FaceitMatch | None:
    match_id = stats.get("Match Id")
    finished_at = _to_datetime(stats.get("Match Finished At") or stats.get("Updated At"))
    # Без идентификатора и времени завершения матч нельзя ни дедуплицировать, ни упорядочить
    if not match_id or finished_at is None:
        return None
    score_raw = stats.get("Score")
    score = str(score_raw).strip() if score_raw not in (None, "") else None
    return FaceitMatch(
        match_id=str(match_id),
        finished_at=finished_at,
        map=stats.get("Map") or None,
        won=_to_won(stats.get("Result")),
        kills=_to_int(stats.get("Kills")),
        deaths=_to_int(stats.get("Deaths")),
        assists=_to_int(stats.get("Assists")),
        headshots=_to_int(stats.get("Headshots")),
        headshots_pct=_to_float(stats.get("Headshots %")),
        damage=_to_int(stats.get("Damage")),
        rounds=_to_int(stats.get("Rounds")),
        adr=_to_float(stats.get("ADR")),
        kr_ratio=_to_float(stats.get("K/R Ratio")),
        mvps=_to_int(stats.get("MVPs")),
        double_kills=_to_int(stats.get("Double Kills")),
        triple_kills=_to_int(stats.get("Triple Kills")),
        quadro_kills=_to_int(stats.get("Quadro Kills")),
        penta_kills=_to_int(stats.get("Penta Kills")),
        score=score,
    )


def _parse_style_block(raw: dict[str, Any]) -> dict[str, Any]:
    """Нормализует блок статистики из lifetime или map-сегмента /players/{id}/stats/cs2."""
    recent_raw = raw.get("Recent Results")
    recent_results: list[str] | None = None
    if isinstance(recent_raw, list):
        recent_results = [str(x) for x in recent_raw if str(x) in {"0", "1"}]

    return {
        "matches": _to_int(raw.get("Matches")),
        "wins": _to_int(raw.get("Wins")),
        "win_rate": _to_float(raw.get("Win Rate %")),
        "kd": _to_float(raw.get("Average K/D Ratio")),
        "kr": _to_float(raw.get("Average K/R Ratio")),
        "adr": _to_float(raw.get("ADR")),
        "hs_pct": _to_float(raw.get("Average Headshots %")),
        "entry_rate": _rate_to_pct(raw.get("Entry Rate")),
        "entry_success": _rate_to_pct(raw.get("Entry Success Rate")),
        "entry_wins": _to_int(raw.get("Total Entry Wins")),
        "entry_count": _to_int(raw.get("Total Entry Count")),
        "clutch_1v1_rate": _rate_to_pct(raw.get("1v1 Win Rate")),
        "clutch_1v1_wins": _to_int(raw.get("Total 1v1 Wins")),
        "clutch_1v1_count": _to_int(raw.get("Total 1v1 Count")),
        "clutch_1v2_rate": _rate_to_pct(raw.get("1v2 Win Rate")),
        "clutch_1v2_wins": _to_int(raw.get("Total 1v2 Wins")),
        "clutch_1v2_count": _to_int(raw.get("Total 1v2 Count")),
        "flashes_per_round": _to_float(raw.get("Flashes per Round")),
        "flash_success": _rate_to_pct(raw.get("Flash Success Rate")),
        "enemies_flashed_per_round": _to_float(raw.get("Enemies Flashed per Round")),
        "utility_per_round": _to_float(raw.get("Utility Usage per Round")),
        "utility_damage_per_round": _to_float(raw.get("Utility Damage per Round")),
        "utility_success": _rate_to_pct(raw.get("Utility Success Rate")),
        "sniper_kill_rate": _rate_to_pct(raw.get("Sniper Kill Rate")),
        "current_win_streak": _to_int(raw.get("Current Win Streak")),
        "longest_win_streak": _to_int(raw.get("Longest Win Streak")),
        "recent_results": recent_results,
    }


def parse_extended_stats(data: dict[str, Any]) -> dict[str, Any] | None:
    lifetime_raw = data.get("lifetime")
    if not isinstance(lifetime_raw, dict) or not lifetime_raw:
        return None
    maps: dict[str, dict[str, Any]] = {}
    for seg in data.get("segments") or []:
        if not isinstance(seg, dict):
            continue
        if seg.get("type") != "Map" or seg.get("mode") not in (None, "5v5"):
            continue
        key = _normalize_map_label(seg.get("label"))
        stats = seg.get("stats")
        if key and isinstance(stats, dict):
            maps[key] = _parse_style_block(stats)
    return {"lifetime": _parse_style_block(lifetime_raw), "maps": maps}


class HttpFaceitClient:
    def __init__(
        self,
        api_key: str,
        base_url: str,
        timeout: float = 10.0,
        history_limit: int = LIVE_HISTORY_LIMIT,
    ) -> None:
        self._history_limit = history_limit
        self._client = httpx.Client(
            base_url=base_url,
            timeout=timeout,
            headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"},
        )

    def _get(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        try:
            response = self._client.get(path, params=params)
        except httpx.HTTPError as exc:
            # В текст исключения не попадают заголовки, а значит и ключ API
            raise FaceitUnavailableError(type(exc).__name__) from exc
        if response.status_code == 404:
            raise FaceitPlayerNotFoundError(path)
        if response.status_code >= 400:
            raise FaceitUnavailableError(f"FACEIT responded {response.status_code}")
        payload: dict[str, Any] = response.json()
        return payload

    def find_player(self, nickname: str) -> FaceitPlayer:
        return parse_player(self._get("/players", {"nickname": nickname}))

    def find_player_by_steam_id(self, steam_id_64: str) -> FaceitPlayer:
        return parse_player(self._get("/players", {"game": GAME_ID, "game_player_id": steam_id_64}))

    def get_player(self, faceit_id: str) -> FaceitPlayer:
        # По id, а не по нику: ник на FACEIT можно сменить
        return parse_player(self._get(f"/players/{faceit_id}", {}))

    def get_match_history(self, faceit_id: str, limit: int | None = None) -> MatchHistory:
        target = self._history_limit if limit is None else limit
        matches: list[FaceitMatch] = []
        seen: set[str] = set()
        offset = 0
        reached_end = False

        while offset < target:
            page_size = min(HISTORY_PAGE_SIZE, target - offset)
            payload = self._get(
                f"/players/{faceit_id}/games/{GAME_ID}/stats",
                {"offset": offset, "limit": page_size},
            )
            items = payload.get("items") or []
            for item in items:
                parsed = parse_match(item.get("stats") or {})
                if parsed is not None and parsed.match_id not in seen:
                    seen.add(parsed.match_id)
                    matches.append(parsed)
            if len(items) < page_size:
                reached_end = True
                break
            offset += page_size

        return MatchHistory(matches=matches, reached_end=reached_end)

    def get_extended_stats(self, faceit_id: str) -> dict[str, Any] | None:
        try:
            payload = self._get(f"/players/{faceit_id}/stats/{GAME_ID}", {})
        except FaceitPlayerNotFoundError:
            return None
        return parse_extended_stats(payload)
