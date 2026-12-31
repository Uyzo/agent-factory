"""Итог сравнения прежнего и нового вида роликов: python tools/style_test.py (читает state/news_uz.json, ничего не меняет)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from factory import state as st  # noqa: E402
from factory import styletest  # noqa: E402

s = st.load("news_uz")
print("вышло:", s.get("ig", {}).get("style_test", {}).get("n", {}))
for name, only in (("все", None), ("новости", "новости"), ("рубрики", "рубрики")):
    res = styletest.summary(s, only=only)
    print(f"\n{name}:")
    for arm, title in (("old", "прежний вид"), ("new", "новый вид")):
        print(f"  {title}: {res[arm]}")
    if not only:
        print("  вывод:", styletest.verdict(res))
