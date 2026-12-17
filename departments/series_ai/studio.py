"""Отдел «🎬 Студия сериалов»: шаг 1 — сценарная комната, шаг 2 — персонажи.

Своя группа в Telegram (с темами), свои редакторы. Шоураннер присылает концепты ИИ-сериалов
с портретом героя, владелица одобряет: ✅ → «📖 Библия студии», ❌ → архив, reply → переделка.
Всё обрабатывается сразу, внутри обработки события бота (run.py → handle_update).
"""
import io
import json
import os
import re
import time
import uuid

import requests
import yaml
from PIL import Image

from factory import images, llm
from factory import state as st
from factory import telegram as tg

DEPT = "series_ai"
TOPICS = [  # ключ, название темы, цвет значка (палитра Telegram)
    ("ideas", "💡 Идеи на проверку", 0xFFD67E),
    ("bible", "📖 Библия студии", 0x8EEE98),
    ("rejected", "❌ Отклонено", 0xFF93B2),
    ("showrunner", "🎭 Шоураннер", 0xCB86DB),
    ("cast", "🎭 Персонажи на проверку", 0x6FB9F0),
    ("episodes", "🎬 Серии на проверку", 0xFB6F5F),
    ("video", "🎥 Видео", 0x8EEE98),
    ("flow", "🎬 Для Flow", 0xFFD67E),
]
INTRO = {
    "ideas": "Сюда шоураннер присылает концепты сериалов. ✅ — берём, ❌ — нет.\n"
             "Ответьте (reply) на концепт пожеланием — переделаю; /img в ответе — новый портрет героя.",
    "bible": "Принятые сериалы и герои — канон студии. Из них дальше делаем персонажей и серии.",
    "rejected": "Отклонённые идеи — коротко, чтобы не повторяться.",
    "cast": "Сюда приходят персонажи сериалов: описание и картинки (портрет и во весь рост). "
            "✅ — утвердить, 🔄 — другой вариант. Ответьте (reply) пожеланием — переделаю; /img в ответе — новые картинки.",
    "episodes": "Сюда приходят серии: альбом кадров и сценарий. ✅ — снимаем, 🔄 — написать заново. "
                "Ответьте (reply) на сценарий пожеланием — перепишу; /img в ответе — перерисую кадры.",
    "video": "Готовые видео серий: кадры с движением камеры, голоса героев и субтитры. "
             "Отсюда их можно скачать и выложить в Instagram, YouTube и TikTok.",
    "flow": "Готовые тексты для съёмки в Google Flow: портреты-образцы героев, а по каждому клипу — "
            "текст для фото и текст для видео. Нажмите на текст в рамке — он скопируется.",
    "showrunner": "Команды студии:\n/series — 3 новых концепта\n/series комедия про свекровь — с пожеланием\n"
                  "/bible — что уже в библии (и кнопки «Сделать персонажей»)\n/cast — сделать персонажей сериала\n/season — план сезона (5 серий, развязка в финале)\n/episode — написать следующую серию\n/flow — тексты для съёмки серии в Google Flow\n/video — собрать видео утверждённой серии\n/id — узнать свой id (для секрета EDITOR_IDS)",
}
COMMANDS = ("/studio", "/series", "/bible", "/cast", "/episode", "/season", "/video", "/restyle", "/flow")

FIELDS = ("title", "genre", "logline", "format", "hero_name", "hero_look", "hero_character",
          "hook_ep1", "why_viral", "money", "portrait_prompt")
CONCEPT = {"type": "object", "properties": {k: {"type": "string"} for k in FIELDS},
           "required": list(FIELDS), "additionalProperties": False}
ROUND = {"type": "object", "properties": {"concepts": {"type": "array", "items": CONCEPT}},
         "required": ["concepts"], "additionalProperties": False}

CHAR_FIELDS = ("name", "role", "age", "look", "visual_dna", "character", "voice", "phrases", "portrait_prompt")
CHAR = {"type": "object", "properties": {k: {"type": "string"} for k in CHAR_FIELDS},
        "required": list(CHAR_FIELDS), "additionalProperties": False}
