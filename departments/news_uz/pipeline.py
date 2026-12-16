"""Отдел «Новости UZ»: сборщик → отборщик → автор → художник → черновик на одобрение."""
import json
import time

from factory import images, llm, sources
from factory import state as st
from factory.telegram import esc

SCORE_SCHEMA = {
    "type": "object",
    "properties": {"items": {"type": "array", "items": {
        "type": "object",
        "properties": {"id": {"type": "string"}, "score": {"type": "integer"},
                       "story_key": {"type": "string"}},
        "required": ["id", "score", "story_key"], "additionalProperties": False}}},
    "required": ["items"], "additionalProperties": False,
}

POST_FIELDS = ("uz_title", "uz_text", "uz_cover", "ru_title", "ru_text", "ru_cover", "image_prompt")
POST_SCHEMA = {
    "type": "object",
    "properties": {"skip": {"type": "boolean"},
                   **{k: {"type": "string"} for k in POST_FIELDS}},
    "required": ["skip", *POST_FIELDS], "additionalProperties": False,
}


def render(post, item, cfg, credit=""):
    def part(flag, lang):
        return f"{flag} <b>{esc(post[f'{lang}_title'])}</b>\n{esc(post[f'{lang}_text'])}"
    return (f"{part('🇺🇿', 'uz')}\n\n{part('🇷🇺', 'ru')}\n\n"
            f"🔗 <a href=\"{esc(item['link'])}\">{esc(item['source'])}</a>\n"
            + (f"{esc(credit)}\n" if credit else "")
            + f"{esc(cfg['footer'])}")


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
        scored = llm.ask_json(cfg["models"]["scorer_model"], cfg["scorer_prompt"],
                              f"Новости (id | источник | заголовок | анонс):\n{listing}",
                              SCORE_SCHEMA, cost)["items"]
        now = time.time()
        for i in fresh:
            seen[i["id"]] = now  # оценённое больше не оцениваем

        by_id = {i["id"]: i for i in fresh}
        stories = set(state.get("recent_stories", []))
        for s in sorted(scored, key=lambda s: s["score"], reverse=True):
            if s["score"] < cfg["min_score"] or s["id"] not in by_id or s["story_key"] in stories:
                continue
            stories.add(s["story_key"])
            candidates.append((by_id[s["id"]], s["score"]))
        state["recent_stories"] = list(stories)[-200:]
        remember_for_rubrics(cfg, state, fresh, {s["id"]: s["score"] for s in scored})
        stats["candidates"] = len(candidates)
        st.event(state, "scorer", f"оценил {len(scored)}, важных (≥{cfg['min_score']}): {len(candidates)}")
    print(f"[info] кандидатов: {len(candidates)}")

    # 2. Автор: пост на двух языках; пустые материалы пропускает и берёт следующий
    drafts = []
    for item, score in candidates:
        if len(drafts) >= cfg["max_drafts_per_run"]:
            break
        draft = write(cfg, item, score, cost, stats)
        if draft:
            drafts.append(draft)
    rubric = rubric_draft(cfg, state, cost, stats, {d["id"] for d in drafts})
    if rubric:
        drafts.append(rubric)

    stats["written"] = len(drafts)
    if drafts or stats["skipped"]:
        st.event(state, "writer", f"написал постов: {len(drafts)}, пропустил пустых: {stats['skipped']}")
    if stats["images"]:
        st.event(state, "artist", f"нарисовал иллюстраций: {stats['images']}")
    st.bump(state, "drafts", len(drafts))
    state.setdefault("runs", []).append({"ts": time.time(), **stats})
    state["runs"] = state["runs"][-100:]
    return drafts


def write(cfg, item, score, cost, stats, extra="", credit=""):
    """Автор + художник: один материал → черновик (или None, если писать не о чем)."""
    body = sources.article_text(item["link"]) or item["summary"]
    material = json.dumps({"title": item["title"], "source": item["source"],
                           "text": body}, ensure_ascii=False)
    try:
        post = llm.ask_json(cfg["models"]["writer_model"], cfg["writer_prompt"] + extra,
                            f"Материал:\n{material}", POST_SCHEMA, cost,
                            effort=cfg["models"].get("writer_effort"))
    except Exception as e:
        print(f"[warn] автор не справился с {item['link']}: {e}")
        return None
    if post["skip"]:
        stats["skipped"] += 1
        print(f"[info] автор пропустил (мало фактов): {item['title']}")
        return None
    draft = {"id": item["id"], "text": render(post, item, cfg, credit), "score": score,
             "link": item["link"], "title": post["ru_title"], "cover": [post["uz_cover"], post["ru_cover"]],
             "image_prompt": post["image_prompt"], "ru_text": post["ru_text"]}  # — для Reels
    img_cfg = cfg.get("images", {})
    if img_cfg.get("enabled") and images.available():
        draft["image"] = images.make(post["image_prompt"], img_cfg,  # bytes или None
                                     post["uz_cover"], post["ru_cover"])
        stats["images"] += bool(draft["image"])
    return draft


# ---------- Рубрики с партнёрами (например, «Авиация» с @Tashkent_SkyNews) ----------

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def _matches(rubric, item):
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
