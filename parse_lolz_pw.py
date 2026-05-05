import os, re, csv, json, pathlib
from typing import Optional
from urllib.parse import urlparse, parse_qs, urlencode
from dotenv import load_dotenv
from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

load_dotenv()

SEARCH_URL  = os.getenv("SEARCH_URL", "https://lolz.live/search/?q=%D0%BF%D0%BB%D0%B0%D1%82%D0%B5%D0%B6%D0%BD%D0%B0%D1%8F+%D1%81%D0%B8%D1%81%D0%BA%D0%B5%D0%BC%D0%B0&o=date".replace("СК","СТ"))  # страховка от расклейки
HTTP_COOKIE = os.getenv("HTTP_COOKIE", "")
DEFAULT_Q   = os.getenv("SEARCH_QUERY", "платежная система")
HEADLESS    = os.getenv("HEADLESS") == "1"
NO_SANDBOX  = os.getenv("NO_SANDBOX") == "1"


def cookies_from_env():
    raw = HTTP_COOKIE or ""
    out = []
    for part in raw.split(";"):
        part = part.strip()
        if not part or "=" not in part:
            continue
        name, value = part.split("=", 1)
        out.append({"name": name.strip(), "value": value.strip(), "domain": "lolz.live", "path": "/"})
    return out


def extract_query(url: str) -> str:
    try:
        parsed = urlparse(url)
        return parse_qs(parsed.query).get("q", [DEFAULT_Q])[0]
    except Exception:
        return DEFAULT_Q


def url_for_page(current_url: str, page_no: int) -> str:
    pr = urlparse(current_url)
    qs = parse_qs(pr.query)
    qs.pop("page", None)
    if page_no > 1:
        qs["page"] = [str(page_no)]
    return pr._replace(query=urlencode(qs, doseq=True)).geturl()


def detect_last_page(page) -> int:
    nums = page.eval_on_selector_all(
        "nav.pageNav a[href*='page='], .pageNav a[href*='page=']",
        "els => els.map(e => { try { return parseInt(new URL(e.href).searchParams.get('page') || '0'); } catch { return 0; } })",
    )
    nums = [n for n in nums if isinstance(n, int) and n > 0]
    return max(nums) if nums else 1


def thread_id_from_url(u: str) -> Optional[str]:
    m = re.search(r"/threads/(\d+)", u or "")
    return m.group(1) if m else None


