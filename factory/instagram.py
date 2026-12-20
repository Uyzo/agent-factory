"""Instagram-агент: публикует одобренные посты в Instagram канала через Instagram Graph API.

Формат (config.yaml → instagram.format): "reels" — короткий ролик из картинки (плавный зум,
вертикально 9:16), с trial: true — пробный Reels (его показывают только неподписанным);
"photo" — обычный пост-картинка.

Токен — маркер системного пользователя бизнес-портфолио (срок «Никогда»), лежит только
в секрете GitHub INSTAGRAM_TOKEN. Картинку Instagram забирает по публичной ссылке —
кладём её в репозиторий через hosting.publish_image.
"""
import glob
import html
import io
import json
import os
import random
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
PROBE_VIDEO = "https://uyzo.github.io/agent-factory/img/df6056da708a20b9.mp4"  # уже выложенный ролик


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


def _layer(w, h, lines):
    """Прозрачная PNG-плашка с текстом: lines = [(текст, размер, цвет), ...]."""
    from PIL import Image, ImageDraw
    from factory.images import FONT_BOLD, _font, _wrap
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    y, pad = 0, 60
    for text, size, color in lines:
        f = _font(FONT_BOLD, size)
        for line in _wrap(d, text, f, w - 2 * pad)[:3]:
            tw = d.textlength(line, font=f)
            d.text(((w - tw) / 2, y), line, font=f, fill=color, stroke_width=3, stroke_fill=(0, 0, 0, 200))
            y += int(size * 1.2)
        y += int(size * 0.3)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _music():
    """Случайный трек из assets/music (свободная лицензия); нет треков — тишина."""
    files = sorted(glob.glob(os.path.join(os.path.dirname(__file__), "..", "assets", "music", "*.mp3")))
    return random.choice(files) if files else None


