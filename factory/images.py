"""Картинки к постам: ИИ-иллюстрация (Cloudflare Workers AI, бесплатный лимит) + брендовая плашка."""
import base64
import io
import json
import os
import random
import time
from urllib.parse import quote
import traceback

import requests
from PIL import Image, ImageDraw, ImageFont

CF_ACCOUNT = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "").strip()
CF_TOKEN = os.environ.get("CLOUDFLARE_API_TOKEN", "").strip()
# Запасные бесплатные художники, если лимит Cloudflare кончился: Gemini (по ключу из секретов GitHub,
# бесплатный уровень Google AI Studio) и Pollinations (FLUX без регистрации, ~1 картинка в 15 с).
GEMINI_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.environ.get("GEMINI_IMAGE_MODEL", "gemini-2.5-flash-image").strip()
MODEL = "@cf/black-forest-labs/flux-2-klein-4b"     # качественнее, ~100 нейронов за картинку
FALLBACK = "@cf/black-forest-labs/flux-1-schnell"   # запасная, если основная недоступна
FONT_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
# Бесплатный лимит Cloudflare общий для всех отделов и обнуляется в 00:00 UTC (05:00 Ташкент).
# Студия сериалов рисует много — ограничиваем её долю, чтобы новостям и Reels всегда хватало.
# Цена картинки 1024×1024 в «нейронах» (прайс Cloudflare, 12.2026); бесплатно — 10 000 в сутки.
# klein-9b очень дорогая: ~7 картинок съедают весь день, поэтому считаем нейроны, а не штуки.
COST = {"flux-2-klein-9b": 1364, "flux-2-klein-4b": 105, "flux-1-schnell": 60}
STUDIO_NEURONS = int(os.environ.get("STUDIO_NEURONS_PER_DAY", "4000"))   # студии; остальное (~6000) — новостям
USAGE = os.path.join(os.path.dirname(os.path.dirname(__file__)), "state", "_images.json")


def available():
    return bool(CF_ACCOUNT and CF_TOKEN)


def _font(path, size):
    try:
        return ImageFont.truetype(path, size)
    except OSError:
        return ImageFont.load_default()


def _who():
    """Кто рисует: студия сериалов или новости (по тому, откуда вызвали)."""
    return "studio" if any("series_ai" in f.filename for f in traceback.extract_stack()) else "news"


def _usage():
    day = time.strftime("%Y-%m-%d", time.gmtime())
    try:
        with open(USAGE, encoding="utf-8") as f:
            u = json.load(f)
    except (OSError, ValueError):
        u = {}
    return u if u.get("day") == day else {"day": day}


def _count(who, cost=0, error=None):
    u = _usage()
    if error:  # последние ошибки художников — видно в state/_images.json (без секретов: только текст ответа)
        u["errors"] = (u.get("errors", []) + [time.strftime("%H:%M ", time.gmtime()) + error[-260:]])[-6:]
    else:
        u[who] = u.get(who, 0) + 1
        u[who + "_neurons"] = u.get(who + "_neurons", 0) + cost
    try:
        os.makedirs(os.path.dirname(USAGE), exist_ok=True)
        with open(USAGE, "w", encoding="utf-8") as f:
            json.dump(u, f)
    except OSError:
        pass


def _run(model, **kwargs):
    who = _who()
    cost = next((v for k, v in COST.items() if k in model), 200)
    if who == "studio" and _usage().get("studio_neurons", 0) + cost > STUDIO_NEURONS:
        raise RuntimeError("закончилась дневная доля картинок студии (остальное бесплатное оставлено новостям); "
                           "обновится в 05:00 по Ташкенту")
    r = requests.post(f"https://api.cloudflare.com/client/v4/accounts/{CF_ACCOUNT}/ai/run/{model}",
                      headers={"Authorization": f"Bearer {CF_TOKEN}"}, timeout=120, **kwargs)
    data = r.json()
    if not data.get("success"):
        raise RuntimeError(f"Cloudflare {model}: {data.get('errors')}")
    _count(who, cost)
    return Image.open(io.BytesIO(base64.b64decode(data["result"]["image"]))).convert("RGB")


def _gemini(prompt):
    r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent",
                      headers={"x-goog-api-key": GEMINI_KEY}, timeout=120,
                      json={"contents": [{"parts": [{"text": f"{prompt}. Square 1:1 image, no text, no letters."}]}],
                            "generationConfig": {"responseModalities": ["IMAGE"]}})
    data = r.json()
    for part in ((data.get("candidates") or [{}])[0].get("content") or {}).get("parts", []):
        if part.get("inlineData"):
            img = Image.open(io.BytesIO(base64.b64decode(part["inlineData"]["data"]))).convert("RGB")
            return img.resize((1024, 1024))
    raise RuntimeError(str((data.get("error") or {}).get("message") or data)[:200])


def _pollinations(prompt):
    code = None
    for attempt in range(3):
        if attempt:
            time.sleep(16)  # без регистрации — примерно одна картинка в 15 секунд
        r = requests.get(f"https://image.pollinations.ai/prompt/{quote(prompt[:900])}", timeout=150,
                         params={"width": 1024, "height": 1024, "model": "flux", "nologo": "true",
                                 "seed": random.randint(1, 10 ** 6)})
        code = r.status_code
        if code == 200 and r.headers.get("content-type", "").startswith("image"):
            img = Image.open(io.BytesIO(r.content)).convert("RGB")
            w, h = img.size  # срезаем нижний край с водяным знаком
            return img.crop((int(w * .03), 0, int(w * .97), int(h * .94))).resize((1024, 1024))
    raise RuntimeError(f"ответ {code}")


