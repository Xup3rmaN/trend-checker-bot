"""Коннектор к Reddit через официальный API (PRAW)."""
from __future__ import annotations

import os
import sys

import praw

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from model import Trend


def _client() -> praw.Reddit:
    cid = os.getenv("REDDIT_CLIENT_ID")
    secret = os.getenv("REDDIT_CLIENT_SECRET")
    ua = os.getenv("REDDIT_USER_AGENT", "trendbot")
    if not cid or not secret:
        raise RuntimeError(
            "Нет REDDIT_CLIENT_ID / REDDIT_CLIENT_SECRET. "
            "Создай script-приложение на reddit.com/prefs/apps и заполни .env"
        )
    return praw.Reddit(client_id=cid, client_secret=secret,
                       user_agent=ua, check_for_async=False)


def fetch(cfg: dict) -> list[Trend]:
    """Собирает тренды со всех сабреддитов из config.yaml -> reddit."""
    rc = cfg["reddit"]
    reddit = _client()
    reddit.read_only = True

    listing = rc.get("listing", "top")
    limit = int(rc.get("limit_per_sub", 15))
    time_filter = rc.get("time_filter", "day")
    min_score = int(rc.get("min_score", 0))

    trends: list[Trend] = []
    for category, subs in rc["subreddits"].items():
        for sub_name in subs:
            sub = reddit.subreddit(sub_name)
            if listing == "top":
                posts = sub.top(time_filter=time_filter, limit=limit)
            elif listing == "rising":
                posts = sub.rising(limit=limit)
            else:
                posts = sub.hot(limit=limit)

            for p in posts:
                if p.stickied or p.score < min_score:
                    continue
                trends.append(Trend(
                    source="reddit",
                    title=p.title,
                    keyword=p.title,
                    url=f"https://reddit.com{p.permalink}",
                    category=category,
                    volume=int(p.score),
                    comments=int(p.num_comments),
                    growth=round(p.upvote_ratio, 3),
                    extra={"subreddit": sub_name,
                           "flair": p.link_flair_text or ""},
                ))
    return trends
