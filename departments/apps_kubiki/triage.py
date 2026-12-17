"""📱 Приложения: сортировщик отзывов игроков kubiki (Claude Haiku) + цифры PostHog для пульта.

Запуск: python -m departments.apps_kubiki.triage  (раз в час — .github/workflows/apps.yml)

Что делает:
1. Читает последние отзывы из базы Supabase проекта kubiki (таблица feedback) — ключом из секрета
   KUBIKI_SUPABASE_SECRET. Только чтение; отметки «прочитано/сделано» ставит владелец в пульте.
2. Новые отзывы раскладывает Claude Haiku: баг / идея / похвала / вопрос / другое, важность 1–5,
   дубль ли это уже известного отзыва. Пишет короткую сводку и главные темы.
3. Важные (4–5) новые отзывы присылает владельцу в Telegram (ADMIN_CHAT_ID).
4. Если заданы POSTHOG_PERSONAL_KEY и POSTHOG_PROJECT_ID — забирает дневные цифры игр из PostHog.

В state/apps_kubiki.json (он публичный!) кладём только разметку по номерам отзывов, счётчики,
сводку и темы — без текстов отзывов и ников игроков. Сами тексты видит только владелец после входа в пульт.
"""
import os
import re
import sys
import time
from datetime import datetime

import requests

from factory import llm
from factory import state as st
from factory import telegram as tg

DEPT = "apps_kubiki"
SB_URL = os.environ.get("KUBIKI_SUPABASE_URL", "https://abdocsqqsrqruxtyvany.supabase.co").rstrip("/")
SB_KEY = os.environ.get("KUBIKI_SUPABASE_SECRET", "").strip()
ADMIN = os.environ.get("ADMIN_CHAT_ID", "").strip()
MODEL = "claude-haiku-5-5"
PULT = "https://uyzo.github.io/agent-factory/#ap-fb"
TYPES = ["bug", "idea", "praise", "question", "other"]
TYPE_RU = {"bug": "🐞 баг", "idea": "💡 идея", "praise": "❤️ похвала", "question": "❓ вопрос", "other": "💬 другое"}
GAME_RU = {"kubiki": "Кубики", "vyhod": "Выход", "kvartal": "Квартал"}
NOTIFY_FROM = 4          # важность, с которой пишем владельцу в Telegram
NOTIFY_MAX_AGE = 2 * 86400   # старые отзывы (первый запуск, разбор хвоста) в Telegram не шлём
MAX_NEW_PER_RUN = 60     # за один запуск размечаем не больше (остальные — в следующий раз)


def game_of(body):
    """Игра отзыва по пометке в начале текста: [Выход, уровень 12], [Квартал, круг 5]; без пометки — Кубики."""
    m = re.match(r"^\[(Выход|Квартал)([^\]]*)\]\s*", body or "")
    if not m:
        return "kubiki", body or ""
    return ("vyhod" if m.group(1) == "Выход" else "kvartal"), body[m.end():]


def fetch_feedback():
    r = requests.get(f"{SB_URL}/rest/v1/feedback", timeout=30,
                     params={"select": "id,kind,body,status,at", "order": "at.desc", "limit": "300"},
                     # новый ключ sb_secret_… идёт только в apikey; старый service_role (JWT) — ещё и в Authorization
                     headers={"apikey": SB_KEY, **({"Authorization": f"Bearer {SB_KEY}"} if SB_KEY.startswith("eyJ") else {})})
    if r.status_code != 200:
        raise RuntimeError(f"Supabase {r.status_code}: {r.text[:200]}")
    out = []
    for f in r.json():
        g, text = game_of(f["body"])
        out.append({**f, "game": g, "text": text})
    return out


ITEM = {"type": "object", "additionalProperties": False,
        "required": ["id", "type", "importance", "duplicate_of"],
        "properties": {"id": {"type": "integer"}, "type": {"type": "string", "enum": TYPES},
                       "importance": {"type": "integer"}, "duplicate_of": {"type": "integer"}}}
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["items", "summary", "themes"],
          "properties": {
              "items": {"type": "array", "items": ITEM},
              "summary": {"type": "string"},
              "themes": {"type": "array", "items": {
                  "type": "object", "additionalProperties": False,
                  "required": ["title", "type", "count", "importance"],
                  "properties": {"title": {"type": "string"}, "type": {"type": "string", "enum": TYPES},
                                 "count": {"type": "integer"}, "importance": {"type": "integer"}}}}}}

