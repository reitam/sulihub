# -*- coding: utf-8 -*-
"""
Fiókok és jogosultság (Kaneo #171, séma v8).

A felhasználók a `felhasznalok` táblában élnek; a jelszó `werkzeug` scrypt
hash. A belépés **Flask-sessionnel** megy (aláírt süti), a védelmet az app
`before_request` kapuja adja. A diák-adatok elhatárolása a `diak_szuro()`
segédfüggvénnyel történik: a gyerek-szerep csak a saját `diak_nev`-ét kapja,
a szülő minden aktív diákot.

Ez a modul **nem** importálja az `app`-ot (a CLI és a tesztek is használják).
"""
from __future__ import annotations

import hashlib
import os
import re
import secrets
import sqlite3
from datetime import datetime, timezone

from werkzeug.security import check_password_hash, generate_password_hash

from kreta_db import get_db_connection
from kreta_paths import DATA_DIR
from kreta_settings import load_config

SZEREPEK = ("admin", "szulo", "gyerek")
SZEREP_NEV = {"admin": "Admin", "szulo": "Szülő", "gyerek": "Diák"}
MIN_JELSZO = 8
FELHASZNALONEV_RE = re.compile(r"^[a-zA-Z0-9._-]{3,32}$")

DDL = """
CREATE TABLE IF NOT EXISTS felhasznalok (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    felhasznalonev TEXT NOT NULL UNIQUE,
    jelszo_hash TEXT NOT NULL,
    nev TEXT NOT NULL,
    szerep TEXT NOT NULL,
    diak_nev TEXT,
    aktiv INTEGER NOT NULL DEFAULT 1,
    letrehozva TEXT,
    letrehozta TEXT,
    modositva TEXT,
    utolso_belepes TEXT
)
"""

# A diák-választó és a jogosultság alapja: a config aktív diákjai.
def fiokok_engedelyezve(cfg: dict | None = None) -> bool:
    """A fiók-alapú belépés **mesterkapcsolója** (`AUTH.FIOKOK`, alap: ki).

    Konfigból kapcsolható, újraindítás nélkül (a config minden kérésnél
    újraolvasódik): `false` esetén a fiókok megmaradnak a DB-ben, de a
    belépés nem kötelező — a #169 profilválasztó marad.

    A `cfg` átadható, ha a hívó már beolvasta (és ellenőrizte) a configot.
    """
    if cfg is None:
        cfg = load_config()
    if not isinstance(cfg, dict):
        return False
    auth = cfg.get("AUTH")
    if not isinstance(auth, dict):
        return False
    return bool(auth.get("FIOKOK"))


def active_students() -> list[str]:
    """A config.json aktív `STUDENTS` sorainak `diak_nev`-ei (sorrendben)."""
    nevek: list[str] = []
    for student in (load_config().get("STUDENTS") or []):
        if not isinstance(student, dict) or not student.get("active", True):
            continue
        nev = str(student.get("diak_nev") or "").strip()
        if nev and nev not in nevek:
            nevek.append(nev)
    return nevek


def ensure_schema(conn: sqlite3.Connection | None = None) -> None:
    """A `felhasznalok` tábla létrehozása (idempotens; a v8 migráció is ezt hívja)."""
    own = conn is None
    if own:
        conn = get_db_connection()
    try:
        conn.execute(DDL)
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_felhasznalok_szerep"
            " ON felhasznalok(szerep, aktiv)")
        conn.commit()
    finally:
        if own:
            conn.close()


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _row_to_dict(row) -> dict:
    data = dict(row)
    data["aktiv"] = bool(data.get("aktiv"))
    return data


def _normalizal(txt: str) -> str:
    return str(txt or "").strip().lower()


# ── Olvasás ──────────────────────────────────────────────────────────────────
def list_users() -> list[dict]:
    conn = get_db_connection()
    try:
        rows = conn.execute(
            "SELECT * FROM felhasznalok ORDER BY szerep, nev COLLATE NOCASE").fetchall()
        return [_row_to_dict(r) for r in rows]
    finally:
        conn.close()


