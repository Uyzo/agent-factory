"""Reels v3: 10-секундный ролик из трёх сцен вместо «картинка + приближение».

  0–3.3 с  сцена 1 — ИИ-кадр на весь экран, резкий наезд и панорама; заголовок появляется
           по словам (каждое слово «выпрыгивает») — первые секунды решают, досмотрят ли ролик;
  3.6–6.5  сцена 2 — второй ИИ-кадр (крупный план), переход «наезд», субтитры новости по фразам;
  6.9–10   сцена 3 — карточка поста (как в Telegram) и пульсирующий призыв перейти в Telegram.
Внизу всё время идёт полоса прогресса. Музыка — из assets/music (если там есть треки).

Текст рисуем покадрово в PIL (прозрачные PNG), фон и переходы собирает ffmpeg.
Две дополнительные картинки — тот же бесплатный FLUX (Cloudflare), ~200 нейронов на ролик.
"""
import glob
import io
import math
import os
import random
import re
import shutil
import subprocess
import tempfile

from PIL import Image, ImageDraw

from factory import images, speech

W, H, FPS = 1080, 1920, 30
BASE = (3.6, 3.6, 3.5)      # длительность сцен, с (растягивается под длину озвучки)
SHOTS = BASE
XF = 0.35                   # длительность перехода, с
PHRASES = []                # субтитры по словам: [[(начало, конец, слово), …], …] во времени ролика
RATE = "+5%"                # скорость диктора (edge-tts)
QUESTION_PITCH = ""         # тон для вопроса в конце, отдельным куском ("+12Hz"); "" — без смены тона
QUESTION_RATE = ""          # скорость для вопроса ("" — как у текста)
QUESTION_MODE = "ask"       # voice — читать как написано; ask — отдельным куском после паузы, начиная с «А вы…»;
                            # text — не озвучивать, показать вопрос крупно на последней сцене
QTEXT = ""                  # вопрос, который показываем текстом (режим text)
ASK_WORDS = ("как", "что", "кто", "где", "когда", "почему", "зачем", "сколько", "какой", "какая", "какое", "какие",
             "а", "ну", "вы", "разве", "неужели", "куда", "откуда", "чей", "чья", "чьё", "чьи", "стоит", "хотели")
LAST = {}                   # что вошло в последний ролик: голос, музыка, кадры, обложка (для отчётов)
# Своя фоновая музыка, если в assets/music нет треков: ритм 120 BPM + мягкие аккорды (ffmpeg, без скачиваний)
BED = ("0.5*sin(2*PI*52*mod(t,0.5)*(1+1.5*exp(-25*mod(t,0.5))))*exp(-9*mod(t,0.5))"
       "+0.05*(sin(2*PI*if(lt(mod(t,4),2),110,87.31)*t)+sin(2*PI*if(lt(mod(t,4),2),220,174.61)*t)"
       "+sin(2*PI*if(lt(mod(t,4),2),261.63,220)*t)+sin(2*PI*if(lt(mod(t,4),2),329.63,261.63)*t))"
       "*(0.7+0.3*sin(2*PI*2*t))+0.04*(2*random(0)-1)*exp(-45*mod(t+0.25,0.5))")
CYAN, YELLOW, WHITE = (0, 181, 226), (255, 205, 40), (255, 255, 255)
EMOJI = re.compile("[\U00010000-\U0010FFFF☀-➿️‍]")


def clean(text):
    return re.sub(r"\s+", " ", EMOJI.sub("", re.sub(r"<[^>]+>", "", text or ""))).strip()


def _times():
    o1 = SHOTS[0] - XF
    o2 = o1 + SHOTS[1] - XF
    return o1, o2, o2 + SHOTS[2]          # начало сцены 2, начало сцены 3, конец


def _ease(x):
    x = max(0.0, min(1.0, x))
    return 1 - (1 - x) ** 3


class _Fonts(dict):
    def __missing__(self, size):
        self[size] = images._font(images.FONT_BOLD, size)
        return self[size]


F = _Fonts()


def _chunks(d, text, size, max_w, lines_per=2):
    lines = images._wrap(d, text, F[size], max_w)
    return [" ".join(lines[i:i + lines_per]) for i in range(0, len(lines), lines_per)]


