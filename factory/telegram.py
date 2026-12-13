"""Минимальный клиент Telegram Bot API."""
import html
import os

import requests

TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")


def call(method, **params):
    r = requests.post(f"https://api.telegram.org/bot{TOKEN}/{method}", json=params, timeout=30)
    data = r.json()
    if not data.get("ok"):
        raise RuntimeError(f"Telegram {method}: {data.get('description')}")
    return data["result"]


def esc(text):
    return html.escape(text or "", quote=False)


def send(chat_id, text, buttons=None, preview=True):
    params = dict(chat_id=chat_id, text=text, parse_mode="HTML",
                  link_preview_options={"is_disabled": not preview})
    if buttons:
        params["reply_markup"] = {"inline_keyboard": buttons}
    return call("sendMessage", **params)


def edit(chat_id, message_id, text):
    try:
        call("editMessageText", chat_id=chat_id, message_id=message_id, text=text,
             parse_mode="HTML", link_preview_options={"is_disabled": True})
    except RuntimeError:
        pass  # сообщение могло быть удалено или не изменилось


def answer(callback_id, text=""):
    try:
        call("answerCallbackQuery", callback_query_id=callback_id, text=text)
    except RuntimeError:
        pass  # кнопка устарела (>48ч) — не страшно


def updates(offset):
    return call("getUpdates", offset=offset, timeout=0,
                allowed_updates=["message", "callback_query"])