def get_user(uid) -> dict | None:
    try:
        uid = int(uid)
    except (TypeError, ValueError):
        return None
    conn = get_db_connection()
    try:
        row = conn.execute("SELECT * FROM felhasznalok WHERE id = ?", (uid,)).fetchone()
        return _row_to_dict(row) if row else None
    finally:
        conn.close()


def get_by_username(felhasznalonev: str) -> dict | None:
    conn = get_db_connection()
    try:
        row = conn.execute(
            "SELECT * FROM felhasznalok WHERE felhasznalonev = ?",
            (_normalizal(felhasznalonev),)).fetchone()
        return _row_to_dict(row) if row else None
    finally:
        conn.close()


def has_active_users() -> bool:
    """Van-e aktív fiók? Ha nincs, a régi (nyitott) viselkedés él."""
    try:
        conn = get_db_connection()
    except sqlite3.Error:
        return False
    try:
        row = conn.execute(
            "SELECT 1 FROM felhasznalok WHERE aktiv = 1 LIMIT 1").fetchone()
        return row is not None
    except sqlite3.Error:
        return False
    finally:
        conn.close()


def count_active_admins() -> int:
    conn = get_db_connection()
    try:
        row = conn.execute(
            "SELECT COUNT(*) FROM felhasznalok WHERE szerep = 'admin' AND aktiv = 1"
        ).fetchone()
        return int(row[0]) if row else 0
    finally:
        conn.close()


# ── Validáció ────────────────────────────────────────────────────────────────
def validate(felhasznalonev, nev, szerep, jelszo=None, diak_nev=None, uid=None) -> list[str]:
    """A fiók mezőinek ellenőrzése; magyar hibaüzenetek listája (üres = rendben)."""
    hibak: list[str] = []
    fnev = _normalizal(felhasznalonev)
    if not FELHASZNALONEV_RE.match(fnev):
        hibak.append("A felhasználónév 3–32 karakter, betű/szám/pont/kötőjel/alsóvonás lehet.")
    nev = str(nev or "").strip()
    if not nev:
        hibak.append("A megjelenített név nem lehet üres.")
    elif len(nev) > 80:
        hibak.append("A megjelenített név legfeljebb 80 karakter.")
    if szerep not in SZEREPEK:
        hibak.append("A szerep csak „admin”, „szulo” vagy „gyerek” lehet.")
    if jelszo is not None and len(str(jelszo)) < MIN_JELSZO:
        hibak.append(f"A jelszó legalább {MIN_JELSZO} karakter legyen.")
    diak = str(diak_nev or "").strip()
    if szerep == "gyerek":
        if not diak:
            hibak.append("Diák-fióknál kötelező a diák kiválasztása.")
        elif diak not in active_students():
            hibak.append("A választott diák nincs az aktív diákok között.")
        else:
            conn = get_db_connection()
            try:
                sor = conn.execute(
                    "SELECT id, nev FROM felhasznalok WHERE szerep = 'gyerek'"
                    " AND aktiv = 1 AND diak_nev = ? AND id != ?",
                    (diak, int(uid) if uid else -1)).fetchone()
            finally:
                conn.close()
            if sor:
                hibak.append(f"Ehhez a diához már van aktív fiók ({sor['nev']}).")
    megl = get_by_username(fnev) if fnev else None
    if megl and (uid is None or int(megl["id"]) != int(uid)):
        hibak.append("Ez a felhasználónév már foglalt.")
    return hibak


