#!/usr/bin/env python3
"""Painel web (HTML) para acompanhar e administrar o robô de grid.

Segurança:
  * escuta só em 127.0.0.1 (acesse por túnel SSH; nenhuma porta nova é aberta);
  * exige senha (guardada como hash PBKDF2), sessão por cookie HttpOnly/SameSite=Strict;
  * só aceita requisições cujo cabeçalho Host seja localhost (defesa contra DNS rebinding);
  * ações (POST) exigem cabeçalho X-Requested-With (defesa contra CSRF);
  * NÃO mexe em chaves de API nem troca o modo (paper/testnet/live): isso é feito por SSH, de propósito.

Uso:
  DASHBOARD_PASSWORD_HASH=... python dashboard/server.py --port 8080
  DASH_PW='minha senha' python dashboard/server.py --hash-password-env   # gera o hash
"""
import argparse
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
import tzfix  # noqa: F401,E402  (fuso de São Paulo)
import backtest as _bt  # noqa: E402
import csv
import getpass
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
BOT_DIR = os.path.dirname(HERE)
sys.path.insert(0, BOT_DIR)
import settings  # noqa: E402
from binance_api import (LIVE_URL, PUBLIC_DATA_URL, TESTNET_URL, BinanceAPI,  # noqa: E402
                         BinanceError)

ESTADO = os.path.join(BOT_DIR, "estado")
CONFIG = os.path.join(BOT_DIR, "config.json")
SCREENER_CSV = os.path.join(BOT_DIR, "resultados", "screener.csv")
STOP_FILE = os.path.join(BOT_DIR, "STOP")
SERVICE = "binance-bot"
SESSION_TTL = 12 * 3600
STATIC = {"/": ("index.html", "text/html; charset=utf-8"),
          "/app.js": ("app.js", "application/javascript; charset=utf-8"),
          "/style.css": ("style.css", "text/css; charset=utf-8")}

# parâmetros editáveis pela tela: (tipo, mínimo, máximo, descrição)
EDITABLE = {
    "grid_step_pct": ("float", 0.3, 5.0, "Espaçamento desejado entre níveis (%)"),
    "min_levels": ("int", 2, 30, "Mínimo de níveis do grid"),
    "max_levels": ("int", 4, 60, "Máximo de níveis do grid"),
    "min_range_pct": ("float", 1, 20, "Largura mínima da faixa (%)"),
    "max_range_pct": ("float", 3, 40, "Largura máxima da faixa (%)"),
    "range_lookback_hours": ("int", 12, 336, "Horas de histórico para definir a faixa"),
    "trend_filter": ("bool", None, None, "Filtro de tendência (não opera em queda)"),
    "trend_ema_hours": ("int", 12, 336, "Média móvel (EMA) do filtro, em horas"),
    "max_drop_24h_pct": ("float", 1, 30, "Queda máxima em 24h para operar (%)"),
    "stop_loss_pct": ("float", 1, 30, "Stop-loss abaixo da faixa (%)"),
    "max_drawdown_pct": ("float", 3, 50, "Perda máxima do capital (%) antes de desligar"),
    "pause_after_stop_hours": ("int", 0, 168, "Pausa após stop-loss (horas)"),
    "out_of_range_hours": ("int", 1, 72, "Horas acima da faixa antes de recentrar"),
    "report_every_minutes": ("int", 1, 240, "Resumo no log a cada (minutos)"),
    "fee_paid_in_bnb": ("bool", None, None, "Taxas pagas em BNB (desconto 25%)"),
    "news_mode": ("int", 0, 2, "Notícias com LLM: 0 = desligado, 1 = só registrar, 2 = vetar moedas de risco alto"),
    "news_veto_risk": ("int", 1, 10, "Nota de risco (0-10) a partir da qual a moeda é vetada"),
    "max_wait_hours": ("int", 0, 336, "Horas que uma moeda sem grid espera o filtro antes de o slot trocar por uma moeda apta (0 = nunca trocar)"),
    "selector_allow_dd": ("int", 0, 1, "Seletor flexível: 1 = se não houver moeda limpa, aceita moedas que bateram a perda máxima no backtest (mais arriscado)"),
    "loss_budget_pct": ("float", 0, 10, "Orçamento de perda por grid (% do capital; 0 = desligado)"),
}

SESSIONS = {}
SESS_LOCK = threading.Lock()
FAILS = {}
PRICE_CACHE = {}
SCREENER_PROC = {"p": None, "started": None}


# ----------------------------------------------------------------- senha
def hash_password(pw, iterations=200_000):
    salt = secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), iterations).hex()
    return f"pbkdf2:{iterations}:{salt}:{h}"


def verify_password(pw, stored):
    try:
        scheme, iters, salt, h = stored.split(":")
        if scheme != "pbkdf2":
            return False
        calc = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), int(iters)).hex()
        return hmac.compare_digest(calc, h)
    except (ValueError, TypeError):
        return False


# ------------------------------------------------------------ utilidades
def read_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def write_json_atomic(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)
    os.replace(tmp, path)


def list_states():
    out = []
    if not os.path.isdir(ESTADO):
        return out
    for name in os.listdir(ESTADO):
        if not name.endswith(".json") or "_" not in name or name.startswith("replay_"):
            continue
        path = os.path.join(ESTADO, name)
        try:
            out.append((name[:-5], read_json(path), os.path.getmtime(path)))
        except (OSError, ValueError):
            continue
    out.sort(key=lambda x: -x[2])
    return out


def find_state(key):
    for k, st, mt in list_states():
        if k == key:
            return k, st, mt
    return None


def get_price(symbol):
    now = time.time()
    c = PRICE_CACHE.get(symbol)
    if c and now - c[0] < 5:
        return c[1]
    try:
        p = BinanceAPI(PUBLIC_DATA_URL, timeout=4).price(symbol)
    except Exception:
        return None
    PRICE_CACHE[symbol] = (now, p)
    return p


