"""Отдел «🎬 Студия сериалов», шаг 1 — сценарная комната.

Своя группа в Telegram (с темами), свои редакторы. Шоураннер присылает концепты ИИ-сериалов
с портретом героя, владелица одобряет: ✅ → «📖 Библия студии», ❌ → архив, reply → переделка.
Всё обрабатывается сразу, внутри обработки события бота (run.py → handle_update).
"""
import json
import os
import re
import time
import uuid

import requests
import yaml

from factory import images, llm
from factory import state as st
from factory import telegram as tg

DEPT = "series_ai"
TOPICS = [  # ключ, название темы, цвет значка (палитра Telegram)
    ("ideas", "💡 Идеи на проверку", 0xFFD67E),
    ("bible", "📖 Библия студии", 0x8EEE98),
    ("rejected", "❌ Отклонено", 0xFF93B2),
    ("showrunner", "🎭 Шоураннер", 0xCB86DB),
]
INTRO = {
    "ideas": "Сюда шоураннер присылает концепты сериалов. ✅ — берём, ❌ — нет.\n"
             "Ответьте (reply) на концепт пожеланием — переделаю; /img в ответе — новый портрет героя.",
    "bible": "Принятые сериалы и герои — канон студии. Из них дальше делаем персонажей и серии.",
    "rejected": "Отклонённые идеи — коротко, чтобы не повторяться.",
    "showrunner": "Команды студии:\n/series — 3 новых концепта\n/series комедия про свекровь — с пожеланием\n"
                  "/bible — что уже в библии\n/id — узнать свой id (для секрета EDITOR_IDS)",
}
COMMANDS = ("/studio", "/series", "/bible")

FIELDS = ("title", "genre", "logline", "format", "hero_name", "hero_look", "hero_character",
          "hook_ep1", "why_viral", "money", "portrait_prompt")
CONCEPT = {"type": "object", "properties": {k: {"type": "string"} for k in FIELDS},
           "required": list(FIELDS), "additionalProperties": False}
ROUND = {"type": "object", "properties": {"concepts": {"type": "array", "items": CONCEPT}},
         "required": ["concepts"], "additionalProperties": False}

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


def resend_lost():
    """Концепты, которые не дошли из-за сбоя связи, — присылаем ещё раз."""
    c = cfg()
    for card in state().get("drafts", {}).values():
        if card["status"] == "pending" and not card.get("admin_msg_id"):
            if not card.get("photo"):
                _portrait(card, c)
            send_card(card)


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
        if cb:
            tg.answer(cb["id"])
            _, action, cid = cb["data"].split(":")
            decide(action, cid)
        elif cmd == "/studio":
            setup(msg)
        elif not s.get("hub"):
            tg.send(here, "🎬 Студия ещё не настроена: создайте группу с темами, сделайте бота админом "
                          "и пришлите там /studio.")
        elif cmd == "/series":
            wish = text.split(maxsplit=1)[1] if len(text.split()) > 1 else ""
            say(here, "🎭 Шоураннер придумывает сериалы — 2–4 минуты.")
            resend_lost()
            new_round(wish)
        elif cmd == "/bible":
            show_bible(here)
        elif msg and in_hub:
            replied = (msg.get("reply_to_message") or {}).get("message_id")
            card = next((c for c in s.get("drafts", {}).values()
                         if c["status"] == "pending" and c.get("admin_msg_id") == replied), None)
            if card and replied != thread:
                rework(card, text, here)
            elif text and not cmd:
                tg.send(here, "🎭 Чтобы получить идеи — /series (можно с пожеланием: /series комедия про соседей). "
                              "Чтобы поправить концепт — ответьте (reply) на него.")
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
        try:
            send_card(card)
        except Exception as e:  # не теряем остальные концепты; этот перешлём при следующем /series
            print(f"[warn] концепт «{concept['title']}» не отправился: {e}")
            card.pop("image", None)
            say(room("showrunner"), f"⚠️ Концепт «{tg.esc(concept['title'])}» не дошёл из-за сбоя связи — "
                                    f"пришлю его при следующем /series.")
    st.bump(s, "drafts", len(concepts))
    st.event(s, "showrunner", f"предложил концептов: {len(concepts)}" + (f" · {wish[:80]}" if wish else ""))


def _portrait(card, c, wish=""):
    img_cfg = c.get("images", {})
    if not (img_cfg.get("enabled") and images.available()):
        return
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


def send_card(card):
    note = "\n\n<i>Ответьте (reply) пожеланием — переделаю · /img в ответе — новый портрет</i>"
    buttons = [[{"text": "✅ Берём", "callback_data": f"st:ok:{card['id']}"},
                {"text": "❌ Нет", "callback_data": f"st:no:{card['id']}"}]]
    photo = card.pop("image", None) or card.get("photo")  # bytes не храним в state
    meta = {}
    mid, file_id = _retry(tg.send_post, room("ideas"), render(card["concept"]) + note, photo, buttons, meta)
    card["admin_msg_id"], card["photo"] = mid, file_id
    card["photo_msg"] = meta.get("photo_msg")


def _drop(card):
    tg.delete(room("ideas"), card["admin_msg_id"])
    if card.get("photo_msg"):
        tg.delete(room("ideas"), card["photo_msg"])


def decide(action, cid):
    s = state()
    card = s.get("drafts", {}).get(cid)
    if not card or card["status"] != "pending":
        return
    k = card["concept"]
    _drop(card)
    if action == "ok":
        card["status"] = "approved"
        mid, _ = _retry(tg.send_post, room("bible"), render(k), card.get("photo"))
        s.setdefault("bible", []).append({**k, "photo": card.get("photo"), "approved": time.time(),
                                          "msg_id": mid})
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
    if text.lower().startswith(("/img", "/pic")):
        wish = text.split(maxsplit=1)[1] if len(text.split()) > 1 else ""
        say(here, "🎨 Рисую новый портрет — около минуты.")
        _portrait(card, c, wish)
        if not card.get("image"):
            tg.send(here, "⚠️ Портрет не получился — попробуйте ещё раз.")
            return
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
    bible = state().get("bible", [])
    if not bible:
        tg.send(here, "📖 В библии пока пусто. /series — получить идеи.")
        return
    lines = [f"📖 <b>Библия студии</b> · сериалов: {len(bible)}"]
    lines += [f"• <b>{tg.esc(k['title'])}</b> ({tg.esc(k['genre'])}) — герой {tg.esc(k['hero_name'])}"
              for k in bible]
    tg.send(here, "\n".join(lines))
