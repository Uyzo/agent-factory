"""Отдел «🎬 Студия сериалов», шаг 3а — серия: сценарий + раскадровка на утверждение.

Шоураннер пишет серию 45–90 с по утверждённым героям, художник рисует кадры (вертикальные 9:16,
внешность героев — из их visual_dna). В тему «🎬 Серии на проверку» приходят альбом кадров
и сценарий с кнопками. Следующий шаг (3б) — сборка видео из кадров с голосами.
"""
import io
import json
import re
import time
import uuid

import requests

from factory import images, llm
from factory import state as st
from factory import telegram as tg
from departments.series_ai import studio

LINE = {"type": "object", "properties": {"who": {"type": "string"}, "text": {"type": "string"}},
        "required": ["who", "text"], "additionalProperties": False}
SCENE = {"type": "object", "properties": {
    "shot": {"type": "string"}, "image_prompt": {"type": "string"},
    "characters": {"type": "array", "items": {"type": "string"}},
    "lines": {"type": "array", "items": LINE}, "seconds": {"type": "integer"}},
    "required": ["shot", "image_prompt", "characters", "lines", "seconds"], "additionalProperties": False}
EPISODE = {"type": "object", "properties": {
    "title": {"type": "string"}, "hook": {"type": "string"},
    "scenes": {"type": "array", "items": SCENE},
    "cliffhanger": {"type": "string"}, "caption": {"type": "string"}, "hashtags": {"type": "string"}},
    "required": ["title", "hook", "scenes", "cliffhanger", "caption", "hashtags"], "additionalProperties": False}


def _series(i):
    s = studio.state()
    bible = s.get("bible", [])
    if i >= len(bible):
        return None, []
    k = bible[i]
    return k, s.get("cast", {}).get(k["title"], [])


def ep_button(i, title, n):
    return [[{"text": f"🎬 Написать серию {n}: {title}"[:60], "callback_data": f"st:ep:{i}"}]]


def next_number(title):
    return len(studio.state().get("episodes", {}).get(title, [])) + 1


def menu(here):
    """/episode — кнопки «написать следующую серию» для сериалов, у которых есть персонажи."""
    s = studio.state()
    rows = [row for i, k in enumerate(s.get("bible", [])) if s.get("cast", {}).get(k["title"])
            for row in ep_button(i, k["title"], next_number(k["title"]))]
    if not rows:
        tg.send(here, "🎬 Сначала утвердите персонажей: /bible → «🎭 Сделать персонажей».")
        return
    tg.send(here, "🎬 Какую серию пишем?", rows)


def _brief(k, cast, done):
    heroes = "\n".join(f"- {c['name']} ({c['role']}, {c['age']}): {c['character']} Голос: {c['voice']}. "
                       f"Фразы: {c['phrases']}" for c in cast)
    prev = "\n".join(f"Серия {n}: {e['title']} — {e['hook']} … {e['cliffhanger']}"
                     for n, e in enumerate(done, 1)) or "это первая серия"
    return (f"Сериал: {k['title']} ({k['genre']})\n{k['logline']}\nФормат: {k['format']}\n"
            f"Крючок первой серии из концепта: {k['hook_ep1']}\n\nГерои (имена пиши точно так):\n{heroes}\n\n"
            f"Прошлые серии:\n{prev}")


def make(i, here, wish=""):
    s, c = studio.state(), studio.cfg()
    k, cast = _series(i)
    if not k or not cast:
        studio.say(here, "🎬 Сначала утвердите персонажей этого сериала.")
        return
    done = s.get("episodes", {}).get(k["title"], [])
    n = len(done) + 1
    studio.say(here, f"🎬 Пишу серию {n} «{k['title']}» и рисую кадры — 3–6 минут.")
    m = c["models"]
    ep = llm.ask_json(m["showrunner_model"], c["episode_prompt"],
                      _brief(k, cast, done) + f"\n\nНапиши серию {n}." + (f"\nПожелание продюсера: {wish}" if wish else ""),
                      EPISODE, st.month_cost(s), effort=m.get("showrunner_effort"))
    card = {"id": uuid.uuid4().hex[:8], "kind": "episode", "status": "pending", "created": time.time(),
            "series": k["title"], "number": n, "ep": ep}
    s.setdefault("drafts", {})[card["id"]] = card
    studio.deliver(card)
    st.event(s, "showrunner", f"серия {n} «{k['title']}»: {ep['title']}")


