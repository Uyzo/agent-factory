"""Тестовый ролик в редакцию (тема «Руководитель») из последнего поста — без публикации и без
изменения state. Запуск из workflow reel-preview: проверить озвучку до слияния в main."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import run  # noqa: E402
from factory import state as st  # noqa: E402

run.HUB.update(st.load("_bot").get("hub") or {})
run.reel_preview(run.load_cfg("news_uz"), st.load("news_uz"))  # state не сохраняем
print("ok")
