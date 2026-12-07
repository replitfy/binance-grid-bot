"use strict";
const $ = (id) => document.getElementById(id);
const ALL = "__all__";
let selectedKey = localStorage.getItem("sel") || "";
let activeTab = "wallet";
let timer = null;
let lastStatus = null;

// ------------------------------------------------------------- utilidades
function el(tag, props, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (k === "class") e.className = v;
    else if (k === "text") e.textContent = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else e.setAttribute(k, v);
  }
  for (const kid of kids) if (kid != null) e.append(kid);
  return e;
}
// moeda de exibição: US$ (padrão) ou R$ pela cotação USDT/BRL do dia
let cur = localStorage.getItem("cur") === "BRL" ? "BRL" : "USD";
let fx = null;
const money = (v) => (cur === "BRL" && fx ? v * fx : v);
const sym$ = () => (cur === "BRL" && fx ? "R$" : "$");
const usd = (v, d = 2) => { const x = money(v); return (x < 0 ? "-" : "") + sym$() + Math.abs(x).toLocaleString("pt-BR", { minimumFractionDigits: d, maximumFractionDigits: d }); };
const sgn = (v, d = 2) => (v >= 0 ? "+" : "") + v.toFixed(d);
function px(v) {
  if (!v) return "–";
  const d = v >= 1000 ? 2 : v >= 1 ? 4 : v >= 0.01 ? 5 : 8;
  return Number(v.toFixed(d)).toString();
}
const TZ = "America/Sao_Paulo";   // horário de Brasília em todo o painel
const when = (ts) => (ts ? new Date(ts * 1000).toLocaleString("pt-BR", { timeZone: TZ }) : "–");
const shortWhen = (ts) => (ts ? new Date(ts * 1000).toLocaleString("pt-BR", { timeZone: TZ, day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }) : "–");
function toast(msg, kind) {
  const t = el("div", { class: "t " + (kind || ""), text: msg });
  $("toast").append(t);
  setTimeout(() => t.remove(), kind === "bad" ? 8000 : 5000);
}
async function api(path, body) {
  const opts = { credentials: "same-origin" };
  if (body !== undefined) {
    opts.method = "POST";
    opts.headers = { "Content-Type": "application/json", "X-Requested-With": "dashboard" };
    opts.body = JSON.stringify(body);
  }
  const r = await fetch(path, opts);
  if (r.status === 401 && path !== "/api/login") { showLogin(); throw new Error("auth"); }
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || "HTTP " + r.status);
  return j;
}

// ------------------------------------------------------------------ login
function showLogin() {
  clearInterval(timer);
  $("app").classList.add("hidden");
  $("login").classList.remove("hidden");
  $("pw").focus();
}
$("login-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  $("login-err").textContent = "";
  try {
    await api("/api/login", { password: $("pw").value });
    $("pw").value = "";
    start();
  } catch (e) { $("login-err").textContent = e.message; }
});
$("logout").addEventListener("click", async () => {
  try { await api("/api/logout", {}); } catch (e) { /* ignora */ }
  showLogin();
});

// ----------------------------------------------------------------- status
async function refresh() {
  if (Date.now() - fxAt > (fx ? 300000 : 30000)) loadFx();
  let s;
  try { s = await api("/api/status?key=" + encodeURIComponent(selectedKey)); }
  catch (e) { if (e.message !== "auth") $("updated").textContent = "sem conexão: " + e.message; return; }
  lastStatus = s;
  // primeira vez com mais de uma moeda operando: abre direto em "Todas as moedas"
  if (!localStorage.getItem("sel") && selectedKey !== ALL && s.wallet && s.wallet.rows.filter((r) => r.counted).length > 1) {
    selectedKey = ALL; localStorage.setItem("sel", ALL);
    return refresh();
  }
  $("login").classList.add("hidden");
  $("app").classList.remove("hidden");
  renderHeader(s);
  renderCards(s.detail, s.portfolio, s.details);
  renderSpeed(s);
  renderGauge(s.detail, s.details);
  if (s.details) {
    drawMulti();
  } else if (s.detail) {
    $("chart-legend").classList.add("hidden");
    selectedKey = s.selected;
    drawChart("/api/equity?key=" + encodeURIComponent(selectedKey), s.detail.capital);
  } else if (s.portfolio) {
    $("chart-legend").classList.add("hidden");
    drawChart("/api/portfolio", s.portfolio.capital);
  } else {
    $("chart-empty").classList.remove("hidden");
    $("chart").classList.add("hidden");
  }
  renderCandles(s);
  renderTab();
  $("updated").textContent = "atualizado " + new Date().toLocaleTimeString("pt-BR", { timeZone: TZ });
}

function renderHeader(s) {
  const svc = s.service;
  const sb = $("svc-badge");
  if (!svc.available) { sb.textContent = "serviço: indisponível"; sb.className = "badge"; }
  else if (svc.load_state === "not-found") { sb.textContent = "serviço não instalado"; sb.className = "badge bad"; }
  else if (svc.active_state === "active") { sb.textContent = "● rodando"; sb.className = "badge ok"; }
  else if (svc.active_state === "activating") { sb.textContent = "reiniciando…"; sb.className = "badge bad"; }
  else { sb.textContent = "■ parado"; sb.className = "badge bad"; }

  const mode = (s.detail && s.detail.mode) || svc.mode || "?";
  const mb = $("mode-badge");
  mb.textContent = mode === "live" ? "DINHEIRO REAL" : mode.toUpperCase();
  mb.className = "badge " + mode;

  const sel = $("bot-select");
  const nAct = s.wallet ? s.wallet.rows.filter((r) => r.counted).length : 0;
  const sig = nAct + ":" + s.states.map((x) => x.key).join("|");
  if (sel.dataset.sig !== sig) {
    const opts = s.states.map((x) => el("option", { value: x.key, text: `${x.symbol} (${x.mode})` }));
    if (s.states.length > 1) opts.unshift(el("option", { value: ALL, text: `Todas as moedas (${nAct})` }));
    sel.replaceChildren(...opts);
    sel.dataset.sig = sig;
  }
  if (s.selected) sel.value = s.selected;
  sel.classList.toggle("hidden", s.states.length === 0);

  const banner = $("banner");
  const waitingAll = s.details ? s.details.filter((x) => !x.grid_active && !x.stopped) : [];
  const d = s.detail || waitingAll[0] || null;
  let msg = "", bad = false;
  if (s.stop_file) { msg = "Parada segura pendente (arquivo STOP). O robô vai vender a posição e encerrar."; }
  else if (d && d.stopped) { msg = `Robô parado: ${d.stop_reason || "parada"}. Use "Reativar após parada" e depois "Iniciar".`; bad = true; }
  else if (svc.available && svc.active_state === "active" && !d && !s.details) { msg = waitingMessage(s.selector); }
  else if (d && d.paused_until && d.paused_until * 1000 > Date.now()) { msg = "Em pausa após stop-loss até " + when(d.paused_until) + "."; }
  else if (d && !d.grid_active && svc.active_state === "active") {
    msg = waitMessage(d) + (waitingAll.length > 1 ? ` (+${waitingAll.length - 1} outra(s) moeda(s) sem grid)` : "");
  }
  banner.textContent = msg;
  // botão para o operador liberar a entrada manualmente (moeda sem grid, rodando, não parada)
  const canRelease = d && !d.grid_active && !d.stopped && svc.active_state === "active";
  if (canRelease && !d.release_pending && msg && !bad) {
    banner.append(" ", el("button", { class: "btn small primary", text: "Liberar entrada agora", onclick: () => releaseNow(d) }));
  }
  banner.classList.toggle("hidden", !msg);
  banner.classList.toggle("bad", bad);

  const running = svc.active_state === "active" || svc.active_state === "activating";
  for (const b of document.querySelectorAll(".controls .btn")) {
    const a = b.dataset.act;
    b.disabled = (a === "start" && running) || (a === "stop" && !running) || (a === "stop_service" && !running)
      || (a === "cancel_stop" && !s.stop_file) || (a === "reset" && (running || !(d && d.stopped)));
  }
}

function waitMessage(d) {
  const sym = d.symbol;
  if (d.release_pending) return `Liberação pedida para ${sym}: o robô monta o grid no próximo ciclo (até ~20 s).`;
  const h = d.idle_since ? (Date.now() / 1000 - d.idle_since) / 3600 : 0;
  const dur = h >= 1 ? `${Math.floor(h)}h${String(Math.round((h % 1) * 60)).padStart(2, "0")}` : `${Math.round(h * 60)} min`;
  let m = `Sem grid ativo em ${sym}` + (d.idle_since ? ` há ${dur}` : "") + ": " + (d.wait_reason || "aguardando o filtro de tendência liberar") + ".";
  if (d.max_wait_hours && d.idle_since) {
    const left = d.max_wait_hours - h;
    m += left > 0 ? ` Se continuar assim, o robô troca por uma moeda apta em ${left >= 1 ? Math.floor(left) + "h" : Math.round(left * 60) + " min"}.` : " Troca por moeda apta iminente.";
  }
  return m;
}

async function releaseNow(d) {
  const live = d.mode === "live";
  if (!confirm(`Liberar ${d.symbol} agora? O robô vai montar o grid ignorando o filtro de tendência (a moeda pode estar em queda e o stop-loss continua valendo).`)) return;
  const body = { key: d.key };
  if (live) { const pw = prompt("Modo REAL: digite a senha do painel para confirmar."); if (!pw) return; body.password = pw; }
  try { const r = await api("/api/release", body); toast(r.message, "good"); } catch (e) { toast(e.message, "bad"); }
  setTimeout(refresh, 1500);
}

function waitingMessage(sel) {
  if (!sel) return "Aguardando a primeira seleção de moedas (o screener leva cerca de 1 minuto).";
  const hh = (t) => new Date(t * 1000).toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit", timeZone: TZ });
  let m = `Em caixa. Última seleção às ${hh(sel.ts)}: ${sel.total} moedas analisadas, ${sel.trend_ok} passaram no filtro de tendência`;
  if (sel.dropped_max_dd.length) m += `, mas ${sel.dropped_max_dd.length} foram descartadas por já terem atingido a perda máxima no backtest (${sel.dropped_max_dd.slice(0, 6).map((x) => x.replace("USDT", "")).join(", ")}${sel.dropped_max_dd.length > 6 ? "…" : ""})`;
  m += sel.candidates.length ? `. Candidatas: ${sel.candidates.length}.` : ". Nenhuma candidata.";
  if (!sel.screener_ok) m += " (o screener falhou nesta rodada)";
  if (sel.next_check) m += ` Próxima checagem às ${hh(sel.next_check)}.`;
  return m;
}

