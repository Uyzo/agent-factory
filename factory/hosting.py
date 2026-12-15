"""Хостинг картинок опубликованных постов в самом репозитории (docs/img → GitHub).

Зачем: у ботов подпись к фото ограничена 1024 символами, а наш пост длиннее. Приём больших
каналов — текстовое сообщение, над которым показано превью картинки по ссылке
(link_preview_options.show_above_text). Для этого картинке нужен публичный адрес.
Храним только картинки опубликованных постов (2–5 в день, ~150 КБ) — бесплатно.
"""
import hashlib
import os
import subprocess
import time

import requests

from factory import telegram as tg

ROOT = os.path.dirname(os.path.dirname(__file__))
REPO = os.environ.get("GITHUB_REPOSITORY", "Uyzo/agent-factory")


def _bytes(photo):
    if isinstance(photo, bytes):
        return photo
    path = tg.call("getFile", file_id=photo)["file_path"]
    r = requests.get(f"https://api.telegram.org/file/bot{tg.TOKEN}/{path}", timeout=60)
    r.raise_for_status()
    return r.content


def _git(*args, check=True):
    return subprocess.run(["git", "-c", "user.name=agent-factory-bot",
                    "-c", "user.email=actions@users.noreply.github.com", *args],
                   cwd=ROOT, check=check, capture_output=True, text=True)


def publish_image(photo):
    """Кладёт картинку в репозиторий и возвращает её публичный URL (или None при ошибке)."""
    try:
        return publish_file(_bytes(photo), "jpg")
    except Exception as e:
        print(f"[warn] хостинг картинки: {e}")
        return None


def publish_file(data, ext):
    """Файл (картинка .jpg или ролик .mp4) → публичный URL в репозитории (или None)."""
    try:
        name = hashlib.sha1(data).hexdigest()[:16] + "." + ext
        rel = f"docs/img/{name}"
        os.makedirs(os.path.join(ROOT, "docs/img"), exist_ok=True)
        with open(os.path.join(ROOT, rel), "wb") as f:
            f.write(data)
        _git("add", rel)
        _git("commit", "-m", f"img: {name}", check=False)  # уже была — не страшно
        _git("pull", "--rebase", "--autostash", "-q")
        _git("push", "-q")
        url = f"https://raw.githubusercontent.com/{REPO}/main/{rel}"
        tries = 20
        if ext == "mp4":  # видео — через GitHub Pages: там правильный тип video/mp4 для Instagram
            owner, repo = REPO.split("/")
            url, tries = f"https://{owner.lower()}.github.io/{repo}/img/{name}", 90
        for _ in range(tries):  # ждём, пока файл станет доступен по ссылке
            if requests.head(url, timeout=10).status_code == 200:
                return url
            time.sleep(2)
        print("[warn] картинка не появилась по ссылке вовремя")
    except Exception as e:
        print(f"[warn] хостинг картинки: {e} {getattr(e, 'stderr', '')}")
    return None
