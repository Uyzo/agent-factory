"""Живое начало ролика: движение камеры «вглубь» нашей же картинки — бесплатно, без аккаунтов и карт.

Как работает: открытая модель Depth Anything V2 Small (лицензия Apache 2.0, 27 МБ, считает на процессоре) оценивает,
что на картинке ближе, а что дальше. Дальше двигаем камеру: ближнее смещается сильнее дальнего, фон чуть уходит
из фокуса, в зимних сценах между камерой и фоном идёт снег. Люди и предметы сами не двигаются — двигается камера.

Библиотеки (opencv, onnxruntime) ставятся только в тот запуск, где собирается такой ролик, модель кэшируется.
Любая ошибка здесь не ломает ролик: reels4 возьмёт обычный план с наездом.
"""
import hashlib
import math
import os
import subprocess
import sys

import requests

MODEL_URL = "https://huggingface.co/onnx-community/depth-anything-v2-small/resolve/main/onnx/model_quantized.onnx"
MODEL_SHA = "fcf51f1b230362b28690bb9d1809bf0431f29cad20534e3f589bd7285547f20d"          # sha256 файла модели: подменённый файл не запускаем
CACHE = os.path.join(os.path.expanduser("~"), ".cache", "agent-factory")
PACKAGES = ["numpy>=2,<3", "opencv-python-headless>=4.10,<6", "onnxruntime>=1.19,<2"]
_session = None


def _libs():
    try:
        import cv2, numpy, onnxruntime  # noqa: E401,F401
    except ImportError:
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", *PACKAGES], check=True, capture_output=True, timeout=180)


def _model():
    global _session
    if _session:
        return _session
    import onnxruntime as ort
    path = os.path.join(CACHE, "depth-anything-v2-small-q.onnx")
    if not os.path.exists(path):
        os.makedirs(CACHE, exist_ok=True)
        r = requests.get(MODEL_URL, timeout=90)
        r.raise_for_status()
        with open(path, "wb") as f:
            f.write(r.content)
    with open(path, "rb") as f:
        sha = hashlib.sha256(f.read()).hexdigest()
    if MODEL_SHA and sha != MODEL_SHA:
        os.remove(path)
        raise RuntimeError(f"файл модели глубины не совпал с проверенным ({sha[:12]})")
    print(f"[info] модель глубины: sha256 {sha}")
    _session = ort.InferenceSession(path, providers=["CPUExecutionProvider"])
    return _session


def depth(rgb):
    """RGB (H×W×3, uint8) → карта близости 0…1 того же размера (1 — ближе всего)."""
    import cv2
    import numpy as np
    s = _model()
    h, w = rgb.shape[:2]
    k = 518 / min(h, w)
    size = (int(round(w * k / 14)) * 14, int(round(h * k / 14)) * 14)
    x = cv2.resize(rgb, size, interpolation=cv2.INTER_AREA).astype(np.float32) / 255
    x = (x - np.array([.485, .456, .406], np.float32)) / np.array([.229, .224, .225], np.float32)
    d = np.squeeze(s.run(None, {s.get_inputs()[0].name: x.transpose(2, 0, 1)[None]})[0]).astype(np.float32)
    lo, hi = np.percentile(d, 1), np.percentile(d, 99)
    if hi - lo < 1e-3:
        raise RuntimeError("плоская карта глубины")
    return cv2.resize(np.clip((d - lo) / (hi - lo), 0, 1), (w, h), interpolation=cv2.INTER_CUBIC).clip(0, 1)


def _cover(rgb, w, h):
    """Подрезаем под кадр w×h с сохранением пропорций."""
    import cv2
    ih, iw = rgb.shape[:2]
    k = max(w / iw, h / ih)
    r = cv2.resize(rgb, (math.ceil(iw * k), math.ceil(ih * k)), interpolation=cv2.INTER_LANCZOS4)
    y, x = (r.shape[0] - h) // 2, (r.shape[1] - w) // 2
    return r[y:y + h, x:x + w]


