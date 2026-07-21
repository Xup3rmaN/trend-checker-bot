# Трендбот (MVP: Reddit + ИИ-раскладчик)

Собирает тренды → ИИ раскладывает по категориям → пишет `.md`-заметки →
Obsidian Base `Trends.base` рисует панель на Homepage.

## Архитектура

```
Python-бот (тупо стягивает) → raw/latest.json → ИИ-раскладчик (Claude API) → .md → Base
```

- **Сборщик** (`sources/`) — только «сходить в API и сохранить».
- **ИИ-раскладчик** (`enrich.py`) — чистит, категоризует, дедуплицирует,
  ставит осмысленный балл по СМЫСЛУ заголовка (метрик у Apify-lite нет) и
  пишет «почему это тренд». Модель: DeepSeek (`deepseek-chat`, очень дёшево).
- **Отказоустойчивость** — если ИИ недоступен (нет ключа/кредитов), бот
  автоматически падает на формульную раскладку (`score.py`). Кнопка не ломается.

## Что уже готово
- Пайплайн: `run.py` → `sources/` → (`enrich.py` | `score.py`) → `writer.py`
- Демо: `run.bat --demo` (или `python run.py --demo`)
- `Trends.base` с видами: 🔥 Топ, 🃏 Карточки, 📈 По объёму, 🗂 По категории, 👽 Reddit
- Кнопка на Homepage (через Shell Commands) — запускает с `--ai`

## Источник Reddit — через Apify
Reddit с 2025 закрыл саморегистрацию API («Responsible Builder Policy»),
поэтому используем готовый актор **trudax/reddit-scraper-lite** на Apify.
Если получишь одобрение Reddit — в `run.py` переключи импорт обратно на
`reddit_source` (прямой PRAW-коннектор оставлен в коде).

## Шаг 1. Ключи
Скопируй `.env.example` → `.env` и заполни:
- **Apify** (источник Reddit): apify.com → Settings → Integrations → API token
  ```
  APIFY_TOKEN=...
  ```
- **DeepSeek** (для ИИ-раскладки): https://platform.deepseek.com → API keys
  ```
  DEEPSEEK_API_KEY=...
  ```

## Шаг 2. Запуск
- `run.bat` — сбор топ-постов сабреддитов + ИИ-раскладка (по умолчанию `--ai`)
- `run.bat --search "запрос"` — ПОИСК по ключевым словам по всему Reddit.
  Замещает поисковые тренды на главной, прошлые уезжают в `_archive/search/`.
  Регулярные тренды (по сабам) не трогаются.
- `run.bat --demo` — демо-данные, формульная раскладка

Поиск: тренды помечаются `query:` (по какому запросу найдены) и тегом `search`.
В Base есть отдельный вид «🔍 Поиск». Оффтоп не фильтруется — ИИ отсеет
нерелевантное, остальное решаешь сам.

## Шаг 3. Кнопка на Homepage
1. Settings → **Shell commands** → New shell command.
2. Команда (абсолютный путь!): `"g:\My Drive\VALUES\500 ТРЕНДЫ\_bot\run.bat"`
3. Alias: `Trendbot`. Возьми `id` команды (⚙️) и впиши в `HOMEPAGE.md`
   вместо `shell-command-TRENDBOT_ID`.

## Стоимость ИИ-раскладки
~35 трендов ≈ доли цента за запуск на DeepSeek (`deepseek-chat`).
Модель меняется строкой `MODEL` в `enrich.py`.

## Настройка источников
`config.yaml` → секция `reddit`: сабреддиты по категориям, listing, min_score.

## Дальше (этап 2)
- `sources/gtrends.py` — Google Trends через SerpApi
- `sources/vidiq.py` — VidIQ MCP (`https://mcp.vidiq.com/mcp`, OAuth) или YouTube Data API
- Архивация устаревших трендов (`stale_after_days`)
