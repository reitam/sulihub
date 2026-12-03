# -*- coding: utf-8 -*-
"""
Órarendváltozás-figyelés (Kaneo #132).

A KRÉTA szinkron a diák órarendjét teljes cserével menti (a most lekért
ablakban). A csere **előtt** összehasonlítjuk a meglévő és az új sorokat, és
csak a valódi változásokat rögzítjük:

- teremcsere,
- tanárcsere,
- helyettesítés (`HelyettesTanarNeve`),
- elmaradó óra (`Allapot = Elmaradt` vagy a KRÉTA `UresOra` típusa).

A tantárgy/téma változása szándékosan nem számít. A rögzítés naponta
legfeljebb egy bejegyzést tart fenn óránként és változástípusonként
(flapping-szűrés): ha a nap folyamán visszaáll az eredeti érték, a bejegyzés
törlődik; ha tovább változik, a bejegyzés frissül. Az esti digest egyetlen
összevont sort mutat a napi változásokról.

A modul szándékosan független a Flask-től és a Playwrighttól, így közvetlenül
tesztelhető.
"""
from __future__ import annotations

import sqlite3
from datetime import date, datetime

import kreta_tanev

# A tábla neve és a változástípusok (a digest és a tesztek is ezekre építenek).
TABLA = "orarend_valtozas"
TEREM = "terem"
TANAR = "tanar"
HELYETTESITES = "helyettesites"
ELMARAD = "elmarad"
TIPUSOK = (TEREM, TANAR, HELYETTESITES, ELMARAD)


