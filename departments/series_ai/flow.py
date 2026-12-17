"""Отдел «🎬 Студия сериалов» — пакет для съёмки в Google Flow (Veo) по утверждённой серии.

Владелица снимает ролики сама во Flow: бот присылает в тему «🎬 Для Flow» готовые тексты —
портрет-образец каждого героя (чтобы лицо было одним во всех сценах), а по каждой сцене
текст для фото и текст для видео (реплики по-русски, голоса героев), плюс подсказки к монтажу.
"""
import json
import time

from factory import llm
from factory import state as st
from factory import telegram as tg
from departments.series_ai import studio

REF = {"type": "object", "properties": {"name": {"type": "string"}, "image_prompt": {"type": "string"}},
       "required": ["name", "image_prompt"], "additionalProperties": False}
CLIP = {"type": "object", "properties": {
    "title": {"type": "string"}, "seconds": {"type": "integer"},
    "refs": {"type": "array", "items": {"type": "string"}},
    "image_prompt": {"type": "string"}, "video_prompt": {"type": "string"}, "tip": {"type": "string"}},
    "required": ["title", "seconds", "refs", "image_prompt", "video_prompt", "tip"], "additionalProperties": False}
PACK = {"type": "object", "properties": {
    "characters": {"type": "array", "items": REF}, "clips": {"type": "array", "items": CLIP},
    "edit": {"type": "string"}, "caption": {"type": "string"}},
    "required": ["characters", "clips", "edit", "caption"], "additionalProperties": False}

SYSTEM = """Ты — режиссёр-постановщик ИИ-сериала. Владелица снимает его сама в Google Flow: сначала
делает фото сцены (модель Nano Banana, с портретом героя как образцом), потом оживляет фото в видео
(модель Veo 3.1, клип 8 секунд, звук и речь создаются вместе с видео). Преврати утверждённую серию
в пакет готовых текстов, которые она просто копирует.

Правила:
- characters: для каждого героя серии — image_prompt портрета-образца на английском: photorealistic,
  вертикальный 9:16, лицо и одежда подробно (возраст, волосы, глаза, одежда, приметы), нейтральный
  фон его места действия, мягкий свет, 35mm, "No text.".
- clips: серия, нарезанная на клипы по 4–8 секунд, всего не больше 60 секунд (сумма seconds ≤ 56,
  ещё 3–4 секунды останутся на финальную надпись). Одно действие на клип: если герой встаёт, идёт
  и открывает дверь — это два клипа. Не больше 10 клипов.
- title — коротко по-русски, что в клипе. refs — имена героев, чьи портреты прикрепить как образец.
- image_prompt — на английском, первый кадр клипа: начинай с "The same <who> from the reference image
  (same face, ...)" и повтори приметы и одежду, место, свет, "photorealistic, cinematic, 35mm,
  vertical 9:16. No text.". В кадре 1–3 человека, руки естественные, без еды у рта.
- video_prompt — на английском, начинай с "Vertical 9:16 photorealistic". Опиши движение, эмоцию,
  камеру и звуки. Реплики — по-русски в кавычках, коротко (до 15 слов на клип), с голосом героя
  по-английски: "says softly in Russian in a warm gentle elderly woman's voice: \"...\"". Если герой
  в кадре один и думает/говорит с животным или читает письмо — голос за кадром: "Her lips do not move.
  Voice-over of her own soft ... voice says in Russian: \"...\"". Слёзы, если нужны, — уже на фото.
  Сложные эффекты (воспоминания над головой и т.п.) не проси — это отдельный клип-воспоминание
  ("warm dreamy memory, soft golden haze"), соединим переходом в CapCut. Заканчивай "No subtitles.".
- tip — по-русски одна подсказка владелице (что проверить, что обрезать в CapCut).
- edit — по-русски монтаж в CapCut: порядок, переходы, музыка, субтитры, пометка «ИИ-видео», финальная надпись.
- caption — подпись к посту по-русски с хештегами."""


