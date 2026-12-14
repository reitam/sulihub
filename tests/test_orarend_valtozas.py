# -*- coding: utf-8 -*-
"""
Kaneo #132 teszt: órarendváltozás-figyelés (terem/tanár/helyettesítés/elmaradás).

1) Séma v12: új oszlopok, `orarend_valtozas` tábla, idempotens migráció + `.bak`.
2) Diff: terem, tanár, helyettesítés, elmaradás; ismételt futás nem duplikál.
3) Flapping: ugyanazon a napon a visszaállás törli a bejegyzést.
4) Eltűnő/visszatérő óra.
5) Digest: egyetlen összevont sor, üres nap kezelése.
6) Többnapos változás: az eredeti érték marad a `regi_ertek`, az aktuális követi.
7) API: a heti naptár megkapja a változás-jelölést (`extendedProps.valtozasok`).
"""
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
work = Path(tempfile.mkdtemp(prefix="kreta_orv_"))
(work / "config.json").write_text(
    json.dumps({"SCHEDULER": {"ENABLED": False},
                "STUDENTS": [{"diak_nev": "Teszt", "active": False}]},
               ensure_ascii=False), encoding="utf-8")
os.environ.update({
    "KRETA_DATA_DIR": str(work),
    "KRETA_DB_FILE": str(work / "kreta_adatok.db"),
    "KRETA_CONFIG_FILE": str(work / "config.json"),
    "KRETA_LOG_FILE": str(work / "sync.log"),
    "KRETA_CSATOLMANYOK_DIR": str(work / "csat"),
    "PYTHONIOENCODING": "utf-8",
})
sys.path.insert(0, str(ROOT))

import kreta_playwright as k  # noqa: E402

k.init_db()

import kreta_api  # noqa: E402
import kreta_db  # noqa: E402
import kreta_digest  # noqa: E402
import kreta_orarend_valtozas as v  # noqa: E402

kreta_db.init_db_extensions()

_hibak = []


def ok(condition, message):
    print(("  OK   " if condition else "  HIBA ") + message)
    if not condition:
        _hibak.append(message)


def kapcsolat():
    conn = sqlite3.connect(k.DB_FILE)
    conn.row_factory = sqlite3.Row
    return conn


def sorok(tabla, diak):
    conn = kapcsolat()
    try:
        return [dict(r) for r in conn.execute(
            f"SELECT * FROM {tabla} WHERE diak_nev = ? ORDER BY id", (diak,))]
    finally:
        conn.close()


TODAY = date(2026, 12, 3)
NOW = datetime(2026, 12, 3, 10, 0, 0)
D = "2026-12-04"


def ora(uid, hour, terem="T1", tanar="Tanár A", allapot="", helyettes="",
        tantargy=None, nap=D):
    return {
        "start": f"{nap}T{hour:02d}:00:00",
        "end": f"{nap}T{hour:02d}:45:00",
        "title": tantargy or f"Tantárgy {hour}",
        "tanarNev": tanar,
        "teremNev": terem,
        "oraszam": hour,
        "kreta_id": uid,
        "allapot": allapot,
        "helyettes": helyettes,
    }


def ment(diak, orarend):
    return k.save_orarend_to_db(diak, orarend, now=NOW)


def ment_at(diak, orarend, now):
    return k.save_orarend_to_db(diak, orarend, now=now)


print(f"1) Séma v{kreta_db.SCHEMA_VERSION} és idempotens migráció")
ok(kreta_db.SCHEMA_VERSION >= 14, f"sémaverzió: {kreta_db.SCHEMA_VERSION}")
conn = kapcsolat()
oszlopok = {r[1] for r in conn.execute("PRAGMA table_info(orarend)").fetchall()}
ok({"kreta_id", "allapot", "helyettes", "ora_szam"} <= oszlopok,
   f"az orarend új oszlopai megvannak: {sorted(oszlopok)}")
ok(conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name=?",
                (v.TABLA,)).fetchone() is not None,
   f"a(z) {v.TABLA} tábla létrejött")
verzio = conn.execute(
    "SELECT value FROM app_meta WHERE key='schema_version'").fetchone()
