# -*- coding: utf-8 -*-
"""KRÉTA e-Üzenet küldés (#192) — címzett-cache, napi korlát, manuális küldés.

Csak **szülői szintű** fiók küldhet (`szulo`/`admin`); a `gyerek` szerep 403.
A címzettek gyerekenként (KRÉTA-fiókonként) cache-elődnek; a küldés előtt a
napi limitet mindig frissiben kérdezzük le. A küldés csak explicit
`megerosites: true` esetén történik, és helyi audit sor készül róla.
"""
from __future__ import annotations

import os
import sqlite3
from datetime import date, datetime, timedelta

from flask import jsonify, request
from werkzeug.exceptions import Forbidden

from kreta_api_sync import client_for
from kreta_db import get_db_connection
from kreta_felhasznalok import biztos_diak, current_user, diak_szuro
from kreta_paths import DB_FILE
from kreta_settings import load_config
from kreta_uzenet_kuldes import (
    CACHE_NAP, KATEGORIAK, KATEGORIA_BY_KOD, SZOVEG_MAX, TARGY_MAX,
    cache_info, ensure_schema, find_recipient, log_send, recipients,
    replace_recipients, sent_messages,
)
from views_common import make_bp

bp = make_bp("uzenet_kuldes")


def _szulo_ellenorzes():
    """Csak szülő/admin küldhet; gyerek 403. Nyitott módban (nincs fiók) OK."""
    user = current_user()
    if user and user.get("szerep") not in ("szulo", "admin"):
        raise Forbidden("Üzenetküldés csak szülői fiókkal lehetséges.")
    return user


def _student_for(diak: str):
    cfg = load_config() or {}
    for student in cfg.get("STUDENTS", []):
        if str(student.get("diak_nev") or "").strip() == diak:
            if student.get("active", True):
                return student
            return None
    return None


def _stale(frissitve: str) -> bool:
    if not frissitve:
        return True
    try:
        nap = datetime.strptime(str(frissitve)[:10], "%Y-%m-%d").date()
    except ValueError:
        return True
    return (date.today() - nap).days >= CACHE_NAP


def _tipus_obj(types, kod):
    for item in types:
        if isinstance(item, dict) and item.get("kod") == kod:
            return item
    return {"kod": kod}


def _frissit_cimzettek(conn, diak: str, client):
    """A gyerek saját fiókjából frissíti a címzett-cache-t; kategóriánként."""
    addressable = {
        str(item.get("kod") or "").strip()
        for item in client.fetch_addressable_types()
        if isinstance(item, dict)
    }
    types = client.fetch_addressee_types()
    endpoint_map = {
        "TANAROK": client.fetch_teachers,
        "OSZTALYFONOKOK": client.fetch_class_masters,
        "IGAZGATOSAG": client.fetch_directors,
        "ADMINISZTRATOROK": client.fetch_administrators,
    }
    darabok = {}
    for kategoria in KATEGORIAK:
        kod = kategoria["kod"]
        if kod not in addressable:
            # Ha a fiók már nem címezheti ezt a kategóriát, a régi cache törlődik.
            if addressable:
                replace_recipients(conn, diak, kod, [])
            continue
        items = endpoint_map[kod]()
        tipus = _tipus_obj(types, kategoria["tipus_kod"])
        rows = []
        for item in items:
            if not isinstance(item, dict):
                continue
            rows.append({
                "kreta_azonosito": item.get("kretaAzonosito"),
                "idp_azonosito": item.get("idpEgyediAzonosito") or "",
                "nev": item.get("nev") or "",
                "titulus": item.get("titulus") or "",
                "osztaly": item.get("osztaly") or "",
                "tipus": tipus,
            })
        darabok[kod] = replace_recipients(conn, diak, kod, rows)
    return darabok


def _korlat_valasz(client):
    data = client.fetch_message_limits()
    try:
        meg_ma = int(data.get("kuldhetoUzenetekSzamaMegMa") or 0)
    except (TypeError, ValueError):
        meg_ma = 0
    return {
        "korlatozva": bool(data.get("isKuldhetoUzenetekSzamaKorlatozvaVan")),
        "meg_ma": meg_ma,
        "egy_cimzett": bool(data.get("isCsakEgyCimzettLehet")),
    }


