from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Demo


def get_owned(db: Session, user_id: int, demo_id: int) -> Demo | None:
    return db.scalar(select(Demo).where(Demo.id == demo_id, Demo.user_id == user_id))


def list_owned(db: Session, user_id: int, limit: int, offset: int) -> tuple[list[Demo], int]:
    query = select(Demo).where(Demo.user_id == user_id)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    items = db.scalars(query.order_by(Demo.id.desc()).limit(limit).offset(offset)).all()
    return list(items), total