def frames(img, seconds, fps, w, h, move=0, snow=False, near=None):
    """Генератор кадров (RGB uint8, h×w×3). move: 0 — въезд вглубь со сдвигом вправо, 1 — облёт влево с отъездом."""
    import cv2
    import numpy as np
    rgb = _cover(np.asarray(img.convert("RGB")), w, h)
    near = depth(rgb) if near is None else near
    # для размытия и снега нужен точный контур, для сдвига — широкий и плавный: ближний предмет едет целиком,
    # а тянется только фон вокруг него. С резким краем контур двоится (проверено на кружке с перилами)
    wide = cv2.GaussianBlur(cv2.dilate(near, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (61, 61))), (0, 0), 22)
    near = cv2.GaussianBlur(cv2.dilate(near, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9))), (0, 0), 3)
    soft = cv2.GaussianBlur(rgb, (0, 0), 7).astype(np.float32)
    sharp = rgb.astype(np.float32)
    far = np.clip((0.45 - near) / 0.45, 0, 1)[..., None]      # что считать фоном для лёгкого размытия
    q = 2                                                     # поле сдвигов считаем в половинном размере
    sw, sh = w // q, h // q
    gx, gy = np.meshgrid(np.arange(sw, dtype=np.float32) * q, np.arange(sh, dtype=np.float32) * q)
    small, shift = (cv2.resize(m, (sw, sh), interpolation=cv2.INTER_AREA) for m in (near, wide))
    cx, cy, mid = w / 2, h * 0.52, 0.45
    n = max(1, round(seconds * fps))
    rng = np.random.default_rng(7)
    flakes = np.stack([rng.random(130), rng.random(130), rng.uniform(.15, 1, 130), rng.uniform(0, 6.28, 130)], 1) if snow else []
    for i in range(n):
        p = i / max(1, n - 1)
        e = 1 - (1 - p) ** 1.6                                # быстрый старт, мягкое торможение
        if move == 0:
            a, bx, by = 0.01 + 0.15 * e, 26 - 52 * e, 7 - 14 * e
        else:
            a, bx, by = 0.12 - 0.08 * e, -34 + 68 * e, 0
        bx, by = bx * w / 1080, by * w / 1080
        qx, qy = gx, gy
        for _ in range(5):                                    # обратное отображение: откуда взять пиксель
            dd = cv2.remap(shift, qx / q, qy / q, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
            z = 1.055 * (1 + a * dd)
            qx = cx + (gx - cx - bx * (dd - mid) * 2) / z
            qy = cy + (gy - cy - by * (dd - mid) * 2) / z
        mx, my = (cv2.resize(m, (w, h), interpolation=cv2.INTER_LINEAR) for m in (qx, qy))
        k = 0.35 * min(1.0, p * 2.5)
        src = np.clip(sharp + (soft - sharp) * far * k, 0, 255).astype(np.uint8)
        out = cv2.remap(src, mx, my, cv2.INTER_CUBIC, borderMode=cv2.BORDER_REFLECT)
        if snow:
            t = i / fps
            layer = np.zeros((sh, sw), np.float32)
            for fx, fy, fz, ph in flakes:
                x = ((fx + 0.02 * math.sin(t * 1.7 + ph) + 0.03 * t * fz) % 1) * sw
                y = ((fy + t * (0.10 + 0.24 * fz)) % 1) * sh
                xi, yi = int(x), int(y)
                if fz + 0.12 < small[min(sh - 1, yi), min(sw - 1, xi)]:
                    continue                                  # снежинка дальше предмета — её не видно
                cv2.circle(layer, (xi, yi), max(1, int(1 + 3.2 * fz)), 0.35 + 0.45 * fz, -1, cv2.LINE_AA)
            layer = cv2.resize(cv2.GaussianBlur(layer, (0, 0), 1.3), (w, h))[..., None]
            out = np.clip(out + (255 - out.astype(np.float32)) * layer, 0, 255).astype(np.uint8)
        yield out


def clip(img, path, seconds, fps, w, h, move=0, snow=False):
    """Пишет план с движением камеры в mp4 без звука."""
    _libs()
    p = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}",
                          "-r", str(fps), "-i", "-", "-c:v", "libx264", "-preset", "veryfast", "-crf", "12",
                          "-pix_fmt", "yuv420p", path], stdin=subprocess.PIPE)
    try:
        for f in frames(img, seconds, fps, w, h, move, snow):
            p.stdin.write(f.tobytes())
    finally:
        p.stdin.close()
        p.wait()
    if p.returncode:
        raise RuntimeError("ffmpeg не записал живой план")
    return path
