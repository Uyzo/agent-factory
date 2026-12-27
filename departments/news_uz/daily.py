"""Лёгкие рубрики на каждый день: 🎈 праздник дня, 🍲 рецепт к дате, 😄 минутка юмора.

Факты не придумываем: праздник, дата и история — со страницы calend.ru; продукты, количество и шаги — со страницы
рецепта (список блюд — recipes.yaml). Числа в рецепте сверяем с источником программно: не сошлись — пост не выходит.
Шутка фактов не содержит, её пишет автор по правилам content.humor. Всё приходит на одобрение, как обычный пост.
"""
import datetime as dt
import json
import os
import re
import time

import requests
import yaml
from bs4 import BeautifulSoup

from factory import llm, sources
from factory import state as st

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
MONTHS_RU = ("января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября",
             "декабря")
WEEKDAYS_RU = ("понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье")


def _today():
    return dt.date.fromisoformat(st.today())


def _human(day):
    return f"{day.day} {MONTHS_RU[day.month - 1]}, {WEEKDAYS_RU[day.weekday()]}"


def _soup(url):
    r = requests.get(url, headers=sources.UA, timeout=20)
    r.raise_for_status()
    return BeautifulSoup(r.content, "html.parser")


# ---------- 🎈 Праздник дня ----------

CALEND = "https://www.calend.ru/day/{}/"
# вера, политика и траур — не для лёгкой рубрики; остальное отсеивает отборщик
SKIP_CATEGORY = ("православ", "католич", "религ", "ислам", "мусульм", "иуд", "буддий", "индуи", "бахаи", "зороастр",
                 "языческ", "славян", "протестант", "армянской церкви")
SKIP_TITLE = ("памяти", "жертв", "войск", "вооруж", "прокурат", "развед", "борьбы", "синдром", "рака", "спид",
              "похмел", "пив", "вин", "водк", "алког")
PICK_SCHEMA = {"type": "object", "properties": {"ids": {"type": "array", "items": {"type": "integer"}}},
               "required": ["ids"], "additionalProperties": False}


def parse_holidays(html, base):
    """Праздники со страницы дня: [{title, category, descr, link}] без религиозных, военных и траурных."""
    out = []
    block = BeautifulSoup(html, "html.parser").select_one("div.block.holidays")
    for li in block.select("li") if block else []:
        a, cat, descr = li.select_one(".title a"), li.select_one(".link a"), li.select_one("p.descr")
        if not a or not a.get("href"):
            continue
        title, category = a.get_text(" ", strip=True), cat.get_text(" ", strip=True) if cat else ""
        words = re.findall(r"\w+", title.lower())
        if any(k in category.lower() for k in SKIP_CATEGORY) or any(w.startswith(k) for w in words for k in SKIP_TITLE):
            continue
        link = requests.compat.urljoin(base, a["href"])
        if link.startswith("https://www.calend.ru/holidays/"):
            out.append({"title": title, "category": category, "link": link,
                        "descr": descr.get_text(" ", strip=True)[:220] if descr else ""})
    return out


