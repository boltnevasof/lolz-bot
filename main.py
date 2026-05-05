import os, sys, csv, asyncio, logging
from typing import Optional
from pathlib import Path
from urllib.parse import quote_plus

from dotenv import load_dotenv
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import Application, CommandHandler, CallbackQueryHandler

load_dotenv()
logging.basicConfig(level=logging.INFO)

BASE_DIR = Path(__file__).resolve().parent
PARSE_SCRIPT = str(BASE_DIR / "parse_lolz_pw.py")
DATA_DIR = BASE_DIR / "data"; DATA_DIR.mkdir(parents=True, exist_ok=True)
QUERIES_PATH = DATA_DIR / "queries.txt"

DEFAULT_QUERIES = [
    "платежная система",
    "какую платежную систему выбрать",
    "какая лучше платежная система",
]


def load_queries():
    if QUERIES_PATH.exists():
        lines = [x.strip() for x in QUERIES_PATH.read_text(encoding="utf-8").splitlines()]
        return [x for x in lines if x]
    QUERIES_PATH.write_text("\n".join(DEFAULT_QUERIES), encoding="utf-8")
    return DEFAULT_QUERIES[:]


def save_queries(queries): QUERIES_PATH.write_text("\n".join(queries), encoding="utf-8")


def build_search_url(query: str) -> str:
    return f"https://lolz.live/search/?q={quote_plus(query)}&o=date"


async def run_parser_headless(query: Optional[str] = None):
    env = os.environ.copy()
    env["HEADLESS"] = "1"
    if query:
        env["SEARCH_URL"]   = build_search_url(query)
        env["SEARCH_QUERY"] = query
    proc = await asyncio.create_subprocess_exec(
        sys.executable, PARSE_SCRIPT,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=env
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=120)
    except asyncio.TimeoutError:
        proc.kill()
        return 124, "", "Parser timeout"
    return proc.returncode, (out.decode(errors="ignore") or ""), (err.decode(errors="ignore") or "")


def format_rows(rows, limit=10):
    preview = "\n\n".join(
        f"• {r.get('title') or '(без заголовка)'}\n{r.get('url') or ''}"
        for r in rows[:limit]
    )
    tail = "" if len(rows) <= limit else f"\n\n…и ещё {len(rows)-limit} шт."
    return preview + tail


# прогресс-спиннер
async def spinner(msg, stop_event, prefix="Ищу новые темы"):
    dots = 1
    while not stop_event.is_set():
        try:    await msg.edit_text(f"{prefix}{'.'*dots}")
        except: pass
        dots = 1 if dots == 3 else dots + 1
        await asyncio.sleep(1.2)


# команды
async def start(update, context):
    text = (
        "Привет! Я ищу новые темы на Lolz и присылаю ссылки.\n\n"
        "Команды:\n"
        "• /keywords — выбрать ключевую фразу кнопкой\n"
        "• /add <фраза> — добавить фразу в список\n"
        "• /del <№|фраза> — удалить фразу\n"
        "• /scan — проверить по фразе по умолчанию\n"
        "• /scan <фраза> — разовый поиск по любой фразе\n"
    )
    await update.message.reply_text(text)


async def keywords(update, context):
    queries = load_queries()
    rows = []
    for i, q in enumerate(queries):
        rows.append([
            InlineKeyboardButton(f"🔍 {q[:28]}", callback_data=f"q:{i}"),
            InlineKeyboardButton("🗑", callback_data=f"d:{i}"),
        ])
    await update.message.reply_text("Выберите ключевую фразу:", reply_markup=InlineKeyboardMarkup(rows))