function renderCardsAll(ds) {
  const set = (id, txt, cls) => { const e = $(id); e.textContent = txt; if (cls !== undefined) e.className = "val " + cls; };
  const sum = (k) => ds.reduce((a, x) => a + (x[k] || 0), 0);
  const eq = sum("equity"), cap = sum("capital"), pnl = eq - cap;
  const dd = Math.max(0, (1 - eq / (cap || 1)) * 100);
  set("c-equity", usd(eq));
  $("c-equity-sub").textContent = `${ds.length} moedas · capital ${usd(cap)}`;
  setPnl(pnl, (pnl / (cap || 1)) * 100);
  const gp = sum("grid_profit"), fees = sum("fees");
  set("c-grid", usd(gp, 3), gp >= 0 ? "pos" : "neg");
  $("c-cycles").textContent = `${sum("cycles")} ciclos · ${sum("grids_built")} grids · ${sum("stoplosses")} stops`;
  set("c-fees", usd(fees, 3));
  $("c-fees-sub").textContent = gp ? `${((fees / Math.max(gp + fees, 1e-9)) * 100).toFixed(0)}% do ganho bruto` : "";
  set("c-dd", dd.toFixed(1) + "%");
  const lim = Math.max(...ds.map((x) => x.drawdown_limit_pct), 1);
  $("dd-bar").style.width = Math.min(100, (dd / lim) * 100) + "%";
  $("dd-bar").style.background = dd > lim * 0.66 ? "var(--red)" : dd > lim * 0.33 ? "var(--yellow)" : "var(--green)";
  $("c-dd-sub").textContent = `limite de parada ${lim}% (por moeda)`;
  const nb = ds.filter((x) => x.base_value > 1).length;
  set("c-pos", `${nb} de ${ds.length}`);
  $("c-pos-sub").textContent = `moedas com posição · ≈ ${usd(sum("base_value"))} em moedas · livre ${usd(sum("usdt"))}`;
}

function renderCards(d, pf, ds) {
  if (ds && ds.length) return renderCardsAll(ds);
  const set = (id, txt, cls) => { const e = $(id); e.textContent = txt; if (cls !== undefined) e.className = "val " + cls; };
  if (!d && pf) {
    set("c-equity", usd(pf.equity));
    $("c-equity-sub").textContent = pf.status;
    const pnl = pf.equity - pf.capital;
    setPnl(pnl, (pnl / (pf.capital || 1)) * 100);
    for (const id of ["c-grid", "c-fees", "c-dd", "c-pos"]) set(id, "–");
    for (const id of ["c-cycles", "c-fees-sub", "c-dd-sub", "c-pos-sub"]) $(id).textContent = "";
    $("dd-bar").style.width = "0";
    return;
  }
  if (!d) {
    for (const id of ["c-equity", "c-pnl", "c-grid", "c-fees", "c-dd", "c-pos"]) set(id, "–");
    for (const id of ["c-equity-sub", "c-pnl-sub", "c-cycles", "c-fees-sub", "c-dd-sub", "c-pos-sub"]) $(id).textContent = "";
    $("dd-bar").style.width = "0";
    return;
  }
  set("c-equity", usd(d.equity));
  $("c-equity-sub").textContent = `capital inicial ${usd(d.capital)}`;
  setPnl(d.pnl, d.pnl_pct);
  set("c-grid", usd(d.grid_profit, 3), d.grid_profit >= 0 ? "pos" : "neg");
  $("c-cycles").textContent = `${d.cycles} ciclos · ${d.grids_built} grids · ${d.stoplosses} stops`;
  set("c-fees", usd(d.fees, 3));
  $("c-fees-sub").textContent = d.grid_profit ? `${((d.fees / Math.max(d.grid_profit + d.fees, 1e-9)) * 100).toFixed(0)}% do ganho bruto` : "";
  set("c-dd", d.drawdown_pct.toFixed(1) + "%");
  const used = Math.min(100, (d.drawdown_pct / d.drawdown_limit_pct) * 100);
  const bar = $("dd-bar");
  bar.style.width = used + "%";
  bar.style.background = used > 66 ? "var(--red)" : used > 33 ? "var(--yellow)" : "var(--green)";
  $("c-dd-sub").textContent = `limite de parada ${d.drawdown_limit_pct}%`;
  const qty = d.base >= 1000 ? Math.round(d.base).toLocaleString("pt-BR") : d.base >= 1 ? d.base.toLocaleString("pt-BR", { maximumFractionDigits: 4 }) : d.base.toPrecision(4);
  set("c-pos", `${qty} ${d.symbol.replace("USDT", "")}`);
  $("c-pos-sub").textContent = `≈ ${usd(d.base_value)} · livre ${usd(d.usdt)}`;
}

function buildGauge(d) {
  const lo = d.stop_price, hi = d.hi * 1.01;
  const pos = (v) => Math.max(0, Math.min(100, ((v - lo) / (hi - lo)) * 100));
  const nb = d.orders.filter((o) => o.side === "buy").length;
  const head = el("h3", { text: d.symbol.replace("USDT", "") + " " }, el("span", { class: "muted",
    text: `${d.pnl >= 0 ? "+" : "-"}${usd(Math.abs(d.pnl))} (${d.pnl_pct.toFixed(2)}%) · ${d.cycles} ciclos` }));
  if (!d.grid_active) {
    return el("div", { class: "gblock" }, head, el("div", { class: "muted", text: d.wait_reason ? "Sem grid ativo: " + d.wait_reason + "." : "Sem grid ativo no momento." }));
  }
  const g = el("div", { class: "gauge" }, el("div", { class: "g-stop" }), el("div", { class: "g-buy" }), el("div", { class: "g-sell" }), el("div", { class: "g-price" }));
  const [stopE, buyE, sellE, priceE] = g.children;
  stopE.style.left = "0%";
  const pLo = pos(d.lo), pHi = pos(d.hi), pNow = Math.max(pLo, Math.min(pHi, pos(d.price)));
  buyE.style.left = pLo + "%"; buyE.style.width = pNow - pLo + "%";
  sellE.style.left = pNow + "%"; sellE.style.width = pHi - pNow + "%";
  priceE.style.left = `calc(${pos(d.price)}% - 2px)`;
  for (const o of d.orders) {
    const t = el("div", { class: "g-tick " + o.side });
    t.style.left = pos(o.price) + "%";
    t.title = (o.side === "buy" ? "Compra " : "Venda ") + px(o.price);
    g.append(t);
  }
  return el("div", { class: "gblock" }, head, g,
    el("div", { class: "g-labels" }, el("span", { text: `stop ${px(d.stop_price)} · faixa ${px(d.lo)}` }), el("span", { text: `agora ${px(d.price)}` }), el("span", { text: `topo ${px(d.hi)}` })),
    el("div", { class: "muted g-info", text: `${d.n} intervalos de ${d.step_pct.toFixed(2)}% · ~${usd(d.per)} por ordem · ${d.orders.length} ordens (${nb} de compra, ${d.orders.length - nb} de venda)` }));
}

function renderGauge(d, ds) {
  const all = $("gauges-all");
  $("gauge-single").classList.toggle("hidden", !!ds);
  all.classList.toggle("hidden", !ds);
  if (ds) {
    $("g-symbol").textContent = `· todas as moedas (${ds.length})`;
    const legend = el("div", { class: "g-legend" }, el("span", { class: "lg buy" }), " zona de compra ", el("span", { class: "lg sell" }), " zona de venda ",
      el("span", { class: "lg stop" }), " stop-loss ", el("span", { class: "lg px" }), " preço agora · traços = ordens abertas");
    all.replaceChildren(...ds.map(buildGauge), legend);
    return;
  }
  const info = $("g-info");
  if (!d || !d.grid_active) {
    $("g-symbol").textContent = d ? d.symbol : "";
    $("gauge").classList.add("hidden"); $("g-legend").classList.add("hidden");
    $("g-lo").textContent = $("g-hi").textContent = $("g-now").textContent = "";
    info.textContent = d ? "Nenhum grid ativo no momento." : "Nenhum estado do robô ainda.";
    return;
  }
  $("gauge").classList.remove("hidden"); $("g-legend").classList.remove("hidden");
  $("g-symbol").textContent = d.symbol + (d.price_live ? "" : " (preço do último ciclo)");
  const lo = d.stop_price, hi = d.hi * (1 + 0.01);
  const pos = (v) => Math.max(0, Math.min(100, ((v - lo) / (hi - lo)) * 100));
  $("g-stop").style.left = "0%";
  // zona de compra = da base da faixa até o preço; zona de venda = do preço até o topo
  const pLo = pos(d.lo), pHi = pos(d.hi), pNow = Math.max(pLo, Math.min(pHi, pos(d.price)));
  const gb = $("g-buy"), gs = $("g-sell");
  gb.style.left = pLo + "%"; gb.style.width = pNow - pLo + "%";
  gs.style.left = pNow + "%"; gs.style.width = pHi - pNow + "%";
  for (const t of $("gauge").querySelectorAll(".g-tick")) t.remove();
  for (const o of d.orders) {
    const t = document.createElement("div");
    t.className = "g-tick " + o.side;
    t.style.left = pos(o.price) + "%";
    t.title = (o.side === "buy" ? "Compra " : "Venda ") + px(o.price);
    $("gauge").append(t);
  }
  $("g-price").style.left = `calc(${pos(d.price)}% - 2px)`;
  $("g-lo").textContent = `stop ${px(d.stop_price)} · faixa ${px(d.lo)}`;
  $("g-now").textContent = `agora ${px(d.price)}`;
  $("g-hi").textContent = `topo ${px(d.hi)}`;
  const nb = d.orders.filter((o) => o.side === "buy").length;
  info.textContent = `${d.n} intervalos de ${d.step_pct.toFixed(2)}% · ~${usd(d.per)} por ordem · ${d.orders.length} ordens abertas (${nb} de compra, ${d.orders.length - nb} de venda)`;
}

// velocidade = valor ÷ minutos desde o início de cada moeda; no total, soma as velocidades das moedas
function speedFor(list, field) {
  let rate = 0, n = 0;
  for (const d of list) {
    if (!d.started) continue;
    const m = (Date.now() / 1000 - d.started) / 60;
    if (m < 1) continue;                  // menos de 1 minuto: ainda não dá para medir
    rate += (d[field] || 0) / m; n++;
  }
  return n ? rate : null;
}
function paintSpeed(id, rate, label, hint) {
  const e = $(id);
  if (rate === null) { e.textContent = `${label}: aguardando 1 min de operação`; e.className = "speed muted"; e.title = ""; return; }
  const pos = rate >= 0;
  e.textContent = `${label}: ${pos ? "+" : "-"}${usd(Math.abs(rate), 3)}/min`;
  e.className = "speed " + (pos ? "pos" : "neg");
  e.title = `≈ ${pos ? "+" : "-"}${usd(Math.abs(rate) * 60)} por hora ${hint}`;
}
// período desde o início da operação mais antiga, no formato dias:horas:minutos
function renderPeriod(list) {
  const starts = list.map((d) => d.started).filter((x) => x);
  const e = $("c-period");
  if (!starts.length) { e.textContent = "Período: –"; return; }
  const mins = Math.max(0, Math.floor((Date.now() / 1000 - Math.min(...starts)) / 60));
  const d = Math.floor(mins / 1440), h = Math.floor((mins % 1440) / 60), m = mins % 60;
  const p2 = (n) => String(n).padStart(2, "0");
  e.textContent = `Período: ${d}:${p2(h)}:${p2(m)}`;
}
function renderSpeed(s) {
  const list = s.details || (s.detail ? [s.detail] : []);
  renderPeriod(list);
  paintSpeed("c-speed", speedFor(list, "pnl"), "Velocidade", "(resultado total desde o início de cada moeda)");
  paintSpeed("c-speed-grid", speedFor(list, "grid_profit"), "Velocidade do grid", "(só lucro dos ciclos, já com taxas descontadas)");
}