def service_info():
    try:
        r = subprocess.run(["systemctl", "show", SERVICE, "-p",
                            "LoadState,ActiveState,SubState,MainPID,ActiveEnterTimestamp,NRestarts"],
                           capture_output=True, text=True, timeout=5)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return {"available": False}
    props = dict(line.split("=", 1) for line in r.stdout.splitlines() if "=" in line)
    info = {"available": True, "load_state": props.get("LoadState"),
            "active_state": props.get("ActiveState"), "sub_state": props.get("SubState"),
            "since": props.get("ActiveEnterTimestamp"), "restarts": props.get("NRestarts"),
            "pid": int(props.get("MainPID") or 0), "mode": None, "symbol": None}
    cur = settings.load()
    info["mode"] = cur["mode"]
    info["symbol"] = ", ".join(x["symbol"] for x in cur["slots"])
    return info


def load_config():
    return _bt.load_config()


def tail_csv(path, n):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    return rows[-n:]


_FX = {"rate": None, "src": None, "ts": 0.0}


def get_fx():
    """Cotação USDT/BRL do dia (Binance; reserva: AwesomeAPI). Cache de 5 minutos."""
    if _FX["rate"] and time.time() - _FX["ts"] < 300:
        return dict(_FX)
    import requests
    for src, url, pick in (
            ("Binance USDT/BRL", PUBLIC_DATA_URL + "/api/v3/ticker/price?symbol=USDTBRL", lambda j: j["price"]),
            ("AwesomeAPI USD/BRL", "https://economia.awesomeapi.com.br/json/last/USD-BRL", lambda j: j["USDBRL"]["bid"])):
        try:
            r = requests.get(url, timeout=8)
            r.raise_for_status()
            rate = float(pick(r.json()))
            if rate > 0:
                _FX.update(rate=rate, src=src, ts=time.time())
                return dict(_FX)
        except Exception:
            continue
    return dict(_FX)          # devolve a última conhecida (ou None)


_CANDLES = {}
CANDLE_MIN = {"1m": 1, "5m": 5, "15m": 15, "1h": 60}


