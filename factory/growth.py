"""Агент роста: ищет похожие каналы для взаимопиара, готовит карточки и помогает вести переписку.

Сам никому не пишет: массовые сообщения от бота или аккаунта Telegram считает спамом и блокирует.
Вы открываете канал кнопкой, копируете готовый текст кнопкой и отправляете админу сами.
Ответ партнёра пришлите боту ответом (reply) на карточку — агент предложит, что ответить.
"""
import re
import time

from factory import invites, llm
from factory import state as st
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

REPLY_SCHEMA = {
    "type": "object",
    "properties": {
        "analysis": {"type": "string"},
        "reply": {"type": "string"},
        "next_step": {"type": "string"},
        "status": {"type": "string", "enum": ["sent", "deal", "no"]},
    },
    "required": ["analysis", "reply", "next_step", "status"],
    "additionalProperties": False,
}

SEARCH_SYSTEM = """Ты — менеджер по росту Telegram-канала. Ищешь в интернете реальные публичные \
Telegram-каналы и группы для взаимопиара (обмен упоминаниями/репостами). Пиши по-русски. \
Выписывай как можно больше разных реальных username вида t.me/xxx — каталоги (tgstat, telemetr, \
списки каналов Узбекистана) отлично подходят."""

STRUCT_SYSTEM = """Ты оформляешь найденные каналы в карточки для взаимопиара.
Правила:
- username — только реально найденный в материалах публичный username (без @ и без t.me/). \
Не выдумывай. Если не уверен — не включай.
- why — 1 короткое предложение, чем аудитория пересекается с нашей.
- contact — как связаться с админом, если это указано в материалах (например «@admin в описании»), \
иначе «смотрите описание канала».
- pitch_ru и pitch_uz — короткое вежливое личное сообщение админу, до 240 символов каждое, \
без канцелярита и без преувеличений. Честно: наш канал молодой; предлагаем взаимное упоминание \
или репост, готовы сделать первыми. Учитывай тематику их канала (например, авиаканалу — посты \
про авиацию для широкой аудитории со ссылкой на них). Обязательно упомяни @{channel}. \
pitch_uz — на узбекском (латиница)."""

REPLY_SYSTEM = """Ты — менеджер по партнёрствам Telegram-канала @{channel} ({niche}). \
Ведёшь переписку о взаимопиаре с админом другого канала. Владелец пересылает тебе ответы партнёра.
- analysis: 1–2 предложения: что партнёр на самом деле сказал и чего хочет.
- reply: готовый ответ партнёру от лица владельца, на языке партнёра, до 250 символов, \
дружелюбно и конкретно: предложи понятный следующий шаг (например, регулярный пост по их теме \
со ссылкой на них, первый пост делаем мы, присылаем ссылку). Не обещай того, чего нет.
- next_step: что владельцу сделать после отправки (1 предложение).
- status: deal — если договорились о конкретном формате; no — отказ; иначе sent."""


def _clean(username):
    u = re.sub(r"^(https?://)?(t\.me/|telegram\.me/)?@?", "", username.strip()).split("/")[0]
    return u if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{3,31}", u) else ""


def find(cfg, s, cost, me_members, want):
    """Ищет до `want` проверенных кандидатов, которых ещё не предлагали (до 3 раундов поиска)."""
    g = cfg["growth"]
    model = g.get("model", "claude-haiku-5-5")
    known = set(s.setdefault("growth", {}).setdefault("contacts", {}))
    own = cfg["channel"].lstrip("@").lower()
    result, tried = [], set()
    for round_no in range(g.get("max_rounds", 3)):
        exclude = ", ".join(sorted(known | tried | {own})[-120:])
        notes = llm.research(
            model, SEARCH_SYSTEM,
            f"Наш канал: {cfg['channel']} — {g['niche']}. Сейчас у нас {me_members or 'мало'} подписчиков.\n"
            f"Найди не меньше {want * 3} публичных Telegram-каналов или групп с пересекающейся "
            f"аудиторией: {g['targets']}.\nНужны каналы примерно нашего размера: от {g.get('min_members', 300)} "
            f"до {g.get('max_members', 5000)} подписчиков. Крупные каналы на обмен с молодым каналом не соглашаются, "
            f"их не предлагай. Для каждого: "
            f"username (t.me/...), тематика, примерный размер, контакт админа или рекламы.\n"
            f"Раунд поиска {round_no + 1}: ищи другие запросы и каталоги, чем обычно.\n"
            f"Уже известны, не предлагай: {exclude}.",
            cost, max_searches=g.get("max_searches", 6))
        data = llm.ask_json(
            "claude-haiku-5-5", STRUCT_SYSTEM.replace("{channel}", own),
            f"Материалы поиска:\n{notes}\n\nВерни до {want * 3} карточек.",
            CANDIDATES_SCHEMA, cost, max_tokens=8000)
        for c in data["candidates"]:
            u = _clean(c["username"])
            if not u or u.lower() == own or u in known or u.lower() in tried:
                continue
            tried.add(u.lower())
            try:  # проверяем, что канал реально существует, и берём настоящие цифры
                chat = tg.call("getChat", chat_id=f"@{u}")
                members = tg.call("getChatMemberCount", chat_id=f"@{u}")
            except RuntimeError:
                continue
            if (chat.get("type") not in ("channel", "supergroup") or members < g.get("min_members", 300)
                    or members > g.get("max_members", 5000)):  # крупные на обмен с маленьким не идут
                continue
            c.update(username=chat.get("username") or u, title=chat.get("title", u), members=members)
            result.append(c)
            if len(result) >= want:
                return result
    return result


