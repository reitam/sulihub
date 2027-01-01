# -*- coding: utf-8 -*-
"""
Profilválasztó (Kaneo #169) – valódi böngészőben.

Ellenőrzi:
  - első látogatáskor 10 diáknál megjelenik a választó, a kártyák görgethetők,
    8+ profilnál van szűrőmező;
  - a választás minden alap-szűrőt beállít, reload után megmarad;
  - a fejléc-avatar dropdownból szülői nézetre és másik gyerekre váltás;
  - a fül-szűrő felülbírálja a nézetet, de a profilt nem írja át;
  - a ?diak= ideiglenes nézet, a tárolt profilt nem írja át;
  - a kereső a profilra szűkül, szülői nézetben globális;
  - 393 px-en és 1200 px-en nincs vízszintes túlcsordulás.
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
from urllib.parse import quote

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


AKTIVAK = [
    "Első Gyerek", "Második Gyerek", "Harmadik Gyerek", "Negyedik Gyerek",
    "Ötödik Gyerek", "Hatodik Gyerek", "Hetedik Gyerek", "Nyolcadik Gyerek",
    "Kilencedik Gyerek", "Tizedik Gyerek",
]
INAKTIVAK = ["Inaktív Egy", "Inaktív Kettő"]

work = Path(tempfile.mkdtemp(prefix="kreta_profil_ui_"))
db = work / "kreta_adatok.db"
config = {
    "SCHEDULER": {"ENABLED": False},
    "ENABLE_REWARDS": True,
    "STUDENTS": ([{"diak_nev": n, "active": True} for n in AKTIVAK]
                 + [{"diak_nev": n, "active": False} for n in INAKTIVAK]),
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
})
os.environ.update({k: v for k, v in env.items() if k.startswith("KRETA")})

subprocess.run([sys.executable, "kreta_playwright.py", "--init-db"], cwd=str(ROOT),
               env=env, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

TODAY = date.today()
conn = sqlite3.connect(db)
for diak in ("Első Gyerek", "Második Gyerek"):
    conn.execute(
        "INSERT INTO esemenyek (diak_nev, esemeny_tipus, tantargy, ertek, szam_ertek,"
        " suly_szazalek, bej_datum, hatarido, tema, cim, tartalom, kesz, tanev)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,0,?)",
        (diak, "Értékelés", "Matematika", "Jeles(5)", 5, 100, hu(TODAY), "",
         "Közös témakör", "Dolgozat", "Közös tartalom a kereséshez", "2026/2027"))
    conn.execute(
        "INSERT INTO uzenetek (diak_nev, felado, targy, idopont, szoveg)"
        " VALUES (?,?,?,?,?)",
        (diak, "Iskola", "Közös üzenet", f"{hu(TODAY)} 8:00",
         "Közös szöveg a kereséshez"))
conn.commit()
conn.close()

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

    async def profil_allapot(page):
        return await page.evaluate("""() => ({
            filter: document.getElementById('filterDiak').value,
            hianyzas: document.getElementById('hianyzasFilterDiak').value,
            orarend: document.getElementById('orarendFilterDiak').value,
            naptar: document.getElementById('naptarFilterDiak').value,
            uzenet: document.getElementById('uzenetFilterDiak').value,
            reward: document.getElementById('rewardFilterDiak').value,
            riport: document.getElementById('riportDiak').value,
            osszesito: document.getElementById('osszesitoDiak').value,
            body: document.body.dataset.profil || '',
            modal: document.getElementById('profilModal').classList.contains('show')
        })""")

    async def check():
        async with async_playwright() as p:
            b = await p.chromium.launch()

            # 1) Első látogatás (asztali)
            ctx = await b.new_context(viewport={"width": 1280, "height": 900})
            page = await ctx.new_page()
            await page.goto(base, wait_until="domcontentloaded", timeout=60000)
            await page.wait_for_selector("#profilModal.show", timeout=10000)
            await page.wait_for_timeout(800)

            kartya = await page.evaluate(
                "() => document.querySelectorAll('#profilKartyak .profil-kartya').length")
            ok(kartya == 10, f"10 profilkártya jelenik meg ({kartya})")
            hint = await page.evaluate("""() => {
                const h = document.querySelector('.profil-note-valtas');
                return {szoveg: h ? h.innerText : '', lathato: !!(h && h.offsetParent !== null)};
            }""")
            ok(hint["lathato"] and "fejléc" in hint["szoveg"] and "avatar" in hint["szoveg"],
               f"a modal megmondja, hol lehet váltani (#169): {hint}")
            ok(await page.is_visible("#profilSzuro"), "8+ profilnál a szűrőmező látszik")
            await page.fill("#profilSzuro", "Tizedik")
            await page.wait_for_timeout(200)
            lathato = await page.evaluate(
                "() => [...document.querySelectorAll('#profilKartyak .profil-kartya')]"
                ".filter(e => !e.classList.contains('d-none')).length")
            ok(lathato == 1, f"a szűrő egy kártyára szűkít ({lathato})")
            await page.fill("#profilSzuro", "")

            # Páratlan számú profilnál az utolsó (egyedül maradó) kártya középre kerül.
            await page.evaluate("""() => {
                const kartyak = [...document.querySelectorAll('#profilKartyak .profil-kartya')];
                kartyak.forEach((k, i) => k.classList.toggle('d-none', i >= 3));
            }""")
            await page.wait_for_timeout(200)
            kozep = await page.evaluate("""() => {
                const g = document.getElementById('profilKartyak').getBoundingClientRect();
                const lathato = [...document.querySelectorAll('#profilKartyak .profil-kartya')]
                    .filter(k => !k.classList.contains('d-none'));
                const utolso = lathato[lathato.length - 1].getBoundingClientRect();
                return Math.abs((utolso.left + utolso.right) / 2 - (g.left + g.right) / 2);
            }""")
            ok(kozep <= 2,
               f"páratlan számnál az utolsó kártya középre kerül (eltérés: {kozep:.1f} px)")
            await page.evaluate("""() => {
                document.querySelectorAll('#profilKartyak .profil-kartya')
                    .forEach(k => k.classList.remove('d-none'));
            }""")
            await page.wait_for_timeout(200)

            await page.click('#profilKartyak .profil-kartya[data-diak="Első Gyerek"]')
            await page.wait_for_function(
                "() => !document.getElementById('profilModal').classList.contains('show')",
                timeout=5000)
            await page.wait_for_timeout(1200)
            allapot = await profil_allapot(page)
            ok(allapot["filter"] == "Első Gyerek" and allapot["uzenet"] == "Első Gyerek"
               and allapot["reward"] == "Első Gyerek" and allapot["riport"] == "Első Gyerek"
               and allapot["hianyzas"] == "Első Gyerek" and allapot["osszesito"] == "Első Gyerek",
               f"minden alap-szűrő beáll: {allapot}")
            ok(allapot["body"] == "Első Gyerek", "a body data-profil beáll")
            nev = await page.evaluate(
                "() => (document.getElementById('profilNev') || {}).innerText || ''")
            ok(nev == "Első Gyerek", f"a fejléc-gombon látszik a profil neve (#169): {nev!r}")
            gomb_rejtve = await page.evaluate(
                "() => { const b = document.getElementById('btnUjUzenet');"
                " return !!b && b.classList.contains('d-none'); }")
            ok(gomb_rejtve, "gyerek profilnál az Új üzenet gomb rejtve")
            zar = await page.evaluate("""() => {
                const ids = ['filterDiak', 'hianyzasFilterDiak', 'orarendFilterDiak',
                             'naptarFilterDiak', 'uzenetFilterDiak', 'rewardFilterDiak',
                             'riportDiak', 'osszesitoDiak'];
                const selects = ids.map(id => document.getElementById(id)).filter(Boolean);
                const chipek = (sel) => [...document.querySelectorAll(sel + ' .chip-diak')]
                    .filter(e => !e.classList.contains('d-none')).map(e => e.dataset.diak);
                return {
                    selects: selects.length,
                    zarolt: selects.filter(e => e.disabled).length,
                    dashboard: chipek('#dashboardDiakChips'),
                    ma: chipek('#maDiakChips'),
                    esemenyek: chipek('#filterDiakChips')
                };
            }""")
            ok(zar["selects"] == 8 and zar["zarolt"] == 8,
               f"gyerek-profilnál minden gyermek-választó letiltva ({zar['zarolt']}/{zar['selects']})")
            ok(zar["dashboard"] == ["Első Gyerek"] and zar["ma"] == ["Első Gyerek"]
               and zar["esemenyek"] == ["Első Gyerek"],
               f"csak a saját gyermek chipje látszik: {zar}")
            tarolt = await page.evaluate(
                "() => JSON.parse(localStorage.getItem('sulihubProfil')).diak")
            ok(tarolt == "Első Gyerek", f"a választás localStorage-ban van ({tarolt})")
            await page.wait_for_function(
                "() => document.querySelectorAll('#dashboardDiakCards .col').length === 1",
                timeout=10000)
            ok(True, "a dashboard csak a választott gyereket mutatja")

            # 2) Reload: megmarad, nincs picker
            await page.reload(wait_until="domcontentloaded")
            await page.wait_for_timeout(1500)
            allapot = await profil_allapot(page)
            ok(allapot["filter"] == "Első Gyerek" and not allapot["modal"],
               "reload után megmarad a profil, nincs picker")

            # 3) Fejléc: szülői nézet
            await page.click("#profilKapcsoloBtn")
            await page.wait_for_timeout(300)
            await page.click('#profilMenu .profil-menu-item[data-diak=""]')
            await page.wait_for_timeout(1500)
            allapot = await profil_allapot(page)
            ok(allapot["filter"] == "" and allapot["uzenet"] == ""
               and allapot["body"] == "" and not allapot["modal"],
               f"szülői nézet: minden szűrő üres, nincs picker: {allapot}")
            nev = await page.evaluate(
                "() => (document.getElementById('profilNev') || {}).innerText || ''")
            ok(nev == "Szülői nézet", f"a fejléc-gombon a szülői nézet neve: {nev!r}")
            gomb_lathato = await page.evaluate(
                "() => { const b = document.getElementById('btnUjUzenet');"
                " return !!b && !b.classList.contains('d-none'); }")
            ok(gomb_lathato, "szülői nézetben az Új üzenet gomb újra látszik")
            zar = await page.evaluate("""() => {
                const ids = ['filterDiak', 'hianyzasFilterDiak', 'orarendFilterDiak',
                             'naptarFilterDiak', 'uzenetFilterDiak', 'rewardFilterDiak',
                             'riportDiak', 'osszesitoDiak'];
                const selects = ids.map(id => document.getElementById(id)).filter(Boolean);
                const sor = document.getElementById('dashboardDiakChips');
                const osszes = [...sor.querySelectorAll('.chip-diak')];
                const lathato = osszes.filter(e => !e.classList.contains('d-none'));
                return {
                    selects: selects.length,
                    zarolt: selects.filter(e => e.disabled).length,
                    osszes: osszes.length,
                    lathato: lathato.map(e => e.dataset.diak)
                };
            }""")
            ok(zar["zarolt"] == 0,
               f"szülői nézetben a gyermek-választók aktívak ({zar['zarolt']}/{zar['selects']})")
            ok(len(zar["lathato"]) == zar["osszes"] and zar["osszes"] > 2
               and "" in zar["lathato"] and "Első Gyerek" in zar["lathato"],
               f"szülői nézetben minden chip látszik (a „Mind” is): {zar['lathato']}")
            ok(await page.evaluate(
                "() => document.querySelectorAll('#dashboardDiakCards .col').length") >= 10,
               "szülői nézetben a dashboard minden gyereket mutat")

            # 4) Fejléc: másik gyerek
            await page.click("#profilKapcsoloBtn")
            await page.wait_for_timeout(300)
            await page.click('#profilMenu .profil-menu-item[data-diak="Második Gyerek"]')
            await page.wait_for_timeout(1500)
            allapot = await profil_allapot(page)
            ok(allapot["filter"] == "Második Gyerek" and allapot["body"] == "Második Gyerek",
               "a fejléc-dropdownból másik gyerekre váltás működik")

            # 5) A fül-szűrő programozottan felülbírálható (a felület letiltja),
            #    a tárolt profil nem változik, reload visszaáll
            await page.evaluate("""() => {
                const el = document.getElementById('filterDiak');
                el.value = 'Harmadik Gyerek';
                el.dispatchEvent(new Event('change', {bubbles: true}));
            }""")
            await page.wait_for_timeout(800)
            allapot = await profil_allapot(page)
            ok(allapot["filter"] == "Harmadik Gyerek" and allapot["body"] == "Második Gyerek",
               "a letiltott fül-szűrő programozottan átáll, de a profil marad")
            await page.reload(wait_until="domcontentloaded")
            await page.wait_for_timeout(1500)
            allapot = await profil_allapot(page)
            ok(allapot["filter"] == "Második Gyerek", "reload után a profil az alap")

            # 6) Deep link: szülői nézetben ideiglenes nézet; gyerek-profilnál nem
            #    nyithat más gyerekre (#169)
            await page.click("#profilKapcsoloBtn")
            await page.wait_for_timeout(300)
            await page.click('#profilMenu .profil-menu-item[data-diak=""]')
            await page.wait_for_timeout(1200)
            await page.goto(base + "/?diak=" + quote("Harmadik Gyerek"),
                            wait_until="domcontentloaded")
            await page.wait_for_timeout(1500)
            allapot = await profil_allapot(page)
            tarolt = await page.evaluate(
                "() => JSON.parse(localStorage.getItem('sulihubProfil')).diak")
            ok(allapot["filter"] == "Harmadik Gyerek" and allapot["body"] == "Harmadik Gyerek",
               "szülői nézetben a ?diak= ideiglenes nézetet ad")
            ok(tarolt == "", f"a deep link nem írja át a tárolt profilt ({tarolt!r})")
            # Gyerek-profilnál a deep link nem nyit más gyereket.
            await page.goto(base, wait_until="domcontentloaded")
            await page.wait_for_timeout(1200)
            await page.click("#profilKapcsoloBtn")
            await page.wait_for_timeout(300)
            await page.click('#profilMenu .profil-menu-item[data-diak="Második Gyerek"]')
            await page.wait_for_timeout(1200)
            await page.goto(base + "/?diak=" + quote("Harmadik Gyerek"),
                            wait_until="domcontentloaded")
            await page.wait_for_timeout(1500)
            allapot = await profil_allapot(page)
            url = await page.evaluate("() => location.search")
            ok(allapot["filter"] == "Második Gyerek" and allapot["body"] == "Második Gyerek",
               f"gyerek-profilnál a ?diak= más gyereket NEM nyit meg: {allapot}")
            ok("diak=" not in url, f"a más gyerekre mutató paramétert eldobja: {url!r}")
            await page.goto(base, wait_until="domcontentloaded")
            await page.wait_for_timeout(1500)
            allapot = await profil_allapot(page)
            ok(allapot["filter"] == "Második Gyerek", "paraméter nélkül a profil az alap")

            # 7) Kereső: profilra szűkül, szülői nézetben globális
            await page.click("#btnKereses")
            await page.wait_for_timeout(300)
            await page.fill("#keresesInput", "közös")
            await page.wait_for_timeout(900)
            talalatok = await page.evaluate(
                "() => [...document.querySelectorAll('#keresesEredmeny .kereses-talalat')]"
                ".map(e => e.innerText)")
            ok(talalatok and all("Második Gyerek" in t for t in talalatok),
               f"profillal csak a saját találatok: {len(talalatok)}")
            await page.click("#keresesModal .btn-close")
            await page.wait_for_timeout(400)
            await page.click("#profilKapcsoloBtn")
            await page.wait_for_timeout(300)
            await page.click('#profilMenu .profil-menu-item[data-diak=""]')
            await page.wait_for_timeout(1200)
            await page.click("#btnKereses")
            await page.wait_for_timeout(300)
            await page.fill("#keresesInput", "közös")
            await page.wait_for_timeout(900)
            talalatok = await page.evaluate(
                "() => [...document.querySelectorAll('#keresesEredmeny .kereses-talalat')]"
                ".map(e => e.innerText)")
            ok(len(talalatok) >= 2, f"szülői nézetben globális a kereső: {len(talalatok)}")
            await page.click("#keresesModal .btn-close")
            await page.wait_for_timeout(400)
            await ctx.close()

            # 8) Mobil 393 px: nincs vízszintes túlcsordulás, a picker görgethető
            ctx = await b.new_context(viewport={"width": 393, "height": 873},
                                      device_scale_factor=2)
            await ctx.add_init_script(
                "localStorage.setItem('sulihubProfil', JSON.stringify({v:1,diak:'Első Gyerek'}))")
            page = await ctx.new_page()
            await page.goto(base, wait_until="domcontentloaded", timeout=60000)
            await page.wait_for_timeout(1500)
            sw = await page.evaluate("document.documentElement.scrollWidth")
            ok(sw <= 393, f"mobilon nincs vízszintes túlcsordulás ({sw} px)")
            ok(await page.is_visible("#profilKapcsoloBtn"), "mobilon látszik a profilgomb")
            ok(await page.is_hidden("#profilNev"), "mobilon a név rejtve (csak avatar + nyíl)")
            await page.click("#profilKapcsoloBtn")
            await page.wait_for_timeout(300)
            await page.click("#profilValasztas")
            await page.wait_for_selector("#profilModal.show", timeout=5000)
            await page.wait_for_timeout(400)
            sw = await page.evaluate("document.documentElement.scrollWidth")
            ok(sw <= 393, f"a picker mobilon sem csordul túl ({sw} px)")
            await page.click('#profilKartyak .profil-kartya[data-diak="Első Gyerek"]')
            await page.wait_for_timeout(500)
            await ctx.close()

            # 9) 1200 px: a fejléc nem csordul túl a profilgomb mellett
            ctx = await b.new_context(viewport={"width": 1200, "height": 900})
            await ctx.add_init_script(
                "localStorage.setItem('sulihubProfil', JSON.stringify({v:1,diak:'Első Gyerek'}))")
            page = await ctx.new_page()
            await page.goto(base, wait_until="domcontentloaded", timeout=60000)
            await page.wait_for_timeout(1500)
            fejlec = await page.evaluate("""() => {
                const h = document.querySelector('.app-header');
                const nev = document.getElementById('profilNev');
                return {sw: h.scrollWidth, cw: h.clientWidth,
                        gomb: !!document.getElementById('profilKapcsoloBtn'),
                        nev: nev ? nev.innerText : '',
                        nevLathato: !!(nev && nev.offsetParent !== null)};
            }""")
            ok(fejlec["gomb"] and fejlec["sw"] <= fejlec["cw"],
               f"1200 px-en a fejléc nem csordul túl: {fejlec}")
            ok(not fejlec["nevLathato"],
               f"1200 px-en a név rejtve (avatar + nyíl), hogy a fejléc egysoros maradjon: {fejlec}")
            await ctx.close()

            # 9b) 1440 px: széles kijelzőn a profil neve is látszik a fejlécben
            ctx = await b.new_context(viewport={"width": 1440, "height": 900})
            await ctx.add_init_script(
                "localStorage.setItem('sulihubProfil', JSON.stringify({v:1,diak:'Első Gyerek'}))")
            page = await ctx.new_page()
            await page.goto(base, wait_until="domcontentloaded", timeout=60000)
            await page.wait_for_timeout(1500)
            fejlec = await page.evaluate("""() => {
                const h = document.querySelector('.app-header');
                const nev = document.getElementById('profilNev');
                return {sw: h.scrollWidth, cw: h.clientWidth,
                        gomb: !!document.getElementById('profilKapcsoloBtn'),
                        nev: nev ? nev.innerText : '',
                        nevLathato: !!(nev && nev.offsetParent !== null)};
            }""")
            ok(fejlec["gomb"] and fejlec["sw"] <= fejlec["cw"],
               f"1440 px-en a fejléc nem csordul túl: {fejlec}")
            ok(fejlec["nevLathato"] and fejlec["nev"] == "Első Gyerek",
               f"1440 px-en a profil neve is látszik: {fejlec}")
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
