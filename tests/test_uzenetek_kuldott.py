# -*- coding: utf-8 -*-
"""#197 teszt: elküldött üzenetek + beszélgetés-lánc (fast, fake adatok)."""
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

work = Path(tempfile.mkdtemp(prefix="kreta_kuldott_"))
db_file = work / "kreta_adatok.db"
os.environ.update({
    "KRETA_DATA_DIR": str(work),
    "KRETA_DB_FILE": str(db_file),
    "KRETA_CONFIG_FILE": str(work / "config.json"),
    "KRETA_LOG_FILE": str(work / "sync.log"),
    "KRETA_CSATOLMANYOK_DIR": str(work / "csat"),
    "PYTHONUTF8": "1",
})
(work / "config.json").write_text('{"STUDENTS": []}', encoding="utf-8")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import kreta_uzenetek_kuldott as u  # noqa: E402

_hibak = []


def ok(c, m):
    print(("  OK   " if c else "  HIBA ") + m)
    if not c:
        _hibak.append(m)


conn = sqlite3.connect(db_file)
conn.row_factory = sqlite3.Row
conn.executescript("""
CREATE TABLE uzenetek (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    diak_nev TEXT,
    uzenet_id TEXT,
    posta_id TEXT,
    felado TEXT,
    targy TEXT,
    idopont TEXT,
    szoveg TEXT,
    csatolmany_nev TEXT,
    csatolmany_utvonal TEXT,
    olvasott INTEGER DEFAULT 0,
    letrehozva TEXT
);
""")
conn.commit()
conn.close()

print("1) Séma v15: idempotens oszlopok + elküldött tábla")
conn = sqlite3.connect(db_file)
conn.row_factory = sqlite3.Row
u.ensure_schema(conn)
u.ensure_schema(conn)
cols = {row[1] for row in conn.execute("PRAGMA table_info(uzenetek)")}
ok({"irany", "elozo_uzenet_id", "beszelgetes_id", "cimzettlista", "statusz",
    "cimzett_elrejtve"} <= cols, f"uzenetek új oszlopai: {sorted(cols)}")
ok(conn.execute("SELECT COUNT(*) FROM uzenetek_kuldott").fetchone()[0] == 0,
   "az uzenetek_kuldott tábla létrejött")

# Beérkezett: eredeti (490) + válasz (510, a szülő 500-ra)
conn.executescript("""
INSERT INTO uzenetek
 (diak_nev, uzenet_id, posta_id, felado, targy, idopont, szoveg, olvasott)
 VALUES ('Teszt', '490', '90490', 'Tanár Régi', 'Régi beszélgetés',
         '2026. 01. 05. 10:00', 'Régi szöveg', 1);
INSERT INTO uzenetek
 (diak_nev, uzenet_id, posta_id, felado, targy, idopont, szoveg,
  elozo_uzenet_id, beszelgetes_id, statusz, olvasott)
 VALUES ('Teszt', '510', '90510', 'Tanár Válasz', 'Válasz: hiányzás',
         '2026. 11. 10. 8:52', 'A válasz szövege', '500', '500', '{}', 0);
""")
conn.commit()

class FakeClient:
    def fetch_message_detail(self, posta):
        return {}

    def download_attachment(self, attachment_id):
        return b"%PDF-1.4\nteszt", "application/pdf"


print("\n2) Elküldött sync: UPSERT + thread-mezők")
items = [
    {"posta_id": "90000", "uzenet_id": "500", "felado": "Szülő",
     "cimzettlista": [{"nev": "Tanár Válasz", "kretaAzonosito": 1}],
     "targy": "Hiányzás", "idopont": "2026. 11. 10. 7:43",
     "szoveg": "Elküldött szöveg", "statusz": {"nev": "Kiküldve"},
     "csatolmany_nev": "proba.pdf",
     "csatolmanyok": [{"azonosito": 777, "fajlNev": "proba.pdf"}],
     "torolt": False},
    {"posta_id": "90001", "uzenet_id": "501", "elozo_uzenet_id": "490",
     "beszelgetes_id": "490", "felado": "Szülő",
     "cimzettlista": [{"nev": "Tanár Régi"}],
     "targy": "Válasz: Régi beszélgetés", "idopont": "2026. 01. 05. 14:41",
     "szoveg": "Válasz szöveg", "statusz": {"nev": "Kiküldve"},
     "torolt": False},
    {"posta_id": "90002", "uzenet_id": "502", "felado": "Szülő",
     "cimzettlista": [{"nev": "Törölt Tanár"}],
     "targy": "Törölt üzenet", "idopont": "2026. 02. 01. 9:00",
     "szoveg": "Törölt szöveg", "torolt": True},
    {"posta_id": "90003", "uzenet_id": "503", "elozo_uzenet_id": "999",
     "beszelgetes_id": "999", "felado": "Szülő",
     "cimzettlista": [{"nev": "Ismeretlen Tanár"}],
     "targy": "Válasz: ismeretlen szál", "idopont": "2026. 03. 01. 9:00",
     "szoveg": "Hiányzó gyökér", "torolt": False},
]
fake = FakeClient()
ok(u.sync_sent("Teszt", items, client=fake) == 4, "4 elküldött sor mentve")
ok(u.sync_sent("Teszt", items, client=fake) == 0, "a második sync nem duplikál")
rows = u.sent_rows(conn, "Teszt")
ok(len(rows) == 3, f"törölt nélkül 3 sor: {len(rows)}")
ok(any(r["uzenet_id"] == "500" and r["valasz_db"] == 1
       and r["beszelgetes_db"] == 2 for r in rows),
   "az eredeti elküldöttnél 1 válasz / 2-es thread")