def reel_video(image, hook="", cta="", seconds=8):
    """Картинка → вертикальный ролик 1080×1920 с «цепляющим» началом:
    0–0.5 с — резкий наезд на картинку и выезд заголовка сверху (первые секунды решают),
    дальше — плавное приближение, полоса прогресса снизу, в конце — призыв перейти в Telegram.
    Музыка — из assets/music, если там есть треки."""
    if not shutil.which("ffmpeg"):  # на раннере GitHub ставим по необходимости
        subprocess.run(["sudo", "apt-get", "install", "-y", "-qq", "ffmpeg"], check=True, capture_output=True)
    with tempfile.TemporaryDirectory() as d:
        src, top, bot, out = (os.path.join(d, n) for n in ("in.jpg", "top.png", "bot.png", "out.mp4"))
        with open(src, "wb") as f:
            f.write(image)
        with open(top, "wb") as f:
            f.write(_layer(1080, 400, [("НОВОСТИ УЗБЕКИСТАНА", 38, (0, 181, 226, 255)),
                                       (hook.upper(), 64, (255, 255, 255, 255))] if hook else []))
        with open(bot, "wb") as f:
            f.write(_layer(1080, 260, [(cta, 46, (255, 205, 40, 255))] if cta else []))
        n, hook_f = seconds * 30, 15
        vf = ("[0:v]split[a][b];"
              "[a]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,"
              "gblur=sigma=30,eq=brightness=-0.15[bg];"
              f"[b]scale=2160:2160,zoompan=z='if(lt(on,{hook_f}),1.25-0.25*on/{hook_f},1+0.07*(on-{hook_f})/{n})'"
              ":x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s=1080x1080:fps=30[fg];"
              "[bg][fg]overlay=0:(H-h)/2[v1];"
              "[1:v]format=rgba,fade=in:st=0:d=0.4:alpha=1[top];"
              "[v1][top]overlay=0:'90-160*max(0,1-t/0.45)'[v2];"
              f"[2:v]format=rgba,fade=in:st={seconds - 2.5}:d=0.5:alpha=1[bot];"
              "[v2][bot]overlay=0:H-h-150[v3];"
              f"color=c=0x00B5E2:s=1080x12:r=30:d={seconds}[bar];"
              f"[v3][bar]overlay=x='-w+w*t/{seconds}':y=H-h,format=yuv420p[v]")
        track = _music()
        audio = (["-ss", str(random.randint(0, 20)), "-t", str(seconds), "-i", track] if track else
                 ["-f", "lavfi", "-t", str(seconds), "-i", "anullsrc=r=44100:cl=stereo"])
        af = ["-af", f"volume=0.6,afade=in:d=0.3,afade=out:st={seconds - 1}:d=1"] if track else []
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error",
                        "-loop", "1", "-framerate", "30", "-t", str(seconds), "-i", src,
                        "-loop", "1", "-framerate", "30", "-t", str(seconds), "-i", top,
                        "-loop", "1", "-framerate", "30", "-t", str(seconds), "-i", bot,
                        *audio, "-filter_complex", vf, "-map", "[v]", "-map", "3:a", *af,
                        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-r", "30",
                        "-c:a", "aac", "-t", str(seconds), "-movflags", "+faststart", out],
                       check=True, capture_output=True)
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
            card = hosting._bytes(photo)
            hook = re.sub(r"^\W+", "", draft.get("title", "")).strip()
            video, cover_ms, made = None, None, {}
            if draft.get("image_prompt"):
                try:  # v3: три сцены, переходы, текст по словам (импорт здесь: сбой модуля не трогает остальное)
                    from factory import reels
                    video = reels.make(card, draft["image_prompt"], hook,
                                       draft.get("ru_text") or (draft.get("cover") or [""])[-1],
                                       ig_cfg.get("reel_cta", ""), ig_cfg.get("voice", ""))
                    kind_v, made = "v3", dict(reels.LAST)
                    cover_ms = made.get("cover_ms")
                except Exception as e:
                    st.event(s, "publisher", f"ролик v3 не собрался, делаю простой: {str(e)[:160]}")
            if not video:
                video, kind_v = reel_video(card, hook, ig_cfg.get("reel_cta", "")), "v2"
            url = hosting.publish_file(video, "mp4")
            if not url:
                raise RuntimeError("не удалось выложить ролик по публичной ссылке")
            params = dict(media_type="REELS", video_url=url, caption=text, share_to_feed="true")
            if cover_ms:  # обложка в ленте — кадр с полным заголовком, а не первый кадр со вспышкой
                params["thumb_offset"] = str(cover_ms)
            if ig_cfg.get("trial"):
                params["trial_params"] = json.dumps({"graduation_strategy": "SS_PERFORMANCE"})
            try:
                box = _call("POST", f"{acc}/media", **params)["id"]
                kind = ("trial reel" if ig_cfg.get("trial") else "reel") + " " + kind_v
            except RuntimeError as e:
                if not params.pop("trial_params", None):
                    raise
                s.setdefault("ig", {})["trial_error"] = str(e)[:300]  # причину видно в state и в отчёте
                st.event(s, "publisher", f"пробный Reels не принят: {str(e)[:160]}")
                box = _call("POST", f"{acc}/media", **params)["id"]
                kind = "reel " + kind_v
            _wait(box, "ролик", tries=40, pause=5)
        except Exception as e:  # не вышло с роликом — публикуем картинкой, пост не теряем
            print(f"[warn] Reels не получился: {e} — публикую фото")
            st.event(s, "publisher", f"ролик не получился, публикую фото: {str(e)[:160]}")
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
    if kind != "photo":
        draft["ig"]["video_url"] = url
        if made:
            draft["ig"]["made"] = {k: made.get(k) for k in ("voice", "music", "shots")}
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

    # разовая проверка пробных Reels: создаём контейнеры (НЕ публикуем — неопубликованные
    # Instagram сам удаляет через сутки) в двух вариантах и записываем ответ как есть
    if not ig.get("trial_probe"):
        url = next((m["ig"].get("video_url") for m in s.get("drafts", {}).values()
                    if (m.get("ig") or {}).get("video_url")), None) or PROBE_VIDEO
        res = {}
        for name, extra in (("feed_true", {"share_to_feed": "true"}), ("feed_false", {"share_to_feed": "false"}),
                            ("manual", {"share_to_feed": "false", "grad": "MANUAL"})):
            grad = extra.pop("grad", "SS_PERFORMANCE")
            try:
                box = _call("POST", f"{cfg['instagram']['account_id']}/media", media_type="REELS", video_url=url,
                            caption="test", trial_params=json.dumps({"graduation_strategy": grad}), **extra)
                res[name] = "ok " + box.get("id", "")
            except Exception as e:
                res[name] = str(e)[:300]
        ig["trial_probe"] = res
        st.event(s, "publisher", f"проверка пробных Reels: {res}")

    # просмотры и охват роликов за последние 7 дней — чтобы сравнивать форматы цифрами
    for d in s.get("drafts", {}).values():
        m = d.get("ig") or {}
        if not m.get("id") or time.time() - m.get("ts", 0) > 7 * 86400:
            continue
        base = "views,reach,likes,shares,saved"
        # у роликов ещё и среднее время просмотра (мс): по нему видно, досматривают ли
        extra = ",ig_reels_avg_watch_time" if "reel" in (m.get("kind") or "") else ""
        for metric in ([base + extra, base] if extra else [base]):
            try:
                data = _call("GET", f"{m['id']}/insights", metric=metric)["data"]
                m["stats"] = {x["name"]: (x.get("values") or [{}])[0].get("value", 0) for x in data}
                m.pop("stats_error", None)
                break
            except Exception as e:
                m["stats_error"] = str(e)[:160]
