"""Migra valores que você tinha mudado no config.json para config.local.json.
Uso (depois do git pull): python3 deploy/migrate_config.py ~/config.minha.json"""
import json, os, sys
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
old = json.load(open(os.path.expanduser(sys.argv[1]), encoding="utf-8"))
base = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8"))
diff = {k: v for k, v in old.items() if k in base and base[k] != v}
if diff:
    with open(os.path.join(HERE, "config.local.json"), "w", encoding="utf-8") as f:
        json.dump(diff, f, indent=2, ensure_ascii=False)
print("Valores seus preservados em config.local.json:", diff or "nenhum (já eram os padrões)")
