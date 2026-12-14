# -*- coding: utf-8 -*-
"""Elküldött e-Üzenetek + pontos beszélgetés-lánc (Kaneo #197).

A KRÉTA eAdmin postaláda-válasza a beérkezett mellett az **elküldött**
elemeket is tartalmazza (`tipus.kod == "ELKULDOTT"`). Ezeket külön táblában
tároljuk, hogy a meglévő `uzenetek` (beérkezett) alapú számlálók, digest,
kereső és statisztikák változatlanok maradjanak.

A válasz-elemben a KRÉTA explicit kapcsolatot ad:
  - `uzenet.elozoUzenetAzonosito` — a szülő üzenet azonosítója,
  - `uzenet.beszelgetesAzonosito` — a beszélgetés azonosítója.
Az eredeti (szülő) üzenetnél a `beszelgetesAzonosito` még hiányzik; ilyenkor a
saját `uzenet_id`-ja a thread-kulcs, amit a válasz `beszelgetesAzonosito`-ja
ugyanúgy ad. Tárgy-heurisztika nincs: a régi, mező nélküli üzenetek önálló
szálak maradnak.
"""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime

import kreta_tanev
from kreta_api import message_body_from_detail, safe_fajlnev
from kreta_paths import CSATOLMANYOK_DIR, DB_FILE

KULDOTT_TABLE = "uzenetek_kuldott"

# Az `uzenetek` tábla additív oszlopai (a meglévő olvasókat nem érintik).
_UZENETEK_OSZLOPOK = (
    ("uzenet_id", "TEXT"),
    ("posta_id", "TEXT"),
    ("irany", "TEXT DEFAULT 'BEERKEZETT'"),
    ("elozo_uzenet_id", "TEXT"),
    ("beszelgetes_id", "TEXT"),
    ("cimzettlista", "TEXT"),
    ("statusz", "TEXT"),
    ("cimzett_elrejtve", "INTEGER DEFAULT 0"),
)


def _table_columns(conn, table):
    try:
        return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    except sqlite3.Error:
        return set()


def ensure_schema(conn) -> None:
    """v15 séma: elküldött tábla + a beérkezett oldal thread-mezői (idempotens)."""
    cur = conn.cursor()
    columns = _table_columns(conn, "uzenetek")
    if columns:
        for name, decl in _UZENETEK_OSZLOPOK:
            if name not in columns:
                cur.execute(f"ALTER TABLE uzenetek ADD COLUMN {name} {decl}")
                print(f"[Migráció] 'uzenetek.{name}' oszlop hozzáadva.")
    cur.execute(f"""
        CREATE TABLE IF NOT EXISTS {KULDOTT_TABLE} (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            diak_nev TEXT NOT NULL,
            irany TEXT DEFAULT 'ELKULDOTT',
            posta_id TEXT,
            uzenet_id TEXT,
            elozo_uzenet_id TEXT,
            beszelgetes_id TEXT,
            felado TEXT,
            cimzettlista TEXT,
            targy TEXT,
            idopont TEXT,
            szoveg TEXT,
            statusz TEXT,
            csatolmany_nev TEXT,
            csatolmany_id TEXT,
            csatolmany_utvonal TEXT,
            csatolmany_proba INTEGER DEFAULT 0,
            torolt INTEGER DEFAULT 0,
            torolve_eszlelve TEXT,
            letrehozva TEXT,
            tanev TEXT,
            tanev_forras TEXT,
            UNIQUE(diak_nev, posta_id)
        )
    """)
    # A már v15-tel létrehozott tábláknál idempotens oszlop-hozzáadás.
    kuldott_columns = _table_columns(conn, KULDOTT_TABLE)
    if "csatolmany_id" not in kuldott_columns:
        cur.execute(f"ALTER TABLE {KULDOTT_TABLE} ADD COLUMN csatolmany_id TEXT")
        print(f"[Migráció] '{KULDOTT_TABLE}.csatolmany_id' oszlop hozzáadva.")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_uzenetek_diak_uzenet_id"
                " ON uzenetek(diak_nev, uzenet_id)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_uzenetek_diak_beszelgetes"
                " ON uzenetek(diak_nev, beszelgetes_id)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_uzenetek_kuldott_diak_idopont"
                f" ON {KULDOTT_TABLE}(diak_nev, idopont)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_uzenetek_kuldott_diak_uzenet_id"
                f" ON {KULDOTT_TABLE}(diak_nev, uzenet_id)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_uzenetek_kuldott_diak_beszelgetes"
                f" ON {KULDOTT_TABLE}(diak_nev, beszelgetes_id)")
    conn.commit()


