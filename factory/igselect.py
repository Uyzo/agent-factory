"""Отбор роликов для Instagram: 5–6 в день, только то, что смотрят люди не из Ташкента и не подписчики.

Три корзины (config.yaml → instagram.select):
  priority — «Что изменится с 1 января», деньги и цены, лёгкие истории людей и мест, крупный транспорт
             по Ташкенту: выходят всегда, пока не набралось max_per_day;
  fill     — всё остальное, кроме запрещённого: только сильные (оценка от fill_min_score) и только пока
             свободно больше fill_reserve мест (их держим под приоритетные);
  block    — погода и утренняя сводка, точечные отключения света/газа/воды, узкие региональные новости,
             происшествия: в Instagram не идут никогда.
Добор: если к topup_hour вышло меньше min_per_day роликов — раз в запуск берём лучший из сегодняшних
постов Telegram, которые ещё не были в Instagram (сначала priority, потом fill по оценке), но не block.
"""
import time

from factory import state as st

DEFAULT = {
    "priority_topics": ["money", "people", "places", "curious", "culture", "travel"],
    "priority_rubrics": ["Что изменится", "Скидки", "Новое место", "Отдых", "Выходные"],
    "priority_keywords": ["с 1 января", "с нового года", "вступает в силу", "вступят в силу", "подорожа", "подешев",
                          "цена", "цены", "цен ", "тариф", "зарплат", "пенси", "пособи", "штраф", "1-yanvardan",
                          "kuchga kiradi", "narx"],
    "transport_city_keywords": ["метро", "автобус", "электробус", "трамва", "поезд", "вокзал", "аэропорт", "такси",
                                "brt", "проезд", "маршрут", "afrosiyob", "афросиаб", "рейс"],
    "transport_point_keywords": ["перекро", "перекрыт", "ограничат движение", "ограничено движение",
                                 "ремонт дорог", "на улице", "улиц", "пробк"],
    "block_topics": ["weather", "incidents"],
    "block_keywords": ["погод", "снег", "дожд", "туман", "гололед", "гололёд", "морозы", "мороз до", "жара", "отключ",
                       "без света", "без газа", "без воды", "подачу газа", "подача газа", "подачи газа", "дтп",
                       "авари", "погиб", "пожар", "убий"],
    "regional_keywords": ["самарканд", "бухар", "ферган", "андижан", "наманган", "карши", "кашкадар", "нукус",
                          "каракалпак", "термез", "сурхандар", "хорезм", "ургенч", "навои", "джизак", "сырдар",
                          "чирчик", "ангрен", "алмалык", "коканд", "маргилан"],
    "regional_ok_topics": ["money", "people", "places", "curious", "culture", "travel"],
    "countrywide_keywords": ["ташкент", "узбекистан", "по стране", "по всей стране", "регионах", "регионами",
                             "областях", "по республике", "направлени", "toshkent", "o'zbekiston", "viloyatlar"],
    # Чужие новости (Китай, Марс, Дубай) Instagram показывает меньшему числу людей: медиана охвата 78 против 106
    # у новостей про Узбекистан (33 ролика, 20–25.12). Пропускаем только при доборе.
    "local_required_topics": ["curious", "tech", "culture", "places", "people"],
    "local_keywords": ["узбек", "ташкент", "сум", "хоким", "махалл", "сенат", "президент", "в стране"],
    "fill_min_score": 8,
    "fill_reserve": 2,
    "min_score": 6,
    "topup_hour": 19,
}


def _cfg(cfg):
    ig = cfg.get("instagram", {})
    c = {**DEFAULT, **({"min_score": ig["min_score"]} if "min_score" in ig else {}), **(ig.get("select") or {})}
    return c, ig


def _text(draft):
    return " ".join(str(draft.get(k) or "") for k in ("title", "ru_text")).lower()


