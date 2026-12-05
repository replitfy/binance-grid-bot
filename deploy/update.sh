#!/usr/bin/env bash
# Atualiza robô + painel para a versão mais nova. Rode na VM:  bash deploy/update.sh
# Migra o serviço para ler modo/moedas/capital do painel (bot_settings.json).
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
USER_NAME="$(id -un)"
PY="$DIR/.venv/bin/python"
cd "$DIR"

git pull --ff-only
"$DIR/.venv/bin/pip" install -q -r requirements.txt

# Primeira migração: cria bot_settings.json a partir do BOT_ARGS atual (mantém o mesmo modo/moeda).
if [ ! -f bot_settings.json ]; then
  ARGS="$(sudo grep -E '^BOT_ARGS=' /etc/binance-bot.env 2>/dev/null | head -1 | cut -d= -f2- || true)"
  MODE="$(echo "$ARGS" | sed -n 's/.*--mode \([a-z]*\).*/\1/p')"
  SYMBOL="$(echo "$ARGS" | sed -n 's/.*--symbol \([A-Za-z0-9]*\).*/\1/p')"
  "$PY" - "${MODE:-paper}" "${SYMBOL:-auto}" <<'PYEOF'
import json, sys
import settings
mode, sym = sys.argv[1], sys.argv[2]
cap = json.load(open("config.json", encoding="utf-8"))["capital_usdt"]
s = settings.validate({"mode": mode, "capital_usdt": cap, "slots": [{"symbol": sym, "capital": cap}]})
s["live_confirmed"] = (mode == "live")   # quem já rodava live havia confirmado com --confirm-live
settings.save(s)
print("Configurações iniciais:", s["mode"], sym, cap)
PYEOF
fi

sudo tee /etc/systemd/system/binance-bot.service >/dev/null <<UNIT
[Unit]
Description=Binance grid bot
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=$USER_NAME
WorkingDirectory=$DIR
EnvironmentFile=-/etc/binance-bot.env
ExecStart=$PY bot.py --from-settings
Restart=on-failure
RestartSec=15
RestartPreventExitStatus=0

[Install]
WantedBy=multi-user.target
UNIT

sudo systemctl daemon-reload
sudo systemctl restart binance-bot
if [ -f /etc/systemd/system/binance-dashboard.service ]; then sudo systemctl restart binance-dashboard; echo "Painel reiniciado."; fi
sleep 3
echo
sudo systemctl --no-pager --lines=0 status binance-bot | head -4 || true
echo "Atualizado. Abra o painel > aba Operação para escolher modo, moedas, capital e chaves."