# ── Írás ─────────────────────────────────────────────────────────────────────
def create_user(felhasznalonev: str, nev: str, szerep: str, jelszo: str,
                diak_nev: str | None = None, aktiv: bool = True,
                letrehozta: str | None = None) -> int:
    hibak = validate(felhasznalonev, nev, szerep, jelszo=jelszo, diak_nev=diak_nev)
    if hibak:
        raise ValueError(" ".join(hibak))
    conn = get_db_connection()
    try:
        cur = conn.execute(
            "INSERT INTO felhasznalok (felhasznalonev, jelszo_hash, nev, szerep,"
            " diak_nev, aktiv, letrehozva, letrehozta, modositva)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (_normalizal(felhasznalonev), generate_password_hash(str(jelszo)),
             str(nev).strip(), szerep,
             str(diak_nev).strip() if szerep == "gyerek" and diak_nev else None,
             1 if aktiv else 0, _now(), letrehozta or None, _now()))
        conn.commit()
        return int(cur.lastrowid)
    finally:
        conn.close()


def update_user(uid: int, *, nev=None, felhasznalonev=None, szerep=None,
                diak_nev=None, aktiv=None) -> None:
    jelenlegi = get_user(uid)
    if not jelenlegi:
        raise ValueError("Nincs ilyen fiók.")
    uj_nev = str(nev).strip() if nev is not None else jelenlegi["nev"]
    uj_fnev = _normalizal(felhasznalonev) if felhasznalonev is not None else jelenlegi["felhasznalonev"]
    uj_szerep = szerep if szerep is not None else jelenlegi["szerep"]
    uj_diak = str(diak_nev).strip() if diak_nev is not None else (jelenlegi.get("diak_nev") or "")
    uj_aktiv = bool(aktiv) if aktiv is not None else jelenlegi["aktiv"]
    if uj_szerep != "gyerek":
        uj_diak = ""
    hibak = validate(uj_fnev, uj_nev, uj_szerep, diak_nev=uj_diak, uid=uid)
    # Lockout-védelem: az utolsó aktív admin nem deaktiválható / nem minősíthető le.
    if (jelenlegi["szerep"] == "admin" and jelenlegi["aktiv"]
            and (not uj_aktiv or uj_szerep != "admin") and count_active_admins() <= 1):
        hibak.append("Az utolsó aktív admin nem deaktiválható és nem válthat szerepet.")
    if hibak:
        raise ValueError(" ".join(hibak))
    conn = get_db_connection()
    try:
        conn.execute(
            "UPDATE felhasznalok SET nev = ?, felhasznalonev = ?, szerep = ?,"
            " diak_nev = ?, aktiv = ?, modositva = ? WHERE id = ?",
            (uj_nev, uj_fnev, uj_szerep, uj_diak or None, 1 if uj_aktiv else 0,
             _now(), int(uid)))
        conn.commit()
    finally:
        conn.close()


def set_password(uid: int, uj_jelszo: str) -> None:
    if len(str(uj_jelszo or "")) < MIN_JELSZO:
        raise ValueError(f"A jelszó legalább {MIN_JELSZO} karakter legyen.")
    if not get_user(uid):
        raise ValueError("Nincs ilyen fiók.")
    conn = get_db_connection()
    try:
        conn.execute("UPDATE felhasznalok SET jelszo_hash = ?, modositva = ? WHERE id = ?",
                     (generate_password_hash(str(uj_jelszo)), _now(), int(uid)))
        conn.commit()
    finally:
        conn.close()


def touch_login(uid: int) -> None:
    conn = get_db_connection()
    try:
        conn.execute("UPDATE felhasznalok SET utolso_belepes = ? WHERE id = ?",
                     (_now(), int(uid)))
        conn.commit()
    finally:
        conn.close()


def check_login(felhasznalonev: str, jelszo: str) -> dict | None:
    """Belépés ellenőrzése: aktív fiók + helyes jelszó → a fiók dictje."""
    user = get_by_username(felhasznalonev)
    if not user or not user["aktiv"]:
        return None
    if not check_password_hash(user["jelszo_hash"], str(jelszo or "")):
        return None
    touch_login(user["id"])
    user["utolso_belepes"] = _now()
    return user


