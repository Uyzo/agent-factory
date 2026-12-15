"""Регулярные рубрики по расписанию: утренняя сводка, вечерний дайджест, «Выходные», приветственный пост.

Каждая функция возвращает черновик {id, text, title, score, link, rubric, image?} или None.
Время — по Ташкенту, настройки — config.yaml → schedule.
"""
import time

import requests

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


def _draft(cfg, name, title, text_uz, text_ru, image_prompt, score=8, link="#"):
    text = f"{text_uz.strip()}\n\n{text_ru.strip()}\n\n{esc(cfg['footer'])}"
    d = {"id": f"{name}-{st.today()}", "text": text, "title": title, "score": score, "link": link, "rubric": name}
    img = cfg.get("images", {})
    if image_prompt and img.get("enabled") and images.available():
        cover = title.split(" ", 1)[-1] if title and not title[0].isalnum() else title  # без эмодзи
        d["cover"] = [cover]
        d["image"] = images.make(image_prompt, img, cover)
    return d


def _write(cfg, cost, task, facts):
    """Haiku пишет пост на двух языках по готовым фактам (HTML: только <b>, <i>, <a>)."""
    system = (cfg["writer_prompt"].split("Правила:")[0]
              + "Пиши коротко и тепло, как сосед-ташкентец. Только факты из присланных данных, ничего не выдумывай. "
                "Разметка — Telegram HTML: только <b>, <i>, <a href=...>. Поля uz (латиница) и ru — готовые части поста, "
                "каждая начинается с флага (🇺🇿 / 🇷🇺) и жирного заголовка. image_prompt — бриф художнику на английском, "
                "без текста и букв.\n\n" + task)
    return llm.ask_json(cfg["models"]["writer_model"], system, facts, POST_SCHEMA, cost)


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
             and p.get("rubric") not in ("Утро", "Вечер")]
    if len(posts) < 2:
        return None
    views = state.get("posts_stats", {})
    posts.sort(key=lambda p: -(views.get(str(p["msg_id"]), {}).get("views", 0) + (p.get("score") or 0)))
    listing = "\n".join(f"- {p['title']} → https://t.me/{channel}/{p['msg_id']}" for p in posts[:5])
    post = _write(cfg, cost,
        "Задача: вечерний дайджест «Главное за день». Заголовок «🌙 Главное за день» (uz: «🌙 Kun yangiliklari»). "
        "Список до 5 пунктов: эмодзи + суть новости в 6–10 словах, вся строка — ссылка <a href=...> на пост. "
        "В конце вопрос к читателям: какая новость дня зацепила больше всего. image_prompt: вечерний Ташкент.",
        f"Посты дня (заголовок → ссылка):\n{listing}")
    return _draft(cfg, "Вечер", "🌙 Главное за день", post["uz"], post["ru"], post["image_prompt"], score=9)


# ---------- 🎉 Выходные: куда сходить и скидки ----------

def weekend(cfg, state, cost):
    found = llm.research(cfg["models"]["writer_model"],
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
        f"Найденное:\n{found[:6000]}")
    return _draft(cfg, "Выходные", "🎉 Выходные в Ташкенте", post["uz"], post["ru"], post["image_prompt"], score=8)


# ---------- 📌 Приветственный пост (закрепляется) ----------

def welcome(cfg, state, cost):
    sch = cfg.get("schedule", {})
    m, e, w = sch.get("morning", {}), sch.get("evening", {}), sch.get("weekend", {})
    days = {"mon": "пн", "tue": "вт", "wed": "ср", "thu": "чт", "fri": "пт", "sat": "сб", "sun": "вс"}
    days_uz = {"mon": "dush", "tue": "sesh", "wed": "chor", "thu": "pay", "fri": "jum", "sat": "shan", "sun": "yak"}
    av = next((r for r in cfg.get("rubrics", []) if r["name"] == "Авиация"), None)
    ru = ("🇷🇺 <b>👋 Добро пожаловать в UZ Life Today!</b>\n"
          "Всё важное об Узбекистане — коротко, каждый день:\n"
          f"☀️ <b>{m.get('publish', '8:00')}</b> — утренняя сводка: погода, курс, отключения\n"
          "⚡ <b>днём</b> — главные новости страны\n"
          + (f"✈️ <b>{'/'.join(days[d] for d in av['days'])}</b> — авиация и путешествия\n" if av else "")
          + f"🎉 <b>{days.get(w.get('day', 'thu'), 'чт')}</b> — куда сходить на выходных и где скидки\n"
          f"🌙 <b>{e.get('hour', 20)}:00</b> — главное за день\n"
          "💬 Обсуждаем в комментариях. Включите уведомления 🔔")
    uz = ("🇺🇿 <b>👋 UZ Life Today'ga xush kelibsiz!</b>\n"
          "O'zbekiston haqida eng muhimi — qisqa, har kuni:\n"
          f"☀️ <b>{m.get('publish', '8:00')}</b> — tonggi xabarlar: ob-havo, kurs, o'chirishlar\n"
          "⚡ <b>kun davomida</b> — mamlakat yangiliklari\n"
          + (f"✈️ <b>{'/'.join(days_uz[d] for d in av['days'])}</b> — aviatsiya va sayohat\n" if av else "")
          + f"🎉 <b>{days_uz.get(w.get('day', 'thu'), 'pay')}</b> — dam olish kunlari qayerga borish va chegirmalar\n"
          f"🌙 <b>{e.get('hour', 20)}:00</b> — kun yangiliklari\n"
          "💬 Izohlarda muhokama qilamiz. Bildirishnomalarni yoqing 🔔")
    d = _draft(cfg, "Приветствие", "📌 Приветственный пост", uz, ru,
               "A warm welcoming collage-like view of Uzbekistan at golden hour: Registan in Samarkand and "
               "modern Tashkent skyline, people walking in a green park in the foreground", score=10)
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
    for name, fn in (("morning", morning), ("evening", evening), ("weekend", weekend)):
        c = sch.get(name, {})
        on_time = (c.get("enabled") and hour >= c.get("hour", 0) and done.get(name) != today
                   and (name != "weekend" or weekday == c.get("day", "thu"))
                   and hour < c.get("hour", 0) + 3)  # проспали дольше 3 часов — пропускаем
        if name in forced or on_time:
            done[name] = today
            try:
                d = fn(cfg, state, cost)
            except Exception as e:
                print(f"[warn] рубрика {name}: {e}")
                d = None
            if d:
                st.event(state, "writer", f"рубрика «{d['rubric']}» готова")
                out.append(d)
    if "welcome" in forced:
        out.append(welcome(cfg, state, cost))
    return out
