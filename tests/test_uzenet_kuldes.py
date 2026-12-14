# -*- coding: utf-8 -*-
"""
#192 teszt: KRÉTA e-Üzenet küldés — címzett-cache, gyerekenkénti elkülönítés,
napi korlát, megerősítés, audit.

A valódi KRÉTA-hívást fake kliens helyettesíti; a teszt nem küld üzenetet.
"""
import io
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

work = Path(tempfile.mkdtemp(prefix="kreta_uzenet_"))
db_path = work / "kreta_adatok.db"
sqlite3.connect(str(db_path)).close()
(work / "config.json").write_text(json.dumps({
    "SCHEDULER": {"ENABLED": False},
    "STUDENTS": [
        {"diak_nev": "Első Gyerek", "active": True},
        {"diak_nev": "Második Gyerek", "active": True},
    ],
}, ensure_ascii=False), encoding="utf-8")

os.environ.update({
    "KRETA_DATA_DIR": str(work),
    "KRETA_DB_FILE": str(db_path),
    "KRETA_CONFIG_FILE": str(work / "config.json"),
    "KRETA_LOG_FILE": str(work / "sync.log"),
    "KRETA_CSATOLMANYOK_DIR": str(work / "csat"),
    "NTFY_TOPIC": "",
})
os.environ.pop("KRETA_TEST_SKIP_BOOTSTRAP", None)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import app as kreta  # noqa: E402
import kreta_uzenet_kuldes as u  # noqa: E402
import views_uzenet_kuldes as v  # noqa: E402

kreta.init_db_extensions()

_hibak = []


def ok(c, m):
    print(("  OK   " if c else "  HIBA ") + m)
    if not c:
        _hibak.append(m)


def db(sql, *args):
    conn = sqlite3.connect(kreta.DB_FILE)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(sql, args).fetchall()
    conn.close()
    return rows


TANAR = {"azonosito": 9, "kod": "TANAR", "rovidNev": "Tanár",
         "nev": "Tanár", "leiras": "Tanár"}


class FakeClient:
    def __init__(self, nev):
        self.nev = nev
        self.sent = []
        self.uploaded = []
        self.meg_ma = 2
        self.egy_cimzett = True

    def close(self):
        pass

    def fetch_message_limits(self):
        return {"isKuldhetoUzenetekSzamaKorlatozvaVan": True,
                "kuldhetoUzenetekSzamaMegMa": self.meg_ma,
                "isCsakEgyCimzettLehet": self.egy_cimzett}

    def upload_message_attachment(self, filename, content, content_type="application/octet-stream"):
        self.uploaded.append((filename, content, content_type))
        return {"fajl_nev": filename, "utvonal": "20261214",
                "ideiglenes_id": "cbb053e4-1939-494f-88a5-c983ff67821f",
                "meret": len(content)}

    def send_message(self, recipients, subject, text, attachments=None):
        self.sent.append({"recipients": recipients, "subject": subject, "text": text,
                          "attachments": attachments})
        return {}

    def fetch_addressable_types(self):
        return [{"kod": "TANAROK"}, {"kod": "OSZTALYFONOKOK"},
                {"kod": "IGAZGATOSAG"}, {"kod": "ADMINISZTRATOROK"},
                {"kod": "GONDVISELOK"}]

    def fetch_addressee_types(self):
        return [TANAR,
                {"azonosito": 8, "kod": "OSZTALYFONOK", "nev": "Osztályfőnök"},
                {"azonosito": 7, "kod": "IGAZGATOSAG", "nev": "Igazgatóság"},
                {"azonosito": 10, "kod": "ADMIN", "nev": "Adminisztrátor"}]

    def fetch_teachers(self):
        return [{"kretaAzonosito": 111, "idpEgyediAzonosito": "idp-111",
                 "nev": "Tanár A", "titulus": "tanár"}]

    def fetch_class_masters(self):
        return [{"kretaAzonosito": 112, "idpEgyediAzonosito": "idp-112",
                 "nev": "Osztályfőnök A", "titulus": "tanár", "osztaly": "3.a"}]

    def fetch_directors(self):
        return [{"kretaAzonosito": 113, "idpEgyediAzonosito": "idp-113",
                 "nev": "Igazgató A", "titulus": "igazgató"}]

    def fetch_administrators(self):
        return [{"kretaAzonosito": 114, "idpEgyediAzonosito": "idp-114",
                 "nev": "Admin A", "titulus": "admin"}]