ok(verzio and verzio[0] == str(kreta_db.SCHEMA_VERSION),
   f"app_meta.schema_version = {verzio[0] if verzio else 'nincs'}")

# A migráció előtti állapot szimulálása: v10 -> aktuális, .bak készül, idempotens.
conn.execute("UPDATE app_meta SET value='10' WHERE key='schema_version'")
conn.commit()
elotte = set(work.glob("kreta_adatok.db.bak-*"))
kreta_db.run_migrations(conn, backup=True)
utana = set(work.glob("kreta_adatok.db.bak-*"))
ok(len(utana) == len(elotte) + 1, "a migráció előtt .bak másolat készült")
verzio = conn.execute(
    "SELECT value FROM app_meta WHERE key='schema_version'").fetchone()
ok(verzio and verzio[0] == str(kreta_db.SCHEMA_VERSION),
   f"a migráció után séma v{kreta_db.SCHEMA_VERSION}")
kreta_db.run_migrations(conn, backup=True)
ok(len(set(work.glob("kreta_adatok.db.bak-*"))) == len(utana),
   "a második migráció idempotens (nincs új .bak)")
conn.close()

print("\n1b) v11 -> v12: a napi rekordok összevonása (eredeti + aktuális)")
mem = sqlite3.connect(":memory:")
mem.executescript(f"""
CREATE TABLE orarend (id INTEGER PRIMARY KEY AUTOINCREMENT);
CREATE TABLE {v.TABLA} (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    diak_nev TEXT NOT NULL, tanev TEXT NOT NULL DEFAULT '',
    rogzites_nap TEXT NOT NULL, nap TEXT NOT NULL,
    ora_sorszam INTEGER DEFAULT 0, tantargy TEXT DEFAULT '',
    kulcs TEXT NOT NULL, valtozas_tipus TEXT NOT NULL,
    regi_ertek TEXT DEFAULT '', uj_ertek TEXT DEFAULT '',
    letrehozva TEXT NOT NULL
);
CREATE UNIQUE INDEX idx_{v.TABLA}_egyedi
    ON {v.TABLA}(diak_nev, rogzites_nap, kulcs, valtozas_tipus);
""")
mem.execute(
    f"INSERT INTO {v.TABLA} (diak_nev, tanev, rogzites_nap, nap, ora_sorszam,"
    " tantargy, kulcs, valtozas_tipus, regi_ertek, uj_ertek, letrehozva)"
    " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
    ("Teszt", "2026/2027", "2026-12-03", "2026-12-20", 8, "Tantárgy",
     "u1", "terem", "T1", "T2", "2026-12-03 10:00:00"))
mem.execute(
    f"INSERT INTO {v.TABLA} (diak_nev, tanev, rogzites_nap, nap, ora_sorszam,"
    " tantargy, kulcs, valtozas_tipus, regi_ertek, uj_ertek, letrehozva)"
    " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
    ("Teszt", "2026/2027", "2026-12-04", "2026-12-20", 8, "Tantárgy",
     "u1", "terem", "T2", "T3", "2026-12-04 10:00:00"))
v.ensure_schema(mem)
rows = mem.execute(f"SELECT regi_ertek, uj_ertek FROM {v.TABLA}").fetchall()
ok(len(rows) == 1, f"a két napi rekord egy lett: {len(rows)}")
ok(rows and rows[0][0] == "T1" and rows[0][1] == "T3",
   f"az eredeti T1, az aktuális T3: {rows[0] if rows else None}")
idx = mem.execute(
    "SELECT sql FROM sqlite_master WHERE type='index' AND name=?",
    (f"idx_{v.TABLA}_egyedi",)).fetchone()
ok(idx and "tanev" in (idx[0] or "") and "rogzites_nap" not in (idx[0] or ""),
   f"az egyedi index tanéves kulcsú: {idx[0] if idx else None}")
mem.close()

