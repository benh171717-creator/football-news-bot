"""איסוף כותרות מהמקורות: RSS, דפי חדשות (HTML) וערוצי טלגרם ציבוריים."""
import hashlib
import re
import time
from urllib.parse import urljoin, urlsplit, urlunsplit

import feedparser
import requests
from bs4 import BeautifulSoup

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
TIMEOUT = 20
MIN_TITLE_LEN = 15


def canonical_url(url):
    """מסיר פרמטרי מעקב ו-fragment כדי שאותה כתבה תקבל תמיד אותו מזהה."""
    p = urlsplit(url.strip())
    query = "&".join(
        q for q in p.query.split("&")
        if q and not q.lower().startswith(("utm_", "ref=", "fbclid", "gclid", "ito="))
    )
    return urlunsplit((p.scheme, p.netloc.lower(), p.path, query, ""))


def item_id(url):
    return hashlib.sha1(canonical_url(url).encode()).hexdigest()[:16]


def _get(url):
    r = requests.get(url, headers={"User-Agent": UA, "Accept-Language": "he,en;q=0.8"}, timeout=TIMEOUT)
    r.raise_for_status()
    # אתרים שלא מצהירים על קידוד (למשל ערוץ הספורט) מפוענחים בטעות כ-latin-1
    if r.encoding is None or r.encoding.lower() in ("iso-8859-1", "latin-1"):
        r.encoding = r.apparent_encoding
    return r


def _item(source, title, url, summary="", ts=None):
    url = canonical_url(url)
    return {
        "id": item_id(url),
        "title": " ".join(title.split()),
        "url": url,
        "summary": " ".join(BeautifulSoup(summary or "", "html.parser").get_text(" ").split())[:600],
        "ts": ts or time.time(),
        "source": source["name"],
        "lang": source.get("lang", "en"),
        "prefilter": source.get("prefilter", True),
        "team_hint": source.get("team_hint"),
        "text": None,
    }


def parse_rss(source, content):
    feed = feedparser.parse(content)
    items = []
    for e in feed.entries:
        title, link = e.get("title", ""), e.get("link", "")
        if not link or len(title) < MIN_TITLE_LEN:
            continue
        st = e.get("published_parsed") or e.get("updated_parsed")
        ts = time.mktime(st) - time.timezone if st else None
        items.append(_item(source, title, link, e.get("summary", ""), ts))
    return items


def parse_html_links(source, html):
    pattern = re.compile(source["link_pattern"])
    soup = BeautifulSoup(html, "html.parser")
    best = {}
    for a in soup.find_all("a", href=True):
        href = urljoin(source["url"], a["href"])
        if not pattern.search(href):
            continue
        title = " ".join(a.get_text(" ").split()) or a.get("title", "")
        url = canonical_url(href)
        # אותו קישור מופיע כמה פעמים (תמונה, כותרת) - שומרים את הטקסט הארוך ביותר
        if len(title) > len(best.get(url, "")):
            best[url] = title
    return [_item(source, t, u) for u, t in best.items() if len(t) >= MIN_TITLE_LEN]


def parse_telegram(source, html):
    """תצוגת הרשת של ערוץ ציבורי: https://t.me/s/<channel>"""
    soup = BeautifulSoup(html, "html.parser")
    items = []
    for msg in soup.select("div.tgme_widget_message"):
        text_el = msg.select_one("div.tgme_widget_message_text")
        link_el = msg.select_one("a.tgme_widget_message_date")
        if not text_el or not link_el:
            continue
        text = " ".join(text_el.get_text(" ").split())
        if len(text) < MIN_TITLE_LEN:
            continue
        it = _item(source, text[:120], link_el["href"], text)
        it["text"] = text  # הפוסט עצמו הוא הכתבה
        items.append(it)
    return items


PARSERS = {"rss": parse_rss, "html_links": parse_html_links, "telegram": parse_telegram}


def fetch_source(source):
    r = _get(source["url"])
    payload = r.content if source["type"] == "rss" else r.text
    return PARSERS[source["type"]](source, payload)


def fetch_all(sources, log=print):
    items, errors = [], []
    for s in sources:
        if not s.get("enabled", True):
            continue
        try:
            got = fetch_source(s)
            items.extend(got)
        except Exception as e:  # מקור שנפל לא מפיל את כל הריצה
            errors.append((s["name"], s["url"], str(e)[:150]))
            log(f"[fetch] FAIL {s['name']}: {str(e)[:150]}")
    return items, errors


def fetch_article_text(url, max_chars=2500):
    """מושך את גוף הכתבה ואת תאריך הפרסום (YYYY-MM-DD או None). טקסט ריק אם אין גישה."""
    import trafilatura

    try:
        html = _get(url).text
    except Exception:
        return "", None
    text = trafilatura.extract(html, include_comments=False, include_tables=False) or ""
    meta = trafilatura.extract_metadata(html)
    return text[:max_chars], (meta.date if meta and meta.date else None)
