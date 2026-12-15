# -*- coding: utf-8 -*-
"""A-csomag tesztek: részleges hiba, ntfy, napló-rotáció/tail, konzisztencia."""
import os, sys
from pathlib import Path
import json, sqlite3, tempfile, shutil, time, re

work = tempfile.mkdtemp(prefix="kreta_a_")
log_path = os.path.join(work, "sync.log")
db_path = os.path.join(work, "kreta_adatok.db")
sqlite3.connect(db_path).close()

os.environ.update({
    "KRETA_DATA_DIR": work,
    "KRETA_DB_FILE": db_path,
    "KRETA_CONFIG_FILE": os.path.join(work, "config.json"),
    "KRETA_LOG_FILE": log_path,
    "KRETA_CSATOLMANYOK_DIR": os.path.join(work, "csat"),
    "KRETA_SCHEDULER_STATE_FILE": os.path.join(work, "scheduler_state.json"),
    "NTFY_TOPIC": "",          # alapból nincs értesítés
})
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import app as kreta

kreta.init_db_extensions()

_hibak = []

def ok(c, m):
    print(("  OK   " if c else "  HIBA ") + m)
    if not c:
        _hibak.append(m)


# ── A1: részleges hiba ────────────────────────────────────────────────────────
class FakeStdout:
    def __init__(self, lines):
        self._it = iter(lines)
    def readline(self):
        return next(self._it, "")
    def close(self):
        pass


class FakeProc:
    def __init__(self, lines, code):
        self.stdout = FakeStdout(lines)
        self.returncode = code
    def wait(self, timeout=None):
        return self.returncode
    def poll(self):
        # a futás végén az app ezzel dönti el, kell-e leállítani a gyereket
        return self.returncode
    def terminate(self):
        pass
    def kill(self):
        pass


POPEN_KWARGS = {}


def fake_popen(lines, code):
    def _popen(*args, **kwargs):
        POPEN_KWARGS.clear()
        POPEN_KWARGS.update(kwargs)
        POPEN_KWARGS["_argv"] = args
        return FakeProc(lines, code)
    return _popen


print("1) Részleges hiba (A1)")
import subprocess as _sp
_ORIG_POPEN = _sp.Popen          # a monkeypatch-et vissza kell állítani (asyncio import!)
kreta.RESULT_MARKER = "##KRETA_RESULT##"
lines = [
    "> SZINKRONIZÁCIÓ INDÍTÁSA",
    "##KRETA_RESULT##" + json.dumps({"total": 3, "ok": 2, "failed": ["Teszt Elek"]}, ensure_ascii=False),
]
kreta.subprocess.Popen = fake_popen(lines, 2)
kreta.run_scraper_thread("manual")
ok(kreta.sync_state["status"] == "done_with_errors", f"exit 2 -> done_with_errors ({kreta.sync_state['status']})")
ok(kreta.sync_state["failed_students"] == ["Teszt Elek"], f"hibás diák kiolvasva: {kreta.sync_state['failed_students']}")
ok(POPEN_KWARGS.get("encoding") == "utf-8", "a scraper kimenetét UTF-8-ként olvassa")
ok((POPEN_KWARGS.get("env") or {}).get("PYTHONIOENCODING") == "utf-8",
   "a scraper UTF-8-ra kényszerítve indul (cp1250-ütközés ellen)")
ok(any("RÉSZBEN SIKERES" in l for l in kreta.sync_state["logs"]), "a konzol jelzi a részleges hibát")
st = kreta.load_scheduler_state()
ok(st.get("last_failed_students") == ["Teszt Elek"], f"állapotfájlban is megvan: {st.get('last_failed_students')}")
ok(st.get("last_status") == "done_with_errors", "állapotfájl last_status is done_with_errors")

kreta.subprocess.Popen = fake_popen(["##KRETA_RESULT##" + '{"total":3,"ok":3,"failed":[]}'], 0)
kreta.run_scraper_thread("manual")
ok(kreta.sync_state["status"] == "done" and kreta.sync_state["failed_students"] == [],
   f"exit 0 -> done, nincs hibás diák ({kreta.sync_state['status']})")
ok(kreta.sync_state["ok_count"] == 3 and kreta.sync_state["total_students"] == 3,
   f"az összegzésből ok/total is kiolvasva: {kreta.sync_state['ok_count']}/{kreta.sync_state['total_students']}")