print("\n2) Normalizálás: stabil Uid + állapot + helyettes")
minta = kreta_api.normalize_lesson({
    "Uid": "u99", "KezdetIdopont": "2026-12-04T07:00:00Z",
    "VegIdopont": "2026-12-04T07:45:00Z", "Tantargy": {"Nev": "Matematika"},
    "OsztalyCsoport": {"Nev": "6.A"}, "TanarNeve": "Tanár A",
    "TeremNeve": "101", "Allapot": {"Nev": "Elmaradt"},
    "HelyettesTanarNeve": "Helyettes H", "Oraszam": 2,
    "Tipus": {"Nev": "OrarendiOra"},
})
ok(minta["kreta_id"] == "u99" and minta["allapot"] == "Elmaradt"
   and minta["helyettes"] == "Helyettes H" and minta["oraszam"] == 2,
   f"a normalizálás átadja a diffhez szükséges mezőket: {minta}")

print("\n3) Teremcsere + ismételt futás")
DIAK = "Terem Diák"
r = ment(DIAK, [ora("u1", 8), ora("u2", 9, terem="T2", tanar="Tanár B")])
ok(r["saved"] == 2 and r["changes"] == 0, f"első mentés: {r}")
ok(len(sorok("orarend", DIAK)) == 2, "2 órarendi sor")
ok(len(sorok(v.TABLA, DIAK)) == 0, "még nincs változás")

r = ment(DIAK, [ora("u1", 8, terem="T9"),
                ora("u2", 9, terem="T2", tanar="Tanár B")])
valt = sorok(v.TABLA, DIAK)
ok(r["changes"] == 1 and len(valt) == 1, f"teremcsere rögzítve: {r}")
ok(valt[0]["valtozas_tipus"] == v.TEREM and valt[0]["regi_ertek"] == "T1"
   and valt[0]["uj_ertek"] == "T9", f"terem T1 -> T9: {valt[0]}")

r = ment(DIAK, [ora("u1", 8, terem="T9"),
                ora("u2", 9, terem="T2", tanar="Tanár B")])
ok(r["changes"] == 0 and len(sorok(v.TABLA, DIAK)) == 1,
   "ismételt futás nem duplikál")

r = ment(DIAK, [ora("u1", 8), ora("u2", 9, terem="T2", tanar="Tanár B")])
ok(r["changes"] == 1 and len(sorok(v.TABLA, DIAK)) == 0,
   "ugyanazon a napon a visszaállás törli a bejegyzést (flapping)")

print("\n4) Tanár, helyettesítés, elmaradás")
DIAK = "Tanár Diák"
ment(DIAK, [ora("u1", 8), ora("u2", 9, terem="T2", tanar="Tanár B")])
r = ment(DIAK, [ora("u1", 8, tanar="Tanár C"),
                ora("u2", 9, terem="T2", tanar="Tanár B")])
valt = sorok(v.TABLA, DIAK)
ok(len(valt) == 1 and valt[0]["valtozas_tipus"] == v.TANAR
   and valt[0]["uj_ertek"] == "Tanár C", f"tanárcsere: {valt}")

DIAK = "Helyettes Diák"
ment(DIAK, [ora("u1", 8)])
r = ment(DIAK, [ora("u1", 8, helyettes="Helyettes H")])
valt = sorok(v.TABLA, DIAK)
ok(len(valt) == 1 and valt[0]["valtozas_tipus"] == v.HELYETTESITES
   and valt[0]["uj_ertek"] == "Helyettes H",
   f"helyettesítés (nem tanárcsere): {valt}")

DIAK = "Elmarad Diák"
ment(DIAK, [ora("u1", 8)])
r = ment(DIAK, [ora("u1", 8, allapot="Elmaradt")])
valt = sorok(v.TABLA, DIAK)
ok(len(valt) == 1 and valt[0]["valtozas_tipus"] == v.ELMARAD
   and valt[0]["uj_ertek"] == "1", f"elmaradó óra: {valt}")

r = ment(DIAK, [ora("u1", 8, allapot="Elmaradt")])
ok(r["changes"] == 0 and len(sorok(v.TABLA, DIAK)) == 1,
   "az elmaradás ismételt mentése nem duplikál")

r = ment(DIAK, [ora("u1", 8)])
ok(r["changes"] == 1 and len(sorok(v.TABLA, DIAK)) == 0,
   "az elmaradás visszavonása törli a bejegyzést")

