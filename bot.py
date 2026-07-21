"""Телеграм-бот трендчекера — витрина результатов прямо в чат.

Переиспользует всё ядро проекта без изменений:
  sources/apify_reddit.py  — сбор постов Reddit через Apify
  enrich.py                — ИИ-раскладка (DeepSeek): чистка, категории, балл
  score.py                 — формульный fallback без ИИ-ключа
  model.py / config.yaml   — модель тренда и конфиг

Бот меняет только «витрину»: вместо .md + Obsidian Base шлёт список
трендов сообщением в Telegram. Ядро (Apify + DeepSeek) — то же самое.

Запуск:  .venv/Scripts/python.exe bot.py
Токен бота положи в .env как TELEGRAM_TOKEN (взять у @BotFather).
"""
from __future__ import annotations

import asyncio
import html
import os
import sys

import yaml
from dotenv import load_dotenv

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from sources import apify_reddit as reddit_source
from sources import youtube as youtube_source
import score
import writer

try:
    from telegram import (InlineKeyboardButton, InlineKeyboardMarkup, Update,
                          constants)
    from telegram.ext import (Application, CommandHandler, CallbackQueryHandler,
                              ContextTypes, MessageHandler, filters)
except ImportError:
    sys.exit("Нет python-telegram-bot. Установи:\n"
             "  .venv/Scripts/python.exe -m pip install \"python-telegram-bot>=21\"")

# --- Настройки ---
PERIOD_LABEL = {"week": "неделю", "month": "месяц"}
TOP_N = 12                 # сколько трендов показывать в чате
DEFAULT_PERIOD = "month"   # месяц = стандарт (за неделю больше сырого)
VAULT_CAP = 100            # максимум трендов в ленте Obsidian (старые снизу режутся)


def load_config() -> dict:
    with open(os.path.join(HERE, "config.yaml"), encoding="utf-8") as f:
        return yaml.safe_load(f)


def vault_root() -> str:
    # _bot лежит в "<vault>/500 ТРЕНДЫ/_bot" -> поднимаемся на 2 уровня.
    return os.path.dirname(os.path.dirname(HERE))


def _allowed_ids() -> set[int]:
    """Кому можно пользоваться ботом (защита Apify-баланса от чужих).
    TELEGRAM_ALLOWED=123,456 в .env. Пусто = разрешено всем."""
    raw = os.getenv("TELEGRAM_ALLOWED", "").strip()
    ids = set()
    for part in raw.replace(";", ",").split(","):
        part = part.strip()
        if part.lstrip("-").isdigit():
            ids.add(int(part))
    return ids


def _is_allowed(update: Update) -> bool:
    u = update.effective_user
    uid = u.id if u else None
    uname = ("@" + u.username) if (u and u.username) else "?"
    # Лог ID каждого обращения — чтобы владелец узнал свой ID и вписал
    # его в TELEGRAM_ALLOWED (первичная настройка доступа).
    print(f"  обращение от id={uid} ({uname})")
    allowed = _allowed_ids()
    if not allowed:            # список пуст = доступ всем (режим настройки)
        return True
    return uid in allowed


async def _deny(update: Update) -> None:
    """Вежливый отказ чужому + подсказка владельцу в консоль."""
    if update.effective_message:
        await update.effective_message.reply_text(
            "🔒 Это личный бот. Доступ только у владельца.")


# --- Форматирование ответа ---
CATEGORY_EMOJI = {
    "3D": "🧊", "ВИЗУАЛ И ГРАФИКА": "🎨", "ВИДЕО И АНИМАЦИЯ": "🎬",
    "КОД И ИИ": "🤖", "КОНТЕНТ": "📺", "РАЗНОЕ": "•",
}
SOURCE_ICON = {"reddit": "👽", "youtube": "▶️"}


def _fmt_trends(trends: list, query: str, period: str,
                raw_count: int = 0) -> str:
    """Собирает список трендов в одно HTML-сообщение для Telegram."""
    if not trends:
        if raw_count > 0:
            # Источник что-то нашёл, но ИИ всё отсеял как не по теме.
            return (f"Нашлось {raw_count} постов/видео, но ни один не по теме "
                    f"«{html.escape(query)}» — всё отсеяно как нерелевантное.\n\n"
                    "Попробуй запрос конкретнее или на английском: напр. "
                    "<code>minecraft animation blender</code> вместо "
                    "<code>minecraft cartoon</code>.")
        return ("Ничего не вернулось по этому запросу. Попробуй другие слова "
                "или период.")

    head_q = f"«{html.escape(query)}»" if query else "тренды по темам"
    per = PERIOD_LABEL.get(period, period)
    lines = [f"🔥 <b>Тренды: {head_q}</b> · за {per}\n"]

    for t in trends[:TOP_N]:
        src = SOURCE_ICON.get(t.source, "•")
        cat = CATEGORY_EMOJI.get(t.category, "•")
        title = html.escape(t.title)
        url = t.url or "https://reddit.com"
        lines.append(f"<b>{t.score}</b> · <a href=\"{html.escape(url)}\">{title}</a>")

        # Метрики зависят от источника: у YouTube просмотры + outlier/vsr,
        # у Reddit апвоты + голосов/час.
        meta = f"   {src} {cat} {html.escape(t.category)}"
        if t.source == "youtube":
            meta += f" · 👁 {_human(t.volume)}"
            outlier = t.extra.get("outlier", 0)
            vsr = t.extra.get("vsr", 0)
            if outlier:
                meta += f" · ×{outlier} к среднему"
            if vsr:
                meta += f" · {vsr} на подписчика"
        else:
            meta += f" · ⬆ {_human(t.volume)}"
            sph = t.extra.get("score_per_hour", 0)
            if sph:
                meta += f" · {sph}/ч"
        lines.append(meta)

        why = t.extra.get("why", "")
        if why:
            lines.append(f"   <i>{html.escape(why)}</i>")
        lines.append("")

    return "\n".join(lines).strip()