def card_buttons(dept, c):
    u = c["username"]
    rows = [
        [{"text": "📢 Открыть канал", "url": f"https://t.me/{u}"}],
        [{"text": "📋 Текст RU", "copy_text": {"text": c["pitch_ru"][:256]}},
         {"text": "📋 Текст UZ", "copy_text": {"text": c["pitch_uz"][:256]}}]]
    if c.get("invite"):  # своя ссылка для партнёра — в /links видно, сколько он реально привёл
        rows.append([{"text": "🔗 Ссылка для их поста", "copy_text": {"text": c["invite"]}}])
    return rows + [
        [{"text": "✅ Написал", "callback_data": f"grw:{dept}:{u}:sent"},
         {"text": "🚫 Не подходит", "callback_data": f"grw:{dept}:{u}:skip"}],
    ]


def after_sent(dept, u):
    return [[{"text": "📢 Открыть канал", "url": f"https://t.me/{u}"}],
            [{"text": "🤝 Договорились", "callback_data": f"grw:{dept}:{u}:deal"},
             {"text": "🙅 Отказ / молчат", "callback_data": f"grw:{dept}:{u}:no"}]]


STATUS_TEXT = {"sent": "✉️ Написали — ждём ответа", "skip": "🚫 Не подходит",
               "deal": "🤝 Договорились", "no": "🙅 Отказ / молчат"}


def send_cards(admin, dept, cfg, s, cards, want):
    g = s["growth"]
    contacts, msg_map = g["contacts"], g.setdefault("msg_map", {})
    tg.send(admin, f"🌱 <b>Агент роста · {cfg['name']}</b>\nНашёл каналов: {len(cards)} из {want}.\n"
                   f"1) «Открыть канал» → контакт админа. 2) «Текст RU/UZ» копирует готовое сообщение. "
                   f"3) Отправьте сами → «Написал».\n"
                   f"💬 Когда админ ответит — перешлите или вставьте его ответ <b>ответом (reply) на карточку</b>, "
                   f"и я подготовлю, что ему написать.\n"
                   f"⏰ <b>Дедлайн отправки: {fmt(_deadline(time.time()))}</b> — напомню, если не успеете.",
           preview=False)
    for c in cards:
        try:
            c["invite"] = invites.create(cfg, s, f"PR {c['username']}")
        except Exception as e:  # нет права «Приглашать пользователей» — карточка всё равно уйдёт
            print(f"[warn] ссылка для партнёра: {e}")
        text = (f"🤝 <b>{tg.esc(c['title'])}</b> · @{c['username']}\n"
                f"👥 {c['members']:,} подписчиков".replace(",", " ") +
                f"\n💡 {tg.esc(c['why'])}\n📮 {tg.esc(c['contact'])}\n\n"
                f"🇷🇺 <i>{tg.esc(c['pitch_ru'])}</i>\n\n🇺🇿 <i>{tg.esc(c['pitch_uz'])}</i>")
        msg = tg.send(admin, text, card_buttons(dept, c), preview=False)
        contacts[c["username"]] = {"title": c["title"], "members": c["members"], "status": "new",
                                   "why": c["why"], "pitch": c["pitch_ru"], "invite": c.get("invite"),
                                   "created": time.time(), "msg_id": msg["message_id"], "dialog": []}
        msg_map[str(msg["message_id"])] = c["username"]
    st.event(s, "growth", f"нашёл каналов для взаимопиара: {len(cards)}")


def on_button(admin, cb, dept, username, action, s):
    contact = s.setdefault("growth", {}).setdefault("contacts", {}).get(username)
    if not contact:
        tg.answer(cb["id"], "Карточка устарела")
        return
    contact["status"], contact["updated"] = action, time.time()
    msg_id = cb["message"]["message_id"]
    if action == "sent":
        tg.set_buttons(admin, msg_id, after_sent(dept, username))
    else:
        tg.set_buttons(admin, msg_id, [[{"text": STATUS_TEXT[action], "callback_data": "noop"}]])
    tg.answer(cb["id"], STATUS_TEXT[action])
    st.event(s, "growth", f"@{username}: {STATUS_TEXT[action]}")


def _deadline(ts):
    """Дедлайн для «отправить»: сегодня 19:00 по Ташкенту, а если уже позже — завтра 19:00."""
    local = time.gmtime(ts + st.TZ_OFFSET)
    end = ts - (local.tm_hour * 3600 + local.tm_min * 60 + local.tm_sec) + 19 * 3600
    return end if end - ts > 3 * 3600 else end + 86400


