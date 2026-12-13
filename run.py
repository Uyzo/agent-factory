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

from factory import state as st
from factory import telegram as tg

DEPARTMENTS = ["news_uz"]
ADMIN = os.environ.get("ADMIN_CHAT_ID", "").strip()


def load_cfg(dept):
    with open(f"departments/{dept}/config.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def buttons(dept, draft_id):
    return [[{"text": "✅ Опубликовать", "callback_data": f"pub:{dept}:{draft_id}"},
             {"text": "❌ Отклонить", "callback_data": f"rej:{dept}:{draft_id}"}]]


def send_draft(dept, cfg, draft):
    note = f"\n\n<i>📝 Черновик · {cfg['name']} · важность {draft['score']}/10\n" \
           f"Ответьте на это сообщение своим текстом, чтобы заменить пост.</i>"
    msg = tg.send(ADMIN, draft["text"] + note, buttons(dept, draft["id"]), preview=False)
    draft["admin_msg_id"] = msg["message_id"]


def handle_updates(states, cfgs):
    """Кнопки «Опубликовать/Отклонить», правки ответом, команды /start и /stats."""
    bot = st.load("_bot")
    me = tg.call("getMe")
    batch = tg.updates(bot.get("offset", 0))
    print(f"[info] бот @{me['username']}: новых событий {len(batch)}, "
          f"ADMIN_CHAT_ID {'задан' if ADMIN else 'не задан'}")
    for upd in batch:
        bot["offset"] = upd["update_id"] + 1
        cb, msg = upd.get("callback_query"), upd.get("message")

        if msg and not ADMIN:
            # первичная настройка: подсказываем chat id
            tg.send(msg["chat"]["id"], f"Ваш chat id: <code>{msg['chat']['id']}</code>\n"
                                       f"Добавьте его в секрет ADMIN_CHAT_ID на GitHub.")
            continue
        sender = str((cb or msg or {}).get("from", {}).get("id", ""))
        if sender != ADMIN:
            continue  # чужим людям бот не подчиняется

        if cb:
            action, dept, draft_id = cb["data"].split(":")
            draft = states.get(dept, {}).get("drafts", {}).get(draft_id)
            if not draft or draft["status"] != "pending":
                tg.answer(cb["id"], "Уже обработано")
                continue
            if action == "pub":
                tg.send(cfgs[dept]["channel"], draft["text"])
                draft["status"] = "published"
                tg.edit(ADMIN, draft["admin_msg_id"], "✅ Опубликовано\n\n" + draft["text"])
                tg.answer(cb["id"], "Опубликовано")
            else:
                draft["status"] = "rejected"
                tg.edit(ADMIN, draft["admin_msg_id"], "❌ Отклонено\n\n" + draft["text"])
                tg.answer(cb["id"], "Отклонено")
        elif msg and msg.get("reply_to_message"):
            replied = msg["reply_to_message"]["message_id"]
            for dept, s in states.items():
                for draft in s.get("drafts", {}).values():
                    if draft.get("admin_msg_id") == replied and draft["status"] == "pending":
                        draft["text"] = tg.esc(msg.get("text", ""))
                        tg.edit(ADMIN, replied, "✏️ Заменено новой версией ниже")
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
    st.save("_bot", bot)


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
    finally:
        # сохраняем состояние даже при ошибке, чтобы не было двойных публикаций
        for dept in DEPARTMENTS:
            st.save(dept, states[dept])


def run_department(dept, cfg, s, force):
    due = time.time() - s.get("last_collect", 0) >= cfg["collect_every_hours"] * 3600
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
            tg.send(cfg["channel"], draft["text"])
            draft["status"] = "published"
        else:
            send_draft(dept, cfg, draft)
        s.setdefault("drafts", {})[draft["id"]] = draft


if __name__ == "__main__":
    main()
