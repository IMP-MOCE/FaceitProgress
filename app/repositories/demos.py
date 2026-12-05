from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.models import Demo, DemoPlayerStat, Player


def get_owned(db: Session, user_id: int, demo_id: int) -> Demo | None:
    return db.scalar(select(Demo).where(Demo.id == demo_id, Demo.user_id == user_id))


def list_owned(db: Session, user_id: int, limit: int, offset: int) -> tuple[list[Demo], int]:
    query = select(Demo).where(Demo.user_id == user_id)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    items = db.scalars(query.order_by(Demo.id.desc()).limit(limit).offset(offset)).all()
    return list(items), total


def replace_player_stats(db: Session, demo: Demo, rows: list[dict[str, Any]]) -> None:
    db.execute(delete(DemoPlayerStat).where(DemoPlayerStat.demo_id == demo.id))
    for row in rows:
        db.add(DemoPlayerStat(**row))


def list_stats_for_steam_id(
    db: Session, steam_id_64: str, map_name: str | None = None
) -> list[DemoPlayerStat]:
    """Все записи общего пула по steam_id_64 (новейшие первыми для дедупликации)."""
    query = select(DemoPlayerStat).where(DemoPlayerStat.steam_id_64 == steam_id_64)
    if map_name:
        query = query.where(DemoPlayerStat.map_name == map_name.lower())
    return list(db.scalars(query.order_by(DemoPlayerStat.id.desc())).all())


def list_own_demos_for_steam_id(
    db: Session, user_id: int, steam_id_64: str, map_name: str | None = None, limit: int = 10
) -> list[tuple[Demo, DemoPlayerStat]]:
    """Личные демки текущего пользователя с участием этого steam_id_64."""
    query = (
        select(Demo, DemoPlayerStat)
        .join(DemoPlayerStat, DemoPlayerStat.demo_id == Demo.id)
        .where(Demo.user_id == user_id, DemoPlayerStat.steam_id_64 == steam_id_64)
    )
    if map_name:
        query = query.where(DemoPlayerStat.map_name == map_name.lower())
    rows = db.execute(query.order_by(Demo.id.desc()).limit(limit)).all()
    return [(r[0], r[1]) for r in rows]


def tracked_ids_by_steam(db: Session, user_id: int, steam_ids: list[str]) -> dict[str, int]:
    """Сопоставляет steam_id_64 -> player.id среди отслеживаемых игроков пользователя."""
    clean = [s for s in steam_ids if s]
    if not clean:
        return {}
    rows = db.execute(
        select(Player.steam_id_64, Player.id).where(
            Player.user_id == user_id, Player.steam_id_64.in_(clean)
        )
    ).all()
    return {str(r[0]): int(r[1]) for r in rows if r[0]}


def list_unindexed_demos(db: Session) -> list[Demo]:
    """Готовые демки без записей в demo_player_stats (для авто-бэкфила старых загрузок)."""
    indexed = select(DemoPlayerStat.demo_id).distinct()
    return list(
        db.scalars(select(Demo).where(Demo.status == "ready", Demo.id.notin_(indexed))).all()
    )
