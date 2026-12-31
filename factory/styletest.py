"""Сравнение вида роликов в Instagram: поровну «old» (прежний вид: ролик v3 и прежняя подпись) и «new» (v4).

Зачем: с 27.12.2026 вместе с v4 охват ролика упал со ~106 до ~22 (медианы). Чтобы понять, вид это или праздники и сам
Instagram, оба вида выходят в одни и те же дни. Пары в случайном порядке, отдельно по новостям и по рубрикам
(рецепт, праздник дня выходят утром и собирают меньше) — так вид не совпадает со временем суток и темой.
Считаются только вышедшие ролики нужного вида; если ролик собрался запасным способом, он в сравнение не входит.
"""
import calendar
import random
import statistics
import time

from factory import state as st

ARMS = ("old", "new")
KIND = {"old": "v3", "new": "v4"}
PASSED = 80     # охват, который значит «Instagram показал ролик неподписанным»: обычно либо 100–120, либо меньше 50


def _cfg(cfg):
    return cfg.get("instagram", {}).get("style_test") or {}


def _box(s):
    return s.setdefault("ig", {}).setdefault("style_test", {"n": {}, "log": {}})


def _ts(text):
    return calendar.timegm(time.strptime(str(text), "%Y-%m-%d %H:%M")) - st.TZ_OFFSET


def active(cfg, now=None):
    c, now = _cfg(cfg), now or time.time()
    return bool(c.get("enabled")) and _ts(c["start"]) <= now < _ts(c["end"])


def group(cfg, draft):
    return "рубрики" if draft.get("rubric") in _cfg(cfg).get("separate_rubrics", []) else "новости"


def choose(cfg, s, draft, now=None):
    """→ "old" | "new" | None (сравнение не идёт)."""
    if not active(cfg, now):
        return None
    n = _box(s)["n"].get(group(cfg, draft), {})
    old, new = n.get("old", 0), n.get("new", 0)
    return random.choice(ARMS) if old == new else ("old" if old < new else "new")


def result(arm, kind_v):
    """Вид засчитываем, только если ролик действительно собрался в нём."""
    return arm if arm in ARMS and KIND[arm] == kind_v else None


def count(cfg, s, draft, arm):
    if arm in ARMS:
        n = _box(s)["n"].setdefault(group(cfg, draft), {})
        n[arm] = n.get(arm, 0) + 1


def log(cfg, s):
    """Черновики хранятся 7 дней — цифры роликов сравнения держим отдельно."""
    for k, d in s.get("drafts", {}).items():
        ig = d.get("ig") or {}
        arm = (ig.get("made") or {}).get("style")
        if arm in ARMS and ig.get("stats"):
            _box(s)["log"][k] = {"arm": arm, "ts": ig["ts"], "seconds": ig["made"].get("seconds"), "stats": ig["stats"],
                                 "group": group(cfg, d), "title": d.get("title", "")[:80]}


def summary(s, min_age_h=24, now=None, only=None):
    """По группам: медиана охвата, сколько роликов показали неподписанным, секунды, доля просмотра.
    24 ч хватает: у прежних роликов охват за сутки доходил до 98% итогового."""
    now, out = now or time.time(), {}
    for arm in ARMS:
        rows = [r for r in _box(s)["log"].values() if r["arm"] == arm and now - r["ts"] >= min_age_h * 3600
                and (not only or r["group"] == only)]
        reach = [r["stats"].get("reach", 0) for r in rows]
        w = [(r["stats"].get("ig_reels_avg_watch_time", 0) / 1000, r.get("seconds")) for r in rows]
        part = [100 * x / sec for x, sec in w if sec]
        out[arm] = {"роликов": len(rows)} if not rows else {
            "роликов": len(rows), "охват": round(statistics.median(reach)),
            f"охват от {PASSED}": sum(x >= PASSED for x in reach),
            "смотрят, с": round(statistics.median(x for x, _ in w), 1),
            "доля, %": round(statistics.median(part)) if part else None}
    return out


def verdict(res):
    """Подсказка к выводу. Роликов мало, поэтому решаем по доле роликов, дошедших до неподписанных."""
    a, b = res["old"], res["new"]
    if min(a["роликов"], b["роликов"]) < 8:
        return "рано: нужно хотя бы по 8 роликов каждого вида старше суток"
    k = f"охват от {PASSED}"
    old, new = a[k] / a["роликов"], b[k] / b["роликов"]
    if old - new >= 0.4:
        return "прежний вид явно лучше: вернуть его"
    if new - old >= 0.4:
        return "новый вид явно лучше: оставить его"
    if max(old, new) <= 0.35:
        return "просели оба вида: дело не в виде, а в праздниках, темах или самом Instagram"
    if min(old, new) >= 0.6:
        return "охват вернулся у обоих видов: падение было временным, можно оставить новый"
    return "явной разницы нет"
