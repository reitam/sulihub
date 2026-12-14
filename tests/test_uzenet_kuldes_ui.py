# -*- coding: utf-8 -*-
"""
#192 böngészős teszt: az „Új üzenet” modal gyerekenkénti címzettlistája,
a napi korlát kijelzése és a megerősítéses küldés payloadja.

A KRÉTA-hívásokat a teszt nem indítja: a limit-végpontot és a küldést
Playwright route intercepttel helyettesítjük; a címzettlista a seedelt DB-ből jön.
"""
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import shutil
import urllib.parse
import urllib.request
from datetime import datetime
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


work = Path(tempfile.mkdtemp(prefix="kreta_uzenet_ui_"))
db = work / "kreta_adatok.db"
(work / "config.json").write_text(json.dumps({
    "SCHEDULER": {"ENABLED": False},
    "STUDENTS": [
        {"diak_nev": "Első Gyerek", "active": True},
        {"diak_nev": "Második Gyerek", "active": True},
    ],
}, ensure_ascii=False), encoding="utf-8")

schema_env = os.environ.copy()
schema_env.update({
    "KRETA_DATA_DIR": str(work),
    "KRETA_DB_FILE": str(db),
    "KRETA_CONFIG_FILE": str(work / "config.json"),
    "KRETA_LOG_FILE": str(work / "sync.log"),
    "PYTHONIOENCODING": "utf-8",
    "PYTHONUTF8": "1",
})
subprocess.run([sys.executable, "kreta_playwright.py", "--init-db"],
               cwd=str(ROOT), env=schema_env, capture_output=True, timeout=120)

TANAR = {"azonosito": 9, "kod": "TANAR", "rovidNev": "Tanár",
         "nev": "Tanár", "leiras": "Tanár"}
most = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
conn = sqlite3.connect(db)
for diak, kreta_id, nev in (("Első Gyerek", 111, "Tanár A"),
                            ("Első Gyerek", 112, "Tanár C"),
                            ("Második Gyerek", 222, "Tanár B")):
    conn.execute(
        "INSERT INTO uzenet_cimzettek (diak_nev, kategoria, kreta_azonosito,"
        " idp_azonosito, nev, titulus, osztaly, tipus_json, frissitve)"
        " VALUES (?, 'TANAROK', ?, ?, ?, 'tanár', '', ?, ?)",
        (diak, kreta_id, f"idp-{kreta_id}", nev,
         json.dumps(TANAR, ensure_ascii=False), most),
    )
