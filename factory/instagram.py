"""Instagram-агент: публикует одобренные посты в Instagram канала через Instagram Graph API.

Формат (config.yaml → instagram.format): "reels" — короткий ролик (вертикально 9:16);
"photo" — обычный пост-картинка. Пробные Reels (показ только неподписанным) — блок instagram.trials:
каждый ролик ещё раз пробным с другим началом, и один ролик в день — 4 пробных варианта.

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

from factory import hosting, livetest, styletest
from factory import state as st

TOKEN = os.environ.get("INSTAGRAM_TOKEN", "")
API = "https://graph.facebook.com/v23.0"
PROBE_VIDEO = "https://uyzo.github.io/agent-factory/img/df6056da708a20b9.mp4"  # уже выложенный ролик
RUN = {"reels": 0}  # сколько роликов собрали за этот запуск: пробный не собираем в тот же запуск (лимит 10 мин)


def available(cfg):
    return bool(TOKEN and cfg.get("instagram", {}).get("enabled") and cfg["instagram"].get("account_id"))


def _call(method, path, **params):
    # токен в заголовке, а не в адресе — чтобы он не попал в тексты ошибок и логи
    fn = requests.get if method == "GET" else requests.post
    r = fn(f"{API}/{path}", params=params, headers={"Authorization": f"Bearer {TOKEN}"}, timeout=60)
    data = r.json()
    if "error" in data:
        e = data["error"]
        extra = "".join(f", {k} {e[k]}" for k in ("error_subcode", "error_user_title", "error_user_msg") if e.get(k))
        raise RuntimeError(f"Instagram: {e.get('message', '')} (код {e.get('code')}{extra})")
    return data


def profile(cfg):
    return _call("GET", cfg["instagram"]["account_id"], fields="username,followers_count,media_count")


def caption(text, cfg, old=False):
    """Текст поста из Telegram → подпись Instagram: без HTML, ссылки словами, + хэштеги.
    old — подпись как до 27.12.2026: узбекская часть первой и прежние хэштеги (для сравнения видов, styletest)."""
    ig = cfg["instagram"]
    t = re.sub(r"<a [^>]*>(.*?)</a>", r"\1", text, flags=re.S)
    t = html.unescape(re.sub(r"<[^>]+>", "", t))
    # диктор говорит по-русски — в подписи русская часть первой, узбекская следом
    m = re.match(r"^(🇺🇿.*?)\n\n(🇷🇺.*?)(\n\n.*)?$", t.strip(), flags=re.S)
    if m and not old:
        t = f"{m.group(2)}\n\n{m.group(1)}{m.group(3) or ''}"
    t = t.replace(cfg.get("footer", ""), "").strip()
    t += "\n\n" + ig.get("cta", "")
    tags = (ig.get("style_test") or {}).get("old_hashtags") if old else None
    t += "\n\n" + " ".join(tags or ig.get("hashtags", [])[:5])  # Instagram принимает не больше 5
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


VARIANTS = {  # чем пробный вариант отличается от обычного ролика (разные первые 2 секунды, голос, длина)
    "cover": "начало — короткая надпись с обложки вместо заголовка",
    "male": "мужской голос и заголовок",
    "short": "только заголовок, без текста — короткий ролик",
    "fact": "начало — первая фраза новости, диктор быстрее",
}


def variant_args(cfg, draft, variant=None):
    """Аргументы для reels.make: обычный ролик или пробный вариант (см. VARIANTS)."""
    ig_cfg = cfg["instagram"]
    title = re.sub(r"^\W+", "", draft.get("title", "")).strip()
    text = draft.get("ru_text") or (draft.get("reel") or {}).get("voice") or (draft.get("cover") or [""])[-1]
    a = dict(hook=title, text=text, cta=ig_cfg.get("reel_cta", ""), voice=ig_cfg.get("voice", ""),
             pronounce=ig_cfg.get("pronounce") or {}, stress=bool(ig_cfg.get("stress_marks")), rate="+5%",
             question_pitch=ig_cfg.get("question_pitch", ""), question_mode=ig_cfg.get("question_mode", "text"))
    cover = ((draft.get("cover") or ["", ""])[-1] or "").strip()
    if variant == "cover" and cover:
        a["hook"] = cover.capitalize()
    elif variant in ("male", "cover"):  # без обложки «cover» = другой голос
        a["voice"] = (ig_cfg.get("trials") or {}).get("alt_voice", "ru-RU-DmitryNeural") if a["voice"] else ""
    elif variant == "short":
        a["text"] = ""
    elif variant == "fact" and text:
        first = re.split(r"(?<=[.!?])\s", text)[0].strip(" .")
        a["hook"], a["text"], a["rate"] = first[:90], title, "+12%"
    return a


def reel4_args(cfg, draft):
    """Аргументы для reels4.make. У старых черновиков нет поля reel — берём заголовок и текст поста."""
    ig, r = cfg["instagram"], draft.get("reel") or {}
    title = re.sub(r"^\W+(?=[\w«])", "", draft.get("title", "")).strip()
    ctas, tags = ig.get("reel_ctas") or {}, ig.get("reel_tags") or {}
    key = next((k for k in (draft.get("rubric"), draft.get("topic")) if k in ctas), "default")
    tag = tags.get(draft.get("rubric")) or tags.get(draft.get("topic")) or tags.get("default", "НОВОСТИ УЗБЕКИСТАНА")
    voice_text = r.get("voice") or draft.get("ru_text") or title
    q = re.search(r"[^.!?…]+\?\s*$", draft.get("ru_text") or "")   # вопрос из поста — только на экране
    if q and "?" not in voice_text:
        voice_text = voice_text.rstrip(" .!") + ". " + q.group(0).strip()
    return dict(hook=r.get("hook") or title, text=voice_text, shots=r.get("shots"), tag=tag,
                cta=ctas.get(key, ""), voice=ig.get("voice", ""), pronounce=ig.get("pronounce") or {},
                stress=bool(ig.get("stress_marks")), rate=ig.get("reel_rate", "+8%"))


def build_reel(cfg, s, draft, photo, variant=None):
    """Собирает ролик и кладёт его по публичной ссылке. → (url, вид, что вошло, кадр обложки, мс)."""
    RUN["reels"] += 1
    card = hosting._bytes(photo)
    video, cover_ms, made, kind_v = None, None, {}, "v2"
    style = None if variant else styletest.choose(cfg, s, draft)   # сравнение видов: "old" (v3), "new" (v4) или None
    if draft.get("image_prompt") and cfg["instagram"].get("reel_style") == "v4" and not variant and style != "old":
        try:  # v4: смена кадра каждые ~2 с, короткий голос, заголовок без обрезки
            from factory import reels4
            arm = livetest.choose(cfg, s, draft)          # тест живого начала: "live", "still" или None
            video = reels4.make(draft["image_prompt"], **reel4_args(cfg, draft), live=arm == "live")
            kind_v, made = "v4", dict(reels4.LAST)
            made["arm"] = livetest.result(arm, made)
            cover_ms = made.get("cover_ms")
        except Exception as e:
            st.event(s, "publisher", f"ролик v4 не собрался, делаю v3: {str(e)[:160]}")
    if not video and draft.get("image_prompt"):
        try:  # v3: три сцены, переходы, текст по словам (импорт здесь: сбой модуля не трогает остальное)
            from factory import reels
            video = reels.make(card, draft["image_prompt"], **variant_args(cfg, draft, variant))
            kind_v, made = "v3", dict(reels.LAST)
            cover_ms = made.get("cover_ms")
        except Exception as e:
            st.event(s, "publisher", f"ролик v3 не собрался, делаю простой: {str(e)[:160]}")
    if not video:
        a = variant_args(cfg, draft, variant)
        video = reel_video(card, a["hook"], a["cta"])
    made["style"] = styletest.result(style, kind_v)
    url = hosting.publish_file(video, "mp4")
    if not url:
        raise RuntimeError("не удалось выложить ролик по публичной ссылке")
    return url, kind_v, made, cover_ms


def _container(acc, url, text, cover_ms, trial=None):
    params = dict(media_type="REELS", video_url=url, caption=text)
    if not trial:  # пробный Reels без share_to_feed: документация Meta их вместе не описывает
        params["share_to_feed"] = "true"
    if cover_ms:  # обложка в ленте — кадр с полным заголовком, а не первый кадр со вспышкой
        params["thumb_offset"] = str(cover_ms)
    if trial:  # пробный Reels: видят только неподписанные; MANUAL — подписчикам сам не уйдёт
        params["trial_params"] = json.dumps({"graduation_strategy": trial})
    return _call("POST", f"{acc}/media", **params)["id"]


def publish(cfg, s, draft, photo):
    """Публикует пост (Reels или фото — по config). Возвращает ссылку на пост."""
    ig_cfg = cfg["instagram"]
    acc, text = ig_cfg["account_id"], caption(draft["text"], cfg)
    kind, made = "photo", {}
    if ig_cfg.get("format") == "reels":
        try:
            url, kind_v, made, cover_ms = build_reel(cfg, s, draft, photo)
            if made.get("style") == "old":      # прежний вид — вместе с прежней подписью
                text = caption(draft["text"], cfg, old=True)
            box = _container(acc, url, text, cover_ms)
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
            draft["ig"]["made"] = {k: made.get(k) for k in ("voice", "music", "shots", "said", "seconds", "cuts", "live", "arm", "style") if made.get(k)}
        livetest.count(cfg, s, made.get("arm"))
        styletest.count(cfg, s, draft, made.get("style"))
        plan_trials(cfg, s, draft, ["cover"], gap_min=(ig_cfg.get("trials") or {}).get("copy_gap_minutes", 20))
    ig = s.setdefault("ig", {})
    ig["posts"] = ig.get("posts", 0) + 1
    st.event(s, "publisher", f"опубликовал в Instagram ({kind}): {draft.get('title', '')}")
    return link


# ---------- пробные Reels: каждый ролик ещё раз пробным + один ролик в день — 4 пробных варианта ----------

def trial_cfg(cfg):
    t = cfg.get("instagram", {}).get("trials") or {}
    return t if t.get("enabled") else None


def trials_allowed(cfg, s):
    """Пробные Reels включены и Instagram их принимает (иначе ждём новой проверки раз в сутки)."""
    if not trial_cfg(cfg):
        return False
    t = s.get("ig", {}).get("trial_status") or {}
    return t.get("ok") is not False or time.time() > t.get("retry_at", 0)


def plan_trials(cfg, s, draft, variants, gap_min=20, step_min=0):
    """Ставит пробные варианты в очередь: первый через gap_min минут, следующие — через step_min."""
    t = trial_cfg(cfg)
    if not t or not trials_allowed(cfg, s) or (variants == ["cover"] and not t.get("copy_each", True)):
        return 0
    q = s.setdefault("ig", {}).setdefault("trial_queue", [])
    now = time.time()
    for i, v in enumerate(variants):
        q.append({"draft": draft["id"], "variant": v, "due": now + 60 * (gap_min + i * step_min),
                  "test": len(variants) > 1})
    return len(variants)


def take_as_test(cfg, s, draft, topic_ok):
    """Один ролик в день — только пробными Reels, 4 разных варианта с паузой test_gap_minutes.
    Берём лёгкую/вечную тему (topic_ok) или любую после test_fallback_hour. → True, если взяли."""
    t = trial_cfg(cfg)
    if not t or not trials_allowed(cfg, s) or not draft.get("photo") or not draft.get("image_prompt"):
        return False
    day = st.day(s)
    hour = st.local_hour()
    if day.get("ig_tests", 0) >= t.get("test_per_day", 1) or hour > t.get("test_last_hour", 17):
        return False
    if not (topic_ok or hour >= t.get("test_fallback_hour", 14)):
        return False
    names = list(VARIANTS)[: max(1, min(4, t.get("test_variants", 4)))]
    plan_trials(cfg, s, draft, names, gap_min=0, step_min=t.get("test_gap_minutes", 90))
    st.bump(s, "ig_tests")
    draft["ig_test"] = {"variants": names, "ts": time.time()}
    st.event(s, "publisher", f"ролик дня для теста: {len(names)} пробных варианта — {draft.get('title', '')}")
    return True


def _trial_error(cfg, s, e):
    msg = str(e)[:300]
    ts = s.setdefault("ig", {}).setdefault("trial_status", {})
    if "(код 10" in msg or "permission" in msg.lower():  # нет права у приложения — ждём сутки
        ts.update(ok=False, error=msg, checked=time.time(), retry_at=time.time() + 86400)
        s["ig"]["trial_queue"] = []
    st.event(s, "publisher", f"пробный Reels не принят: {msg[:160]}")


def process_trials(cfg, s):
    """Один пробный ролик за запуск (сборка видео занимает пару минут). → True, если что-то выложили."""
    q = s.get("ig", {}).get("trial_queue") or []
    t = trial_cfg(cfg)
    if not q or not t or not available(cfg):
        return False
    now = time.time()
    drafts = s.get("drafts", {})
    max_age = t.get("max_age_hours", 12) * 3600
    q[:] = [j for j in q if j["draft"] in drafts and now - drafts[j["draft"]].get("published", now) < max_age]
    due = sorted((j for j in q if j["due"] <= now), key=lambda j: j["due"])
    if not due or not trials_allowed(cfg, s) or RUN["reels"]:
        return False
    job = due[0]
    q.remove(job)
    draft = drafts[job["draft"]]
    acc = cfg["instagram"]["account_id"]
    try:
        url, kind_v, made, cover_ms = build_reel(cfg, s, draft, draft["photo"], job["variant"])
        box = _container(acc, url, caption(draft["text"], cfg), cover_ms, trial=t.get("graduation", "MANUAL"))
        _wait(box, "пробный ролик", tries=40, pause=5)
        media_id = _call("POST", f"{acc}/media_publish", creation_id=box)["id"]
    except Exception as e:
        _trial_error(cfg, s, e)
        return False
    link = _call("GET", media_id, fields="permalink").get("permalink", "")
    s["ig"].setdefault("trial_status", {}).update(ok=True, checked=now, error="")
    draft.setdefault("ig_trials", []).append({"id": media_id, "link": link, "ts": time.time(), "variant": job["variant"],
                                              "test": job.get("test", False), "video_url": url,
                                              "said": (made or {}).get("said")})
    st.bump(s, "ig_trials")
    st.event(s, "publisher", f"пробный Reels ({VARIANTS.get(job['variant'], job['variant'])}): {draft.get('title', '')}")
    return True


def _insights(m):
    base = "views,reach,likes,shares,saved"
    for metric in (base + ",ig_reels_avg_watch_time", base):  # среднее время просмотра (мс) — досматривают ли
        try:
            data = _call("GET", f"{m['id']}/insights", metric=metric)["data"]
            m["stats"] = {x["name"]: (x.get("values") or [{}])[0].get("value", 0) for x in data}
            m.pop("stats_error", None)
            return
        except Exception as e:
            m["stats_error"] = str(e)[:160]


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

    # пробные Reels: проверяем раз в сутки, пока Instagram отвечает «нет разрешения» (код 10).
    # Контейнер НЕ публикуем — неопубликованные Instagram сам удаляет через сутки.
    ts = ig.setdefault("trial_status", {})
    if trial_cfg(cfg) and ts.get("ok") is not True and time.time() > ts.get("retry_at", 0):
        url = next((m["ig"].get("video_url") for m in s.get("drafts", {}).values()
                    if (m.get("ig") or {}).get("video_url")), None) or PROBE_VIDEO
        try:
            box = _container(cfg["instagram"]["account_id"], url, "test", None,
                             trial=trial_cfg(cfg).get("graduation", "MANUAL"))
            ts.update(ok=True, checked=time.time(), error="", probe=box)
            st.event(s, "publisher", "проверка: пробные Reels через API разрешены")
        except Exception as e:
            ts.update(ok=False, checked=time.time(), error=str(e)[:300], retry_at=time.time() + 86400,
                      followers=ig.get("followers"))  # по справке Instagram пробные Reels — от 200 подписчиков
            st.event(s, "publisher", f"проверка пробных Reels: {str(e)[:160]}")

    # просмотры и охват роликов за последние 7 дней — чтобы сравнивать форматы цифрами
    for d in s.get("drafts", {}).values():
        for m in [d.get("ig") or {}] + (d.get("ig_trials") or []):
            if m.get("id") and time.time() - m.get("ts", 0) <= 7 * 86400:
                _insights(m)
    livetest.log(s)
    styletest.log(cfg, s)
