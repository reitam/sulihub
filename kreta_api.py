# -*- coding: utf-8 -*-
"""
KRÉTA mobil API kliens (termelési modul).

A POC-ban (`spike/kreta-mobile-api`) bizonyított böngésző nélküli login és a
mobil v3 / eAdmin végpontok termelési változata. Nem használ Playwrightot, és
nem függ a `poc/` könyvtártól.

A modul két réteget ad:
- `KretaApiClient`: hitelesítés, tokenfrissítés, végpontok nyers adatokkal;
- normalizáló függvények: a KRÉTA válaszokból a meglévő DB-sémáknak megfelelő
  sorok (hianyzasok, igazolasok, esemenyek, uzenetek).

Titok (jelszó/token) soha nem kerül naplóba.

Forrásmegjelölés: a böngésző nélküli login-flow a hun0r/e-kreta-hun0r-2.0
projekt (`src/kreta/idp/login.py`, MIT, Copyright (c) 2025 hun0r) alapján
újraírva; a mobil v3 `apiKey` fejléc a blazsmaster/kreta.js (MIT,
Copyright (c) 2023 blazsmaster) mintáját követi. Részletek:
`THIRD_PARTY_NOTICES.md`.
"""
from __future__ import annotations

import html as html_lib
import json
import os
import re
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterator
from urllib.parse import parse_qs, urljoin, urlparse
from zoneinfo import ZoneInfo

import requests

IDP = "https://idp.e-kreta.hu"
CLIENT_ID = "kreta-ellenorzo-student-mobile-ios"
CODE_VERIFIER = "DSpuqj_HhDX4wzQIbtn8lr8NLE5wEi1iVLMtMK0jY6c"
REDIRECT_URI = "https://mobil.e-kreta.hu/ellenorzo-student/prod/oauthredirect"

LOGIN_RETURN_URL = (
    "/connect/authorize/callback?prompt=login&nonce=wylCrqT4oN6PPgQn2yQB0euKei9nJeZ6_ffJ-VpSKZU"
    "&response_type=code&code_challenge_method=S256"
    "&scope=openid%20email%20offline_access%20kreta-ellenorzo-webapi.public"
    "%20kreta-eugyintezes-webapi.public%20kreta-fileservice-webapi.public"
    "%20kreta-mobile-global-webapi.public%20kreta-dkt-webapi.public"
    "%20kreta-ier-webapi.public"
    "&code_challenge=HByZRRnPGb-Ko_wTI7ibIba1HQ6lor0ws4bcgReuYSQ"
    "&redirect_uri=https%3A%2F%2Fmobil.e-kreta.hu%2Fellenorzo-student%2Fprod%2Foauthredirect"
    "&client_id=kreta-ellenorzo-student-mobile-ios"
    "&state=kreten_student_mobile&suppressed_prompt=login"
)

LOGIN_PAGE_URL = (
    "https://idp.e-kreta.hu/Account/Login?ReturnUrl="
    "%2Fconnect%2Fauthorize%2Fcallback%3Fprompt%3Dlogin"
    "%26nonce%3DwylCrqT4oN6PPgQn2yQB0euKei9nJeZ6_ffJ-VpSKZU"
    "%26response_type%3Dcode%26code_challenge_method%3DS256"
    "%26scope%3Dopenid%2520email%2520offline_access"
    "%2520kreta-ellenorzo-webapi.public%2520kreta-eugyintezes-webapi.public"
    "%2520kreta-fileservice-webapi.public%2520kreta-mobile-global-webapi.public"
    "%2520kreta-dkt-webapi.public%2520kreta-ier-webapi.public"
    "%26code_challenge%3DHByZRRnPGb-Ko_wTI7ibIba1HQ6lor0ws4bcgReuYSQ"
    "%26redirect_uri%3Dhttps%253A%252F%252Fmobil.e-kreta.hu"
    "%252Fellenorzo-student%252Fprod%252Foauthredirect"
    "%26client_id%3Dkreta-ellenorzo-student-mobile-ios"
    "%26state%3Dkreten_student_mobile%26suppressed_prompt%3Dlogin"
)

CALLBACK_URL = (
    f"{IDP}/connect/authorize/callback?prompt=login"
    "&nonce=wylCrqT4oN6PPgQn2yQB0euKei9nJeZ6_ffJ-VpSKZU"
    "&response_type=code&code_challenge_method=S256"
    "&scope=openid%20email%20offline_access%20kreta-ellenorzo-webapi.public"
    "%20kreta-eugyintezes-webapi.public%20kreta-fileservice-webapi.public"
    "%20kreta-mobile-global-webapi.public%20kreta-dkt-webapi.public"
    "%20kreta-ier-webapi.public"
    "&code_challenge=HByZRRnPGb-Ko_wTI7ibIba1HQ6lor0ws4bcgReuYSQ"
    "&redirect_uri=https%3A%2F%2Fmobil.e-kreta.hu%2Fellenorzo-student%2Fprod%2Foauthredirect"
    "&client_id=kreta-ellenorzo-student-mobile-ios"
    "&state=kreten_student_mobile&suppressed_prompt=login"
)
LOGIN_POST_URL = f"{IDP}/account/login"
TOKEN_URL = f"{IDP}/connect/token"

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
MOBILE_UA = "hu.ekreta.tanulo/1.0.5/Android/0/0"
# A KRÉTA mobil API nyilvános klienskulcsa (a blazsmaster/kreta.js mintája),
# nem felhasználói titok; a diákok tokenjei a data köteten, az api_tokens.json-ban vannak.
API_KEY = "21ff6c25-d1da-4a68-a811-c881a6057463"
EADMIN_BASE = "https://eugyintezes.e-kreta.hu/api/v1"

LOCAL_TZ = ZoneInfo("Europe/Budapest")
CHUNK_DAYS = 20  # a KRÉTA max. 3 hét / 1 hónap; 20 nap biztonságos

# Csatolmány-letöltés felső korlátja (a KRÉTA fájlok jellemzően < 5 MB).
MAX_ATTACHMENT_BYTES = 25 * 1024 * 1024
_FAJLNEV_TILTOTT = '<>:"/\\|?*'

# ── Token-tár (munkamenet-gyorsítás, 2026-11-01) ────────────────────────────
# A KRÉTA minden ÚJ belépésről e-mailt küld („Új bejelentkezésről értesítés").
# A Playwright-os megoldásnál ezt a perzisztens böngészőprofil kerülte el; az
# API-nál a refresh tokent tároljuk a data köteten, így egy szinkron sem lép be
# újra, amíg a refresh token él (a hozzáférési token 30 percenként frissül).
from kreta_paths import DATA_DIR as _DATA_DIR

TOKEN_STORE_FILE = (os.environ.get("KRETA_API_TOKEN_FILE")
                    or os.path.join(_DATA_DIR, "api_tokens.json"))

_LOG_HOOK = None


def set_log_hook(func) -> None:
    """Naplózó hook (a scraper `log()`-ját állítja be); önálló használatnál néma."""
    global _LOG_HOOK
    _LOG_HOOK = func


