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




LIST = """salaty/novogodnij-sovetskij-olive-s-govjadinoj-41519 salaty/prostaja-seledka-pod-shuboj-18320 salaty/salat-mimoza-s-kartoshkoj-i-ribnimi-konservami-33807
salaty/salat-iz-krabovih-palochek-s-kartofelem-i-morkovju-43455 zakuski/novogodnee-zalivnoe-iz-govjadini-41520 zakuski/zalivnoe-s-kuricej-42209 zakuski/holodec-iz-govjadini-26615
vypechka-deserty/medovik-so-smetannim-kremom-40529 vypechka-deserty/tort-napoleon-s-zavarnim-kremom-39031 salaty/vinegret-klassicheskij-s-tminom-37688 salaty/vinegret-s-seldju-33209
osnovnye-blyuda/zapechennij-karp-ili-sazan-s-kartoshkoj-i-lukom-43039 osnovnye-blyuda/sazan-zharenyy-36738 osnovnye-blyuda/karp-v-kislo-sladkom-souse-41737
osnovnye-blyuda/sudak-zharenij-s-lukom-42116 zakuski/sudak-pod-marinadom-33443 osnovnye-blyuda/bistrie-ribnie-kotleti-iz-mintaja-41425 osnovnye-blyuda/skumbrija-zapechennaja-v-folge-so-sladkim-percem-42585
zakuski/bistraja-skumbrija-prjanogo-posola-43265 osnovnye-blyuda/forel-zapechennaja-s-chesnokom-i-bazilikom-43281 supy/uha-iz-foreli-s-chesnokom-42100 osnovnye-blyuda/zharenaja-riba-v-kljare-34925
vypechka-deserty/pirog-so-skumbriej-40472 osnovnye-blyuda/ribnie-kotleti-s-podlivoj-42509 osnovnye-blyuda/losos-s-kartofelem-zapechennij-v-duhovke-44266
osnovnye-blyuda/ferganskij-plov-s-achik-chuchukom-42704 osnovnye-blyuda/lagman-po-horezmski-43305 supy/lagman-po-uzbekski-37246 zakuski/samsa-s-baraninoj-40591 vypechka-deserty/sloenaja-samsa-s-govjadinoj-36596
supy/nahut-shurpa-s-baraninoy-33425 supy/shurpa-s-govjadinoj-25466 supy/baraniy-sup-mastava-33421 osnovnye-blyuda/dolma-iz-vinogradnih-listev-20764 vypechka-deserty/prostaja-pahlava-30424
vypechka-deserty/chak-chak-na-moloke-40829 napitki/kompot-iz-suhofruktov-s-cedroj-41593 supy/okroshka-na-kefire-s-kuricej-37562 vypechka-deserty/bliny-s-sodoy-na-kefire-43197
vypechka-deserty/sharlotka-s-jablokami-bananami-i-koricej-39812""".split()


def show(path):
    try:
        o = ld(BeautifulSoup(get("https://eda.rambler.ru/recepty/" + path).content, "html.parser"))
        steps = o.get("recipeInstructions") or []
        txt = [(x.get("text") if isinstance(x, dict) else str(x)) for x in (steps if isinstance(steps, list) else [steps])]
        print("@@R", path, "|", o["name"], "|", o.get("recipeYield"), o.get("totalTime"), "|", "; ".join(o.get("recipeIngredient", [])),
              "|", len(txt), "шагов", sum(len(str(t)) for t in txt), "|", (o.get("aggregateRating") or {}).get("ratingCount"), "|", str(txt[0])[:90] if txt else "")
    except Exception as e:
        print("@@R", path, "ОШИБКА", str(e)[:120])


import gzip
from concurrent.futures import ThreadPoolExecutor
with ThreadPoolExecutor(4) as ex:
    list(ex.map(show, LIST))
urls = []
def sm(i):
    for _ in range(3):
        try:
            c = get(i).content
            return re.findall(r"/recepty/([^<\s]+)", (gzip.decompress(c) if c[:2] == b"\x1f\x8b" else c).decode("utf-8", "ignore"))
        except Exception:
            time.sleep(2)
    return []
maps = re.findall(r"<loc>\s*([^<\s]+)", get("https://eda.rambler.ru/sitemap-index.xml").text)
with ThreadPoolExecutor(4) as ex:
    for x in ex.map(sm, [m for m in maps if "Recipe" in m]):
        urls += x
print("@@SM", len(urls))
for w in "manti dimlam damlam domlam halim sumal chuchv machhurd mashhurd mashkich norin naryn nishald hvorost uzbeks kazan-kabob kutab chalop katyk pumpkin-soup tikvennij-sup mandarin imbirn kurica-zapechennaja utka-zapechennaja hinkal lepeshk glintvejn-bezal prjanich".split():
    print("@@W", w, " ".join(dict.fromkeys(x for x in urls if w in x and "/" in x))[:900])
