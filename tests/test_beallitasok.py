# -*- coding: utf-8 -*-
"""
#172 teszt: admin beállítások a felületen (config.json + app_meta felülírás).

1) Elsőbbség: env > felületi felülírás > config.json > alapérték;
2) validáció (számok, ntfy-téma, időzóna, szünet-dátumok, átfedés-figyelmeztetés);
3) azonnali hatás: a `load_config()` és az app getterei restart nélkül látják;
4) diákok: config.json írás (.bak, `_comment` megőrzés), jelszó nem olvasható
   vissza, átnevezés/törlés adat esetén tiltva;
5) biztonsági másolatok: lista, visszaállítás, útvonal-bejárás tiltása;
6) API + szerep-kapu: kikapcsolt fiók-módban 404, session nélkül 401,
   szülő/gyerek 403, admin 200; a válasz nem tartalmaz jelszót.
"""
import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

work = Path(tempfile.mkdtemp(prefix="kreta_beall_"))
ALAP_CONFIG = {
    "_comment_teszt": "ez a komment maradjon meg",
    "HEADLESS": True,
    "SCRAPE_MESSAGES": True,
    "AUTH": {"FIOKOK": True},
    "SCHEDULER": {"ENABLED": False, "INTERVAL_MINUTES": 180, "START_HOUR": 0,
                  "END_HOUR": 24, "STALE_ALERT_HOURS": 12},
    "NTFY": {"TOPIC": "config-tema", "URL": "https://ntfy.sh",
             "NOTIFY_NEW": True, "INCLUDE_NAMES": False},
    "REWARDS": {"jegy_5": 500, "jegy_4": 200, "jegy_3": 0, "jegy_2": -200,
                "jegy_1": -500, "dicseret": 500, "megrovas": -500,
                "lecke_hiany": -300, "felszereles_hiany": -300},
    "KEYWORDS": {"dicseret": ["dicséret"], "megrovas": ["intő"],
                 "lecke_hiany": ["házi hiány"], "felszereles_hiany": ["felszerelés hiány"]},
    "CALENDAR": {"TIMEZONE": "Europe/Budapest", "REMINDER_MINUTES": 30,
                 "MESSAGE_DURATION_MINUTES": 30},
    "SYNC_SZUNET": [{"nev": "Téli szünet", "kezdo": "2026-12-19",
                     "vege": "2027-01-03", "napi_sync": True, "napi_ido": "18:00"}],
    "STUDENTS": [
        {"diak_nev": "Teszt Elek", "institute_code": "iskola", "username": "telek",
         "password": "titok-1", "active": True, "scrape_messages": True,
         "enable_rewards": True},
        {"diak_nev": "Teszt Anna", "institute_code": "iskola", "username": "tanna",
         "password": "titok-2", "active": True, "scrape_messages": True,
         "enable_rewards": True},
    ],
}
(work / "config.json").write_text(json.dumps(ALAP_CONFIG, ensure_ascii=False, indent=2),
                                  encoding="utf-8")
os.environ.update({
    "KRETA_DATA_DIR": str(work),
    "KRETA_DB_FILE": str(work / "kreta_adatok.db"),
    "KRETA_CONFIG_FILE": str(work / "config.json"),
    "KRETA_LOG_FILE": str(work / "sync.log"),
    "KRETA_CSATOLMANYOK_DIR": str(work / "csat"),
    "KRETA_SCHEDULER_STATE_FILE": str(work / "scheduler_state.json"),
    "KRETA_VERSION_FILE": str(work / "version.txt"),
    "PYTHONIOENCODING": "utf-8",
})
for _env in ("NTFY_TOPIC", "NTFY_URL", "NTFY_NOTIFY_NEW", "NTFY_NOTIFY_SUCCESS",
             "NTFY_INCLUDE_NAMES"):
    os.environ.pop(_env, None)
(work / "version.txt").write_text("2.14.0-test", encoding="utf-8")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import app as kreta  # noqa: E402
import kreta_beallitasok as kb  # noqa: E402
import kreta_felhasznalok as fh  # noqa: E402

