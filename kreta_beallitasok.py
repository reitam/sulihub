# -*- coding: utf-8 -*-
"""
Admin beállítások a felületen (Kaneo #172).

A `config.json` **alapérték** és break-glass marad; a napi üzemeltetési
beállításokat az admin a felületen módosítja:

- **skalár / kapcsoló** beállítások → `app_meta` felülírás
  (`beallitas_overrides`), a `load_config()` automatikusan érvényesíti őket;
- **diákok / KRÉTA-fiókok** (`STUDENTS`) → atomikus `config.json` írás
  (`.bak`, `_comment` megőrzés, audit) — a titkok a fájlban maradnak.

Elsőbbség: **env > felületi felülírás > config.json > alapérték**. A felület
jelzi, ha egy értéket környezeti változó rögzít (akkor a mentés nem hat).

Ez a modul **nem importálja az `app`-ot**; az API a `views_beallitasok.py`-ban
és az `app.py`-ban él.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import threading
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import kreta_db
import kreta_digest
from kreta_db import get_db_connection, get_meta, set_meta, scheduler_state
from kreta_paths import CONFIG_FILE, DATA_DIR, DB_FILE, LOG_FILE
from kreta_settings import (
    OVERRIDES_META, _orarend_szinek, get_app_version, get_overrides,
    invalidate_overrides, load_config,
)

# ── Alapértékek (a config.json hiányzó kulcsaihoz) ───────────────────────────
REWARDS_DEFAULTS = {
    "jegy_5": 500, "jegy_4": 200, "jegy_3": 0, "jegy_2": -200, "jegy_1": -500,
    "dicseret": 500, "megrovas": -500, "lecke_hiany": -300,
    "felszereles_hiany": -300,
}
KEYWORDS_DEFAULTS = {
    "dicseret": ["dicséret", "dicséretben", "kiemelkedő"],
    "megrovas": ["intő", "megrovás", "figyelmeztetés"],
    "lecke_hiany": ["házi feladat hiány", "házi hiány", "lecke hiány",
                    "nem készített házi"],
    "felszereles_hiany": ["felszerelés hiány", "felszerelése hiányzott",
                          "felszereléshiány"],
}
CALENDAR_DEFAULTS = {
    "TIMEZONE": os.environ.get("TZ", "").strip() or "Europe/Budapest",
    "REMINDER_MINUTES": 30,
    "MESSAGE_DURATION_MINUTES": 30,
}

# ── Beállítás-leíró (validáció + alapérték + megjelenítés) ───────────────────
# (típus, alapérték[, also, felso]) — a típusok: bool, int, topic, url, timezone,
# lista (szöveglista), szunet (intervallumlista).
SPEC: dict[str, tuple] = {
    # Szinkron
    "SCHEDULER.ENABLED": ("bool", False),
    "SCHEDULER.INTERVAL_MINUTES": ("int", 180, 5, 1440),
    "SCHEDULER.START_HOUR": ("int", 0, 0, 24),
    "SCHEDULER.END_HOUR": ("int", 24, 0, 24),
    "SCHEDULER.STALE_ALERT_HOURS": ("int", 12, 0, 720),
    "SCRAPE_MESSAGES": ("bool", True),
    "SZUNET_AKTIV": ("bool", True),
    "SYNC_SZUNET": ("szunet", []),
    # Értesítések
    "NTFY.TOPIC": ("topic", ""),
    "NTFY.URL": ("url", "https://ntfy.sh"),
    "NTFY.NOTIFY_NEW": ("bool", True),
    "NTFY.INCLUDE_NAMES": ("bool", False),
    # Jutalmak
    "ENABLE_REWARDS": ("bool", True),
    # Naptár
    "CALENDAR.TIMEZONE": ("timezone", CALENDAR_DEFAULTS["TIMEZONE"]),
    "CALENDAR.REMINDER_MINUTES": ("int", 30, 0, 240),
    "CALENDAR.MESSAGE_DURATION_MINUTES": ("int", 30, 5, 240),
}
for _kulcs, _alap in REWARDS_DEFAULTS.items():
    SPEC["REWARDS." + _kulcs] = ("int", _alap, -1000000, 1000000)
for _kulcs, _alap in KEYWORDS_DEFAULTS.items():
    SPEC["KEYWORDS." + _kulcs] = ("lista", list(_alap))
del _kulcs, _alap

# A környezeti változó erősebb a felületnél (Kaneo #172, C táblázat).
ENV_KULCSOK = {
    "NTFY.TOPIC": ("NTFY_TOPIC",),
    "NTFY.URL": ("NTFY_URL",),
    "NTFY.NOTIFY_NEW": ("NTFY_NOTIFY_NEW",),
    "NTFY.INCLUDE_NAMES": ("NTFY_INCLUDE_NAMES",),
}
_TRUE = ("1", "true", "yes", "on", "igen")

# A globális ntfy **kizárólag** környezeti változókból él (Kaneo #172): a
# kiszolgáló, a globális téma, a push-kapcsolók és az admin hibariasztás-téma
# telepítési/üzemeltetési adat. A felület ezeket nem szerkeszti (a fiókonkénti
# gyerek-téma marad a DB/UI alatt). A config.json `NTFY` blokkja csak örökölt
# visszaesés (a getterek továbbra is olvassák, ha nincs env).
ENV_ONLY = {
    "NTFY.TOPIC", "NTFY.URL", "NTFY.NOTIFY_NEW", "NTFY.INCLUDE_NAMES",
}

_TOPIC_RE = re.compile(r"^[A-Za-z0-9_-]{3,64}$")
_SAJAT_BAK_RE = re.compile(r"^config\.json\.bak-\d{8}-\d{6}(-\d+)?$")
_BAK_NEV_RE = re.compile(r"^config\.json\.bak-[A-Za-z0-9._-]+$")
_IDO_RE = re.compile(r"^(\d{1,2}):(\d{1,2})$")
_DATUM_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_audit_lock = threading.Lock()


def _atomic_csere(tmp: str, cel: str, proba: int = 6) -> None:
    """`os.replace` újrapróbálkozással (Windows: egy olvasó foghatja a fájlt)."""
    for idx in range(proba):
        try:
            os.replace(tmp, cel)
            return
        except PermissionError:
            if idx == proba - 1:
                raise
            time.sleep(0.05 * (idx + 1))


# ── Segédek ─────────────────────────────────────────────────────────────────
def _bool(value, default=False):
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    return str(value).strip().lower() in _TRUE


def _audit(uzenet: str, ki: str | None = None) -> None:
    """Egy sor a sync.log-ba (ki/mikor/mit — Kaneo #172 üzemeltetési szabály)."""
    ki = str(ki or "").strip()
    sor = (f"{datetime.now():%Y-%m-%d %H:%M:%S} [INFO] [Beállítások] "
           + (f"[{ki}] " if ki else "") + f"{uzenet}\n")
    try:
        with _audit_lock:
            with open(LOG_FILE, "a", encoding="utf-8") as f:
                f.write(sor)
    except OSError:
        pass


_MISSING = object()


def _cfg_ertek(cfg: dict, path: str, default=None):
    node = cfg
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            return default
        node = node[part]
    return node


def _env_ertek(path: str):
    """(van-e env felülírás, érték) az adott beállításhoz."""
    for env_nev in ENV_KULCSOK.get(path, ()):
        raw = os.environ.get(env_nev)
        if raw is None or str(raw).strip() == "":
            continue
        if SPEC.get(path, ("",))[0] == "bool":
            return True, _bool(raw)
        return True, str(raw).strip()
    return False, None


def _ertek_es_forras(path: str, cfg: dict, overrides: dict):
    van_env, env_ertek = _env_ertek(path)
    if van_env:
        return env_ertek, "env"
    if path in overrides:
        return overrides[path], "ui"
    ertek = _cfg_ertek(cfg, path, _MISSING)
    if ertek is not _MISSING and ertek is not None:
        return ertek, "config"
    return SPEC[path][1], "default"


def get(path: str, default=None):
    """A beállítás **érvényes** értéke: env > felület > config > alapérték."""
    if path not in SPEC:
        return default
    cfg = load_config()
    ertek, _forras = _ertek_es_forras(path, cfg, get_overrides())
    if ertek is None:
        return default if default is not None else SPEC[path][1]
    return ertek


def get_ertekek() -> dict:
    """A felületnek: minden beállítás + honnan jön az érték.

    Az `ENV_ONLY` (globális ntfy) kulcsok **nem** kerülnek a válaszba: azokat a
    felület nem szerkeszti, a szerver `.env`-je adja.
    """
    cfg = load_config()
    overrides = get_overrides()
    out = {}
    for path in SPEC:
        if path in ENV_ONLY:
            continue
        ertek, forras = _ertek_es_forras(path, cfg, overrides)
        out[path] = {"ertek": ertek, "forras": forras}
    return out


# ── Validáció ───────────────────────────────────────────────────────────────
def _normalizal(path: str, value):
    """(normalizált érték, hibák, figyelmeztetések)."""
    tipus = SPEC[path][0]
    hibak: list[str] = []
    figyelmeztetesek: list[str] = []

    if tipus == "bool":
        return _bool(value), hibak, figyelmeztetesek

    if tipus == "int":
        also, felso = SPEC[path][2], SPEC[path][3]
        try:
            szam = int(value)
        except (TypeError, ValueError):
            return value, [f"„{path}”: egész számot vár."], figyelmeztetesek
        if szam < also or szam > felso:
            return value, [f"„{path}”: az érték {also} és {felso} közé essen."], figyelmeztetesek
        return szam, hibak, figyelmeztetesek

    if tipus == "topic":
        tema = str(value or "").strip()
        if not tema:
            return "", hibak, figyelmeztetesek
        if tema.startswith("http://") or tema.startswith("https://"):
            nev = tema.rstrip("/").rpartition("/")[2]
            if not _TOPIC_RE.match(nev):
                hibak.append("Az ntfy-téma URL-je érvénytelen (3–64 betű/szám/-/_).")
            return tema.rstrip("/"), hibak, figyelmeztetesek
        if not _TOPIC_RE.match(tema):
            hibak.append("Az ntfy-téma 3–64 karakter legyen: betű, szám, - vagy _.")
        return tema, hibak, figyelmeztetesek

    if tipus == "url":
        url = str(value or "").strip().rstrip("/")
        if not url:
            return "", hibak, figyelmeztetesek
        if not (url.startswith("http://") or url.startswith("https://")):
            hibak.append("Az ntfy-kiszolgáló URL-je http:// vagy https:// legyen.")
        return url, hibak, figyelmeztetesek

    if tipus == "timezone":
        zona = str(value or "").strip() or CALENDAR_DEFAULTS["TIMEZONE"]
        try:
            ZoneInfo(zona)
        except Exception:
            hibak.append(f"Ismeretlen időzóna: {zona} (pl. Europe/Budapest).")
        return zona, hibak, figyelmeztetesek

    if tipus == "lista":
        if isinstance(value, str):
            value = value.splitlines()
        if not isinstance(value, list):
            return value, [f"„{path}”: szöveglista kell."], figyelmeztetesek
        lista = []
        for elem in value:
            elem = str(elem or "").strip()
            if elem and elem not in lista:
                lista.append(elem)
        return lista, hibak, figyelmeztetesek

    if tipus == "szunet":
        return _normalizal_szunet(value)

    return value, hibak, figyelmeztetesek


def _normalizal_szunet(value):
    hibak: list[str] = []
    figyelmeztetesek: list[str] = []
    if not isinstance(value, list):
        return [], ["A szünetek listája kell legyen."], figyelmeztetesek
    eredmeny = []
    for idx, elem in enumerate(value, 1):
        if not isinstance(elem, dict):
            hibak.append(f"{idx}. szünet: objektum kell.")
            continue
        nev = str(elem.get("nev") or "").strip()
        kezdo = str(elem.get("kezdo") or "").strip()
        vege = str(elem.get("vege") or "").strip()
        if not nev:
            hibak.append(f"{idx}. szünet: a név kötelező.")
        for cimke, ertek in (("kezdő", kezdo), ("záró", vege)):
            if not _DATUM_RE.match(ertek):
                hibak.append(f"„{nev or idx}”: a {cimke} dátum ÉÉÉÉ-HH-NN legyen ({ertek or 'üres'}).")
                continue
            try:
                datetime.strptime(ertek, "%Y-%m-%d")
            except ValueError:
                hibak.append(f"„{nev or idx}”: érvénytelen {cimke} dátum: {ertek}.")
        if _DATUM_RE.match(kezdo) and _DATUM_RE.match(vege) and vege < kezdo:
            hibak.append(f"„{nev or idx}”: a záró dátum nem lehet korábbi a kezdőnél.")
        napi_sync = _bool(elem.get("napi_sync"), True)
        napi_ido = str(elem.get("napi_ido") or "").strip() or "18:00"
        if napi_sync:
            m = _IDO_RE.match(napi_ido)
            if not m or not (0 <= int(m.group(1)) <= 23 and 0 <= int(m.group(2)) <= 59):
                hibak.append(f"„{nev or idx}”: a napi szinkron ideje ÓÓ:PP legyen.")
        eredmeny.append({
            "nev": nev, "kezdo": kezdo, "vege": vege,
            "napi_sync": napi_sync, "napi_ido": napi_ido,
        })
    if not hibak:
        rendezett = sorted(eredmeny, key=lambda s: s["kezdo"])
        for elozo, kovetkezo in zip(rendezett, rendezett[1:]):
            if kovetkezo["kezdo"] <= elozo["vege"]:
                figyelmeztetesek.append(
                    f"A(z) „{elozo['nev']}” és „{kovetkezo['nev']}” szünet átfed.")
        eredmeny = rendezett
    return eredmeny, hibak, figyelmeztetesek


def mentes(ertekek: dict, torles=(), ki: str | None = None):
    """A felületi felülírások mentése. Visszaad: (hibák, figyelmeztetések)."""
    hibak: list[str] = []
    figyelmeztetesek: list[str] = []
    normalizalt = {}
    for path, value in (ertekek or {}).items():
        if path not in SPEC:
            hibak.append(f"Ismeretlen beállítás: {path}")
            continue
        if path in ENV_ONLY:
            hibak.append(f"„{path}”: ez a beállítás csak környezeti változóval adható meg.")
            continue
        norm, h, f = _normalizal(path, value)
        hibak.extend(h)
        figyelmeztetesek.extend(f)
        if not h:
            normalizalt[path] = norm
    if hibak:
        return hibak, figyelmeztetesek

    overrides = get_overrides()
    for path, value in normalizalt.items():
        overrides[path] = value
    torolt = []
    for path in torles or []:
        path = str(path)
        if overrides.pop(path, None) is not None:
            torolt.append(path)
    set_meta(OVERRIDES_META, json.dumps(overrides, ensure_ascii=False))
    invalidate_overrides()
    valtozott = sorted(list(normalizalt) + [f"-{p}" for p in torolt])
    if valtozott:
        _audit("beállítás mentve: " + ", ".join(valtozott), ki=ki)
    return [], figyelmeztetesek


def visszaallitas(path: str, ki: str | None = None):
    """Egy beállítás visszaállítása a config/alapértékre (felülírás törlése)."""
    return mentes({}, torles=[path], ki=ki)


def felulirasok_torlese(ki: str | None = None) -> int:
    """Az **összes** felületi felülírás törlése (vissza a config/alapértékre).

    Az `beallitas_overrides` mellett a régebbi felületi tárolókat is törli
    (`digest_settings`, `orarend_szinek`). Visszaadja a törölt skalár
    felülírások számát. A `.bak` visszaállítás ezt NEM érinti: a felülírások
    külön élnek (app_meta), ezért itt kell törölni őket.
    """
    overrides = get_overrides()
    darab = len(overrides)
    set_meta(OVERRIDES_META, "{}")
    set_meta(kreta_digest.DIGEST_SETTINGS_META, "")
    set_meta("orarend_szinek", "")
    invalidate_overrides()
    _audit(f"minden felületi felülírás törölve ({darab} db + digest/színek)", ki=ki)
    return darab


# ── Diákok (STUDENTS → config.json, atomikus írás) ──────────────────────────
def _diak_nev(student) -> str:
    return str((student or {}).get("diak_nev") or "").strip()


def diak_mezok(student: dict) -> dict:
    """A felületnek küldhető diák-adat — a jelszó **soha** nem megy vissza."""
    return {
        "diak_nev": _diak_nev(student),
        "institute_code": str(student.get("institute_code") or ""),
        "username": str(student.get("username") or ""),
        "password_set": bool(str(student.get("password") or "").strip()),
        "active": _bool(student.get("active"), True),
        "scrape_messages": _bool(student.get("scrape_messages"), True),
        "enable_rewards": _bool(student.get("enable_rewards"), True),
    }


def diakok_lista() -> list[dict]:
    cfg = load_config()
    szinek = _orarend_szinek()
    lista = []
    for student in cfg.get("STUDENTS") or []:
        if not isinstance(student, dict):
            continue
        adat = diak_mezok(student)
        adat["szin"] = szinek.get(adat["diak_nev"], "")
        adat["adat_van"] = _diak_hasznalt(adat["diak_nev"])
        lista.append(adat)
    return lista


def _diak_tablak(conn) -> list[str]:
    tablak = []
    try:
        nevek = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'")]
        for nev in nevek:
            if nev.endswith("_fts") or nev.startswith("sqlite_"):
                continue
            try:
                oszlopok = {r[1] for r in conn.execute(f'PRAGMA table_info("{nev}")')}
            except sqlite3.Error:
                continue
            if "diak_nev" in oszlopok:
                tablak.append(nev)
    except sqlite3.Error:
        return []
    return tablak


def _diak_hasznalt(nev: str) -> bool:
    """Van-e bármilyen adat vagy fiók a diák nevéhez kötve (átnevezés/törlés)."""
    if not nev or not os.path.exists(DB_FILE):
        return False
    try:
        conn = get_db_connection()
    except sqlite3.Error:
        return False
    try:
        for tabla in _diak_tablak(conn):
            try:
                row = conn.execute(
                    f'SELECT 1 FROM "{tabla}" WHERE diak_nev = ? LIMIT 1', (nev,)).fetchone()
            except sqlite3.Error:
                continue
            if row:
                return True
        try:
            row = conn.execute(
                "SELECT 1 FROM felhasznalok WHERE diak_nev = ? LIMIT 1", (nev,)).fetchone()
        except sqlite3.Error:
            row = None
        return bool(row)
    finally:
        conn.close()


def _diak_validate(adat: dict, eredeti: str | None) -> tuple[dict, list[str]]:
    hibak: list[str] = []
    nev = str(adat.get("diak_nev") or "").strip()
    if not nev:
        hibak.append("A diák neve kötelező.")
    elif len(nev) > 60:
        hibak.append("A diák neve legfeljebb 60 karakter legyen.")
    aktiv = _bool(adat.get("active"), True)
    institute = str(adat.get("institute_code") or "").strip()
    username = str(adat.get("username") or "").strip()
    if aktiv and not institute:
        hibak.append("Aktív diáknál az intézménykód kötelező.")
    if aktiv and not username:
        hibak.append("Aktív diáknál a KRÉTA-felhasználónév kötelező.")
    for cimke, ertek in (("intézménykód", institute), ("felhasználónév", username)):
        if len(ertek) > 120:
            hibak.append(f"A(z) {cimke} legfeljebb 120 karakter legyen.")

    uj_jelszo = str(adat.get("password") or "")
    if uj_jelszo and len(uj_jelszo) > 200:
        hibak.append("A jelszó legfeljebb 200 karakter legyen.")
    return {
        "diak_nev": nev,
        "institute_code": institute,
        "username": username,
        "password": uj_jelszo,
        "active": aktiv,
        "scrape_messages": _bool(adat.get("scrape_messages"), True),
        "enable_rewards": _bool(adat.get("enable_rewards"), True),
    }, hibak


def diak_ment(adat: dict, eredeti: str | None = None, ki: str | None = None) -> list[str]:
    """Új diák felvétele vagy meglévő szerkesztése (config.json írás)."""
    ertek, hibak = _diak_validate(adat or {}, eredeti)
    if hibak:
        return hibak

    try:
        cfg = _config_nyers()
    except (OSError, ValueError) as exc:
        return [f"A config.json nem olvasható: {exc}"]

    students = cfg.get("STUDENTS")
    if not isinstance(students, list):
        students = []
    nevek = {_diak_nev(s) for s in students if isinstance(s, dict)}
    uj_nev = ertek["diak_nev"]

    if eredeti:
        idx = next((i for i, s in enumerate(students)
                    if isinstance(s, dict) and _diak_nev(s) == eredeti), None)
        if idx is None:
            return [f"Nincs ilyen diák: {eredeti}"]
        if uj_nev != eredeti:
            if uj_nev in nevek:
                return [f"Már létezik „{uj_nev}” nevű diák."]
            if _diak_hasznalt(eredeti):
                return [("A diák nem nevezhető át: már tartozik hozzá adat vagy fiók. "
                         "Hozz létre újat, és a régit deaktiváld.")]
        regi = dict(students[idx])
        for kulcs in ("diak_nev", "institute_code", "username", "active",
                      "scrape_messages", "enable_rewards"):
            regi[kulcs] = ertek[kulcs]
        if ertek["password"]:
            regi["password"] = ertek["password"]
        students[idx] = regi
        muvelet = f"diák módosítva: {uj_nev}" + (
            f" (átnevezve: {eredeti} → {uj_nev})" if uj_nev != eredeti else "")
        if uj_nev != eredeti:
            _orarend_szin_atnevezes(cfg, eredeti, uj_nev)
    else:
        if uj_nev in nevek:
            return [f"Már létezik „{uj_nev}” nevű diák."]
        if not ertek["password"] and ertek["active"]:
            return ["Aktív új diáknál a KRÉTA-jelszó kötelező."]
        students.append({
            "diak_nev": ertek["diak_nev"],
            "institute_code": ertek["institute_code"],
            "username": ertek["username"],
            "password": ertek["password"],
            "active": ertek["active"],
            "scrape_messages": ertek["scrape_messages"],
            "enable_rewards": ertek["enable_rewards"],
        })
        muvelet = f"diák felvéve: {uj_nev}"

    cfg["STUDENTS"] = students
    _config_mentes(cfg, muvelet, ki=ki)
    # A diák színe az app_meta `orarend_szinek` térképben él (Kaneo #181).
    if "szin" in (adat or {}):
        _szin_mentes(uj_nev, str(adat.get("szin") or "").strip(), eredeti)
    return []


def _szin_mentes(nev: str, szin: str, eredeti: str | None = None) -> None:
    """Egy diák órarend-színének mentése/törlése az app_meta térképben."""
    if szin and not re.match(r"^#[0-9a-fA-F]{6}$", szin):
        return
    try:
        szinek = json.loads(get_meta("orarend_szinek", "") or "{}")
    except (TypeError, ValueError):
        szinek = {}
    if not isinstance(szinek, dict):
        szinek = {}
    if eredeti and eredeti != nev:
        szinek.pop(eredeti, None)
    if szin:
        szinek[nev] = szin.lower()
    else:
        szinek.pop(nev, None)
    set_meta("orarend_szinek", json.dumps(szinek, ensure_ascii=False))


def diak_torol(nev: str, ki: str | None = None):
    """Diák törlése, ha nincs hozzá adat/fiók. Visszaad: (siker, üzenet)."""
    nev = str(nev or "").strip()
    if not nev:
        return False, "Hiányzó diáknév."
    if _diak_hasznalt(nev):
        return False, ("A diák nem törölhető: már tartozik hozzá adat vagy fiók. "
                       "Használd a deaktiválást.")
    try:
        cfg = _config_nyers()
    except (OSError, ValueError) as exc:
        return False, f"A config.json nem olvasható: {exc}"
    students = cfg.get("STUDENTS")
    if not isinstance(students, list):
        return False, "Nincs diáklista a configban."
    maradt = [s for s in students if not (isinstance(s, dict) and _diak_nev(s) == nev)]
    if len(maradt) == len(students):
        return False, f"Nincs ilyen diák: {nev}"
    cfg["STUDENTS"] = maradt
    _config_mentes(cfg, f"diák törölve: {nev}", ki=ki)
    _szin_mentes(nev, "")
    return True, f"„{nev}” törölve."


def _orarend_szin_atnevezes(cfg: dict, regi: str, uj: str) -> None:
    szinek = cfg.get("ORAREND_SZINEK")
    if isinstance(szinek, dict) and regi in szinek:
        szinek[uj] = szinek.pop(regi)


# ── config.json: atomikus írás, .bak, visszaállítás ─────────────────────────
def _config_nyers() -> dict:
    """A config.json nyers tartalma (a `_comment` kulcsok megőrzésével)."""
    if not os.path.exists(CONFIG_FILE):
        return {}
    with open(CONFIG_FILE, "r", encoding="utf-8-sig") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError("a gyökér nem JSON-objektum")
    return data


def _backup_nev() -> str:
    alap = f"{os.path.basename(CONFIG_FILE)}.bak-{datetime.now():%Y%m%d-%H%M%S}"
    jelolt = alap
    idx = 2
    while os.path.exists(os.path.join(DATA_DIR, jelolt)):
        jelolt = f"{alap}-{idx}"
        idx += 1
    return jelolt


def _backup_keszit() -> str | None:
    if not os.path.exists(CONFIG_FILE):
        return None
    nev = _backup_nev()
    try:
        shutil.copy2(CONFIG_FILE, os.path.join(DATA_DIR, nev))
        return nev
    except OSError as exc:
        print(f"[Beállítások] A config mentése nem sikerült: {exc}")
        return None


def sajat_backupok() -> list[str]:
    """A felület által készített .bak-ok, **mtime szerint** (legújabb elöl).

    A név lexikografikus rendezése azonos másodpercen belül rossz sorrendet ad
    (`-10` < `-2`), ezért a fájl idejét használjuk.
    """
    try:
        nevek = os.listdir(DATA_DIR)
    except OSError:
        return []
    talalt = []
    for nev in nevek:
        if not _SAJAT_BAK_RE.match(nev):
            continue
        try:
            talalt.append((os.stat(os.path.join(DATA_DIR, nev)).st_mtime, nev))
        except OSError:
            continue
    talalt.sort(reverse=True)
    return [nev for _mtime, nev in talalt]


def _backupok_takaritas(max_db: int = 5) -> None:
    for nev in sajat_backupok()[max_db:]:
        try:
            os.remove(os.path.join(DATA_DIR, nev))
        except OSError:
            pass


def _config_mentes(cfg: dict, muvelet: str, ki: str | None = None) -> None:
    szoveg = json.dumps(cfg, ensure_ascii=False, indent=2) + "\n"
    json.loads(szoveg)  # biztonsági ellenőrzés: érvényes JSON marad
    _backup_keszit()
    tmp = CONFIG_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(szoveg)
        f.flush()
        os.fsync(f.fileno())
    _atomic_csere(tmp, CONFIG_FILE)
    _backupok_takaritas()
    _audit(f"{muvelet} (config.json kiírva)", ki=ki)


def backupok() -> list[dict]:
    """A config.json biztonsági másolatai (a felület Rendszer füléhez)."""
    try:
        nevek = [n for n in os.listdir(DATA_DIR) if n.startswith("config.json.bak-")]
    except OSError:
        return []
    out = []
    for nev in nevek:
        ut = os.path.join(DATA_DIR, nev)
        try:
            stat = os.stat(ut)
        except OSError:
            continue
        out.append({
            "nev": nev,
            "meret": stat.st_size,
            "ido": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
            "sajat": bool(_SAJAT_BAK_RE.match(nev)),
            "_mtime": stat.st_mtime,
        })
    out.sort(key=lambda b: b["_mtime"], reverse=True)
    for elem in out:
        elem.pop("_mtime", None)
    return out


def backup_visszaallitas(nev: str, ki: str | None = None) -> list[str]:
    nev = str(nev or "").strip()
    if not _BAK_NEV_RE.match(nev):
        return ["Érvénytelen biztonsági másolat név."]
    ut = os.path.join(DATA_DIR, nev)
    if not os.path.isfile(ut):
        return ["Nincs ilyen biztonsági másolat."]
    try:
        with open(ut, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
    except (OSError, ValueError) as exc:
        return [f"A biztonsági másolat nem olvasható: {exc}"]
    if not isinstance(data, dict):
        return ["A biztonsági másolat nem JSON-objektum."]
    _backup_keszit()
    tmp = CONFIG_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
        f.flush()
        os.fsync(f.fileno())
    _atomic_csere(tmp, CONFIG_FILE)
    invalidate_overrides()
    _audit(f"config.json visszaállítva: {nev}", ki=ki)
    return []


def topic_nev(ertek) -> str:
    """Az ntfy-téma **neve** egységesen: a teljes URL-ből az utolsó szegmens.

    A régi konvenció szerint a `NTFY_TOPIC` lehet teljes URL is
    (`https://ntfy.sh/kreta-…`); a felület és az összehasonlítások a puszta
    témanevet használják, a kiszolgáló külön beállítás (`NTFY_URL`).
    """
    t = str(ertek or "").strip()
    if t.startswith("http://") or t.startswith("https://"):
        return t.rstrip("/").rpartition("/")[2]
    return t


def _titkok_maszkolasa(obj):
    """A `password` mezők maszkolása a .bak megtekintőhöz (más kulcs marad)."""
    if isinstance(obj, dict):
        out = {}
        for kulcs, ertek in obj.items():
            if (str(kulcs).strip().lower() == "password"
                    and isinstance(ertek, str) and ertek):
                out[kulcs] = "***"
            else:
                out[kulcs] = _titkok_maszkolasa(ertek)
        return out
    if isinstance(obj, list):
        return [_titkok_maszkolasa(x) for x in obj]
    return obj


def _megjelenit(data, titkok: bool, forras: str, ki: str | None):
    """(JSON szöveg, maszkolt) a megtekintőhöz; titkoknál auditál."""
    if titkok:
        _audit(f"config megtekintve (titkokkal): {forras}", ki=ki)
        return json.dumps(data, ensure_ascii=False, indent=2), False
    return json.dumps(_titkok_maszkolasa(data), ensure_ascii=False, indent=2), True


def backup_tartalom(nev: str, titkok: bool = False, ki: str | None = None):
    """Egy .bak tartalma a felületi megtekintőhöz.

    Alapból a KRÉTA-jelszavakat **maszkolja** (a titkok ne menjenek vissza a
    kliensre); `titkok=True` esetén a teljes tartalmat adja, és auditálja.
    Visszaad: (tartalom, hibák, maszkolt).
    """
    nev = str(nev or "").strip()
    if not _BAK_NEV_RE.match(nev):
        return "", ["Érvénytelen biztonsági másolat név."], False
    ut = os.path.join(DATA_DIR, nev)
    if not os.path.isfile(ut):
        return "", ["Nincs ilyen biztonsági másolat."], False
    try:
        with open(ut, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
    except (OSError, ValueError) as exc:
        return "", [f"A biztonsági másolat nem olvasható: {exc}"], False
    tartalom, maszkolt = _megjelenit(data, titkok, nev, ki)
    return tartalom, [], maszkolt


def config_megtekintes(titkok: bool = False, ki: str | None = None):
    """A **jelenlegi** config.json tartalma a felületi megtekintőhöz.

    Ugyanaz a szabály, mint a .bak-nál: alapból maszkolt jelszavak.
    Visszaad: (tartalom, hibák, maszkolt).
    """
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
    except (OSError, ValueError) as exc:
        return "", [f"A config.json nem olvasható: {exc}"], False
    tartalom, maszkolt = _megjelenit(data, titkok, "config.json (jelenlegi)", ki)
    return tartalom, [], maszkolt


def config_tartalom() -> str:
    """A jelenlegi config.json teljes tartalma (admin-letöltés, titkokkal)."""
    with open(CONFIG_FILE, "r", encoding="utf-8-sig") as f:
        return f.read()


def _meret(bajt: int) -> str:
    if bajt >= 1024 * 1024 * 1024:
        return f"{bajt / (1024 ** 3):.1f} GB"
    if bajt >= 1024 * 1024:
        return f"{bajt / (1024 ** 2):.1f} MB"
    if bajt >= 1024:
        return f"{bajt / 1024:.1f} KB"
    return f"{bajt} B"


def rendszer_info() -> dict:
    """Read-only üzemeltetési adatok a Rendszer fülhöz."""
    try:
        db_meret = os.path.getsize(DB_FILE)
    except OSError:
        db_meret = 0
    state = scheduler_state() or {}
    cfg = load_config()
    return {
        "verzio": get_app_version(),
        "sema": str(get_meta("schema_version", "") or kreta_db.SCHEMA_VERSION),
        "db_meret": _meret(db_meret),
        "db_meret_bajt": db_meret,
        "data_dir": os.path.abspath(DATA_DIR),
        "config_utvonal": os.path.abspath(CONFIG_FILE),
        "utolso_szinkron": state.get("last_run_finished") or "",
        "utolso_szinkron_status": state.get("last_status") or "",
        "utolso_szinkron_trigger": state.get("last_trigger") or "",
        "fiokok_aktiv": bool(((cfg.get("AUTH") or {}) if isinstance(cfg.get("AUTH"), dict) else {}).get("FIOKOK")),
        "ntfy_tema_beallitva": bool(get("NTFY.TOPIC", "")),
    }