def menu(here):
    """/flow — кнопки «тексты для Flow» по утверждённым сериям."""
    s = studio.state()
    rows = [[{"text": f"🎬 Для Flow: {k['title']} · серия {e['number']}"[:60],
              "callback_data": f"st:flow:{i}.{e['number']}"}]
            for i, k in enumerate(s.get("bible", [])) for e in s.get("episodes", {}).get(k["title"], [])]
    tg.send(here, "🎬 Для какой серии прислать тексты для Flow?" if rows else
            "🎬 Сначала утвердите серию (✅ «Снимаем»).", rows[-10:] or None)


def _pre(text):
    return f"<pre>{tg.esc(text)}</pre>"


def make(arg, here):
    """Кнопка «🎬 Тексты для Flow» (arg = «индекс_сериала.номер»)."""
    s, c = studio.state(), studio.cfg()
    i, number = (int(x) for x in arg.split("."))
    bible = s.get("bible", [])
    if i >= len(bible):
        return
    title = bible[i]["title"]
    ep = next((e for e in s.get("episodes", {}).get(title, []) if e["number"] == number), None)
    if not ep:
        studio.say(here, "🎬 Эта серия ещё не утверждена.")
        return
    studio.say(here, f"🎬 Готовлю тексты для Flow: серия {number} «{title}» — 1–3 минуты. "
                     f"Придут в тему «🎬 Для Flow».")
    cast = s.get("cast", {}).get(title, [])
    heroes = "\n".join(f"- {ch['name']} ({ch['age']}, {ch['role']}): внешность — {ch['visual_dna']}; "
                       f"голос — {ch['voice']}" for ch in cast)
    scenes = json.dumps([{k: sc[k] for k in ("shot", "characters", "lines", "seconds")} for sc in ep["scenes"]],
                        ensure_ascii=False)
    m = c["models"]
    pack = llm.ask_json(m["showrunner_model"], SYSTEM,
                        f"Сериал «{title}», серия {number}: {ep['title']}\nКрючок: {ep.get('hook', '')}\n"
                        f"Клиффхэнгер: {ep.get('cliffhanger', '')}\n\nГерои:\n{heroes}\n\nСцены:\n{scenes}",
                        PACK, st.month_cost(s), effort="low")
    where = studio.topic("flow")
    total = sum(x["seconds"] for x in pack["clips"])
    send = lambda text: studio._retry(tg.send, where, text[:4000])
    send(f"🎬 <b>«{tg.esc(title)}» · Серия {number}. {tg.esc(ep['title'])}</b>\n"
         f"{len(pack['clips'])} клипов, ~{total} сек.\n\n"
         "<b>Как снимать во Flow</b>\n"
         "1. Сначала фото героев (ниже): режим «Изображение», Nano Banana, 9:16, x1. Сохраните лучшие.\n"
         "2. Для каждого клипа: фото по тексту «📷», прикрепив портреты героев как образец (+).\n"
         "3. На готовом фото — «Анимировать»: Veo 3.1 Lite, 9:16, 8 сек, текст «🎥».\n"
         "4. Скачайте каждый клип (⬇) и склейте в CapCut.\n"
         "<i>Нажмите на текст в рамке — он скопируется.</i>")
    for ch in pack["characters"]:
        send(f"👤 <b>Портрет-образец: {tg.esc(ch['name'])}</b>\n{_pre(ch['image_prompt'])}")
    for n, x in enumerate(pack["clips"], 1):
        refs = ", ".join(x["refs"]) or "—"
        send(f"<b>Клип {n}. {tg.esc(x['title'])}</b> · {x['seconds']} сек\n"
             f"Образцы: {tg.esc(refs)}\n\n📷 <b>Фото</b>\n{_pre(x['image_prompt'])}\n"
             f"🎥 <b>Видео</b>\n{_pre(x['video_prompt'])}\n💡 {tg.esc(x['tip'])}")
    send(f"✂️ <b>Монтаж в CapCut</b>\n{tg.esc(pack['edit'])}\n\n📝 <b>Подпись к посту</b>\n{_pre(pack['caption'])}")
    ep["flow"] = time.time()
    st.event(s, "showrunner", f"тексты для Flow: серия {number} «{title}»")
    studio.save()
