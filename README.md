# Trend Checker Bot

Telegram-бот ищет тренды по запросу в Reddit и YouTube, показывает подборку со ссылками и сохраняет заметки в хранилище Obsidian. DeepSeek распределяет результаты по категориям и оценивает их. Если модель недоступна, оценки считает встроенная формула.

## Скриншот

Вывод консольного демо на вымышленных данных.

![Демонстрационный прогон Trend Checker Bot](docs/result.png)

## Запуск в Windows

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -X utf8 run.py --demo
```

Демо работает без ключей и сохраняет заметки в `vault/500 ТРЕНДЫ/_demo/` при стандартной настройке.

Для запуска бота скопируйте `.env.example` в `.env`. Заполните `TELEGRAM_TOKEN` токеном от @BotFather, `TELEGRAM_ALLOWED` своим числовым Telegram ID, `APIFY_TOKEN` для Reddit и `YOUTUBE_API_KEY` для YouTube. `DEEPSEEK_API_KEY` включает ИИ-оценку. Если оставить `TELEGRAM_ALLOWED` пустым, бот будет доступен всем.

```powershell
.\.venv\Scripts\python.exe -X utf8 bot.py
```

В Telegram отправьте `/start`, `/search <запрос>` или `/top`. Обычное сообщение запускает поиск за месяц по двум источникам. Списки сабреддитов и пороги находятся в `config.yaml`. Чтобы направить заметки в существующее хранилище Obsidian, задайте `TREND_VAULT_DIR` в `.env`.
