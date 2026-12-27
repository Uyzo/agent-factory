"""Замер расхода автора: сколько токенов в запросе (count_tokens бесплатный) и сравнение настроек на 2 статьях.
Ничего не публикует. Запуск — workflow daily-preview с only=cost."""
import json
import os
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import run  # noqa: E402
from departments.news_uz import pipeline  # noqa: E402
from factory import llm, sources  # noqa: E402
from factory import state as st  # noqa: E402

cfg, s = run.load_cfg("news_uz"), st.load("news_uz")
M = cfg["models"]["writer_model"]
c = llm.client()


def count(system, user, schema=None):
    k = {"output_config": {"format": {"type": "json_schema", "schema": schema}}} if schema else {}
    return c.messages.count_tokens(model=M, system=system, messages=[{"role": "user", "content": user}], **k).input_tokens


base = count("x", "x")
print("@@TOK инструкция", count(cfg["writer_prompt"], "x") - base, "тон", count(pipeline.tone(cfg, "curious"), "x") - base)
try:
    print("@@TOK схема", count("x", "x", pipeline.POST_SCHEMA) - base)
except Exception as e:
    print("@@TOK схема", str(e)[:120])
rows, news = [], [d for d in s["drafts"].values() if d.get("topic") and d["link"].startswith("http")][-14:]
for d in news:
    body = sources.article_text(d["link"], 6000)
    if len(body) > 200:
        rows.append((len(body), count("x", body) - base, d, body))
print("@@TOK статьи: знаков", sorted(r[0] for r in rows), "токенов", sorted(r[1] for r in rows), "медиана", statistics.median(r[1] for r in rows))
rows.sort(key=lambda r: -r[0])
pick = [rows[1], rows[len(rows) // 2]]
os.makedirs("preview", exist_ok=True)
out = open("preview/cost.md", "w", encoding="utf-8")
total = {}
for size, _, d, body in pick:
    out.write(f"\n\n######## {d['title']} [{d['topic']}] {size} знаков\n")
    for name, model, effort, limit in (("сейчас", M, "medium", 6000), ("экономно", M, "low", 2800), ("Haiku", cfg["models"]["light_model"], "medium", 6000)):
        cost = {}
        mat = json.dumps({"title": d["title"], "source": "источник", "text": body[:limit]}, ensure_ascii=False)
        try:
            p = llm.ask_json(model, cfg["writer_prompt"] + pipeline.tone(cfg, d["topic"]), f"Материал:\n{mat}", pipeline.POST_SCHEMA, cost, effort=effort, max_tokens=4000)
        except Exception as e:
            p = {"ошибка": str(e)[:200]}
        total["usd"] = total.get("usd", 0) + cost.get("usd", 0)
        print("@@COST", name, d["topic"], size, cost)
        out.write(f"\n--- {name} ${cost.get('usd')}\n" + json.dumps(p, ensure_ascii=False, indent=1))
print("@@COST итого", total)