# быстрый запуск браузера (без playwright install)
def launch_browser(p):
    headless = HEADLESS
    args = ["--disable-blink-features=AutomationControlled"]
    if NO_SANDBOX:
        args.append("--no-sandbox")
    if headless:
        args.append("--headless=new")

    CANDIDATES = [
        os.getenv("CHROME_PATH"),
        "/usr/bin/google-chrome",
        "/usr/bin/chromium-browser",
        "/usr/bin/chromium",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    for path in CANDIDATES:
        if path and os.path.exists(path):
            try:
                return p.chromium.launch(executable_path=path, headless=headless, args=args)
            except Exception:
                pass
    try:
        return p.chromium.launch(channel="chrome", headless=headless, args=args)
    except Exception:
        return p.chromium.launch(headless=headless, args=args)


def main():
    OUT = pathlib.Path("out/lolz_threads_new.csv")
    pathlib.Path("out").mkdir(parents=True, exist_ok=True)
    pathlib.Path("data").mkdir(parents=True, exist_ok=True)

    q = extract_query(SEARCH_URL)

    with sync_playwright() as p:
        browser = launch_browser(p)
        context = browser.new_context(
            user_agent=("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/137.0.0.0 Safari/537.36"),
            locale="ru-RU",
            ignore_https_errors=True,
        )
        context.set_default_timeout(60_000)

        # блокируем тяжёлые ресурсы
        def _block(route):
            rt = route.request.resource_type
            if rt in ("image", "media", "font"):
                return route.abort()
            url = route.request.url
            bad = ("googletagmanager.com", "google-analytics.com", "doubleclick.net", "gstatic.com", "youtube.com")
            if any(b in url for b in bad):
                return route.abort()
            return route.continue_()
        context.route("**/*", _block)

        if HTTP_COOKIE:
            context.add_cookies(cookies_from_env())

        page = context.new_page()
        page.set_extra_http_headers({"Accept-Language": "ru-RU,ru;q=0.9", "Referer": "https://lolz.live/"})

        # главная поиск submit
        try:
            page.goto("https://lolz.live/", wait_until="commit", timeout=30_000)
        except PWTimeout:
            pass

        try:
            page.goto("https://lolz.live/search/", wait_until="domcontentloaded", timeout=30_000)
            inp = page.locator("form[action*='/search/'] input[name='keywords'], input[name='keywords'], input[name='q']")
            inp.fill(q, timeout=5_000)
            try:
                page.locator("form[action*='/search/'] button[type='submit']").click(timeout=2_000)
            except Exception:
                inp.press("Enter")
        except Exception:
            try:
                page.goto(SEARCH_URL, wait_until="domcontentloaded", timeout=30_000)
            except PWTimeout:
                pass

        # сортировка по дате
        try:
            u = urlparse(page.url); qs = parse_qs(u.query)
            if qs.get("o", ["relevance"])[0] != "date":
                qs["o"] = ["date"]
                page.goto(u._replace(query=urlencode(qs, doseq=True)).geturl(),
                          wait_until="domcontentloaded", timeout=30_000)
        except Exception:
            pass

        # скролл
        for _ in range(2):
            page.mouse.wheel(0, 1600)
            page.wait_for_timeout(180)

        # сбор по страницам
        tid_rx = re.compile(r"/threads/(\d+)")
        host = urlparse(page.url).netloc

        def collect_titles_on_page():
            title_by_id, order_ids = {}, []
            results = page.evaluate("""
(() => Array.from(document.querySelectorAll('div.contentRow-title a'))
  .map(a => ({ href: a.href || '', text: (a.textContent || '').trim() })))()
""")
            for l in results:
                m = tid_rx.search(l.get("href") or "")
                if not m: continue
                tid = m.group(1)
                if tid in title_by_id: continue
                title_by_id[tid] = l.get("text") or ""
                order_ids.append(tid)

            if not order_ids:
                hrefs = page.evaluate("() => Array.from(document.querySelectorAll('a')).map(a => a.href || '')")
                for href in hrefs:
                    m = tid_rx.search(href or "")
                    if not m: continue
                    tid = m.group(1)
                    if tid in title_by_id: continue
                    title_by_id[tid] = ""
                    order_ids.append(tid)
            return title_by_id, order_ids

        last_page = detect_last_page(page)
        seen_ids_accum, global_titles, order = set(), {}, []

        def add_batch(tmap, ids):
            for tid in ids:
                if tid in seen_ids_accum: continue
                seen_ids_accum.add(tid); order.append(tid)
                global_titles[tid] = tmap.get(tid, "")

        tmap, ids = collect_titles_on_page()
        add_batch(tmap, ids)
        for pno in range(2, last_page + 1):
            page.goto(url_for_page(page.url, pno), wait_until="domcontentloaded", timeout=30_000)
            page.mouse.wheel(0, 1400); page.wait_for_timeout(150)
            tmap, ids = collect_titles_on_page()
            add_batch(tmap, ids)

        rows = [{"title": (global_titles.get(tid) or "(без заголовка)"),
                 "url": f"https://{host}/threads/{tid}/"} for tid in order]

        # фильтр только новые
        SEEN_PATH = pathlib.Path("data/seen_ids.json")
        if SEEN_PATH.exists():
            try:
                seen = set(json.loads(SEEN_PATH.read_text()))
            except Exception:
                seen = set()
        else:
            seen = set()

        if not seen:
            for r in rows:
                tid = thread_id_from_url(r["url"])
                if tid: seen.add(tid)
            SEEN_PATH.write_text(json.dumps(sorted(seen), ensure_ascii=False))
            rows = []  # первый запуск не шлём старое
        else:
            new_rows = []
            for r in rows:
                tid = thread_id_from_url(r["url"])
                if not tid or tid in seen: continue
                new_rows.append(r); seen.add(tid)
            rows = new_rows
            SEEN_PATH.write_text(json.dumps(sorted(seen), ensure_ascii=False))

        # записываем или очищаем CSV (чтоб не залипало вчерашнее)
        if rows:
            OUT.parent.mkdir(parents=True, exist_ok=True)
            with OUT.open("w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=["title", "url"])
                w.writeheader(); w.writerows(rows)
        else:
            try: OUT.unlink()
            except FileNotFoundError: pass

        context.close(); browser.close()


if __name__ == "__main__":
    main()
