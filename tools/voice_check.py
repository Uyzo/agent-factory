"""Проверка озвучки: «как было» и «как стало» для тестовых фраз на обоих голосах.
Ничего не публикует. Запуск: python tools/voice_check.py out/ → mp3 и texts.txt в out/."""
import asyncio
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from factory import speech  # noqa: E402
from factory.reels import speakable  # noqa: E402

QUESTION = "В Касанском районе мужчину оштрафовали на 10 БРВ, то есть 4,4 млн сумов. Знали о правилах?"
RU = [
    "Свет подорожает на 20% с 1 марта",
    "В Кашкадарье за свадьбу на 2,5 тысячи гостей штраф 4,4 млн сум",
    "К поездам добавили 30 вагонов: +1620 мест",
    "В Юнусабадском и Мирзо-Улугбекском районах с 9:00 до 18:00 ограничат движение",
    "Чиланзар, Яшнабад, Сергели, Яккасарай, Шайхантахур, Алмазар, Учтепа, Бектемир, Мирабад",
    "15–17 декабря в Ташкенте и Самарканде скидки до 50%, цена — 12 500 сум",
    "Рейсы Humo Air из Бухары и Ферганы: с 2027 года на 0,7% дешевле",
    "Кашкадарья, Сурхандарья, Сырдарья, Хорезм, Навои, Джизак, Карши, Нукус, Термез, Ургенч, Гулистан",
]
UZ = [
    "1-yanvardan elektr narxi 20% oshadi",
    "Toshkentda 12-yanvarga qadar 3 ta ko'chada harakat cheklanadi",
    "Qashqadaryoda to'y uchun 4,4 mln so'm jarima, 2,5 ming mehmon",
    "Yunusobod, Chilonzor, Mirzo Ulug'bek tumanlarida soat 9:00 dan 18:00 gacha",
]
VOICES = {"ru": ["ru-RU-SvetlanaNeural"], "uz": ["uz-UZ-MadinaNeural"]}
os.environ.setdefault("VC", "1")


def md5(path):
    import hashlib
    with open(path, "rb") as f:
        return hashlib.md5(f.read()).hexdigest()[:8]


def question_samples(out, lines):
    """Вопрос в конце: как есть и отдельным куском с поднятым тоном (+12Hz, +20Hz)."""
    from factory import reels
    v = "ru-RU-SvetlanaNeural"
    text = speech.prepare(QUESTION, v, stress_marks=True)
    for tag, pitch in (("q0-kak-est", ""), ("q12", "+12Hz"), ("q20", "+20Hz")):
        reels.QUESTION_PITCH = pitch
        path = os.path.join(out, f"ru-Svetlana-{tag}.mp3")
        for attempt in range(5):
            try:
                reels._edge(text, path, v)
                lines.append(f"{os.path.basename(path)}\t{reels._duration(path):.2f}s\t{md5(path)}\t{text}")
                break
            except Exception as e:
                time.sleep(4 + 4 * attempt)
                err = str(e)[:100]
        else:
            lines.append(f"{os.path.basename(path)}\tОШИБКА {err}")
        print(lines[-1], flush=True)


async def say(text, voice, path):
    import edge_tts
    await edge_tts.Communicate(text, voice, rate="+5%").save(path)


def main(out):
    os.makedirs(out, exist_ok=True)
    lines = []
    question_samples(out, lines)
    for lang, phrases in (("ru", RU), ("uz", UZ)):
        for v in VOICES[lang]:
            for i, p in enumerate(phrases, 1):
                variants = {"1-bylo": speakable(p), "2-stalo": speech.prepare(speakable(p), v)}
                if lang == "ru":
                    variants["3-stalo-udarenie"] = speech.prepare(speakable(p), v, stress_marks=True)
                for tag, text in variants.items():
                    name = f"{lang}-{v.split('-')[2].replace('Neural', '')}-{i:02d}-{tag}.mp3"
                    for attempt in range(5):
                        try:
                            asyncio.run(say(text, v, os.path.join(out, name)))
                            lines.append(f"{name}\t{md5(os.path.join(out, name))}\t{text}")
                            break
                        except Exception as e:
                            err = f"{type(e).__name__}: {str(e)[:120]}"
                            time.sleep(4 + 4 * attempt)
                    else:
                        lines.append(f"{name}\tОШИБКА {err}\t{text}")
                    print(lines[-1], flush=True)
                    with open(os.path.join(out, "texts.txt"), "w", encoding="utf-8") as f:
                        f.write("\n".join(lines) + "\n")
    with open(os.path.join(out, "texts.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "voice_check")
