# lolz_payment_bot

Телеграм-бот, который ищет новые темы по ключевым фразам на lolz.live и присылает ссылки в чат. Парсинг — через Playwright (Chromium), бот — на python-telegram-bot.

## Структура

- `main.py` — телеграм-бот (команды, кнопки, запуск парсера).
- `parse_lolz_pw.py` — парсер выдачи поиска lolz.live на Playwright.
- `data/queries.txt` — список ключевых фраз.
- `data/seen_ids.json` — ID уже виденных тем (чтобы не слать повторно).
- `out/lolz_threads_new.csv` — результат последнего запуска (только новые темы).

## Установка

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
playwright install chromium
```

## Настройка

Создай файл `.env` в корне проекта:

```
BOT_TOKEN=токен_телеграм_бота
SEARCH_URL=https://lolz.live/search/?q=платежная+система&o=date
HTTP_COOKIE="xf_user=...; xf_session=...; xf_csrf=..."
```

- `BOT_TOKEN` — получить у `@BotFather`.
- `HTTP_COOKIE` — куки авторизации lolz.live (скопировать из браузера, нужны `xf_user`, `xf_session`, `xf_csrf`).
- `SEARCH_URL` — стартовая ссылка поиска (можно оставить дефолтную).

`.env` уже в `.gitignore` — в репозиторий не попадёт.

## Запуск

```bash
python main.py
```

## Команды бота

- `/start` — справка.
- `/keywords` — выбрать ключевую фразу кнопкой.
- `/add <фраза>` — добавить фразу.
- `/del <№|фраза>` — удалить фразу.
- `/scan` — поиск по дефолтной фразе.
- `/scan <фраза>` — разовый поиск по любой фразе.

## Как работает

1. Бот запускает `parse_lolz_pw.py` как подпроцесс с переменными окружения.
2. Парсер логинится по cookies, листает страницы поиска, собирает ID тем.
3. Новые ID (которых нет в `data/seen_ids.json`) пишутся в `out/lolz_threads_new.csv`.
4. Бот читает CSV и шлёт ссылки в чат.

При первом запуске все найденные темы считаются «уже виденными» — повторных оповещений за прошлые сообщения не будет.
