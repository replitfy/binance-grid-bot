#!/usr/bin/env bash
# Instala o painel web como serviço systemd. Rode DEPOIS de deploy/install.sh:
#   bash deploy/dashboard_install.sh
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
USER_NAME="$(id -un)"
PORT=8080
PY="$DIR/.venv/bin/python"

[ -x "$PY" ] || { echo "Rode antes: bash deploy/install.sh"; exit 1; }

read -r -s -p "Defina a senha do painel (mínimo 10 caracteres): " P1; echo
read -r -s -p "Repita a senha: " P2; echo
[ "$P1" = "$P2" ] || { echo "As senhas não conferem."; exit 1; }
[ "${#P1}" -ge 10 ] || { echo "Senha curta demais (mínimo 10)."; exit 1; }

HASH="$(DASH_PW="$P1" "$PY" "$DIR/dashboard/server.py" --hash-password-env)"
unset P1 P2
echo "DASHBOARD_PASSWORD_HASH=$HASH" | sudo tee /etc/binance-dashboard.env >/dev/null
sudo chmod 600 /etc/binance-dashboard.env
sudo chown root:root /etc/binance-dashboard.env

# Permite ao painel SOMENTE iniciar/parar/reiniciar o serviço do robô (nada mais).
SYSTEMCTL="$(readlink -f "$(command -v systemctl)")"
TMP="$(mktemp)"
cat > "$TMP" <<SUDO
$USER_NAME ALL=(root) NOPASSWD: $SYSTEMCTL start binance-bot, $SYSTEMCTL stop binance-bot, $SYSTEMCTL restart binance-bot
SUDO
sudo visudo -cf "$TMP" >/dev/null
sudo install -m 440 -o root -g root "$TMP" /etc/sudoers.d/binance-bot-dashboard
rm -f "$TMP"

sudo tee /etc/systemd/system/binance-dashboard.service >/dev/null <<UNIT
[Unit]
Description=Painel web do robo de grid
After=network-online.target

[Service]
Type=simple
User=$USER_NAME
WorkingDirectory=$DIR
EnvironmentFile=/etc/binance-dashboard.env
ExecStart=$PY dashboard/server.py --host 127.0.0.1 --port $PORT
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
UNIT

sudo systemctl daemon-reload
sudo systemctl enable --now binance-dashboard
sleep 2
sudo systemctl --no-pager --lines=3 status binance-dashboard | head -6 || true

IP="$(curl -s -m 5 https://ifconfig.me || echo IP_DA_VM)"
echo
echo "Painel instalado. Ele escuta só em localhost da VM (nenhuma porta nova aberta)."
echo "No SEU PC (PowerShell), abra o túnel e deixe a janela aberta:"
echo "  ssh -i \$env:USERPROFILE\\.ssh\\oracle_bot -L 8080:localhost:8080 $USER_NAME@$IP"
echo "Depois acesse no navegador: http://localhost:8080"
