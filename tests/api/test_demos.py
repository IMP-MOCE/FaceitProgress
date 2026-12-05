"""Тесты загрузки, разбора и 2D-реплея CS2-демок (R4: S15–S17)."""

from pathlib import Path

from fastapi.testclient import TestClient

from app.services.demo_parser import _extract_round_effects, _extract_round_shots
from app.services.map_meta import (
    MAPS,
    classify_macro_zone,
    format_place_name,
    is_lower_level,
    radar_meta_dict,
    world_to_radar,
)

DEMOS = "/api/v1/demos"
FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"


def test_sample_demo_lifecycle_and_round_replay(client: TestClient, user: dict[str, str]) -> None:
    created = client.post(f"{DEMOS}/sample", headers=user)
    assert created.status_code == 201, created.text
    summary = created.json()
    assert summary["map_name"] == "de_mirage"
    assert summary["status"] == "ready"
    assert summary["total_rounds"] == 22
    assert created.headers["Location"] == f"{DEMOS}/{summary['id']}"

    listed = client.get(DEMOS, headers=user).json()
    assert listed["total"] == 1
    assert listed["items"][0]["id"] == summary["id"]

    detail = client.get(f"{DEMOS}/{summary['id']}", headers=user).json()
    assert len(detail["players"]) == 10
    assert len(detail["episodes"]) >= 4
    assert len(detail["grenades"]) >= 5
    assert len(detail["heatmap"]) >= 5
    assert detail["radar"]["map_name"] == "de_mirage"
    assert detail["radar"]["image"] == "/assets/radars/de_mirage.png"
    assert detail["radar"]["scale"] == 5.0
    assert detail["rounds"][0]["has_frames"] is True

    replay = client.get(f"{DEMOS}/{summary['id']}/rounds/1", headers=user)
    assert replay.status_code == 200
    rbody = replay.json()
    assert rbody["round_num"] == 1
    assert len(rbody["frames"]) > 10
    assert len(rbody["events"]) >= 1
    assert len(rbody["shots"]) >= 5
    assert len(rbody["effects"]) >= 3
    assert len(rbody["blinds"]) >= 1
    assert any(ef["type"] == "smoke" for ef in rbody["effects"])
    assert any(ef["type"] == "molotov" for ef in rbody["effects"])
    assert any(ef["type"] == "flash" for ef in rbody["effects"])

    assert client.get(f"{DEMOS}/{summary['id']}/rounds/99", headers=user).status_code == 404

    deleted = client.delete(f"{DEMOS}/{summary['id']}", headers=user)
    assert deleted.status_code == 204
    assert client.get(f"{DEMOS}/{summary['id']}", headers=user).status_code == 404


def test_upload_rejects_unsupported_and_corrupted_files(
    client: TestClient, user: dict[str, str]
) -> None:
    cases = [
        ("notes.txt", b"hello"),
        ("empty.dem", b""),
        ("fake.dem", b"NOT_A_SOURCE2_DEMO_HEADER"),
        ("broken.dem.zst", b"invalid zstd payload"),
        ("broken.dem.gz", b"invalid gzip payload"),
    ]
    for filename, payload in cases:
        response = client.post(
            DEMOS,
            files={"file": (filename, payload, "application/octet-stream")},
            headers=user,
        )
        assert response.status_code == 422, filename


def test_other_users_demo_is_invisible(
    client: TestClient, user: dict[str, str], stranger: dict[str, str]
) -> None:
    demo_id = client.post(f"{DEMOS}/sample", headers=user).json()["id"]
    attempts = [
        client.get(f"{DEMOS}/{demo_id}", headers=stranger),
        client.get(f"{DEMOS}/{demo_id}/rounds/1", headers=stranger),
        client.delete(f"{DEMOS}/{demo_id}", headers=stranger),
    ]
    assert [r.status_code for r in attempts] == [404, 404, 404]
    assert client.get(DEMOS, headers=stranger).json()["total"] == 0


