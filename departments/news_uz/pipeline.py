"""Отдел «Новости UZ»: сборщик → отборщик → автор → черновик на одобрение."""
import json
import time

from factory import images, llm, sources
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

POST_FIELDS = ("uz_title", "uz_text", "uz_hook", "ru_title", "ru_text", "ru_hook", "image_prompt")
POST_SCHEMA = {
    "type": "object",
    "properties": {"skip": {"type": "boolean"},
                   **{k: {"type": "string"} for k in POST_FIELDS}},
    "required": ["skip", *POST_FIELDS], "additionalProperties": False,
}


def render(post, item, cfg):
    def part(flag, lang):
        hook = post[f"{lang}_hook"].strip()
        return (f"{flag} <b>{esc(post[f'{lang}_title'])}</b>\n{esc(post[f'{lang}_text'])}"
                + (f"\n💬 <i>{esc(hook)}</i>" if hook else ""))
    return (f"{part('🇺🇿', 'uz')}\n\n{part('🇷🇺', 'ru')}\n\n"
            f"🔗 <a href=\"{esc(item['link'])}\">Manba / Источник: {esc(item['source'])}</a>\n"
            f"{esc(cfg['footer'])}")


def collect(cfg, state, cost, dry_run=False):
    """Возвращает список новых черновиков: [{id, text, score, link}]."""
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
    if not fresh:
        return []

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
    candidates, stories = [], set(state.get("recent_stories", []))
    for s in sorted(scored, key=lambda s: s["score"], reverse=True):
        if s["score"] < cfg["min_score"] or s["id"] not in by_id or s["story_key"] in stories:
            continue
        stories.add(s["story_key"])
        candidates.append((by_id[s["id"]], s["score"]))
    state["recent_stories"] = list(stories)[-200:]
    stats = {"fetched": len(fresh), "candidates": len(candidates), "written": 0,
             "skipped": 0, "images": 0}
    print(f"[info] кандидатов: {len(candidates)}")

    # 2. Автор: пост на двух языках; пустые материалы пропускает и берёт следующий
    drafts = []
    for item, score in candidates:
        if len(drafts) >= cfg["max_drafts_per_run"]:
            break
        body = sources.article_text(item["link"]) or item["summary"]
        material = json.dumps({"title": item["title"], "source": item["source"],
                               "text": body}, ensure_ascii=False)
        try:
            post = llm.ask_json(cfg["models"]["writer_model"], cfg["writer_prompt"],
                                f"Материал:\n{material}", POST_SCHEMA, cost,
                                effort=cfg["models"].get("writer_effort"))
        except Exception as e:
            print(f"[warn] автор не справился с {item['link']}: {e}")
            continue
        if post["skip"]:
            stats["skipped"] += 1
            print(f"[info] автор пропустил (мало фактов): {item['title']}")
            continue
        draft = {"id": item["id"], "text": render(post, item, cfg), "score": score,
                 "link": item["link"], "title": post["ru_title"]}
        img_cfg = cfg.get("images", {})
        if img_cfg.get("enabled") and images.available():
            draft["image"] = images.make(post["image_prompt"], img_cfg)  # bytes или None
            stats["images"] += bool(draft["image"])
        drafts.append(draft)
    stats["written"] = len(drafts)
    state.setdefault("runs", []).append({"ts": time.time(), **stats})
    state["runs"] = state["runs"][-100:]
    return drafts
