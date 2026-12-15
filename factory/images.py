"""Картинки к постам: ИИ-иллюстрация (Cloudflare Workers AI, бесплатный лимит) + брендовая плашка."""
import base64
import io
import os

import requests
from PIL import Image, ImageDraw, ImageFont

CF_ACCOUNT = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "").strip()
CF_TOKEN = os.environ.get("CLOUDFLARE_API_TOKEN", "").strip()
MODEL = "@cf/black-forest-labs/flux-2-klein-4b"     # качественнее, ~100 нейронов за картинку
FALLBACK = "@cf/black-forest-labs/flux-1-schnell"   # запасная, если основная недоступна
FONT_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"


def available():
    return bool(CF_ACCOUNT and CF_TOKEN)


def _font(path, size):
    try:
        return ImageFont.truetype(path, size)
    except OSError:
        return ImageFont.load_default()


def _run(model, **kwargs):
    r = requests.post(f"https://api.cloudflare.com/client/v4/accounts/{CF_ACCOUNT}/ai/run/{model}",
                      headers={"Authorization": f"Bearer {CF_TOKEN}"}, timeout=120, **kwargs)
    data = r.json()
    if not data.get("success"):
        raise RuntimeError(f"Cloudflare {model}: {data.get('errors')}")
    return Image.open(io.BytesIO(base64.b64decode(data["result"]["image"]))).convert("RGB")


def generate(prompt):
    """Картинка 1024×1024 (PIL.Image). FLUX.2 принимает только multipart/form-data."""
    try:
        return _run(MODEL, files={"prompt": (None, prompt), "width": (None, "1024"),
                                  "height": (None, "1024")})
    except Exception as e:
        print(f"[warn] {e} — пробую запасную модель")
        return _run(FALLBACK, json={"prompt": prompt, "steps": 8})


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
        return None
