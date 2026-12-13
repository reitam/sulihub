# -*- coding: utf-8 -*-
"""Események tábla: külön Melléklet oszlop + nem túlcsorduló Műveletek oszlop.

A #191 (házi feladat mellékletek) után a melléklet-darabszám a Műveletek
oszlopban kapott helyet. A három műveletgomb mellett ez 150 px-en túlcsordult,
ezért az „Elkészült” gomb bal széle levágódott. A javítás:
  - a melléklet-jelző külön, keskeny **Melléklet** oszlopba került,
  - a **Műveletek** oszlop szélesebb (a gombok + megjegyzés-számláló elférjen),
  - a melléklet-badge kattintásra a részletek modált nyitja (letöltő linkekkel).

Ellenőrzés valódi böngészőben, 1853 px (a user asztali nézete), 1280 px
(tablet/Responsive) és 393 px (mobil) szélességen.
"""
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request
from datetime import date
from pathlib import Path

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


work = Path(tempfile.mkdtemp(prefix="kreta_tabla_"))
db = work / "kreta_adatok.db"
(work / "config.json").write_text(json.dumps({
    "SCHEDULER": {"ENABLED": False},
    "STUDENTS": [{"diak_nev": "Teszt Elek", "active": False}],
}, ensure_ascii=False), encoding="utf-8")

env = os.environ.copy()
env.update({
    "KRETA_DATA_DIR": str(work),
    "KRETA_DB_FILE": str(db),
    "KRETA_CONFIG_FILE": str(work / "config.json"),
    "KRETA_LOG_FILE": str(work / "sync.log"),
    "PYTHONIOENCODING": "utf-8",
    "PYTHONUTF8": "1",
})
env.pop("KRETA_CSATOLMANYOK_DIR", None)

