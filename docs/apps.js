/* Отдел «📱 Приложения» — игры из репозитория Uyzo/kubiki.
   Данные:
   - цифры игры и отзывы — база Supabase проекта kubiki (функции stats, feedback_list, feedback_set),
     только для владельца: вход почтой и паролем. Вход общий со старым пультом kubiki/pult.html
     (один адрес uyzo.github.io — один сохранённый вход);
   - состояние проекта — STATUS.md из репозитория kubiki;
   - релизы — последние коммиты репозитория kubiki (GitHub API).
   Графики и плитки — общие функции пульта из index.html (barChart, hbarChart, figure, …). */
(() => {
const SB = "https://abdocsqqsrqruxtyvany.supabase.co", SBK = "sb_publishable_oL6V51iL-aEhka9Q8QLMVg_h_bhFZbc";  // публичный ключ, он же в игре
const STATUS_URL = "https://raw.githubusercontent.com/Uyzo/kubiki/main/STATUS.md";
const COMMITS_URL = "https://api.github.com/repos/Uyzo/kubiki/commits?per_page=30";
const OLD_PULT = "https://uyzo.github.io/kubiki/pult.html";
// сортировщик отзывов (departments/apps_kubiki/triage.py, раз в час): разметка по номерам отзывов, сводка, цифры PostHog
const TRIAGE_URL = "https://raw.githubusercontent.com/Uyzo/agent-factory/main/state/apps_kubiki.json";
const REPO = "https://github.com/Uyzo/agent-factory";
const TYPE = { bug: ["🐞 баг", "#eb6263"], idea: ["💡 идея", "#fbb315"], praise: ["❤️ похвала", "#0aac23"], question: ["❓ вопрос", "#49c6ff"], other: ["💬 другое", "#c77dff"] };
const AUTH_KEY = "pult.auth";

const PROJECTS = [
  { id: "kubiki", face: "🧩", name: "Кубики", color: "#e8a400", stage: "Блоки 1–2 · тест на друзьях", status: "Идёт тест", live: true, link: "https://uyzo.github.io/kubiki/",
    plan: [["Сыграли хотя бы партию", "10 человек"], ["Вернулись на следующий день", "30%"], ["Минут игры в день", "5"], ["Делятся игрой", "20%"]] },
  { id: "vyhod", face: "🚪", name: "Кубики: Выход", color: "#2f7fe0", stage: "Блок 4 · головоломка с уровнями", status: "Черновик", link: "https://uyzo.github.io/kubiki/vyhod/",
    plan: [["Тестировщиков", "50+"], ["Возврат на следующий день", "30%"], ["Уровней, проверенных на решаемость", "50"], ["Самый трудный уровень бросают", "не больше 20%"]] },
  { id: "kvartal", face: "🏙️", name: "Кубики: Квартал", color: "#2a9d57", stage: "Экономическая игра", status: "Черновик", link: "https://uyzo.github.io/kubiki/kvartal/",
    plan: [["Тестировщиков", "30+"], ["Доигрывают партию до конца", "50%"], ["Сыграли больше одной партии", "40%"], ["Возврат на следующий день", "25%"]] },
  { id: "cards", face: "🃏", name: "Карточная игра", color: "#e5483d", stage: "Блок 3 · игра по сети", status: "Следующий",
    plan: [["Тестировщиков", "30+"], ["Играют через неделю", "20%"], ["Доиграли партию без сбоев", "4 человека"], ["Чужие карты не видны", "проверка на взлом"]] },
  { id: "market", face: "🏠", name: "Маркетплейс", color: "#7a4fe0", stage: "Блоки 6–7 · аренда, продажа, мастера", status: "Позже",
    plan: [["Мастеров на тесте", "30"], ["Заказчиков", "100"], ["Реальных заказов", "50+"], ["Чужой чат и телефон не прочитать", "проверка на взлом"]] },
];
// игра отзыва — по пометке в начале текста: [Выход, уровень 12], [Квартал, круг 5]; без пометки — «Кубики»
const GAMES = [{ id: "kubiki", name: "Кубики", col: "#e8a400" }, { id: "vyhod", name: "Выход", col: "#2f7fe0" }, { id: "kvartal", name: "Квартал", col: "#2a9d57" }];
const KIND = { idea: ["💡 идея", "#fbb315"], bug: ["🐞 ошибка", "#eb6263"], other: ["💬 другое", "#c77dff"] };
// разделы отдела: кнопки в общей навигации #views (data-dept="apps"), блоки — в общем <main> с data-view, переключает showView из index.html
const VIEWS = [["ap-over", "📱 Обзор"], ["ap-stats", "📊 Кубики: цифры"], ["ap-agents", "🤖 Агенты"], ["ap-fb", "💬 Обратная связь"], ["ap-rel", "🚀 Релизы и планы"]];
const isApps = v => VIEWS.some(x => x[0] === v);

const g$ = id => document.getElementById(id);
const pct = (a, b) => b ? Math.round(a * 100 / b) : 0;
const agoIso = iso => ago(Date.parse(iso) / 1000);
let auth = null, data = null, fb = [], status = null, commits = null, err = "", loading = false, loadedAt = 0;
let tri = null, fbSort = "imp";
const tagOf = f => tri?.tags?.[String(f.id)];
let fbGame = "all", fbStatus = "new";

/* ---------- вход и сервер ---------- */
try { const a = JSON.parse(localStorage.getItem(AUTH_KEY) || "null"); if (a && typeof a.rt === "string") auth = a; } catch {}
async function call(path, body, token) {
  const ac = new AbortController(), t = setTimeout(() => ac.abort(), 10000);
  try {
    const r = await fetch(SB + path, { method: "POST", signal: ac.signal, body: JSON.stringify(body || {}),
      headers: { apikey: SBK, "Content-Type": "application/json", ...(token ? { Authorization: "Bearer " + token } : {}) } });
    const tx = await r.text(); let j = null; try { j = tx ? JSON.parse(tx) : null; } catch {}
    if (!r.ok) throw Object.assign(new Error((j && (j.msg || j.message || j.error_description)) || "HTTP " + r.status), { status: r.status });
    return j;
  } finally { clearTimeout(t); }
}
function keep(j) { auth = { at: j.access_token, rt: j.refresh_token, exp: j.expires_at || Math.floor(Date.now() / 1000) + (j.expires_in || 3600) };
  try { localStorage.setItem(AUTH_KEY, JSON.stringify(auth)); } catch {} }
function forget() { auth = null; data = null; fb = []; try { localStorage.removeItem(AUTH_KEY); } catch {} }
async function token() {
  if (auth && auth.exp > Date.now() / 1000 + 60) return auth.at;
  if (auth && auth.rt) { keep(await call("/auth/v1/token?grant_type=refresh_token", { refresh_token: auth.rt })); return auth.at; }
  throw Object.assign(new Error("login"), { status: 401 });
}

async function load() {
  if (loading) return; loading = true; err = "";
  const pub = Promise.all([
    status ? null : fetch(STATUS_URL + "?t=" + Date.now(), { cache: "no-store" }).then(r => r.ok ? r.text() : null).then(t => t && (status = parseStatus(t))).catch(() => {}),
    fetch(COMMITS_URL).then(r => r.ok ? r.json() : null).then(j => { if (Array.isArray(j)) commits = j; }).catch(() => {}),
    fetch(TRIAGE_URL + "?t=" + Date.now(), { cache: "no-store" }).then(r => r.ok ? r.json() : null).then(j => { if (j) tri = j; }).catch(() => {})]);
  if (auth) try {
    const t = await token();
    [data, fb] = await Promise.all([call("/rest/v1/rpc/stats", {}, t), call("/rest/v1/rpc/feedback_list", {}, t).catch(() => [])]);
    fb = (fb || []).map(parseFb);
  } catch (e) {
    if (e.status === 401 || e.status === 400 || e.message === "login" || /JWT|forbidden/i.test(e.message)) { forget(); err = /forbidden/.test(e.message) ? "У этого аккаунта нет доступа к пульту" : ""; }
    else err = "Нет связи с базой игры: " + e.message;
  }
  await pub; loading = false; loadedAt = Date.now(); render();
}

/* ---------- разбор данных ---------- */
function parseFb(f) { const m = /^\[(Выход|Квартал)([^\]]*)\]\s*/.exec(f.body || "");
  return { ...f, g: m ? (m[1] === "Выход" ? "vyhod" : "kvartal") : "kubiki", where: m ? m[2].replace(/^\s*,\s*/, "") : "", text: m ? f.body.slice(m[0].length) : (f.body || "") }; }
const fbNew = g => fb.filter(f => f.status === "new" && (!g || g === "all" || f.g === g)).length;
function parseStatus(md) {
  const clean = s => s.replace(/\*\*/g, "").replace(/`/g, "").replace(/\[([^\]]+)\]\([^)]+\)/g, "$1").trim();
  const upd = (/Обновлено:\s*([^.\n]+)/.exec(md) || [])[1] || "";
  const todo = [...md.matchAll(/^- \[( |x)\] (.+)$/gm)].map(m => ({ done: m[1] === "x", text: clean(m[2]).replace(/\s*\([^)]*\)/, "").split(/(?<=\.)\s/)[0] }));
  const sec = (name, re) => { const i = md.indexOf(name); if (i < 0) return []; const rest = md.slice(i + name.length), end = rest.search(/\n## |\n\*\*[^\n]*\*\*\n/);
    return (end < 0 ? rest : rest.slice(0, end)).split("\n").filter(l => re.test(l)).map(l => clean(l.replace(/^\s*(\d+\.|-)\s/, ""))); };
  return { upd, todo, decide: sec("## Как решаем, что дальше", /^- /), next: sec("**На чём остановились", /^\s*\d+\.\s/) };
}
function kpis(d) {
  const d1 = d.d1 || { cohort: 0, back: 0 }, d7 = d.d7 || { cohort: 0, back: 0 };
  return [
    { id: "played", l: "Сыграли хотя бы партию", v: d.played, t: 10, u: "", h: `цель этапа 10, дальше 30–100 · заходили ${d.players}` },
    { id: "mins", l: "Минут игры в день", v: +d.mins_avg || 0, t: 5, u: " мин", h: "на человека · цель: дольше 5 минут" },
    { id: "d1", l: "Вернулись на след. день", v: pct(d1.back, d1.cohort), t: 30, u: "%", h: d1.cohort ? `${d1.back} из ${d1.cohort} новичков` : "появится через день", few: d1.cohort < 5 },
    { id: "d7", l: "Вернулись через неделю", v: pct(d7.back, d7.cohort), t: 15, u: "%", h: d7.cohort ? `${d7.back} из ${d7.cohort} новичков` : "появится через 7 дней", few: d7.cohort < 5 },
    { id: "games", l: "Партий в день", v: +d.games_avg || 0, t: 3, u: "", h: "на человека · сколько раз начинают заново" },
    { id: "share", l: "Делятся игрой", v: pct(d.sharers, d.players), t: 20, u: "%", h: `${d.sharers} из ${d.players} · пар друзей ${d.friendships}` }];
}
const won = k => k.filter(x => x.v >= x.t && !x.few).length;
const commitsSince = days => (commits || []).filter(c => Date.parse(c.commit.author.date) > Date.now() - days * 864e5).length;

/* ---------- каркас: вставляется до основного скрипта index.html, чтобы showView сразу знал разделы ---------- */
function mount() {
  const nav = document.getElementById("views"), main = document.querySelector("body > main");
  if (!nav || !main) return false;
  nav.insertAdjacentHTML("beforeend", VIEWS.map(([v, n]) => `<button data-v="${v}" data-dept="apps" class="off">${n}${v === "ap-fb" ? ` <span class="badge num" id="ap-fb-badge"></span>` : ""}</button>`).join(""));
  main.insertAdjacentHTML("beforeend", `
  <!-- ===== 📱 Приложения (Uyzo/kubiki: Supabase + STATUS.md + коммиты) — код в apps.js ===== -->
  <section class="toolbar ap-follow" data-view="">
    <span class="title">📱 Игры kubiki</span><span class="range" id="ap-upd"></span>
    <button class="ap-btn ghost sm" id="ap-reload">Обновить</button><button class="ap-btn ghost sm" id="ap-out" hidden>Выйти</button>
  </section>
  <section class="card ap-follow" data-view="" id="ap-login-card"></section>
  <section class="ap-hero" data-view="ap-over" id="ap-hero"></section>
  <section class="grid g-kpi" data-view="ap-over" id="ap-kpis"></section>
  <div class="sec-title" data-view="ap-over">🎮 Проекты <span style="text-transform:none;letter-spacing:0">· нажмите на карточку</span></div>
  <section class="grid ap-projects" data-view="ap-over" id="ap-projects"></section>
  <section class="grid g-3" data-view="ap-over">
    <div class="card"><h2>Обратная связь <small>новые отзывы</small></h2><div id="ap-fb-mini"></div></div>
    <div class="card"><h2>Последние изменения <small>релизы в репозитории</small></h2><div id="ap-commits-mini"></div></div>
    <div class="card"><h2>Не забыть <small>из STATUS.md</small></h2><ul class="ap-check" id="ap-todo-mini"></ul></div>
  </section>

  <section class="grid g-11" data-view="ap-stats">
    <div class="card"><h2>Цели этапа <small>Кубики · блок 1</small></h2><div id="ap-goals"></div></div>
    <div class="card"><h2>Путь игрока <small>из всех, кто зашёл</small></h2><svg class="chart" id="ap-ch-funnel" style="height:170px"></svg><div id="ap-funnel-note"></div></div>
  </section>
  <section class="grid g-11" data-view="ap-stats">
    <div class="card"><h2>Игроки по дням <small>30 дней</small></h2>
      <div class="legend"><span><i style="background:#e8a400"></i>вернувшиеся</span><span><i style="background:var(--series-1)"></i>новые</span></div>
      <svg class="chart" id="ap-ch-players"></svg></div>
    <div class="card"><h2>Партии по дням <small>доиграли до конца</small></h2><svg class="chart" id="ap-ch-games"></svg></div>
  </section>
  <section class="grid g-11" data-view="ap-stats">
    <div class="card"><h2>Минуты игры по дням <small>все игроки вместе</small></h2><svg class="chart" id="ap-ch-mins"></svg></div>
    <div class="card"><h2>Задание дня <small>сколько человек сыграли</small></h2><svg class="chart" id="ap-ch-daily"></svg></div>
  </section>
  <section class="card" data-view="ap-stats"><h2>Как читать</h2><p class="muted" style="margin:0">Возврат считается по новичкам последних 30 дней: «на следующий день» — зашёл на второй день после первого входа, «через неделю» — на восьмой. Пока новичков меньше 5, цель не засчитывается, чтобы случайность не выглядела успехом. Дни — по UTC.</p></section>
  <section class="card" data-view="ap-stats" id="ap-ph"></section>

  <section class="card" data-view="ap-agents"><h2>Кто что делает <small>игроки → игра → база → пульт → вы → разработчик → новая версия</small></h2>
    <p class="muted" style="margin:0">По расписанию работает один ИИ-агент — сортировщик отзывов (Claude Haiku, раз в час). Данные собирают игра и сервер, цели считает пульт, а новые версии пишет разработчик — отдельная сессия Claude Code в проекте kubiki.</p></section>
  <section class="grid ap-agents" data-view="ap-agents" id="ap-agents"></section>

  <section class="card" data-view="ap-fb" id="ap-tri"></section>
  <section class="card" data-view="ap-fb"><h2>Отзывы игроков <small>кнопка 💬 в играх · пишет любой игрок, смотрите вы</small></h2>
    <div class="toolbar" style="margin-bottom:8px"><div class="seg" id="ap-fb-games"></div><div class="seg" id="ap-fb-st"></div><div class="seg" id="ap-fb-sort"></div></div>
    <div id="ap-fb-list"></div></section>

  <section class="ap-road" data-view="ap-rel" id="ap-road"></section>
  <section class="grid g-11" data-view="ap-rel">
    <div class="card"><h2>Релизы <small>последние изменения в играх</small></h2><div id="ap-commits"></div></div>
    <div class="card"><h2>Что дальше <small id="ap-upd-status"></small></h2><div id="ap-next"></div></div>
  </section>
  <section class="card" data-view="ap-rel" id="ap-connect"></section>`);
  g$("ap-reload").onclick = () => { status = null; load(); };
  g$("ap-out").onclick = () => { forget(); render(); };
  return true;
}
const go = v => showView(v);
// после каждого showView: «плавающие» блоки (вход, панель) идут за текущим разделом, графики рисуются на видимом месте
function afterView(v) {
  const on = isApps(v);
  document.querySelectorAll(".ap-follow").forEach(el => {
    const want = on && (el.id !== "ap-login-card" || (!data && ["ap-over", "ap-stats", "ap-fb"].includes(v)));
    el.dataset.view = want ? v : ""; el.classList.toggle("show", want); });
  if (!on) return;
  if (v === "ap-stats") { drawCharts(); renderPosthog(); }
  if (!loading && (!loadedAt || Date.now() - loadedAt > 5 * 60e3)) load();
}

/* ---------- отрисовка ---------- */
function render() {
  if (!g$("ap-hero")) return;
  g$("ap-out").hidden = !auth;
  g$("ap-upd").textContent = loading ? "загрузка…" : loadedAt ? "обновлено " + new Date(loadedAt).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" }) : "";
  g$("ap-fb-badge").textContent = fbNew() || "";
  renderLogin(); renderOverview(); renderAgents(); renderFb(); renderReleases();
  if (typeof VIEW !== "undefined") afterView(VIEW);
}
function renderLogin() {
  const c = g$("ap-login-card");
  if (data) { c.innerHTML = ""; return; }
  c.innerHTML = `<h2>Вход владельца <small>цифры игры и отзывы закрыты паролем</small></h2>
    ${err ? `<div class="ap-err">${esc(err)}</div>` : ""}
    <form class="ap-login" id="ap-login">
      <input id="ap-em" type="email" autocomplete="username" placeholder="Почта" required>
      <input id="ap-pw" type="password" autocomplete="current-password" placeholder="Пароль" required>
      <div class="ap-err" id="ap-lerr" role="alert"></div>
      <button type="submit" id="ap-lbtn">Войти</button>
    </form>
    <p class="muted" style="font-size:12px;margin:8px 0 0">Тот же вход, что в <a href="${OLD_PULT}" target="_blank">старом пульте</a>: если там уже вошли — здесь подхватится само.</p>`;
  g$("ap-login").onsubmit = async e => { e.preventDefault(); g$("ap-lerr").textContent = ""; g$("ap-lbtn").disabled = true;
    try { keep(await call("/auth/v1/token?grant_type=password", { email: g$("ap-em").value.trim(), password: g$("ap-pw").value })); g$("ap-pw").value = ""; await load(); }
    catch (x) { g$("ap-lerr").textContent = x.status === 400 ? "Неверная почта или пароль" : "Нет связи с сервером"; }
    finally { const b = g$("ap-lbtn"); if (b) b.disabled = false; } };
}
function renderOverview() {
  const k = data ? kpis(data) : null;
  g$("ap-hero").innerHTML = k ? `Кубики: ${nf(data.played)} сыграли на тесте, выполнено ${won(k)} из ${k.length} целей этапа
      <small>За 30 дней: ${nf(sum(data.days || [], d => d.games))} партий, ${nf(sum(data.days || [], d => d.mins))} минут игры · лучший рекорд ${nf(data.best)}${status?.upd ? ` · STATUS.md обновлён ${esc(status.upd)}` : ""}</small>`
    : `Игры проекта kubiki <small>5 проектов по плану «от игры до маркетплейса». Войдите, чтобы увидеть цифры «Кубиков».</small>`;
  g$("ap-kpis").innerHTML = k ? k.map(x => { const ok = x.v >= x.t && !x.few, [col] = statusOf(x.few ? 0 : Math.round(100 * x.v / x.t));
    return `<div class="card kpi"><div class="label">${esc(x.l)}</div><div class="value" style="${ok ? "color:var(--good)" : ""}">${ok ? "✓ " : ""}${esc(x.v)}${esc(x.u)}</div>
      <div class="sub">цель ${x.t}${esc(x.u)}${x.few ? " · мало данных" : ""}</div><div class="bar" style="margin-top:8px"><div style="width:${Math.min(100, x.v * 100 / x.t)}%;background:${col};color:${col}"></div></div></div>`; }).join("") : "";
  g$("ap-projects").innerHTML = PROJECTS.map(p => { const n = fbNew(p.id), kk = p.live && k;
    return `<div class="card ap-proj" style="--pc:${p.color}" data-p="${p.id}">
      <div class="nm"><i>${p.face}</i>${esc(p.name)}</div>
      <div><span class="ap-st">${esc(kk ? `${won(k)} из ${k.length} целей` : p.status)}</span>${n ? ` <span class="ap-st" style="--pc:var(--cyan)">💬 новых ${n}</span>` : ""}</div>
      <div class="stg">${esc(p.stage)}</div>
      <div class="kp">${kk ? k.slice(0, 4).map(x => `<div>${esc(x.l)}<b>${esc(x.v)}${esc(x.u)}</b></div>`).join("")
        : p.plan.slice(0, 2).map(([a, b]) => `<div>цель · ${esc(a.toLowerCase())}<b>${esc(b)}</b></div>`).join("")}</div>
      ${p.link ? `<a href="${p.link}" target="_blank" onclick="event.stopPropagation()">▶ Играть</a>` : `<span class="muted" style="font-size:12px">ещё не запущен</span>`}</div>`; }).join("");
  g$("ap-projects").querySelectorAll("[data-p]").forEach(el => el.onclick = () => {
    if (el.dataset.p === "kubiki" && data) return go("ap-stats");
    if (GAMES.some(g => g.id === el.dataset.p)) { fbGame = el.dataset.p; fbStatus = "all"; if (data) return go("ap-fb"); }
    go("ap-rel"); });
  const nw = fb.filter(f => f.status === "new");
  g$("ap-fb-mini").innerHTML = (tri?.summary?.text ? `<div class="hint" style="margin:0 0 10px">🧹 ${esc(tri.summary.text)}</div>` : "") + (!data ? `<p class="muted">Сами отзывы видно после входа.</p>`
    : `<div class="chips" style="margin-bottom:8px">${GAMES.map(g => `<span class="chip" style="border-color:${g.col}">${g.name}: <b class="num">${fbNew(g.id)}</b></span>`).join("")}</div>`
      + (nw.slice(0, 4).map(f => `<div class="row-item"><span>${esc(f.text.slice(0, 90))}</span><span class="muted">${agoIso(f.at)}</span></div>`).join("") || `<p class="muted">Новых отзывов нет 🎉</p>`)
      + `<p style="margin:8px 0 0"><a href="#" id="ap-fb-go">Все отзывы →</a></p>`);
  const fbGo = g$("ap-fb-go"); if (fbGo) fbGo.onclick = e => { e.preventDefault(); fbGame = "all"; fbStatus = "new"; go("ap-fb"); };
  g$("ap-commits-mini").innerHTML = commitList(5);
  g$("ap-todo-mini").innerHTML = status ? status.todo.map(t => `<li class="${t.done ? "done" : ""}"><span>${t.done ? "✅" : "⬜"}</span><span>${esc(t.text)}</span></li>`).join("") || "<li><span></span><span>Всё сделано</span></li>"
    : `<li><span></span><span class="muted">загрузка…</span></li>`;
}
function commitList(n) {
  if (!commits) return `<p class="muted">Загрузка… (GitHub отдаёт историю без входа, до 60 запросов в час)</p>`;
  return commits.slice(0, n).map(c => `<div class="row-item"><span><a href="${esc(c.html_url)}" target="_blank">${esc(c.commit.message.split("\n")[0].slice(0, 110))}</a></span><span class="muted">${agoIso(c.commit.author.date)}</span></div>`).join("") || `<p class="muted">Пусто</p>`;
}

function drawCharts() {
  if (!data || !g$("ap-goals")) return;
  const k = kpis(data), days = (data.days || []).map(d => ({ ...d, ret: Math.max(0, d.dau - d.new) }));
  g$("ap-goals").innerHTML = k.map(x => { const p = x.few ? 0 : Math.min(100, Math.round(100 * x.v / x.t)), [col, icon, word] = x.few ? ["var(--text-secondary)", "•", "мало данных"] : statusOf(p);
    return `<div class="goal"><div class="row"><span>${esc(x.l)}<span class="badge" style="color:${col}">${icon} ${word}</span></span><b>${esc(x.v)}${esc(x.u)} / ${x.t}${esc(x.u)}</b></div>
      <div class="bar"><div style="width:${Math.min(100, x.v * 100 / x.t)}%;background:${col};color:${col}"></div></div><div class="muted" style="font-size:12px;margin-top:3px">${esc(x.h)}</div></div>`; }).join("");
  hbarChart(g$("ap-ch-funnel"), [{ label: "Зашли в игру", value: data.players }, { label: "Сыграли партию", value: data.played }, { label: "Поделились ссылкой", value: data.sharers }],
    { colors: ["var(--seq-250)", "#e8a400", "var(--good)"] });
  g$("ap-funnel-note").innerHTML = `<div class="hint">Из зашедших сыграли ${pct(data.played, data.players)}%, поделились ${pct(data.sharers, data.players)}%. Пар друзей в рейтинге: ${nf(data.friendships)}.</div>`;
  stackChart(g$("ap-ch-players"), days);
  barChart(g$("ap-ch-games"), days.map(d => ({ label: dd(d.d), value: d.games, color: "var(--series-neg)" })), { unit: "партий" });
  barChart(g$("ap-ch-mins"), days.map(d => ({ label: dd(d.d), value: d.mins, color: "var(--reel)" })), { unit: "минут" });
  barChart(g$("ap-ch-daily"), days.map(d => ({ label: dd(d.d), value: d.daily, color: "var(--good)" })), { unit: "чел." });
}
// столбики «вернувшиеся + новые» в стиле barChart
function stackChart(svg, days) {
  if (!days.some(d => d.dau)) return empty(svg, "Пока никто не заходил");
  const [w, h] = frame(svg), pad = { l: 34, r: 8, t: 18, b: 24 }, max = niceMax(Math.max(...days.map(d => d.dau)));
  const bw = (w - pad.l - pad.r) / days.length, H = v => (h - pad.t - pad.b) * v / max, gap = bw > 10 ? 2 : 1;
  let s = yGrid(h, pad, max, w);
  days.forEach((d, i) => { const x = pad.l + i * bw + gap, wd = Math.max(1, bw - 2 * gap), b = h - pad.b;
    if (d.ret) s += `<rect x="${x}" y="${b - H(d.ret)}" width="${wd}" height="${H(d.ret)}" fill="#e8a400"/>`;
    if (d.new) s += `<rect x="${x}" y="${b - H(d.ret) - H(d.new)}" width="${wd}" height="${H(d.new)}" rx="2" fill="var(--series-1)"/>`;
    if (d.dau && bw > 22) s += `<text class="val" x="${x + wd / 2}" y="${b - H(d.dau) - 5}" text-anchor="middle">${d.dau}</text>`;
    if (i % Math.ceil(days.length / 8) === 0 || i === days.length - 1) s += `<text x="${x + wd / 2}" y="${h - 6}" text-anchor="middle">${dd(d.d)}</text>`;
    s += `<rect data-i="${i}" x="${pad.l + i * bw}" y="${pad.t}" width="${bw}" height="${h - pad.t - pad.b}" fill="transparent"/>`; });
  svg.innerHTML = s; svg.onmousemove = null;
  svg.querySelectorAll("rect[data-i]").forEach(r => { const d = days[+r.dataset.i];
    r.onmousemove = e => showTip(e, `<b>${dd(d.d)}</b><br>всего: <b class="num">${d.dau}</b><br>новые: ${d.new} · вернулись: ${d.ret}`); r.onmouseleave = hideTip; });
}

function triStats() {
  if (!tri) return null;
  if (tri.status === "no_key") return [["Статус", "ждёт ключ"], ["Что сделать", "см. «Подключения»"], ["Стоимость", "≈ центы в месяц"], ["Модель", "Claude Haiku"]];
  const c = tri.counts || {}, m = Object.entries(tri.costs || {}).sort().pop()?.[1] || {};
  return [["Разобрал отзывов", nf(tri.sorted_total || 0)], ["Важных открыто", c.important_open ?? 0],
          ["Последний запуск", tri.last_run ? ago(tri.last_run) : "—"], ["Расход за месяц", "$" + (m.usd || 0).toFixed(3)]];
}
function renderTriage() {
  const el = g$("ap-tri"); if (!el) return;
  if (!tri) { el.innerHTML = `<h2>🧹 Сортировщик отзывов</h2><p class="muted">Ещё не запускался или загрузка…</p>`; return; }
  if (tri.status === "no_key") { el.innerHTML = `<h2>🧹 Сортировщик отзывов <small>Claude Haiku, раз в час</small></h2>
    <p style="margin:0">Готов к работе, но ещё не подключён к базе отзывов: нужен ключ. Это 2 минуты —
    <a href="#ap-rel">инструкция в «Релизы и планы» → «Подключения»</a>.</p>`; return; }
  const c = tri.counts || {}, sm = tri.summary || {};
  el.innerHTML = `<h2>🧹 Сводка сортировщика <small>${sm.at ? "обновлена " + ago(sm.at) : ""} · Claude Haiku, раз в час</small></h2>
    ${sm.text ? `<div class="sum" style="font-size:15px">${esc(sm.text)}</div>` : `<p class="muted">Отзывов пока нет — сводка появится с первым.</p>`}
    <div class="chips" style="margin:10px 0">${Object.entries(TYPE).map(([k, [n, col]]) => `<span class="chip" style="border-color:${col}">${n}: <b class="num">${(c.by_type || {})[k] || 0}</b></span>`).join("")}
      <span class="chip" style="border-color:var(--critical)">🔥 важных открыто: <b class="num">${c.important_open || 0}</b></span>
      <span class="chip">дублей: <b class="num">${c.dups || 0}</b></span>${c.unsorted ? `<span class="chip">ждут разбора: <b class="num">${c.unsorted}</b></span>` : ""}</div>
    ${(sm.themes || []).length ? `<h3 style="font-size:12px;margin:8px 0 4px;letter-spacing:.06em">ГЛАВНЫЕ ТЕМЫ</h3>` + sm.themes.map(t => { const [n, col] = TYPE[t.type] || TYPE.other;
      return `<div class="row-item"><span><span class="ap-k" style="background:${col}">${n}</span> ${esc(t.title)}</span><span class="muted">${t.count} шт · важность ${t.importance}</span></div>`; }).join("") : ""}
    ${(tri.errors || []).length ? `<p class="muted" style="font-size:12px;color:var(--warning)">⚠️ ${esc(tri.errors.join(" · "))}</p>` : ""}`;
}
function renderPosthog() {
  const el = g$("ap-ph"); if (!el) return;
  const ph = tri?.posthog;
  if (!ph?.connected) { el.innerHTML = `<h2>📈 PostHog <small>не подключён</small></h2>
    <p style="margin:0">Бесплатная аналитика (до ~1 млн событий в месяц): что игроки делают в играх, записи сессий (видно, где путаются), короткие опросы прямо в игре.
    Цифры появятся здесь сами. <a href="#ap-rel">Как подключить →</a></p>`; return; }
  const days = ph.days || [], last = days[days.length - 1] || {};
  el.innerHTML = `<h2>📈 PostHog <small>30 дней · обновлено ${ago(ph.at)}</small></h2>
    <div class="chips" style="margin-bottom:8px"><span class="chip">игроков сегодня: <b class="num">${nf(last.users || 0)}</b></span>
      <span class="chip">событий сегодня: <b class="num">${nf(last.events || 0)}</b></span>
      <span class="chip">игроков за 30 дней (сумма по дням): <b class="num">${nf(sum(days, d => d.users))}</b></span>
      <a class="chip" href="${esc(ph.host || "https://eu.posthog.com")}" target="_blank">открыть PostHog →</a></div>
    <svg class="chart" id="ap-ch-ph"></svg>`;
  barChart(g$("ap-ch-ph"), days.map(d => ({ label: dd(d.d), value: d.users, color: "#f9bd2b" })), { unit: "игроков" });
}
function renderConnect() {
  const el = g$("ap-connect"); if (!el) return;
  const ok = v => v ? `<span class="badge" style="color:var(--good)">✓ подключено</span>` : `<span class="badge" style="color:var(--warning)">ждёт вас</span>`;
  el.innerHTML = `<h2>🔌 Подключения <small>что сделать один раз, чтобы всё заработало</small></h2>
    <div class="ap-road">
    <div><h3 style="font-size:14px;margin:0 0 6px">🧹 Сортировщик отзывов ${ok(tri && tri.status !== "no_key")}</h3>
      <ol class="ap-steps">
        <li>Откройте <a href="https://supabase.com/dashboard" target="_blank">supabase.com</a> → проект <b>kubiki</b> → Project Settings → <b>API Keys</b>.</li>
        <li>Во вкладке «Secret keys» нажмите «Add new secret key» (или скопируйте готовый, он начинается с <code>sb_secret_</code>).</li>
        <li>Откройте <a href="${REPO}/settings/secrets/actions/new" target="_blank">секреты репозитория agent-factory</a>: Name — <code>KUBIKI_SUPABASE_SECRET</code>, Secret — вставить ключ → Add secret.</li>
        <li>Готово: через час (или сразу — <a href="${REPO}/actions/workflows/apps.yml" target="_blank">Actions → apps → Run workflow</a>) появится сводка, а важные отзывы придут вам в Telegram.</li>
      </ol>
      <p class="muted" style="font-size:12px">Ключ даёт полный доступ к базе игр: только в секреты GitHub, никому не пересылать. Сортировщик им только читает отзывы.</p></div>
    <div><h3 style="font-size:14px;margin:0 0 6px">📈 PostHog ${ok(tri?.posthog?.connected)}</h3>
      <ol class="ap-steps">
        <li>Зарегистрируйтесь на <a href="https://eu.posthog.com/signup" target="_blank">posthog.com</a> (бесплатно, сервер в Европе — EU).</li>
        <li>Скопируйте <b>Project API key</b> (начинается с <code>phc_</code>, он не секретный) и передайте его сессии Claude Code проекта kubiki: «подключи PostHog в игры: аналитика, записи сессий, опросы».</li>
        <li>Для цифр на этом пульте: Settings → <b>Personal API keys</b> → Create, доступ «Query: Read». В <a href="${REPO}/settings/secrets/actions/new" target="_blank">секреты</a> положите <code>POSTHOG_PERSONAL_KEY</code> и <code>POSTHOG_PROJECT_ID</code> (число из адреса проекта). Если выбрали US — ещё <code>POSTHOG_HOST</code> = <code>https://us.posthog.com</code>.</li>
      </ol></div>
    <div><h3 style="font-size:14px;margin:0 0 6px">🏪 Магазины приложений <span class="badge" style="color:var(--text-secondary)">на будущее</span></h3>
      <p style="margin:0 0 6px;font-size:13px">Когда игры выйдут в магазины, отзывы оттуда можно брать тем же сортировщиком — только через официальные API:</p>
      <ul class="ap-steps"><li><b>Google Play Developer API</b> — отзывы и ответы на них, выпуск версий. Нужен аккаунт разработчика ($25 один раз) и сервисный аккаунт Google Cloud.</li>
        <li><b>App Store Connect API</b> — отзывы и ответы, TestFlight, релизы. Нужен Apple Developer Program ($99 в год) и API-ключ.</li></ul>
      <p class="muted" style="font-size:12px">Пока не подключаем: решите сами, когда дойдёт до магазинов.</p></div>
    </div>`;
}
function renderAgents() {
  const k = data ? kpis(data) : null, last = (data?.days || []).slice(-1)[0] || {}, nw = fbNew(), lc = commits?.[0];
  const A = [
    { face: "🎲", color: "#e8a400", name: "Игра «Кубики»", role: "Пишет в базу каждое действие игрока: вход, партия, минута игры, «поделился»",
      to: "База (Supabase)", who: "Сервер и аналитик", st: data ? [["Игроков сегодня", last.dau ?? 0], ["Партий сегодня", last.games ?? 0], ["Всего заходили", data.players], ["Лучший рекорд", nf(data.best)]] : null },
    { face: "🛡️", color: "#2fae8a", name: "Сторож рекордов", role: "Сервер переигрывает каждую партию по ходам и не пускает в рейтинг подделки",
      to: "Рейтинг «Весь мир» и «Друзья»", who: "Сам себя: всё проверяется на сервере", st: data ? [["Партий за 30 дней", nf(sum(data.days || [], d => d.games))], ["Задание дня сегодня", (last.daily ?? 0) + " чел."], ["Пар друзей", data.friendships], ["Очки с телефона", "не принимаются"]] : null },
    { face: "💬", color: "#7a5cd6", name: "Сборщик отзывов", role: "Кнопка 💬 в Кубиках, Выходе и Квартале: идея, ошибка или другое — всё в одну папку",
      to: "Раздел «Обратная связь»", who: "Вы — отмечаете «прочитано» и «сделано»", st: data ? [["Всего отзывов", fb.length], ["Новых", nw], ["Идей", fb.filter(f => f.kind === "idea").length], ["Ошибок", fb.filter(f => f.kind === "bug").length]] : null },
    { face: "🧹", color: "#5fae3a", name: "Сортировщик отзывов (ИИ)", role: "Раз в час: баг, идея, похвала или вопрос; ищет дубли, ставит важность 1–5, пишет сводку. Claude Haiku",
      to: "Сводка в «Обратной связи», важное — вам в Telegram", who: "Вы", st: triStats() },
    { face: "📈", color: "#3aa0c8", name: "Аналитик пульта", role: "Считает 6 целей этапа: сыграли, минуты, возврат на 1-й и 7-й день, партии, «делятся»",
      to: "Вы — «Обзор» и «Кубики: цифры»", who: "Вы решаете, что дальше (правила — в «Релизах и планах»)", st: k ? [["Целей выполнено", `${won(k)} из ${k.length}`], ["Возврат на 1-й день", k[2].v + "%"], ["Минут в день", k[1].v], ["Делятся", k[5].v + "%"]] : null },
    { face: "🧑‍💻", color: "#d68a2f", name: "Разработчик (Claude Code)", role: "Отдельная сессия в проекте kubiki: делает игры, чинит по отзывам, ведёт STATUS.md",
      to: "Новая версия на uyzo.github.io/kubiki", who: "Вы — ставите задачи в его сессии", st: commits ? [["Последний релиз", lc ? agoIso(lc.commit.author.date) : "—"], ["Изменений за 7 дней", commitsSince(7)], ["За 30 дней", commitsSince(30)], ["STATUS.md", status?.upd || "—"]] : null },
    { face: "👤", color: "#8a96b0", name: "Вы — владелец", role: "Читаете отзывы, смотрите цели, решаете, какую игру развивать дальше",
      to: "Задачи разработчику", who: "—", st: [["Ждут вас отзывов", data ? nw : "войдите"], ["Задач в «Не забыть»", status ? status.todo.filter(t => !t.done).length : "—"], ["Проектов", PROJECTS.length], ["В тесте", PROJECTS.filter(p => p.live).length]] },
  ];
  g$("ap-agents").innerHTML = A.map(a => `<div class="card ap-agent busy"><div class="top">${figure(a)}<div><b>${a.face} ${esc(a.name)}</b><span>${esc(a.role)}</span></div></div>
    ${a.st ? `<div class="stats">${a.st.map(([l, v]) => `<div><b>${esc(v)}</b><span>${esc(l)}</span></div>`).join("")}</div>` : `<p class="muted" style="font-size:12px">Цифры — после входа.</p>`}
    <div class="who"><span>➡️ Передаёт: <b>${esc(a.to)}</b></span><span>👀 Кто смотрит: <b>${esc(a.who)}</b></span></div></div>`).join("");
}

function tagBadges(f) {
  const t = tagOf(f); if (!t) return "";
  const [n, col] = TYPE[t.type] || TYPE.other, hot = t.importance >= 4;
  return ` <span class="ap-tag" style="border-color:${col};color:${col}" title="Разметка ИИ-сортировщика">🧹 ${n}</span>`
    + `<span class="ap-tag" style="${hot ? "border-color:var(--critical);color:var(--critical)" : ""}" title="Важность 1–5">${hot ? "🔥 " : ""}важность ${t.importance}</span>`
    + (t.dup ? `<span class="ap-tag" title="Про то же самое, что отзыв №${t.dup}">дубль №${t.dup}</span>` : "");
}
function renderFb() {
  renderTriage();
  const list = g$("ap-fb-list"); if (!list) return;
  g$("ap-fb-games").innerHTML = [{ id: "all", name: "Все игры" }, ...GAMES].map(g => { const n = fbNew(g.id);
    return `<button data-g="${g.id}" class="${fbGame === g.id ? "on" : ""}">${esc(g.name)}${n ? ` · ${n}` : ""}</button>`; }).join("");
  g$("ap-fb-st").innerHTML = [["new", "Новые"], ["seen", "Прочитанные"], ["done", "Сделано"], ["all", "Все"]].map(([v, n]) => `<button data-s="${v}" class="${fbStatus === v ? "on" : ""}">${n}</button>`).join("");
  g$("ap-fb-games").querySelectorAll("button").forEach(b => b.onclick = () => { fbGame = b.dataset.g; renderFb(); });
  g$("ap-fb-st").querySelectorAll("button").forEach(b => b.onclick = () => { fbStatus = b.dataset.s; renderFb(); });
  g$("ap-fb-sort").innerHTML = [["imp", "Сначала важные"], ["time", "Сначала свежие"]].map(([v, n]) => `<button data-o="${v}" class="${fbSort === v ? "on" : ""}">${n}</button>`).join("");
  g$("ap-fb-sort").querySelectorAll("button").forEach(b => b.onclick = () => { fbSort = b.dataset.o; renderFb(); });
  if (!data) { list.innerHTML = `<p class="muted">Отзывы видно после входа (форма выше).</p>`; return; }
  const items = fb.filter(f => (fbGame === "all" || f.g === fbGame) && (fbStatus === "all" || f.status === fbStatus));
  if (fbSort === "imp") items.sort((a, b) => ((tagOf(b)?.importance || 0) - (tagOf(a)?.importance || 0)) || (Date.parse(b.at) - Date.parse(a.at)));
  const label = { new: "Вернуть в новые", seen: "Прочитано", done: "Сделано ✓" };
  list.innerHTML = items.map(f => { const g = GAMES.find(x => x.id === f.g), kd = KIND[f.kind] || KIND.other;
    return `<div class="ap-fb ${esc(f.status)}"><div class="t">${esc(f.text)}</div><div class="m">
      <span class="k" style="background:${g.col}">${esc(g.name)}</span>${f.where ? `<span>${esc(f.where)}</span>` : ""}<span class="k" style="background:${kd[1]}">${kd[0]}</span>${tagBadges(f)}
      <span>${esc(f.nick || "")}</span><span>${new Date(f.at).toLocaleString("ru-RU", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}</span>
      <span class="a">${Object.keys(label).filter(s => s !== f.status).map(s => `<button class="ap-btn ghost sm" data-id="${esc(f.id)}" data-to="${s}">${label[s]}</button>`).join("")}</span></div></div>`; }).join("")
    || `<p class="muted">${fbStatus === "new" ? "Новых отзывов нет. Игроки пишут через кнопку 💬 в игре." : "Здесь пока пусто."}</p>`;
  list.querySelectorAll("button[data-to]").forEach(b => b.onclick = async () => {
    const f = fb.find(x => String(x.id) === b.dataset.id); if (!f) return; const old = f.status; f.status = b.dataset.to; render();
    try { await call("/rest/v1/rpc/feedback_set", { p_id: +f.id, p_status: f.status }, await token()); }
    catch { f.status = old; render(); alert("Не удалось сохранить: нет связи"); } });
}

function renderReleases() {
  const k = data ? kpis(data) : null;
  g$("ap-road").innerHTML = PROJECTS.map(p => `<div class="card ap-proj" style="--pc:${p.color};cursor:default">
    <div class="nm"><i>${p.face}</i>${esc(p.name)} <span class="ap-st">${esc(p.status)}</span></div><div class="stg">${esc(p.stage)}</div>
    <ul class="ap-check">${(p.live ? (k || kpis({ d1: {}, d7: {} })).map(x => [x.l, `${x.t}${x.u}`, k && x.v >= x.t && !x.few]) : p.plan.map(x => [...x, false]))
      .map(([a, b, ok]) => `<li class="${ok ? "done" : ""}"><span>${ok ? "✅" : "🎯"}</span><span>${esc(a)}: <b>${esc(b)}</b></span></li>`).join("")}</ul>
    ${p.link ? `<a href="${p.link}" target="_blank">▶ Открыть игру</a>` : ""}</div>`).join("");
  g$("ap-commits").innerHTML = commitList(15);
  renderConnect();
  g$("ap-upd-status").textContent = status?.upd ? "STATUS.md от " + status.upd : "";
  g$("ap-next").innerHTML = !status ? `<p class="muted">Загрузка STATUS.md…</p>` :
    `<h3 style="font-size:12px;margin:0 0 4px">Не забыть</h3><ul class="ap-check">${status.todo.map(t => `<li class="${t.done ? "done" : ""}"><span>${t.done ? "✅" : "⬜"}</span><span>${esc(t.text)}</span></li>`).join("")}</ul>
     ${status.next.length ? `<h3 style="font-size:12px;margin:12px 0 4px">«Выход»: по порядку</h3><ul class="ap-check">${status.next.map((t, i) => `<li><span class="num">${i + 1}.</span><span>${esc(t)}</span></li>`).join("")}</ul>` : ""}
     ${status.decide.length ? `<h3 style="font-size:12px;margin:12px 0 4px">Как решаем, что дальше</h3><ul class="ap-check">${status.decide.map(t => `<li><span>⚖️</span><span>${esc(t)}</span></li>`).join("")}</ul>` : ""}`;
}

/* ---------- запуск ---------- */
// apps.js подключён ДО основного скрипта: разделы уже в #views, когда index.html первый раз вызывает showView
mount();
document.addEventListener("DOMContentLoaded", () => {
  if (typeof showView !== "function") return;
  if (typeof DEPTS === "object") DEPTS.apps = "ap-over";
  const base = showView;
  showView = v => { base(v); afterView(VIEW); };      // общий переключатель + своё
  render();
  if (isApps(VIEW)) showView(VIEW);
  setInterval(() => isApps(VIEW) && !document.hidden && load(), 5 * 60e3);
});
})();
