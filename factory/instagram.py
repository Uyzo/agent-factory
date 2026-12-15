"""Instagram-агент: публикует одобренные посты в Instagram канала через Instagram Graph API.

Формат (config.yaml → instagram.format): "reels" — короткий ролик из картинки (плавный зум,
вертикально 9:16), с trial: true — пробный Reels (его показывают только неподписанным);
"photo" — обычный пост-картинка.

Токен — маркер системного пользователя бизнес-портфолио (срок «Никогда»), лежит только
в секрете GitHub INSTAGRAM_TOKEN. Картинку Instagram забирает по публичной ссылке —
кладём её в репозиторий через hosting.publish_image.
"""
import html
import json
import os
import re
import shutil
import subprocess
import tempfile
import time

import requests

from factory import hosting
from factory import state as st

TOKEN = os.environ.get("INSTAGRAM_TOKEN", "")
API = "https://graph.facebook.com/v23.0"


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


def reel_video(image, seconds=6):
    """Картинка → вертикальный ролик 1080×1920: размытый фон + картинка с плавным приближением."""
    if not shutil.which("ffmpeg"):  # на раннере GitHub ставим по необходимости
        subprocess.run(["sudo", "apt-get", "install", "-y", "-qq", "ffmpeg"], check=True, capture_output=True)
    with tempfile.TemporaryDirectory() as d:
        src, out = os.path.join(d, "in.jpg"), os.path.join(d, "out.mp4")
        with open(src, "wb") as f:
            f.write(image)
        n = seconds * 30
        vf = ("[0:v]split[a][b];"
              "[a]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,"
              "gblur=sigma=30,eq=brightness=-0.12[bg];"
              f"[b]scale=2160:2160,zoompan=z='1+0.08*on/{n}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
              ":d=1:s=1080x1080:fps=30[fg];"
              "[bg][fg]overlay=0:(H-h)/2,format=yuv420p[v]")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-loop", "1", "-framerate", "30", "-t", str(seconds),
                        "-i", src, "-f", "lavfi", "-t", str(seconds), "-i", "anullsrc=r=44100:cl=stereo",
                        "-filter_complex", vf, "-map", "[v]", "-map", "1:a", "-c:v", "libx264",
                        "-preset", "veryfast", "-crf", "23", "-r", "30", "-c:a", "aac", "-shortest",
                        "-movflags", "+faststart", out], check=True, capture_output=True)
        with open(out, "rb") as f:
            return f.read()


def _wait(box, what, tries=15, pause=3):
    for _ in range(tries):  # Instagram сначала скачивает и обрабатывает файл
        r = _call("GET", box, fields="status_code,status")
        if r.get("status_code") == "FINISHED":
            return
        if r.get("status_code") == "ERROR":
            raise RuntimeError(f"Instagram не смог обработать {what}: {r.get('status', '')}")
        time.sleep(pause)
    raise RuntimeError(f"Instagram слишком долго обрабатывает {what}")


def publish(cfg, s, draft, photo):
    """Публикует пост (Reels или фото — по config). Возвращает ссылку на пост."""
    ig_cfg = cfg["instagram"]
    acc, text = ig_cfg["account_id"], caption(draft["text"], cfg)
    kind = "photo"
    if ig_cfg.get("format") == "reels":
        try:
            video = reel_video(hosting._bytes(photo))
            url = hosting.publish_file(video, "mp4")
            if not url:
                raise RuntimeError("не удалось выложить ролик по публичной ссылке")
            params = dict(media_type="REELS", video_url=url, caption=text, share_to_feed="true")
            if ig_cfg.get("trial"):
                params["trial_params"] = json.dumps({"graduation_strategy": "SS_PERFORMANCE"})
            try:
                box = _call("POST", f"{acc}/media", **params)["id"]
                kind = "trial reel" if ig_cfg.get("trial") else "reel"
            except RuntimeError as e:
                if not params.pop("trial_params", None):
                    raise
                print(f"[warn] пробный Reels не принят ({e}) — публикую обычным Reels")
                box = _call("POST", f"{acc}/media", **params)["id"]
                kind = "reel"
            _wait(box, "ролик", tries=40, pause=5)
        except Exception as e:  # не вышло с роликом — публикуем картинкой, пост не теряем
            print(f"[warn] Reels не получился: {e} — публикую фото")
            kind = "photo"
    if kind == "photo":
        url = hosting.publish_image(photo)
        if not url:
            raise RuntimeError("не удалось выложить картинку по публичной ссылке")
        box = _call("POST", f"{acc}/media", image_url=url, caption=text)["id"]
        _wait(box, "картинку")
    media_id = _call("POST", f"{acc}/media_publish", creation_id=box)["id"]
    link = _call("GET", media_id, fields="permalink").get("permalink", "")
    draft["ig"] = {"id": media_id, "link": link, "ts": time.time(), "kind": kind}
    ig = s.setdefault("ig", {})
    ig["posts"] = ig.get("posts", 0) + 1
    st.event(s, "publisher", f"опубликовал в Instagram ({kind}): {draft.get('title', '')}")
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