def _log(message: str) -> None:
    if not _LOG_HOOK:
        return
    try:
        _LOG_HOOK(message)
    except Exception:  # noqa: BLE001 — a naplózás ne borítsa a futást
        pass


def _token_key(student: dict) -> str:
    return f"{_text(student.get('institute_code'))}:{_text(student.get('username'))}"


def load_stored_token(student: dict, path: str | None = None) -> ApiToken | None:
    """A korábbi futásból eltárolt token (ha van és olvasható)."""
    store_path = TOKEN_STORE_FILE if path is None else path
    if not store_path:
        return None
    try:
        with open(store_path, "r", encoding="utf-8-sig") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    entry = (data or {}).get(_token_key(student))
    if not isinstance(entry, dict) or not entry.get("access_token"):
        return None
    return ApiToken(
        access_token=_text(entry.get("access_token")),
        refresh_token=_text(entry.get("refresh_token")),
        institute_code=_text(entry.get("institute_code"))
        or _text(student.get("institute_code")),
        expires_at=float(entry.get("expires_at") or 0),
        token_type=_text(entry.get("token_type")) or "Bearer",
    )


def save_stored_token(student: dict, token: ApiToken, path: str | None = None) -> None:
    """A token mentése (atomikusan, 600-as jogosultsággal, ahol lehet)."""
    store_path = TOKEN_STORE_FILE if path is None else path
    if not store_path or token is None:
        return
    try:
        try:
            with open(store_path, "r", encoding="utf-8-sig") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        data[_token_key(student)] = {
            "access_token": token.access_token,
            "refresh_token": token.refresh_token,
            "institute_code": token.institute_code,
            "expires_at": token.expires_at,
            "token_type": token.token_type,
            "saved_at": datetime.now(LOCAL_TZ).isoformat(timespec="seconds"),
        }
        directory = os.path.dirname(os.path.abspath(store_path))
        if directory:
            os.makedirs(directory, exist_ok=True)
        tmp_path = f"{store_path}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=1)
        try:
            os.chmod(tmp_path, 0o600)
        except OSError:
            pass  # Windows: a jogosultság a könyvtárén múlik
        os.replace(tmp_path, store_path)
    except OSError as exc:
        _log(f"    [API] a token mentése nem sikerült: {exc}")

_RVT_RE = re.compile(r'name="__RequestVerificationToken"[^>]*value="([^"]+)"')
_RVT_RE_ALT = re.compile(r'value="([^"]+)"[^>]*name="__RequestVerificationToken"')


class KretaApiError(RuntimeError):
    """Az API-kliens hibáinak közös őse."""


class KretaAuthError(KretaApiError):
    """Sikertelen belépés vagy tokenfrissítés."""


class KretaNetworkError(KretaApiError):
    """Hálózati hiba (timeout, kapcsolat)."""


class KretaResponseError(KretaApiError):
    """Nem 200-as válasz vagy értelmezhetetlen JSON."""


@dataclass
class ApiToken:
    access_token: str
    refresh_token: str
    institute_code: str
    expires_at: float
    token_type: str = "Bearer"

    def is_expired(self, margin: int = 60) -> bool:
        return time.time() >= (self.expires_at - margin)


# ── Segédfüggvények ─────────────────────────────────────────────────────────
def chunk_date_range(start: date, end: date, days: int = CHUNK_DAYS) -> Iterator[tuple[date, date]]:
    """Átfedés nélküli, legfeljebb `days` napos szeletek (a KRÉTA limit miatt)."""
    current = start
    while current <= end:
        chunk_end = min(current + timedelta(days=days - 1), end)
        yield current, chunk_end
        current = chunk_end + timedelta(days=1)


def _text(value) -> str:
    return "" if value is None else str(value).strip()


def _nev(value) -> str:
    if isinstance(value, dict):
        return _text(value.get("Nev"))
    return _text(value)


def _descriptor(value, prefer=("Leiras", "Nev")) -> str:
    if isinstance(value, dict):
        for key in prefer:
            text = _text(value.get(key))
            if text:
                return text
    return _text(value)