// card de resultado: a % ganha no período é o número principal; o valor em dólares fica embaixo
function setPnl(v, pct) {
  const e = $("c-pnl");
  e.textContent = `${sgn(pct || 0)}%`;
  e.className = "val " + (v >= 0 ? "pos" : "neg");
  $("c-pnl-sub").textContent = `${v >= 0 ? "+" : "-"}${usd(Math.abs(v))}`;
}

// ---------------------------------------------------------------- velas (candlestick)
let candleView = null, candleDrag = null;
let candleSym = "", candleData = null, candleFetchAt = 0, candleKey = "", candleCtx = null, candleHover = -1;
const CD_INT_MIN = { "1m": 1, "5m": 5, "15m": 15, "1h": 60 };

function candleSymbols(s) {
  if (s.details) return s.details.map((d) => d.symbol);
  if (s.detail) return [s.detail.symbol];
  return [];
}
function candleDetail(s) {
  const all = s.details || (s.detail ? [s.detail] : []);
  return all.find((d) => d.symbol === candleSym) || null;
}
async function renderCandles(s) {
  const panel = $("candle-panel");
  const syms = candleSymbols(s);
  panel.classList.toggle("hidden", syms.length === 0);
  if (!syms.length) return;
  const sel = $("cd-coin");
  const sig = syms.join("|");
  if (sel.dataset.sig !== sig) {
    sel.replaceChildren(...syms.map((x) => el("option", { value: x, text: x })));
    sel.dataset.sig = sig;
  }
  // moeda única selecionada no topo manda; em "todas", vale a escolha local
  if (!s.details || !syms.includes(candleSym)) candleSym = s.details ? (syms.includes(candleSym) ? candleSym : syms[0]) : syms[0];
  sel.value = candleSym;
  sel.disabled = !s.details;
  const itv = $("cd-int").value;
  const key = candleSym + ":" + itv;
  if (key !== candleKey || Date.now() - candleFetchAt > 30000) {
    candleFetchAt = Date.now();
    try {
      const r = await api("/api/candles?symbol=" + encodeURIComponent(candleSym) + "&interval=" + itv);
      candleData = r.candles; candleKey = key;
    } catch (e) {
      if (e.message === "auth") return;
      $("cd-info").textContent = "não foi possível carregar as velas agora";
      if (key !== candleKey) { candleData = null; }
    }
  }
  drawCandles(s);
}
function drawCandles(s) {
  const cv = $("candles");
  const all = candleData;
  if (!all || !all.length) { cv.classList.add("hidden"); return; }
  const step = all.length > 1 ? all[1].t - all[0].t : 60000;
  const tEnd = all[all.length - 1].t + step;
  let cs = all;
  if (candleView) {
    cs = all.filter((x) => x.t >= candleView.t0 && x.t < candleView.t1);
    if (cs.length < 5) { candleView = null; cs = all; }
  }
  $("cd-reset").classList.toggle("hidden", !candleView);
  cv.classList.remove("hidden");
  const d = candleDetail(s);
  const itv = $("cd-int").value;
  const hours = (all.length * CD_INT_MIN[itv]) / 60;
  $("cd-symbol").textContent = candleSym + " · preços em USDT";
  $("cd-info").textContent = (candleView ? `zoom: ${cs.length} de ${all.length} velas · ` : "") + `${all.length} velas de ${itv === "1h" ? "1 hora" : CD_INT_MIN[itv] + " min"} (≈ ${hours >= 23.5 ? "24" : hours.toFixed(1).replace(".", ",")} h)` +
    (hours < 23.5 ? " — limite de 1000 velas da corretora" : "");
  const dpr = window.devicePixelRatio || 1;
  const W = cv.clientWidth, H = 320, L = 62, R = 10, T = 10, B = 24, VH = 54;
  cv.width = W * dpr; cv.height = H * dpr;
  const c = cv.getContext("2d");
  c.scale(dpr, dpr);
  c.clearRect(0, 0, W, H);
  // linhas de referência do grid (só as que estão perto da janela, para não achatar as velas)
  const lines = [];
  if (d && d.grid_active) {
    lines.push({ v: d.lo, col: "#4da3ff", dash: [2, 3] }, { v: d.hi, col: "#4da3ff", dash: [2, 3] }, { v: d.stop_price, col: "#ff5c5c", dash: [6, 4] });
    for (const o of d.orders) lines.push({ v: o.price, col: o.side === "buy" ? "#2ecc71" : "#ff9f43", dash: [] , thin: true });
  }
  const wr = s.wallet && s.wallet.rows.find((r) => r.symbol === candleSym && r.counted);
  if (wr && wr.avg_buy) lines.push({ v: wr.avg_buy, col: "#f1c40f", dash: [8, 3] });
  let pmin = Math.min(...cs.map((x) => x.l)), pmax = Math.max(...cs.map((x) => x.h));
  const span0 = pmax - pmin || pmax * 0.01;
  // inclui linhas até 15% da amplitude fora da janela
  const near = lines.filter((l) => l.v > pmin - span0 * 0.6 && l.v < pmax + span0 * 0.6);
  for (const l of near) { pmin = Math.min(pmin, l.v); pmax = Math.max(pmax, l.v); }
  const padp = (pmax - pmin) * 0.05 || pmax * 0.001; pmin -= padp; pmax += padp;
  const plotB = H - B - VH - 6;
  const X = (i) => L + ((i + 0.5) / cs.length) * (W - L - R);
  const Y = (v) => T + (1 - (v - pmin) / (pmax - pmin)) * (plotB - T);
  const bw = Math.max(1, Math.min(14, ((W - L - R) / cs.length) * 0.7));
  c.font = "11px system-ui"; c.lineWidth = 1;
  // grade de preço
  c.strokeStyle = "#263040"; c.fillStyle = "#8a96a8";
  for (let i = 0; i <= 5; i++) {
    const v = pmin + ((pmax - pmin) * i) / 5, y = Y(v);
    c.beginPath(); c.moveTo(L, y); c.lineTo(W - R, y); c.stroke();
    c.fillText(px(v), 4, y + 4);
  }
  // faixa do grid
  if (d && d.grid_active) {
    const y1 = Math.max(T, Y(d.hi)), y2 = Math.min(plotB, Y(d.lo));
    if (y2 > y1) { c.fillStyle = "rgba(77,163,255,0.06)"; c.fillRect(L, y1, W - L - R, y2 - y1); }
  }
  // eixo do tempo (horário de Brasília)
  c.fillStyle = "#8a96a8";
  const nT = Math.max(2, Math.floor((W - L - R) / 90));
  for (let k = 0; k <= nT; k++) {
    const i = Math.min(cs.length - 1, Math.round((k / nT) * (cs.length - 1)));
    const lbl = new Date(cs[i].t).toLocaleTimeString("pt-BR", { timeZone: TZ, hour: "2-digit", minute: "2-digit" });
    const x = X(i), tw = c.measureText(lbl).width;
    c.fillText(lbl, Math.max(L, Math.min(W - R - tw, x - tw / 2)), H - 6);
  }
  // linhas de referência
  for (const l of near) {
    const y = Y(l.v);
    if (y < T || y > plotB) continue;
    c.strokeStyle = l.col; c.globalAlpha = l.thin ? 0.55 : 0.9; c.setLineDash(l.dash);
    c.beginPath(); c.moveTo(L, y); c.lineTo(W - R, y); c.stroke();
  }
  c.setLineDash([]); c.globalAlpha = 1;
  // velas
  const vmax = Math.max(...cs.map((x) => x.v)) || 1;
  cs.forEach((k, i) => {
    const x = X(i), up = k.c >= k.o, col = up ? "#2ecc71" : "#ff5c5c";
    c.strokeStyle = col; c.fillStyle = col;
    c.beginPath(); c.moveTo(x, Y(k.h)); c.lineTo(x, Y(k.l)); c.stroke();
    const yo = Y(k.o), yc = Y(k.c);
    c.fillRect(x - bw / 2, Math.min(yo, yc), bw, Math.max(1, Math.abs(yo - yc)));
    c.globalAlpha = 0.35;
    const vh = (k.v / vmax) * VH;
    c.fillRect(x - bw / 2, H - B - vh, bw, vh);
    c.globalAlpha = 1;
  });
  c.fillStyle = "#8a96a8"; c.fillText("volume", L + 2, H - B - VH + 10);
  candleCtx = { cs, all, step, tEnd, X, Y, L, R, T, plotB, W, H, B, pmin, pmax, snap: c.getImageData(0, 0, cv.width, cv.height), dpr };
  if (candleHover >= 0) drawCrosshair(candleHover);
}
function drawCrosshair(i) {
  const g = candleCtx; if (!g) return;
  const cv = $("candles"), c = cv.getContext("2d");
  c.setTransform(1, 0, 0, 1, 0, 0);
  c.putImageData(g.snap, 0, 0);
  c.scale(g.dpr, g.dpr);
  const k = g.cs[i], x = g.X(i);
  c.strokeStyle = "#8a96a8"; c.setLineDash([3, 3]);
  c.beginPath(); c.moveTo(x, g.T); c.lineTo(x, g.H - g.B); c.stroke(); c.setLineDash([]);
  const when_ = new Date(k.t).toLocaleString("pt-BR", { timeZone: TZ, day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
  const chg = ((k.c / k.o - 1) * 100);
  $("cd-hover").textContent = `${when_} · abertura ${px(k.o)} · máxima ${px(k.h)} · mínima ${px(k.l)} · fechamento ${px(k.c)} (${chg >= 0 ? "+" : ""}${chg.toFixed(2)}%) · volume ${Math.round(k.v).toLocaleString("pt-BR")}`;
}
(function candleEvents() {
  const cv = $("candles");
  cv.addEventListener("mousemove", (e) => {
    const g = candleCtx; if (!g) return;
    const r = cv.getBoundingClientRect();
    const x = e.clientX - r.left;
    const i = Math.round(((x - g.L) / (g.W - g.L - g.R)) * g.cs.length - 0.5);
    if (i < 0 || i >= g.cs.length) return;
    candleHover = i; drawCrosshair(i);
  });
  const setView = (t0, t1) => {
    if (!candleCtx) return;
    const all = candleCtx.all, tMin = all[0].t, tMax = candleCtx.tEnd, minSpan = candleCtx.step * 6;
    let span = Math.max(minSpan, t1 - t0);
    if (span >= tMax - tMin) { candleView = null; }
    else {
      t0 = Math.max(tMin, Math.min(t0, tMax - span));
      candleView = { t0, t1: t0 + span };
    }
    if (lastStatus) drawCandles(lastStatus);
  };
  const curSpan = () => (candleView ? candleView.t1 - candleView.t0 : candleCtx.tEnd - candleCtx.all[0].t);
  const curT0 = () => (candleView ? candleView.t0 : candleCtx.all[0].t);
  cv.addEventListener("wheel", (e) => {
    const g = candleCtx; if (!g) return;
    e.preventDefault();
    const r = cv.getBoundingClientRect();
    const f = Math.max(0, Math.min(1, (e.clientX - r.left - g.L) / (g.W - g.L - g.R)));
    const span = curSpan(), t0 = curT0();
    const ns = span * (e.deltaY < 0 ? 0.8 : 1.25);
    const anchor = t0 + f * span;
    setView(anchor - f * ns, anchor - f * ns + ns);
  }, { passive: false });
  cv.addEventListener("mousedown", (e) => { if (candleCtx && candleView) candleDrag = { x: e.clientX, t0: candleView.t0 }; });
  window.addEventListener("mouseup", () => { candleDrag = null; });
  window.addEventListener("mousemove", (e) => {
    if (!candleDrag || !candleCtx) return;
    const g = candleCtx, span = curSpan();
    const dt = -((e.clientX - candleDrag.x) / (g.W - g.L - g.R)) * span;
    setView(candleDrag.t0 + dt, candleDrag.t0 + dt + span);
  });
  cv.addEventListener("dblclick", () => { candleView = null; if (lastStatus) drawCandles(lastStatus); });
  $("cd-reset").addEventListener("click", () => { candleView = null; if (lastStatus) drawCandles(lastStatus); });
  for (const b of document.querySelectorAll("#cd-zoom button[data-h]")) {
    b.addEventListener("click", () => {
      if (!candleCtx) return;
      const h = Number(b.dataset.h), end = candleCtx.tEnd;
      setView(end - h * 3600000, end);
    });
  }
  const hh = $("cd-from"), ht = $("cd-to");
  $("cd-apply").addEventListener("click", () => {
    if (!candleCtx) return;
    // horas "HH:MM" de Brasília dentro das últimas 24 h
    const pick = (v) => {
      if (!v) return null;
      const [h, m] = v.split(":").map(Number);
      let best = null;
      for (const x of candleCtx.all) {
        const parts = new Date(x.t).toLocaleTimeString("pt-BR", { timeZone: TZ, hour: "2-digit", minute: "2-digit", hour12: false }).split(":").map(Number);
        if (parts[0] === h && parts[1] <= m && m < parts[1] + Math.max(1, candleCtx.step / 60000)) best = x.t;
        else if (parts[0] === h && parts[1] === m) best = x.t;
      }
      return best;
    };
    const a = pick(hh.value), b = pick(ht.value);
    if (a == null || b == null) { toast("Horário fora da janela carregada (últimas 24 h).", "bad"); return; }
    setView(Math.min(a, b), Math.max(a, b) + candleCtx.step);
  });
  cv.addEventListener("mouseleave", () => {
    candleHover = -1;
    if (lastStatus) drawCandles(lastStatus);
    $("cd-hover").textContent = "Passe o mouse sobre o gráfico para ver abertura, máxima, mínima e fechamento.";
  });
  $("cd-coin").addEventListener("change", (e) => { candleSym = e.target.value; candleKey = ""; candleView = null; if (lastStatus) renderCandles(lastStatus); });
  $("cd-int").addEventListener("change", () => { candleKey = ""; candleView = null; if (lastStatus) renderCandles(lastStatus); });
})();

// ---------------------------------------------------------------- gráfico
async function drawChart(url, capital) {
  let pts = [];
  try { pts = (await api(url)).points; } catch (e) { return; }
  if (pts.length === 1) pts = [pts[0], { t: new Date().toISOString().slice(0, 19), equity: pts[0].equity }];
  const cv = $("chart"), empty = $("chart-empty");
  if (pts.length < 2) { cv.classList.add("hidden"); empty.classList.remove("hidden"); return; }
  cv.classList.remove("hidden"); empty.classList.add("hidden");
  const dpr = window.devicePixelRatio || 1;
  const W = cv.clientWidth, H = 220;
  cv.width = W * dpr; cv.height = H * dpr;
  const c = cv.getContext("2d");
  c.scale(dpr, dpr);
  c.clearRect(0, 0, W, H);
  const ys = pts.map((p) => money(p.equity));
  const cap = money(capital || pts[0].equity);
  let lo = Math.min(...ys, cap), hi = Math.max(...ys, cap);
  const pad = (hi - lo) * 0.15 || 0.5; lo -= pad; hi += pad;
  const L = 52, R = 10, T = 10, B = 22;
  const X = (i) => L + (i / (pts.length - 1)) * (W - L - R);
  const Y = (v) => T + (1 - (v - lo) / (hi - lo)) * (H - T - B);
  c.font = "11px system-ui"; c.fillStyle = "#8a96a8"; c.strokeStyle = "#263040"; c.lineWidth = 1;
  for (let i = 0; i <= 4; i++) {
    const v = lo + ((hi - lo) * i) / 4, y = Y(v);
    c.beginPath(); c.moveTo(L, y); c.lineTo(W - R, y); c.stroke();
    c.fillText(sym$() + v.toFixed(2), 4, y + 4);
  }
  c.setLineDash([5, 4]); c.strokeStyle = "#8a96a8";
  c.beginPath(); c.moveTo(L, Y(cap)); c.lineTo(W - R, Y(cap)); c.stroke(); c.setLineDash([]);
  const up = ys[ys.length - 1] >= cap;
  c.strokeStyle = up ? "#2ecc71" : "#ff5c5c"; c.lineWidth = 2;
  c.beginPath();
  pts.forEach((p, i) => (i ? c.lineTo(X(i), Y(money(p.equity))) : c.moveTo(X(i), Y(money(p.equity)))));
  c.stroke();
  c.fillStyle = "#8a96a8";
  c.fillText(pts[0].t.slice(5, 16).replace("T", " "), L, H - 6);
  const last = pts[pts.length - 1].t.slice(5, 16).replace("T", " ");
  c.fillText(last, W - R - c.measureText(last).width, H - 6);
}

const LINE_COLORS = ["#4da3ff", "#2ecc71", "#f1c40f", "#e056fd", "#ff9f43", "#1abc9c"];
async function drawMulti() {
  let series = [];
  try { series = (await api("/api/equity-all")).series; } catch (e) { return; }
  series = series.filter((x) => x.points.length > 0).map((x) => ({ ...x, points: x.points.length === 1
    ? [x.points[0], { t: new Date().toISOString().slice(0, 19), equity: x.points[0].equity }] : x.points }));
  const cv = $("chart"), empty = $("chart-empty"), leg = $("chart-legend");
  if (!series.length) { cv.classList.add("hidden"); leg.classList.add("hidden"); empty.classList.remove("hidden"); return; }
  cv.classList.remove("hidden"); empty.classList.add("hidden"); leg.classList.remove("hidden");
  const dpr = window.devicePixelRatio || 1;
  const W = cv.clientWidth, H = 220;
  cv.width = W * dpr; cv.height = H * dpr;
  const c = cv.getContext("2d");
  c.scale(dpr, dpr); c.clearRect(0, 0, W, H);
  const ts = (p) => Date.parse(p.t);
  const t0 = Math.min(...series.map((x) => ts(x.points[0]))), t1 = Math.max(...series.map((x) => ts(x.points[x.points.length - 1])), t0 + 1);
  const caps = [...new Set(series.map((x) => x.capital))];
  const ys = series.flatMap((x) => x.points.map((p) => money(p.equity)));
  if (caps.length === 1) ys.push(money(caps[0]));
  let lo = Math.min(...ys), hi = Math.max(...ys);
  const pad = (hi - lo) * 0.15 || 0.5; lo -= pad; hi += pad;
  const L = 52, R = 10, T = 10, B = 22;
  const X = (t) => L + ((t - t0) / (t1 - t0)) * (W - L - R);
  const Y = (v) => T + (1 - (v - lo) / (hi - lo)) * (H - T - B);
  c.font = "11px system-ui"; c.fillStyle = "#8a96a8"; c.strokeStyle = "#263040"; c.lineWidth = 1;
  for (let i = 0; i <= 4; i++) {
    const v = lo + ((hi - lo) * i) / 4, y = Y(v);
    c.beginPath(); c.moveTo(L, y); c.lineTo(W - R, y); c.stroke();
    c.fillText(sym$() + v.toFixed(2), 4, y + 4);
  }
  if (caps.length === 1) {
    c.setLineDash([5, 4]); c.strokeStyle = "#8a96a8";
    c.beginPath(); c.moveTo(L, Y(money(caps[0]))); c.lineTo(W - R, Y(money(caps[0]))); c.stroke(); c.setLineDash([]);
  }
  c.lineWidth = 2;
  series.forEach((x, i) => {
    c.strokeStyle = LINE_COLORS[i % LINE_COLORS.length];
    c.beginPath();
    x.points.forEach((p, j) => (j ? c.lineTo(X(ts(p)), Y(money(p.equity))) : c.moveTo(X(ts(p)), Y(money(p.equity)))));
    c.stroke();
  });
  c.fillStyle = "#8a96a8";
  const firstPt = series.map((x) => x.points[0]).sort((a, b) => ts(a) - ts(b))[0];
  const lastPt = series.map((x) => x.points[x.points.length - 1]).sort((a, b) => ts(b) - ts(a))[0];
  const fmt = (p) => p.t.slice(5, 16).replace("T", " ");
  c.fillText(fmt(firstPt), L, H - 6);
  const last = fmt(lastPt);
  c.fillText(last, W - R - c.measureText(last).width, H - 6);
  leg.replaceChildren(...series.map((x, i) => {
    const sw = el("span", { class: "sw" });
    sw.style.background = LINE_COLORS[i % LINE_COLORS.length];
    const e = x.points[x.points.length - 1].equity;
    return el("span", {}, sw, `${x.symbol.replace("USDT", "")} ${usd(e)} (${(((e / x.capital) - 1) * 100).toFixed(2).replace(".", ",")}%)`);
  }), el("span", { text: caps.length === 1 ? "· linha tracejada = capital de cada moeda" : "" }));
}

// ------------------------------------------------------------------- abas
for (const b of document.querySelectorAll(".tabs button")) {
  b.addEventListener("click", () => {
    activeTab = b.dataset.tab;
    for (const x of document.querySelectorAll(".tabs button")) x.classList.toggle("active", x === b);
    for (const t of document.querySelectorAll(".tabc")) t.classList.toggle("hidden", t.id !== "tab-" + activeTab);
    renderTab(true);
  });
}
$("bot-select").addEventListener("change", (e) => { selectedKey = e.target.value; localStorage.setItem("sel", selectedKey); refresh(); });

function table(headers, rows) {
  const t = el("table", {}, el("thead", {}, el("tr", {}, ...headers.map((h) => el("th", { text: h })))),
    el("tbody", {}, ...rows));
  return el("div", { class: "scroll" }, t);
}
const tr = (...cells) => el("tr", {}, ...cells.map((c) => (c instanceof Node ? c : el("td", { text: String(c) }))));

async function renderTab(force) {
  const box = $("tab-" + activeTab);
  const d = lastStatus && lastStatus.detail;
  if (activeTab === "ops") {
    if (force || !box.dataset.loaded) await renderOps(box);
  } else if (activeTab === "orders" && lastStatus && lastStatus.details) {
    const rows = [];
    for (const x of lastStatus.details) {
      for (const o of x.orders.slice().sort((a, b) => b.price - a.price)) {
        const v = (o.price / x.price - 1) * 100;
        rows.push(el("tr", {}, coinCell(x.symbol), el("td", { text: String(o.level) }),
          el("td", { class: "buy", text: o.side === "buy" ? px(o.price) : "" }), el("td", { class: "sell", text: o.side === "sell" ? px(o.price) : "" }),
          el("td", { text: String(o.qty) }), el("td", { text: usd(o.price * o.qty) }), el("td", { text: (v > 0 ? "+" : "") + v.toFixed(2).replace(".", ",") + "%" }), el("td", { text: o.status })));
      }
    }
    if (!rows.length) return box.replaceChildren(el("p", { class: "muted", text: "Nenhuma ordem aberta em nenhuma moeda." }));
    box.replaceChildren(el("p", { class: "note", text: "Ordens abertas de todas as moedas (preços em USDT). Escolha uma moeda no seletor do topo para ver o topo da faixa e o stop-loss." }),
      el("div", { class: "scroll" }, el("table", {},
        el("thead", {}, el("tr", {}, ...["Par", "Nível", "Limite de compra", "Limite de venda", "Quantidade", "Valor", "Dist. do preço", "Status"].map((h) => el("th", { text: h })))),
        el("tbody", {}, ...rows))));
  } else if (activeTab === "orders") {
    if (!d || !d.grid_active) return box.replaceChildren(el("p", { class: "muted", text: "Nenhuma ordem aberta." }));
    const pct = (x) => { const v = (x / d.price - 1) * 100; return (v > 0 ? "+" : "") + v.toFixed(2).replace(".", ",") + "%"; };
    const cell = (cls, txt) => el("td", { class: cls, text: txt });
    // colunas: Nível | Limite de compra | Limite de venda | Quantidade | Valor | Distância | Status
    const mark = (cls, label, buyTxt, sellTxt, dist, note) => el("tr", { class: "mark " + cls },
      cell("", label), cell("", buyTxt), cell("", sellTxt), el("td", { colspan: "2", text: note }), cell("", dist), cell("", ""));
    const rows = d.orders.map((o) => ({ price: o.price, row: el("tr", {},
      cell("", o.level),
      cell("buy", o.side === "buy" ? px(o.price) : ""), cell("sell", o.side === "sell" ? px(o.price) : ""),
      cell("", o.qty), cell("", usd(o.price * o.qty)), cell("", pct(o.price)), cell("", o.status)) }));
    rows.push({ price: d.hi * 1.0000001, row: mark("m-top", "TOPO DA FAIXA", "", px(d.hi), pct(d.hi), "última venda do grid; acima dela, só recentraliza após 12h fora da faixa") });
    rows.push({ price: d.price, row: mark("m-now", "PREÇO ATUAL", "", "", "", d.symbol + " em " + px(d.price)) });
    rows.push({ price: d.stop_price, row: mark("m-stop", "STOP-LOSS", "", px(d.stop_price), pct(d.stop_price), "venda de proteção: vende tudo a mercado e pausa 24h") });
    rows.sort((x, y) => y.price - x.price);
    box.replaceChildren(
      el("p", { class: "note", text: "Ordens do par " + d.symbol + ". Preços dos limites em USDT (o Valor segue a moeda escolhida). Limite de compra e limite de venda ficam em colunas separadas; as linhas coloridas marcam o topo da faixa, o preço atual e o stop-loss." }),
      el("div", { class: "scroll" }, el("table", {},
        el("thead", {}, el("tr", {}, ...["Nível", "Limite de compra", "Limite de venda", "Quantidade", "Valor", "Dist. do preço", "Status"].map((h) => el("th", { text: h })))),
        el("tbody", {}, ...rows.map((r) => r.row)))));
  } else if (activeTab === "trades") {
    const j = await api("/api/trades-all").catch(() => ({ rows: [] }));
    if (!scrData) scrData = await api("/api/screener").catch(() => null);
    if (!j.rows.length) return box.replaceChildren(el("p", { class: "muted", text: "Nenhuma operação ainda. Elas aparecem aqui, de todas as moedas, assim que o robô comprar ou vender." }));
    box.replaceChildren(table(["Quando", "Par", "Lado", "Nível", "Preço", "Qtd", "USDT", "Obs"], j.rows.map((r) =>
      tr(r.quando.replace("T", " "), coinCell(r.par), el("td", { class: r.lado === "BUY" ? "buy" : "sell", text: r.lado === "BUY" ? "COMPRA" : "VENDA" }),
        r.nivel, r.preco, r.qtd, r.usdt, r.obs))));
  } else if (activeTab === "log") {
    const j = await api("/api/log?n=150&key=" + encodeURIComponent(selectedKey)).catch(() => ({ lines: [] }));
    const pre = el("pre", { class: "log", text: j.lines.join("\n") || "Sem registros." });
    const atBottom = box.firstChild ? box.firstChild.scrollTop + box.firstChild.clientHeight >= box.firstChild.scrollHeight - 20 : true;
    box.replaceChildren(pre);
    if (atBottom || force) pre.scrollTop = pre.scrollHeight;
  } else if (activeTab === "screener") {
    if (force || !box.dataset.loaded) await renderScreener(box);
    else if (scrData && activeKey() !== box.dataset.active) drawScreener(box);   // só redesenha se mudou a moeda negociada
  } else if (activeTab === "wallet") {
    renderWallet(box);
  } else if (activeTab === "report") {
    if (force || !box.dataset.loaded) await renderReport(box);
  } else if (activeTab === "news") {
    await renderNews(box);
  } else if (activeTab === "config") {
    if (force || !box.dataset.loaded) await renderConfig(box);
  }
}


async function renderOps(box) {
  const j = await api("/api/settings").catch(() => null);
  if (!j) return;
  box.dataset.loaded = "1";
  const cur = j.settings;
  let mode = cur.mode;
  const num = (v) => el("input", { type: "number", min: "0", step: "any", value: String(v) });

  // ---- modo
  const modeBox = el("div", { class: "radios" });
  const liveBox = el("div", { class: "warnbox hidden" });
  const confirmInp = el("input", { type: "text", placeholder: j.live_phrase, autocomplete: "off" });
  const pwInp = el("input", { type: "password", placeholder: "senha do painel", autocomplete: "current-password" });
  liveBox.append(el("div", { text: "ATENÇÃO: dinheiro real. O robô vai comprar e vender na sua conta Binance e você pode perder dinheiro. " +
    "Para confirmar, digite a frase abaixo e a senha do painel." }),
    el("div", { class: "keyrow" }, confirmInp, pwInp));
  const MODES = [["paper", "Paper (simulado)"], ["testnet", "Testnet (dinheiro de teste)"], ["live", "Real (dinheiro real)"]];
  const radios = MODES.map(([m, label]) => {
    const inp = el("input", { type: "radio", name: "mode", value: m });
    const lab = el("label", { class: m }, inp, " " + label);
    inp.addEventListener("change", () => { mode = m; paint(); });
    modeBox.append(lab);
    return [m, inp, lab];
  });
  function paint() {
    for (const [m, inp, lab] of radios) { inp.checked = m === mode; lab.classList.toggle("on", m === mode); }
    liveBox.classList.toggle("hidden", mode !== "live");
  }
  paint();

  // ---- moedas e capital
  const total = num(cur.capital_usdt);
  const slotsBox = el("div");
  const summary = el("div", { class: "note" });
  const dl = el("datalist", { id: "sym-list" }, el("option", { value: "auto" }), ...j.suggestions.map((x) => el("option", { value: x, label: (j.names && j.names[x]) || "" })));
  const rows = [];
  function addSlot(sym, cap) {
    const s = el("input", { type: "text", list: "sym-list", value: sym, placeholder: "SOLUSDT ou auto" });
    const c = num(cap);
    const row = el("div", { class: "slot" }, s, c);
    const rm = el("button", { class: "btn small", text: "Remover", onclick: () => { rows.splice(rows.indexOf(entry), 1); row.remove(); sum(); } });
    row.append(rm);
    const entry = { s, c };
    rows.push(entry);
    slotsBox.append(row);
    c.addEventListener("input", sum); total.addEventListener("input", sum);
  }
  function sum() {
    const used = rows.reduce((a, r) => a + Number(r.c.value || 0), 0);
    const t = Number(total.value || 0);
    summary.textContent = `Alocado ${usd(used)} de ${usd(t)} (mínimo ${usd(j.min_slot, 0)} por moeda). Livre: ${usd(t - used)}`;
    summary.style.color = used > t ? "var(--red)" : "";
  }
  for (const sl of cur.slots) addSlot(sl.symbol, sl.capital);
  sum();
  const addBtn = el("button", { class: "btn small", text: "+ Adicionar moeda", onclick: () => {
    if (rows.length >= j.max_slots) return toast(`Máximo de ${j.max_slots} moedas.`, "bad");
    addSlot("", j.min_slot); sum();
  } });
  const restart = el("input", { type: "checkbox" }); restart.checked = true;

  const saveBtn = el("button", { class: "btn primary", text: "Salvar", onclick: async () => {
    const body = { mode, capital_usdt: Number(total.value), slots: rows.map((r) => ({ symbol: r.s.value.trim(), capital: Number(r.c.value) })),
      confirm_text: confirmInp.value, password: pwInp.value };
    if (mode === "live" && !confirm("Você vai operar com DINHEIRO REAL na sua conta Binance. Confirma?")) return;
    try {
      const r = await api("/api/settings", body);
      toast(r.message, "good");
      pwInp.value = ""; confirmInp.value = "";
      if (restart.checked) await act("restart", true);
      renderOps(box);
    } catch (e) { toast(e.message, "bad"); }
  } });

  // ---- chaves
  const keyCard = (env, title) => {
    const one = env === "openrouter";
    const st = j.keys[env];
    const status = el("div", { class: st.set ? "okline" : "badline", text: st.set ? `Configurada (final ${st.last4})` : "Não configurada" });
    const k = el("input", { type: "password", placeholder: "API Key", autocomplete: "off" });
    const sec = el("input", { type: "password", placeholder: "Secret Key", autocomplete: "off" });
    if (one) k.placeholder = "Chave do OpenRouter (sk-or-...)";
    const pw = el("input", { type: "password", placeholder: "senha do painel (obrigatória p/ chave real)", autocomplete: "current-password" });
    const send = async (remove) => {
      try {
        const r = await api("/api/keys", { env, key: k.value, secret: sec.value, password: pw.value, remove });
        k.value = sec.value = pw.value = "";
        toast(r.message + (r.warnings && r.warnings.length ? " Aviso: " + r.warnings.join(" ") : ""), "good");
        renderOps(box);
      } catch (e) { toast(e.message, "bad"); }
    };
    return el("div", { class: "sect" }, el("h3", { text: title }), status,
      el("div", { class: "keyrow" }, k, one ? null : sec, env === "live" ? pw : null),
      el("div", { class: "inline" },
        el("button", { class: "btn small primary", text: "Validar e salvar", onclick: () => send(false) }),
        st.set ? el("button", { class: "btn small", text: "Remover", onclick: () => { if (confirm("Remover esta chave?")) send(true); } }) : null));
  };

  box.replaceChildren(
    el("div", { class: "sect" }, el("h3", { text: "Modo de operação" }), modeBox, liveBox,
      el("p", { class: "note", text: "Para trocar de modo ou remover uma moeda com grid ativo, faça antes a Parada segura." })),
    el("div", { class: "sect" }, el("h3", { text: "Moedas e limite de investimento" }),
      el("div", { class: "field" }, el("label", { text: "Capital total máximo (USDT)" }), total),
      el("p", { class: "note", text: "Cada moeda opera só com o capital definido abaixo. Use 'auto' para o robô escolher a melhor moeda apta. " +
        "Capital pequeno por moeda = menos níveis no grid." }),
      slotsBox, dl, el("div", { class: "inline" }, addBtn), summary),
    el("div", { class: "inline" }, saveBtn,
      el("label", { class: "inline" }, restart, el("span", { text: "reiniciar o robô ao salvar" }))),
    el("h3", { text: "Chaves de API da Binance (só escrita)" }),
    el("p", { class: "note", text: "Crie a chave com só 'Leitura' e 'Spot Trading', SEM saque, e restrinja ao IP da VM. " +
      "O painel valida a chave na Binance e recusa chaves com saque. Ela nunca é exibida de volta." }),
    keyCard("testnet", "Testnet"), keyCard("live", "Real (dinheiro real)"),
    el("h3", { text: "Notícias com LLM (OpenRouter)" }),
    el("p", { class: "note", text: "A chave fica só na VM e nunca é exibida de volta. Depois de salvar, ligue o parâmetro 'Notícias com LLM' na aba Parâmetros (1 = só registrar, 2 = vetar moedas de risco alto)." }),
    keyCard("openrouter", "OpenRouter"));
}

// ---------------------------------------------------------------- screener
const pct = (v) => (v >= 0 ? "+" : "") + v.toFixed(2) + "%";
const SCR_COLS = [
  { k: "symbol", l: "Moeda", str: true, t: "Par negociado contra o USDT (dólar digital). Ex.: SOLUSDT = Solana." },
  { k: "volume_24h_musd", l: "Volume 24h (US$ mi)", f: (v) => v.toLocaleString("pt-BR"),
    t: "Quanto foi negociado nas últimas 24 horas, em milhões de dólares. Mais volume = mais gente negociando, então as ordens do robô são executadas com facilidade." },
  { k: "grid_ret_pct", l: "Grid", f: pct, color: true,
    t: "Resultado simulado do robô nos últimos ~33 dias, com as regras atuais e já descontadas as taxas. Positivo = teria lucrado. É a coluna mais importante." },
  { k: "hold_ret_pct", l: "Só segurar", f: pct, color: true,
    t: "Quanto a moeda variou no mesmo período para quem só comprou e segurou. Serve de comparação: se 'Grid' for melhor que 'Só segurar', o robô ajudou." },
  { k: "half1_pct", l: "1ª metade", f: pct, color: true,
    t: "Resultado do grid só na primeira metade do período testado." },
  { k: "half2_pct", l: "2ª metade", f: pct, color: true,
    t: "Resultado do grid só na segunda metade (a mais recente). Se as duas metades forem positivas, o ganho é consistente e não sorte de um momento só." },
  { k: "max_dd_pct", l: "Queda máx.", f: (v) => v.toFixed(1) + "%",
    t: "Maior queda do patrimônio simulado, do ponto mais alto ao mais baixo. Quanto menor, mais tranquilo. Perto do limite de perda do robô (15%) significa que ele quase foi desligado." },
  { k: "cycles", l: "Ciclos", f: (v) => String(v),
    t: "Quantas vezes o robô completou 'comprou embaixo e vendeu em cima'. Cada ciclo rende uns 0,5% da ordem. Mais ciclos = mais lucro vindo das pequenas oscilações." },
  { k: "stoplosses", l: "Stops", f: (v) => String(v),
    t: "Quantas vezes o stop-loss foi acionado no teste (o robô vendeu tudo porque o preço caiu abaixo da faixa). Quanto menos, melhor." },
  { k: "choppiness_er14d", l: "Tendência", f: (v) => v.toFixed(2),
    t: "Índice de 0 a 1 nos últimos 14 dias. Perto de 0: o preço vai e volta no mesmo lugar (ótimo para grid). Perto de 1: o preço anda em linha reta, para cima ou para baixo (ruim para grid)." },
  { k: "avg_1h_range_pct", l: "Oscil./hora", f: (v) => v.toFixed(2) + "%",
    t: "Quanto o preço varia, em média, dentro de cada hora (da mínima à máxima), nas últimas 2 semanas. Mais oscilação dá mais oportunidades de ciclo, mas também mais risco." },
  { k: "consistent", l: "Consistente", bool: true,
    t: "'sim' quando o grid foi positivo nas duas metades do período. É um sinal de que o resultado não foi acaso." },
  { k: "hit_max_dd", l: "Parou?", bool: true, bad: true,
    t: "'sim' se, no teste, o robô atingiu a perda máxima e se desligou sozinho. Evite moedas assim." },
  { k: "can_start_now", l: "Apta agora", bool: true,
    t: "'sim' se a moeda passa no filtro de tendência neste momento (preço acima da média móvel e sem queda forte em 24h). Só moedas aptas recebem um grid novo." },
];
let scrData = null;
let scrSort = { k: "grid_ret_pct", dir: -1 };

const tipEl = el("div", { id: "tip", class: "hidden" });
document.body.append(tipEl);
function showTip(target, text) {
  tipEl.textContent = text;
  tipEl.classList.remove("hidden");
  const r = target.getBoundingClientRect();
  const w = tipEl.offsetWidth, h = tipEl.offsetHeight;
  let x = Math.min(Math.max(8, r.left + r.width / 2 - w / 2), window.innerWidth - w - 8);
  let y = r.bottom + 8;
  if (y + h > window.innerHeight - 8) y = Math.max(8, r.top - h - 8);
  tipEl.style.left = x + "px";
  tipEl.style.top = y + "px";
}
const hideTip = () => tipEl.classList.add("hidden");
document.addEventListener("scroll", hideTip, true);

function activeList() {
  const ls = lastStatus || {};
  const mode = (ls.portfolio && ls.portfolio.mode) || (ls.detail && ls.detail.mode);
  return (ls.states || []).filter((x) => x.grid_active && !x.stopped && (!mode || x.mode === mode)).map((x) => x.symbol);
}
const activeKey = () => activeList().slice().sort().join(",");

function drawScreener(box) {
  box.dataset.active = activeKey();
  const j = scrData;
  const col = SCR_COLS.find((c) => c.k === scrSort.k) || SCR_COLS[2];
  const val = (r) => (col.str ? r[col.k] : col.bool ? (r[col.k] === "True" ? 1 : 0) : parseFloat(r[col.k]));
  const rows = [...j.rows].sort((a, b) => {
    const x = val(a), y = val(b);
    return (x < y ? -1 : x > y ? 1 : 0) * scrSort.dir || a.symbol.localeCompare(b.symbol);
  });
  const head = el("div", { class: "note" });
  head.append(`Atualizado: ${when(j.updated)} ${j.running ? "· rodando agora…" : ""} · ${rows.length} moedas `,
    el("button", { class: "btn small", text: "Atualizar tabela", onclick: () => renderScreener(box) }), " ",
    el("button", { class: "btn small", text: "Rodar screener agora", onclick: async () => { await act("run_screener"); } }));
  const tr0 = el("tr");
  for (const c of SCR_COLS) {
    const icon = el("span", { class: "tipicon", tabindex: "0", text: "i", "aria-label": "O que significa " + c.l });
    icon.addEventListener("mouseenter", () => showTip(icon, c.t));
    icon.addEventListener("mouseleave", hideTip);
    icon.addEventListener("focus", () => showTip(icon, c.t));
    icon.addEventListener("blur", hideTip);
    icon.addEventListener("click", (e) => { e.stopPropagation(); showTip(icon, c.t); });
    const arrow = el("span", { class: "arrow", text: scrSort.k === c.k ? (scrSort.dir < 0 ? "▼" : "▲") : "" });
    const th = el("th", { class: "sortable" + (scrSort.k === c.k ? " sorted" : ""), title: "Clique para ordenar" }, c.l, " ", arrow, icon);
    th.addEventListener("click", () => {
      scrSort = { k: c.k, dir: scrSort.k === c.k ? -scrSort.dir : (c.str ? 1 : -1) };
      hideTip(); drawScreener(box);
    });
    tr0.append(th);
  }
  const active = new Set(activeList());
  const body = rows.map((r) => el("tr", { class: active.has(r.symbol) ? "trading" : "" }, ...SCR_COLS.map((c) => {
    if (c.bool) {
      const yes = r[c.k] === "True";
      const good = c.bad ? !yes : yes;
      return el("td", { class: good ? "pos" : "neg", text: yes ? "sim" : "não" });
    }
    if (c.str) {
      const tk = r.symbol.replace("USDT", "");
      const nm = scrData.names && scrData.names[r.symbol];
      const tip = !nm ? `${tk}: nome não encontrado na CoinGecko` : nm.toUpperCase() === tk.toUpperCase() ? nm : `${nm} (${tk})`;
      const td = el("td", { class: "coin", text: (active.has(r.symbol) ? "● " : "") + r[c.k] });
      td.addEventListener("mouseenter", () => showTip(td, (active.has(r.symbol) ? "NEGOCIANDO AGORA — " : "") + tip));
      td.addEventListener("mouseleave", hideTip);
      return td;
    }
    const v = parseFloat(r[c.k]);
    return el("td", { class: c.color ? (v >= 0 ? "pos" : "neg") : "", text: c.f(v) });
  })));
  box.replaceChildren(head,
    el("p", { class: "note", text: "Backtest de ~38 dias (cerca de 5 semanas) com as regras atuais. Clique no título de uma coluna para ordenar e passe o mouse no (i) para ver o que ela significa. A moeda marcada com ● e linha verde é a que o robô está negociando agora. Passe o mouse no nome da moeda para ver o nome completo (fonte: CoinGecko; em moedas pequenas pode divergir)." }),
    el("div", { class: "scroll" }, el("table", { class: "dense" }, el("thead", {}, tr0), el("tbody", {}, ...body))));
}

function coinCell(symbol, name) {
  const tk = symbol.replace("USDT", "");
  const nm = name || (scrData && scrData.names && scrData.names[symbol]);
  const tip = !nm ? tk : nm.toUpperCase() === tk.toUpperCase() ? nm : `${nm} (${tk})`;
  const td = el("td", { class: "coin", text: symbol });
  td.addEventListener("mouseenter", () => showTip(td, tip));
  td.addEventListener("mouseleave", hideTip);
  return td;
}

function renderWallet(box) {
  const w = lastStatus && lastStatus.wallet;
  if (!w) return;
  const arch = el("div", { class: "mt" });
  const pnl = w.equity - w.capital;
  const cls = (v) => (v >= 0 ? "pos" : "neg");
  const sgn = (v) => (v >= 0 ? "+" : "-") + usd(Math.abs(v));
  const free = w.total_configured - w.allocated;
  const rows = w.rows.slice().sort((a, b) => (b.counted - a.counted) || (b.mtime - a.mtime)).map((r) => {
    const t = el("tr", { class: r.counted ? "" : "stale" },
      coinCell(r.symbol), el("td", { text: r.status }),
      el("td", { text: usd(r.capital) }),
      el("td", { text: r.avg_buy ? px(r.avg_buy) : "–" }),
      el("td", { text: r.price ? px(r.price) : "–" }),
      el("td", { text: r.base_qty > 0 ? `${px(r.base_qty)} ${r.symbol.replace(/USDT$/, "")} · ${usd(r.base_value)}` : "sem posição", title: `Em moeda: ${usd(r.base_value || 0)} · em caixa (dólares livres): ${usd(r.cash || 0)}` }),
      el("td", { text: r.target ? px(r.target) : "–" }),
      el("td", { text: r.sells ? `${r.wins} de ${r.sells}` : "–", title: r.sells ? `${r.wins} vendas com lucro de ${r.sells} vendas de grid executadas` : "ainda sem vendas" }),
      el("td", { text: usd(r.equity) }),
      el("td", { class: cls(r.pnl), text: `${sgn(r.pnl)} (${r.pnl_pct.toFixed(2)}%)` }), el("td", { text: String(r.cycles) }),
      el("td", { text: shortWhen(r.mtime) }));
    t.addEventListener("click", () => { selectedKey = r.key; refresh(); window.scrollTo({ top: 0, behavior: "smooth" }); });
    t.append(el("td", {}, r.counted ? "" : el("button", { class: "btn small", text: "Arquivar", onclick: (e) => {
      e.stopPropagation(); archiveAct({ action: "archive", key: r.key }, `Arquivar ${r.symbol}? Os arquivos vão para estado/arquivo e podem ser restaurados.`); } })));
    return t;
  });
  const nOld = w.rows.filter((r) => !r.counted).length;
  box.replaceChildren(
    el("div", { class: "cards" },
      el("div", { class: "card" }, el("div", { class: "lbl", text: "Patrimônio total (valendo agora)" }), el("div", { class: "val", text: usd(w.equity) }),
        el("div", { class: "sub", text: `capital em uso ${usd(w.capital)}` })),
      el("div", { class: "card hero" }, el("div", { class: "lbl", text: "Resultado total no período" }),
        el("div", { class: "val " + cls(pnl), text: `${sgn(w.capital ? (pnl / w.capital) * 100 : 0)}%` }),
        el("div", { class: "sub", text: `${pnl >= 0 ? "+" : "-"}${usd(Math.abs(pnl))}` })),
      el("div", { class: "card" }, el("div", { class: "lbl", text: "Capital configurado" }), el("div", { class: "val", text: usd(w.total_configured) }),
        el("div", { class: "sub", text: `alocado ${usd(w.allocated)} · livre ${usd(free)}` }))),
    w.capital > w.total_configured + 0.5 ? el("div", { class: "warnbox", text: `Atenção: o capital em uso (${usd(w.capital)}) passa do configurado (${usd(w.total_configured)}). Isso acontece quando um estado antigo é retomado com capital maior que o alocado à moeda. Atualize o robô e reinicie: ele reduz cada moeda ao valor alocado.` }) : document.createDocumentFragment(),
    el("p", { class: "note", text: `Modo atual: ${w.mode}. Os totais somam as linhas "operando" e "em caixa" do modo atual, mais o caixa dos slots que ainda não acharam moeda. Linhas apagadas (antigo, outro modo, parado) são estados de execuções anteriores e NÃO entram na soma. Clique numa linha para ver os detalhes da moeda.` }),
    el("table", { class: "fit" },
      el("thead", {}, el("tr", {}, ...["Moeda", "Situação", "Capital", "Preço médio de compra", "Preço atual", "Minha posição", "Preço alvo (1ª venda)", "Vendas com lucro", "Patrimônio", "Resultado", "Ciclos", "Atualizado", ""].map((h) => el("th", { text: h })))),
      el("tbody", {}, ...rows, w.idle_cash > 0 ? el("tr", {},
        el("td", { text: `(${w.idle_slots} slot${w.idle_slots > 1 ? "s" : ""} sem moeda)` }), el("td", { text: "em caixa, aguardando moeda" }),
        el("td", { text: usd(w.idle_cash) }), el("td", { text: "–" }), el("td", { text: "–" }), el("td", { text: "–" }),
        el("td", { text: "–" }), el("td", { text: "–" }), el("td", { text: usd(w.idle_cash) }), el("td", { text: "–" }),
        el("td", { text: "–" }), el("td", { text: "–" }), el("td", {})) : null)),
    el("div", { class: "inline mt" },
      el("button", { class: "btn", text: `Arquivar todas as antigas (${nOld})`, disabled: nOld === 0,
        onclick: () => archiveAct({ action: "archive_old" }, `Arquivar ${nOld} execução(ões) antiga(s)? Podem ser restauradas depois.`) }),
      el("button", { class: "btn", text: archOpen ? "Ocultar arquivadas" : "Ver arquivadas", onclick: () => { archOpen = !archOpen; renderWallet(box); } })),
    arch);
  if (archOpen) showArchived(arch);
}
let archOpen = false;

async function archiveAct(body, question) {
  if (!confirm(question)) return;
  try { const r = await api("/api/archive", body); toast(r.message, "good"); await refresh(); renderTab(true); } catch (e) { toast(e.message, "bad"); }
}

async function showArchived(box) {
  const j = await api("/api/archived").catch(() => null);
  if (!j) return;
  if (!j.rows.length) return box.replaceChildren(el("p", { class: "muted", text: "Nenhuma execução arquivada." }));
  box.replaceChildren(el("h3", { text: "Execuções arquivadas" }), el("div", { class: "scroll" }, el("table", {},
    el("thead", {}, el("tr", {}, ...["Moeda", "Modo", "Capital", "Patrimônio final", "Ciclos", "Arquivada em", ""].map((h) => el("th", { text: h })))),
    el("tbody", {}, ...j.rows.map((r) => el("tr", {}, coinCell(r.symbol), el("td", { text: r.mode || "" }), el("td", { text: r.capital == null ? "–" : usd(r.capital) }),
      el("td", { text: usd(r.equity) }), el("td", { text: String(r.cycles) }), el("td", { text: when(r.archived_at) }),
      el("td", {}, el("button", { class: "btn small", text: "Restaurar", onclick: () => archiveAct({ action: "restore", folder: r.folder }, `Restaurar ${r.symbol}?`) }))))))));
}

async function renderReport(box, days) {
  days = days || 7;
  const j = await api("/api/report?days=" + days).catch(() => null);
  if (!j) return;
  box.dataset.loaded = "1";
  const sel = el("select", {}, ...[1, 3, 7, 14, 30].map((d) => el("option", { value: String(d), text: d + (d === 1 ? " dia" : " dias") })));
  sel.value = String(days);
  sel.addEventListener("change", () => renderReport(box, parseInt(sel.value, 10)));
  const save = el("button", { class: "btn primary", text: "Salvar como .md", onclick: () => {
    const blob = new Blob([j.markdown], { type: "text/markdown;charset=utf-8" });
    const a = el("a", { href: URL.createObjectURL(blob), download: "relatorio-robo-" + new Date().toISOString().slice(0, 10) + ".md" });
    document.body.append(a); a.click(); a.remove();
  } });
  const copy = el("button", { class: "btn", text: "Copiar texto", onclick: async () => {
    try { await navigator.clipboard.writeText(j.markdown); toast("Relatório copiado.", "good"); } catch (e) { toast("Não consegui copiar; use Salvar.", "bad"); }
  } });
  box.replaceChildren(el("div", { class: "inline" }, el("span", { text: "Período:" }), sel, save, copy),
    el("p", { class: "note", text: "Resumo do período para analisar onde melhorar. Salve o .md e envie na conversa." }),
    el("pre", { class: "log", text: j.markdown }));
}

async function renderNews(box) {
  const j = await api("/api/news").catch(() => null);
  if (!j) return;
  const n = j.news;
  if (!n) return box.replaceChildren(el("p", { class: "muted", text: "Ainda sem análise. Ela roda junto com o seletor (a cada hora) e só para moedas aprovadas pelo filtro de tendência. Precisa da chave do OpenRouter (aba Operação) e do parâmetro de notícias ligado (aba Parâmetros)." }));
  const hh = new Date(n.ts * 1000).toLocaleString("pt-BR", { timeZone: TZ });
  const errs = Object.keys(n.errors || {});
  const items = Object.entries(n.items).sort((a, b) => b[1].risk - a[1].risk);
  const rows = items.map(([sym, it]) => {
    const td = coinCell(sym, j.names && j.names[sym]);
    return el("tr", {}, td, el("td", { class: it.blocked ? "neg" : "pos", text: it.blocked ? "VETO" : "ok" }),
      el("td", { text: String(it.risk) }), el("td", { text: it.source }),
      el("td", { class: "wrap", text: it.reason }), el("td", { class: "wrap muted", text: (it.headlines || []).slice(0, 3).join("  •  ") }));
  });
  box.replaceChildren(
    el("p", { class: "note", text: `Última análise: ${hh} | ${n.n_headlines} manchetes de CoinDesk, Cointelegraph, Decrypt e anúncios da Binance | modelo ${n.model} | chamadas hoje: ${n.calls}` +
      (errs.length ? ` | fontes com falha: ${errs.join(", ")}` : "") + `. Veto = a LLM vetou ou a nota de risco chegou a ${n.risk_cut}. A LLM só filtra risco; não escolhe moedas nem manda ordens.` }),
    el("div", { class: "scroll" }, el("table", { class: "dense" },
      el("thead", {}, el("tr", {}, ...["Par", "Resultado", "Risco", "Origem", "Motivo", "Manchetes"].map((h) => el("th", { text: h })))),
      el("tbody", {}, ...rows))));
}

async function renderScreener(box) {
  const j = await api("/api/screener").catch(() => null);
  if (!j) return;
  box.dataset.loaded = "1";
  scrData = j;
  drawScreener(box);
}

// explicação de cada parâmetro (o (i) aparece ao lado do rótulo)
const PARAM_HELP = {
  grid_step_pct: "Distância alvo entre os níveis do grid, em %. O robô compra num nível e vende no nível de cima. Passo maior = mais lucro por venda e menos vendas. O número real de níveis é ajustado à faixa.",
  min_levels: "Quantidade mínima de níveis do grid. Com poucos níveis, cada ordem fica maior.",
  max_levels: "Quantidade máxima de níveis do grid. Com mais níveis, cada ordem fica menor (o capital do slot é dividido entre eles).",
  min_range_pct: "Largura mínima da faixa do grid, em %. Se a faixa encontrada for mais estreita que isso, ela é alargada, centrada no preço atual.",
  max_range_pct: "Largura máxima da faixa do grid, em %. Se a faixa encontrada for mais larga, ela é reduzida, centrada no preço atual.",
  range_lookback_hours: "Quantas horas de histórico de preço o robô olha para definir o topo e a base da faixa.",
  trend_filter: "Quando ligado, o robô não abre grid em moeda que está em queda (ver os dois campos de queda e média móvel abaixo).",
  trend_ema_hours: "Período da média móvel (EMA) usada pelo filtro de tendência. Valor maior reage mais devagar; o preço precisa estar acima dela para o robô operar.",
  max_drop_24h_pct: "Se a moeda caiu mais que isso nas últimas 24 h, o robô não abre grid nela.",
  stop_loss_pct: "Se o preço cai essa porcentagem abaixo da faixa, o robô cancela as ordens, vende tudo e pausa a moeda.",
  max_drawdown_pct: "Perda máxima do capital da moeda antes de o robô desligar sozinho. Ao atingir, ele vende a posição e para.",
  pause_after_stop_hours: "Tempo de espera depois de um stop-loss antes de a moeda voltar a operar.",
  out_of_range_hours: "Se o preço ficar acima da faixa por essas horas, o robô recentra a faixa em torno do preço atual.",
  report_every_minutes: "A cada quantos minutos o robô escreve um resumo no Log.",
  fee_paid_in_bnb: "Se ligado, as taxas são pagas em BNB com 25% de desconto. Precisa ter BNB na conta.",
  news_mode: "Filtro de notícias com LLM. 0 = desligado; 1 = só registra a nota de risco no log; 2 = veta moedas com nota de risco alta.",
  news_veto_risk: "Nota de risco de 0 a 10 a partir da qual a moeda é vetada (só vale com notícias em modo 2).",
  max_wait_hours: "Quanto tempo uma moeda sem grid pode esperar o filtro de tendência liberar. Depois disso, o slot troca por outra moeda apta. 0 = nunca troca.",
  selector_allow_dd: "Se nenhuma moeda limpa estiver disponível, aceita moedas que já bateram a perda máxima no backtest. Mais arriscado.",
  loss_budget_pct: "Limite de perda por grid, em % do capital. O tamanho do grid é ajustado para que, se o preço descer pela faixa inteira, a perda não passe desse valor. 0 = desligado (tamanho normal).",
};

async function renderConfig(box) {
  const j = await api("/api/config").catch(() => null);
  if (!j) return;
  box.dataset.loaded = "1";
  const inputs = {};
  const grid = el("div", { class: "form-grid" });
  for (const [k, m] of Object.entries(j.meta)) {
    const lbl = el("label", { text: m.label, for: "cfg-" + k });
    if (PARAM_HELP[k]) lbl.append(" ", infoIcon(PARAM_HELP[k]));
    const f = el("div", { class: "field" }, lbl);
    let inp;
    if (m.type === "bool") { inp = el("input", { type: "checkbox", id: "cfg-" + k }); inp.checked = !!j.values[k]; }
    else { inp = el("input", { type: "number", id: "cfg-" + k, min: m.min, max: m.max, step: m.type === "int" ? 1 : "any" }); inp.value = j.values[k]; }
    inputs[k] = [inp, m.type];
    f.append(inp); grid.append(f);
  }
  const collect = () => {
    const out = {};
    for (const [k, [inp, t]] of Object.entries(inputs)) out[k] = t === "bool" ? inp.checked : Number(inp.value);
    return out;
  };
  const save = async (restart) => {
    try {
      const r = await api("/api/config", { changes: collect() });
      toast(r.message, "good");
      if (restart) await act("restart", true);
    } catch (e) { toast(e.message, "bad"); }
  };
  box.replaceChildren(
    el("p", { class: "note", text: `Capital de referência: ${usd(j.capital_usdt)} (não editável aqui). As mudanças valem após reiniciar o serviço; um grid já montado não é alterado.` }),
    grid,
    el("div", { class: "controls mt" },
      el("button", { class: "btn primary", text: "Salvar", onclick: () => save(false) }),
      el("button", { class: "btn", text: "Salvar e reiniciar", onclick: () => { if (confirm("Salvar e reiniciar o serviço agora? O robô retoma de onde parou.")) save(true); } })));
}

// ------------------------------------------------------------------ ações
const CONFIRM = {
  stop: "PARADA SEGURA: o robô vai cancelar todas as ordens, VENDER a moeda que comprou e encerrar. Continuar?",
  stop_service: "Parar o processo SEM vender nada. As ordens ficam abertas na corretora e o robô não as acompanha enquanto estiver parado. Continuar?",
  restart: "Reiniciar o serviço? O robô retoma de onde parou.",
  reset: "Reativar o robô? Após parada por perda máxima, o capital de referência passa a ser o patrimônio atual (o limite de perda recomeça a contar daí).",
};
async function act(action, skipConfirm) {
  if (!skipConfirm && CONFIRM[action] && !confirm(CONFIRM[action])) return;
  try {
    const r = await api("/api/action", { action, key: selectedKey, confirm: action === "reset" ? true : undefined });
    toast(r.message, "good");
  } catch (e) { toast(e.message, "bad"); }
  setTimeout(refresh, 1500);
}
for (const b of document.querySelectorAll(".controls .btn")) b.addEventListener("click", () => act(b.dataset.act));

// --------------------------------------------------------------- iniciar
function start() {
  clearInterval(timer);
  refresh();
  timer = setInterval(refresh, 10000);
}
api("/api/status").then(start).catch(() => { /* showLogin já foi chamado em 401 */ });

// ------------------------------------------------------------- moeda (US$ / R$)
function paintCur() {
  $("cur-usd").classList.toggle("on", cur === "USD" || !fx);
  $("cur-brl").classList.toggle("on", cur === "BRL" && !!fx);
  $("cur-brl").disabled = !fx;
  $("fx-info").textContent = fx ? `US$ 1 = R$ ${fx.toLocaleString("pt-BR", { minimumFractionDigits: 3, maximumFractionDigits: 3 })}` : "cotação indisponível";
}
let fxAt = 0;
async function loadFx() {
  fxAt = Date.now();
  const had = fx;
  try { const j = await api("/api/fx"); if (j.rate) { fx = j.rate; $("fx-info").title = j.src; } } catch (e) { /* mantém a última */ }
  paintCur();
  if (!had && fx && cur === "BRL") { refresh(); renderTab(true); }   // primeira cotação: redesenha em R$
}
function setCur(c) {
  cur = c; localStorage.setItem("cur", c); paintCur();
  if (lastStatus) refresh();
  renderTab(true);
}
$("cur-usd").addEventListener("click", () => setCur("USD"));
$("cur-brl").addEventListener("click", () => setCur("BRL"));

// ------------------------------------------------- (i) discretos: botões, indicadores e gráficos
const INFO = {
  "btn:start": "Liga o robô. Se já havia um grid montado, ele é retomado de onde parou. Só funciona com o serviço parado.",
  "btn:restart": "Desliga e liga o robô de novo. Use depois de mudar parâmetros ou moedas para valerem. Um grid já montado é retomado.",
  "btn:stop": "Parada segura: cancela as ordens abertas, vende a moeda que o robô comprou e encerra. Leva até ~20 segundos.",
  "btn:cancel_stop": "Cancela uma Parada segura que ainda não foi executada (remove o arquivo STOP).",
  "btn:reset": "Depois de uma parada (stop manual ou perda máxima), tira o bloqueio para o robô poder operar de novo. Só com o serviço parado e sem ordens abertas. Se a parada foi por perda máxima, o capital de referência passa a ser o patrimônio atual.",
  "btn:stop_service": "Desliga o processo do robô na hora, sem cancelar ordens nem vender nada. No modo real, as ordens abertas continuam na corretora.",
  "c-equity": "Valor total desta moeda agora: dólares livres + a moeda que o robô tem em carteira, no preço atual.",
  "c-pnl": "Ganho ou perda em % desde o início desta execução: patrimônio menos o capital inicial, dividido pelo capital inicial. Verde = ganho, vermelho = perda. O valor em dólares aparece embaixo. Inclui a variação de preço da moeda em carteira. Velocidade de ganho = resultado ÷ minutos desde o início (ex.: US$ 6 em 10 min = 0,60/min). No total, soma a velocidade de cada moeda. Não considera a hora de cada operação, só a média desde o início.",
  "c-grid": "Soma do ganho de cada ciclo completo (comprou num nível e vendeu no de cima), já descontadas as taxas. Não inclui a variação do preço da moeda em carteira. Abaixo: ciclos completos, quantas vezes o grid foi montado e quantos stop-loss ocorreram.",
  "c-fees": "Total pago em taxas da corretora (0,1% por ordem; menos se pagar em BNB). A porcentagem mostra quanto do ganho bruto dos ciclos foi para taxas.",
  "c-dd": "Quanto o patrimônio caiu abaixo do capital inicial. Se chegar ao limite de parada, o robô vende tudo e para sozinho.",
  "c-pos": "Quantidade da moeda que o robô tem em carteira agora, com o valor aproximado e quanto sobra em dólares livres.",
  "gauge": "Mostra onde o preço está dentro da faixa do grid. Verde: zona de compra (abaixo do preço). Laranja: zona de venda (acima). Traços: ordens abertas. Linha vermelha: stop-loss, onde o robô vende tudo. Marca amarela: preço agora.",
  "candles": "Gráfico de velas do preço da moeda nas últimas 24 h (dados públicos da Binance). Cada vela é um intervalo (1, 5, 15 min ou 1 h): corpo = abertura→fechamento (verde sobe, vermelho cai), pavio = máxima e mínima. As linhas mostram a faixa do grid, o stop-loss, suas ordens abertas e o preço médio de compra. Barras embaixo: volume. Zoom: role o mouse sobre o gráfico, arraste para mover, duplo clique volta ao total; ou use os botões de horas e o campo De/Até (horário de Brasília).",
  "chart": "Evolução do patrimônio. A linha tracejada é o capital inicial: acima dela, ganho; abaixo, perda. Verde = acima do inicial, vermelho = abaixo. Sem moeda selecionada, mostra a carteira inteira.",
};

function infoIcon(text) {
  const i = el("span", { class: "tipicon mini", tabindex: "0", text: "i", "aria-label": "Explicação" });
  i.addEventListener("mouseenter", () => showTip(i, text));
  i.addEventListener("focus", () => showTip(i, text));
  i.addEventListener("mouseleave", hideTip);
  i.addEventListener("blur", hideTip);
  i.addEventListener("click", (e) => e.stopPropagation());
  return i;
}
(function addInfoIcons() {
  for (const b of document.querySelectorAll(".controls .btn")) {
    const txt = INFO["btn:" + b.dataset.act];
    if (!txt) continue;
    const w = el("span", { class: "ctl" });
    b.replaceWith(w);
    w.append(b, infoIcon(txt));
  }
  for (const [id, key] of [["c-equity", "c-equity"], ["c-pnl", "c-pnl"], ["c-grid", "c-grid"], ["c-fees", "c-fees"], ["c-dd", "c-dd"], ["c-pos", "c-pos"]]) {
    const lbl = $(id).closest(".card").querySelector(".lbl");
    lbl.append(" ", infoIcon(INFO[key]));
  }
  $("gauge").closest("section").querySelector("h2").append(" ", infoIcon(INFO.gauge));
  $("chart").closest("section").querySelector("h2").append(" ", infoIcon(INFO.chart));
  $("candles").closest("section").querySelector("h2").append(" ", infoIcon(INFO.candles));
})();