CAST = {"type": "object", "properties": {"characters": {"type": "array", "items": CHAR}},
        "required": ["characters"], "additionalProperties": False}

_S = {}


def cfg():
    with open(os.path.join(os.path.dirname(__file__), "config.yaml"), encoding="utf-8") as f:
        return yaml.safe_load(f)


def state():
    if not _S:
        _S.update(st.load(DEPT))
    return _S


def save():
    st.save(DEPT, _S)


def editors():
    return {x.strip() for x in os.environ.get("EDITOR_IDS", "").split(",") if x.strip()}


def room(key):
    hub = state().get("hub") or {}
    t = hub.get("topics", {}).get(key)
    return f"{hub['chat']}:{t}" if hub.get("chat") and t else None


def topic(key):
    """Тема группы студии; если её ещё нет (появилась в новой версии) — создаём."""
    if room(key):
        return room(key)
    hub = state()["hub"]
    name, color = next((n, c) for k, n, c in TOPICS if k == key)
    hub.setdefault("topics", {})[key] = tg.call("createForumTopic", chat_id=hub["chat"], name=name,
                                                icon_color=color)["message_thread_id"]
    save()
    say(room(key), f"<b>{name}</b>\n{INTRO[key]}")
    return room(key)


def _text(msg):
    return (msg or {}).get("text") or (msg or {}).get("caption") or ""


def _cmd(text):
    return text.split()[0].split("@")[0].lower() if text.startswith("/") else ""


def _retry(fn, *args, **kwargs):
    """Связь GitHub ↔ Telegram иногда рвётся: в группу студии повторяем до 3 раз."""
    for attempt in range(3):
        try:
            return fn(*args, **kwargs)
        except (requests.ConnectionError, requests.Timeout):
            if attempt == 2:
                raise
            time.sleep(3 * (attempt + 1))


def say(chat, text):
    """Служебное сообщение («думаю…»): если не ушло — не страшно, работу не прерываем."""
    try:
        _retry(tg.send, chat, text)
    except Exception as e:
        print(f"[warn] студия: не отправил «{text[:40]}»: {e}")


def deliver(card):
    """Отправить карточку; если не вышло — сказать об этом и повторить при следующем действии в студии."""
    try:
        send_card(card)
    except Exception as e:
        card.pop("image", None)
        card["tries"] = card.get("tries", 0) + 1
        name = (card.get("char") or {}).get("name") or (card.get("concept") or {}).get("title", "")
        print(f"[warn] карточка «{name}» не отправилась: {e}")
        say(room("showrunner"), f"⚠️ «{tg.esc(name)}» не дошёл ({tg.esc(str(e)[:150])}). "
                                f"Пришлю снова при следующем вашем действии в студии.")


def resend_lost():
    """Карточки, которые не дошли (сбой связи и т.п.), — присылаем ещё раз (до 5 попыток)."""
    c = cfg()
    for card in list(state().get("drafts", {}).values()):
        if card["status"] == "pending" and not card.get("admin_msg_id") and card.get("tries", 0) < 5:
            if not card.get("photo"):
                _portrait(card, c)
            deliver(card)


MEDIA = os.path.join(st.STATE_DIR, "series_media")  # картинки для пульта (file_id Telegram браузер не покажет)


def media(file_id, name):
    """Скачать картинку из Telegram в state/series_media/<name>.jpg; вернуть путь для пульта или None."""
    if not file_id:
        return None
    path = os.path.join(MEDIA, f"{name}.jpg")
    if not os.path.exists(path):
        try:
            fp = tg.call("getFile", file_id=file_id)["file_path"]
            data = requests.get(f"https://api.telegram.org/file/bot{tg.TOKEN}/{fp}", timeout=60).content
            os.makedirs(MEDIA, exist_ok=True)
            with open(path, "wb") as f:
                f.write(data)
        except Exception as e:
            err = re.sub(r"bot[0-9]+:[\w-]+", "bot***", str(e))[:200]
            print(f"[warn] картинка для пульта {name}: {err}")
            return None
    return f"series_media/{name}.jpg"