@bp.route("/api/uzenetek/cimzettek")
def api_uzenet_cimzettek():
    _szulo_ellenorzes()
    diak = diak_szuro(request.args.get("diak", ""))
    if not diak:
        return jsonify({"status": "error", "message": "Válassz gyermeket."}), 400
    biztos_diak(diak)
    if not os.path.exists(DB_FILE):
        return jsonify({"status": "ok", "diak": diak, "kategoriak": [],
                        "frissitve": "", "stale": True, "darab": 0})
    conn = get_db_connection()
    try:
        ensure_schema(conn)
        kategoriak, frissitve = recipients(conn, diak)
        darab, _ = cache_info(conn, diak)
    except sqlite3.Error as exc:
        return jsonify({"status": "error", "message": str(exc)}), 500
    finally:
        conn.close()
    return jsonify({
        "status": "ok",
        "diak": diak,
        "kategoriak": kategoriak,
        "frissitve": frissitve,
        "stale": _stale(frissitve),
        "darab": darab,
    })


@bp.route("/api/uzenetek/cimzettek/frissites", methods=["POST"])
def api_uzenet_cimzettek_frissites():
    _szulo_ellenorzes()
    data = request.get_json(silent=True) or {}
    diak = diak_szuro(data.get("diak"))
    if not diak:
        return jsonify({"status": "error", "message": "Válassz gyermeket."}), 400
    biztos_diak(diak)
    student = _student_for(diak)
    if student is None:
        return jsonify({"status": "error",
                        "message": "A gyermekhez nincs aktív KRÉTA-fiók."}), 404
    conn = get_db_connection()
    try:
        ensure_schema(conn)
        client = client_for(student)
        darabok = _frissit_cimzettek(conn, diak, client)
        kategoriak, frissitve = recipients(conn, diak)
    except Exception as exc:  # noqa: BLE001 — hálózat/parse/bármi
        return jsonify({"status": "error",
                        "message": f"A címzettlista frissítése nem sikerült: {exc}"}), 502
    finally:
        conn.close()
    return jsonify({
        "status": "ok",
        "diak": diak,
        "kategoriak": kategoriak,
        "frissitve": frissitve,
        "stale": False,
        "darabok": darabok,
    })


@bp.route("/api/uzenetek/korlat")
def api_uzenet_korlat():
    _szulo_ellenorzes()
    diak = diak_szuro(request.args.get("diak", ""))
    if not diak:
        return jsonify({"status": "error", "message": "Válassz gyermeket."}), 400
    biztos_diak(diak)
    student = _student_for(diak)
    if student is None:
        return jsonify({"status": "error",
                        "message": "A gyermekhez nincs aktív KRÉTA-fiók."}), 404
    try:
        korlat = _korlat_valasz(client_for(student))
    except Exception as exc:  # noqa: BLE001
        return jsonify({"status": "error",
                        "message": f"A KRÉTA üzenetkorlátja nem kérdezhető le: {exc}"}), 502
    return jsonify({"status": "ok", "diak": diak, "korlat": korlat})


