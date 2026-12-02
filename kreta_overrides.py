# -*- coding: utf-8 -*-
"""
Felületi beállítás-felülírások olvasása (Kaneo #172).

Szándékosan **nem importálja a `kreta_db`-t**: a szinkron futtatója
(`kreta_playwright.py`) is használja, ott viszont az importkori
séma-inicializálás mellékhatását el kell kerülni. Az `app_meta` sort
közvetlen, csak olvasó sqlite-kapcsolattal olvassa.
"""
from __future__ import annotations

import json
import os
import sqlite3

from kreta_paths import DB_FILE

OVERRIDES_META = "beallitas_overrides"

_cache = {"loaded": False, "data": {}}


def invalidate_overrides() -> None:
    """A memória-cache eldobása (írás után hívjuk)."""
    _cache["loaded"] = False
    _cache["data"] = {}


def get_overrides() -> dict:
    """A felületi felülírások (`kulcs.altkulcs` → érték). Hiba → üres dict."""
    if _cache["loaded"]:
        return dict(_cache["data"])
    data = {}
    if os.path.exists(DB_FILE):
        try:
            conn = sqlite3.connect(DB_FILE)
            try:
                row = conn.execute(
                    "SELECT value FROM app_meta WHERE key = ?", (OVERRIDES_META,)
                ).fetchone()
            finally:
                conn.close()
        except sqlite3.Error:
            row = None
        if row and row[0]:
            try:
                parsed = json.loads(row[0])
            except (TypeError, ValueError):
                parsed = None
            if isinstance(parsed, dict):
                data = {str(k): v for k, v in parsed.items() if v is not None}
    _cache["loaded"] = True
    _cache["data"] = data
    return dict(data)


def apply_overrides(cfg, overrides: dict | None = None):
    """A `config` mély másolatában érvényesíti a `kulcs.altkulcs` felülírásokat."""
    if not isinstance(cfg, dict):
        return cfg
    if overrides is None:
        overrides = get_overrides()
    if not overrides:
        return cfg
    result = json.loads(json.dumps(cfg))
    for path, value in overrides.items():
        parts = [p for p in str(path).split(".") if p]
        if not parts:
            continue
        node = result
        for part in parts[:-1]:
            if not isinstance(node.get(part), dict):
                node[part] = {}
            node = node[part]
        node[parts[-1]] = value
    return result
