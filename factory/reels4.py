"""Reels v4: короткий ролик, где картинка меняется каждые ~2 секунды.

Почему (разбор 26.12.2026): у v3 первая картинка стояла около 6 с, а зритель уходил в среднем на 4,4 с
из 17 — вторую картинку большинство не видело. Заголовок длиннее 4 строк обрезался.
Что иначе:
  • первый кадр сразу с полным заголовком (без белой вспышки), размер букв подбирается — текст не режется;
  • 3–4 вертикальных ИИ-кадра (768×1344), каждый показан общим и крупным планом — смена каждые ~2 с;
  • диктор читает короткий текст без повтора заголовка, ролик 8–12 с;
  • субтитры по словам с первой секунды, в конце — короткий призыв на том же кадре, без карточки с рамкой.
"""
import io
import os
import random
import re
import subprocess
import tempfile
import time

from PIL import Image, ImageDraw

from factory import images, reels, speech

W, H, FPS = reels.W, reels.H, reels.FPS
CUT = 1.9               # сколько держим один план, с
FIRST = 1.7             # первый план чуть короче: смена до того, как палец пролистнёт
HOOK_SEC = 3.0          # сколько держим крупный заголовок
VOICE_DELAY = 0.12
TAIL = 1.3              # хвост после голоса — призыв
MAX_SHOTS = 4
LIVE_SHOTS = 2          # живое начало: сколько первых планов с движением камеры (1,7 + 1,9 с)
STYLE = ("Realistic documentary news photograph, Uzbekistan in the 2020s, ordinary people in modern everyday clothes, "
         "natural light, sharp focus. Vertical frame. No text, no letters, no logos, no floating objects, no trophies")
ANGLES = ("wide establishing shot", "close-up of the main object", "people reacting, medium shot",
          "detail seen from another angle")
LAST = {}


def fit(d, text, max_w, max_lines, sizes):
    """Самый крупный размер, при котором текст целиком помещается в max_lines строк. → (размер, строки)."""
    for size in sizes:
        f = reels.F[size]
        lines = images._wrap(d, text, f, max_w)
        if len(lines) <= max_lines and all(d.textlength(x, font=f) <= max_w for x in lines):
            return size, lines
    return size, lines      # самый мелкий — но всё равно без обрезки


def shot_prompts(prompt, shots):
    own = [s.strip() for s in (shots or []) if s and s.strip()][:MAX_SHOTS]
    if len(own) >= 3:
        return [f"{s}. {STYLE}" for s in own]
    return [f"{prompt}. {a}. {STYLE}" for a in ANGLES]


def segments(total, n):
    """План ролика: [(номер картинки, крупно ли, длительность)] — сначала все кадры общим планом, потом крупно."""
    order = [(i, False) for i in range(n)] + [(i, True) for i in range(n)]
    out, t = [], 0.0
    while total - t > 0.05:
        dur = FIRST if not out else CUT
        if total - t - dur < 1.0:       # последний план не короче секунды
            dur = total - t
        i, close = order[len(out) % len(order)]
        out.append((i, close, dur))
        t += dur
    return out


def _karaoke(d, t, phrases, y):
    """Фраза из 3 слов, звучащее — жёлтое. Ширина слов считается с учётом увеличения — слова не слипаются."""
    cur = next((p for i, p in enumerate(phrases)
                if p[0][0] - 0.05 <= t < (phrases[i + 1][0][0] - 0.05 if i + 1 < len(phrases) else p[-1][1] + 0.5)), None)
    if not cur:
        return
    size, gap = 72, 22
    width = lambda s: sum(d.textlength(w, font=reels.F[s]) for _, _, w in cur) + gap * (len(cur) - 1)
    while width(size) > W - 150 and size > 40:
        size -= 4
    x = (W - width(size)) / 2
    for s_, e_, w in cur:
        on = s_ <= t < e_ + 0.08
        d.text((x, y), w, font=reels.F[size], fill=(reels.YELLOW if on else reels.WHITE) + (255,),
               stroke_width=7, stroke_fill=(0, 0, 0, 235))
        x += d.textlength(w, font=reels.F[size]) + gap


