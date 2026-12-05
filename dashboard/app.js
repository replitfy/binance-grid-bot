"use strict";
const $ = (id) => document.getElementById(id);
let selectedKey = "";
let activeTab = "orders";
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
const usd = (v, d = 2) => (v < 0 ? "-" : "") + "$" + Math.abs(v).toLocaleString("pt-BR", { minimumFractionDigits: d, maximumFractionDigits: d });
const sgn = (v, d = 2) => (v >= 0 ? "+" : "") + v.toFixed(d);
function px(v) {
  if (!v) return "–";
  const d = v >= 1000 ? 2 : v >= 1 ? 4 : v >= 0.01 ? 5 : 8;
  return Number(v.toFixed(d)).toString();
}
const when = (ts) => (ts ? new Date(ts * 1000).toLocaleString("pt-BR") : "–");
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
  let s;
  try { s = await api("/api/status?key=" + encodeURIComponent(selectedKey)); }
  catch (e) { if (e.message !== "auth") $("updated").textContent = "sem conexão: " + e.message; return; }
  lastStatus = s;
  $("login").classList.add("hidden");
  $("app").classList.remove("hidden");
  renderHeader(s);
  renderCards(s.detail);
  renderGauge(s.detail);
  if (s.detail) {
    selectedKey = s.selected;
    drawChart(selectedKey);
  } else {
    $("chart-empty").classList.remove("hidden");
    $("chart").classList.add("hidden");
  }
  renderTab();
  $("updated").textContent = "atualizado " + new Date().toLocaleTimeString("pt-BR");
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
  const sig = s.states.map((x) => x.key).join("|");
  if (sel.dataset.sig !== sig) {
    sel.replaceChildren(...s.states.map((x) => el("option", { value: x.key, text: `${x.symbol} (${x.mode})` })));
    sel.dataset.sig = sig;
  }
  if (s.selected) sel.value = s.selected;
  sel.classList.toggle("hidden", s.states.length === 0);

  const banner = $("banner");
  const d = s.detail;
  let msg = "", bad = false;
  if (s.stop_file) { msg = "Parada segura pendente (arquivo STOP). O robô vai vender a posição e encerrar."; }
  else if (d && d.stopped) { msg = `Robô parado: ${d.stop_reason || "parada"}. Use "Reativar após parada" e depois "Iniciar".`; bad = true; }
  else if (svc.available && svc.active_state === "active" && !d) { msg = "Aguardando uma moeda apta (mercado em queda ou sem sinal). O screener roda a cada hora."; }
  else if (d && d.paused_until && d.paused_until * 1000 > Date.now()) { msg = "Em pausa após stop-loss até " + when(d.paused_until) + "."; }
  else if (d && !d.grid_active && svc.active_state === "active") { msg = "Sem grid ativo: aguardando o filtro de tendência liberar."; }
  banner.textContent = msg;
  banner.classList.toggle("hidden", !msg);
  banner.classList.toggle("bad", bad);

  const running = svc.active_state === "active" || svc.active_state === "activating";
  for (const b of document.querySelectorAll(".controls .btn")) {
    const a = b.dataset.act;
    b.disabled = (a === "start" && running) || (a === "stop" && !running) || (a === "stop_service" && !running)
      || (a === "cancel_stop" && !s.stop_file) || (a === "reset" && (running || !(d && d.stopped)));
  }
}

function renderCards(d) {
  const set = (id, txt, cls) => { const e = $(id); e.textContent = txt; if (cls !== undefined) e.className = "val " + cls; };
  if (!d) {
    for (const id of ["c-equity", "c-pnl", "c-grid", "c-fees", "c-dd", "c-pos"]) set(id, "–");
    for (const id of ["c-equity-sub", "c-pnl-sub", "c-cycles", "c-fees-sub", "c-dd-sub", "c-pos-sub"]) $(id).textContent = "";
    $("dd-bar").style.width = "0";
    return;
  }
  set("c-equity", usd(d.equity));
  $("c-equity-sub").textContent = `capital inicial ${usd(d.capital)}`;
  set("c-pnl", `${d.pnl >= 0 ? "+" : "-"}${usd(Math.abs(d.pnl))}`, d.pnl >= 0 ? "pos" : "neg");
  $("c-pnl-sub").textContent = `${sgn(d.pnl_pct)}%`;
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
  set("c-pos", `${d.base.toPrecision(4)} ${d.symbol.replace("USDT", "")}`);
  $("c-pos-sub").textContent = `≈ ${usd(d.base_value)} · livre ${usd(d.usdt)}`;
}

