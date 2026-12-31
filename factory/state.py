"""Состояние отдела хранится в state/<отдел>.json и коммитится в репозиторий."""
import json
import os
import time

STATE_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "state")


def load(dept):
    path = os.path.join(STATE_DIR, f"{dept}.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return {}


def save(dept, state):
    os.makedirs(STATE_DIR, exist_ok=True)
    # не храним «увиденные» ссылки старше 7 дней
    cutoff = time.time() - 7 * 86400
    state["seen"] = {k: v for k, v in state.get("seen", {}).items() if v > cutoff}
    # и закрытые черновики старше 7 дней
    state["drafts"] = {k: d for k, d in state.get("drafts", {}).items()
                       if d["status"] == "pending" or d["created"] > cutoff}
    # дневные счётчики храним 180 дней
    if len(state.get("daily", {})) > 180:
        state["daily"] = dict(sorted(state["daily"].items())[-180:])
    with open(os.path.join(STATE_DIR, f"{dept}.json"), "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1, sort_keys=True)


def month_cost(state):
    """Расходы текущего месяца: dict {usd, calls}."""
    key = time.strftime("%Y-%m")
    return state.setdefault("costs", {}).setdefault(key, {})


def spent_today(state):
    """Расход на ИИ за сегодня по Ташкенту, $. Точка отсчёта ставится первым вызовом дня (run.py, начало запуска)."""
    total = sum(m.get("usd", 0) for m in state.get("costs", {}).values())
    return max(0.0, total - day(state).setdefault("usd_from", round(total, 6)))


TZ_OFFSET = 5 * 3600  # Ташкент, UTC+5


def today(ts=None):
    """Дата по Ташкенту, 'YYYY-MM-DD'."""
    return time.strftime("%Y-%m-%d", time.gmtime((ts or time.time()) + TZ_OFFSET))


def local_hour(ts=None):
    return time.gmtime((ts or time.time()) + TZ_OFFSET).tm_hour


def event(state, agent, text):
    """Лента событий офиса: кто что сделал (её показывает пульт)."""
    ev = state.setdefault("events", [])
    ev.append({"ts": round(time.time()), "agent": agent, "text": text[:200]})
    del ev[:-300]


def day(state, date=None):
    """Счётчики дня: joined, left, published, drafts, views…"""
    return state.setdefault("daily", {}).setdefault(date or today(), {})


def bump(state, key, n=1, date=None):
    d = day(state, date)
    d[key] = d.get(key, 0) + n