# ---------- Кадры ----------

def frame(scene, cast, img_cfg):
    """Один вертикальный кадр 9:16 (bytes JPEG) или None."""
    looks = {c["name"]: c["visual_dna"] for c in cast}
    who = "; ".join(f"{n}: {looks[n]}" for n in scene["characters"] if n in looks)
    prompt = (f"{scene['image_prompt']}. Characters — {who}. " if who else f"{scene['image_prompt']}. ") + \
             f"Vertical 9:16 frame from an animated series. {img_cfg.get('frame_style', '')} " \
             f"{img_cfg.get('style', '')}"
    try:
        img = None
        for model in img_cfg.get("frame_models") or [images.MODEL]:  # лучшая модель, при отказе — проще
            try:
                img = images._run(model, files={"prompt": (None, prompt), "width": (None, "768"),
                                                "height": (None, "1344")})
                break
            except Exception as e:
                print(f"[warn] кадр: {model} не справилась ({e})")
        if img is None:
            img = images.generate(prompt)
        buf = io.BytesIO()
        img.convert("RGB").save(buf, "JPEG", quality=88)
        return buf.getvalue()
    except Exception as e:
        print(f"[warn] кадр не получился: {e}")
        return None


def draw_frames(card, only=None):
    """Кадры по сценам: уже готовые (file_id) оставляем, недостающие и номера из only — рисуем."""
    s, c = studio.state(), studio.cfg()
    cast = s.get("cast", {}).get(card["series"], [])
    img_cfg = c.get("images", {})
    scenes = card["ep"]["scenes"][:10]
    old = list(card.get("frames") or []) + [None] * len(scenes)
    out = []
    for n, sc in enumerate(scenes):
        keep = old[n] if only is None or n + 1 not in only else None
        out.append(keep or (frame(sc, cast, img_cfg) if images.available() else None))
    return out


def send_album(where, pics, captions):
    """Альбом до 10 картинок (bytes или file_id) → (id сообщений, file_id картинок)."""
    chat, thread = tg.split(where)
    media, files = [], {}
    for n, (p, cap) in enumerate(zip(pics, captions)):
        if isinstance(p, bytes):
            files[f"f{n}"] = (f"f{n}.jpg", p, "image/jpeg")
            p = f"attach://f{n}"
        media.append({"type": "photo", "media": p, "caption": cap[:1000]})
    data = {"chat_id": chat, "media": json.dumps(media, ensure_ascii=False)}
    if thread:
        data["message_thread_id"] = thread
    r = requests.post(f"https://api.telegram.org/bot{tg.TOKEN}/sendMediaGroup", data=data,
                      files=files or None, timeout=180).json()
    if not r.get("ok"):
        raise RuntimeError(f"Telegram sendMediaGroup: {r.get('description')}")
    return [x["message_id"] for x in r["result"]], [x["photo"][-1]["file_id"] for x in r["result"]]


def render(card):
    e, ep = tg.esc, card["ep"]
    out = [f"🎬 <b>Серия {card['number']}. {e(ep['title'])}</b>", f"<i>сериал «{e(card['series'])}»</i>",
           f"🪝 {e(ep['hook'])}", ""]
    total = 0
    for n, sc in enumerate(ep["scenes"], 1):
        total += sc["seconds"]
        out.append(f"<b>{n}.</b> {e(sc['shot'])} <i>({sc['seconds']} с)</i>")
        out += [f"   <b>{e(l['who'])}:</b> {e(l['text'])}" for l in sc["lines"]]
    out += ["", f"🔚 {e(ep['cliffhanger'])}", f"⏱ ≈ {total} с", "",
            f"📝 Подпись: {e(ep['caption'])}", e(ep["hashtags"])]
    text = "\n".join(out)
    return text if len(text) < 3900 else text[:3880] + "…"