function renderGauge(d) {
  const info = $("g-info");
  if (!d || !d.grid_active) {
    $("g-symbol").textContent = d ? d.symbol : "";
    $("gauge").classList.add("hidden");
    $("g-lo").textContent = $("g-hi").textContent = $("g-now").textContent = "";
    info.textContent = d ? "Nenhum grid ativo no momento." : "Nenhum estado do robô ainda.";
    return;
  }
  $("gauge").classList.remove("hidden");
  $("g-symbol").textContent = d.symbol + (d.price_live ? "" : " (preço do último ciclo)");
  const lo = d.stop_price, hi = d.hi * (1 + 0.01);
  const pos = (v) => Math.max(0, Math.min(100, ((v - lo) / (hi - lo)) * 100));
  $("g-stop").style.left = "0%";
  const r = $("g-range");
  r.style.left = pos(d.lo) + "%";
  r.style.width = pos(d.hi) - pos(d.lo) + "%";
  $("g-price").style.left = `calc(${pos(d.price)}% - 2px)`;
  $("g-lo").textContent = `stop ${px(d.stop_price)} · faixa ${px(d.lo)}`;
  $("g-now").textContent = `agora ${px(d.price)}`;
  $("g-hi").textContent = `topo ${px(d.hi)}`;
  info.textContent = `${d.n} intervalos de ${d.step_pct.toFixed(2)}% · ~${usd(d.per)} por ordem · ${d.orders.length} ordens abertas`;
}

