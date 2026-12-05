"""Сравнение выборок, статистика по картам, сводка (S07–S10) и обучение у игрока (study)"""

from collections.abc import Sequence
from datetime import datetime
from fractions import Fraction
from typing import Literal

from sqlalchemy.orm import Session

from app.models import Match, Player, User
from app.repositories import matches as matches_repo
from app.repositories import players as players_repo
from app.schemas.analytics import (
    CompareOut,
    GroupOut,
    InsightOut,
    InsightsOut,
    MapsOut,
    MapStatsOut,
    MatchBrief,
    MetricChange,
    StudyGap,
    StudyMetricRow,
    StudyOut,
    StudyPlayerBrief,
)
from app.schemas.players import StyleStatsOut
from app.services import demo_stats as demo_stats_service
from app.services import metrics, rules
from app.services.stats import metric_value

MAP_COMPARE_DEFAULT_SIZE = 10
TOP_STUDY_MATCHES = 5
MAX_STUDY_GAPS = 4


def _group_out(group: rules.Group) -> GroupOut:
    return GroupOut(
        matches_count=len(group.matches),
        period_from=group.period_from,
        period_to=group.period_to,
        win_rate=metric_value("win_rate", metrics.win_rate(group.matches)),
        kd=metric_value("kd", metrics.kill_death(group.matches)),
        adr=metric_value("adr", metrics.adr(group.matches)),
        hs_pct=metric_value("hs_pct", metrics.hs_pct(group.matches)),
        kr_ratio=metric_value("kr_ratio", metrics.kr_ratio(group.matches)),
        match_ids=[m.faceit_match_id for m in group.matches],
    )


def _change(split: rules.Split, metric: metrics.AnyMetric) -> MetricChange:
    before = metrics.compute(metric, split.previous.matches)
    after = metrics.compute(metric, split.recent.matches)
    complete = split.recent.complete(metric) and split.previous.complete(metric)
    unit: Literal["pp", "ratio", "number"]
    if metric in ("win_rate", "hs_pct"):
        unit = "pp"
    elif metric == "adr":
        unit = "number"
    else:
        unit = "ratio"
    digits = 1 if metric == "adr" else 2
    return MetricChange(
        change=metrics.rounded(metrics.change(before, after), digits),
        unit=unit,
        complete=complete,
    )


def compare(
    db: Session, player: Player, map_name: str | None, window: int | None = None
) -> CompareOut:
    """Последние N матчей против предыдущих N; фильтр карты - до разбиения (S07, крит. 4).

    Для всех карт по умолчанию 20/20 (40 матчей). Для отдельной карты по умолчанию 10/10 (20),
    чтобы сравнение работало на реальной истории без требования 40 игр на одной карте.
    """
    group_size = (
        window
        if window is not None
        else (MAP_COMPARE_DEFAULT_SIZE if map_name else rules.GROUP_SIZE)
    )
    required = 2 * group_size
    recent, available = matches_repo.list_filtered(db, player.id, map_name=map_name, limit=required)
    split = rules.split_groups(recent, group_size=group_size)
    if split is None:
        context = f" на карте {map_name}" if map_name else ""
        return CompareOut(
            player_id=player.id,
            formula_version=metrics.FORMULA_VERSION,
            map=map_name,
            group_size=group_size,
            status="insufficient_data",
            message=(
                f"Для сравнения {group_size}/{group_size} нужно {required} матчей{context}, "
                f"доступно {available}. Обычный обзор остаётся доступен"
            ),
            required=required,
            available=available,
            recent=None,
            previous=None,
            win_rate=None,
            kd=None,
            adr=None,
            hs_pct=None,
            kr_ratio=None,
        )
    return CompareOut(
        player_id=player.id,
        formula_version=metrics.FORMULA_VERSION,
        map=map_name,
        group_size=group_size,
        status="ready",
        message=None,
        required=required,
        available=available,
        recent=_group_out(split.recent),
        previous=_group_out(split.previous),
        win_rate=_change(split, "win_rate"),
        kd=_change(split, "kd"),
        adr=_change(split, "adr"),
        hs_pct=_change(split, "hs_pct"),
        kr_ratio=_change(split, "kr_ratio"),
    )