def send(card):
    where = studio.topic("episodes")
    frames = draw_frames(card, card.pop("redraw", None))
    have = [n for n, p in enumerate(frames) if p]
    card["album"] = []
    if have:
        scenes = card["ep"]["scenes"]
        caps = [f"Кадр {n + 1}. {scenes[n]['shot']}" for n in have]
        card["album"], ids = studio._retry(send_album, where, [frames[n] for n in have], caps)
        for n, fid in zip(have, ids):
            frames[n] = fid
    card["album_map"] = {str(mid): n for mid, n in zip(card["album"], have)}  # сообщение → номер сцены
    card["frames"] = frames
    note = ("\n\n<i>Ответьте (reply) на сценарий пожеланием — перепишу · /img 3 — перерисую кадр 3 "
            "(можно несколько: /img 2 5) · /img — все кадры · или ответьте прямо на картинку, что исправить</i>")
    buttons = [[{"text": "✅ Снимаем", "callback_data": f"st:eok:{card['id']}"},
                {"text": "🔄 Переписать", "callback_data": f"st:ere:{card['id']}"}]]
    card["admin_msg_id"] = studio._retry(tg.send, where, render(card) + note, buttons)["message_id"]
    card["chat"], card["photo_msg"] = where, None


def drop(card):
    for mid in card.get("album") or []:
        tg.delete(card["chat"], mid)
    tg.delete(card["chat"], card["admin_msg_id"])


def rewrite(card, ask):
    s, c = studio.state(), studio.cfg()
    k, cast = next(((b, s.get("cast", {}).get(b["title"], [])) for b in s.get("bible", [])
                    if b["title"] == card["series"]), ({}, []))
    done = s.get("episodes", {}).get(card["series"], [])
    m = c["models"]
    card["ep"] = llm.ask_json(m["showrunner_model"], c["episode_prompt"],
                              _brief(k, cast, done) + f"\n\nВот черновик серии {card['number']}:\n"
                              f"{json.dumps(card['ep'], ensure_ascii=False)}\n\n{ask}",
                              EPISODE, st.month_cost(s), effort=m.get("showrunner_effort"))
    card["frames"] = None


def rework(card, text, here):
    if text.lower().startswith(("/img", "/pic")):
        nums = {int(x) for x in re.findall(r"\d+", text)}
        if nums:
            studio.say(here, f"🎨 Перерисовываю кадр(ы) {', '.join(map(str, sorted(nums)))} — 1–2 минуты.")
            redraw_in_place(card, sorted(nums), here)
            return
        else:
            card["frames"] = None
            studio.say(here, "🎨 Перерисовываю все кадры — 3–5 минут.")
    elif text:
        studio.say(here, "🎬 Переписываю серию — 3–5 минут.")
        rewrite(card, f"Продюсер просит изменить: {text}\nПерепиши серию с учётом пожелания; "
                      f"что не просили менять — сохрани.")
    else:
        return
    drop(card)
    send(card)


def decide(action, card, here):
    s = studio.state()
    if action == "ere":
        studio.say(here, "🔄 Пишу серию заново — 3–5 минут.")
        rewrite(card, "Продюсеру не понравилось. Напиши эту серию заново: другой сюжет, сильнее крючок "
                      "и смешнее/острее, те же герои.")
        drop(card)
        send(card)
        return
    tg.set_buttons(card["chat"], card["admin_msg_id"], [[{"text": "✅ Утверждено — снимаем", "callback_data": "st:noop:0"}]])
    card["status"] = "approved"
    eps = s.setdefault("episodes", {}).setdefault(card["series"], [])
    eps.append({**card["ep"], "number": card["number"], "frames": card.get("frames"), "approved": time.time()})
    st.event(s, "showrunner", f"утверждена серия {card['number']} «{card['series']}»")
    i = next((n for n, b in enumerate(s.get("bible", [])) if b["title"] == card["series"]), 0)
    studio._retry(tg.send, studio.room("showrunner"),
                  f"🎉 Серия {card['number']} «{tg.esc(card['ep']['title'])}» утверждена.\n"
                  f"Скоро научусь собирать из кадров видео с голосами (шаг 3б). А пока можно писать следующую:",
                  ep_button(i, card["series"], card["number"] + 1))