def backfill_media():
    """Утверждённое (сериалы, персонажи, кадры серий) — сохраняем картинки для пульта."""
    s = state()
    for n, k in enumerate(s.get("bible", [])):
        if k.get("photo") and not k.get("img"):
            k["img"] = media(k["photo"], f"series-{n}")
    for t, cast in s.get("cast", {}).items():
        sn = next((n for n, k in enumerate(s.get("bible", [])) if k["title"] == t), 0)
        for m, ch in enumerate(cast):
            if ch.get("photo") and not ch.get("img"):
                ch["img"] = media(ch["photo"], f"char-{sn}-{m}-{ch.get('approved', 0):.0f}")
    for t, eps in s.get("episodes", {}).items():
        sn = next((n for n, k in enumerate(s.get("bible", [])) if k["title"] == t), 0)
        for e in eps:
            if e.get("frames") and not e.get("imgs"):
                e["imgs"] = [media(fid, f"ep-{sn}-{e['number']}-{i + 1}") for i, fid in enumerate(e["frames"])]


def tick():
    """Каждый запуск фабрики: дослать карточки, которые не дошли. Ошибки студии новости не роняют."""
    try:
        if state().get("hub"):
            backfill_media()
            save()
    except Exception as e:
        print(f"[error] студия, картинки для пульта: {e}")
    try:
        if state().get("hub") and any(c["status"] == "pending" and not c.get("admin_msg_id")
                                      and c.get("tries", 0) < 5 for c in state().get("drafts", {}).values()):
            resend_lost()
            save()
    except Exception as e:
        print(f"[error] студия, досылка: {e}")
    try:
        if state().get("hub"):
            from departments.series_ai import episodes
            episodes.retry_frames()
            save()
    except Exception as e:
        print(f"[error] студия, дорисовка кадров: {e}")


def handles(upd):
    """Событие для студии? (её кнопки, её команды или любое сообщение из её группы)"""
    cb, msg = upd.get("callback_query"), upd.get("message")
    if cb:
        return (cb.get("data") or "").startswith("st:")
    if not msg:
        return False
    hub = state().get("hub") or {}
    return _cmd(_text(msg)) in COMMANDS or str(msg["chat"]["id"]) == hub.get("chat")