def maps(
    db: Session, player: Player, date_from: datetime | None, date_to: datetime | None
) -> MapsOut:
    history, total = matches_repo.list_filtered(db, player.id, date_from=date_from, date_to=date_to)
    summaries = rules.by_map(history)
    return MapsOut(
        player_id=player.id,
        matches_total=total,
        min_matches=rules.MAP_MIN_MATCHES,
        unknown_map_matches=sum(1 for m in history if not m.map),
        items=[
            MapStatsOut(
                map=s.map,
                matches=len(s.matches),
                win_rate=metric_value("win_rate", metrics.win_rate(s.matches)),
                kd=metric_value("kd", metrics.kill_death(s.matches)),
                adr=metric_value("adr", metrics.adr(s.matches)),
                hs_pct=metric_value("hs_pct", metrics.hs_pct(s.matches)),
                kr_ratio=metric_value("kr_ratio", metrics.kr_ratio(s.matches)),
                enough_data=s.enough_data,
            )
            for s in summaries
        ],
    )


def _as_float(value: Fraction | None) -> float | None:
    return None if value is None else metrics.rounded(float(value))


def _brief(source: Sequence[rules.RuleMatch | Match]) -> list[MatchBrief]:
    return [
        MatchBrief(
            faceit_match_id=m.faceit_match_id,
            finished_at=m.finished_at,
            map=m.map,
            won=m.won,
            kills=m.kills,
            deaths=m.deaths,
            assists=getattr(m, "assists", None),
            adr=getattr(m, "adr", None),
            headshots_pct=getattr(m, "headshots_pct", None),
            kr_ratio=getattr(m, "kr_ratio", None),
            mvps=getattr(m, "mvps", None),
            double_kills=getattr(m, "double_kills", None),
            triple_kills=getattr(m, "triple_kills", None),
            quadro_kills=getattr(m, "quadro_kills", None),
            penta_kills=getattr(m, "penta_kills", None),
            score=getattr(m, "score", None),
        )
        for m in source
    ]


def _insight_out(insight: rules.Insight) -> InsightOut:
    change = None
    if insight.before is not None and insight.after is not None:
        change = metrics.rounded(float(insight.after - insight.before))
    return InsightOut(
        rule_id=insight.rule_id,
        metric=insight.metric,
        map=insight.map,
        title=insight.title,
        limitation=insight.limitation,
        action=insight.action,
        before=_as_float(insight.before),
        after=_as_float(insight.after),
        change=change,
        unit="pp" if insight.metric == "win_rate" else "ratio",
        period_from=insight.period_from,
        period_to=insight.period_to,
        sample_size=insight.sample_size,
        review_match_ids=list(insight.review_match_ids),
        evidence=_brief(insight.evidence),
    )


def insights(db: Session, player: Player) -> InsightsOut:
    """Не более трёх наблюдений по каталогу правил; без сигнала - честное сообщение"""
    history, _ = matches_repo.list_filtered(db, player.id)
    result = rules.evaluate(history)
    return InsightsOut(
        player_id=player.id,
        rules_version=rules.RULES_VERSION,
        status=result.status,
        message=result.message,
        items=[_insight_out(i) for i in result.items],
    )


def _style_for(player: Player, map_name: str | None) -> StyleStatsOut | None:
    ext = player.extended_stats
    if not isinstance(ext, dict):
        return None
    if map_name:
        maps_dict = ext.get("maps")
        if isinstance(maps_dict, dict) and isinstance(maps_dict.get(map_name), dict):
            return StyleStatsOut.model_validate(maps_dict[map_name])
        return None
    lifetime = ext.get("lifetime")
    if isinstance(lifetime, dict):
        return StyleStatsOut.model_validate(lifetime)
    return None


def _top_matches(items: Sequence[Match], count: int = TOP_STUDY_MATCHES) -> list[MatchBrief]:
    """Лучшие матчи игрока для разбора: сначала победы с высоким ADR и K/R."""

    def score_key(m: Match) -> tuple[int, float, float, int]:
        won_score = 1 if m.won is True else 0
        adr_val = m.adr if m.adr is not None else -1.0
        kd_val = (
            (m.kills / m.deaths)
            if (m.kills is not None and m.deaths is not None and m.deaths > 0)
            else float(m.kills or 0)
        )
        kills_val = m.kills or 0
        return (won_score, adr_val, kd_val, kills_val)

    ranked = sorted(items, key=score_key, reverse=True)
    return _brief(ranked[:count])


def _player_brief(player: Player, matches_count: int) -> StudyPlayerBrief:
    return StudyPlayerBrief(
        id=player.id,
        nickname=player.nickname,
        elo=player.elo,
        skill_level=player.skill_level,
        faceit_url=player.faceit_url,
        matches_count=matches_count,
    )


