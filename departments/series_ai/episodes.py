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
    plan = season_of(k.get("title", "")) or {}
    arc = ""
    if plan:
        n_eps = len(plan["episodes"])
        arc = (f"\n\nПЛАН СЕЗОНА ({n_eps} серий) — пиши строго по нему. Главная тайна: {plan['mystery']}. "
               f"Развязка (раскрыть ТОЛЬКО в серии {n_eps}, раньше — ни намёком прямо): {plan['reveal']}\n" +
               "\n".join(f"Серия {n}: {x['title']} — {x['plot']} Конец: {x['cliffhanger']}"
                         for n, x in enumerate(plan["episodes"], 1)) +
               f"\nКаждая серия кроме последней заканчивается неожиданным клиффхэнгером из плана.")
    return (f"Сериал: {k['title']} ({k['genre']})\n{k['logline']}\nФормат: {k['format']}\n"
            f"Крючок первой серии из концепта: {k['hook_ep1']}\n\nГерои (имена пиши точно так):\n{heroes}\n\n"
            f"Прошлые серии:\n{prev}{arc}")


def make(i, here, wish=""):
    s, c = studio.state(), studio.cfg()
    k, cast = _series(i)
    if not k or not cast:
        studio.say(here, "🎬 Сначала утвердите персонажей этого сериала.")
        return
    done = s.get("episodes", {}).get(k["title"], [])
    n = len(done) + 1
    plan = season_of(k["title"])
    if plan and n > len(plan["episodes"]):
        studio.say(here, f"🎬 Сезон «{k['title']}» из {len(plan['episodes'])} серий уже написан. "
                         f"Новый сезон — /season.")
        return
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
             f"Vertical 9:16 frame from a live-action TV series. {img_cfg.get('frame_style', '')} " \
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
    if not have:
        card["frames_try"] = time.time()
        note += ("\n\n⚠️ <b>Кадры не нарисовались</b> — на сегодня закончилась дневная доля картинок студии "
                 "(остальное бесплатное оставлено новостям). Доля обновится в 05:00 по Ташкенту — тогда дорисую "
                 "сам и пришлю серию с кадрами. Сценарий можно читать и утверждать уже сейчас.")
    elif len(have) < len(frames):
        miss = " ".join(str(n + 1) for n, p in enumerate(frames) if not p)
        note += (f"\n\n⚠️ Нарисовал {len(have)} из {len(frames)} кадров — закончилась дневная доля картинок студии. "
                 f"После 05:00 по Ташкенту ответьте (reply) на сценарий: /img {miss} — дорисую недостающие.")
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
                  f"Можно получить тексты для съёмки во Flow или писать следующую:",
                  [[{"text": f"🎬 Тексты для Flow · серия {card['number']}", "callback_data": f"st:flow:{i}.{card['number']}"}]]
                  + ep_button(i, card["series"], card["number"] + 1))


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


# ---------- План сезона: N серий, интрига в каждой, развязка — в последней ----------

ARC = {"type": "object", "properties": {"title": {"type": "string"}, "plot": {"type": "string"},
                                        "cliffhanger": {"type": "string"}},
       "required": ["title", "plot", "cliffhanger"], "additionalProperties": False}
SEASON = {"type": "object", "properties": {
    "mystery": {"type": "string"}, "reveal": {"type": "string"}, "episodes": {"type": "array", "items": ARC}},
    "required": ["mystery", "reveal", "episodes"], "additionalProperties": False}
SEASON_RULES = (
    "Ты — шоураннер вертикального сериала. Составь план сезона: одна большая тайна/интрига тянется через все серии, "
    "каждая серия добавляет новый неожиданный поворот и заканчивается НЕПРЕДСКАЗУЕМЫМ клиффхэнгером (не «всё хорошо», "
    "а то, чего зритель не ждал), главная развязка — ТОЛЬКО в последней серии, до неё тайну не раскрывать. "
    "Подсказки к разгадке аккуратно разбросаны по сериям, чтобы финал было интересно пересматривать. "
    "Серии 45–90 секунд: в каждой одна ясная ситуация. mystery — главная тайна (как её видит зритель), reveal — "
    "развязка в финале. plot — что происходит в серии, до 250 символов; cliffhanger — чем обрывается, до 150. "
    "Без пошлости, жестокости, политики и религии. Всё по-русски.")


def season_of(title):
    return studio.state().get("seasons", {}).get(title)


def season_button(i, title):
    return [[{"text": f"📜 План сезона: {title}"[:60], "callback_data": f"st:season:{i}"}]]


def season_menu(here):
    s = studio.state()
    rows = [row for i, k in enumerate(s.get("bible", [])) if s.get("cast", {}).get(k["title"])
            for row in season_button(i, k["title"])]
    tg.send(here, "📜 Для какого сериала составить план сезона?" if rows else
            "📜 Сначала утвердите персонажей: /bible → «🎭 Сделать персонажей».", rows or None)


def _season_ask(k, cast, n, extra=""):
    done = studio.state().get("episodes", {}).get(k["title"], [])
    made = ("\n\nУже утверждены и сняты (план сезона начинается с них, их сюжет не меняй):\n" +
            "\n".join(f"Серия {e['number']}: {e['title']} — {e['hook']} … {e['cliffhanger']}" for e in done)) if done else ""
    return (_brief(k, cast, []).split("\n\nПрошлые серии:")[0] + made +
            f"\n\nСоставь план сезона из {n} серий" + (f" (серии 1–{len(done)} в плане — это уже снятые)" if done else "") +
            f".{extra}")


