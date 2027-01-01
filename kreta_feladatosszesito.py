# -*- coding: utf-8 -*-
"""Feladatösszesítő: házi feladatok és számonkérések adott időszakra.

A nyomtatható áttekintő nézet (`GET /api/feladatosszesito`) és a PDF export
(`GET /api/feladatosszesito/export_pdf`) közös adatforrása. Az időszak a
**határidő** (`hatarido`) szerint szűr; ha egy tételnél nincs érvényes
határidő, a bejegyzés dátuma (`bej_datum`) számít. Csak a `Házi feladat` és a
`Bejelentett számonkérés` típusok szerepelnek.

Gyermekenként külön szakaszba kerülnek a számonkérések és a házi feladatok,
dátum szerint rendezve, minden elérhető részlettel (tantárgy, mód, téma, cím,
leírás, tanár, dátumok, állapot, mellékletek).
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

from kreta_felhasznalok import active_students
from views_common import normalize_date

HAZI = "Házi feladat"
SZAMONKERES = "Bejelentett számonkérés"
TYPES = (HAZI, SZAMONKERES)

_HU_NAPOK = ("hétfő", "kedd", "szerda", "csütörtök", "péntek", "szombat", "vasárnap")


def current_week_bounds(today: date | None = None) -> tuple[str, str]:
    """Az aktuális hét (hétfő–vasárnap) ISO dátumai."""
    today = today or date.today()
    hetfo = today - timedelta(days=today.weekday())
    vasarnap = hetfo + timedelta(days=6)
    return hetfo.isoformat(), vasarnap.isoformat()


def parse_period(kezdo_raw, zaro_raw, today: date | None = None) -> tuple[str, str]:
    """Az időszak validálása; üres bemenetnél az aktuális hét.

    Visszaad: (kezdo_iso, zaro_iso). Hibás bemenetre ValueError (a hívó 400-at ad).
    """
    kezdo_s = str(kezdo_raw or "").strip()
    zaro_s = str(zaro_raw or "").strip()
    if not kezdo_s and not zaro_s:
        return current_week_bounds(today)
    if not kezdo_s or not zaro_s:
        raise ValueError("A kezdő és a záró dátum is szükséges.")
    try:
        kezdo = datetime.strptime(kezdo_s, "%Y-%m-%d").date()
        zaro = datetime.strptime(zaro_s, "%Y-%m-%d").date()
    except ValueError as exc:
        raise ValueError("A dátumok formátuma ÉÉÉÉ-HH-NN legyen.") from exc
    if kezdo > zaro:
        raise ValueError("A kezdő dátum nem lehet későbbi a záró dátumnál.")
    return kezdo.isoformat(), zaro.isoformat()


def hu_datum_nappal(iso: str) -> str:
    """ISO dátum -> '2026. 12. 08. (kedd)' (a PDF-hez és a nyomtatási nézethez)."""
    try:
        d = date.fromisoformat(str(iso or ""))
    except ValueError:
        return str(iso or "")
    return f"{d.year}. {d.month:02d}. {d.day:02d}. ({_HU_NAPOK[d.weekday()]})"


def _clean(value) -> str:
    text = str(value or "").strip()
    return "" if text == "-" else text


def _attachments_by_event(conn, event_ids) -> dict[int, list[dict]]:
    """`{esemeny_id: [{"nev", "utvonal"}, ...]}` — hibatűrően (régi DB-nél üres)."""
    result: dict[int, list[dict]] = {}
    ids = [int(i) for i in event_ids]
    if not ids:
        return result
    try:
        for start in range(0, len(ids), 500):
            chunk = ids[start:start + 500]
            marks = ",".join("?" for _ in chunk)
            rows = conn.execute(
                "SELECT esemeny_id, fajlnev, utvonal FROM esemeny_csatolmanyok"
                f" WHERE esemeny_id IN ({marks}) ORDER BY id", chunk).fetchall()
            for row in rows:
                nev = _clean(row[1])
                if not nev:
                    continue
                result.setdefault(int(row[0]), []).append({
                    "nev": nev,
                    "utvonal": str(row[2] or "").replace("\\", "/"),
                })
    except Exception:  # noqa: BLE001 — hiányzó melléklet-tábla ne törje el a listát
        return {}
    return result


def collect(conn, diak: str, kezdo: str, zaro: str) -> dict:
    """A megadott időszak házijai és számonkérései gyermekenként csoportosítva.

    `diak`: üres = minden (aktív config-diák + a találatban szereplő további
    nevek); egyébként csak az adott gyermek (akkor is, ha nincs bejegyzése).
    """
    diak = str(diak or "").strip()
    sql = (
        "SELECT id, diak_nev, esemeny_tipus, tantargy, bej_datum, hatarido,"
        " ertekelo, tipus, mod, tema, cim, tartalom, kesz FROM esemenyek"
        " WHERE esemeny_tipus IN (?, ?)"
    )
    params = list(TYPES)
    if diak:
        sql += " AND diak_nev = ?"
        params.append(diak)
    rows = conn.execute(sql, params).fetchall()

    items = []
    for row in rows:
        hatarido = normalize_date(row["hatarido"])
        bej_datum = normalize_date(row["bej_datum"])
        # Ha nincs érvényes határidő, a bejegyzés dátuma alapján soroljuk be.
        datum = hatarido or bej_datum
        if not datum or datum < kezdo or datum > zaro:
            continue
        items.append({
            "id": int(row["id"]),
            "diak_nev": str(row["diak_nev"] or "").strip(),
            "esemeny_tipus": str(row["esemeny_tipus"] or "").strip(),
            "tantargy": _clean(row["tantargy"]),
            "hatarido": hatarido or "",
            "bej_datum": bej_datum or "",
            "datum": datum,
            "mod": _clean(row["mod"]),
            "tema": _clean(row["tema"]),
            "cim": _clean(row["cim"]),
            "tartalom": _clean(row["tartalom"]),
            "ertekelo": _clean(row["ertekelo"]),
            "tipus": _clean(row["tipus"]),
            "kesz": int(row["kesz"] or 0),
        })

    attachments = _attachments_by_event(conn, [it["id"] for it in items])
    for it in items:
        csat = attachments.get(it["id"], [])
        it["csatolmanyok"] = csat
        it["csatolmany_db"] = len(csat)

    return _group(items, diak, kezdo, zaro)


def empty_result(diak: str, kezdo: str, zaro: str) -> dict:
    """Üres eredmény (pl. ha még nincs adatbázis) — a diák-szekciók megmaradnak."""
    return _group([], str(diak or "").strip(), kezdo, zaro)


def _group(items: list[dict], diak: str, kezdo: str, zaro: str) -> dict:
    # Gyermek-sorrend: a config aktív diákjai (config-sorrendben), majd a
    # találatban szereplő további nevek ABC-ben (pl. régi/inaktív diák adatai).
    if diak:
        nevek = [diak]
    else:
        nevek = list(active_students())
        tobbi = sorted(
            {it["diak_nev"] for it in items
             if it["diak_nev"] and it["diak_nev"] not in nevek},
            key=str.casefold,
        )
        nevek.extend(tobbi)

    gyermekek = []
    ossz = {"szamonkeres": 0, "hazi": 0, "db": 0}
    for nev in nevek:
        sajat = [it for it in items if it["diak_nev"] == nev]

        def rend(it):
            return (it["datum"], it["tantargy"].casefold(), it["id"])

        szamonkeresek = sorted(
            (it for it in sajat if it["esemeny_tipus"] == SZAMONKERES), key=rend)
        hazik = sorted(
            (it for it in sajat if it["esemeny_tipus"] == HAZI), key=rend)
        gyermekek.append({
            "diak_nev": nev,
            "szamonkeres_db": len(szamonkeresek),
            "hazi_db": len(hazik),
            "osszes_db": len(szamonkeresek) + len(hazik),
            "szamonkeresek": szamonkeresek,
            "hazik": hazik,
        })
        ossz["szamonkeres"] += len(szamonkeresek)
        ossz["hazi"] += len(hazik)
    ossz["db"] = ossz["szamonkeres"] + ossz["hazi"]
    return {
        "kezdo": kezdo,
        "zaro": zaro,
        "diak": diak,
        "gyermekek": gyermekek,
        "osszesen": ossz,
    }
