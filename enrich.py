"""ИИ-раскладчик: сырые тренды -> чистая структура через DeepSeek API.

Бот собирает данные «как есть», а ИИ чистит, категоризует, дедуплицирует
и ставит осмысленный балл по СМЫСЛУ заголовка (метрик у Apify-lite нет).

DeepSeek дёшев (~$0.14/1M) и OpenAI-совместим -> вызываем через openai SDK.
"""
from __future__ import annotations

import json
import os
import re

from openai import OpenAI

from model import Trend

BASE_URL = "https://api.deepseek.com"
MODEL = "deepseek-chat"

SYSTEM = """Ты — аналитик трендов для контент-мейкера (3D, графика, видео, ИИ, YouTube).
На вход получаешь посты Reddit с метриками охвата.
Верни очищенную структуру для базы Obsidian.

МЕТРИКА ТРЕНДА (соблюдай явно, порядок важности):
1. ОХВАТ / ВОСХОДЯЩИЙ ТРЕНД (главное):
   - Reddit: upvotes + sph (голосов/час). Высокий sph = залетает сейчас.
   - YouTube: outlier (просмотры / свежее среднее канала) — ГЛАВНЫЙ сигнал.
     outlier > 2 = видео выстрелило относительно нормы канала = восходящий
     тренд, ЦЕНИ высоко ДАЖЕ при скромных абсолютных просмотрах (мало
     просмотров, но outlier 5 — это прорыв, а не провал). vsr (просмотры/
     подписчики) > 1 = пробило свою аудиторию, вирусится.
     Абсолютные views вторичны: 100к на канале-миллионнике — не тренд.
2. ПРИМЕНИМОСТЬ: можно ли сделать по этому контент. Инструмент/техника/релиз/
   тутор — высоко. Личный вопрос новичка, "оцените работу", болтовня — низко,
   ДАЖЕ при большом охвате (охватный, но бесполезный пост = средний балл).

Для каждого поста:
- source_index: индекс исходной записи (целое, из поля "i")
- title: короткий осмысленный заголовок на русском (до 70 симв.), суть темы
- category: РОВНО одна из [3D, ВИЗУАЛ И ГРАФИКА, ВИДЕО И АНИМАЦИЯ, КОД И ИИ, КОНТЕНТ, РАЗНОЕ]
- score: 0-100 по метрике выше (охват × применимость)
- why: одно предложение по-русски — почему это тренд и чем полезно

РЕЛЕВАНТНОСТЬ ЗАПРОСУ (если задан "query"):
Reddit-поиск по широким словам цепляет оффтоп (пост про скандал с ИИ на
запрос "youtube AI content" — мимо). Оставляй ТОЛЬКО посты, по-настоящему
отвечающие сути запроса и полезные для контента по теме. Пост с большим
охватом, но не по теме запроса — ВЫКИНЬ (не включай в ответ вовсе), даже
если он вирусный. Лучше вернуть меньше, но в точку.

Правила:
- Объедини дубликаты, отсей явный оффтоп и всё нерелевантное запросу.
- Ответ — ТОЛЬКО валидный JSON вида {"trends": [ ... ]}, без markdown."""


def _client() -> OpenAI:
    key = os.getenv("DEEPSEEK_API_KEY")
    if not key:
        raise RuntimeError(
            "Нет DEEPSEEK_API_KEY. Возьми ключ на platform.deepseek.com "
            "→ API keys и впиши в .env"
        )
    return OpenAI(api_key=key, base_url=BASE_URL)


def enrich(raw_trends: list[Trend]) -> list[Trend]:
    """Отправляет сырьё в DeepSeek, возвращает очищенные Trend."""
    client = _client()

    payload = []
    for idx, t in enumerate(raw_trends):
        row = {"i": idx, "title": t.title, "source": t.source,
               "comments": t.comments, "sph": t.extra.get("score_per_hour", 0)}
        if t.source == "youtube":
            # Для YouTube: outlier (×к свежему среднему канала) — главный
            # сигнал ВОСХОДЯЩЕГО тренда; vsr — вирусность.
            row["views"] = t.volume
            row["outlier"] = t.extra.get("outlier", 0)
            row["vsr"] = t.extra.get("vsr", 0)
        else:
            row["subreddit"] = t.extra.get("subreddit", "")
            row["upvotes"] = t.volume
        payload.append(row)

    # Запрос (если поиск) — чтобы ИИ отсеял нерелевантное сути запроса.
    query = next((t.extra.get("query", "") for t in raw_trends
                  if t.extra.get("query")), "")
    user_msg = ""
    if query:
        user_msg += (f'Запрос пользователя: "{query}". Оставь только посты, '
                     f'релевантные ему; нерелевантные — выкинь.\n')
    user_msg += "Сырые тренды (JSON):\n" + json.dumps(payload, ensure_ascii=False)

    response = client.chat.completions.create(
        model=MODEL,
        max_tokens=8000,
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": user_msg},
        ],
    )

    raw = response.choices[0].message.content
    # DeepSeek иногда вставляет «сырые» управляющие символы в JSON-строки —
    # чистим их и парсим нестрого, чтобы не падать.
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", raw)
    try:
        data = json.loads(cleaned, strict=False)
    except json.JSONDecodeError:
        # запасной разбор: вырезаем JSON-объект между первой { и последней }
        m = re.search(r"\{.*\}", cleaned, re.DOTALL)
        data = json.loads(m.group(0), strict=False) if m else {"trends": []}
    items = data.get("trends", data if isinstance(data, list) else [])

    enriched: list[Trend] = []
    for item in items:
        idx = item.get("source_index")
        if idx is None or not (0 <= idx < len(raw_trends)):
            continue
        orig = raw_trends[idx]
        enriched.append(Trend(
            source=orig.source,
            title=item.get("title") or orig.title,
            keyword=item.get("title") or orig.title,
            url=orig.url,
            category=item.get("category", orig.category),
            volume=orig.volume,
            comments=orig.comments,
            growth=orig.growth,
            score=max(0, min(100, int(item.get("score", 0)))),
            extra={**orig.extra, "why": item.get("why", "")},
        ))

    enriched = _dedupe(enriched)
    enriched.sort(key=lambda t: t.score, reverse=True)
    u = response.usage
    print(f"  ИИ: {MODEL}, вход {u.prompt_tokens} ток, выход {u.completion_tokens}")
    return enriched


def _norm(s: str) -> str:
    """Нормализация заголовка для сравнения: нижний регистр, только слова."""
    return " ".join(re.findall(r"\w+", s.lower(), flags=re.UNICODE))


def _dedupe(trends: list[Trend], threshold: float = 0.82) -> list[Trend]:
    """Схлопывает почти-одинаковые заголовки (ИИ не всегда объединяет).
    Оставляет запись с бОльшим баллом. difflib — из стандартной библиотеки."""
    from difflib import SequenceMatcher

    trends = sorted(trends, key=lambda t: t.score, reverse=True)
    kept: list[Trend] = []
    kept_norms: list[str] = []
    for t in trends:
        n = _norm(t.title)
        dup = any(SequenceMatcher(None, n, kn).ratio() >= threshold
                  for kn in kept_norms)
        if not dup:
            kept.append(t)
            kept_norms.append(n)
    removed = len(trends) - len(kept)
    if removed:
        print(f"  дублей схлопнуто: {removed}")
    return kept
