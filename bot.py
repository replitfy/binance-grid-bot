"""Robô de Grid Trading para Binance Spot.

Modos:
  replay   - reproduz o histórico recente em segundos (teste de lógica, sem rede de trading)
  paper    - preço real da Binance, ordens SIMULADAS (dinheiro de mentira)
  testnet  - ordens reais na Testnet da Binance (dinheiro de teste)
  live     - DINHEIRO REAL. Exige --confirm-live.

Exemplos:
  python bot.py --mode replay  --symbol SOLUSDT
  python bot.py --mode paper   --symbol auto
  python bot.py --mode testnet --symbol SOLUSDT
  python bot.py --mode live    --symbol SOLUSDT --confirm-live
  python bot.py --mode paper   --symbol SOLUSDT --status

Para PARAR com segurança (cancela ordens e vende a moeda que o robô comprou):
  crie um arquivo chamado STOP na pasta do robô  (ex.: `touch STOP`)
Ctrl+C só encerra o processo: as ordens ficam abertas e o robô retoma de onde parou.
"""
import sys as _sys
for _s in (_sys.stdout, _sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")
    except Exception:
        pass
import tzfix  # noqa: F401  (fuso de São Paulo)
import argparse
import csv
import datetime
import json
import os
import subprocess
import sys
import threading
import time
import uuid

import settings
from backtest import HERE, geometric_levels, load_config, plan_grid, size_for_loss, trend_ok, trend_reason
from binance_api import (LIVE_URL, PUBLIC_DATA_URL, TESTNET_URL, BinanceAPI,
                         BinanceError, SymbolFilters)

STOP_FILE = os.path.join(HERE, "STOP")


# =================================================================== exchanges
class LiveExchange:
    """Binance de verdade (live ou testnet)."""

    def __init__(self, api, symbol, cfg):
        self.api, self.symbol, self.cfg = api, symbol, cfg
        self.api.sync_time()
        self.filters = SymbolFilters(api.exchange_info(symbol)["symbols"][0])
        self._price = None

    def now(self):
        return time.time()

    def refresh(self):
        self._price = self.api.price(self.symbol)
        return self._price

    def klines(self, interval, limit):
        return self.api.klines(self.symbol, interval, limit)

    def free(self, asset):
        for b in self.api.account()["balances"]:
            if b["asset"] == asset:
                return float(b["free"])
        return 0.0

    def _fills(self, resp, receive_asset):
        qty = float(resp["executedQty"])
        quote = float(resp["cummulativeQuoteQty"])
        fee_in_receive = sum(float(f["commission"]) for f in resp.get("fills", [])
                             if f["commissionAsset"] == receive_asset)
        return qty, quote, fee_in_receive

    def market_buy_quote(self, quote_amount):
        resp = self.api.new_order(symbol=self.symbol, side="BUY", type="MARKET",
                                  quoteOrderQty=f"{quote_amount:.2f}",
                                  newClientOrderId=new_cid())
        qty, quote, fee = self._fills(resp, self.filters.base)
        return qty - fee, quote

    def market_sell(self, qty_str):
        resp = self.api.new_order(symbol=self.symbol, side="SELL", type="MARKET",
                                  quantity=qty_str, newClientOrderId=new_cid())
        qty, quote, fee = self._fills(resp, self.filters.quote)
        return qty, quote - fee

    def place_limit(self, side, price_str, qty_str, cid):
        self.api.new_order(symbol=self.symbol, side=side.upper(), type="LIMIT",
                           timeInForce="GTC", price=price_str, quantity=qty_str,
                           newClientOrderId=cid, newOrderRespType="ACK")

    def open_cids(self):
        rows = self.api._request("GET", "/api/v3/openOrders", {"symbol": self.symbol}, signed=True)
        return {r["clientOrderId"] for r in rows}

    def order_status(self, cid):
        try:
            o = self.api.get_order(self.symbol, cid)
        except BinanceError as e:
            if e.code == -2013:   # ordem não existe
                return None
            raise
        return {"status": o["status"], "executedQty": float(o["executedQty"]),
                "cummulativeQuoteQty": float(o["cummulativeQuoteQty"])}

    def cancel(self, cid):
        try:
            self.api.cancel_order(self.symbol, cid)
        except BinanceError as e:
            if e.code not in (-2011, -2013):   # já executada/cancelada
                raise


class PaperExchange:
    """Preço real, execução simulada. Ordem limite executa quando o preço a cruza."""

    def __init__(self, api, symbol, cfg, capital):
        self.api, self.symbol, self.cfg = api, symbol, cfg
        self.filters = SymbolFilters(api.exchange_info(symbol)["symbols"][0])
        self.fee = 0.0 if cfg.get("fee_paid_in_bnb") else cfg["fee_rate"]
        self.bal = {"quote": capital, "base": 0.0}
        self.orders = {}
        self._price = None

    def dump(self):
        return {"bal": self.bal, "orders": self.orders}

    def load(self, d):
        self.bal, self.orders = d["bal"], d["orders"]

    def now(self):
        return time.time()

    def _next_price(self):
        return self.api.price(self.symbol)

    def refresh(self):
        p = self._next_price()
        self._price = p
        for o in self.orders.values():
            if o["status"] != "NEW":
                continue
            if (o["side"] == "buy" and p <= o["price"]) or (o["side"] == "sell" and p >= o["price"]):
                q, px = o["qty"], o["price"]
                if o["side"] == "buy":
                    self.bal["quote"] -= q * px
                    self.bal["base"] += q * (1 - self.fee)
                else:
                    self.bal["base"] -= q
                    self.bal["quote"] += q * px * (1 - self.fee)
                o.update(status="FILLED", executedQty=q, cummulativeQuoteQty=q * px)
        return p

    def klines(self, interval, limit):
        return self.api.klines(self.symbol, interval, limit)

    def _locked(self):
        lq = sum(o["qty"] * o["price"] for o in self.orders.values() if o["status"] == "NEW" and o["side"] == "buy")
        lb = sum(o["qty"] for o in self.orders.values() if o["status"] == "NEW" and o["side"] == "sell")
        return lq, lb

    def free(self, asset):
        lq, lb = self._locked()
        return self.bal["base"] - lb if asset == self.filters.base else self.bal["quote"] - lq

    def market_buy_quote(self, quote_amount):
        if quote_amount > self.free(self.filters.quote) + 1e-9:
            raise BinanceError(400, -2010, "saldo insuficiente (simulado)")
        qty = float(self.filters.qty(quote_amount / self._price))
        cost = qty * self._price
        self.bal["quote"] -= cost
        self.bal["base"] += qty * (1 - self.fee)
        return qty * (1 - self.fee), cost

    def market_sell(self, qty_str):
        q = float(qty_str)
        if q > self.free(self.filters.base) + 1e-12:
            raise BinanceError(400, -2010, "saldo insuficiente (simulado)")
        self.bal["base"] -= q
        net = q * self._price * (1 - self.fee)
        self.bal["quote"] += net
        return q, net

    def place_limit(self, side, price_str, qty_str, cid):
        p, q = float(price_str), float(qty_str)
        if side == "buy" and q * p > self.free(self.filters.quote) + 1e-9:
            raise BinanceError(400, -2010, "saldo insuficiente (simulado)")
        if side == "sell" and q > self.free(self.filters.base) + 1e-12:
            raise BinanceError(400, -2010, "saldo insuficiente (simulado)")
        self.orders[cid] = {"side": side, "price": p, "qty": q, "status": "NEW",
                            "executedQty": 0.0, "cummulativeQuoteQty": 0.0}

    def open_cids(self):
        return {c for c, o in self.orders.items() if o["status"] == "NEW"}

    def order_status(self, cid):
        o = self.orders.get(cid)
        if o is None:
            return None
        return {k: o[k] for k in ("status", "executedQty", "cummulativeQuoteQty")}

    def cancel(self, cid):
        o = self.orders.get(cid)
        if o and o["status"] == "NEW":
            o["status"] = "CANCELED"


class ReplayExchange(PaperExchange):
    """Igual ao paper, mas o preço vem do histórico (4 pontos por vela) com relógio simulado."""

    def __init__(self, api, symbol, cfg, capital, candles, start_index):
        super().__init__(api, symbol, cfg, capital)
        self.candles = candles
        self.points = []
        for t, o, h, l, c, _ in candles[start_index:]:
            path = [o, l, h, c] if c >= o else [o, h, l, c]
            for j, p in enumerate(path):
                self.points.append((t / 1000 + j * 900, p))
        self.pos = -1
        self.start_index = start_index

    def now(self):
        return self.points[min(max(self.pos, 0), len(self.points) - 1)][0]

    def _next_price(self):
        self.pos += 1
        if self.pos >= len(self.points):
            raise StopIteration
        return self.points[self.pos][1]

    def klines(self, interval, limit):
        idx = self.start_index + self.pos // 4      # só velas já fechadas
        return self.candles[max(0, idx - limit):idx]


def new_cid():
    return "gb" + uuid.uuid4().hex[:22]


# ========================================================================= bot
class GridBot:
    def __init__(self, ex, cfg, mode, symbol, quiet=False):
        self.ex, self.cfg, self.mode, self.symbol = ex, cfg, mode, symbol
        self.quiet = quiet
        self.fee = 0.0 if cfg.get("fee_paid_in_bnb") else cfg["fee_rate"]
        self.fee_cost = cfg["fee_rate"] * (0.75 if cfg.get("fee_paid_in_bnb") else 1)
        d = os.path.join(HERE, "estado")
        os.makedirs(d, exist_ok=True)
        self.state_path = os.path.join(d, f"{mode}_{symbol}.json")
        self.trades_path = os.path.join(d, f"{mode}_{symbol}_trades.csv")
        self.log_path = os.path.join(d, f"{mode}_{symbol}.log")
        self.release_path = os.path.join(d, f"liberar_{mode}_{symbol}")
        self.equity_path = os.path.join(d, f"{mode}_{symbol}_equity.csv")
        self.last_report = 0
        self.last_wait_log = 0
        if mode == "replay":
            for p in (self.state_path, self.trades_path, self.log_path, self.equity_path):
                if os.path.exists(p):
                    os.remove(p)
        self.st = self._load()

    # ---------------------------------------------------------------- estado
    def _load(self):
        if os.path.exists(self.state_path):
            with open(self.state_path, encoding="utf-8") as f:
                st = json.load(f)
            if "paper_exchange" in st and isinstance(self.ex, PaperExchange):
                self.ex.load(st["paper_exchange"])
            self.log(f"Estado retomado de {self.state_path}")
            return st
        cap = self.cfg["capital_usdt"]
        return {"symbol": self.symbol, "mode": self.mode, "capital": cap,
                "created": self.ex.now(), "usdt": cap, "base": 0.0,
                "grid_active": False, "orders": {}, "levels": [], "per": 0,
                "lo": 0, "hi": 0, "n": 0, "cycles": 0, "grid_profit": 0.0, "fees": 0.0,
                "grids_built": 0, "stoplosses": 0, "out_since": None,
                "paused_until": None, "stopped": False, "stop_reason": None}

    def fit_capital(self, allowed):
        """Garante que um estado retomado nunca use mais do que o capital alocado à moeda agora.
        Se o estado antigo tinha capital maior: zera a posição a mercado e reduz ao valor alocado."""
        st = self.st
        if st["capital"] < allowed - 0.01:
            # aumento do capital alocado: o valor extra entra como dólar livre (o grid usa no próximo ciclo de montagem)
            extra = round(allowed - st["capital"], 2)
            if not isinstance(self.ex, PaperExchange):
                try:
                    if self.ex.free(self.ex.filters.quote) < st["usdt"] + extra:
                        self.log(f"Capital alocado subiu para ${allowed:.2f}, mas o saldo livre na corretora não cobre o aumento "
                                 f"(${extra:.2f}). Mantendo ${st['capital']:.2f}.")
                        return
                except Exception as e:
                    self.log(f"Não consegui conferir o saldo para aumentar o capital ({e}). Mantendo ${st['capital']:.2f}.")
                    return
            st["capital"] += extra
            st["usdt"] += extra
            if isinstance(self.ex, PaperExchange):
                self.ex.bal["quote"] += extra
            self.log(f"Capital alocado aumentou: +${extra:.2f} (agora ${st['capital']:.2f}).")
            self.save()
            return
        if st["capital"] <= allowed + 0.01:
            return
        price = self.ex.refresh()
        self.log(f"Capital deste estado (${st['capital']:.2f}) é maior que o alocado (${allowed:.2f}): reduzindo ao alocado.")
        if st["grid_active"] or st["orders"] or st["base"] * price >= 1:
            self.liquidate(price, "reduzir ao capital alocado")
        new = round(min(allowed, st["usdt"]), 2)
        st["capital"], st["usdt"], st["base"] = new, new, 0.0
        if isinstance(self.ex, PaperExchange):
            self.ex.bal = {"quote": new, "base": 0.0}
            self.ex.orders = {}
        self.log(f"Capital desta moeda agora: ${new:.2f}.")
        self.save()

    def save(self):
        if isinstance(self.ex, PaperExchange):
            self.st["paper_exchange"] = self.ex.dump()
        tmp = self.state_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.st, f, indent=1)
        os.replace(tmp, self.state_path)

    def log(self, msg):
        ts = datetime.datetime.fromtimestamp(self.ex.now()).strftime("%d/%m %H:%M:%S")
        line = f"[{ts}] [{self.symbol}] {msg}"
        if not self.quiet:
            print(line, flush=True)
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(line + "\n")

    def trade_log(self, side, level, price, qty, quote, note=""):
        new = not os.path.exists(self.trades_path)
        with open(self.trades_path, "a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            if new:
                w.writerow(["quando", "lado", "nivel", "preco", "qtd", "usdt", "obs"])
            ts = datetime.datetime.fromtimestamp(self.ex.now()).isoformat(timespec="seconds")
            w.writerow([ts, side, level, f"{price:.8g}", f"{qty:.8g}", f"{quote:.4f}", note])

    def equity(self, price):
        return self.st["usdt"] + self.st["base"] * price

    # ------------------------------------------------------------- ciclo
    def step(self):
        price = self.ex.refresh()
        now = self.ex.now()
        st = self.st
        st["last_price"], st["last_seen"] = price, now
        if os.path.exists(STOP_FILE) and self.mode != "replay":
            self.log("Arquivo STOP encontrado: cancelando ordens e vendendo a posição do robô.")
            self.liquidate(price, "STOP manual")
            st["stopped"], st["stop_reason"] = True, "STOP manual"
            self.save()
            return False
        if st["stopped"]:
            return False

        if not st["grid_active"]:
            if st.get("idle_since") is None:
                st["idle_since"] = now
            manual = False
            if os.path.exists(self.release_path):          # liberação manual pedida no painel (vale 10 min)
                manual = time.time() - os.path.getmtime(self.release_path) < 600
                try:
                    os.remove(self.release_path)
                except OSError:
                    pass
            if not manual and st["paused_until"] and now < st["paused_until"]:
                st["wait_reason"] = "em pausa após stop-loss"
                self.save()
                return True
            hist = self.ex.klines(self.cfg["kline_interval"], 500)
            ok, why = trend_reason(hist, price, self.cfg)
            if manual:
                self.log(f"LIBERAÇÃO MANUAL pelo operador: montando o grid ignorando o filtro de tendência"
                         + (f" ({why})" if why else "") + ".")
                st["paused_until"] = None
            elif not ok:
                st["wait_reason"] = why
                if now - self.last_wait_log > 3600:
                    self.log(f"Aguardando: {why}. Sem grid por enquanto.")
                    self.last_wait_log = now
                self.save()
                return True
            st["wait_reason"] = None
            self.setup(price, hist)
            if st["grid_active"]:
                st["idle_since"] = None
            self.save()
            return True

        self.sync_orders()
        eq = self.equity(price)
        cap = st["capital"]
        if eq < cap * (1 - self.cfg["max_drawdown_pct"] / 100):
            self.log(f"PERDA MÁXIMA atingida (patrimônio ${eq:.2f}). Liquidando e PARANDO o robô.")
            self.liquidate(price, "drawdown máximo")
            st["stopped"], st["stop_reason"] = True, "drawdown máximo"
        elif price < st["lo"] * (1 - self.cfg["stop_loss_pct"] / 100):
            self.log(f"STOP-LOSS: preço {price:.6g} abaixo de {st['lo'] * (1 - self.cfg['stop_loss_pct'] / 100):.6g}.")
            self.liquidate(price, "stop-loss")
            st["stoplosses"] += 1
            st["paused_until"] = now + self.cfg["pause_after_stop_hours"] * 3600
        elif price > st["hi"]:
            st["out_since"] = st["out_since"] or now
            if now - st["out_since"] >= self.cfg["out_of_range_hours"] * 3600:
                self.log("Preço acima da faixa há muito tempo: recentrando o grid.")
                self.liquidate(price, "recentrar")
        else:
            st["out_since"] = None

        if now - self.last_report >= self.cfg["report_every_minutes"] * 60:
            self.report(price)
            self.last_report = now
        self.save()
        return True

    # -------------------------------------------------------------- montagem
    def setup(self, price, hist):
        st, cfg, f = self.st, self.cfg, self.ex.filters
        budget = self.equity(price)
        lo, hi, n = plan_grid(hist[-cfg["range_lookback_hours"]:], price, cfg, budget)
        min_order = max(cfg["min_order_usdt"], float(f.min_notional) * 1.1)
        while n > 2 and budget * 0.98 / n < min_order:
            n -= 1
        per = budget * 0.98 / n
        lb = cfg.get("loss_budget_pct", 0)
        if lb:
            res = size_for_loss(lo, hi, n, price, cfg, budget * lb / 100, budget, min_order)
            if res is None:
                self.log(f"Grid recusado: o orçamento de perda ({lb}% = ${budget * lb / 100:.2f}) não comporta "
                         f"ordens acima do mínimo nesta faixa. Fico em caixa; nova tentativa em 15 min.")
                st["paused_until"] = self.ex.now() + 900
                return False
            n, per = res
        L = geometric_levels(lo, hi, n)
        k = min(range(n + 1), key=lambda i: abs(L[i] - price))
        base_needed = sum(per / L[i - 1] for i in range(k + 1, n + 1))
        diff = base_needed - st["base"]
        if diff * price > float(f.min_notional):
            quote = diff * price / (1 - self.fee) * 1.003
            got, spent = self.ex.market_buy_quote(quote)
            st["usdt"] -= spent
            st["base"] += got
            st["fees"] += spent * self.fee_cost
            self.trade_log("BUY", "mercado", price, got, spent, "compra inicial p/ ordens de venda")
        st.update(grid_active=True, levels=L, lo=lo, hi=hi, n=n, per=per, out_since=None,
                  paused_until=None, orders={})
        st["grids_built"] += 1
        step_pct = ((hi / lo) ** (1 / n) - 1) * 100
        self.log(f"GRID montado em {self.symbol}: faixa {lo:.6g} – {hi:.6g}, {n} intervalos de {step_pct:.2f}%, "
                 f"~${per:.2f} por ordem, preço atual {price:.6g}"
                 + (f" (orçamento de perda {lb}% = ${budget * lb / 100:.2f})" if lb else ""))
        base_left = st["base"]
        for i in range(k - 1, -1, -1):
            self.new_order(i, "buy", per / L[i])
        for i in range(k + 1, n + 1):
            q = min(per / L[i - 1], base_left)
            base_left -= q
            self.new_order(i, "sell", q, buy_price=L[i - 1])
        return True

    def new_order(self, level, side, qty, buy_price=None):
        f = self.ex.filters
        L = self.st["levels"]
        if str(level) in self.st["orders"]:
            self.log(f"  nível {level} já tem ordem; não vou sobrescrever")
            return
        price_str = f.price(L[level])
        qty_str = f.qty(qty)
        if not f.ok_notional(price_str, qty_str):
            self.log(f"  nível {level}: ordem {side} pequena demais ({qty_str} @ {price_str}), pulada")
            return
        entry = {"side": side, "price": float(price_str), "qty": float(qty_str), "cid": new_cid(),
                 "status": "sending", "buy_price": buy_price, "errors": 0}
        self.st["orders"][str(level)] = entry
        self.save()     # salva ANTES de enviar: se cair a conexão, sabemos o cid
        self._send(level, entry)

    def _send(self, level, entry):
        f = self.ex.filters
        try:
            self.ex.place_limit(entry["side"], f.price(entry["price"]), f.qty(entry["qty"]), entry["cid"])
            entry["status"] = "open"
        except BinanceError as e:
            entry["errors"] += 1
            if e.code == -2010 and entry["side"] == "sell":
                avail = min(self.ex.free(f.base), self.st["base"])
                q = float(f.qty(avail))
                if q > 0 and f.ok_notional(entry["price"], q) and q < entry["qty"]:
                    entry["qty"] = q
                    self.log(f"  nível {level}: saldo menor que o previsto, ajustando venda para {q}")
                    return self._send(level, entry)
            entry["status"] = "error"
            self.log(f"  nível {level}: erro ao enviar ordem {entry['side']}: {e}")
            if entry["errors"] >= 5:
                self.log(f"  nível {level}: desistindo dessa ordem após 5 erros")
                self.st["orders"].pop(str(level), None)
        except Exception as e:   # erro de rede: fica 'sending' e é conferida no próximo ciclo
            self.log(f"  nível {level}: falha de rede ao enviar ({e}); vou conferir no próximo ciclo")

    # ------------------------------------------------------------ execuções
    def sync_orders(self):
        orders = self.st["orders"]
        try:
            open_now = self.ex.open_cids()
        except Exception as e:
            self.log(f"Falha ao consultar ordens abertas: {e}")
            return
        fills = []
        for key in list(orders.keys()):
            o = orders[key]
            level = int(key)
            if o["status"] == "open" and o["cid"] in open_now:
                continue      # ainda aberta: nada a fazer
            if o["status"] == "error":
                self._send(level, o)
                continue
            s = self.ex.order_status(o["cid"])
            if s is None:
                if o["status"] == "sending":
                    self._send(level, o)
                else:
                    self.log(f"  nível {level}: ordem sumiu da corretora, reenviando")
                    o["cid"], o["status"] = new_cid(), "sending"
                    self._send(level, o)
                continue
            if s["status"] in ("NEW", "PARTIALLY_FILLED"):
                o["status"] = "open"
            elif s["status"] == "FILLED":
                fills.append((level, o, s))
            else:     # cancelada/expirada por fora
                self.log(f"  nível {level}: ordem {s['status']} pela corretora")
                if s["executedQty"] > 0:
                    self.on_fill(level, o, s, counter=False)
                else:
                    o["cid"], o["status"] = new_cid(), "sending"
                    self._send(level, o)
        # 1º registra TODAS as execuções, depois cria as contra-ordens:
        # assim uma ordem nova nunca ocupa o lugar de outra já executada e não processada.
        counters = [self.on_fill(level, o, s, counter=False) for level, o, s in fills]
        for c in counters:
            if c:
                self.new_order(*c[:3], buy_price=c[3])

    def on_fill(self, level, o, s, counter=True):
        """Contabiliza a execução. Retorna a contra-ordem (nível, lado, qtd, preço de compra) ou None."""
        st = self.st
        q, quote = s["executedQty"], s["cummulativeQuoteQty"]
        st["orders"].pop(str(level), None)
        px = quote / q if q else o["price"]
        nxt = None
        if o["side"] == "buy":
            net_q = q * (1 - self.fee)
            st["usdt"] -= quote
            st["base"] += net_q
            st["fees"] += quote * self.fee_cost
            self.trade_log("BUY", level, px, q, quote)
            self.log(f"  COMPROU {q:g} a {px:.6g} (nível {level})")
            if level + 1 <= st["n"]:
                nxt = (level + 1, "sell", net_q, px)
        else:
            net = quote * (1 - self.fee)
            st["usdt"] += net
            st["base"] -= q
            st["fees"] += quote * self.fee_cost
            profit = 0.0
            if o.get("buy_price"):
                profit = quote * (1 - self.fee_cost) - q * o["buy_price"] * (1 + self.fee_cost)
                st["grid_profit"] += profit
                st["cycles"] += 1
            self.trade_log("SELL", level, px, q, quote, f"lucro do ciclo {profit:+.4f}")
            self.log(f"  VENDEU {q:g} a {px:.6g} (nível {level})  lucro do ciclo ${profit:+.4f}")
            if level - 1 >= 0:
                nxt = (level - 1, "buy", st["per"] / st["levels"][level - 1], None)
        if counter and nxt:
            self.new_order(*nxt[:3], buy_price=nxt[3])
            return None
        return nxt

    def liquidate(self, price, reason):
        st, f = self.st, self.ex.filters
        for key, o in list(st["orders"].items()):
            try:
                if o["status"] in ("open", "sending"):
                    self.ex.cancel(o["cid"])
                s = self.ex.order_status(o["cid"])
                if s and s["executedQty"] > 0:
                    self.on_fill(int(key), o, s, counter=False)
            except Exception as e:
                self.log(f"  aviso ao cancelar nível {key}: {e}")
        st["orders"] = {}
        qty = min(st["base"], self.ex.free(f.base))
        qty_str = f.qty(qty)
        if f.ok_notional(price, qty_str):
            sold, net = self.ex.market_sell(qty_str)
            st["base"] -= sold
            st["usdt"] += net
            st["fees"] += net * self.fee_cost
            self.trade_log("SELL", "mercado", price, sold, net, reason)
        st["grid_active"] = False
        self.log(f"Posição zerada ({reason}). Patrimônio: ${self.equity(price):.2f}")

    def report(self, price):
        st = self.st
        eq = self.equity(price)
        new = not os.path.exists(self.equity_path)
        with open(self.equity_path, "a", newline="", encoding="utf-8") as f:
            if new:
                f.write("quando,patrimonio,preco\n")
            ts = datetime.datetime.fromtimestamp(self.ex.now()).isoformat(timespec="seconds")
            f.write(f"{ts},{eq:.4f},{price:.8g}\n")
        pnl = eq - st["capital"]
        self.log(f"RESUMO {self.symbol} preço {price:.6g} | patrimônio ${eq:.2f} ({pnl:+.2f} / {pnl / st['capital'] * 100:+.2f}%) | "
                 f"ciclos {st['cycles']} lucro grid ${st['grid_profit']:.2f} | taxas ${st['fees']:.2f} | "
                 f"ordens abertas {len(st['orders'])} | faixa {st['lo']:.6g}–{st['hi']:.6g}")


# ======================================================================= main
def active_state_symbol(mode):
    """Se já existe um grid ativo neste modo, continua nele (nunca abandona ordens abertas)."""
    d = os.path.join(HERE, "estado")
    if not os.path.isdir(d):
        return None
    for name in sorted(os.listdir(d)):
        if name.startswith(mode + "_") and name.endswith(".json"):
            try:
                with open(os.path.join(d, name), encoding="utf-8") as f:
                    st = json.load(f)
            except (OSError, ValueError):
                continue
            if st.get("grid_active") and not st.get("stopped"):
                return st["symbol"]
    return None


def pick_auto_symbol(mode):
    """Escolhe a melhor moeda apta agora. Se não houver, ESPERA 1h e roda o screener de novo."""
    import subprocess
    sym = active_state_symbol(mode)
    if sym:
        print(f"Retomando grid ativo em {sym}.", flush=True)
        return sym
    while True:
        print("Rodando o screener nas 100 moedas de maior volume...", flush=True)
        try:
            subprocess.run([sys.executable, os.path.join(HERE, "screener.py")],
                           check=True, timeout=600, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception as e:
            print(f"Screener falhou ({e}); tento de novo em 1h.", flush=True)
        path = os.path.join(HERE, "resultados", "screener.csv")
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
            ok = [r for r in rows if r["can_start_now"] == "True" and r["hit_max_dd"] == "False"]
            if ok:
                ok.sort(key=lambda r: float(r["grid_ret_pct"]), reverse=True)
                print(f"Moeda escolhida pelo screener: {ok[0]['symbol']} (backtest {ok[0]['grid_ret_pct']}%)", flush=True)
                return ok[0]["symbol"]
        print("Nenhuma moeda apta agora (mercado em queda). Nova checagem em 1 hora.", flush=True)
        if os.path.exists(STOP_FILE):
            sys.exit("Arquivo STOP encontrado; encerrando sem operar.")
        time.sleep(3600)


def preflight_live(api, cfg, mode):
    api.sync_time()
    if mode == "live":
        r = api.api_restrictions()
        if r.get("enableWithdrawals"):
            sys.exit("RECUSADO: sua chave de API permite SAQUE. Crie uma chave sem permissão de saque.")
        if not r.get("enableSpotAndMarginTrading"):
            sys.exit("A chave não tem permissão de Spot Trading. Ative 'Enable Spot & Margin Trading'.")
        if not r.get("ipRestrict"):
            print("AVISO: a chave não está restrita por IP. Recomendo restringir ao IP da sua VPS.")
    usdt = next((float(b["free"]) for b in api.account()["balances"] if b["asset"] == "USDT"), 0.0)
    if usdt < cfg["capital_usdt"]:
        sys.exit(f"Saldo livre de USDT ({usdt:.2f}) menor que capital_usdt ({cfg['capital_usdt']}).")
    print(f"Saldo livre USDT: {usdt:.2f}. O robô vai usar no máximo {cfg['capital_usdt']}.")


def active_symbols(mode):
    d = os.path.join(HERE, "estado")
    out = []
    if os.path.isdir(d):
        for name in sorted(os.listdir(d)):
            if name.startswith(mode + "_") and name.endswith(".json"):
                try:
                    with open(os.path.join(d, name), encoding="utf-8") as f:
                        st = json.load(f)
                except (OSError, ValueError):
                    continue
                if st.get("grid_active") and not st.get("stopped"):
                    out.append(st["symbol"])
    return out


def _screener_pick(claimed, cfg=None):
    """Roda o screener e escolhe a melhor moeda apta. Devolve (símbolo ou None, resumo da decisão)
    e grava o resumo em estado/selector.json para o painel mostrar o motivo exato."""
    info = {"ts": time.time(), "screener_ok": True, "total": 0, "trend_ok": 0, "dropped_max_dd": [],
            "dropped_claimed": [], "candidates": [], "chosen": None, "next_check": None}
    try:
        subprocess.run([sys.executable, os.path.join(HERE, "screener.py")], check=True, timeout=600,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as e:
        info["screener_ok"] = False
        print(f"Screener falhou ({e}).", flush=True)
    path = os.path.join(HERE, "resultados", "screener.csv")
    rows = []
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
    info["total"] = len(rows)
    apt = [r for r in rows if r["can_start_now"] == "True"]
    info["trend_ok"] = len(apt)
    info["dropped_max_dd"] = [r["symbol"] for r in apt if r["hit_max_dd"] == "True"]
    info["dropped_claimed"] = [r["symbol"] for r in apt if r["hit_max_dd"] == "False" and r["symbol"] in claimed]
    ok = [r for r in apt if r["hit_max_dd"] == "False" and r["symbol"] not in claimed]
    ok.sort(key=lambda r: float(r["grid_ret_pct"]), reverse=True)
    info["allow_dd"] = bool(cfg and cfg.get("selector_allow_dd"))
    info["fallback_dd"] = False
    if not ok and info["allow_dd"]:
        # modo flexível: sem candidata limpa, aceita moedas que bateram a perda máxima no backtest.
        # Só moedas líquidas (volume 24h >= US$ 20 mi), das mais "de vai e volta" (menor tendência) para as demais.
        # Ainda exige o filtro de tendência de agora. (A queda máxima não serve de critério: todas batem o teto de 15%.)
        ok = [r for r in apt if r["hit_max_dd"] == "True" and r["symbol"] not in claimed
              and float(r.get("volume_24h_musd") or 0) >= 20]
        ok.sort(key=lambda r: (float(r["choppiness_er14d"]), -float(r["volume_24h_musd"])))
        info["fallback_dd"] = bool(ok)
    info["news_mode"] = int(cfg.get("news_mode", 0)) if cfg else 0
    info["dropped_news"] = []
    if ok and info["news_mode"] >= 1:
        try:
            import news
            try:
                with open(os.path.join(HERE, "resultados", "coin_names.json"), encoding="utf-8") as f:
                    raw = json.load(f).get("names", {})
            except (OSError, ValueError, AttributeError):
                raw = {}
            names = {r["symbol"]: raw.get(r["symbol"][:-4]) for r in ok}
            rev = news.review([r["symbol"] for r in ok[:10]], cfg, names, log=lambda m: print(m, flush=True))
            if info["news_mode"] >= 2:
                info["dropped_news"] = [r["symbol"] for r in ok if rev.get(r["symbol"], {}).get("blocked")]
                ok = [r for r in ok if r["symbol"] not in info["dropped_news"]]
        except Exception as e:
            print(f"Notícias falhou ({e}); seguindo sem o filtro.", flush=True)
    info["candidates"] = [r["symbol"] for r in ok]
    info["chosen"] = ok[0]["symbol"] if ok else None
    if not ok:
        info["next_check"] = time.time() + 3600
    try:
        os.makedirs(os.path.join(HERE, "estado"), exist_ok=True)
        tmp = os.path.join(HERE, "estado", "selector.json.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(info, f, ensure_ascii=False)
        os.replace(tmp, os.path.join(HERE, "estado", "selector.json"))
    except OSError:
        pass
    return info["chosen"], info


def selector_summary(info):
    txt = (f"Seleção: {info['total']} moedas analisadas | {info['trend_ok']} passaram no filtro de tendência")
    if info["dropped_max_dd"]:
        txt += f" | {len(info['dropped_max_dd'])} descartadas por terem atingido a perda máxima no backtest"
    if info["dropped_claimed"]:
        txt += f" | {len(info['dropped_claimed'])} já em uso"
    if info.get("dropped_news"):
        txt += f" | {len(info['dropped_news'])} vetadas por notícias ({', '.join(x[:-4] for x in info['dropped_news'][:5])})"
    txt += f" | candidatas: {len(info['candidates'])}" + (" (modo flexível: moedas que bateram a perda máxima no backtest)" if info.get("fallback_dd") else "")
    return txt


def write_slots(mode, symbols):
    """Publica quais moedas os slots estão operando agora. O painel usa isso para não contar estados antigos."""
    try:
        os.makedirs(os.path.join(HERE, "estado"), exist_ok=True)
        tmp = os.path.join(HERE, "estado", "slots.json.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"mode": mode, "ts": time.time(), "symbols": sorted(symbols)}, f)
        os.replace(tmp, os.path.join(HERE, "estado", "slots.json"))
    except OSError:
        pass


def run_from_settings():
    """Roda todas as moedas de bot_settings.json em um único processo."""
    cfg = load_config()
    s = settings.load()
    mode, slots = s["mode"], s["slots"]
    total = sum(x["capital"] for x in slots)

    def say(msg):
        print(f"[{datetime.datetime.now():%d/%m %H:%M:%S}] {msg}", flush=True)

    if mode == "live" and not s.get("live_confirmed"):
        say("Modo live não foi confirmado no painel. Nada será operado. Confirme em Operação > Salvar.")
        return
    public = BinanceAPI(PUBLIC_DATA_URL)
    api = None
    if mode in ("testnet", "live"):
        key, secret = settings.get_keys(mode)
        if not key or not secret:
            say(f"Chaves de API do modo {mode} não cadastradas. Cadastre em Operação > Chaves de API.")
            return
        api = BinanceAPI(TESTNET_URL if mode == "testnet" else LIVE_URL, key, secret)
        if not active_symbols(mode):
            while True:
                try:
                    preflight_live(api, dict(cfg, capital_usdt=total), mode)
                    break
                except SystemExit as e:
                    say(f"{e} Nova tentativa em 10 min (ou ajuste no painel e reinicie).")
                    time.sleep(600)
                except Exception as e:
                    say(f"Falha ao validar a conta: {e}. Nova tentativa em 1 min.")
                    time.sleep(60)

    def make_bot(symbol, capital):
        c = dict(cfg, capital_usdt=capital)
        ex = LiveExchange(api, symbol, c) if api else PaperExchange(public, symbol, c, capital)
        b = GridBot(ex, c, mode, symbol)
        if mode != "replay":
            b.fit_capital(capital)
        return b

    explicit = {x["symbol"] for x in slots if x["symbol"] != "auto"}
    claimed = set(explicit)
    resume = [sym for sym in active_symbols(mode) if sym not in explicit]
    runners = []
    for sl in slots:
        r = {"slot": sl, "bot": None, "next_try": 0.0, "thread": None, "result": None, "dead": False,
             "fixed": sl["symbol"] != "auto"}
        if sl["symbol"] == "auto" and resume:
            sym = resume.pop(0)
            claimed.add(sym)
            sl = dict(sl, symbol=sym)
        if sl["symbol"] != "auto":
            r["slot"] = sl
        runners.append(r)

    say(f"Iniciando [{mode}] com {len(runners)} moeda(s), capital total ${total:.2f}: "
        + ", ".join(f"{r['slot']['symbol']} ${r['slot']['capital']:.0f}" for r in runners))
    resolving = {"busy": False}

    def resolve(r):
        sym, info = _screener_pick(set(claimed), cfg)
        r["info"] = info
        r["result"] = sym or ""
        resolving["busy"] = False

    pdir = os.path.join(HERE, "estado")
    os.makedirs(pdir, exist_ok=True)
    pcsv = os.path.join(pdir, f"portfolio-{mode}.csv")
    pjson = os.path.join(pdir, f"portfolio-{mode}.json")

    def snapshot():
        """Registra a carteira inteira (moedas + caixa), mesmo quando nenhuma moeda está operando."""
        eq = cap = 0.0
        active = []
        for r in runners:
            c = r["slot"]["capital"]
            b = r["bot"]
            if b is None or r["dead"]:
                eq += c
                cap += c
                continue
            st = b.st
            eq += st["usdt"] + st["base"] * (st.get("last_price") or 0.0)
            cap += st["capital"]
            if st["grid_active"]:
                active.append(st["symbol"])
        status = "Operando: " + ", ".join(active) if active else "Em caixa, aguardando entrada"
        ts = datetime.datetime.now().isoformat(timespec="seconds")
        new = not os.path.exists(pcsv)
        with open(pcsv, "a", encoding="utf-8") as f:
            if new:
                f.write("quando,patrimonio,capital\n")
            f.write(f"{ts},{eq:.4f},{cap:.4f}\n")
        with open(pjson + ".tmp", "w", encoding="utf-8") as f:
            json.dump({"ts": time.time(), "equity": eq, "capital": cap, "status": status,
                       "active": active, "mode": mode}, f, ensure_ascii=False)
        os.replace(pjson + ".tmp", pjson)

    snapshot()
    last_snap = time.time()

    try:
        while True:
            now = time.time()
            stop_requested = os.path.exists(STOP_FILE)
            alive = False
            for r in runners:
                if r["dead"]:
                    continue
                b = r["bot"]
                if b is None:
                    if stop_requested:
                        r["dead"] = True
                        continue
                    alive = True
                    sym = r["slot"]["symbol"]
                    if sym != "auto":
                        if now >= r["next_try"]:
                            try:
                                r["bot"] = make_bot(sym, r["slot"]["capital"])
                            except Exception as e:
                                say(f"{sym}: não consegui iniciar ({e}); nova tentativa em 1 min")
                                r["next_try"] = now + 60
                    elif r["result"] is not None:
                        pick, r["result"] = r["result"], None
                        if pick and pick not in claimed:
                            claimed.add(pick)
                            try:
                                r["bot"] = make_bot(pick, r["slot"]["capital"])
                                r["slot"] = dict(r["slot"], symbol=pick)
                            except Exception as e:
                                claimed.discard(pick)
                                say(f"{pick}: não consegui iniciar ({e})")
                                r["next_try"] = now + 300
                        else:
                            info = r.get("info")
                            say((selector_summary(info) + ". " if info else "") + "Nova checagem em 1 hora.")
                            r["next_try"] = now + 3600
                    elif now >= r["next_try"] and not resolving["busy"] and not (r["thread"] and r["thread"].is_alive()):
                        resolving["busy"] = True
                        say("Procurando moeda apta (screener nas 100 de maior volume)...")
                        r["thread"] = threading.Thread(target=resolve, args=(r,), daemon=True)
                        r["thread"].start()
                    continue
                try:
                    if b.step():
                        alive = True
                except Exception as e:
                    b.log(f"Erro no ciclo (vou tentar de novo): {e}")
                    alive = True
                # moeda (fixa ou escolhida pelo auto) esperando o filtro por tempo demais e sem posição: troca por uma apta
                mw = cfg.get("max_wait_hours", 0)
                st = b.st
                if (mw and not st["grid_active"] and not st["stopped"] and st.get("idle_since")
                        and now - st["idle_since"] >= mw * 3600
                        and st["base"] * (st.get("last_price") or 0) < 5):
                    say(f"{b.symbol}: {mw}h sem poder operar ({st.get('wait_reason') or 'filtro'}). "
                        "Trocando por uma moeda apta do screener (esta moeda fica fora até reiniciar).")
                    st["stopped"], st["stop_reason"] = True, "trocada após espera longa"
                    b.save()
                    r["bot"], r["fixed"], r["next_try"] = None, False, 0.0
                    r["slot"] = dict(r["slot"], symbol="auto")
            write_slots(mode, [r["bot"].symbol for r in runners if r["bot"] is not None and not r["dead"]])
            if now - last_snap >= max(cfg["report_every_minutes"], 1) * 60:
                snapshot()
                last_snap = now
            if not alive:
                snapshot()
                say("Todos os robôs estão parados.")
                return
            time.sleep(cfg["poll_seconds"])
    except KeyboardInterrupt:
        for r in runners:
            if r["bot"]:
                r["bot"].log("Interrompido (Ctrl+C). Ordens abertas continuam na corretora.")
                r["bot"].save()


def main():
    ap = argparse.ArgumentParser(description="Robô de grid para Binance Spot")
    ap.add_argument("--mode", choices=["replay", "paper", "testnet", "live"], default="paper")
    ap.add_argument("--symbol", default="auto", help="ex.: SOLUSDT, ou 'auto' (melhor do screener)")
    ap.add_argument("--capital", type=float, help="sobrepõe capital_usdt do config.json")
    ap.add_argument("--confirm-live", action="store_true", help="obrigatório no modo live")
    ap.add_argument("--from-settings", action="store_true",
                    help="usa bot_settings.json (modo, moedas e capital definidos no painel)")
    ap.add_argument("--status", action="store_true", help="só mostra o estado salvo e sai")
    args = ap.parse_args()
    if args.from_settings:
        return run_from_settings()
    cfg = load_config()
    if args.capital:
        cfg["capital_usdt"] = args.capital
    if args.symbol == "auto":
        symbol = active_state_symbol(args.mode) if args.status else pick_auto_symbol(args.mode)
        if not symbol:
            sys.exit("Sem grid ativo neste modo.")
    else:
        symbol = args.symbol.upper()

    if args.status:
        p = os.path.join(HERE, "estado", f"{args.mode}_{symbol}.json")
        if not os.path.exists(p):
            sys.exit("Sem estado salvo para esse modo/moeda.")
        st = json.load(open(p, encoding="utf-8"))
        price = BinanceAPI(PUBLIC_DATA_URL).price(symbol)
        eq = st["usdt"] + st["base"] * price
        print(f"{symbol} [{args.mode}] patrimônio ${eq:.2f} ({eq - st['capital']:+.2f}) | ciclos {st['cycles']} | "
              f"lucro grid ${st['grid_profit']:.2f} | taxas ${st['fees']:.2f} | grid ativo: {st['grid_active']} | "
              f"parado: {st['stopped']} {st['stop_reason'] or ''}")
        return

    public = BinanceAPI(PUBLIC_DATA_URL)
    if args.mode == "replay":
        candles = public.klines(symbol, cfg["kline_interval"], 1000)
        ex = ReplayExchange(public, symbol, cfg, cfg["capital_usdt"], candles, start_index=200)
        bot = GridBot(ex, cfg, "replay", symbol, quiet=True)
        try:
            while True:
                bot.step()
        except StopIteration:
            pass
        price = candles[-1][4]
        bot.report(price)
        hold = (candles[-1][4] / candles[200][1] - 1) * 100
        eq = bot.equity(price)
        print(f"\nReplay {symbol}: {(len(candles) - 200) / 24:.1f} dias | robô {eq - cfg['capital_usdt']:+.2f} USDT "
              f"({(eq / cfg['capital_usdt'] - 1) * 100:+.2f}%) | só segurar {hold:+.2f}% | ciclos {bot.st['cycles']} | "
              f"grids {bot.st['grids_built']} | stops {bot.st['stoplosses']} | parado: {bot.st['stop_reason'] or 'não'}")
        print(f"Log: {bot.log_path}\nOperações: {bot.trades_path}")
        return

    if args.mode == "paper":
        ex = PaperExchange(public, symbol, cfg, cfg["capital_usdt"])
    else:
        if args.mode == "live" and not args.confirm_live:
            sys.exit("Modo live usa DINHEIRO REAL. Rode de novo com --confirm-live se tiver certeza.")
        prefix = "BINANCE_TESTNET" if args.mode == "testnet" else "BINANCE"
        key, secret = os.environ.get(f"{prefix}_API_KEY"), os.environ.get(f"{prefix}_API_SECRET")
        if not key or not secret:
            sys.exit(f"Defina as variáveis de ambiente {prefix}_API_KEY e {prefix}_API_SECRET.")
        api = BinanceAPI(TESTNET_URL if args.mode == "testnet" else LIVE_URL, key, secret)
        state_exists = os.path.exists(os.path.join(HERE, "estado", f"{args.mode}_{symbol}.json"))
        if not state_exists:
            preflight_live(api, cfg, args.mode)
        ex = LiveExchange(api, symbol, cfg)

    bot = GridBot(ex, cfg, args.mode, symbol)
    bot.log(f"Iniciando robô [{args.mode}] em {symbol} com capital ${bot.st['capital']:.2f}. "
            f"Para parar com segurança: crie o arquivo STOP nesta pasta.")
    while True:
        try:
            if not bot.step():
                bot.log(f"Robô parado ({bot.st['stop_reason']}).")
                break
        except KeyboardInterrupt:
            bot.log("Interrompido (Ctrl+C). Ordens abertas continuam na corretora; rode de novo para retomar.")
            bot.save()
            break
        except Exception as e:
            bot.log(f"Erro no ciclo (vou tentar de novo): {e}")
        time.sleep(cfg["poll_seconds"])


if __name__ == "__main__":
    main()
