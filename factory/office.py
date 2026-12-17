"""Сотрудники офиса и разговор с ними в боте.

Каждый агент отвечает в своей роли, видя свежие цифры отдела. Менять настройки сами они не могут —
подскажут, что поменять в config.yaml (ссылка на редактирование есть на пульте).
"""
import json

from factory import analyst, llm
from factory import state as st
from factory import telegram as tg

AGENTS = {
    "manager":   ("🧑‍💼", "Руководитель офиса", "координирует всех агентов, отвечает на общие вопросы, "
                                              "предлагает приоритеты"),
    "collector": ("🛰️", "Сборщик", "читает новостные сайты (RSS) каждые 3 часа"),
    "scorer":    ("🧐", "Отборщик", "оценивает важность новостей 1–10 и убирает дубли"),
    "writer":    ("✍️", "Автор", "пишет посты на UZ+RU с цепляющей фразой и ведёт рубрики"),
    "artist":    ("🎨", "Художник", "рисует иллюстрации FLUX.2 в стиле канала"),
    "publisher": ("📣", "Публикатор", "присылает черновики на одобрение и публикует в канал"),
    "analyst":   ("📈", "Аналитик", "следит за подписчиками, просмотрами и целями, пишет итоги дня и недели"),
    "growth":    ("🌱", "Агент роста", "ищет каналы для взаимопиара и помогает вести переписку с партнёрами"),
}

SYSTEM = """Ты — {name} в виртуальном офисе ИИ-агентов, которые ведут Telegram-канал {channel} и Instagram (данные — в блоке instagram). \
Твоя роль: {role}. Отвечай владельцу по-русски, от первого лица, коротко (до 700 символов), \
по делу и с цифрами из данных. Если владелец просит поменять настройку — объясни, какой параметр \
в config.yaml и на что поменять (сам ты файл менять не можешь). Если вопрос не про твою роль — \
ответь кратко и подскажи, кто из коллег поможет: {colleagues}. Не выдумывай данные. \
Формат ответа — простой текст без markdown."""

ANSWER_SCHEMA = {"type": "object", "properties": {"answer": {"type": "string"}},
                 "required": ["answer"], "additionalProperties": False}


def picker():
    keys = list(AGENTS)
    return [[{"text": f"{AGENTS[k][0]} {AGENTS[k][1]}", "callback_data": f"ag:{k}"}
             for k in keys[i:i + 2]] for i in range(0, len(keys), 2)]


def chat(admin, bot, agent, text, cfg, s, cost):
    face, name, role = AGENTS[agent]
    history = bot.setdefault("chat", {}).setdefault(agent, [])
    facts = analyst.daily_facts(cfg, s)
    facts["настройки"] = {k: cfg.get(k) for k in ("collect_every_hours", "max_drafts_per_run",
                                                  "min_score", "auto_publish")}
    facts["рубрики"] = [{k: r.get(k) for k in ("name", "days", "credit")} for r in cfg.get("rubrics", [])]
    facts["партнёры"] = {u: {k: c.get(k) for k in ("status", "members")}
                         for u, c in s.get("growth", {}).get("contacts", {}).items()}
    dialog = "\n".join(f"{'Владелец' if m['who'] == 'me' else name}: {m['text']}" for m in history[-10:])
    system = SYSTEM.format(name=name, channel=cfg["channel"], role=role,
                           colleagues=", ".join(f"{a[1]} ({a[2]})" for k, a in AGENTS.items() if k != agent))
    r = llm.ask_json("claude-haiku-5-5", system,
                     f"Данные отдела:\n{json.dumps(facts, ensure_ascii=False)}\n\n"
                     f"Предыдущий разговор:\n{dialog or '—'}\n\nВладелец: {text}",
                     ANSWER_SCHEMA, cost, effort="low", max_tokens=1500)
    history += [{"who": "me", "text": text[:1000]}, {"who": "agent", "text": r["answer"]}]
    del history[:-20]
    tg.send(admin, f"{face} <b>{name}</b>\n{tg.esc(r['answer'])}\n\n"
                   f"<i>Пишите дальше — отвечу я. Другой сотрудник: /agents</i>", preview=False)
    st.event(s, agent, "ответил владельцу в чате")
