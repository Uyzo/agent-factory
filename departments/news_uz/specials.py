"""Регулярные рубрики по расписанию: утренняя сводка, вечерний дайджест, «Выходные», приветственный пост.

Каждая функция возвращает черновик {id, text, title, score, link, rubric, image?} или None.
Время — по Ташкенту, настройки — config.yaml → schedule.
"""
import datetime as dt
import re
import time

import requests
from bs4 import BeautifulSoup

from departments.news_uz import daily
from departments.news_uz.pipeline import latin
from factory import images, llm, sources
from factory import state as st
from factory.telegram import esc

TASHKENT = (41.31, 69.28)
WMO = {0: "ясно ☀️", 1: "в основном ясно 🌤", 2: "переменная облачность ⛅", 3: "пасмурно ☁️", 45: "туман 🌫", 48: "туман 🌫",
       51: "морось 🌦", 53: "морось 🌦", 55: "морось 🌦", 61: "дождь 🌧", 63: "дождь 🌧", 65: "сильный дождь 🌧",
       66: "ледяной дождь 🌧", 67: "ледяной дождь 🌧", 71: "снег 🌨", 73: "снег 🌨", 75: "сильный снег ❄️", 77: "снег 🌨",
       80: "ливни 🌦", 81: "ливни 🌦", 82: "сильные ливни ⛈", 85: "снегопад 🌨", 86: "снегопад ❄️", 95: "гроза ⛈"}
OUTAGE_WORDS = ["отключ", "электроэнерг", "свет ", "газоснабж", "водоснабж", "без воды", "без газа",
                "o'chiril", "elektr", "suv ta'minot", "gaz ta'minot"]

POST_SCHEMA = {"type": "object", "properties": {k: {"type": "string"} for k in ("uz", "ru", "image_prompt")},
               "required": ["uz", "ru", "image_prompt"], "additionalProperties": False}
REEL_SCHEMA = {"type": "object",
               "properties": {**{k: {"type": "string"} for k in ("uz", "ru", "image_prompt", "reel_hook", "reel_voice")},
                              "shots": {"type": "array", "items": {"type": "string"}}},
               "required": ["uz", "ru", "image_prompt", "reel_hook", "reel_voice", "shots"],
               "additionalProperties": False}
REEL_TASK = ("\nДля ролика: reel_hook — до 40 знаков, без эмодзи; reel_voice — 1–2 предложения по-русски до 110 знаков, "
             "которые прочтёт диктор, без ссылок; shots — ровно 4 разных кадра на английском, без текста и логотипов.")


def _reel(post):
    return {"hook": post["reel_hook"], "voice": post["reel_voice"], "shots": post["shots"][:4]}


def _draft(cfg, name, title, text_uz, text_ru, image_prompt, score=8, link="#", cover=None):
    text = f"{text_uz.strip()}\n\n{text_ru.strip()}\n\n{esc(cfg['footer'])}"
    d = {"id": f"{name}-{st.today()}", "text": text, "title": title, "score": score, "link": link, "rubric": name,
         "image_prompt": image_prompt}
    img = cfg.get("images", {})
    if image_prompt and img.get("enabled") and images.available():
        if not cover:  # надпись на картинке = заголовок без эмодзи
            cover = [title.split(" ", 1)[-1] if title and not title[0].isalnum() else title]
        d["cover"] = cover
        d["image"] = images.make(image_prompt, img, *cover)
    return d


def light(cfg):
    """Модель для сводок, подборок и лёгких рубрик: в 20 раз дешевле автора новостей (config → models.light_model)."""
    m = cfg["models"]
    return m.get("light_model") or m["writer_model"]


def _write(cfg, cost, task, facts, reel=False, model=None):
    """Пост на двух языках по готовым фактам (HTML: только <b>, <i>, <a>)."""
    system = (cfg["writer_prompt"].split("Правила:")[0]
              + "Пиши коротко и тепло, как сосед-ташкентец. Только факты из присланных данных, ничего не выдумывай. "
                "Разметка — Telegram HTML: только <b>, <i>, <a href=...>. Поля uz (латиница) и ru — готовые части поста, "
                "каждая начинается с флага (🇺🇿 / 🇷🇺) и жирного заголовка. image_prompt — бриф художнику на английском, "
                "без текста и букв.\n\n" + task + (REEL_TASK if reel else ""))
    model = model or light(cfg)
    effort = cfg["models"].get("light_effort" if model == light(cfg) else "writer_effort")
    post = llm.ask_json(model, system, facts, REEL_SCHEMA if reel else POST_SCHEMA, cost, effort=effort)
    post["uz"] = latin(post["uz"])
    return post


