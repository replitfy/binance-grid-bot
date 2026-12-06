"""Screener: pega as 100 moedas com maior volume (pares USDT) na Binance,
roda o backtest do grid em cada uma e ranqueia as melhores candidatas.

Uso:
    python screener.py            # gera resultados/screener.csv e mostra o top 15
    python screener.py --top 50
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
import os
import sys
import time

from backtest import HERE, load_config, run_backtest, trend_ok
from binance_api import PUBLIC_DATA_URL, BinanceAPI


def top_usdt_symbols(api, cfg, n):
    info = api.exchange_info()
    tradable = {s["symbol"] for s in info["symbols"]
                if s["quoteAsset"] == "USDT" and s["status"] == "TRADING"
                and s.get("isSpotTradingAllowed")
                and s["baseAsset"] not in cfg["exclude_bases"]
                and s["baseAsset"] not in cfg.get("exclude_stock_tokens", [])}
    tickers = [t for t in api.ticker_24h() if t["symbol"] in tradable]
    tickers.sort(key=lambda t: float(t["quoteVolume"]), reverse=True)
    return [(t["symbol"], float(t["quoteVolume"])) for t in tickers[:n]]


def efficiency_ratio(closes):
    """0 = vai e volta (bom para grid); 1 = linha reta (tendência)."""
    path = sum(abs(b - a) for a, b in zip(closes, closes[1:]))
    return abs(closes[-1] - closes[0]) / path if path else 1.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--top", type=int, default=None)
    args = ap.parse_args()
    cfg = load_config()
    api = BinanceAPI(PUBLIC_DATA_URL)
    symbols = top_usdt_symbols(api, cfg, args.top or cfg["top_n"])
    print(f"Analisando {len(symbols)} moedas...", file=sys.stderr)

    rows = []
    for idx, (sym, vol) in enumerate(symbols, 1):
        try:
            candles = api.klines(sym, cfg["kline_interval"], 1000)
            r = run_backtest(candles, cfg)
        except Exception as exc:  # moeda nova sem histórico etc.
            print(f"  {sym}: pulado ({exc})", file=sys.stderr)
            continue
        closes = [c[4] for c in candles]
        hourly_range = sum((c[2] - c[3]) / c[4] for c in candles[-336:]) / 336 * 100
        consistent = r["ret_first_half_pct"] > 0 and r["ret_second_half_pct"] > 0
        rows.append({
            "symbol": sym,
            "volume_24h_musd": round(vol / 1e6, 1),
            "grid_ret_pct": round(r["return_pct"], 2),
            "hold_ret_pct": round(r["hold_return_pct"], 2),
            "half1_pct": round(r["ret_first_half_pct"], 2),
            "half2_pct": round(r["ret_second_half_pct"], 2),
            "max_dd_pct": round(r["max_drawdown_pct"], 2),
            "cycles": r["cycles"],
            "stoplosses": r["stoplosses"],
            "hit_max_dd": r["stopped"],
            "consistent": consistent,
            "choppiness_er14d": round(efficiency_ratio(closes[-336:]), 3),
            "avg_1h_range_pct": round(hourly_range, 2),
            "can_start_now": trend_ok(candles, closes[-1], cfg),
            "days": round(r["days"], 1),
        })
        if idx % 10 == 0:
            print(f"  {idx}/{len(symbols)}", file=sys.stderr)
        time.sleep(0.1)

    # Ordena: consistentes primeiro, depois retorno, depois menor drawdown
    rows.sort(key=lambda x: (x["consistent"], x["grid_ret_pct"], -x["max_dd_pct"]), reverse=True)
    out_dir = os.path.join(HERE, "resultados")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "screener.csv")
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    pos = sum(1 for r in rows if r["grid_ret_pct"] > 0)
    avg = sum(r["grid_ret_pct"] for r in rows) / len(rows)
    avg_hold = sum(r["hold_ret_pct"] for r in rows) / len(rows)
    print(f"\n{len(rows)} moedas testadas | grid positivo em {pos} | média grid {avg:+.2f}% | média só segurar {avg_hold:+.2f}%")
    print(f"\n{'Moeda':12s}{'Grid':>8s}{'Segurar':>9s}{'1ªmet':>8s}{'2ªmet':>8s}{'Queda':>7s}{'Ciclos':>7s}{'Pode agora':>12s}")
    for r in rows[:15]:
        print(f"{r['symbol']:12s}{r['grid_ret_pct']:+7.2f}%{r['hold_ret_pct']:+8.2f}%{r['half1_pct']:+7.2f}%{r['half2_pct']:+7.2f}%"
              f"{r['max_dd_pct']:6.1f}%{r['cycles']:7d}{'sim' if r['can_start_now'] else 'não':>12s}")
    print(f"\nTabela completa: {path}")


if __name__ == "__main__":
    main()
