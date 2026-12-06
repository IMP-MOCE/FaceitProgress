"""Проверки загрузки демок с контролируемым результатом нативного декодера."""

import gzip
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import zstandard
from fastapi.testclient import TestClient

from app.services import demo_parser

DEMOS = "/api/v1/demos"
DEMO_BYTES = b"PBDEMS2\0fixture"
PLAYERS = {
    "Ada": ("76561198000000001", 3),
    "Boris": ("76561198000000002", 3),
    "Cora": ("76561198000000003", 3),
    "Dima": ("76561198000000004", 2),
    "Eva": ("76561198000000005", 2),
    "Fedor": ("76561198000000006", 2),
}


def participant(prefix: str, name: str) -> dict[str, Any]:
    steamid, team = PLAYERS[name]
    return {
        f"{prefix}_steamid": steamid,
        f"{prefix}_team_num": team,
        f"{prefix}_name": name,
        f"{prefix}_X": -670.0,
        f"{prefix}_Y": -847.0,
    }


def duel(tick: int, attacker: str, target: str) -> dict[str, Any]:
    return {"tick": tick, **participant("attacker", attacker), **participant("user", target)}


class Records(list[dict[str, Any]]):
    def to_dict(self, orient: str) -> list[dict[str, Any]]:
        assert orient == "records"
        return list(self)


class DecodedMatch:
    """Один сыгранный раунд и второй без убийств, с событиями для расчёта метрик."""

    def __init__(self, path: str, *, legacy: bool) -> None:
        if Path(path).read_bytes() != DEMO_BYTES:
            raise ValueError("corrupt demo packets")
        self.legacy = legacy

    def parse_header(self) -> dict[str, Any]:
        return {"map_name": "de_mirage", "playback_ticks": 3100}

    def parse_player_info(self) -> Records:
        return Records(
            {"steamid": steamid, "team_number": team, "name": name}
            for name, (steamid, team) in PLAYERS.items()
        )

    def parse_event(self, name: str, **_fields: list[str]) -> Records:
        ends = [{"tick": 1700, "winner": 3}, {"tick": 3100, "winner": 2}]
        if name == "round_end" and self.legacy:
            raise ValueError("round_end unavailable")
        events = {
            "round_start": [{"tick": 100}, {"tick": 2200}],
            "round_freeze_end": [{"tick": 200}, {"tick": 2300}],
            "round_end": ends,
            "round_officially_ended": ends,
            "player_death": [
                {**duel(900, "Dima", "Boris"), "weapon": "ak47"},
                {
                    **duel(964, "Ada", "Dima"),
                    **participant("assister", "Cora"),
                    "headshot": True,
                    "assistedflash": True,
                    "weapon": "weapon_m4a1",
                    "user_active_weapon_name": "weapon_smokegrenade",
                },
                {**duel(1028, "Ada", "Eva"), "weapon": "m4a1"},
                {**duel(1092, "Ada", "Fedor"), "weapon": "m4a1"},
            ],
            "player_hurt": [
                {**duel(700, "Ada", "Eva"), "dmg_health": 40, "weapon": "hegrenade"},
                {**duel(964, "Ada", "Dima"), "dmg_health": 100, "weapon": "m4a1"},
                {**duel(965, "Ada", "Cora"), "dmg_health": 10, "weapon": "m4a1"},
            ],
            "player_blind": [
                {**duel(650, "Ada", target), "blind_duration": 2.0}
                for target in ("Boris", "Cora", "Eva")
            ],
            "weapon_fire": [
                {
                    "tick": tick,
                    **participant("user", "Ada"),
                    "weapon": "weapon_m4a1",
                    "user_velocity_X": speed,
                    "user_velocity_Y": 0,
                    "user_yaw": 0,
                }
                for tick, speed in ((964, 15), (1028, 150))
            ],
            "smokegrenade_detonate": [{"tick": 550, "entityid": 7, "x": -670, "y": -847}],
            "smokegrenade_expired": [{"tick": 1500, "entityid": 7}],
            "hegrenade_detonate": [{"tick": 700, "x": -670, "y": -847}],
            "bomb_planted": [{"tick": 1224}],
        }
        return Records(events.get(name, []))

    def parse_grenades(self) -> Records:
        return Records(
            {
                "tick": tick,
                "X": x,
                "Y": -847,
                "entity_id": 7,
                "grenade_type": "smokegrenade",
                "steamid": PLAYERS["Ada"][0],
            }
            for tick, x in ((520, -800), (550, -670))
        )

    def parse_ticks(self, fields: list[str], *, ticks: list[int]) -> Records:
        if self.legacy and "last_place_name" in fields:
            raise ValueError("last_place_name unavailable")
        return Records(
            {
                "tick": tick,
                "steamid": PLAYERS["Ada"][0],
                "X": -670,
                "Y": -847,
                "Z": 0,
                "yaw": 90,
                "health": 100,
                "is_alive": True,
                "team_num": 3,
                **({"last_place_name": "BombsiteA"} if "last_place_name" in fields else {}),
            }
            for tick in (840, 1256)
            if tick in ticks
        )


