"""Отдел «🎬 Студия сериалов», шаг 3б — видео серии из утверждённых кадров.

Бесплатно: кадры с плавным наездом камеры + ИИ-голоса героев (edge-tts) + субтитры.
Сборка — ffmpeg на раннере GitHub. Готовое видео 9:16 приходит в тему «🎥 Видео».
"""
import asyncio
import io
import json
import os
import shutil
import subprocess
import tempfile
import time

import requests
from PIL import Image, ImageDraw

from factory import llm
from factory import state as st
from factory import telegram as tg
from factory.images import FONT, FONT_BOLD, _font, _wrap
from departments.series_ai import studio

W, H, FPS = 720, 1280, 30
VOICES = {  # бесплатные голоса Microsoft Edge (edge-tts)
    "ru-RU-SvetlanaNeural": "женский, взрослый, уверенный",
    "ru-RU-DariyaNeural": "женский, молодой, живой",
    "ru-RU-DmitryNeural": "мужской, взрослый",
}
CAST_VOICES = {"type": "object", "properties": {"voices": {"type": "array", "items": {
    "type": "object", "properties": {"name": {"type": "string"}, "voice": {"type": "string", "enum": list(VOICES)},
                                     "rate": {"type": "integer"}, "pitch": {"type": "integer"}},
    "required": ["name", "voice", "rate", "pitch"], "additionalProperties": False}}},
    "required": ["voices"], "additionalProperties": False}


def _ffmpeg():
    if not shutil.which("ffmpeg"):  # на раннере GitHub ставим по необходимости
        subprocess.run(["sudo", "apt-get", "install", "-y", "-qq", "ffmpeg"], check=True, capture_output=True)


def _run(cmd):
    """ffmpeg с понятной ошибкой (текст из stderr), а не просто «код возврата 1»."""
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(f"ffmpeg: {(r.stderr or '').strip()[-300:]}")


def video_button(i, number):
    return [[{"text": f"🎥 Собрать видео серии {number}", "callback_data": f"st:vid:{i}.{number}"}]]


def menu(here):
    """/video — кнопки для утверждённых серий без видео."""
    s = studio.state()
    rows = []
    for i, k in enumerate(s.get("bible", [])):
        for e in s.get("episodes", {}).get(k["title"], []):
            if not e.get("video"):
                rows += [[{"text": f"🎥 {k['title']} · серия {e['number']}"[:60],
                           "callback_data": f"st:vid:{i}.{e['number']}"}]]
    tg.send(here, "🎥 Какую серию собрать в видео?" if rows else
            "🎥 Все утверждённые серии уже собраны. Сначала утвердите новую серию (✅ «Снимаем»).", rows or None)


def voices_for(title):
    """Голос каждого героя (выбирает ИИ один раз по описанию голоса; храним в state)."""
    s, c = studio.state(), studio.cfg()
    saved = s.setdefault("voices", {}).get(title)
    cast = s.get("cast", {}).get(title, [])
    if saved and all(ch["name"] in saved for ch in cast):
        return saved
    ask = "\n".join(f"- {ch['name']} ({ch['age']}, {ch['role']}): {ch['voice']}" for ch in cast)
    got = llm.ask_json(c["models"].get("helper_model", "claude-haiku-5-5"),
                       "Подбери каждому герою голос из списка и сдвиги, чтобы герои звучали по-разному и узнаваемо. "
                       "rate — скорость речи в процентах от -20 до 20, pitch — высота в герцах от -30 до 30 "
                       "(пожилым — ниже и медленнее, молодым — выше и быстрее). Добавь героя «Голос за кадром» "
                       f"(спокойный рассказчик). Голоса: {json.dumps(VOICES, ensure_ascii=False)}",
                       f"Герои:\n{ask}", CAST_VOICES, st.month_cost(s))["voices"]
    saved = {v["name"]: {"voice": v["voice"], "rate": max(-30, min(30, v["rate"])),
                         "pitch": max(-40, min(40, v["pitch"]))} for v in got}
    s["voices"][title] = saved
    return saved


