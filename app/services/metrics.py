"""Формулы показателей из раздела 2 ПР1 + боевые метрики CS2 (ADR, HS%, K/R).

Одни и те же функции используются в обзоре, сравнении, картах и целях (NFR08).
Пропуск данных никогда не превращается в ноль: матч просто не входит в выборку метрики.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol

FORMULA_VERSION = "1"
OVERVIEW_SIZE = 20
GOAL_SAMPLE_SIZE = 20

Metric = Literal["win_rate", "kd"]
AnyMetric = Literal["win_rate", "kd", "adr", "hs_pct", "kr_ratio"]


class MatchLike(Protocol):
    @property
    def finished_at(self) -> datetime: ...
    @property
    def won(self) -> bool | None: ...
    @property
    def kills(self) -> int | None: ...
    @property
    def deaths(self) -> int | None: ...


class ExtendedMatchLike(MatchLike, Protocol):
    @property
    def headshots(self) -> int | None: ...
    @property
    def damage(self) -> int | None: ...
    @property
    def rounds(self) -> int | None: ...


@dataclass(frozen=True)
class Ratio:
    """Точный итог метрики: числитель, знаменатель и размер выборки"""

    numerator: int
    denominator: int
    sample_size: int
    scale: int = 1

    @property
    def value(self) -> float | None:
        # Деление на ноль не даёт бесконечность: значение отсутствует (ПР1, K/D)
        if self.denominator == 0:
            return None
        return self.numerator * self.scale / self.denominator


def has_metric_data(match: MatchLike, metric: AnyMetric) -> bool:
    if metric == "win_rate":
        return match.won is not None
    if metric == "kd":
        return match.kills is not None and match.deaths is not None
    if metric == "adr":
        damage = getattr(match, "damage", None)
        rounds = getattr(match, "rounds", None)
        return damage is not None and rounds is not None and rounds > 0
    if metric == "hs_pct":
        headshots = getattr(match, "headshots", None)
        return headshots is not None and match.kills is not None
    rounds = getattr(match, "rounds", None)
    return match.kills is not None and rounds is not None and rounds > 0


def win_rate(matches: Sequence[MatchLike]) -> Ratio:
    """Победы / матчи с известным результатом × 100%"""
    known = [m for m in matches if m.won is not None]
    wins = sum(1 for m in known if m.won)
    return Ratio(numerator=wins, denominator=len(known), sample_size=len(known), scale=100)


def kill_death(matches: Sequence[MatchLike]) -> Ratio:
    """Сумма убийств / сумма смертей по матчам, где известны оба поля"""
    complete = [m for m in matches if m.kills is not None and m.deaths is not None]
    kills = sum(m.kills for m in complete if m.kills is not None)
    deaths = sum(m.deaths for m in complete if m.deaths is not None)
    return Ratio(numerator=kills, denominator=deaths, sample_size=len(complete))


def adr(matches: Sequence[MatchLike]) -> Ratio:
    """Средний урон за раунд: сумма урона / сумма раундов по матчам с обоими полями"""
    complete = [
        m
        for m in matches
        if getattr(m, "damage", None) is not None and (getattr(m, "rounds", None) or 0) > 0
    ]
    total_damage = sum(int(getattr(m, "damage", 0)) for m in complete)
    total_rounds = sum(int(getattr(m, "rounds", 0)) for m in complete)
    return Ratio(numerator=total_damage, denominator=total_rounds, sample_size=len(complete))


def hs_pct(matches: Sequence[MatchLike]) -> Ratio:
    """Доля хедшотов: сумма хедшотов / сумма убийств × 100%"""
    complete = [
        m for m in matches if getattr(m, "headshots", None) is not None and m.kills is not None
    ]
    total_hs = sum(int(getattr(m, "headshots", 0)) for m in complete)
    total_kills = sum(m.kills for m in complete if m.kills is not None)
    return Ratio(numerator=total_hs, denominator=total_kills, sample_size=len(complete), scale=100)


def kr_ratio(matches: Sequence[MatchLike]) -> Ratio:
    """Убийства за раунд: сумма убийств / сумма раундов по матчам с обоими полями"""
    complete = [m for m in matches if m.kills is not None and (getattr(m, "rounds", None) or 0) > 0]
    total_kills = sum(m.kills for m in complete if m.kills is not None)
    total_rounds = sum(int(getattr(m, "rounds", 0)) for m in complete)
    return Ratio(numerator=total_kills, denominator=total_rounds, sample_size=len(complete))


def compute(metric: AnyMetric, matches: Sequence[MatchLike]) -> Ratio:
    if metric == "win_rate":
        return win_rate(matches)
    if metric == "kd":
        return kill_death(matches)
    if metric == "adr":
        return adr(matches)
    if metric == "hs_pct":
        return hs_pct(matches)
    return kr_ratio(matches)


def change(before: Ratio, after: Ratio) -> float | None:
    """Изменение: для доли побед и HS% - в процентных пунктах, для K/D, K/R, ADR - числом"""
    if before.value is None or after.value is None:
        return None
    return after.value - before.value


def rounded(value: float | None, digits: int = 2) -> float | None:
    return None if value is None else round(value, digits)
