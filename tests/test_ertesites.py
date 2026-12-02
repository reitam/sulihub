# -*- coding: utf-8 -*-
"""Fiókonkénti értesítések (Kaneo #174, séma v9) — temp adatbázissal."""
import json
import os
import sqlite3
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

work = Path(tempfile.mkdtemp(prefix="kreta_ertes_"))
(work / "config.json").write_text(json.dumps({
    "HEADLESS": True, "SYNC_MODE": "api",
    "STUDENTS": [
        {"diak_nev": "Elso Gyerek", "active": True},
        {"diak_nev": "Masodik Gyerek", "active": True},
        {"diak_nev": "Harmadik Gyerek", "active": True},
    ],
    "AUTH": {"FIOKOK": True},
    "NTFY": {"TOPIC": "globalis-teszt"},
}, ensure_ascii=False), encoding="utf-8")
os.environ.update({
    "KRETA_DATA_DIR": str(work),
    "KRETA_DB_FILE": str(work / "kreta_adatok.db"),
    "KRETA_CONFIG_FILE": str(work / "config.json"),
    "KRETA_LOG_FILE": str(work / "sync.log"),
    "KRETA_CSATOLMANYOK_DIR": str(work / "csat"),
    "PYTHONIOENCODING": "utf-8",
})
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import app as kreta  # noqa: E402
import kreta_digest  # noqa: E402
import kreta_felhasznalok as fh  # noqa: E402

# A config NTFY-blokkja importkor olvasódik; a temp configban ott van.
kreta.NTFY_TOPIC = "globalis-teszt"
kreta.NTFY_NOTIFY_NEW = True
kreta.NTFY_INCLUDE_NAMES = True
kreta.init_db_extensions()

_hibak = []


def ok(condition, message):
    print(("  OK   " if condition else "  HIBA ") + message)
    if not condition:
        _hibak.append(message)


def belep(felhasznalonev, jelszo):
    c = kreta.app.test_client()
    res = c.post("/belepes", data={"felhasznalonev": felhasznalonev, "jelszo": jelszo})
    assert res.status_code in (302, 303), res.status_code
    return c


print("0) Séma v10 és az új oszlopok")
conn = sqlite3.connect(kreta.DB_FILE)
verzio = conn.execute("SELECT value FROM app_meta WHERE key='schema_version'").fetchone()
oszlopok = {r[1] for r in conn.execute("PRAGMA table_info(felhasznalok)")}
conn.close()
ok(verzio and int(verzio[0]) >= 10, f"séma >= v10 ({verzio[0] if verzio else '-'})")
ok({"ntfy_topic", "hiba_topic", "ertesites_sync", "ertesites_digest"} <= oszlopok,
   f"értesítés-oszlopok megvannak ({sorted(oszlopok)})")

print("\n1) Fiókok és témák")
fh.create_user("apa", "Apa", "admin", "titok1234")
fh.create_user("anya", "Anya", "szulo", "titok1234")
fh.create_user("gy1", "Gyerek1", "gyerek", "titok1234", "Elso Gyerek")
fh.create_user("gy2", "Gyerek2", "gyerek", "titok1234", "Masodik Gyerek")
gy1 = fh.get_by_username("gy1")
gy2 = fh.get_by_username("gy2")
tema1 = fh.set_topic(gy1["id"], "sulihub-aaaaaaaaaaaaaaaa")
tema2 = fh.set_topic(gy2["id"], "sulihub-bbbbbbbbbbbbbbbb")
ok(tema1 and tema2, "gyerek-témák beállítva")
ok(fh.topic_for_student("Elso Gyerek") == tema1, "a diák témája visszakereshető")

for rossz, cim in (("a b", "szóköz"), ("ab", "túl rövid"), ("x" * 65, "túl hosszú")):
    try:
        fh.set_topic(gy1["id"], rossz)
        ok(False, f"érvénytelen téma elutasítva ({cim})")
    except ValueError:
        ok(True, f"érvénytelen téma elutasítva ({cim})")