def on_update(upd, admin):
    s = state()
    cb, msg = upd.get("callback_query"), upd.get("message")
    m = (cb or {}).get("message") or msg or {}
    chat_id = str(m.get("chat", {}).get("id", ""))
    in_hub = chat_id == (s.get("hub") or {}).get("chat")
    sender = str((cb or msg or {}).get("from", {}).get("id", ""))
    text = _text(msg)
    cmd = _cmd(text)
    thread = m.get("message_thread_id") if m.get("is_topic_message") else None
    here = f"{chat_id}:{thread}" if thread else chat_id

    if cmd == "/id" and in_hub:  # чтобы владелец узнала свой id для EDITOR_IDS
        tg.send(here, f"Ваш id: <code>{sender}</code>")
        return
    if not (sender == admin or (in_hub and sender in editors())):
        return  # чужим бот не подчиняется
    try:
        if s.get("hub"):
            resend_lost()
        if cb:
            tg.answer(cb["id"])
            _, action, cid = cb["data"].split(":")
            decide(action, cid, here)
        elif cmd == "/studio":
            setup(msg)
        elif not s.get("hub"):
            tg.send(here, "🎬 Студия ещё не настроена: создайте группу с темами, сделайте бота админом "
                          "и пришлите там /studio.")
        elif cmd == "/series":
            wish = text.split(maxsplit=1)[1] if len(text.split()) > 1 else ""
            say(here, "🎭 Шоураннер придумывает сериалы — 2–4 минуты.")
            new_round(wish)
        elif cmd in ("/bible", "/cast"):
            show_bible(here)
        elif cmd == "/restyle":
            restyle(here)
        elif cmd == "/video":
            from departments.series_ai import video
            video.menu(here)
        elif cmd == "/flow":
            from departments.series_ai import flow
            flow.menu(here)
        elif cmd == "/season":
            from departments.series_ai import episodes
            episodes.season_menu(here)
        elif cmd == "/episode":
            from departments.series_ai import episodes
            episodes.menu(here)
        elif msg and in_hub:
            replied = (msg.get("reply_to_message") or {}).get("message_id")
            card = next((c for c in s.get("drafts", {}).values()
                         if c["status"] == "pending" and c.get("admin_msg_id") == replied), None)
            for c in s.get("drafts", {}).values():  # старые серии: альбом шёл по порядку сцен
                if c.get("album") and "album_map" not in c:
                    c["album_map"] = {str(mid): n for n, mid in enumerate(c["album"])}
            shot = None if card else next(((c, c["album_map"][str(replied)]) for c in s.get("drafts", {}).values()
                                           if c["status"] == "pending" and str(replied) in c.get("album_map", {})), None)
            if shot and replied != thread:  # ответ на кадр серии — перерисовать этот кадр
                from departments.series_ai import episodes
                episodes.fix_frame(shot[0], shot[1], text, here)
            elif card and replied != thread and card.get("kind") == "season":
                from departments.series_ai import episodes
                episodes.rework_season(card, f"Продюсер просит изменить: {text}\nИзмени план с учётом пожелания; "
                                             f"что не просили менять — сохрани.", here)
            elif card and replied != thread and card.get("kind") == "episode":
                from departments.series_ai import episodes
                episodes.rework(card, text, here)
            elif card and replied != thread:
                rework(card, text, here)
            elif text and not cmd:
                tg.send(here, "🎭 Чтобы получить идеи — /series (можно с пожеланием: /series комедия про соседей). "
                              "Чтобы поправить концепт или персонажа — ответьте (reply) на него. "
                              "Персонажи сериала — /bible и кнопка «🎭 Сделать персонажей».")
    except Exception as e:
        msg_text = re.sub(r"bot\d+:[\w-]+", "bot***", f"{type(e).__name__}: {e}")[:400]
        print(f"[error] студия: {msg_text}")
        tg.send(room("showrunner") or here, f"⚠️ Студия: {tg.esc(msg_text)}")
    finally:
        save()


# ---------- Группа студии ----------

def setup(msg):
    s, chat = state(), msg["chat"]
    if not chat.get("is_forum"):
        tg.send(chat["id"], "🎬 Пришлите /studio в группе студии, где включены «Темы» (Topics).")
        return
    hub = s.get("hub") or {}
    topics = dict(hub.get("topics", {})) if hub.get("chat") == str(chat["id"]) else {}
    for key, name, color in TOPICS:
        if key in topics:
            continue
        try:
            topics[key] = tg.call("createForumTopic", chat_id=chat["id"], name=name,
                                  icon_color=color)["message_thread_id"]
        except RuntimeError as e:
            tg.send(chat["id"], f"Не смог создать тему «{name}»: {tg.esc(str(e)[:200])}\n"
                                f"Сделайте бота администратором с правом «Управление темами» и пришлите /studio.")
            return
        s["hub"] = {"chat": str(chat["id"]), "topics": dict(topics)}
        save()  # сразу: повторный /studio не создаст дубли
        tg.send(f"{chat['id']}:{topics[key]}", f"<b>{name}</b>\n{INTRO[key]}")
    s["hub"] = {"chat": str(chat["id"]), "topics": topics}
    tg.send(room("showrunner"), "🎬 Студия сериалов готова. Пришлите /series — шоураннер предложит "
                                "3 идеи с героями.")


# ---------- Концепты ----------

def _known(s):
    bible = [c["title"] for c in s.get("bible", [])]
    gone = s.get("rejected_titles", [])[-30:]
    return (f"Уже в библии (не повторяй): {', '.join(bible) or 'пока ничего'}\n"
            f"Отклонено (не предлагай похожее): {', '.join(gone) or 'пока ничего'}")


