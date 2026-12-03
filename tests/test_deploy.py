# -*- coding: utf-8 -*-
"""
Deploy-konzisztencia: a Docker képben legyen minden, ami kell.

Egy 2026-11-02-i éles hiba miatt készült: a `Dockerfile` csak az `app.py`-t és a
`kreta_playwright.py`-t másolta be, ezért a v1.6.0 új moduljai (`kreta_api.py`
stb.) hiányoztak a képből → `ModuleNotFoundError: No module named 'kreta_api'`,
és minden szinkron azonnal `error` lett. A `requests` sem volt a
`requirements.txt`-ben (a Playwright nem hozza magával).

A teszt statikusan ellenőrzi:
1. a Dockerfile minden gyökér `*.py` modult bemásol (explicit lista vagy `*.py` glob);
2. a `requirements.txt` (alap) és a `requirements-playwright.txt` (opcionális
   böngészős fallback) lefedi a gyökér modulok harmadik féltől származó importjait;
3. a `.dockerignore` nem zárja ki a szükséges fájlokat, a `config.json` viszont nem
   kerülhet a képbe;
4. a Dockerfile-ből a böngészős (Playwright/Chromium) réteg kikerült, a compose
   egyetlen (API-s) image-t épít.
"""
import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_hibak = []


def ok(condition, message):
    print(("  OK   " if condition else "  HIBA ") + message)
    if not condition:
        _hibak.append(message)


dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
requirements = (ROOT / "requirements.txt").read_text(encoding="utf-8").lower()
requirements_pw = (ROOT / "requirements-playwright.txt").read_text(encoding="utf-8").lower()
compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
dockerignore = (ROOT / ".dockerignore").read_text(encoding="utf-8")

root_modules = sorted(path.stem for path in ROOT.glob("*.py"))
print("gyökér modulok:", ", ".join(root_modules))

print("\n1) Dockerfile: minden gyökér modul bekerül a képbe")
copy_lines = [line.strip() for line in dockerfile.splitlines()
              if line.strip().upper().startswith("COPY ")]
copy_text = " ".join(copy_lines)
ok(bool(copy_lines), f"van COPY utasítás ({len(copy_lines)})")
glob_copy = re.search(r"COPY\s+\*\.py\b", copy_text) is not None
missing = []
for module in root_modules:
    explicit = re.search(rf"COPY[^\n]*\b{re.escape(module)}\.py\b", dockerfile) is not None
    if not (explicit or glob_copy):
        missing.append(module)
ok(not missing, f"minden modul bemásolva (hiányzó: {missing or 'nincs'})")
ok(glob_copy or len(copy_lines) >= 3, "a kódmásolás külön lépésben történik")
ok("import app" in dockerfile,
   "az építéskori füstteszt a teljes modulgráfot importálja (import app)")

print("\n2) requirements.txt: a harmadik féltől származó importok lefedve")
imports = set()
for path in ROOT.glob("*.py"):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            imports.add(node.module.split(".")[0])
stdlib = set(sys.stdlib_module_names)
local = set(root_modules)
third_party = sorted(imports - stdlib - local - {"__future__"})
print("   harmadik féltől:", ", ".join(third_party))
# csomagnév → a requirements-ben szereplő név (ékezet/kötőjel nélkül)
aliases = {
    "flask": "flask",
    "playwright": "playwright",
    "reportlab": "reportlab",
    "waitress": "waitress",
    "requests": "requests",
    "openpyxl": "openpyxl",
    "werkzeug": "flask",   # a Flask része, külön nem kell a requirements-be
}
def _req_packages(text):
    """A requirements-szöveg csomagnevei (kommentek és `-r` sorok nélkül)."""
    names = set()
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        name = re.split(r"[<>=!~\[]", line, maxsplit=1)[0].strip().lower()
        if name:
            names.add(name)
    return names


declared = requirements + "\n" + requirements_pw
not_declared = [name for name in third_party
                if aliases.get(name, name).lower() not in declared]
ok(not not_declared, f"minden import a requirements-ekben (hiányzó: {not_declared or 'nincs'})")
ok("requests" in requirements, "a requests (kreta_api HTTP) benne van")
ok("playwright" not in _req_packages(requirements),
   "a playwright nincs az alap requirements-ben (a szinkron böngésző nélkül fut)")
ok("playwright" in requirements_pw and "-r requirements.txt" in requirements_pw,
   "a playwright a külön requirements-playwright.txt-ben van (csak az UI-tesztekhez)")