def _json_text(value) -> str:
    if value is None or value == "":
        return ""
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        return ""


def _load_json(value, default):
    if not value:
        return default
    if isinstance(value, (list, dict)):
        return value
    try:
        data = json.loads(value)
        return data if isinstance(data, (list, dict)) else default
    except (TypeError, ValueError):
        return default


def thread_key(row) -> str:
    """A thread kulcsa: a KRÉTA beszélgetés-azonosítója vagy a saját üzenet-ID."""
    keys = row.keys() if hasattr(row, "keys") else row
    def get(name):
        return str(row[name] or "").strip() if name in keys else ""
    return get("beszelgetes_id") or get("uzenet_id")


def parse_idopont(value) -> datetime:
    """A KRÉTA/helyi dátumformátumok parse-olása (rendezéshez)."""
    text = str(value or "").strip()
    if not text:
        return datetime.min
    for fmt in ("%Y. %m. %d. %H:%M", "%Y. %m. %d. %H:%M:%S",
                "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S",
                "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return datetime.min


def _row_message(row, forras: str) -> dict:
    keys = row.keys()
    cimzettek = _load_json(row["cimzettlista"] if "cimzettlista" in keys else "", [])
    if not isinstance(cimzettek, list):
        cimzettek = []
    cimzett = ", ".join(str(c.get("nev") or "").strip()
                        for c in cimzettek if isinstance(c, dict) and c.get("nev"))
    return {
        "forras": forras,
        "id": row["id"],
        "diak_nev": row["diak_nev"] if "diak_nev" in keys else "",
        "irany": ("ELKULDOTT" if forras == "kuldott"
                  else "BEERKEZETT"),
        "uzenet_id": str(row["uzenet_id"] or "") if "uzenet_id" in keys else "",
        "posta_id": str(row["posta_id"] or "") if "posta_id" in keys else "",
        "elozo_uzenet_id": (str(row["elozo_uzenet_id"] or "")
                            if "elozo_uzenet_id" in keys else ""),
        "beszelgetes_id": (str(row["beszelgetes_id"] or "")
                           if "beszelgetes_id" in keys else ""),
        "felado": row["felado"] if "felado" in keys else "",
        "cimzett": cimzett,
        "cimzettlista": cimzettek,
        "targy": row["targy"] if "targy" in keys else "",
        "idopont": row["idopont"] if "idopont" in keys else "",
        "szoveg": row["szoveg"] if "szoveg" in keys else "",
        "statusz": _load_json(row["statusz"] if "statusz" in keys else "", {}),
        "csatolmany_nev": (row["csatolmany_nev"] if "csatolmany_nev" in keys else ""),
        "csatolmany_id": (str(row["csatolmany_id"] or "")
                          if "csatolmany_id" in keys else ""),
        "csatolmany_utvonal": (row["csatolmany_utvonal"]
                               if "csatolmany_utvonal" in keys else ""),
        "torolt": bool(row["torolt"]) if "torolt" in keys else False,
    }


def _thread_rows(conn, diak_nev: str, key: str) -> list[dict]:
    if not key:
        return []
    rows = []
    for table, forras in (("uzenetek", "beerkezett"), (KULDOTT_TABLE, "kuldott")):
        columns = _table_columns(conn, table)
        if not columns:
            continue
        where_besz = ("COALESCE(NULLIF(TRIM(beszelgetes_id), ''), uzenet_id) = ?"
                      if "beszelgetes_id" in columns else "uzenet_id = ?")
        try:
            found = conn.execute(
                f"SELECT * FROM {table} WHERE diak_nev = ? AND {where_besz}",
                (diak_nev, key)).fetchall()
        except sqlite3.Error:
            found = []
        for row in found:
            rows.append(_row_message(row, forras))
    rows.sort(key=lambda m: (parse_idopont(m.get("idopont")),
                             m.get("forras") != "beerkezett", m.get("id") or 0))
    return rows


def _anchor(conn, diak_nev: str, forras: str, local_id: int):
    table = KULDOTT_TABLE if forras == "kuldott" else "uzenetek"
    columns = _table_columns(conn, table)
    if not columns:
        return None
    try:
        return conn.execute(
            f"SELECT * FROM {table} WHERE id = ? AND diak_nev = ?",
            (local_id, diak_nev)).fetchone()
    except sqlite3.Error:
        return None


def thread_of(conn, diak_nev: str, forras: str, local_id: int) -> dict | None:
    """Egy üzenet beszélgetés-lánca, a KRÉTA explicit ID-i alapján."""
    anchor = _anchor(conn, diak_nev, forras, local_id)
    if anchor is None:
        return None
    key = thread_key(anchor)
    if not key and "elozo_uzenet_id" in anchor.keys():
        key = str(anchor["elozo_uzenet_id"] or "").strip()
    rows = _thread_rows(conn, diak_nev, key)
    if not rows:
        rows = [_row_message(anchor, forras)]
    # Hiányzó gyökér: a válasz szülője (vagy a beszélgetés-azonosító) nincs a
    # helyi postaládában. Ilyenkor a válasz önállóan, jelzéssel jelenik meg.
    gyoker = key
    if "elozo_uzenet_id" in anchor.keys() and anchor["elozo_uzenet_id"]:
        gyoker = str(anchor["elozo_uzenet_id"] or "").strip()
    root_van = any(str(r.get("uzenet_id") or "") == gyoker for r in rows)
    if not root_van and gyoker and gyoker != str(anchor["uzenet_id"] or ""):
        hianyzo = True
    elif not root_van and gyoker and str(anchor["uzenet_id"] or "") == gyoker:
        hianyzo = False
    else:
        hianyzo = False
    return {"kulcs": key, "hianyzo_gyoker": bool(hianyzo), "uzenetek": rows}


def _annotate_sent(conn, diak_nev: str | None, rows) -> dict:
    """Válasz-szám, thread-méret és hiányzó gyökér az elküldött sorokhoz."""
    cache = {}
    result = {}
    for row in rows:
        row_diak = (row["diak_nev"] if "diak_nev" in row.keys() and row["diak_nev"]
                    else diak_nev)
        key = thread_key(row)
        cache_key = (row_diak, key)
        if cache_key not in cache:
            cache[cache_key] = (_thread_rows(conn, row_diak, key) if key else [])
        thread = cache[cache_key]
        sent_at = parse_idopont(row["idopont"] if "idopont" in row.keys() else "")
        valasz = 0
        for msg in thread:
            if msg.get("irany") != "BEERKEZETT":
                continue
            if (str(msg.get("elozo_uzenet_id") or "")
                    == str(row["uzenet_id"] or "")):
                valasz += 1
            elif parse_idopont(msg.get("idopont")) > sent_at:
                valasz += 1
        root = str(row["beszelgetes_id"] or row["uzenet_id"] or "").strip()
        root_van = any(str(m.get("uzenet_id") or "") == root for m in thread)
        result[row["id"]] = {
            "valasz_db": valasz,
            "beszelgetes_db": len(thread) if thread else 1,
            "hianyzo_gyoker": bool(root and not root_van
                                     and root != str(row["uzenet_id"] or "")),
        }
    return result


def sent_rows(conn, diak_nev: str | None, include_deleted=False, limit=500) -> list[dict]:
    """Az elküldött üzenetek listája a válasz-számmal együtt."""
    ensure_schema(conn)
    where = "1 = 1"
    params = []
    if diak_nev:
        where += " AND diak_nev = ?"
        params.append(diak_nev)
    if not include_deleted:
        where += " AND COALESCE(torolt, 0) = 0"
    rows = conn.execute(
        f"SELECT * FROM {KULDOTT_TABLE} WHERE {where}"
        " ORDER BY idopont DESC, id DESC LIMIT ?",
        (*params, int(limit))).fetchall()
    annotations = _annotate_sent(conn, diak_nev, rows)
    result = []
    for row in rows:
        msg = _row_message(row, "kuldott")
        msg.update(annotations.get(row["id"], {}))
        result.append(msg)
    return result


def received_annotations(conn, diak_nev: str | None, rows) -> dict:
    """A beérkezett sorokhoz: van-e beszélgetés, hány elküldött válasz tartozik."""
    cache = {}
    result = {}
    for row in rows:
        row_diak = (row["diak_nev"] if "diak_nev" in row.keys() and row["diak_nev"]
                    else diak_nev)
        key = thread_key(row)
        if not key:
            result[row["id"]] = {"beszelgetes_db": 0, "valasz_db": 0}
            continue
        cache_key = (row_diak, key)
        if cache_key not in cache:
            cache[cache_key] = _thread_rows(conn, row_diak, key)
        thread = cache[cache_key]
        valasz_erre = None
        for msg in thread:
            if (msg.get("irany") == "ELKULDOTT"
                    and str(msg.get("elozo_uzenet_id") or "")
                    == str(row["uzenet_id"] or "")):
                valasz_erre = {"forras": "kuldott", "id": msg["id"]}
                break
        result[row["id"]] = {
            "beszelgetes_db": len(thread),
            "valasz_db": sum(1 for m in thread if m.get("irany") == "ELKULDOTT"),
            "valasz_erre": valasz_erre,
        }
    return result


def _unique_path(path: str) -> str:
    """Létező fájlnevet nem ír felül: `nev.pdf` -> `nev (2).pdf`."""
    if not os.path.exists(path):
        return path
    stem, ext = os.path.splitext(path)
    index = 2
    while os.path.exists(f"{stem} ({index}){ext}"):
        index += 1
    return f"{stem} ({index}){ext}"


def _save_attachment(diak_nev: str, filename: str, content: bytes):
    """Az elküldött csatolmány helyi mentése a data kötetre.

    A beérkezett mellékletekhez hasonlóan a
    `CSATOLMANYOK_DIR/<diák>/kuldott/` alá kerül; a DB-be a könyvtárhoz
    viszonyított relatív út megy. Visszaad: `(mentett_név, relatív_út)`.
    """
    target_dir = os.path.join(CSATOLMANYOK_DIR, diak_nev.replace(" ", "_"), "kuldott")
    os.makedirs(target_dir, exist_ok=True)
    path = _unique_path(os.path.join(target_dir, safe_fajlnev(filename)))
    with open(path, "wb") as handle:
        handle.write(content)
    return (os.path.basename(path),
            os.path.relpath(path, CSATOLMANYOK_DIR).replace("\\", "/"))


def sync_sent(diak_nev: str, items, client=None, max_detail=10,
              max_attachments=5) -> int:
    """Az elküldött üzenetek UPSERT-je (a KRÉTA a legfőbb adatforrás)."""
    if not items:
        return 0
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    try:
        ensure_schema(conn)
        uj = 0
        detail_db = 0
        attachment_db = 0
        for item in items:
            posta = str(item.get("posta_id") or "").strip()
            if not posta:
                continue
            uzenet = str(item.get("uzenet_id") or "").strip()
            existing = conn.execute(
                f"SELECT * FROM {KULDOTT_TABLE} WHERE diak_nev = ? AND posta_id = ?",
                (diak_nev, posta)).fetchone()
            if existing is None and uzenet:
                existing = conn.execute(
                    f"SELECT * FROM {KULDOTT_TABLE} WHERE diak_nev = ? AND uzenet_id = ?",
                    (diak_nev, uzenet)).fetchone()

            szoveg = str(item.get("szoveg") or "")
            statusz = item.get("statusz") or {}
            if (client is not None and detail_db < max_detail
                    and (existing is None or not existing["szoveg"]
                         or not existing["statusz"])):
                try:
                    detail = client.fetch_message_detail(posta)
                    teljes = message_body_from_detail(detail)
                    if len(teljes) > len(szoveg):
                        szoveg = teljes
                    inner = detail.get("uzenet") if isinstance(detail, dict) else {}
                    if isinstance(inner, dict) and inner.get("statusz"):
                        statusz = inner.get("statusz")
                    detail_db += 1
                except Exception:  # noqa: BLE001 — a lista adataival is menthető
                    pass

            idopont = str(item.get("idopont") or "")
            tanev = kreta_tanev.tanev_of(idopont) if idopont else ""
            torolt = 1 if item.get("torolt") else 0
            torolve = (datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                       if torolt and (existing is None or not existing["torolve_eszlelve"])
                       else (existing["torolve_eszlelve"] if existing else None))
            csatolmanyok = item.get("csatolmanyok") or []
            csatolmany_id = str(item.get("csatolmany_id") or "")
            if (not csatolmany_id and csatolmanyok
                    and isinstance(csatolmanyok[0], dict)):
                csatolmany_id = str(csatolmanyok[0].get("azonosito") or "")
            csatolmany_nev = str(item.get("csatolmany_nev") or "")
            csatolmany_utvonal = str(item.get("csatolmany_utvonal") or "")
            csatolmany_proba = 0
            if existing is not None:
                csatolmany_utvonal = (str(existing["csatolmany_utvonal"] or "")
                                      or csatolmany_utvonal)
                csatolmany_proba = int(existing["csatolmany_proba"] or 0)
            if existing is not None and csatolmany_utvonal:
                if os.path.exists(os.path.join(CSATOLMANYOK_DIR, csatolmany_utvonal)):
                    csatolmany_nev = (str(existing["csatolmany_nev"] or "")
                                      or csatolmany_nev)
                else:
                    csatolmany_utvonal = ""  # eltűnt fájl -> újra letöltjük
            if (client is not None and csatolmany_id
                    and attachment_db < max_attachments
                    and csatolmany_proba < 3
                    and (not csatolmany_utvonal
                         or not os.path.exists(os.path.join(
                             CSATOLMANYOK_DIR, csatolmany_utvonal)))):
                try:
                    content, _ctype = client.download_attachment(int(csatolmany_id))
                    csatolmany_nev, csatolmany_utvonal = _save_attachment(
                        diak_nev, csatolmany_nev or f"csatolmany_{csatolmany_id}",
                        content)
                    csatolmany_proba = 0
                    attachment_db += 1
                except Exception:  # noqa: BLE001 — a lista adataival is menthető
                    csatolmany_proba = min(3, csatolmany_proba + 1)
            values = (
                uzenet,
                str(item.get("elozo_uzenet_id") or ""),
                str(item.get("beszelgetes_id") or ""),
                str(item.get("felado") or ""),
                _json_text(item.get("cimzettlista") or []),
                str(item.get("targy") or ""),
                idopont,
                szoveg,
                _json_text(statusz),
                csatolmany_nev,
                csatolmany_id,
                csatolmany_utvonal,
                csatolmany_proba,
                torolt,
                torolve,
                tanev,
                kreta_tanev.TANEV_FORRAS_SZAMITOTT,
            )
            if existing is None:
                conn.execute(
                    f"INSERT INTO {KULDOTT_TABLE}"
                    " (diak_nev, posta_id, uzenet_id, elozo_uzenet_id, beszelgetes_id,"
                    "  felado, cimzettlista, targy, idopont, szoveg, statusz,"
                    "  csatolmany_nev, csatolmany_id, csatolmany_utvonal,"
                    "  csatolmany_proba, torolt, torolve_eszlelve, tanev,"
                    "  tanev_forras, irany, letrehozva)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
                    "         'ELKULDOTT', ?)",
                    (diak_nev, posta, *values,
                     datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
                uj += 1
            else:
                conn.execute(
                    f"UPDATE {KULDOTT_TABLE} SET"
                    "  posta_id = ?, uzenet_id = ?, elozo_uzenet_id = ?,"
                    "  beszelgetes_id = ?, felado = ?, cimzettlista = ?, targy = ?,"
                    "  idopont = ?, szoveg = ?, statusz = ?, csatolmany_nev = ?,"
                    "  csatolmany_id = ?, csatolmany_utvonal = ?,"
                    "  csatolmany_proba = ?, torolt = ?, torolve_eszlelve = ?,"
                    "  tanev = ?, tanev_forras = ?, irany = 'ELKULDOTT'"
                    " WHERE id = ?",
                    (posta, *values, existing["id"]))
        conn.commit()
        return uj
    finally:
        conn.close()


def backfill_received(diak_nev: str, items) -> int:
    """A beérkezett sorok thread-mezőinek pótlása a listából (posta_id alapján)."""
    if not items:
        return 0
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    try:
        ensure_schema(conn)
        columns = _table_columns(conn, "uzenetek")
        if not columns:
            return 0
        darab = 0
        for item in items:
            posta = str(item.get("posta_id") or "").strip()
            if not posta:
                continue
            cur = conn.execute(
                "UPDATE uzenetek SET uzenet_id = ?, elozo_uzenet_id = ?,"
                " beszelgetes_id = ?, cimzettlista = ?, statusz = ?,"
                " cimzett_elrejtve = ?, irany = 'BEERKEZETT'"
                " WHERE diak_nev = ? AND posta_id = ?",
                (str(item.get("uzenet_id") or ""),
                 str(item.get("elozo_uzenet_id") or ""),
                 str(item.get("beszelgetes_id") or ""),
                 _json_text(item.get("cimzettlista") or []),
                 _json_text(item.get("statusz") or {}),
                 1 if item.get("cimzett_elrejtve") else 0,
                 diak_nev, posta))
            darab += cur.rowcount
        conn.commit()
        return darab
    finally:
        conn.close()