def _phrases(words, delay):
    """Слова диктора → короткие фразы по 3 слова (новая фраза и после паузы)."""
    out, cur = [], []
    for st_, en, w in words:
        if cur and (len(cur) >= 3 or st_ + delay - cur[-1][1] > 0.35):
            out.append(cur)
            cur = []
        cur.append((st_ + delay, en + delay, w.replace("\u0301", "")))  # знак ударения в субтитрах не нужен
    return out + ([cur] if cur else [])


def _karaoke(d, t, y):
    """Субтитры «как у блогеров»: фраза из 3 слов, звучащее слово — жёлтое и чуть крупнее."""
    cur = None
    for ph in PHRASES:
        if ph[0][0] - 0.05 <= t <= ph[-1][1] + 0.4:
            cur = ph
    if not cur:
        return
    size = 68
    line = " ".join(w for _, _, w in cur)
    while d.textlength(line, font=F[size]) > W - 120 and size > 40:
        size -= 4
    x = (W - d.textlength(line, font=F[size])) / 2
    for s_, e_, w in cur:
        active, said = s_ <= t < e_ + 0.08, s_ <= t
        sz = int(size * 1.15) if active else size
        alpha = 255 if said else 120
        ww, wa = d.textlength(w, font=F[size]), d.textlength(w, font=F[sz])
        d.text((x + (ww - wa) / 2, y - (sz - size) / 2), w, font=F[sz],
               fill=(YELLOW if active else WHITE) + (alpha,), stroke_width=6, stroke_fill=(0, 0, 0, min(235, alpha)))
        x += d.textlength(w + " ", font=F[size])


def _frame(t, hook_lines, caps, cta, total):
    """Один прозрачный кадр с текстом для момента t."""
    s2, s3, _ = _times()
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    pad = 70
    if t < s2:                                    # сцена 1: вспышка, плашка, маркер, заголовок по словам
        if t < 0.2:                               # белая вспышка в первые доли секунды — «удар», цепляет взгляд
            d.rectangle((0, 0, W, H), fill=(255, 255, 255, int(255 * (1 - t / 0.2))))
        a = _ease(t / 0.2)
        f = F[40]
        label = "НОВОСТИ УЗБЕКИСТАНА"
        lw = d.textlength(label, font=f)
        x0, y0 = (W - lw) / 2 - 24, 300 - 40 * (1 - a)
        d.rounded_rectangle((x0, y0, x0 + lw + 48, y0 + 66), 33, fill=CYAN + (int(235 * a),))
        d.text((x0 + 24, y0 + 10), label, font=f, fill=(255, 255, 255, int(255 * a)))
        y, k = 410, 0
        for line in hook_lines:                   # раскладка строк фиксирована, слова появляются по очереди
            words, x_line = line.split(), (W - d.textlength(line, font=F[88])) / 2
            if y == 410:                          # жёлтый маркер под первой строкой прочерчивается слева направо
                m = _ease((t - 0.1) / 0.35)
                if m > 0:
                    lw_line = d.textlength(line, font=F[88])
                    d.rectangle((x_line - 18, y + 6, x_line - 18 + (lw_line + 36) * m, y + 102),
                                fill=(220, 30, 60, 235))
            for wd in words:
                start = 0.12 + 0.11 * k
                p = (t - start) / 0.14
                if p > 0:
                    size = int(88 * (1 + 0.35 * (1 - _ease(p))))
                    cx = x_line + d.textlength(wd, font=F[88]) / 2
                    ww = d.textlength(wd, font=F[size])
                    d.text((cx - ww / 2, y - (size - 88) / 2), wd, font=F[size], fill=WHITE + (255,),
                           stroke_width=5, stroke_fill=(0, 0, 0, 230))
                x_line += d.textlength(wd + " ", font=F[88])
                k += 1
            y += 106
    elif t < s3 and caps and not PHRASES:         # сцена 2: субтитры по фразам (если нет таймингов слов)
        span = (s3 - s2) / len(caps)
        i = min(len(caps) - 1, int((t - s2) / span))
        a = _ease((t - s2 - i * span) / 0.15)
        lines = images._wrap(d, caps[i], F[56], W - 2 * pad - 40)
        bh = len(lines) * 70 + 40
        y0 = 1230 + 20 * (1 - a)
        d.rounded_rectangle((pad, y0, W - pad, y0 + bh), 26, fill=(10, 14, 28, int(200 * a)))
        y = y0 + 20
        for line in lines:
            lw = d.textlength(line, font=F[56])
            d.text(((W - lw) / 2, y), line, font=F[56], fill=WHITE + (int(255 * a),))
            y += 70
    if t >= s3 and QTEXT:                         # сцена 3: вопрос к зрителю крупно (режим text)
        a = _ease((t - s3 - 0.15) / 0.3)
        lines = images._wrap(d, QTEXT, F[72], W - 2 * pad)[:3]
        bh = len(lines) * 88 + 50
        y0 = 260 + 20 * (1 - a)
        d.rounded_rectangle((pad - 10, y0, W - pad + 10, y0 + bh), 30, fill=(10, 14, 28, int(205 * a)))
        y = y0 + 25
        for line in lines:
            lw = d.textlength(line, font=F[72])
            d.text(((W - lw) / 2, y), line, font=F[72], fill=YELLOW + (int(255 * a),))
            y += 88
    if t >= s3 and cta:                           # сцена 3: пульсирующий призыв
        a = _ease((t - s3 - 0.3) / 0.3)
        size = int(54 * (1 + 0.05 * math.sin((t - s3) * 7)))
        lines = images._wrap(d, cta, F[size], W - 2 * pad)
        y = 1560
        for line in lines:
            lw = d.textlength(line, font=F[size])
            d.text(((W - lw) / 2, y), line, font=F[size], fill=YELLOW + (int(255 * a),),
                   stroke_width=4, stroke_fill=(0, 0, 0, int(220 * a)))
            y += int(size * 1.25)
    if PHRASES and t >= s2:                       # субтитры по словам — синхронно с диктором
        _karaoke(d, t, 1250 if t < s3 else 1420)
    d.rectangle((0, H - 14, int(W * t / total), H), fill=CYAN + (255,))   # полоса прогресса
    return img


