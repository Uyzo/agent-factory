"""Минимальный клиент Telegram Bot API."""
import html
import json
import os
import re
import time

import requests

TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")


def split(chat_id):
    """Адрес «чат:тема» (тема в группе-редакции) → (чат, id темы или None)."""
    m = re.fullmatch(r"(-?\d+):(\d+)", str(chat_id))
    return (m.group(1), int(m.group(2))) if m else (chat_id, None)


def call(method, **params):
    url = f"https://api.telegram.org/bot{TOKEN}/{method}"
    if "chat_id" in params:
        params["chat_id"], thread = split(params["chat_id"])
        if thread and (method.startswith("send") or method == "copyMessage"):
            params["message_thread_id"] = thread
    try:
        r = requests.post(url, json=params, timeout=30)
    except requests.ConnectionError:
        # повторяем один раз; публикацию в канал не повторяем, чтобы не было дублей
        if method.startswith("send") and str(params.get("chat_id", "")).startswith(("@", "-100")):
            raise
        time.sleep(3)
        r = requests.post(url, json=params, timeout=30)
    data = r.json()
    wait = (data.get("parameters") or {}).get("retry_after")
    if not data.get("ok") and wait and wait <= 60:  # «Too Many Requests» — ждём и повторяем один раз
        time.sleep(wait + 1)
        data = requests.post(url, json=params, timeout=30).json()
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


def send_video(chat_id, video, caption=""):
    chat, thread = split(chat_id)
    data = {"chat_id": chat, "caption": caption, "parse_mode": "HTML", "supports_streaming": "true"}
    if thread:
        data["message_thread_id"] = thread
    r = requests.post(f"https://api.telegram.org/bot{TOKEN}/sendVideo", data=data,
                      files={"video": ("reel.mp4", video, "video/mp4")}, timeout=120).json()
    if not r.get("ok"):
        raise RuntimeError(f"Telegram sendVideo: {r.get('description')}")
    return r["result"]


def send_post(chat_id, text, photo=None, buttons=None, meta=None):
    """Пост с картинкой (bytes или file_id) или без.
    Возвращает (id сообщения с кнопками, file_id картинки).
    meta (dict): сюда кладём photo_msg — id отдельного сообщения с картинкой у длинных постов."""
    if not photo:
        return send(chat_id, text, buttons)["message_id"], None
    fits = len(text) <= CAPTION_LIMIT
    chat, thread = split(chat_id)
    data = {"chat_id": chat, "parse_mode": "HTML"}
    if thread:
        data["message_thread_id"] = thread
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
    if meta is not None:
        meta["photo_msg"] = msg["message_id"]
    return send(chat_id, text, buttons, preview=False)["message_id"], file_id


def set_buttons(chat_id, message_id, buttons):
    try:
        call("editMessageReplyMarkup", chat_id=chat_id, message_id=message_id,
             reply_markup={"inline_keyboard": buttons})
    except RuntimeError:
        pass


def delete(chat_id, message_id):
    try:
        call("deleteMessage", chat_id=chat_id, message_id=message_id)
        return True
    except RuntimeError:
        return False  # старше 48 часов или уже удалено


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
