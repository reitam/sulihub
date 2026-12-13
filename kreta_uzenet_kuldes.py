# -*- coding: utf-8 -*-
"""KRÉTA e-Üzenet küldés: címzett-cache és audit (#192).

A KRÉTA eAdmin API-ból a címzettek **gyerekenként** (KRÉTA-fiókonként) érhetők
el; a címzettlisták ritkán változnak, ezért a `uzenet_cimzettek` táblában
cache-eljük őket (kézi/heti frissítés). A `uzenet_kuldes` tábla a **manuális**
küldések helyi auditja (a szöveget nem tárolja, csak a hosszát).

A küldés maga a `views_uzenet_kuldes`-ben történik; ez a modul csak a sémát és
a DB-műveleteket adja, hogy a scraper `init_db`-je és a migrációs lánc ugyanezt
használja.

Fontos: a címzettlistát **mindig a kiválasztott gyerek saját fiókjából** kell
lekérni és cache-elni — a gyerekek külön KRÉTA-fiókkal (és iskolával) rendelkeznek,
így a címzettek is eltérhetnek. A küldésnél a címzettet a gyerek cache-éből
ellenőrizzük, nem lehet más gyerek listájából választani.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime

# A KRÉTA eAdmin címzett-kategóriái, amelyeket az első verzió támogat.
# A `tipus_kod` az `adatszotarak/cimzetttipusok` megfelelő eleme (a küldés
# payloadjában a `tipus` mező).
KATEGORIAK = (
    {"kod": "TANAROK", "nev": "Tanárok", "tipus_kod": "TANAR",
     "endpoint": "kreta/alkalmazottak/tanar"},
    {"kod": "OSZTALYFONOKOK", "nev": "Osztályfőnökök", "tipus_kod": "OSZTALYFONOK",
     "endpoint": "kreta/alkalmazottak/oszalyfonok"},
    {"kod": "IGAZGATOSAG", "nev": "Igazgatóság", "tipus_kod": "IGAZGATOSAG",
     "endpoint": "kreta/alkalmazottak/igazgatosag"},
    {"kod": "ADMINISZTRATOROK", "nev": "Adminisztrátorok", "tipus_kod": "ADMIN",
     "endpoint": "kreta/alkalmazottak/adminisztrator"},
)
KATEGORIA_BY_KOD = {k["kod"]: k for k in KATEGORIAK}

# A heti cache: ennél régebbi címzettlistát a felület frissítésre ajánl.
CACHE_NAP = 7

TARGY_MAX = 120
SZOVEG_MAX = 5000


def ensure_schema(conn) -> None:
    """A v14 séma idempotens létrehozása (címzett-cache + audit)."""
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS uzenet_cimzettek (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            diak_nev TEXT NOT NULL,
            kategoria TEXT NOT NULL,
            kreta_azonosito INTEGER NOT NULL,
            idp_azonosito TEXT,
            nev TEXT,
            titulus TEXT,
            osztaly TEXT,
            tipus_json TEXT,
            frissitve TEXT,
            UNIQUE(diak_nev, kategoria, kreta_azonosito)
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_uzenet_cimzettek_diak"
                " ON uzenet_cimzettek(diak_nev, kategoria)")
    cur.execute("""
        CREATE TABLE IF NOT EXISTS uzenet_kuldes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            diak_nev TEXT,
            felhasznalo TEXT,
            kategoria TEXT,
            kreta_azonosito INTEGER,
            cimzett_nev TEXT,
            targy TEXT,
            szoveg_hossz INTEGER,
            csatolmany_db INTEGER DEFAULT 0,
            statusz TEXT,
            hiba TEXT,
            letrehozva TEXT
        )
    """)
    # A v14-en már létrehozott tábláknál idempotens oszlop-hozzáadás.
    cur.execute("PRAGMA table_info(uzenet_kuldes)")
    oszlopok = [row[1] for row in cur.fetchall()]
    if "csatolmany_db" not in oszlopok:
        cur.execute("ALTER TABLE uzenet_kuldes ADD COLUMN csatolmany_db INTEGER DEFAULT 0")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_uzenet_kuldes_diak"
                " ON uzenet_kuldes(diak_nev, letrehozva)")
    conn.commit()


def replace_recipients(conn, diak_nev: str, kategoria: str, entries, frissitve=None) -> int:
    """Egy gyerek + kategória címzettlistájának cseréje (teljes, idempotens).

    `entries`: `[{"kreta_azonosito", "idp_azonosito", "nev", "titulus",
    "osztaly", "tipus"}]`. A meglévő sorokat törli, majd beszúrja az újakat,
    így a kilépett tanár nem marad a listában.
    """
    if not frissitve:
        frissitve = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cur = conn.cursor()
    cur.execute("DELETE FROM uzenet_cimzettek WHERE diak_nev = ? AND kategoria = ?",
                (diak_nev, kategoria))
    darab = 0
    for item in entries or []:
        try:
            kreta_id = int(item.get("kreta_azonosito") or 0)
        except (TypeError, ValueError):
            continue
        nev = str(item.get("nev") or "").strip()
        if not kreta_id or not nev:
            continue
        cur.execute(
            "INSERT OR REPLACE INTO uzenet_cimzettek"
            " (diak_nev, kategoria, kreta_azonosito, idp_azonosito, nev,"
            "  titulus, osztaly, tipus_json, frissitve)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (diak_nev, kategoria, kreta_id,
             str(item.get("idp_azonosito") or ""),
             nev,
             str(item.get("titulus") or ""),
             str(item.get("osztaly") or ""),
             json.dumps(item.get("tipus") or {}, ensure_ascii=False),
             frissitve),
        )
        darab += 1
    conn.commit()
    return darab


def recipients(conn, diak_nev: str):
    """A cache-elt címzettek kategóriánként, a felületnek megfelelő alakban."""
    rows = conn.execute(
        "SELECT kategoria, kreta_azonosito, nev, titulus, osztaly, frissitve"
        " FROM uzenet_cimzettek WHERE diak_nev = ?"
        " ORDER BY kategoria, nev COLLATE NOCASE",
        (diak_nev,)).fetchall()
    kategoriak = []
    by_kod = {}
    for row in rows:
        kod = row["kategoria"]
        if kod not in by_kod:
            by_kod[kod] = {
                "kod": kod,
                "nev": (KATEGORIA_BY_KOD.get(kod) or {}).get("nev", kod),
                "cimzettek": [],
                "frissitve": row["frissitve"] or "",
            }
            kategoriak.append(by_kod[kod])
        by_kod[kod]["cimzettek"].append({
            "kreta_azonosito": row["kreta_azonosito"],
            "nev": row["nev"] or "",
            "titulus": row["titulus"] or "",
            "osztaly": row["osztaly"] or "",
        })
    frissitve = max((r["frissitve"] or "" for r in rows), default="")
    return kategoriak, frissitve


def cache_info(conn, diak_nev: str):
    """`(darab, frissitve)` — a felület stale-jelzéséhez."""
    row = conn.execute(
        "SELECT COUNT(*) AS darab, MAX(frissitve) AS frissitve"
        " FROM uzenet_cimzettek WHERE diak_nev = ?", (diak_nev,)).fetchone()
    return int(row["darab"] or 0), (row["frissitve"] or "")


def find_recipient(conn, diak_nev: str, kategoria: str, kreta_azonosito):
    """A kiválasztott címzett cache-sora (a küldés payloadjához)."""
    try:
        kreta_id = int(kreta_azonosito)
    except (TypeError, ValueError):
        return None
    row = conn.execute(
        "SELECT * FROM uzenet_cimzettek"
        " WHERE diak_nev = ? AND kategoria = ? AND kreta_azonosito = ?",
        (diak_nev, kategoria, kreta_id)).fetchone()
    if not row:
        return None
    try:
        tipus = json.loads(row["tipus_json"] or "{}")
    except ValueError:
        tipus = {}
    return {
        "kreta_azonosito": row["kreta_azonosito"],
        "azonosito": row["idp_azonosito"] or "",
        "nev": row["nev"] or "",
        "tipus": tipus,
    }


def log_send(conn, diak_nev, felhasznalo, kategoria, kreta_azonosito,
             cimzett_nev, targy, szoveg_hossz, statusz, hiba="",
             csatolmany_db=0) -> int:
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO uzenet_kuldes"
        " (diak_nev, felhasznalo, kategoria, kreta_azonosito, cimzett_nev,"
        "  targy, szoveg_hossz, csatolmany_db, statusz, hiba, letrehozva)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (diak_nev, felhasznalo, kategoria, kreta_azonosito, cimzett_nev,
         targy, int(szoveg_hossz or 0), int(csatolmany_db or 0),
         statusz, str(hiba or "")[:500],
         datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
    )
    conn.commit()
    return cur.lastrowid


def sent_messages(conn, diak_nev: str, limit: int = 20):
    rows = conn.execute(
        "SELECT id, diak_nev, cimzett_nev, targy, csatolmany_db, statusz,"
        " hiba, letrehozva"
        " FROM uzenet_kuldes"
        " WHERE (? = '' OR diak_nev = ?) ORDER BY id DESC LIMIT ?",
        (diak_nev, diak_nev, int(limit))).fetchall()
    return [dict(r) for r in rows]
