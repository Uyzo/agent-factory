"""Примеры лёгких рубрик на заданные дни: праздник дня, рецепт, юмор. Ничего не публикует, в Telegram не шлёт, state не
меняет. Результат — preview/*.md и картинки в ветке preview-reels. Режим check — только страницы рецептов, без ИИ."""
import datetime as dt
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import run  # noqa: E402,F401  (сетевые повторы)
import yaml  # noqa: E402
from departments.news_uz import daily  # noqa: E402

cfg = run.load_cfg("news_uz")
os.makedirs("preview", exist_ok=True)
bad = 0
for x in yaml.safe_load(open(daily.RECIPES, encoding="utf-8"))["recipes"]:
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
    print("@@OUT", name, day, "ок, знаков", len(d["text"]))
print("@@COST", cost)