SYSTEM = (
    "Ты сортировщик отзывов игроков в мобильные игры «Кубики» (блок-головоломка 8×8), «Кубики: Выход» "
    "(головоломка с уровнями: блоки уводят в ворота своего цвета) и «Кубики: Квартал» (экономическая игра). "
    "Тебе дают отзывы: NEW — новые, их надо разметить; OLD — уже размеченные, для поиска дублей и сводки.\n"
    "Для КАЖДОГО отзыва из NEW верни: type — bug (что-то не работает), idea (предложение), praise (похвала), "
    "question (вопрос, непонимание правил), other; importance 1–5: 5 — игра ломается, теряется прогресс или "
    "много людей об одном и том же; 4 — серьёзно мешает играть или очень ценная идея; 3 — заметно; 2 — мелочь; "
    "1 — шум, спам, бессмыслица. duplicate_of — номер более раннего отзыва (NEW или OLD) про то же самое, иначе 0.\n"
    "summary — сводка по ВСЕМ отзывам для владельца, 2–4 простых предложения по-русски: что болит сильнее всего "
    "и что сделать первым. themes — до 6 главных тем (title до 60 символов, count — сколько отзывов, importance).\n"
    "В summary и themes НЕ пиши ники, имена, контакты и дословные цитаты — только суть своими словами."
)


def line(f, tag=None):
    t = re.sub(r"\s+", " ", f["text"])[:300]
    extra = f" [{tag['type']}, важность {tag['importance']}]" if tag else ""
    return f"#{f['id']} ({GAME_RU[f['game']]}, игрок отметил: {f['kind']}{extra}): {t}"


def triage(s, fb):
    tags = s.setdefault("tags", {})
    new = [f for f in reversed(fb) if str(f["id"]) not in tags][:MAX_NEW_PER_RUN]   # старые — первыми
    if not new:
        return []
    old = [f for f in fb if str(f["id"]) in tags][:150]
    user = ("NEW:\n" + "\n".join(line(f) for f in new) +
            "\n\nOLD:\n" + ("\n".join(line(f, tags[str(f["id"])]) for f in old) or "—"))
    res = llm.ask_json(MODEL, SYSTEM, user, SCHEMA, st.month_cost(s), max_tokens=6000)
    ids = {f["id"] for f in fb}
    got = {}
    for it in res["items"]:
        if it["id"] not in {f["id"] for f in new}:
            continue
        dup = it["duplicate_of"] if it["duplicate_of"] in ids and it["duplicate_of"] != it["id"] else 0
        got[it["id"]] = {"type": it["type"], "importance": max(1, min(5, it["importance"])), "dup": dup}
    for f in new:   # что модель пропустила — разметим в следующий раз
        if f["id"] in got:
            tags[str(f["id"])] = {**got[f["id"]], "game": f["game"], "at": f["at"][:10]}
    s["summary"] = {"text": res["summary"].strip(), "themes": res["themes"][:6], "at": int(time.time())}
    return [f for f in new if f["id"] in got]