conn.commit()
conn.close()
(work / "proba.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 32)

port = free_port()
env = os.environ.copy()
env.update({
    "KRETA_DATA_DIR": str(work),
    "KRETA_DB_FILE": str(db),
    "KRETA_CONFIG_FILE": str(work / "config.json"),
    "KRETA_LOG_FILE": str(work / "sync.log"),
    "KRETA_HOST": "127.0.0.1",
    "KRETA_PORT": str(port),
    "KRETA_SERVER": "flask",
    "KRETA_DEBUG": "0",
})
env.pop("KRETA_CSATOLMANYOK_DIR", None)

proc = subprocess.Popen([sys.executable, "app.py"], cwd=str(ROOT), env=env,
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
try:
    base = f"http://127.0.0.1:{port}"
    for _ in range(40):
        try:
            with urllib.request.urlopen(base + "/health", timeout=1) as r:
                if r.status == 200:
                    break
        except Exception:
            time.sleep(0.3)
    else:
        print("HIBA: az app nem indult el")
        sys.exit(1)

    elkuldott = []
    feltoltott = []

    def csatolmany_route(route):
        feltoltott.append(route.request.post_data)
        route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps({"status": "ok", "diak": "Első Gyerek",
                             "csatolmany": {
                                 "fajl_nev": "proba.png",
                                 "utvonal": "20261214",
                                 "ideiglenes_id": "cbb053e4-1939-494f-88a5-c983ff67821f",
                                 "meret": 68}},
                            ensure_ascii=False),
        )

    def korlat_route(route):
        query = urllib.parse.parse_qs(urllib.parse.urlparse(route.request.url).query)
        diak = (query.get("diak") or [""])[0]
        meg = 2 if diak.startswith("Első") else 0
        route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps({"status": "ok", "diak": diak,
                             "korlat": {"korlatozva": True, "meg_ma": meg,
                                        "egy_cimzett": True}},
                            ensure_ascii=False),
        )

    def kuldes_route(route):
        elkuldott.append(route.request.post_data_json)
        route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps({"status": "ok", "message": "Az üzenet elküldve."},
                            ensure_ascii=False),
        )

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1300, "height": 950})
        page.route("**/api/uzenetek/korlat*", korlat_route)
        page.route("**/api/uzenetek/kuldes", kuldes_route)
        page.route("**/api/uzenetek/csatolmany", csatolmany_route)
        dialog_elfogad = [True]

        def kezel_dialog(d):
            if dialog_elfogad[0]:
                d.accept()
            else:
                d.dismiss()

        page.on("dialog", kezel_dialog)
        page.goto(base + "/", wait_until="networkidle")

        # A profilválasztó (két aktív diák) megnyílik; a szülői nézettel lépünk tovább.
        if page.query_selector("#profilModal.show"):
            page.click("#profilSzuloi")
            page.wait_for_selector("#profilModal.show", state="hidden", timeout=5000)
            page.wait_for_timeout(400)

        print("1) Az Új üzenet modal megnyílik")
        page.click("#uzenetek-tab")
        page.wait_for_timeout(500)
        page.click("#btnUjUzenet")
        page.wait_for_selector("#ujUzenetModal.show", timeout=10000)
        page.wait_for_selector("#ujUzenetKategoria option[value='TANAROK']",
                               state="attached", timeout=10000)
        page.wait_for_function("() => document.querySelector('#ujUzenetKorlat').innerText.indexOf('2') >= 0", timeout=10000)
        ok(True, "a modal és a címzettlista betölt")

        print("\n1b) A modal mellé kattintás / Esc nem zárja be")
        page.mouse.click(10, 10)
        page.wait_for_timeout(400)
        ok(page.is_visible("#ujUzenetModal.show"),
           "háttérre kattintás után nyitva marad")
        page.keyboard.press("Escape")
        page.wait_for_timeout(400)
        ok(page.is_visible("#ujUzenetModal.show"),
           "Esc után is nyitva marad")

        print("\n1c) Mégse csak megerősítéssel zár, ha van tartalom")
        page.fill("#ujUzenetTargy", "Ideiglenes tárgy")
        dialog_elfogad[0] = False
        page.click("#btnUjUzenetMegse")
        page.wait_for_timeout(400)
        ok(page.is_visible("#ujUzenetModal.show"),
           "a megerősítés elutasítása után nyitva marad")
        dialog_elfogad[0] = True
        page.click("#btnUjUzenetMegse")
        page.wait_for_selector("#ujUzenetModal.show", state="hidden", timeout=5000)
        ok(True, "megerősítés után bezár")
        page.wait_for_timeout(400)
        page.click("#btnUjUzenet")
        page.wait_for_selector("#ujUzenetModal.show", timeout=10000)
        page.wait_for_selector("#ujUzenetKategoria option[value='TANAROK']",
                               state="attached", timeout=10000)
        page.wait_for_function("() => document.querySelector('#ujUzenetKorlat').innerText.indexOf('2') >= 0", timeout=10000)

        print("\n2) Az első gyerek saját címezettjei és limitje")
        diak1 = page.input_value("#ujUzenetDiak")
        ok(diak1 == "Első Gyerek", f"az alapértelmezett gyerek: {diak1!r}")
        korlat1 = page.inner_text("#ujUzenetKorlat")
        ok("2" in korlat1, f"a limit kiírva: {korlat1!r}")
        opciok1 = page.eval_on_selector_all(
            "#ujUzenetCimzett option", "els => els.map(e => e.textContent)")
        ok(any("Tanár A" in x for x in opciok1), f"az első gyerek címzettjei: {opciok1}")
        ok(not any("Tanár B" in x for x in opciok1), "a másik gyerek címzettje NEM látszik")

        print("\n3) Gyerekváltás: csak a második gyerek címzettjei + 0 limit")
        page.select_option("#ujUzenetDiak", "Második Gyerek")
        page.wait_for_function("() => document.querySelector('#ujUzenetKorlat').innerText.indexOf('nem küldhető') >= 0", timeout=10000)
        page.wait_for_function("() => Array.from(document.querySelectorAll('#ujUzenetCimzett option')).some(e => e.textContent.indexOf('Tanár B') >= 0)", timeout=10000)
        korlat2 = page.inner_text("#ujUzenetKorlat")
        ok("nem küldhető" in korlat2, f"a második gyerek limitje: {korlat2!r}")
        opciok2 = page.eval_on_selector_all(
            "#ujUzenetCimzett option", "els => els.map(e => e.textContent)")
        ok(any("Tanár B" in x for x in opciok2), f"a második gyerek címzettjei: {opciok2}")
        ok(not any("Tanár A" in x for x in opciok2), "az első gyerek címzettje NEM látszik")
        ok(page.is_disabled("#btnUjUzenetTovabb"), "0 limitnél a Tovább gomb letiltva")

        print("\n4) Vissza az első gyerekre + megerősítés + küldés")
        page.select_option("#ujUzenetDiak", "Első Gyerek")
        page.wait_for_function("() => document.querySelector('#ujUzenetKorlat').innerText.indexOf('2') >= 0", timeout=10000)
        page.wait_for_function("() => !document.querySelector('#btnUjUzenetCimzettHozzaad').disabled", timeout=10000)
        page.select_option("#ujUzenetCimzett", "111")
        ok(page.is_disabled("#btnUjUzenetTovabb"),
           "a Tovább a Hozzáadás előtt letiltva")
        page.click("#btnUjUzenetCimzettHozzaad")
        page.wait_for_function(
            "() => document.querySelector('#ujUzenetKivalasztott').innerText.indexOf('Tanár A') >= 0",
            timeout=5000)
        ok(not page.is_disabled("#btnUjUzenetTovabb"),
           "a Hozzáadás után a Tovább engedélyezve")
        page.select_option("#ujUzenetCimzett", "112")
        page.click("#btnUjUzenetCimzettHozzaad")
        page.wait_for_function(
            "() => document.querySelector('#ujUzenetKivalasztott').innerText.indexOf('Tanár C') >= 0",
            timeout=5000)
        chipek = page.eval_on_selector_all(
            "#ujUzenetKivalasztott .badge", "els => els.map(e => e.textContent)")
        ok(len(chipek) == 1 and any("Tanár C" in x for x in chipek)
           and not any("Tanár A" in x for x in chipek),
           f"egy címzettnél az új hozzáadás lecseréli a régit: {chipek}")
        ok(not page.is_disabled("#btnUjUzenetCimzettHozzaad"),
           "egy chip után is aktív a Hozzáadás (csere)")
        page.select_option("#ujUzenetCimzett", "111")
        page.click("#btnUjUzenetCimzettHozzaad")
        page.wait_for_function(
            "() => document.querySelector('#ujUzenetKivalasztott').innerText.indexOf('Tanár A') >= 0",
            timeout=5000)
        page.fill("#ujUzenetTargy", "Böngészős teszt tárgy")
        page.fill("#ujUzenetSzoveg", "Böngészős teszt szöveg")
        page.set_input_files("#ujUzenetCsatolmany", str(work / "proba.png"))
        page.wait_for_function(
            "() => document.querySelector('#ujUzenetCsatolmanyAllapot').innerText.indexOf('proba.png') >= 0",
            timeout=10000)
        ok(len(feltoltott) == 1, f"a csatolmány feltöltése megtörtént: {len(feltoltott)}")
        page.click("#btnUjUzenetTovabb")
        page.wait_for_selector("#ujUzenetConfirmStep:not(.d-none)", timeout=10000)
        confirm = page.inner_text("#ujUzenetConfirmText")
        ok("Tanár A" in confirm and "Böngészős teszt tárgy" in confirm
           and "Böngészős teszt szöveg" in confirm and "proba.png" in confirm,
           f"a megerősítő ablak a címzettet, a tárgyat, az üzenetet és a csatolmányt mutatja: {confirm[:200]!r}")
        page.click("#btnUjUzenetKuldes")
        page.wait_for_selector("#ujUzenetModal.show", state="hidden", timeout=10000)
        ok(len(elkuldott) == 1, f"egy küldés ment el: {len(elkuldott)}")
        if elkuldott:
            body = elkuldott[0]
            cimzettek = body.get("cimzettek") or []
            ok(body.get("diak") == "Első Gyerek" and len(cimzettek) == 1
               and cimzettek[0].get("kreta_azonosito") == 111
               and cimzettek[0].get("kategoria") == "TANAROK",
               f"a payload gyereke/címzettje: {body}")
            ok(body.get("targy") == "Böngészős teszt tárgy"
               and body.get("szoveg") == "Böngészős teszt szöveg",
               "a payload tárgya és szövege helyes")
            ok(body.get("megerosites") is True, "a payload megerősítést tartalmaz")
            csat = body.get("csatolmany") or {}
            ok(csat.get("fajl_nev") == "proba.png"
               and csat.get("utvonal") == "20261214"
               and csat.get("ideiglenes_id") == "cbb053e4-1939-494f-88a5-c983ff67821f",
               f"a payload tartalmazza a csatolmány metaadatát: {csat}")

        browser.close()
finally:
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except Exception:
        proc.kill()
    shutil.rmtree(work, ignore_errors=True)

print("\nKÉSZ" if not _hibak else f"\nKÉSZ — {len(_hibak)} HIBA")
sys.exit(1 if _hibak else 0)
