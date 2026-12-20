"""Метрики канала: подписчики (раз в час), подписки/отписки (события Telegram), просмотры постов.

Просмотры боту недоступны, поэтому раз в час читаем публичную веб-версию канала t.me/s/<канал> —
там у каждого поста виден счётчик просмотров.
"""
import calendar
import re
import time

import requests
from bs4 import BeautifulSoup

from factory import invites
from factory import state as st
from factory import telegram as tg

UA = {"User-Agent": "Mozilla/5.0 (compatible; agent-factory/1.0)"}


def _num(text):
    m = re.match(r"([\d.,]+)\s*([KMkm]?)", (text or "").strip())
    if not m:
        return 0
    n = float(m.group(1).replace(",", "."))
    return int(n * {"k": 1e3, "m": 1e6}.get(m.group(2).lower(), 1))


def track(cfg, s):
    """Раз в час: подписчики и просмотры. Дёшево (без ИИ)."""
    m = s.setdefault("metrics", {})
    if time.time() - m.get("last", 0) < 3600:
        return
    m["last"] = time.time()
    try:
        count = tg.call("getChatMemberCount", chat_id=cfg.get("channel_id") or cfg["channel"])
        hist = s.setdefault("members", [])
        hist.append([round(time.time()), count])
        s["members"] = hist[-3000:]
        st.day(s)["members"] = count
    except RuntimeError as e:
        print(f"[warn] подписчики: {e}")
    try:
        scrape_views(cfg, s)
    except Exception as e:
        print(f"[warn] просмотры: {e}")


def scrape_views(cfg, s):
    name = cfg["channel"].lstrip("@")
    html = requests.get(f"https://t.me/s/{name}", headers=UA, timeout=20).text
    soup = BeautifulSoup(html, "html.parser")
    posts = s.setdefault("posts_stats", {})
    for msg in soup.select("div.tgme_widget_message[data-post]"):
        msg_id = msg["data-post"].split("/")[-1]
        views = msg.select_one(".tgme_widget_message_views")
        when = msg.select_one("time[datetime]")
        text = msg.select_one(".tgme_widget_message_text")
        p = posts.setdefault(msg_id, {})
        p["views"] = _num(views.get_text() if views else "")
        if when:
            p["date"] = when["datetime"][:19]
        if text and "text" not in p:
            p["text"] = text.get_text(" ", strip=True)[:90]
    # просмотры поста через 24 часа после выхода — честное сравнение постов разного возраста
    now = time.time()
    for p in posts.values():
        if "v24" in p or not p.get("date"):
            continue
        try:
            age = now - calendar.timegm(time.strptime(p["date"], "%Y-%m-%dT%H:%M:%S"))  # дата на t.me — UTC
        except ValueError:
            continue
        if age >= 24 * 3600:
            p["v24"] = p.get("views", 0) if age < 30 * 3600 else None  # поздно увидели — честного v24 нет
    if len(posts) > 300:
        s["posts_stats"] = dict(sorted(posts.items(), key=lambda kv: int(kv[0]))[-300:])
    # просмотры за день — сумма приростов по каждому посту (раньше считали по сумме страницы,
    # и когда старый пост уходил со страницы t.me/s, прирост искажался)
    last = s.setdefault("views_last", {})
    gained = 0
    for mid, p in s["posts_stats"].items():
        v = p.get("views", 0)
        if mid in last:
            gained += max(0, v - last[mid])
        last[mid] = v
    s["views_last"] = {k: v for k, v in last.items() if k in s["posts_stats"]}
    if gained:
        st.bump(s, "views", gained)
    total = sum(p.get("views", 0) for p in s["posts_stats"].values())
    hist = s.setdefault("views_hist", [])
    hist.append([round(time.time()), total])
    s["views_hist"] = hist[-3000:]


ACTIVE = {"member", "administrator", "creator", "restricted"}


def on_chat_member(upd, states, cfgs):
    """Событие Telegram «кто-то подписался/отписался» (бот должен быть админом канала)."""
    chat = upd["chat"]
    for dept, cfg in cfgs.items():
        if (str(chat.get("id")) != str(cfg.get("channel_id"))
                and (chat.get("username") or "").lower() != cfg["channel"].lstrip("@").lower()):
            continue
        old, new = upd["old_chat_member"]["status"], upd["new_chat_member"]["status"]
        s = states[dept]
        if new in ACTIVE and old not in ACTIVE:
            st.bump(s, "joined")
            by_admin = upd.get("from", {}).get("id") != upd["new_chat_member"]["user"]["id"]
            if by_admin:  # админ добавил человека сам (не по ссылке/поиску)
                st.bump(s, "added")
            else:
                st.bump(s, "organic")
            src = invites.on_join(s, upd, by_admin)
            st.event(s, "analyst", "➕ подписчик добавлен админом" if by_admin else f"➕ новый подписчик · {src}")
        elif old in ACTIVE and new not in ACTIVE:
            st.bump(s, "left")
            src = invites.on_leave(s, upd)
            st.event(s, "analyst", f"➖ отписка · {src}")
