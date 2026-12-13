"""Вызовы Claude + учёт расходов."""
import json

import anthropic

# $ за 1M токенов (вход, выход)
PRICES = {
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-opus-5-5": (4.00, 20.00),
}
# Модели, для которых включаем серверный фолбэк при отказе
FALLBACK_MODELS = {"claude-opus-5-5", "claude-sonnet-5-5"}

_client = None


def client():
    global _client
    if _client is None:
        _client = anthropic.Anthropic()  # ключ берётся из ANTHROPIC_API_KEY
    return _client


def ask_json(model, system, user, schema, cost, effort=None, max_tokens=8000):
    """Запрос к Claude с ответом строго по JSON-схеме. cost — dict, куда копим расходы."""
    kwargs = dict(
        model=model,
        max_tokens=max_tokens,
        system=system,
        messages=[{"role": "user", "content": user}],
        output_config={"format": {"type": "json_schema", "schema": schema}},
    )
    if effort:
        kwargs["output_config"]["effort"] = effort
    if model in FALLBACK_MODELS:
        kwargs["betas"] = ["server-side-fallback-2026-07-01"]
        kwargs["fallbacks"] = "default"
        resp = client().beta.messages.create(**kwargs)
    else:
        resp = client().messages.create(**kwargs)

    pin, pout = PRICES.get(model, (0, 0))
    usd = (resp.usage.input_tokens * pin + resp.usage.output_tokens * pout) / 1_000_000
    cost["usd"] = round(cost.get("usd", 0) + usd, 6)
    cost["calls"] = cost.get("calls", 0) + 1

    if resp.stop_reason == "refusal":
        raise RuntimeError("Модель отказалась отвечать")
    if resp.stop_reason == "max_tokens":
        raise RuntimeError("Ответ обрезан по max_tokens")
    text = next(b.text for b in resp.content if b.type == "text")
    return json.loads(text)


WEB_SEARCH_USD = 0.01  # $10 за 1000 поисков


def research(model, system, user, cost, max_searches=5, max_tokens=8000):
    """Свободный ответ Claude с веб-поиском (серверный инструмент Anthropic). Возвращает текст."""
    messages = [{"role": "user", "content": user}]
    tools = [{"type": "web_search_20260318", "name": "web_search", "max_uses": max_searches}]
    for _ in range(4):  # pause_turn: длинный поиск продолжаем ещё раз
        try:
            resp = client().messages.create(model=model, max_tokens=max_tokens, system=system,
                                            messages=messages, tools=tools)
        except anthropic.BadRequestError:
            if tools[0]["type"] == "web_search_20250305":
                raise
            tools[0]["type"] = "web_search_20250305"  # модель без новой версии поиска
            continue
        pin, pout = PRICES.get(model, (0, 0))
        searches = getattr(getattr(resp.usage, "server_tool_use", None), "web_search_requests", 0) or 0
        usd = (resp.usage.input_tokens * pin + resp.usage.output_tokens * pout) / 1_000_000 \
            + searches * WEB_SEARCH_USD
        cost["usd"] = round(cost.get("usd", 0) + usd, 6)
        cost["calls"] = cost.get("calls", 0) + 1
        if resp.stop_reason == "refusal":
            raise RuntimeError("Модель отказалась отвечать")
        if resp.stop_reason != "pause_turn":
            break
        messages.append({"role": "assistant", "content": resp.content})
    return "\n".join(b.text for b in resp.content if b.type == "text")
