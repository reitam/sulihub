# -*- coding: utf-8 -*-
"""
#170 teszt: a tanár által módosított (áthelyezett) határidő nem duplikálja a sort.

1) ugyanaz a KRÉTA `Uid` + új határidő → a meglévő sor **frissül** (id, kesz,
   letrehozva marad), nem keletkezik második sor;
2) a KRÉTA-azonosító nélküli (korábbi) sor visszakapja a `kreta_id`-t, nem
   duplikálódik;
3) a KRÉTA-ból eltűnt sor az API-ablakon belül **törlődik**;
4) az ablakon kívüli sor érintetlen marad;
5) az adatvédelmi küszöb (`KRETA_SYNC_MIN_RATIO`) megvédi a valódi sorokat;
6) a frissített sor nem számít „új adatnak” (nincs téves push/digest).
"""
import json
import os
import sqlite3
import sys
import tempfile
import shutil
from pathlib import Path

work = Path(tempfile.mkdtemp(prefix="kreta_hatarido_"))
(work / "config.json").write_text(
    json.dumps({"HEADLESS": True, "SYNC_MODE": "api",
                "STUDENTS": [{"diak_nev": "Teszt", "active": False}]}, ensure_ascii=False),
    encoding="utf-8",
)
os.environ.update({
    "KRETA_DATA_DIR": str(work),
    "KRETA_DB_FILE": str(work / "kreta_adatok.db"),
    "KRETA_CONFIG_FILE": str(work / "config.json"),
    "KRETA_LOG_FILE": str(work / "sync.log"),
    "KRETA_CSATOLMANYOK_DIR": str(work / "csat"),
    "KRETA_TODAY": "2026-12-01",
    "PYTHONIOENCODING": "utf-8",
})
os.environ.pop("KRETA_SYNC_MIN_RATIO", None)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import kreta_api  # noqa: E402
import kreta_playwright as k  # noqa: E402

k.init_db()

_hibak = []


def ok(condition, message):
    print(("  OK   " if condition else "  HIBA ") + message)
    if not condition:
        _hibak.append(message)


def db(sql, *args):
    conn = sqlite3.connect(k.DB_FILE)
    rows = conn.execute(sql, args).fetchall()
    conn.close()
    return rows


def execute(sql, *args):
    conn = sqlite3.connect(k.DB_FILE)
    conn.execute(sql, args)
    conn.commit()
    conn.close()


def szk(uid, datum_utc, tema="József Attila és Radnóti Miklós költészete",
        tantargy="irodalom"):
    """Bejelentett számonkérés a KRÉTA mobil API formátumában, normalizálva."""
    return kreta_api.normalize_test({
        "Uid": uid, "TantargyNeve": tantargy, "RogzitoTanarNeve": "Minta Tanár",
        "Temaja": tema, "Datum": datum_utc,
        "BejelentesDatuma": "2026-11-10T23:00:00Z",
        "Modja": {"Leiras": "Írásbeli témazáró dolgozat"}})


def hazi(uid, hatarido_utc, szoveg="Olvasd el a verset!", tantargy="irodalom"):
    return kreta_api.normalize_homework({
        "Uid": uid, "TantargyNeve": tantargy, "RogzitoTanarNeve": "Minta Tanár",
        "Szoveg": szoveg, "RogzitesIdopontja": "2026-11-29T23:00:00Z",
        "HataridoDatuma": hatarido_utc})


W_SZK = k.events_api_window("Teszt", "Bejelentett számonkérés")
W_HAZI = k.events_api_window("Teszt", "Házi feladat")
print(f"API-ablak: {W_SZK[0]} .. {W_SZK[1]}")
ok(W_SZK[0].isoformat() == "2026-09-01" and W_SZK[1].isoformat() == "2027-03-01",
   f"a teszt ablaka a tanév elejétől +90 napig: {W_SZK}")

print("\n1) Ugyanaz az Uid, módosított határidő -> a sor frissül, nem duplikálódik")
r1 = k.save_esemenyek_by_type("Teszt", [szk("144610", "2026-12-01T23:00:00Z")], set(),
                              ["Bejelentett számonkérés"], window=W_SZK)
