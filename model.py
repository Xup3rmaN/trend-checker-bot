"""Единая модель тренда для всех источников."""
from __future__ import annotations

import re
from dataclasses import dataclass, field, asdict
from datetime import date, datetime


@dataclass
class Trend:
    source: str                 # youtube | google_trends | reddit
    title: str
    keyword: str
    url: str
    category: str = "РАЗНОЕ"
    volume: int = 0             # апвоты / просмотры / индекс интереса
    growth: float = 0.0         # рост (доля/множитель), если источник даёт
    comments: int = 0
    score: int = 0              # агрегированный балл 0-100 (ставит score.py)
    # Момент сбора с минутами (YYYY-MM-DD HH:MM) — чтобы лента точно
    # сортировалась «свежие сверху», а не только по дню.
    captured: str = field(
        default_factory=lambda: datetime.now().strftime("%Y-%m-%d %H:%M"))
    extra: dict = field(default_factory=dict)

    def slug(self) -> str:
        """Стабильный id для дедупликации и имени файла."""
        base = f"{self.source}-{self.keyword}".lower()
        base = re.sub(r"[^\w\-]+", "-", base, flags=re.UNICODE).strip("-")
        return base[:80]

    def as_dict(self) -> dict:
        return asdict(self)
