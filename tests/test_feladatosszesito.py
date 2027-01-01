# -*- coding: utf-8 -*-
"""
Feladatösszesítő teszt (nyomtatható házi + számonkérés áttekintő).

1) gyermekenkénti csoportosítás, időszak-szűrés (határidő szerint, határidő
   nélkül a bejegyzés dátuma), csak házi + számonkérés, részletek + mellékletek;
2) gyermek-szűrő (egy gyerek / mindenki), ismeretlen gyerek;
3) határok, validáció, alapértelmezett időszak (aktuális hét);
4) PDF (A4, gyermekenként külön oldal, tartalom, egy gyermek);
5) fiók-mód: gyerek-fiók csak a sajátját látja, más gyerekre 403;
6) felületi elemek és JS.
"""
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
work = Path(tempfile.mkdtemp(prefix="kreta_feladatosszesito_"))
db = work / "kreta_adatok.db"
config_path = work / "config.json"


def config_ir(fiokok=False):
    config = {
        "SCHEDULER": {"ENABLED": False},
        "AUTH": {"FIOKOK": fiokok},
        "STUDENTS": [
            {"diak_nev": "Első Gyerek", "active": True},
            {"diak_nev": "Második Gyerek", "active": True},
            {"diak_nev": "Inaktív Gyerek", "active": False},
        ],
    }
    config_path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")


config_ir(False)

env = os.environ.copy()
env.update({
    "KRETA_DATA_DIR": str(work),
    "KRETA_DB_FILE": str(db),
    "KRETA_CONFIG_FILE": str(config_path),
    "KRETA_LOG_FILE": str(work / "sync.log"),
    "KRETA_CSATOLMANYOK_DIR": str(work / "csat"),
    "KRETA_SCHEDULER_STATE_FILE": str(work / "scheduler_state.json"),
    "KRETA_VERSION_FILE": str(work / "version.txt"),
    "PYTHONIOENCODING": "utf-8",
})
os.environ.update({k: v for k, v in env.items() if k.startswith("KRETA")})

subprocess.run([sys.executable, "kreta_playwright.py", "--init-db"], cwd=str(ROOT),
               env=env, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def insert_event(diak, tipus, tantargy, hatarido="", bej="", tartalom="", tema="",
                 mod="", ertekelo="", kesz=0):
    conn = sqlite3.connect(db)
    cur = conn.execute(
        "INSERT INTO esemenyek (diak_nev, esemeny_tipus, tantargy, ertek, szam_ertek,"
        " suly_szazalek, bej_datum, hatarido, tema, cim, tartalom, kesz, tanev,"
        " ertekelo, mod)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (diak, tipus, tantargy, "", 0, 0, bej, hatarido, tema, "", tartalom, kesz,
         "2026/2027", ertekelo, mod))
    conn.commit()
    eid = cur.lastrowid
    conn.close()
    return eid


# ── Adatok (2026-12-28 hétfő .. 2027-01-03 vasárnap) ────────────────────────
hazi_elso = insert_event(
    "Első Gyerek", "Házi feladat", "Matematika",
    hatarido="2026. 12. 30.", bej="2026. 12. 28.", tartalom="Oldd meg a törteket!\n2. feladat",
    ertekelo="Kovács Tanár", kesz=1)
szam_elso = insert_event(
    "Első Gyerek", "Bejelentett számonkérés", "Irodalom",
    hatarido="2026. 12. 31.", bej="2026. 12. 20.", mod="Írásbeli témazáró dolgozat",
    tema="József Attila", ertekelo="Horváth Tanár")
hazi_hatar = insert_event(
    "Első Gyerek", "Házi feladat", "Biológia",
    hatarido="2027. 01. 03.", bej="2026. 12. 30.", tartalom="Vázlat")
insert_event("Első Gyerek", "Házi feladat", "Földrajz",
             hatarido="2027. 01. 10.", bej="2026. 12. 30.", tartalom="Kívül esik")
insert_event("Első Gyerek", "Házi feladat", "Ének",
             hatarido="", bej="2026. 12. 29.", tartalom="Dal tanulása")
insert_event("Első Gyerek", "Értékelés", "Matematika",
             hatarido="2026. 12. 29.", bej="2026. 12. 29.", ertekelo="Kovács Tanár")
insert_event("Első Gyerek", "Feljegyzés", "Matematika",
             hatarido="2026. 12. 29.", bej="2026. 12. 29.", tartalom="Feljegyzés")
hazi_masodik = insert_event(
    "Második Gyerek", "Házi feladat", "Angol nyelv",
    hatarido="2026. 12. 29.", bej="2026. 12. 25.", tartalom="Szavak", ertekelo="Nagy Tanár")