rows = db("SELECT id, hatarido, tema, kreta_id, letrehozva FROM esemenyek"
          " WHERE diak_nev='Teszt' AND esemeny_tipus='Bejelentett számonkérés'")
ok(r1.get("saved") == 1 and len(rows) == 1, f"első futás: 1 sor ({len(rows)})")
ok(rows and rows[0][1] == "2026. 12. 02.", f"a határidő helyi dátum: {rows[0][1] if rows else '-'}")
ok(rows and rows[0][3] == "144610", f"a KRÉTA-azonosító mentve: {rows[0][3] if rows else '-'}")
elso_id, elso_letre = rows[0][0], rows[0][4]

r2 = k.save_esemenyek_by_type("Teszt", [szk("144610", "2026-12-07T23:00:00Z")], set(),
                              ["Bejelentett számonkérés"], window=W_SZK)
rows = db("SELECT id, hatarido, tema, kreta_id, letrehozva FROM esemenyek"
          " WHERE diak_nev='Teszt' AND esemeny_tipus='Bejelentett számonkérés'")
ok(len(rows) == 1, f"a határidő módosítása után is 1 sor: {len(rows)}")
ok(r2.get("saved") == 0 and r2.get("updated") == 1,
   f"frissítés történt, nem beszúrás: saved={r2.get('saved')} updated={r2.get('updated')}")
ok(rows and rows[0][1] == "2026. 12. 08.", f"az új határidő: {rows[0][1] if rows else '-'}")
ok(rows and rows[0][0] == elso_id, "a sor ID-ja változatlan")
ok(rows and rows[0][4] == elso_letre, "a „bekerült” időpont (letrehozva) változatlan")
ok(not r2.get("removed"), f"nincs téves törlés: {r2.get('removed')}")

print("\n2) Házi: a módosított határidő frissül, a kesz megmarad")
k.save_esemenyek_by_type("Teszt", [hazi("H1", "2026-12-01T23:00:00Z")],
                         set(), ["Házi feladat"], window=W_HAZI)
execute("UPDATE esemenyek SET kesz=1 WHERE diak_nev='Teszt' AND esemeny_tipus='Házi feladat'")
h1 = db("SELECT id, hatarido, kesz FROM esemenyek WHERE diak_nev='Teszt'"
        " AND esemeny_tipus='Házi feladat'")
k.save_esemenyek_by_type("Teszt", [hazi("H1", "2026-12-07T23:00:00Z")],
                         k.get_completed_hazi_map("Teszt"), ["Házi feladat"], window=W_HAZI)
h2 = db("SELECT id, hatarido, kesz FROM esemenyek WHERE diak_nev='Teszt'"
        " AND esemeny_tipus='Házi feladat'")
ok(len(h2) == 1, f"1 házi sor maradt: {len(h2)}")
ok(h2 and h2[0][0] == h1[0][0] and h2[0][1] == "2026. 12. 08." and h2[0][2] == 1,
   f"ID és kesz megmaradt, határidő frissült: {h2}")

print("\n3) Korábbi (kreta_id nélküli) sor visszakötése — nincs duplikátum")
conn = sqlite3.connect(k.DB_FILE)
conn.execute(
    "INSERT INTO esemenyek (diak_nev, esemeny_tipus, tantargy, bej_datum, hatarido, tema,"
    " tartalom, kesz, letrehozva) VALUES (?,?,?,?,?,?,?,0,?)",
    ("Regi", "Bejelentett számonkérés", "irodalom", "2026. 11. 11.", "2026. 12. 02.",
     "Régi téma", "", "2026-11-11 00:00:00"))
conn.commit()
regi_id = conn.execute("SELECT id FROM esemenyek WHERE diak_nev='Regi'").fetchone()[0]
conn.close()
# Ugyanaz a tartalom-kulcs (tantárgy + bejegyzés + határidő), de még nincs kreta_id.
r3 = k.save_esemenyek_by_type("Regi", [szk("144610", "2026-12-01T23:00:00Z")], set(),
                              ["Bejelentett számonkérés"], window=W_SZK)