ok("AS playwright" not in dockerfile and "playwright install" not in dockerfile,
   "a Dockerfile-ből a Chromium/playwright réteg kikerült (Kaneo #64)")
ok("kreta_shadow" not in dockerfile, "az árnyék-modul nincs a füsttesztben (törölve)")
ok(re.search(r"COPY\s+requirements-playwright\.txt", dockerfile) is None,
   "a böngészős requirements nem kerül a képbe (csak a fejlesztői UI-tesztekhez)")
ok("image: kreta-app:runtime" in compose and "target:" not in compose,
   "a compose egyetlen (API-s) image-t épít")

print("\n3) .dockerignore: a szükséges fájlok nem esnek ki, a titkok nem mennek be")
ignored = {line.strip().rstrip("/") for line in dockerignore.splitlines()
           if line.strip() and not line.strip().startswith("#")}
ok(not (set(f"{module}.py" for module in root_modules) & ignored),
   "egyik gyökér modult sem zárja ki a .dockerignore")
ok("config.json" in ignored, "a config.json (jelszavak) ki van zárva a képből")
ok("config.json" not in re.sub(r"#.*", "", dockerfile),
   "a Dockerfile nem másolja be a config.json-t")
ok("tests" in ignored, "a tesztek nem kerülnek a képbe")
ok("docs" in ignored, "a docs/ (dokumentáció) nem kerül a képbe")
ok("data" in ignored, "a data/ (futásidejű adatok) nem kerül a képbe")
ok("api_tokens.json" in ignored, "az api_tokens.json (tokenek) ki van zárva a képből")
ok({".opencode", "poc", "tools"} <= ignored,
   "a fejlesztői mappák (.opencode, poc, tools) ki vannak zárva a képből")

print("\n3a) compose: az NTFY env-ek csak pass-through (nincs beépített default)")
for kulcs in ("NTFY_TOPIC", "NTFY_URL", "NTFY_NOTIFY_NEW", "NTFY_INCLUDE_NAMES",
              "NTFY_ERROR_TOPIC"):
    ok(bool(re.search(rf"^\s*-\s*{kulcs}\s*$", compose, re.M)),
       f"{kulcs} pass-through a compose-ban")
ok(not re.search(r"NTFY_NOTIFY_SUCCESS", compose),
   "a régi NTFY_NOTIFY_SUCCESS nincs a compose-ban (Kaneo #185)")
ok(not re.search(r"NTFY_URL=\$\{NTFY_URL", compose),
   "a compose nem ad beépített NTFY_URL defaultot (Kaneo #172)")
ok(not re.search(r"NTFY_INCLUDE_NAMES=\$\{NTFY_INCLUDE_NAMES", compose),
   "a compose nem ad beépített NTFY_INCLUDE_NAMES defaultot")

print("\n3b) deploy.ps1: csak a futásidejű fájlok mennek fel")
deploy_path = ROOT / "deploy.ps1"
if not deploy_path.exists():
    print("  (deploy.ps1 nincs a repóban — privát üzemeltetési repó; az ellenőrzés kimarad)")
else:
    deploy_src = deploy_path.read_text(encoding="utf-8", errors="replace")
    ok('"api_tokens.json"' in deploy_src or "api_tokens.json" in deploy_src,
       "a deploy kizárja az api_tokens.json-t")
    ok('"OSSZEFOGLALO-*.md"' in deploy_src, "a deploy kizárja az összefoglaló markdownokat")
    ok('"docs"' in deploy_src and "REMOTE_DIR_PLACEHOLDER/docs" in deploy_src,
       "a docs/ mappa nem kerül a szerverre, és a szerveroldali tisztítás eltávolítja")
    ok('"data"' in deploy_src, "a deploy kizárja a data/ (futásidejű adatok) mappát")
    ok('"$SourceDir\\static\\csatolmanyok"' in deploy_src,
       "a csatolmányok kizárása abszolút úttal történik (robocopy /XD)")
    ok("REMOTE_DIR_PLACEHOLDER/tools" in deploy_src
       and "REMOTE_DIR_PLACEHOLDER/poc" in deploy_src,
       "a szerveroldali tisztítás eltávolítja a fejlesztői mappákat")

print("\nKÉSZ" if not _hibak else f"\nKÉSZ — {len(_hibak)} HIBA")
sys.exit(1 if _hibak else 0)