print("\n5) Eltűnő és visszatérő óra")
DIAK = "Hiányzó Diák"
ment(DIAK, [ora("u1", 8), ora("u2", 9, terem="T2", tanar="Tanár B")])
r = ment(DIAK, [ora("u2", 9, terem="T2", tanar="Tanár B")])
valt = sorok(v.TABLA, DIAK)
ok(len(valt) == 1 and valt[0]["kulcs"] == "u1"
   and valt[0]["valtozas_tipus"] == v.ELMARAD,
   f"a hiányzó óra elmaradásként jelenik meg: {valt}")

r = ment(DIAK, [ora("u1", 8), ora("u2", 9, terem="T2", tanar="Tanár B")])
ok(r["changes"] == 1 and len(sorok(v.TABLA, DIAK)) == 0,
   "a visszatérő óra törli az elmaradás-bejegyzést")

print("\n6) Digest: egyetlen összevont sor")
DIAK = "Digest Diák"
ment(DIAK, [ora("u1", 8), ora("u2", 9, terem="T2", tanar="Tanár B")])
r = ment(DIAK, [ora("u1", 8, terem="T9", tanar="Tanár D"),
                ora("u2", 9, terem="T2", tanar="Tanár B")])
ok(r["changes"] == 2, f"terem + tanár változás: {r}")
conn = kapcsolat()
try:
    adat = kreta_digest.collect_range(conn, DIAK, TODAY, TODAY)
finally:
    conn.close()
ok(len(adat["orarend_valtozas"]) == 2,
   f"a digest két változást lát: {len(adat['orarend_valtozas'])}")
ok(not kreta_digest.is_empty_day(adat), "a csak órarend-változásos nap nem üres")
cim, torzs = kreta_digest.build_message(DIAK, TODAY, adat, True)
ok("🕘 Órarend-változás" in torzs, "a digest szekció megjelenik")
sorok_bullet = [s for s in torzs.splitlines()
                if s.strip().startswith("•") and "órarend-változás" in s.lower()]
ok(len(sorok_bullet) == 1,
   f"a változások egyetlen összevont sorban vannak: {sorok_bullet}")
ok("terem T1 → T9" in torzs and "tanár Tanár A → Tanár D" in torzs,
   "a részletek is benne vannak")

r = ment(DIAK, [ora("u1", 8, terem="T9", tanar="Tanár D"),
                ora("u2", 9, terem="T2", tanar="Tanár B")])
ok(r["changes"] == 0, "ismételt mentés után nincs új változás")
conn = kapcsolat()
try:
    adat = kreta_digest.collect_range(conn, DIAK, TODAY, TODAY)
finally:
    conn.close()
ok(len(adat["orarend_valtozas"]) == 2, "a digest továbbra is 2 sor (nincs duplikáció)")

print("\n7) Többnapos változás: az eredeti érték marad")
DIAK = "Többnapos Diák"
NAP = "2026-12-20"
D1 = datetime(2026, 12, 3, 10, 0, 0)
D2 = datetime(2026, 12, 4, 10, 0, 0)
D3 = datetime(2026, 12, 5, 10, 0, 0)
D4 = datetime(2026, 12, 6, 10, 0, 0)
D5 = datetime(2026, 12, 7, 10, 0, 0)
ment_at(DIAK, [ora("u1", 8, terem="T1", nap=NAP)], D1)
r = ment_at(DIAK, [ora("u1", 8, terem="T2", nap=NAP)], D2)
ok(r["changes"] == 1, "2. nap: teremcsere rögzítve")
valt = sorok(v.TABLA, DIAK)
ok(len(valt) == 1 and valt[0]["regi_ertek"] == "T1"
   and valt[0]["uj_ertek"] == "T2", f"2. nap: T1 -> T2: {valt}")

r = ment_at(DIAK, [ora("u1", 8, terem="T3", nap=NAP)], D3)
valt = sorok(v.TABLA, DIAK)
ok(len(valt) == 1 and valt[0]["regi_ertek"] == "T1"
   and valt[0]["uj_ertek"] == "T3",
   f"3. nap: az eredeti T1 marad, az aktuális T3: {valt}")
