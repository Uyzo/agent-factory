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



import collections
import gzip
cats = collections.Counter()
for u in ("2026-12-27", "2026-12-28", "2026-12-29", "2026-12-30", "2026-12-31", "2027-01-02", "2027-01-05", "2027-03-21", "2027-07-20"):
    s = BeautifulSoup(get(f"https://www.calend.ru/day/{u}/").content, "html.parser")
    for li in s.select("div.block.holidays li.three-three"):
        c = [(x.name, x.get("class"), x.get_text(" ", strip=True)[:50]) for x in li.find_all(True)]
        t = li.get_text(" | ", strip=True)
        print("@@DAY", u, t[:150])
    if u.endswith("28"):
        print("@@LI", str(li)[:900])
h = BeautifulSoup(get("https://www.calend.ru/holidays/0/0/3882/").content, "html.parser")
for d in h.select("div"):
    t = d.get_text(" ", strip=True)
    if "Hamster" in t and len(t) < 4500:
        print("@@HOL", d.get("class"), len(t), t[:2500])
        break
t = get("https://eda.rambler.ru/robots.txt").text
i = t.find("User-agent: *")
print("@@ROBOTS", json.dumps(t[i:i + 700]), re.findall(r"(?i)sitemap: *(\S+)", t))
todo, urls = re.findall(r"(?i)sitemap: *(\S+)", t) or ["https://eda.rambler.ru/sitemap.xml"], []
done = 0
while todo and done < 60:
    m = todo.pop(0)
    done += 1
    try:
        c = get(m).content
        c = (gzip.decompress(c) if c[:2] == b"\x1f\x8b" else c).decode("utf-8", "ignore")
    except Exception as e:
        print("@@SM", m, str(e)[:100])
        continue
    locs = re.findall(r"<loc>\s*([^<\s]+)", c)
    if "<sitemapindex" in c:
        todo += locs
        print("@@SM", m, len(locs), locs[:6])
    else:
        urls += [x for x in locs if "/recepty/" in x]
print("@@SM всего", len(urls), urls[:3])
WANT = "olive seld-pod-shuboy seledka-pod mimoza krabov medovik napoleon holodec zalivn vinegret plov samsa manty lagman shurpa dimlama dolma chuchvara mastava halim uha riba-v karp sazan sudak ribnie-kotlet rybnye-kotlet treska skumbr forel losos rybnyj-pirog ribniy bliny okroshka achichuk pahlava chak-chak nishalda kompot uzvar yaichn sharlotka imbir utka-s kurica-v-duhovke kurica-zapech".split()
for w in WANT:
    hit = [x.split("/recepty/")[1] for x in urls if w in x]
    print("@@W", w, len(hit), " ".join(hit[:14]))