szam_masodik = insert_event(
    "Második Gyerek", "Bejelentett számonkérés", "Fizika",
    hatarido="2027. 01. 02.", bej="2026. 12. 27.", mod="Dolgozat", tema="Erők")
insert_event("Inaktív Gyerek", "Házi feladat", "Rajz",
             hatarido="2026. 12. 30.", bej="2026. 12. 28.", tartalom="Régi adat")

conn = sqlite3.connect(db)
conn.execute(
    "INSERT INTO esemeny_csatolmanyok (esemeny_id, diak_nev, kreta_uid, fajlnev, utvonal)"
    " VALUES (?,?,?,?,?)",
    (hazi_elso, "Első Gyerek", "att1", "tortek.jpg", "Első Gyerek/hazi/tortek.jpg"))
conn.commit()
conn.close()

sys.path.insert(0, str(ROOT))
import app as kreta  # noqa: E402
import kreta_felhasznalok as fh  # noqa: E402

client = kreta.app.test_client()
_hibak = []


def ok(condition, message):
    print(("  OK   " if condition else "  HIBA ") + message)
    if not condition:
        _hibak.append(message)


KEZDO, ZARO = "2026-12-28", "2027-01-03"


def api(**params):
    q = {"kezdo": KEZDO, "zaro": ZARO}
    q.update(params)
    r = client.get("/api/feladatosszesito", query_string=q)
    return r, (r.get_json() or {})


print("1) Gyermekenkénti csoportosítás, szűrés és részletek")
r, d = api()
ok(r.status_code == 200, f"HTTP 200 ({r.status_code})")
ok(d.get("kezdo") == KEZDO and d.get("zaro") == ZARO, "az időszak visszaérkezik")
gy = d.get("gyermekek") or []
nevek = [g.get("diak_nev") for g in gy]
ok(nevek == ["Első Gyerek", "Második Gyerek", "Inaktív Gyerek"],
   f"gyermek-sorrend: aktívak config-sorrendben + további adat: {nevek}")
elso, masodik = gy[0], gy[1]
ok(elso["szamonkeres_db"] == 1 and elso["hazi_db"] == 3 and elso["osszes_db"] == 4,
   f"Első: 1 számonkérés + 3 házi (kívül eső/értékelés/feljegyzés nincs benne): "
   f"{elso['szamonkeres_db']}/{elso['hazi_db']}")
ok([h["tantargy"] for h in elso["hazik"]] == ["Ének", "Matematika", "Biológia"],
   f"a házik dátum szerint rendezve (határidő nélkül a bejegyzés dátuma): "
   f"{[h['tantargy'] for h in elso['hazik']]}")
ok(elso["szamonkeresek"][0]["tantargy"] == "Irodalom"
   and elso["szamonkeresek"][0]["mod"] == "Írásbeli témazáró dolgozat"
   and elso["szamonkeresek"][0]["tema"] == "József Attila"
   and elso["szamonkeresek"][0]["ertekelo"] == "Horváth Tanár"
   and elso["szamonkeresek"][0]["bej_datum"] == "2026-12-20"
   and elso["szamonkeresek"][0]["hatarido"] == "2026-12-31",
   "a számonkérés minden részlete benne van")
mat = next(h for h in elso["hazik"] if h["tantargy"] == "Matematika")
ok(mat["id"] == hazi_elso and mat["tartalom"] == "Oldd meg a törteket!\n2. feladat"
   and mat["ertekelo"] == "Kovács Tanár" and mat["kesz"] == 1
   and mat["hatarido"] == "2026-12-30" and mat["bej_datum"] == "2026-12-28",
   f"a házi részletei (leírás, tanár, kész, dátumok): {mat}")
ok(mat["csatolmany_db"] == 1 and mat["csatolmanyok"][0]["nev"] == "tortek.jpg"
   and mat["csatolmanyok"][0]["utvonal"] == "Első Gyerek/hazi/tortek.jpg",
   f"a melléklet neve és útvonala benne van: {mat['csatolmanyok']}")
enek = next(h for h in elso["hazik"] if h["tantargy"] == "Ének")
ok(enek["hatarido"] == "" and enek["datum"] == "2026-12-29",
   f"határidő nélkül a bejegyzés dátuma számít: {enek['datum']}")
ok(masodik["szamonkeres_db"] == 1 and masodik["hazi_db"] == 1
   and masodik["szamonkeresek"][0]["mod"] == "Dolgozat"
   and masodik["szamonkeresek"][0]["tema"] == "Erők"
   and masodik["hazik"][0]["tantargy"] == "Angol nyelv",
   "Második Gyerek saját tételei")
ossz = d.get("osszesen") or {}
ok(ossz == {"szamonkeres": 2, "hazi": 5, "db": 7}, f"összesítő számok: {ossz}")

