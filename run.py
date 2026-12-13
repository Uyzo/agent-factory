"""Фабрика агентов: точка входа.

  python run.py                      # обработать кнопки + собрать новости, если подошло время
  python run.py --force              # собрать новости прямо сейчас
  python run.py --dry-run news_uz    # только проверить источники, без ИИ и Telegram
"""
import argparse
import importlib
import os
import time

import yaml

from factory import analyst, growth
from factory import state as st
from factory import telegram as tg

DEPARTMENTS = ["news_uz"]
ADMIN = os.environ.get("ADMIN_CHAT_ID", "").strip()
FORCED = set()  # агенты, вызванные командой боту: "growth", "report"

HELP = ("🏭 <b>Фабрика агентов</b>\n"
        "/stats — расходы и черновики\n"
        "/growth — агент роста: найти каналы для взаимопиара сейчас\n"
        "/report — отчёт аналитика сейчас\n"
        "Ответьте на черновик текстом или фото — заменю.")


def load_cfg(dept):
    with open(f"departments/{dept}/config.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def buttons(dept, draft_id):
    return [[{"text": "✅ Опубликовать", "callback_data": f"pub:{dept}:{draft_id}"},
             {"text": "❌ Отклонить", "callback_data": f"rej:{dept}:{draft_id}"}]]


def status_button(text):
    return [[{"text": text, "callback_data": "noop"}]]


def send_draft(dept, cfg, draft):
    note = f"\n\n<i>📝 {cfg['name']} · важность {draft['score']}/10 · " \
           f"ответьте текстом или фото, чтобы заменить</i>"
    photo = draft.pop("image", None) or draft.get("photo")  # bytes не храним в state
    msg_id, file_id = tg.send_post(ADMIN, draft["text"] + note, photo, buttons(dept, draft["id"]))
    draft["admin_msg_id"], draft["photo"] = msg_id, file_id


def handle_updates(states, cfgs):
    """Кнопки «Опубликовать/Отклонить», правки ответом, команды /start и /stats."""
    bot = st.load("_bot")
    me = tg.call("getMe")
    batch = tg.updates(bot.get("offset", 0))
    print(f"[info] бот @{me['username']}: новых событий {len(batch)}, "
          f"ADMIN_CHAT_ID {'задан' if ADMIN else 'не задан'}")
    for upd in batch:
        bot["offset"] = upd["update_id"] + 1
        try:
            handle_update(upd, states, cfgs)
        except Exception as e:  # одно сломанное событие не должно стопорить остальные
            print(f"[error] событие {upd['update_id']}: {e}")
    st.save("_bot", bot)


def handle_update(upd, states, cfgs):
    cb, msg = upd.get("callback_query"), upd.get("message")
    if True:
        if msg and not ADMIN:
            # первичная настройка: подсказываем chat id
            tg.send(msg["chat"]["id"], f"Ваш chat id: <code>{msg['chat']['id']}</code>\n"
                                       f"Добавьте его в секрет ADMIN_CHAT_ID на GitHub.")
            return
        sender = str((cb or msg or {}).get("from", {}).get("id", ""))
        if sender != ADMIN:
            return  # чужим людям бот не подчиняется

        if cb:
            if cb["data"] == "noop":
                tg.answer(cb["id"])
                return
            if cb["data"].startswith("grw:"):
                _, dept, username, action = cb["data"].split(":")
                growth.on_button(ADMIN, cb, dept, username, action, states[dept])
                return
            action, dept, draft_id = cb["data"].split(":")
            draft = states.get(dept, {}).get("drafts", {}).get(draft_id)
            if not draft or draft["status"] != "pending":
                tg.answer(cb["id"], "Уже обработано")
                return
            if action == "pub":
                tg.send_post(cfgs[dept]["channel"], draft["text"], draft.get("photo"))
                draft["status"] = "published"
                tg.set_buttons(ADMIN, draft["admin_msg_id"], status_button("✅ Опубликовано"))
                tg.answer(cb["id"], "Опубликовано")
            else:
                draft["status"] = "rejected"
                tg.set_buttons(ADMIN, draft["admin_msg_id"], status_button("❌ Отклонено"))
                tg.answer(cb["id"], "Отклонено")
        elif msg and msg.get("reply_to_message"):
            replied = msg["reply_to_message"]["message_id"]
            for dept, s in states.items():
                for draft in s.get("drafts", {}).values():
                    if draft.get("admin_msg_id") != replied or draft["status"] != "pending":
                        continue
                    if msg.get("photo"):  # прислали свою картинку
                        draft["photo"] = msg["photo"][-1]["file_id"]
                        if msg.get("caption"):
                            draft["text"] = tg.esc(msg["caption"])
                    elif msg.get("text"):
                        draft["text"] = tg.esc(msg["text"])
                    tg.set_buttons(ADMIN, replied, status_button("✏️ Заменено — новая версия ниже"))
                    send_draft(dept, cfgs[dept], draft)
        elif msg and msg.get("text", "").startswith("/stats"):
            lines = ["📊 <b>Фабрика агентов</b>"]
            for dept, s in states.items():
                c = st.month_cost(s)
                d = list(s.get("drafts", {}).values())
                lines.append(f"\n<b>{cfgs[dept]['name']}</b>: расход за месяц ${c.get('usd', 0):.3f} "
                             f"({c.get('calls', 0)} запросов к ИИ)\n"
                             f"ждут одобрения: {sum(x['status'] == 'pending' for x in d)}, "
                             f"опубликовано за 7 дней: {sum(x['status'] == 'published' for x in d)}")
            tg.send(ADMIN, "\n".join(lines))
        elif msg and msg.get("text", "").startswith(("/growth", "/report")):
            FORCED.add(msg["text"][1:7])
            tg.send(ADMIN, "⏳ Принято, займусь в этом же запуске (обычно 1–3 минуты).")
        elif msg and msg.get("text", "").startswith(("/start", "/help")):
            tg.send(ADMIN, HELP)


def run_weekly_agents(dept, cfg, s):
    """Агент роста и аналитик — раз в N дней или по команде /growth, /report."""
    cost = st.month_cost(s)
    for key, cfg_key, fn in (("growth", "growth", run_growth), ("report", "analyst", run_analyst)):
        acfg = cfg.get(cfg_key, {})
        if not acfg.get("enabled"):
            continue
        last = s.setdefault(cfg_key, {}).get("last_run", 0)
        if key not in FORCED and time.time() - last < acfg.get("every_days", 7) * 86400:
            continue
        s[cfg_key]["last_run"] = time.time()
        try:
            fn(dept, cfg, s, cost)
        except Exception as e:
            print(f"[error] {dept}/{key}: {e}")
            tg.send(ADMIN, f"⚠️ {cfg['name']}: ошибка агента «{key}» — {tg.esc(str(e))[:500]}")


def run_growth(dept, cfg, s, cost):
    members = s.get("members", [])
    cards = growth.find(cfg, s, cost, members[-1][1] if members else None)
    if cards:
        growth.send_cards(ADMIN, dept, cfg, s, cards)
    else:
        tg.send(ADMIN, f"🌱 Агент роста ({cfg['name']}): новых подходящих каналов не нашёл, попробую через неделю.")


def run_analyst(dept, cfg, s, cost):
    analyst.report(ADMIN, cfg, s, cost)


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

    try:
        handle_updates(states, cfgs)
        if ADMIN:
            for dept in DEPARTMENTS:
                run_department(dept, cfgs[dept], states[dept], args.force)
                run_weekly_agents(dept, cfgs[dept], states[dept])
    finally:
        # сохраняем состояние даже при ошибке, чтобы не было двойных публикаций
        for dept in DEPARTMENTS:
            st.save(dept, states[dept])


def track_members(cfg, s):
    """Раз в 6 часов записываем число подписчиков канала — для дашборда и аналитики роста."""
    hist = s.setdefault("members", [])
    if hist and time.time() - hist[-1][0] < 6 * 3600:
        return
    try:
        hist.append([time.time(), tg.call("getChatMemberCount", chat_id=cfg["channel"])])
        s["members"] = hist[-500:]
    except RuntimeError as e:
        print(f"[warn] подписчики: {e}")


def run_department(dept, cfg, s, force):
    track_members(cfg, s)
    due =time.time() - s.get("last_collect", 0) >= cfg["collect_every_hours"] * 3600
    if not (due or force):
        return
    s["last_collect"] = time.time()
    pipeline = importlib.import_module(f"departments.{dept}.pipeline")
    try:
        drafts = pipeline.collect(cfg, s, st.month_cost(s))
    except Exception as e:
        print(f"[error] {dept}: {e}")
        tg.send(ADMIN, f"⚠️ {cfg['name']}: ошибка при сборе — {tg.esc(str(e))[:500]}")
        return
    for draft in drafts:
        draft.update(status="pending", created=time.time())
        if cfg.get("auto_publish"):
            image = draft.pop("image", None)
            _, draft["photo"] = tg.send_post(cfg["channel"], draft["text"], image)
            draft["status"] = "published"
        else:
            send_draft(dept, cfg, draft)
        s.setdefault("drafts", {})[draft["id"]] = draft


if __name__ == "__main__":
    main()
