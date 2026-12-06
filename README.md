# Robô de Grid Trading — Binance Spot (US$ 100)

Robô que compra e vende automaticamente uma criptomoeda dentro de uma faixa de preço,
lucrando alguns centavos em cada oscilação, e que escolhe a moeda entre as **100 de maior
volume** na Binance (pares USDT, só cripto: sem stablecoins e sem ações tokenizadas).

> ⚠️ **Aviso honesto:** isto é um experimento. Grid ganha centavos em mercado **lateral** e
> perde em mercado em **queda**. Use só dinheiro que você aceita perder. Nada aqui é
> recomendação de investimento.

## Como funciona

1. **Screener** (`screener.py`): pega as 100 moedas de maior volume, roda um backtest
   de ~33 dias em cada uma e mostra quais funcionariam melhor e quais estão aptas **agora**.
2. **Grid**: o robô define uma faixa (ex.: 40.000 – 45.000), divide em ~10–15 níveis
   (~0,8% entre eles) e deixa ordens de compra abaixo do preço e de venda acima.
   Cada "compra embaixo → vende em cima" é um **ciclo** e rende ~0,5% da ordem já sem taxas
   (≈ US$ 0,03–0,05 por ciclo com US$ 100).
3. **Proteções** (todas no `config.json`):
   | Regra | Padrão | O que faz |
   |---|---|---|
   | Filtro de tendência | EMA 72h + queda 24h > 5% | Não monta grid com o mercado caindo |
   | Stop-loss | 5% abaixo da faixa | Vende tudo e pausa 24h |
   | Perda máxima | 15% do capital | Vende tudo e **desliga o robô** |
   | Recentrar | 12h acima da faixa | Remonta o grid no preço novo |
   | Capital máximo | US$ 100 | Nunca usa mais que isso, mesmo com mais saldo na conta |

## Instalação (no seu PC ou VPS)

```bash
pip install -r requirements.txt
```

## Passo a passo recomendado

```bash
# 1) Quais moedas estão boas? (gera resultados/screener.csv)
python screener.py

# 2) Backtest de uma moeda específica
python backtest.py SOLUSDT

# 3) Replay: roda o ROBÔ de verdade sobre o histórico, em segundos
python bot.py --mode replay --symbol SOLUSDT

# 4) Paper trading: preço real, dinheiro de mentira (deixe rodando 1–2 semanas)
python bot.py --mode paper --symbol auto

# 5) Testnet da Binance (ordens reais, dinheiro de teste)
export BINANCE_TESTNET_API_KEY=...   BINANCE_TESTNET_API_SECRET=...
python bot.py --mode testnet --symbol SOLUSDT

# 6) Dinheiro real (só depois de tudo acima)
export BINANCE_API_KEY=...   BINANCE_API_SECRET=...
python bot.py --mode live --symbol SOLUSDT --confirm-live
```

Ver como está: `python bot.py --mode paper --symbol SOLUSDT --status`
Arquivos gerados em `estado/`: `*.log` (diário), `*_trades.csv` (cada operação), `*.json` (estado).

### Parar o robô
- **Parada segura:** crie um arquivo `STOP` na pasta (`touch STOP`). O robô cancela as ordens,
  vende a moeda que comprou e encerra. Apague o `STOP` antes de iniciar de novo.
- **Ctrl+C:** só fecha o programa. As ordens **ficam abertas** na Binance e o robô retoma
  de onde parou quando você rodar o mesmo comando.

## Criando a chave de API com segurança

1. Binance → Perfil → **Gerenciamento de API** → Criar API (tipo "gerada pelo sistema").
2. Marque **somente**: *Enable Reading* e *Enable Spot & Margin Trading*.
3. **NUNCA** marque *Enable Withdrawals*. O robô **se recusa a rodar** se a chave puder sacar.
4. Em *Restrict access to trusted IPs*, coloque o IP da sua VPS.
5. Nunca coloque a chave no código nem mande em chat: use variáveis de ambiente.

Chave da **Testnet**: entre em https://testnet.binance.vision com sua conta do GitHub e gere a chave lá.

## Rodando 24h numa VPS (Linux)

```bash
sudo apt install -y python3-pip tmux
pip install -r requirements.txt
tmux new -s robo
export BINANCE_API_KEY=...  BINANCE_API_SECRET=...
python3 bot.py --mode live --symbol SOLUSDT --confirm-live
# Ctrl+B depois D para sair deixando rodando; `tmux attach -t robo` para voltar
```

## Dúvidas comuns

- **Por que só 1 moeda?** Com US$ 100 e ordem mínima de ~US$ 5–6, cabem ~15 ordens.
  Dá para rodar 2 moedas com `--capital 50` em cada processo, mas com menos níveis.
- **Taxas:** 0,1% por ordem. Com BNB na conta e o desconto ligado fica 0,075%;
  nesse caso coloque `"fee_paid_in_bnb": true` no `config.json`.
- **Sobra "poeira":** frações menores que o lote mínimo da Binance não podem ser vendidas;
  ficam centavos parados na conta.
- **Impostos:** ganhos com cripto devem ser declarados. Verifique as regras atuais da Receita.

## Instalação no Windows

