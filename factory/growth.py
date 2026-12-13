"""Агент роста: ищет похожие каналы для взаимопиара и готовит вам карточки с текстом предложения.

Сам никому не пишет: массовые сообщения от бота или аккаунта Telegram считает спамом и блокирует.
Вы открываете канал кнопкой, копируете готовый текст кнопкой и отправляете админу сами.
"""
import re
import time

from factory import llm
from factory import telegram as tg

CANDIDATES_SCHEMA = {
    "type": "object",
    "properties": {
        "candidates": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "username": {"type": "string"},
                    "why": {"type": "string"},
                    "contact": {"type": "string"},
                    "pitch_ru": {"type": "string"},
                    "pitch_uz": {"type": "string"},
                },
                "required": ["username", "why", "contact", "pitch_ru", "pitch_uz"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["candidates"],
    "additionalProperties": False,
}

SEARCH_SYSTEM = """Ты — менеджер по росту Telegram-канала. Ищешь в интернете реальные публичные \
Telegram-каналы и группы для взаимопиара (обмен упоминаниями/репостами). Пиши по-русски."""

STRUCT_SYSTEM = """Ты оформляешь найденные каналы в карточки для взаимопиара.
Правила:
- username — только реально найденный в материалах публичный username (без @ и без t.me/). \
Не выдумывай. Если не уверен — не включай.
- why — 1 короткое предложение, чем аудитория пересекается с нашей.
- contact — как связаться с админом, если это указано в материалах (например «@admin в описании»), \
иначе «смотрите описание канала».
- pitch_ru и pitch_uz — короткое вежливое личное сообщение админу, до 240 символов каждое, \
без канцелярита и без преувеличений. Честно: наш канал молодой; предлагаем взаимное упоминание \
или репост, готовы сделать первыми. Обязательно упомяни @{channel}. pitch_uz — на узбекском (латиница)."""


def _clean(username):
    u = re.sub(r"^(https?://)?(t\.me/|telegram\.me/)?@?", "", username.strip()).split("/")[0]
    return u if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{3,31}", u) else ""


def find(cfg, s, cost, me_members):
    """Возвращает список проверенных кандидатов, которых ещё не предлагали."""
    g = cfg["growth"]
    known = set(s.setdefault("growth", {}).setdefault("contacts", {}))
    own = cfg["channel"].lstrip("@").lower()
    exclude = ", ".join(sorted(known)[:80]) or "нет"
    notes = llm.research(
        g.get("model", "claude-haiku-5-5"), SEARCH_SYSTEM,
        f"Наш канал: {cfg['channel']} — {g['niche']}. Сейчас у нас {me_members or 'мало'} подписчиков.\n"
        f"Найди {g['per_run'] * 2} публичных Telegram-каналов или групп с пересекающейся аудиторией: "
        f"{g['targets']}.\nПредпочитай небольшие и средние (примерно до 30 000 подписчиков) — "
        f"крупные на обмен с молодым каналом не согласятся. Для каждого дай username (t.me/...), "
        f"тематику, примерный размер, контакт админа или рекламы, если найдёшь.\n"
        f"Не предлагай: {own}, {exclude}.",
        cost, max_searches=g.get("max_searches", 5))
    data = llm.ask_json(
        "claude-haiku-5-5", STRUCT_SYSTEM.replace("{channel}", own),
        f"Материалы поиска:\n{notes}\n\nВерни до {g['per_run'] * 2} карточек.",
        CANDIDATES_SCHEMA, cost, max_tokens=6000)

    result = []
    for c in data["candidates"]:
        u = _clean(c["username"])
        if not u or u.lower() == own or u in known or any(r["username"] == u for r in result):
            continue
        try:  # проверяем, что канал реально существует, и берём настоящие цифры
            chat = tg.call("getChat", chat_id=f"@{u}")
            members = tg.call("getChatMemberCount", chat_id=f"@{u}")
        except RuntimeError:
            continue
        if chat.get("type") not in ("channel", "supergroup"):
            continue
        c.update(username=chat.get("username") or u, title=chat.get("title", u), members=members)
        result.append(c)
        if len(result) >= g["per_run"]:
            break
    return result


def card_buttons(dept, c):
    u = c["username"]
    return [
        [{"text": "📢 Открыть канал", "url": f"https://t.me/{u}"}],
        [{"text": "📋 Текст RU", "copy_text": {"text": c["pitch_ru"][:256]}},
         {"text": "📋 Текст UZ", "copy_text": {"text": c["pitch_uz"][:256]}}],
        [{"text": "✅ Написал", "callback_data": f"grw:{dept}:{u}:sent"},
         {"text": "🚫 Не подходит", "callback_data": f"grw:{dept}:{u}:skip"}],
    ]


AFTER_SENT = lambda dept, u: [[{"text": "🤝 Договорились", "callback_data": f"grw:{dept}:{u}:deal"},
                               {"text": "🙅 Отказ / молчат", "callback_data": f"grw:{dept}:{u}:no"}]]
STATUS_TEXT = {"sent": "✉️ Написали — ждём ответа", "skip": "🚫 Не подходит",
               "deal": "🤝 Договорились", "no": "🙅 Отказ / молчат"}


def send_cards(admin, dept, cfg, s, cards):
    contacts = s["growth"]["contacts"]
    tg.send(admin, f"🌱 <b>Агент роста · {cfg['name']}</b>\nНашёл каналов для взаимопиара: {len(cards)}.\n"
                   f"Как работать: «Открыть канал» → найдите контакт админа → «Текст RU/UZ» копирует "
                   f"готовое сообщение → отправьте сами → нажмите «Написал».", preview=False)
    for c in cards:
        text = (f"🤝 <b>{tg.esc(c['title'])}</b> · @{c['username']}\n"
                f"👥 {c['members']:,} подписчиков".replace(",", " ") +
                f"\n💡 {tg.esc(c['why'])}\n📮 {tg.esc(c['contact'])}\n\n"
                f"🇷🇺 <i>{tg.esc(c['pitch_ru'])}</i>\n\n🇺🇿 <i>{tg.esc(c['pitch_uz'])}</i>")
        msg = tg.send(admin, text, card_buttons(dept, c), preview=False)
        contacts[c["username"]] = {"title": c["title"], "members": c["members"], "status": "new",
                                   "created": time.time(), "msg_id": msg["message_id"]}


def on_button(admin, cb, dept, username, action, s):
    contact = s.setdefault("growth", {}).setdefault("contacts", {}).get(username)
    if not contact:
        tg.answer(cb["id"], "Карточка устарела")
        return
    contact["status"], contact["updated"] = action, time.time()
    msg_id = cb["message"]["message_id"]
    keep = [row for row in card_buttons(dept, {"username": username, "pitch_ru": "", "pitch_uz": ""})[:1]]
    if action == "sent":
        tg.set_buttons(admin, msg_id, keep + AFTER_SENT(dept, username))
    else:
        tg.set_buttons(admin, msg_id, [[{"text": STATUS_TEXT[action], "callback_data": "noop"}]])
    tg.answer(cb["id"], STATUS_TEXT[action])