print("\n2) Gyermek-szűrő")
r, d = api(diak="Első Gyerek")
gy = d.get("gyermekek") or []
ok(r.status_code == 200 and len(gy) == 1 and gy[0]["diak_nev"] == "Első Gyerek"
   and gy[0]["osszes_db"] == 4 and d.get("diak") == "Első Gyerek",
   f"egy gyerek: csak az ő szekciója ({len(gy)} szekció)")
ok("Angol nyelv" not in json.dumps(d, ensure_ascii=False)
   and "Fizika" not in json.dumps(d, ensure_ascii=False),
   "más gyerek tételei nincsenek benne")
r, d = api(diak="Nincs Ilyen")
ok(r.status_code == 200 and len(d.get("gyermekek") or []) == 1
   and d["gyermekek"][0]["osszes_db"] == 0,
   "ismeretlen gyerek: üres szekció, nincs hiba")

print("\n3) Határok, validáció, alapértelmezett időszak")
r, d = api(kezdo="2026-12-29", zaro="2026-12-29")
gy = {g["diak_nev"]: g for g in d.get("gyermekek") or []}
ok(gy["Második Gyerek"]["hazi_db"] == 1 and gy["Első Gyerek"]["hazi_db"] == 1
   and gy["Első Gyerek"]["hazi_db"] == 1,
   "egy napos időszak: a kezdő határon lévő házi + a bej-dátumos tétel benne")
ok(gy["Második Gyerek"]["szamonkeres_db"] == 0
   and gy["Első Gyerek"]["szamonkeres_db"] == 0,
   "a határon kívüli számonkérés nem jelenik meg")
r = client.get("/api/feladatosszesito", query_string={"kezdo": KEZDO})
ok(r.status_code == 400, "csak kezdő dátum -> 400")
r = client.get("/api/feladatosszesito", query_string={"kezdo": "2026-13-01", "zaro": ZARO})
ok(r.status_code == 400, "hibás dátum -> 400")
r = client.get("/api/feladatosszesito", query_string={"kezdo": ZARO, "zaro": KEZDO})
ok(r.status_code == 400, "kezdő > záró -> 400")
r, d = api(kezdo="", zaro="")
ma = date.today()
hetfo = ma - timedelta(days=ma.weekday())
ok(r.status_code == 200 and d.get("kezdo") == hetfo.isoformat()
   and d.get("zaro") == (hetfo + timedelta(days=6)).isoformat(),
   f"üres időszak = aktuális hét ({d.get('kezdo')} – {d.get('zaro')})")

print("\n4) PDF export")
r = client.get("/api/feladatosszesito/export_pdf",
               query_string={"kezdo": KEZDO, "zaro": ZARO})
ok(r.status_code == 200 and r.mimetype == "application/pdf",
   f"HTTP 200, PDF ({r.mimetype})")
ok(r.data.startswith(b"%PDF") and len(r.data) > 1500, f"PDF bytes: {len(r.data)}")
ok("attachment" not in (r.headers.get("Content-Disposition") or "").lower()
   and "feladatosszesito_" in (r.headers.get("Content-Disposition") or ""),
   f"inline megnyíló PDF: {r.headers.get('Content-Disposition')}")
try:
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(r.data))
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    ok(len(reader.pages) == 3, f"gyermekenként külön oldal (3 oldal): {len(reader.pages)}")
    ok("Feladat" in text and "Első Gyerek" in text and "Második Gyerek" in text,
       "a cím és a gyermekek neve a PDF-ben")
    ok("Irodalom" in text and "Írásbeli témazáró dolgozat" in text
       and "József Attila" in text and "Oldd meg a törteket" in text
       and "tortek.jpg" in text,
       "a számonkérés és házi részletei + mellékletnév benne vannak")
    ok("Angol nyelv" in text and "Fizika" in text and "Erők" in text,
       "a második gyerek tételei is benne vannak")
    ok("Nincs házi feladat" not in text,
       "minden gyereknél van legalább egy házi, nincs üres házi-szekció")
except ImportError:
    print("  (pypdf nincs — a szövegkinyeréses ellenőrzések kimaradnak)")

r = client.get("/api/feladatosszesito/export_pdf",
               query_string={"kezdo": KEZDO, "zaro": ZARO, "diak": "Második Gyerek"})
ok(r.status_code == 200 and r.data.startswith(b"%PDF"), "egy gyerek PDF-je is készül")
try:
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(r.data))
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    ok(len(reader.pages) == 1 and "Második Gyerek" in text and "Első Gyerek" not in text,
       f"egy gyerek: 1 oldal, csak az ő adatai ({len(reader.pages)} oldal)")
except ImportError:
    pass
