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
ITEMS = [
    ("park", {"title": "❄️ В «Миллий бог» 10 дней зимнего веселья", "topic": "places", "rubric": "Новое место",
              "ru_text": "Пойдёте с друзьями?", "image_prompt": "Winter park in Tashkent", "reel": {
        "hook": "Миллий бог: 10 дней зимнего веселья",
        "voice": "С 25 декабря по 3 января в парке Миллий бог ждут мастер-классы, фотозона и игры.",
        "shots": ["A snowy city park in Tashkent at dusk, a path between trees with glowing garlands, a bench in the foreground",
                  "A person in a warm coat painting a design on a canvas tote bag at an outdoor wooden table",
                  "Two friends in winter coats laughing in a festive New Year photo zone",
                  "A cozy rest area with warm lights where people hold hot drinks during a winter walk"]}}),
    ("coffee", {"title": "☕️ В метро Ташкента открылась первая кофейня", "topic": "places", "rubric": "Новое место",
                "ru_text": "", "image_prompt": "Coffee shop inside a metro underpass in Tashkent", "reel": {
        "hook": "Кофейня прямо в метро Ташкента",
        "voice": "Она в бывшей кассе на станции Беруни. Эспрессо от 14 тысяч сумов, открыто с семи утра до одиннадцати вечера.",
        "shots": ["A small cozy coffee shop built into a marble metro underpass, people walking past, warm light",
                  "Close-up of a barista pouring milk into a cappuccino behind a counter",
                  "A young man in a winter jacket taking a paper coffee cup in a metro station hall",
                  "Fresh pastries on a tray next to an espresso cup on a wooden table"]}}),
    ("rest", {"title": "🏔 Зоны отдыха под Ташкентом", "topic": "travel", "rubric": "Отдых",
              "ru_text": "", "image_prompt": "Mountain cabins near Tashkent", "reel": {
        "hook": "Горы рядом: 10 зон отдыха под Ташкентом",
        "voice": "Шале с видом на горы всего в нескольких часах от города. Подборку сделала Афиша.",
        "shots": ["A wooden mountain chalet with a terrace in the foreground and snowy mountains behind it, morning light",
                  "A mug of hot tea on a wooden railing, snowy mountain valley far behind",
                  "A family with a child walking on a snowy mountain trail",
                  "A car on a winding mountain road among snowy hills"]}}),
]
os.makedirs("preview", exist_ok=True)
for name, d in ITEMS:
    try:
        a = instagram.reel4_args(cfg, d)
        pics = reels4._shots(reels4.shot_prompts(d["image_prompt"], a["shots"]))
        for i, p in enumerate(pics):
            p.save(f"preview/{name}-{i}.jpg", quality=90)
        for kind in ("still", "live"):
            t0 = time.time()
            video = reels4.make(d["image_prompt"], **a, pictures=pics, live=kind == "live")
            with open(f"preview/{name}-{kind}.mp4", "wb") as f:
                f.write(video)
            print(name, kind, f"сборка {time.time() - t0:.0f} с", {k: v for k, v in reels4.LAST.items() if k != "said"})
        import cv2
        import numpy as np
        for i in (0, 1):
            cv2.imwrite(f"preview/{name}-depth{i}.jpg", (alive.depth(np.asarray(pics[i].convert("RGB"))) * 255).astype("uint8"))
    except Exception as e:
        print(name, "ошибка", e)
        traceback.print_exc()