ok(valt[0]["rogzites_nap"] == "2026-12-05", "a rögzítés napja a legutóbbi változás")

r = ment_at(DIAK, [ora("u1", 8, terem="T3", nap=NAP)], D4)
ok(r["changes"] == 0 and len(sorok(v.TABLA, DIAK)) == 1,
   "változatlan szinkron nem módosítja a rekordot")

r = ment_at(DIAK, [ora("u1", 8, terem="T1", nap=NAP)], D5)
ok(r["changes"] == 1 and len(sorok(v.TABLA, DIAK)) == 0,
   "az eredeti értékre visszaállva a rekord törlődik")

print("\n8) API: a heti naptár változás-jelölése")
import app as kreta_app  # noqa: E402

kreta_app.init_db_extensions()
client = kreta_app.app.test_client()
res = client.get("/api/orarend_naptar", query_string={"diak": "Digest Diák"})
ok(res.status_code == 200, f"a naptár API válaszol ({res.status_code})")
events = res.get_json() or []
ev = next((e for e in events
           if (e.get("extendedProps") or {}).get("tantargy") == "Tantárgy 8"), None)
ok(ev is not None, "a Digest Diák órája megvan a naptárban")
ok(ev and "orarend-valtozott" in (ev.get("classNames") or []),
   f"a változott óra osztályt kap: {ev.get('classNames') if ev else None}")
valt = (ev or {}).get("extendedProps", {}).get("valtozasok") or []
ok(any(x.get("tipus") == v.TEREM and x.get("regi") == "T1"
       and x.get("uj") == "T9" for x in valt),
   f"a terem eredeti -> aktuális a válaszban: {valt}")
ok(any(x.get("tipus") == v.TANAR and x.get("regi") == "Tanár A"
       and x.get("uj") == "Tanár D" for x in valt),
   "a tanár eredeti -> aktuális a válaszban")

DIAK = "API Elmarad"
ment(DIAK, [ora("e1", 8)])
ment(DIAK, [ora("e1", 8, allapot="Elmaradt")])
res = client.get("/api/orarend_naptar", query_string={"diak": DIAK})
ev = next((e for e in (res.get_json() or [])
           if (e.get("extendedProps") or {}).get("tantargy") == "Tantárgy 8"), None)
ok(ev is not None and (ev.get("extendedProps") or {}).get("elmarad") is True,
   f"az elmaradó óra jelölést kap: {ev.get('extendedProps') if ev else None}")
ok(ev is not None and "orarend-elmarad" in (ev.get("classNames") or []),
   "az elmaradó óra osztályt kap")
ok(ev is not None and ev.get("backgroundColor") == "#6c757d",
   f"az elmaradó óra szürke hátteret kap: {ev.get('backgroundColor') if ev else None}")

print("\n9) Ma fül API: a napi és heti nézet is megkapja a változást")
res = client.get("/api/ma", query_string={"diak": "Digest Diák",
                                          "datum": "2026-12-04"})
ok(res.status_code == 200, f"a Ma API válaszol ({res.status_code})")
ma_orak = (res.get_json() or {}).get("orak") or []
ora8 = next((o for o in ma_orak if o.get("tantargy") == "Tantárgy 8"), None)
ok(ora8 is not None, "a Digest Diák órája megvan a Ma nézetben")
ok(ora8 and len(ora8.get("valtozasok") or []) == 2,
   f"a Ma nézet megkapja a két változást: {ora8.get('valtozasok') if ora8 else None}")

res = client.get("/api/ma", query_string={"diak": "API Elmarad",
                                          "datum": "2026-12-04"})
ma_orak = (res.get_json() or {}).get("orak") or []
elmarado = next((o for o in ma_orak if o.get("tantargy") == "Tantárgy 8"), None)
ok(elmarado is not None and elmarado.get("elmarad") is True,
   f"a Ma nézet elmaradásként jelöli: {elmarado}")

shutil.rmtree(work, ignore_errors=True)
print("\nKÉSZ" if not _hibak else f"\nKÉSZ — {len(_hibak)} HIBA")
sys.exit(1 if _hibak else 0)
