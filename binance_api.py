"""Cliente REST mínimo da Binance Spot (sem dependências além de requests)."""
import hashlib
import hmac
import time
import urllib.parse
from decimal import Decimal, ROUND_DOWN

import requests

PUBLIC_DATA_URL = "https://data-api.binance.vision"   # só dados de mercado, sem chave
LIVE_URL = "https://api.binance.com"
TESTNET_URL = "https://testnet.binance.vision"


class BinanceError(Exception):
    def __init__(self, status, code, msg):
        super().__init__(f"HTTP {status} code={code}: {msg}")
        self.status, self.code, self.msg = status, code, msg


class BinanceAPI:
    def __init__(self, base_url, api_key=None, api_secret=None, timeout=10):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.api_secret = api_secret
        self.timeout = timeout
        self.session = requests.Session()
        self.time_offset_ms = 0

    # ------------------------------------------------------------------ core
    def sync_time(self):
        server = self._request("GET", "/api/v3/time")["serverTime"]
        self.time_offset_ms = server - int(time.time() * 1000)

    def _request(self, method, path, params=None, signed=False):
        params = {k: v for k, v in (params or {}).items() if v is not None}
        headers = {}
        if self.api_key:
            headers["X-MBX-APIKEY"] = self.api_key
        # GETs são seguros para repetir; POST/DELETE não (evita ordem duplicada).
        attempts = 4 if method == "GET" else 1
        last_exc = None
        for attempt in range(attempts):
            p = dict(params)
            if signed:
                if not (self.api_key and self.api_secret):
                    raise RuntimeError("Chave/segredo da API não configurados")
                p["timestamp"] = int(time.time() * 1000) + self.time_offset_ms
                p["recvWindow"] = 5000
            query = urllib.parse.urlencode(p)
            if signed:
                sig = hmac.new(self.api_secret.encode(), query.encode(), hashlib.sha256).hexdigest()
                query += "&signature=" + sig
            url = f"{self.base_url}{path}" + (f"?{query}" if query else "")
            try:
                r = self.session.request(method, url, headers=headers, timeout=self.timeout)
            except requests.RequestException as exc:
                last_exc = exc
                time.sleep(2 ** attempt)
                continue
            if r.status_code in (418, 429):
                wait = int(r.headers.get("Retry-After", 30))
                time.sleep(wait)
                last_exc = BinanceError(r.status_code, None, "rate limit")
                continue
            if r.status_code >= 500 and attempt < attempts - 1:
                time.sleep(2 ** attempt)
                continue
            if r.status_code >= 400:
                try:
                    body = r.json()
                    raise BinanceError(r.status_code, body.get("code"), body.get("msg"))
                except ValueError:
                    raise BinanceError(r.status_code, None, r.text[:200])
            return r.json()
        raise last_exc if last_exc else RuntimeError("falha na requisição")

    # ---------------------------------------------------------------- public
    def exchange_info(self, symbol=None):
        return self._request("GET", "/api/v3/exchangeInfo", {"symbol": symbol})

    def ticker_24h(self):
        return self._request("GET", "/api/v3/ticker/24hr")

    def price(self, symbol):
        return float(self._request("GET", "/api/v3/ticker/price", {"symbol": symbol})["price"])

    def klines(self, symbol, interval="1h", limit=1000, start_time=None, end_time=None):
        rows = self._request("GET", "/api/v3/klines", {
            "symbol": symbol, "interval": interval, "limit": limit,
            "startTime": start_time, "endTime": end_time})
        # [open_time, open, high, low, close, volume]
        return [(r[0], float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5])) for r in rows]

    # ---------------------------------------------------------------- signed
    def account(self):
        return self._request("GET", "/api/v3/account", {"omitZeroBalances": "true"}, signed=True)

    def api_restrictions(self):
        return self._request("GET", "/sapi/v1/account/apiRestrictions", signed=True)

    def new_order(self, **params):
        params.setdefault("newOrderRespType", "FULL")
        return self._request("POST", "/api/v3/order", params, signed=True)

    def get_order(self, symbol, client_id):
        return self._request("GET", "/api/v3/order",
                             {"symbol": symbol, "origClientOrderId": client_id}, signed=True)

    def cancel_order(self, symbol, client_id):
        return self._request("DELETE", "/api/v3/order",
                             {"symbol": symbol, "origClientOrderId": client_id}, signed=True)


# ------------------------------------------------------------------ filtros
class SymbolFilters:
    def __init__(self, info):
        self.symbol = info["symbol"]
        self.base = info["baseAsset"]
        self.quote = info["quoteAsset"]
        self.tick = Decimal("0.00000001")
        self.step = Decimal("0.00000001")
        self.min_qty = Decimal("0")
        self.min_notional = Decimal("5")
        for f in info["filters"]:
            t = f["filterType"]
            if t == "PRICE_FILTER":
                self.tick = Decimal(f["tickSize"]).normalize()
            elif t == "LOT_SIZE":
                self.step = Decimal(f["stepSize"]).normalize()
                self.min_qty = Decimal(f["minQty"])
            elif t in ("NOTIONAL", "MIN_NOTIONAL"):
                self.min_notional = Decimal(f.get("minNotional", "5"))

    def price(self, p):
        """Arredonda o preço para o tickSize (string pronta para a API)."""
        q = (Decimal(str(p)) / self.tick).quantize(Decimal("1")) * self.tick
        return format(q.normalize(), "f")

    def qty(self, q):
        """Arredonda a quantidade PARA BAIXO no stepSize."""
        v = (Decimal(str(q)) / self.step).to_integral_value(rounding=ROUND_DOWN) * self.step
        return format(v.normalize(), "f") if v > 0 else "0"

    def ok_notional(self, price, qty):
        return Decimal(str(qty)) >= self.min_qty and Decimal(str(price)) * Decimal(str(qty)) >= self.min_notional