def get_candles(symbol, interval):
    """Velas das últimas ~24 h (1m: no máx. 1000 velas ≈ 16h40). Cache de 20 s."""
    mins = CANDLE_MIN[interval]
    ck = (symbol, interval)
    hit = _CANDLES.get(ck)
    if hit and time.time() - hit[0] < 20:
        return hit[1]
    limit = min(1000, 24 * 60 // mins)
    rows = BinanceAPI(PUBLIC_DATA_URL, timeout=10).klines(symbol, interval, limit)
    out = [{"t": r[0], "o": r[1], "h": r[2], "l": r[3], "c": r[4], "v": r[5]} for r in rows]
    if len(_CANDLES) > 60:
        _CANDLES.clear()
    _CANDLES[ck] = (time.time(), out)
    return out


def get_all_trades(limit=300):
    """Operações de todas as moedas do modo atual, mais recentes primeiro."""
    mode = settings.load()["mode"]
    pre, suf = mode + "_", "_trades.csv"
    out = []
    for fn in os.listdir(ESTADO) if os.path.isdir(ESTADO) else []:
        if fn.startswith(pre) and fn.endswith(suf):
            sym = fn[len(pre):-len(suf)]
            for r in tail_csv(os.path.join(ESTADO, fn), limit):
                r["par"] = sym
                out.append(r)
    out.sort(key=lambda r: r.get("quando", ""), reverse=True)
    return out[:limit]


# --------------------------------------------------------------- detalhe
def build_detail(key, st, cfg):
    sym = st["symbol"]
    price = get_price(sym)
    live = price is not None
    if price is None:
        price = st.get("last_price") or 0.0
    equity = st["usdt"] + st["base"] * price
    cap = st["capital"] or 1
    n, lo, hi = st.get("n", 0), st.get("lo", 0), st.get("hi", 0)
    step = ((hi / lo) ** (1 / n) - 1) * 100 if n and lo else 0
    sl = cfg.get("stop_loss_pct", 5)
    orders = [{"level": int(k), **{x: v[x] for x in ("side", "price", "qty", "status")}}
              for k, v in st.get("orders", {}).items()]
    orders.sort(key=lambda o: -o["price"])
    return {
        "key": key, "mode": st.get("mode"), "symbol": sym, "price": price, "price_live": live,
        "capital": st["capital"], "equity": equity, "pnl": equity - st["capital"],
        "started": st.get("created"),
        "pnl_pct": (equity / cap - 1) * 100, "usdt": st["usdt"], "base": st["base"],
        "base_value": st["base"] * price, "cycles": st["cycles"], "grid_profit": st["grid_profit"],
        "fees": st["fees"], "grids_built": st["grids_built"], "stoplosses": st["stoplosses"],
        "grid_active": st["grid_active"], "stopped": st["stopped"], "stop_reason": st.get("stop_reason"),
        "lo": lo, "hi": hi, "n": n, "per": st.get("per", 0), "step_pct": step,
        "stop_price": lo * (1 - sl / 100) if lo else 0,
        "paused_until": st.get("paused_until"), "out_since": st.get("out_since"),
        "last_seen": st.get("last_seen"),
        "wait_reason": st.get("wait_reason"), "idle_since": st.get("idle_since"),
        "max_wait_hours": cfg.get("max_wait_hours", 0),
        "release_pending": os.path.exists(os.path.join(ESTADO, "liberar_" + key)),
        "drawdown_pct": max(0.0, (1 - equity / cap) * 100),
        "drawdown_limit_pct": cfg.get("max_drawdown_pct", 15),
        "orders": orders,
    }


def read_optional(name):
    try:
        return read_json(os.path.join(ESTADO, name))
    except (OSError, ValueError):
        return None


def get_portfolio_points():
    mode = settings.load()["mode"]
    rows = tail_csv(os.path.join(ESTADO, f"portfolio-{mode}.csv"), 5000)
    if rows:   # só a parte depois da última mudança de capital total em uso
        last = rows[-1]["capital"]
        cut = max((i + 1 for i, r in enumerate(rows) if r["capital"] != last), default=0)
        rows = rows[cut:]
    step = max(1, len(rows) // 600)
    rows = rows[::step] + ([rows[-1]] if rows and (len(rows) - 1) % step else [])
    return [{"t": r["quando"], "equity": float(r["patrimonio"])} for r in rows]


def owned_symbols(mode):
    """Moedas que os slots estão operando agora, segundo o robô (None se o robô não está publicando)."""
    try:
        d = read_json(os.path.join(ESTADO, "slots.json"))
    except (OSError, ValueError):
        return None
    if d.get("mode") != mode or time.time() - d.get("ts", 0) > 300:
        return None
    return set(d.get("symbols", []))


def avg_buy_price(key, cfg):
    """Preço médio de compra da posição atual (custo médio, a partir do histórico de operações).
    Aproximado: não considera a ordem exata de cada lote; o robô não guarda esse valor diretamente."""
    fee = 0.0 if cfg.get("fee_paid_in_bnb") else cfg["fee_rate"]
    cost, held = 0.0, 0.0
    try:
        with open(os.path.join(ESTADO, key + "_trades.csv"), encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                qty, usdt = float(r["qtd"]), float(r["usdt"])
                if r["lado"] == "BUY":
                    cost += usdt
                    held += qty * (1 - fee)            # na compra a taxa sai da moeda comprada
                elif held > 0:
                    avg = cost / held
                    sold = min(qty, held)
                    cost -= avg * sold
                    held -= sold
    except (OSError, ValueError, KeyError):
        return None
    return cost / held if held > 1e-12 else None


def sell_stats(key):
    """(vendas com lucro, total de vendas executadas) da moeda, a partir do histórico de operações.
    Conta só as vendas de grid (que trazem o lucro do ciclo no registro); vendas a mercado de encerramento não entram."""
    wins = total = 0
    try:
        with open(os.path.join(ESTADO, key + "_trades.csv"), encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                if r["lado"] != "SELL" or not (r.get("obs") or "").startswith("lucro do ciclo"):
                    continue
                total += 1
                try:
                    if float(r["obs"].split()[-1]) > 0:
                        wins += 1
                except ValueError:
                    pass
    except (OSError, KeyError):
        pass
    return wins, total


def build_wallet(states):
    """Visão consolidada: todos os estados conhecidos, com situação e totais só do que está valendo agora."""
    s = settings.load()
    mode = s["mode"]
    now = time.time()
    owned = owned_symbols(mode)
    rows, cap_t, eq_t = [], 0.0, 0.0
    for k, st, mt in states:
        price = st.get("last_price") or 0.0
        eq = st["usdt"] + st["base"] * price
        fresh = now - mt < 600
        if st.get("mode") != mode:
            status = "outro modo (antigo)"
        elif st["stopped"]:
            status = "parado"
        elif owned is not None and st["symbol"] not in owned:
            status = "fora dos slots"        # estado de uma moeda que não está mais em nenhum slot
        elif not fresh:
            status = "antigo (sem atualização)"
        elif st["grid_active"]:
            status = "operando"
        else:
            status = "em caixa"
        counted = status in ("operando", "em caixa")
        if counted:
            cap_t += st["capital"]
            eq_t += eq
        rows.append({"key": k, "symbol": st["symbol"], "mode": st.get("mode"), "status": status, "counted": counted,
                     "capital": st["capital"], "equity": eq, "pnl": eq - st["capital"],
                     "base_qty": st["base"], "base_value": st["base"] * price, "cash": st["usdt"],
                     "avg_buy": avg_buy_price(k, _bt.load_config()), "price": price,
                     "target": min((o["price"] for o in st.get("orders", {}).values() if o.get("side") == "sell"), default=None),
                     "wins": sell_stats(k)[0], "sells": sell_stats(k)[1],
                     "pnl_pct": (eq / st["capital"] - 1) * 100 if st["capital"] else 0.0,
                     "cycles": st.get("cycles", 0), "mtime": mt})
    allocated = sum(x["capital"] for x in s["slots"])
    # slots que ainda não têm moeda (procurando ou sem candidata): o dinheiro está em caixa, só não tem linha própria
    n_counted = sum(1 for r in rows if r["counted"])
    idle_slots = max(0, len(s["slots"]) - n_counted)
    idle_cash = max(0.0, allocated - cap_t) if idle_slots else 0.0
    return {"mode": mode, "total_configured": s["capital_usdt"], "slots": s["slots"], "allocated": allocated,
            "capital": cap_t + idle_cash, "equity": eq_t + idle_cash, "idle_cash": idle_cash,
            "idle_slots": idle_slots, "rows": rows}


ARQUIVO = os.path.join(ESTADO, "arquivo")
KEY_RE = re.compile(r"^(paper|testnet|live|replay)_[A-Z0-9]{2,20}$")
ARQ_RE = re.compile(r"^((?:paper|testnet|live|replay)_[A-Z0-9]{2,20})__(\d{8}-\d{6})$")


def _key_files(key):
    return [f"{key}.json", f"{key}.log", f"{key}_trades.csv", f"{key}_equity.csv"]


def archive_key(key):
    """Move os arquivos do estado para estado/arquivo/<chave>__<data>/ (nada é apagado)."""
    dest = os.path.join(ARQUIVO, f"{key}__{time.strftime('%Y%m%d-%H%M%S')}")
    os.makedirs(dest, exist_ok=True)
    for name in _key_files(key):
        src = os.path.join(ESTADO, name)
        if os.path.exists(src):
            os.replace(src, os.path.join(dest, name))


def list_archived():
    out = []
    for d in sorted(os.listdir(ARQUIVO), reverse=True) if os.path.isdir(ARQUIVO) else []:
        m = ARQ_RE.match(d)
        if not m:
            continue
        st = {}
        try:
            st = read_json(os.path.join(ARQUIVO, d, m.group(1) + ".json"))
        except (OSError, ValueError):
            pass
        price = st.get("last_price") or 0.0
        eq = st.get("usdt", 0) + st.get("base", 0) * price
        when = time.mktime(time.strptime(m.group(2), "%Y%m%d-%H%M%S"))
        out.append({"folder": d, "key": m.group(1), "symbol": st.get("symbol", m.group(1).split("_", 1)[1]),
                    "mode": st.get("mode"), "capital": st.get("capital"), "equity": eq, "cycles": st.get("cycles", 0),
                    "archived_at": when})
    return out


def do_archive(body):
    action = body.get("action")
    if action in ("archive", "archive_old"):
        rows = build_wallet(list_states())["rows"]
        owned = owned_symbols(settings.load()["mode"]) or set()
        if action == "archive" and any(r["symbol"] in owned and r["key"] == body.get("key") for r in rows):
            return False, "Esta moeda está em um slot agora. Faça a Parada segura antes de arquivar."
        if action == "archive":
            key = str(body.get("key", ""))
            row = next((r for r in rows if r["key"] == key), None)
            if not KEY_RE.match(key) or row is None:
                return False, "estado não encontrado"
            if row["counted"]:
                return False, "Esta moeda está valendo agora (operando ou em caixa). Faça a Parada segura antes de arquivar."
            archive_key(key)
            return True, f"{row['symbol']} arquivada."
        old = [r["key"] for r in rows if not r["counted"] and r["symbol"] not in owned]
        for k in old:
            archive_key(k)
        return True, f"{len(old)} execução(ões) antiga(s) arquivada(s)." if old else "Nada para arquivar."
    if action == "restore":
        folder = str(body.get("folder", ""))
        m = ARQ_RE.match(folder)
        if not m or not os.path.isdir(os.path.join(ARQUIVO, folder)):
            return False, "arquivo não encontrado"
        key = m.group(1)
        if os.path.exists(os.path.join(ESTADO, key + ".json")):
            return False, "Já existe um estado ativo para essa moeda neste modo; não dá para restaurar por cima."
        for name in _key_files(key):
            src = os.path.join(ARQUIVO, folder, name)
            if os.path.exists(src):
                os.replace(src, os.path.join(ESTADO, name))
        try:
            os.rmdir(os.path.join(ARQUIVO, folder))
        except OSError:
            pass
        return True, "Execução restaurada."
    return False, "ação inválida"


def counted_states(states):
    keys = {r["key"] for r in build_wallet(states)["rows"] if r["counted"]}
    return [(k, st, mt) for k, st, mt in states if k in keys]


def get_equity_all():
    return [{"key": k, "symbol": st["symbol"], "capital": st["capital"], "points": get_equity(k)}
            for k, st, _ in sorted(counted_states(list_states()), key=lambda x: x[1]["symbol"])]


ALL_KEY = "__all__"


def build_status(key):
    cfg = load_config()
    states = list_states()
    all_mode = key == ALL_KEY
    chosen = None
    if key and not all_mode:
        chosen = next((s for s in states if s[0] == key), None)
    if chosen is None and not all_mode:
        chosen = next((s for s in states if s[1].get("grid_active") and not s[1].get("stopped")), None) \
            or (states[0] if states else None)
    return {
        "server_time": time.time(),
        "service": service_info(),
        "stop_file": os.path.exists(STOP_FILE),
        "states": [{"key": k, "mode": st.get("mode"), "symbol": st["symbol"], "stopped": st["stopped"],
                    "grid_active": st["grid_active"], "mtime": mt} for k, st, mt in states],
        "selected": ALL_KEY if all_mode else (chosen[0] if chosen else None),
        "detail": build_detail(chosen[0], chosen[1], cfg) if chosen and not all_mode else None,
        "details": [build_detail(k, st, cfg) for k, st, _ in sorted(counted_states(states), key=lambda x: x[1]["symbol"])]
        if all_mode else None,
        "wallet": build_wallet(states),
        "selector": read_optional("selector.json"),
        "portfolio": read_optional(f"portfolio-{settings.load()['mode']}.json"),
    }


def get_log(key, n):
    n = max(20, min(n, 400))
    try:
        r = subprocess.run(["journalctl", "-u", SERVICE, "-n", str(n), "--no-pager", "-o", "short-iso"],
                           capture_output=True, text=True, timeout=8)
        lines = [ln for ln in r.stdout.splitlines() if not ln.startswith("-- ")]
        if r.returncode == 0 and lines:
            return lines
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass
    if key:
        path = os.path.join(ESTADO, key + ".log")
        if os.path.exists(path):
            with open(path, encoding="utf-8", errors="replace") as f:
                return f.read().splitlines()[-n:]
    return []


def _after_capital_change(rows, field="patrimonio"):
    """Corta a série no último salto brusco (>25% entre dois registros seguidos). Com a regra de perda máxima
    (15%), uma variação dessas só acontece quando o capital da moeda foi redefinido, não por mercado."""
    cut = 0
    for i in range(1, len(rows)):
        a, b = float(rows[i - 1][field]), float(rows[i][field])
        if a > 0 and abs(b / a - 1) > 0.25:
            cut = i
    return rows[cut:]


def get_equity(key):
    rows = _after_capital_change(tail_csv(os.path.join(ESTADO, key + "_equity.csv"), 5000))
    step = max(1, len(rows) // 600)
    rows = rows[::step] + ([rows[-1]] if rows and (len(rows) - 1) % step else [])
    return [{"t": r["quando"], "equity": float(r["patrimonio"]), "price": float(r["preco"])} for r in rows]


def get_screener():
    rows = []
    mtime = None
    if os.path.exists(SCREENER_CSV):
        mtime = os.path.getmtime(SCREENER_CSV)
        with open(SCREENER_CSV, encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f))
    p = SCREENER_PROC["p"]
    return {"rows": rows, "updated": mtime, "running": bool(p and p.poll() is None),
            "names": names_for([r["symbol"] for r in rows])}


# ------------------------------------------------------------ nomes das moedas
NAMES_PATH = os.path.join(BOT_DIR, "resultados", "coin_names.json")
NAMES_TTL = 7 * 86400
_FALLBACK_NAMES = {"BTC": "Bitcoin", "ETH": "Ethereum", "BNB": "BNB", "XRP": "XRP", "SOL": "Solana", "DOGE": "Dogecoin",
                   "ADA": "Cardano", "TRX": "TRON", "LINK": "Chainlink", "AVAX": "Avalanche", "LTC": "Litecoin",
                   "DOT": "Polkadot", "SHIB": "Shiba Inu", "BCH": "Bitcoin Cash", "UNI": "Uniswap", "XLM": "Stellar",
                   "NEAR": "NEAR Protocol", "SUI": "Sui", "PEPE": "Pepe", "AAVE": "Aave", "ETC": "Ethereum Classic",
                   "ICP": "Internet Computer", "FIL": "Filecoin", "APT": "Aptos", "ARB": "Arbitrum", "OP": "Optimism"}
_NAMES = {"data": None, "ts": 0.0, "loading": False}


def _fetch_names():
    import requests
    names = {}
    for page in (1, 2, 3):
        r = requests.get("https://api.coingecko.com/api/v3/coins/markets",
                         params={"vs_currency": "usd", "order": "market_cap_desc", "per_page": 250, "page": page},
                         timeout=15)
        r.raise_for_status()
        for c in r.json():
            names.setdefault(str(c["symbol"]).upper(), c["name"])   # maior valor de mercado vence duplicatas
        time.sleep(2)
    return names


def _refresh_names():
    try:
        data = _fetch_names()
        if len(data) > 100:
            _NAMES["data"], _NAMES["ts"] = data, time.time()
            tmp = NAMES_PATH + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"ts": _NAMES["ts"], "names": data}, f, ensure_ascii=False)
            os.replace(tmp, NAMES_PATH)
    except Exception:
        _NAMES["ts"] = time.time() - NAMES_TTL + 3600      # falhou: tenta de novo em 1 hora
    finally:
        _NAMES["loading"] = False


def coin_names():
    """Mapa TICKER -> nome. Devolve o que já tem (disco/reserva) e atualiza em segundo plano."""
    if _NAMES["data"] is None:
        _NAMES["data"] = dict(_FALLBACK_NAMES)
        try:
            with open(NAMES_PATH, encoding="utf-8") as f:
                saved = json.load(f)
            _NAMES["data"], _NAMES["ts"] = saved["names"], saved["ts"]
        except (OSError, ValueError, KeyError):
            pass
    if time.time() - _NAMES["ts"] > NAMES_TTL and not _NAMES["loading"]:
        _NAMES["loading"] = True
        threading.Thread(target=_refresh_names, daemon=True).start()
    return _NAMES["data"]


def names_for(symbols):
    names = coin_names()
    out = {}
    for sym in symbols:
        base = sym[:-4] if sym.endswith("USDT") else sym
        out[sym] = names.get(base.upper()) or names.get(base)      # None se não encontrada
    return out


# ----------------------------------------------------------------- config
def validate_config(changes):
    cfg = load_config()
    new = {}
    for k, v in changes.items():
        if k not in EDITABLE:
            raise ValueError(f"parâmetro não editável: {k}")
        typ, lo, hi, _ = EDITABLE[k]
        if typ == "bool":
            if not isinstance(v, bool):
                raise ValueError(f"{k}: precisa ser verdadeiro/falso")
        elif typ == "int":
            if isinstance(v, bool) or not isinstance(v, int):
                raise ValueError(f"{k}: precisa ser inteiro")
        else:
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
                raise ValueError(f"{k}: precisa ser número")
        if typ != "bool" and not (lo <= v <= hi):
            raise ValueError(f"{k}: deve estar entre {lo} e {hi}")
        new[k] = v
    merged = {**cfg, **new}
    if merged["min_levels"] > merged["max_levels"]:
        raise ValueError("min_levels não pode ser maior que max_levels")
    if merged["min_range_pct"] >= merged["max_range_pct"]:
        raise ValueError("min_range_pct deve ser menor que max_range_pct")
    return merged


# ------------------------------------------------------- operação / chaves
_SYM_CACHE = {}


def check_symbol(sym, cfg):
    """None se a moeda é válida para o robô; senão a mensagem de erro."""
    c = _SYM_CACHE.get(sym)
    if c and time.time() - c[0] < 600:
        return c[1]
    err = None
    try:
        info = BinanceAPI(PUBLIC_DATA_URL, timeout=6).exchange_info(sym)["symbols"][0]
        if info["quoteAsset"] != "USDT" or info["status"] != "TRADING" or not info.get("isSpotTradingAllowed"):
            err = f"{sym} não está negociável em spot contra USDT"
        elif info["baseAsset"] in cfg.get("exclude_bases", []) or info["baseAsset"] in cfg.get("exclude_stock_tokens", []):
            err = f"{sym} está na lista de exclusão (stablecoin ou ação tokenizada)"
    except Exception:
        err = f"{sym} não foi encontrada na Binance"
    _SYM_CACHE[sym] = (time.time(), err)
    return err


def active_conflicts(new_mode, slots):
    explicit = {x["symbol"] for x in slots if x["symbol"] != "auto"}
    has_auto = any(x["symbol"] == "auto" for x in slots)
    bad = []
    for _, st, _ in list_states():
        if st.get("grid_active") and not st.get("stopped"):
            if st.get("mode") != new_mode or (st["symbol"] not in explicit and not has_auto):
                bad.append(f"{st['symbol']} ({st.get('mode')})")
    return bad


def settings_payload():
    sugg = []
    if os.path.exists(SCREENER_CSV):
        with open(SCREENER_CSV, encoding="utf-8", newline="") as f:
            sugg = [r["symbol"] for r in csv.DictReader(f)]
    return {"settings": settings.load(), "min_slot": settings.MIN_SLOT_USDT, "max_slots": settings.MAX_SLOTS,
            "live_phrase": settings.LIVE_PHRASE, "suggestions": sugg, "names": names_for(sugg),
            "keys": {"testnet": settings.key_status("testnet"), "live": settings.key_status("live"),
                     "openrouter": settings.key_status("openrouter")}}


# ------------------------------------------------------------------ ações
def sudo_systemctl(verb):
    try:
        r = subprocess.run(["sudo", "-n", "systemctl", verb, SERVICE],
                           capture_output=True, text=True, timeout=30)
    except (FileNotFoundError, subprocess.TimeoutExpired) as e:
        return False, f"não foi possível executar systemctl ({e})"
    if r.returncode != 0:
        return False, (r.stderr or r.stdout).strip() or "falhou (rode deploy/dashboard_install.sh)"
    return True, ""


def do_action(body):
    act = body.get("action")
    svc = service_info()
    running = svc.get("active_state") in ("active", "activating")
    if act == "stop":
        if not running:
            return False, "O serviço não está rodando; não há nada para parar."
        open(STOP_FILE, "w").close()
        return True, ("Parada segura solicitada. O robô cancela as ordens, vende a posição e encerra "
                      "no próximo ciclo (até ~20 s; se estiver aguardando moeda apta, use 'Parar processo').")
    if act == "cancel_stop":
        if os.path.exists(STOP_FILE):
            os.remove(STOP_FILE)
        return True, "Arquivo STOP removido."
    if act in ("start", "restart", "stop_service"):
        if act != "stop_service" and os.path.exists(STOP_FILE):
            return False, "Existe uma parada pendente (STOP). Cancele-a antes de iniciar."
        ok, msg = sudo_systemctl({"start": "start", "restart": "restart", "stop_service": "stop"}[act])
        return ok, msg or {"start": "Serviço iniciado.", "restart": "Serviço reiniciado.",
                           "stop_service": "Processo parado. Ordens abertas continuam na corretora."}[act]
    if act == "reset":
        if running:
            return False, "Pare o serviço antes de reativar."
        if body.get("confirm") is not True:
            return False, "Confirmação necessária."
        found = find_state(body.get("key", ""))
        if not found:
            return False, "Estado não encontrado."
        key, st, _ = found
        if st["grid_active"] or st.get("orders"):
            return False, "Há ordens abertas neste estado; não é seguro reativar."
        price = get_price(st["symbol"]) or st.get("last_price") or 0
        eq = st["usdt"] + st["base"] * price
        if st.get("stop_reason") == "drawdown máximo":
            st["capital"] = round(eq, 2)
        st.update(stopped=False, stop_reason=None, paused_until=None)
        write_json_atomic(os.path.join(ESTADO, key + ".json"), st)
        if os.path.exists(STOP_FILE):
            os.remove(STOP_FILE)
        return True, f"Robô reativado (capital de referência ${st['capital']:.2f}). Agora inicie o serviço."
    if act == "run_screener":
        p = SCREENER_PROC["p"]
        if p and p.poll() is None:
            return False, "O screener já está rodando."
        SCREENER_PROC["p"] = subprocess.Popen([sys.executable, os.path.join(BOT_DIR, "screener.py")],
                                              cwd=BOT_DIR, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        SCREENER_PROC["started"] = time.time()
        return True, "Screener iniciado (leva ~1 minuto). Atualize a aba Screener."
    return False, "Ação desconhecida."


# ------------------------------------------------------------------ HTTP
class Handler(BaseHTTPRequestHandler):
    server_version = "GridDash"

    def log_message(self, *a):
        pass

    # --- helpers
    def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
                         "img-src 'self' data:; form-action 'self'; frame-ancestors 'none'")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _err(self, code, msg):
        self._send(code, {"error": msg})

    def _client_ip(self):
        peer = self.client_address[0]
        if peer in ("127.0.0.1", "::1"):          # só confia no cabeçalho se veio do proxy local
            fwd = (self.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
            if fwd:
                return fwd
        return peer

    def _throttled(self, ip):
        now = time.time()
        for k in list(FAILS):
            FAILS[k] = [t for t in FAILS[k] if now - t < 300]
            if not FAILS[k]:
                del FAILS[k]
        return len(FAILS.get(ip, [])) >= 5 or sum(len(v) for v in FAILS.values()) >= 40

    def _step_up(self, body):
        """Reconfirma a senha do painel em ações sensíveis. Devolve mensagem de erro ou None."""
        ip = self._client_ip()
        if self._throttled(ip):
            return "muitas tentativas; espere alguns minutos"
        if not verify_password(str(body.get("password", "")), self.server.pw_hash):
            FAILS.setdefault(ip, []).append(time.time())
            time.sleep(1)
            return "senha do painel incorreta"
        return None

    def _host_ok(self):
        return (self.headers.get("Host") or "").lower() in self.server.allowed_hosts

    def _session(self):
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == "sid":
                with SESS_LOCK:
                    exp = SESSIONS.get(v)
                    if exp and exp > time.time():
                        return v
                    SESSIONS.pop(v, None)
        return None

    # --- GET
    def do_GET(self):
        if not self._host_ok():
            return self._err(403, "host não permitido")
        url = urlparse(self.path)
        if url.path in STATIC:
            fname, ctype = STATIC[url.path]
            with open(os.path.join(HERE, fname), "rb") as f:
                return self._send(200, f.read(), ctype)
        if not url.path.startswith("/api/"):
            return self._err(404, "não encontrado")
        if not self._session():
            return self._err(401, "não autenticado")
        qs = parse_qs(url.query)
        key = (qs.get("key") or [""])[0]
        try:
            if url.path == "/api/status":
                return self._send(200, build_status(key))
            if url.path == "/api/log":
                n = int((qs.get("n") or ["120"])[0])
                return self._send(200, {"lines": get_log(key if find_state(key) else "", n)})
            if url.path in ("/api/trades", "/api/equity"):
                if not find_state(key):
                    return self._err(404, "estado não encontrado")
                if url.path == "/api/equity":
                    return self._send(200, {"points": get_equity(key)})
                rows = tail_csv(os.path.join(ESTADO, key + "_trades.csv"), 100)
                return self._send(200, {"rows": rows[::-1]})
            if url.path == "/api/trades-all":
                return self._send(200, {"rows": get_all_trades()})
            if url.path == "/api/archived":
                return self._send(200, {"rows": list_archived()})
            if url.path == "/api/candles":
                sym = (qs.get("symbol") or [""])[0]
                itv = (qs.get("interval") or ["5m"])[0]
                if not settings.SYMBOL_RE.match(sym) or itv not in CANDLE_MIN:
                    return self._send(400, {"error": "parâmetros inválidos"})
                try:
                    return self._send(200, {"symbol": sym, "interval": itv, "candles": get_candles(sym, itv)})
                except Exception as e:
                    return self._send(502, {"error": "falha ao buscar velas: " + str(e)[:120]})
            if url.path == "/api/fx":
                return self._send(200, get_fx())
            if url.path == "/api/report":
                import report
                days = max(1, min(60, int((qs.get("days") or ["7"])[0])))
                return self._send(200, {"markdown": report.build(days), "days": days})
            if url.path == "/api/news":
                nw = read_optional("news.json")
                return self._send(200, {"news": nw, "names": names_for(list((nw or {}).get("items", {})))})
            if url.path == "/api/equity-all":
                return self._send(200, {"series": get_equity_all()})
            if url.path == "/api/portfolio":
                return self._send(200, {"points": get_portfolio_points()})
            if url.path == "/api/screener":
                return self._send(200, get_screener())
            if url.path == "/api/settings":
                return self._send(200, settings_payload())
            if url.path == "/api/config":
                cfg = load_config()
                return self._send(200, {"values": {k: cfg.get(k) for k in EDITABLE},
                                        "meta": {k: {"type": t, "min": lo, "max": hi, "label": d}
                                                 for k, (t, lo, hi, d) in EDITABLE.items()},
                                        "capital_usdt": cfg.get("capital_usdt")})
        except (ValueError, OSError, KeyError) as e:
            return self._err(500, f"erro interno: {e}")
        return self._err(404, "não encontrado")

    # --- POST
    def do_POST(self):
        if not self._host_ok():
            return self._err(403, "host não permitido")
        if self.headers.get("X-Requested-With") != "dashboard" or \
                "application/json" not in (self.headers.get("Content-Type") or ""):
            return self._err(403, "requisição inválida")
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length > 65536:
                return self._err(413, "corpo grande demais")
            body = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            return self._err(400, "JSON inválido")
        path = urlparse(self.path).path

        if path == "/api/login":
            now = time.time()
            ip = self._client_ip()
            if self._throttled(ip):
                return self._err(429, "muitas tentativas; espere alguns minutos")
            if not verify_password(str(body.get("password", "")), self.server.pw_hash):
                FAILS.setdefault(ip, []).append(now)
                time.sleep(1)
                return self._err(401, "senha incorreta")
            sid = secrets.token_urlsafe(32)
            with SESS_LOCK:
                SESSIONS[sid] = now + SESSION_TTL
            return self._send(200, {"ok": True}, extra={
                "Set-Cookie": f"sid={sid}; HttpOnly; SameSite=Strict; Path=/; Max-Age={SESSION_TTL}"
                              + ("; Secure" if self.server.secure_cookie else "")})

        sid = self._session()
        if not sid:
            return self._err(401, "não autenticado")
        if path == "/api/logout":
            with SESS_LOCK:
                SESSIONS.pop(sid, None)
            return self._send(200, {"ok": True}, extra={"Set-Cookie": "sid=; Max-Age=0; Path=/"})
        if path == "/api/settings":
            try:
                s = settings.validate({"mode": body.get("mode"), "capital_usdt": body.get("capital_usdt"),
                                       "slots": body.get("slots")})
            except ValueError as e:
                return self._err(400, str(e))
            cfg = load_config()
            errs = [e for e in (check_symbol(x["symbol"], cfg) for x in s["slots"] if x["symbol"] != "auto") if e]
            if errs:
                return self._err(400, "; ".join(errs))
            bad = active_conflicts(s["mode"], s["slots"])
            if bad:
                return self._err(400, "Há grid ativo em " + ", ".join(bad) + ". Faça a Parada segura antes de "
                                 "trocar o modo ou remover essa moeda.")
            if s["mode"] in ("testnet", "live") and not settings.get_keys(s["mode"])[0]:
                return self._err(400, f"Cadastre as chaves de API do modo {s['mode']} antes.")
            if s["mode"] == "live":
                if body.get("confirm_text") != settings.LIVE_PHRASE:
                    return self._err(400, f"Para dinheiro real, digite exatamente: {settings.LIVE_PHRASE}")
                err = self._step_up(body)
                if err:
                    return self._err(403, err)
                s["live_confirmed"] = True
            settings.save(s)
            return self._send(200, {"ok": True, "message": "Salvo. Reinicie o serviço para aplicar."})
        if path == "/api/keys":
            env = body.get("env")
            if env == "openrouter":
                if body.get("remove"):
                    settings.remove_keys("openrouter")
                    return self._send(200, {"ok": True, "message": "Chave removida."})
                key = str(body.get("key", "")).strip()
                if not settings.OR_KEY_RE.match(key):
                    return self._err(400, "Chave com formato inválido.")
                try:
                    import requests
                    r = requests.get("https://openrouter.ai/api/v1/auth/key", timeout=10,
                                     headers={"Authorization": "Bearer " + key})
                    if r.status_code != 200:
                        return self._err(400, "O OpenRouter recusou a chave.")
                except Exception:
                    return self._err(400, "Não consegui falar com o OpenRouter para validar a chave.")
                settings.set_keys("openrouter", key, "")
                return self._send(200, {"ok": True, "message": "Chave validada e salva.", "warnings": [],
                                        "status": settings.key_status("openrouter")})
            if env not in ("testnet", "live"):
                return self._err(400, "ambiente inválido")
            if env == "live":
                err = self._step_up(body)
                if err:
                    return self._err(403, err)
            if body.get("remove"):
                if settings.load()["mode"] == env:
                    return self._err(400, "O robô está nesse modo. Troque o modo antes de remover a chave.")
                settings.remove_keys(env)
                return self._send(200, {"ok": True, "message": "Chave removida."})
            key, secret = str(body.get("key", "")).strip(), str(body.get("secret", "")).strip()
            if not settings.KEY_RE.match(key) or not settings.KEY_RE.match(secret):
                return self._err(400, "Chave ou segredo com formato inválido (só letras e números).")
            api = BinanceAPI(TESTNET_URL if env == "testnet" else LIVE_URL, key, secret, timeout=10)
            warnings = []
            try:
                api.sync_time()
                api.account()
                if env == "live":
                    r = api.api_restrictions()
                    if r.get("enableWithdrawals"):
                        return self._err(400, "RECUSADA: esta chave permite SAQUE. Crie outra chave sem essa permissão.")
                    if not r.get("enableSpotAndMarginTrading"):
                        return self._err(400, "A chave não tem permissão de Spot Trading.")
                    if not r.get("ipRestrict"):
                        warnings.append("A chave não está restrita por IP. Restrinja ao IP da VM na Binance.")
            except BinanceError as e:
                return self._err(400, f"A Binance recusou a chave: {e.msg} (código {e.code})")
            except Exception:
                return self._err(400, "Não consegui falar com a Binance para validar a chave.")
            settings.set_keys(env, key, secret)
            return self._send(200, {"ok": True, "message": "Chave validada e salva.", "warnings": warnings,
                                    "status": settings.key_status(env)})
        if path == "/api/release":
            key = str(body.get("key", ""))
            found = find_state(key) if KEY_RE.match(key) else None
            if not found:
                return self._err(400, "estado não encontrado")
            st = found[1]
            if service_info().get("active_state") not in ("active", "activating"):
                return self._err(400, "O robô não está rodando. Inicie o serviço e tente de novo.")
            if st["stopped"]:
                return self._err(400, "Esta moeda está parada (stop/perda máxima). Use 'Reativar após parada' primeiro.")
            if st["grid_active"]:
                return self._err(400, "Esta moeda já tem grid ativo.")
            if st.get("mode") == "live":
                err = self._step_up(body)
                if err:
                    return self._err(403, err)
            open(os.path.join(ESTADO, "liberar_" + key), "w").close()
            return self._send(200, {"ok": True, "message": "Liberação pedida: o robô monta o grid no próximo ciclo (até ~20 s), ignorando o filtro de tendência."})
        if path == "/api/archive":
            ok, msg = do_archive(body)
            return self._send(200 if ok else 400, {"ok": ok, "message": msg} if ok else {"error": msg})
        if path == "/api/action":
            ok, msg = do_action(body)
            return self._send(200 if ok else 400, {"ok": ok, "message": msg} if ok else {"error": msg})
        if path == "/api/config":
            try:
                merged = validate_config(body.get("changes") or {})
            except ValueError as e:
                return self._err(400, str(e))
            base = _bt.load_base_config()
            # guarda só o que difere do padrão do repositório (arquivo local, fora do git)
            write_json_atomic(_bt.LOCAL_CONFIG, {k: v for k, v in merged.items() if base.get(k) != v})
            return self._send(200, {"ok": True, "message": "Configuração salva. Vale após reiniciar o serviço."})
        return self._err(404, "não encontrado")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--allow-host", action="append", default=[],
                    help="Host extra aceito no cabeçalho (ex.: meu.dominio:8080)")
    ap.add_argument("--secure-cookie", action="store_true", help="marca o cookie como Secure (use atrás de HTTPS)")
    ap.add_argument("--hash-password", action="store_true", help="pergunta uma senha e imprime o hash")
    ap.add_argument("--hash-password-env", action="store_true", help="lê a senha de DASH_PW e imprime o hash")
    args = ap.parse_args()
    if args.hash_password:
        print(hash_password(getpass.getpass("Senha: ")))
        return
    if args.hash_password_env:
        print(hash_password(os.environ["DASH_PW"]))
        return
    pw_hash = os.environ.get("DASHBOARD_PASSWORD_HASH", "")
    if pw_hash.count(":") != 3:
        sys.exit("Defina DASHBOARD_PASSWORD_HASH (gere com --hash-password).")
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    srv.daemon_threads = True
    srv.pw_hash = pw_hash
    srv.secure_cookie = args.secure_cookie
    srv.allowed_hosts = {f"localhost:{args.port}", f"127.0.0.1:{args.port}", f"[::1]:{args.port}",
                         *[h.lower() for h in args.allow_host]}
    if args.host not in ("127.0.0.1", "localhost", "::1"):
        print("AVISO: painel exposto fora de localhost. Use HTTPS/túnel; não exponha na internet.", flush=True)
    print(f"Painel em http://localhost:{args.port}  (escutando em {args.host})", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