# A teljes sémát (v13: esemeny_csatolmanyok) az init-db hozza létre.
subprocess.run([sys.executable, "kreta_playwright.py", "--init-db"], cwd=str(ROOT),
               env=env, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

today = date.today()
tanev = (f"{today.year}/{today.year + 1}" if today.month >= 9
         else f"{today.year - 1}/{today.year}")
MAI = f"{today.year}. {today.month:02d}. {today.day:02d}."


def esemeny(diak, tipus, tantargy, ertek="", szam=0, hatarido="", mod="", tema="",
            tartalom=""):
    cur = conn.execute(
        "INSERT INTO esemenyek (diak_nev, esemeny_tipus, tantargy, ertek, szam_ertek,"
        " bej_datum, hatarido, ertekelo, tipus, mod, tema, cim, tartalom, kesz,"
        " suly_szazalek, tanev, tanev_forras, csatolmany_ellenorizve)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,0,0,?,?,1)",
        (diak, tipus, tantargy, ertek, szam, MAI, hatarido, "Minta Gáborné", tipus,
         mod, tema, "", tartalom, tanev, "teszt"))
    return cur.lastrowid


conn = sqlite3.connect(db)
# 1) Házi feladat 2 melléklettel (a badge a Melléklet oszlopban).
hf_id = esemeny("Teszt Elek", "Házi feladat", "Magyar nyelv",
                hatarido=MAI, tartalom="Mellékletes házi feladat leírása")
# 2) Házi feladat melléklet nélkül (a Műveletek oszlopban sincs badge).
esemeny("Teszt Elek", "Házi feladat", "Matematika",
        hatarido=MAI, tartalom="Melléklet nélküli házi")
# 3) Értékelés (csak megjegyzés + részletek gomb).
esemeny("Teszt Elek", "Értékelés", "Fizika", "Jeles(5)", 5,
        mod="Írásbeli", tartalom="Dolgozat")

csat_dir = work / "csatolmanyok" / "Teszt_Elek" / "hazi"
csat_dir.mkdir(parents=True)
for fajl in ("egy.jpg", "ketto.jpg"):
    (csat_dir / fajl).write_bytes(b"\xff\xd8\xff" + b"0" * 24)
conn.executemany(
    "INSERT INTO esemeny_csatolmanyok"
    " (esemeny_id, diak_nev, kreta_uid, fajlnev, utvonal, proba, letrehozva)"
    " VALUES (?, 'Teszt Elek', ?, ?, ?, 0, '')",
    [(hf_id, "8101", "egy.jpg", "Teszt_Elek/hazi/egy.jpg"),
     (hf_id, "8102", "ketto.jpg", "Teszt_Elek/hazi/ketto.jpg")])
conn.commit()
conn.close()

port = free_port()
env["KRETA_PORT"] = str(port)
env["KRETA_HOST"] = "127.0.0.1"
env["KRETA_SERVER"] = "flask"
env["KRETA_DEBUG"] = "0"
proc = subprocess.Popen([sys.executable, "app.py"], cwd=str(ROOT), env=env,
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
base = f"http://127.0.0.1:{port}"

try:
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

    # Két saját megjegyzés: így a Műveletek oszlopban a legszélesebb
    # (számlálót is mutató) gomb-változatot mérjük.
    with urllib.request.urlopen(base + "/api/esemenyek", timeout=10) as r:
        esemenyek = json.load(r)
    hf = next(e for e in esemenyek if e["id"] == hf_id)
    for i in range(2):
        req = urllib.request.Request(
            base + "/api/kommentek",
            data=json.dumps({"cel_tipus": "esemeny", "cel_kulcs": hf["komment_kulcs"],
                             "diak_nev": "Teszt Elek", "szoveg": f"megjegyzés {i}"}
                            ).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        urllib.request.urlopen(req, timeout=10).read()

    from playwright.sync_api import sync_playwright

    MERES_JS = """() => {
        const ths = [...document.querySelectorAll('#esemenyekTable thead th')];
        const idxMell = ths.findIndex(th => /Melléklet/i.test(th.textContent));
        const idxMuv = ths.findIndex(th => /Műveletek/i.test(th.textContent));
        const rows = [...document.querySelectorAll('#esemenyekTable tbody tr')];
        const sorok = rows.map(tr => {
            const tds = [...tr.querySelectorAll('td')];
            const td = tds[tds.length - 1];
            const r = td.getBoundingClientRect();
            const contentLeft = r.left + parseFloat(getComputedStyle(td).paddingLeft);
            const gombok = [...td.querySelectorAll('button, .badge')]
                .filter(el => el.getBoundingClientRect().width > 0);
            const elso = gombok[0] || null;
            const utolso = gombok[gombok.length - 1] || null;
            const fr = elso ? elso.getBoundingClientRect() : null;
            const ur = utolso ? utolso.getBoundingClientRect() : null;
            return {
                sor: tr.innerText.slice(0, 40),
                gombok: gombok.length,
                balraKilog: fr ? Math.round(contentLeft - fr.left) : 0,
                jobbraKilog: ur ? Math.round(ur.right - (r.right - parseFloat(getComputedStyle(td).paddingRight))) : 0,
                cellaW: Math.round(r.width)
            };
        });
        // A mellékletes házi sora + a Melléklet cella badge-e.
        let badge = null;
        let mellCella = null;
        if (idxMell >= 0) {
            const tr = rows.find(x => /Magyar nyelv/.test(x.innerText));
            if (tr) {
                const td = tr.querySelectorAll('td')[idxMell];
                if (td && td.getBoundingClientRect().width > 0) {
                    const g = td.querySelector('.btn-csat-megnyit');
                    if (g) {
                        const rr = td.getBoundingClientRect();
                        const gr = g.getBoundingClientRect();
                        mellCella = { left: Math.round(rr.left), right: Math.round(rr.right) };
                        badge = {
                            text: g.innerText.trim(),
                            left: Math.round(gr.left), right: Math.round(gr.right),
                            bent: gr.left >= rr.left + 1 && gr.right <= rr.right - 1
                        };
                    }
                }
            }
        }
        return {
            thDb: ths.length, idxMell: idxMell, idxMuv: idxMuv,
            utolso: ths.length - 1, sorok: sorok, badge: badge, mellCella: mellCella
        };
    }"""

    with sync_playwright() as p:
        browser = p.chromium.launch()

        def nyisd(viewport):
            ctx = browser.new_context(viewport=viewport)
            page = ctx.new_page()
            page.goto(base, wait_until="networkidle", timeout=60000)
            page.wait_for_timeout(800)
            page.click("#esemenyek-tab")
            page.wait_for_selector("#esemenyekTable tbody tr", timeout=20000)
            page.wait_for_timeout(1200)
            return page

        print("1) Asztali nézet (1853 px)")
        page = nyisd({"width": 1853, "height": 1000})
        m = page.evaluate(MERES_JS)
        ok(m["thDb"] == 11, f"11 oszlop van (Melléklet + Műveletek): {m['thDb']}")
        ok(m["idxMell"] == 9 and m["idxMuv"] == 10 and m["utolso"] == 10,
           f"a Melléklet a 10., a Műveletek a 11. oszlop: {m['idxMell']}, {m['idxMuv']}")
        ok(all(s["balraKilog"] <= 1 for s in m["sorok"]),
           "a Műveletek oszlop tartalma nem lóg ki balra: "
           + str([s["balraKilog"] for s in m["sorok"][:4]]))
        ok(all(s["jobbraKilog"] <= 1 for s in m["sorok"]),
           "a Műveletek oszlop tartalma nem lóg ki jobbra: "
           + str([s["jobbraKilog"] for s in m["sorok"][:4]]))
        hf_sor = next(s for s in m["sorok"] if "Magyar nyelv" in s["sor"])
        ok(hf_sor["gombok"] == 3,
           f"a mellékletes házi sorában 3 műveletgomb van: {hf_sor['gombok']}")
        ok(m["badge"] is not None and m["badge"]["text"] == "2",
           f"a Melléklet oszlopban 2-es badge van: {m['badge']}")
        ok(bool(m["badge"] and m["badge"]["bent"]),
           f"a badge a saját cellájában marad: {m['badge']} / {m['mellCella']}")

        # Kattintásra a részletek modál nyílik, a két melléklet linkjével.
        page.click("#esemenyekTable tbody tr:has-text('Magyar nyelv') td:nth-child(10) .btn-csat-megnyit")
        page.wait_for_selector("#detailsModal.show", timeout=15000)
        page.wait_for_selector("#detailsModal .reszletek-csatolmany", timeout=8000)
        page.wait_for_timeout(400)
        modal = page.evaluate("""() => ({
            show: document.querySelector('#detailsModal').classList.contains('show'),
            csat: [...document.querySelectorAll('#detailsModal .reszletek-csatolmany')]
                .map(a => a.getAttribute('href') || '')
        })""")
        ok(modal["show"], "a badge kattintásra megnyitja a részletek modált")
        ok(len(modal["csat"]) == 2 and all("egy.jpg" in h or "ketto.jpg" in h for h in modal["csat"]),
           f"a modálban ott a 2 melléklet linkje: {modal['csat']}")
        page.context.close()

        print("2) 1280 px (Responsive)")
        page = nyisd({"width": 1280, "height": 900})
        m = page.evaluate(MERES_JS)
        ok(all(s["balraKilog"] <= 1 for s in m["sorok"]),
           "1280 px-en sem lóg ki balra a Műveletek oszlop: "
           + str([s["balraKilog"] for s in m["sorok"][:4]]))
        ok(all(s["jobbraKilog"] <= 1 for s in m["sorok"]),
           "1280 px-en sem lóg ki jobbra a Műveletek oszlop: "
           + str([s["jobbraKilog"] for s in m["sorok"][:4]]))
        page.context.close()

        print("3) Mobil nézet (393 px)")
        page = nyisd({"width": 393, "height": 873})
        m = page.evaluate(MERES_JS)
        ok(m["idxMuv"] == m["utolso"], "mobilon a Műveletek továbbra is az utolsó oszlop")
        ok(all(s["balraKilog"] <= 1 for s in m["sorok"]),
           "mobilon sem lóg ki a Műveletek tartalma: "
           + str([s["balraKilog"] for s in m["sorok"][:4]]))
        lathato = page.evaluate(
            "() => [...document.querySelectorAll('#esemenyekTable thead th')]"
            ".filter(th => th.getBoundingClientRect().width > 0).length")
        ok(lathato <= 4, f"mobilon a Melléklet oszlop rejtve (látható oszlopok: {lathato})")
        page.context.close()

        browser.close()

finally:
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except Exception:
        proc.kill()

print("\n" + "=" * 60)
if _hibak:
    print(f"BUKOTT ({len(_hibak)} hiba)")
    sys.exit(1)
print("MINDEN ELLENŐRZÉS OK")
