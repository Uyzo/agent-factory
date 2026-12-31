"""Пары роликов для сравнения: нынешний v4 и тот же ролик с живым началом (те же кадры, голос и текст).
Без публикации и без изменения state. Кадры рисует тот же бесплатный художник. Результат — ветка preview-reels."""
import os
import sys
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import run  # noqa: E402
from factory import alive, images, instagram, reels4  # noqa: E402

cfg = run.load_cfg("news_uz")
from factory import hosting, styletest, state as st  # noqa: E402
os.makedirs("preview", exist_ok=True)
s = st.load("news_uz")
hosting.publish_file = lambda v, ext: open(f"preview/{NAME}.mp4", "wb").write(v) and "http://x"
styletest.choose = lambda *a, **k: "old"
d = [x for x in s["drafts"].values() if x.get("rubric") == "Рецепт"][-1]
NAME = "old-recipe"
t0 = time.time()
b = images.generate(d["image_prompt"])
import io
buf = io.BytesIO(); b.convert("RGB").save(buf, "JPEG"); hosting._bytes = lambda p: buf.getvalue()
u, kind, made, cover = instagram.build_reel(cfg, s, d, "x")
print("@@", d["title"], kind, cover, round(time.time() - t0), made)
print("@@", instagram.caption(d["text"], cfg, old=True))