def _brief(c):
    return (f"Аудитория: {c['audience']}\nЯзык: {c['language']}\nПлощадки: {c['platforms']}")


def new_round(wish):
    s, c = state(), cfg()
    n = c.get("concepts_per_round", 3)
    m = c["models"]
    concepts = llm.ask_json(m["showrunner_model"], c["showrunner_prompt"],
                            f"{_brief(c)}\n{_known(s)}\n\nПридумай {n} концепта(ов) сериалов."
                            + (f"\nПожелание продюсера: {wish}" if wish else ""),
                            ROUND, st.month_cost(s), effort=m.get("showrunner_effort"))["concepts"][:n]
    for concept in concepts:
        card = {"id": uuid.uuid4().hex[:8], "status": "pending", "created": time.time(),
                "concept": concept, "wish": wish}
        _portrait(card, c)
        s.setdefault("drafts", {})[card["id"]] = card
        deliver(card)
    st.bump(s, "drafts", len(concepts))
    st.event(s, "showrunner", f"предложил концептов: {len(concepts)}" + (f" · {wish[:80]}" if wish else ""))


def _portrait(card, c, wish=""):
    """Картинка карточки: портрет героя концепта или лист персонажа (2 кадра)."""
    img_cfg = c.get("images", {})
    if card.get("kind") in ("episode", "season") or not (img_cfg.get("enabled") and images.available()):
        return  # кадры серии рисует episodes.send
    if card.get("kind") == "char":
        card["image"] = char_sheet(card["char"], img_cfg, wish)
    else:
        k = card["concept"]
        prompt = k["portrait_prompt"] + (f". {wish}" if wish else "")
        card["image"] = images.make(prompt, img_cfg, k["title"], k["hero_name"])  # bytes или None
    card["photo"] = None


def render(k):
    e = tg.esc
    return (f"🎬 <b>{e(k['title'])}</b> · {e(k['genre'])}\n<i>{e(k['logline'])}</i>\n\n"
            f"🎭 <b>{e(k['hero_name'])}</b> — {e(k['hero_character'])}\n"
            f"👤 {e(k['hero_look'])}\n"
            f"🎞 {e(k['format'])}\n"
            f"🪝 Серия 1: {e(k['hook_ep1'])}\n"
            f"🔥 {e(k['why_viral'])}\n"
            f"💰 {e(k['money'])}")


def render_char(ch, series):
    e = tg.esc
    return (f"🎭 <b>{e(ch['name'])}</b>, {e(ch['age'])} · {e(ch['role'])}\n"
            f"<i>сериал «{e(series)}»</i>\n\n"
            f"👤 {e(ch['look'])}\n"
            f"💫 {e(ch['character'])}\n"
            f"🎙 Голос: {e(ch['voice'])}\n"
            f"💬 {e(ch['phrases'])}")


def send_card(card):
    if card.get("kind") == "season":
        from departments.series_ai import episodes
        episodes.send_season(card)
        return
    if card.get("kind") == "episode":
        from departments.series_ai import episodes
        episodes.send(card)
        return
    if card.get("kind") == "char":
        where = topic("cast")
        text = render_char(card["char"], card["series"])
        note = ("\n\n<i>Ответьте (reply) пожеланием — переделаю · /img в ответе — новые картинки</i>")
        buttons = [[{"text": "✅ Утвердить", "callback_data": f"st:cok:{card['id']}"},
                    {"text": "🔄 Другой вариант", "callback_data": f"st:cre:{card['id']}"}]]
    else:
        where = room("ideas")
        text = render(card["concept"])
        note = "\n\n<i>Ответьте (reply) пожеланием — переделаю · /img в ответе — новый портрет</i>"
        buttons = [[{"text": "✅ Берём", "callback_data": f"st:ok:{card['id']}"},
                    {"text": "❌ Нет", "callback_data": f"st:no:{card['id']}"}]]
    photo = card.pop("image", None) or card.get("photo")  # bytes не храним в state
    meta = {}
    try:
        mid, file_id = _retry(tg.send_post, where, text + note, photo, buttons, meta)
    except RuntimeError as e:  # Telegram не принял картинку — шлём хотя бы текст, картинку можно /img
        if not photo:
            raise
        print(f"[warn] картинка не ушла: {e}")
        note += f"\n⚠️ Картинка не загрузилась ({tg.esc(str(e)[:120])}) — ответьте /img, нарисую заново."
        mid, file_id = _retry(tg.send_post, where, text + note, None, buttons, meta)
    card["admin_msg_id"], card["photo"], card["chat"] = mid, file_id, where
    card["photo_msg"] = meta.get("photo_msg")


