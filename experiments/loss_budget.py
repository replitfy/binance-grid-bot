"""Experimento offline: orçamento de perda por grid (loss_budget_pct) vs. padrão.
Uso: python experiments/loss_budget.py   (grava resultados/loss_budget.csv)
Limitações: ~38 dias de candles, um único período, escolha de moedas com viés, fills otimistas."""
import os, sys, statistics as st, csv
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from backtest import HERE, load_config, run_backtest
from binance_api import PUBLIC_DATA_URL, BinanceAPI
from screener import top_usdt_symbols

cfg0 = load_config(); api = BinanceAPI(PUBLIC_DATA_URL)
syms = top_usdt_symbols(api, cfg0, cfg0["top_n"])
data = {}
for s, _ in syms:
    try: data[s] = api.klines(s, cfg0["kline_interval"], 1000)
    except Exception: pass
rows = []
for b in (0, 1, 2, 3, 5):
    cfg = dict(cfg0, loss_budget_pct=b); res = []
    for s, c in data.items():
        try: res.append(run_backtest(c, cfg))
        except Exception: pass
    g = [r["return_pct"] for r in res]
    row = dict(budget=b, n=len(g), mean=round(st.mean(g), 2), median=round(st.median(g), 2),
               worst=round(min(g), 2), positive=sum(x > 0 for x in g),
               cash=round(st.mean(r.get("cash_pct", 0) for r in res), 1),
               cycles=sum(r.get("cycles", 0) for r in res),
               maxdd=round(st.mean(r["max_drawdown_pct"] for r in res), 2))
    rows.append(row); print(row)
os.makedirs(os.path.join(HERE, "resultados"), exist_ok=True)
with open(os.path.join(HERE, "resultados", "loss_budget.csv"), "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=rows[0].keys()); w.writeheader(); w.writerows(rows)
