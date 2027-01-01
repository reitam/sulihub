# -*- coding: utf-8 -*-
"""
Feladatösszesítő – valódi böngészőben (Playwright/Chromium).

- a fül megnyílik, alapból az aktuális hetet mutatja;
- minden gyermek külön szekcióban, gyermekenként és csoportonként;
- a részletek (tantárgy, mód, téma, tanár, leírás, állapot, melléklet) látszanak;
- egy gyerek választva csak az ő szekciója jelenik meg;
- gyors időszak-gombok és kézi dátumváltás, hibás tartomány jelzése;
- nyomtatás: rejtett nyomtatási nézet feltöltése, test-osztály, cím, A4 álló
  nyomtatási kép (a gyermekek külön oldalon), a nyomtatott PDF szövege;
- PDF gomb a helyes paraméterekkel nyitja a PDF végpontot;
- 393 px-en nincs vízszintes túlcsordulás;
- gyerek-profilnál a gyermek-választó zárolva, csak a saját gyermek látszik.
"""
import io
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlparse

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


def hu(d):
    return f"{d.year}. {d.month:02d}. {d.day:02d}."


def iso(d):
    return d.strftime("%Y-%m-%d")


MA = date.today()
HETFO = MA - timedelta(days=MA.weekday())
KEDD = HETFO + timedelta(days=1)
SZERDA = HETFO + timedelta(days=2)
CSUTORTOK = HETFO + timedelta(days=3)
VASARNAP = HETFO + timedelta(days=6)
KOVETKEZO_HET_HETFO = HETFO + timedelta(days=7)
KOVETKEZO_HET_VASARNAP = HETFO + timedelta(days=13)

work = Path(tempfile.mkdtemp(prefix="kreta_feladat_ui_"))
db = work / "kreta_adatok.db"
config = {
    "SCHEDULER": {"ENABLED": False},
    "ENABLE_REWARDS": False,
    "STUDENTS": [
        {"diak_nev": "Első Gyerek", "active": True},
        {"diak_nev": "Második Gyerek", "active": True},
    ],
}
(work / "config.json").write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")

env = os.environ.copy()
env.update({
    "KRETA_DATA_DIR": str(work),
    "KRETA_DB_FILE": str(db),
    "KRETA_CONFIG_FILE": str(work / "config.json"),
    "KRETA_LOG_FILE": str(work / "sync.log"),
    "KRETA_CSATOLMANYOK_DIR": str(work / "csat"),
    "KRETA_SCHEDULER_STATE_FILE": str(work / "scheduler_state.json"),
    "KRETA_VERSION_FILE": str(work / "version.txt"),
    "PYTHONIOENCODING": "utf-8",
    "PYTHONUTF8": "1",
})
os.environ.update({k: v for k, v in env.items() if k.startswith("KRETA")})

subprocess.run([sys.executable, "kreta_playwright.py", "--init-db"], cwd=str(ROOT),
               env=env, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def insert_event(diak, tipus, tantargy, hatarido, bej, tartalom="", tema="", mod="",
                 ertekelo="", kesz=0):
    conn = sqlite3.connect(db)
    cur = conn.execute(
        "INSERT INTO esemenyek (diak_nev, esemeny_tipus, tantargy, ertek, szam_ertek,"
        " suly_szazalek, bej_datum, hatarido, tema, cim, tartalom, kesz, tanev,"
        " ertekelo, mod)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (diak, tipus, tantargy, "", 0, 0, hu(bej), hu(hatarido), tema, "", tartalom,
         kesz, "2026/2027", ertekelo, mod))
    conn.commit()
    eid = cur.lastrowid
    conn.close()
    return eid


hazi_id = insert_event("Első Gyerek", "Házi feladat", "Matematika", KEDD, HETFO,
                       tartalom="Oldd meg a törteket!\n2. feladat",
                       ertekelo="Kovács Tanár", kesz=1)
insert_event("Első Gyerek", "Házi feladat", "Biológia", CSUTORTOK, HETFO,
             tartalom="Vázlat készítése", ertekelo="Kiss Tanár")
insert_event("Első Gyerek", "Bejelentett számonkérés", "Irodalom", SZERDA, HETFO,
             tema="József Attila", mod="Írásbeli témazáró dolgozat",
             ertekelo="Horváth Tanár")
