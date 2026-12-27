"""Проверка источников с сервера фабрики: какие отвечают, есть ли свежие посты и сколько у них просмотров.
Ничего не публикует, секретов не требует. Запуск — workflow source-probe."""
import calendar
import datetime as dt
import json
import re
import statistics
import sys
import time

import feedparser
import requests
import yaml
from bs4 import BeautifulSoup

UA = {"User-Agent": "Mozilla/5.0 (compatible; agent-factory/1.0)"}
PAGES = """https://www.afisha.uz/ru https://www.afisha.uz/ru/gorod https://www.afisha.uz/ru/restaurants
https://www.afisha.uz/ru/shops https://www.afisha.uz/ru/tourism https://korzinka.uz/ru/catalog/special
https://korzinka.uz/ru/news https://www.amirsoy.com/ru/skipass https://www.amirsoy.com/ru
https://uzbekistan.travel/ru/news/ https://makromarket.uz/ https://www.uzairways.com/ru/offers""".split()
FEEDS = """https://www.afisha.uz/rss https://www.afisha.uz/ru/rss https://kapital.uz/feed/ https://repost.uz/rss
https://uz.kursiv.media/feed/ https://anhor.uz/feed/ https://yuz.uz/ru/rss https://www.gazeta.uz/ru/rss/
https://www.spot.uz/ru/rss/ https://kun.uz/ru/news/rss https://podrobno.uz/rss/ https://daryo.uz/ru/feed/
https://nuz.uz/feed https://upl.uz/rss.xml https://uzbekistan.travel/ru/rss/""".split()
CHANNELS = """uz_life_today kudapoytiuz afishauz tashkent_gogo tashkenttodayuz my_tash tashkent_segodnya tashkentpeshkom
govorit_tashkent tashkentvokrug gazetauz kunuzru spotuz podrobno daryo_rus UzumTezkor uzummarket korzinkauz
korzinka_uz makro_uz amirsoy amirsoyresort uzairways havasuz evosuzbekistan Tashkent_SkyNews samcity_uz_official
uzbekistan_travel uztourism repostuz tashcitypark magiccity_uz megapolis_u_z birinchi_media""".split()
KW = {"скидки": r"скидк|акци[яию]|распродаж|бесплатн|chegirma|aksiya|bepul",
      "открытия": r"открыл(?:ся|ась|ось|ись|и|и)|откроет|открыти[ея]|новое место|ochildi|ochiladi",
      "отдых": r"курорт|отдых|амирсо|чимган|чарвак|заамин|zomin|тур[ыа]? |горнолыж|санатор|экскурс|dam olish"}


def out(kind, **kw):
    print("@@" + json.dumps({"kind": kind, **kw}, ensure_ascii=False))


def num(t):
    m = re.match(r"([\d.,\s]+)\s*([KMkm]?)", t or "")
    if not m:
        return 0
    return int(float(re.sub(r"\s", "", m.group(1)).replace(",", ".") or 0) * {"k": 1e3, "m": 1e6}.get(m.group(2).lower(), 1))


# Источники фабрики: отвечают ли и насколько свежие новости в ленте
now = time.time()
for src in yaml.safe_load(open("departments/news_uz/config.yaml", encoding="utf-8"))["sources"]:
    try:
        r = requests.get(src["url"], headers=UA, timeout=20)
        f = feedparser.parse(r.content)
        ages, nodate = [], 0
        for e in f.entries:
            ts = e.get("published_parsed") or e.get("updated_parsed")
            if ts:
                ages.append((now - calendar.timegm(ts)) / 3600)
            else:
                nodate += 1
        ages.sort()
        print(f"@@FEED {src['name']} код {r.status_code} записей {len(f.entries)} без даты {nodate} свежая {ages[0]:.1f} ч "
              f"старая {ages[-1]:.1f} ч за 6 ч {sum(a <= 6 for a in ages)} за 24 ч {sum(a <= 24 for a in ages)} "
              f"дата как есть: {f.entries[0].get('published')}" if ages else f"@@FEED {src['name']} {r.status_code} дат нет {nodate}")
    except Exception as e:
        print(f"@@FEED {src['name']} ОШИБКА {str(e)[:200]}")

