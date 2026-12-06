"""Relatório de uma semana (ou N dias) para analisar onde melhorar.
Uso: python3 report.py [--days 7] [--mode paper]   -> imprime e grava resultados/relatorio.txt
Só resume dados que já existem (estado/*.csv|json e o journal do serviço). Não envia nada para fora."""
import argparse, csv, datetime, glob, json, os, re, subprocess, collections

HERE = os.path.dirname(os.path.abspath(__file__))
ESTADO = os.path.join(HERE, "estado")


def rd(path):
    try:
        with open(path, encoding="utf-8", newline="") as f:
            return list(csv.DictReader(f))
    except OSError:
        return []


def js(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--mode", default=None)
    a = ap.parse_args()
    cfg = js(os.path.join(HERE, "config.json")) or {}
    mode = a.mode or (js(os.path.join(HERE, "bot_settings.json")) or {}).get("mode", "paper")
    since = (datetime.datetime.now() - datetime.timedelta(days=a.days)).isoformat(timespec="seconds")
    out = [f"RELATÓRIO {a.days} dias | modo {mode} | gerado {datetime.datetime.now():%Y-%m-%d %H:%M}"]
    keys = ["grid_step_pct", "min_range_pct", "max_range_pct", "stop_loss_pct", "max_drawdown_pct", "max_drop_24h_pct",
            "loss_budget_pct", "news_mode", "news_veto_risk", "fee_paid_in_bnb", "trend_ema_hours"]
    out.append("Parâmetros: " + ", ".join(f"{k}={cfg.get(k)}" for k in keys))

    pf = [r for r in rd(os.path.join(ESTADO, f"portfolio-{mode}.csv")) if r["quando"] >= since]
    if pf:
        eq = [float(r["patrimonio"]) for r in pf]
        peak, dd = eq[0], 0.0
        for v in eq:
            peak = max(peak, v); dd = max(dd, (1 - v / peak) * 100)
        out.append(f"Carteira: início {eq[0]:.2f} -> fim {eq[-1]:.2f} ({(eq[-1]/eq[0]-1)*100:+.2f}%) | mín {min(eq):.2f} máx {max(eq):.2f} | queda máx {dd:.2f}%")
    else:
        out.append("Carteira: sem registros no período.")

    out.append("\nPOR MOEDA")
    for sp in sorted(glob.glob(os.path.join(ESTADO, f"{mode}_*_trades.csv"))):
        sym = os.path.basename(sp)[len(mode) + 1:-len("_trades.csv")]
        tr = [r for r in rd(sp) if r["quando"] >= since]
        buys = sum(r["lado"] == "BUY" for r in tr); sells = len(tr) - buys
        st = js(os.path.join(ESTADO, f"{mode}_{sym}.json")) or {}
        eqc = [float(r["patrimonio"]) for r in rd(os.path.join(ESTADO, f"{mode}_{sym}_equity.csv")) if r["quando"] >= since]
        ret = f"{(eqc[-1]/eqc[0]-1)*100:+.2f}%" if len(eqc) > 1 and eqc[0] else "n/d"
        notes = collections.Counter(r["obs"] for r in tr if r["obs"])
        out.append(f"  {sym}: {len(tr)} ordens ({buys} compras/{sells} vendas) | retorno no período {ret} | ciclos {st.get('cycles','?')} | "
                   f"lucro de grid {st.get('grid_profit','?')} | taxas {st.get('fees','?')} | stop-loss {st.get('stoplosses','?')} | "
                   f"grids montados {st.get('grids_built','?')}" + (f" | obs: {dict(notes)}" if notes else ""))
    if not glob.glob(os.path.join(ESTADO, f"{mode}_*_trades.csv")):
        out.append("  nenhuma operação registrada (robô ficou em caixa).")

    try:
        j = subprocess.run(["journalctl", "-u", "binance-bot", "--since", f"{a.days} days ago", "--no-pager", "-o", "cat"],
                           capture_output=True, text=True, timeout=60).stdout.splitlines()
    except Exception:
        j = []
    out.append(f"\nDECISÕES DO SELETOR (journal, {len(j)} linhas)")
    sel = [l for l in j if "Seleção:" in l]
    out.append(f"  rodadas: {len(sel)} | sem candidata: {sum('candidatas: 0' in l for l in sel)}")
    for l in sel[-3:]:
        out.append("  " + l[:230])
    for label, pat in (("stop-loss", "STOP-LOSS"), ("grids recusados (orçamento de perda)", "Grid recusado"),
                       ("drawdown máximo", "drawdown"), ("falhas da LLM/notícias", "Notícias")):
        out.append(f"  {label}: {sum(pat in l for l in j)} linhas")

    nw = js(os.path.join(ESTADO, "news.json"))
    if nw:
        blk = {k: v for k, v in nw["items"].items() if v.get("blocked")}
        out.append(f"\nNOTÍCIAS: {len(nw['items'])} moedas avaliadas na última análise, {len(blk)} vetadas | chamadas hoje {nw.get('calls')}")
        for k, v in list(blk.items())[:8]:
            out.append(f"  {k}: risco {v['risk']} - {v['reason'][:120]}")
    txt = "\n".join(out)
    os.makedirs(os.path.join(HERE, "resultados"), exist_ok=True)
    with open(os.path.join(HERE, "resultados", "relatorio.txt"), "w", encoding="utf-8") as f:
        f.write(txt + "\n")
    print(txt)


if __name__ == "__main__":
    main()