r = client.get("/api/feladatosszesito/export_pdf", query_string={"kezdo": "rossz", "zaro": ZARO})
ok(r.status_code == 400, "hibás időszak a PDF-nél is 400")
r = client.get("/api/feladatosszesito/export_pdf",
               query_string={"kezdo": KEZDO, "zaro": ZARO, "diak": "Nincs Ilyen"})
ok(r.status_code == 200 and r.data.startswith(b"%PDF"),
   "üres időszak/gyerek esetén is generálható PDF")

print("\n5) Fiók-mód: gyerek-fiók elhatárolás")
config_ir(True)
kreta.init_db_extensions()
fh.create_user("admin", "Admin Nev", "admin", "Jelszo1234")
fh.create_user("gyerek1", "Gyerek Egy", "gyerek", "Jelszo1234", "Első Gyerek")
anon = kreta.app.test_client()
ok(anon.get("/api/feladatosszesito", query_string={"kezdo": KEZDO, "zaro": ZARO}).status_code
   == 401, "session nélkül 401")
gyerek = kreta.app.test_client()
res = gyerek.post("/belepes", data={"felhasznalonev": "gyerek1", "jelszo": "Jelszo1234"})
ok(res.status_code == 302, f"gyerek bejelentkezés ({res.status_code})")
r = gyerek.get("/api/feladatosszesito", query_string={"kezdo": KEZDO, "zaro": ZARO})
d = r.get_json() or {}
gy = d.get("gyermekek") or []
ok(r.status_code == 200 and len(gy) == 1 and gy[0]["diak_nev"] == "Első Gyerek"
   and d.get("diak") == "Első Gyerek",
   f"gyerek-fiók üres diak-paramnál a sajátját kapja: {[g['diak_nev'] for g in gy]}")
ok("Második Gyerek" not in json.dumps(d, ensure_ascii=False)
   and "Inaktív Gyerek" not in json.dumps(d, ensure_ascii=False),
   "a testvérek adatai nem szivárognak ki")
r = gyerek.get("/api/feladatosszesito",
               query_string={"kezdo": KEZDO, "zaro": ZARO, "diak": "Második Gyerek"})
ok(r.status_code == 403, f"más gyerekre kérés -> 403 ({r.status_code})")
r = gyerek.get("/api/feladatosszesito/export_pdf",
               query_string={"kezdo": KEZDO, "zaro": ZARO, "diak": "Második Gyerek"})
ok(r.status_code == 403, f"más gyerek PDF-je -> 403 ({r.status_code})")
r = gyerek.get("/api/feladatosszesito/export_pdf",
               query_string={"kezdo": KEZDO, "zaro": ZARO})
ok(r.status_code == 200 and r.data.startswith(b"%PDF"),
   "gyerek-fiók a saját PDF-jét letöltheti")
try:
    from pypdf import PdfReader
    text = "\n".join(page.extract_text() or ""
                     for page in PdfReader(io.BytesIO(r.data)).pages)
    ok("Első Gyerek" in text and "Második Gyerek" not in text,
       "a gyerek PDF-jében csak a saját neve van")
except ImportError:
    pass
config_ir(False)

print("\n6) Felületi elemek és JS")
html = client.get("/").get_data(as_text=True)
for elem in ("feladatSubTabs", "feladatNaptarTab", "feladatOsszesitoTab",
             "feladatNaptarPane", "feladatOsszesitoPane", "osszesitoDiak",
             "osszesitoKezdo", "osszesitoZaro", "btnOsszesitoNyomtat",
             "btnOsszesitoPdf", "btnOsszesitoEzHet", "btnOsszesitoKovHet",
             "btnOsszesitoEzHonap", "osszesitoEredmeny", "osszesitoOsszegzes",
             "printFeladatosszesito"):
    ok(f'id="{elem}"' in html, f"a sablonban van: {elem}")
ok('id="osszesito-tab"' not in html and 'id="osszesito-pane"' not in html,
   "nincs külön főmenü-fül (a Feladatok Naptár Nézet alatt van al-fülként)")
js = client.get("/static/js/app-main.js").get_data(as_text=True)
ok("/api/feladatosszesito" in js and "/api/feladatosszesito/export_pdf" in js
   and "feladatosszesitoNyomtat" in js and "printFeladatosszesito" in js,
   "a JS hívja az API-t és a PDF végpontot, és feltölti a nyomtatási nézetet")
profil_js = client.get("/static/js/profil.js").get_data(as_text=True)
ok("#osszesitoDiak" in profil_js, "a profilválasztó a feladatösszesítő szűrőjét is állítja")

print("\nKÉSZ" if not _hibak else f"\nKÉSZ — {len(_hibak)} HIBA")
sys.exit(1 if _hibak else 0)