def holiday(cfg, state, cost):
    from departments.news_uz import pipeline, specials
    day = _today()
    url = CALEND.format(day.isoformat())
    r = requests.get(url, headers=sources.UA, timeout=20)
    r.raise_for_status()
    found = parse_holidays(r.content, url)
    if not found:
        print("[info] праздник дня: подходящих нет")
        return None
    ids = llm.ask_json(cfg["models"]["scorer_model"],
        "Ты выбираешь тему для лёгкой рубрики «Праздник дня» в канале для жителей Узбекистана. Верни до 3 номеров, лучший "
        "первым. Сначала праздники Узбекистана, потом всемирные и забавные неофициальные (день хомяка, кино, улыбки, "
        "пиццы): то, что близко каждому и о чём хочется улыбнуться или переслать другу. Не бери: праздники и профессии "
        "других стран, военные, религиозные, траурные, политические, про болезни и алкоголь. Ничего не подходит — пустой список.",
        "\n".join(f"{i}. {x['title']} [{x['category']}] {x['descr']}" for i, x in enumerate(found)), PICK_SCHEMA, cost)["ids"]
    stats = {"skipped": 0, "images": 0}
    for i in ids[:3]:
        if not 0 <= i < len(found):
            continue
        x = found[i]
        main = _soup(x["link"]).select_one("div.maintext")
        body = re.sub(r"\s+", " ", main.get_text(" ", strip=True))[:3500] if main else ""
        if len(body) < 200:
            continue
        d = pipeline.write(cfg, {"id": f"holiday-{day}", "title": f"{x['title']} — {_human(day)}", "source": "Calend.ru",
                                 "summary": x["descr"], "link": x["link"], "body": body}, 8, cost, stats,
                           model=specials.light(cfg), effort=cfg["models"].get("light_effort"), extra=(
            f"\n\nЭто пост рубрики «Праздник дня». Сегодня {_human(day)}. В заголовке — «Сегодня …» и название праздника. "
            "В тексте один самый любопытный факт из материала и тёплая шутка или вопрос к читателю. Если праздник "
            "неофициальный или отмечается не везде, не выдавай его за государственный. Не пиши, что его отмечают в "
            "Узбекистане, если этого нет в материале. reel_hook — тоже «Сегодня …» с названием праздника. "
            + (cfg.get("content", {}).get("humor", {}).get("note", ""))))
        if d:
            d["rubric"] = "Праздник дня"
            return d
    return None


# ---------- 🍲 Рецепт к дате ----------

RECIPES = os.path.join(os.path.dirname(__file__), "recipes.yaml")
RECIPE_URL = "https://eda.rambler.ru/recepty/"
# канал читают и те, кто не ест свинину и не пьёт: такие рецепты не берём, даже если страница изменилась
FORBIDDEN = re.compile(r"свин|бекон|ветчин|панчетт|прошутто|хамон|шпик|\bвин[оа]\b|вино\b|коньяк|водк|лик[её]р|\bром\b|"
                       r"\bпив[оа]\b|шампанск|портвейн|херес|бренди|виски", re.I)
FRACTIONS = {"0.5": "½", "0.25": "¼", "0.75": "¾", "1.5": "1½", "2.5": "2½"}


def recipe_from_page(soup):
    """Рецепт из разметки страницы (schema.org): название, порции, время, продукты с количеством, шаги. Неполный — None."""
    for tag in soup.select('script[type="application/ld+json"]'):
        try:
            data = json.loads(tag.string or "")
        except ValueError:
            continue
        for o in data if isinstance(data, list) else data.get("@graph", [data]):
            if "Recipe" not in str(o.get("@type")):
                continue
            goods = []
            for x in o.get("recipeIngredient") or []:
                name, _, qty = re.sub(r"\s+", " ", x).strip().rpartition(", ")
                num = re.match(r"[\d.]+", qty)
                if num and num.group(0) in FRACTIONS:
                    qty = FRACTIONS[num.group(0)] + qty[len(num.group(0)):]
                goods.append({"продукт": name.strip() or qty, "сколько": qty if name else ""})
            steps = [re.sub(r"\s+", " ", s.get("text") or "") if isinstance(s, dict) else str(s)
                     for s in o.get("recipeInstructions") or []]
            m = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?$", str(o.get("totalTime") or ""))
            mins = int(m.group(1) or 0) * 60 + int(m.group(2) or 0) if m else 0
            time_ru = (f"{mins // 60} ч " if mins >= 60 else "") + (f"{mins % 60} мин" if mins % 60 else "")
            if len(goods) >= 3 and sum(map(len, steps)) >= 120:
                return {"блюдо": o.get("name", ""), "порций": str(o.get("recipeYield") or ""), "время": time_ru.strip(),
                        "продукты": goods, "шаги": steps}
    return None


def allowed(r):
    return not FORBIDDEN.search(json.dumps([r["блюдо"], r["продукты"], r["шаги"]], ensure_ascii=False))