kreta.init_db_extensions()

_hibak = []


def ok(condition, message):
    print(("  OK   " if condition else "  HIBA ") + message)
    if not condition:
        _hibak.append(message)


def config_olvas():
    return json.loads((work / "config.json").read_text(encoding="utf-8"))


def config_fiokok(be=True):
    cfg = config_olvas()
    cfg.setdefault("AUTH", {})["FIOKOK"] = be
    (work / "config.json").write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")


print("1) Elsőbbség: env > felület > config > alapérték")
ok(kb.topic_nev("https://ntfy.sh/kreta-abc") == "kreta-abc" and
   kb.topic_nev("kreta-abc") == "kreta-abc",
   "a téma URL és név formája egységesen névként jelenik meg")
info = kb.get_ertekek().get("SCHEDULER.INTERVAL_MINUTES") or {}
ok(info.get("config") == 180 and info.get("config_van") is True and info.get("alap") == 180,
   f"a config.json szerinti érték is a válaszban van: {info}")
ok(kb.get("NTFY.TOPIC") == "config-tema", "a globális ntfy a configból él (örökölt)")
ok("NTFY.TOPIC" not in kb.get_ertekek(),
   "a globális ntfy nem kerül a felületi értékek közé (env-only)")
ok(kb.get("ENABLE_REWARDS") is True and
   kb.get_ertekek()["ENABLE_REWARDS"]["forras"] == "default",
   "hiányzó kulcs → alapérték")

hibak, _ = kb.mentes({"SCHEDULER.INTERVAL_MINUTES": 60})
ok(not hibak, f"felületi mentés sikerült ({hibak})")
ok(kb.get("SCHEDULER.INTERVAL_MINUTES") == 60, "a felületi érték érvényesül")
ok(kb.get_ertekek()["SCHEDULER.INTERVAL_MINUTES"]["forras"] == "ui", "a forrás: ui")
info = kb.get_ertekek()["SCHEDULER.INTERVAL_MINUTES"]
ok(info["ertek"] == 60 and info["config"] == 180,
   "a felülírás mellett a config.json szerinti érték is látszik (180)")

hibak, _ = kb.mentes({"NTFY.TOPIC": "ui-tema"})
ok(hibak and "környezeti" in hibak[0],
   f"a globális ntfy csak env-ből állítható: {hibak}")

os.environ["NTFY_TOPIC"] = "env-tema"
ok(kb.get("NTFY.TOPIC") == "env-tema", "az env adja a globális ntfy-t")
ok(kreta.ntfy_topic() == "env-tema", "az app dinamikus gettere is az env-et adja")
os.environ.pop("NTFY_TOPIC")
ok(kb.get("NTFY.TOPIC") == "config-tema", "env nélkül a (örökölt) config értéke")

kb.visszaallitas("SCHEDULER.INTERVAL_MINUTES")
ok(kb.get("SCHEDULER.INTERVAL_MINUTES") == 180 and
   kb.get_ertekek()["SCHEDULER.INTERVAL_MINUTES"]["forras"] == "config",
   "„Alapértékre” → vissza a config-értékre")

print("\n2) Validáció")
hibak, _ = kb.mentes({"SCHEDULER.INTERVAL_MINUTES": 1})
ok(hibak and "5" in hibak[0], f"túl kicsi intervallum elutasítva: {hibak}")
hibak, _ = kb.mentes({"SYNC_SZUNET": [{"nev": "Rossz", "kezdo": "2026-12-01",
                                       "vege": "2026-11-01", "napi_sync": True}]})
ok(hibak, f"fordított dátumtartam elutasítva: {hibak}")
hibak, figyelmeztetesek = kb.mentes({"SYNC_SZUNET": [
    {"nev": "Első", "kezdo": "2026-12-01", "vege": "2026-12-10", "napi_sync": True,
     "napi_ido": "18:00"},
    {"nev": "Második", "kezdo": "2026-12-08", "vege": "2026-12-15", "napi_sync": False,
     "napi_ido": "18:00"},
]})
ok(not hibak and figyelmeztetesek and "átfed" in figyelmeztetesek[0],
   f"átfedés → figyelmeztetés: {figyelmeztetesek}")
