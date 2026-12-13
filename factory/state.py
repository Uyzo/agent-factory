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
    with open(os.path.join(STATE_DIR, f"{dept}.json"), "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1, sort_keys=True)


def month_cost(state):
    """Расходы текущего месяца: dict {usd, calls}."""
    key = time.strftime("%Y-%m")
    return state.setdefault("costs", {}).setdefault(key, {})
