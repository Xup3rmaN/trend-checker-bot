"""Точка входа трендбота. Запуск: python run.py

Собирает тренды из включённых источников, считает баллы,
пишет .md-заметки в vault. Запускается по кнопке из Obsidian.
"""
from __future__ import annotations

import json
import os
import sys

import yaml
from dotenv import load_dotenv

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from sources import apify_reddit as reddit_source
import score
import writer


def _flag_path() -> str:
    """Флаг «идёт поиск» в папке трендов — его видит DataviewJS-спиннер
    на Homepage. Лежит в самой папке трендов (не в _bot), чтобы Obsidian
    точно синхронил и видел файл. Начинается с точки — не .md, в базу
    не попадёт."""
    return os.path.join(vault_root(), load_config()["output_dir"], ".searching")


def _set_running(on: bool) -> None:
    """Ставит/снимает флаг индикатора загрузки."""
    try:
        p = _flag_path()
        if on:
            with open(p, "w", encoding="utf-8") as f:
                f.write(__import__("datetime").datetime.now().isoformat())
        elif os.path.exists(p):
            os.remove(p)
    except OSError:
        pass


def save_raw(trends) -> None:
    """Сохраняет сырьё для ИИ-раскладчика / отладки."""
    raw_dir = os.path.join(HERE, "raw")
    os.makedirs(raw_dir, exist_ok=True)
    with open(os.path.join(raw_dir, "latest.json"), "w", encoding="utf-8") as f:
        json.dump([t.as_dict() for t in trends], f, ensure_ascii=False, indent=2)


def load_config() -> dict:
    with open(os.path.join(HERE, "config.yaml"), encoding="utf-8") as f:
        return yaml.safe_load(f)


def vault_root() -> str:
    configured = os.getenv("TREND_VAULT_DIR", "").strip()
    if configured:
        return os.path.abspath(os.path.expanduser(configured))
    if os.path.basename(HERE) == "_bot" and os.path.basename(os.path.dirname(HERE)) == "500 ТРЕНДЫ":
        return os.path.dirname(os.path.dirname(HERE))
    return os.path.join(HERE, "vault")


def _demo_trends():
    """Фейковые данные для проверки Base/Homepage без API-ключей."""
    from model import Trend
    samples = [
        ("reddit", "Blender 4.5 geometry nodes hair breakthrough", "3D", 4200, 380, 0.97, "blender"),
        ("reddit", "New AE plugin auto-rotoscope in 2 clicks", "ВИДЕО И АНИМАЦИЯ", 3100, 210, 0.95, "AfterEffects"),
        ("reddit", "SDXL Turbo real-time canvas is insane", "КОД И ИИ", 5600, 640, 0.98, "StableDiffusion"),
        ("reddit", "Minimalist poster trend taking over 2026", "ВИЗУАЛ И ГРАФИКА", 1800, 95, 0.93, "graphic_design"),
        ("reddit", "How I got 10k subs in 30 days (small channel)", "КОНТЕНТ", 2400, 300, 0.9, "NewTubers"),
        ("reddit", "Procedural city generator in Blender", "3D", 3900, 270, 0.96, "3Dmodeling"),
    ]
    return [Trend(source=s, title=t, keyword=t, url="https://reddit.com/demo",
                  category=c, volume=v, comments=cm, growth=g,
                  extra={"subreddit": sub}) for s, t, c, v, cm, g, sub in samples]


def _parse_query() -> str | None:
    """Достаёт поисковый запрос. Приоритет: env TREND_QUERY (надёжно для
    кириллицы — cmd бьёт не-ASCII аргументы), затем --search из argv."""
    q = os.getenv("TREND_QUERY", "").strip()
    if not q and "--search" in sys.argv:
        i = sys.argv.index("--search")
        rest = [a for a in sys.argv[i + 1:] if not a.startswith("--")]
        q = " ".join(rest).strip()
    q = q.strip().strip('"').strip("'")
    if not q:
        return None
    # Защита: неподставленная переменная {{...}} = ошибка настройки кнопки
    if "{{" in q or "}}" in q:
        print("✗ Запрос не подставился (осталось {{...}}). Проверь имя "
              "переменной в команде (напр. {{_query}}).")
        return None
    return q


