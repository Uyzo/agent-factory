# 📱 Приложения — сортировщик отзывов kubiki

`triage.py` раз в час (`.github/workflows/apps.yml`) читает отзывы игроков из базы Supabase проекта kubiki,
Claude Haiku раскладывает новые: баг / идея / похвала / вопрос / другое, важность 1–5, дубль ли. Пишет сводку и
главные темы. Важные (4–5) присылает владельцу в Telegram. Пульт (`docs/apps.js`) показывает сводку
во вкладке «📱 Приложения» → «💬 Обратная связь».

`state/apps_kubiki.json` публичный: там только разметка по номерам отзывов, счётчики, сводка без ников и цитат,
цифры PostHog. Тексты отзывов видит только владелец после входа в пульт.

Секреты (GitHub → Settings → Secrets and variables → Actions):

| Секрет | Зачем |
| --- | --- |
| `KUBIKI_SUPABASE_SECRET` | ключ `sb_secret_…` проекта kubiki (Supabase → Project Settings → API Keys). Без него сортировщик ждёт |
| `POSTHOG_PERSONAL_KEY`, `POSTHOG_PROJECT_ID` | необязательно: цифры PostHog на пульте (Personal API key с доступом Query: Read) |
| `POSTHOG_HOST` | необязательно: `https://us.posthog.com`, если проект в US (по умолчанию EU) |

`ANTHROPIC_API_KEY`, `TELEGRAM_BOT_TOKEN`, `ADMIN_CHAT_ID` — общие с фабрикой. Стоимость — центы в месяц.