def choose_recipes(book, day, shown):
    """Какие блюда подходят сегодня, лучшие первыми: сначала к дате, потом к дню недели; давно не выходившие — раньше."""
    key, wd = day.strftime("%m-%d"), DAYS[day.weekday()]
    def fresh(x):
        last = shown.get(x["path"])
        return not last or (day - dt.date.fromisoformat(last)).days >= 45
    rows = [x for x in book["recipes"] if fresh(x)]
    dated = sorted((x for x in rows if key in x.get("dates", [])), key=lambda x: shown.get(x["path"], ""))
    tag = (book.get("weekdays") or {}).get(wd)
    weekly = [x for x in rows if tag and x.get("tag") == tag and x not in dated
              and day.month in x.get("months", range(1, 13))]
    weekly.sort(key=lambda x: shown.get(x["path"], ""))
    return dated + weekly


def numbers(text):
    return set(re.findall(r"\d+(?:[.,]\d+)?|[½¼¾]", re.sub(r"(\d)([½¼¾])", r"\1 \2", text)))


def check_numbers(post_text, r, extra=()):
    """→ список расхождений: количество потеряно или появилось число, которого нет в источнике."""
    plain = re.sub(r"<[^>]+>", "", post_text)
    plain = re.sub(r"(?m)^\W*\d[.)️⃣]+\s", "", plain)                       # нумерация шагов
    have, source = numbers(plain), numbers(json.dumps(r, ensure_ascii=False))
    need = set().union(*[numbers(x["сколько"]) for x in r["продукты"]] or [set()])
    norm = lambda xs: {x.replace(",", ".") for x in xs}
    return [f"нет {x}" for x in sorted(norm(need) - norm(have) - {"1"})] + \
        [f"лишнее {x}" for x in sorted(norm(have) - norm(source) - set(extra))]   # «1 лук» можно написать «луковица»


def recipe(cfg, state, cost):
    from departments.news_uz import pipeline, specials
    with open(RECIPES, encoding="utf-8") as f:
        book = yaml.safe_load(f)
    day, shown = _today(), state.setdefault("recipes_shown", {})
    for x in choose_recipes(book, day, shown)[:4]:
        link = RECIPE_URL + x["path"]
        try:
            r = recipe_from_page(_soup(link))
        except requests.RequestException as e:
            print(f"[warn] рецепт {x['dish']}: {e}")
            continue
        if not r or not allowed(r):
            print(f"[warn] рецепт {x['dish']}: страница неполная или не подходит, беру следующий")
            continue
        why = x.get("why") or (book.get("why") or {}).get(x.get("tag"), "")
        task = (
            "Задача: пост рубрики «Рецепт». В каждой части (uz и ru), строго без пустых строк внутри части:\n"
            f"1) флаг и <b>эмодзи + название блюда</b>; 2) одна тёплая строка, почему сегодня: {why}; "
            "3) строка «На N порций, время» (uz: «N kishiga, vaqt»), если они есть в данных; "
            "4) строка <b>Продукты:</b> (uz: <b>Masalliqlar:</b>) и ВСЕ продукты с количеством через запятую или точку с запятой; "
            "5) 3–5 шагов, каждый с новой строки: «1. …», коротко и своими словами, не копируя фразы источника. "
            "Каждая часть до 750 знаков. Количество, температуру и время бери точно как в данных, числами; ничего не добавляй "
            "и не пересчитывай, единицы не меняй. ½ и ¼ пиши этими знаками. Не обещай пользу для здоровья. "
            "image_prompt: готовое блюдо крупно на столе, домашняя кухня, естественный свет.")
        for model in (None, None, cfg["models"]["writer_model"]):  # две попытки дешёвой моделью, третья — автором новостей
            post = specials._write(cfg, cost, task, f"Сегодня {_human(day)}. Рецепт:\n{json.dumps(r, ensure_ascii=False)}",
                                   reel=True, model=model)
            bad = {k: check_numbers(post[k], r, (str(day.day), str(day.year), str(day.year + 1))) for k in ("ru", "uz")}
            if not any(bad.values()):
                break
            print(f"[warn] рецепт {x['dish']}: числа не сошлись {bad}")
            task += f"\nВ прошлой попытке числа не совпали с данными: {bad}. Исправь."
        else:
            continue
        source = f'\n\n🔗 <a href="{link}">Рецепт: Еда.ру</a>'
        d = specials._draft(cfg, "Рецепт", f"🍲 {x['dish']}", pipeline.latin(re.sub(r"\n{2,}", "\n", post["uz"].strip())),
                            re.sub(r"\n{2,}", "\n", post["ru"].strip()) + source, post["image_prompt"], score=8, link=link)
        d["reel"] = specials._reel(post)
        shown[x["path"]] = st.today()
        return d
    return None


