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
def ld(soup):
    for x in soup.select('script[type="application/ld+json"]'):
        try:
            d = json.loads(x.string or "")
        except Exception:
            continue
        for o in (d if isinstance(d, list) else d.get("@graph", [d])):
            if "Recipe" in str(o.get("@type")):
                return o



def get(u, **k):
    return requests.get(u, headers=UA, timeout=20, **k)


for u in ("https://www.calend.ru/day/2026-12-28/", "https://www.calend.ru/day/2027-04-12/"):
    s = BeautifulSoup(get(u).content, "html.parser")
    seen = set()
    for a in s.select("a[href]"):
        if re.search(r"/holidays/\d+/\d+/\d+/", a["href"]) and a["href"] not in seen and a.get_text(strip=True):
            seen.add(a["href"])
            b = a.find_parent("li") or a.parent
            print("@@DAY", a["href"], "|", a.get_text(" ", strip=True)[:80], "|", b.name, b.get("class"), "|", b.get_text(" ", strip=True)[:260])
    print("@@DAYCLS", u, [(x.name, x.get("class")) for x in s.select("div.block, div.holidays, ul.itemsNet")][:12])
    for h in list(seen)[:2]:
        hs = BeautifulSoup(get(requests.compat.urljoin(u, h)).content, "html.parser")
        print("@@HOL", h, hs.title.get_text(strip=True)[:100], json.dumps([p.get_text(" ", strip=True)[:300] for p in hs.select("p") if len(p.get_text()) > 60][:6], ensure_ascii=False))
s = BeautifulSoup(get("https://www.daysoftheyear.com/days/2026/12/28/").content, "html.parser")
print("@@DOTY", json.dumps([a.get_text(" ", strip=True) for a in s.select("h3 a, h2 a")][:30], ensure_ascii=False))
for u in ("https://www.gastronom.ru/recipe/68681/prazdnichnyj-garnir-iz-fasoli-holodnyj-salat-iz-fasoli",
          "https://eda.rambler.ru/recepty/zavtraki/sirniki-iz-tvoroga-18506", "https://povar.ru/recipes/prostye_bliny_na_moloke-43897.html"):
    s = BeautifulSoup(get(u).content, "html.parser")
    print("@@REC", u, json.dumps(ld(s), ensure_ascii=False)[:1800])
for u in ("https://www.gastronom.ru/search?q=оливье", "https://eda.rambler.ru/recipesearch?q=оливье", "https://povar.ru/xmlsearch?query=оливье",
          "https://www.povarenok.ru/recipes/search/?name=оливье"):
    r = get(u)
    s = BeautifulSoup(r.content, "html.parser")
    print("@@SEARCH", u, r.status_code, json.dumps([(a.get_text(" ", strip=True)[:60], a["href"][:110]) for a in s.select("a[href]")
          if "ливье" in a.get_text().lower()][:12], ensure_ascii=False))
for d in ("www.calend.ru", "www.gastronom.ru", "eda.rambler.ru", "povar.ru", "www.povarenok.ru"):
    t = get(f"https://{d}/robots.txt").text
    print("@@ROBOTS", d, json.dumps(t[:900], ensure_ascii=False))