def classify(cfg, draft):
    """→ ("priority" | "fill" | "block", причина)."""
    c, ig = _cfg(cfg)
    text, topic, rubric = _text(draft), draft.get("topic"), draft.get("rubric")
    if draft.get("pin"):
        return "block", "закреплённый пост"
    if rubric in ig.get("skip_rubrics", []):
        return "block", f"рубрика «{rubric}»"
    if topic in c["block_topics"]:
        return "block", f"тема {topic}"
    hit = next((k for k in c["block_keywords"] if k in text), None)
    if hit and not (rubric in c["priority_rubrics"]):
        return "block", f"слово «{hit}» (погода, отключения, происшествия)"
    # Узкая региональная: про один регион (рубрика «Регионы» или одно название области/города), без Ташкента
    # и без признаков «по всей стране». Транспорт одного региона (трамваи Самарканда) — тоже сюда; поезда
    # Ташкент — Ургенч или на Бухару, Андижан и Ургенч — уже не региональные.
    hits = {k for k in c["regional_keywords"] if k in text}
    countrywide = any(k in text for k in c["countrywide_keywords"]) or len(hits) >= 2
    regional = (rubric == "Регионы" or hits) and not countrywide
    if regional and topic not in c["regional_ok_topics"] and rubric not in ("Новое место", "Отдых", "Скидки", "Выходные"):
        return "block", "узкая региональная новость"
    if rubric in c["priority_rubrics"]:
        return "priority", f"рубрика «{rubric}»"
    if topic in c["local_required_topics"] and not hits and not countrywide \
            and not any(k in text for k in c["local_keywords"]):
        return "foreign", "новость не про Узбекистан"
    if topic in c["priority_topics"]:
        return "priority", f"тема {topic}"
    if topic == "transport" or any(k in text for k in c["transport_city_keywords"]):
        if any(k in text for k in c["transport_point_keywords"]):
            return "fill", "точечное транспортное (перекрытие улиц)"
        if any(k in text for k in c["transport_city_keywords"]):
            return "priority", "транспорт по Ташкенту или стране"
    kw = next((k for k in c["priority_keywords"] if k in text), None)
    if kw:
        return "priority", f"слово «{kw}»"
    return "fill", "обычная новость"


def count_today(s):
    return st.day(s).get("ig_posts", 0)


def decide(cfg, s, draft):
    """Сразу после Telegram: публиковать ли этот пост роликом в Instagram. → (да/нет, причина)."""
    c, ig = _cfg(cfg)
    kind, why = classify(cfg, draft)
    n, cap = count_today(s), ig.get("max_per_day", 6)
    score = draft.get("score", 0)
    if kind == "block":
        return False, why
    if kind == "foreign":
        return False, f"{why}: возьму при доборе, если не хватит"
    if n >= cap:
        return False, f"лимит {cap} роликов на сегодня"
    if score < c["min_score"]:
        return False, f"оценка {score} ниже {c['min_score']}"
    if kind == "priority":
        return True, why
    if score < c["fill_min_score"]:
        return False, f"{why}: оценка {score} < {c['fill_min_score']}, возьму при доборе, если не хватит"
    if n >= cap - c["fill_reserve"]:
        return False, f"{why}: последние {c['fill_reserve']} места держу под приоритетные темы"
    return True, why


def topup_candidate(cfg, s):
    """К вечеру роликов меньше min_per_day — лучший из сегодняшних постов Telegram, которых нет в Instagram."""
    c, ig = _cfg(cfg)
    if st.local_hour() < c["topup_hour"] or count_today(s) >= ig.get("min_per_day", 5):
        return None
    q = cfg.get("schedule", {}).get("quiet_hours")
    if q and (st.local_hour() >= q[0] or st.local_hour() < q[1]):
        return None
    today, best = st.today(), []
    for d in s.get("drafts", {}).values():
        if d.get("status") != "published" or d.get("ig") or not d.get("photo") or d.get("ig_tried"):
            continue
        if st.today(d.get("published") or d.get("created")) != today or d.get("score", 0) < c["min_score"]:
            continue
        kind, _ = classify(cfg, d)
        if kind != "block":
            best.append(({"priority": 2, "fill": 1}.get(kind, 0), d.get("score", 0), d.get("published", 0), d))
    if not best:
        return None
    return max(best, key=lambda x: x[:3])[3]


def reason_line(cfg, draft):
    kind, why = classify(cfg, draft)
    return {"priority": "приоритет", "fill": "обычная", "foreign": "только добор", "block": "не для Instagram"}[kind] + f" ({why})"


def stamp(draft, ok, why):
    """Запоминаем решение на черновике — его видно в state и пульте."""
    draft["ig_pick"] = {"ok": ok, "why": why[:120], "ts": round(time.time())}
