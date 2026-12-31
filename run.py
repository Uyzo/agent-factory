"""Фабрика агентов: точка входа.

  python run.py                      # обработать кнопки + собрать новости, если подошло время
  python run.py --force              # собрать новости прямо сейчас
  python run.py --dry-run news_uz    # только проверить источники, без ИИ и Telegram
"""
import argparse
import importlib
import os
import re
import time

import requests
import yaml

from factory import analyst, crosspost, growth, hosting, igselect, images, instagram, invites, llm, metrics, office
from factory import state as st
from factory import telegram as tg
try:  # 🎬 Студия сериалов; её поломка не должна останавливать новости
    from departments.series_ai import studio
except Exception as _e:
    print(f"[error] студия сериалов не загрузилась: {_e}")
    studio = None

_get = requests.get


def _get_with_retry(*args, **kwargs):
    """Сеть иногда рвёт соединение — GET-запросы (чтение сайтов, t.me, погода) повторяем до 3 раз."""
    for attempt in range(3):
        try:
            return _get(*args, **kwargs)
        except (requests.ConnectionError, requests.Timeout):
            if attempt == 2:
                raise
            time.sleep(3 * (attempt + 1))


requests.get = _get_with_retry

DEPARTMENTS = ["news_uz"]
ADMIN = os.environ.get("ADMIN_CHAT_ID", "").strip()
FORCED = {}  # агенты, вызванные командой боту: {"growth": N, "report": True, "daily": True}

HELP = ("🏭 <b>Фабрика агентов</b>\n"
        "/agents — поговорить с любым сотрудником офиса (просто пишите ему)\n"
        "/stats — расходы и черновики\n"
        "/report — недельный отчёт аналитика, /day — итог дня сейчас\n"
        "/rubric — пост рубрики (например, «Авиация») прямо сейчас\n"
        "/morning, /evening, /weekend, /deals — утренняя сводка, дайджест дня, «Выходные», «Скидки недели» сейчас\n"
        "/holiday, /recipe, /humor — праздник дня, рецепт, минутка юмора сейчас\n"
        "/welcome — приветственный пост (после публикации закрепится)\n"
        "/reel — пробный ролик для Instagram из последнего поста (только посмотреть)\n"
        "/link имя — пригласительная ссылка для источника (instagram, партнёр, чат, реклама)\n"
        "/links — какие источники приводят подписчиков и кто остаётся\n"
        "/queue — очередь публикаций (посты выходят не чаще раза в 45 минут)\n"
        "/hub — (в группе с темами) сделать её редакцией: черновики, вышедшие, агенты — по темам\n"
        "/studio — (в другой группе с темами) сделать её «🎬 Студией сериалов»; /series — идеи сериалов\n"
        "Ответ на черновик: /img описание — перерисовать картинку\n"
        "Ответ (reply) на черновик текстом или фото — заменю пост.\n"
        "Ответ (reply) на карточку партнёра его сообщением — подготовлю, что ответить.")


# ---------- Редакция: группа с темами (вместо одной переписки) ----------
# Настраивается командой /hub в группе с включёнными темами; хранится в state/_bot.json.
HUB = {}
TOPICS = [  # ключ, название темы, цвет значка (из палитры Telegram)
    ("queue", "📝 На проверку", 0xFFD67E), ("done", "✅ Вышло", 0x8EEE98),
    ("rejected", "❌ Отклонено", 0xFF93B2), ("manager", "🧑‍💼 Руководитель", 0x6FB9F0),
    ("writer", "✍️ Автор и художник", 0xCB86DB), ("analyst", "📈 Аналитик", 0x6FB9F0),
    ("growth", "🌱 Рост", 0x8EEE98), ("errors", "⚠️ Ошибки", 0xFB6F5F),
]
TOPIC_INTRO = {
    "queue": "Сюда приходят черновики. Решили — пост уезжает в «✅ Вышло» или «❌ Отклонено», "
             "здесь остаётся только то, что ждёт решения.\nОтветьте (reply) на черновик текстом или фото — "
             "заменю; /img описание — перерисую картинку.",
    "done": "Опубликованные посты (и кнопка «📸 Ещё и в Instagram», если он не ушёл автоматически).",
    "rejected": "Отклонённые посты — коротко, для истории.",
    "manager": "Руководитель офиса: общие вопросы и команды (/stats, /morning, /rubric, /agents — "
               "поговорить с любым сотрудником).",
    "writer": "Автор и художник: обсуждайте стиль постов и картинок.",
    "analyst": "Аналитик: итоги дня и недели. Спрашивайте про цифры (/day, /report).",
    "growth": "Агент роста: карточки каналов для взаимопиара (/growth). Ответ партнёра — reply на карточку.",
    "errors": "Сюда фабрика сообщает о сбоях.",
}
AGENT_TOPIC = {"writer": "writer", "analyst": "analyst", "growth": "growth"}  # тема → кто отвечает


def room(key):
    """Куда писать: тема группы-редакции или (если её нет) личка владельца."""
    t = HUB.get("topics", {}).get(key)
    return f"{HUB['chat']}:{t}" if t else ADMIN


def chan(cfg):
    """Канал по числовому id (не ломается при смене @username), иначе по @username."""
    return cfg.get("channel_id") or cfg["channel"]


def dchat(draft):
    return draft.get("admin_chat") or ADMIN


