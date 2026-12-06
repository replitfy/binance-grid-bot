"""Configurações de operação (modo, moedas, capital) e chaves de API.

Arquivos (ambos na pasta do robô, ignorados pelo git):
  bot_settings.json  - modo, capital total e a lista de moedas ("slots")
  secrets.json       - chaves da Binance, permissão 600 (só o dono lê)

As chaves NUNCA são devolvidas por nenhuma API; só os 4 últimos caracteres da chave pública.
Variáveis de ambiente (BINANCE_API_KEY etc.) continuam valendo e têm prioridade.
"""
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
SETTINGS_PATH = os.path.join(HERE, "bot_settings.json")
SECRETS_PATH = os.path.join(HERE, "secrets.json")

MODES = ("paper", "testnet", "live")
MIN_SLOT_USDT = 25.0          # abaixo disso não cabem 4 ordens acima do mínimo da Binance
MAX_SLOTS = 6
LIVE_PHRASE = "OPERAR COM DINHEIRO REAL"
SYMBOL_RE = re.compile(r"^[A-Z0-9]{2,20}USDT$")
KEY_RE = re.compile(r"^[A-Za-z0-9]{16,128}$")
OR_KEY_RE = re.compile(r"^[A-Za-z0-9_\-]{20,200}$")

DEFAULTS = {"mode": "paper", "capital_usdt": 100.0,
            "slots": [{"symbol": "auto", "capital": 100.0}], "live_confirmed": False}


def _write_atomic(path, data, mode):
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def load():
    if not os.path.exists(SETTINGS_PATH):
        return json.loads(json.dumps(DEFAULTS))
    with open(SETTINGS_PATH, encoding="utf-8") as f:
        s = json.load(f)
    out = json.loads(json.dumps(DEFAULTS))
    out.update({k: s[k] for k in DEFAULTS if k in s})
    return out


def validate(raw):
    """Valida e normaliza. Levanta ValueError com mensagem em português."""
    if not isinstance(raw, dict):
        raise ValueError("formato inválido")
    mode = raw.get("mode")
    if mode not in MODES:
        raise ValueError("modo deve ser paper, testnet ou live")
    total = raw.get("capital_usdt")
    if isinstance(total, bool) or not isinstance(total, (int, float)) or not (MIN_SLOT_USDT <= total <= 1_000_000):
        raise ValueError(f"capital total deve ser um número entre {MIN_SLOT_USDT:g} e 1.000.000 USDT")
    slots_in = raw.get("slots")
    if not isinstance(slots_in, list) or not (1 <= len(slots_in) <= MAX_SLOTS):
        raise ValueError(f"informe de 1 a {MAX_SLOTS} moedas")
    slots, seen = [], set()
    for i, sl in enumerate(slots_in, 1):
        if not isinstance(sl, dict):
            raise ValueError(f"moeda {i}: formato inválido")
        sym = str(sl.get("symbol", "")).strip().upper()
        cap = sl.get("capital")
        if sym != "AUTO" and not SYMBOL_RE.match(sym):
            raise ValueError(f"moeda {i}: use um par USDT (ex.: SOLUSDT) ou 'auto'")
        if isinstance(cap, bool) or not isinstance(cap, (int, float)) or cap < MIN_SLOT_USDT:
            raise ValueError(f"moeda {i}: capital mínimo de {MIN_SLOT_USDT:g} USDT")
        if sym != "AUTO":
            if sym in seen:
                raise ValueError(f"moeda repetida: {sym}")
            seen.add(sym)
        slots.append({"symbol": "auto" if sym == "AUTO" else sym, "capital": round(float(cap), 2)})
    if sum(s["capital"] for s in slots) > total + 1e-9:
        raise ValueError("a soma do capital das moedas passa do capital total")
    return {"mode": mode, "capital_usdt": round(float(total), 2), "slots": slots,
            "live_confirmed": bool(raw.get("live_confirmed", False))}


def save(s):
    _write_atomic(SETTINGS_PATH, s, 0o644)


# ------------------------------------------------------------------ chaves
def load_secrets():
    if not os.path.exists(SECRETS_PATH):
        return {}
    try:
        with open(SECRETS_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_secrets(d):
    _write_atomic(SECRETS_PATH, d, 0o600)


def set_keys(env, key, secret):
    d = load_secrets()
    d[env] = {"key": key, "secret": secret}
    save_secrets(d)


def remove_keys(env):
    d = load_secrets()
    d.pop(env, None)
    save_secrets(d)


def get_keys(mode):
    """(chave, segredo) do modo: variável de ambiente primeiro, depois secrets.json."""
    prefix = "BINANCE_TESTNET" if mode == "testnet" else "BINANCE"
    k, s = os.environ.get(f"{prefix}_API_KEY"), os.environ.get(f"{prefix}_API_SECRET")
    if k and s:
        return k, s
    e = load_secrets().get(mode) or {}
    return e.get("key"), e.get("secret")


def key_status(env):
    if env == "openrouter":
        k = os.environ.get("OPENROUTER_API_KEY") or (load_secrets().get("openrouter") or {}).get("key")
    else:
        k, _ = get_keys(env)
    return {"set": bool(k), "last4": k[-4:] if k else None}
