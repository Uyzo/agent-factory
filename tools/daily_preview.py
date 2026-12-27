"""Примеры лёгких рубрик на заданные дни: праздник дня, рецепт, юмор. Ничего не публикует, в Telegram не шлёт, state не
меняет. Результат — preview/*.md и картинки в ветке preview-reels. Режим check — только страницы рецептов, без ИИ."""
import datetime as dt
import os
import sys
import time

ONLY = set(os.environ.get("ONLY", "").split())   # например "humor topup": без лишних запросов к ИИ

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import run  # noqa: E402,F401  (сетевые повторы)
import yaml  # noqa: E402
from departments.news_uz import daily, pipeline  # noqa: E402
from factory import state as st  # noqa: E402

cfg = run.load_cfg("news_uz")
os.makedirs("preview", exist_ok=True)
bad = 0
for x in [] if ONLY else yaml.safe_load(open(daily.RECIPES, encoding="utf-8"))["recipes"]:
    try:
        r = daily.recipe_from_page(daily._soup(daily.RECIPE_URL + x["path"]))
        ok = bool(r and daily.allowed(r))
    except Exception as e:
        r, ok = {"блюдо": str(e)[:90]}, False
    bad += not ok
    print("@@CHECK", "ок " if ok else "НЕТ", x["dish"], "→", r and r["блюдо"], len((r or {}).get("продукты", [])))
    time.sleep(0.4)
print("@@CHECK всего плохих:", bad)
if "check" in sys.argv:
    sys.exit(0)
cost, state = {}, {}
JOBS = [("holiday", "2026-12-28"), ("recipe", "2026-12-28"), ("recipe", "2026-12-31"), ("humor", "2026-12-28")]
JOBS = [j for j in JOBS if not ONLY or j[0] in ONLY]
for name, day in JOBS:
    daily._today = lambda day=day: dt.date.fromisoformat(day)
    try:
        d = getattr(daily, name)(cfg, state, cost)
    except Exception as e:
        print("@@OUT", name, day, "ОШИБКА", repr(e)[:400])
        continue
    if not d:
        print("@@OUT", name, day, "нет поста")
        continue
    img = d.pop("image", None)
    if img:
        open(f"preview/{name}-{day}.jpg", "wb").write(img)
    open(f"preview/{name}-{day}.md", "w", encoding="utf-8").write(d["text"] + "\n\n" + str({k: v for k, v in d.items() if k != "text"}))
    print("@@OUT", name, day, "ок, знаков", len(d["text"]), dict(cost))
if "topup" in ONLY:  # добор на сегодняшнем состоянии фабрики, как будто сейчас 15:00; ничего не сохраняем
    s, stats = st.load("news_uz"), {"skipped": 0, "images": 0}
    st.local_hour = lambda ts=None: 15
    if not s.get("reserve"):  # отложенных нет — оцениваем ленту за 12 часов тем же отборщиком
        fresh = pipeline.sources.fetch_feeds(cfg["sources"], 12)
        fresh = [i for i in fresh if i["id"] not in s.get("drafts", {})][:60]
        scored = pipeline.llm.ask_json(cfg["models"]["scorer_model"], cfg["scorer_prompt"] + "\n" + pipeline.TOPIC_HELP,
            pipeline.mix_context(cfg, s) + "\n\nНовости (id | источник | заголовок | анонс):\n" +
            "\n".join(f"{i['id']} | {i['source']} | {i['title']} | {i['summary'][:200]}" for i in fresh),
            pipeline.SCORE_SCHEMA, cost)["items"]
        pipeline.reserve(cfg, s, fresh, scored, set())
    print("@@TOPUP новостей сегодня:", pipeline.news_today(s), "отложено:",
          [(v["score"], v["topic"], v["title"][:70]) for v in s.get("reserve", {}).values()])
    found = pipeline.topup(cfg, s, 0)
    print("@@TOPUP подходит:", [(sc, t, i["title"][:70]) for i, sc, t in found])
    for item, score, topic in found[:1]:
        d = pipeline.write(cfg, item, score, cost, stats, extra=pipeline.tone(cfg, topic), topic=topic)
        open("preview/topup.md", "w", encoding="utf-8").write(d["text"] if d else "автор пропустил: мало фактов")
print("@@COST", cost)