async def pick_keyword(update: Update, context):
    cq = update.callback_query; await cq.answer()
    try:
        idx = int(cq.data.split(":")[1])
    except Exception:
        await cq.edit_message_text("Не удалось распознать кнопку.")
        return
    queries = load_queries()
    if not (0 <= idx < len(queries)):
        await cq.edit_message_text("Фраза не найдена.")
        return
    q = queries[idx]
    msg = await cq.edit_message_text(f"Запускаю поиск по «{q}»…")
    stop = asyncio.Event(); _ = asyncio.create_task(spinner(msg, stop, prefix=f"Ищу по «{q}»"))
    try:
        code, out, err = await run_parser_headless(query=q)
    finally:
        stop.set(); await asyncio.sleep(0)
    if code != 0:
        tail = (err or out)[-900:]
        await msg.edit_text(f"Ошибка парсера (code={code}).\n{tail}")
        return
    rows = []
    path = Path("out/lolz_threads_new.csv")
    if path.exists():
        try:
            with path.open(encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
        except Exception:
            rows = []
    if not rows:
        await msg.edit_text(f"По «{q}» новых тем нет.")
        return
    await msg.edit_text(f"Новые темы по «{q}»:\n\n{format_rows(rows)}", disable_web_page_preview=True)


async def delete_keyword_cb(update: Update, context):
    cq = update.callback_query; await cq.answer()
    try:
        idx = int(cq.data.split(":")[1])
    except Exception:
        await cq.edit_message_text("Не удалось распознать кнопку.")
        return
    queries = load_queries()
    if not (0 <= idx < len(queries)):
        await cq.edit_message_text("Фраза не найдена.")
        return
    removed = queries.pop(idx); save_queries(queries)
    rows = []
    for i, q in enumerate(queries):
        rows.append([
            InlineKeyboardButton(f"🔍 {q[:28]}", callback_data=f"q:{i}"),
            InlineKeyboardButton("🗑", callback_data=f"d:{i}"),
        ])
    await cq.edit_message_text(
        f"Удалила фразу: «{removed}».\n\nВыберите фразу:",
        reply_markup=InlineKeyboardMarkup(rows)
    )


async def add(update, context):
    if not context.args:
        await update.message.reply_text("Использование: /add <фраза>")
        return
    phrase = " ".join(context.args).strip()
    queries = load_queries()
    if phrase in queries:
        await update.message.reply_text("Такая фраза уже есть.")
        return
    queries.append(phrase); save_queries(queries)
    await update.message.reply_text(f"Добавила: «{phrase}». Теперь фраз: {len(queries)}")


async def delete_cmd(update, context):
    if not context.args:
        await update.message.reply_text("Использование: /del <номер> или /del <фраза>")
        return
    queries = load_queries()
    arg = " ".join(context.args).strip()
    removed = None
    # по номеру
    try:
        idx = int(arg)
        if 1 <= idx <= len(queries):
            removed = queries.pop(idx - 1)
    except ValueError:
        pass
    # по точному тексту
    if removed is None and arg in queries:
        queries.remove(arg); removed = arg
    # по частичному совпадению
    if removed is None:
        for q in queries:
            if arg.lower() in q.lower():
                queries.remove(q); removed = q; break
    if removed is None:
        await update.message.reply_text("Не нашла такую фразу.")
        return
    save_queries(queries)
    await update.message.reply_text(f"Удалила: «{removed}». Осталось: {len(queries)}.")


async def scan(update, context):
    q = " ".join(context.args).strip() if context.args else None
    msg = await update.message.reply_text("Запускаю поиск…")
    stop = asyncio.Event(); _ = asyncio.create_task(spinner(msg, stop, prefix="Ищу новые темы"))
    try:
        code, out, err = await run_parser_headless(query=q)
    finally:
        stop.set(); await asyncio.sleep(0)
    if code != 0:
        tail = (err or out)[-900:]
        await msg.edit_text(f"Ошибка парсера (code={code}).\n{tail}")
        return
    rows = []
    path = Path("out/lolz_threads_new.csv")
    if path.exists():
        try:
            with path.open(encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
        except Exception:
            rows = []
    if not rows:
        where = f" по «{q}»" if q else ""
        await msg.edit_text(f"Новых тем нет{where}.")
        return
    where = f" по «{q}»" if q else ""
    await msg.edit_text(f"Нашёл новые темы{where}:\n\n{format_rows(rows)}", disable_web_page_preview=True)


# запуск
async def on_startup(app):
    await app.bot.delete_webhook(drop_pending_updates=True)
    await app.bot.set_my_commands([
        ("start",    "Что я умею"),
        ("keywords", "Выбрать фразу"),
        ("add",      "Добавить фразу"),
        ("del",      "Удалить фразу"),
        ("scan",     "Искать новые темы"),
    ])


def main():
    token = os.getenv("BOT_TOKEN")
    if not token:
        raise SystemExit("Не найден BOT_TOKEN в .env")
    app = Application.builder().token(token).build()
    app.post_init = on_startup

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("keywords", keywords))
    app.add_handler(CallbackQueryHandler(pick_keyword, pattern=r"^q:\d+$"))
    app.add_handler(CallbackQueryHandler(delete_keyword_cb, pattern=r"^d:\d+$"))
    app.add_handler(CommandHandler("add", add))
    app.add_handler(CommandHandler("del", delete_cmd))
    app.add_handler(CommandHandler("scan", scan))

    app.run_polling()


if __name__ == "__main__":
    main()
