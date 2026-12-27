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

# Длинный запрос (веб-поиск) у Haiku 5.5 дороже: свыше 100 тыс. токенов
LONG_PRICES = {"claude-haiku-5-5": (100_000, 0.50, 2.50)}


def price(model, usage):
    """Стоимость ответа в $: обычный вход, запись в кэш (×1.25), чтение из кэша (×0.05 у Sonnet 5.5, ×0.1 у остальных), выход."""
    pin, pout = PRICES.get(model, (0, 0))
    write = getattr(usage, "cache_creation_input_tokens", 0) or 0
    read = getattr(usage, "cache_read_input_tokens", 0) or 0
    limit = LONG_PRICES.get(model)
    if limit and usage.input_tokens + write + read > limit[0]:
        _, pin, pout = limit
    rate = 0.05 if model in ("claude-sonnet-5-5", "claude-opus-5-5") else 0.1
    return (usage.input_tokens * pin + write * pin * 1.25 + read * pin * rate + usage.output_tokens * pout) / 1_000_000


_client = None


def client():
    global _client
    if _client is None:
        _client = anthropic.Anthropic()  # ключ берётся из ANTHROPIC_API_KEY
    return _client


def ask_json(model, system, user, schema, cost, effort=None, max_tokens=8000):
    """Запрос к Claude с ответом строго по JSON-схеме. cost — dict, куда копим расходы.
    system — строка или [общая часть, добавка]: общая часть кэшируется на 5 минут, следующий пост в том же запуске
    читает её почти бесплатно. Для модели текст тот же самый."""
    if isinstance(system, (list, tuple)):
        system = [{"type": "text", "text": system[0], "cache_control": {"type": "ephemeral"}},
                  *({"type": "text", "text": x} for x in system[1:] if x.strip())]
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

    usd = price(model, resp.usage)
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
        searches = getattr(getattr(resp.usage, "server_tool_use", None), "web_search_requests", 0) or 0
        usd = price(model, resp.usage) + searches * WEB_SEARCH_USD
        cost["usd"] = round(cost.get("usd", 0) + usd, 6)
        cost["calls"] = cost.get("calls", 0) + 1
        if resp.stop_reason == "refusal":
            raise RuntimeError("Модель отказалась отвечать")
        if resp.stop_reason != "pause_turn":
            break
        messages.append({"role": "assistant", "content": resp.content})
    return "\n".join(b.text for b in resp.content if b.type == "text")