def _overlay(t, total, hook, tag, phrases, caps, question, cta):
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # плашка с рубрикой и честной пометкой про иллюстрацию — весь ролик
    f = reels.F[36]
    lw = d.textlength(tag, font=f)
    d.rounded_rectangle((60, 262, 60 + lw + 44, 322), 30, fill=reels.CYAN + (240,))
    d.text((82, 270), tag, font=f, fill=reels.WHITE + (255,))
    d.text((60, H - 70), "UZ LIFE TODAY · иллюстрация ИИ", font=reels.F[26], fill=(255, 255, 255, 190),
           stroke_width=2, stroke_fill=(0, 0, 0, 160))
    if t < HOOK_SEC:
        size, lines = hook
        a = 1.0 if t < HOOK_SEC - 0.25 else (HOOK_SEC - t) / 0.25
        pop = 1.0
        y, lh = 350, int(size * 1.22)
        for i, line in enumerate(lines):
            w_ = d.textlength(line, font=reels.F[size])
            d.rectangle((60, y, 60 + (w_ + 40) * pop, y + lh - 6), fill=((220, 30, 60) if i == 0 else (12, 16, 30)) + (int(235 * a),))
            d.text((80, y + int(size * 0.02)), line, font=reels.F[size], fill=reels.WHITE + (int(255 * a),))
            y += lh
    if phrases:
        _karaoke(d, t, phrases, 1220)
    elif caps:                                       # нет таймингов слов — фразы по очереди
        i = min(len(caps) - 1, int(t / max(0.1, total - TAIL) * len(caps)))
        if t < total - TAIL:
            y = 1200
            for line in images._wrap(d, caps[i], reels.F[60], W - 150):
                d.text(((W - d.textlength(line, font=reels.F[60])) / 2, y), line, font=reels.F[60], fill=reels.WHITE + (255,),
                       stroke_width=6, stroke_fill=(0, 0, 0, 235))
                y += 76
    if question and t >= total - TAIL - 1.4:         # вопрос — только на экране (решено 20.12)
        size, lines = fit(d, question, W - 220, 4, (64, 58, 52, 46, 40))
        y0, lh = 360, int(size * 1.25)
        d.rounded_rectangle((70, y0, W - 70, y0 + lh * len(lines) + 50), 28, fill=(12, 16, 30, 225))
        for i, line in enumerate(lines):
            d.text(((W - d.textlength(line, font=reels.F[size])) / 2, y0 + 22 + i * lh), line, font=reels.F[size],
                   fill=reels.YELLOW + (255,))
    if cta and t >= total - TAIL:
        size, lines = fit(d, cta, W - 260, 2, (54, 48, 42, 36))
        lh = int(size * 1.25)
        y0 = 1190
        d.rounded_rectangle((90, y0, W - 90, y0 + lh * len(lines) + 44), 34, fill=reels.YELLOW + (245,))
        for i, line in enumerate(lines):
            d.text(((W - d.textlength(line, font=reels.F[size])) / 2, y0 + 20 + i * lh), line, font=reels.F[size],
                   fill=(12, 16, 30, 255))
    d.rectangle((0, H - 12, int(W * t / total), H), fill=reels.CYAN + (255,))
    return img


def _shots(prompts):
    out, errs, t0 = [], [], time.time()
    for p in prompts:
        if len(out) >= 2 and time.time() - t0 > 120:   # художник тормозит — хватит того, что есть (запуск ≤ 10 мин)
            break
        try:
            out.append(images.generate(p, size=(768, 1344)))
        except Exception as e:
            errs.append(str(e)[:120])
    if len(out) < 2:
        raise RuntimeError("мало кадров для ролика: " + "; ".join(errs)[:300])
    return out


def _live(shots, segs, tmp, prompts):
    """Первые LIVE_SHOTS плана с движением камеры вглубь (factory/alive.py) → {номер плана: файл}.
    Не вышло — пустой словарь, ролик соберётся обычным."""
    from factory import alive
    t0, out = time.time(), {}
    try:
        for k, (i, _, dur) in enumerate(segs[:LIVE_SHOTS]):
            if time.time() - t0 > 100:
                raise RuntimeError("слишком долго")
            text = prompts[i].lower().replace(STYLE.lower(), "") if i < len(prompts) else ""
            snow = any(w in text for w in ("snowy", "snowfall", "falling snow")) and not any(
                w in text for w in ("inside", "indoor", "kitchen", "cafe", "room", "hall"))
            out[k] = alive.clip(shots[i], os.path.join(tmp, f"live{k}.mp4"), round(dur * FPS) / FPS, FPS, W, H,
                                move=k % 2, snow=snow)
        LAST["live"] = f"{len(out)} плана, {time.time() - t0:.0f} с"
        return out
    except Exception as e:
        print(f"[warn] живое начало не получилось, делаю обычное: {e}")
        LAST["live"] = f"нет — {str(e)[:160]}"
        return {}


