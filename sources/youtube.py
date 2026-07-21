"""Коннектор к YouTube через официальный Data API v3 (бесплатно).

Тот же интерфейс, что apify_reddit: fetch(cfg) и search(cfg, query) ->
list[Trend]. ИИ-раскладчик и writer работают с ним так же, как с Reddit.

Считаем «умные» метрики в стиле VidIQ прямо из сырых данных API:
  outlier = просмотры / средние просмотры канала  (видео выстрелило?)
  vsr     = просмотры / подписчики                (пробило аудиторию?)
  vph     = просмотры / часов с публикации        (скорость = горячесть,
            аналог score_per_hour у Reddit -> кладём в score_per_hour,
            чтобы вся остальная система работала единообразно)

Квота: search.list = 100 ед., videos/channels.list = по 1 ед. Дневной
лимит 10 000 ед. -> ~90 поисков/день бесплатно.
"""
from __future__ import annotations

import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from model import Trend

# Категории YouTube (categoryId) -> наша система vault. Не всё маппится
# идеально; несопоставимое уводим в РАЗНОЕ, дальше уточнит ИИ.
YT_CATEGORY = {
    "1": "ВИДЕО И АНИМАЦИЯ",    # Film & Animation
    "20": "КОНТЕНТ",           # Gaming
    "22": "КОНТЕНТ",           # People & Blogs
    "23": "КОНТЕНТ",           # Comedy
    "24": "КОНТЕНТ",           # Entertainment
    "26": "ВИЗУАЛ И ГРАФИКА",  # Howto & Style
    "27": "КОД И ИИ",          # Education
    "28": "КОД И ИИ",          # Science & Technology
}


def _client():
    """Ленивая инициализация клиента (не тянем googleapiclient без ключа)."""
    key = os.getenv("YOUTUBE_API_KEY")
    if not key:
        raise RuntimeError(
            "Нет YOUTUBE_API_KEY. Получи бесплатный ключ: Google Cloud "
            "Console → APIs → включи 'YouTube Data API v3' → Credentials → "
            "API key. Впиши в .env"
        )
    from googleapiclient.discovery import build
    return build("youtube", "v3", developerKey=key, cache_discovery=False)


def _int(d: dict, key: str) -> int:
    try:
        return int(d.get(key, 0) or 0)
    except (TypeError, ValueError):
        return 0


def _hours_since(iso: str) -> float:
    """Часов с момента публикации (publishedAt = RFC3339 ...Z)."""
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        delta = datetime.now(timezone.utc) - dt
        return max(delta.total_seconds() / 3600.0, 1.0)
    except (ValueError, AttributeError):
        return 1.0


# YouTube-параметр publishedAfter из нашего периода (week/month/…).
_PERIOD_DAYS = {"hour": 1, "day": 1, "week": 7, "month": 30,
                "year": 365, "all": 3650}


def _published_after(period: str) -> str | None:
    days = _PERIOD_DAYS.get(period)
    if not days:
        return None
    from datetime import timedelta
    dt = datetime.now(timezone.utc) - timedelta(days=days)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _collect(yt, video_ids: list[str]) -> dict[str, dict]:
    """Метрики видео пачкой (до 50 id за вызов, 1 ед. квоты)."""
    out: dict[str, dict] = {}
    for i in range(0, len(video_ids), 50):
        chunk = video_ids[i:i + 50]
        resp = yt.videos().list(
            part="statistics,snippet", id=",".join(chunk)).execute()
        for it in resp.get("items", []):
            out[it["id"]] = it
    return out


def _channels(yt, channel_ids: list[str]) -> dict[str, dict]:
    """Метрики каналов пачкой: subs + uploads-плейлист (для свежего
    среднего). 1 ед. квоты на 50 каналов."""
    out: dict[str, dict] = {}
    uniq = list({c for c in channel_ids if c})
    for i in range(0, len(uniq), 50):
        chunk = uniq[i:i + 50]
        resp = yt.channels().list(
            part="statistics,contentDetails", id=",".join(chunk)).execute()
        for it in resp.get("items", []):
            out[it["id"]] = it
    return out


def _recent_avg(yt, uploads_playlist: str, n: int = 15) -> float:
    """Средние просмотры по последним n роликам канала — актуальная
    «норма», а не историческая. Для восходящих трендов: видео выстрелило,
    если обогнало то, что канал делает СЕЙЧАС. 2 ед. квоты на канал."""
    if not uploads_playlist:
        return 0.0
    try:
        pl = yt.playlistItems().list(
            part="contentDetails", playlistId=uploads_playlist,
            maxResults=n).execute()
        ids = [it["contentDetails"]["videoId"]
               for it in pl.get("items", [])
               if it.get("contentDetails", {}).get("videoId")]
        if not ids:
            return 0.0
        vr = yt.videos().list(part="statistics", id=",".join(ids)).execute()
        views = [_int(x.get("statistics", {}), "viewCount")
                 for x in vr.get("items", [])]
        views = [v for v in views if v > 0]
        return sum(views) / len(views) if views else 0.0
    except Exception:
        return 0.0