def _human(n: int) -> str:
    """1234567 -> 1.2M, 12345 -> 12.3K — компактно для метрик."""
    try:
        n = int(n)
    except (TypeError, ValueError):
        return str(n)
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}K"
    return str(n)


# Источники: имя -> модуль (у обоих одинаковый интерфейс search/fetch).
SOURCES = {"reddit": reddit_source, "youtube": youtube_source}


def _gather(cfg: dict, query: str, source: str) -> list:
    """Собирает сырьё из выбранного источника (reddit/youtube/both).
    Ошибка одного источника в режиме both не рушит второй."""
    names = ["reddit", "youtube"] if source == "both" else [source]
    raw: list = []
    for name in names:
        mod = SOURCES.get(name)
        if not mod:
            continue
        try:
            raw.extend(mod.search(cfg, query) if query else mod.fetch(cfg))
        except Exception as e:
            print(f"  источник {name} ошибка: {e}")
    return raw


# --- Ядро: сбор + ИИ-раскладка (блокирующее, в отдельном потоке) ---
def _run_pipeline(query: str, period: str,
                  source: str = "reddit") -> tuple[list, int]:
    """Синхронный пайплайн (сбор + DeepSeek). Вызывать через to_thread,
    чтобы не блокировать event loop бота. Возвращает (тренды, сколько
    сырых постов пришло) — второе нужно, чтобы отличить «источник ничего
    не дал» от «ИИ всё отсеял как нерелевантное»."""
    load_dotenv(os.path.join(HERE, ".env"))
    cfg = load_config()
    cfg["reddit"]["time_filter"] = period

    trends = _gather(cfg, query, source)

    raw_count = len(trends)
    if not trends:
        return [], 0

    # ИИ-раскладка; при сбое — формульный балл.
    try:
        import enrich
        trends = enrich.enrich(trends)
    except Exception as e:
        print(f"ИИ ошибка, fallback на формулу: {e}")
        trends = score.apply(trends)

    # Лента в Obsidian: ДОБАВЛЯЕМ к прежним (не чистим), режем хвост >100.
    # Сбой записи в vault не должен ронять ответ в ТГ — ловим отдельно.
    try:
        min_score = int(cfg.get("min_trend_score", 60))
        added = writer.append_capped(
            trends, vault_root(), cfg["output_dir"],
            min_score=min_score, cap=VAULT_CAP)
        print(f"  в ленту Obsidian добавлено: {added}")
    except Exception as e:
        print(f"Запись в vault не удалась (в ТГ это не влияет): {e}")
    return trends, raw_count


SOURCE_LABEL = {"reddit": "Reddit", "youtube": "YouTube", "both": "Reddit+YouTube"}


async def _do_search(update: Update, context: ContextTypes.DEFAULT_TYPE,
                     query: str, period: str, source: str = "both",
                     status_msg=None) -> None:
    """Общий сценарий: показать «ищу», прогнать пайплайн, показать список."""
    chat = update.effective_chat
    per = PERIOD_LABEL.get(period, period)
    src = SOURCE_LABEL.get(source, source)
    label = f"«{query}»" if query else "тренды по темам"
    status = f"⏳ Ищу {label} · {src} · за {per}…"
    if status_msg is None:
        status_msg = await context.bot.send_message(chat.id, status)
    else:
        await status_msg.edit_text(status)

    await context.bot.send_chat_action(chat.id, constants.ChatAction.TYPING)
    try:
        trends, raw_count = await asyncio.to_thread(
            _run_pipeline, query, period, source)
    except Exception as e:
        await status_msg.edit_text(f"✗ Ошибка: {html.escape(str(e))}")
        return

    text = _fmt_trends(trends, query, period, raw_count)
    # Telegram лимит сообщения ~4096 симв. — режем аккуратно.
    if len(text) > 4000:
        text = text[:3990] + "\n…"
    await status_msg.edit_text(
        text, parse_mode=constants.ParseMode.HTML,
        disable_web_page_preview=True)