# ---------- ☀️ Утренняя сводка ----------

def _weather():
    r = requests.get("https://api.open-meteo.com/v1/forecast", timeout=20, params={
        "latitude": TASHKENT[0], "longitude": TASHKENT[1], "timezone": "Asia/Tashkent", "forecast_days": 1,
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
        "current": "temperature_2m"}).json()
    d = r["daily"]
    return {"сейчас": r["current"]["temperature_2m"], "днём_макс": d["temperature_2m_max"][0],
            "ночью_мин": d["temperature_2m_min"][0], "погода": WMO.get(d["weather_code"][0], "—"),
            "вероятность_осадков_%": d["precipitation_probability_max"][0]}


def _rates():
    data = requests.get("https://cbu.uz/ru/arkhiv-kursov-valyut/json/", timeout=20).json()
    return {x["Ccy"]: {"курс": x["Rate"], "изменение": x["Diff"]} for x in data if x["Ccy"] in ("USD", "EUR", "RUB")}


def morning(cfg, state, cost):
    facts = {"дата": st.today()}
    for key, fn in (("погода_Ташкент", _weather), ("курс_ЦБ", _rates)):
        try:
            facts[key] = fn()
        except Exception as e:
            print(f"[warn] утренняя сводка: {key}: {e}")
    news = [f"{i['title']} — {i['summary'][:200]} ({i['link']})" for i in sources.fetch_feeds(cfg["sources"], 18)
            if any(w in f"{i['title']} {i['summary']}".lower() for w in OUTAGE_WORDS)][:5]
    facts["отключения_из_новостей"] = news or "нет сообщений"
    if len(facts) < 3:
        return None
    post = _write(cfg, cost,
        "Задача: утренняя сводка «Доброе утро, Узбекистан!» на 8:00. В каждой языковой части: заголовок "
        "«☀️ Доброе утро, Узбекистан!» (uz: «☀️ Xayrli tong, O'zbekiston!»), затем 3 короткие строки с эмодзи: "
        "погода в Ташкенте (сейчас, днём, ночью, осадки + короткий совет, как одеться), курс ЦБ доллар/евро/рубль "
        "с изменением (▲/▼), отключения света/газа/воды — только если есть в данных, со ссылкой "
        "<a href=...>подробнее</a>; если нет — строку про отключения не пиши. В конце одна тёплая фраза на день.",
        f"Данные:\n{facts}")
    return _draft(cfg, "Утро", "☀️ Доброе утро, Узбекистан!", post["uz"], post["ru"], post["image_prompt"], score=9)


# ---------- 🌙 Вечерний дайджест ----------

def evening(cfg, state, cost):
    channel = cfg["channel"].lstrip("@")
    today = st.today()
    posts = [p for p in state.get("posts", []) if st.today(p["ts"]) == today and p.get("msg_id")
             and p.get("rubric") not in ("Утро", "Вечер", "Минутка юмора", "Рецепт", "Праздник дня")]
    if len(posts) < 2:
        return None
    views = state.get("posts_stats", {})
    posts.sort(key=lambda p: -(views.get(str(p["msg_id"]), {}).get("views", 0) + (p.get("score") or 0)))
    listing = "\n".join(f"- {p['title']} → https://t.me/{channel}/{p['msg_id']}" for p in posts[:5])
    post = _write(cfg, cost,
        "Задача: вечерний дайджест «Главное за день». Заголовок «🌙 Главное за день» (uz: «🌙 Kun yangiliklari»). "
        "Список до 5 пунктов: эмодзи + суть новости в 6–10 словах, вся строка — ссылка <a href=...> на пост. "
        "В конце вопрос к читателям в лёгком тоне (можно с доброй иронией: «что удивило больше — …"
        " или …?»), без шуток про людей, регионы и власть; если день тяжёлый — без иронии. image_prompt: вечерний Ташкент.",
        f"Посты дня (заголовок → ссылка):\n{listing}")
    return _draft(cfg, "Вечер", "🌙 Главное за день", post["uz"], post["ru"], post["image_prompt"], score=9)


# ---------- 🎉 Выходные: куда сходить и скидки ----------