def _parse_period() -> str | None:
    """Период сбора: env TREND_PERIOD или --period X.
    Допустимо: hour|day|week|month|year|all."""
    valid = {"hour", "day", "week", "month", "year", "all"}
    p = os.getenv("TREND_PERIOD", "").strip().lower()
    if not p and "--period" in sys.argv:
        k = sys.argv.index("--period")
        if k + 1 < len(sys.argv):
            p = sys.argv[k + 1].strip().lower()
    p = p.strip('"').strip("'")
    return p if p in valid else None


def main() -> int:
    demo = "--demo" in sys.argv
    query = _parse_query()
    cfg = load_config()

    # Переопределение периода на лету (week/month/...) — не трогая config
    period = _parse_period()
    if period:
        cfg["reddit"]["time_filter"] = period
        print(f"  период сбора: {period}")

    if demo:
        print("→ DEMO-режим (фейковые данные)…")
        trends = _demo_trends()
    elif ("--search" in sys.argv or os.getenv("TREND_QUERY")) and not query:
        print("Поиск отменён: пустой или невалидный запрос.")
        return 1
    elif query:
        print(f"→ Reddit: ищу «{query}»…")
        try:
            trends = reddit_source.search(cfg, query)
        except Exception as e:
            print(f"✗ Поиск ошибка: {e}")
            return 1
    else:
        print("→ Reddit: собираю топ сабреддитов…")
        try:
            trends = reddit_source.fetch(cfg)
        except Exception as e:
            print(f"✗ Reddit ошибка: {e}")
            return 1
    print(f"  получено {len(trends)} трендов")

    # Фильтр по дате публикации: env TREND_AFTER или --after ГГГГ-ММ-ДД
    after = os.getenv("TREND_AFTER", "").strip()
    if not after and "--after" in sys.argv:
        j = sys.argv.index("--after")
        if j + 1 < len(sys.argv):
            after = sys.argv[j + 1].strip()
    after = after.strip('"').strip("'")
    if after and "{{" not in after:
        before = len(trends)
        trends = [t for t in trends if t.extra.get("created", "") >= after]
        print(f"  фильтр по дате ≥ {after}: {len(trends)} из {before}")

    if not trends:
        print("Нет данных — проверь config.yaml или ослабь фильтр даты.")
        return 1

    save_raw(trends)

    if "--ai" in sys.argv:
        print("→ ИИ-раскладчик (DeepSeek)…")
        try:
            import enrich
            trends = enrich.enrich(trends)
        except Exception as e:
            print(f"✗ ИИ ошибка: {e}\n  Падаю на формульную раскладку.")
            trends = score.apply(trends)
    else:
        trends = score.apply(trends)

    # Демо пишет в _demo/ (проверка пайплайна, без засорения базы).
    out_dir = cfg["output_dir"] + "/_demo" if demo else cfg["output_dir"]
    written = writer.write_all(trends, vault_root(), out_dir,
                               stale_days=int(cfg.get("stale_after_days", 30)),
                               min_score=int(cfg.get("min_trend_score", 60)),
                               is_search=bool(query))
    print(f"✓ Записано {written} заметок в «{out_dir}»")
    print(f"  Топ-3: " + " | ".join(
        f"{t.score}·{t.title[:40]}" for t in trends[:3]))
    return 0


if __name__ == "__main__":
    load_dotenv(os.path.join(HERE, ".env"))
    # Флаг «идёт поиск» для спиннера на Homepage: ставим до старта,
    # снимаем всегда (даже при ошибке), иначе спиннер зависнет.
    _set_running(True)
    try:
        code = main()
    finally:
        _set_running(False)
    raise SystemExit(code)
