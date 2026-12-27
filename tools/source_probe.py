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





for u in ("2026-12-27", "2026-12-30", "2026-12-31", "2027-01-14", "2027-03-08", "2027-03-21", "2027-05-09", "2027-09-01", "2027-10-01", "2027-10-21", "2027-02-10", "2027-02-17"):
    s = BeautifulSoup(get(f"https://www.calend.ru/day/{u}/").content, "html.parser")
    b = s.select_one("div.block.holidays")
    print("@@DAY", u, json.dumps([(li.get("class"), li.get_text(" | ", strip=True)[:110]) for li in b.select("li")], ensure_ascii=False) if b else "нет блока")
s = BeautifulSoup(get("https://www.calend.ru/day/2026-12-27/").content, "html.parser")
a = s.find("a", string=re.compile("снежинок"))
print("@@SNOW", [(x.name, x.get("class"), x.get_text(" ", strip=True)[:80]) for x in list(a.parents)[:6]] if a else None)
for d in ("2026/12/27", "2026/12/30", "2027/02/10"):
    s = BeautifulSoup(get(f"https://www.daysoftheyear.com/days/{d}/").content, "html.parser")
    out = []
    for c in s.select("h3"):
        x = c.find("a")
        if x:
            box = c.find_parent("div") or c.parent
            out.append((x.get_text(strip=True), x["href"], box.get_text(" ", strip=True)[:160]))
    print("@@DOTY", d, json.dumps(out[:9], ensure_ascii=False))
for u in ("https://www.daysoftheyear.com/days/national-short-film-day/",):
    s = BeautifulSoup(get(u).content, "html.parser")
    print("@@DOTYP", json.dumps([p.get_text(" ", strip=True)[:300] for p in s.select("p") if len(p.get_text()) > 60][:8], ensure_ascii=False))
LIST = """osnovnye-blyuda/manti-po-uzbekski-17694 osnovnye-blyuda/manti-uzbekskie-21685 osnovnye-blyuda/chuchvara-47901 osnovnye-blyuda/chuchvara-139714 supy/sup-mashhurda-176335
osnovnye-blyuda/mashhurda-kasha-iz-masha-28847 osnovnye-blyuda/kazan-kabob-33969 osnovnye-blyuda/uzbekskij-plov-s-baraninoj-47162 vypechka-deserty/uzbekskie-lepeshki-non-138967
osnovnye-blyuda/dolma-aromatnaja-42854 zakuski/dolma-s-baraninoj-i-mjatoj-17247 vypechka-deserty/tort-napoleon-iz-pokupnogo-testa-s-zavarnim-kremom-41770 vypechka-deserty/tort-napoleon-klassicheskij-iz-gotovogo-testa-36071
vypechka-deserty/hvorost-s-saharnoj-pudroj-33139 supy/tikvennij-sup-pjure-47508 vypechka-deserty/kutabi-s-zelenju-50481 osnovnye-blyuda/tykva-tushennaya-v-smetane-po-uzbekski-138968""".split()


def show(path):
    try:
        o = ld(BeautifulSoup(get("https://eda.rambler.ru/recepty/" + path).content, "html.parser"))
        steps = o.get("recipeInstructions") or []
        txt = [(x.get("text") if isinstance(x, dict) else str(x)) for x in (steps if isinstance(steps, list) else [steps])]
        print("@@R", path, "|", o["name"], "|", o.get("recipeYield"), o.get("totalTime"), "|", "; ".join(o.get("recipeIngredient", [])),
              "|", len(txt), "шагов", sum(len(str(t)) for t in txt), "|", (o.get("aggregateRating") or {}).get("ratingCount"), "|", str(txt[0])[:90] if txt else "")
    except Exception as e:
        print("@@R", path, "ОШИБКА", str(e)[:120])


