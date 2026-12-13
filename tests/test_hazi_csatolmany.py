# -*- coding: utf-8 -*-
"""
#191 teszt: házi feladat mellékletek.

1) a séma (esemenyek.csatolmany_ellenorizve + esemeny_csatolmanyok) létrejön;
2) a házi részlet `Csatolmanyok` listája mentődik, a fájlok letöltődnek;
3) a második futás nem kérdezi le újra (csatolmany_ellenorizve);
4) a tanár által törölt melléklet sora eltűnik, a meglévő letöltés megmarad;
5) a hibás letöltés 3 próba után nem ismétlődik.
"""
import json
import os
import sqlite3
import sys
import tempfile
import shutil
from pathlib import Path

work = Path(tempfile.mkdtemp(prefix="kreta_hazi_csat_"))
(work / "config.json").write_text(
    json.dumps({"SYNC_MODE": "api",
                "STUDENTS": [{"diak_nev": "Minta Elek", "active": False}]},
               ensure_ascii=False),
    encoding="utf-8",
)
os.environ.update({
    "KRETA_DATA_DIR": str(work),
    "KRETA_DB_FILE": str(work / "kreta_adatok.db"),
    "KRETA_CONFIG_FILE": str(work / "config.json"),
    "KRETA_LOG_FILE": str(work / "sync.log"),
    "KRETA_CSATOLMANYOK_DIR": str(work / "csat"),
    "KRETA_TODAY": "2026-12-13",
    "PYTHONIOENCODING": "utf-8",
    "PYTHONUTF8": "1",
})

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import kreta_api                    # noqa: E402
import kreta_hazi_csatolmany as khc  # noqa: E402
import kreta_playwright as k        # noqa: E402

_hibak = []


def ok(condition, message):
    print(("  OK   " if condition else "  HIBA ") + message)
    if not condition:
        _hibak.append(message)


def db(sql, *args):
    conn = sqlite3.connect(k.DB_FILE)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(sql, args).fetchall()
    conn.close()
    return rows


k.init_db()

HAZI_UID = "9001"
hazi = kreta_api.normalize_homework({
    "Uid": HAZI_UID, "TantargyNeve": "Tanulási tréning",
    "RogzitoTanarNeve": "Minta Tanár",
    "Szoveg": "<p>Német órai munka: lásd a mellékelt fotókon</p>",
    "RogzitesIdopontja": "2026-12-09T12:30:00Z",
    "HataridoDatuma": "2026-12-16T23:00:00Z",
})
res = k.save_esemenyek_by_type(
    "Minta Elek", [hazi], set(), ["Házi feladat"],
    window=(k.events_api_window("Minta Elek", "Házi feladat")))
esemeny = db("SELECT id, csatolmany_ellenorizve FROM esemenyek"
             " WHERE diak_nev='Minta Elek' AND kreta_id=?", HAZI_UID)
esemeny_id = esemeny[0]["id"]

print("\n1) A séma és az esemény előkészítése")
ok(esemeny and esemeny[0]["csatolmany_ellenorizve"] == 0,
   "az új házi csatolmany_ellenorizve = 0")
ok(res.get("changed_hazi_kreta_ids") == [HAZI_UID],
   f"a mentés jelzi a változott házit: {res.get('changed_hazi_kreta_ids')}")
ok(bool(db("SELECT name FROM sqlite_master WHERE type='table'"
           " AND name='esemeny_csatolmanyok'")),
   "az esemeny_csatolmanyok tábla létezik")


class FakeClient:
    def __init__(self, attachments):
        self.attachments = attachments
        self.detail_calls = 0
        self.download_calls = 0

    def fetch_homework_detail(self, uid):
        self.detail_calls += 1
        return {"Uid": uid, "Csatolmanyok": list(self.attachments)}

    def download_homework_attachment(self, uid):
        self.download_calls += 1
        return (b"\xff\xd8\xff" + b"0" * 64, "application/octet-stream")