// ---------------------------------------------------------------- gráfico
async function drawChart(key) {
  let pts = [];
  try { pts = (await api("/api/equity?key=" + encodeURIComponent(key))).points; } catch (e) { return; }
  const cv = $("chart"), empty = $("chart-empty");
  if (pts.length < 2) { cv.classList.add("hidden"); empty.classList.remove("hidden"); return; }
  cv.classList.remove("hidden"); empty.classList.add("hidden");
  const dpr = window.devicePixelRatio || 1;
  const W = cv.clientWidth, H = 220;
  cv.width = W * dpr; cv.height = H * dpr;
  const c = cv.getContext("2d");
  c.scale(dpr, dpr);
  c.clearRect(0, 0, W, H);
  const ys = pts.map((p) => p.equity);
  const cap = lastStatus && lastStatus.detail ? lastStatus.detail.capital : ys[0];
  let lo = Math.min(...ys, cap), hi = Math.max(...ys, cap);
  const pad = (hi - lo) * 0.15 || 0.5; lo -= pad; hi += pad;
  const L = 52, R = 10, T = 10, B = 22;
  const X = (i) => L + (i / (pts.length - 1)) * (W - L - R);
  const Y = (v) => T + (1 - (v - lo) / (hi - lo)) * (H - T - B);
  c.font = "11px system-ui"; c.fillStyle = "#8a96a8"; c.strokeStyle = "#263040"; c.lineWidth = 1;
  for (let i = 0; i <= 4; i++) {
    const v = lo + ((hi - lo) * i) / 4, y = Y(v);
    c.beginPath(); c.moveTo(L, y); c.lineTo(W - R, y); c.stroke();
    c.fillText("$" + v.toFixed(2), 4, y + 4);
  }
  c.setLineDash([5, 4]); c.strokeStyle = "#8a96a8";
  c.beginPath(); c.moveTo(L, Y(cap)); c.lineTo(W - R, Y(cap)); c.stroke(); c.setLineDash([]);
  const up = ys[ys.length - 1] >= cap;
  c.strokeStyle = up ? "#2ecc71" : "#ff5c5c"; c.lineWidth = 2;
  c.beginPath();
  pts.forEach((p, i) => (i ? c.lineTo(X(i), Y(p.equity)) : c.moveTo(X(i), Y(p.equity))));
  c.stroke();
  c.fillStyle = "#8a96a8";
  c.fillText(pts[0].t.slice(5, 16).replace("T", " "), L, H - 6);
  const last = pts[pts.length - 1].t.slice(5, 16).replace("T", " ");
  c.fillText(last, W - R - c.measureText(last).width, H - 6);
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
$("bot-select").addEventListener("change", (e) => { selectedKey = e.target.value; refresh(); });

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
  } else if (activeTab === "orders") {
    if (!d || !d.orders.length) return box.replaceChildren(el("p", { class: "muted", text: "Nenhuma ordem aberta." }));
    box.replaceChildren(table(["Nível", "Lado", "Preço", "Quantidade", "Valor", "Status"], d.orders.map((o) =>
      tr(o.level, el("td", { class: o.side, text: o.side === "buy" ? "COMPRA" : "VENDA" }), px(o.price), o.qty, usd(o.price * o.qty), o.status))));
  } else if (activeTab === "trades" && selectedKey) {
    const j = await api("/api/trades?key=" + encodeURIComponent(selectedKey)).catch(() => ({ rows: [] }));
    if (!j.rows.length) return box.replaceChildren(el("p", { class: "muted", text: "Nenhuma operação ainda." }));
    box.replaceChildren(table(["Quando", "Lado", "Nível", "Preço", "Qtd", "USDT", "Obs"], j.rows.map((r) =>
      tr(r.quando.replace("T", " "), el("td", { class: r.lado === "BUY" ? "buy" : "sell", text: r.lado === "BUY" ? "COMPRA" : "VENDA" }),
        r.nivel, r.preco, r.qtd, r.usdt, r.obs))));
  } else if (activeTab === "log") {
    const j = await api("/api/log?n=150&key=" + encodeURIComponent(selectedKey)).catch(() => ({ lines: [] }));
    const pre = el("pre", { class: "log", text: j.lines.join("\n") || "Sem registros." });
    const atBottom = box.firstChild ? box.firstChild.scrollTop + box.firstChild.clientHeight >= box.firstChild.scrollHeight - 20 : true;
    box.replaceChildren(pre);
    if (atBottom || force) pre.scrollTop = pre.scrollHeight;
  } else if (activeTab === "screener") {
    if (force || !box.dataset.loaded || lastStatus) await renderScreener(box);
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
  const dl = el("datalist", { id: "sym-list" }, el("option", { value: "auto" }), ...j.suggestions.map((x) => el("option", { value: x })));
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
    const st = j.keys[env];
    const status = el("div", { class: st.set ? "okline" : "badline", text: st.set ? `Configurada (final ${st.last4})` : "Não configurada" });
    const k = el("input", { type: "password", placeholder: "API Key", autocomplete: "off" });
    const sec = el("input", { type: "password", placeholder: "Secret Key", autocomplete: "off" });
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
      el("div", { class: "keyrow" }, k, sec, env === "live" ? pw : null),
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
    keyCard("testnet", "Testnet"), keyCard("live", "Real (dinheiro real)"));
}

async function renderScreener(box) {
  const j = await api("/api/screener").catch(() => null);
  if (!j) return;
  box.dataset.loaded = "1";
  const head = el("div", { class: "note" });
  head.append(`Atualizado: ${when(j.updated)} ${j.running ? "· rodando agora…" : ""} `,
    el("button", { class: "btn small", text: "Rodar screener agora", onclick: () => act("run_screener") }));
  const rows = j.rows.slice(0, 60).map((r) => tr(r.symbol, `${r.grid_ret_pct}%`, `${r.hold_ret_pct}%`, `${r.half1_pct}% / ${r.half2_pct}%`,
    `${r.max_dd_pct}%`, r.cycles, el("td", { class: r.can_start_now === "True" ? "pos" : "neg", text: r.can_start_now === "True" ? "sim" : "não" })));
  box.replaceChildren(head, el("p", { class: "note", text: "Backtest de ~33 dias com as regras atuais. 'Apta agora' = passa no filtro de tendência neste momento." }),
    table(["Moeda", "Grid", "Só segurar", "1ª / 2ª metade", "Queda máx.", "Ciclos", "Apta agora"], rows));
}

async function renderConfig(box) {
  const j = await api("/api/config").catch(() => null);
  if (!j) return;
  box.dataset.loaded = "1";
  const inputs = {};
  const grid = el("div", { class: "form-grid" });
  for (const [k, m] of Object.entries(j.meta)) {
    const f = el("div", { class: "field" }, el("label", { text: m.label, for: "cfg-" + k }));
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