ok(len(kb.get("SYNC_SZUNET")) == 2, "az intervallumlista mentve")
kb.visszaallitas("SYNC_SZUNET")

print("\n2b) Teljes visszaállítás (minden felületi felülírás)")
kb.mentes({"SCHEDULER.INTERVAL_MINUTES": 45, "SZUNET_AKTIV": False})
kreta.set_meta("digest_settings", '{"enabled": false}')
kreta.set_meta("orarend_szinek", '{"Teszt Elek": "#000000"}')
darab = kb.felulirasok_torlese()
ok(darab >= 2, f"a felülírások száma visszajön ({darab})")
ok(kb.get_ertekek()["SCHEDULER.INTERVAL_MINUTES"]["forras"] == "config",
   "a skalár felülírás törölve → config-érték")
ok(kreta.get_meta("digest_settings", "") == "" and kreta.get_meta("orarend_szinek", "") == "",
   "a digest- és szín-felülírás is törölve")
ok(kb.get("SZUNET_AKTIV") is True, "a SZUNET_AKTIV visszaáll a configra")

print("\n3) Azonnali hatás (restart nélkül)")
ok(kreta.scheduler_config()["enabled"] is False, "kiindulás: ütemező ki")
kb.mentes({"SCHEDULER.ENABLED": True, "SCHEDULER.INTERVAL_MINUTES": 30,
           "SZUNET_AKTIV": False})
ok(kreta.scheduler_config()["enabled"] is True and
   kreta.scheduler_config()["interval_minutes"] == 30,
   "az ütemező a felületi értéket látja")
ok(kreta.szunet_config() == [], "a SZUNET_AKTIV=false üres szünetlistát ad")
os.environ["NTFY_TOPIC"] = "dinamikus-tema"
ok(kreta.ntfy_topic() == "dinamikus-tema" and
   kreta._ntfy_target()[1] == "dinamikus-tema",
   "az ntfy getterek restart nélkül követik az env-értéket")
os.environ.pop("NTFY_TOPIC")
kb.visszaallitas("SZUNET_AKTIV")

print("\n4) Diákok (config.json írás)")
lista = kb.diakok_lista()
ok(len(lista) == 2, "két diák a listában")
ok(all("password" not in d for d in lista), "a lista nem tartalmaz jelszót")
ok(all(d["password_set"] for d in lista), "a jelszó „beállítva” jelzést kap")
ok(all("szin" in d for d in lista), "a diák színe is a listában van")

hibak = kb.diak_ment({"diak_nev": "Új Diák", "institute_code": "iskola",
                      "username": "ujdiak", "active": True})
ok(hibak and "jelszó" in hibak[0].lower(), f"aktív új diáknál kötelező a jelszó: {hibak}")
hibak = kb.diak_ment({"diak_nev": "Inaktív Diák", "institute_code": "",
                      "username": "", "active": False})
ok(not hibak, f"inaktív diák jelszó nélkül is felvehető ({hibak})")
kb.diak_torol("Inaktív Diák")
hibak = kb.diak_ment({"diak_nev": "Teszt Elek", "institute_code": "iskola",
                      "username": "telek", "active": True, "password": "uj"})
ok(hibak and "létezik" in hibak[0], f"duplikált név elutasítva: {hibak}")

hibak = kb.diak_ment({"diak_nev": "Új Diák", "institute_code": "iskola",
                      "username": "ujdiak", "password": "uj-titok", "active": True,
                      "scrape_messages": False, "enable_rewards": True,
                      "szin": "#ff0000"})