def tts(text, v, path):
    import edge_tts
    rate, pitch = f"{v['rate']:+d}%", f"{v['pitch']:+d}Hz"
    asyncio.run(edge_tts.Communicate(text, v["voice"], rate=rate, pitch=pitch).save(path))


def duration(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                         capture_output=True, text=True).stdout.strip()
    return float(out or 0)


def subtitle_png(who, text, path, label):
    """Прозрачный слой 720×1280: имя героя (жёлтым) и реплика внизу, пометка «ИИ» вверху."""
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    f_who, f_txt = _font(FONT_BOLD, 34), _font(FONT_BOLD, 42)
    lines = _wrap(d, text, f_txt, W - 100)[:4] if text else []
    if lines:
        block = 34 + 12 + len(lines) * 52
        y = H - 230 - block
        d.rounded_rectangle([30, y - 20, W - 30, y + block + 10], radius=18, fill=(0, 0, 0, 150))
        if who:
            d.text((W / 2, y), who, font=f_who, fill=(255, 205, 40), anchor="ma")
            y += 46
        for line in lines:
            d.text((W / 2, y), line, font=f_txt, fill="white", anchor="ma", stroke_width=2, stroke_fill=(0, 0, 0))
            y += 52
    if label:
        d.text((W - 24, 24), label, font=_font(FONT, 22), fill=(255, 255, 255, 170), anchor="ra")
    img.save(path)


def _frame_file(fid, img_path, dst):
    """Кадр: из state/series_media (если сохранён) или скачать из Telegram."""
    local = os.path.join(st.STATE_DIR, img_path) if img_path else None
    if local and os.path.exists(local):
        shutil.copy(local, dst)
        return True
    if not fid:
        return False
    fp = tg.call("getFile", file_id=fid)["file_path"]
    with open(dst, "wb") as f:
        f.write(requests.get(f"https://api.telegram.org/file/bot{tg.TOKEN}/{fp}", timeout=60).content)
    return True


def segment(img, sub, audio, dur, out, n):
    """Один отрезок: наезд (или отъезд) камеры по кадру + слой субтитров + звук."""
    frames = max(1, int(dur * FPS))
    z = (f"min(1+0.12*on/{frames},1.12)" if n % 2 == 0 else f"max(1.12-0.12*on/{frames},1)")
    audio_in = ["-i", audio] if audio else ["-f", "lavfi", "-t", f"{dur:.2f}", "-i", "anullsrc=r=44100:cl=stereo"]
    flt = (f"[0:v]crop='min(iw,ih*9/16)':'min(ih,iw*16/9)',scale=1440:2560,"
           f"zoompan=z='{z}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s={W}x{H}:fps={FPS}[bg];"
           f"[bg][2:v]overlay=0:0,format=yuv420p[v];[1:a]aresample=44100,apad[a]")
    _run(["ffmpeg", "-y", "-loglevel", "error", "-i", img, *audio_in, "-loop", "1", "-i", sub,
                    "-filter_complex", flt, "-map", "[v]", "-map", "[a]", "-t", f"{dur:.2f}", "-r", str(FPS),
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-c:a", "aac", "-b:a", "128k",
                    "-ar", "44100", "-ac", "2", out])


