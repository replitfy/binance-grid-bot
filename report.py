"""Relatório de uma semana (ou N dias) para analisar onde melhorar.
Uso: python3 report.py [--days 7] [--mode paper]   -> imprime e grava resultados/relatorio.txt
Só resume dados que já existem (estado/*.csv|json e o journal do serviço). Não envia nada para fora."""
import tzfix  # noqa: F401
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


def build(days=7, mode=None):
    """Relatório em Markdown."""
    cfg = js(os.path.join(HERE, "config.json")) or {}
    mode = mode or (js(os.path.join(HERE, "bot_settings.json")) or {}).get("mode", "paper")
    since = (datetime.datetime.now() - datetime.timedelta(days=days)).isoformat(timespec="seconds")
    out = [f"# Relatório do robô — últimos {days} dias",
           f"Modo: **{mode}** · gerado em {datetime.datetime.now():%d/%m/%Y %H:%M}", ""]
    keys = ["grid_step_pct", "min_range_pct", "max_range_pct", "stop_loss_pct", "max_drawdown_pct", "max_drop_24h_pct",
            "loss_budget_pct", "news_mode", "news_veto_risk", "fee_paid_in_bnb", "trend_ema_hours"]
    out += ["## Parâmetros", ", ".join(f"`{k}={cfg.get(k)}`" for k in keys), ""]

    out.append("## Carteira")
    pf = [r for r in rd(os.path.join(ESTADO, f"portfolio-{mode}.csv")) if r["quando"] >= since]
    if pf:
        eq = [float(r["patrimonio"]) for r in pf]
        peak, dd = eq[0], 0.0
        for v in eq:
            peak = max(peak, v); dd = max(dd, (1 - v / peak) * 100)
        out += [f"- Início: {eq[0]:.2f} → fim: **{eq[-1]:.2f}** ({(eq[-1]/eq[0]-1)*100:+.2f}%)",
                f"- Mínimo {min(eq):.2f} · máximo {max(eq):.2f} · queda máxima {dd:.2f}%"]
    else:
        out.append("- Sem registros no período.")

    out += ["", "## Por moeda"]
    files = sorted(glob.glob(os.path.join(ESTADO, f"{mode}_*_trades.csv")))
    if files:
        out += ["| Moeda | Ordens | Compras | Vendas | Retorno | Ciclos | Lucro do grid | Taxas | Stop-loss |", "|---|---|---|---|---|---|---|---|---|"]
    for sp in files:
        sym = os.path.basename(sp)[len(mode) + 1:-len("_trades.csv")]
        tr = [r for r in rd(sp) if r["quando"] >= since]
        buys = sum(r["lado"] == "BUY" for r in tr)
        st = js(os.path.join(ESTADO, f"{mode}_{sym}.json")) or {}
        eqc = [float(r["patrimonio"]) for r in rd(os.path.join(ESTADO, f"{mode}_{sym}_equity.csv")) if r["quando"] >= since]
        ret = f"{(eqc[-1]/eqc[0]-1)*100:+.2f}%" if len(eqc) > 1 and eqc[0] else "n/d"
        gp, fe = st.get("grid_profit"), st.get("fees")
        out.append(f"| {sym} | {len(tr)} | {buys} | {len(tr)-buys} | {ret} | {st.get('cycles','?')} | "
                   f"{gp if gp is None else round(gp, 4)} | {fe if fe is None else round(fe, 4)} | {st.get('stoplosses','?')} |")
    if not files:
        out.append("- Nenhuma operação registrada (o robô ficou em caixa).")

    try:
        j = subprocess.run(["journalctl", "-u", "binance-bot", "--since", f"{days} days ago", "--no-pager", "-o", "cat"],
                           capture_output=True, text=True, timeout=15).stdout.splitlines()
    except Exception:
        j = []
    sel = [l for l in j if "Seleção:" in l]
    out += ["", "## Decisões do seletor",
            f"- Rodadas: {len(sel)} · sem candidata: {sum('candidatas: 0' in l for l in sel)}"]
    for label, pat in (("Stop-loss", "STOP-LOSS"), ("Grids recusados (orçamento de perda)", "Grid recusado"),
                       ("Drawdown máximo", "drawdown"), ("Falhas de notícias/LLM", "Notícias")):
        out.append(f"- {label}: {sum(pat in l for l in j)} ocorrências")
    if sel:
        out += ["", "Últimas decisões:", ""] + [f"> {l[:230]}" for l in sel[-3:]]
    if not j:
        out.append("- (journal indisponível aqui; rode `python3 report.py` na VM para incluir esta seção)")

    nw = js(os.path.join(ESTADO, "news.json"))
    if nw:
        blk = {k: v for k, v in nw["items"].items() if v.get("blocked")}
        out += ["", "## Notícias",
                f"- {len(nw['items'])} moedas avaliadas na última análise, {len(blk)} vetadas · chamadas hoje: {nw.get('calls')}"]
        for k, v in list(blk.items())[:8]:
            out.append(f"- **{k}**: risco {v['risk']} — {v['reason'][:120]}")
    return "\n".join(out) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--mode", default=None)
    a = ap.parse_args()
    txt = build(a.days, a.mode)
    os.makedirs(os.path.join(HERE, "resultados"), exist_ok=True)
    with open(os.path.join(HERE, "resultados", "relatorio.md"), "w", encoding="utf-8") as f:
        f.write(txt)
    print(txt)


if __name__ == "__main__":
    main()