try:
    fh.set_topic(gy2["id"], tema1)
    ok(False, "a másik fiók témája nem használható")
except ValueError as exc:
    ok("másik fiókhoz" in str(exc), f"téma-ütközés tiltva: {exc}")
try:
    fh.set_topic(gy1["id"], "globalis-teszt")
    ok(False, "a globális téma nem használható egyéniként")
except ValueError:
    ok(True, "a globális téma nem használható egyéniként")

apa = fh.get_by_username("apa")
hiba_tema = fh.set_hiba_topic(apa["id"], "sulihub-admin-hiba")
ok(hiba_tema == "sulihub-admin-hiba", "az admin hibariasztás-témát állíthat be")
for nev, cim in (("anya", "szülő"), ("gy1", "gyerek")):
    try:
        fh.set_hiba_topic(fh.get_by_username(nev)["id"], "sulihub-hiba-x")
        ok(False, f"a {cim} nem állíthat hibariasztás-témát")
    except ValueError:
        ok(True, f"a {cim} nem állíthat hibariasztás-témát")
try:
    fh.set_topic(gy1["id"], hiba_tema)
    ok(False, "az admin hiba-témája nem használható gyerek-témaként")
except ValueError:
    ok(True, "az admin hiba-témája nem használható gyerek-témaként")

print("\n2) Oldal és jogosultságok")
c1 = belep("gy1", "titok1234")
html = c1.get("/ertesitesek").get_data(as_text=True)
ok(tema1 in html and tema2 not in html, "a gyerek csak a saját témáját látja")
ok("globalis-teszt" not in html, "a gyerek nem látja a globális témát")
c_anya = belep("anya", "titok1234")
html = c_anya.get("/ertesitesek").get_data(as_text=True)
ok(tema1 in html and tema2 in html, "a szülő látja a gyerekek témáit")
ok("globalis-teszt" in html, "a szülő látja a globális témát")
c_apa = belep("apa", "titok1234")
html = c_apa.get("/ertesitesek").get_data(as_text=True)
ok(tema1 in html and tema2 in html, "az admin látja a gyerekek témáit")
ok("hibaTema" in html and hiba_tema in html,
   "az admin látja a hibariasztás-témáját")
html = c_anya.get("/ertesitesek").get_data(as_text=True)
ok('id="hibaTema"' not in html, "a szülő nem lát hibariasztás-téma mezőt")

