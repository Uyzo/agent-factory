"""Отдел «Новости UZ»: сборщик → отборщик → автор → художник → черновик на одобрение."""
import json
import re
import time

from factory import images, llm, sources
from factory import state as st
from factory.telegram import esc

TOPICS = ["energy", "weather", "transport", "money", "law", "education", "holidays", "travel", "people",
          "places", "curious", "culture", "sport", "tech", "health", "incidents", "society", "other"]

SCORE_SCHEMA = {
    "type": "object",
    "properties": {"items": {"type": "array", "items": {
        "type": "object",
        "properties": {"id": {"type": "string"}, "score": {"type": "integer"},
                       "story_key": {"type": "string"}, "topic": {"type": "string", "enum": TOPICS}},
        "required": ["id", "score", "story_key", "topic"], "additionalProperties": False}}},
    "required": ["items"], "additionalProperties": False,
}

TOPIC_HELP = ("Темы (topic): energy — свет, газ, топливо, отключения; weather — погода; transport — дороги, поезда, "
              "авиа, такси; money — цены, тарифы, налоги, зарплаты, кредиты, курс; law — законы, штрафы, документы, "
              "госуслуги; education — школы, вузы, каникулы; holidays — праздники, выходные, ёлки; travel — визы, "
              "путешествия, туризм; people — истории людей; places — город, места, архитектура, стройки; curious — "
              "необычное, рекорды, животные, забавное; culture — афиша, кино, музыка; sport; tech; health; "
              "incidents — ЧП, криминал, аварии; society — общество, миграция; other.")


# ---------- Микс тем: не повторяться, держать лёгкий контент, учиться на своих просмотрах ----------

NOT_NEWS = ("Утро", "Вечер", "Приветствие", "Праздник дня", "Рецепт", "Минутка юмора", "Выходные", "Скидки")


def _today_topics(state):
    """Сколько постов каждой темы уже вышло, в очереди или на проверке сегодня."""
    today, out = st.today(), {}
    for d in state.get("drafts", {}).values():
        if d.get("topic") and d["status"] in ("published", "queued", "pending") and st.today(d.get("created")) == today:
            out[d["topic"]] = out.get(d["topic"], 0) + 1
    return out


def _recent(state, days=3):
    """Что публиковали за последние дни — отборщик снижает оценку повторам."""
    cut = time.time() - days * 86400
    return [p for p in state.get("posts", []) if p["ts"] >= cut and p.get("rubric") not in NOT_NEWS]


