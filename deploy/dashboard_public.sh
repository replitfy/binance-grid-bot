#!/usr/bin/env bash
# Publica o painel na internet com HTTPS automático (Caddy + Let's Encrypt).
#   bash deploy/dashboard_public.sh                      # usa IP-com-pontos.sslip.io (sem cadastro)
#   bash deploy/dashboard_public.sh meuapp.duckdns.org   # ou um domínio seu apontando para a VM
#   ALLOW_IPS="200.1.2.3" bash deploy/dashboard_public.sh   # (opcional) só esse IP acessa
# Pré-requisito: portas 80 e 443 liberadas na Security List da Oracle (veja o README).
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
USER_NAME="$(id -un)"
PY="$DIR/.venv/bin/python"
[ -f /etc/systemd/system/binance-dashboard.service ] || { echo "Rode antes: bash deploy/dashboard_install.sh"; exit 1; }

PUBIP="$(curl -s -m 8 https://ifconfig.me || true)"
DOMAIN="${1:-}"
if [ -z "$DOMAIN" ]; then
  [ -n "$PUBIP" ] || { echo "Não consegui descobrir o IP público; informe um domínio."; exit 1; }
  DOMAIN="${PUBIP//./-}.sslip.io"
fi
DOMAIN="$(echo "$DOMAIN" | tr 'A-Z' 'a-z')"
echo "Domínio do painel: $DOMAIN"

# 1) firewall da própria VM (as imagens Ubuntu da Oracle bloqueiam tudo além do SSH)
for p in 80 443; do
  sudo iptables -C INPUT -p tcp --dport "$p" -j ACCEPT 2>/dev/null || sudo iptables -I INPUT 1 -p tcp --dport "$p" -j ACCEPT
done
if ! dpkg -s iptables-persistent >/dev/null 2>&1; then
  echo iptables-persistent iptables-persistent/autosave_v4 boolean true | sudo debconf-set-selections
  echo iptables-persistent iptables-persistent/autosave_v6 boolean true | sudo debconf-set-selections
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y iptables-persistent
fi
sudo netfilter-persistent save >/dev/null

# 2) Caddy (HTTPS automático)
sudo apt-get install -y caddy
ALLOW_BLOCK=""
if [ -n "${ALLOW_IPS:-}" ]; then
  ALLOW_BLOCK="    @blocked not remote_ip $ALLOW_IPS
    respond @blocked 403"
fi
sudo tee /etc/caddy/Caddyfile >/dev/null <<CADDY
$DOMAIN {
$ALLOW_BLOCK
    encode gzip
    header {
        Strict-Transport-Security "max-age=31536000"
        -Server
    }
    reverse_proxy 127.0.0.1:8080
}
CADDY
sudo systemctl enable caddy >/dev/null 2>&1
sudo systemctl restart caddy

# 3) painel: aceitar o domínio e marcar cookie como Secure
sudo mkdir -p /etc/systemd/system/binance-dashboard.service.d
sudo tee /etc/systemd/system/binance-dashboard.service.d/public.conf >/dev/null <<UNIT
[Service]
ExecStart=
ExecStart=$PY dashboard/server.py --host 127.0.0.1 --port 8080 --allow-host $DOMAIN --secure-cookie
UNIT
sudo systemctl daemon-reload
sudo systemctl restart binance-dashboard
sleep 3

echo
echo "Testando o HTTPS (o certificado pode levar até ~1 minuto na primeira vez)..."
for i in 1 2 3 4 5 6; do
  code="$(curl -s -o /dev/null -m 10 -w '%{http_code}' "https://$DOMAIN/" || true)"
  [ "$code" = "200" ] && break
  sleep 10
done
echo "Resposta: HTTP $code"
echo
if [ "$code" = "200" ]; then
  echo "PRONTO. Acesse:  https://$DOMAIN"
else
  echo "Ainda não respondeu. Confira: portas 80/443 na Security List da Oracle e 'sudo journalctl -u caddy -n 30 --no-pager'."
fi
