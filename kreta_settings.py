# -*- coding: utf-8 -*-
"""
Beállítások (KRÉ-14 #94): config.json, verzió, órarend-színek.

Az `app.py`-ból kiemelve, viselkedésváltozás nélkül. A `config.json` a data
köteten él; hiányzó/hibás fájl esetén üres dict (az app elindul, az ütemező
kikapcsol). **Nem importálhatja az `app`-ot.**
"""
import json
import os
import re

from kreta_db import get_meta
from kreta_overrides import (  # noqa: F401 — a régi hívásoknak újra-exportáljuk
    OVERRIDES_META, apply_overrides, get_overrides, invalidate_overrides,
)
from kreta_paths import CONFIG_FILE, VERSION_FILE


def get_app_version():
    """A deploy által a data kötetre írt verzió (version.txt), pl. 'v1.1.1'."""
    try:
        with open(VERSION_FILE, "r", encoding="utf-8-sig") as f:
            version = f.read().strip()
        return version or "dev"
    except OSError:
        return "dev"


def load_config():
    if os.path.exists(CONFIG_FILE):
        # utf-8-sig: a Windows Notepad/PowerShell által írt BOM-ot is kezeli,
        # különben egy BOM-os config.json-tól nem indulna el az alkalmazás.
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
        except ValueError as e:
            print(f"[Konfiguráció hiba] A {CONFIG_FILE} nem érvényes JSON: {e}")
            return {}
    else:
        return {}
    # A felületi beállítások (app_meta) felülírják a config.json alapértékeit
    # (Kaneo #172). A config.json ettől még emberi szemmel is olvasható marad.
    return apply_overrides(data)


class ConfigError(RuntimeError):
    """A meglévő config.json olvashatatlan vagy érvénytelen (fail-closed auth)."""


def load_config_strict():
    """A config betöltése **hibát dobva**, ha az meglévő, de nem olvasható/érvénytelen.

    Az auth guard ezt használja: egy hibás config ne kapcsolja ki csendben a
    védelmet, hanem 503-at adjon a védett végpontokon (#137). A **hiányzó**
    config (első indítás, auth nincs beállítva) továbbra is üres dict — ilyenkor
    az auth kikapcsolt.
    """
    if not os.path.exists(CONFIG_FILE):
        return {}
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
    except (OSError, ValueError) as exc:
        raise ConfigError(f"a konfiguráció nem olvasható: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError("a konfiguráció gyökere JSON-objektum kell legyen")
    return apply_overrides(data)


# ── Órarend-színek (Kaneo #56) ────────────────────────────────────────────
_HEX_SZIN = re.compile(r"^#[0-9a-fA-F]{6}$")


def _orarend_szinek() -> dict:
    """A diák→szín térkép: config alap, app_meta felülírással; csak érvényes hex."""
    colors = {}
    cfg = (load_config() or {}).get("ORAREND_SZINEK") or {}
    if isinstance(cfg, dict):
        for name, value in cfg.items():
            if isinstance(value, str) and _HEX_SZIN.match(value.strip()):
                colors[str(name)] = value.strip()
    raw = get_meta("orarend_szinek", "")
    if raw:
        try:
            db_colors = json.loads(raw)
            if isinstance(db_colors, dict):
                for name, value in db_colors.items():
                    if isinstance(value, str) and _HEX_SZIN.match(value.strip()):
                        colors[str(name)] = value.strip()
        except (TypeError, ValueError):
            pass
    return colors
