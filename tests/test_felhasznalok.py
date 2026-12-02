# -*- coding: utf-8 -*-
"""
#171 teszt: fiók-alapú belépés (konfigból kapcsolható) + szerveroldali elhatárolás.

1) `AUTH.FIOKOK` KI → a régi, nyitott viselkedés (a #169 profilválasztó marad);
2) BE → session nélkül nincs adat (oldal: 302 a loginra, API: 401);
3) első admin bootstrap, majd admin fiókkezelés (lista/létrehozás/szerkesztés/jelszó);
4) szerepek: admin (minden + fiókok), szülő (minden gyerek, nincs fiókkezelés),
   gyerek (csak a saját adatai; más gyerekre 403, írásra is);
5) lockout-védelem (az utolsó admin nem deaktiválható), jelszóváltás → session kihal.
"""
import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

work = Path(tempfile.mkdtemp(prefix="kreta_fiokok_"))
(work / "config.json").write_text(json.dumps({
    "HEADLESS": True, "SYNC_MODE": "api",
    "STUDENTS": [
        {"diak_nev": "Elso Gyerek", "active": True},
        {"diak_nev": "Masodik Gyerek", "active": True},
    ],
    "AUTH": {"FIOKOK": False},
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
import kreta_felhasznalok as fh  # noqa: E402

kreta.init_db_extensions()

_hibak = []


def ok(condition, message):
    print(("  OK   " if condition else "  HIBA ") + message)
    if not condition:
        _hibak.append(message)


def config_be(fiokok=True):
    cfg = json.loads((work / "config.json").read_text(encoding="utf-8"))
    cfg.setdefault("AUTH", {})["FIOKOK"] = fiokok
    (work / "config.json").write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")


def bejelentkezes(felhasznalonev, jelszo):
    c = kreta.app.test_client()
    res = c.post("/belepes", data={"felhasznalonev": felhasznalonev, "jelszo": jelszo})
    return c, res


print("0) Séma: a fióktábla létrejön (v8)")
conn = sqlite3.connect(kreta.DB_FILE)
tablak = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
verzio = conn.execute("SELECT value FROM app_meta WHERE key='schema_version'").fetchone()
conn.close()
ok("felhasznalok" in tablak, "a 'felhasznalok' tábla létezik")
ok(verzio and int(verzio[0]) >= 8, f"a sémaverzió >= 8 ({verzio[0] if verzio else '-'})")

print("\n1) Kapcsoló KI: a régi, nyitott viselkedés")
client = kreta.app.test_client()
ok(client.get("/").status_code == 200, "a főoldal belépés nélkül is 200")
ok(client.get("/api/esemenyek").status_code == 200, "az API nyitott")
ok(client.get("/felhasznalok").status_code == 404, "a fiókkezelő oldal 404 (ki van kapcsolva)")
ok(client.get("/api/felhasznalok").status_code == 404, "a fiók-API 404 (ki van kapcsolva)")
ok(client.post("/api/felhasznalok", json={"nev": "X", "felhasznalonev": "x",
                                          "szerep": "admin", "jelszo": "x12345678"}
              ).status_code == 404, "fiók létrehozása 404 (ki van kapcsolva)")
res = client.get("/belepes")
ok(res.status_code == 302 and res.headers.get("Location", "").rstrip("/") == "",
   f"a /belepes a főoldalra irányít ({res.status_code})")
html = client.get("/").get_data(as_text=True)
ok("profilKapcsolo" in html or "profilModal" in html,
   "a #169 profilválasztó megmarad (2+ aktív diák)")
ok("/static/js/profil.js" in html, "a profil.js betölt (nyitott mód)")

print("\n2) Kapcsoló BE: session nélkül nincs adat")
config_be(True)
res = client.get("/")
ok(res.status_code == 302 and "/belepes" in res.headers.get("Location", ""),
   f"a főoldal a loginra irányít ({res.status_code})")
ok(client.get("/api/esemenyek").status_code == 401, "az API session nélkül 401")
ok(client.get("/static/img/sulihub-favicon.png").status_code == 200,
   "a statikus fájlok a login oldalhoz nyitottak")

print("\n3) Első admin (bootstrap)")
res = client.get("/belepes")
ok(res.status_code == 200 and "első admin" in res.get_data(as_text=True).lower(),
   "a login oldal az első admin űrlapot mutatja")
res = client.post("/belepes/elso-admin", data={
    "nev": "Anya", "felhasznalonev": "anya", "jelszo": "titok1234", "jelszo2": "titok1234"})
ok(res.status_code == 302, f"az első admin létrejött ({res.status_code})")
ok(fh.has_active_users(), "van aktív fiók")
res = client.post("/belepes/elso-admin", data={
    "nev": "X", "felhasznalonev": "x", "jelszo": "titok1234", "jelszo2": "titok1234"})
ok(res.status_code == 404, "a bootstrap csak egyszer fut (másodszor 404)")

print("\n4) Admin: fiókok kezelése")
ok(client.get("/").status_code == 200, "belépve a főoldal 200")
html_admin = client.get("/").get_data(as_text=True)
ok("felhasznaloMenuBtn" in html_admin, "fiók-módban a fiók-menü látszik")
ok("app-user-nev" in html_admin and "app-user-szerep" in html_admin,
   "a fejlécben a teljes név és a szerep is megjelenik (#176)")
ok("profilKapcsolo" not in html_admin and "profilModal" not in html_admin,
   "fiók-módban nincs profilválasztó/modál (#173)")
ok("/static/js/profil.js" not in html_admin, "fiók-módban a profil.js sem töltődik (#173)")
ok(client.get("/felhasznalok").status_code == 200, "a fiókkezelő oldal adminnak 200")
ok(fh.count_active_admins() == 1, "1 aktív admin")
uid_gyerek = fh.create_user("bogi", "Boglárka", "gyerek", "jelszo123", "Masodik Gyerek")
ok(uid_gyerek > 0, "diák-fiók létrehozva")
try:
    fh.create_user("bogi2", "Bogi2", "gyerek", "jelszo123", "Masodik Gyerek")
    ok(False, "egy diákhoz nem lehet két aktív fiók")
except ValueError as exc:
    ok("már van aktív fiók" in str(exc), f"diák-duplikáció tiltva: {exc}")
res = client.get("/api/felhasznalok")
adat = res.get_json() or {}
ok(res.status_code == 200 and len(adat.get("felhasznalok") or []) == 2,
   f"2 fiók a listában ({len(adat.get('felhasznalok') or [])})")
ok(all("jelszo_hash" not in u for u in adat.get("felhasznalok") or []), "a lista nem ad jelszó-hash-t")
res = client.post("/api/felhasznalok", json={
    "felhasznalonev": "apa", "nev": "Apa", "szerep": "szulo", "jelszo": "jelszo123"})
ok(res.status_code == 200, f"API-létrehozás adminnak 200 ({res.status_code})")
admin = fh.get_by_username("anya")
try:
    fh.update_user(admin["id"], aktiv=False)
    ok(False, "az utolsó admin deaktiválható (nem szabadna)")
except ValueError as exc:
    ok("utolsó aktív admin" in str(exc), f"lockout-védelem: {exc}")

print("\n5) Gyerek: csak a saját adatai")
client2, res = bejelentkezes("bogi", "jelszo123")
ok(res.status_code == 302, f"a diák belépett ({res.status_code})")
ok(client2.get("/api/esemenyek").status_code == 200, "saját (szűrő nélküli) kérés 200")
ok(client2.get("/api/esemenyek?diak=Masodik%20Gyerek").status_code == 200, "a saját nevére 200")
ok(client2.get("/api/esemenyek?diak=Elso%20Gyerek").status_code == 403,
   "másik gyerek adata 403")
ok(client2.get("/api/kereses?q=gyerek&diak=Elso%20Gyerek").status_code == 403,
   "a kereső sem nyit más gyereket")
ok(client2.get("/felhasznalok").status_code == 403, "a fiókkezelő oldal a diáknak 403")
ok(client2.get("/api/felhasznalok").status_code == 403, "a fiók-API a diáknak 403")
ok(client2.get("/api/sync/start", method="POST").status_code == 403,
   "a szinkron indítás a diáknak 403")
html = client2.get("/").get_data(as_text=True)
ok("profilKapcsolo" not in html and "profilModal" not in html,
   "a diáknál nincs profilválasztó a HTML-ben")
ok("btnSync" not in html, "a diáknál nincs Frissítés gomb")

conn = sqlite3.connect(kreta.DB_FILE)
conn.execute("INSERT INTO esemenyek (diak_nev, esemeny_tipus, tantargy, hatarido, letrehozva)"
             " VALUES ('Elso Gyerek', 'Házi feladat', 'Matematika', '2026-12-10', '2026-12-02')")
conn.commit()
esemeny_id = conn.execute(
    "SELECT id FROM esemenyek WHERE diak_nev='Elso Gyerek'").fetchone()[0]
conn.close()
ok(client2.post("/api/esemeny/statusz", json={"id": esemeny_id, "kesz": True}).status_code == 403,
   "más eseményének kész jelölése 403")
res = client2.post("/api/kommentek", json={
    "cel_tipus": "esemeny", "cel_kulcs": "x1", "szoveg": "teszt",
    "diak_nev": "Elso Gyerek"})
ok(res.status_code == 200, f"a megjegyzés a saját gyerekéhez kerül ({res.status_code})")
conn = sqlite3.connect(kreta.DB_FILE)
sor = conn.execute("SELECT diak_nev FROM kommentek WHERE cel_kulcs='x1'").fetchone()
conn.close()
ok(sor and sor[0] == "Masodik Gyerek", f"a diák neve kényszerítve: {sor}")

print("\n6) Szülő: minden gyerek, de nincs fiókkezelés")
client3, res = bejelentkezes("apa", "jelszo123")
ok(res.status_code == 302, f"a szülő belépett ({res.status_code})")
ok(client3.get("/api/esemenyek?diak=Elso%20Gyerek").status_code == 200,
   "a szülő más gyereket is lát")
ok(client3.get("/api/felhasznalok").status_code == 403, "a fiók-API a szülőnek 403")
ok(client3.get("/felhasznalok").status_code == 403, "a fiókkezelő oldal a szülőnek 403")
ok(client3.get("/api/sync/status").status_code == 200, "a szinkron státusz a szülőnek 200")

print("\n7) Jelszóváltás: a többi session kihal")
apa = fh.get_by_username("apa")
fh.set_password(apa["id"], "ujjelszo99")
ok(client3.get("/api/esemenyek").status_code == 401,
   "a régi session a jelszóváltás után érvénytelen")
client4, res = bejelentkezes("apa", "jelszo123")
ok(res.status_code == 401, "a régi jelszóval nem lehet belépni")
client4, res = bejelentkezes("apa", "ujjelszo99")
ok(res.status_code == 302, "az új jelszóval igen")

print("\n7b) Saját jelszóváltás + admin jelszó-reset")
ok(client2.get("/jelszo").status_code == 200, "a /jelszo oldal belépve 200")
res = client2.post("/jelszo", data={"regi": "rossz", "uj": "ujbogi123", "uj2": "ujbogi123"})
ok(res.status_code == 400 and "jelenlegi jelszó" in res.get_data(as_text=True),
   "rossz jelenlegi jelszó → hiba")
res = client2.post("/jelszo", data={"regi": "jelszo123", "uj": "ujbogi123", "uj2": "mas"})
ok(res.status_code == 400, "nem egyező új jelszó → hiba")
res = client2.post("/jelszo", data={"regi": "jelszo123", "uj": "ujbogi123", "uj2": "ujbogi123"})
ok(res.status_code == 302, f"sikeres jelszóváltás (redirect, {res.status_code})")
ok(client2.get("/").status_code == 200, "a saját session megmarad")
c_uj, res = bejelentkezes("bogi", "ujbogi123")
ok(res.status_code == 302, "az új jelszóval belép")
c_regi, res = bejelentkezes("bogi", "jelszo123")
ok(res.status_code == 401, "a régi jelszóval nem lehet belépni")
bogi = fh.get_by_username("bogi")
res = client.post(f"/api/felhasznalok/{bogi['id']}/jelszo", json={"jelszo": "adminalt123"})
ok(res.status_code == 200, f"az admin beállítja a diák jelszavát ({res.status_code})")
ok(c_uj.get("/api/esemenyek").status_code == 401, "a diák régi sessionje kihal")
c_adminalt, res = bejelentkezes("bogi", "adminalt123")
ok(res.status_code == 302, "az admin által beállított jelszóval belép")
client_apa, _ = bejelentkezes("apa", "ujjelszo99")
res = client_apa.post(f"/api/felhasznalok/{bogi['id']}/jelszo", json={"jelszo": "x12345678"})
ok(res.status_code == 403, "a szülő nem állíthat be jelszót")

print("\n8) Belépés-korlátozás (5 hibás próba)")
client5 = kreta.app.test_client()
for _ in range(5):
    client5.post("/belepes", data={"felhasznalonev": "bogi", "jelszo": "rossz"})
res = client5.post("/belepes", data={"felhasznalonev": "bogi", "jelszo": "jelszo123"})
ok(res.status_code == 401 and "Túl sok hibás próba" in res.get_data(as_text=True),
   "a sokadik hibás próba után zárolás")

print("\n9) Kikapcsolás: a fiókok megmaradnak, de nem kellenek")
config_be(False)
client6 = kreta.app.test_client()
ok(client6.get("/").status_code == 200, "kikapcsolva a főoldal nyitott")
ok(client6.get("/api/esemenyek").status_code == 200, "kikapcsolva az API nyitott")
ok(fh.has_active_users(), "a fiókok megmaradtak a DB-ben")

print("\n" + "=" * 60)
if _hibak:
    print(f"BUKOTT ({len(_hibak)} hiba)")
    for hiba in _hibak:
        print("  -", hiba)
    sys.exit(1)
print("MINDEN ELLENŐRZÉS OK")