def need_ffmpeg():
    if not shutil.which("ffmpeg"):  # на раннере GitHub ставим по необходимости
        subprocess.run(["sudo", "apt-get", "install", "-y", "-qq", "ffmpeg"], check=True, capture_output=True)


def _music():
    files = sorted(glob.glob(os.path.join(os.path.dirname(__file__), "..", "assets", "music", "*.mp3")))
    return random.choice(files) if files else None


WORDS = {"my": "май", "gov": "гов", "uz": "уз", "ru": "ру", "com": "ком", "org": "орг", "net": "нэт",
         "t": "тэ", "me": "ми", "www": "", "http": "", "https": "", "kun": "кун", "daryo": "дарё",
         "gazeta": "газета", "spot": "спот", "podrobno": "подробно", "lex": "лекс", "stat": "стат",
         "id": "ай-ди", "egov": "и-гов", "soliq": "солик", "mygov": "май гов"}
LAT = [("sh", "ш"), ("ch", "ч"), ("kh", "х"), ("ya", "я"), ("yo", "ё"), ("yu", "ю"), ("o'", "о"), ("g'", "г"),
       ("a", "а"), ("b", "б"), ("c", "к"), ("d", "д"), ("e", "е"), ("f", "ф"), ("g", "г"), ("h", "х"), ("i", "и"),
       ("j", "ж"), ("k", "к"), ("l", "л"), ("m", "м"), ("n", "н"), ("o", "о"), ("p", "п"), ("q", "к"), ("r", "р"),
       ("s", "с"), ("t", "т"), ("u", "у"), ("v", "в"), ("w", "в"), ("x", "кс"), ("y", "й"), ("z", "з")]


def _say_word(w):
    w = w.lower()
    if "_" in w:
        return " ".join(_say_word(x) for x in w.split("_"))
    if w in WORDS:
        return WORDS[w]
    for a, b in LAT:
        w = w.replace(a, b)
    return w


def speakable(text):
    """Сайты и @-ссылки диктор читает словами («май гов точка уз»), а не по буквам."""
    def site(m):
        parts = [_say_word(p) for p in re.split(r"[./]+", m.group(0).lower()) if p]
        return " точка ".join(p for p in parts[:3] if p) + " " + " ".join(p for p in parts[3:] if p)
    text = re.sub(r"(?:https?://)?(?:www\.)?(?:[a-zA-Z0-9-]+\.)+[a-zA-Z]{2,}\b(?:/[\w./-]*)?", site, text)
    return re.sub(r"@(\w+)", lambda m: " ".join(_say_word(x) for x in m.group(1).split("_")), text)


