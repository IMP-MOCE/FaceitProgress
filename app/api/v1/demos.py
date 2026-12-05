from typing import Annotated

from fastapi import APIRouter, File, Path, Query, Response, UploadFile, status

from app.api.deps import CurrentUser, DbSession
from app.core.errors import NotFound
from app.models import Demo, User
from app.repositories import demos as demos_repo
from app.schemas.common import problem_responses
from app.schemas.demos import DemoDetailOut, DemoPage, DemoRoundReplayOut, DemoSummaryOut
from app.services import demos as demos_service

router = APIRouter(prefix="/demos", tags=["demos"])

DemoId = Annotated[int, Path(gt=0)]
RoundNum = Annotated[int, Path(ge=1, le=200)]


def _owned_demo(db: DbSession, user: User, demo_id: int) -> Demo:
    demo = demos_repo.get_owned(db, user.id, demo_id)
    if demo is None:
        raise NotFound("Демка не найдена")
    return demo


@router.get("", summary="Загруженные и разобранные демки", responses=problem_responses(401))
def list_demos(
    user: CurrentUser,
    db: DbSession,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> DemoPage:
    items, total = demos_repo.list_owned(db, user.id, limit, offset)
    return DemoPage(
        items=[demos_service.to_summary(d) for d in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    summary="Загрузить и разобрать CS2-демку (.dem / .dem.zst / .dem.gz)",
    responses=problem_responses(401, 422),
)
def upload_demo(
    user: CurrentUser,
    db: DbSession,
    response: Response,
    file: UploadFile = File(
        ..., description="Файл CS2-демки (.dem, .dem.zst или .dem.gz, до 450 МБ)"
    ),
) -> DemoSummaryOut:
    demo = demos_service.create_from_upload(db, user, file.filename or "match.dem", file.file)
    response.headers["Location"] = f"/api/v1/demos/{demo.id}"
    return demos_service.to_summary(demo)


@router.post(
    "/sample",
    status_code=status.HTTP_201_CREATED,
    summary="Создать тестовый разбор демки de_mirage для проверки 2D-радара и реплея",
    responses=problem_responses(401),
)
def create_sample_demo(user: CurrentUser, db: DbSession, response: Response) -> DemoSummaryOut:
    demo = demos_service.create_sample(db, user)
    response.headers["Location"] = f"/api/v1/demos/{demo.id}"
    return demos_service.to_summary(demo)


@router.get(
    "/{demo_id}",
    summary="Полный разбор демки: игроки, ошибки, хайлайты, heatmap и гранаты",
    responses=problem_responses(401, 404),
)
def get_demo(demo_id: DemoId, user: CurrentUser, db: DbSession) -> DemoDetailOut:
    return demos_service.to_detail(_owned_demo(db, user, demo_id), db=db, user_id=user.id)


@router.get(
    "/{demo_id}/rounds/{round_num}",
    summary="Кадры 2D-мини-реплея выбранного раунда",
    responses=problem_responses(401, 404),
)
def get_demo_round(
    demo_id: DemoId, round_num: RoundNum, user: CurrentUser, db: DbSession
) -> DemoRoundReplayOut:
    return demos_service.round_replay(_owned_demo(db, user, demo_id), round_num)


@router.delete(
    "/{demo_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Удалить разбор демки",
    responses=problem_responses(401, 404),
)
def delete_demo(demo_id: DemoId, user: CurrentUser, db: DbSession) -> Response:
    demos_service.delete(db, _owned_demo(db, user, demo_id))
    return Response(status_code=status.HTTP_204_NO_CONTENT)