def test_world_to_radar_and_map_assets() -> None:
    uv = world_to_radar("de_mirage", -670.0, -847.0)
    assert uv is not None
    assert 0.45 <= uv[0] <= 0.55 and 0.45 <= uv[1] <= 0.55
    fallback = world_to_radar("de_custom_map", 0.0, 0.0)
    assert fallback == (0.5, 0.5)
    assert world_to_radar("de_mirage", None, 100.0) is None

    # Двухуровневые карты (Z-порог)
    assert is_lower_level("de_nuke", -600.0) is True
    assert is_lower_level("de_nuke", -100.0) is False
    assert is_lower_level("de_vertigo", 11500.0) is True
    assert is_lower_level("de_vertigo", 11800.0) is False
    assert is_lower_level("de_mirage", -500.0) is False

    # Все прописанные подложки радаров реально лежат в frontend/assets/radars/
    for name in MAPS:
        meta = radar_meta_dict(name)
        assert meta["image"]
        assert (FRONTEND_DIR / meta["image"].lstrip("/")).is_file(), meta["image"]
        if meta["lower_image"]:
            assert (FRONTEND_DIR / meta["lower_image"].lstrip("/")).is_file(), meta["lower_image"]


def test_extract_round_shots_and_effects_helpers() -> None:
    rounds = [
        {"round_num": 1, "start_tick": 100, "freeze_end_tick": 200, "end_tick": 2000},
        {"round_num": 2, "start_tick": 2200, "freeze_end_tick": 2300, "end_tick": 4000},
    ]
    sid_map = {"76561198000000001": 0}
    # Раунд 1: 2 импакта на одном тике (прострел) — остаётся самый дальний
    impacts = [
        {
            "tick": 328,
            "user_steamid": "76561198000000001",
            "user_X": -1000.0,
            "user_Y": -500.0,
            "user_team_num": 3,
            "x": -800.0,
            "y": -500.0,
        },
        {
            "tick": 328,
            "user_steamid": "76561198000000001",
            "user_X": -1000.0,
            "user_Y": -500.0,
            "user_team_num": 3,
            "x": -200.0,
            "y": -500.0,
        },
    ]
    # Раунд 2: нет bullet_impact → фолбэк на weapon_fire по yaw
    fires = [
        {
            "tick": 2428,
            "user_steamid": "76561198000000001",
            "user_X": -1000.0,
            "user_Y": -500.0,
            "user_yaw": 0.0,
            "user_team_num": 3,
            "weapon": "weapon_ak47",
        }
    ]
    shots = _extract_round_shots(rounds, impacts, fires, "de_mirage", 64, sid_map)
    assert len(shots[1]) == 1
    assert shots[1][0][0] == 2.0
    assert shots[1][0][3] > shots[1][0][1]
    assert len(shots[2]) == 1
    assert shots[2][0][0] == 2.0

    effects = _extract_round_effects(
        rounds,
        smoke_detonates=[{"tick": 328, "entityid": 42, "x": -1000.0, "y": -500.0, "z": -600.0}],
        smoke_expires=[{"tick": 1480, "entityid": 42, "x": -1000.0, "y": -500.0, "z": -600.0}],
        inferno_starts=[{"tick": 520, "entityid": 77, "x": -800.0, "y": -400.0, "z": 100.0}],
        inferno_expires=[],
        flash_detonates=[{"tick": 648, "entityid": 88, "x": -900.0, "y": -450.0, "z": 100.0}],
        he_detonates=[],
        map_name="de_nuke",
        tick_rate=64,
    )
    assert len(effects[1]) == 3
    smoke = next(e for e in effects[1] if e["type"] == "smoke")
    assert smoke["t"] == 2.0
    assert smoke["end_t"] == 20.0
    assert smoke["lvl"] == 1
    molly = next(e for e in effects[1] if e["type"] == "molotov")
    assert molly["end_t"] - molly["t"] == 7.0
    assert molly["lvl"] == 0


