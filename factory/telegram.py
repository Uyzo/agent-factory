"""Минимальный клиент Telegram Bot API."""
import html
import json
import os
import time

import requests

TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")


def call(method, **params):
    url = f"https://api.telegram.org/bot{TOKEN}/{method}"
    try:
        r = requests.post(url, json=params, timeout=30)
    except requests.ConnectionError:
        # повторяем один раз; публикацию в канал не повторяем, чтобы не было дублей
        if method.startswith("send") and str(params.get("chat_id", "")).startswith("@"):
            raise
        time.sleep(3)
        r = requests.post(url, json=params, timeout=30)
    data = r.json()
    if not data.get("ok"):
        raise RuntimeError(f"Telegram {method}: {data.get('description')}")
    return data["result"]


def esc(text):
    return html.escape(text or "", quote=False)


def send(chat_id, text, buttons=None, preview=True, image_url=None):
    """image_url: показать картинку по ссылке над текстом — пост одним сообщением."""
    lp = ({"url": image_url, "show_above_text": True, "prefer_large_media": True}
          if image_url else {"is_disabled": not preview})
    params = dict(chat_id=chat_id, text=text, parse_mode="HTML", link_preview_options=lp)
    if buttons:
        params["reply_markup"] = {"inline_keyboard": buttons}
    return call("sendMessage", **params)


CAPTION_LIMIT = 1024  # лимит подписи к фото у ботов


def send_post(chat_id, text, photo=None, buttons=None):
    """Пост с картинкой (bytes или file_id) или без.
    Возвращает (id сообщения с кнопками, file_id картинки)."""
    if not photo:
        return send(chat_id, text, buttons)["message_id"], None
    fits = len(text) <= CAPTION_LIMIT
    data = {"chat_id": chat_id, "parse_mode": "HTML"}
    if fits:
        data["caption"] = text
        if buttons:
            data["reply_markup"] = json.dumps({"inline_keyboard": buttons})
    if isinstance(photo, bytes):
        r = requests.post(f"https://api.telegram.org/bot{TOKEN}/sendPhoto", data=data,
                          files={"photo": ("post.jpg", photo, "image/jpeg")}, timeout=60).json()
        if not r.get("ok"):
            raise RuntimeError(f"Telegram sendPhoto: {r.get('description')}")
        msg = r["result"]
    else:
        msg = call("sendPhoto", photo=photo, **{k: (json.loads(v) if k == "reply_markup" else v)
                                                for k, v in data.items()})
    file_id = msg["photo"][-1]["file_id"]
    if fits:
        return msg["message_id"], file_id
    # длинный текст: картинка отдельно, текст с кнопками следом
    return send(chat_id, text, buttons, preview=False)["message_id"], file_id


def set_buttons(chat_id, message_id, buttons):
    try:
        call("editMessageReplyMarkup", chat_id=chat_id, message_id=message_id,
             reply_markup={"inline_keyboard": buttons})
    except RuntimeError:
        pass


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
                allowed_updates=["message", "callback_query", "chat_member"])
