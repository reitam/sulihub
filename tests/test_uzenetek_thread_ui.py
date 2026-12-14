# -*- coding: utf-8 -*-
"""#197 böngészős teszt: Elküldött sub-tab + beszélgetés-lánc (thread)."""
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import shutil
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


work = Path(tempfile.mkdtemp(prefix="kreta_thread_ui_"))
db = work / "kreta_adatok.db"
(work / "config.json").write_text(json.dumps({
    "SCHEDULER": {"ENABLED": False},
    "STUDENTS": [{"diak_nev": "Első Gyerek", "active": True}],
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

conn = sqlite3.connect(db)
# Beérkezett válasz az elküldött 500-as üzenetre.
conn.execute(
    "INSERT INTO uzenetek (diak_nev, uzenet_id, posta_id, felado, targy, idopont,"
    " szoveg, elozo_uzenet_id, beszelgetes_id, olvasott)"
    " VALUES ('Első Gyerek', '510', '90510', 'Tanár Válasz', 'Válasz: Teszt szál',"
    " '2026. 11. 10. 8:52', 'A válasz szövege.', '500', '500', 1)")
# Elküldött: a gyökér (500) + egy törölt (502) + egy hiányzó gyökerű válasz (503).
conn.executemany(
    "INSERT INTO uzenetek_kuldott (diak_nev, irany, posta_id, uzenet_id,"
    " elozo_uzenet_id, beszelgetes_id, felado, cimzettlista, targy, idopont,"
    " szoveg, statusz, csatolmany_nev, csatolmany_id, csatolmany_utvonal,"
    " torolt, letrehozva)"
    " VALUES (?, 'ELKULDOTT', ?, ?, ?, ?, 'Szülő', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
    [
        ("Első Gyerek", "90000", "500", "", "", '[{"nev": "Tanár Válasz"}]',
         "Teszt szál", "2026. 11. 10. 7:43", "A kimenő szövege.",
         '{"nev": "Kiküldve"}', "proba.pdf", "777",
         "Első_Gyerek/kuldott/proba.pdf", 0, "2026-11-10 07:43:21"),
        ("Első Gyerek", "90002", "502", "", "", '[{"nev": "Törölt Tanár"}]',
         "Törölt teszt", "2026. 02. 01. 9:00", "Törölt szöveg.",
         '{"nev": "Kiküldve"}', "", "", "", 1, "2026-02-01 09:00:00"),
        ("Első Gyerek", "90003", "503", "999", "999", '[{"nev": "Ismeretlen"}]',
         "Válasz: ismeretlen", "2026. 03. 01. 9:00", "Hiányzó gyökér.",
         '{"nev": "Kiküldve"}', "", "", "", 0, "2026-03-01 09:00:00"),
    ],
)
conn.commit()
conn.close()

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

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1300, "height": 950})
        page.on("dialog", lambda d: d.accept())
        page.goto(base + "/", wait_until="networkidle")
        if page.query_selector("#profilModal.show"):
            page.click("#profilSzuloi")
            page.wait_for_selector("#profilModal.show", state="hidden", timeout=5000)
            page.wait_for_timeout(400)

        print("1) Üzenetek fő fül + Beérkezett/Elküldött sub-tabok")
        page.click("#uzenetek-tab")
        page.wait_for_timeout(700)
        ok("Üzenetek" in page.inner_text("#uzenetek-tab"), "a fő fül neve Üzenetek")
        subok = page.eval_on_selector_all(
            "#uzenetSubTabs .nav-link", "els => els.map(e => e.innerText.trim())")
        ok(any("Beérkezett" in x for x in subok) and any("Elküldött" in x for x in subok),
           f"sub-tabok: {subok}")

        print("\n2) Elküldött lista + válasz-badge")
        page.click("#uzenetElkuldottTab")
        page.wait_for_selector("#uzenetElkuldottPane.show", timeout=10000)
        page.wait_for_selector("#uzenetekKuldottTable tbody tr", state="attached", timeout=15000)
        page.wait_for_timeout(600)
        sorok = page.eval_on_selector_all(
            "#uzenetekKuldottTable tbody tr", "els => els.map(e => e.innerText)")
        ok(len(sorok) == 2, f"a törölt nélkül 2 elküldött sor: {len(sorok)}")
        ok(any("1 válasz" in x for x in sorok), "a válaszos sor badge-et kap")
        badge = page.query_selector("#uzenetekKuldottTable .badge.bg-info")
        ok(badge is not None and badge.is_visible(), "a válasz-badge látható")
        csat_link = page.query_selector(
            "#uzenetekKuldottTable a[href*='/static/csatolmanyok/']")
        ok(csat_link is not None, "az elküldött csatolmány helyi linkje kattintható a listában")

        print("\n3) Thread megnyitása az elküldött sorból")
        page.click("#uzenetekKuldottTable tbody tr:first-child .btn-thread-msg")
        page.wait_for_selector("#beszelgetesModal.show", timeout=10000)
        page.wait_for_timeout(500)
        thread = page.inner_text("#beszelgetesLista")
        ok("A kimenő szövege." in thread and "A válasz szövege." in thread,
           f"a thread tartalmazza a kimenőt és a választ: {thread[:200]!r}")
        ok(len(page.query_selector_all("#beszelgetesLista > div")) == 2,
           "két buborék (elküldött + válasz)")
        thread_csat = page.query_selector(
            "#beszelgetesLista a[href*='/static/csatolmanyok/']")
        ok(thread_csat is not None, "a threadben is kattintható a helyi csatolmány")
        ok("hianyzo" not in page.get_attribute("#beszelgetesHianyzo", "class") or
           "d-none" in page.get_attribute("#beszelgetesHianyzo", "class"),
           "a meglévő gyökérnél nincs hiányzó-jelzés")
        page.click("#beszelgetesModal .modal-footer button")
        page.wait_for_selector("#beszelgetesModal.show", state="hidden", timeout=5000)

        print("\n4) Töröltek mutatása")
        page.check("#uzenetKuldottTorolt")
        page.wait_for_function(
            "() => document.querySelectorAll('#uzenetekKuldottTable tbody tr').length === 3",
            timeout=10000)
        ok("Törölve" in page.inner_text("#uzenetekKuldottTable"),
           "a törölt sor Törölve badge-et kap")
        page.uncheck("#uzenetKuldottTorolt")
        page.wait_for_function(
            "() => document.querySelectorAll('#uzenetekKuldottTable tbody tr').length === 2",
            timeout=10000)

        print("\n5) Beérkezett oldal: válasz-ikon + thread")
        page.click("#uzenetBeerkezettTab")
        page.wait_for_selector("#uzenetBeerkezettPane.show", timeout=10000)
        page.wait_for_selector("#uzenetekTable tbody tr", state="attached", timeout=15000)
        page.wait_for_timeout(600)
        icon = page.query_selector("#uzenetekTable .btn-thread-msg")
        ok(icon is not None and icon.is_visible(), "a beérkezett válasznál thread-ikon van")
        if icon:
            icon.click()
            page.wait_for_selector("#beszelgetesModal.show", timeout=10000)
            page.wait_for_timeout(400)
            ok("A kimenő szövege." in page.inner_text("#beszelgetesLista"),
               "a beérkezett oldalról is a teljes thread nyílik")
            page.click("#beszelgetesModal .modal-footer button")
            page.wait_for_selector("#beszelgetesModal.show", state="hidden", timeout=5000)

        print("\n6) Mobil nézet: sub-tab + thread")
        page.set_viewport_size({"width": 390, "height": 844})
        page.wait_for_timeout(400)
        page.click("#uzenetElkuldottTab")
        page.wait_for_selector("#uzenetElkuldottPane.show", timeout=10000)
        page.wait_for_selector("#uzenetekKuldottTable tbody tr", state="attached", timeout=10000)
        page.click("#uzenetekKuldottTable tbody tr:first-child .btn-thread-msg")
        page.wait_for_selector("#beszelgetesModal.show", timeout=10000)
        page.wait_for_timeout(400)
        ok(page.is_visible("#beszelgetesLista"), "mobilon is megnyílik a thread")
        page.click("#beszelgetesModal .modal-footer button")
        page.wait_for_selector("#beszelgetesModal.show", state="hidden", timeout=5000)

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
