# -*- coding: utf-8 -*-
"""Házi feladat mellékletek (KRÉTA mobil API).

A KRÉTA `/sajat/HaziFeladatok` lista **nem** tartalmazza a mellékleteket; azokat
a `/sajat/HaziFeladatok/{Uid}` részlet adja (`Csatolmanyok`: `Uid`, `Nev`,
`Tipus`). A fájl bájtait a `/sajat/Csatolmany/{Uid}` végpont adja vissza.

Ez a modul csak a **sémát és a DB-műveleteket** tartalmazza, hogy a scraper
(`kreta_playwright`) és a Flask migrációs lánca (`kreta_db`) ugyanazt használja.
A letöltés/mentés a scraperben történik (ott van a kliens és a
`CSATOLMANYOK_DIR`).

Táblák:
- `esemenyek.csatolmany_ellenorizve` — 1, ha a házi részletét már lekérdeztük
  (akkor is, ha nincs melléklete); így nem kérdezzük le újra minden futásnál.
- `esemeny_csatolmanyok` — eseményenként több melléklet; a `kreta_uid` a KRÉTA
  `Csatolmanyok[].Uid`, a `(diak_nev, kreta_uid)` egyedi. Az `utvonal` a
  `CSATOLMANYOK_DIR`-hez viszonyított relatív út, amíg nincs letöltve: üres.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime

# A letöltési kísérletek felső korlátja (mint az üzeneteknél): 3 után nem
# próbálkozik tovább, hogy egy tartósan hibás fájl ne generáljon végtelen kört.
MAX_PROBA = 3


def ensure_schema(conn) -> None:
    """A v13 séma idempotens létrehozása (oszlop + tábla + indexek)."""
    cur = conn.cursor()
    cur.execute("PRAGMA table_info(esemenyek)")
    oszlopok = [row[1] for row in cur.fetchall()]
    if "csatolmany_ellenorizve" not in oszlopok:
        cur.execute(
            "ALTER TABLE esemenyek ADD COLUMN csatolmany_ellenorizve INTEGER DEFAULT 0")
    cur.execute("""
        CREATE TABLE IF NOT EXISTS esemeny_csatolmanyok (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            esemeny_id INTEGER NOT NULL,
            diak_nev TEXT,
            kreta_uid TEXT NOT NULL,
            fajlnev TEXT,
            utvonal TEXT,
            proba INTEGER DEFAULT 0,
            letrehozva TEXT,
            UNIQUE(diak_nev, kreta_uid)
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_esemeny_csatolmanyok_esemeny"
                " ON esemeny_csatolmanyok(esemeny_id)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_esemeny_csatolmanyok_diak"
                " ON esemeny_csatolmanyok(diak_nev)")
    conn.commit()


def attachments_for_event(conn, esemeny_id):
    """Egy esemény mellékletei (a letöltés állapotával együtt)."""
    rows = conn.execute(
        "SELECT id, esemeny_id, diak_nev, kreta_uid, fajlnev, utvonal, proba"
        " FROM esemeny_csatolmanyok WHERE esemeny_id = ? ORDER BY id",
        (esemeny_id,)).fetchall()
    return [
        {
            "id": r[0],
            "esemeny_id": r[1],
            "diak_nev": r[2],
            "kreta_uid": r[3],
            "nev": r[4] or "",
            "utvonal": r[5] or "",
            "proba": r[6] or 0,
        }
        for r in rows
    ]


def attachment_counts(conn, esemeny_ids) -> dict:
    """`{esemeny_id: mellékletek száma}` — a lista/table gyors jelzéséhez."""
    if not esemeny_ids:
        return {}
    counts: dict[int, int] = {}
    ids = list(dict.fromkeys(int(i) for i in esemeny_ids))
    # Az SQLite változó-korlátja miatt szeleteljük (biztonságosan 500-asával).
    for start in range(0, len(ids), 500):
        chunk = ids[start:start + 500]
        placeholders = ",".join("?" for _ in chunk)
        rows = conn.execute(
            f"SELECT esemeny_id, COUNT(*) FROM esemeny_csatolmanyok"
            f" WHERE esemeny_id IN ({placeholders}) GROUP BY esemeny_id",
            chunk).fetchall()
        for esemeny_id, darab in rows:
            counts[int(esemeny_id)] = int(darab)
    return counts