ok(not hibak, f"új diák felvéve ({hibak})")
uj = [d for d in kb.diakok_lista() if d["diak_nev"] == "Új Diák"]
ok(uj and uj[0]["szin"] == "#ff0000", "a diák színe mentődik (app_meta)")
cfg = config_olvas()
ok(cfg.get("_comment_teszt") == "ez a komment maradjon meg", "a _comment kulcs megmarad")
ok(any(s.get("diak_nev") == "Új Diák" and s.get("password") == "uj-titok"
       for s in cfg["STUDENTS"]), "az új diák (és a jelszó) a configba került")
ok(len(kb.sajat_backupok()) >= 1, "a mentés .bak-ot készített")

conn = sqlite3.connect(kreta.DB_FILE)
conn.execute("INSERT INTO esemenyek (diak_nev, esemeny_tipus) VALUES (?, ?)",
             ("Teszt Elek", "Értékelés"))
conn.commit()
conn.close()
hibak = kb.diak_ment({"diak_nev": "Teszt Elek Új", "institute_code": "iskola",
                      "username": "telek", "active": True}, eredeti="Teszt Elek")
ok(hibak and "nem nevezhető át" in hibak[0],
   f"adat mellett az átnevezés tiltott: {hibak}")
hibak = kb.diak_ment({"diak_nev": "Teszt Anna2", "institute_code": "iskola",
                      "username": "tanna", "active": True}, eredeti="Teszt Anna")
ok(not hibak, f"adat nélkül az átnevezés megy ({hibak})")
ok(any(s["diak_nev"] == "Teszt Anna2" for s in kb.diakok_lista()),
   "az új név megjelenik")

siker, uzenet = kb.diak_torol("Teszt Elek")
ok(not siker and "nem törölhető" in uzenet, f"adat mellett a törlés tiltott: {uzenet}")
siker, uzenet = kb.diak_torol("Új Diák")
ok(siker, f"adat nélkül a törlés megy: {uzenet}")

print("\n5) Biztonsági másolatok")
for i in range(7):
    kb.diak_ment({"diak_nev": f"Temp {i}", "institute_code": "iskola",
                  "username": f"temp{i}", "password": "x", "active": False})
ok(len(kb.sajat_backupok()) <= 5,
   f"a saját .bak-ok száma legfeljebb 5 ({len(kb.sajat_backupok())})")
mentesek = kb.backupok()
ok(mentesek, "a backup lista nem üres")
hibak = kb.backup_visszaallitas("../../etc/passwd")
ok(hibak, f"útvonal-bejárás elutasítva: {hibak}")
elozo_konfig = (work / "config.json").read_text(encoding="utf-8")
kb.diak_ment({"diak_nev": "Vissza Teszt", "institute_code": "iskola",
              "username": "vissza", "password": "x", "active": False})
cel = [b for b in kb.backupok() if b["sajat"]]
ok(cel, "van visszaállítható saját .bak")

# A megtekintő maszkolja a jelszót (a legfrissebb .bak az előző configot tartalmazza).
kb.diak_ment({"diak_nev": "Maszk Teszt", "institute_code": "iskola",
              "username": "maszk", "password": "szupertitok", "active": True})
kb.diak_ment({"diak_nev": "Maszk Teszt", "institute_code": "iskola",
              "username": "maszk", "active": False}, eredeti="Maszk Teszt")
uj_bak = None
for jelolt in kb.backupok():
    proba, _h, _m = kb.backup_tartalom(jelolt["nev"], titkok=True)
    if "szupertitok" in proba:
        uj_bak = jelolt["nev"]
        break
ok(uj_bak is not None, "a Maszk Teszt jelszava benne van a legfrissebb .bak-ok egyikében")
tartalom, hibak_m, maszkolt = kb.backup_tartalom(uj_bak)
ok(not hibak_m and maszkolt and '"***"' in tartalom and "szupertitok" not in tartalom,
   "a .bak megtekintő alapból maszkolja a KRÉTA-jelszót")
tartalom2, hibak_m2, maszkolt2 = kb.backup_tartalom(uj_bak, titkok=True)
ok(not hibak_m2 and not maszkolt2 and "szupertitok" in tartalom2,
   "titkok=True esetén a teljes tartalom jön")