kreta.subprocess.Popen = fake_popen(["valami hiba"], 1)
kreta.run_scraper_thread("manual")
ok(kreta.sync_state["status"] == "error", f"exit 1 -> error ({kreta.sync_state['status']})")

# a két fájlban ugyanaz a marker legyen
src = open(ROOT / "kreta_playwright.py", encoding="utf-8").read()
ok('RESULT_MARKER = "##KRETA_RESULT##"' in src and kreta.RESULT_MARKER == "##KRETA_RESULT##",
   "a scraper és az app ugyanazt a markert használja")
ok("return 0 if not failed else 2" in src, "a scraper a részleges hibánál 2-vel lép ki")
_sp.Popen = _ORIG_POPEN          # monkeypatch visszaállítása


# ── A2: ntfy ──────────────────────────────────────────────────────────────────
print("\n2) ntfy értesítés (A2)")
sent = []
kreta._http_post_ntfy = lambda url, data, headers, timeout: sent.append((url, data, headers, timeout)) or 200

kreta.NTFY_TOPIC = ""
ok(kreta.send_notification("x", "y") is False and not sent, "nincs NTFY_TOPIC -> nem küld semmit")

kreta.NTFY_TOPIC = "teszt-topic"
kreta.NTFY_URL = "https://ntfy.example"
ok(kreta.send_notification("Cím ő/ű", "Üzenet Ő/Ű", "high", ["warning"]), "topic beállítva -> küld")
time.sleep(0.4)
ok(len(sent) == 1, f"egy kérés ment el ({len(sent)})")
url, data, headers, timeout = sent[0]
payload = json.loads(data.decode("utf-8"))
ok(url == "https://ntfy.example", f"URL (szerver gyökér): {url}")
ok(not url.rstrip("/").endswith("teszt-topic"), "nem a topic URL-re POST-ol (különben nyers JSON jönne)")
ok(payload["topic"] == "teszt-topic", "payload.topic")
ok(payload["title"] == "Cím ő/ű" and payload["message"] == "Üzenet Ő/Ű", "UTF-8 cím/üzenet helyes")
ok(payload["priority"] == 4 and payload["tags"] == ["warning"], "priority (szám!) / tags")
ok("application/json" in headers.get("Content-Type", ""), "Content-Type JSON")

sent.clear()
ok(kreta.notify_sync_result("done_with_errors", ["A Bácsi"], "scheduled", 2.3) is True, "részleges hiba -> küld")
time.sleep(0.4)
ok(len(sent) == 1 and "részleges" in json.loads(sent[0][1].decode())["title"].lower(),
   "a cím jelzi a részleges hibát")
_body = json.loads(sent[0][1].decode())["message"]
ok("A Bácsi" not in _body and "1 diák" in _body, f"alapból NINCS diáknév a push-ban: {_body}")

sent.clear()
kreta.NTFY_INCLUDE_NAMES = True
kreta.notify_sync_result("done_with_errors", ["A Bácsi"], "scheduled", 2.3)
time.sleep(0.4)
ok("A Bácsi" in json.loads(sent[0][1].decode())["message"], "NTFY_INCLUDE_NAMES=1 esetén van név")
kreta.NTFY_INCLUDE_NAMES = False
sent.clear()
kreta.NTFY_NOTIFY_NEW = True
kreta.notify_sync_result("done", [], "manual", 2.0, 3, 3)
time.sleep(0.4)
ok(not sent, "sikeres futás új információ nélkül -> nincs push (#128)")
kreta.NTFY_NOTIFY_NEW = False
kreta.notify_sync_result("done", [], "manual", 2.0, 3, 3,
                         {"Teszt Elek": {"Értékelés": 1}}, {})
time.sleep(0.3)
ok(not sent, "NOTIFY_NEW=0 -> új adatról sem küld")
kreta.NTFY_NOTIFY_NEW = True
sent.clear()
kreta.notify_sync_result("error", [], "manual", 1.0)
time.sleep(0.4)
ok(len(sent) == 1 and "HIBA" in json.loads(sent[0][1].decode())["title"], "hiba -> küld")

# A backup-script konvenciója: NTFY_TOPIC lehet teljes URL is
sent.clear()
kreta.NTFY_TOPIC = "https://ntfy.sh/kreta-teszt-123"
ok(kreta.send_notification("URL forma", "test"), "teljes URL-es NTFY_TOPIC is működik")
time.sleep(0.4)
url2, data2, _, _ = sent[0]
ok(url2 == "https://ntfy.sh", f"URL forma (szerver gyökér): {url2}")
ok(json.loads(data2.decode())["topic"] == "kreta-teszt-123", "a topic a URL utolsó szegmense")
kreta.NTFY_TOPIC = "teszt-topic"

