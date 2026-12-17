"""Кросспостинг роликов Reels в Threads и YouTube Shorts — только официальные API.

Ключи живут в секретах GitHub (в код и state не пишем):
  THREADS_TOKEN — долгий токен Threads (threads_basic + threads_content_publish), живёт 60 дней;
  YOUTUBE_CLIENT_ID / YOUTUBE_CLIENT_SECRET / YOUTUBE_REFRESH_TOKEN — доступ на загрузку (youtube.upload).
Нет ключа — площадка просто пропускается.
"""
import html
import os
import re
import time

import requests

from factory import state as st

TH = "https://graph.threads.net/v1.0"
TH_TOKEN = os.environ.get("THREADS_TOKEN", "").strip()
YT = {k: os.environ.get(f"YOUTUBE_{k}", "").strip() for k in ("CLIENT_ID", "CLIENT_SECRET", "REFRESH_TOKEN")}
EMOJI = re.compile("[\U00010000-\U0010FFFF]")


def _plain(text, cfg):
    t = re.sub(r"<a [^>]*>(.*?)</a>", r"\1", text or "", flags=re.S)
    t = html.unescape(re.sub(r"<[^>]+>", "", t))
    return t.replace(cfg.get("footer", ""), "").strip()


def _th(method, path, **params):
    r = requests.request(method, f"{TH}/{path}", params={**params, "access_token": TH_TOKEN}, timeout=60).json()
    if "error" in r:
        raise RuntimeError(f"Threads: {r['error'].get('message', r['error'])}")
    return r


def threads(cfg, draft, video_url):
    """Ролик в Threads (тот же mp4, что ушёл в Instagram). Возвращает ссылку."""
    tg_link = f"t.me/{cfg['channel'].lstrip('@')}"
    text = f"{draft.get('title', '')}\n\n{draft.get('ru_text') or ''}".strip()
    text = (text[:500 - len(tg_link) - 6].rsplit(" ", 1)[0] + "…" if len(text) > 500 - len(tg_link) - 4 else text)
    box = _th("POST", "me/threads", media_type="VIDEO", video_url=video_url, text=f"{text}\n\n📲 {tg_link}")["id"]
    for _ in range(60):  # Threads сам скачивает и обрабатывает видео
        status = _th("GET", box, fields="status,error_message")
        if status.get("status") == "FINISHED":
            break
        if status.get("status") in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"Threads: {status.get('error_message') or status['status']}")
        time.sleep(5)
    post = _th("POST", "me/threads_publish", creation_id=box)["id"]
    return _th("GET", post, fields="permalink").get("permalink", "")


def youtube(cfg, draft, video_url):
    """Ролик в YouTube Shorts (вертикальный, короче 3 минут). Возвращает (ссылка, приватность)."""
    tok = requests.post("https://oauth2.googleapis.com/token", timeout=30, data={
        "client_id": YT["CLIENT_ID"], "client_secret": YT["CLIENT_SECRET"],
        "refresh_token": YT["REFRESH_TOKEN"], "grant_type": "refresh_token"}).json()
    if "access_token" not in tok:
        raise RuntimeError(f"YouTube вход: {tok.get('error_description') or tok.get('error')}")
    video = requests.get(video_url, timeout=180).content
    title = re.sub(r"[<>]", "", EMOJI.sub("", draft.get("title", ""))).strip()
    ig = cfg.get("instagram", {})
    desc = (f"{_plain(draft.get('ru_text') or draft.get('text', ''), cfg)}\n\n"
            f"📲 Все новости Узбекистана — в Telegram: https://t.me/{cfg['channel'].lstrip('@')}\n\n"
            + " ".join(ig.get("hashtags", [])))
    meta = {"snippet": {"title": f"{title[:88]} #Shorts", "description": desc[:4900], "categoryId": "25",
                        "tags": [h.lstrip("#") for h in ig.get("hashtags", [])], "defaultLanguage": "ru"},
            "status": {"privacyStatus": "public", "selfDeclaredMadeForKids": False}}
    start = requests.post("https://www.googleapis.com/upload/youtube/v3/videos",
                          params={"uploadType": "resumable", "part": "snippet,status"}, json=meta, timeout=60,
                          headers={"Authorization": f"Bearer {tok['access_token']}",
                                   "X-Upload-Content-Type": "video/mp4",
                                   "X-Upload-Content-Length": str(len(video))})
    if start.status_code != 200:
        raise RuntimeError(f"YouTube: {start.text[:200]}")
    up = requests.put(start.headers["Location"], data=video, headers={"Content-Type": "video/mp4"}, timeout=600)
    if up.status_code not in (200, 201):
        raise RuntimeError(f"YouTube загрузка: {up.text[:200]}")
    res = up.json()
    return f"https://youtube.com/shorts/{res['id']}", res.get("status", {}).get("privacyStatus", "")


def publish(cfg, s, draft):
    """После Instagram — в Threads и YouTube. Возвращает список ошибок (пост в Instagram уже вышел)."""
    c, url, errors = cfg.get("crosspost", {}), (draft.get("ig") or {}).get("video_url"), []
    if not url:
        return errors
    if c.get("threads") and TH_TOKEN and not draft.get("threads"):
        try:
            draft["threads"] = threads(cfg, draft, url) or "ok"
            st.bump(s, "threads_posts")
            st.event(s, "publisher", f"опубликовал в Threads: {draft.get('title', '')}")
        except Exception as e:
            errors.append(e)
    if c.get("youtube") and all(YT.values()) and not draft.get("yt"):
        try:
            link, privacy = youtube(cfg, draft, url)
            draft["yt"] = link
            st.bump(s, "yt_posts")
            note = "" if privacy in ("", "public") else \
                f" (YouTube оставил ролик «{privacy}»: пока проект Google не прошёл проверку, загрузки приватные)"
            st.event(s, "publisher", f"опубликовал в YouTube Shorts: {draft.get('title', '')}{note}")
        except Exception as e:
            errors.append(e)
    return errors