def make_season(i, here, n=None):
    s, c = studio.state(), studio.cfg()
    k, cast = _series(i)
    if not k or not cast:
        studio.say(here, "📜 Сначала утвердите персонажей этого сериала.")
        return
    n = n or c.get("season_episodes", 5)
    studio.say(here, f"📜 Составляю план сезона «{k['title']}» из {n} серий — 1–3 минуты.")
    plan = llm.ask_json(c["models"]["showrunner_model"], SEASON_RULES, _season_ask(k, cast, n), SEASON,
                        st.month_cost(s), effort=c["models"].get("showrunner_effort"))
    plan["episodes"] = plan["episodes"][:n]
    card = {"id": uuid.uuid4().hex[:8], "kind": "season", "status": "pending", "created": time.time(),
            "series": k["title"], "plan": plan}
    s.setdefault("drafts", {})[card["id"]] = card
    studio.deliver(card)
    st.event(s, "showrunner", f"план сезона «{k['title']}»: {len(plan['episodes'])} серий")


def render_season(card):
    e, p = tg.esc, card["plan"]
    out = [f"📜 <b>План сезона «{e(card['series'])}»</b> · серий: {len(p['episodes'])}",
           f"🔒 <b>Главная тайна:</b> {e(p['mystery'])}", ""]
    for n, x in enumerate(p["episodes"], 1):
        out += [f"<b>{n}. {e(x['title'])}</b>", f"{e(x['plot'])}", f"🔚 <i>{e(x['cliffhanger'])}</i>", ""]
    out.append(f"🔓 <b>Развязка в финале:</b> <tg-spoiler>{e(p['reveal'])}</tg-spoiler>")
    text = "\n".join(out)
    return text if len(text) < 3900 else text[:3880] + "…"


def send_season(card):
    where = studio.topic("episodes")
    note = "\n\n<i>Ответьте (reply) пожеланием — переделаю план</i>"
    buttons = [[{"text": "✅ Утвердить план", "callback_data": f"st:sok:{card['id']}"},
                {"text": "🔄 Другой план", "callback_data": f"st:sre:{card['id']}"}]]
    card["admin_msg_id"] = studio._retry(tg.send, where, render_season(card) + note, buttons)["message_id"]
    card["chat"], card["photo_msg"] = where, None


def rework_season(card, ask, here):
    s, c = studio.state(), studio.cfg()
    i = next((n for n, b in enumerate(s.get("bible", [])) if b["title"] == card["series"]), 0)
    k, cast = _series(i)
    studio.say(here, "📜 Переделываю план сезона — 1–3 минуты.")
    card["plan"] = llm.ask_json(c["models"]["showrunner_model"], SEASON_RULES,
                                _season_ask(k, cast, len(card["plan"]["episodes"]),
                                            f"\n\nВот текущий план:\n{json.dumps(card['plan'], ensure_ascii=False)}\n\n{ask}"),
                                SEASON, st.month_cost(s), effort=c["models"].get("showrunner_effort"))
    tg.delete(card["chat"], card["admin_msg_id"])
    send_season(card)


def decide_season(action, card, here):
    s = studio.state()
    if action == "sre":
        rework_season(card, "Продюсеру не понравилось: придумай СОВСЕМ другую тайну и другие повороты.", here)
        return
    tg.set_buttons(card["chat"], card["admin_msg_id"], [[{"text": "✅ План утверждён", "callback_data": "st:noop:0"}]])
    card["status"] = "approved"
    s.setdefault("seasons", {})[card["series"]] = {**card["plan"], "approved": time.time()}
    st.event(s, "showrunner", f"утверждён план сезона «{card['series']}»")
    # серия, написанная до плана, — переписываем под план
    for d in list(s.get("drafts", {}).values()):
        if d.get("kind") == "episode" and d["status"] == "pending" and d["series"] == card["series"]:
            studio.say(here, f"🎬 Переписываю серию {d['number']} под план сезона — 3–6 минут.")
            rewrite(d, "Утверждён план сезона — перепиши серию строго по плану этой серии (см. выше), "
                       "с её клиффхэнгером. Героев и удачные шутки сохрани.")
            drop(d)
            send(d)
    i = next((n for n, b in enumerate(s.get("bible", [])) if b["title"] == card["series"]), 0)
    studio._retry(tg.send, studio.room("showrunner"),
                  f"📜 План сезона «{tg.esc(card['series'])}» утверждён. Серии пишутся по нему:",
                  ep_button(i, card["series"], next_number(card["series"])))


def retry_frames():
    """Серии без кадров (кончился дневной лимит художника) — раз в 2 часа пробуем дорисовать."""
    s, c = studio.state(), studio.cfg()
    cast_of = s.get("cast", {})
    for card in list(s.get("drafts", {}).values()):
        if (card.get("kind") != "episode" or card["status"] != "pending" or not card.get("admin_msg_id")
                or any(card.get("frames") or []) or time.time() - card.get("frames_try", 0) < 7200):
            continue
        card["frames_try"] = time.time()
        test = frame(card["ep"]["scenes"][0], cast_of.get(card["series"], []), c.get("images", {}))
        if not test:  # лимит ещё не вернулся
            continue
        drop(card)
        card["frames"] = None
        send(card)
        studio.say(studio.room("showrunner"), f"🎨 Дорисовал кадры серии {card['number']} — смотрите в «🎬 Серии на проверку».")