def _drop(card):
    if card.get("kind") == "episode":
        from departments.series_ai import episodes
        episodes.drop(card)
        return
    where = card.get("chat") or room("ideas")
    tg.delete(where, card["admin_msg_id"])
    if card.get("photo_msg"):
        tg.delete(where, card["photo_msg"])


def cast_button(i, title):
    return [[{"text": f"🎭 Сделать персонажей: {title}"[:60], "callback_data": f"st:cast:{i}"}]]


def decide(action, cid, here):
    s = state()
    if action == "cast":
        make_cast(int(cid), here)
        return
    if action == "vid":
        from departments.series_ai import video
        video.make(cid, here)
        return
    if action == "flow":
        from departments.series_ai import flow
        flow.make(cid, here)
        return
    if action == "season":
        from departments.series_ai import episodes
        episodes.make_season(int(cid), here)
        return
    if action == "ep":
        from departments.series_ai import episodes
        episodes.make(int(cid), here)
        return
    card = s.get("drafts", {}).get(cid)
    if not card or card["status"] != "pending":
        return
    if card.get("kind") == "char":
        decide_char(action, card, here)
        return
    if card.get("kind") == "episode":
        from departments.series_ai import episodes
        episodes.decide(action, card, here)
        return
    if card.get("kind") == "season":
        from departments.series_ai import episodes
        episodes.decide_season(action, card, here)
        return
    k = card["concept"]
    _drop(card)
    if action == "ok":
        card["status"] = "approved"
        bible = s.setdefault("bible", [])
        mid, _ = _retry(tg.send_post, room("bible"), render(k), card.get("photo"),
                        cast_button(len(bible), k["title"]))
        bible.append({**k, "photo": card.get("photo"), "approved": time.time(), "msg_id": mid})
        st.bump(s, "approved")
        st.event(s, "showrunner", f"в библии: {k['title']}")
    else:
        card["status"] = "rejected"
        s["rejected_titles"] = (s.get("rejected_titles", []) + [f"{k['title']} ({k['genre']})"])[-50:]
        tg.send(room("rejected"), f"❌ <b>{tg.esc(k['title'])}</b> · {tg.esc(k['genre'])}\n"
                                  f"<i>{tg.esc(k['logline'])}</i>")
        st.bump(s, "rejected")


def rework(card, text, here):
    s, c = state(), cfg()
    char = card.get("kind") == "char"
    if text.lower().startswith(("/img", "/pic")):
        wish = text.split(maxsplit=1)[1] if len(text.split()) > 1 else ""
        say(here, "🎨 Рисую заново — 1–2 минуты.")
        _portrait(card, c, wish)
        if not card.get("image"):
            tg.send(here, "⚠️ Картинка не получилась — попробуйте ещё раз.")
            return
    elif text and char:
        say(here, "🎭 Переделываю персонажа — 1–2 минуты.")
        old = card["char"]
        card["char"] = edit_char(old, card["series"], f"Продюсер просит изменить: {text}\n"
                                 f"Измени персонажа с учётом пожелания; что не просили менять — сохрани.")
        st.event(s, "showrunner", f"переделал персонажа «{old['name']}»: {text[:80]}")
        if card["char"]["visual_dna"] != old["visual_dna"] or not card.get("photo"):
            _portrait(card, c)
    elif text:
        say(here, "🎭 Шоураннер переделывает концепт — 1–2 минуты.")
        m = c["models"]
        old = card["concept"]
        card["concept"] = llm.ask_json(
            m["showrunner_model"], c["showrunner_prompt"],
            f"{_brief(c)}\n\nВот концепт:\n{json.dumps(old, ensure_ascii=False)}\n\n"
            f"Продюсер просит изменить: {text}\nПеределай концепт с учётом пожелания; что не просили менять — "
            f"сохрани. Верни один концепт.", CONCEPT, st.month_cost(s), effort=m.get("showrunner_effort"))
        st.event(s, "showrunner", f"переделал «{old['title']}»: {text[:80]}")
        if card["concept"]["portrait_prompt"] != old["portrait_prompt"] or not card.get("photo"):
            _portrait(card, c)
    else:
        return
    _drop(card)
    send_card(card)