def _int_or_zero(value) -> int:
    """Egész szám tűréssel (az API néha számot, néha sztringet ad, néha null-t)."""
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def plain_text(value) -> str:
    """HTML-ből sima szöveg (blokk-határoknál szóközzel)."""
    text = "" if value is None else str(value)
    text = re.sub(r"</(p|div|li|tr|h[1-6]|td|th)>", " ", text, flags=re.I)
    text = re.sub(r"<br\s*/?>", " ", text, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    return " ".join(html_lib.unescape(text).split())


def html_to_text(value) -> str:
    """HTML-ből szöveg a **sortörések megőrzésével** (üzenetek, #74).

    A KRÉTA üzenettörzse HTML: `<p>`/`<br>` tagjeit sortörésre váltjuk, a többi
    tag-et eldobtuk, és a több üres sort egyre húzzuk össze.
    """
    text = "" if value is None else str(value)
    text = re.sub(r"<\s*br\s*/?\s*>", "\n", text, flags=re.I)
    text = re.sub(r"</\s*(p|div|li|ul|ol|tr|h[1-6]|blockquote|pre)\s*>", "\n",
                  text, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    text = html_lib.unescape(text).replace("\r\n", "\n").replace("\r", "\n")
    lines = []
    for line in text.split("\n"):
        line = re.sub(r"[ \t\u00a0]+", " ", line).strip()
        if line:
            lines.append(line)
        elif lines and lines[-1] != "":
            lines.append("")
    while lines and lines[-1] == "":
        lines.pop()
    return "\n".join(lines)


def _local_moment(value) -> datetime | None:
    text = _text(value)
    if not text:
        return None
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is not None:
        moment = moment.astimezone(LOCAL_TZ)
    return moment


def iso_date(value) -> str:
    """ISO/UTC datetime -> helyi 'YYYY-MM-DD' (a hianyzasok/igazolasok sémához)."""
    if isinstance(value, datetime):
        moment = value
        if moment.tzinfo is not None:
            moment = moment.astimezone(LOCAL_TZ)
        return moment.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = _text(value)
    if len(text) >= 10 and text[4] == "-" and text[7] == "-" and "T" not in text:
        return text[:10]
    moment = _local_moment(text)
    return moment.date().isoformat() if moment else text[:10]


def hu_date(value) -> str:
    """Dátum 'YYYY. MM. DD.' alakban (az esemenyek tábla meglévő formátuma)."""
    day = iso_date(value)
    if len(day) == 10 and day[4] == "-" and day[7] == "-":
        return f"{day[:4]}. {day[5:7]}. {day[8:10]}."
    return day


def hu_datetime(value) -> str:
    """Helyi idő 'YYYY. MM. DD. H:MM' alakban (az uzenetek meglévő formátuma).

    Az eAdmin üzenetlista ideje már helyi idő, ezért itt nincs UTC-átváltás.
    """
    text = _text(value)
    if not text:
        return ""
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return text
    return (
        f"{moment.year}. {moment.month:02d}. {moment.day:02d}. "
        f"{moment.hour}:{moment.minute:02d}"
    )


def safe_fajlnev(name, default: str = "csatolmany") -> str:
    """A KRÉTA-ból jövő fájlnév biztonságossá tétele mentés előtt.

    - path traversal és elválasztók (`/`, `\\`) nem maradhatnak benne;
    - Windows-on tiltott karakterek `_`-ra cserélődnek;
    - a vezető pontok/szóközök eltűnnek, a hossz 120 karakterre vágva
      (a kiterjesztés megmarad).
    """
    text = _text(name)
    for char in _FAJLNEV_TILTOTT:
        text = text.replace(char, "_")
    text = " ".join(text.split()).lstrip(". ").strip()
    if not text:
        return default
    if len(text) > 120:
        stem, dot, ext = text.rpartition(".")
        if dot and 0 < len(ext) <= 8:
            text = (stem[: 120 - len(ext) - 1] + "." + ext).strip(" .")
        else:
            text = text[:120].strip(" .")
    return text or default


def _bool_igazolt(igazolas_tipus: str, allapot: str) -> int:
    low = allapot.casefold()
    if "igazolatlan" in low or "igazolando" in low or "nem igazolt" in low:
        return 0
    if "igazolt" in low:
        return 1
    return 1 if igazolas_tipus else 0


# ── Kliens ──────────────────────────────────────────────────────────────────
class KretaApiClient:
    """Egy diák mobil API kliense. Használható context managerként."""

    def __init__(self, student: dict, timeout: int = 30, session: requests.Session | None = None,
                 token_store: str | None = None):
        self.student = student
        self.timeout = timeout
        self.session = session or requests.Session()
        self.token: ApiToken | None = None
        # None = alapértelmezett tár (data kötet); "" = nincs perzisztencia.
        self.token_store = TOKEN_STORE_FILE if token_store is None else token_store
        self.auth_source = "none"  # none | cache | refresh | login

    # -- életciklus --
    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def close(self) -> None:
        self.session.close()

    # -- hitelesítés --
    def login(self) -> ApiToken:
        username = _text(self.student.get("username"))
        password = _text(self.student.get("password"))
        institute = _text(self.student.get("institute_code"))
        if not username or not password or not institute:
            raise KretaAuthError("Hiányzó username/password/institute_code.")

        self.session.headers.update({"User-Agent": BROWSER_UA})
        try:
            response = self.session.get(LOGIN_PAGE_URL, timeout=self.timeout)
        except requests.RequestException as exc:
            raise KretaNetworkError(f"Login oldal nem érhető el: {exc}") from exc
        if response.status_code != 200:
            raise KretaResponseError(f"Login oldal HTTP {response.status_code}.")

        match = _RVT_RE.search(response.text) or _RVT_RE_ALT.search(response.text)
        if not match:
            raise KretaAuthError("A login oldalon nincs __RequestVerificationToken.")
        rvt = match.group(1)

        time.sleep(0.5)
        try:
            response = self.session.post(
                LOGIN_POST_URL,
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                data={
                    "ReturnUrl": LOGIN_RETURN_URL,
                    "IsTemporaryLogin": False,
                    "UserName": username,
                    "Password": password,
                    "InstituteCode": institute,
                    "loginType": "InstituteLogin",
                    "__RequestVerificationToken": rvt,
                },
                allow_redirects=False,
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise KretaNetworkError(f"Belépés nem sikerült: {exc}") from exc
        if response.status_code not in (200, 302):
            raise KretaAuthError(f"Belépés HTTP {response.status_code}.")

        try:
            response = self.session.get(CALLBACK_URL, allow_redirects=False, timeout=self.timeout)
        except requests.RequestException as exc:
            raise KretaNetworkError(f"Callback nem érhető el: {exc}") from exc
        location = response.headers.get("location", "")
        code = parse_qs(urlparse(location).query).get("code", [])
        if not code:
            raise KretaAuthError("Nem érkezett authorization code (rossz jelszó?).")

        try:
            response = self.session.post(
                TOKEN_URL,
                data={
                    "code": code[0],
                    "code_verifier": CODE_VERIFIER,
                    "redirect_uri": REDIRECT_URI,
                    "client_id": CLIENT_ID,
                    "grant_type": "authorization_code",
                },
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise KretaNetworkError(f"Token kérése nem sikerült: {exc}") from exc
        if response.status_code != 200:
            raise KretaAuthError(f"Token HTTP {response.status_code}.")

        data = response.json()
        if not data.get("access_token"):
            raise KretaAuthError("A tokenválaszban nincs access_token.")
        self.token = ApiToken(
            access_token=data["access_token"],
            refresh_token=data.get("refresh_token", ""),
            institute_code=institute,
            expires_at=time.time() + int(data.get("expires_in", 1800)),
            token_type=data.get("token_type", "Bearer"),
        )
        self.auth_source = "login"
        save_stored_token(self.student, self.token, self.token_store)
        return self.token

    def refresh(self) -> ApiToken:
        if self.token is None or not self.token.refresh_token:
            raise KretaAuthError("Nincs refresh token a frissítéshez.")
        try:
            response = self.session.post(
                TOKEN_URL,
                data={
                    "institute_code": self.token.institute_code,
                    "refresh_token": self.token.refresh_token,
                    "grant_type": "refresh_token",
                    "client_id": CLIENT_ID,
                },
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise KretaNetworkError(f"Tokenfrissítés nem sikerült: {exc}") from exc
        if response.status_code != 200:
            raise KretaAuthError(f"Tokenfrissítés HTTP {response.status_code}.")
        data = response.json()
        self.token.access_token = data.get("access_token", self.token.access_token)
        self.token.refresh_token = data.get("refresh_token", self.token.refresh_token)
        self.token.expires_at = time.time() + int(data.get("expires_in", 1800))
        self.auth_source = "refresh"
        save_stored_token(self.student, self.token, self.token_store)
        return self.token

    def _ensure_token(self) -> None:
        if self.token is None:
            self._restore_or_login()
        elif self.token.is_expired():
            self._refresh_or_login()

    def _restore_or_login(self) -> None:
        """Tárolt token → refresh → (ha kell) teljes belépés.

        A KRÉTA minden új belépésről e-mailt küld, ezért a cél, hogy a tárolt
        refresh tokennel menjen a futás; teljes belépés csak akkor, ha nincs
        (vagy lejárt/visszavont) a token.
        """
        stored = load_stored_token(self.student, self.token_store)
        if stored is not None:
            self.token = stored
            if not stored.is_expired():
                self.auth_source = "cache"
                _log("    [API] munkamenet a tárolt tokenből (nincs új belépés)")
                return
            try:
                self.refresh()
                _log("    [API] munkamenet frissítve refresh tokennel (nincs új belépés)")
                return
            except (KretaAuthError, KretaResponseError, KretaNetworkError) as exc:
                _log(f"    [API] tokenfrissítés nem sikerült, új belépés következik "
                     f"({type(exc).__name__})")
                self.token = None
        self.login()
        _log("    [API] új belépés történt (a KRÉTA erről e-mailt küld)")

    def _refresh_or_login(self) -> None:
        if self.token is not None and self.token.refresh_token:
            try:
                self.refresh()
                return
            except (KretaAuthError, KretaResponseError, KretaNetworkError) as exc:
                _log(f"    [API] tokenfrissítés nem sikerült, új belépés "
                     f"({type(exc).__name__})")
                self.token = None
        self.login()

    def _request(self, url: str, *, params: dict | None = None, headers: dict | None = None,
                 retry_auth: bool = True) -> Any:
        self._ensure_token()
        assert self.token is not None
        request_headers = {
            "Authorization": f"{self.token.token_type} {self.token.access_token}",
            "User-Agent": MOBILE_UA,
            **(headers or {}),
        }
        try:
            response = self.session.get(url, params=params, headers=request_headers,
                                        timeout=self.timeout)
        except requests.RequestException as exc:
            raise KretaNetworkError(f"API hívás nem sikerült: {exc}") from exc

        if response.status_code == 401 and retry_auth:
            self._refresh_or_login()
            return self._request(url, params=params, headers=headers, retry_auth=False)
        if response.status_code != 200:
            body = (response.text or "")[:300].replace("\n", " ")
            raise KretaResponseError(f"HTTP {response.status_code}: {body}")
        try:
            return response.json()
        except ValueError as exc:
            raise KretaResponseError("A válasz nem érvényes JSON.") from exc

    def _api_get(self, path: str, params: dict | None = None) -> Any:
        self._ensure_token()  # az első hívásnál belép, később csak frissít
        assert self.token is not None
        url = f"https://{self.token.institute_code}.e-kreta.hu/ellenorzo/v3/{path.lstrip('/')}"
        return self._request(url, params=params, headers={"apiKey": API_KEY})

    def _eadmin_get(self, path: str, params: dict | None = None) -> Any:
        self._ensure_token()
        url = f"{EADMIN_BASE}/{path.lstrip('/')}"
        return self._request(url, params=params,
                             headers={"X-Uzenet-Lokalizacio": "hu-HU"})

    def _eadmin_post(self, path: str, payload: dict,
                     retry_auth: bool = True) -> Any:
        """eAdmin POST (üzenetküldés) — a böngészős kliens fejléceivel.

        A GET-ekhez elég a lokalizáció, a küldéshez a KRÉTA webes kliense a
        `x-csrf`, `x-uzenet-json-formatum` és `x-uzenet-verzio-szam` fejléceket
        is küldi; ezek nélkül a szerver 400/403-at adhat.
        """
        self._ensure_token()
        assert self.token is not None
        url = f"{EADMIN_BASE}/{path.lstrip('/')}"
        headers = {
            "Authorization": f"{self.token.token_type} {self.token.access_token}",
            "User-Agent": MOBILE_UA,
            "X-Uzenet-Lokalizacio": "hu-HU",
            "x-csrf": "1",
            "x-uzenet-json-formatum": "CamelCase",
            "x-uzenet-verzio-szam": "1.2.3",
        }
        try:
            response = self.session.post(url, json=payload, headers=headers,
                                         timeout=self.timeout)
        except requests.RequestException as exc:
            raise KretaNetworkError(f"Üzenetküldési hívás nem sikerült: {exc}") from exc
        if response.status_code == 401 and retry_auth:
            self._refresh_or_login()
            return self._eadmin_post(path, payload, retry_auth=False)
        if response.status_code not in (200, 201, 204):
            body = (response.text or "")[:300].replace("\n", " ")
            raise KretaResponseError(
                f"HTTP {response.status_code}: {body}")
        if not response.content:
            return {}
        try:
            return response.json()
        except ValueError:
            return {"raw": (response.text or "")[:200]}

    # -- adatkörök --
    def fetch_omissions(self, start: date, end: date) -> list[dict]:
        items: dict[str, dict] = {}
        for chunk_start, chunk_end in chunk_date_range(start, end):
            data = self._api_get("sajat/Mulasztasok", {
                "datumTol": chunk_start.isoformat(), "datumIg": chunk_end.isoformat(),
            })
            for item in data or []:
                key = str(item.get("Uid") or f"{item.get('Datum')}|{item.get('Ora', {}).get('Oraszam')}")
                items[key] = item
        return list(items.values())

    def fetch_lessons(self, start: date, end: date) -> list[dict]:
        # Az OrarendElemek a KezdetIdopont **UTC** dátuma szerint szűr. A helyi
        # nap 00:00-kor kezdődő egész napos események (tanév rendje: szünetek,
        # munkaszüneti napok) viszont előző napi 23:00Z-ként jönnek, ezért az
        # ablak első napjának eseményei kimaradnának (pl. az őszi szünet hétfője).
        # Egy nappal korábbra is kérünk; a normalizálás helyi dátumra vált.
        items: dict[str, dict] = {}
        padded_start = start - timedelta(days=1)
        for chunk_start, chunk_end in chunk_date_range(padded_start, end):
            data = self._api_get("sajat/OrarendElemek", {
                "datumTol": chunk_start.isoformat(), "datumIg": chunk_end.isoformat(),
            })
            for item in data or []:
                key = str(item.get("Uid") or f"{item.get('KezdetIdopont')}|{item.get('Oraszam')}")
                items[key] = item
        return list(items.values())

    def fetch_evaluations(self, start: date, end: date) -> list[dict]:
        items: dict[str, dict] = {}
        for chunk_start, chunk_end in chunk_date_range(start, end):
            data = self._api_get("sajat/Ertekelesek", {
                "datumTol": chunk_start.isoformat(), "datumIg": chunk_end.isoformat(),
            })
            for item in data or []:
                key = str(item.get("Uid") or f"{item.get('Tantargy')}|{item.get('RogzitesDatuma')}")
                items[key] = item
        return list(items.values())

    def fetch_homeworks(self, start: date, end: date) -> list[dict]:
        return self._fetch_chunked("sajat/HaziFeladatok", start, end, "Uid", "HataridoDatuma")

    def fetch_homework_detail(self, uid: str) -> dict:
        """Egy házi feladat részlete — ebben vannak a mellékletek (`Csatolmanyok`).

        A lista-végpont (`sajat/HaziFeladatok`) nem adja a mellékleteket, ezért
        a szinkron csak az új/változott (és még nem ellenőrzött) háziknál hívja.
        """
        data = self._api_get(f"sajat/HaziFeladatok/{uid}")
        return data if isinstance(data, dict) else {}

    def fetch_announced_tests(self, start: date, end: date) -> list[dict]:
        return self._fetch_chunked("sajat/BejelentettSzamonkeresek", start, end, "Uid", "Datum")

    def fetch_notes(self, start: date, end: date) -> list[dict]:
        return self._fetch_chunked("sajat/Feljegyzesek", start, end, "Uid", "Datum")

    def _fetch_chunked(self, path: str, start: date, end: date,
                       id_field: str, fallback_field: str) -> list[dict]:
        items: dict[str, dict] = {}
        for chunk_start, chunk_end in chunk_date_range(start, end):
            data = self._api_get(path, {
                "datumTol": chunk_start.isoformat(), "datumIg": chunk_end.isoformat(),
            })
            for item in data or []:
                key = str(item.get(id_field) or f"{item.get('Tantargy')}|{item.get(fallback_field)}")
                items[key] = item
        return list(items.values())

    def fetch_justifications(self) -> list[dict]:
        data = self._api_get("sajat/Igazolasok")
        return list(data or [])

    def fetch_tanev_uid(self) -> str:
        """A diák aktuális tanév-azonosítója (`TanuloAdatlap.TanevUid`).

        A KRÉTA a diák scope-ban csak ezt a nyers azonosítót adja (a
        `/Sajat/Tanevek` és `/Sajat/Tanulo` 403), ezért a tanév **nevét** nem
        lehet feloldani — a váltás detektálására szolgál (Kaneo #43).
        """
        data = self._api_get("sajat/TanuloAdatlap")
        if not isinstance(data, dict):
            return ""
        return str(data.get("TanevUid") or "").strip()

    def fetch_consultations(self, start: date, end: date) -> list[dict]:
        """Fogadóórák tanáronként (a webes naptár is mutatja őket).

        A `/sajat/Fogadoorak` legfeljebb **3 hetes** intervallumot fogad el, ezért
        a kért ablakot ugyanúgy szeleteljük, mint a többi adatkörnél (a 4 hetes
        órarend-ablak így nem fut 400-as validációs hibára). Egy tanár blokkja
        több szeletben is visszajöhet: a slotokat Uid/időpont szerint
        összefésüljük, hogy ne legyen duplikált fogadóóra.
        """
        blocks: dict[str, dict] = {}
        for chunk_start, chunk_end in chunk_date_range(start, end):
            data = self._api_get("sajat/Fogadoorak", {
                "datumTol": chunk_start.isoformat(), "datumIg": chunk_end.isoformat(),
            })
            for block in data or []:
                teacher = _nev(block.get("Tanar"))
                key = teacher or f"__blokk_{len(blocks)}"
                existing = blocks.get(key)
                if existing is None:
                    blocks[key] = block
                    continue
                slots = {_consultation_slot_key(slot): slot
                         for slot in existing.get("Fogadoorak") or []}
                for slot in block.get("Fogadoorak") or []:
                    slots.setdefault(_consultation_slot_key(slot), slot)
                existing["Fogadoorak"] = list(slots.values())
        return list(blocks.values())

    def fetch_mailbox_elements(self) -> list[dict]:
        """A teljes postaláda (beérkezett + elküldött) nyers elemei."""
        data = self._eadmin_get("kommunikacio/postaladaelemek/sajat")
        return data if isinstance(data, list) else []

    def fetch_messages(self) -> list[dict]:
        """Beérkezett, nem törölt elemek (a meglévő viselkedés)."""
        return [
            item for item in self.fetch_mailbox_elements()
            if not item.get("isToroltElem") and is_received_element(item)
        ]

    def fetch_sent_messages(self) -> list[dict]:
        """Elküldött elemek (a törölteket is, hogy a helyi tábla jelölhesse)."""
        return [item for item in self.fetch_mailbox_elements()
                if is_sent_element(item)]

    def fetch_message_detail(self, mailbox_id: str | int) -> dict:
        return self._eadmin_get(f"kommunikacio/postaladaelemek/{mailbox_id}")

    # -- e-Üzenet küldés: címzettek és korlátok (#192) --
    def fetch_message_limits(self) -> dict:
        """A fiók üzenetküldési korlátai (napi darab, egy címzett)."""
        data = self._eadmin_get("kommunikacio/uzenetek/kuldhetok/korlat")
        return data if isinstance(data, dict) else {}

    def fetch_addressable_types(self) -> list[dict]:
        """A fiók által címezhető kategóriák (TANAROK, OSZTALYFONOKOK, …)."""
        data = self._eadmin_get("kommunikacio/cimezhetotipusok")
        return data if isinstance(data, list) else []

    def fetch_addressee_types(self) -> list[dict]:
        """A címzett-típus szótár (TANAR, OSZTALYFONOK, IGAZGATOSAG, …)."""
        data = self._eadmin_get("adatszotarak/cimzetttipusok")
        return data if isinstance(data, list) else []

    def fetch_teachers(self) -> list[dict]:
        data = self._eadmin_get("kreta/alkalmazottak/tanar")
        return data if isinstance(data, list) else []

    def fetch_class_masters(self) -> list[dict]:
        data = self._eadmin_get("kreta/alkalmazottak/oszalyfonok")
        return data if isinstance(data, list) else []

    def fetch_directors(self) -> list[dict]:
        data = self._eadmin_get("kreta/alkalmazottak/igazgatosag")
        return data if isinstance(data, list) else []

    def fetch_administrators(self) -> list[dict]:
        data = self._eadmin_get("kreta/alkalmazottak/adminisztrator")
        return data if isinstance(data, list) else []

    def upload_message_attachment(self, filename: str, content: bytes,
                                  content_type: str = "application/octet-stream",
                                  _ujraproba: bool = False) -> dict:
        """E-Üzenet csatolmány feltöltése az ideiglenes fájlszolgáltatásba.

        `POST https://files.e-kreta.hu/ideiglenesfajlok` (multipart `fajl`,
        bearer token). A válasz `{fajlAzonosito, utvonal}`; ezeket a küldés
        `csatolmanyok[].fajl` objektumába kell tenni. A feltöltött temp fájl
        nem üzenet, néhány óra után elévül.
        """
        self._ensure_token()
        assert self.token is not None
        url = "https://files.e-kreta.hu/ideiglenesfajlok"
        headers = {
            "Authorization": f"{self.token.token_type} {self.token.access_token}",
            "User-Agent": MOBILE_UA,
        }
        files = {"fajl": (safe_fajlnev(filename), content, content_type)}
        try:
            response = self.session.post(url, headers=headers, files=files,
                                         timeout=self.timeout)
        except requests.RequestException as exc:
            raise KretaNetworkError(
                f"Csatolmány-feltöltés nem sikerült: {exc}") from exc
        if response.status_code == 401 and not _ujraproba:
            self.refresh()
            return self.upload_message_attachment(
                filename, content, content_type, _ujraproba=True)
        if response.status_code != 200:
            body = (response.text or "")[:300].replace("\n", " ")
            raise KretaResponseError(
                f"HTTP {response.status_code}: a csatolmány feltöltése nem sikerült ({body})")
        try:
            data = response.json()
        except ValueError as exc:
            raise KretaResponseError(
                "A csatolmány-feltöltés válasza nem érvényes JSON.") from exc
        if not isinstance(data, dict) or not data.get("fajlAzonosito"):
            raise KretaResponseError(
                "A csatolmány-feltöltés válaszában nincs fajlAzonosito.")
        return {
            "fajl_nev": safe_fajlnev(filename),
            "utvonal": str(data.get("utvonal") or ""),
            "ideiglenes_id": str(data.get("fajlAzonosito") or ""),
            "meret": int(data.get("fajlMeretByteLength") or len(content)),
        }

    def send_message(self, recipients: dict | list[dict], subject: str, text: str,
                     attachments: list[dict] | None = None) -> Any:
        """Új e-Üzenet küldése egy vagy több címzettnek (opcionális csatolmánnyal).

        A `recipients` egy cache-elt címzett payloadja vagy azok listája:
        `{azonosito, kretaAzonosito, nev, tipus}`. A KRÉTA a címzettlistát
        `cimzettLista` néven várja; a tárgy/szöveg `targy`/`szoveg`. A
        `csatolmanyok` a `upload_message_attachment` eredményeiből épül
        (Filc-kliens payloadja: `fajl.fileHandler = FileService`).
        """
        if isinstance(recipients, dict):
            recipients = [recipients]
        cimzett_lista = [r for r in (recipients or []) if isinstance(r, dict)]
        csatolmanyok = []
        for item in attachments or []:
            if not item.get("ideiglenes_id") or not item.get("utvonal"):
                continue
            csatolmanyok.append({
                "fajlNev": item.get("fajl_nev") or "csatolmany",
                "azonosito": 0,
                "fajl": {
                    "fileHandler": "FileService",
                    "utvonal": str(item.get("utvonal")),
                    "ideiglenesFajlAzonosito": str(item.get("ideiglenes_id")),
                },
            })
        payload = {
            "cimzettLista": cimzett_lista,
            "csatolmanyok": csatolmanyok,
            "targy": subject,
            "szoveg": text,
            # A Filc kliens ezeket is küldi; a KRÉTA ezzel fogadja el a küldést.
            "kuldesDatum": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "azonosito": 0,
            "feladoTitulus": "",
        }
        return self._eadmin_post("kommunikacio/uzenetek", payload)

    def download_attachment(self, attachment_id: str | int,
                            max_bytes: int = MAX_ATTACHMENT_BYTES,
                            _ujraproba: bool = False) -> tuple[bytes, str]:
        """Csatolmány tartalma böngésző nélkül: eAdmin dokumentum → files nonce lánc.

        1. `GET {eAdmin}/dokumentumok/uzenetek/{csatolmanyAzonosito}` bearer tokennel
           → **302** a `https://files.e-kreta.hu/fajlok/?nonce=...` címre;
        2. a nonce URL letöltése — a nonce maga az engedély, ehhez nem kell token,
           ezért külön kérésen megy (a bearer nem szivárog a fájlszolgáltatáshoz).

        Visszaad: `(tartalom, content_type)`. A fájlnevet a hívó adja (a
        `csatolmanyok[].fajlNev` mezőből).
        """
        self._ensure_token()
        assert self.token is not None
        url = f"{EADMIN_BASE}/dokumentumok/uzenetek/{attachment_id}"
        headers = {
            "Authorization": f"{self.token.token_type} {self.token.access_token}",
            "User-Agent": MOBILE_UA,
        }
        try:
            response = self.session.get(url, headers=headers, timeout=self.timeout,
                                        allow_redirects=False)
        except requests.RequestException as exc:
            raise KretaNetworkError(f"Csatolmány-hívás nem sikerült: {exc}") from exc

        if response.status_code == 401:
            if _ujraproba:
                raise KretaAuthError(
                    "A csatolmány letöltése 401 maradt a token frissítése után is.")
            self.refresh()
            return self.download_attachment(attachment_id, max_bytes, _ujraproba=True)

        location = _text(response.headers.get("Location"))
        if response.status_code == 200 and not location:
            # ha valaha közvetlenül a fájlt adná vissza
            return self._check_size(response.content, max_bytes), \
                response.headers.get("Content-Type", "application/octet-stream")

        if not location:
            body = (getattr(response, "text", "") or "")[:200].replace("\n", " ")
            raise KretaResponseError(
                f"HTTP {response.status_code}: a csatolmány-link nem érkezett meg ({body})")

        file_url = urljoin(f"{EADMIN_BASE}/", location)
        try:
            file_response = self.session.get(file_url, timeout=self.timeout)
        except requests.RequestException as exc:
            raise KretaNetworkError(f"A fájl letöltése nem sikerült: {exc}") from exc
        if file_response.status_code != 200:
            raise KretaResponseError(
                f"HTTP {file_response.status_code}: a fájl nem tölthető le")
        return (self._check_size(file_response.content, max_bytes),
                file_response.headers.get("Content-Type", "application/octet-stream"))

    def download_homework_attachment(
            self, attachment_uid: str | int,
            max_bytes: int = MAX_ATTACHMENT_BYTES,
            _ujraproba: bool = False) -> tuple[bytes, str]:
        """Házi feladat mellékletének letöltése a mobil API-ból.

        A végpont: `GET https://{institute}.e-kreta.hu/ellenorzo/v3/sajat/
        Csatolmany/{Uid}` (a `Csatolmanyok[].Uid` a házi részletből). A válasz
        nyers fájl (`application/octet-stream`), nem JSON — ezért nem a
        `_api_get`-et használjuk.

        Visszaad: `(tartalom, content_type)`. A fájlnevet a hívó adja a
        `Csatolmanyok[].Nev` mezőből.
        """
        self._ensure_token()
        assert self.token is not None
        url = (f"https://{self.token.institute_code}.e-kreta.hu/ellenorzo/v3/"
               f"sajat/Csatolmany/{attachment_uid}")
        headers = {
            "Authorization": f"{self.token.token_type} {self.token.access_token}",
            "User-Agent": MOBILE_UA,
            "apiKey": API_KEY,
        }
        try:
            response = self.session.get(url, headers=headers, timeout=self.timeout)
        except requests.RequestException as exc:
            raise KretaNetworkError(
                f"Házi csatolmány-hívás nem sikerült: {exc}") from exc

        if response.status_code == 401:
            if _ujraproba:
                raise KretaAuthError(
                    "A házi csatolmány letöltése 401 maradt a token frissítése után is.")
            self.refresh()
            return self.download_homework_attachment(
                attachment_uid, max_bytes, _ujraproba=True)

        if response.status_code != 200:
            raise KretaResponseError(
                f"HTTP {response.status_code}: a házi csatolmány nem tölthető le")
        return (self._check_size(response.content, max_bytes),
                response.headers.get("Content-Type", "application/octet-stream"))

    @staticmethod
    def _check_size(content: bytes, max_bytes: int) -> bytes:
        if max_bytes and len(content) > max_bytes:
            raise KretaResponseError(
                f"A csatolmány túl nagy ({len(content)} B > {max_bytes} B)")
        if not content:
            raise KretaResponseError("A letöltött csatolmány üres.")
        return content


# ── Normalizálás a meglévő DB-sémákra ───────────────────────────────────────
def normalize_omission(item: dict) -> dict:
    ora = item.get("Ora") or {}
    igazolas_tipus = _descriptor(item.get("IgazolasTipusa"))
    allapot = _text(item.get("IgazolasAllapota"))
    perc_raw = item.get("KesesPercben")
    try:
        perc = int(perc_raw) if perc_raw not in (None, "", 0, "0") else None
    except (TypeError, ValueError):
        perc = None
    return {
        "kreta_id": _text(item.get("Uid")),
        "mulasztas_datum": iso_date(item.get("Datum") or ora.get("KezdoDatum")),
        "ora_sorszam": int(ora.get("Oraszam") or 0),
        "perc": perc,
        "tantargy": _nev(item.get("Tantargy")),
        "tema": _text(ora.get("Tema")),
        "tanar": _text(ora.get("TanarNeve")),
        "mulasztas_tipus": _descriptor(item.get("Tipus")) or ("Késés" if perc else "Hiányzás"),
        "igazolt": _bool_igazolt(igazolas_tipus, allapot),
        "tanorai_celu": "",
        "igazolas_tipus": igazolas_tipus,
        "rogzites_datum": iso_date(item.get("KeszitesDatuma")),
        "rogzito": _text(item.get("RogzitoTanarNeve")),
    }


def normalize_lesson(item: dict) -> dict:
    """API órarend-elem -> az `orarend` tábla sorformátuma (a webes egyezéssel).

    - tanóra: helyi `YYYY-MM-DDTHH:MM:SS` kezdet/vég, a tantárgy neve az
      osztály/csoport megnevezésével (`Történelem-6.A`, ahogy a webes naptár);
    - egész napos esemény (tanév rendje): kezdet = helyi dátum, vég = üres.

    A `kreta_id` a KRÉTA stabil `Uid`-ja, az `allapot` a naplózás állapota
    (`Elmaradt` = elmaradó óra), a `helyettes` a helyettes tanár neve — ezekből
    készül az órarendváltozás-diff (Kaneo #132).
    """
    start_source = _text(item.get("KezdetIdopont") or item.get("Datum"))
    end_source = _text(item.get("VegIdopont"))
    tipus = _descriptor(item.get("Tipus"))
    all_day = tipus == "TanevRendjeEsemeny" or (start_source and start_source == end_source)

    start = _local_moment(start_source)
    end = _local_moment(end_source)
    tantargy = _nev(item.get("Tantargy"))
    osztaly = _nev(item.get("OsztalyCsoport"))
    title = f"{tantargy}-{osztaly}" if tantargy and osztaly else (tantargy or _text(item.get("Nev")))

    if all_day:
        start_text = start.date().isoformat() if start else start_source[:10]
        end_text = ""
    else:
        start_text = start.strftime("%Y-%m-%dT%H:%M:%S") if start else start_source
        end_text = end.strftime("%Y-%m-%dT%H:%M:%S") if end else end_source

    allapot = _text((item.get("Allapot") or {}).get("Nev"))
    if allapot == "Elmaradt" or tipus == "UresOra":
        allapot = "Elmaradt"

    try:
        oraszam = int(item.get("Oraszam") or 0)
    except (TypeError, ValueError):
        oraszam = 0

    return {
        "start": start_text,
        "end": end_text,
        "title": title,
        "tanarNev": _text(item.get("TanarNeve")),
        "teremNev": _text(item.get("TeremNeve")),
        "allDay": all_day,
        "oraszam": oraszam,
        "kreta_id": _text(item.get("Uid")),
        "allapot": allapot,
        "helyettes": _text(item.get("HelyettesTanarNeve")),
    }


def _consultation_slot_key(slot: dict) -> str:
    """Fogadóóra-slot azonosítója a szeletek közötti összefésüléshez."""
    return str(slot.get("Uid")
               or f"{_text(slot.get('KezdoIdopont'))}|{_text(slot.get('VegIdopont'))}")


def normalize_consultations(blocks: list[dict]) -> list[dict]:
    """Fogadóóra-blokkok -> az `orarend` tábla sorai (egy tanár / blokk = 1 sor).

    A `/sajat/Fogadoorak` tanáronként adja a fogadóóra-időszakot; a webes naptár
    is ezt mutatja „Fogadóóra” címmel. A 7–10 perces jelentkezési slotok nem
    kerülnek a naptárba.
    """
    rows = []
    for block in blocks or []:
        tanar = _nev(block.get("Tanar"))
        for slot in block.get("Fogadoorak") or []:
            start = _local_moment(slot.get("KezdoIdopont"))
            end = _local_moment(slot.get("VegIdopont"))
            if start is None:
                continue
            rows.append({
                "start": start.strftime("%Y-%m-%dT%H:%M:%S"),
                "end": end.strftime("%Y-%m-%dT%H:%M:%S") if end else "",
                "title": "Fogadóóra",
                "tanarNev": tanar,
                "teremNev": _nev(slot.get("Terem")),
                "allDay": False,
            })
    return rows


def lesson_index(lessons: list[dict]) -> dict[tuple[str, int], list[dict]]:
    index: dict[tuple[str, int], list[dict]] = {}
    for item in lessons:
        day = iso_date(item.get("KezdetIdopont") or item.get("Datum"))
        try:
            ora = int(item.get("Oraszam") or 0)
        except (TypeError, ValueError):
            ora = 0
        if not day or not ora:
            continue
        index.setdefault((day, ora), []).append({
            "tema": _text(item.get("Tema")),
            "tanar": _text(item.get("TanarNeve")),
            "tantargy": _nev(item.get("Tantargy")),
        })
    return index


def pick_lesson(index: dict[tuple[str, int], list[dict]], row: dict) -> dict | None:
    candidates = index.get((row.get("mulasztas_datum", ""), int(row.get("ora_sorszam") or 0))) or []
    if not candidates:
        return None
    subject = _text(row.get("tantargy")).casefold()
    for lesson in candidates:
        if _text(lesson.get("tantargy")).casefold() == subject:
            return lesson
    return candidates[0] if len(candidates) == 1 else None


def normalize_evaluation(item: dict) -> dict:
    return {
        "esemeny_tipus": "Értékelés",
        "tantargy": _nev(item.get("Tantargy")),
        "ertek": _text(item.get("SzovegesErtek")),
        "szam_ertek": int(item.get("SzamErtek") or 0),
        # A jegy súlyszázaléka (pl. 100 = 100%-os súllyal számít az átlagba).
        # Csak a mobil API adja; a webes grid nem tartalmazza.
        "suly_szazalek": _int_or_zero(item.get("SulySzazalekErteke")),
        "bej_datum": hu_date(item.get("RogzitesDatuma") or item.get("KeszitesDatuma")),
        "ertekelo": _text(item.get("ErtekeloTanarNeve")),
        "tipus": _descriptor(item.get("Tipus")),
        "mod": _descriptor(item.get("Mod")),
        "tema": _text(item.get("Tema")),
        "cim": "",
        "tartalom": "",
    }


def normalize_homework(item: dict) -> dict:
    return {
        "esemeny_tipus": "Házi feladat",
        # A KRÉTA-rekord stabil azonosítója: ezzel ismeri fel a szinkron, hogy a
        # tanár ugyanazt a házit módosította (pl. új határidő), és nem szúr be
        # második sort (#170).
        "kreta_id": _text(item.get("Uid")),
        "tantargy": _text(item.get("TantargyNeve")) or _nev(item.get("Tantargy")),
        "ertekelo": _text(item.get("RogzitoTanarNeve")),
        "tartalom": plain_text(item.get("Szoveg")),
        "bej_datum": hu_date(item.get("RogzitesIdopontja") or item.get("FeladasDatuma")),
        "hatarido": hu_date(item.get("HataridoDatuma")),
    }


def normalize_homework_attachments(detail: dict) -> list[dict]:
    """A házi részlet `Csatolmanyok` listája -> `[{"uid", "nev"}]`.

    A KRÉTA a részletben `{"Uid": "...", "Nev": "...", "Tipus": "Csatolmany"}`
    alakban adja; a letöltéshez az `Uid` kell, a megjelenítéshez a `Nev`.
    """
    rows = []
    for item in (detail or {}).get("Csatolmanyok") or []:
        if not isinstance(item, dict):
            continue
        uid = _text(item.get("Uid"))
        if not uid:
            continue
        rows.append({
            "uid": uid,
            "nev": _text(item.get("Nev")) or f"csatolmany_{uid}",
        })
    return rows


def normalize_test(item: dict) -> dict:
    return {
        "esemeny_tipus": "Bejelentett számonkérés",
        # A KRÉTA-rekord stabil azonosítója (lásd a házi feladatnál): a módosított
        # határidő a meglévő sort frissíti, nem hoz létre újat (#170).
        "kreta_id": _text(item.get("Uid")),
        "tantargy": _text(item.get("TantargyNeve")) or _nev(item.get("Tantargy")),
        "ertekelo": _text(item.get("RogzitoTanarNeve")),
        "mod": _descriptor(item.get("Modja")),
        "tema": _text(item.get("Temaja")),
        "hatarido": hu_date(item.get("Datum")),
        "bej_datum": hu_date(item.get("BejelentesDatuma")),
    }


def normalize_note(item: dict) -> dict:
    return {
        "esemeny_tipus": "Feljegyzés",
        "bej_datum": hu_date(item.get("Datum")),
        "tipus": _descriptor(item.get("Tipus")),
        "ertekelo": _text(item.get("KeszitoTanarNeve")),
        "cim": _text(item.get("Cim")),
        "tartalom": plain_text(item.get("Tartalom")),
    }


def normalize_justification(item: dict) -> dict:
    return {
        "kreta_id": _text(item.get("Id")),
        "kezdete": iso_date(item.get("Kezdete")),
        "vege": iso_date(item.get("Vege")),
        "igazolas_tipus": _descriptor(item.get("Tipusa")),
        "megjegyzes": plain_text(item.get("Megjegyzes")),
    }


def message_body_from_detail(detail) -> str:
    """Az eAdmin részletes válaszból a teljes üizenszöveg (sortörésekkel).

    A válasz alakja nem dokumentált: lehet `{uzenet: {szoveg: …}}`, közvetlen
    `{szoveg: …}`, vagy ezek listája. Ha semmit sem talál, üres sztringet ad,
    és a hívó maradhat a lista short szövegénél.
    """
    for candidate in (detail if isinstance(detail, list) else [detail]):
        if not isinstance(candidate, dict):
            continue
        inner = candidate.get("uzenet") if isinstance(candidate.get("uzenet"), dict) else candidate
        for key in ("szoveg", "content", "uzenetSzoveg", "Tartalom", "tartalom"):
            value = inner.get(key)
            if isinstance(value, str) and value.strip():
                text = html_to_text(value)
                if text:
                    return text
    return ""


def attachments_from_detail(detail) -> list[dict]:
    """A részletes üzenet-válasz csatolmányai (`{azonosito, fajlNev}` listája).

    A válasz alakja a `message_body_from_detail`-hez hasonlóan nem dokumentált:
    lehet `{uzenet: {csatolmanyok: [...]}}`, közvetlen `{csatolmanyok: [...]}`,
    vagy ezek listája. Ismeretlen alaknál üres listát ad.
    """
    for candidate in (detail if isinstance(detail, list) else [detail]):
        if not isinstance(candidate, dict):
            continue
        inner = candidate.get("uzenet") if isinstance(candidate.get("uzenet"), dict) else candidate
        attachments = inner.get("csatolmanyok")
        if isinstance(attachments, list):
            return [item for item in attachments if isinstance(item, dict)]
    return []


def message_type(item: dict) -> str:
    """A postaláda-elem típusa (BEERKEZETT / ELKULDOTT / egyéb)."""
    return str((item.get("tipus") or {}).get("kod") or "").strip().upper()


def is_sent_element(item: dict) -> bool:
    return message_type(item) == "ELKULDOTT"


def is_received_element(item: dict) -> bool:
    return message_type(item) in ("", "BEERKEZETT")


def normalize_message(item: dict) -> dict:
    message = item.get("uzenet") or {}
    name = _text(message.get("feladoNev"))
    title = _text(message.get("feladoTitulus"))
    sender = f"{name} ({title})" if title else name
    cimzettlista = message.get("cimzettLista") or []
    if not isinstance(cimzettlista, list):
        cimzettlista = []
    cimzett = ", ".join(str(c.get("nev") or "").strip()
                        for c in cimzettlista if isinstance(c, dict) and c.get("nev"))
    return {
        "uzenet_id": _text(message.get("azonosito") or item.get("azonosito")),
        # A postalada-elem azonosítója — a részletes törzs ezzel kérhető le.
        "posta_id": _text(item.get("azonosito")),
        "felado": sender,
        "cimzett": cimzett,
        "cimzettlista": cimzettlista,
        "cimzett_elrejtve": bool(message.get("isCimzettekElrejtve")),
        "targy": _text(message.get("targy")),
        "idopont": hu_datetime(message.get("kuldesDatum")),
        "szoveg": html_to_text(message.get("szoveg")),
        "csatolmanyok": message.get("csatolmanyok") or [],
        "olvasott": bool(item.get("isElolvasva")),
        # Pontos beszélgetés-lánc: a válasznál a KRÉTA ezeket is adja.
        "elozo_uzenet_id": _text(message.get("elozoUzenetAzonosito")),
        "beszelgetes_id": _text(message.get("beszelgetesAzonosito")),
        "statusz": message.get("statusz") or {},
        "torolt": bool(item.get("isToroltElem")),
        "irany": "BEERKEZETT",
    }


def normalize_sent_message(item: dict) -> dict:
    """Elküldött postaláda-elem normalizálása (a feladó a szülő)."""
    data = normalize_message(item)
    data["irany"] = "ELKULDOTT"
    csatolmanyok = data.get("csatolmanyok") or []
    if csatolmanyok and isinstance(csatolmanyok[0], dict):
        data["csatolmany_nev"] = str(csatolmanyok[0].get("fajlNev") or "")
        data["csatolmany_id"] = str(csatolmanyok[0].get("azonosito") or "")
    return data
