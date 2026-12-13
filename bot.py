import os, re, json, hashlib, html
from pathlib import Path
from datetime import datetime, timezone
from urllib.parse import quote
import requests
import feedparser
from bs4 import BeautifulSoup

TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]
STATE_FILE = Path("state.json")
MAX_POSTS_PER_RUN = int(os.getenv("MAX_POSTS_PER_RUN", "5"))

# Google News RSS search feeds: aggregation only; each post links to the publisher's article.
QUERIES = [
    ("Россия • Политика", "Россия политика OR правительство OR Госдума"),
    ("Россия • Экономика", "Россия экономика OR рубль OR инфляция OR нефть"),
    ("Россия • Происшествия", "Россия происшествие OR авария OR пожар OR чрезвычайное"),
    ("СНГ", "СНГ новости Казахстан Беларусь Армения Узбекистан Кыргызстан Молдова"),
    ("Мир • Политика", "мир международная политика OR дипломатия OR выборы"),
    ("Мир • Экономика", "мировая экономика OR рынки OR торговля OR нефть"),
    ("Мир • Происшествия", "мир происшествия OR катастрофа OR землетрясение"),
]

def feed_url(query):
    q = quote(query)
    return f"https://news.google.com/rss/search?q={q}&hl=ru&gl=RU&ceid=RU:ru"

def load_state():
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        return set(data.get("seen", []))
    except Exception:
        return set()

def save_state(seen):
    # Keep only the newest 5000 fingerprints.
    STATE_FILE.write_text(
        json.dumps({"seen": list(seen)[-5000:]}, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )

def clean_text(value):
    soup = BeautifulSoup(value or "", "html.parser")
    text = html.unescape(soup.get_text(" ", strip=True))
    return re.sub(r"\s+", " ", text).strip()

def fingerprint(link, title):
    raw = (link or title).strip().lower().encode("utf-8")
    return hashlib.sha256(raw).hexdigest()

def make_post(section, entry):
    title = clean_text(entry.get("title", ""))
    summary = clean_text(entry.get("summary", ""))
    link = entry.get("link", "")
    if not title or not link:
        return None

    # Short, energetic framing without adding facts not present in the source.
    lead = "⚡"
    if "эконом" in section.lower():
        lead = "💰"
    elif "происшеств" in section.lower():
        lead = "🚨"
    elif "снг" in section.lower():
        lead = "🌐"

    body = summary[:420].rstrip()
    if len(summary) > 420:
        body = body.rsplit(" ", 1)[0] + "…"

    lines = [f"{lead} <b>{html.escape(title)}</b>"]
    if body and body.lower() not in title.lower():
        lines.append(html.escape(body))
    lines += ["", f"📌 <i>{html.escape(section)}</i>", f"🔗 <a href=\"{html.escape(link, quote=True)}\">Источник / подробности</a>"]
    lines += ["", f"<i>Автоматическая подборка • {datetime.now(timezone.utc).strftime('%d.%m.%Y %H:%M UTC')}</i>"]
    return "\n".join(lines)

def send_message(text):
    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    response = requests.post(url, json={
        "chat_id": CHAT_ID,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": False,
    }, timeout=25)
    response.raise_for_status()
    payload = response.json()
    if not payload.get("ok"):
        raise RuntimeError(f"Telegram API error: {payload}")
    return payload

def main():
    seen = load_state()
    candidates = []
    for section, query in QUERIES:
        try:
            parsed = feedparser.parse(feed_url(query))
            for entry in parsed.entries[:20]:
                link = entry.get("link", "")
                title = clean_text(entry.get("title", ""))
                key = fingerprint(link, title)
                if key not in seen:
                    published = entry.get("published_parsed") or entry.get("updated_parsed")
                    # Old feed items are ignored when publication timestamp is available.
                    if published:
                        from time import mktime
                        age_hours = (datetime.now(timezone.utc).timestamp() - mktime(published))
                        if age_hours > 36:
                            continue
                    candidates.append((section, entry, key))
        except Exception as exc:
            print(f"Feed error [{section}]: {exc}")

    # Newest first; limit per run to avoid flooding the channel.
    def timestamp(item):
        entry = item[1]
        parsed = entry.get("published_parsed") or entry.get("updated_parsed")
        if parsed:
            from time import mktime
            return mktime(parsed)
        return 0
    candidates.sort(key=timestamp, reverse=True)

    sent = 0
    for section, entry, key in candidates:
        if sent >= MAX_POSTS_PER_RUN:
            break
        post = make_post(section, entry)
        if not post:
            continue
        try:
            send_message(post)
            seen.add(key)
            sent += 1
            print(f"Published: {entry.get('title', '')}")
        except Exception as exc:
            print(f"Telegram send error: {exc}")
            raise

    save_state(seen)
    print(f"Done. Published {sent} item(s).")

if __name__ == "__main__":
    main()