def build(title, ep, label):
    """Собрать mp4 серии; вернуть bytes."""
    _ffmpeg()
    voices = voices_for(title)
    narrator = voices.get("Голос за кадром") or {"voice": "ru-RU-DmitryNeural", "rate": 0, "pitch": 0}
    frames, imgs = ep.get("frames") or [], ep.get("imgs") or []
    with tempfile.TemporaryDirectory() as tmp:
        parts, last_img, k = [], None, 0
        for n, sc in enumerate(ep["scenes"][:10]):
            img = os.path.join(tmp, f"f{n}.jpg")
            fid = frames[n] if n < len(frames) else None
            ip = imgs[n] if n < len(imgs) else None
            if not _frame_file(fid, ip, img):
                if not last_img:
                    continue
                img = last_img  # кадра нет — держим предыдущий
            last_img = img
            lines = sc.get("lines") or []
            if not lines:  # сцена без реплик — тишина на её время
                sub = os.path.join(tmp, f"s{k}.png")
                subtitle_png("", "", sub, label)
                out = os.path.join(tmp, f"p{k}.mp4")
                segment(img, sub, None, max(2.0, min(6.0, float(sc.get("seconds") or 3))), out, k)
                parts.append(out)
                k += 1
                continue
            for line in lines:
                who = line["who"]
                v = voices.get(who) or narrator
                audio = os.path.join(tmp, f"a{k}.mp3")
                try:
                    tts(line["text"], v, audio)
                    dur = duration(audio) + 0.35
                except Exception as e:
                    print(f"[warn] голос не получился ({who}): {e}")
                    audio, dur = None, max(2.0, len(line["text"]) / 14)
                sub = os.path.join(tmp, f"s{k}.png")
                subtitle_png("" if who == "Голос за кадром" else who, line["text"], sub, label)
                out = os.path.join(tmp, f"p{k}.mp4")
                segment(img, sub, audio, dur, out, k)
                parts.append(out)
                k += 1
        if not parts:
            raise RuntimeError("нет ни одного кадра — сначала дорисуйте кадры серии")
        lst = os.path.join(tmp, "list.txt")
        with open(lst, "w", encoding="utf-8") as f:
            f.write("".join(f"file '{p}'\n" for p in parts))
        final = os.path.join(tmp, "episode.mp4")
        _run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", lst,
              "-c", "copy", "-movflags", "+faststart", final])
        with open(final, "rb") as f:
            return f.read()


def make(arg, here):
    """Кнопка «🎥 Собрать видео серии N» (arg = «индекс_сериала.номер»)."""
    s, c = studio.state(), studio.cfg()
    i, number = (int(x) for x in arg.split("."))
    bible = s.get("bible", [])
    if i >= len(bible):
        return
    title = bible[i]["title"]
    ep = next((e for e in s.get("episodes", {}).get(title, []) if e["number"] == number), None)
    if not ep:
        studio.say(here, "🎥 Эта серия ещё не утверждена.")
        return
    studio.say(here, f"🎥 Собираю видео серии {number} «{title}»: голоса, движение камеры, субтитры — 3–6 минут.")
    data = build(title, ep, c.get("video", {}).get("label", "ИИ-сериал"))
    where = studio.topic("video")
    chat, thread = tg.split(where)
    payload = {"chat_id": chat, "parse_mode": "HTML", "supports_streaming": "true", "width": W, "height": H,
               "caption": (f"🎥 <b>«{tg.esc(title)}» · Серия {number}. {tg.esc(ep['title'])}</b>\n\n"
                           f"{tg.esc(ep.get('caption', ''))}\n{tg.esc(ep.get('hashtags', ''))}")[:1000]}
    if thread:
        payload["message_thread_id"] = thread
    r = studio._retry(requests.post, f"https://api.telegram.org/bot{tg.TOKEN}/sendVideo", data=payload,
                      files={"video": (f"episode{number}.mp4", data, "video/mp4")}, timeout=300).json()
    if not r.get("ok"):
        raise RuntimeError(f"Telegram sendVideo: {r.get('description')}")
    ep["video"] = {"file_id": r["result"]["video"]["file_id"], "msg_id": r["result"]["message_id"],
                   "ts": time.time(), "mb": round(len(data) / 1e6, 1)}
    st.event(s, "showrunner", f"собрал видео: серия {number} «{title}»")
    studio.say(studio.room("showrunner"), f"🎥 Видео серии {number} готово — в теме «🎥 Видео». "
                                          f"Не понравился голос или темп — напишите мне в сессию.")