rows = db("SELECT id, hatarido, kreta_id, tema FROM esemenyek WHERE diak_nev='Regi'")
ok(len(rows) == 1, f"nincs második sor: {len(rows)}")
ok(rows and rows[0][0] == regi_id and rows[0][1] == "2026. 12. 02.", f"a régi sor frissült: {rows}")
ok(rows and rows[0][2] == "144610", f"a kreta_id visszakötve: {rows[0][2] if rows else '-'}")
ok(rows and rows[0][3] == "József Attila és Radnóti Miklós költészete",
   f"a téma a KRÉTA-ból frissült: {rows[0][3] if rows else '-'}")
ok(r3.get("updated") == 1 and r3.get("saved") == 0 and not r3.get("removed"),
   f"frissítés, nem beszúrás: {r3}")
# Ezután a határidő módosítása már a kreta_id alapján frissít.
r3b = k.save_esemenyek_by_type("Regi", [szk("144610", "2026-12-07T23:00:00Z")], set(),
                               ["Bejelentett számonkérés"], window=W_SZK)
rows = db("SELECT id, hatarido FROM esemenyek WHERE diak_nev='Regi'")
ok(rows and rows[0][0] == regi_id and rows[0][1] == "2026. 12. 08.",
   f"a visszakötött sor a határidő-módosítást is követte: {rows}")
ok(r3b.get("updated") == 1 and r3b.get("saved") == 0, f"frissítés: {r3b}")

print("\n4) A KRÉTA-ból eltűnt sor törlődik (ablakon belül)")
k.save_esemenyek_by_type("Torlendo", [
    szk("999", "2026-11-15T23:00:00Z", tema="Algebra", tantargy="matematika"),
    szk("1000", "2026-12-07T23:00:00Z"),
], set(), ["Bejelentett számonkérés"], window=W_SZK)
elotte = db("SELECT id, hatarido FROM esemenyek WHERE diak_nev='Torlendo' ORDER BY hatarido")
r4 = k.save_esemenyek_by_type("Torlendo", [szk("1000", "2026-12-07T23:00:00Z")], set(),
                              ["Bejelentett számonkérés"], window=W_SZK)
utana = db("SELECT id, hatarido FROM esemenyek WHERE diak_nev='Torlendo' ORDER BY hatarido")
ok(len(elotte) == 2 and len(utana) == 1, f"2 -> 1 sor: {len(elotte)} -> {len(utana)}")
ok(utana and utana[0][1] == "2026. 12. 08.", f"a megmaradó sor a helyes: {utana}")
ok(r4.get("removed", {}).get("Bejelentett számonkérés") == 1,
   f"a törlés jelzése: {r4.get('removed')}")

print("\n5) Üres válasz nem töröl (adatvédelem)")
r5 = k.save_esemenyek_by_type("Torlendo", [], set(), ["Bejelentett számonkérés"], window=W_SZK)
ok(len(db("SELECT id FROM esemenyek WHERE diak_nev='Torlendo'")) == 1,
   "üres lista után a sor megmaradt")
ok(not r5.get("removed"), f"nincs törlés: {r5.get('removed')}")

print("\n6) Az ablakon kívüli (távoli) határidő érintetlen")
k.save_esemenyek_by_type("Tavoli", [
    hazi("H2", "2026-12-07T23:00:00Z"),
    hazi("H3", "2027-05-30T23:00:00Z", szoveg="Kötelező olvasmány"),
], set(), ["Házi feladat"], window=W_HAZI)
r6 = k.save_esemenyek_by_type("Tavoli", [hazi("H2", "2026-12-07T23:00:00Z")], set(),
                              ["Házi feladat"], window=W_HAZI)
rows = db("SELECT hatarido FROM esemenyek WHERE diak_nev='Tavoli' ORDER BY hatarido")
ok(len(rows) == 2, f"a 2027-es (ablakon túli) házi megmaradt: {rows}")
ok(not r6.get("removed"), f"nincs törlés: {r6.get('removed')}")

print("\n7) Adatvédelmi küszöb: tömeges törlésnél nem takarít")
k.save_esemenyek_by_type("Kuszob", [
    szk(str(500 + i), f"2026-11-{10 + i:02d}T23:00:00Z", tema=f"Téma{i}")
    for i in range(6)
], set(), ["Bejelentett számonkérés"], window=W_SZK)
r7 = k.save_esemenyek_by_type("Kuszob", [szk("500", "2026-11-10T23:00:00Z", tema="Téma0")],
                              set(), ["Bejelentett számonkérés"], window=W_SZK)