def setup_hub(bot, states, cfgs, msg):
    chat = msg["chat"]
    if not chat.get("is_forum"):
        tg.send(chat["id"], "Включите в настройках группы «Темы» (Topics) и пришлите /hub ещё раз.")
        return
    reset = "reset" in (msg.get("text") or "").lower()
    if reset:  # удаляем все темы группы (id тем — это id сообщений, перебираем подряд)
        tg.send(chat["id"], "🧹 Удаляю все темы — около минуты…")
        for tid in range(2, msg["message_id"]):
            try:
                tg.call("deleteForumTopic", chat_id=chat["id"], message_thread_id=tid)
            except Exception:
                pass
            time.sleep(0.3)
        HUB.clear()
    same = HUB.get("chat") == str(chat["id"])
    if same and all(k in HUB.get("topics", {}) for k, _, _ in TOPICS):
        tg.send(chat["id"], "✅ Редакция уже настроена — темы на месте. Чтобы удалить все темы и создать заново: /hub reset")
        return
    topics = dict(HUB.get("topics", {})) if same else {}
    for key, name, color in TOPICS:
        if key not in topics:
            try:
                topics[key] = tg.call("createForumTopic", chat_id=chat["id"], name=name,
                                      icon_color=color)["message_thread_id"]
            except RuntimeError as e:
                tg.send(chat["id"], f"Не смог создать тему «{name}»: {tg.esc(str(e)[:200])}\n"
                                    f"Сделайте бота администратором с правом «Управление темами» и пришлите /hub.")
                return
            bot["hub"] = {"chat": str(chat["id"]), "topics": dict(topics)}
            st.save("_bot", bot)  # сохраняем сразу: повторный /hub не создаст дубли
            tg.send(f"{chat['id']}:{topics[key]}", f"<b>{name}</b>\n{TOPIC_INTRO[key]}")
    HUB.clear()
    HUB.update(chat=str(chat["id"]), topics=topics)
    bot["hub"] = dict(HUB)
    # черновики, ждущие решения, переносим в «На проверку»
    moved = 0
    for d, s in states.items():
        for draft in s.get("drafts", {}).values():
            if draft["status"] == "pending" and dchat(draft) != room("queue"):
                tg.set_buttons(dchat(draft), draft.get("admin_msg_id"), status_button("➡️ Перенесено в редакцию"))
                send_draft(d, cfgs[d], draft)
                moved += 1
    tg.send(room("manager"), f"🏢 Редакция готова. Перенёс в «📝 На проверку» черновиков: {moved}.\n"
                             f"В личке бота теперь тихо — всё здесь, по темам.")


def archive(dept, cfg, draft, where):
    """Убираем решённый пост из «На проверку» и кладём в «Вышло»/«Отклонено»."""
    old_chat = dchat(draft)
    if not HUB or old_chat == room(where):
        return False
    tg.delete(old_chat, draft["admin_msg_id"])
    if draft.get("admin_photo_msg"):
        tg.delete(old_chat, draft.pop("admin_photo_msg"))
    if where == "rejected":
        mid = tg.send(room(where), f"❌ <b>{tg.esc(draft.get('title', ''))}</b>\n"
                                   f"<a href=\"{tg.esc(draft.get('link', '#'))}\">источник</a>",
                      preview=False)["message_id"]
    else:
        ig = draft.get("ig", {}).get("link")
        rows = (status_button("✅ Опубликовано") + [[{"text": "📸 В Instagram — открыть", "url": ig}]]
                if ig else published_buttons(dept, cfg, draft))
        meta = {}
        mid, _ = tg.send_post(room(where), draft["text"], draft.get("photo"), rows, meta)
        if meta.get("photo_msg"):
            draft["admin_photo_msg"] = meta["photo_msg"]
    draft["admin_msg_id"], draft["admin_chat"] = mid, room(where)
    return True