ok(kb.backup_tartalom("../../etc/passwd")[1], "a megtekintő is elutasítja az útvonal-bejárást")
kb.diak_torol("Maszk Teszt")

cfg_tart, cfg_hibak, cfg_maszkolt = kb.config_megtekintes()
ok(not cfg_hibak and cfg_maszkolt and '"***"' in cfg_tart and "titok-1" not in cfg_tart,
   "a jelenlegi config megtekintője is maszkolja a jelszót")
cfg_tart2, _cfg_h2, cfg_m2 = kb.config_megtekintes(titkok=True)
ok(not cfg_m2 and "titok-1" in cfg_tart2,
   "titkok=True esetén a jelenlegi config teljes tartalma jön")

hibak = kb.backup_visszaallitas(cel[0]["nev"])
ok(not hibak, f"a visszaállítás lefutott ({hibak})")
ok("Vissza Teszt" not in (work / "config.json").read_text(encoding="utf-8"),
   "a visszaállított config a korábbi állapot")

print("\n6) API és szerep-kapu")
config_fiokok(False)
client = kreta.app.test_client()
ok(client.get("/beallitasok").status_code == 404,
   "kikapcsolt fiók-módban a beállítások oldal 404")
ok(client.get("/api/beallitasok").status_code == 404,
   "kikapcsolt fiók-módban a beállítás-API 404")

config_fiokok(True)
ok(client.get("/beallitasok").status_code == 302, "session nélkül a loginra irányít")
ok(client.get("/api/beallitasok").status_code == 401, "session nélkül az API 401")

res = client.post("/belepes/elso-admin", data={
    "nev": "Admin", "felhasznalonev": "admin", "jelszo": "titok1234",
    "jelszo2": "titok1234"})
ok(res.status_code == 302, f"első admin létrejött ({res.status_code})")
res = client.get("/beallitasok")
html = res.get_data(as_text=True)
ok(res.status_code == 200, "adminnak a beállítások oldal 200")
ok("Diákok" in html and "Fiókok" in html and "Szinkron" in html and
   "Rendszer" in html, "az oldal a hét fület tartalmazza")
ok('id="pane-fiokok"' in html and 'id="fiokTabla"' in html,
   "a fiókkezelő külön füléként be van ágyazva")
ok("A jelszó sosem olvasható vissza" in html, "a jelszómező írásvédett magyarázata ott van")

res = client.get("/api/beallitasok")
adat = res.get_json() or {}
ok(res.status_code == 200 and "ertekek" in adat and "diakok" in adat,
   "a beállítás-API válaszol")
ok(all("password" not in d for d in adat.get("diakok") or []),
   "az API nem adja vissza a jelszót")
ok("SCHEDULER.ENABLED" in (adat.get("ertekek") or {}), "a beállítás-kulcsok benne vannak")
ok((adat.get("rendszer") or {}).get("verzio") == "2.14.0-test",
   "a rendszer-információ a verziót adja")
ok((adat.get("ntfy") or {}).get("topic") == "config-tema",
   "a ntfy-állapotkártya a tényleges témát adja")
ok("config.json" in json.dumps(adat.get("backupok") or []), "a .bak lista is benne van")

res = client.put("/api/beallitasok", json={"ertekek": {"REWARDS.jegy_5": 750}})
ok(res.status_code == 200 and
   (res.get_json() or {}).get("ertekek", {}).get("REWARDS.jegy_5", {}).get("ertek") == 750,
   "a jutalom összege menthető")
ok(kreta.load_config()["REWARDS"]["jegy_5"] == 750, "az érték a config-fogyasztóknál is él")
naplo = (work / "sync.log").read_text(encoding="utf-8")
ok("[Beállítások] [admin]" in naplo, "az audit-sor tartalmazza, ki mentett")

res = client.post("/api/beallitasok/overrides/torles")
adat_reset = res.get_json() or {}
ok(res.status_code == 200 and
   adat_reset.get("ertekek", {}).get("REWARDS.jegy_5", {}).get("forras") == "config",
   "a teljes felülírás-törlés után a config értéke él")