ok(len(db("SELECT id FROM esemenyek WHERE diak_nev='Kuszob'")) == 6,
   "a küszöb miatt egy sor sem törlődött")
ok(r7.get("blocked_removal", {}).get("Bejelentett számonkérés") is not None,
   f"a kihagyás jelzése: {r7.get('blocked_removal')}")

print("\n8) A frissített sor nem számít új adatnak (nincs téves push)")
k.save_esemenyek_by_type("UjAdat", [szk("2000", "2026-12-01T23:00:00Z")], set(),
                         ["Bejelentett számonkérés"], window=W_SZK)
before = k.get_event_key_set("UjAdat")
k.UPDATED_EVENT_KEYS.pop("UjAdat", None)
k.save_esemenyek_by_type("UjAdat", [szk("2000", "2026-12-07T23:00:00Z")], set(),
                         ["Bejelentett számonkérés"], window=W_SZK)
k._finalize_student_counts("UjAdat", before)
ok(not k.NEW_EVENT_COUNTS.get("UjAdat"), f"áthelyezett dolgozat -> nincs új esemény:"
   f" {k.NEW_EVENT_COUNTS.get('UjAdat')}")
before = k.get_event_key_set("UjAdat")
k.UPDATED_EVENT_KEYS.pop("UjAdat", None)
k.save_esemenyek_by_type("UjAdat", [
    szk("2000", "2026-12-07T23:00:00Z"),
    szk("2001", "2026-12-14T23:00:00Z", tema="Új dolgozat"),
], set(), ["Bejelentett számonkérés"], window=W_SZK)
k._finalize_student_counts("UjAdat", before)
ok(k.NEW_EVENT_COUNTS.get("UjAdat", {}).get("Bejelentett számonkérés") == 1,
   f"az igazán új dolgozat 1-ként számol: {k.NEW_EVENT_COUNTS.get('UjAdat')}")

print("\n9) Két azonos kulcsú (ugyanaznap feladott) házi — mindkettő visszakötődik")
conn = sqlite3.connect(k.DB_FILE)
for szoveg in ("Első házi", "Második házi"):
    conn.execute(
        "INSERT INTO esemenyek (diak_nev, esemeny_tipus, tantargy, bej_datum, hatarido, tema,"
        " tartalom, kesz, letrehozva) VALUES (?,?,?,?,?,?,?,0,?)",
        ("Dupla", "Házi feladat", "irodalom", "2026. 11. 30.", "2026. 12. 02.",
         "", szoveg, "2026-11-30 00:00:00"))
conn.commit()
elotte = conn.execute("SELECT id, tartalom FROM esemenyek WHERE diak_nev='Dupla'"
                      " ORDER BY id").fetchall()
conn.close()
r9 = k.save_esemenyek_by_type("Dupla", [
    hazi("D1", "2026-12-01T23:00:00Z", szoveg="Első házi"),
    hazi("D2", "2026-12-01T23:00:00Z", szoveg="Második házi"),
], set(), ["Házi feladat"], window=W_HAZI)
utana = db("SELECT id, tartalom, kreta_id FROM esemenyek WHERE diak_nev='Dupla' ORDER BY id")
ok(len(utana) == 2, f"2 sor maradt: {len(utana)}")
ok([x[0] for x in utana] == [x[0] for x in elotte], f"mindkét sor ID-ja megmaradt: {utana}")
ok(sorted(str(x[2]) for x in utana) == ["D1", "D2"], f"mindkét kreta_id visszakötve: {utana}")
ok(r9.get("saved") == 0 and r9.get("updated") == 2 and not r9.get("removed"),
   f"frissítés, nem beszúrás: {r9}")

print("\n" + "=" * 60)
if _hibak:
    print(f"BUKOTT ({len(_hibak)} hiba)")
    for hiba in _hibak:
        print("  -", hiba)
    sys.exit(1)
print("MINDEN ELLENŐRZÉS OK")
shutil.rmtree(work, ignore_errors=True)
