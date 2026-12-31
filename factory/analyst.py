"""Аналитик: раз в неделю смотрит на цифры отдела и присылает короткий отчёт с советами."""
import json
import time

from factory import invites, llm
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
Не выдумывай данные, которых нет (реакций и репостов у нас нет — бот их не видит).
Главное для роста — живые подписчики: смотри, какие источники (пригласительные ссылки) их приводят и
кто остаётся. Подписчиков, добавленных админом вручную, не считай ростом. Не советуй накрутку и
ручное добавление людей; не советуй снижать min_score ради количества постов."""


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
        **({"взаимопиар_статусы": by_status} if cfg.get("growth", {}).get("enabled") else {}),
        "источники_подписчиков_всё_время": invites.summary(s),
        "пришли_сами_за_неделю": sum(v.get("organic", 0) for k, v in s.get("daily", {}).items()
                                     if k >= st.today(week)),
        "добавлены_админом_за_неделю": sum(v.get("added", 0) for k, v in s.get("daily", {}).items()
                                           if k >= st.today(week)),
        "расход_за_месяц_usd": st.month_cost(s).get("usd", 0),
        "настройки": {k: cfg.get(k) for k in ("collect_every_hours", "max_drafts_per_run", "min_score")},
    }


def no_pr(cfg):
    """Взаимопиар выключен — советы про него владельцу не нужны."""
    return "" if cfg.get("growth", {}).get("enabled") else \
        "\nВзаимопиар с другими каналами остановлен решением владельца: не упоминай его и не советуй."


def report(admin, cfg, s, cost):
    facts = collect_facts(cfg, s)
    r = llm.ask_json(cfg.get("analyst", {}).get("model", "claude-haiku-5-5"), SYSTEM + no_pr(cfg),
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
    st.event(s, "analyst", "прислал недельный отчёт")


DAILY_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "done": {"type": "array", "items": {"type": "string"}},
        "worked": {"type": "array", "items": {"type": "string"}},
        "failed": {"type": "array", "items": {"type": "string"}},
        "tomorrow": {"type": "array", "items": {"type": "string"}},
        "goal_tomorrow": {"type": "string"},
    },
    "required": ["summary", "done", "worked", "failed", "tomorrow", "goal_tomorrow"],
    "additionalProperties": False,
}

DAILY_SYSTEM = """Ты — аналитик Telegram-канала с новостями (UZ+RU). В конце дня пишешь владельцу \
итог дня по цифрам и целям. По-русски, коротко, конкретно, с числами, без воды.
- summary: 1–2 предложения: как прошёл день относительно целей.
- done: что сделали за день (посты, переписки, поиск партнёров) — до 4 пунктов.
- worked: что получилось (с цифрами) — до 3.
- failed: что не получилось и почему (с цифрами относительно цели) — до 3.
- tomorrow: 2–3 конкретных действия на завтра, которые реально выполнить.
- goal_tomorrow: одна измеримая цель на завтра (например «+8 подписчиков, которые пришли сами, и доля читающих 35%»).
Рост — только подписчики, которые пришли сами (по ссылкам и поиску); добавленные админом не считай.
Просмотры сравнивай с долей читающих (err_now против err_pct в целях), а не с абсолютными числами.
Не выдумывай данных. Не советуй накрутку и ручное добавление людей."""


def goal_status(cfg, s):
    """Прогресс по целям из config.yaml → dict для отчёта и пульта."""
    g = cfg.get("goals", {})
    if not g:
        return {}
    members = s.get("members", [])
    now_m = members[-1][1] if members else 0
    out = {"subscribers_now": now_m, "subscribers_target": g.get("subscribers")}
    if g.get("subscribers") and g.get("subscribers_by"):
        left_days = max(1, (time.mktime(time.strptime(g["subscribers_by"], "%Y-%m-%d")) - time.time()) / 86400)
        out["need_per_day"] = round(max(0, g["subscribers"] - now_m) / left_days, 1)
        out["days_left"] = int(left_days)
    for k in ("new_per_day", "views_per_post", "posts_per_day", "err_pct"):
        if k in g:
            out[k] = g[k]
    if g.get("err_pct") and now_m:  # цель по просмотрам — от числа подписчиков, а не с потолка
        out["views_per_post"] = max(1, round(now_m * g["err_pct"] / 100))
    v24 = [p["v24"] for p in s.get("posts_stats", {}).values() if p.get("v24") is not None][-20:]
    if v24 and now_m:
        out["err_now"] = round(sum(v24) / len(v24) / now_m * 100)  # доля читающих по последним постам
    return out


def daily_facts(cfg, s):
    today = st.today()
    d = st.day(s, today)
    published = [p for p in s.get("posts", []) if st.today(p["ts"]) == today]
    stats = s.get("posts_stats", {})
    week_posts = [p for p in s.get("posts", []) if time.time() - p["ts"] < 7 * 86400]
    return {
        "дата": today,
        "цели": goal_status(cfg, s),
        "подписались": d.get("joined", 0), "отписались": d.get("left", 0),
        "пришли_сами": d.get("organic", 0), "добавлены_админом": d.get("added", 0),
        "источники_за_день": d.get("src", {}), "отписки_по_источникам": d.get("src_left", {}),
        "подписчиков_сейчас": (s.get("members") or [[0, None]])[-1][1],
        "просмотров_за_день": d.get("views", 0),
        "черновиков_за_день": d.get("drafts", 0),
        "опубликовано_сегодня": [{"тема": p["title"], "просмотры": stats.get(str(p.get("msg_id")), {}).get("views")}
                                  for p in published],
        "посты_недели_по_просмотрам": sorted(
            ({"тема": p["title"], "просмотры": stats.get(str(p.get("msg_id")), {}).get("views", 0)}
             for p in week_posts), key=lambda x: -x["просмотры"])[:8],
        "ждут_одобрения": sum(x["status"] == "pending" for x in s.get("drafts", {}).values()),
        "темы_за_неделю_и_доля_читающих": s.get("content_mix", {}),
        "события_дня": [f"{e['agent']}: {e['text']}" for e in s.get("events", [])
                        if st.today(e["ts"]) == today][-25:],
        "расход_за_месяц_usd": st.month_cost(s).get("usd", 0),
        "instagram": ig_facts(cfg, s),
    }


def ig_facts(cfg, s):
    """Instagram для отчётов и чата с агентами: как работает автопостинг и что вышло."""
    c, ig = cfg.get("instagram", {}), s.get("ig", {})
    if not c.get("enabled"):
        return {"подключён": False}
    done = sorted((d for d in s.get("drafts", {}).values() if d.get("ig")), key=lambda d: d["ig"].get("ts", 0))
    return {
        "подключён": True, "аккаунт": "@" + str(ig.get("username") or ""),
        "подписчиков": ig.get("followers"), "публикаций_всего": ig.get("media"),
        "как_работает": (f"после публикации в Telegram посты с важностью {c.get('min_score', 0)}+ сами уходят "
                         f"в Instagram роликом Reels с диктором (до {c.get('max_per_day')} в день); "
                         f"остальные — кнопкой «Ещё и в Instagram»" if c.get("auto") else "только кнопкой"),
        "в_instagram_сегодня": st.day(s).get("ig_posts", 0),
        "последние": [{"тема": d.get("title"), "вид": d["ig"].get("kind"),
                       "просмотры": (d["ig"].get("stats") or {}).get("views")} for d in done[-6:]],
    }


def daily(admin, cfg, s, cost):
    facts = daily_facts(cfg, s)
    r = llm.ask_json(cfg.get("analyst", {}).get("model", "claude-haiku-5-5"), DAILY_SYSTEM + no_pr(cfg),
                     json.dumps(facts, ensure_ascii=False, indent=1), DAILY_SCHEMA, cost,
                     effort="low", max_tokens=3000)
    g = facts["цели"]
    goal_line = ""
    if g.get("subscribers_target"):
        goal_line = (f"🎯 Цель: {g['subscribers_target']} подписчиков, сейчас {g['subscribers_now']}"
                     + (f", нужно ≈{g['need_per_day']}/день" if "need_per_day" in g else "") + "\n")
    bullets = lambda items: "\n".join(f"• {tg.esc(x)}" for x in items) or "—"
    tg.send(admin,
            f"🌙 <b>Итог дня · {cfg['name']} · {facts['дата']}</b>\n{goal_line}"
            f"👥 +{facts['подписались']} / −{facts['отписались']} · 👁 {facts['просмотров_за_день']} просмотров · "
            f"📰 {len(facts['опубликовано_сегодня'])} постов\n\n{tg.esc(r['summary'])}\n\n"
            f"<b>Сделали</b>\n{bullets(r['done'])}\n\n<b>Получилось</b>\n{bullets(r['worked'])}\n\n"
            f"<b>Не получилось</b>\n{bullets(r['failed'])}\n\n<b>Завтра</b>\n{bullets(r['tomorrow'])}\n\n"
            f"🎯 <b>Цель на завтра:</b> {tg.esc(r['goal_tomorrow'])}", preview=False)
    reports = s.setdefault("analyst", {}).setdefault("daily", [])
    reports.append({"ts": time.time(), "date": facts["дата"], **r})
    del reports[:-30]
    st.event(s, "analyst", "прислал итог дня")
