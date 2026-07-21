"""Коннектор к Reddit через Apify actor harshmaur/reddit-scraper.

Reddit закрыл саморегистрацию API (2025), поэтому берём данные через Apify.
Этот актор ($2/1k результатов) отдаёт ПОЛНЫЕ метрики постов: upVotes,
commentsCount, upvoteRatio и — главное — scorePerHour (скорость набора
голосов), прямой сигнал «горячести» темы прямо сейчас.
"""
from __future__ import annotations

import html
import os
import re
import sys
import time

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from model import Trend

ACTOR = "harshmaur~reddit-scraper"
BASE = f"https://api.apify.com/v2/acts/{ACTOR}"

_COMMENT_RE = re.compile(r"^/u/\S+ on ", re.IGNORECASE)


def _token() -> str:
    tok = os.getenv("APIFY_TOKEN")
    if not tok:
        raise RuntimeError(
            "Нет APIFY_TOKEN. Возьми токен на apify.com → Settings → "
            "Integrations → API token и впиши в .env"
        )
    return tok


def _clean_title(raw: str) -> str:
    return html.unescape(raw).strip()


def _run_actor(payload: dict, token: str, max_wait: int = 900) -> list:
    """Асинхронный запуск: старт -> опрос статуса -> выгрузка dataset.
    Синхронный run-sync у Apify жёстко режется на ~5 мин (408)."""
    r = requests.post(f"{BASE}/runs", params={"token": token},
                      json=payload, timeout=60)
    r.raise_for_status()
    run = r.json()["data"]
    run_id, dataset_id = run["id"], run["defaultDatasetId"]

    deadline = time.time() + max_wait
    while time.time() < deadline:
        s = requests.get(f"https://api.apify.com/v2/actor-runs/{run_id}",
                         params={"token": token}, timeout=30)
        s.raise_for_status()
        status = s.json()["data"]["status"]
        if status in ("SUCCEEDED", "FAILED", "ABORTED", "TIMED-OUT"):
            if status != "SUCCEEDED":
                raise RuntimeError(f"Apify actor status={status}")
            break
        time.sleep(5)
    else:
        raise RuntimeError("Apify actor не завершился за отведённое время.")

    d = requests.get(f"https://api.apify.com/v2/datasets/{dataset_id}/items",
                     params={"token": token, "format": "json"}, timeout=120)
    d.raise_for_status()
    return d.json()


def _num(it: dict, *keys) -> float:
    for k in keys:
        v = it.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return v
    return 0


def _items_to_trends(items: list, sub_to_cat: dict[str, str],
                     query: str = "") -> list[Trend]:
    """Общий парсинг ответа актора item->Trend (для fetch и search).
    query != "" помечает тренды как поисковые (по какому запросу найдены)."""
    trends: list[Trend] = []
    seen: set[str] = set()
    for it in items:
        if it.get("dataType") and it.get("dataType") != "post":
            continue
        title = _clean_title(it.get("title") or "")
        if not title or _COMMENT_RE.match(title) or title.lower() in seen:
            continue
        seen.add(title.lower())

        sub = (it.get("parsedCommunityName")
               or (it.get("communityName") or "").lstrip("r/")).lower()
        category = sub_to_cat.get(sub, "РАЗНОЕ")

        upvotes = int(_num(it, "upVotes", "score", "ups"))
        comments = int(_num(it, "commentsCount", "numberOfComments", "numComments"))
        sph = round(_num(it, "scorePerHour"), 1)     # голосов/час — сигнал горячести
        ratio = _num(it, "upvoteRatio", "upVoteRatio")

        pid = it.get("parsedId")
        url = (it.get("postUrl") or it.get("url")
               or (f"https://www.reddit.com/r/{sub}/comments/{pid}/" if pid else None)
               or "https://reddit.com")

        # Дата публикации поста (createdAt = ISO, берём YYYY-MM-DD)
        created = (it.get("createdAt") or "")[:10]

        trends.append(Trend(
            source="reddit",
            title=title,
            keyword=title,
            url=url,
            category=category,
            volume=upvotes,
            comments=comments,
            growth=round(ratio, 3),
            extra={
                "subreddit": sub,
                "score_per_hour": sph,
                "subscribers": int(_num(it, "subredditSubscribers")),
                "created": created,   # дата публикации поста
                "query": query,   # непусто = поисковый тренд
            },
        ))
    return trends


def fetch(cfg: dict) -> list[Trend]:
    """Собирает топ-посты сабреддитов из config с полными метриками."""
    rc = cfg["reddit"]
    limit = int(rc.get("limit_per_sub", 15))
    sort = rc.get("listing", "top")

    period = rc.get("time_filter", "month")
    sub_to_cat: dict[str, str] = {}
    start_urls = []
    for category, subs in rc["subreddits"].items():
        for sub in subs:
            sub_to_cat[sub.lower()] = category
            # ?t=период В URL — без него Reddit отдаёт top ТОЛЬКО за день
            start_urls.append(
                {"url": f"https://www.reddit.com/r/{sub}/{sort}/?t={period}"})

    payload = {
        "startUrls": start_urls,
        "maxItems": limit * len(start_urls),
        "maxPostCount": limit,
        "sort": sort,
        "time": period,
        "skipComments": True,
        "proxy": {"useApifyProxy": True},
    }
    return _items_to_trends(_run_actor(payload, _token()), sub_to_cat)


def search(cfg: dict, query: str) -> list[Trend]:
    """Ищет посты по ключевым словам по всему Reddit (режим searchTerms).
    Категорию проставит ИИ (сабреддиты произвольные) — тут маппинга нет."""
    rc = cfg["reddit"]
    limit = int(rc.get("search_limit", rc.get("limit_per_sub", 15)) * 3)

    payload = {
        "searchTerms": [query],
        "searchPosts": True,
        "searchComments": False,
        "searchCommunities": False,
        "searchSort": rc.get("listing", "top"),
        "searchTime": rc.get("time_filter", "month"),
        "maxPostsCount": limit,
        "skipComments": True,
        "proxy": {"useApifyProxy": True},
    }
    return _items_to_trends(_run_actor(payload, _token()), {}, query=query)
