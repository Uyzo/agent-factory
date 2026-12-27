"""Проверка источников с сервера фабрики: лента отвечает, свежие ли в ней новости, какие сайты годятся для рубрик.
Ничего не публикует, секретов не требует. Запуск — workflow source-probe."""
import calendar
import json
import re
import time

import feedparser
import requests
import yaml
from bs4 import BeautifulSoup

UA = {"User-Agent": "Mozilla/5.0 (compatible; agent-factory/1.0)"}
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


def ld(soup):
    for x in soup.select('script[type="application/ld+json"]'):
        try:
            d = json.loads(x.string or "")
        except Exception:
            continue
        for o in (d if isinstance(d, list) else d.get("@graph", [d])):
            if "Recipe" in str(o.get("@type")):
                return o


PAGES = """https://www.calend.ru/day/2026-12-28/ https://www.calend.ru/day/12-28/ https://my-calend.ru/holidays/28-december
https://www.daysoftheyear.com/days/2026/12/28/ https://nationaltoday.com/december-28/ https://kakoysegodnyaprazdnik.ru/baza/dekabr/28
https://povar.ru/list/salat_olive/ https://eda.ru/recepty/salaty/olive https://1000.menu/catalog/salat-olivje https://www.iamcook.ru/products/fish
https://www.russianfood.com/recipes/bytype/?fid=2 https://eda.rambler.ru/recepty https://www.gastronom.ru/recipe https://www.povarenok.ru/recipes/""".split()
for u in PAGES:
    try:
        r = requests.get(u, headers=UA, timeout=20)
        s = BeautifulSoup(r.content, "html.parser")
        links = list(dict.fromkeys((a.get_text(" ", strip=True)[:70], a["href"][:120]) for a in s.select("a[href]")
                                   if re.search(r"holiday|/recipe|recept|/days/|prazd", a["href"]) and len(a.get_text(strip=True)) > 5))
        print("@@PAGE", u, r.status_code, len(r.text), s.title.get_text(strip=True)[:80] if s.title else "", json.dumps(links[:14], ensure_ascii=False))
    except Exception as e:
        print("@@PAGE", u, "ОШИБКА", str(e)[:150])
for lang, page in (("ru", "28 декабря"), ("ru", "31 декабря"), ("en", "December 28"), ("uz", "28-dekabr")):
    try:
        r = requests.get(f"https://{lang}.wikipedia.org/w/api.php", headers=UA, timeout=20, params={
            "action": "query", "prop": "extracts", "explaintext": 1, "titles": page, "format": "json", "redirects": 1}).json()
        t = next(iter(r["query"]["pages"].values())).get("extract", "")
        m = re.search(r"(?s)==\s*(Праздники[^=]*|Holidays[^=]*|Bayramlar[^=]*)==(.*?)\n== ", t)
        print("@@WIKI", lang, page, len(t), json.dumps(m.group(2)[:1200] if m else t[:200], ensure_ascii=False))
    except Exception as e:
        print("@@WIKI", lang, page, str(e)[:150])
