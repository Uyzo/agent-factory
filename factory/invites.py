"""Пригласительные ссылки по источникам: у каждого партнёра, Instagram, чата, рекламы — своя ссылка.

Telegram присылает в событии подписки имя ссылки, по которой человек пришёл, — так видно,
какой источник реально приводит подписчиков и кто из них остаётся.
Бот должен быть админом канала с правом «Приглашать пользователей».
"""
import hashlib
import os
import re
import time

from factory import state as st
from factory import telegram as tg

ADDED = "добавлены админом"   # человека добавили вручную, а не он сам
DIRECT = "сами (поиск, @ссылка)"  # пришёл по публичному @username или из поиска — без пригласительной ссылки


def clean_name(name):
    """Имя ссылки: коротко и читаемо (Telegram даёт до 32 символов)."""
    name = re.sub(r"\s+", " ", (name or "").strip())[:32]
    return name or "без названия"


def create(cfg, s, name):
    """Создаёт (или возвращает уже созданную) пригласительную ссылку с именем источника."""
    name = clean_name(name)
    links = s.setdefault("invites", {})
    if name in links:
        return links[name]["url"]
    res = tg.call("createChatInviteLink", chat_id=cfg.get("channel_id") or cfg["channel"], name=name)
    links[name] = {"url": res["invite_link"], "created": round(time.time())}
    st.event(s, "growth", f"создал пригласительную ссылку «{name}»")
    return res["invite_link"]


def _who(user_id):
    """Обезличенный ключ подписчика: id не храним (state лежит в публичном репозитории).
    Соль — токен бота, поэтому по ключу нельзя восстановить id."""
    salt = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    if not salt or not user_id:
        return None
    return hashlib.sha256(f"{salt}:{user_id}".encode()).hexdigest()[:12]


def on_join(s, upd, by_admin):
    """Записываем источник подписки (имя ссылки / добавлен админом / пришёл сам)."""
    link = upd.get("invite_link") or {}
    src = ADDED if by_admin else clean_name(link.get("name")) if link.get("name") else DIRECT
    d = st.day(s).setdefault("src", {})
    d[src] = d.get(src, 0) + 1
    tot = s.setdefault("sources", {}).setdefault(src, {"joined": 0, "left": 0})
    tot["joined"] += 1
    who = _who(upd["new_chat_member"]["user"].get("id"))
    if who:
        subs = s.setdefault("subs_src", {})
        subs[who] = [src, round(time.time())]
        if len(subs) > 20000:  # страховка от разрастания state
            for k in sorted(subs, key=lambda k: subs[k][1])[:len(subs) - 20000]:
                del subs[k]
    return src


def on_leave(s, upd):
    """Отписка: если знаем, откуда человек пришёл, — считаем отток по источнику и срок жизни."""
    who = _who(upd["old_chat_member"]["user"].get("id"))
    rec = s.get("subs_src", {}).pop(who, None) if who else None
    src = rec[0] if rec else "неизвестно (пришли до учёта)"
    tot = s.setdefault("sources", {}).setdefault(src, {"joined": 0, "left": 0})
    tot["left"] += 1
    if rec:
        tot["left_7d"] = tot.get("left_7d", 0) + (time.time() - rec[1] < 7 * 86400)
    d = st.day(s).setdefault("src_left", {})
    d[src] = d.get(src, 0) + 1
    return src


def summary(s):
    """Таблица источников для /links, аналитика и пульта: пришло, ушло, осталось."""
    rows = []
    for name, t in s.get("sources", {}).items():
        rows.append({"source": name, "joined": t.get("joined", 0), "left": t.get("left", 0),
                     "stayed": max(0, t.get("joined", 0) - t.get("left", 0))})
    return sorted(rows, key=lambda r: -r["stayed"])
