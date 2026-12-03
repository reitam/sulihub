# -*- coding: utf-8 -*-
"""
#172 böngészős teszt: az admin Beállítások oldal betölt, a fülek működnek,
a diák felvétele és a szinkron-beállítás mentése látszik (app_meta), és a
felület mobilon sem csordul túl.
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
_hibak = []


def ok(c, m):
    print(("  OK   " if c else "  HIBA ") + m)
    if not c:
        _hibak.append(m)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


work = Path(tempfile.mkdtemp(prefix="kreta_beall_ui_"))
config = {
    "AUTH": {"FIOKOK": True},
    "SCHEDULER": {"ENABLED": False, "INTERVAL_MINUTES": 180, "START_HOUR": 0,
                  "END_HOUR": 24, "STALE_ALERT_HOURS": 12},
    "NTFY": {"TOPIC": "ui-teszt-tema", "URL": "https://ntfy.sh"},
    "REWARDS": {"jegy_5": 500},
    "KEYWORDS": {"dicseret": ["dicséret"]},
    "CALENDAR": {"TIMEZONE": "Europe/Budapest", "REMINDER_MINUTES": 30,
                 "MESSAGE_DURATION_MINUTES": 30},
    "SYNC_SZUNET": [{"nev": "Téli szünet", "kezdo": "2026-12-19", "vege": "2027-01-03",
                     "napi_sync": True, "napi_ido": "18:00"}],
    "STUDENTS": [
        {"diak_nev": "Teszt Elek", "institute_code": "iskola", "username": "telek",
         "password": "titok", "active": True},
        {"diak_nev": "Teszt Anna", "institute_code": "iskola", "username": "tanna",
         "password": "titok", "active": True},
    ],
}
(work / "config.json").write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
(work / "version.txt").write_text("2.14.0-ui", encoding="utf-8")

env = os.environ.copy()
env.update({
    "KRETA_DATA_DIR": str(work),
    "KRETA_DB_FILE": str(work / "kreta_adatok.db"),
    "KRETA_CONFIG_FILE": str(work / "config.json"),
    "KRETA_LOG_FILE": str(work / "sync.log"),
    "KRETA_CSATOLMANYOK_DIR": str(work / "csat"),
    "KRETA_SCHEDULER_STATE_FILE": str(work / "scheduler_state.json"),
    "KRETA_VERSION_FILE": str(work / "version.txt"),
    "PYTHONIOENCODING": "utf-8",
    "PYTHONUTF8": "1",
})
env.pop("NTFY_TOPIC", None)

subprocess.run([sys.executable, "kreta_playwright.py", "--init-db"], cwd=str(ROOT),
               env=env, capture_output=True, timeout=120)
res = subprocess.run(
    [sys.executable, "tools/felhasznalo.py", "--letrehoz", "admin", "--nev", "Admin",
     "--szerep", "admin", "--jelszo", "titok1234"],
    cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=120)
if res.returncode != 0:
    print("HIBA: az admin nem jött létre:", res.stdout, res.stderr)
    sys.exit(1)

port = free_port()
env.update({"KRETA_HOST": "127.0.0.1", "KRETA_PORT": str(port),
            "KRETA_SERVER": "flask", "KRETA_DEBUG": "0"})
proc = subprocess.Popen([sys.executable, "app.py"], cwd=str(ROOT), env=env,
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
try:
    base = f"http://127.0.0.1:{port}"
    for _ in range(60):
        try:
            with urllib.request.urlopen(base + "/health", timeout=1) as r:
                if r.status == 200:
                    break
        except Exception:
            time.sleep(0.3)
    else:
        print("HIBA: az app nem indult el")
        sys.exit(1)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1300, "height": 950})
        hibak = []
        page.on("pageerror", lambda exc: hibak.append(getattr(exc, "stack", str(exc))))
        page.on("console", lambda msg: hibak.append(msg.text) if msg.type == "error" else None)

        print("1) Belépés és az oldal betöltése")
        page.goto(base + "/belepes", wait_until="networkidle")
        page.fill("#felhasznalonev", "admin")
        page.fill("#jelszo", "titok1234")
        page.click("button[type=submit]")
        page.wait_for_load_state("networkidle")
        page.goto(base + "/beallitasok", wait_until="networkidle")
        page.wait_for_selector("#diakTabla tr", timeout=15000)
        ok("Beállítások" in page.content(), "a Beállítások oldal betölt")
        ok(len(page.query_selector_all("#beallTabs .nav-link")) == 7, "hét fül látszik")

        print("\n2) Diákok fül")
        page.wait_for_timeout(600)
        sorok = page.query_selector_all("#diakTabla tr")
        ok(len(sorok) == 2, f"két diák sora látszik ({len(sorok)})")
        ok("beállítva" in page.inner_text("#diakTabla"), "a jelszó „beállítva” jelzést kap")
        ok("titok" not in page.inner_text("#diakTabla"), "a jelszó nem jelenik meg")

        page.click("#ujDiakBtn")
        page.wait_for_selector("#diakModal.show", timeout=10000)
        ok(page.is_visible("#diakJelszo"), "az új diák modálban van jelszómező")
        ok(page.is_visible("#diakSzin"), "az új diák modálban van színválasztó")
        page.fill("#diakNev", "UI Diák")
        page.fill("#diakIntezmeny", "iskola")
        page.fill("#diakFelhasznalonev", "uidiak")
        page.fill("#diakJelszo", "uitszt-jelszo")
        page.click("#diakMentesBtn")
        page.wait_for_timeout(900)
        ok("UI Diák" in page.inner_text("#diakTabla"), "az új diák megjelenik a listában")
        mentett = json.loads((work / "config.json").read_text(encoding="utf-8"))
        ok(any(s.get("diak_nev") == "UI Diák" and s.get("password") == "uitszt-jelszo"
               for s in mentett.get("STUDENTS") or []),
           "a diák a config.json-ba íródott")

        print("\n2b) Fiókok fül (beágyazott fiókkezelő)")
        page.click("#tab-fiokok-gomb")
        page.wait_for_function(
            "() => (document.querySelector('#fiokTabla') || {}).innerText && "
            "document.querySelector('#fiokTabla').innerText.includes('admin')", timeout=15000)
        ok("admin" in page.inner_text("#fiokTabla"), "a fióklista betölt (admin)")
        page.click("#ujFiokBtn")
        page.wait_for_selector("#fiokModal.show", timeout=10000)
        ok(page.is_visible("#fiokNev"), "az „Új fiók” modál megnyílik a fülből")
        page.click("#fiokModal [data-bs-dismiss='modal']")
        page.wait_for_selector("#fiokModal.show", state="hidden", timeout=10000)
        page.wait_for_timeout(300)

        print("\n3) Szinkron fül (mentés + alapértékre)")
        page.click("#tab-szinkron-gomb")
        page.wait_for_timeout(400)
        ok(len(page.query_selector_all("#szunetTabla .szunet-sor")) == 1,
           "a meglévő szünet betöltődik")
        page.check("#schedEnabled")
        page.fill("#schedInterval", "45")
        page.click("[data-ment='pane-szinkron']")
        page.wait_for_timeout(900)
        ok("mentve" in page.inner_text("#beallSiker").lower(), "a mentés visszajelzést ad")
        ok("felületi beállítás" in page.inner_text("#pane-szinkron"),
           "a forrás-jelzés „felületi beállítás”")
        page.reload(wait_until="networkidle")
        page.click("#tab-szinkron-gomb")
        page.wait_for_timeout(500)
        ok(page.is_checked("#schedEnabled"), "újratöltés után is bekapcsolt (app_meta)")
        ok(page.input_value("#schedInterval") == "45", "az intervallum megmarad")
        reset_gomb = page.query_selector("#pane-szinkron [data-reset='SCHEDULER.ENABLED']")
        ok(reset_gomb is not None, "van „Alapértékre” gomb a felülírt mezőnél")
        if reset_gomb:
            reset_gomb.click()
            page.wait_for_timeout(900)
            ok(not page.is_checked("#schedEnabled"), "az „Alapértékre” visszaállít")

        print("\n3b) Jutalmak: csak a módosított mező lesz felülírás")
        page.click("#tab-jutalmak-gomb")
        page.wait_for_timeout(400)
        def mezo_szoveg(id_):
            return page.evaluate(
                "(id) => { const e = document.getElementById(id);"
                " return e ? e.closest('.beall-mezo').innerText : ''; }", id_)
        ok("config.json: 500" in mezo_szoveg("rwJegy5"),
           "a jegy 5 config-értéke a mező alatt látszik")
        ok("nincs megadva" in mezo_szoveg("rwJegy4"),
           "a configban hiányzó kulcsnál az alapérték látszik")
        page.fill("#rwJegy5", "600")
        page.click("[data-ment='pane-jutalmak']")
        page.wait_for_timeout(900)
        ok("felületi beállítás" in mezo_szoveg("rwJegy5"),
           "a módosított mező felületi felülírás lesz")
        ok("felületi beállítás" not in mezo_szoveg("rwJegy4"),
           "a többi mező nem lesz felülírás (csak a módosított)")
        ok("config.json: 500" in mezo_szoveg("rwJegy5"),
           "a felülírás alatt is látszik a config-érték")

        print("\n4) Értesítések és Rendszer fül")
        page.click("#tab-ertesites-gomb")
        page.wait_for_timeout(400)
        ok(page.query_selector("#ntfyTopic") is None,
           "a globális ntfy mező már nincs a felületen (env-only)")
        ok("NTFY_TOPIC" in page.inner_text("#pane-ertesites"),
           "az env-információ látszik az Értesítések fülön")
        ok("ui-teszt-tema" in page.inner_text("#ntfyEnvInfo"),
           "a kártya a tényleges témaértéket mutatja")
        page.click("#tab-rendszer-gomb")
        page.wait_for_timeout(600)
        ok("2.14.0-ui" in page.inner_text("#rendszerInfo"), "a verzió látszik a Rendszer fülön")
        ok(page.query_selector_all("#backupTabla tr"), "a biztonsági másolatok táblázata betölt")

        print("\n4b) Config-megtekintő (maszkolt jelszavak)")
        page.click("#configMegtekintesBtn")
        page.wait_for_selector("#bakModal.show", timeout=10000)
        page.wait_for_timeout(500)
        tartalom = page.inner_text("#bakTartalom")
        ok('"STUDENTS"' in tartalom, "a jelenlegi config tartalma megjelenik")
        ok("uitszt-jelszo" not in tartalom and '"***"' in tartalom,
           "alapból maszkolja a KRÉTA-jelszót")
        page.check("#bakTitkok")
        page.wait_for_timeout(700)
        ok("uitszt-jelszo" in page.inner_text("#bakTartalom"),
           "a kapcsolóval felfedhető a jelszó")
        page.uncheck("#bakTitkok")
        page.wait_for_timeout(500)
        page.keyboard.press("Escape")
        page.wait_for_timeout(400)

        elso_bak = page.query_selector("#backupTabla [data-megtekint]")
        ok(elso_bak is not None, "a .bak sorban van Megtekintés gomb")
        if elso_bak:
            elso_bak.click()
            page.wait_for_selector("#bakModal.show", timeout=10000)
            page.wait_for_timeout(700)
            ok("config.json.bak-" in page.inner_text("#bakModalNev"),
               "a .bak megtekintő a fájl nevét mutatja")
            ok('"STUDENTS"' in page.inner_text("#bakTartalom"), "a .bak tartalma megjelenik")
            page.keyboard.press("Escape")
            page.wait_for_timeout(400)

        print("\n4c) Felülírások törlése (vissza a configra)")
        page.click("#tab-szinkron-gomb")
        page.wait_for_timeout(300)
        page.check("#schedEnabled")
        page.click("[data-ment='pane-szinkron']")
        page.wait_for_timeout(800)
        ok(page.is_checked("#schedEnabled"), "a felülírás létrejött")
        page.once("dialog", lambda d: d.accept())
        page.click("#tab-rendszer-gomb")
        page.wait_for_timeout(300)
        page.click("#overridesTorlesBtn")
        page.wait_for_timeout(1200)
        ok("config.json" in page.inner_text("#beallSiker"), "a törlés visszajelzést ad")
        page.click("#tab-szinkron-gomb")
        page.wait_for_timeout(400)
        ok(not page.is_checked("#schedEnabled"),
           "a teljes törlés után a config-érték él (ütemező ki)")

        print("\n5) Mobil nézet (nincs vízszintes túlcsordulás)")
        page.set_viewport_size({"width": 393, "height": 900})
        page.wait_for_timeout(500)
        szelesseg = page.evaluate(
            "() => ({sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth})")
        ok(szelesseg["sw"] <= szelesseg["cw"] + 1,
           f"393 px-en nincs túlcsordulás ({szelesseg})")

        ok(not hibak, f"nincs JS-hiba a konzolon ({hibak[:2]})")
        browser.close()
finally:
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()

print("\nKÉSZ" if not _hibak else f"\nKÉSZ — {len(_hibak)} HIBA")
sys.exit(1 if _hibak else 0)
