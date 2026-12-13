"""Сбор новостей из RSS и текст статьи. Без ИИ — бесплатно."""
import calendar
import hashlib
import re
import time

import feedparser
import requests
from bs4 import BeautifulSoup

UA = {"User-Agent": "Mozilla/5.0 (compatible; agent-factory/1.0)"}


def item_id(link):
    return hashlib.sha1(link.encode()).hexdigest()[:12]


def clean(html_text, limit):
    text = BeautifulSoup(html_text or "", "html.parser").get_text(" ")
    return re.sub(r"\s+", " ", text).strip()[:limit]


def fetch_feeds(sources, max_age_hours):
    items, now = [], time.time()
    for src in sources:
        try:
            raw = requests.get(src["url"], headers=UA, timeout=20).content
            feed = feedparser.parse(raw)
        except Exception as e:  # один упавший источник не ломает остальные
            print(f"[warn] {src['name']}: {e}")
            continue
        for e in feed.entries:
            link = e.get("link")
            ts = e.get("published_parsed") or e.get("updated_parsed")
            published = calendar.timegm(ts) if ts else now
            if not link or now - published > max_age_hours * 3600:
                continue
            items.append({
                "id": item_id(link),
                "source": src["name"],
                "title": clean(e.get("title"), 300),
                "summary": clean(e.get("summary"), 500),
                "link": link,
                "published": published,
            })
        print(f"[info] {src['name']}: {len(feed.entries)} в ленте")
    return items


def article_text(url, limit=6000):
    """Основной текст статьи: собираем абзацы <p>."""
    try:
        soup = BeautifulSoup(requests.get(url, headers=UA, timeout=20).text, "html.parser")
        paras = [p.get_text(" ", strip=True) for p in soup.find_all("p")]
        text = "\n".join(p for p in paras if len(p) > 60)
        return text[:limit]
    except Exception as e:
        print(f"[warn] не удалось скачать статью {url}: {e}")
        return ""
