"""Instagram-агент: публикует одобренные посты в @tashkent_life_today через Instagram Graph API.

Токен — маркер системного пользователя бизнес-портфолио (срок «Никогда»), лежит только
в секрете GitHub INSTAGRAM_TOKEN. Картинку Instagram забирает по публичной ссылке —
кладём её в репозиторий через hosting.publish_image.
"""
import html
import os
import re
import time

import requests

from factory import hosting
from factory import state as st

TOKEN = os.environ.get("INSTAGRAM_TOKEN", "")
API = "https://graph.facebook.com/v21.0"


def available(cfg):
    return bool(TOKEN and cfg.get("instagram", {}).get("enabled") and cfg["instagram"].get("account_id"))


def _call(method, path, **params):
    # токен в заголовке, а не в адресе — чтобы он не попал в тексты ошибок и логи
    fn = requests.get if method == "GET" else requests.post
    r = fn(f"{API}/{path}", params=params, headers={"Authorization": f"Bearer {TOKEN}"}, timeout=60)
    data = r.json()
    if "error" in data:
        e = data["error"]
        raise RuntimeError(f"Instagram: {e.get('message', '')} (код {e.get('code')})")
    return data


def profile(cfg):
    return _call("GET", cfg["instagram"]["account_id"], fields="username,followers_count,media_count")


def caption(text, cfg):
    """Текст поста из Telegram → подпись Instagram: без HTML, ссылки словами, + хэштеги."""
    ig = cfg["instagram"]
    t = re.sub(r"<a [^>]*>(.*?)</a>", r"\1", text, flags=re.S)
    t = html.unescape(re.sub(r"<[^>]+>", "", t))
    t = t.replace(cfg.get("footer", ""), "").strip()
    t += "\n\n" + ig.get("cta", "")
    t += "\n\n" + " ".join(ig.get("hashtags", []))
    return t.strip()[:2200]


def publish(cfg, s, draft, photo):
    """Публикует фото с подписью. Возвращает ссылку на пост."""
    url = hosting.publish_image(photo)
    if not url:
        raise RuntimeError("не удалось выложить картинку по публичной ссылке")
    acc = cfg["instagram"]["account_id"]
    box = _call("POST", f"{acc}/media", image_url=url, caption=caption(draft["text"], cfg))["id"]
    for _ in range(15):  # Instagram сначала скачивает и обрабатывает картинку
        status = _call("GET", box, fields="status_code").get("status_code")
        if status == "FINISHED":
            break
        if status == "ERROR":
            raise RuntimeError("Instagram не смог обработать картинку")
        time.sleep(3)
    media_id = _call("POST", f"{acc}/media_publish", creation_id=box)["id"]
    link = _call("GET", media_id, fields="permalink").get("permalink", "")
    draft["ig"] = {"id": media_id, "link": link, "ts": time.time()}
    ig = s.setdefault("ig", {})
    ig["posts"] = ig.get("posts", 0) + 1
    st.event(s, "publisher", f"опубликовал в Instagram: {draft.get('title', '')}")
    return link


def track(cfg, s):
    """Раз в час — подписчики и число постов Instagram (для пульта и отчётов)."""
    if not available(cfg):
        return
    ig = s.setdefault("ig", {})
    if time.time() - ig.get("checked", 0) < 3600:
        return
    p = profile(cfg)
    ig.update(checked=time.time(), username=p.get("username"),
              followers=p.get("followers_count", 0), media=p.get("media_count", 0))
    hist = ig.setdefault("history", {})
    hist[st.today()] = ig["followers"]
    for k in sorted(hist)[:-120]:
        del hist[k]