insert_event("Második Gyerek", "Házi feladat", "Angol nyelv", HETFO, HETFO,
             tartalom="Szavak tanulása", ertekelo="Nagy Tanár")
insert_event("Második Gyerek", "Bejelentett számonkérés", "Fizika", VASARNAP, HETFO,
             tema="Erők", mod="Dolgozat", ertekelo="Tóth Tanár")
insert_event("Első Gyerek", "Házi feladat", "Földrajz", KOVETKEZO_HET_HETFO + timedelta(days=7),
             HETFO, tartalom="Kívül eső tétel")
conn = sqlite3.connect(db)
conn.execute(
    "INSERT INTO esemeny_csatolmanyok (esemeny_id, diak_nev, kreta_uid, fajlnev, utvonal)"
    " VALUES (?,?,?,?,?)",
    (hazi_id, "Első Gyerek", "att-ui-1", "tortek.jpg", "Első Gyerek/hazi/tortek.jpg"))
conn.commit()
conn.close()
(work / "csat" / "Első Gyerek" / "hazi").mkdir(parents=True, exist_ok=True)
(work / "csat" / "Első Gyerek" / "hazi" / "tortek.jpg").write_bytes(b"\xff\xd8\xff\xd9")

port = free_port()
env["KRETA_PORT"] = str(port)
env["KRETA_HOST"] = "127.0.0.1"
env["KRETA_SERVER"] = "flask"
env["KRETA_DEBUG"] = "0"

