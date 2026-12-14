# -*- coding: utf-8 -*-
"""KRÉTA e-Üzenet küldés (#192) — címzett-cache, napi korlát, manuális küldés.

Csak **szülői szintű** fiók küldhet (`szulo`/`admin`); a `gyerek` szerep 403.
A címzettek gyerekenként (KRÉTA-fiókonként) cache-elődnek; a küldés előtt a
napi limitet mindig frissiben kérdezzük le. A küldés csak explicit
`megerosites: true` esetén történik, és helyi audit sor készül róla.
"""
from __future__ import annotations

import os
import re
import sqlite3
from datetime import date, datetime, timedelta
from urllib.parse import quote

from flask import Response, jsonify, request
from werkzeug.exceptions import Forbidden

import kreta_api
import kreta_uzenetek_kuldott
from kreta_api import safe_fajlnev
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

# Első verzió: egy csatolmány, max. 10 MB, a KRÉTA által kezelt dokumentumtípusok.
CSATOLMANY_MAX = 10 * 1024 * 1024
CSATOLMANY_KIEGESZITESEK = {
    "pdf", "jpg", "jpeg", "png", "gif", "webp", "bmp",
    "doc", "docx", "odt", "rtf", "xls", "xlsx", "ods",
    "ppt", "pptx", "odp", "txt", "zip",
}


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


def _client_for(student):
    """A küldéshez/limithez használt kliens: **soha ne indítson új belépést**.

    A live app a tokenfájlból dolgozik; ha a refresh token lejárt, a teljes
    jelszavas belépés új „bejelentkezés” e-mailt küldene. Ezért üres jelszóval
    példányosítjuk: ha a token nem frissíthető, inkább hibát ad, minthogy
    e-mailt generáljon. A tokenfájlt a sync (a valódi jelszóval) frissíti.
    """
    safe = dict(student)
    safe["password"] = ""
    return kreta_api.KretaApiClient(safe)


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
    client = _client_for(student)
    try:
        ensure_schema(conn)
        darabok = _frissit_cimzettek(conn, diak, client)
        kategoriak, frissitve = recipients(conn, diak)
    except Exception as exc:  # noqa: BLE001 — hálózat/parse/bármi
        return jsonify({"status": "error",
                        "message": f"A címzettlista frissítése nem sikerült: {exc}"}), 502
    finally:
        client.close()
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
    client = _client_for(student)
    try:
        korlat = _korlat_valasz(client)
    except Exception as exc:  # noqa: BLE001
        return jsonify({"status": "error",
                        "message": f"A KRÉTA üzenetkorlátja nem kérdezhető le: {exc}"}), 502
    finally:
        client.close()
    return jsonify({"status": "ok", "diak": diak, "korlat": korlat})


