"""Тестовые ролики в редакцию (тема «Руководитель») из последнего поста — без публикации и без
изменения state. Три варианта подачи вопроса в конце ролика, каждый подписан.
Запуск из workflow reel-preview: проверить озвучку до слияния в main."""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import run  # noqa: E402
from factory import hosting, instagram, reels  # noqa: E402
from factory import state as st  # noqa: E402
from factory import telegram as tg  # noqa: E402

VARIANTS = [
    ("1", "вопрос после паузы и с «А вы…», голос Светланы", {"question_mode": "ask"}),
    ("2", "то же, но весь ролик мужским голосом (Дмитрий)", {"question_mode": "ask", "voice": "ru-RU-DmitryNeural"}),
    ("3", "вопрос не озвучивается, только крупно на экране в конце", {"question_mode": "text"}),
]

run.HUB.update(st.load("_bot").get("hub") or {})
cfg, s = run.load_cfg("news_uz"), st.load("news_uz")
skip = cfg["instagram"].get("skip_rubrics", [])
cands = [x for x in s.get("drafts", {}).values() if x.get("status") == "published" and x.get("photo")
         and x.get("rubric") not in skip and not x.get("pin")]
with_q = [x for x in cands if re.search(r"\?\s*$", x.get("ru_text") or "")]  # нужен пост с вопросом в конце
d = max(with_q or cands, key=lambda x: x.get("published", 0))
card = hosting._bytes(d["photo"])
prompt = d.get("image_prompt") or f"Photorealistic news illustration about: {d.get('title', '')}, Uzbekistan"
for num, label, over in VARIANTS:
    a = {**instagram.variant_args(cfg, d), **over}
    try:
        video = reels.make(card, prompt, **a)
        m = reels.LAST
        tg.send_video(run.room("manager"), video,
                      f"🎬 Тест озвучки, вариант {num}: {label} (не опубликован)\n"
                      f"«{tg.esc(d.get('title', ''))}»\n🗣 Диктор читает: {tg.esc(str(m.get('said', ''))[:300])}\n"
                      f"❓ Вопрос: {tg.esc(str(m.get('question') or ('на экране: ' + reels.QTEXT if reels.QTEXT else 'как написано')))}\n"
                      f"🔊 {tg.esc(str(m.get('voice', '')))}")
        print(num, "ok", m.get("voice"), m.get("question"))
    except Exception as e:
        print(num, "ошибка", e)
        tg.send(run.room("errors"), tg.esc(f"Тестовый ролик {num} не собрался: {e}")[:500])