def _diff(my_val: float | None, target_val: float | None, digits: int = 2) -> float | None:
    if my_val is None or target_val is None:
        return None
    return round(target_val - my_val, digits)


def _format_ru(val: float, digits: int) -> str:
    return f"{val:.{digits}f}".replace(".", ",")


def study(db: Session, user: User, target: Player, map_name: str | None = None) -> StudyOut:
    """Сравнение «Мой профиль vs отслеживаемый игрок» + лучшие матчи для разбора."""
    target_all, target_total = matches_repo.list_filtered(db, target.id, map_name=map_name)
    target_recent = target_all[: metrics.OVERVIEW_SIZE]
    target_style = _style_for(target, map_name)
    top = _top_matches(target_all)
    target_brief = _player_brief(target, target_total)
    target_demo = demo_stats_service.player_demo_profile(db, user.id, target, map_name=map_name)

    me = players_repo.get_me(db, user.id)
    if me is None:
        return StudyOut(
            status="no_my_profile",
            message=(
                "Отметьте свой профиль кнопкой «Это мой профиль», чтобы сравнивать показатели "
                "с этим игроком. Ниже уже доступны его стиль игры и лучшие матчи для разбора."
            ),
            map=map_name,
            me=None,
            target=target_brief,
            my_style=None,
            target_style=target_style,
            target_positions=target_demo.positions_by_map,
            comparison=[],
            gaps=[],
            top_matches=top,
        )

    if me.id == target.id:
        return StudyOut(
            status="same_player",
            message=(
                "Это ваш основной профиль. Откройте любого другого отслеживаемого игрока "
                "(например, про-игрока или соперника выше по ELO), чтобы сравнить себя с ним."
            ),
            map=map_name,
            me=target_brief,
            target=target_brief,
            my_style=target_style,
            target_style=target_style,
            target_positions=target_demo.positions_by_map,
            comparison=[],
            gaps=[],
            top_matches=top,
        )

    my_all, my_total = matches_repo.list_filtered(db, me.id, map_name=map_name)
    my_recent = my_all[: metrics.OVERVIEW_SIZE]
    my_style = _style_for(me, map_name)
    my_brief = _player_brief(me, my_total)
    my_demo = demo_stats_service.player_demo_profile(db, user.id, me, map_name=map_name)

    recent_specs: list[
        tuple[str, str, metrics.AnyMetric, Literal["pct", "ratio", "number"], int]
    ] = [
        ("win_rate", "Доля побед (посл. 20)", "win_rate", "pct", 1),
        ("kd", "K/D (посл. 20)", "kd", "ratio", 2),
        ("adr", "ADR — урон за раунд (посл. 20)", "adr", "number", 1),
        ("kr_ratio", "K/R — убийств за раунд (посл. 20)", "kr_ratio", "ratio", 2),
        ("hs_pct", "Хедшоты % (посл. 20)", "hs_pct", "pct", 1),
    ]
    rows: list[StudyMetricRow] = []
    for key, label, m_name, unit, digits in recent_specs:
        my_v = metrics.rounded(metrics.compute(m_name, my_recent).value, digits)
        tgt_v = metrics.rounded(metrics.compute(m_name, target_recent).value, digits)
        rows.append(
            StudyMetricRow(
                key=key,
                label=label,
                category="recent",
                unit=unit,
                my_value=my_v,
                target_value=tgt_v,
                diff=_diff(my_v, tgt_v, digits),
                hint=f"Вы: {len(my_recent)} матчей · {target.nickname}: {len(target_recent)}",
            )
        )

    style_specs: list[tuple[str, str, Literal["pct", "ratio", "number"], int, str]] = [
        ("entry_success", "Успех энтри-дуэлей", "pct", 1, "процент выигранных первых дуэлей"),
        ("entry_rate", "Частота энтри", "pct", 1, "как часто игрок открывает раунд"),
        ("clutch_1v1_rate", "Клатчи 1v1", "pct", 1, "реализация ситуаций 1 в 1"),
        ("clutch_1v2_rate", "Клатчи 1v2", "pct", 1, "реализация ситуаций 1 в 2"),
        ("utility_damage_per_round", "Урон гранатами / раунд", "number", 2, "HE и молотовы"),
        (
            "enemies_flashed_per_round",
            "Ослеплено врагов / раунд",
            "number",
            2,
            "эффективность флешек по соперникам",
        ),
        ("flash_success", "Успешность флешек", "pct", 1, "доля флешек, ослепивших врага"),
        ("sniper_kill_rate", "Доля убийств с AWP", "pct", 1, "стиль игры (снайпер / рифлер)"),
    ]
    for key, label, unit, digits, hint in style_specs:
        my_v = getattr(my_style, key, None) if my_style else None
        tgt_v = getattr(target_style, key, None) if target_style else None
        rows.append(
            StudyMetricRow(
                key=key,
                label=label,
                category="style",
                unit=unit,
                my_value=my_v,
                target_value=tgt_v,
                diff=_diff(my_v, tgt_v, digits),
                hint=hint,
            )
        )

    if my_demo.demos_count > 0 or target_demo.demos_count > 0:
        demo_hint = (
            f"из демок · Вы: {my_demo.demos_count} · {target.nickname}: {target_demo.demos_count}"
        )
        demo_specs: list[tuple[str, str, Literal["pct", "ratio", "number"], int, str]] = [
            (
                "counter_strafe_pct",
                "Counter-Strafe % (демки)",
                "pct",
                1,
                f"доля точных выстрелов после остановки ({demo_hint})",
            ),
            (
                "untraded_death_pct",
                "Смерти без размена % (демки)",
                "pct",
                1,
                f"чем ниже, тем лучше позиция с командой ({demo_hint})",
            ),
            (
                "deaths_with_grenade_per_match",
                "Смерти с гранатой / матч (демки)",
                "number",
                2,
                f"чем ниже, тем лучше тайминги гранат ({demo_hint})",
            ),
            (
                "utility_damage_per_match",
                "Урон гранатами / матч (демки)",
                "number",
                1,
                f"урон HE и молотовыми из разобранных демок ({demo_hint})",
            ),
        ]
        for key, label, unit, digits, hint in demo_specs:
            my_v = getattr(my_demo, key, None)
            tgt_v = getattr(target_demo, key, None)
            rows.append(
                StudyMetricRow(
                    key=key,
                    label=label,
                    category="demo",
                    unit=unit,
                    my_value=my_v,
                    target_value=tgt_v,
                    diff=_diff(my_v, tgt_v, digits),
                    hint=hint,
                )
            )

    # Ключевые направления обучения: где отслеживаемый игрок заметно сильнее
    thresholds: dict[str, tuple[float, int, str]] = {
        "counter_strafe_pct": (4.0, 1, "процент counter-strafing (по демкам)"),
        "adr": (5.0, 1, "урон за раунд"),
        "utility_damage_per_round": (0.7, 2, "урон гранатами за раунд"),
        "enemies_flashed_per_round": (0.04, 2, "ослеплённых врагов за раунд"),
        "entry_success": (5.0, 1, "успех в энтри-дуэлях"),
        "clutch_1v1_rate": (6.0, 1, "реализация клатчей 1v1"),
        "hs_pct": (4.0, 1, "доля хедшотов"),
        "kd": (0.12, 2, "K/D"),
        "kr_ratio": (0.06, 2, "убийств за раунд"),
    }
    scored_gaps: list[tuple[float, StudyGap]] = []
    for row in rows:
        spec = thresholds.get(row.key)
        if spec is None or row.my_value is None or row.target_value is None or row.diff is None:
            continue
        min_diff, digits, phrase = spec
        if row.diff < min_diff:
            continue
        suffix = " п.п." if row.unit == "pct" else ""
        my_txt = _format_ru(row.my_value, digits) + ("%" if row.unit == "pct" else "")
        tgt_txt = _format_ru(row.target_value, digits) + ("%" if row.unit == "pct" else "")
        diff_txt = _format_ru(row.diff, digits) + suffix
        gap = StudyGap(
            key=row.key,
            label=row.label,
            summary=(
                f"У {target.nickname} выше {phrase} на +{diff_txt} "
                f"({tgt_txt} против ваших {my_txt})"
            ),
            my_value=row.my_value,
            target_value=row.target_value,
            diff=row.diff,
            unit=row.unit,
        )
        scored_gaps.append((row.diff / min_diff, gap))

    scored_gaps.sort(key=lambda item: item[0], reverse=True)
    gaps = [gap for _, gap in scored_gaps[:MAX_STUDY_GAPS]]

    return StudyOut(
        status="ready",
        message=None,
        map=map_name,
        me=my_brief,
        target=target_brief,
        my_style=my_style,
        target_style=target_style,
        target_positions=target_demo.positions_by_map,
        comparison=rows,
        gaps=gaps,
        top_matches=top,
    )
