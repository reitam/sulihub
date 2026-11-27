# -*- coding: utf-8 -*-
"""
Profilválasztó (Kaneo #169) – szerveroldali alapok.

- a `/` a config aktív diákjaiból állítja elő a profilkártyákat (config-sorrend,
  dedup, inaktív nélkül, 2–10+ diákkal is);
- a modál és a fejléc-kapcsoló csak ≥2 aktív diáknál jelenik meg;
- a `#filterDiak` továbbra is tartalmazza az inaktív/DB-s neveket is;
- a kereső `diak` paramétere visszafelé kompatibilis, és FTS + LIKE úton is szűr.
"""
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
work = Path(tempfile.mkdtemp(prefix="kreta_profil_"))
db = work / "kreta_adatok.db"
config_path = work / "config.json"

AKTIVAK = [
    "Első Gyerek", "Második Gyerek", "Harmadik Gyerek", "Negyedik Gyerek",
    "Ötödik Gyerek", "Hatodik Gyerek", "Hetedik Gyerek", "Nyolcadik Gyerek",
    "Kilencedik Gyerek", "Teszt & Elek",
]
INAKTIVAK = ["Inaktív Egy", "Inaktív Kettő"]


def config_ir(aktívak, inaktívak=()):
    students = [{"diak_nev": nev, "active": True} for nev in aktívak]
    students += [{"diak_nev": nev, "active": False} for nev in inaktívak]
    config_path.write_text(json.dumps({"STUDENTS": students}, ensure_ascii=False),
                           encoding="utf-8")


config_ir(AKTIVAK, INAKTIVAK)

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

# Kereső-teszthez két diák közös kulcsszóval (esemény, üzenet, hiányzás).
conn = sqlite3.connect(db)
for diak in ("Első Gyerek", "Második Gyerek"):
    conn.execute(
        "INSERT INTO esemenyek (diak_nev, esemeny_tipus, tantargy, ertek, szam_ertek,"
        " suly_szazalek, bej_datum, hatarido, tema, cim, tartalom, kesz, tanev)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,0,?)",
        (diak, "Értékelés", "Matematika", "Jeles(5)", 5, 100, "2026. 10. 20.", "",
         "Közös témakör", "Dolgozat", "Közös tartalom a kereséshez", "2026/2027"))
    conn.execute(
        "INSERT INTO uzenetek (diak_nev, felado, targy, idopont, szoveg)"
        " VALUES (?,?,?,?,?)",
        (diak, "Iskola", "Közös üzenet", "2026. 10. 19. 10:00",
         "Közös szöveg a kereséshez"))
    conn.execute(
        "INSERT INTO hianyzasok (diak_nev, mulasztas_datum, ora_sorszam, perc, tantargy,"
        " tema, tanar, mulasztas_tipus, igazolt, tanorai_celu, igazolas_tipus,"
        " rogzites_datum, kreta_id)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (diak, "2026-10-21", 3, None, "Matematika", "Közös hiányzás", "Tanár",
         "Hiányzás", 0, "Nem", "", "2026-10-21", "h-" + diak))
conn.commit()
conn.close()

sys.path.insert(0, str(ROOT))
import app as kreta  # noqa: E402

client = kreta.app.test_client()
_hibak = []


def ok(condition, message):
    print(("  OK   " if condition else "  HIBA ") + message)
    if not condition:
        _hibak.append(message)


def html():
    r = client.get("/")
    ok(r.status_code == 200, f"GET / -> HTTP 200 ({r.status_code})")
    return r.get_data(as_text=True)


def kartyak(text):
    return re.findall(r'class="profil-kartya" data-diak="([^"]*)"', text)


def select_resz(text, select_id):
    m = re.search(r'<select id="' + re.escape(select_id) + r'".*?</select>', text, re.S)
    return m.group(0) if m else ""


print("1) 10 aktív + 2 inaktív diák: profilkártyák és a választó")
h = html()
kartya = kartyak(h)
ok(len(kartya) == 10, f"10 profilkártya van ({len(kartya)})")
ok(kartya == [n.replace("&", "&amp;") for n in AKTIVAK],
   f"config-sorrendben, inaktív nélkül: {kartya}")
ok('id="profilModal"' in h and 'id="profilKapcsolo"' in h,
   "a profilválasztó modál és a fejléc-kapcsoló megvan")
ok('id="profilSzuloi"' in h and "Szülői nézet" in h,
   "a szülői nézet gomb megvan")
ok("Nem belépés, nincs jelszó/PIN" in h,
   "a felület őszintén jelzi, hogy ez nem belépés")
ok("js/profil.js" in h, "a profil.js be van töltve")

filter_diak = select_resz(h, "filterDiak")
ok(all(n.replace("&", "&amp;") in filter_diak for n in AKTIVAK + INAKTIVAK),
   "a #filterDiak továbbra is tartalmazza az aktív és inaktív neveket is")
ok('data-diak="Teszt &amp; Elek"' in h,
   "a kártyák data-diak attribútuma HTML-escape-elt")

print("\n2) Kereső diak-szűrő (LIKE + FTS, visszafelé kompatibilis)")
r = client.get("/api/kereses", query_string={"q": "közös", "diak": "Első Gyerek"})
d = r.get_json() or {}
ok(r.status_code == 200 and d.get("count", 0) > 0, f"van találat (HTTP {r.status_code})")
ok(all(t.get("diak") == "Első Gyerek" for t in d.get("talalatok", [])),
   f"csak az Első Gyerek találatai: {[t.get('diak') for t in d.get('talalatok', [])]}")
ok(d.get("diak") == "Első Gyerek", "a válasz visszaadja a szűrt diákot")

r = client.get("/api/kereses", query_string={"q": "közös", "diak": ""})
d = r.get_json() or {}
diakok = {t.get("diak") for t in d.get("talalatok", [])}
ok({"Első Gyerek", "Második Gyerek"} <= diakok,
   f"üres diak = minden gyermek: {sorted(diakok)}")

r = client.get("/api/kereses", query_string={"q": "közös", "diak": "Nincs Ilyen"})
d = r.get_json() or {}
ok(d.get("count") == 0 and d.get("talalatok") == [],
   "ismeretlen diák -> 0 találat, nincs hiba")

r = client.get("/api/kereses", query_string={"q": "ös", "diak": "Második Gyerek"})
d = r.get_json() or {}
ok(r.status_code == 200 and all(t.get("diak") == "Második Gyerek"
                                for t in d.get("talalatok", [])),
   "2 karakteres (LIKE-út) is szűr diákra")

print("\n3) <2 aktív diák: nincs profil-UI")
config_ir(["Egyetlen Gyerek"], INAKTIVAK)
h = html()
ok('id="profilModal"' not in h and 'id="profilKapcsolo"' not in h,
   "1 aktív diáknál nincs profilválasztó")
ok("Egyetlen Gyerek" in select_resz(h, "filterDiak"),
   "a gyermek-szűrő viszont továbbra is működik")

config_ir(["Egyetlen Gyerek", "Második Gyerek"], INAKTIVAK)
h = html()
ok('id="profilModal"' in h and 'id="profilKapcsolo"' in h,
   "2 aktív diáknál ismét van profilválasztó")

print("\nKÉSZ" if not _hibak else f"\nKÉSZ – {len(_hibak)} HIBA")
sys.exit(1 if _hibak else 0)