# --- Хендлеры команд ---
async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_allowed(update):
        await _deny(update)
        return
    await update.message.reply_text(
        "🔥 <b>Трендчекер</b>\n\n"
        "• Пришли любой текст — тренды за месяц по Reddit+YouTube.\n"
        "• <code>/search запрос</code> — с выбором источника и периода.\n"
        "• <code>/top</code> — сбор по темам (Reddit сабы + YouTube).\n\n"
        "Источники: 👽 Reddit (Apify) · ▶️ YouTube (Data API). "
        "Раскладка: DeepSeek ИИ.",
        parse_mode=constants.ParseMode.HTML)


async def cmd_top(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_allowed(update):
        await _deny(update)
        return
    await _do_search(update, context, query="", period=DEFAULT_PERIOD,
                     source="both")


async def cmd_search(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/search запрос — спрашивает период кнопками."""
    if not _is_allowed(update):
        await _deny(update)
        return
    query = " ".join(context.args).strip()
    if not query:
        await update.message.reply_text(
            "Напиши запрос после команды, напр.:\n"
            "<code>/search minecraft meme animation</code>",
            parse_mode=constants.ParseMode.HTML)
        return
    # Запрос кладём в user_data, кнопки вернут источник и период.
    context.user_data["pending_query"] = query
    kb = InlineKeyboardMarkup([[
        InlineKeyboardButton("👽 Reddit", callback_data="src:reddit"),
        InlineKeyboardButton("▶️ YouTube", callback_data="src:youtube"),
        InlineKeyboardButton("Оба", callback_data="src:both"),
    ]])
    await update.message.reply_text(
        f"Источник для «{html.escape(query)}»?", reply_markup=kb,
        parse_mode=constants.ParseMode.HTML)


async def on_source_button(update: Update,
                           context: ContextTypes.DEFAULT_TYPE) -> None:
    """Нажата кнопка выбора источника -> спрашиваем период."""
    if not _is_allowed(update):
        return
    q = update.callback_query
    await q.answer()
    source = q.data.split(":", 1)[1]
    context.user_data["pending_source"] = source
    kb = InlineKeyboardMarkup([[
        InlineKeyboardButton("За неделю", callback_data="per:week"),
        InlineKeyboardButton("За месяц", callback_data="per:month"),
    ]])
    await q.message.edit_text(
        f"{SOURCE_LABEL.get(source, source)} · период?", reply_markup=kb)


async def on_period_button(update: Update,
                           context: ContextTypes.DEFAULT_TYPE) -> None:
    """Нажата кнопка выбора периода -> запускаем поиск."""
    if not _is_allowed(update):
        return
    q = update.callback_query
    await q.answer()
    period = q.data.split(":", 1)[1]
    query = context.user_data.get("pending_query", "")
    source = context.user_data.get("pending_source", "both")
    context.user_data.pop("pending_query", None)
    context.user_data.pop("pending_source", None)
    # Редактируем то же сообщение с кнопками -> в статус поиска.
    await _do_search(update, context, query, period, source,
                     status_msg=q.message)


async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Любой обычный текст = быстрый поиск за месяц (стандарт)."""
    if not _is_allowed(update):
        await _deny(update)
        return
    query = (update.message.text or "").strip()
    if not query:
        return
    # Текст без команды = быстрый поиск за месяц по обоим источникам.
    await _do_search(update, context, query, DEFAULT_PERIOD, source="both")


async def _post_init(app: Application) -> None:
    """Регистрирует список команд в Telegram — тогда при вводе «/» бот
    показывает меню с подсказками. Делается один раз при старте."""
    from telegram import BotCommand
    await app.bot.set_my_commands([
        BotCommand("search", "Поиск с выбором периода (неделя/месяц)"),
        BotCommand("top", "Топ по моим сабреддитам из config"),
        BotCommand("start", "Справка по боту"),
    ])
    print("  команды зарегистрированы (меню по «/»)")


def main() -> None:
    load_dotenv(os.path.join(HERE, ".env"))
    token = os.getenv("TELEGRAM_TOKEN")
    if not token:
        sys.exit("Нет TELEGRAM_TOKEN в .env. Создай бота у @BotFather в "
                 "Telegram, скопируй токен и впиши:\n"
                 "  TELEGRAM_TOKEN=123456:ABC-...")

    app = Application.builder().token(token).post_init(_post_init).build()
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_start))
    app.add_handler(CommandHandler("top", cmd_top))
    app.add_handler(CommandHandler("search", cmd_search))
    app.add_handler(CallbackQueryHandler(on_source_button, pattern=r"^src:"))
    app.add_handler(CallbackQueryHandler(on_period_button, pattern=r"^per:"))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))

    print("Бот запущен. Открой его в Telegram и напиши /start. "
          "Останов — Ctrl+C.")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
