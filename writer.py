"""Запись трендов в .md-заметки с YAML-frontmatter под Obsidian Bases."""
from __future__ import annotations

import os
import re

import yaml

from model import Trend

SOURCE_EMOJI = {"reddit": "👽", "youtube": "▶️", "google_trends": "📈"}


def _safe_filename(name: str) -> str:
    name = re.sub(r'[\\/:*?"<>|#\^\[\]]', "", name)
    name = re.sub(r"\s+", " ", name).strip()
    return name[:90] or "trend"


def _frontmatter(t: Trend) -> str:
    fm = {
        "type": "trend",
        "source": t.source,
        "title": t.title,
        "keyword": t.keyword,
        "category": t.category,
        "score": t.score,
        "volume": t.volume,
        "comments": t.comments,
        "growth": t.growth,
        "sph": t.extra.get("score_per_hour", 0),   # голосов/час — сигнал горячести
        "url": t.url,
        "created": t.extra.get("created", ""),   # дата публикации поста
        "captured": t.captured,
        "subreddit": t.extra.get("subreddit", ""),
        "query": t.extra.get("query", ""),   # непусто = найдено поиском
        "why": t.extra.get("why", ""),
        "tags": ["trend", t.source] + (["search"] if t.extra.get("query") else []),
    }
    body = yaml.safe_dump(fm, allow_unicode=True, sort_keys=False)
    return f"---\n{body}---\n"


def _archive_stale(out: str, stale_days: int) -> int:
    """Переносит устаревшие тренды (captured старше N дней) в _archive/.
    НЕ удаляет — сохраняет для анализа динамики. Трогает только 'type: trend'."""
    import datetime
    import shutil

    archive = os.path.join(out, "_archive")
    cutoff = datetime.date.today() - datetime.timedelta(days=stale_days)
    moved = 0
    for name in os.listdir(out):
        if not name.endswith(".md"):
            continue
        path = os.path.join(out, name)
        try:
            with open(path, encoding="utf-8") as f:
                head = f.read(400)
            if "type: trend" not in head:
                continue
            m = re.search(r"captured:\s*'?(\d{4}-\d{2}-\d{2})'?", head)
            if not m:
                continue
            captured = datetime.date.fromisoformat(m.group(1))
            if captured < cutoff:
                os.makedirs(archive, exist_ok=True)
                shutil.move(path, os.path.join(archive, name))
                moved += 1
        except (OSError, ValueError):
            pass
    return moved


def _unique_dest(folder: str, name: str) -> str:
    """Путь в folder, не затирающий существующий файл: при коллизии
    добавляет -2, -3… Иначе shutil.move на Windows падает OSError и
    файл молча остаётся на панели (причина накопления прошлых запросов)."""
    dest = os.path.join(folder, name)
    if not os.path.exists(dest):
        return dest
    stem, ext = os.path.splitext(name)
    i = 2
    while os.path.exists(os.path.join(folder, f"{stem}-{i}{ext}")):
        i += 1
    return os.path.join(folder, f"{stem}-{i}{ext}")


def _archive_all_previous(out: str) -> int:
    """Убирает с главной ВСЕ прошлые тренды в датированный архив
    _archive/YYYY-MM-DD_HHMMSS/ (сохранены для истории). Каждый поиск =
    чистая панель. Личные заметки (без 'type: trend') не трогает.
    Подпапка со временем запуска — чтобы несколько поисков за день не
    конфликтовали именами; при коллизии файла добавляется суффикс."""
    import datetime
    import shutil
    stamp = datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S")
    dated = os.path.join(out, "_archive", stamp)
    moved = 0
    for name in os.listdir(out):
        if not name.endswith(".md"):
            continue
        path = os.path.join(out, name)
        try:
            with open(path, encoding="utf-8") as f:
                head = f.read(500)
            if "type: trend" not in head:
                continue
            os.makedirs(dated, exist_ok=True)
            shutil.move(path, _unique_dest(dated, name))
            moved += 1
        except (OSError, ValueError):
            pass
    return moved


def _note_body(t: Trend) -> str:
    """Полный текст .md-заметки тренда (frontmatter + тело)."""
    content = _frontmatter(t)
    content += f"\n# {t.title}\n\n"
    content += f"**Источник:** {t.source}"
    if t.extra.get("subreddit"):
        content += f" · r/{t.extra['subreddit']}"
    content += f"\n**Балл:** {t.score}/100 · **Объём:** {t.volume} · "
    content += f"**Комментов:** {t.comments}"
    sph = t.extra.get("score_per_hour")
    if sph:
        content += f" · **Голосов/час:** {sph}"
    content += "\n\n"
    if t.extra.get("why"):
        content += f"> {t.extra['why']}\n\n"
    content += f"[🔗 Открыть источник]({t.url})\n"
    return content