print("\n4) Új események bontása az üzenetben")
_lines = kreta.format_new_events(
    {"Teszt Elek": {"Értékelés": 2, "Házi feladat": 1},
     "Teszt Anna": {"Bejelentett számonkérés": 1, "Feljegyzés": 0}},
    {"Teszt Anna": 2},
)
ok(_lines == ["Teszt Elek: 2 jegy, 1 házi", "Teszt Anna: 1 számonkérés, 2 üzenet"],
   f"bontás: {_lines}")
ok(kreta.format_new_events({}, {}) == [], "nincs új esemény -> üres lista")

sent.clear()
kreta.NTFY_INCLUDE_NAMES = True
kreta.notify_sync_result("done", [], "manual", 2.0, 3, 3,
                         {"Teszt Elek": {"Értékelés": 2, "Házi feladat": 1}},
                         {"Teszt Elek": 1})
time.sleep(0.4)
ok(len(sent) == 1, "új információ -> egy push")
_body2 = json.loads(sent[0][1].decode())["message"]
ok("Teszt Elek: 2 jegy, 1 házi, 1 üzenet" in _body2, f"a push tartalmazza a bontást: {_body2!r}")
kreta.NTFY_INCLUDE_NAMES = False

sent.clear()
kreta.notify_sync_result("done", [], "scheduled", 2.0, 3, 3, {}, {})
time.sleep(0.4)
ok(not sent, "új információ nélkül nincs push")

# elavult adat riasztás + throttle
sent.clear()
now = kreta._now()
_conn = kreta.get_db_connection()
_conn.execute("DELETE FROM sync_runs")
_conn.commit(); _conn.close()
_rid = kreta.record_run_start("manual", (now - kreta.timedelta(hours=13)).strftime(kreta.SCHEDULER_TS_FMT))
kreta.record_run_finish(_rid, "done")
cfg = {"stale_alert_hours": 12}
ok(kreta._maybe_notify_stale({"stale_alert_hours": 12, "enabled": False}) is False,
   "kikapcsolt ütemezőnél nincs elavult-riasztás")
ok(not sent, "kikapcsolt ütemezőnél nem ment push")
ok(kreta._maybe_notify_stale(cfg) is True, "13 órás adat + 12 órás küszöb -> riaszt")
time.sleep(0.4)
ok(len(sent) == 1, "riasztás elment")
ok(kreta._maybe_notify_stale(cfg) is False, "6 órán belül nem riaszt újra (throttle)")
ok(kreta.get_meta("last_stale_alert"), "a riasztás ideje perzisztálva (app_meta)")
_rid2 = kreta.record_run_start("manual", now.strftime(kreta.SCHEDULER_TS_FMT))
kreta.record_run_finish(_rid2, "done")
ok(kreta._maybe_notify_stale(cfg) is False, "friss adat -> nincs riaszt")


# ── A3: napló-rotáció + /api/logs tail ────────────────────────────────────────
print("\n3) Napló rotáció és tail (A3)")
kreta.LOG_MAX_BYTES = 1000
kreta.LOG_BACKUP_COUNT = 2
with open(log_path, "w", encoding="utf-8") as f:
    f.write("A" * 1200)
kreta._append_sync_log("uj sor a rotacio utan")
ok(os.path.exists(log_path + ".1"), "rotáció: .1 létrejött")
ok(os.path.getsize(log_path) < 1000, f"a friss napló kicsi ({os.path.getsize(log_path)} bájt)")
ok("uj sor a rotacio utan" in open(log_path, encoding="utf-8").read(), "az új sor a friss fájlban van")
ok(open(log_path + ".1", encoding="utf-8").read().startswith("A" * 10), "a régi tartalom a .1-ben")

kreta.LOG_API_MAX_BYTES = 500
with open(log_path, "w", encoding="utf-8") as f:
    f.write("KEZDET\n" + ("sor " * 400) + "\nVEGSO-SOR")
cl = kreta.app.test_client()
r = cl.get("/api/logs").get_json()
ok(r["status"] == "ok", "API válasz ok")
ok(len(r["content"].encode("utf-8")) < 900, f"a válasz korlátozott ({len(r['content'].encode('utf-8'))} bájt)")
ok("levágva" in r["content"], "jelzi, hogy a napló eleje le van vágva")
ok("VEGSO-SOR" in r["content"], "a napló vége benne van")