def _duration(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                       capture_output=True, text=True, check=True)
    return float(r.stdout.strip())


def split_question(text):
    """«Текст. Знали о правилах?» → («Текст.», «Знали о правилах?»); вопроса в конце нет — (text, "")."""
    m = re.match(r"^(.*[.!…:;])\s+([^.!?…]+\?)\s*$", text.strip(), flags=re.S)
    return (m.group(1), m.group(2)) if m else (text, "")


def _edge_once(text, path, voice, pitch="+0Hz", rate=None):
    """Один запрос к Edge: пишет mp3, возвращает тайминги слов [(начало, конец, слово), …]."""
    import asyncio
    import edge_tts

    async def run():
        kw = dict(rate=rate or RATE, pitch=pitch)
        try:  # edge-tts 7+: тайминги слов включаются явно
            c = edge_tts.Communicate(text, voice, boundary="WordBoundary", **kw)
        except TypeError:
            c = edge_tts.Communicate(text, voice, **kw)
        words = []
        with open(path, "wb") as f:
            async for ch in c.stream():
                if ch["type"] == "audio":
                    f.write(ch["data"])
                elif ch["type"] == "WordBoundary":
                    words.append((ch["offset"] / 1e7, (ch["offset"] + ch["duration"]) / 1e7, ch["text"]))
        return words
    words = asyncio.run(run())
    if os.path.getsize(path) < 2000:
        raise RuntimeError("пустой файл")
    return words


def ask_form(question):
    """«Знали о правилах?» → «А вы знали о правилах?»: с вопросительного слова диктор задаёт вопрос живее."""
    words = question.split()
    if not words or words[0].lower().strip(",") in ASK_WORDS or not re.match(r"[А-ЯЁа-яё]", words[0]):
        return question
    return "А вы " + question[0].lower() + question[1:]


def _edge(text, path, voice):
    """Озвучка Edge. Вопрос в конце («Знали о правилах?») диктор читает ровно, как утверждение, а свою
    разметку (SSML) бесплатный Edge не принимает. Поэтому вопрос озвучиваем отдельным куском с поднятым
    тоном (QUESTION_PITCH) и склеиваем с основным текстом через короткую паузу."""
    body, question = split_question(text)
    if not question or QUESTION_MODE != "ask":
        return _edge_once(text, path, voice)
    if voice.lower().startswith("ru"):
        question = ask_form(question)
    d = os.path.dirname(path)
    p1, p2 = os.path.join(d, "body.mp3"), os.path.join(d, "question.mp3")
    w1 = _edge_once(body, p1, voice)
    w2 = _edge_once(question, p2, voice, pitch=QUESTION_PITCH or "+0Hz", rate=QUESTION_RATE or RATE)
    pause = 0.45
    shift = _duration(p1) + pause
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", p1, "-i", p2, "-filter_complex",
                    f"[0:a]apad=pad_dur={pause}[a];[a][1:a]concat=n=2:v=0:a=1[out]", "-map", "[out]",
                    "-c:a", "libmp3lame", "-q:a", "3", path], check=True, capture_output=True)
    LAST["question"] = f"отдельно после паузы: «{question}»" + (f", тон {QUESTION_PITCH}" if QUESTION_PITCH else "")
    return w1 + [(st_ + shift, en + shift, w) for st_, en, w in w2]


def tts(text, path, voice):
    """Озвучка: бесплатные нейроголоса Microsoft Edge (edge-tts), запасной — Google (gTTS).
    Возвращает длительность, с."""
    import time
    errs = []
    for attempt in range(4):  # сервис Edge иногда рвёт соединение — ждём и пробуем снова, а не сразу Google
        if attempt:
            time.sleep(3 * attempt)
        try:
            LAST["words"] = _edge(text, path, voice)
            LAST["voice_engine"] = "Edge"
            break
        except Exception as e:
            errs.append(f"edge: {str(e)[:120]}")
    else:
        try:
            from gtts import gTTS
            LAST["words"] = []  # у Google таймингов слов нет — будут субтитры по фразам
            gTTS(text, lang=voice[:2] or "ru").save(path)
            LAST["voice_engine"] = "Google"
        except Exception as e:
            raise RuntimeError("; ".join(errs + [f"google: {str(e)[:120]}"]))
    return _duration(path)