# ---------- 😄 Минутка юмора ----------

JOKE_SCHEMA = {"type": "object", "properties": {
    "jokes": {"type": "array", "items": {"type": "object", "properties": {k: {"type": "string"} for k in ("ru", "uz", "about")},
                                         "required": ["ru", "uz", "about"], "additionalProperties": False}},
    "best": {"type": "integer"}, "why_best": {"type": "string"}, "image_prompt": {"type": "string"}},
    "required": ["jokes", "best", "why_best", "image_prompt"], "additionalProperties": False}


def humor(cfg, state, cost):
    from departments.news_uz import pipeline, specials
    from factory.telegram import esc
    day, told = _today(), state.setdefault("jokes_told", [])
    facts = {"сегодня": _human(day)}
    to_ny = (dt.date(day.year + 1, 1, 1) - day).days
    if to_ny <= 14:
        facts["скоро"] = f"Новый год, осталось дней: {to_ny}"
    try:
        facts["погода в Ташкенте"] = specials._weather()["погода"]
    except Exception as e:
        print(f"[warn] юмор: погода: {e}")
    res = llm.ask_json(specials.light(cfg),
        "Ты пишешь рубрику «Минутка юмора» для канала о жизни Узбекистана. Придумай 5 РАЗНЫХ коротких шуток (2–4 строки, до "
        "220 знаков): сценка, диалог или наблюдение из обычной жизни здесь: махалля, маршрутка и такси, тёща и свекровь без злобы, "
        "базар и торг, чай, плов, ремонт, соседи, семейный чат, дети и школа, погода, сборы к празднику. Неожиданный, но понятный "
        "поворот в последней строке. Не пересказывай известные анекдоты. "
        + cfg.get("content", {}).get("humor", {}).get("note", "") +
        " Никаких реальных людей, компаний, цен, статистики и «новостей»: шутку не должны принять за факт. Без пошлости, "
        "алкоголя, внешности и болезней. uz — та же шутка на живом узбекском (латиница): смешная, а не дословная; если игра слов "
        "не переводится, выбери другую шутку. about — тема в 2–4 словах. best — номер (с 0) самой смешной и понятной всем. "
        "image_prompt — сцена лучшей шутки на английском, 1–2 предложения, современная обычная жизнь, без текста и букв.",
        f"{json.dumps(facts, ensure_ascii=False)}\nНедавние темы, не повторяй: {'; '.join(told[-30:]) or 'нет'}",
        JOKE_SCHEMA, cost, effort=cfg["models"].get("light_effort"))
    if not res["jokes"]:
        return None
    j = res["jokes"][res["best"] if 0 <= res["best"] < len(res["jokes"]) else 0]
    told.append(j["about"][:60])
    del told[:-60]
    flat = lambda t: esc(re.sub(r"\n{2,}", "\n", t.strip()))
    d = specials._draft(cfg, "Минутка юмора", f"😄 Минутка юмора: {j['about']}", f"🇺🇿 <b>😄 Bir daqiqa kulgi</b>\n{flat(pipeline.latin(j['uz']))}",
                        f"🇷🇺 <b>😄 Минутка юмора</b>\n{flat(j['ru'])}", res["image_prompt"], score=7,
                        cover=["Bir daqiqa kulgi", "Минутка юмора"])
    d["ru_text"] = j["ru"]
    return d