def _build_trends(yt, search_items: list, query: str) -> list[Trend]:
    """Из результатов search.list собирает Trend с умными метриками."""
    video_ids = [it["id"]["videoId"] for it in search_items
                 if it.get("id", {}).get("videoId")]
    if not video_ids:
        return []

    vids = _collect(yt, video_ids)
    channel_ids = [v.get("snippet", {}).get("channelId")
                   for v in vids.values()]
    chans = _channels(yt, channel_ids)

    recent_avg_cache: dict[str, float] = {}   # channelId -> свежее среднее

    trends: list[Trend] = []
    for vid_id, v in vids.items():
        sn = v.get("snippet", {})
        st = v.get("statistics", {})
        views = _int(st, "viewCount")
        comments = _int(st, "commentCount")
        likes = _int(st, "likeCount")

        ch_id = sn.get("channelId")
        ch = chans.get(ch_id, {})
        cst = ch.get("statistics", {})
        subs = _int(cst, "subscriberCount")

        # Свежее среднее (последние ролики) — считаем 1 раз на канал.
        if ch_id not in recent_avg_cache:
            uploads = (ch.get("contentDetails", {})
                       .get("relatedPlaylists", {}).get("uploads", ""))
            recent_avg_cache[ch_id] = _recent_avg(yt, uploads)
        avg_views = recent_avg_cache[ch_id]
        # Fallback на историческое среднее, если свежее не вышло достать.
        if not avg_views:
            ch_views = _int(cst, "viewCount")
            ch_videos = _int(cst, "videoCount")
            avg_views = (ch_views / ch_videos) if ch_videos else 0

        # Умные метрики VidIQ-стиля из сырых данных:
        outlier = round(views / avg_views, 2) if avg_views else 0.0  # выстрел
        vsr = round(views / subs, 3) if subs else 0.0                # вирусность
        vph = round(views / _hours_since(sn.get("publishedAt", "")), 1)  # скорость

        category = YT_CATEGORY.get(sn.get("categoryId", ""), "РАЗНОЕ")
        created = (sn.get("publishedAt", "") or "")[:10]

        trends.append(Trend(
            source="youtube",
            title=sn.get("title", "").strip(),
            keyword=sn.get("title", "").strip(),
            url=f"https://www.youtube.com/watch?v={vid_id}",
            category=category,
            volume=views,
            comments=comments,
            growth=vsr,                 # вирусность как «рост/качество» 0..N
            extra={
                "subreddit": "",        # у YouTube нет — поле для единообразия
                "channel": sn.get("channelTitle", ""),
                "subscribers": subs,
                "score_per_hour": vph,  # скорость просмотров = горячесть
                "outlier": outlier,     # views / средние на канале
                "vsr": vsr,             # views / подписчики
                "likes": likes,
                "created": created,
                "query": query,
            },
        ))
    return trends


def search(cfg: dict, query: str) -> list[Trend]:
    """Ищет видео по ключевым словам за период из cfg (time_filter)."""
    yt = _client()
    rc = cfg.get("youtube", {})
    limit = int(rc.get("search_limit", 25))
    period = cfg.get("reddit", {}).get("time_filter", "month")

    params = dict(part="id", q=query, type="video", maxResults=min(limit, 50),
                  order=rc.get("order", "relevance"),
                  relevanceLanguage=rc.get("lang", "en"))
    after = _published_after(period)
    if after:
        params["publishedAfter"] = after

    resp = yt.search().list(**params).execute()
    return _build_trends(yt, resp.get("items", []), query)


def fetch(cfg: dict) -> list[Trend]:
    """Тренд-видео по темам из config.youtube.topics (сбор без явного
    запроса). Каждая тема = отдельный поиск; помечаем query пустым, чтобы
    не считалось «поисковым» трендом."""
    yt = _client()
    rc = cfg.get("youtube", {})
    topics = rc.get("topics", [])
    per_topic = int(rc.get("fetch_limit", 10))
    period = cfg.get("reddit", {}).get("time_filter", "month")
    after = _published_after(period)

    all_trends: list[Trend] = []
    for topic in topics:
        params = dict(part="id", q=topic, type="video",
                      maxResults=min(per_topic, 50), order="viewCount",
                      relevanceLanguage=rc.get("lang", "en"))
        if after:
            params["publishedAfter"] = after
        resp = yt.search().list(**params).execute()
        # query="" -> это витрина по темам, не пользовательский поиск
        all_trends.extend(_build_trends(yt, resp.get("items", []), ""))
    return all_trends