def test_crowd_pool_demo_stats_dedup_positions_and_study(
    client: TestClient, user: dict[str, str], stranger: dict[str, str]
) -> None:
    # 1. Добавляем игрока напрямую по SteamID64 (как из таблицы 10 игроков демки)
    me_resp = client.post("/api/v1/players", json={"query": "76561199545051966"}, headers=user)
    assert me_resp.status_code == 201, me_resp.text
    me = me_resp.json()
    assert me["nickname"] == "demo_player"
    assert me["steam_id_64"] == "76561199545051966"

    target = client.post("/api/v1/players", json={"query": "patchy_player"}, headers=user).json()
    assert target["steam_id_64"] == "76561198386265483"

    # Отмечаем demo_player как «мой профиль»
    assert (
        client.patch(f"/api/v1/players/{me['id']}", json={"is_me": True}, headers=user).status_code
        == 200
    )

    # 2. Другой пользователь загружает демку — общий пул сразу отдаёт метрики обоим игрокам
    stranger_demo = client.post(f"{DEMOS}/sample", headers=stranger)
    assert stranger_demo.status_code == 201

    ds = client.get(f"/api/v1/players/{me['id']}/demo-stats", headers=user).json()
    assert ds["demos_count"] == 1
    assert ds["counter_strafe_pct"] is not None and ds["counter_strafe_pct"] > 50
    assert ds["own_demos"] == []  # чужая демка приватна — ссылки нет
    assert len(ds["positions_by_map"]) == 1
    mp = ds["positions_by_map"][0]
    assert mp["map_name"] == "de_mirage"
    assert mp["ct_zones"][0]["zone"] == "A"
    assert mp["t_zones"][0]["zone"] == "Mid"

    # Фильтр по другой карте даёт 0 матчей
    empty_map = client.get(
        f"/api/v1/players/{me['id']}/demo-stats", params={"map": "de_inferno"}, headers=user
    ).json()
    assert empty_map["demos_count"] == 0

    # 3. Текущий пользователь загружает тот же матч → дедупликация по match_fingerprint
    own_demo_id = client.post(f"{DEMOS}/sample", headers=user).json()["id"]
    ds_after = client.get(f"/api/v1/players/{me['id']}/demo-stats", headers=user).json()
    assert ds_after["demos_count"] == 1
    assert len(ds_after["own_demos"]) == 1
    assert ds_after["own_demos"][0]["demo_id"] == own_demo_id

    # В таблице игроков демки подсвечивается tracked_player_id
    detail = client.get(f"{DEMOS}/{own_demo_id}", headers=user).json()
    tracked_by_sid = {p["steamid"]: p.get("tracked_player_id") for p in detail["players"]}
    assert tracked_by_sid["76561199545051966"] == me["id"]
    assert tracked_by_sid["76561198386265483"] == target["id"]

    # 4. Во вкладке «Учиться / vs Я» появляются Counter-Strafe % из демок и CT/T-позиции цели
    study = client.get(f"/api/v1/players/{target['id']}/study", headers=user).json()
    assert study["status"] == "ready"
    demo_keys = {r["key"] for r in study["comparison"] if r["category"] == "demo"}
    assert "counter_strafe_pct" in demo_keys
    assert len(study["target_positions"]) == 1
    assert study["target_positions"][0]["map_name"] == "de_mirage"


def test_place_formatting_and_macro_zone_classification() -> None:
    assert format_place_name("BombsiteA") == "A Site"
    assert format_place_name("SnipersNest") == "Window"
    assert format_place_name("PalaceAlley") == "Palace Alley"
    assert classify_macro_zone("de_mirage", "BombsiteA") == "A"
    assert classify_macro_zone("de_mirage", "Connector") == "Mid"
    assert classify_macro_zone("de_mirage", "Apartments") == "B"
    # Фолбэк по координатам, если navmesh-имя пустое
    assert classify_macro_zone("de_mirage", "", 0.54, 0.76) == "A"
    assert classify_macro_zone("de_mirage", "", 0.23, 0.28) == "B"