def weekend(cfg, state, cost):
    found = llm.research(light(cfg),
        "Ты — редактор городского канала Ташкента. Найди в интернете актуальные на ближайшие выходные: "
        "события и места (концерты, выставки, фестивали, ярмарки, новые заведения) и скидки/акции в Ташкенте. "
        "Только то, что проходит именно в эти даты и с проверяемым источником. Верни 4–6 пунктов: что, где, когда, "
        "цена/скидка, ссылка на источник.",
        f"Сегодня {st.today()}. Ищи на русском и узбекском (afisha, ticketon, iticket, kun.uz, gazeta.uz, "
        f"instagram заведений).", cost, max_searches=cfg.get("schedule", {}).get("weekend", {}).get("max_searches", 5))
    if not found or len(found) < 200:
        return None
    post = _write(cfg, cost,
        "Задача: пост «🎉 Выходные в Ташкенте: куда сходить и где скидки». 4–6 пунктов: эмодзи, жирное название, "
        "где и когда, цена или размер скидки, ссылка <a href=...>подробнее</a> из данных. Пункты без ссылки и без "
        "даты не включай. В конце вопрос: куда пойдёте вы? image_prompt: уютная атмосфера выходных в Ташкенте.",
        f"Найденное:\n{found[:6000]}", reel=True)
    d = _draft(cfg, "Выходные", "🎉 Выходные в Ташкенте", post["uz"], post["ru"], post["image_prompt"], score=8)
    d["reel"] = _reel(post)
    return d


# ---------- 🏷 Скидки недели: раздел «Скидки» Afisha.uz, у каждой акции есть даты ----------