def replace_attachments(conn, esemeny_id, diak_nev, attachments) -> list:
    """A házi mellékleteinek szinkronizálása a KRÉTA részlet alapján.

    `attachments`: `[{"uid": "...", "nev": "..."}]`. A meglévő sorokat a
    `(diak_nev, kreta_uid)` kulcs frissíti (megtartja a letöltött `utvonal`-at),
    az eltűnt mellékletek sorai törlődnek. A fájlokat nem töröljük a lemezről
    (a következő letöltés úgyis egyedi nevet kap), így egy téves API-válasz nem
    okoz adatvesztést.

    Visszaad: a sorok rekordjai (`id`, `kreta_uid`, `fajlnev`, `utvonal`).
    """
    cur = conn.cursor()
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    megtartott = []
    for item in attachments or []:
        uid = str((item or {}).get("uid") or "").strip()
        if not uid:
            continue
        nev = str((item or {}).get("nev") or "").strip() or f"csatolmany_{uid}"
        sor = cur.execute(
            "SELECT id FROM esemeny_csatolmanyok"
            " WHERE diak_nev = ? AND kreta_uid = ?",
            (diak_nev, uid)).fetchone()
        if sor:
            cur.execute(
                "UPDATE esemeny_csatolmanyok SET esemeny_id = ?, fajlnev = ?"
                " WHERE id = ?",
                (esemeny_id, nev, sor[0]))
            megtartott.append(sor[0])
        else:
            cur.execute(
                "INSERT INTO esemeny_csatolmanyok"
                " (esemeny_id, diak_nev, kreta_uid, fajlnev, utvonal, proba, letrehozva)"
                " VALUES (?, ?, ?, ?, '', 0, ?)",
                (esemeny_id, diak_nev, uid, nev, now))
            megtartott.append(cur.lastrowid)

    if megtartott:
        placeholders = ",".join("?" for _ in megtartott)
        cur.execute(
            f"DELETE FROM esemeny_csatolmanyok WHERE esemeny_id = ?"
            f" AND id NOT IN ({placeholders})",
            (esemeny_id, *megtartott))
    else:
        cur.execute("DELETE FROM esemeny_csatolmanyok WHERE esemeny_id = ?",
                    (esemeny_id,))
    conn.commit()
    return attachments_for_event(conn, esemeny_id)


def mark_checked(conn, esemeny_id) -> None:
    """Jelöli, hogy a házi részletét (és így a mellékleteit) már láttuk."""
    conn.execute(
        "UPDATE esemenyek SET csatolmany_ellenorizve = 1 WHERE id = ?",
        (esemeny_id,))
    conn.commit()


def unchecked_homeworks(conn, diak_nev, limit: int = 15):
    """A még nem ellenőrzött, KRÉTA-azonosítóval rendelkező házik.

    A legújabb sorok elöl (id szerint csökkenő), hogy az új/most kapott házik
    mellékletei azonnal sorra kerüljenek; a régebbiek a következő futásokon.
    """
    return conn.execute(
        "SELECT id, kreta_id FROM esemenyek"
        " WHERE diak_nev = ? AND esemeny_tipus = 'Házi feladat'"
        "   AND COALESCE(kreta_id, '') != ''"
        "   AND COALESCE(csatolmany_ellenorizve, 0) = 0"
        " ORDER BY id DESC LIMIT ?",
        (diak_nev, int(limit))).fetchall()


def missing_downloads(conn, diak_nev, limit: int = 10):
    """A még le nem töltött (vagy hibás) mellékletek, legfeljebb 3 próbáig."""
    return conn.execute(
        "SELECT id, esemeny_id, kreta_uid, fajlnev"
        " FROM esemeny_csatolmanyok"
        " WHERE diak_nev = ? AND COALESCE(utvonal, '') = ''"
        "   AND COALESCE(proba, 0) < ?"
        " ORDER BY id DESC LIMIT ?",
        (diak_nev, MAX_PROBA, int(limit))).fetchall()


def set_downloaded(conn, row_id, utvonal: str) -> None:
    conn.execute(
        "UPDATE esemeny_csatolmanyok SET utvonal = ?, proba = 0 WHERE id = ?",
        (utvonal, row_id))
    conn.commit()


def note_failed(conn, row_id) -> None:
    conn.execute(
        "UPDATE esemeny_csatolmanyok SET proba = COALESCE(proba, 0) + 1"
        " WHERE id = ?", (row_id,))
    conn.commit()


def delete_for_event(conn, esemeny_id) -> None:
    """Az esemény törlésekor a melléklet-sorok is törlődnek (fájl maradhat).

    Nem commitol: a hívó (`save_esemenyek_by_type`) tranzakciójában fut, hogy
    egy hibás mentés ne hagyjon félkész törlést.
    """
    conn.execute("DELETE FROM esemeny_csatolmanyok WHERE esemeny_id = ?",
                 (esemeny_id,))