def make(card, prompt, hook, text="", cta="", voice="", pronounce=None, stress=False, rate="+5%",
         question_pitch="", question_mode="ask"):
    """card — картинка поста (bytes), prompt — описание сцены для ИИ, voice — голос диктора
    (например ru-RU-DmitryNeural; пусто — без озвучки). pronounce/stress — правки произношения
    (config → instagram.pronounce, instagram.stress_marks). Возвращает mp4 (bytes)."""
    global SHOTS, PHRASES, RATE, QUESTION_PITCH, QUESTION_MODE, QTEXT
    RATE, QUESTION_PITCH, QUESTION_MODE, QTEXT = rate, question_pitch, question_mode, ""
    PHRASES = []
    need_ffmpeg()
    LAST.clear()
    try:
        shots = [images.generate(f"{prompt}. {v}. Vertical cinematic frame, no text, no letters")
                 for v in ("Wide establishing shot, dramatic light", "Close-up detail shot, shallow depth of field")]
        LAST["shots"] = "ИИ-кадры"
    except Exception as e:  # лимит художника — двигаем саму картинку поста (общий план и крупный)
        print(f"[warn] ИИ-кадры для ролика не нарисовались: {e}")
        base = Image.open(io.BytesIO(card)).convert("RGB")
        w, h = base.size
        shots = [base, base.crop((int(w * .15), int(h * .08), int(w * .85), int(h * .78))).resize((1024, 1024))]
        LAST["shots"] = "картинка поста"
    hook_say = clean(hook)        # диктору — как написано (с заглавными в названиях и аббревиатурах)
    hook, text, cta = hook_say.upper(), clean(text), clean(cta)
    with tempfile.TemporaryDirectory() as tmp:
        vo, dur = os.path.join(tmp, "voice.mp3"), 0
        if voice:
            try:  # диктор читает заголовок и текст; ролик растягиваем под озвучку
                say = hook_say if text.lower().strip(" .!") in hook_say.lower() else f"{hook_say.rstrip(' .!?')}. {text}"
                if QUESTION_MODE == "text":  # вопрос не озвучиваем — покажем крупно на последней сцене
                    say, QTEXT = split_question(say.strip(" ."))
                say = speech.prepare(speakable(say.strip(" .")), voice, pronounce, stress)
                LAST["said"] = say
                dur = tts(say, vo, voice)  # без повтора, если текст = заголовок
                LAST["voice"] = f"{LAST.get('voice_engine')}, {dur:.0f} с"
                PHRASES = _phrases(LAST.get("words") or [], 0.35)   # 0.35 с — задержка голоса в миксе
                LAST["captions"] = f"по словам ({len(PHRASES)} фраз)" if PHRASES else "по фразам"
            except Exception as e:
                print(f"[warn] озвучка не получилась: {e}")
                LAST["voice"] = f"нет — {str(e)[:200]}"
        k = max(1.0, (dur + 1.2) / (sum(BASE) - 2 * XF)) if dur else 1.0
        SHOTS = tuple(round(x * k, 2) for x in BASE)
        s2, s3, total = _times()
        LAST["seconds"] = round(total, 2)
        LAST["cover_ms"] = int((s2 - 0.3) * 1000)   # обложка в ленте — кадр, где виден весь заголовок
        paths = []
        for i, im in enumerate(shots):
            p = os.path.join(tmp, f"s{i}.jpg")
            im.convert("RGB").save(p, quality=92)
            paths.append(p)
        card_p = os.path.join(tmp, "card.jpg")
        with open(card_p, "wb") as f:
            f.write(card)
        probe = ImageDraw.Draw(Image.new("RGB", (10, 10)))
        hook_lines = images._wrap(probe, hook, F[88], W - 140)[:4]
        caps = _chunks(probe, text, 56, W - 180)[:3] if text else []
        ov = os.path.join(tmp, "ov")
        os.makedirs(ov)
        for n in range(int(total * FPS)):
            t = n / FPS
            buf = io.BytesIO()
            _frame(t, hook_lines, caps, cta, total).save(buf, "PNG", compress_level=1)
            with open(os.path.join(ov, f"{n:04d}.png"), "wb") as f:
                f.write(buf.getvalue())
        n1, n2, n3 = (int(x * FPS) for x in SHOTS)
        full = ("scale=1920:1920,crop=1080:1920,scale=2160:3840,"
                "zoompan=z='{z}':x='{x}':y='{y}':d=1:s=1080x1920:fps=30,setsar=1")
        mid = "ih/2-(ih/zoom/2)"
        shake_x = "+if(lt(on,14),26*abs(sin(on*2.9))*(14-on)/14,0)"   # «тряска камеры» в первые полсекунды
        shake_y = "+if(lt(on,14),20*sin(on*3.3)*(14-on)/14,0)"
        z1 = f"if(lt(on,12),1.35-0.25*on/12,1.1+0.1*(on-12)/{n1})"
        vf = (f"[0:v]{full.format(z=z1, x=f'(iw-iw/zoom)*on/{n1}' + shake_x, y=mid + shake_y)}[a];"
              f"[1:v]{full.format(z=f'1.22-0.18*on/{n2}', x=f'(iw-iw/zoom)*(1-on/{n2})', y=mid)}[b];"
              "[2:v]split[c1][c2];"
              "[c1]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,gblur=sigma=30,"
              "eq=brightness=-0.15[cbg];"
              f"[c2]scale=2160:2160,zoompan=z='1+0.06*on/{n3}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
              ":d=1:s=1080x1080:fps=30[cfg];"
              "[cbg][cfg]overlay=0:(H-h)/2-120,setsar=1[c];"
              f"[a][b]xfade=transition=zoomin:duration={XF}:offset={s2:.3f}[ab];"
              f"[ab][c]xfade=transition=slideup:duration={XF}:offset={s3:.3f}[bg];"
              "[bg][3:v]overlay=0:0,format=yuv420p[v]")
        track = _music()
        audio = (["-ss", str(random.randint(0, 20)), "-t", f"{total:.2f}", "-i", track] if track else
                 ["-f", "lavfi", "-t", f"{total:.2f}", "-i", f"aevalsrc='{BED}':s=44100:c=stereo"])
        LAST["music"] = os.path.basename(track) if track else "свой фоновый бит"
        if dur:  # голос + тихая музыка под ним
            audio += ["-i", vo]
            # музыка сама притихает, когда говорит диктор (sidechain), громкость — как у Reels (-14 LUFS)
            vf += (f";[4:a]lowpass=f=6000,volume={0.35 if track else 0.5},afade=out:st={total - 1:.2f}:d=1[bg0];"
                   "[5:a]adelay=350|350,volume=1.5,asplit=2[vo][sc];"
                   "[bg0][sc]sidechaincompress=threshold=0.03:ratio=8:attack=20:release=350[bgm];"
                   "[vo][bgm]amix=inputs=2:duration=longest:normalize=0,"
                   "loudnorm=I=-14:TP=-1.5:LRA=11,aresample=44100[aud]")
        else:
            vf += (f";[4:a]lowpass=f=6000,volume=0.6,afade=in:d=0.3,afade=out:st={total - 1:.2f}:d=1,"
                   "loudnorm=I=-14:TP=-1.5:LRA=11,aresample=44100[aud]")
        out = os.path.join(tmp, "out.mp4")
        cmd = ["ffmpeg", "-y", "-loglevel", "error",
               "-loop", "1", "-framerate", "30", "-t", str(SHOTS[0]), "-i", paths[0],
               "-loop", "1", "-framerate", "30", "-t", str(SHOTS[1]), "-i", paths[1],
               "-loop", "1", "-framerate", "30", "-t", str(SHOTS[2]), "-i", card_p,
               "-framerate", "30", "-i", os.path.join(ov, "%04d.png"),
               *audio, "-filter_complex", vf, "-map", "[v]", "-map", "[aud]",
               "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-r", "30",
               "-c:a", "aac", "-t", f"{total:.2f}", "-movflags", "+faststart", out]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError(f"ffmpeg: {r.stderr[-300:]}")
        with open(out, "rb") as f:
            return f.read()
