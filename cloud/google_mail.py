"""Emailurile trimise direct din contul Gmail al firmei (Gmail API), doar în cloud: regulile.

Fără bază de date și fără server HTTP: conectarea cu Google (OAuth), emailul gata de trimis (MIME), trimiterea și
erorile. Tabelul `gmail_links`, rutele și ecranele sunt în allboard_cloud.py. Pașii lui Alex: docs/integrare-gmail.md.

Allboard cere doar dreptul de a trimite (gmail.send), plus adresa contului (openid, email): nu citește, nu șterge și nu
vede nimic din cutia poștală. Tokenul de reîmprospătare stă criptat în bază (seal din meta_leads.py), cel de acces doar
în memoria serverului, cel mult o oră. Niciunul nu ajunge în D, în browser sau în jurnal.
"""
import base64
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from email import policy
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid

import meta_leads as ml  # criptarea tokenurilor, aceeași ca la Facebook

AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN = "https://oauth2.googleapis.com/token"
REVOKE = "https://oauth2.googleapis.com/revoke"
API = "https://gmail.googleapis.com"
SEND_SCOPE = "https://www.googleapis.com/auth/gmail.send"
SCOPES = ("openid", "email", SEND_SCOPE)

EMAIL_RE = re.compile(r"[^\s@,;<>\"'()\[\]\\]+@[^\s@,;<>\"'()\[\]\\]+\.[^\s@,;<>\"'()\[\]\\]{2,}")
MAX_TO = 10  # destinatari pe email (Către + Cc)
MAX_FILES = 10
MAX_BYTES = 17 * 1024 * 1024  # atașamentele, cu totul: în MIME cresc cu o treime, iar Gmail primește cel mult 25 MB
MAX_TEXT = 100_000


# ================================================================ erori
class GmailError(Exception):
    """kind: temp (se poate încerca din nou) | token (accesul a fost retras: firma reconectează) | drept (contul nu a dat
    dreptul de trimitere) | limita (Gmail a atins limita zilnică) | refuz (Google nu primește emailul așa cum e).
    Mesajul are doar coduri: textul Google nu ajunge în jurnal."""

    def __init__(self, kind, code=0):
        super().__init__(f"{kind} {code}")
        self.kind, self.code = kind, code


TEXTS = {
    "temp": "Gmail nu a răspuns. Încearcă din nou peste un minut.",
    "token": "Google a retras accesul Allboard la contul Gmail. Conectează-l din nou din Setări → Gmail.",
    "drept": "Contul Gmail nu a dat voie Allboard să trimită emailuri. Conectează-l din nou și bifează permisiunea de trimitere.",
    "limita": "Contul Gmail a atins limita de emailuri pe azi. Mâine merge din nou.",
    "refuz": "Gmail nu a primit emailul. Verifică adresele și mărimea atașamentelor.",
}


def text(kind):
    return TEXTS.get(kind, TEXTS["temp"])


# ================================================================ criptarea tokenului
def seal(key, token, aad):
    return ml.seal(key, token, "gmail:" + aad)


def unseal(key, box, aad):
    try:
        return ml.unseal(key, box, "gmail:" + aad)
    except Exception:
        raise GmailError("token") from None