ok(any(r["uzenet_id"] == "500" and r["csatolmany_id"] == "777"
       and r["csatolmany_nev"] == "proba.pdf"
       and r["csatolmany_utvonal"] == "Teszt/kuldott/proba.pdf" for r in rows),
   "az elküldött csatolmány ID-je, neve és helyi útja is mentve")
ok((work / "csat" / "Teszt" / "kuldott" / "proba.pdf").exists(),
   "az elküldött csatolmány a data kötetre került")
ok(any(r["uzenet_id"] == "501" and r["hianyzo_gyoker"] is False for r in rows),
   "a meglévő gyökerű elküldött válasz nem hiányzó")
ok(any(r["uzenet_id"] == "503" and r["hianyzo_gyoker"] is True for r in rows),
   "a hiányzó gyökerű elküldött válasz jelölve")
rows_all = u.sent_rows(conn, "Teszt", include_deleted=True)
ok(len(rows_all) == 4 and any(r["torolt"] for r in rows_all),
   "a törölt is megjelenik include_deleted-del")

print("\n3) Thread: pontos beszelgetesAzonosito / elozoUzenetAzonosito")
sent_root = next(r for r in rows if r["uzenet_id"] == "500")
thread = u.thread_of(conn, "Teszt", "kuldott", sent_root["id"])
ok(thread and len(thread["uzenetek"]) == 2 and not thread["hianyzo_gyoker"],
   f"az eredeti szál 2 üzenet: {thread}")
if thread:
    ok(thread["uzenetek"][0]["uzenet_id"] == "500"
       and thread["uzenetek"][0]["csatolmany_id"] == "777"
       and thread["uzenetek"][1]["uzenet_id"] == "510",
       "a szál időrendben: elküldött (csatolmánnyal) -> beérkezett válasz")
sent_reply = next(r for r in rows if r["uzenet_id"] == "501")
thread2 = u.thread_of(conn, "Teszt", "kuldott", sent_reply["id"])
ok(thread2 and len(thread2["uzenetek"]) == 2
   and thread2["uzenetek"][0]["uzenet_id"] == "490"
   and thread2["hianyzo_gyoker"] is False,
   f"a meglévő gyökerű elküldött válasz szála: {thread2}")
missing = next(r for r in rows if r["uzenet_id"] == "503")
thread3 = u.thread_of(conn, "Teszt", "kuldott", missing["id"])
ok(thread3 and len(thread3["uzenetek"]) == 1 and thread3["hianyzo_gyoker"],
   f"a hiányzó gyökerű válasz önálló szál: {thread3}")

print("\n4) Beérkezett oldal: válasz-jelzés")
received = conn.execute("SELECT * FROM uzenetek WHERE diak_nev='Teszt'").fetchall()
ann = u.received_annotations(conn, "Teszt", received)
reply = next(r for r in received if r["uzenet_id"] == "510")
old = next(r for r in received if r["uzenet_id"] == "490")
ok(ann[reply["id"]]["beszelgetes_db"] == 2 and ann[reply["id"]]["valasz_db"] == 1,
   f"a beérkezett válasz szál-jelzése: {ann[reply['id']]}")
ok(ann[old["id"]]["valasz_erre"] is not None,
   "a régi beérkezettnél jelzi a rá küldött választ")

conn.close()
shutil.rmtree(work, ignore_errors=True)
print("\nKÉSZ" if not _hibak else f"\nKÉSZ — {len(_hibak)} HIBA")
sys.exit(1 if _hibak else 0)
