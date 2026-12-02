# -*- coding: utf-8 -*-
"""
Fiók-kezelő CLI (Kaneo #171) — **csak break-glass/bootstrap**.

A napi kezelés a felületen megy (Beállítások → Fiókok, admin). Ez a parancs
akkor kell, ha a felület kizáródott (pl. elfelejtett admin jelszó), vagy az
első fiókot parancssorból akarod létrehozni.

Használat:
    python tools/felhasznalo.py --lista
    python tools/felhasznalo.py --letrehoz anya --nev "Anya" --szerep admin
    python tools/felhasznalo.py --letrehoz bogi --nev "Boglárka" --szerep gyerek --diak "Reiner Boglárka Emese"
    python tools/felhasznalo.py --reset anya
    python tools/felhasznalo.py --deaktival anya

A jelszót a `--jelszo` adja meg; ha elmarad, a parancs **generál** egyet és
kiírja egyszer (a jelszó soha nem kerül a logba).
"""
import argparse
import getpass
import os
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import kreta_db  # noqa: E402
import kreta_felhasznalok as fh  # noqa: E402


def _uj_jelszo() -> str:
    return secrets.token_urlsafe(9)


def main() -> int:
    parser = argparse.ArgumentParser(description="SuliHub fiók-kezelő (break-glass)")
    parser.add_argument("--lista", action="store_true", help="fiókok listája")
    parser.add_argument("--letrehoz", metavar="FELHASZNÁLÓNÉV", help="új fiók")
    parser.add_argument("--nev", help="megjelenített név (létrehozáshoz)")
    parser.add_argument("--szerep", choices=fh.SZEREPEK, help="admin | szulo | gyerek")
    parser.add_argument("--diak", help="diák neve (gyerek-szerepnél)")
    parser.add_argument("--jelszo", help="jelszó (ha nincs: generál)")
    parser.add_argument("--reset", metavar="FELHASZNÁLÓNÉV", help="jelszó beállítása")
    parser.add_argument("--deaktival", metavar="FELHASZNÁLÓNÉV", help="fiók deaktiválása")
    args = parser.parse_args()

    kreta_db.init_db_extensions()   # a felhasznalok tábla (v8) biztosan létezzen

    if args.lista or not any([args.letrehoz, args.reset, args.deaktival]):
        for u in fh.list_users():
            print(f"{u['id']:>3}  {u['felhasznalonev']:<16} {u['nev']:<24}"
                  f" {fh.SZEREP_NEV.get(u['szerep'], u['szerep']):<6}"
                  f" {'aktív' if u['aktiv'] else 'inaktív':<8}"
                  f" diák={u.get('diak_nev') or '-'}"
                  f"  utolsó belépés={u.get('utolso_belepes') or '-'}")
        return 0

    if args.letrehoz:
        if not args.nev or not args.szerep:
            print("HIBA: a --letrehozhoz --nev és --szerep kell.")
            return 1
        jelszo = args.jelszo or _uj_jelszo()
        if not args.jelszo:
            print(f"Generált jelszó: {jelszo}")
        try:
            uid = fh.create_user(args.letrehoz, args.nev, args.szerep, jelszo,
                                 args.diak, True, letrehozta="cli")
        except ValueError as exc:
            print(f"HIBA: {exc}")
            return 1
        print(f"OK: #{uid} {args.letrehoz} létrehozva ({args.szerep}).")
        return 0

    if args.reset:
        jelszo = args.jelszo or _uj_jelszo()
        user = fh.get_by_username(args.reset)
        if not user:
            print("HIBA: nincs ilyen fiók.")
            return 1
        try:
            fh.set_password(user["id"], jelszo)
        except ValueError as exc:
            print(f"HIBA: {exc}")
            return 1
        if not args.jelszo:
            print(f"Generált jelszó: {jelszo}")
        print(f"OK: {args.reset} jelszava beállítva.")
        return 0

    if args.deaktival:
        user = fh.get_by_username(args.deaktival)
        if not user:
            print("HIBA: nincs ilyen fiók.")
            return 1
        try:
            fh.update_user(user["id"], aktiv=False)
        except ValueError as exc:
            print(f"HIBA: {exc}")
            return 1
        print(f"OK: {args.deaktival} deaktiválva.")
        return 0
    return 0


if __name__ == "__main__":
    if os.name == "nt":
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