FIX = {"type": "object", "properties": {"image_prompt": {"type": "string"}},
       "required": ["image_prompt"], "additionalProperties": False}


def fix_frame(card, n, text, here):
    """Ответ (reply) на картинку альбома: перерисовать этот кадр с пожеланием владелицы."""
    sc = card["ep"]["scenes"][n]
    wish = re.sub(r"^/(img|pic)\S*", "", text, flags=re.I).strip()
    studio.say(here, f"🎨 Перерисовываю кадр {n + 1} — 1–2 минуты.")
    if wish:  # пожелание по-русски → новое описание кадра по-английски для художника
        s, c = studio.state(), studio.cfg()
        sc["image_prompt"] = llm.ask_json(
            c["models"].get("helper_model", "claude-haiku-5-5"),
            "You rewrite a prompt for an AI image generator. Apply the producer's wish exactly; keep everything "
            "else. Mention characters only by name (their look is added automatically). Prefer simple poses, "
            "faces over hands, no food or cutlery near the mouth, no text. Answer in English, 1-2 sentences.",
            f"Scene (Russian): {sc['shot']}\nCurrent prompt: {sc['image_prompt']}\nProducer's wish (Russian): {wish}",
            FIX, st.month_cost(s))["image_prompt"]
    redraw_in_place(card, [n + 1], here)


def redraw_in_place(card, nums, here):
    """Перерисовать только указанные кадры — заменить картинку прямо в альбоме, остальное не трогать."""
    s, c = studio.state(), studio.cfg()
    cast = s.get("cast", {}).get(card["series"], [])
    img_cfg = c.get("images", {})
    msg_of = {n: int(mid) for mid, n in (card.get("album_map") or {}).items()}
    frames = list(card.get("frames") or []) + [None] * len(card["ep"]["scenes"])
    done, missing = [], []
    for num in nums:
        n = num - 1
        if not 0 <= n < len(card["ep"]["scenes"][:10]):
            continue
        if n not in msg_of:  # этого кадра нет в альбоме — придётся прислать серию заново
            missing.append(num)
            continue
        img = frame(card["ep"]["scenes"][n], cast, img_cfg)
        if not img:
            studio.say(here, f"⚠️ Кадр {num} не получился — попробуйте ещё раз.")
            continue
        chat, _ = tg.split(card["chat"])
        cap = f"Кадр {num}. {card['ep']['scenes'][n]['shot']}"[:1000]
        r = requests.post(f"https://api.telegram.org/bot{tg.TOKEN}/editMessageMedia",
                          data={"chat_id": chat, "message_id": msg_of[n],
                                "media": json.dumps({"type": "photo", "media": "attach://f", "caption": cap},
                                                    ensure_ascii=False)},
                          files={"f": ("f.jpg", img, "image/jpeg")}, timeout=120).json()
        if not r.get("ok"):
            raise RuntimeError(f"Telegram editMessageMedia: {r.get('description')}")
        frames[n] = r["result"]["photo"][-1]["file_id"]
        done.append(num)
    card["frames"] = frames[:len(card["ep"]["scenes"][:10])]
    if missing:
        card["redraw"] = missing
        drop(card)
        send(card)
    elif done:
        studio.say(here, f"✅ Кадр {', '.join(map(str, done))} перерисован — смотрите в альбоме выше, "
                         f"остальные кадры не менялись.")