cfg = json.loads((work / "config.json").read_text(encoding="utf-8"))
cfg["AUTH"]["FIOKOK"] = False
(work / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
nyitott = kreta.app.test_client()
ok(nyitott.get("/ertesitesek").status_code == 404,
   "kikapcsolt fiók-módban az oldal 404")
cfg["AUTH"]["FIOKOK"] = True
(work / "config.json").write_text(json.dumps(cfg), encoding="utf-8")

print("\n3) API: téma és kapcsolók")
res = c1.put("/api/ertesitesek/tema", json={"topic": "sulihub-cccccccccccccccc"})
ok(res.status_code == 200 and res.get_json().get("topic") == "sulihub-cccccccccccccccc",
   "a gyerek beállíthatja a saját témáját")
tema1 = "sulihub-cccccccccccccccc"
res = c1.put("/api/ertesitesek/tema", json={"topic": tema2})
ok(res.status_code == 400, "a gyerek nem veheti át más témáját")
res = c_anya.put("/api/ertesitesek/tema", json={"topic": "sulihub-szulo-tema"})
ok(res.status_code == 403, "a szülő nem állíthat be egyéni témát")
res = c1.put("/api/ertesitesek", json={"sync": False, "digest": False})
ok(res.status_code == 200 and res.get_json()["sync"] is False, "kapcsolók menthetők")
ok(fh.get_by_username("gy1")["ertesites_sync"] is False, "a sync kapcsoló a DB-ben is off")
c1.put("/api/ertesitesek", json={"sync": True, "digest": True})

print("\n4) Címzett-feloldás")
ok(kreta._globalis_cimzett("sync") == "globalis-teszt",
   "a szülő/admin miatt a globális téma címzett")
ok(kreta._gyerek_cimzett("Elso Gyerek", "digest") == tema1,
   "a gyerek saját témája címzett")
fh.set_ertesites(gy1["id"], digest=False)
ok(kreta._gyerek_cimzett("Elso Gyerek", "digest") == "",
   "kikapcsolt digestnél nincs gyerek-címzett")
fh.set_ertesites(gy1["id"], digest=True)
fh.set_ertesites(fh.get_by_username("anya")["id"], sync=False, digest=False)
fh.set_ertesites(fh.get_by_username("apa")["id"], sync=False, digest=False)
ok(kreta._globalis_cimzett("sync") == "", "ha a szülő/admin is kikapcsolja, nincs globális")
ok(kreta._hiba_cimzett() == hiba_tema, "hibariasztás az admin hiba-témájára megy")
fh.set_ertesites(fh.get_by_username("anya")["id"], sync=True, digest=True)
fh.set_ertesites(fh.get_by_username("apa")["id"], sync=True, digest=True)

print("\n5) Sync-push: gyerekenként csak a saját delta")
calls = []
kreta.send_notification = lambda title, message, priority=3, tags=None, topic=None: (
    calls.append({"title": title, "message": message, "topic": topic}) or True)
since = datetime.now() - timedelta(hours=1)
kreta.notify_sync_result(
    "done", [], "manual", 1.2, ok_count=2, total=3,
    new_events={"Elso Gyerek": {"Értékelés": 1},
                "Masodik Gyerek": {"Házi feladat": 2}},
    new_messages={}, new_hianyzasok={}, since=since)
ok(len(calls) == 3, f"3 üzenet: globális + 2 gyerek ({len(calls)})")
globalis = [c for c in calls if c["topic"] == "globalis-teszt"]
gy1_uzenet = [c for c in calls if c["topic"] == tema1]
gy2_uzenet = [c for c in calls if c["topic"] == tema2]
ok(len(globalis) == 1, "egy összesített üzenet a globális témára")
ok(len(gy1_uzenet) == 1 and "1 jegy" in gy1_uzenet[0]["message"],
   "a gyerek megkapja a saját jegyét")
ok("2 házi" not in gy1_uzenet[0]["message"], "a gyerek nem kapja a testvére adatait")
ok(len(gy2_uzenet) == 1 and "2 házi" in gy2_uzenet[0]["message"],
   "a másik gyerek a saját házi feladatait kapja")
ok("1 jegy" not in gy2_uzenet[0]["message"], "a másik gyerek sem kap idegen adatot")

calls.clear()
fh.set_ertesites(gy2["id"], sync=False)
fh.set_ertesites(fh.get_by_username("anya")["id"], sync=False)
fh.set_ertesites(fh.get_by_username("apa")["id"], sync=False)
kreta.notify_sync_result(
    "done", [], "manual", 1.0,
    new_events={"Elso Gyerek": {"Értékelés": 1},
                "Masodik Gyerek": {"Házi feladat": 2}},
    new_messages={}, new_hianyzasok={}, since=since)
ok(len(calls) == 1 and calls[0]["topic"] == tema1,
   "csak a bekapcsolt gyerek kap üzenetet")
fh.set_ertesites(gy2["id"], sync=True)
fh.set_ertesites(fh.get_by_username("anya")["id"], sync=True)
fh.set_ertesites(fh.get_by_username("apa")["id"], sync=True)

print("\n6) Hiba: csak az admin hiba-témájára, szülő/gyerek soha")
calls.clear()
kreta.notify_sync_result("error", [], "manual", 1.0)
ok(len(calls) == 1 and calls[0]["topic"] == hiba_tema,
   "a hiba az admin hiba-témájára megy")
ok(all(c["topic"] not in ("globalis-teszt", tema1, tema2) for c in calls),
   "a szülő globális témája és a gyerekek nem kapnak hibariasztást")

print("\n7) Digest: gyerekenként a saját témára")
kreta.digest_settings = lambda: {"enabled": True, "include_names": True}
kreta.get_meta = lambda key, default="": meta.get(key, default)
kreta.set_meta = lambda key, value: meta.__setitem__(key, value)
meta = {}
kreta.sync_state["running"] = False
kreta.kreta_digest.collect_day = lambda *a, **k: {}
kreta.kreta_digest.should_skip_empty_digest = lambda *a, **k: False
kreta.kreta_digest.build_message = lambda diak, *a, **k: (
    f"SuliHub – {diak} összefoglaló", f"Törzs: {diak}")
calls.clear()
n = kreta._maybe_send_digests(datetime(2026, 12, 2, 19, 30))
ok(n == 3, f"3 diák digestje elkészült ({n})")
gy1_digest = [c for c in calls if c["topic"] == tema1]
ok(len(gy1_digest) == 1, "a gyerek a saját digestjét a saját témájára kapja")
ok("Elso Gyerek" in gy1_digest[0]["message"] and "Masodik" not in gy1_digest[0]["message"],
   "a gyerek digestje csak a saját adatot tartalmazza")
ok(len([c for c in calls if c["topic"] == "globalis-teszt"]) == 3,
   "a szülő/admin 3 digestet kap a globális témára")

# Globális kikapcsolása: csak a gyerek kap, a testvér/globális nem
for nev in ("anya", "apa"):
    fh.set_ertesites(fh.get_by_username(nev)["id"], digest=False)
fh.set_ertesites(gy2["id"], digest=False)
meta.clear()
calls.clear()
n = kreta._maybe_send_digests(datetime(2026, 12, 3, 19, 30))
ok(n == 1, f"másnap csak a bekapcsolt gyerek digestje megy ki ({n})")
ok(len(calls) == 1 and calls[0]["topic"] == tema1,
   f"csak a bekapcsolt gyerek témája kap digestet ({len(calls)})")
for nev in ("anya", "apa"):
    fh.set_ertesites(fh.get_by_username(nev)["id"], digest=True)
fh.set_ertesites(gy2["id"], digest=True)

print("\n8) Teszt üzenet a saját címre")
kreta._ertesites_teszt_utolso.clear()
calls.clear()
c1 = belep("gy1", "titok1234")
res = c1.post("/api/ertesitesek/teszt")
ok(res.status_code == 200 and calls and calls[-1]["topic"] == tema1,
   "a gyerek tesztje a saját témára megy")
c_anya = belep("anya", "titok1234")
kreta._ertesites_teszt_utolso.clear()
res = c_anya.post("/api/ertesitesek/teszt")
ok(res.status_code == 200 and calls[-1]["topic"] == "globalis-teszt",
   "a szülő tesztje a globális témára megy")
fh.set_topic(gy1["id"], "")
kreta._ertesites_teszt_utolso.clear()
res = c1.post("/api/ertesitesek/teszt")
ok(res.status_code == 400, "téma nélkül a gyerek tesztje 400")

print("\n9) Admin hiba-teszt API")
c_apa = belep("apa", "titok1234")
calls.clear()
res = c_apa.post("/api/ertesitesek/hiba-teszt")
ok(res.status_code == 200 and calls and calls[-1]["topic"] == hiba_tema,
   "az admin hiba-tesztje a hiba-témára megy")
res = c_anya.post("/api/ertesitesek/hiba-teszt")
ok(res.status_code == 403, "a szülő nem küldhet hiba-tesztet")
res = c_anya.put("/api/ertesitesek/hiba-tema", json={"topic": "sulihub-x"})
ok(res.status_code == 403, "a szülő nem állíthat hiba-témát")
res = c_apa.put("/api/ertesitesek/hiba-tema", json={"topic": "__uj__"})
ok(res.status_code == 200 and res.get_json().get("topic", "").startswith("sulihub-"),
   "az admin új hiba-témát generálhat")

print("\nKÉSZ" if not _hibak else f"\nKÉSZ — {len(_hibak)} HIBA")
sys.exit(1 if _hibak else 0)
