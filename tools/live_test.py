"""Итог теста живого начала: python tools/live_test.py (читает state/news_uz.json, ничего не меняет)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from factory import livetest  # noqa: E402
from factory import state as st  # noqa: E402

s = st.load("news_uz")
print("вышло:", livetest.c_n(s))
for arm, row in livetest.summary(s).items():
    print({"live": "живое начало", "still": "обычное"}[arm], row)
