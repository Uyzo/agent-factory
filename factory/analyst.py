"""Аналитик: раз в неделю смотрит на цифры отдела и присылает короткий отчёт с советами."""
import json
import time

from factory import llm
from factory import state as st
from factory import telegram as tg

REPORT_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "good": {"type": "array", "items": {"type": "string"}},
        "problems": {"type": "array", "items": {"type": "string"}},
        "actions": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["summary", "good", "problems", "actions"],
    "additionalProperties": False,
}

SYSTEM = """Ты — аналитик Telegram-канала с новостями (UZ+RU). Тебе дают сырые цифры за неделю.
Пиши по-русски, коротко и по делу, как опытный коллега, без воды и общих фраз.
- summary: 1–2 предложения — главное за неделю с цифрами.
- good: до 3 пунктов, что сработало (опирайся на цифры).
- problems: до 3 пунктов, что тормозит рост.
- actions: 3 конкретных действия на следующую неделю, которые владелец может сделать сам \
(темы постов, время публикаций, взаимопиар, настройки фабрики: min_score, max_drafts_per_run и т.п.).
Не выдумывай данные, которых нет (просмотров и реакций у нас нет — бот их не видит).
Не советуй накрутку подписчиков."""


def collect_facts(cfg, s):
    now = time.time()
    week = now - 7 * 86400
    members = s.get("members", [])
    def at(t):  # число подписчиков на момент t (ближайшая точка не позже)
        pts = [m for ts, m in members if ts <= t]
        return pts[-1] if pts else (members[0][1] if members else None)
    drafts = [d for d in s.get("drafts", {}).values() if d.get("created", 0) >= week]
    runs = [r for r in s.get("runs", []) if r["ts"] >= week]
    contacts = s.get("growth", {}).get("contacts", {}).values()
    by_status = {}
    for c in contacts:
        by_status[c["status"]] = by_status.get(c["status"], 0) + 1
    return {
        "канал": cfg["channel"],
        "подписчиков_сейчас": members[-1][1] if members else None,
        "подписчиков_неделю_назад": at(week),
        "черновиков_за_неделю": len(drafts),
        "опубликовано": [d.get("title", "") for d in drafts if d["status"] == "published"],
        "отклонено": [d.get("title", "") for d in drafts if d["status"] == "rejected"],
        "висят_без_решения": sum(d["status"] == "pending" for d in drafts),
        "часы_публикаций_Ташкент": sorted({time.gmtime(d["created"] + 5 * 3600).tm_hour
                                           for d in drafts if d["status"] == "published"}),
        "сборов_новостей": len(runs),
        "новостей_найдено": sum(r.get("fetched", 0) for r in runs),
        "пропущено_пустых": sum(r.get("skipped", 0) for r in runs),
        "взаимопиар_статусы": by_status,
        "расход_за_месяц_usd": st.month_cost(s).get("usd", 0),
        "настройки": {k: cfg.get(k) for k in ("collect_every_hours", "max_drafts_per_run", "min_score")},
    }


def report(admin, cfg, s, cost):
    facts = collect_facts(cfg, s)
    r = llm.ask_json(cfg.get("analyst", {}).get("model", "claude-haiku-5-5"), SYSTEM,
                     json.dumps(facts, ensure_ascii=False, indent=1), REPORT_SCHEMA, cost,
                     effort="low", max_tokens=3000)
    delta = ""
    if facts["подписчиков_сейчас"] is not None and facts["подписчиков_неделю_назад"] is not None:
        d = facts["подписчиков_сейчас"] - facts["подписчиков_неделю_назад"]
        delta = f"👥 {facts['подписчиков_сейчас']} подписчиков ({'+' if d >= 0 else ''}{d} за неделю)\n"
    bullets = lambda items: "\n".join(f"• {tg.esc(x)}" for x in items) or "—"
    text = (f"📈 <b>Аналитик · {cfg['name']}</b>\n{delta}"
            f"✅ опубликовано: {len(facts['опубликовано'])}, ❌ отклонено: {len(facts['отклонено'])}, "
            f"💰 ${facts['расход_за_месяц_usd']:.3f} за месяц\n\n{tg.esc(r['summary'])}\n\n"
            f"<b>Что сработало</b>\n{bullets(r['good'])}\n\n<b>Что мешает</b>\n{bullets(r['problems'])}\n\n"
            f"<b>Что сделать на этой неделе</b>\n{bullets(r['actions'])}")
    tg.send(admin, text, preview=False)
    reports = s.setdefault("analyst", {}).setdefault("reports", [])
    reports.append({"ts": time.time(), **r})
    del reports[:-10]