print("\n2) Részlet + letöltés")
client = FakeClient([
    {"Uid": "7001", "Nev": "német1.jpg", "Tipus": "Csatolmany"},
    {"Uid": "7002", "Nev": "angol hf.jpg", "Tipus": "Csatolmany"},
])
k.api_hazi_csatolmanyok({"diak_nev": "Minta Elek"}, client)
rows = db("SELECT kreta_uid, fajlnev, utvonal FROM esemeny_csatolmanyok"
          " WHERE esemeny_id=? ORDER BY id", esemeny_id)
ok(client.detail_calls == 1, f"egy részletkérés: {client.detail_calls}")
ok(client.download_calls == 2, f"két letöltés: {client.download_calls}")
ok(len(rows) == 2 and all(r["utvonal"] for r in rows),
   f"két melléklet, letöltött útvonallal: {[r['fajlnev'] for r in rows]}")
ok(all((Path(k.CSATOLMANYOK_DIR) / r["utvonal"]).is_file() for r in rows),
   "a fájlok a csatolmány-könyvtárban vannak")
ok((Path(k.CSATOLMANYOK_DIR) / rows[0]["utvonal"]).read_bytes()[:3] == b"\xff\xd8\xff",
   "a mentett tartalom a letöltött bájtok")
ok(db("SELECT csatolmany_ellenorizve FROM esemenyek WHERE id=?", esemeny_id)[0][0] == 1,
   "az esemény csatolmany_ellenorizve = 1")

print("\n3) Ismételt futás: nincs fölösleges kérés")
client2 = FakeClient(client.attachments)
k.api_hazi_csatolmanyok({"diak_nev": "Minta Elek"}, client2)
ok(client2.detail_calls == 0, f"nincs új részletkérés: {client2.detail_calls}")
ok(client2.download_calls == 0, f"nincs új letöltés: {client2.download_calls}")

print("\n4) A tanár által törölt melléklet sora eltűnik, a meglévő letöltés megmarad")
conn = sqlite3.connect(k.DB_FILE)
conn.execute("UPDATE esemenyek SET csatolmany_ellenorizve = 0 WHERE id = ?", (esemeny_id,))
conn.commit()
conn.close()
client3 = FakeClient([{"Uid": "7001", "Nev": "német1.jpg", "Tipus": "Csatolmany"}])
k.api_hazi_csatolmanyok({"diak_nev": "Minta Elek"}, client3)
rows2 = db("SELECT kreta_uid, utvonal FROM esemeny_csatolmanyok WHERE esemeny_id=?", esemeny_id)
ok(len(rows2) == 1 and rows2[0]["kreta_uid"] == "7001",
   f"csak a megmaradt melléklet sora van meg: {[r['kreta_uid'] for r in rows2]}")
ok(rows2[0]["utvonal"] == next(r["utvonal"] for r in rows if r["kreta_uid"] == "7001"),
   "a már letöltött fájl útvonala megmaradt")

print("\n5) Hibás letöltés: 3 próba után leáll")
conn = sqlite3.connect(k.DB_FILE)
conn.execute("UPDATE esemeny_csatolmanyok SET utvonal='', proba=0 WHERE kreta_uid='7002'")
conn.execute(
    "INSERT OR IGNORE INTO esemeny_csatolmanyok"
    " (esemeny_id, diak_nev, kreta_uid, fajlnev, utvonal, proba, letrehozva)"
    " VALUES (?, 'Minta Elek', '7002', 'angol hf.jpg', '', 0, '')",
    (esemeny_id,))
conn.commit()
row_id = conn.execute("SELECT id FROM esemeny_csatolmanyok WHERE kreta_uid='7002'").fetchone()[0]
for _ in range(khc.MAX_PROBA):
    khc.note_failed(conn, row_id)
hianyzo = khc.missing_downloads(conn, "Minta Elek")
conn.close()
ok(not any(r[0] == row_id for r in hianyzo), "3 próba után nem szerepel a pótolandók között")

print("\nKÉSZ" if not _hibak else f"\nKÉSZ — {len(_hibak)} HIBA")
shutil.rmtree(work, ignore_errors=True)
sys.exit(1 if _hibak else 0)
