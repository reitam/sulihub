# -*- coding: utf-8 -*-
"""
Admin beállítások (Kaneo #172): a config.json napi beállításai a felületen.

Az oldal és az API-k a #171 szerep-kapuja alatt élnek (`ADMIN_UTAK`): csak
admin érheti el, és kikapcsolt fiók-módban 404. A tényleges logika és a
validáció a `kreta_beallitasok.py`-ban van; ez a modul csak a HTTP-réteg.
"""
import os

import kreta_beallitasok
import kreta_digest
import kreta_felhasznalok
from flask import g, jsonify, render_template, request, Response
from kreta_db import get_meta
from kreta_settings import get_app_version, load_config
from views_common import make_bp

bp = make_bp("beallitasok")


def _ki() -> str:
    """Az audit-sorhoz: a belépett admin felhasználóneve."""
    user = g.get("felhasznalo") or {}
    return str(user.get("felhasznalonev") or "")


def _digest_settings() -> dict:
    cfg = (load_config() or {}).get("DIGEST") or {}
    meta = get_meta(kreta_digest.DIGEST_SETTINGS_META, "") or ""
    return kreta_digest.load_settings(cfg, meta)


@bp.get("/beallitasok")
def beallitasok_page():
    """Admin beállítások oldal (a tartalmat JS tölti be)."""
    return render_template(
        "beallitasok.html",
        app_version=get_app_version(),
        diakok=kreta_felhasznalok.active_students(),
        szerepek=kreta_felhasznalok.SZEREP_NEV,
        idozona=os.environ.get("TZ", "Europe/Budapest"),
    )


def _ntfy_info() -> dict:
    """A globális ntfy **tényleges** értékei (env-only; a felület csak megjeleníti)."""
    return {
        "topic": kreta_beallitasok.topic_nev(kreta_beallitasok.get("NTFY.TOPIC", "")),
        "url": kreta_beallitasok.get("NTFY.URL", "https://ntfy.sh"),
        "notify_new": bool(kreta_beallitasok.get("NTFY.NOTIFY_NEW", True)),
        "include_names": bool(kreta_beallitasok.get("NTFY.INCLUDE_NAMES", False)),
        "error_topic": kreta_beallitasok.topic_nev(os.environ.get("NTFY_ERROR_TOPIC", "")),
    }


@bp.get("/api/beallitasok")
def api_beallitasok_get():
    return jsonify({
        "status": "ok",
        "ertekek": kreta_beallitasok.get_ertekek(),
        "diakok": kreta_beallitasok.diakok_lista(),
        "rendszer": kreta_beallitasok.rendszer_info(),
        "backupok": kreta_beallitasok.backupok(),
        "digest": _digest_settings(),
        "ntfy": _ntfy_info(),
    })


@bp.put("/api/beallitasok")
def api_beallitasok_put():
    data = request.get_json(silent=True) or {}
    hibak, figyelmeztetesek = kreta_beallitasok.mentes(
        data.get("ertekek") or {}, data.get("torles") or [], ki=_ki())
    if hibak:
        return jsonify({"status": "error", "errors": hibak}), 400
    return jsonify({
        "status": "ok",
        "ertekek": kreta_beallitasok.get_ertekek(),
        "figyelmeztetesek": figyelmeztetesek,
    })


@bp.post("/api/beallitasok/overrides/torles")
def api_overrides_torles():
    """Minden felületi felülírás törlése (vissza a config.json értékeire)."""
    darab = kreta_beallitasok.felulirasok_torlese(ki=_ki())
    return jsonify({"status": "ok", "torolt": darab,
                    "ertekek": kreta_beallitasok.get_ertekek()})


@bp.post("/api/beallitasok/diakok")
def api_diak_hozzaad():
    hibak = kreta_beallitasok.diak_ment(request.get_json(silent=True) or {}, ki=_ki())
    if hibak:
        return jsonify({"status": "error", "errors": hibak}), 400
    return jsonify({"status": "ok", "diakok": kreta_beallitasok.diakok_lista()})


@bp.put("/api/beallitasok/diakok/<nev>")
def api_diak_modosit(nev):
    hibak = kreta_beallitasok.diak_ment(request.get_json(silent=True) or {}, eredeti=nev,
                                        ki=_ki())
    if hibak:
        return jsonify({"status": "error", "errors": hibak}), 400
    return jsonify({"status": "ok", "diakok": kreta_beallitasok.diakok_lista()})


@bp.delete("/api/beallitasok/diakok/<nev>")
def api_diak_torol(nev):
    siker, uzenet = kreta_beallitasok.diak_torol(nev, ki=_ki())
    if not siker:
        return jsonify({"status": "error", "error": uzenet}), 400
    return jsonify({"status": "ok", "message": uzenet,
                    "diakok": kreta_beallitasok.diakok_lista()})


@bp.get("/api/beallitasok/config")
def api_config_letoltes():
    """A config.json letöltése (break-glass; a KRÉTA-jelszavakat is tartalmazza)."""
    tartalom = kreta_beallitasok.config_tartalom()
    return Response(
        tartalom,
        mimetype="application/json",
        headers={"Content-Disposition": 'attachment; filename="config.json"'},
    )


@bp.get("/api/beallitasok/config/tartalom")
def api_config_tartalom():
    """A jelenlegi config.json tartalma (alapból maszkolt jelszavakkal)."""
    titkok = request.args.get("titkok") == "1"
    tartalom, hibak, maszkolt = kreta_beallitasok.config_megtekintes(
        titkok=titkok, ki=_ki())
    if hibak:
        return jsonify({"status": "error", "errors": hibak}), 400
    return jsonify({"status": "ok", "nev": "config.json (jelenlegi)",
                    "tartalom": tartalom, "maszkolt": maszkolt})


@bp.get("/api/beallitasok/backup/<nev>")
def api_backup_megtekintes(nev):
    """Egy .bak tartalma (alapból maszkolt jelszavakkal; ?titkok=1 = teljes)."""
    titkok = request.args.get("titkok") == "1"
    tartalom, hibak, maszkolt = kreta_beallitasok.backup_tartalom(
        nev, titkok=titkok, ki=_ki())
    if hibak:
        return jsonify({"status": "error", "errors": hibak}), 400
    return jsonify({"status": "ok", "nev": nev, "tartalom": tartalom,
                    "maszkolt": maszkolt})


@bp.post("/api/beallitasok/backup/<nev>/visszaallitas")
def api_backup_visszaallitas(nev):
    hibak = kreta_beallitasok.backup_visszaallitas(nev, ki=_ki())
    if hibak:
        return jsonify({"status": "error", "errors": hibak}), 400
    return jsonify({"status": "ok", "backupok": kreta_beallitasok.backupok()})
