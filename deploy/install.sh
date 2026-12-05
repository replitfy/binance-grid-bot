#!/usr/bin/env bash
# Instala o robô como serviço systemd (Ubuntu/Debian). Rode como usuário normal com sudo:
#   bash deploy/install.sh
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
USER_NAME="$(id -un)"
ENV_FILE=/etc/binance-bot.env

sudo apt-get update -y
sudo apt-get install -y python3 python3-venv python3-pip git

python3 -m venv "$DIR/.venv"
"$DIR/.venv/bin/pip" install -q -r "$DIR/requirements.txt"

if [ ! -f "$ENV_FILE" ]; then
  sudo tee "$ENV_FILE" >/dev/null <<ENVEOF
# Argumentos do robô. Comece em paper; mude para testnet/live só depois de validar.
BOT_ARGS=--mode paper --symbol auto
# Chaves (deixe em branco no modo paper):
BINANCE_TESTNET_API_KEY=
BINANCE_TESTNET_API_SECRET=
BINANCE_API_KEY=
BINANCE_API_SECRET=
ENVEOF
  sudo chmod 600 "$ENV_FILE"
  sudo chown root:root "$ENV_FILE"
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
EnvironmentFile=$ENV_FILE
ExecStart=/bin/sh -c 'exec $DIR/.venv/bin/python bot.py \$BOT_ARGS'
Restart=on-failure
RestartSec=15
# STOP manual: o robô encerra sozinho e NÃO deve ser reiniciado
RestartPreventExitStatus=0

[Install]
WantedBy=multi-user.target
UNIT

sudo systemctl daemon-reload
sudo systemctl enable binance-bot
echo
echo "Instalado. Próximos passos:"
echo "  1) (opcional) sudo nano $ENV_FILE        # modo e chaves"
echo "  2) sudo systemctl start binance-bot"
echo "  3) journalctl -u binance-bot -f           # acompanhar ao vivo"
echo "  Parar com segurança: touch $DIR/STOP"