# ── Session ──────────────────────────────────────────────────────────────────
def pw_fingerprint(jelszo_hash: str) -> str:
    """A jelszó-hash rövid ujjlenyomata: jelszóváltásnál a régi sessionök kihalnak."""
    return hashlib.sha256(str(jelszo_hash or "").encode("utf-8")).hexdigest()[:12]


def current_user():
    """A belépett felhasználó (aktív, érvényes session), vagy None."""
    from flask import session  # helyben, hogy a CLI ne húzza be a Flask kontextust
    uid = session.get("uid")
    if not uid:
        return None
    user = get_user(uid)
    if not user or not user["aktiv"]:
        session.clear()
        return None
    if session.get("pwv") != pw_fingerprint(user["jelszo_hash"]):
        session.clear()   # közben jelszót váltottak (másik eszköz)
        return None
    return user


def login_session(user: dict) -> None:
    from flask import session
    session.clear()
    session.permanent = True
    session["uid"] = int(user["id"])
    session["pwv"] = pw_fingerprint(user["jelszo_hash"])


def logout_session() -> None:
    from flask import session
    session.clear()


# ── Jogosultság a diák-adatokhoz ─────────────────────────────────────────────
def engedelyezett_diak(diak) -> bool:
    """Igaz, ha a belépett fiók láthatja az adott diákot (auth nélkül mindig igaz)."""
    user = current_user()
    if not user:
        return True
    return str(diak or "").strip() in allowed_students(user)


def biztos_diak(diak) -> str:
    """403, ha a diák nem engedett (sor-alapú végpontokhoz: esemény, üzenet, …).

    Az **üres** diák általános (nem gyerekhez kötött) bejegyzést jelent — engedett;
    a gyerek-szerepet a hívó kényszeríti a saját nevére.
    """
    from werkzeug.exceptions import Forbidden
    diak = str(diak or "").strip()
    if not diak:
        return ""
    if not engedelyezett_diak(diak):
        raise Forbidden("Nincs jogosultság ehhez a gyerekhez.")
    return diak


def allowed_students(user) -> list[str]:
    """A felhasználó által látható diákok: admin/szülő → minden aktív, gyerek → a sajátja."""
    if not user:
        return active_students()
    if user.get("szerep") != "gyerek":
        return active_students()
    nev = str(user.get("diak_nev") or "").strip()
    return [nev] if nev else []


def diak_szuro(requested, user=None) -> str:
    """A kért diák-szűrő **szerveroldali** ellenőrzése (Kaneo #171).

    - nincs belépés (auth kikapcsolva): a kért érték (a régi viselkedés);
    - üres kérés: gyereknél a saját diák (nem az „összes”!), szülőnél/adminnál „”;
    - tiltott diák: `werkzeug.exceptions.Forbidden` (403).
    """
    from werkzeug.exceptions import Forbidden

    nev = str(requested or "").strip()
    if user is None:
        user = current_user()
    if not user:
        return nev
    engedett = allowed_students(user)
    if user.get("szerep") == "gyerek":
        if not engedett:
            raise Forbidden("A fiókhoz nincs diák rendelve.")
        if not nev:
            return engedett[0]
    if nev and nev not in engedett:
        raise Forbidden("Nincs jogosultság ehhez a gyerekhez.")
    return nev


# ── Session-kulcs ────────────────────────────────────────────────────────────
def secret_key() -> str:
    """Az aláírt süti kulcsa; a data köteten tárolva (újraindítás után is él)."""
    utvonal = os.path.join(str(DATA_DIR or "."), "secret_key")
    try:
        with open(utvonal, "r", encoding="utf-8") as handle:
            kulcs = handle.read().strip()
        if len(kulcs) >= 32:
            return kulcs
    except OSError:
        pass
    kulcs = secrets.token_hex(32)
    try:
        with open(utvonal, "w", encoding="utf-8") as handle:
            handle.write(kulcs)
        try:
            os.chmod(utvonal, 0o600)
        except OSError:
            pass
    except OSError:
        pass   # írás nélkül a session újraindításkor érvényét veszti
    return kulcs
