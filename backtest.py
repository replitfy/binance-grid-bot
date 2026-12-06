"""Planejamento de grid + simulador de backtest (spot, só compra/venda, sem alavancagem).

Uso:
    python backtest.py SOLUSDT            # backtest dos últimos ~41 dias (velas de 1h)
    python backtest.py SOLUSDT --days 30
"""
import sys as _sys
for _s in (_sys.stdout, _sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")
    except Exception:
        pass
import argparse
import datetime
import json
import math
import os

HERE = os.path.dirname(os.path.abspath(__file__))


LOCAL_CONFIG = os.path.join(HERE, "config.local.json")


def load_base_config():
    with open(os.path.join(HERE, "config.json"), encoding="utf-8") as f:
        return json.load(f)


def load_config(path=None):
    """config.json (padrões do repositório) + config.local.json (o que você mudou no painel).
    O arquivo local não vai para o git, então `git pull` nunca conflita com os seus valores."""
    if path:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    cfg = load_base_config()
    try:
        with open(LOCAL_CONFIG, encoding="utf-8") as f:
            cfg.update(json.load(f))
    except (OSError, ValueError):
        pass
    return cfg


# ------------------------------------------------------------ planejamento
def geometric_levels(lo, hi, n):
    """n intervalos => n+1 níveis espaçados em porcentagem igual."""
    r = (hi / lo) ** (1.0 / n)
    return [lo * r ** i for i in range(n + 1)]


def plan_grid(lookback_candles, price, cfg, capital):
    """Escolhe faixa [lo, hi] e número de intervalos a partir das velas recentes."""
    lo = min(c[3] for c in lookback_candles)
    hi = max(c[2] for c in lookback_candles)
    lo, hi = min(lo, price), max(hi, price)
    min_w = cfg["min_range_pct"] / 100
    max_w = cfg["max_range_pct"] / 100
    width = hi / lo - 1
    if width < min_w or width > max_w:
        w = min_w if width < min_w else max_w
        lo, hi = price / math.sqrt(1 + w), price * math.sqrt(1 + w)

    fee = cfg["fee_rate"]
    min_step = 2 * fee + 0.002           # cada ciclo precisa pagar 2 taxas e ainda sobrar
    target = cfg["grid_step_pct"] / 100
    n = round(math.log(hi / lo) / math.log(1 + target))
    max_by_capital = int(capital * 0.97 // cfg["min_order_usdt"])
    n = max(cfg["min_levels"], min(n, cfg["max_levels"], max_by_capital))
    while n > 2 and (hi / lo) ** (1 / n) - 1 < min_step:
        n -= 1
    return lo, hi, n


def ema(values, period):
    k = 2 / (period + 1)
    e = values[0]
    for v in values[1:]:
        e = v * k + e * (1 - k)
    return e


def trend_reason(history, price, cfg):
    """(liberado?, motivo em português). Filtro: preço acima da EMA e sem despencar nas últimas 24h."""
    if not cfg.get("trend_filter", True):
        return True, ""
    closes = [c[4] for c in history]
    period = cfg["trend_ema_hours"]
    if len(closes) < period:
        return False, "histórico insuficiente para calcular a média"
    why = []
    e = ema(closes[-period * 3:], period)
    if price < e:
        why.append(f"preço {price:.6g} abaixo da média de {period}h ({e:.6g})")
    ref = closes[-24]
    if price < ref * (1 - cfg["max_drop_24h_pct"] / 100):
        why.append(f"queda de {(1 - price / ref) * 100:.1f}% em 24h (limite {cfg['max_drop_24h_pct']}%)")
    return (not why), "; ".join(why)


def trend_ok(history, price, cfg):
    """Filtro de tendência: só monta grid se o preço não estiver em queda."""
    return trend_reason(history, price, cfg)[0]


def size_for_loss(lo, hi, n, price, cfg, budget_usdt, equity, min_order):
    """Tamanho por ordem para que a perda no PIOR caminho caiba no orçamento.

    Pior caminho: todas as compras abaixo do preço executam, nenhuma venda acima executa e a posição
    inteira sai a mercado no stop (lo * (1 - stop_loss)), com 1% de derrapagem extra e as taxas de
    entrada e saída. Reduz o número de níveis até caber; devolve (n, per) ou None se nem min_levels cabem.
    """
    fee = cfg["fee_rate"] * (0.75 if cfg.get("fee_paid_in_bnb") else 1)
    stop = lo * (1 - cfg["stop_loss_pct"] / 100) * 0.99
    while n >= cfg["min_levels"]:
        L = geometric_levels(lo, hi, n)
        k = min(range(n + 1), key=lambda i: abs(L[i] - price))
        u = 0.0                                   # perda no pior caminho por 1 USDT de "per"
        for i in range(k + 1, n + 1):            # moeda comprada agora a mercado (cobre as vendas)
            q = 1.0 / L[i - 1]
            u += q * (price - stop) + fee * q * price + fee * q * stop
        for i in range(k):                        # compras abaixo, todas executadas
            q = 1.0 / L[i]
            u += q * (L[i] - stop) + fee * q * L[i] + fee * q * stop
        per = min(budget_usdt / u if u > 0 else float("inf"), equity * 0.98 / n)   # nunca acima do padrão
        if per >= min_order:
            return n, per
        n -= 1
    return None


# --------------------------------------------------------------- simulador
class GridSim:
    def __init__(self, cfg, capital):
        self.fee = 0.0 if cfg.get("fee_paid_in_bnb") else cfg["fee_rate"]
        self.fee_cost_rate = cfg["fee_rate"] * (0.75 if cfg.get("fee_paid_in_bnb") else 1)
        self.usdt = capital
        self.base = 0.0
        self.fees = 0.0
        self.cycles = 0
        self.grid_profit = 0.0
        self.active = False

    def setup(self, price, lo, hi, n, per=None):
        self.lo, self.hi, self.n = lo, hi, n
        self.levels = L = geometric_levels(lo, hi, n)
        budget = self.usdt + self.base * price
        self.per = per if per else budget * 0.98 / n
        k = min(range(n + 1), key=lambda i: abs(L[i] - price))
        self.orders = [None] * (n + 1)
        base_needed = 0.0
        for i in range(n + 1):
            if i < k:
                self.orders[i] = ("buy", self.per / L[i], None)
            elif i > k:
                q = self.per / L[i - 1]
                self.orders[i] = ("sell", q, L[i - 1])
                base_needed += q
        diff = base_needed - self.base
        if diff > 0:                       # compra a mercado o que falta para as vendas
            gross = diff / (1 - self.fee)
            cost = gross * price
            self.usdt -= cost
            self.base += diff
            self.fees += cost * self.fee_cost_rate
        elif diff < 0:                     # sobrou moeda de grid anterior: vende
            self._market_sell(-diff, price)
        self.active = True

    def _market_sell(self, qty, price):
        proceeds = qty * price
        self.usdt += proceeds * (1 - self.fee)
        self.base -= qty
        self.fees += proceeds * self.fee_cost_rate

    def liquidate(self, price):
        if self.base > 0:
            self._market_sell(self.base, price)
        self.base = 0.0
        self.active = False

    def equity(self, price):
        return self.usdt + self.base * price

    def on_candle(self, o, h, l, c):
        path = [o, l, h, c] if c >= o else [o, h, l, c]
        for a, b in zip(path, path[1:]):
            if b < a:
                self._move_down(a, b)
            elif b > a:
                self._move_up(a, b)

    def _move_down(self, a, b):
        L = self.levels
        for i in range(self.n, -1, -1):
            o = self.orders[i]
            if o and o[0] == "buy" and b <= L[i] <= a:
                q = o[1]
                cost = q * L[i]
                self.usdt -= cost
                net = q * (1 - self.fee)
                self.base += net
                self.fees += cost * self.fee_cost_rate
                self.orders[i] = None
                if i + 1 <= self.n and self.orders[i + 1] is None:
                    self.orders[i + 1] = ("sell", net, L[i])

    def _move_up(self, a, b):
        L = self.levels
        for i in range(self.n + 1):
            o = self.orders[i]
            if o and o[0] == "sell" and a <= L[i] <= b:
                q, buy_price = o[1], o[2]
                proceeds = q * L[i]
                self.usdt += proceeds * (1 - self.fee)
                self.base -= q
                self.fees += proceeds * self.fee_cost_rate
                self.cycles += 1
                self.grid_profit += proceeds * (1 - self.fee_cost_rate) - q * buy_price * (1 + self.fee_cost_rate)
                self.orders[i] = None
                if i - 1 >= 0 and self.orders[i - 1] is None:
                    self.orders[i - 1] = ("buy", self.per / L[i - 1], None)


# ------------------------------------------------------- backtest completo
def run_backtest(candles, cfg, capital=None):
    """Roda o grid com as mesmas regras do robô: recentrar, stop-loss, pausa e drawdown máximo."""
    capital = capital or cfg["capital_usdt"]
    lb = max(cfg["range_lookback_hours"], cfg.get("trend_ema_hours", 0), 24)
    if len(candles) <= lb + 24:
        raise ValueError("velas insuficientes")
    sim = GridSim(cfg, capital)
    curve, events = [], []
    out_since = None
    paused_until = None
    stopped = False
    resets = stoplosses = 0
    cash_hours = 0
    sl = cfg["stop_loss_pct"] / 100
    max_dd = cfg["max_drawdown_pct"] / 100
    peak = capital
    worst_dd = 0.0

    for i in range(lb, len(candles)):
        t, o, h, l, c, _ = candles[i]
        if (not stopped and not sim.active and (paused_until is None or i >= paused_until)
                and trend_ok(candles[:i], o, cfg)):
            lo, hi, n = plan_grid(candles[i - cfg["range_lookback_hours"]:i], o, cfg, sim.equity(o))
            per = None
            if cfg.get("loss_budget_pct"):
                eq0 = sim.equity(o)
                res = size_for_loss(lo, hi, n, o, cfg, eq0 * cfg["loss_budget_pct"] / 100,
                                    eq0, cfg["min_order_usdt"])
                if res is None:                  # orçamento não comporta um grid viável: fica em caixa
                    res = (None, None)
                n, per = res
            if n:
                sim.setup(o, lo, hi, n, per)
                resets += 1
                out_since = None
                paused_until = None
        if sim.active:
            sim.on_candle(o, h, l, c)
            eq = sim.equity(c)
            if eq < capital * (1 - max_dd):
                sim.liquidate(c)
                stopped = True
                events.append((t, "PARADA: drawdown máximo"))
            elif c < sim.lo * (1 - sl):
                sim.liquidate(c)
                stoplosses += 1
                paused_until = i + cfg["pause_after_stop_hours"]
                events.append((t, "stop-loss"))
            elif c > sim.hi:
                out_since = i if out_since is None else out_since
                if i - out_since >= cfg["out_of_range_hours"]:
                    sim.liquidate(c)   # tudo já está em USDT; só recentra
                    events.append((t, "recentrado acima"))
            else:
                out_since = None
        if not sim.active:
            cash_hours += 1
        eq = sim.equity(c)
        peak = max(peak, eq)
        worst_dd = max(worst_dd, 1 - eq / peak)
        curve.append((t, eq))

    first_price = candles[lb][1]
    last_price = candles[-1][4]
    mid = len(curve) // 2
    final = curve[-1][1]
    return {
        "capital": capital,
        "final_equity": final,
        "return_pct": (final / capital - 1) * 100,
        "ret_first_half_pct": (curve[mid][1] / capital - 1) * 100,
        "ret_second_half_pct": (final / curve[mid][1] - 1) * 100,
        "hold_return_pct": (last_price / first_price - 1) * 100,
        "max_drawdown_pct": worst_dd * 100,
        "cycles": sim.cycles,
        "grid_profit": sim.grid_profit,
        "fees": sim.fees,
        "resets": resets,
        "stoplosses": stoplosses,
        "stopped": stopped,
        "days": len(curve) / 24,
        "cash_pct": cash_hours / max(len(curve), 1) * 100,
        "events": events,
        "curve": curve,
    }


def main():
    from binance_api import BinanceAPI, PUBLIC_DATA_URL
    ap = argparse.ArgumentParser()
    ap.add_argument("symbol")
    ap.add_argument("--days", type=int, default=None, help="dias de teste (máx ~38 com 1000 velas)")
    ap.add_argument("--capital", type=float, default=None)
    args = ap.parse_args()
    cfg = load_config()
    api = BinanceAPI(PUBLIC_DATA_URL)
    candles = api.klines(args.symbol.upper(), cfg["kline_interval"], 1000)
    if args.days:
        candles = candles[-(args.days * 24 + max(cfg["range_lookback_hours"], cfg.get("trend_ema_hours", 0))):]
    r = run_backtest(candles, cfg, args.capital)
    print(f"\nBacktest {args.symbol.upper()}  ({r['days']:.1f} dias, capital ${r['capital']:.2f})")
    print(f"  Resultado do grid ......... {r['return_pct']:+.2f}%  (${r['final_equity'] - r['capital']:+.2f})")
    print(f"  Se só tivesse comprado .... {r['hold_return_pct']:+.2f}%")
    print(f"  1ª metade / 2ª metade ..... {r['ret_first_half_pct']:+.2f}% / {r['ret_second_half_pct']:+.2f}%")
    print(f"  Pior queda (drawdown) ..... {r['max_drawdown_pct']:.2f}%")
    print(f"  Ciclos compra→venda ....... {r['cycles']}  (lucro dos ciclos ${r['grid_profit']:.2f})")
    print(f"  Taxas pagas ............... ${r['fees']:.2f}")
    print(f"  Grids montados / stops .... {r['resets']} / {r['stoplosses']}" + ("  ** PAROU por drawdown **" if r["stopped"] else ""))
    for t, e in r["events"][:20]:
        print("   ", datetime.datetime.fromtimestamp(t / 1000, datetime.timezone.utc).strftime("%d/%m %H:%M"), e)


if __name__ == "__main__":
    main()