def age(f):
    try:
        return time.time() - datetime.fromisoformat(f["at"].replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0


def notify(s, fresh):
    if not ADMIN:
        return
    tags, sent = s["tags"], set(s.get("notified", []))
    hot = [f for f in fresh if tags[str(f["id"])]["importance"] >= NOTIFY_FROM
           and not tags[str(f["id"])]["dup"] and f["id"] not in sent and age(f) < NOTIFY_MAX_AGE]
    if not hot:
        return
    hot.sort(key=lambda f: -tags[str(f["id"])]["importance"])
    rows = [f"{'🔴' if tags[str(f['id'])]['importance'] == 5 else '🟠'} <b>{GAME_RU[f['game']]}</b> · "
            f"{TYPE_RU[tags[str(f['id'])]['type']]} · важность {tags[str(f['id'])]['importance']}\n"
            f"{tg.esc(f['text'][:400])}" for f in hot[:5]]
    more = f"\n\n…и ещё {len(hot) - 5}" if len(hot) > 5 else ""
    tg.send(ADMIN, "📱 <b>Важные отзывы игроков</b>\n\n" + "\n\n".join(rows) + more +
            f"\n\n<a href=\"{PULT}\">Все отзывы в пульте →</a>", preview=False)
    s["notified"] = (s.get("notified", []) + [f["id"] for f in hot])[-500:]


def counts(s, fb):
    tags = s.get("tags", {})
    c = {"total": len(fb), "new": sum(f["status"] == "new" for f in fb), "by_type": {}, "by_game": {},
         "important_open": 0, "dups": 0}
    for f in fb:
        t = tags.get(str(f["id"]))
        c["by_game"][f["game"]] = c["by_game"].get(f["game"], 0) + 1
        if not t:
            continue
        c["by_type"][t["type"]] = c["by_type"].get(t["type"], 0) + 1
        c["dups"] += bool(t["dup"])
        c["important_open"] += t["importance"] >= NOTIFY_FROM and f["status"] != "done" and not t["dup"]
    c["unsorted"] = sum(str(f["id"]) not in tags for f in fb)
    s["counts"] = c
    # разметка только живых отзывов (удалённые из базы — убираем)
    live = {str(f["id"]) for f in fb}
    s["tags"] = {k: v for k, v in tags.items() if k in live}


def posthog(s):
    """Дневные события и игроки из PostHog за 30 дней (если владелец подключил PostHog)."""
    key, pid = os.environ.get("POSTHOG_PERSONAL_KEY", "").strip(), os.environ.get("POSTHOG_PROJECT_ID", "").strip()
    if not key or not pid:
        s["posthog"] = {"connected": False}
        return
    host = (os.environ.get("POSTHOG_HOST", "").strip() or "https://eu.posthog.com").rstrip("/")
    q = ("SELECT toDate(timestamp) AS d, count() AS events, count(DISTINCT person_id) AS users, "
         "countIf(event = '$pageview') AS views FROM events "
         "WHERE timestamp > now() - INTERVAL 30 DAY GROUP BY d ORDER BY d")
    r = requests.post(f"{host}/api/projects/{pid}/query/", timeout=60, headers={"Authorization": f"Bearer {key}"},
                      json={"query": {"kind": "HogQLQuery", "query": q}})
    if r.status_code != 200:
        raise RuntimeError(f"PostHog {r.status_code}: {r.text[:200]}")
    rows = r.json().get("results", [])
    s["posthog"] = {"connected": True, "at": int(time.time()), "host": host,
                    "days": [{"d": str(d)[:10], "events": e, "users": u, "views": v} for d, e, u, v in rows]}


def main():
    s = st.load(DEPT)
    s["last_run"] = int(time.time())
    errors = []
    if not SB_KEY:
        s["status"] = "no_key"
        print("[apps] нет секрета KUBIKI_SUPABASE_SECRET — сортировщик ждёт подключения")
    else:
        try:
            fb = fetch_feedback()
            fresh = triage(s, fb)
            counts(s, fb)
            s["status"] = "ok"
            if fresh:
                s["sorted_total"] = s.get("sorted_total", 0) + len(fresh)
                st.event(s, "triage", f"разобрал новых отзывов: {len(fresh)}")
                try:
                    notify(s, fresh)
                except Exception as e:
                    errors.append(f"telegram: {e}")
            print(f"[apps] отзывов {len(fb)}, новых размечено {len(fresh)}")
        except Exception as e:
            s["status"] = "error"
            errors.append(f"отзывы: {e}")
    try:
        posthog(s)
    except Exception as e:
        errors.append(f"posthog: {e}")
    s["errors"] = [e[:300] for e in errors]
    st.save(DEPT, s)
    for e in errors:
        print(f"[error] {e}")
    return 1 if errors and s.get("status") == "error" else 0


if __name__ == "__main__":
    sys.exit(main())