@bp.route("/api/uzenetek/kuldes", methods=["POST"])
def api_uzenet_kuldes():
    user = _szulo_ellenorzes()
    data = request.get_json(silent=True) or {}
    if data.get("megerosites") is not True:
        return jsonify({"status": "error",
                        "message": "A küldéshez meg kell erősíteni a műveletet."}), 400
    diak = diak_szuro(data.get("diak"))
    if not diak:
        return jsonify({"status": "error", "message": "Válassz gyermeket."}), 400
    biztos_diak(diak)
    kategoria = str(data.get("kategoria") or "").strip().upper()
    if kategoria not in KATEGORIA_BY_KOD:
        return jsonify({"status": "error", "message": "Ismeretlen címzett-kategória."}), 400
    targy = str(data.get("targy") or "").strip()
    szoveg = str(data.get("szoveg") or "").strip()
    if not targy:
        return jsonify({"status": "error", "message": "A tárgy nem lehet üres."}), 400
    if len(targy) > TARGY_MAX:
        return jsonify({"status": "error",
                        "message": f"A tárgy legfeljebb {TARGY_MAX} karakter lehet."}), 400
    if not szoveg:
        return jsonify({"status": "error", "message": "Az üzenet nem lehet üres."}), 400
    if len(szoveg) > SZOVEG_MAX:
        return jsonify({"status": "error",
                        "message": f"Az üzenet legfeljebb {SZOVEG_MAX} karakter lehet."}), 400
    student = _student_for(diak)
    if student is None:
        return jsonify({"status": "error",
                        "message": "A gyermekhez nincs aktív KRÉTA-fiók."}), 404

    conn = get_db_connection()
    try:
        ensure_schema(conn)
        cimzett = find_recipient(conn, diak, kategoria, data.get("kreta_azonosito"))
    except sqlite3.Error as exc:
        return jsonify({"status": "error", "message": str(exc)}), 500
    finally:
        conn.close()
    if cimzett is None:
        return jsonify({"status": "error",
                        "message": "A címzett nem található; frissítsd a címzettlistát."}), 400
    if not cimzett.get("azonosito"):
        return jsonify({"status": "error",
                        "message": "A címzett azonosítója hiányos; frissítsd a címzettlistát."}), 400

    client = client_for(student)
    try:
        korlat = _korlat_valasz(client)
    except Exception as exc:  # noqa: BLE001
        return jsonify({"status": "error",
                        "message": f"A KRÉTA üzenetkorlátja nem kérdezhető le: {exc}"}), 502
    if korlat.get("korlatozva") and korlat.get("meg_ma", 0) <= 0:
        conn = get_db_connection()
        try:
            ensure_schema(conn)
            log_send(conn, diak, (user or {}).get("felhasznalonev") or "open",
                     kategoria, cimzett["kreta_azonosito"], cimzett["nev"],
                     targy, len(szoveg), "korlat",
                     "A napi KRÉTA-üzenetkorlát elfogyott.")
        finally:
            conn.close()
        return jsonify({"status": "error",
                        "message": "A KRÉTA napi üzenetkorlátja elfogyott — ma már "
                                   "nem küldhető több üzenet ezzel a fiókkal."}), 429

    payload = {
        "azonosito": cimzett["azonosito"],
        "kretaAzonosito": cimzett["kreta_azonosito"],
        "nev": cimzett["nev"],
        "tipus": cimzett["tipus"],
    }
    try:
        client.send_message(payload, targy, szoveg)
    except Exception as exc:  # noqa: BLE001
        conn = get_db_connection()
        try:
            ensure_schema(conn)
            log_send(conn, diak, (user or {}).get("felhasznalonev") or "open",
                     kategoria, cimzett["kreta_azonosito"], cimzett["nev"],
                     targy, len(szoveg), "hiba", str(exc))
        finally:
            conn.close()
        return jsonify({"status": "error",
                        "message": f"Az üzenet küldése nem sikerült: {exc}"}), 502

    conn = get_db_connection()
    try:
        ensure_schema(conn)
        log_send(conn, diak, (user or {}).get("felhasznalonev") or "open",
                 kategoria, cimzett["kreta_azonosito"], cimzett["nev"],
                 targy, len(szoveg), "ok")
    finally:
        conn.close()
    return jsonify({
        "status": "ok",
        "message": "Az üzenet elküldve.",
        "diak": diak,
        "cimzett": cimzett["nev"],
        "targy": targy,
        "korlat": korlat,
    })


@bp.route("/api/uzenetek/kuldott")
def api_uzenet_kuldott():
    _szulo_ellenorzes()
    diak = diak_szuro(request.args.get("diak", ""))
    if diak:
        biztos_diak(diak)
    if not os.path.exists(DB_FILE):
        return jsonify({"status": "ok", "rows": []})
    conn = get_db_connection()
    try:
        ensure_schema(conn)
        rows = sent_messages(conn, diak, limit=20)
    except sqlite3.Error as exc:
        return jsonify({"status": "error", "message": str(exc)}), 500
    finally:
        conn.close()
    return jsonify({"status": "ok", "rows": rows})