def generate(prompt, size=(1024, 1024)):
    """Картинка (PIL.Image, по умолчанию 1024×1024): Cloudflare FLUX.2 → FLUX.1 → Gemini → Pollinations.
    size учитывает только FLUX.2 (для вертикальных кадров Reels), запасные рисуют квадрат.
    FLUX.2 принимает только multipart/form-data."""
    tries = [("Cloudflare", lambda: _run(MODEL, files={"prompt": (None, prompt), "width": (None, str(size[0])),
                                                         "height": (None, str(size[1]))})),
             ("Cloudflare FLUX.1", lambda: _run(FALLBACK, json={"prompt": prompt, "steps": 8}))]
    if GEMINI_KEY:
        tries.append(("gemini", lambda: _gemini(prompt)))
    tries.append(("pollinations", lambda: _pollinations(prompt)))
    errs = []
    for name, fn in tries:
        try:
            img = fn()
            if not name.startswith("Cloudflare"):
                _count(name, 0)  # сколько выручили запасные художники (видно в state/_images.json)
            return img
        except Exception as e:
            print(f"[warn] художник {name}: {str(e)[:200]}")
            errs.append(f"{name}: {str(e)[:120]}")
    _count("", error="; ".join(errs))
    raise RuntimeError("; ".join(errs))


def brand(img, brand_text, label):
    """Нижняя полупрозрачная плашка: название канала слева, пометка справа."""
    w, h = img.size
    bar = int(h * 0.085)
    overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    # мягкий градиент, чтобы плашка не «резала» картинку
    for i in range(bar * 2):
        alpha = int(170 * min(1, i / bar))
        d.line([(0, h - bar * 2 + i), (w, h - bar * 2 + i)], fill=(10, 14, 28, alpha))
    img = Image.alpha_composite(img.convert("RGBA"), overlay)
    d = ImageDraw.Draw(img)
    pad = int(w * 0.04)
    d.rounded_rectangle([pad, h - bar + bar * 0.18, pad + bar * 0.12, h - bar * 0.18],
                        radius=4, fill=(0, 181, 226))  # голубой акцент
    d.text((pad + bar * 0.3, h - bar / 2), brand_text, font=_font(FONT_BOLD, int(bar * 0.38)),
           fill="white", anchor="lm")
    if label:
        d.text((w - pad, h - bar / 2), label, font=_font(FONT, int(bar * 0.26)),
               fill=(220, 225, 235), anchor="rm")
    return img.convert("RGB")


def _wrap(d, text, font, max_w):
    lines, cur = [], ""
    for word in text.split():
        test = f"{cur} {word}".strip()
        if d.textlength(test, font=font) <= max_w or not cur:
            cur = test
        else:
            lines.append(cur)
            cur = word
    return lines + ([cur] if cur else [])


def headline(img, main, sub=""):
    """Крупный «кричащий» заголовок на картинке (как у новостных пабликов): тёмный градиент
    снизу, главная строка белыми заглавными, вторая (другой язык) — жёлтым помельче."""
    main, sub = (main or "").strip().upper(), (sub or "").strip().upper()
    if not main:
        return img
    w, h = img.size
    pad = int(w * 0.06)
    d = ImageDraw.Draw(img)
    f_main, f_sub = _font(FONT_BOLD, int(h * 0.068)), _font(FONT_BOLD, int(h * 0.036))
    main_lines = _wrap(d, main, f_main, w - 2 * pad)[:3]
    sub_lines = _wrap(d, sub, f_sub, w - 2 * pad)[:2] if sub else []
    lh_main, lh_sub = int(h * 0.08), int(h * 0.045)
    block = len(main_lines) * lh_main + len(sub_lines) * lh_sub + (int(h * 0.015) if sub_lines else 0)
    bottom = h - int(h * 0.085) - int(h * 0.03)   # над брендовой плашкой
    top = bottom - block
    overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    grad = int(h * 0.22)
    for y in range(max(0, top - grad), h):
        alpha = int(215 * min(1, (y - (top - grad)) / grad))
        od.line([(0, y), (w, y)], fill=(8, 10, 20, alpha))
    img = Image.alpha_composite(img.convert("RGBA"), overlay)
    d = ImageDraw.Draw(img)
    y = top
    for line in main_lines:
        d.text((pad, y), line, font=f_main, fill="white")
        y += lh_main
    if sub_lines:
        y += int(h * 0.015)
        for line in sub_lines:
            d.text((pad, y), line, font=f_sub, fill=(255, 205, 40))
            y += lh_sub
    return img.convert("RGB")


def make(prompt, cfg, title="", subtitle=""):
    """Готовая JPEG-картинка (bytes) или None, если не получилось — пост уйдёт без неё.
    title/subtitle — заголовок прямо на картинке (если в конфиге headline не выключен)."""
    try:
        img = generate(f"{prompt}. {cfg.get('style', '')}")
        if cfg.get("headline", True) and title:
            img = headline(img, title, subtitle)
        img = brand(img, cfg.get("brand", ""), cfg.get("label", ""))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=90)
        return buf.getvalue()
    except Exception as e:
        print(f"[warn] картинка не получилась: {e}")
        if not title or _who() == "studio":
            return None
        try:  # новости без картинки не уходят в Instagram — рисуем простую карточку с заголовком сами
            img = Image.new("RGB", (1024, 1024))
            d = ImageDraw.Draw(img)
            for y in range(1024):
                k = y / 1023
                d.line([(0, y), (1024, y)], fill=(int(8 + 10 * k), int(40 + 60 * k), int(70 + 80 * k)))
            img = brand(headline(img, title, subtitle), cfg.get("brand", ""), cfg.get("label", ""))
            buf = io.BytesIO()
            img.save(buf, "JPEG", quality=90)
            return buf.getvalue()
        except Exception as e2:
            print(f"[warn] и простая карточка не получилась: {e2}")
            return None