@bp.route("/api/uzenetek/csatolmany", methods=["POST"])
def api_uzenet_csatolmany():
    """Egy csatolmány feltöltése a KRÉTA ideiglenes fájlszolgáltatásába.

    A böngésző multiparttal küldi (`diak` + `fajl`); a szerver a kiválasztott
    gyerek tokenjével feltölti, és visszaadja a küldéshez szükséges
    `{fajl_nev, utvonal, ideiglenes_id}` hármast. A temp fájl nem üzenet.
    """
    _szulo_ellenorzes()
    diak = diak_szuro(request.form.get("diak"))
    if not diak:
        return jsonify({"status": "error", "message": "Válassz gyermeket."}), 400
    biztos_diak(diak)
    student = _student_for(diak)
    if student is None:
        return jsonify({"status": "error",
                        "message": "A gyermekhez nincs aktív KRÉTA-fiók."}), 404
    fajl = request.files.get("fajl")
    if fajl is None or not fajl.filename:
        return jsonify({"status": "error", "message": "Nincs kiválasztott fájl."}), 400
    fajlnev = safe_fajlnev(fajl.filename)
    kiterjesztes = fajlnev.rsplit(".", 1)[-1].lower() if "." in fajlnev else ""
    if kiterjesztes not in CSATOLMANY_KIEGESZITESEK:
        return jsonify({"status": "error",
                        "message": f"Nem támogatott fájltípus: .{kiterjesztes or '?'}."}), 400
    content = fajl.read()
    if not content:
        return jsonify({"status": "error", "message": "A fájl üres."}), 400
    if len(content) > CSATOLMANY_MAX:
        return jsonify({"status": "error",
                        "message": "A csatolmány legfeljebb 10 MB lehet."}), 400
    client = _client_for(student)
    try:
        meta = client.upload_message_attachment(
            fajlnev, content, fajl.mimetype or "application/octet-stream")
    except Exception as exc:  # noqa: BLE001
        return jsonify({"status": "error",
                        "message": f"A csatolmány feltöltése nem sikerült: {exc}"}), 502
    finally:
        client.close()
    return jsonify({"status": "ok", "diak": diak, "csatolmany": meta})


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

    csatolmany = None
    raw_csat = data.get("csatolmany")
    if raw_csat:
        if not isinstance(raw_csat, dict):
            return jsonify({"status": "error",
                            "message": "A csatolmány adatai hibásak."}), 400
        fajl_nev = str(raw_csat.get("fajl_nev") or "").strip()
        utvonal = str(raw_csat.get("utvonal") or "").strip()
        temp_id = str(raw_csat.get("ideiglenes_id") or "").strip()
        if not fajl_nev or not utvonal or not temp_id:
            return jsonify({"status": "error",
                            "message": "A csatolmány adatai hiányosak; töltsd fel újra."}), 400
        if (not re.match(r"^[0-9A-Za-z._/-]{1,120}$", utvonal)
                or ".." in utvonal):
            return jsonify({"status": "error",
                            "message": "A csatolmány útvonala érvénytelen."}), 400
        if not re.match(r"^[0-9a-fA-F-]{36}$", temp_id):
            return jsonify({"status": "error",
                            "message": "A csatolmány azonosítója érvénytelen."}), 400
        csatolmany = {
            "fajl_nev": safe_fajlnev(fajl_nev)[:120],
            "utvonal": utvonal[:120],
            "ideiglenes_id": temp_id,
        }

    student = _student_for(diak)
    if student is None:
        return jsonify({"status": "error",
                        "message": "A gyermekhez nincs aktív KRÉTA-fiók."}), 404

    # Címzettek: az új felület `cimzettek` listát küld (kategóriánként), a régi
    # kliens egyetlen `kreta_azonosito`-t; mindkettőt ugyanígy validáljuk.
    raw_cimzettek = data.get("cimzettek")
    if raw_cimzettek is None:
        raw_cimzettek = [{"kategoria": kategoria,
                          "kreta_azonosito": data.get("kreta_azonosito")}]
    if not isinstance(raw_cimzettek, list) or not raw_cimzettek:
        return jsonify({"status": "error",
                        "message": "Válassz legalább egy címzettet."}), 400
    if len(raw_cimzettek) > 20:
        return jsonify({"status": "error",
                        "message": "Egyszerre legfeljebb 20 címzettnek küldhető üzenet."}), 400

    conn = get_db_connection()
    try:
        ensure_schema(conn)
        cimzettek = []
        latott = set()
        for item in raw_cimzettek:
            if not isinstance(item, dict):
                return jsonify({"status": "error",
                                "message": "A címzett adatai hibásak."}), 400
            item_kategoria = str(item.get("kategoria") or kategoria).strip().upper()
            if item_kategoria not in KATEGORIA_BY_KOD:
                return jsonify({"status": "error",
                                "message": "Ismeretlen címzett-kategória."}), 400
            cimzett = find_recipient(conn, diak, item_kategoria,
                                     item.get("kreta_azonosito"))
            if cimzett is None:
                return jsonify({"status": "error",
                                "message": "A címzett nem található; frissítsd a címzettlistát."}), 400
            kulcs = (item_kategoria, cimzett["kreta_azonosito"])
            if kulcs in latott:
                continue
            latott.add(kulcs)
            cimzett["kategoria"] = item_kategoria
            cimzettek.append(cimzett)
    except sqlite3.Error as exc:
        return jsonify({"status": "error", "message": str(exc)}), 500
    finally:
        conn.close()
    if not cimzettek:
        return jsonify({"status": "error",
                        "message": "Válassz legalább egy címzettet."}), 400

    client = _client_for(student)
    try:
        try:
            korlat = _korlat_valasz(client)
        except Exception as exc:  # noqa: BLE001
            return jsonify({"status": "error",
                            "message": f"A KRÉTA üzenetkorlátja nem kérdezhető le: {exc}"}), 502
        # Az audit egy sorba írja a címzetteket (a szöveget nem tárolja).
        audit_kategoria = (cimzettek[0]["kategoria"]
                           if len({c["kategoria"] for c in cimzettek}) == 1
                           else "VEGYES")
        audit_kreta_id = cimzettek[0]["kreta_azonosito"]
        audit_nev = ", ".join(c["nev"] for c in cimzettek)

        if korlat.get("egy_cimzett") and len(cimzettek) > 1:
            return jsonify({"status": "error",
                            "message": "A KRÉTA beállítása szerint ennél a gyermeknél "
                                       "egy üzenetben csak egy címzett lehet."}), 400
        if korlat.get("korlatozva") and korlat.get("meg_ma", 0) <= 0:
            conn = get_db_connection()
            try:
                ensure_schema(conn)
                log_send(conn, diak, (user or {}).get("felhasznalonev") or "open",
                         audit_kategoria, audit_kreta_id, audit_nev,
                         targy, len(szoveg), "korlat",
                         "A napi KRÉTA-üzenetkorlát elfogyott.",
                         csatolmany_db=1 if csatolmany else 0)
            finally:
                conn.close()
            return jsonify({"status": "error",
                            "message": "A KRÉTA napi üzenetkorlátja elfogyott — ma már "
                                       "nem küldhető több üzenet ezzel a fiókkal."}), 429

        payload = [
            {
                # A Filc kliens új címzettnél 0-t küld; a KRÉTA a kretaAzonosito+tipus
                # alapján azonosítja a tanárt.
                "azonosito": 0,
                "kretaAzonosito": c["kreta_azonosito"],
                "nev": c["nev"],
                "tipus": c["tipus"],
            }
            for c in cimzettek
        ]
        try:
            client.send_message(payload, targy, szoveg,
                                attachments=[csatolmany] if csatolmany else None)
        except Exception as exc:  # noqa: BLE001
            conn = get_db_connection()
            try:
                ensure_schema(conn)
                log_send(conn, diak, (user or {}).get("felhasznalonev") or "open",
                         audit_kategoria, audit_kreta_id, audit_nev,
                         targy, len(szoveg), "hiba", str(exc),
                         csatolmany_db=1 if csatolmany else 0)
            finally:
                conn.close()
            return jsonify({"status": "error",
                            "message": f"Az üzenet küldése nem sikerült: {exc}"}), 502

        conn = get_db_connection()
        try:
            ensure_schema(conn)
            log_send(conn, diak, (user or {}).get("felhasznalonev") or "open",
                     audit_kategoria, audit_kreta_id, audit_nev,
                     targy, len(szoveg), "ok",
                     csatolmany_db=1 if csatolmany else 0)
        finally:
            conn.close()
        return jsonify({
            "status": "ok",
            "message": "Az üzenet elküldve.",
            "diak": diak,
            "cimzett": audit_nev,
            "cimzettek": [c["nev"] for c in cimzettek],
            "targy": targy,
            "csatolmany": bool(csatolmany),
            "korlat": korlat,
        })
    finally:
        client.close()