fakes = {"Első Gyerek": FakeClient("Első Gyerek"),
         "Második Gyerek": FakeClient("Második Gyerek")}
v._client_for = lambda student: fakes[student["diak_nev"]]
client = kreta.app.test_client()

# Két gyerek eltérő címzettlistája (a valódi viselkedést utánozva).
conn = kreta.get_db_connection()
u.ensure_schema(conn)
u.replace_recipients(conn, "Első Gyerek", "TANAROK", [
    {"kreta_azonosito": 111, "idp_azonosito": "idp-111",
     "nev": "Tanár A", "titulus": "tanár", "tipus": TANAR},
    {"kreta_azonosito": 115, "idp_azonosito": "idp-115",
     "nev": "Tanár C", "titulus": "tanár", "tipus": TANAR},
])
u.replace_recipients(conn, "Második Gyerek", "TANAROK", [
    {"kreta_azonosito": 222, "idp_azonosito": "idp-222",
     "nev": "Tanár B", "titulus": "tanár", "tipus": TANAR},
])
conn.close()

print("1) A napi korlát gyerekenként kérdezhető le")
r = client.get("/api/uzenetek/korlat?diak=Első Gyerek")
data = r.get_json()
ok(r.status_code == 200 and data["korlat"]["meg_ma"] == 2,
   f"Első Gyerek: ma még 2 ({r.status_code}, {data})")
r2 = client.get("/api/uzenetek/korlat?diak=Második Gyerek")
ok(r2.status_code == 200 and r2.get_json()["korlat"]["egy_cimzett"] is True,
   "Második Gyerek: egy címzett, 2 üzenet")

print("\n2) A címzettlista gyerekenként külön jön")
a = client.get("/api/uzenetek/cimzettek?diak=Első Gyerek").get_json()
b = client.get("/api/uzenetek/cimzettek?diak=Második Gyerek").get_json()
a_ids = [c["kreta_azonosito"] for k in a["kategoriak"] for c in k["cimzettek"]]
b_ids = [c["kreta_azonosito"] for k in b["kategoriak"] for c in k["cimzettek"]]
ok(a_ids == [111, 115], f"Első Gyerek címzettjei: {a_ids}")
ok(b_ids == [222], f"Második Gyerek címzettjei: {b_ids}")

print("\n3) Megerősítés nélkül nem küld")
r = client.post("/api/uzenetek/kuldes", json={
    "diak": "Első Gyerek", "kategoria": "TANAROK",
    "kreta_azonosito": 111, "targy": "Teszt", "szoveg": "Szöveg"})
ok(r.status_code == 400, f"megerősítés nélkül 400 ({r.status_code})")

print("\n4) Más gyerek címzettjével nem lehet küldeni")
r = client.post("/api/uzenetek/kuldes", json={
    "diak": "Második Gyerek", "kategoria": "TANAROK",
    "kreta_azonosito": 111, "targy": "Teszt", "szoveg": "Szöveg",
    "megerosites": True})
ok(r.status_code == 400, f"idegen címzett -> 400 ({r.status_code}, {r.get_json()})")
ok(not fakes["Második Gyerek"].sent, "a fake kliens nem kapott küldést")

print("\n5) Helyes küldés + audit")
r = client.post("/api/uzenetek/kuldes", json={
    "diak": "Első Gyerek", "kategoria": "TANAROK",
    "kreta_azonosito": 111, "targy": "Teszt tárgy", "szoveg": "Teszt szöveg",
    "megerosites": True})