def ensure_schema(conn: sqlite3.Connection) -> None:
    """Az `orarend` új oszlopai + a változás-tábla létrehozása (idempotens).

    A migráció (séma v11) és a szinkron mentője is ezt hívja, így a tábla akkor
    is létrejön, ha a DB-t a régi `kreta_playwright.init_db()` készítette.
    """
    oszlopok = {row[1] for row in conn.execute("PRAGMA table_info(orarend)").fetchall()}
    if oszlopok:
        for nev, ddl in (
            ("kreta_id", "TEXT"),
            ("allapot", "TEXT"),
            ("helyettes", "TEXT"),
            ("ora_szam", "INTEGER"),
        ):
            if nev not in oszlopok:
                conn.execute(f"ALTER TABLE orarend ADD COLUMN {nev} {ddl}")
    conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {TABLA} (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            diak_nev TEXT NOT NULL,
            tanev TEXT NOT NULL DEFAULT '',
            rogzites_nap TEXT NOT NULL,
            nap TEXT NOT NULL,
            ora_sorszam INTEGER DEFAULT 0,
            tantargy TEXT DEFAULT '',
            kulcs TEXT NOT NULL,
            valtozas_tipus TEXT NOT NULL,
            regi_ertek TEXT DEFAULT '',
            uj_ertek TEXT DEFAULT '',
            letrehozva TEXT NOT NULL
        )
        """
    )
    conn.execute(
        f"CREATE UNIQUE INDEX IF NOT EXISTS idx_{TABLA}_egyedi "
        f"ON {TABLA}(diak_nev, rogzites_nap, kulcs, valtozas_tipus)"
    )
    conn.execute(
        f"CREATE INDEX IF NOT EXISTS idx_{TABLA}_diak "
        f"ON {TABLA}(diak_nev, rogzites_nap)"
    )
    conn.commit()


def _get(row, key, default=""):
    if row is None:
        return default
    if isinstance(row, dict):
        return row.get(key, default)
    try:
        return row[key]
    except (KeyError, IndexError, TypeError):
        return default


def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, dict):
        return str(value.get("Nev") or value.get("Leiras") or "").strip()
    return str(value).strip()


def _start(row) -> str:
    return _text(_get(row, "kezdo_idopont") or _get(row, "start") or _get(row, "Kezdet"))


def _day(row) -> str:
    return _start(row)[:10]


def _uid(row) -> str:
    return _text(_get(row, "kreta_id") or _get(row, "Uid"))


def _tantargy(row) -> str:
    return _text(_get(row, "tantargy") or _get(row, "title"))


def _alt_kulcs(row) -> str:
    """Stabil tartalék kulcs a KRÉTA `Uid` előtti (régi) sorokhoz."""
    subject = " ".join(_tantargy(row).split()).casefold()
    return f"{_start(row)[:16]}|{subject}"


def _kulcs(row) -> str:
    return _uid(row) or _alt_kulcs(row)


def _ora(row) -> int:
    nyers = (_get(row, "oraszam") or _get(row, "ora_szam")
             or _get(row, "Oraszam") or 0)
    try:
        return int(nyers)
    except (TypeError, ValueError):
        return 0


def _tanar(row) -> str:
    return _text(_get(row, "tanar") or _get(row, "tanarNev") or _get(row, "Tanar"))


def _terem(row) -> str:
    return _text(_get(row, "terem") or _get(row, "teremNev") or _get(row, "Terem"))


def _helyettes(row) -> str:
    return _text(_get(row, "helyettes") or _get(row, "HelyettesTanarNeve"))


def _allapot(row) -> str:
    return _text(_get(row, "allapot") or _get(row, "Allapot"))


def _elmarad(row) -> bool:
    if _allapot(row).casefold() == "elmaradt":
        return True
    return _text(_get(row, "tipus") or _get(row, "Tipus")).casefold() == "uresora"


def _tanora(row) -> bool:
    """Csak az időponttal rendelkező tanórák érdekesek (az egész napos nem)."""
    return len(_start(row)) >= 16


def _is_consultation(row) -> bool:
    return "fogadóóra" in _tantargy(row).casefold()


def _tanev(row) -> str:
    nap = _day(row)
    return kreta_tanev.tanev_of(nap) if nap else ""


def _fetch_dicts(conn: sqlite3.Connection, sql: str, params: tuple) -> list[dict]:
    cur = conn.execute(sql, params)
    oszlopok = [d[0] for d in cur.description]
    return [dict(zip(oszlopok, sor)) for sor in cur.fetchall()]


def _match(old_rows: list[dict], matched: set[int], new_row: dict) -> int | None:
    """A meglévő sor megkeresése: elsődlegesen `Uid`, utána tartalék kulcs."""
    uid = _uid(new_row)
    if uid:
        for i, orow in enumerate(old_rows):
            if i not in matched and _uid(orow) == uid:
                return i
    alt = _alt_kulcs(new_row)
    for i, orow in enumerate(old_rows):
        if i in matched:
            continue
        if _alt_kulcs(orow) == alt:
            return i
    return None


def _store(conn: sqlite3.Connection, diak_nev: str, rogzites_nap: str,
           row: dict, tipus: str, o_ertek: str, uj_ertek: str,
           letrehozva: str) -> str:
    """Egy változás rögzítése a napi flapping-szűréssel.

    - nincs mai bejegyzés és tényleg változott -> beszúrás;
    - van mai bejegyzés, és az új érték az eredeti -> törlés (visszaállt);
    - van mai bejegyzés, de tovább változott -> frissítés (egy sor marad).
    """
    if o_ertek == uj_ertek:
        return ""
    kulcs = _kulcs(row)
    if not kulcs:
        return ""
    mai = conn.execute(
        f"SELECT id, regi_ertek, uj_ertek FROM {TABLA}"
        " WHERE diak_nev = ? AND rogzites_nap = ? AND kulcs = ?"
        " AND valtozas_tipus = ?",
        (diak_nev, rogzites_nap, kulcs, tipus),
    ).fetchone()
    if mai:
        if uj_ertek == _text(mai[1]):
            conn.execute(f"DELETE FROM {TABLA} WHERE id = ?", (mai[0],))
            return "torolt"
        if uj_ertek != _text(mai[2]):
            conn.execute(
                f"UPDATE {TABLA} SET uj_ertek = ?, letrehozva = ? WHERE id = ?",
                (uj_ertek, letrehozva, mai[0]),
            )
            return "frissitett"
        return ""
    conn.execute(
        f"INSERT INTO {TABLA}"
        " (diak_nev, tanev, rogzites_nap, nap, ora_sorszam, tantargy, kulcs,"
        "  valtozas_tipus, regi_ertek, uj_ertek, letrehozva)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            diak_nev,
            _tanev(row),
            rogzites_nap,
            _day(row),
            _ora(row),
            _tantargy(row),
            kulcs,
            tipus,
            o_ertek,
            uj_ertek,
            letrehozva,
        ),
    )
    return "uj"


def diff_and_store(conn: sqlite3.Connection, diak_nev: str,
                   old_rows, new_rows, now: datetime | None = None) -> list[str]:
    """A teljes csere előtti diff; a változások rögzítése (nem commitol).

    `old_rows`: a DB-ben most lévő sorok (a cserélendő ablakban).
    `new_rows`: a mentésre váró, normalizált sorok.
    Visszaad: az **ebben a futásban** történt műveletek (`uj`/`frissitett`/
    `torolt`) listáját — a naplózáshoz és a tesztekhez.
    """
    now = now or datetime.now()
    letrehozva = now.strftime("%Y-%m-%d %H:%M:%S")
    rogzites_nap = letrehozva[:10]
    mai_nap = now.date().isoformat()
    # Csak a mai és jövőbeli órák változása érdekes (a múltbeli sorok
    # javítgatása nem termel digest-riasztást).
    old = [r for r in (old_rows or [])
           if _tanora(r) and not _is_consultation(r) and _day(r) >= mai_nap]
    new = [r for r in (new_rows or [])
           if _tanora(r) and not _is_consultation(r) and _day(r) >= mai_nap]
    matched: set[int] = set()
    new_napok = {_day(r) for r in new}
    akciok: list[str] = []

    def store(row, tipus, o_ertek, uj_ertek):
        akcio = _store(conn, diak_nev, rogzites_nap, row, tipus, o_ertek,
                       uj_ertek, letrehozva)
        if akcio:
            akciok.append(akcio)

    for nr in new:
        oi = _match(old, matched, nr)
        if oi is None:
            # Új óra, vagy egy korábban elmaradásként rögzített óra visszatért.
            kulcs = _kulcs(nr)
            if kulcs:
                torolt = conn.execute(
                    f"DELETE FROM {TABLA} WHERE diak_nev = ? AND rogzites_nap = ?"
                    " AND kulcs = ? AND valtozas_tipus = ?",
                    (diak_nev, rogzites_nap, kulcs, ELMARAD),
                ).rowcount
                if torolt:
                    akciok.append("torolt")
            continue
        matched.add(oi)
        orow = old[oi]

        # Terem: csak akkor jelzünk, ha az új terem ismert (üres válasz ne zajongjon).
        ot, nt = _terem(orow), _terem(nr)
        if nt and ot != nt:
            store(nr, TEREM, ot, nt)

        # Tanár / helyettesítés: ha van helyettes, az a lényeg (nem a tanár mező).
        oh, nh = _helyettes(orow), _helyettes(nr)
        if oh or nh:
            if oh != nh:
                store(nr, HELYETTESITES, oh, nh)
        else:
            ota, nta = _tanar(orow), _tanar(nr)
            if nta and ota != nta:
                store(nr, TANAR, ota, nta)

        # Elmaradás (a "Nem_naplozott" / "Naplozott" átmenet nem változás).
        oe, ne = _elmarad(orow), _elmarad(nr)
        if oe != ne:
            store(nr, ELMARAD, "1" if oe else "0", "1" if ne else "0")

    # Egészében eltűnt óra: csak a migráció utáni (Uid-dal rendelkező) soroknál
    # jelzünk, és csak ha az adott napon más órák megjöttek (nem egy egész nap
    # kimaradása). Így a régi, Uid nélküli sorok nem keltenek téves riasztást.
    for i, orow in enumerate(old):
        if i in matched or not _uid(orow) or _elmarad(orow):
            continue
        if _day(orow) not in new_napok:
            continue
        store(orow, ELMARAD, "0", "1")

    return akciok


def collect_changes(conn: sqlite3.Connection, diak_nev: str,
                    kezdo: date | str, vege: date | str) -> list[dict]:
    """A `[kezdo, vege]` napokon **rögzített** változások (digesthez)."""
    return _fetch_dicts(
        conn,
        f"SELECT * FROM {TABLA}"
        " WHERE diak_nev = ? AND rogzites_nap BETWEEN ? AND ?"
        " ORDER BY nap, ora_sorszam, valtozas_tipus, id",
        (diak_nev, str(kezdo)[:10], str(vege)[:10]),
    )


def collect_changes_since(conn: sqlite3.Connection, diak_nev: str,
                          since) -> list[dict]:
    """A `since` óta rögzített változások (szinkron-push deltához)."""
    stamp = str(since or "")[:19].replace("T", " ")
    if not stamp:
        return []
    return _fetch_dicts(
        conn,
        f"SELECT * FROM {TABLA}"
        " WHERE diak_nev = ? AND letrehozva >= ?"
        " ORDER BY nap, ora_sorszam, valtozas_tipus, id",
        (diak_nev, stamp),
    )


def format_line(changes: list[dict]) -> str:
    """A napi változások **egyetlen** összevont digest-sora."""
    if not changes:
        return ""
    resz: list[str] = []
    for c in changes[:3]:
        nap = kreta_tanev.parse_date(c.get("nap"))
        cim = f"{nap.month:02d}. {nap.day:02d}." if nap else _text(c.get("nap"))
        ora = 0
        try:
            ora = int(c.get("ora_sorszam") or 0)
        except (TypeError, ValueError):
            ora = 0
        if ora:
            cim += f" {ora}. óra"
        tantargy = _text(c.get("tantargy"))
        if tantargy:
            cim += f" {tantargy}"
        tipus = _text(c.get("valtozas_tipus"))
        regi = _text(c.get("regi_ertek"))
        uj = _text(c.get("uj_ertek"))
        if tipus == TEREM:
            resz.append(f"{cim}: terem {regi or '–'} → {uj}")
        elif tipus == TANAR:
            resz.append(f"{cim}: tanár {regi or '–'} → {uj}")
        elif tipus == HELYETTESITES:
            if uj:
                resz.append(f"{cim}: helyettesítés {uj}"
                            + (f" ({regi} helyett)" if regi else ""))
            else:
                resz.append(f"{cim}: helyettesítés vége ({regi})")
        elif tipus == ELMARAD:
            resz.append(f"{cim}: elmarad" if uj == "1"
                        else f"{cim}: elmaradás visszavonva")
    if len(changes) > 3:
        resz.append(f"+{len(changes) - 3} további")
    sor = f"{len(changes)} órarend-változás: " + "; ".join(resz)
    return sor if len(sor) <= 400 else sor[:399].rstrip() + "…"