DEALS_URL = "https://www.afisha.uz/ru/shops"
MONTHS = {m: i + 1 for i, m in enumerate(("янв", "фев", "мар", "апр", "мая", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"))}


def deal_dates(text, today):
    """«17–31 декабря», «5 декабря – 5 января 2027», «26 декабря» → (начало, конец) или None.
    Без года — ближайший год к сегодня. Не разобрали дату — акцию не берём."""
    mon = r"(янв|фев|мар|апр|мая|июн|июл|авг|сен|окт|ноя|дек)[а-я]*\.?"
    m = re.search(rf"(\d{{1,2}})(?:\s+{mon})?(?:\s+(20\d\d))?\s*[–—-]\s*(\d{{1,2}})\s+{mon}(?:\s+(20\d\d))?", text.lower())
    if m:
        d1, m1, y1, d2, m2, y2 = m.groups()
    else:
        m = re.search(rf"(\d{{1,2}})\s+{mon}(?:\s+(20\d\d))?", text.lower())
        if not m:
            return None
        (d2, m2, y2), d1, m1, y1 = m.groups(), m.group(1), m.group(2), m.group(3)
    try:
        end = min((dt.date(y, MONTHS[m2], int(d2)) for y in ([int(y2)] if y2 else [today.year - 1, today.year, today.year + 1])),
                  key=lambda x: abs((x - today).days))
        start = dt.date(int(y1) if y1 else end.year, MONTHS[m1 or m2], int(d1))
        if start > end:
            start = start.replace(year=end.year - 1)
    except ValueError:
        return None
    return start, end


def active_deals(html, today, min_days=2):
    """Акции со страницы Афиши, которые уже идут и продлятся ещё хотя бы min_days дней: [{что, с, до, ссылка}]."""
    out = []
    for a in BeautifulSoup(html, "html.parser").select('a[href*="/discount/"]'):
        text = a.get_text(" ", strip=True)
        dates = deal_dates(text, today)
        link = requests.compat.urljoin(DEALS_URL, a["href"])
        if not dates or not link.startswith("https://www.afisha.uz/") or any(x["ссылка"] == link for x in out):
            continue
        if dates[0] <= today and (dates[1] - today).days >= min_days:
            out.append({"что": text[:160], "с": dates[0].isoformat(), "до": dates[1].isoformat(), "ссылка": link})
    return out


def deals(cfg, state, cost):
    """Подборка скидок. В пост попадает только акция с датой окончания, размером скидки и ссылкой на источник."""
    today = dt.date.fromisoformat(st.today())
    html = requests.get(DEALS_URL, headers=sources.UA, timeout=20).text
    shown = state.setdefault("deals_shown", {})
    found = []
    for x in active_deals(html, today):
        if x["ссылка"] in shown or len(found) >= 8:
            continue
        body = sources.article_text(x["ссылка"], 900).split("Воспроизводство, копирование")[0].strip()
        if re.search(r"\d\s*%|\d[\d\s]*сум|1\s*\+\s*1|2\s*\+\s*2|в подарок", body.lower()):  # нет размера выгоды — не берём
            found.append({**x, "условия": body})
    if len(found) < 3:
        print(f"[info] скидки: подходящих {len(found)}, пост не делаю")
        return None
    end = max(x["до"] for x in found[:6])
    post = _write(cfg, cost,
        "Задача: пост «🏷 Скидки недели». 3–6 пунктов: эмодзи, <b>магазин</b>, размер скидки, где, «до ДД месяца», ссылка "
        "<a href=...>условия</a> из данных. Дату окончания пиши у каждого пункта. Не хвали магазины и не призывай купить. "
        "Последняя строка в каждой части: «Не реклама. Проверено сегодня, условия уточняйте в магазине».",
        f"Сегодня {today}. Акции (данные Afisha.uz):\n{found[:6]}", reel=True)
    d = _draft(cfg, "Скидки", "🏷 Скидки недели: что действует сейчас", post["uz"], post["ru"], post["image_prompt"],
               score=8, link=DEALS_URL)
    d["reel"] = _reel(post)
    d["valid_until"] = end
    for x in found[:6]:
        shown[x["ссылка"]] = st.today()
    state["deals_shown"] = dict(sorted(shown.items(), key=lambda kv: kv[1])[-200:])
    return d


# ---------- 📌 Приветственный пост (закрепляется) ----------

def welcome(cfg, state, cost):
    """Приветственный пост (закрепляется): о чём канал — тезисами, без расписания."""
    ru = ("🇷🇺 <b>👋 Добро пожаловать в UZ Life Today!</b>\n"
          "Всё важное в Узбекистане — коротко и понятно:\n"
          "⚡ Главные новости страны: Ташкент и регионы\n"
          "💸 Цены, тарифы и курс валют\n"
          "🚇 Транспорт, дороги и авиарейсы\n"
          "⚖️ Законы и штрафы, которые касаются каждого\n"
          "🌤 Погода и отключения\n"
          "🎉 Куда сходить и где скидки\n"
          "💬 Обсуждаем в комментариях. Включите уведомления 🔔")
    uz = ("🇺🇿 <b>👋 UZ Life Today'ga xush kelibsiz!</b>\n"
          "O'zbekistondagi eng muhim yangiliklar — qisqa va tushunarli:\n"
          "⚡ Mamlakatning asosiy yangiliklari: Toshkent va viloyatlar\n"
          "💸 Narxlar, tariflar va valyuta kursi\n"
          "🚇 Transport, yo'llar va aviareyslar\n"
          "⚖️ Har kimga tegishli qonunlar va jarimalar\n"
          "🌤 Ob-havo va o'chirishlar\n"
          "🎉 Qayerga borish va chegirmalar\n"
          "💬 Izohlarda muhokama qilamiz. Bildirishnomalarni yoqing 🔔")
    d = _draft(cfg, "Приветствие", "📌 Приветственный пост", uz, ru,
               "A warm welcoming collage-like view of Uzbekistan at golden hour: Registan in Samarkand and "
               "modern Tashkent skyline, people walking in a green park in the foreground", score=10,
               cover=["O'zbekiston haqida eng muhimi", "Всё важное об Узбекистане"])
    d["id"], d["pin"] = f"welcome-{int(time.time())}", True
    return d


# ---------- Расписание ----------

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def due(cfg, state, cost, forced=()):
    """Черновики, которым подошло время (или вызванные командой)."""
    sch, out = cfg.get("schedule", {}), []
    done = state.setdefault("specials", {})
    hour, today = st.local_hour(), st.today()
    weekday = DAYS[time.gmtime(time.time() + st.TZ_OFFSET).tm_wday]
    for name, fn in (("morning", morning), ("evening", evening), ("weekend", weekend), ("deals", deals),
                     ("holiday", daily.holiday), ("recipe", daily.recipe), ("humor", daily.humor)):
        c = sch.get(name, {})
        on_time = (c.get("enabled") and hour >= c.get("hour", 0) and done.get(name) != today
                   and ("day" not in c or weekday == c["day"]) and ("days" not in c or weekday in c["days"])
                   and hour < c.get("hour", 0) + 3)  # проспали дольше 3 часов — пропускаем
        if name in forced or on_time:
            done[name] = today
            try:
                d = fn(cfg, state, cost)
                state.get("specials_failed", {}).pop(name, None)
            except Exception as e:
                print(f"[warn] рубрика {name}: {e}")
                d, failed = None, state.setdefault("specials_failed", {})
                n = failed.get(name, [today, 0])
                failed[name] = [today, n[1] + 1 if n[0] == today else 1]
                if failed[name][1] < 3 and name not in forced:  # сбой сети или ИИ: ещё две попытки в следующие запуски
                    done.pop(name)
            if d:
                st.event(state, "writer", f"рубрика «{d['rubric']}» готова")
                out.append(d)
    if "welcome" in forced:
        out.append(welcome(cfg, state, cost))
    return out
