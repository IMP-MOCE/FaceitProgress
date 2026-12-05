"""Сервис разбора, хранения и выдачи CS2-демок (R4 + 2D-радар и мини-реплей)."""

from typing import BinaryIO

from sqlalchemy.orm import Session

from app.core.errors import NotFound
from app.models import Demo, User
from app.repositories import demos as demos_repo
from app.schemas.demos import DemoDetailOut, DemoRoundBrief, DemoRoundReplayOut, DemoSummaryOut
from app.services import demo_parser, demo_stats
from app.services.map_meta import radar_meta_dict


def to_summary(demo: Demo) -> DemoSummaryOut:
    return DemoSummaryOut.model_validate(demo)


def to_detail(demo: Demo, db: Session | None = None, user_id: int | None = None) -> DemoDetailOut:
    analysis = demo.analysis or {}
    rounds_raw = analysis.get("rounds") or []
    rounds_brief = [
        DemoRoundBrief(
            round_num=int(r.get("round_num", 0)),
            winner=str(r.get("winner", "?")),
            reason=str(r.get("reason", "end")),
            kills_count=int(r.get("kills_count", 0)),
            has_frames=bool(r.get("frames")),
        )
        for r in rounds_raw
    ]
    # Дополняем метаданные радара свежими параметрами (подложка, масштаб, нижний слой)
    # чтобы уже загруженные ранее демки тоже сразу получили реальную карту
    stored_radar = analysis.get("radar") or {}
    fresh_radar = radar_meta_dict(demo.map_name)
    merged_radar = {**stored_radar, **fresh_radar}

    raw_players = analysis.get("players") or []
    tracked_map: dict[str, int] = {}
    if db is not None and user_id is not None:
        sids = [str(p.get("steamid") or "") for p in raw_players]
        tracked_map = demos_repo.tracked_ids_by_steam(db, user_id, sids)
    players_out = [
        {**p, "tracked_player_id": tracked_map.get(str(p.get("steamid") or ""))}
        for p in raw_players
    ]

    return DemoDetailOut(
        **to_summary(demo).model_dump(),
        radar=merged_radar,
        players=players_out,
        episodes=analysis.get("episodes") or [],
        heatmap=analysis.get("heatmap") or [],
        grenades=analysis.get("grenades") or [],
        rounds=rounds_brief,
    )


def round_replay(demo: Demo, round_num: int) -> DemoRoundReplayOut:
    analysis = demo.analysis or {}
    for rnd in analysis.get("rounds") or []:
        if int(rnd.get("round_num", -1)) == round_num:
            return DemoRoundReplayOut(
                demo_id=demo.id,
                round_num=round_num,
                winner=str(rnd.get("winner", "?")),
                reason=str(rnd.get("reason", "end")),
                start_tick=int(rnd.get("start_tick", 0)),
                freeze_end_tick=int(rnd.get("freeze_end_tick", 0)),
                end_tick=int(rnd.get("end_tick", 0)),
                events=rnd.get("events") or [],
                grenades=rnd.get("grenades") or [],
                shots=rnd.get("shots") or [],
                effects=rnd.get("effects") or [],
                blinds=rnd.get("blinds") or [],
                frames=rnd.get("frames") or [],
            )
    raise NotFound(f"Раунд {round_num} не найден в демке")


def create_from_upload(db: Session, user: User, filename: str, stream: BinaryIO) -> Demo:
    clean_name = (filename or "match.dem").replace("\\", "/").split("/")[-1][:255]
    parsed, size_bytes = demo_parser.parse_demo_file(clean_name, stream)
    demo = Demo(
        user_id=user.id,
        filename=clean_name,
        map_name=parsed.map_name,
        match_fingerprint=parsed.match_fingerprint,
        status="ready",
        error_message=None,
        tick_rate=parsed.tick_rate,
        total_rounds=parsed.total_rounds,
        score_ct=parsed.score_ct,
        score_t=parsed.score_t,
        duration_seconds=parsed.duration_seconds,
        file_size_bytes=size_bytes,
        analysis=parsed.analysis,
    )
    db.add(demo)
    db.flush()
    demo_stats.index_demo_players(db, demo)
    db.commit()
    return demo


def create_sample(db: Session, user: User) -> Demo:
    parsed = demo_parser.build_sample_demo()
    demo = Demo(
        user_id=user.id,
        filename="[ТЕСТ] mirage_IMP-MOCE_vs_donk666.dem",
        map_name=parsed.map_name,
        match_fingerprint=parsed.match_fingerprint,
        status="ready",
        error_message=None,
        tick_rate=parsed.tick_rate,
        total_rounds=parsed.total_rounds,
        score_ct=parsed.score_ct,
        score_t=parsed.score_t,
        duration_seconds=parsed.duration_seconds,
        file_size_bytes=124_500_000,
        analysis=parsed.analysis,
    )
    db.add(demo)
    db.flush()
    demo_stats.index_demo_players(db, demo)
    db.commit()
    return demo


def delete(db: Session, demo: Demo) -> None:
    db.delete(demo)
    db.commit()
