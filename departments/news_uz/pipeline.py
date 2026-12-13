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

POST_FIELDS = ("uz_title", "uz_text", "ru_title", "ru_text", "image_prompt")
POST_SCHEMA = {
    "type": "object",
    "properties": {k: {"type": "string"} for k in POST_FIELDS},
    "required": list(POST_FIELDS), "additionalProperties": False,
}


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
    picked, stories = [], set(state.get("recent_stories", []))
    for s in sorted(scored, key=lambda s: s["score"], reverse=True):
        if s["score"] < cfg["min_score"] or s["id"] not in by_id or s["story_key"] in stories:
            continue
        stories.add(s["story_key"])
        picked.append((by_id[s["id"]], s["score"]))
        if len(picked) >= cfg["max_drafts_per_run"]:
            break
    state["recent_stories"] = list(stories)[-200:]
    print(f"[info] отобрано: {len(picked)}")

    # 2. Автор (сильная модель): пост на двух языках
    drafts = []
    for item, score in picked:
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
        text = (f"🇺🇿 <b>{esc(post['uz_title'])}</b>\n{esc(post['uz_text'])}\n\n"
                f"🇷🇺 <b>{esc(post['ru_title'])}</b>\n{esc(post['ru_text'])}\n\n"
                f"🔗 <a href=\"{esc(item['link'])}\">Manba / Источник: {esc(item['source'])}</a>\n"
                f"{esc(cfg['footer'])}")
        draft = {"id": item["id"], "text": text, "score": score, "link": item["link"]}
        img_cfg = cfg.get("images", {})
        if img_cfg.get("enabled") and images.available():
            draft["image"] = images.make(post["image_prompt"], img_cfg)  # bytes или None
        drafts.append(draft)
    return drafts