@bp.route("/api/uzenetek/elkuldott/csatolmany")
def api_uzenet_kuldott_csatolmany():
    """Egy elküldött üzenet csatolmányának letöltése (#197).

    A fájl nem kerül a helyi data kötetre: a KRÉTA-ból a tokenes klienssel
    streameljük. Csak olyan csatolmány-ID fogadható el, amely egy helyi
    elküldött sorhoz tartozik (nem lehet tetszőleges KRÉTA-ID-t kérni).
    """
    _szulo_ellenorzes()
    diak = diak_szuro(request.args.get("diak", ""))
    if not diak:
        return jsonify({"status": "error", "message": "Válassz gyermeket."}), 400
    biztos_diak(diak)
    try:
        att_id = int(request.args.get("id", ""))
    except (TypeError, ValueError):
        return jsonify({"status": "error", "message": "Hibás csatolmány-azonosító."}), 400
    conn = get_db_connection()
    try:
        kreta_uzenetek_kuldott.ensure_schema(conn)
        row = conn.execute(
            "SELECT csatolmany_nev FROM uzenetek_kuldott"
            " WHERE diak_nev = ? AND csatolmany_id = ?",
            (diak, str(att_id))).fetchone()
    except sqlite3.Error as exc:
        return jsonify({"status": "error", "message": str(exc)}), 500
    finally:
        conn.close()
    if row is None:
        return jsonify({"status": "error",
                        "message": "A csatolmány nem található."}), 404
    student = _student_for(diak)
    if student is None:
        return jsonify({"status": "error",
                        "message": "A gyermekhez nincs aktív KRÉTA-fiók."}), 404
    client = _client_for(student)
    try:
        tartalom, content_type = client.download_attachment(att_id)
    except Exception as exc:  # noqa: BLE001
        return jsonify({"status": "error",
                        "message": f"A csatolmány letöltése nem sikerült: {exc}"}), 502
    finally:
        client.close()
    fajlnev = safe_fajlnev(str(row["csatolmany_nev"] or f"csatolmany_{att_id}"))
    ctype = content_type or "application/octet-stream"
    inline = ctype.startswith(("application/pdf", "image/"))
    return Response(
        tartalom,
        mimetype=ctype,
        headers={
            "Content-Disposition": (
                f"{'inline' if inline else 'attachment'}; "
                f"filename*=UTF-8''{quote(fajlnev)}"),
            "Cache-Control": "private, max-age=0",
        })


@bp.route("/api/uzenetek/elkuldott")
def api_uzenetek_elkuldott():
    """A KRÉTA Elküldött mappa helyi másolata (#197) — csak szülő/admin."""
    _szulo_ellenorzes()
    diak = diak_szuro(request.args.get("diak", ""))
    if diak:
        biztos_diak(diak)
    include_deleted = (request.args.get("torolt") or "").lower() in ("1", "true", "igen")
    try:
        limit = int(request.args.get("limit", 500))
    except (TypeError, ValueError):
        limit = 500
    limit = max(1, min(limit, 2000))
    if not os.path.exists(DB_FILE):
        return jsonify({"status": "ok", "diak": diak, "rows": []})
    conn = get_db_connection()
    try:
        kreta_uzenetek_kuldott.ensure_schema(conn)
        rows = kreta_uzenetek_kuldott.sent_rows(
            conn, diak or None, include_deleted=include_deleted, limit=limit)
    except sqlite3.Error as exc:
        return jsonify({"status": "error", "message": str(exc)}), 500
    finally:
        conn.close()
    return jsonify({"status": "ok", "diak": diak, "rows": rows})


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