def load_cfg(dept):
    with open(f"departments/{dept}/config.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def buttons(dept, draft_id):
    return [[{"text": "✅ Опубликовать", "callback_data": f"pub:{dept}:{draft_id}"},
             {"text": "❌ Отклонить", "callback_data": f"rej:{dept}:{draft_id}"}]]


def status_button(text):
    return [[{"text": text, "callback_data": "noop"}]]


def published_buttons(dept, cfg, draft):
    """После публикации в Telegram — кнопка «в Instagram», если он подключён и есть картинка."""
    rows = status_button("✅ Опубликовано")
    if instagram.available(cfg) and draft.get("photo") and not draft.get("ig"):
        rows.append([{"text": "📸 Ещё и в Instagram", "callback_data": f"ig:{dept}:{draft['id']}"}])
    return rows


def send_draft(dept, cfg, draft):
    rubric = f" · рубрика «{draft['rubric']}»" if draft.get("rubric") else ""
    note = f"\n\n<i>📝 {cfg['name']} · важность {draft['score']}/10{rubric} · " \
           f"ответьте текстом или фото, чтобы заменить</i>"
    photo = draft.pop("image", None) or draft.get("photo")  # bytes не храним в state
    meta = {}
    for attempt in range(3):
        try:
            msg_id, file_id = tg.send_post(room("queue"), draft["text"] + note, photo, buttons(dept, draft["id"]), meta)
            break
        except requests.ConnectionError:  # Telegram иногда рвёт связь: в редакцию повторяем (в канал — никогда)
            if attempt == 2:
                raise
            time.sleep(4 * (attempt + 1))
    draft["admin_msg_id"], draft["photo"], draft["admin_chat"] = msg_id, file_id, room("queue")
    draft.pop("admin_photo_msg", None)
    if meta.get("photo_msg"):
        draft["admin_photo_msg"] = meta["photo_msg"]


def publish(dept, cfg, s, draft):
    """Пост в канал одним сообщением: длинный текст + картинка над ним (по ссылке)."""
    text, photo = draft["text"], draft.get("photo") or draft.get("image")
    msg_id = None
    if photo and len(text) > tg.CAPTION_LIMIT:
        url = hosting.publish_image(photo)
        if url:
            msg_id = tg.send(chan(cfg), text, image_url=url)["message_id"]
    if msg_id is None:  # короткий текст — фото с подписью; или запасной вариант
        msg_id, file_id = tg.send_post(chan(cfg), text, photo)
        draft["photo"] = draft.get("photo") or file_id
    draft.pop("image", None)
    draft["status"], draft["published"], draft["channel_msg_id"] = "published", time.time(), msg_id
    posts = s.setdefault("posts", [])
    posts.append({"id": draft["id"], "title": draft.get("title", ""), "ts": time.time(),
                  "msg_id": msg_id, "rubric": draft.get("rubric"), "score": draft.get("score"),
                  "topic": draft.get("topic")})
    del posts[:-500]
    if draft.get("pin") and msg_id:  # приветственный пост — закрепляем
        try:
            tg.call("pinChatMessage", chat_id=chan(cfg), message_id=msg_id, disable_notification=True)
        except Exception as e:
            tg.send(room("errors"), f"📌 Не смог закрепить (дайте боту право «Закреплять сообщения»): {tg.esc(str(e)[:200])}")
    st.bump(s, "published")
    st.event(s, "publisher", f"опубликовал: {draft.get('title', '')}")
    try:
        community_tip(cfg, s, draft, msg_id)
    except Exception as e:
        print(f"[warn] подсказка для чатов: {e}")
    auto_instagram(cfg, s, draft, draft.get("photo") or photo)


def hhmm(ts):
    return time.strftime("%H:%M", time.gmtime(ts + st.TZ_OFFSET))


def next_slot(cfg, s):
    """Ближайшее время публикации: не раньше чем через gap после прошлого поста и последнего в очереди;
    в тихие часы — переносим на утро."""
    gap = cfg.get("queue", {}).get("gap_minutes", 45) * 60
    last_pub = max([p["ts"] for p in s.get("posts", [])] or [0])
    planned = [d["publish_at"] for d in s.get("drafts", {}).values() if d["status"] == "queued"]
    t = max([time.time(), last_pub + gap] + [x + gap for x in planned])
    q = cfg.get("schedule", {}).get("quiet_hours")
    h = st.local_hour(t)
    if q and (h >= q[0] or h < q[1]):
        local = time.gmtime(t + st.TZ_OFFSET)
        day_start = t - (local.tm_hour * 3600 + local.tm_min * 60 + local.tm_sec)
        t = day_start + q[1] * 3600 + (86400 if h >= q[0] else 0)
    return t


def queued_buttons(dept, draft):
    return [[{"text": f"🕒 В очереди · выйдет в {hhmm(draft['publish_at'])}", "callback_data": "noop"}],
            [{"text": "⚡ Опубликовать сейчас", "callback_data": f"now:{dept}:{draft['id']}"},
             {"text": "↩️ Убрать из очереди", "callback_data": f"unq:{dept}:{draft['id']}"}]]


def enqueue(dept, cfg, s, draft):
    """Ставит одобренный пост в очередь, если прошлый вышел меньше gap назад. False — публикуем сразу.
    Посты подряд в одну минуту Telegram показывает одним уведомлением, и часть из них теряется."""
    q = cfg.get("queue", {})
    if not q.get("enabled") or draft.get("pin") or draft.get("score", 0) >= q.get("urgent_score", 10):
        return False
    t = next_slot(cfg, s)
    if t - time.time() < 120:
        return False
    draft["status"], draft["publish_at"] = "queued", t
    st.event(s, "publisher", f"поставил в очередь на {hhmm(t)}: {draft.get('title', '')}")
    return True


def publish_and_file(dept, cfg, s, draft):
    """Публикация + перенос карточки в «Вышло» (или кнопки «Опубликовано»)."""
    publish(dept, cfg, s, draft)
    if not archive(dept, cfg, draft, "done") and not draft.get("ig"):
        tg.set_buttons(dchat(draft), draft["admin_msg_id"], published_buttons(dept, cfg, draft))


def publish_due(dept, cfg, s):
    """Каждый запуск: выпускаем из очереди один пост, время которого подошло (так сохраняется интервал)."""
    due = sorted((d for d in s.get("drafts", {}).values()
                  if d["status"] == "queued" and d.get("publish_at", 0) <= time.time()),
                 key=lambda d: d["publish_at"])
    if due:
        publish_and_file(dept, cfg, s, due[0])


def expire_stale(cfg, s):
    """Черновики, которые долго ждут решения, — уже не новости: закрываем и убираем из «На проверку»."""
    ttl = cfg.get("draft_ttl_hours")
    if not ttl:
        return
    n = 0
    for draft in s.get("drafts", {}).values():
        hours = (cfg.get("rubric_ttl_hours") or {}).get(draft.get("rubric"), ttl)  # подборки живут дольше новости
        if draft["status"] != "pending" or time.time() - draft.get("created", time.time()) < hours * 3600:
            continue
        draft["status"] = "expired"
        n += 1
        if not (HUB and draft.get("admin_msg_id") and tg.delete(dchat(draft), draft["admin_msg_id"])):
            tg.set_buttons(dchat(draft), draft.get("admin_msg_id"), status_button("⌛ Устарело"))
        if draft.get("admin_photo_msg"):
            tg.delete(dchat(draft), draft.pop("admin_photo_msg"))
    if n:
        st.bump(s, "expired", n)
        st.event(s, "publisher", f"закрыл устаревших черновиков (старше {ttl} ч): {n}")


def goal_lines(cfg, s):
    g = analyst.goal_status(cfg, s)
    if not g.get("subscribers_target"):
        return []
    today = st.day(s)
    return [f"\n📈 Подписчиков {g['subscribers_now']} из {g['subscribers_target']} "
            f"(осталось {g.get('days_left', '?')} дн.) — нужно <b>+{g.get('need_per_day', '?')} в день</b>, "
            f"сегодня пришло +{today.get('joined', 0)}."]


def community_tip(cfg, s, draft, msg_id):
    """Полезный пост (отключения, цены, дороги…) — просим переслать его в районные чаты, со сроком."""
    c = cfg.get("community", {})
    text = f"{draft.get('title', '')} {draft.get('text', '')}".lower()
    if not (c.get("enabled") and msg_id and not draft.get("pin")) or draft.get("rubric") in ("Вечер", "Приветствие", "Минутка юмора", "Рецепт", "Праздник дня"):
        return
    if draft.get("score", 0) < c.get("min_score", 8) and not any(k in text for k in c.get("keywords", [])):
        return
    if st.day(s).get("community_tips", 0) >= c.get("max_per_day", 2):
        return
    link = f"https://t.me/{cfg['channel'].lstrip('@')}/{msg_id}"
    until = time.strftime("%H:%M", time.gmtime(time.time() + 2 * 3600 + st.TZ_OFFSET))
    chats = c.get("chats", [])
    where = ("\nВаши чаты: " + ", ".join(tg.esc(x) for x in chats)) if chats else \
            "\nСписок ваших чатов можно вписать в config.yaml → community.chats, буду подсказывать, куда именно."
    tg.send(room("growth"),
            f"📣 <b>Полезно для местных чатов</b> — перешлите до <b>{until}</b> в 1–2 районных чата "
            f"(пока новость свежая). Пересылайте сам пост, не ссылку — так видно название канала.{where}\n\n"
            f"«{tg.esc(draft.get('title', ''))}»",
            [[{"text": "↗️ Открыть пост", "url": link}]], preview=False)
    st.bump(s, "community_tips")
    st.event(s, "growth", f"предложил переслать в чаты: {draft.get('title', '')}")


def auto_instagram(cfg, s, draft, photo):
    """Автопостинг: сразу после Telegram — в Instagram, если пост проходит отбор (factory/igselect.py)."""
    ig = cfg.get("instagram", {})
    if not (ig.get("auto") and instagram.available(cfg) and photo):
        return
    ok, why = igselect.decide(cfg, s, draft)
    igselect.stamp(draft, ok, why)
    if not ok:
        st.event(s, "publisher", f"в Instagram не беру: {why} — {draft.get('title', '')}"[:200])
        return
    draft["photo"] = draft.get("photo") or photo
    topic_ok = draft.get("topic") in (ig.get("trials") or {}).get("test_topics", []) or \
        draft.get("rubric") in igselect._cfg(cfg)[0]["priority_rubrics"]
    if instagram.take_as_test(cfg, s, draft, topic_ok):  # ролик дня: только 4 пробных варианта
        st.bump(s, "ig_posts")
        if draft.get("admin_msg_id"):
            tg.set_buttons(dchat(draft), draft["admin_msg_id"],
                           status_button("✅ Опубликовано · 🧪 Instagram: 4 пробных варианта в течение дня"))
        return
    ig_publish(cfg, s, draft, photo)


def ig_publish(cfg, s, draft, photo):
    try:
        link = instagram.publish(cfg, s, draft, photo)
        st.bump(s, "ig_posts")
        if draft.get("admin_msg_id"):
            tg.set_buttons(dchat(draft), draft["admin_msg_id"],
                           status_button("✅ Опубликовано") + [[{"text": "📸 В Instagram — открыть", "url": link}]]
                           if link else status_button("✅ Опубликовано · 📸 в Instagram"))
    except Exception as e:
        draft["ig_tried"] = True  # при доборе этот пост больше не пробуем
        report_error(s, RuntimeError(f"Instagram: {e}"))
        return
    for e in crosspost.publish(cfg, s, draft):  # тот же ролик — в Threads и YouTube Shorts
        report_error(s, e)


def instagram_extra(cfg, s):
    """Каждый запуск: добор до min_per_day к вечеру и один пробный Reels из очереди."""
    if not (cfg.get("instagram", {}).get("auto") and instagram.available(cfg)):
        return
    d = igselect.topup_candidate(cfg, s)
    if d:
        igselect.stamp(d, True, "добор до " + str(cfg["instagram"].get("min_per_day", 5)) + " в день")
        st.event(s, "publisher", f"добираю в Instagram: {d.get('title', '')}")
        ig_publish(cfg, s, d, d["photo"])
    instagram.process_trials(cfg, s)


def handle_updates(states, cfgs):
    """Кнопки, правки ответом, переписка с партнёрами, чат с агентами, команды."""
    bot = st.load("_bot")
    HUB.clear()
    HUB.update(bot.get("hub") or {})
    me = tg.call("getMe")
    batch = tg.updates(bot.get("offset", 0))
    print(f"[info] бот @{me['username']}: новых событий {len(batch)}, "
          f"ADMIN_CHAT_ID {'задан' if ADMIN else 'не задан'}")
    for upd in batch:
        bot["offset"] = upd["update_id"] + 1
        st.save("_bot", bot)  # сразу: даже если дальше упадём, это событие не обработаем дважды
        try:
            handle_update(upd, bot, states, cfgs)
        except Exception as e:  # одно сломанное событие не должно стопорить остальные
            print(f"[error] событие {upd['update_id']}: {e}")
            for chat in dict.fromkeys([room("errors"), ADMIN]):
                try:
                    tg.send(chat, f"⚠️ Не смог обработать действие: {tg.esc(redact(str(e))[:400])}")
                    break
                except Exception as e2:
                    print(f"[error] не смог сообщить об ошибке: {e2}")
        st.save("_bot", bot)


def handle_update(upd, bot, states, cfgs):
    if upd.get("chat_member"):
        metrics.on_chat_member(upd["chat_member"], states, cfgs)
        return
    if studio and studio.handles(upd):  # 🎬 Студия сериалов: своя группа, свои редакторы (EDITOR_IDS)
        studio.on_update(upd, ADMIN)
        return
    cb, msg = upd.get("callback_query"), upd.get("message")
    if msg and not ADMIN:
        # первичная настройка: подсказываем chat id
        tg.send(msg["chat"]["id"], f"Ваш chat id: <code>{msg['chat']['id']}</code>\n"
                                   f"Добавьте его в секрет ADMIN_CHAT_ID на GitHub.")
        return
    sender = str((cb or msg or {}).get("from", {}).get("id", ""))
    if sender != ADMIN:
        return  # чужим людям бот не подчиняется
    dept = DEPARTMENTS[0]  # пока один отдел; агенты и команды работают с ним
    m = (cb or {}).get("message") or msg or {}
    chat_id = str(m.get("chat", {}).get("id", ADMIN))
    thread = m.get("message_thread_id") if m.get("is_topic_message") else None
    here = f"{chat_id}:{thread}" if thread else chat_id  # отвечаем туда, откуда написали
    if msg and (msg.get("text") or "").lower().startswith("/hub") and chat_id != ADMIN:
        setup_hub(bot, states, cfgs, msg)
        return
    if chat_id not in (ADMIN, HUB.get("chat")):
        return  # посторонние группы игнорируем
    topic = {v: k for k, v in HUB.get("topics", {}).items()}.get(thread) if chat_id == HUB.get("chat") else None

    if cb:
        data = cb["data"]
        if data == "noop":
            tg.answer(cb["id"])
        elif data.startswith("grw:"):
            _, d, username, action = data.split(":")
            growth.on_button(here, cb, d, username, action, states[d])
        elif data.startswith("ig:"):
            _, d, draft_id = data.split(":")
            draft = states[d].get("drafts", {}).get(draft_id)
            if not draft or draft.get("ig"):
                tg.answer(cb["id"], "Уже в Instagram")
                return
            tg.answer(cb["id"], "Публикую в Instagram…")
            tg.set_buttons(dchat(draft), draft["admin_msg_id"], status_button("⏳ Публикую в Instagram…"))
            try:
                link = instagram.publish(cfgs[d], states[d], draft, draft["photo"])
                tg.set_buttons(dchat(draft), draft["admin_msg_id"],
                               status_button("✅ Опубликовано") + [[{"text": "📸 В Instagram — открыть", "url": link}]]
                               if link else status_button("✅ Опубликовано · 📸 в Instagram"))
                for err in crosspost.publish(cfgs[d], states[d], draft):  # и в Threads / YouTube Shorts
                    tg.send(here, f"🔁 Не ушло в Threads/YouTube: {tg.esc(redact(str(err))[:300])}")
            except Exception as e:
                tg.set_buttons(dchat(draft), draft["admin_msg_id"], published_buttons(d, cfgs[d], draft))
                tg.send(here, f"📸 Instagram не принял пост: {tg.esc(redact(str(e))[:300])}")
        elif data.startswith(("now:", "unq:")):
            action, d, draft_id = data.split(":")
            draft = states.get(d, {}).get("drafts", {}).get(draft_id)
            if not draft or draft["status"] != "queued":
                tg.answer(cb["id"], "Уже обработано")
            elif action == "now":
                tg.answer(cb["id"], "Публикую…")
                tg.set_buttons(dchat(draft), draft["admin_msg_id"], status_button("⏳ Публикую…"))
                publish_and_file(d, cfgs[d], states[d], draft)
            else:
                draft["status"] = "pending"
                draft.pop("publish_at", None)
                tg.set_buttons(dchat(draft), draft["admin_msg_id"], buttons(d, draft_id))
                tg.answer(cb["id"], "Вернул на проверку")
        elif data.startswith("ag:"):
            bot["agent"] = data[3:]
            face, name, role = office.AGENTS[bot["agent"]]
            tg.answer(cb["id"], name)
            tg.send(here, f"{face} <b>{name}</b> на связи — {role}.\nПишите вопрос или задачу.")
        else:
            action, d, draft_id = data.split(":")
            draft = states.get(d, {}).get("drafts", {}).get(draft_id)
            if not draft or draft["status"] != "pending":
                tg.answer(cb["id"], "Уже обработано")
            elif action == "pub" and enqueue(d, cfgs[d], states[d], draft):
                tg.answer(cb["id"], f"В очереди, выйдет в {hhmm(draft['publish_at'])}")
                tg.set_buttons(dchat(draft), draft["admin_msg_id"], queued_buttons(d, draft))
            elif action == "pub":
                tg.answer(cb["id"], "Публикую…")
                tg.set_buttons(dchat(draft), draft["admin_msg_id"], status_button("⏳ Публикую…"))
                publish_and_file(d, cfgs[d], states[d], draft)
            else:
                draft["status"] = "rejected"
                st.bump(states[d], "rejected")
                st.event(states[d], "publisher", f"отклонено: {draft.get('title', '')}")
                if not archive(d, cfgs[d], draft, "rejected"):
                    tg.set_buttons(dchat(draft), draft["admin_msg_id"], status_button("❌ Отклонено"))
                tg.answer(cb["id"], "Отклонено")
        return

    if not msg:
        return
    text = msg.get("text") or msg.get("caption") or ""

    replied = (msg.get("reply_to_message") or {}).get("message_id")
    if replied and replied != thread:  # в теме любое сообщение — «ответ» на её начало; это не reply
        for d, s in states.items():
            for draft in s.get("drafts", {}).values():
                if (draft.get("admin_msg_id") != replied or draft["status"] != "pending"
                        or dchat(draft).split(":")[0] != chat_id):
                    continue
                if text.lower().startswith(("/img", "/pic")):  # перерисовать картинку по описанию
                    wish = text.split(maxsplit=1)[1] if len(text.split()) > 1 else "точнее по смыслу поста"
                    tg.send(here, "🎨 Художник перерисовывает — 1–2 минуты.")
                    prompt = llm.ask_json("claude-haiku-5-5",
                        "Write one English prompt for an image generator: a realistic editorial illustration "
                        "for this news post, following the editor's wish exactly. Concrete objects, no text.",
                        f"Wish: {wish}\n\nPost:\n{draft['text'][:1500]}",
                        {"type": "object", "properties": {"prompt": {"type": "string"}},
                         "required": ["prompt"], "additionalProperties": False},
                        st.month_cost(s))["prompt"]
                    img = images.make(prompt, cfgs[d].get("images", {}), *draft.get("cover", []))
                    if not img:
                        tg.send(here, "⚠️ Картинка не получилась — попробуйте ещё раз или пришлите своё фото.")
                        return
                    draft["image"], draft["photo"] = img, None
                    st.event(s, "artist", f"перерисовал: {wish[:60]}")
                elif msg.get("photo"):  # прислали свою картинку
                    draft["photo"] = msg["photo"][-1]["file_id"]
                    if msg.get("caption"):
                        draft["text"] = tg.esc(msg["caption"])
                elif msg.get("text"):
                    draft["text"] = tg.esc(msg["text"])
                if not (HUB and tg.delete(chat_id, replied)):
                    tg.set_buttons(chat_id, replied, status_button("✏️ Заменено — новая версия ниже"))
                if draft.get("admin_photo_msg"):
                    tg.delete(chat_id, draft["admin_photo_msg"])
                send_draft(d, cfgs[d], draft)
                return
            username = growth.contact_for_message(s, replied)
            if username and text:
                growth.on_reply(here, d, cfgs[d], s, username, text, st.month_cost(s))
                return
        # ответ на другое сообщение — считаем обычным вопросом агенту

    cmd = text.split()[0].split("@")[0].lower() if text.startswith("/") else ""
    if cmd == "/stats":
        lines = ["📊 <b>Фабрика агентов</b>"]
        for d, s in states.items():
            c = st.month_cost(s)
            dr = list(s.get("drafts", {}).values())
            lines.append(f"\n<b>{cfgs[d]['name']}</b>: расход за месяц ${c.get('usd', 0):.3f} "
                         f"({c.get('calls', 0)} запросов к ИИ)\n"
                         f"ждут одобрения: {sum(x['status'] == 'pending' for x in dr)}, "
                         f"опубликовано за 7 дней: {sum(x['status'] == 'published' for x in dr)}")
        tg.send(here, "\n".join(lines))
    elif (cmd in ("/growth", "/tasks") or (cmd == "/start" and text.endswith("growth"))) \
            and not cfgs[dept].get("growth", {}).get("enabled"):
        tg.send(here, "🌱 Взаимопиар выключен 31.12. Включить снова: config.yaml → growth.enabled: true.")
    elif cmd == "/growth" or (cmd == "/start" and text.endswith("growth")):
        n = re.search(r"\d+", text)
        FORCED["growth"] = max(1, min(20, int(n.group()) if n else cfgs[dept]["growth"].get("per_request", 5)))
        tg.send(here, f"🌱 Ищу {FORCED['growth']} каналов для взаимопиара — пришлю через 2–5 минут.")
    elif cmd in ("/morning", "/evening", "/weekend", "/deals", "/welcome", "/holiday", "/recipe", "/humor"):
        FORCED.setdefault("specials", []).append(cmd[1:])
        tg.send(here, "🗂 Готовлю — черновик придёт через 1–3 минуты.")
    elif cmd == "/rubric":
        FORCED["rubric"] = True
        tg.send(here, "🗂 Готовлю пост рубрики — пришлю черновик через 1–3 минуты.")
    elif cmd == "/reel":
        FORCED["reelpreview"] = True
        tg.send(here, "🎬 Собираю пробный ролик из последнего поста — пришлю в «Руководитель» через 2–3 минуты (в Instagram не уходит).")
    elif cmd == "/tasks":
        FORCED["tasks"] = True
        tg.send(here, "⏰ Собираю задачи — пришлю в тему «🌱 Рост» через минуту.")
    elif cmd == "/link":
        name = text.split(maxsplit=1)[1] if len(text.split()) > 1 else ""
        if not name:
            tg.send(here, "Напишите имя источника: <code>/link instagram</code>, <code>/link чат Юнусабад</code>, "
                          "<code>/link реклама Tashkent_Land</code>. У каждого источника — своя ссылка.")
            return
        try:
            url = invites.create(cfgs[dept], states[dept], name)
            tg.send(here, f"🔗 Ссылка «{tg.esc(invites.clean_name(name))}»:\n<code>{url}</code>\n\n"
                          f"Ставьте её вместо @канала там, где размещаетесь. Кто придёт по ней — видно в /links и в пульте.",
                    preview=False)
        except RuntimeError as e:
            tg.send(here, f"Не смог создать ссылку — дайте боту в канале право «Приглашать пользователей». "
                          f"({tg.esc(redact(str(e))[:200])})")
    elif cmd == "/links":
        rows = invites.summary(states[dept])
        lines = ["🔗 <b>Откуда приходят подписчики</b> (пришло / ушло / осталось)"]
        lines += [f"• {tg.esc(r['source'])}: +{r['joined']} / −{r['left']} / <b>{r['stayed']}</b>" for r in rows] or ["пока пусто"]
        links = states[dept].get("invites", {})
        if links:
            lines.append("\nСсылки: " + ", ".join(tg.esc(k) for k in links))
        tg.send(here, "\n".join(lines), preview=False)
    elif cmd == "/queue":
        q = sorted((d for d in states[dept].get("drafts", {}).values() if d["status"] == "queued"),
                   key=lambda d: d["publish_at"])
        tg.send(here, "🕒 <b>Очередь публикаций</b>\n" + ("\n".join(
            f"• {hhmm(d['publish_at'])} — {tg.esc(d.get('title', ''))}" for d in q) or "пусто"))
    elif cmd in ("/report", "/day"):
        FORCED[cmd[1:]] = True
        tg.send(here, "📈 Готовлю отчёт — 1–2 минуты.")
    elif cmd == "/agents" or (cmd == "/start" and "ag_" in text):
        m = re.search(r"ag_(\w+)", text)
        if m and m.group(1) in office.AGENTS:
            bot["agent"] = m.group(1)
            face, name, role = office.AGENTS[bot["agent"]]
            tg.send(here, f"{face} <b>{name}</b> на связи — {role}.\nПишите вопрос или задачу.")
        else:
            tg.send(here, "С кем поговорить?", office.picker())
    elif cmd in ("/start", "/help"):
        tg.send(here, HELP)
    elif text and not cmd:
        agent = AGENT_TOPIC.get(topic) or bot.get("agent", "manager")
        office.chat(here, bot, agent, text, cfgs[dept], states[dept],
                    st.month_cost(states[dept]))


def reel_preview(cfg, s):
    """Собирает ролик v3 из последнего опубликованного поста и шлёт его в «Руководитель» (не в Instagram)."""
    s["reel_preview"] = 8  # один раз на версию, даже если не вышло — без бесконечных повторов
    skip = cfg["instagram"].get("skip_rubrics", [])  # берём пост, который реально ушёл бы в Instagram
    d = max((x for x in s.get("drafts", {}).values() if x.get("status") == "published" and x.get("photo")
             and x.get("rubric") not in skip and not x.get("pin")),
            key=lambda x: x.get("published", 0), default=None)
    if not d:
        return
    from factory import reels
    prompt = d.get("image_prompt") or f"Photorealistic news illustration about: {d.get('title', '')}, Uzbekistan"
    try:
        video = reels.make(hosting._bytes(d["photo"]), prompt, **instagram.variant_args(cfg, d))
        m = reels.LAST
        tg.send_video(room("manager"), video,
                      f"🎬 Пробный ролик для Instagram (не опубликован): {tg.esc(d.get('title', ''))}\n"
                      f"🔊 Голос: {tg.esc(str(m.get('voice', 'выключен')))}\n🗣 Диктор читает: {tg.esc(str(m.get('said', ''))[:300])}\n🎵 Музыка: {tg.esc(str(m.get('music')))}\n"
                      f"🖼 Кадры: {tg.esc(str(m.get('shots')))}\n💬 Субтитры: {tg.esc(str(m.get('captions', 'по фразам')))}\n<i>Звук в Telegram включается нажатием на видео.</i>")
    except Exception as e:
        tg.send(room("errors"), tg.esc(redact(f"Пробный ролик v3 не собрался: {e}"))[:500])


def run_agents(dept, cfg, s):
    """Агент роста (раз в неделю / /growth), недельный отчёт (/report) и итог дня (вечером / /day)."""
    cost = st.month_cost(s)
    jobs = []
    if HUB and ("reelpreview" in FORCED or s.get("reel_preview") != 8):  # пробный ролик v3 — только в редакцию
        jobs.append(("publisher", lambda: reel_preview(cfg, s)))
    g = cfg.get("growth", {})
    if g.get("enabled"):
        due = time.time() - s.setdefault("growth", {}).get("last_run", 0) >= g.get("every_days", 7) * 86400
        waiting = sum(c.get("status") == "new" for c in s["growth"].get("contacts", {}).values())
        if "growth" in FORCED or (due and waiting < g.get("max_unsent", 5)):
            jobs.append(("growth", lambda: run_growth(dept, cfg, s, cost, FORCED.get("growth") or g.get("per_week", 10))))
    if g.get("enabled") and ("tasks" in FORCED or (
            st.local_hour() >= g.get("nudge_hour", 11) and s["growth"].get("nudge_day") != st.today())):
        jobs.append(("growth", lambda: growth.nudge(room("growth"), cfg, s, goal_lines(cfg, s))))
    for r in cfg.get("reminders", []):  # разовые напоминания из config.yaml (время — Ташкент)
        sent = s.setdefault("reminders_sent", [])
        at = time.mktime(time.strptime(r["at"], "%Y-%m-%d %H:%M")) - time.timezone - st.TZ_OFFSET
        if r["id"] not in sent and time.time() >= at:
            sent.append(r["id"])
            jobs.append(("reminder", lambda r=r: tg.send(room(r.get("topic", "manager")), f"🔔 {r['text']}")))
    a = cfg.get("analyst", {})
    if a.get("enabled"):
        sa = s.setdefault("analyst", {})
        if "report" in FORCED or time.time() - sa.get("last_run", 0) >= a.get("every_days", 7) * 86400:
            jobs.append(("analyst", lambda: (sa.__setitem__("last_run", time.time()),
                                             analyst.report(room("analyst"), cfg, s, cost))))
        daily_due = (st.local_hour() >= a.get("daily_hour", 21) and sa.get("daily_last") != st.today())
        if "day" in FORCED or daily_due:
            jobs.append(("analyst", lambda: (sa.__setitem__("daily_last", st.today()),
                                             analyst.daily(room("analyst"), cfg, s, cost))))
    for name, job in jobs:
        try:
            job()
        except Exception as e:
            print(f"[error] {dept}/{name}: {e}")
            tg.send(room("errors"), f"⚠️ {cfg['name']}: ошибка агента «{name}» — {tg.esc(str(e)[:500])}")


def run_growth(dept, cfg, s, cost, want):
    s["growth"]["last_run"] = time.time()
    members = s.get("members", [])
    cards = growth.find(cfg, s, cost, members[-1][1] if members else None, want)
    if cards:
        growth.send_cards(room("growth"), dept, cfg, s, cards, want)
    else:
        tg.send(room("growth"), f"🌱 Агент роста ({cfg['name']}): новых подходящих каналов не нашёл. "
                       f"Попробуйте /growth позже или расширьте targets в config.yaml.")


def run_department(dept, cfg, s, force):
    if not s.get("channel_id"):  # запоминаем числовой id канала один раз
        try:
            s["channel_id"] = str(tg.call("getChat", chat_id=cfg["channel"])["id"])
        except Exception as e:
            print(f"[warn] id канала: {e}")
    if s.get("channel_id"):
        cfg["channel_id"] = s["channel_id"]
    try:
        metrics.track(cfg, s)
    except Exception as e:  # статистика подождёт до следующего часа
        print(f"[warn] метрики: {e}")
    try:
        first = instagram.available(cfg) and not s.get("ig", {}).get("checked")
        instagram.track(cfg, s)
        if first:
            ig = s["ig"]
            tg.send(room("manager"), f"📸 Instagram подключён: @{ig['username']} · подписчиков {ig['followers']} · "
                           f"постов {ig['media']}.\nПосле публикации в канал под черновиком появится "
                           f"кнопка «📸 Ещё и в Instagram».")
    except Exception as e:
        report_error(s, e)
    if HUB:  # черновики «не в той комнате»: свежие переносим в «На проверку», старые (>24 ч) закрываем
        for draft in s.get("drafts", {}).values():
            if draft["status"] != "pending" or dchat(draft) == room("queue"):
                continue
            if time.time() - draft.get("created", 0) > 86400:
                draft["status"] = "expired"
                tg.set_buttons(dchat(draft), draft.get("admin_msg_id"), status_button("⌛ Устарело"))
            else:
                tg.set_buttons(dchat(draft), draft.get("admin_msg_id"), status_button("➡️ Перенесено в редакцию"))
                send_draft(dept, cfg, draft)
    expire_stale(cfg, s)
    try:
        publish_due(dept, cfg, s)
    except Exception as e:
        report_error(s, e)
    try:
        instagram_extra(cfg, s)
    except Exception as e:
        report_error(s, e)
    due = time.time() - s.get("last_collect", 0) >= cfg["collect_every_hours"] * 3600
    pipeline = importlib.import_module(f"departments.{dept}.pipeline")
    st.spent_today(s)  # точка отсчёта расхода за день
    drafts = []
    try:
        q = cfg.get("schedule", {}).get("quiet_hours")  # ночью новости не собираем — копятся до утра
        quiet = q and (st.local_hour() >= q[0] or st.local_hour() < q[1])
        if (due and not quiet) or force:
            s["last_collect"] = time.time()
            drafts = pipeline.collect(cfg, s, st.month_cost(s))
            cap = (cfg.get("spend") or {}).get("day_usd")
            if cap and st.spent_today(s) >= cap and not st.day(s).get("cap_told"):
                st.day(s)["cap_told"] = 1
                tg.send(room("queue"), f"💰 Дневной предел расхода на ИИ ({cfg['spend']['day_usd'] * 100:.0f} центов) выбран. "
                                       "Обычные новости подождут утра, срочные и рубрики пришлю как всегда.")
        specials = importlib.import_module(f"departments.{dept}.specials")
        drafts += specials.due(cfg, s, st.month_cost(s), forced=FORCED.get("specials", ()))
        if FORCED.get("rubric") and not any(d.get("rubric") for d in drafts):
            # /rubric — пост рубрики прямо сейчас, в любой день
            d = pipeline.rubric_draft(cfg, s, st.month_cost(s), {"skipped": 0, "images": 0},
                                      {x["id"] for x in drafts}, force=True)
            if d:
                drafts.append(d)
            else:
                tg.send(room("queue"), "🗂 Подходящих новостей для рубрики за 3 дня в источниках нет — попробую позже.")
    except Exception as e:
        print(f"[error] {dept}: {e}")
        tg.send(room("errors"), f"⚠️ {cfg['name']}: ошибка при сборе — {tg.esc(str(e)[:500])}")
    for draft in drafts:
        draft.update(status="pending", created=time.time())
        s.setdefault("drafts", {})[draft["id"]] = draft
        if cfg.get("auto_publish"):
            if not enqueue(dept, cfg, s, draft):
                publish(dept, cfg, s, draft)
        else:
            try:  # один недошедший черновик не должен терять остальные: он уйдёт в следующий запуск
                send_draft(dept, cfg, draft)
                st.event(s, "publisher", f"прислал на одобрение: {draft.get('title', '')}")
            except Exception as e:
                report_error(s, e)


def redact(text):
    """Убираем секреты из текста ошибки (в URL Telegram есть токен бота)."""
    for k in ("TELEGRAM_BOT_TOKEN", "ANTHROPIC_API_KEY", "CLOUDFLARE_API_TOKEN", "GITHUB_TOKEN", "INSTAGRAM_TOKEN"):
        if os.environ.get(k):
            text = text.replace(os.environ[k], "***")
    return re.sub(r"bot\d+:[\w-]+", "bot***", text)


def report_error(s, e):
    import traceback
    where = traceback.extract_tb(e.__traceback__)[-1]
    place = f"{os.path.basename(where.filename)}:{where.lineno}"
    msg = redact(f"{type(e).__name__}: {e}")[:300]
    print(f"[error] {place} {msg}")
    s["errors"] = (s.get("errors", []) + [{"ts": time.time(), "where": place, "text": msg}])[-20:]
    try:
        tg.send(room("errors"), f"⚠️ Ошибка в фабрике ({place}): {tg.esc(msg)}")
    except Exception:
        pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--dry-run", metavar="DEPT")
    args = ap.parse_args()

    if args.dry_run:
        dept = args.dry_run
        importlib.import_module(f"departments.{dept}.pipeline").collect(
            load_cfg(dept), {}, {}, dry_run=True)
        return

    cfgs = {d: load_cfg(d) for d in DEPARTMENTS}
    states = {d: st.load(d) for d in DEPARTMENTS}
    for d in DEPARTMENTS:
        if states[d].get("channel_id"):
            cfgs[d]["channel_id"] = states[d]["channel_id"]

    try:
        handle_updates(states, cfgs)
        if studio:
            studio.tick()  # 🎬 недошедшие карточки студии присылаем сами, без действий владелицы
        if ADMIN:
            for dept in DEPARTMENTS:
                for step in (lambda: run_department(dept, cfgs[dept], states[dept], args.force),
                             lambda: run_agents(dept, cfgs[dept], states[dept])):
                    try:
                        step()
                    except Exception as e:  # одна поломка не должна ронять весь запуск
                        report_error(states[dept], e)
    finally:
        # сохраняем состояние даже при ошибке, чтобы не было двойных публикаций
        for dept in DEPARTMENTS:
            s = states[dept]
            try:
                s["goals"] = analyst.goal_status(cfgs[dept], s)  # для пульта
            except Exception as e:
                report_error(s, e)
            try:  # микс тем за неделю и доля читающих по темам — для пульта
                pl = importlib.import_module(f"departments.{dept}.pipeline")
                if hasattr(pl, "topic_perf"):
                    week, cnt = time.time() - 7 * 86400, {}
                    for p in s.get("posts", []):
                        if p["ts"] >= week and p.get("topic"):
                            cnt[p["topic"]] = cnt.get(p["topic"], 0) + 1
                    s["content_mix"] = {"week": cnt, "perf": pl.topic_perf(s)}
            except Exception as e:
                report_error(s, e)
            c = cfgs[dept]
            s["cfg"] = {"name": c["name"], "channel": c["channel"], "sources": len(c["sources"]),
                        **{k: c.get(k) for k in ("collect_every_hours", "max_drafts_per_run", "min_score",
                                                 "auto_publish", "models", "goals", "queue", "draft_ttl_hours")},
                        "growth": {k: c.get("growth", {}).get(k) for k in ("enabled", "every_days", "per_week", "per_request")},
                        "rubrics": [{k: r.get(k) for k in ("name", "days", "credit")} for r in c.get("rubrics", [])],
                        "daily_hour": c.get("analyst", {}).get("daily_hour", 21),
                        "schedule": c.get("schedule", {}),
                        "instagram": bool(instagram.available(c))}
            st.save(dept, s)


if __name__ == "__main__":
    main()