def show_bible(here):
    s = state()
    bible = s.get("bible", [])
    if not bible:
        tg.send(here, "📖 В библии пока пусто. /series — получить идеи.")
        return
    lines = [f"📖 <b>Библия студии</b> · сериалов: {len(bible)}"]
    for k in bible:
        cast = s.get("cast", {}).get(k["title"], [])
        who = ", ".join(ch["name"] for ch in cast) or "персонажей ещё нет"
        lines.append(f"• <b>{tg.esc(k['title'])}</b> ({tg.esc(k['genre'])}) — {tg.esc(who)}")
    buttons = [row for i, k in enumerate(bible) for row in cast_button(i, k["title"])]
    tg.send(here, "\n".join(lines), buttons)


# ---------- Шаг 2: персонажи ----------

def _series_text(k):
    return json.dumps({x: k[x] for x in FIELDS if x != "portrait_prompt"}, ensure_ascii=False)


def make_cast(i, here):
    """Команда персонажей сериала из библии: 2–4 героя, у каждого лист с картинками на утверждение."""
    s, c = state(), cfg()
    bible = s.get("bible", [])
    if i >= len(bible):
        return
    k = bible[i]
    done = s.get("cast", {}).get(k["title"], [])
    say(here, f"🎭 Придумываю персонажей «{k['title']}» и рисую их — 3–6 минут.")
    m = c["models"]
    chars = llm.ask_json(
        m["showrunner_model"], c["cast_prompt"],
        f"Сериал:\n{_series_text(k)}\n\nУже утверждены (не меняй, не повторяй): "
        f"{', '.join(ch['name'] for ch in done) or 'никого'}\n\nСоставь команду постоянных персонажей.",
        CAST, st.month_cost(s), effort=m.get("showrunner_effort"))["characters"][:4]
    for ch in chars:
        card = {"id": uuid.uuid4().hex[:8], "kind": "char", "status": "pending", "created": time.time(),
                "series": k["title"], "char": ch}
        _portrait(card, c)
        s.setdefault("drafts", {})[card["id"]] = card
        deliver(card)
    st.event(s, "showrunner", f"персонажи «{k['title']}»: {', '.join(ch['name'] for ch in chars)}")
    say(room("showrunner"), f"🎭 Персонажи «{tg.esc(k['title'])}» — в теме «🎭 Персонажи на проверку».")


def edit_char(old, series, ask):
    s, c = state(), cfg()
    k = next((b for b in s.get("bible", []) if b["title"] == series), {})
    m = c["models"]
    return llm.ask_json(m["showrunner_model"], c["cast_prompt"],
                        f"Сериал:\n{_series_text(k) if k else series}\n\nПерсонаж:\n"
                        f"{json.dumps(old, ensure_ascii=False)}\n\n{ask}\nВерни одного персонажа.",
                        CHAR, st.month_cost(s), effort=m.get("showrunner_effort"))


