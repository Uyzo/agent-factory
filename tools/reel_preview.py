"""Пробные ролики v4 — без публикации и без изменения state. Тексты для ролика заданы вручную (автор ИИ не
вызывается), кадры рисует тот же бесплатный художник. Ролики и список живых скидок сохраняются артефактом;
SEND=1 — ещё и прислать в редакцию, тема «Руководитель»."""
import datetime as dt
import os
import sys
import traceback

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import requests  # noqa: E402

import run  # noqa: E402
from departments.news_uz import specials  # noqa: E402
from factory import instagram, reels4, sources  # noqa: E402
from factory import state as st  # noqa: E402
from factory import telegram as tg  # noqa: E402

SEND = os.environ.get("SEND", "0") == "1"
run.HUB.update(st.load("_bot").get("hub") or {})
cfg = run.load_cfg("news_uz")
ITEMS = [
    ("1", "та же новость, что вышла 26 декабря обычным роликом", {
        "title": "🗑 В Ташкенте вывоз мусора подорожает до 11 200 сумов", "topic": "money",
        "ru_text": "", "image_prompt": "Household waste collection in a Tashkent residential courtyard in winter",
        "reel": {"hook": "Мусор в Ташкенте подорожает на треть",
                 "voice": "С 1 января платить будем 11 200 сумов в месяц с человека. Сейчас 8 400. "
                          "На семью из четырёх это плюс 11 200.",
                 "shots": ["A municipal garbage truck emptying a green container in a snowy courtyard between Tashkent apartment blocks",
                           "Close-up of hands holding a utility bill and a smartphone at a kitchen table, numbers blurred",
                           "A young Uzbek woman in a winter coat carrying a tied trash bag out of an apartment entrance",
                           "A family of four having dinner in a modern Tashkent apartment kitchen"]}}),
    ("2", "новая рубрика «Новое место»", {
        "title": "☕️ В метро Ташкента открылась первая кофейня", "topic": "places", "rubric": "Новое место",
        "ru_text": "", "image_prompt": "A small coffee shop inside a metro underpass in Tashkent",
        "reel": {"hook": "Кофейня прямо в метро Ташкента",
                 "voice": "Jeton открылся в бывшей кассе на станции Беруни. Эспрессо от 14 тысяч сумов, пирожок 7 тысяч. "
                          "Работает с семи утра до одиннадцати вечера.",
                 "shots": ["A small cozy coffee shop built into a marble metro underpass, people walking past, warm light",
                           "Close-up of a barista pouring milk into a cappuccino behind a counter",
                           "A young man in a winter jacket taking a paper coffee cup in a metro station hall",
                           "Fresh pastries on a tray next to an espresso cup on a wooden bench"]}}),
]
os.makedirs("preview", exist_ok=True)
for num, label, d in ITEMS:
    try:
        video = reels4.make(d["image_prompt"], **instagram.reel4_args(cfg, d))
        with open(f"preview/reel{num}.mp4", "wb") as f:
            f.write(video)
        m = reels4.LAST
        print(num, "ok", m)
        if SEND:
            tg.send_video(run.room("manager"), video,
                          f"🎬 Пробный ролик {num} в новом виде: {label} (не опубликован)\n«{tg.esc(d['title'])}»\n"
                          f"⏱ {m['seconds']:.0f} с, планов: {m['cuts']}")
    except Exception as e:
        print(num, "ошибка", e)
        traceback.print_exc()
try:  # скидки: только разбор источника, без ИИ
    html = requests.get(specials.DEALS_URL, headers=sources.UA, timeout=20).text
    live = specials.active_deals(html, dt.date.fromisoformat(st.today()))
    print("скидок с датой окончания:", len(live))
    for x in live[:10]:
        print(" ", x["до"], x["что"], "|", sources.article_text(x["ссылка"], 260).replace("\n", " "))
except Exception:
    traceback.print_exc()