ok(kreta.load_config()["REWARDS"]["jegy_5"] == 500, "a config értéke visszaállt (500)")
client.put("/api/digest/settings", json={"enabled": False})
res = client.put("/api/digest/settings", json={"reset": True})
ok(res.status_code == 200 and
   (res.get_json() or {}).get("settings", {}).get("enabled") is True,
   "a digest „reset” a config értékére áll vissza")

res = client.put("/api/beallitasok", json={"ertekek": {"SCHEDULER.START_HOUR": 99}})
ok(res.status_code == 400 and "errors" in (res.get_json() or {}),
   "érvénytelen érték → 400 + magyar hiba")

res = client.post("/api/beallitasok/diakok", json={
    "diak_nev": "API Diák", "institute_code": "iskola", "username": "apidiak",
    "password": "x", "active": False})
ok(res.status_code == 200, "diák felvehető az API-n")
res = client.get("/api/beallitasok")
ok(any(d["diak_nev"] == "API Diák" for d in (res.get_json() or {}).get("diakok") or []),
   "az új diák a listában")

res = client.get("/api/beallitasok/config")
ok(res.status_code == 200 and
   "attachment" in (res.headers.get("Content-Disposition") or "") and
   "titok-1" in res.get_data(as_text=True),
   "a config letölthető (break-glass, titkokkal)")

bak_nev = (client.get("/api/beallitasok").get_json() or {}).get("backupok", [{}])[0].get("nev")
res = client.get("/api/beallitasok/backup/" + bak_nev)
adat_bak = res.get_json() or {}
ok(res.status_code == 200 and adat_bak.get("maszkolt") and '"***"' in (adat_bak.get("tartalom") or ""),
   "a .bak megtekinthető, a jelszavak maszkolva")
res = client.get("/api/beallitasok/backup/" + bak_nev + "?titkok=1")
adat_bak2 = res.get_json() or {}
ok(res.status_code == 200 and adat_bak2.get("maszkolt") is False,
   "titkok=1 esetén a teljes .bak tartalom jön")
res = client.get("/api/beallitasok/backup/config.json")
ok(res.status_code == 400, "nem .bak- névre a megtekintő 400")

res = client.get("/api/beallitasok/config/tartalom")
ok(res.status_code == 200 and (res.get_json() or {}).get("maszkolt")
   and '"***"' in ((res.get_json() or {}).get("tartalom") or ""),
   "a jelenlegi config megtekinthető (maszkolva)")
res = client.get("/api/beallitasok/config/tartalom?titkok=1")
ok(res.status_code == 200 and (res.get_json() or {}).get("maszkolt") is False,
   "titkok=1 esetén a jelenlegi config teljes tartalma jön")

res = client.post("/api/beallitasok/backup/..%2F..%2Fetc%2Fpasswd/visszaallitas")
ok(res.status_code in (400, 404), "a visszaállítás útvonal-bejárást elutasít")
res = client.post("/api/beallitasok/backup/config.json/visszaallitas")
ok(res.status_code == 400 and "érvénytelen" in json.dumps(res.get_json() or {}, ensure_ascii=False).lower(),
   "nem .bak- névre a visszaállítás 400")

fh.create_user("szulo1", "Szülő", "szulo", "titok1234")
fh.create_user("gyerek1", "Gyerek", "gyerek", "titok1234", "Teszt Elek")
for nev, felhasznalo, jelszo in (("szülő", "szulo1", "titok1234"),
                                 ("gyerek", "gyerek1", "titok1234")):
    c = kreta.app.test_client()
    c.post("/belepes", data={"felhasznalonev": felhasznalo, "jelszo": jelszo})
    ok(c.get("/api/beallitasok").status_code == 403,
       f"a {nev} nem érheti el a beállítás-API-t")
    ok(c.get("/beallitasok").status_code == 403,
       f"a {nev} nem érheti el a beállítások oldalt")

print("\nKÉSZ" if not _hibak else f"\nKÉSZ — {len(_hibak)} HIBA")
sys.exit(1 if _hibak else 0)