def decide_char(action, card, here):
    s = state()
    ch = card["char"]
    if action == "cre":  # другой вариант той же роли
        say(here, f"🔄 Придумываю другой вариант: {ch['role']} — 1–2 минуты.")
        card["char"] = edit_char(ch, card["series"], "Продюсеру не подошёл этот вариант. Предложи СОВСЕМ "
                                 "другого персонажа на ту же роль в сюжете: другая внешность, характер, имя.")
        _portrait(card, cfg())
        _drop(card)
        send_card(card)
        return
    _drop(card)
    card["status"] = "approved"
    _retry(tg.send_post, room("bible"), f"✅ Утверждён персонаж\n\n{render_char(ch, card['series'])}",
           card.get("photo"))
    cast = s.setdefault("cast", {}).setdefault(card["series"], [])
    cast[:] = [x for x in cast if x["name"] != ch["name"]] + [{**ch, "photo": card.get("photo"),
                                                                 "approved": time.time()}]
    st.event(s, "showrunner", f"утверждён персонаж: {ch['name']} («{card['series']}»)")
    left = [d for d in s.get("drafts", {}).values()
            if d.get("kind") == "char" and d["series"] == card["series"] and d["status"] == "pending"]
    if not left:
        from departments.series_ai import episodes
        i = next((n for n, b in enumerate(s.get("bible", [])) if b["title"] == card["series"]), 0)
        _retry(tg.send, room("showrunner"), f"🎉 Все персонажи «{tg.esc(card['series'])}» утверждены: "
               f"{tg.esc(', '.join(x['name'] for x in cast))}.\nСледующий шаг — серии:",
               episodes.ep_button(i, card["series"], episodes.next_number(card["series"])))


def _best_image(prompt, img_cfg):
    """Картинка 1024×1024 лучшей доступной моделью (как кадры серий), при отказе — простой."""
    for model in img_cfg.get("frame_models") or []:
        try:
            return images._run(model, files={"prompt": (None, prompt), "width": (None, "1024"),
                                             "height": (None, "1024")})
        except Exception as e:
            print(f"[warn] портрет: {model} не справилась ({e})")
    return images.generate(prompt)


def restyle(here):
    """/restyle — перерисовать утверждённых героев в текущем стиле (на утверждение заново)."""
    s, c = state(), cfg()
    cast = [(t, ch) for t, chars in s.get("cast", {}).items() for ch in chars]
    if not cast:
        say(here, "🎭 Утверждённых героев пока нет.")
        return
    say(here, f"🎨 Перерисовываю героев ({len(cast)}) в реалистичном стиле — 3–6 минут. "
              f"Придут в «🎭 Персонажи на проверку»: ✅ — заменить портрет, 🔄 — другой вариант.")
    for t, ch in cast:
        old = {k: v for k, v in ch.items() if k in CHAR_FIELDS}
        card = {"id": uuid.uuid4().hex[:8], "kind": "char", "status": "pending", "created": time.time(),
                "series": t, "char": old}
        _portrait(card, c)
        s.setdefault("drafts", {})[card["id"]] = card
        deliver(card)


def char_sheet(ch, img_cfg, wish=""):
    """Лист персонажа: крупный портрет + во весь рост, в одном стиле (bytes JPEG или None)."""
    try:
        dna = ch["visual_dna"] + (f", {wish}" if wish else "")
        style = img_cfg.get("style", "")
        shots = [f"{dna}. Close-up portrait: {ch['portrait_prompt']}. {style}",
                 f"{dna}. Full body shot, the whole figure visible from head to toe, standing, natural pose, "
                 f"plain soft light-grey studio background. {style}"]
        pics = [_best_image(p, img_cfg) for p in shots]
        w = 1024
        sheet = Image.new("RGB", (2 * w, w), (20, 20, 30))
        for n, p in enumerate(pics):
            sheet.paste(p.resize((w, w)), (n * w, 0))
        sheet = images.brand(sheet, f"{img_cfg.get('brand', '')} · {ch['name']}", img_cfg.get("label", ""))
        buf = io.BytesIO()
        sheet.save(buf, "JPEG", quality=88)
        return buf.getvalue()
    except Exception as e:
        print(f"[warn] лист персонажа не получился: {e}")
        return None