def fmt(ts):
    return time.strftime("%d.%m %H:%M", time.gmtime(ts + st.TZ_OFFSET))


def nudge(chat, cfg, s, extra=()):
    """Ежедневный пинок владельцу: что по росту не сделано и к какому сроку.
    extra — дополнительные строки (цели аналитика и т.п.)."""
    g = s.setdefault("growth", {})
    now = time.time()
    contacts = g.get("contacts", {})
    todo = [(u, c) for u, c in contacts.items() if c.get("status") == "new"]
    waiting = [(u, c) for u, c in contacts.items()
               if c.get("status") == "sent" and now - c.get("updated", c.get("created", now)) > 3 * 86400]
    deals = sum(c.get("status") == "deal" for c in contacts.values())
    lines = [f"⏰ <b>Задачи по росту · {cfg['name']}</b>"]
    if todo:
        dl = _deadline(now)
        lines.append(f"\n📤 Не отправлено карточек: <b>{len(todo)}</b> — дедлайн <b>{fmt(dl)}</b>.\n"
                     "Откройте канал → скопируйте текст → отправьте → нажмите «✅ Написал»:")
        lines += [f"• @{u} · {c.get('members', 0):,}".replace(",", " ") for u, c in todo[:10]]
        for _, c in todo:
            c.setdefault("deadline", dl)
    if waiting:
        lines.append(f"\n🔁 Молчат больше 3 дней: {len(waiting)} — напишите короткое напоминание "
                     "или отметьте «🙅 Отказ / молчат» (сегодня):")
        lines += [f"• @{u}" for u, _ in waiting[:10]]
    lines.append(f"\n🤝 Договорённостей всего: <b>{deals}</b>. Цель — 3 в неделю.")
    lines += list(extra)
    if not todo and not waiting:
        lines.append("\nПо карточкам всё сделано 👍 Новые пришлю по расписанию или по /growth.")
    tg.send(chat, "\n".join(lines), preview=False)
    g["nudge_day"] = st.today()
    st.event(s, "growth", f"напомнил о задачах: не отправлено {len(todo)}, молчат {len(waiting)}")


def contact_for_message(s, msg_id):
    g = s.get("growth", {})
    if str(msg_id) in g.get("msg_map", {}):
        return g["msg_map"][str(msg_id)]
    return next((u for u, c in g.get("contacts", {}).items() if c.get("msg_id") == msg_id), None)


def on_reply(admin, dept, cfg, s, username, text, cost):
    """Владелец прислал ответ партнёра — готовим ответ и следующий шаг."""
    g = s["growth"]
    contact = g["contacts"][username]
    contact.setdefault("dialog", []).append({"ts": time.time(), "who": "partner", "text": text[:1500]})
    if contact["status"] in ("new", "skip"):
        contact["status"] = "sent"
    history = "\n".join(f"{'Партнёр' if m['who'] == 'partner' else 'Мы'}: {m['text']}"
                        for m in contact["dialog"][-10:])
    r = llm.ask_json(
        cfg["growth"].get("model", "claude-haiku-5-5"),
        REPLY_SYSTEM.replace("{channel}", cfg["channel"].lstrip("@")).replace("{niche}", cfg["growth"]["niche"]),
        f"Канал партнёра: {contact['title']} (@{username}), {contact.get('members')} подписчиков.\n"
        f"Почему он нам подходит: {contact.get('why', '')}\n"
        f"Наше первое сообщение: {contact.get('pitch', '')}\n\nПереписка:\n{history}",
        REPLY_SCHEMA, cost, max_tokens=2000)
    contact["dialog"].append({"ts": time.time(), "who": "we", "text": r["reply"]})
    contact["status"], contact["updated"] = r["status"], time.time()
    msg = tg.send(admin,
                  f"🌱 <b>Переписка с @{username}</b>\n🧠 {tg.esc(r['analysis'])}\n\n"
                  f"✍️ Предлагаю ответить:\n<i>{tg.esc(r['reply'])}</i>\n\n"
                  f"➡️ {tg.esc(r['next_step'])}\n"
                  f"Статус: {STATUS_TEXT.get(r['status'], r['status'])}\n"
                  f"<i>Следующий ответ партнёра — ответом (reply) на это сообщение.</i>",
                  [[{"text": "📋 Скопировать ответ", "copy_text": {"text": r["reply"][:256]}},
                    {"text": "📢 Открыть канал", "url": f"https://t.me/{username}"}],
                   [{"text": "🤝 Договорились", "callback_data": f"grw:{dept}:{username}:deal"},
                    {"text": "🙅 Отказ", "callback_data": f"grw:{dept}:{username}:no"}]],
                  preview=False)
    g.setdefault("msg_map", {})[str(msg["message_id"])] = username
    st.event(s, "growth", f"подготовил ответ партнёру @{username}")
