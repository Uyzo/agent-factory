"""Тест живого начала роликов в Instagram: поровну «live» (движение камеры вглубь) и «still» (обычный v4).

Пары в случайном порядке: из каждых двух подходящих роликов один живой, один обычный — так на сравнение меньше
влияют день и время. Считаются только вышедшие ролики; если живое начало не собралось, ролик в тест не входит.
"""
import calendar
import random
import statistics
import time

from factory import igselect
from factory import state as st

ARMS = ("live", "still")


def _cfg(cfg):
    return cfg.get("instagram", {}).get("live_test") or {}


def _box(s):
    return s.setdefault("ig", {}).setdefault("live_test", {"live": 0, "still": 0})


def started(cfg, now=None):
    c = _cfg(cfg)
    if not c.get("enabled"):
        return False
    start = c.get("start")
    ts = calendar.timegm(time.strptime(str(start), "%Y-%m-%d %H:%M")) - st.TZ_OFFSET if start else 0
    return (now or time.time()) >= ts


def choose(cfg, s, draft, now=None):
    """→ "live" | "still" | None (ролик вне теста: рано, набрали, тема не подходит)."""
    c, n = _cfg(cfg), c_n(s)
    per = c.get("per_arm", 15)
    if not started(cfg, now) or min(n.values()) >= per or draft.get("topic") in c.get("block_topics", []) \
            or draft.get("rubric") in c.get("block_rubrics", []):
        return None
    if igselect.classify(cfg, draft)[0] == "block":
        return None
    if n["live"] == n["still"]:
        return random.choice(ARMS)
    return min(ARMS, key=lambda a: n[a])


def c_n(s):
    return {a: _box(s).get(a, 0) for a in ARMS}


def result(arm, made):
    """Живое начало могло не собраться — такой ролик не учитываем ни в одной группе."""
    return None if arm == "live" and str(made.get("live", "нет")).startswith("нет") else arm


def count(cfg, s, arm):
    if arm in ARMS:
        _box(s)[arm] = _box(s).get(arm, 0) + 1


def log(s):
    """Черновики хранятся 7 дней, а тест идёт дольше — цифры роликов теста держим отдельно."""
    book = _box(s).setdefault("log", {})
    for k, d in s.get("drafts", {}).items():
        ig = d.get("ig") or {}
        if (ig.get("made") or {}).get("arm") in ARMS and ig.get("stats"):
            book[k] = {"arm": ig["made"]["arm"], "ts": ig["ts"], "seconds": ig["made"].get("seconds"), "stats": ig["stats"],
                       "title": d.get("title", "")[:80], "topic": d.get("topic") or d.get("rubric")}


def summary(s, min_age_h=48, now=None):
    """Медианы по группам: время просмотра, доля просмотра, охват, сохранения + пересылки. Ролики моложе 48 ч не берём."""
    now, out = now or time.time(), {}
    for arm in ARMS:
        rows = [r for r in _box(s).get("log", {}).values()
                if r["arm"] == arm and r.get("seconds") and now - r["ts"] >= min_age_h * 3600]
        w = [r["stats"].get("ig_reels_avg_watch_time", 0) / 1000 for r in rows]
        out[arm] = {"роликов": len(rows)} if not rows else {
            "роликов": len(rows), "смотрят, с": round(statistics.median(w), 1),
            "доля, %": round(100 * statistics.median(x / r["seconds"] for x, r in zip(w, rows))),
            "охват": round(statistics.median(r["stats"].get("reach", 0) for r in rows)),
            "сохранили и переслали": sum(r["stats"].get("saved", 0) + r["stats"].get("shares", 0) for r in rows)}
    return out