ok(r.status_code == 200, f"küldés 200 ({r.status_code}, {r.get_json()})")
sent = fakes["Első Gyerek"].sent
ok(len(sent) == 1, f"egy küldés történt: {len(sent)}")
if sent:
    rec = sent[0]["recipients"][0]
    ok(rec.get("azonosito") == 0 and rec.get("kretaAzonosito") == 111,
       f"a payload a cache-elt címzett (új címzett = 0): {rec}")
    ok(rec.get("tipus", {}).get("kod") == "TANAR", "a payloadban a TANAR típus")
    ok(sent[0]["subject"] == "Teszt tárgy" and sent[0]["text"] == "Teszt szöveg",
       "a tárgy és a szöveg helyes")
rows = db("SELECT * FROM uzenet_kuldes WHERE diak_nev='Első Gyerek'")
ok(len(rows) == 1 and rows[0]["statusz"] == "ok", f"audit sor: {dict(rows[0]) if rows else '-'}")
ok(rows and rows[0]["szoveg_hossz"] == len("Teszt szöveg"),
   "az audit a szöveg hosszát tárolja, a szöveget nem")

print("\n5b) Több címzett, ha a KRÉTA engedi; egy címzettnél elutasítva")
fakes["Első Gyerek"].egy_cimzett = False
ketto = {
    "diak": "Első Gyerek", "kategoria": "TANAROK",
    "cimzettek": [
        {"kategoria": "TANAROK", "kreta_azonosito": 111},
        {"kategoria": "TANAROK", "kreta_azonosito": 115},
    ],
    "targy": "Több címzett", "szoveg": "Több címzett szöveg",
    "megerosites": True,
}
r = client.post("/api/uzenetek/kuldes", json=ketto)
ok(r.status_code == 200, f"két címzett -> 200 ({r.status_code}, {r.get_json()})")
sent = fakes["Első Gyerek"].sent[-1]
ids = {x.get("kretaAzonosito") for x in sent.get("recipients", [])}
ok(len(sent.get("recipients", [])) == 2 and ids == {111, 115},
   f"a payloadban mindkét címzett: {sent.get('recipients')}")
audit = db("SELECT * FROM uzenet_kuldes WHERE targy='Több címzett'")
ok(len(audit) == 1 and audit[0]["cimzett_nev"] == "Tanár A, Tanár C",
   f"az audit a címzetteket egy sorba írja: {dict(audit[0]) if audit else '-'}")
fakes["Első Gyerek"].egy_cimzett = True
r = client.post("/api/uzenetek/kuldes", json=ketto)
ok(r.status_code == 400, f"egy címzettnél két címzett -> 400 ({r.status_code})")
ok(len(fakes["Első Gyerek"].sent) == 2, "a 400 után nem indult új küldés")

print("\n6) Napi korlát elfogyva -> 429 + korlát-audit")
fakes["Első Gyerek"].meg_ma = 0
r = client.post("/api/uzenetek/kuldes", json={
    "diak": "Első Gyerek", "kategoria": "TANAROK",
    "kreta_azonosito": 111, "targy": "Teszt", "szoveg": "Szöveg",
    "megerosites": True})
ok(r.status_code == 429, f"korlát -> 429 ({r.status_code})")
ok(len(fakes["Első Gyerek"].sent) == 2, "nem indult új küldés")
korlat_rows = db("SELECT * FROM uzenet_kuldes WHERE statusz='korlat'")
ok(len(korlat_rows) == 1, "a korlátos próbát is naplózza")

print("\n7) Címzettlista frissítése a gyerek saját fiókjából")
r = client.post("/api/uzenetek/cimzettek/frissites", json={"diak": "Első Gyerek"})
ok(r.status_code == 200, f"frissítés 200 ({r.status_code})")
fr = r.get_json()
kategoriak = {k["kod"]: k for k in fr.get("kategoriak", [])}
ok(set(kategoriak) == {"TANAROK", "OSZTALYFONOKOK", "IGAZGATOSAG", "ADMINISZTRATOROK"},
   f"a 4 staff-kategória cache-elve: {sorted(kategoriak)}")