# ================================================================ Google
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):  # cererile au tokenuri în ele: nu pleacă în altă parte
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def _b64d(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


class Google:
    def __init__(self, client_id, secret, auth=AUTH, token=TOKEN, revoke=REVOKE, api=API, timeout=30):
        self.client_id, self.secret = client_id, secret
        self.auth, self.token_url, self.revoke_url, self.api, self.timeout = auth, token, revoke, api, timeout

    def _open(self, req, limit=1024 * 1024):
        try:
            with _opener.open(req, timeout=self.timeout) as r:
                return r.status, r.read(limit)
        except urllib.error.HTTPError as e:
            try:
                return e.code, e.read(65536)
            except Exception:
                return e.code, b""
        except Exception:  # rețea, timeout; fără detalii, că cererea are tokenul
            raise GmailError("temp") from None

    def _token(self, **params):
        req = urllib.request.Request(self.token_url, data=urllib.parse.urlencode(dict(params, client_id=self.client_id, client_secret=self.secret)).encode(),
                                     method="POST", headers={"Content-Type": "application/x-www-form-urlencoded"})
        http, raw = self._open(req)
        try:
            j = json.loads(raw)
        except Exception:
            j = {}
        if http == 200 and isinstance(j, dict) and j.get("access_token"):
            return j
        err = str(j.get("error") or "") if isinstance(j, dict) else ""
        if err in ("invalid_grant", "unauthorized_client", "invalid_client"):
            raise GmailError("token", http)
        raise GmailError("temp", http)

    # ---------- conectarea
    def login_url(self, redirect, state, hint=""):
        p = {"client_id": self.client_id, "redirect_uri": redirect, "response_type": "code", "scope": " ".join(SCOPES),
             "access_type": "offline", "prompt": "consent", "include_granted_scopes": "true", "state": state}
        if hint and EMAIL_RE.fullmatch(hint):
            p["login_hint"] = hint
        return self.auth + "?" + urllib.parse.urlencode(p)

    def login(self, code, redirect):
        """Codul de la Google → (adresa, id-ul contului, tokenul de reîmprospătare, tokenul de acces, câte secunde trăiește)."""
        j = self._token(code=code, redirect_uri=redirect, grant_type="authorization_code")
        if SEND_SCOPE not in str(j.get("scope") or "").split():
            raise GmailError("drept")
        try:  # id_token vine direct de la Google, pe HTTPS: nu mai trebuie verificată semnătura
            claims = json.loads(_b64d(str(j.get("id_token") or "").split(".")[1]))
        except Exception:
            raise GmailError("temp") from None
        email, sub = str(claims.get("email") or "").strip().lower(), str(claims.get("sub") or "")
        if not EMAIL_RE.fullmatch(email) or claims.get("email_verified") is False or not sub or not j.get("refresh_token"):
            raise GmailError("temp")
        return email, sub[:64], str(j["refresh_token"]), str(j["access_token"]), int(j.get("expires_in") or 3600)

    def access(self, refresh):
        """(token de acces, câte secunde trăiește)."""
        j = self._token(refresh_token=refresh, grant_type="refresh_token")
        if "scope" in j and SEND_SCOPE not in str(j["scope"]).split():
            raise GmailError("drept")
        return str(j["access_token"]), int(j.get("expires_in") or 3600)

    def revoke(self, token):
        """Retrage accesul la Google. Dacă nu merge, tokenul oricum se șterge din Allboard."""
        try:
            req = urllib.request.Request(self.revoke_url, data=urllib.parse.urlencode({"token": token}).encode(), method="POST",
                                         headers={"Content-Type": "application/x-www-form-urlencoded"})
            return self._open(req, 4096)[0] == 200
        except GmailError:
            return False

    # ---------- trimiterea
    def send(self, access, raw):
        """Trimite emailul gata făcut (bytes MIME). Întoarce id-ul lui din Gmail. Apare în Trimise, ca orice email scris de mână."""
        req = urllib.request.Request(self.api + "/upload/gmail/v1/users/me/messages/send?uploadType=media", data=raw, method="POST",
                                     headers={"Content-Type": "message/rfc822", "Authorization": "Bearer " + access})
        http, body = self._open(req, 65536)
        try:
            j = json.loads(body)
        except Exception:
            j = {}
        if http == 200 and isinstance(j, dict) and j.get("id"):
            return str(j["id"])
        err = j.get("error") if isinstance(j, dict) else None
        reasons = {str(e.get("reason") or "") for e in (err.get("errors") or []) if isinstance(e, dict)} if isinstance(err, dict) else set()
        status = str(err.get("status") or "") if isinstance(err, dict) else ""
        if http == 401:
            raise GmailError("token", http)
        if http == 429 or reasons & {"rateLimitExceeded", "userRateLimitExceeded", "dailyLimitExceeded", "quotaExceeded"}:
            raise GmailError("limita", http)
        if http == 403 and (reasons & {"insufficientPermissions", "forbidden"} or status == "PERMISSION_DENIED"):
            raise GmailError("drept", http)
        if http in (400, 413):
            raise GmailError("refuz", http)
        raise GmailError("temp", http)


# ================================================================ emailul
def line(v, n=200):
    """Un rând de antet: fără rânduri noi (altfel s-ar putea adăuga antete), fără caractere de control."""
    return re.sub(r"[\x00-\x1f\x7f]+", " ", str(v or "")).strip()[:n]


def addresses(v):
    """„a@x.ro, b@y.ro” → listă, sau None dacă una nu e bună. Se acceptă și „Nume <adresa>”."""
    out = []
    for part in re.split(r"[,;\n]", str(v or "")):
        p = part.strip()
        m = re.fullmatch(r"[^<>]*<([^<>]+)>", p)
        p = (m.group(1) if m else p).strip().lower()
        if not p:
            continue
        if not EMAIL_RE.fullmatch(p) or len(p) > 254:
            return None
        if p not in out:
            out.append(p)
    return out


def filename(v):
    n = re.sub(r"[\x00-\x1f\x7f/\\]+", " ", str(v or "")).strip().lstrip(".")[:150]
    return n or "atasament"


def files(lst):
    """Atașamentele venite din aplicație: [{name, type, data (base64)}] → [(nume, tip, bytes)], sau ValueError cu motivul."""
    if lst in (None, ""):
        return []
    if not isinstance(lst, list) or len(lst) > MAX_FILES:
        raise ValueError(f"Cel mult {MAX_FILES} atașamente pe email.")
    out, total = [], 0
    for f in lst:
        if not isinstance(f, dict) or not isinstance(f.get("data"), str):
            raise ValueError("Un atașament nu e bun.")
        try:
            data = base64.b64decode(f["data"], validate=True)
        except Exception:
            raise ValueError("Un atașament nu e bun.") from None
        total += len(data)
        if total > MAX_BYTES:
            raise ValueError("Atașamentele au peste 17 MB. Pune fișierele mari în Drive și trimite linkul.")
        ctype = str(f.get("type") or "").lower()
        if not re.fullmatch(r"[a-z0-9][a-z0-9.+-]{0,60}/[a-z0-9][a-z0-9.+-]{0,90}", ctype):
            ctype = "application/octet-stream"
        out.append((filename(f.get("name")), ctype, data))
    return out


def build(frm, name, to, subject, body, cc=(), attach=()):
    """Emailul în format MIME (UTF-8), gata pentru Gmail. `frm` e adresa conectată: Gmail nu lasă alta."""
    msg = EmailMessage(policy=policy.SMTP)
    msg["From"] = formataddr((line(name, 100), frm), charset="utf-8") if line(name, 100) else frm
    msg["To"] = ", ".join(to)
    if cc:
        msg["Cc"] = ", ".join(cc)
    msg["Subject"] = line(subject, 300)
    msg["Date"] = formatdate(usegmt=True)
    msg["Message-ID"] = make_msgid(domain=frm.rpartition("@")[2] or "allboard.ro")
    msg.set_content(str(body or "").replace("\r\n", "\n")[:MAX_TEXT] or " ", charset="utf-8")
    for fn, ctype, data in attach:
        main, _, sub = ctype.partition("/")
        msg.add_attachment(data, maintype=main, subtype=sub, filename=fn)
    return msg.as_bytes()