def _render(shots, segs, ov, total, audio_in, audio_f, out, tmp, live=None):
    inputs, vf, live = [], "", live or {}
    for k, im in enumerate(shots):
        p = os.path.join(tmp, f"s{k}.jpg")
        im.convert("RGB").save(p, quality=94)
    for k, (i, close, dur) in enumerate(segs):
        n = max(1, round(dur * FPS))
        if k in live:
            inputs += ["-i", live[k]]
            vf += f"[{k}:v]trim=end_frame={n},setpts=PTS-STARTPTS,setsar=1,format=yuv420p[v{k}];"
            continue
        inputs += ["-loop", "1", "-framerate", str(FPS), "-t", f"{n / FPS:.4f}", "-i", os.path.join(tmp, f"s{i}.jpg")]
        z0, z1 = (1.42, 1.32) if close else (1.0, 1.10)          # крупный план отъезжает, общий наезжает
        px = (0.5, 0.35, 0.65, 0.5)[i % 4] if close else 0.5
        z = f"{z0}+({z1 - z0:.3f})*on/{n}"
        vf += (f"[{k}:v]scale=2160:3840:force_original_aspect_ratio=increase:flags=lanczos,crop=2160:3840,"
               f"zoompan=z='{z}':x='(iw-iw/zoom)*{px}':y='(ih-ih/zoom)*0.45':d=1:s={W}x{H}:fps={FPS},"
               f"trim=end_frame={n},setpts=PTS-STARTPTS,setsar=1,format=yuv420p[v{k}];")
    m = len(segs)
    vf += "".join(f"[v{k}]" for k in range(m)) + f"concat=n={m}:v=1:a=0[bg];[bg][{m}:v]overlay=0:0:shortest=1,format=yuv420p[v];"
    cmd = ["ffmpeg", "-y", "-loglevel", "error", *inputs, "-framerate", str(FPS), "-i", os.path.join(ov, "%04d.png"),
           *audio_in, "-filter_complex", vf + audio_f.replace("{A}", str(m + 1)).replace("{B}", str(m + 2)),
           "-map", "[v]", "-map", "[aud]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-r", str(FPS),
           "-c:a", "aac", "-b:a", "160k", "-t", f"{total:.2f}", "-movflags", "+faststart", out]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(f"ffmpeg: {r.stderr[-300:]}")


def make(prompt, hook, text, shots=None, tag="НОВОСТИ УЗБЕКИСТАНА", cta="", voice="", pronounce=None, stress=False,
         rate="+8%", pictures=None, live=False):
    """→ mp4 (bytes). text читает диктор; вопрос в конце text не озвучивается, а показывается на экране.
    pictures — готовые кадры (для проверки без ИИ-художника)."""
    LAST.clear()
    reels.LAST.clear()
    reels.RATE, reels.QUESTION_MODE = rate, "text"
    reels.need_ffmpeg()
    prompts = shot_prompts(prompt, shots)
    pics = pictures or _shots(prompts)
    LAST["shots"] = f"{len(pics)} ИИ-кадра"
    probe = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    hook_fit = fit(probe, reels.clean(hook).upper(), W - 200, 4, (112, 104, 96, 88, 80, 72, 64, 56, 48))
    say, question = reels.split_question(reels.clean(text))
    with tempfile.TemporaryDirectory() as tmp:
        vo, dur, phrases = os.path.join(tmp, "voice.mp3"), 0, []
        if voice and say:
            try:
                spoken = speech.prepare(reels.speakable(say.strip(" .")), voice, pronounce, stress)
                dur = reels.tts(spoken, vo, voice)
                phrases = reels._phrases(reels.LAST.get("words") or [], VOICE_DELAY)
                LAST.update(said=spoken, voice=f"{reels.LAST.get('voice_engine')}, {dur:.0f} с")
            except Exception as e:
                print(f"[warn] озвучка не получилась: {e}")
                LAST["voice"] = f"нет — {str(e)[:200]}"
        total = round((VOICE_DELAY + dur if dur else 7.0) + TAIL, 2)
        segs = segments(total, len(pics))
        LAST.update(cover_ms=900, seconds=total, cuts=len(segs))
        caps = reels._chunks(probe, say, 60, W - 150)
        ov = os.path.join(tmp, "ov")
        os.makedirs(ov)
        for n in range(int(total * FPS) + 1):
            _overlay(n / FPS, total, hook_fit, tag, phrases, caps, question, reels.clean(cta)).save(
                os.path.join(ov, f"{n:04d}.png"), "PNG", compress_level=1)
        track = reels._music()
        LAST["music"] = os.path.basename(track) if track else "свой фоновый бит"
        audio = (["-ss", str(random.randint(0, 20)), "-t", f"{total:.2f}", "-i", track] if track else
                 ["-f", "lavfi", "-t", f"{total:.2f}", "-i", f"aevalsrc='{reels.BED}':s=44100:c=stereo"])
        end = "loudnorm=I=-14:TP=-1.5:LRA=11,aresample=44100[aud]"
        if dur:
            audio += ["-i", vo]
            ms = int(VOICE_DELAY * 1000)
            af = (f"[{{A}}:a]lowpass=f=6000,volume={0.35 if track else 0.5},afade=out:st={total - 1:.2f}:d=1[bg0];"
                  f"[{{B}}:a]adelay={ms}|{ms},volume=1.5,asplit=2[vo][sc];"
                  "[bg0][sc]sidechaincompress=threshold=0.03:ratio=8:attack=20:release=350[bgm];"
                  "[vo][bgm]amix=inputs=2:duration=longest:normalize=0," + end)
        else:
            af = f"[{{A}}:a]lowpass=f=6000,volume=0.6,afade=out:st={total - 1:.2f}:d=1," + end
        out = os.path.join(tmp, "out.mp4")
        _render(pics, segs, ov, total, audio, af, out, tmp, _live(pics, segs, tmp, prompts) if live else None)
        with open(out, "rb") as f:
            return f.read()