1. Instale o Python 3.10+ em https://www.python.org/downloads/ (marque **"Add python.exe to PATH"**) e o Git em https://git-scm.com/download/win
2. No PowerShell:
```powershell
git clone https://github.com/replitfy/binance-grid-bot
cd binance-grid-bot
pip install -r requirements.txt
python bot.py --mode paper --symbol auto
```
3. Chaves de API (só valem na janela atual do PowerShell):
```powershell
$env:BINANCE_TESTNET_API_KEY="..."; $env:BINANCE_TESTNET_API_SECRET="..."
python bot.py --mode testnet --symbol SOLUSDT
```
4. Parar com segurança: `New-Item STOP -ItemType File` (apague com `Remove-Item STOP` antes de reiniciar).
5. Para o robô não parar: desative suspensão em Configurações > Sistema > Energia e deixe a janela aberta.
6. Na chave de API, restrinja ao IP **público** da sua internet, não ao 192.168.x.x.

## Instalação em VPS Linux (ex.: Oracle Cloud, Ubuntu)

```bash
git clone https://github.com/replitfy/binance-grid-bot
cd binance-grid-bot
bash deploy/install.sh
sudo systemctl start binance-bot
journalctl -u binance-bot -f        # acompanhar
```
- Modo e chaves ficam em `/etc/binance-bot.env` (permissão 600). Edite com `sudo nano /etc/binance-bot.env` e reinicie com `sudo systemctl restart binance-bot`.
- O serviço sobe sozinho no boot e reinicia se cair. Para parar com segurança: `touch STOP` na pasta do robô.
- Estado e logs: pasta `estado/`.

## Painel web (acompanhar e administrar)

Tela HTML com patrimônio, resultado, posição do preço na faixa, gráfico, ordens abertas, operações,
log, screener e configurações, além dos botões: iniciar, reiniciar, **parada segura**, parar processo
e reativar após parada.

Instalação na VM (depois do `deploy/install.sh`):
```bash
cd ~/binance-grid-bot && git pull
bash deploy/dashboard_install.sh      # pede uma senha para o painel
```
Acesso, do seu PC (o painel NÃO fica exposto na internet; só por túnel SSH):
```powershell
ssh -i $env:USERPROFILE\.ssh\oracle_bot -L 8080:localhost:8080 ubuntu@IP_DA_VM
```
e abra http://localhost:8080 no navegador.

Segurança: escuta só em localhost, senha com hash PBKDF2, sessão HttpOnly/SameSite, proteção contra
CSRF e DNS rebinding, limite de tentativas de login. O painel **não** altera chaves de API nem o modo
(paper/testnet/live) — isso continua sendo feito por SSH em `/etc/binance-bot.env`.

### Acesso pela internet (HTTPS)

1. **Oracle Cloud** > Networking > VCN > Security Lists > Default > *Add Ingress Rules*, duas regras:
   origem `0.0.0.0/0`, TCP, porta de destino **80**; e outra igual com a porta **443**.
2. Na VM: `cd ~/binance-grid-bot && git pull && bash deploy/dashboard_public.sh`
   (sem argumento usa `IP-COM-TRACOS.sslip.io`; ou passe seu domínio: `bash deploy/dashboard_public.sh meuapp.duckdns.org`).
3. Acesse o endereço `https://...` que o script mostrar e entre com a senha do painel.

Proteções: HTTPS com certificado válido, cookie `Secure`, limite de 5 tentativas erradas por IP,
sessão de 12 h. Para restringir ao seu IP: `ALLOW_IPS="SEU.IP.PUBLICO" bash deploy/dashboard_public.sh`.
Use uma senha longa (frase com 4+ palavras). Para desfazer a exposição pública:
`sudo systemctl disable --now caddy` (o painel volta a ser acessível só por túnel SSH).

## Operação pelo painel (modo, moedas, capital e chaves)

Aba **Operação** do painel:
- **Modo:** paper, testnet ou real. O modo real exige digitar `OPERAR COM DINHEIRO REAL` e a senha do painel.
- **Moedas e capital:** até 6 moedas, cada uma com seu capital (mínimo 25 USDT), dentro de um capital total máximo.
  `auto` deixa o robô escolher a melhor moeda apta. Moedas inexistentes, stablecoins e ações tokenizadas são recusadas.
- **Chaves de API:** o painel valida a chave na Binance antes de salvar e **recusa chaves com permissão de saque**.
  Ficam em `secrets.json` (permissão 600, fora do git) e **nunca são exibidas de volta**.
- Para trocar de modo ou remover uma moeda com grid ativo, faça antes a **Parada segura**.

Atualizar a VM para esta versão: `bash deploy/update.sh` (migra o serviço e mantém o modo atual).

## Notícias com LLM (filtro de risco)
Fontes: CoinDesk, Cointelegraph, Decrypt e anúncios da Binance (listagens e deslistagens).
A LLM (OpenRouter) só avalia as moedas que o seletor já aprovou e devolve veto/nota de risco; ela não escolhe
moedas nem manda ordens. Cadastre a chave na aba Operação e ajuste `news_mode` na aba Parâmetros
(0 = desligado, 1 = só registrar, 2 = vetar). Resultado na aba Notícias e em `estado/news.json`.

## Parâmetros do painel (config.local.json)
O painel grava só o que você mudou em `config.local.json` (fora do git). `config.json` traz os padrões do
repositório, então `git pull` não conflita mais. Se você editou o `config.json` à mão antes:
`cp config.json ~/config.minha.json && git checkout config.json && git pull && python3 deploy/migrate_config.py ~/config.minha.json`
