"""Нормализация метрик разных источников в единый балл 0-100.

Метрики источников несопоставимы (апвоты Reddit != просмотры YouTube),
поэтому балл считаем ОТНОСИТЕЛЬНО текущей выборки (перцентиль по source),
а не по абсолютной шкале.
"""
from __future__ import annotations

import math
from collections import defaultdict

from model import Trend


def _percentile_rank(values: list[float]) -> dict[float, float]:
    """value -> ранг [0..1] внутри выборки (по log-масштабу)."""
    if not values:
        return {}
    logs = sorted({math.log1p(max(v, 0)) for v in values})
    lo, hi = logs[0], logs[-1]
    span = (hi - lo) or 1.0
    return {v: (math.log1p(max(v, 0)) - lo) / span for v in set(values)}


def apply(trends: list[Trend]) -> list[Trend]:
    by_source: dict[str, list[Trend]] = defaultdict(list)
    for t in trends:
        by_source[t.source].append(t)

    for source, group in by_source.items():
        rank = _percentile_rank([t.volume for t in group])
        for t in group:
            vol_rank = rank.get(t.volume, 0.0)          # 0..1 популярность
            engagement = t.growth if t.growth else 0.5   # 0..1 качество/рост
            # 70% популярность + 30% вовлечённость
            t.score = round((0.7 * vol_rank + 0.3 * engagement) * 100)

    trends.sort(key=lambda t: t.score, reverse=True)
    return trends