@pytest.mark.parametrize(
    ("extension", "encode", "legacy"),
    [
        ("dem", bytes, False),
        ("dem.gz", gzip.compress, False),
        ("dem.zst", zstandard.ZstdCompressor().compress, True),
    ],
)
def test_upload_builds_player_analysis_and_round_replay(
    client: TestClient,
    user: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    extension: str,
    encode: Callable[[bytes], bytes],
    legacy: bool,
) -> None:
    monkeypatch.setattr(demo_parser, "DemoParser", lambda path: DecodedMatch(path, legacy=legacy))
    payload = encode(DEMO_BYTES)
    upload = client.post(DEMOS, headers=user, files={"file": (f"mirage.{extension}", payload)})
    assert upload.status_code == 201, upload.text
    summary = upload.json()
    assert summary["status"] == "ready"
    assert summary["map_name"] == "de_mirage"
    assert summary["file_size_bytes"] == len(payload)
    assert (summary["total_rounds"], summary["score_ct"], summary["score_t"]) == (2, 1, 1)

    url = upload.headers["Location"]
    detail = client.get(url, headers=user).json()
    players = {player["name"]: player for player in detail["players"]}
    ada = players["Ada"]
    assert (ada["kills"], ada["trade_kills"], ada["multi_kills"]["3k"]) == (3, 1, 1)
    assert (ada["adr"], ada["utility_damage"], ada["counter_strafe_pct"]) == (70, 40, 50)
    assert (ada["enemies_flashed"], ada["teammates_flashed"]) == (1, 2)
    assert ada["positions"]["ct_rounds"] == 1
    assert players["Cora"]["flash_assists"] == 1
    assert players["Dima"]["deaths_with_grenade"] == 1
    assert {episode["category"] for episode in detail["episodes"]} == {
        "multi_kill",
        "grenade_death",
        "team_flash",
    }

    round_one = client.get(f"{url}/rounds/1", headers=user).json()
    assert [frame["tick"] for frame in round_one["frames"]] == [840, 1256]
    assert len(round_one["events"]) == 4
    assert len(round_one["shots"]) == 2
    assert len(round_one["blinds"]) == 3
    assert [effect["type"] for effect in round_one["effects"]] == ["smoke", "he"]
    assert len(round_one["grenades"][0]["path"]) == 2
    round_two = client.get(f"{url}/rounds/2", headers=user).json()
    assert round_two["winner"] == "T" and round_two["events"] == []


def test_decoder_rejection_after_signature_check_does_not_save_demo(
    client: TestClient, user: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(demo_parser, "DemoParser", lambda path: DecodedMatch(path, legacy=False))

    upload = client.post(DEMOS, headers=user, files={"file": ("bad.dem", b"PBDEMS2\0corrupt")})

    assert upload.status_code == 422
    assert "corrupt demo packets" in upload.json()["detail"]
    assert client.get(DEMOS, headers=user).json()["total"] == 0
