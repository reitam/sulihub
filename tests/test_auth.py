# -*- coding: utf-8 -*-
"""Fail-closed config-kezelés (Kaneo #137) — temp konfigurációval.

A basic auth (#16) kikerült; a belépés a #171 fiók-alapú rendszere
(`AUTH.FIOKOK`), amit a `test_felhasznalok.py` fed le. Itt csak azt
ellenőrizzük, hogy egy **meglévő, de érvénytelen** config nem nyitja ki
csendben a felületet: a védett végpontok 503-at adnak.
"""
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
work = tempfile.mkdtemp(prefix="kreta_auth_")
db = os.path.join(work, "kreta_adatok.db")
config_path = os.path.join(work, "config.json")
os.environ.update({
    "KRETA_DATA_DIR": work,
    "KRETA_DB_FILE": db,
    "KRETA_CONFIG_FILE": config_path,
    "KRETA_LOG_FILE": os.path.join(work, "sync.log"),
    "KRETA_CSATOLMANYOK_DIR": os.path.join(work, "csat"),
    "KRETA_SCHEDULER_STATE_FILE": os.path.join(work, "scheduler_state.json"),
})
sys.path.insert(0, str(ROOT))
import app as kreta  # noqa: E402

_hibak = []


def ok(cond, msg):
    print(("  OK   " if cond else "  HIBA ") + msg)
    if not cond:
        _hibak.append(msg)


def write_config(fiokok=False):
    cfg = {"AUTH": {"FIOKOK": fiokok}, "STUDENTS": []}
    with open(config_path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False)


kreta.init_db_extensions()
client = kreta.app.test_client()

print("1) hiányzó config -> nyitott (nincs beállítva)")
if os.path.exists(config_path):
    os.remove(config_path)
ok(client.get("/").status_code == 200, "hiányzó config mellett a felület elérhető")
ok(client.get("/health").status_code == 200, "hiányzó config mellett a /health nyitott")

print("\n2) érvénytelen JSON -> 503 (fail-closed)")
with open(config_path, "w", encoding="utf-8") as f:
    f.write("{nem json")
ok(client.get("/").status_code == 503, "érvénytelen JSON -> 503")
ok(client.get("/health").status_code == 200, "érvénytelen JSON mellett a /health nyitott")
api = client.get("/api/esemenyek")
ok(api.status_code == 503, f"API is 503 érvénytelen JSON mellett ({api.status_code})")

print("\n3) nem objektum gyökér -> 503")
with open(config_path, "w", encoding="utf-8") as f:
    f.write('["nem", "objektum"]')
ok(client.get("/").status_code == 503, "nem objektum gyökér -> 503")

print("\n4) nem objektum AUTH blokk -> 503")
with open(config_path, "w", encoding="utf-8") as f:
    json.dump({"AUTH": "fiokok", "STUDENTS": []}, f, ensure_ascii=False)
ok(client.get("/").status_code == 503, "nem objektum AUTH -> 503")

print("\n5) helyreállított config -> újra nyitott")
write_config(False)
ok(client.get("/").status_code == 200, "FIOKOK=false mellett a felület elérhető")
ok(client.get("/health").status_code == 200, "a /health továbbra is nyitott")

print("\nKÉSZ" if not _hibak else f"\nKÉSZ — {len(_hibak)} HIBA")
sys.exit(1 if _hibak else 0)