def _captured_of(path: str) -> str:
    """Момент сбора (captured) из frontmatter — для сортировки ленты.
    Ловит и дату+время (новый формат), и просто дату (старые заметки).
    Пусто -> старая заметка без поля, считаем самой старой."""
    try:
        with open(path, encoding="utf-8") as f:
            head = f.read(600)
        m = re.search(r"captured:\s*'?(\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2})?)'?",
                      head)
        return m.group(1) if m else ""
    except OSError:
        return ""


def append_capped(trends: list[Trend], vault_root: str, output_dir: str,
                  min_score: int = 60, cap: int = 100) -> int:
    """Режим ЛЕНТЫ (для ТГ-бота): НЕ чистит панель, а ДОБАВЛЯЕТ новые
    тренды к уже лежащим. Если общее число > cap — самые старые (по
    captured) уезжают в _archive/overflow/ (не удаляются). Дубликат
    (тот же slug) перезаписывается свежими score/captured, не плодится.
    Пишет только score >= min_score; ниже — в _archive/low."""
    out = os.path.join(vault_root, output_dir)
    low_dir = os.path.join(out, "_archive", "low")
    os.makedirs(out, exist_ok=True)

    # Карта уже лежащих трендов по URL (уникален для поста) -> имя файла.
    # URL надёжнее slug: короткий slug ловит ложные совпадения заголовков.
    existing: dict[str, str] = {}
    for name in os.listdir(out):
        if not name.endswith(".md"):
            continue
        try:
            with open(os.path.join(out, name), encoding="utf-8") as f:
                head = f.read(700)
            if "type: trend" not in head:
                continue
            m = re.search(r"url:\s*(\S+)", head)
            if m:
                existing[m.group(1).strip()] = name
        except OSError:
            pass

    written = low = 0
    for t in trends:
        emoji = SOURCE_EMOJI.get(t.source, "•")
        fname = f"{emoji} {_safe_filename(t.title)} — {t.slug()[:8]}.md"

        if t.score < min_score:
            os.makedirs(low_dir, exist_ok=True)
            with open(_unique_dest(low_dir, fname), "w", encoding="utf-8") as f:
                f.write(_note_body(t))
            low += 1
            continue

        key = (t.url or "").strip()
        # Дубль уже в ленте (тот же URL) -> обновляем на месте.
        if key and key in existing:
            path = os.path.join(out, existing[key])
        else:
            path = _unique_dest(out, fname)
            if key:
                existing[key] = os.path.basename(path)
            written += 1
        with open(path, "w", encoding="utf-8") as f:
            f.write(_note_body(t))

    trimmed = _trim_to_cap(out, cap)
    if trimmed:
        print(f"  лента > {cap}: старейших в overflow: {trimmed}")
    if low:
        print(f"  ниже порога {min_score} → _archive/low: {low}")
    return written


def _trim_to_cap(out: str, cap: int) -> int:
    """Держит в главной папке не более cap трендов: лишние самые старые
    (по captured) уезжают в _archive/overflow/. История сохраняется."""
    import shutil
    notes = []
    for name in os.listdir(out):
        if not name.endswith(".md"):
            continue
        path = os.path.join(out, name)
        try:
            with open(path, encoding="utf-8") as f:
                if "type: trend" not in f.read(500):
                    continue
        except OSError:
            continue
        notes.append((path, name, _captured_of(path)))
    if len(notes) <= cap:
        return 0
    # Старейшие сверху (пустой captured = самый старый).
    notes.sort(key=lambda x: x[2] or "0000-00-00")
    overflow = os.path.join(out, "_archive", "overflow")
    moved = 0
    for path, name, _ in notes[:len(notes) - cap]:
        os.makedirs(overflow, exist_ok=True)
        try:
            shutil.move(path, _unique_dest(overflow, name))
            moved += 1
        except OSError:
            pass
    return moved


def write_all(trends: list[Trend], vault_root: str, output_dir: str,
              stale_days: int = 30, min_score: int = 60,
              is_search: bool = False) -> int:
    out = os.path.join(vault_root, output_dir)
    low_dir = os.path.join(out, "_archive", "low")
    os.makedirs(out, exist_ok=True)

    # Каждый прогон чистит панель: прошлые тренды -> в датированный архив.
    prev = _archive_all_previous(out)
    if prev:
        print(f"  прошлые тренды в архив: {prev}")

    written = low = 0
    for t in trends:
        emoji = SOURCE_EMOJI.get(t.source, "•")
        fname = f"{emoji} {_safe_filename(t.title)} — {t.slug()[:8]}.md"
        # Ниже порога -> в _archive/low (не на главной, но сохранён)
        if t.score < min_score:
            os.makedirs(low_dir, exist_ok=True)
            path = _unique_dest(low_dir, fname)
            low += 1
        else:
            path = _unique_dest(out, fname)
            written += 1

        with open(path, "w", encoding="utf-8") as f:
            f.write(_note_body(t))

    if low:
        print(f"  ниже порога {min_score} → _archive/low: {low}")
    return written