ok(len(kategoriak.get("TANAROK", {}).get("cimzettek", [])) == 1,
   "a Tanárok kategória a fake listából jött")
ok("GONDVISELOK" not in kategoriak, "a szülő-kategória nem kerül a cache-be")

print("\n7b) Csatolmány feltöltése és küldése")
fakes["Első Gyerek"].meg_ma = 2
r = client.post(
    "/api/uzenetek/csatolmany",
    data={"diak": "Első Gyerek",
          "fajl": (io.BytesIO(b"\x89PNG\r\n\x1a\n" + b"0" * 32), "proba.png")},
    content_type="multipart/form-data",
)
data = r.get_json()
ok(r.status_code == 200 and data.get("status") == "ok",
   f"a feltöltés 200 ({r.status_code}, {data})")
meta = (data or {}).get("csatolmany") or {}
ok(meta.get("fajl_nev") == "proba.png" and meta.get("ideiglenes_id"),
   f"a feltöltés visszaadja a metaadatot: {meta}")
ok(fakes["Első Gyerek"].uploaded
   and fakes["Első Gyerek"].uploaded[0][0] == "proba.png",
   "a fake kliens megkapta a fájlt")
r = client.post("/api/uzenetek/kuldes", json={
    "diak": "Első Gyerek", "kategoria": "TANAROK",
    "kreta_azonosito": 111, "targy": "Csatolmányos teszt",
    "szoveg": "Csatolmányos szöveg", "megerosites": True,
    "csatolmany": meta,
})
ok(r.status_code == 200 and r.get_json().get("csatolmany") is True,
   f"a csatolmányos küldés 200 ({r.status_code}, {r.get_json()})")
sent = fakes["Első Gyerek"].sent[-1]
ok(sent.get("attachments") and sent["attachments"][0].get("ideiglenes_id")
   == meta.get("ideiglenes_id"),
   f"a küldés payloadjában a csatolmány: {sent.get('attachments')}")
audit = db("SELECT * FROM uzenet_kuldes WHERE targy='Csatolmányos teszt'")
ok(len(audit) == 1 and audit[0]["csatolmany_db"] == 1,
   "az audit jelzi a csatolmányt")

print("\n8) Gyerek-szerep nem küldhet")
eredeti = v.current_user
v.current_user = lambda: {"szerep": "gyerek", "diak_nev": "Első Gyerek"}
try:
    from werkzeug.exceptions import Forbidden
    try:
        v._szulo_ellenorzes()
        ok(False, "gyerek-szerepnél Forbidden kell")
    except Forbidden:
        ok(True, "gyerek-szerepnél Forbidden")
finally:
    v.current_user = eredeti

print("\n9) Gyerek-szerep nem látja az elküldöttet/threadet")
eredeti = v.current_user
v.current_user = lambda: {"szerep": "gyerek", "diak_nev": "Első Gyerek"}
try:
    r = client.get("/api/uzenetek/elkuldott")
    ok(r.status_code == 403, f"elküldött lista gyereknek 403 ({r.status_code})")
    import views_messages as vm
    eredeti_vm = vm.current_user
    vm.current_user = lambda: {"szerep": "gyerek", "diak_nev": "Első Gyerek"}
    try:
        r = client.get("/api/uzenetek/beszelgetes?forras=kuldott&id=1")
        ok(r.status_code == 403, f"thread gyereknek 403 ({r.status_code})")
    finally:
        vm.current_user = eredeti_vm
finally:
    v.current_user = eredeti

print("\nKÉSZ" if not _hibak else f"\nKÉSZ — {len(_hibak)} HIBA")
shutil.rmtree(work, ignore_errors=True)
sys.exit(1 if _hibak else 0)
