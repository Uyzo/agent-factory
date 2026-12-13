// «Будильник» фабрики — Cloudflare Worker с Cron Trigger «* * * * *» (каждую минуту, бесплатно).
// Расписание GitHub ненадёжно (может опаздывать на час), поэтому запускаем фабрику сами:
//  - если в боте есть новые нажатия/сообщения — сразу (кнопка «Опубликовать» срабатывает за ~1 мин);
//  - каждые 15 минут — плановый запуск (сбор новостей фабрика делает по своему расписанию).
// Секреты Worker: TELEGRAM_BOT_TOKEN, GITHUB_TOKEN. Переменная: GITHUB_REPO = "Uyzo/agent-factory".

const GH = "https://api.github.com";

export default {
  async scheduled(event, env, ctx) {
    ctx.waitUntil(tick(env));
  },
  async fetch() {
    return new Response("agent-factory tick: ok");
  },
};

async function tick(env) {
  // getUpdates без offset ничего не «съедает» — просто подсматриваем, есть ли события
  const tg = await fetch(
    `https://api.telegram.org/bot${env.TELEGRAM_BOT_TOKEN}/getUpdates?timeout=0&limit=1`
  ).then((r) => r.json());
  const hasUpdates = tg.ok && tg.result.length > 0;
  const periodic = new Date().getUTCMinutes() % 15 === 0;
  if (!hasUpdates && !periodic) return;

  const headers = {
    Authorization: `Bearer ${env.GITHUB_TOKEN}`,
    Accept: "application/vnd.github+json",
    "User-Agent": "agent-factory-tick",
    "X-GitHub-Api-Version": "2022-11-28",
  };
  // не плодим запуски, если фабрика уже работает или стоит в очереди
  for (const status of ["in_progress", "queued"]) {
    const runs = await fetch(
      `${GH}/repos/${env.GITHUB_REPO}/actions/workflows/factory.yml/runs?status=${status}&per_page=1`,
      { headers }
    ).then((r) => r.json());
    if (runs.total_count > 0) return;
  }
  const r = await fetch(
    `${GH}/repos/${env.GITHUB_REPO}/actions/workflows/factory.yml/dispatches`,
    { method: "POST", headers, body: JSON.stringify({ ref: "main" }) }
  );
  console.log(`dispatch: ${r.status} (updates=${hasUpdates}, periodic=${periodic})`);
}