def topic_perf(state, days=14):
    """Какие темы у нас читают лучше: медиана просмотров поста / подписчики (%) по теме, если постов ≥ 3."""
    members, stats, cut, by = state.get("members", []), state.get("posts_stats", {}), time.time() - days * 86400, {}
    for p in state.get("posts", []):
        st_ = stats.get(str(p.get("msg_id")), {})
        v = st_.get("v24") if st_.get("v24") is not None else st_.get("views")
        m = [n for t, n in members if t <= p["ts"]]
        if p.get("topic") and p["ts"] >= cut and v is not None and m and m[-1]:
            by.setdefault(p["topic"], []).append(100 * v / m[-1])
    return {t: round(sorted(v)[len(v) // 2]) for t, v in by.items() if len(v) >= 3}


def mix_context(cfg, state):
    """Подсказка отборщику: что уже было, какие темы перегружены, что у нас читают."""
    c = cfg.get("content", {})
    recent = _recent(state)
    lines = []
    if recent:
        lines.append("Уже публиковали за 3 дня (повтор той же темы без нового важного факта — оценка не выше 5):")
        lines += [f"- [{p.get('topic', '?')}] {p['title']}" for p in recent[-30:]]
    today = _today_topics(state)
    caps = c.get("caps_per_day", {})
    full = [t for t, n in today.items() if n >= caps.get(t, caps.get("default", 2))]
    if full:
        lines.append("Темы, по которым сегодня лимит уже исчерпан: " + ", ".join(full))
    perf = topic_perf(state)
    if perf:
        lines.append("Доля читающих по нашим темам за 2 недели, %: " +
                     ", ".join(f"{t} {v}" for t, v in sorted(perf.items(), key=lambda kv: -kv[1])))
    return "\n".join(lines)


def pick(cfg, state, scored, by_id, stories):
    """Отбор кандидатов: порог важности, лимиты тем в день, разнообразие и квота лёгкого контента."""
    c = cfg.get("content", {})
    caps, light = c.get("caps_per_day", {}), set(c.get("light_topics", []))
    today = _today_topics(state)
    light_today = sum(n for t, n in today.items() if t in light)
    recent = {}
    for p in _recent(state):
        recent[p.get("topic")] = recent.get(p.get("topic"), 0) + 1
    def adjusted(s):  # чем больше таких тем сегодня и за 3 дня, тем ниже; лёгкое — выше, пока квота не набрана
        a = s["score"] - 1.5 * today.get(s["topic"], 0) - 0.3 * recent.get(s["topic"], 0)
        if s["topic"] in light and light_today < c.get("light_per_day", 0):
            a += 1.5
        return a
    out = []
    for s in sorted(scored, key=adjusted, reverse=True):
        light_ok = s["topic"] in light and s["score"] >= c.get("light_min_score", cfg["min_score"])
        if (s["score"] < cfg["min_score"] and not light_ok) or s["id"] not in by_id or s["story_key"] in stories:
            continue
        cap = caps.get(s["topic"], caps.get("default", 2))
        if today.get(s["topic"], 0) >= cap and s["score"] < c.get("cap_override_score", 10):
            continue  # тема на сегодня исчерпана (срочное важности 10 — всё равно берём)
        stories.add(s["story_key"])
        today[s["topic"]] = today.get(s["topic"], 0) + 1
        if s["topic"] in light:
            light_today += 1
        out.append((by_id[s["id"]], s["score"], s["topic"]))
    return out


def news_today(state):
    """Сколько новостей (без сводок и лёгких рубрик) сегодня уже прислали на одобрение."""
    return sum(1 for d in state.get("drafts", {}).values()
               if st.today(d.get("created")) == st.today() and d.get("rubric") not in NOT_NEWS)


def reserve(cfg, state, fresh, scored, taken):
    """Откладываем новости, которые чуть не дотянули до порога: пригодятся, если день окажется тихим."""
    c, now = cfg.get("content", {}).get("topup") or {}, time.time()
    if not c.get("enabled"):
        return
    pool, by_id = state.setdefault("reserve", {}), {i["id"]: i for i in fresh}
    for s in scored:
        if s["id"] in by_id and s["id"] not in taken and s["score"] >= c["min_score"]:
            i = by_id[s["id"]]
            pool[s["id"]] = {**{k: i[k] for k in ("id", "title", "summary", "link", "source")}, "ts": now,
                             "published": i.get("published", now), **{k: s[k] for k in ("score", "topic", "story_key")}}
    state["reserve"] = {k: v for k, v in pool.items() if now - v["published"] < c.get("max_age_hours", 12) * 3600}


def topup(cfg, state, drafted):
    """Тихий день: к after_hour пришло меньше min_news новостей → [(материал, оценка, тема)] из отложенных, лучшие первыми.
    Порог ниже обычного, но лимиты тем в день и запрет повторов те же. Сколько из них написать, решает collect."""
    c = cfg.get("content", {}).get("topup") or {}
    if not c.get("enabled") or not c["after_hour"] <= st.local_hour() < c.get("until_hour", 21):
        return []
    if news_today(state) + drafted >= c["min_news"]:
        return []
    pool = {k: v for k, v in state.get("reserve", {}).items() if k not in state.get("drafts", {})}
    soft = {**cfg, "min_score": c["min_score"]}
    return pick(soft, state, [{**v, "id": k} for k, v in pool.items()], pool, set(state.get("recent_stories", [])))


def tone(cfg, topic):
    """Можно ли шутить: в лёгких и нейтральных темах — да, в тяжёлых — никогда."""
    h = cfg.get("content", {}).get("humor", {})
    if not h.get("enabled") or topic in h.get("no_joke_topics", []):
        return "\n\nТон: серьёзно и бережно, без шуток и без вопросов к читателю."
    if topic in h.get("joke_topics", []):
        return "\n\n" + h.get("note", "")
    return "\n\n" + h.get("neutral_note", "")

POST_FIELDS = ("uz_title", "uz_text", "uz_cover", "ru_title", "ru_text", "ru_cover", "image_prompt",
               "reel_hook", "reel_voice")
POST_SCHEMA = {
    "type": "object",
    "properties": {"skip": {"type": "boolean"},
                   **{k: {"type": "string"} for k in POST_FIELDS},
                   "shots": {"type": "array", "items": {"type": "string"}}},
    "required": ["skip", *POST_FIELDS, "shots"], "additionalProperties": False,
}
BASIC_FIELDS = tuple(f for f in POST_FIELDS if not f.startswith("reel_"))
BASIC_SCHEMA = {"type": "object",   # запасная схема без полей ролика: пост важнее ролика
                "properties": {"skip": {"type": "boolean"}, **{k: {"type": "string"} for k in BASIC_FIELDS}},
                "required": ["skip", *BASIC_FIELDS], "additionalProperties": False}
TEXT_FIELDS = POST_FIELDS[:6]          # это пишет writer_model
VISUAL_FIELDS = POST_FIELDS[6:]        # это (и shots) — light_model, по готовому тексту
TEXT_SCHEMA = {"type": "object", "properties": {"skip": {"type": "boolean"}, **{k: {"type": "string"} for k in TEXT_FIELDS}},
               "required": ["skip", *TEXT_FIELDS], "additionalProperties": False}
VISUAL_SCHEMA = {"type": "object", "properties": {**{k: {"type": "string"} for k in VISUAL_FIELDS},
                                                  "shots": {"type": "array", "items": {"type": "string"}}},
                 "required": [*VISUAL_FIELDS, "shots"], "additionalProperties": False}
VISUAL_SYSTEM = ("Ты — художник и редактор роликов канала «UZ Life Today». Пост уже написан, придумай к нему картинку и ролик. "
                 "Факты, цифры и названия бери только из поста и материала, ничего не добавляй.\n")


_CYR = dict(zip("абвгдезийклмнопрстуфхъэқғҳў", ["a", "b", "v", "g", "d", "e", "z", "i", "y", "k", "l", "m", "n", "o", "p", "r", "s", "t",
                                               "u", "f", "x", "'", "e", "q", "g'", "h", "o'"]),
            **{"ё": "yo", "ж": "j", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sh", "ы": "i", "ь": "", "ю": "yu", "я": "ya"})


def latin(text):
    """В узбекской латинице модель иногда вставляет русские буквы внутрь слова («Aytishlarича») — меняем на латинские.
    Слова целиком на кириллице не трогаем: это названия."""
    def word(m):
        w = m.group(0)
        if not re.search(r"[A-Za-z]", w):
            return w
        return "".join(_CYR.get(c, c) if c.islower() else _CYR.get(c.lower(), c).capitalize() for c in w)
    return re.sub(r"[A-Za-zА-Яа-яЁёҚқҒғҲҳЎў'‘’ʻ]*[А-Яа-яЁёҚқҒғҲҳЎў][A-Za-zА-Яа-яЁёҚқҒғҲҳЎў'‘’ʻ]*", word, text)


def render(post, item, cfg, credit=""):
    def part(flag, lang):
        return f"{flag} <b>{esc(post[f'{lang}_title'])}</b>\n{esc(post[f'{lang}_text'])}"
    return (f"{part('🇺🇿', 'uz')}\n\n{part('🇷🇺', 'ru')}\n\n"
            f"🔗 <a href=\"{esc(item['link'])}\">{esc(item['source'])}</a>\n"
            + (f"{esc(credit)}\n" if credit else "")
            + f"{esc(cfg['footer'])}")


def capped(cfg, state):
    """Дневной предел расхода выбран? Учитываем и дорогие рубрики по графику, которые сегодня ещё впереди."""
    c = cfg.get("spend") or {}
    if not c.get("day_usd"):
        return False
    weekday, ahead = DAYS[time.gmtime(time.time() + st.TZ_OFFSET).tm_wday], 0
    for name, usd in (c.get("reserve") or {}).items():
        r = cfg.get("schedule", {}).get(name) or {}
        if r.get("enabled") and r.get("day") == weekday and st.local_hour() < r.get("hour", 0):
            ahead += usd
    return st.spent_today(state) + ahead >= c["day_usd"]


def hold(cfg, state, items):
    """Обычные новости, которые не написали из-за предела: ждут утра, лучшие первыми."""
    c, now = cfg.get("spend") or {}, time.time()
    box = {h["item"]["id"]: h for h in state.get("held", []) if now - h["ts"] < c.get("hold_hours", 18) * 3600}
    for item, score, topic in items:
        box[item["id"]] = {"item": {k: item.get(k, "") for k in ("id", "title", "summary", "link", "source")},
                           "score": score, "topic": topic, "ts": now}
    state["held"] = sorted(box.values(), key=lambda h: (-h["score"], -h["ts"]))[:c.get("hold_max", 6)]


def collect(cfg, state, cost, dry_run=False):
    """Возвращает список новых черновиков: [{id, text, score, link, title, image?, rubric?}]."""
    seen = state.setdefault("seen", {})
    fresh = [i for i in sources.fetch_feeds(cfg["sources"], cfg["max_age_hours"])
             if i["id"] not in seen]
    # убираем дубли ссылок внутри одного сбора, берём самые свежие
    fresh = list({i["id"]: i for i in fresh}.values())
    fresh.sort(key=lambda i: i["published"], reverse=True)
    fresh = fresh[:60]
    print(f"[info] новых материалов: {len(fresh)}")
    if dry_run:
        for i in fresh[:15]:
            print(f"  - [{i['source']}] {i['title']}")
        return []
    st.event(state, "collector", f"прочитал источники: новых материалов {len(fresh)}")
    stats = {"fetched": len(fresh), "candidates": 0, "written": 0, "skipped": 0, "images": 0}
    candidates = []
    if fresh:
        # 1. Отборщик (дешёвая модель): оценка важности и группировка одинаковых историй
        listing = "\n".join(f"{i['id']} | {i['source']} | {i['title']} | {i['summary'][:200]}"
                            for i in fresh)
        context = mix_context(cfg, state)
        scored = llm.ask_json(cfg["models"]["scorer_model"], cfg["scorer_prompt"] + "\n" + TOPIC_HELP,
                              (f"{context}\n\n" if context else "") +
                              f"Новости (id | источник | заголовок | анонс):\n{listing}",
                              SCORE_SCHEMA, cost)["items"]
        now = time.time()
        for i in fresh:
            seen[i["id"]] = now  # оценённое больше не оцениваем

        by_id = {i["id"]: i for i in fresh}
        stories = set(state.get("recent_stories", []))
        candidates = pick(cfg, state, scored, by_id, stories)
        state["recent_stories"] = list(stories)[-200:]
        remember_for_rubrics(cfg, state, fresh, {s["id"]: s["score"] for s in scored})
        reserve(cfg, state, fresh, scored, {i["id"] for i, _, _ in candidates})
        stats["candidates"] = len(candidates)
        st.event(state, "scorer", f"оценил {len(scored)}, отобрал с учётом микса тем: {len(candidates)}")
    print(f"[info] кандидатов: {len(candidates)}")

    # Дневной предел расхода: обычное ждёт утра, срочное пишем. Утром отложенное встаёт рядом с новым
    urgent, full = (cfg.get("spend") or {}).get("urgent_score", 9), capped(cfg, state)
    if full:
        hold(cfg, state, [c for c in candidates if c[1] < urgent])
        if len(candidates) > sum(c[1] >= urgent for c in candidates):
            st.event(state, "writer", f"дневной предел расхода: обычные новости ждут утра ({len(state['held'])})")
        candidates = [c for c in candidates if c[1] >= urgent]
    elif state.get("held"):
        hold(cfg, state, [])      # убираем устаревшее
        candidates = sorted(candidates + [(h["item"], h["score"], h["topic"]) for h in state["held"]], key=lambda c: -c[1])

    # 2. Автор: пост на двух языках; пустые материалы пропускает и берёт следующий
    drafts = []
    for item, score, topic in candidates:
        if len(drafts) >= cfg["max_drafts_per_run"]:
            break
        if not full and capped(cfg, state) and score < urgent:   # предел выбрали посреди запуска
            hold(cfg, state, [(item, score, topic)])
            continue
        state["held"] = [h for h in state.get("held", []) if h["item"]["id"] != item["id"]]
        draft = write(cfg, item, score, cost, stats, extra=tone(cfg, topic), topic=topic)
        if draft:
            drafts.append(draft)
    full = capped(cfg, state)
    rubric = None if full else rubric_draft(cfg, state, cost, stats, {d["id"] for d in drafts})
    if rubric:
        drafts.append(rubric)
    # 3. Тихий день: добираем из новостей, которые чуть не дотянули до порога
    extra, need = [] if full else topup(cfg, state, len(drafts)), (cfg.get("content", {}).get("topup") or {}).get("min_news", 0)
    for item, score, topic in extra[:6]:
        if len(drafts) >= cfg["max_drafts_per_run"] or news_today(state) + len(drafts) >= need:
            break
        state["reserve"].pop(item["id"], None)
        if item["id"] in {d["id"] for d in drafts}:
            continue
        draft = write(cfg, item, score, cost, stats, extra=tone(cfg, topic), topic=topic)
        if draft:
            draft["topup"] = True
            state.setdefault("recent_stories", []).append(item["story_key"])
            drafts.append(draft)
            st.event(state, "writer", f"тихий день, добираю: {draft['title']}")

    stats["written"] = len(drafts)
    if drafts or stats["skipped"]:
        st.event(state, "writer", f"написал постов: {len(drafts)}, пропустил пустых: {stats['skipped']}")
    if stats["images"]:
        st.event(state, "artist", f"нарисовал иллюстраций: {stats['images']}")
    st.bump(state, "drafts", len(drafts))
    state.setdefault("runs", []).append({"ts": time.time(), **stats})
    state["runs"] = state["runs"][-100:]
    return drafts


def visual(cfg, post, body, cost):
    """Картинка и ролик к готовому тексту — на дешёвой модели. Не вышло — пост идёт с простой картинкой и без ролика."""
    try:
        got = llm.ask_json(cfg["models"]["light_model"], (VISUAL_SYSTEM + cfg["visual_prompt"],),
                           json.dumps({"заголовок": post["ru_title"], "пост": post["ru_text"], "материал": body[:2500]},
                                      ensure_ascii=False),
                           VISUAL_SCHEMA, cost, effort=cfg["models"].get("light_effort"), max_tokens=8000)
        return got if got["image_prompt"].strip() else {}
    except Exception as e:
        print(f"[warn] картинка и ролик не описаны: {e}")
        return {}


def write(cfg, item, score, cost, stats, extra="", credit="", topic=None, model=None, effort=None):
    """Автор + художник: один материал → черновик (или None, если писать не о чем)."""
    body = item.get("body") or sources.article_text(item["link"]) or item["summary"]
    material = json.dumps({"title": item["title"], "source": item["source"],
                           "text": body}, ensure_ascii=False)
    post = None
    split = not model and cfg["models"].get("light_model")  # новость: текст — сильная модель, картинка и ролик — дешёвая
    prompt = cfg["writer_prompt"] if split else cfg["writer_prompt"] + cfg["visual_prompt"]
    for schema in ((TEXT_SCHEMA, TEXT_SCHEMA) if split else (POST_SCHEMA, BASIC_SCHEMA)):
        try:
            post = llm.ask_json(model or cfg["models"]["writer_model"], (prompt, extra),
                                f"Материал:\n{material}", schema, cost,
                                effort=effort or cfg["models"].get("writer_effort"), max_tokens=8000 if model else 4000)
            break
        except Exception as e:
            print(f"[warn] автор не справился с {item['link']}: {e}")
    if not post:
        return None
    if post["skip"]:
        stats["skipped"] += 1
        print(f"[info] автор пропустил (мало фактов): {item['title']}")
        return None
    if split:
        post.update({"image_prompt": f"Photorealistic news illustration about: {post['ru_title']}, Uzbekistan",
                     **visual(cfg, post, body, cost)})
    post.update({k: latin(post[k]) for k in ("uz_title", "uz_text", "uz_cover")})
    draft = {"id": item["id"], "text": render(post, item, cfg, credit), "score": score,
             "link": item["link"], "title": post["ru_title"], "cover": [post["uz_cover"], post["ru_cover"]],
             "image_prompt": post["image_prompt"], "ru_text": post["ru_text"],  # — для Reels
             "topic": topic}
    if post.get("reel_hook"):
        draft["reel"] = {"hook": post["reel_hook"], "voice": post["reel_voice"], "shots": post["shots"][:4]}
    img_cfg = cfg.get("images", {})
    if img_cfg.get("enabled") and images.available():
        draft["image"] = images.make(post["image_prompt"], img_cfg,  # bytes или None
                                     post["uz_cover"], post["ru_cover"])
        stats["images"] += bool(draft["image"])
    return draft


# ---------- Рубрики с партнёрами (например, «Авиация» с @Tashkent_SkyNews) ----------

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def _matches(rubric, item):
    if rubric.get("sources") and item["source"] not in rubric["sources"]:
        return False
    text = f"{item['title']} {item['summary']}".lower()
    return any(k.lower() in text for k in rubric["keywords"])


def remember_for_rubrics(cfg, state, fresh, score_of):
    """Подходящие под рубрики материалы откладываем в запас на 3 дня."""
    pool = state.setdefault("rubric_pool", {})
    now = time.time()
    for r in cfg.get("rubrics", []):
        items = pool.setdefault(r["name"], [])
        for i in fresh:
            if _matches(r, i) and all(x["id"] != i["id"] for x in items):
                items.append({**{k: i[k] for k in ("id", "title", "summary", "link", "source")},
                              "score": score_of.get(i["id"], 5), "ts": now})
        pool[r["name"]] = [x for x in items if now - x["ts"] < 3 * 86400][-30:]


def rubric_draft(cfg, state, cost, stats, taken, force=False):
    """В дни рубрики — один пост на её тему из запаса (если подходящая новость есть).
    force=True — по команде /rubric: в любой день, даже если сегодня уже был."""
    today = st.today()
    weekday = DAYS[time.gmtime(time.time() + st.TZ_OFFSET).tm_wday]
    done = state.setdefault("rubrics", {})
    for r in cfg.get("rubrics", []):
        if not force and (weekday not in r["days"] or done.get(r["name"], {}).get("last") == today):
            continue
        ok = lambda x: x["id"] not in taken and x["id"] not in state.get("drafts", {})
        pool = [x for x in state.get("rubric_pool", {}).get(r["name"], []) if ok(x)]
        if not pool:  # запас пуст — ещё раз просматриваем источники за 3 дня по ключевым словам
            pool = [{**{k: i[k] for k in ("id", "title", "summary", "link", "source")}, "score": 6}
                    for i in sources.fetch_feeds(cfg["sources"], 72) if _matches(r, i) and ok(i)]
            state.setdefault("rubric_pool", {})[r["name"]] = [{**x, "ts": time.time()} for x in pool][-30:]
        pool.sort(key=lambda x: -x["score"])
        for item in pool[:3]:
            state["rubric_pool"][r["name"]] = [x for x in state["rubric_pool"][r["name"]]
                                               if x["id"] != item["id"]]
            draft = write(cfg, item, item["score"], cost, stats,
                          extra=f"\n\nЭто пост рубрики «{r['name']}». {r.get('writer_note', '')}",
                          credit=r.get("credit", ""))
            if draft:
                draft["rubric"] = r["name"]
                done[r["name"]] = {"last": today}
                st.event(state, "writer", f"рубрика «{r['name']}»: {draft['title']}")
                return draft
    return None