proc = subprocess.Popen([sys.executable, "app.py"], cwd=str(ROOT), env=env,
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
try:
    base = f"http://127.0.0.1:{port}"
    for _ in range(50):
        try:
            with urllib.request.urlopen(base + "/health", timeout=1) as r:
                if r.status == 200:
                    break
        except Exception:
            time.sleep(0.3)
    else:
        print("HIBA: az app nem indult el")
        sys.exit(1)

    import asyncio
    from playwright.async_api import async_playwright

    async def check():
        async with async_playwright() as p:
            b = await p.chromium.launch()
            ctx = await b.new_context(viewport={"width": 1280, "height": 900})
            await ctx.add_init_script(
                "localStorage.setItem('sulihubProfil', JSON.stringify({v:1,diak:''}))")
            page = await ctx.new_page()
            await page.goto(base, wait_until="domcontentloaded", timeout=60000)
            await page.wait_for_timeout(1200)

            print("\n1) Feladatok fül alatti Összesítő al-fül, alapértelmezett hét, gyermekenkénti bontás")
            await page.click("#naptar-tab")
            await page.wait_for_timeout(500)
            menu = await page.evaluate("""() => ({
                mainOsszesito: !!document.querySelector('#mainTab #osszesito-tab'),
                subtabs: [...document.querySelectorAll('#feladatSubTabs .nav-link')]
                    .map(e => e.innerText.trim()),
                naptarAktiv: !!document.querySelector('#feladatNaptarPane.active')
            })""")
            ok(not menu["mainOsszesito"],
               "nincs külön Feladatösszesítő a főmenüben (a fő fül-sáv nem zsúfolódik)")
            ok(len(menu["subtabs"]) == 2 and "Naptár" in menu["subtabs"][0]
               and "Összesítő" in menu["subtabs"][1],
               f"a Feladatok fül alatt két al-fül van: {menu['subtabs']}")
            ok(menu["naptarAktiv"], "alapból a Naptár al-fül aktív")
            await page.click("#feladatOsszesitoTab")
            await page.wait_for_selector(".osszesito-gyermek", timeout=10000)
            await page.wait_for_timeout(400)

            kezdo = await page.input_value("#osszesitoKezdo")
            zaro = await page.input_value("#osszesitoZaro")
            ok(kezdo == iso(HETFO) and zaro == iso(VASARNAP),
               f"alapból az aktuális hét (hétfő–vasárnap): {kezdo} – {zaro}")

            allapot = await page.evaluate("""() => {
                const szekciok = [...document.querySelectorAll('#osszesitoEredmeny .osszesito-gyermek')];
                return {
                    nevek: szekciok.map(s => s.dataset.diak),
                    csoportok: document.querySelectorAll('#osszesitoEredmeny .osszesito-csoport').length,
                    tetel: document.querySelectorAll('#osszesitoEredmeny .osszesito-tetel').length,
                    osszegzes: (document.querySelector('#osszesitoOsszegzes') || {}).innerText || '',
                    szoveg: (document.querySelector('#osszesitoEredmeny') || {}).innerText || '',
                    link: (document.querySelector('#osszesitoEredmeny .osszesito-csatolmanyok a') || {}).getAttribute
                        ? document.querySelector('#osszesitoEredmeny .osszesito-csatolmanyok a').getAttribute('href') : '',
                    keszBadge: [...document.querySelectorAll('#osszesitoEredmeny .osszesito-tetel .badge')]
                        .some(x => x.innerText.trim() === 'Elkészítve')
                };
            }""")
            ok(allapot["nevek"] == ["Első Gyerek", "Második Gyerek"],
               f"mindenki ki van jelölve: gyermekenként külön szekció: {allapot['nevek']}")
            ok(allapot["csoportok"] == 4 and allapot["tetel"] == 5,
               f"gyermekenként 2 csoport (számonkérés + házi), összesen 5 tétel: "
               f"{allapot['csoportok']} csoport / {allapot['tetel']} tétel")
            ok("2" in allapot["osszegzes"] and "számonkérés" in allapot["osszegzes"]
               and "3" in allapot["osszegzes"] and "házi feladat" in allapot["osszegzes"],
               f"az összegzés számokat mutat: {allapot['osszegzes']!r}")
            szoveg = allapot["szoveg"]
            for reszlet in ("Matematika", "Oldd meg a törteket!", "2. feladat", "Kovács Tanár",
                            "Irodalom", "Írásbeli témazáró dolgozat", "József Attila",
                            "Horváth Tanár", "Biológia", "Vázlat készítése",
                            "Angol nyelv", "Szavak tanulása", "Fizika", "Erők", "tortek.jpg"):
                ok(reszlet in szoveg, f"a részletek között látszik: {reszlet!r}")
            ok("Földrajz" not in szoveg and "Kívül eső" not in szoveg,
               "az időszakon kívüli tétel nem jelenik meg")
            ok(allapot["keszBadge"], "az elkészített házi „Elkészítve” jelvényt kap")
            ok("/static/csatolmanyok/" in allapot["link"], f"a melléklet linkje: {allapot['link']}")

            # Váltás vissza a Naptár al-fülre, majd újra az Összesítőre
            await page.click("#feladatNaptarTab")
            await page.wait_for_timeout(500)
            naptar = await page.evaluate("""() => ({
                naptarAktiv: !!document.querySelector('#feladatNaptarPane.active'),
                naptarLathato: (() => { const e = document.getElementById('calendar');
                    return !!(e && e.getBoundingClientRect().width > 0); })()
            })""")
            ok(naptar["naptarAktiv"] and naptar["naptarLathato"],
               f"visszaváltva a Naptár al-fülre a naptár látszik: {naptar}")
            await page.click("#feladatOsszesitoTab")
            await page.wait_for_selector(".osszesito-gyermek", timeout=10000)
            await page.wait_for_timeout(400)

            print("\n2) Egy gyerek kiválasztva: csak az övé")
            await page.select_option("#osszesitoDiak", "Első Gyerek")
            await page.wait_for_function(
                "() => document.querySelectorAll('#osszesitoEredmeny .osszesito-gyermek').length === 1",
                timeout=5000)
            egy = await page.evaluate("""() => {
                const s = document.querySelector('#osszesitoEredmeny .osszesito-gyermek');
                return {nev: s ? s.dataset.diak : '', szoveg: (document.querySelector('#osszesitoEredmeny') || {}).innerText || ''};
            }""")
            ok(egy["nev"] == "Első Gyerek", f"csak az Első Gyerek szekciója: {egy['nev']!r}")
            ok("Angol nyelv" not in egy["szoveg"] and "Fizika" not in egy["szoveg"]
               and "Matematika" in egy["szoveg"],
               "a másik gyerek tételei nincsenek benne")
            await page.select_option("#osszesitoDiak", "")
            await page.wait_for_function(
                "() => document.querySelectorAll('#osszesitoEredmeny .osszesito-gyermek').length === 2",
                timeout=5000)
            ok(True, "visszaállítva Minden gyermekre: újra 2 szekció")

            print("\n3) Gyors időszak-gombok és kézi dátumváltás")
            await page.click("#btnOsszesitoKovHet")
            await page.wait_for_function(
                "() => (document.querySelector('#osszesitoOsszegzes') || {}).innerText.includes('0 számonkérés')",
                timeout=5000)
            kov = await page.evaluate("""() => ({
                kezdo: document.getElementById('osszesitoKezdo').value,
                zaro: document.getElementById('osszesitoZaro').value,
                szoveg: (document.querySelector('#osszesitoEredmeny') || {}).innerText || '',
                szekciok: document.querySelectorAll('#osszesitoEredmeny .osszesito-gyermek').length
            })""")
            ok(kov["kezdo"] == iso(KOVETKEZO_HET_HETFO) and kov["zaro"] == iso(KOVETKEZO_HET_VASARNAP),
               f"következő hét beállítva: {kov['kezdo']} – {kov['zaro']}")
            ok("Nincs számonkérés ebben az időszakban." in kov["szoveg"]
               and "Nincs házi feladat ebben az időszakban." in kov["szoveg"]
               and "Matematika" not in kov["szoveg"] and kov["szekciok"] == 2,
               "üres időszakban a gyermek-szekciók „Nincs…” jelzést mutatnak")
            ok("Kívül eső tétel" not in kov["szoveg"],
               "a következő héten kívüli tétel sem jelenik meg")
            await page.click("#btnOsszesitoEzHet")
            await page.wait_for_selector(".osszesito-tetel", timeout=5000)
            await page.wait_for_timeout(400)
            ok("Matematika" in await page.inner_text("#osszesitoEredmeny"),
               "„Ez a hét” visszahozza a tételeket")

            # Hibás tartomány (kezdő > záró)
            await page.evaluate("""() => {
                document.getElementById('osszesitoKezdo').value = '2027-02-10';
                document.getElementById('osszesitoZaro').value = '2027-02-01';
                document.getElementById('osszesitoKezdo').dispatchEvent(new Event('change', {bubbles: true}));
            }""")
            await page.wait_for_timeout(300)
            hiba_szoveg = await page.inner_text("#osszesitoEredmeny")
            ok("A kezdő dátum nem lehet későbbi" in hiba_szoveg,
               f"hibás tartományra figyelmeztet: {hiba_szoveg[:60]!r}")
            await page.click("#btnOsszesitoEzHet")
            await page.wait_for_selector(".osszesito-tetel", timeout=5000)
            await page.wait_for_timeout(400)

            print("\n4) PDF gomb a helyes paraméterekkel")
            await page.evaluate("() => { window.__pdfUrl = null; window.open = function(u) { window.__pdfUrl = u; return null; }; }")
            await page.click("#btnOsszesitoPdf")
            await page.wait_for_function("() => !!window.__pdfUrl", timeout=5000)
            pdf_url = await page.evaluate("() => window.__pdfUrl")
            parsed = urlparse(pdf_url)
            qs = parse_qs(parsed.query, keep_blank_values=True)
            ok(parsed.path == "/api/feladatosszesito/export_pdf"
               and qs.get("kezdo") == [iso(HETFO)] and qs.get("zaro") == [iso(VASARNAP)]
               and qs.get("diak") == [""],
               f"minden gyermek PDF URL: {pdf_url}")
            resp = await ctx.request.get(base + pdf_url)
            body = await resp.body()
            ok(resp.status == 200 and resp.headers.get("content-type", "").startswith("application/pdf")
               and body.startswith(b"%PDF"),
               f"a PDF végpont 200-at és PDF-et ad ({resp.status}, {len(body)} bájt)")
            await page.select_option("#osszesitoDiak", "Első Gyerek")
            await page.wait_for_timeout(500)
            await page.evaluate("() => { window.__pdfUrl = null; }")
            await page.click("#btnOsszesitoPdf")
            await page.wait_for_function("() => !!window.__pdfUrl", timeout=5000)
            pdf_url_egy = await page.evaluate("() => window.__pdfUrl")
            qs_egy = parse_qs(urlparse(pdf_url_egy).query)
            ok(qs_egy.get("diak") == ["Első Gyerek"], f"egy gyereknél a diak paraméter: {qs_egy.get('diak')}")

            print("\n5) Nyomtatás: nyomtatási nézet, test-osztály, cím")
            await page.select_option("#osszesitoDiak", "")
            await page.wait_for_function(
                "() => document.querySelectorAll('#osszesitoEredmeny .osszesito-gyermek').length === 2",
                timeout=5000)
            await page.wait_for_timeout(300)
            await page.evaluate("""() => {
                window.__printed = 0;
                window.print = function() { window.__printed += 1; };
                const orig = window.setTimeout.bind(window);
                window.setTimeout = function(fn, ms) {
                    if (ms === 5000) return 0;   // az 5 mp-es biztonsági visszaállítás ne törölje a tesztet
                    return orig(fn, ms);
                };
            }""")
            await page.click("#btnOsszesitoNyomtat")
            await page.wait_for_function("() => window.__printed === 1", timeout=5000)
            nyomtat = await page.evaluate("""() => ({
                bodyClass: document.body.classList.contains('print-feladat'),
                title: document.title,
                szekciok: document.querySelectorAll('#printFeladatosszesito .print-gyermek').length,
                szoveg: (document.querySelector('#printFeladatosszesito') || {}).innerText || '',
                html: (document.querySelector('#printFeladatosszesito') || {}).innerHTML || '',
                rejtett: getComputedStyle(document.getElementById('printFeladatosszesito')).display
            })""")
            ok(nyomtat["bodyClass"], "nyomtatáskor a body megkapja a print-feladat osztályt")
            ok(nyomtat["title"] == f"SuliHub - Feladatösszesítő - Minden gyermek - {iso(HETFO)} - {iso(VASARNAP)}",
               f"a dokumentum címe a nyomtatáshoz igazodik: {nyomtat['title']!r}")
            ok(nyomtat["szekciok"] == 2 and "Első Gyerek" in nyomtat["szoveg"]
               and "Második Gyerek" in nyomtat["szoveg"],
               f"a nyomtatási nézetben gyermekenként 2 szekció: {nyomtat['szekciok']}")
            for reszlet in ("SuliHub – Feladatösszesítő", "Időszak:", "Minden gyermek",
                            "Számonkérések (1)", "Házi feladatok (2)", "Matematika",
                            "Oldd meg a törteket!", "Kovács Tanár", "Írásbeli témazáró dolgozat",
                            "József Attila", "tortek.jpg", "Angol nyelv", "Fizika", "Erők"):
                ok(reszlet in nyomtat["szoveg"] or reszlet in nyomtat["html"],
                   f"a nyomtatási nézet tartalmazza: {reszlet!r}")
            ok("Földrajz" not in nyomtat["szoveg"], "az időszakon kívüli tétel a nyomtatásban sincs benne")
            ok(nyomtat["rejtett"] == "none", "képernyőn a nyomtatási nézet rejtett")

            # Nyomtatási CSS + valódi nyomtatott PDF (A4 álló, gyermekenként külön oldal)
            await page.emulate_media(media="print")
            print_media = await page.evaluate("""() => {
                const st = s => { const e = document.querySelector(s); return e ? getComputedStyle(e).display : null; };
                const pf = document.getElementById('printFeladatosszesito');
                return {
                    printFeladat: st('#printFeladatosszesito'),
                    printOrarend: st('#printOrarend'),
                    container: st('.container-fluid'),
                    mainTabRects: document.getElementById('mainTab').getClientRects().length,
                    page: pf ? getComputedStyle(pf).page : ''
                };
            }""")
            ok(print_media["printFeladat"] == "block" and print_media["printOrarend"] == "none"
               and print_media["container"] == "none" and print_media["mainTabRects"] == 0,
               f"nyomtatási módban csak a feladatösszesítő látszik: {print_media}")
            pdf_bytes = await page.pdf(prefer_css_page_size=True, print_background=True)
            try:
                from pypdf import PdfReader
                reader = PdfReader(io.BytesIO(pdf_bytes))
                text = "\n".join(page_obj.extract_text() or "" for page_obj in reader.pages)
                w = float(reader.pages[0].mediabox.width)
                h = float(reader.pages[0].mediabox.height)
                ok(len(reader.pages) == 2, f"a nyomtatott PDF gyermekenként külön oldal: {len(reader.pages)} oldal")
                ok(w < h, f"a nyomtatott oldal A4 álló (nem fekvő): {w:.0f}×{h:.0f} pt")
                ok("Első Gyerek" in text and "Második Gyerek" in text
                   and "Oldd meg a törteket!" in text and "Írásbeli témazáró dolgozat" in text,
                   "a böngésző által nyomtatott PDF szövege tartalmazza a részleteket")
            except ImportError:
                print("  (pypdf nincs — a nyomtatott PDF szövegellenőrzése kimarad)")
            await page.emulate_media(media="screen")

            # Egy gyerek nyomtatása: csak az ő szekciója
            await page.select_option("#osszesitoDiak", "Első Gyerek")
            await page.wait_for_function(
                "() => document.querySelectorAll('#osszesitoEredmeny .osszesito-gyermek').length === 1",
                timeout=5000)
            await page.wait_for_timeout(300)
            await page.evaluate("() => { window.__printed = 0; }")
            await page.click("#btnOsszesitoNyomtat")
            await page.wait_for_function("() => window.__printed === 1", timeout=5000)
            egy_nyomtat = await page.evaluate("""() => ({
                szekciok: document.querySelectorAll('#printFeladatosszesito .print-gyermek').length,
                szoveg: (document.querySelector('#printFeladatosszesito') || {}).innerText || ''
            })""")
            ok(egy_nyomtat["szekciok"] == 1 and "Első Gyerek" in egy_nyomtat["szoveg"]
               and "Második Gyerek" not in egy_nyomtat["szoveg"],
               "egy gyerek nyomtatásakor csak az ő szekciója kerül a dokumentumba")
            await ctx.close()

            print("\n6) Gyerek-profil: gyermek-választó zárolva, csak a saját gyerek")
            ctx = await b.new_context(viewport={"width": 1280, "height": 900})
            await ctx.add_init_script(
                "localStorage.setItem('sulihubProfil', JSON.stringify({v:1,diak:'Első Gyerek'}))")
            page = await ctx.new_page()
            await page.goto(base, wait_until="domcontentloaded", timeout=60000)
            await page.wait_for_timeout(1200)
            await page.click("#naptar-tab")
            await page.wait_for_timeout(500)
            await page.click("#feladatOsszesitoTab")
            await page.wait_for_selector(".osszesito-gyermek", timeout=10000)
            await page.wait_for_timeout(400)
            zar = await page.evaluate("""() => {
                const s = document.getElementById('osszesitoDiak');
                return {
                    ertek: s.value, tiltott: s.disabled,
                    nevek: [...document.querySelectorAll('#osszesitoEredmeny .osszesito-gyermek')]
                        .map(e => e.dataset.diak)
                };
            }""")
            ok(zar["ertek"] == "Első Gyerek" and zar["tiltott"],
               f"gyerek-profilnál a választó a saját gyerekre áll és zárolt: {zar}")
            ok(zar["nevek"] == ["Első Gyerek"],
               f"csak a saját gyerek szekciója látszik: {zar['nevek']}")
            await ctx.close()

            print("\n7) Mobil 393 px: nincs vízszintes túlcsordulás")
            ctx = await b.new_context(viewport={"width": 393, "height": 873},
                                      device_scale_factor=2)
            await ctx.add_init_script(
                "localStorage.setItem('sulihubProfil', JSON.stringify({v:1,diak:''}))")
            page = await ctx.new_page()
            await page.goto(base, wait_until="domcontentloaded", timeout=60000)
            await page.wait_for_timeout(1200)
            await page.evaluate(
                "() => bootstrap.Tab.getOrCreateInstance(document.getElementById('naptar-tab')).show()")
            await page.wait_for_timeout(500)
            await page.evaluate(
                "() => bootstrap.Tab.getOrCreateInstance(document.getElementById('feladatOsszesitoTab')).show()")
            await page.wait_for_selector(".osszesito-tetel", timeout=10000)
            await page.wait_for_timeout(500)
            sw = await page.evaluate("document.documentElement.scrollWidth")
            ok(sw <= 393, f"a feladatösszesítő al-fül mobilon nem csordul túl ({sw} px)")
            szelesseg = await page.evaluate("""() => {
                const r = document.getElementById('feladatOsszesitoPane').getBoundingClientRect();
                return {w: r.width, right: r.right};
            }""")
            ok(szelesseg["right"] <= 394 and szelesseg["w"] > 0,
               f"az al-fül a képernyőn belül van: {szelesseg}")
            await ctx.close()

            await b.close()

    asyncio.run(check())
finally:
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except Exception:
        proc.kill()

print("\nKÉSZ" if not _hibak else f"\nKÉSZ – {len(_hibak)} HIBA")
sys.exit(1 if _hibak else 0)