# ── A4: a futás tanéve (Kaneo #40, 6. fázis) ─────────────────────────────────
print("\n4) A futás tanéve (sync_runs.tanev)")
_conn = kreta.get_db_connection()
_conn.execute("DELETE FROM sync_runs")
_conn.commit(); _conn.close()
os.environ["KRETA_TODAY"] = "2026-11-03"
_rid3 = kreta.record_run_start("manual", "2026-11-03T10:00:00")
kreta.record_run_finish(_rid3, "done", tanev=kreta.kreta_tanev.current_tanev())
ok(kreta.last_recorded_tanev() == "2026/2027",
   f"a futás tanéve rögzítve: {kreta.last_recorded_tanev()}")
_conn = kreta.get_db_connection()
_row = _conn.execute("SELECT tanev FROM sync_runs WHERE id = ?", (_rid3,)).fetchone()
_conn.close()
ok(_row and _row[0] == "2026/2027", f"sync_runs.tanev: {_row[0] if _row else None}")
os.environ["KRETA_TODAY"] = "2027-09-01"
ok(kreta.kreta_tanev.current_tanev() == "2027/2028", "a naptár szerint új tanév")
ok(kreta.last_recorded_tanev() == "2026/2027",
   "a korábbi futás tanéve marad -> a tanévváltás jelezhető")
st = kreta.app.test_client().get("/api/sync/status").get_json()
ok(st.get("tanev") == "2027/2028", f"a /api/sync/status is jelzi a tanévet: {st.get('tanev')}")
os.environ.pop("KRETA_TODAY", None)

print("\n5) Normál futás: a naptári tanév a futásnaplóban")
os.environ["KRETA_TODAY"] = "2026-11-03"
_conn = kreta.get_db_connection()
_conn.execute("DELETE FROM sync_runs")
_conn.commit(); _conn.close()
kreta.subprocess.Popen = fake_popen(["##KRETA_RESULT##" + '{"total":1,"ok":1,"failed":[]}'], 0)
kreta.run_scraper_thread("manual")
_logs = list(kreta.sync_state["logs"])
ok(any("Tanév: 2026/2027" in l for l in _logs), f"a napló jelzi a tanévet: {_logs[1:3]}")
ok("KRETA_ZARO_TANEV" not in (POPEN_KWARGS.get("env") or {}),
   "a scraper nem kap záró tanév env-et")
_conn = kreta.get_db_connection()
_row = _conn.execute("SELECT tanev FROM sync_runs ORDER BY id DESC LIMIT 1").fetchone()
_conn.close()
ok(_row and _row[0] == "2026/2027",
   f"a futásnapló tanéve: {_row[0] if _row else None}")
os.environ.pop("KRETA_TODAY", None)

print("\n6) Tanév-állapot: a futás utáni váltás értesítést küld")
os.environ["KRETA_TODAY"] = "2026-11-03"
kreta.subprocess.Popen = fake_popen(["##KRETA_RESULT##" + '{"total":1,"ok":1,"failed":[]}'], 0)
_eredeti_hook = kreta.update_tanev_state_from_api
_eredeti_notify = kreta.send_notification
_uzenetek = []
kreta.update_tanev_state_from_api = lambda log_fn=None: [
    {"diak_nev": "Teszt", "lezart_tanev": "2025/2026", "uj_tanev": "2026/2027"}]
kreta.send_notification = lambda title, message, *a, **k: _uzenetek.append((title, message)) or True
try:
    kreta.run_scraper_thread("manual")
finally:
    kreta.update_tanev_state_from_api = _eredeti_hook
    kreta.send_notification = _eredeti_notify
ok(any("új tanév" in str(t).lower() for t, _ in _uzenetek),
   f"a tanévváltásról értesítés ment: {_uzenetek}")
ok(any("2025/2026" in str(m) and "2026/2027" in str(m) for _, m in _uzenetek),
   "az értesítés tartalmazza a lezárt és az új tanévet")
os.environ.pop("KRETA_TODAY", None)

shutil.rmtree(work, ignore_errors=True)
print("\nKÉSZ" if not _hibak else f"\nKÉSZ — {len(_hibak)} HIBA")
sys.exit(1 if _hibak else 0)