for u in PAGES:
    try:
        r = requests.get(u, headers=UA, timeout=20)
        s = BeautifulSoup(r.text, "html.parser")
        links = []
        for a in s.select("a[href]"):
            t = a.get_text(" ", strip=True)
            if len(t) > 25 and (t, a["href"]) not in links:
                links.append((t[:110], a["href"][:140]))
        out("page", url=u, code=r.status_code, size=len(r.text), links=links[:14],
            rss=[x.get("href") for x in s.select('link[type="application/rss+xml"]')])
    except Exception as e:
        out("page", url=u, error=str(e)[:160])

now = dt.datetime.now(dt.timezone.utc)
for u in FEEDS:
    try:
        r = requests.get(u, headers=UA, timeout=20)
        f = feedparser.parse(r.content)
        hits = []
        for e in f.entries:
            t = f"{e.get('title', '')} {e.get('summary', '')}".lower()
            for k, rx in KW.items():
                if re.search(rx, t):
                    hits.append([k, e.get("title", "")[:120], e.get("published", "")[:25]])
                    break
        out("feed", url=u, code=r.status_code, n=len(f.entries), last=(f.entries[0].get("published") if f.entries else None), hits=hits[:12])
    except Exception as e:
        out("feed", url=u, error=str(e)[:160])

for c in CHANNELS:
    try:
        posts, before, subs = [], "", None
        for _ in range(4):
            s = BeautifulSoup(requests.get(f"https://t.me/s/{c}{before}", headers=UA, timeout=20).text, "html.parser")
            if subs is None:
                x = s.select_one(".tgme_channel_info_counter .counter_value")
                subs = num(x.get_text()) if x else 0
            got = []
            for m in s.select("div.tgme_widget_message[data-post]"):
                v, w = m.select_one(".tgme_widget_message_views"), m.select_one("a.tgme_widget_message_date time[datetime]")
                t = m.select_one(".tgme_widget_message_text")
                if v and w:
                    got.append({"id": int(m["data-post"].split("/")[-1]), "v": num(v.get_text()), "d": w["datetime"][:16],
                                "t": t.get_text(" ", strip=True) if t else "", "fwd": bool(m.select_one(".tgme_widget_message_forwarded_from")),
                                "video": bool(m.select_one(".tgme_widget_message_video_wrap, video"))})
            if not got:
                break
            posts = got + posts
            before = f"?before={min(p['id'] for p in got)}"
        fresh = [p for p in posts if 24 < (now - dt.datetime.fromisoformat(p["d"] + "+00:00")).total_seconds() / 3600 < 24 * 14]
        res = {}
        for k, rx in KW.items():
            vs = [p["v"] for p in fresh if re.search(rx, p["t"].lower())]
            res[k] = [len(vs), int(statistics.median(vs)) if vs else None]
        med = int(statistics.median([p["v"] for p in fresh])) if fresh else None
        top = sorted(fresh, key=lambda p: -p["v"])[:8]
        recent = [p for p in posts[-60:] if any(re.search(rx, p["t"].lower()) for rx in KW.values())][-6:]
        out("tg", c=c, subs=subs, last=posts[-1]["d"] if posts else None, n14=len(fresh), med=med, kw=res,
            top=[[p["v"], p["d"], p["video"], p["t"][:170]] for p in top], recent=[[p["d"], p["v"], p["t"][:260]] for p in recent])
    except Exception as e:
        out("tg", c=c, error=str(e)[:160])

for q in ["Amirsoy", "Chimgan mountains", "Charvak reservoir", "Tashkent City park", "Tashkent metro station", "Afrosiyob train",
          "Tashkent bus", "Registan Samarkand night", "Zaamin", "Fergana", "Bukhara", "Tashkent street 2024"]:
    try:
        r = requests.get("https://commons.wikimedia.org/w/api.php", headers=UA, timeout=20, params={
            "action": "query", "generator": "search", "gsrsearch": f"{q} filetype:bitmap", "gsrnamespace": 6, "gsrlimit": 5,
            "prop": "imageinfo", "iiprop": "url|size|extmetadata", "iiurlwidth": 1280, "format": "json"}).json()
        out("commons", q=q, hits=[[p["title"], p["imageinfo"][0]["width"], p["imageinfo"][0]["height"],
            p["imageinfo"][0]["extmetadata"].get("LicenseShortName", {}).get("value")] for p in (r.get("query", {}).get("pages") or {}).values()])
    except Exception as e:
        out("commons", q=q, error=str(e)[:160])
sys.exit(0)
