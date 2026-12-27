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


from concurrent.futures import ThreadPoolExecutor
with ThreadPoolExecutor(4) as ex:
    list(ex.map(show, LIST))
