#!/usr/bin/env python3
"""Allboard în cloud: aceeași aplicație ca pe laptop, cu login, mai multe firme și baza de date Postgres.

Specificația și pașii de publicare: docs/versiune-cloud.md

    python3 cloud/allboard_cloud.py            # local, cu SQLite în cloud/allboard-cloud.db (doar pentru teste)
    DATABASE_URL=postgresql://... PORT=8080 python3 cloud/allboard_cloud.py   # pe Railway

Granița de securitate:
  • firma vine întotdeauna din sesiunea adminului sau din adresa /f/<firma>/, niciodată din corpul cererii;
  • colaboratorii văd doar ce le dă portal_view() din app/allboard_server.py (aceeași funcție ca pe laptop);
  • toate regulile de rezervări și disponibilitate sunt cele din app/allboard_server.py, refolosite, nu copiate.
"""
import base64
import contextlib
import datetime as dt
import hashlib
import hmac
import http.server
import json
import os
import re
import secrets
import socketserver
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.parse
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
APP_DIR = os.path.join(os.path.dirname(HERE), "app")
sys.path.insert(0, APP_DIR)
import allboard_server as core  # noqa: E402  (aceleași reguli ca pe laptop)

BUILD = "cloud-2026-12-13-1"
PORT = int(os.environ.get("PORT", "8080"))
HOST = os.environ.get("HOST", "0.0.0.0")
DB_URL = os.environ.get("DATABASE_URL") or ("sqlite:///" + os.path.join(HERE, "allboard-cloud.db"))
SETUP_OPEN = os.environ.get("ALLBOARD_SETUP") == "1"
PUBLIC_URL = (os.environ.get("ALLBOARD_PUBLIC_URL") or "").rstrip("/")
# portalul echipei și rezervările pot avea adresele lor (ex. https://team.allboard.ro/<firma>,
# https://book.allboard.ro/<firma>); pe acele adrese nu există nimic din partea de admin
TEAM_URL = (os.environ.get("ALLBOARD_TEAM_URL") or "").rstrip("/")
BOOK_URL = (os.environ.get("ALLBOARD_BOOK_URL") or "").rstrip("/")


def _host_of(url):
    return (urllib.parse.urlsplit(url).hostname or "") if url else ""


TEAM_HOST, BOOK_HOST = _host_of(TEAM_URL), _host_of(BOOK_URL)
SESSION_DAYS = 14
BACKUP_DAYS = 30
PW_ITER = 310000
PW_MIN = 12
MAX_BODY = core.MAX_BODY
SMALL_BODY = 8192
SLUG_RE = re.compile(r"[a-z0-9](?:[a-z0-9-]{1,38}[a-z0-9])")
EMAIL_RE = re.compile(r"[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,24}")


# ================================================================ baza de date
class Conflict(Exception):
    pass


class DB:
    """SQLite (teste, local) sau Postgres (Railway), cu același SQL. Un singur proces, deci un lacăt e de ajuns
    pentru ordinea scrierilor; versiunile din `docs` apără și de două procese pornite simultan la un deploy."""

    def __init__(self, url):
        self.pg = url.startswith(("postgres://", "postgresql://"))
        self.url = url
        self.lock = threading.RLock()
        self.conn = None

    def _connect(self):
        if self.pg:
            import psycopg
            return psycopg.connect(self.url, autocommit=False, connect_timeout=10)
        path = self.url[len("sqlite:///"):]
        c = sqlite3.connect(path, check_same_thread=False, timeout=30)
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA foreign_keys=ON")
        return c

    @contextlib.contextmanager
    def tx(self):
        with self.lock:
            if self.conn is None or (self.pg and (self.conn.closed or self.conn.broken)):
                self.conn = self._connect()
            c = self.conn
            try:
                yield Cur(c, self.pg)
                c.commit()
            except BaseException:
                try:
                    c.rollback()
                except Exception:
                    self.conn = None
                raise


class Cur:
    def __init__(self, conn, pg):
        self.conn, self.pg = conn, pg

    def run(self, sql, params=()):
        if self.pg:
            sql = sql.replace("?", "%s")
        cur = self.conn.cursor()
        cur.execute(sql, params)
        return cur

    def one(self, sql, params=()):
        return self.run(sql, params).fetchone()

    def all(self, sql, params=()):
        return self.run(sql, params).fetchall()


SCHEMA = [
    """CREATE TABLE IF NOT EXISTS tenants (
        id TEXT PRIMARY KEY, slug TEXT UNIQUE NOT NULL, name TEXT NOT NULL, created BIGINT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS users (
        id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(id), email TEXT UNIQUE NOT NULL,
        name TEXT NOT NULL DEFAULT '', pw TEXT NOT NULL, pw_v INTEGER NOT NULL DEFAULT 1,
        role TEXT NOT NULL DEFAULT 'owner', created BIGINT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS sessions (
        key TEXT PRIMARY KEY, kind TEXT NOT NULL, tenant_id TEXT NOT NULL, subject TEXT NOT NULL,
        v TEXT NOT NULL, exp BIGINT NOT NULL)""",
    # version crește la orice scriere; edit_ver doar când salvează adminul (rezervările și disponibilitatea
    # venite din portal nu trebuie să-i dea conflict adminului, serverul le păstrează oricum la salvare)
    """CREATE TABLE IF NOT EXISTS docs (
        tenant_id TEXT NOT NULL REFERENCES tenants(id), name TEXT NOT NULL, body TEXT NOT NULL,
        version BIGINT NOT NULL, edit_ver BIGINT NOT NULL DEFAULT 0, updated BIGINT NOT NULL,
        PRIMARY KEY (tenant_id, name))""",
    """CREATE TABLE IF NOT EXISTS backups (
        tenant_id TEXT NOT NULL REFERENCES tenants(id), day TEXT NOT NULL, body TEXT NOT NULL,
        PRIMARY KEY (tenant_id, day))""",
    """CREATE TABLE IF NOT EXISTS files (
        tenant_id TEXT NOT NULL REFERENCES tenants(id), folder TEXT NOT NULL, name TEXT NOT NULL,
        body TEXT NOT NULL, updated BIGINT NOT NULL, PRIMARY KEY (tenant_id, folder, name))""",
    """CREATE TABLE IF NOT EXISTS audit (
        ts BIGINT NOT NULL, tenant_id TEXT NOT NULL DEFAULT '', who TEXT NOT NULL DEFAULT '',
        action TEXT NOT NULL, ip TEXT NOT NULL DEFAULT '')""",
]

db = None


def init_db(url=None):
    global db
    db = DB(url or DB_URL)
    with db.tx() as c:
        for s in SCHEMA:
            c.run(s)
    return db


def now_s():
    return int(time.time())


def audit(c, tid, who, action, ip=""):
    c.run("INSERT INTO audit (ts, tenant_id, who, action, ip) VALUES (?, ?, ?, ?, ?)", (now_s(), tid or "", who or "", action, ip or ""))


# ---------------------------------------------------------------- documentele firmei
def doc_get(c, tid, name):
    r = c.one("SELECT body, version, edit_ver FROM docs WHERE tenant_id = ? AND name = ?", (tid, name))
    if not r:
        return None, 0, 0
    return json.loads(r[0]), int(r[1]), int(r[2])


def doc_put(c, tid, name, obj, version, edit_bump=False):
    """Scrie doar dacă documentul are încă `version` (0 = nu există). Altfel Conflict."""
    body = obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False)
    if version == 0:
        if c.one("SELECT 1 FROM docs WHERE tenant_id = ? AND name = ?", (tid, name)):
            raise Conflict()
        c.run("INSERT INTO docs (tenant_id, name, body, version, edit_ver, updated) VALUES (?, ?, ?, 1, ?, ?)",
              (tid, name, body, 1 if edit_bump else 0, now_s()))
        return 1
    cur = c.run("UPDATE docs SET body = ?, version = version + 1, edit_ver = edit_ver + ?, updated = ? "
                "WHERE tenant_id = ? AND name = ? AND version = ?",
                (body, 1 if edit_bump else 0, now_s(), tid, name, version))
    if cur.rowcount != 1:
        raise Conflict()
    return version + 1


def backup_today(c, tid):
    """Prima stare din zi rămâne copie de siguranță, ca backup/ de pe laptop. Se păstrează BACKUP_DAYS zile."""
    day = dt.date.today().isoformat()
    if c.one("SELECT 1 FROM backups WHERE tenant_id = ? AND day = ?", (tid, day)):
        return
    r = c.one("SELECT body FROM docs WHERE tenant_id = ? AND name = 'data'", (tid,))
    if r:
        c.run("INSERT INTO backups (tenant_id, day, body) VALUES (?, ?, ?)", (tid, day, r[0]))
    oldest = (dt.date.today() - dt.timedelta(days=BACKUP_DAYS)).isoformat()
    c.run("DELETE FROM backups WHERE tenant_id = ? AND day < ?", (tid, oldest))


def tenant_by_slug(c, slug):
    return c.one("SELECT id, slug, name FROM tenants WHERE slug = ?", (slug,))


class _Rollback(Exception):
    pass


def selftest():
    """La pornire: toate operațiile pe bază, pe o firmă temporară, apoi anulate (rollback). Așa un SQL care
    merge în SQLite dar nu și în Postgres oprește deploy-ul înainte să atingă date reale."""
    tid = "verificare-" + uuid.uuid4().hex
    try:
        with db.tx() as c:
            c.run("INSERT INTO tenants (id, slug, name, created) VALUES (?, ?, ?, ?)", (tid, tid, "verificare", now_s()))
            assert doc_put(c, tid, "data", {"app": "cadru"}, 0, edit_bump=True) == 1
            d, ver, ev = doc_get(c, tid, "data")
            assert d == {"app": "cadru"} and ver == 1 and ev == 1
            backup_today(c, tid)
            assert doc_put(c, tid, "data", json.dumps({"app": "cadru", "x": "ă"}), 1, edit_bump=True) == 2
            try:
                doc_put(c, tid, "data", {"app": "cadru"}, 1)
                raise AssertionError("versiunea veche a trecut")
            except Conflict:
                pass
            assert doc_get(c, tid, "data")[0]["x"] == "ă"
            for body in ("a", "b"):
                c.run("INSERT INTO files (tenant_id, folder, name, body, updated) VALUES (?, ?, ?, ?, ?) "
                      "ON CONFLICT (tenant_id, folder, name) DO UPDATE SET body = excluded.body, updated = excluded.updated",
                      (tid, "contracte", "x.html", body, now_s()))
            assert c.one("SELECT body FROM files WHERE tenant_id = ?", (tid,))[0] == "b"
            tok = sess_new(c, "portal", tid, "p1", "1")
            assert sess_get(c, "portal", tok)["subject"] == "p1"
            audit(c, tid, "verificare", "verificare")
            raise _Rollback()
    except _Rollback:
        pass
    with db.tx() as c:
        assert not c.one("SELECT 1 FROM tenants WHERE id = ?", (tid,))


def with_retry(fn, tries=5):
    for i in range(tries):
        try:
            return fn()
        except Conflict:
            if i == tries - 1:
                raise
            time.sleep(0.05 * (i + 1))


# ================================================================ parole și sesiuni
def pw_hash(pw):
    salt = secrets.token_bytes(16)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, PW_ITER)
    return f"pbkdf2_sha256${PW_ITER}${base64.b64encode(salt).decode()}${base64.b64encode(h).decode()}"


def pw_check(stored, pw):
    try:
        algo, it, salt, want = stored.split("$")
        assert algo == "pbkdf2_sha256"
        want = base64.b64decode(want)
        got = hashlib.pbkdf2_hmac("sha256", pw.encode(), base64.b64decode(salt), int(it), dklen=len(want))
    except Exception:
        return False
    return hmac.compare_digest(got, want)


_DUMMY = pw_hash(secrets.token_hex(8))  # pentru emailuri inexistente: același timp de răspuns


def sess_key(tok):
    return hashlib.sha256(tok.encode()).hexdigest()


def sess_new(c, kind, tid, subject, v):
    tok = secrets.token_urlsafe(32)
    c.run("DELETE FROM sessions WHERE exp < ?", (now_s(),))
    c.run("INSERT INTO sessions (key, kind, tenant_id, subject, v, exp) VALUES (?, ?, ?, ?, ?, ?)",
          (sess_key(tok), kind, tid, subject, str(v), now_s() + SESSION_DAYS * 86400))
    return tok


def sess_get(c, kind, tok):
    if not tok or len(tok) > 100:
        return None
    r = c.one("SELECT tenant_id, subject, v, exp FROM sessions WHERE key = ? AND kind = ?", (sess_key(tok), kind))
    if not r or int(r[3]) < now_s():
        return None
    return {"tid": r[0], "subject": r[1], "v": r[2]}


def sess_drop(c, tok):
    if tok:
        c.run("DELETE FROM sessions WHERE key = ?", (sess_key(tok),))


_fails = {}
_fails_lock = threading.Lock()


def too_many_fails(key):
    now = time.time()
    with _fails_lock:
        lst = [t for t in _fails.get(key, []) if now - t < 900]
        _fails[key] = lst
        return len(lst) >= 10


def note_fail(key):
    with _fails_lock:
        _fails.setdefault(key, []).append(time.time())


# ================================================================ pagini
def app_html():
    with open(core.APP, "rb") as f:
        return f.read()


def page_for(mode, base=""):
    b = app_html()
    attrs = {"admin": b' data-cloud="1"', "portal": b' data-mode="portal"', "booking": b' data-mode="booking"'}[mode]
    if base:
        attrs += b' data-base="' + base.encode() + b'"'
    return b.replace(b'<html lang="ro">', b'<html lang="ro"' + attrs + b'>', 1)


FORM_CSS = """*{box-sizing:border-box}body{margin:0;min-height:100vh;display:grid;place-items:center;font:16px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;background:#f4f3f8;color:#1b1a22}
.card{width:min(420px,calc(100vw - 32px));background:#fff;border:1px solid #e4e2ec;border-radius:16px;padding:28px}
h1{font-size:22px;margin:0 0 4px}p{margin:0 0 18px;color:#5d5a6b;font-size:14px}label{display:block;font-size:13px;font-weight:600;margin:12px 0 4px}
input{width:100%;font:inherit;padding:10px 12px;border:1px solid #d6d3e0;border-radius:10px;background:#fff;color:inherit}
button{margin-top:18px;width:100%;font:inherit;font-weight:600;padding:11px;border:0;border-radius:10px;background:#5b4bd5;color:#fff;cursor:pointer}
button:disabled{opacity:.6}.err{color:#c0392b;font-size:14px;min-height:1.5em;margin-top:10px}.brand{font-weight:800;font-size:20px;margin-bottom:18px}
.hint{font-size:12px;color:#77738a;margin-top:4px}
@media (prefers-color-scheme:dark){body{background:#121118;color:#ecebf2}.card{background:#1b1a23;border-color:#2c2a37}p,.hint{color:#a29fb3}input{background:#121118;border-color:#34313f}}"""

LOGIN_PAGE = """<!doctype html><html lang="ro"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex"><title>Intră în Allboard</title><style>""" + FORM_CSS + """</style></head><body>
<form class="card" id="f"><div class="brand">allboard</div><h1>Intră în cont</h1><p>Contul firmei tale în Allboard.</p>
<label for="e">Email</label><input id="e" type="email" autocomplete="username" required>
<label for="p">Parolă</label><input id="p" type="password" autocomplete="current-password" required>
<button id="b">Intră</button><div class="err" id="x" role="alert"></div></form>
<script>
document.getElementById('f').addEventListener('submit',async ev=>{ev.preventDefault();const b=document.getElementById('b'),x=document.getElementById('x');b.disabled=true;x.textContent='';
try{const r=await fetch('/api/intra',{method:'POST',headers:{'Content-Type':'application/json','X-Cadru':'1'},body:JSON.stringify({email:document.getElementById('e').value,parola:document.getElementById('p').value})});
const j=await r.json().catch(()=>({}));if(r.ok){location.replace('/');return}x.textContent=j.error||'Nu am putut intra.'}catch(e){x.textContent='Nu există conexiune. Încearcă din nou.'}b.disabled=false});
</script></body></html>"""

SETUP_PAGE = """<!doctype html><html lang="ro"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex"><title>Configurare Allboard</title><style>""" + FORM_CSS + """</style></head><body>
<form class="card" id="f"><div class="brand">allboard</div><h1>Prima firmă</h1><p>Creezi firma și contul tău de administrator. Pagina se închide după asta.</p>
<label for="n">Numele firmei</label><input id="n" required maxlength="120">
<label for="s">Adresa firmei în Allboard</label><input id="s" required pattern="[a-z0-9][a-z0-9\\-]{1,38}[a-z0-9]" maxlength="40"><div class="hint">Litere mici, cifre și cratimă. Apare în linkul portalului: /f/<b id="sv">firma</b>/</div>
<label for="u">Numele tău</label><input id="u" required maxlength="120" autocomplete="name">
<label for="e">Email</label><input id="e" type="email" required autocomplete="username">
<label for="p">Parolă</label><input id="p" type="password" required minlength="12" autocomplete="new-password"><div class="hint">Minimum 12 caractere.</div>
<label for="q">Parola, încă o dată</label><input id="q" type="password" required minlength="12" autocomplete="new-password">
<button id="b">Creează firma</button><div class="err" id="x" role="alert"></div></form>
<script>
const $=i=>document.getElementById(i);let touched=false;
const slug=v=>v.normalize('NFD').replace(/[\\u0300-\\u036f]/g,'').toLowerCase().replace(/[^a-z0-9]+/g,'-').replace(/^-+|-+$/g,'').slice(0,40);
$('n').addEventListener('input',()=>{if(!touched){$('s').value=slug($('n').value);$('sv').textContent=$('s').value||'firma'}});
$('s').addEventListener('input',()=>{touched=true;$('sv').textContent=$('s').value||'firma'});
$('f').addEventListener('submit',async ev=>{ev.preventDefault();const x=$('x');x.textContent='';if($('p').value!==$('q').value){x.textContent='Parolele nu sunt la fel.';return}
$('b').disabled=true;try{const r=await fetch('/api/configurare',{method:'POST',headers:{'Content-Type':'application/json','X-Cadru':'1'},body:JSON.stringify({firma:$('n').value,slug:$('s').value,nume:$('u').value,email:$('e').value,parola:$('p').value})});
const j=await r.json().catch(()=>({}));if(r.ok){location.replace('/');return}x.textContent=j.error||'Nu am putut crea firma.'}catch(e){x.textContent='Nu există conexiune. Încearcă din nou.'}$('b').disabled=false});
</script></body></html>"""


# ================================================================ HTTP
FILE_RE = re.compile(r"[\w .,()&+-]{1,120}\.html", re.UNICODE)
PORTAL_RE = re.compile(r"/f/([a-z0-9-]{3,40})(/.*)?")
SLUG_PATH_RE = re.compile(r"/([a-z0-9-]{3,40})(/.*)?")
PORTAL_RESTS = ("", "/", "/portal", "/p/api/")  # ce ține de portalul echipei (restul e rezervări)


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "Allboard"
    sys_version = ""
    timeout = core.CONN_TIMEOUT

    # ---------- utilitare
    def log_message(self, fmt, *args):
        pass

    def log_req(self, code):
        p = self.path.split("?", 1)[0]
        p = re.sub(r"/p/ical/[^/]+", "/p/ical/…", p)  # tokenurile de calendar nu ajung în jurnal
        print(f"{self.command} {p} {code}", flush=True)

    def send_response(self, code, message=None):
        self._code = code
        super().send_response(code, message)

    def end_headers(self):
        for k, v in (("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "no-referrer"),
                     ("Strict-Transport-Security", "max-age=31536000")):
            self.send_header(k, v)
        super().end_headers()

    def ip(self):
        xff = self.headers.get("X-Forwarded-For") or ""
        return (xff.split(",")[-1].strip() if xff else self.client_address[0])[:64]

    def https(self):
        return self.headers.get("X-Forwarded-Proto") == "https"

    def origin(self):
        if PUBLIC_URL:
            return PUBLIC_URL
        host = re.sub(r"[^A-Za-z0-9.:-]", "", self.headers.get("Host") or "localhost")
        return ("https://" if self.https() else "http://") + host

    def host(self):
        return (self.headers.get("Host") or "").split(":")[0].strip().lower()

    def site_role(self):
        """Pe ce adresă a venit cererea: team (portal), book (rezervări) sau admin."""
        h = self.host()
        if TEAM_HOST and h == TEAM_HOST:
            return "team"
        if BOOK_HOST and h == BOOK_HOST:
            return "book"
        return "admin"

    def cookie_val(self, name):
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == name:
                return v
        return ""

    def set_cookie(self, name, value, max_age, path="/", same="Lax"):
        flags = f"; HttpOnly; SameSite={same}; Path={path}" + ("; Secure" if self.https() else "")
        return ("Set-Cookie", f"{name}={value}; Max-Age={max_age}{flags}")

    def send_bytes(self, code, body, ctype, headers=()):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_json(self, code, obj, headers=()):
        self.send_bytes(code, json.dumps(obj, ensure_ascii=False).encode(), "application/json; charset=utf-8", headers)

    def send_html(self, body, headers=(), robots=True):
        h = [("X-Frame-Options", "DENY")] + ([("X-Robots-Tag", "noindex")] if robots else []) + list(headers)
        self.send_bytes(200, body if isinstance(body, bytes) else body.encode(), "text/html; charset=utf-8", h)

    def redirect(self, to, headers=()):
        self.send_response(302)
        self.send_header("Location", to)
        self.send_header("Content-Length", "0")
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()

    def not_found(self):
        self.send_json(404, {"error": "Nu există"})

    def body(self, limit):
        n = int(self.headers.get("Content-Length") or 0)
        if n < 0 or n > limit:
            raise ValueError("Cerere prea mare")
        return self.rfile.read(n)

    def json_body(self, limit=SMALL_BODY):
        if (self.headers.get("Content-Type") or "").split(";")[0].strip() != "application/json":
            raise ValueError("Cerere invalidă")
        return json.loads(self.body(limit) or b"null")

    # ---------- sesiunea adminului
    def admin(self):
        """(tenant_id, tenant_name, slug, user_id, email) sau None."""
        tok = self.cookie_val("ab_a")
        if not tok:
            return None
        with db.tx() as c:
            s = sess_get(c, "admin", tok)
            if not s:
                return None
            u = c.one("SELECT u.id, u.email, u.pw_v, t.id, t.name, t.slug FROM users u JOIN tenants t ON t.id = u.tenant_id "
                      "WHERE u.id = ?", (s["subject"],))
        if not u or str(u[2]) != s["v"] or u[3] != s["tid"]:
            return None
        return {"tid": u[3], "name": u[4], "slug": u[5], "uid": u[0], "email": u[1]}

    def api_admin(self):
        """Adminul logat, doar pentru cereri făcute de aplicație (antetul X-Cadru nu poate fi trimis de alt site)."""
        if self.headers.get("X-Cadru") != "1":
            self.send_json(403, {"error": "Cerere refuzată"})
            return None
        a = self.admin()
        if not a:
            self.send_json(401, {"error": "Sesiunea a expirat. Intră din nou."})
            return None
        return a

    # ---------- rutare
    def handle_one_request(self):
        self._code = 0
        try:
            super().handle_one_request()
        finally:
            if getattr(self, "command", None) and self._code:
                self.log_req(self._code)

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        try:
            self.route_get()
        except Exception as e:  # o eroare nu are voie să arate detalii interne
            print("Eroare:", type(e).__name__, e, flush=True)
            self.send_json(500, {"error": "Eroare pe server. Încearcă din nou."})

    def do_POST(self):
        try:
            self.route_post()
        except Exception as e:
            print("Eroare:", type(e).__name__, e, flush=True)
            self.send_json(500, {"error": "Eroare pe server. Încearcă din nou."})

    def do_PUT(self):
        try:
            self.route_put()
        except Exception as e:
            print("Eroare:", type(e).__name__, e, flush=True)
            self.send_json(500, {"error": "Eroare pe server. Încearcă din nou."})

    def route_get(self):
        path = self.path.split("?", 1)[0]
        if path == "/healthz":
            with db.tx() as c:
                c.one("SELECT 1")
            return self.send_bytes(200, b"ok", "text/plain")
        if path == "/robots.txt":
            return self.send_bytes(200, b"User-agent: *\nDisallow: /\n", "text/plain")
        role = self.site_role()
        if role != "admin":
            m = SLUG_PATH_RE.fullmatch(path)
            if not m:
                return self.not_found()
            return self.portal_get(m.group(1), m.group(2) or "", f"/{m.group(1)}", role)
        m = PORTAL_RE.fullmatch(path)
        if m:
            rest = m.group(2) or ""
            # adresele vechi /f/<firma>/ duc la adresele noi, dacă există; API-urile merg în continuare
            if TEAM_URL and rest in ("/", "/portal"):
                return self.redirect(f"{TEAM_URL}/{m.group(1)}/")
            if BOOK_URL and rest == "/rezerva":
                return self.redirect(f"{BOOK_URL}/{m.group(1)}")
            return self.portal_get(m.group(1), rest, f"/f/{m.group(1)}", "f")
        if path == "/intra":
            if self.admin():
                return self.redirect("/")
            return self.send_html(LOGIN_PAGE)
        if path == "/iesi":
            tok = self.cookie_val("ab_a")
            a = self.admin()
            with db.tx() as c:
                sess_drop(c, tok)
                if a:
                    audit(c, a["tid"], a["email"], "iesire", self.ip())
            return self.redirect("/intra", [self.set_cookie("ab_a", "", 0)])
        if path == "/configurare":
            if not self.setup_open():
                return self.not_found()
            return self.send_html(SETUP_PAGE)
        if path in ("/", "/Allboard.html"):
            if not self.admin():
                with db.tx() as c:
                    any_tenant = c.one("SELECT 1 FROM tenants")
                return self.redirect("/configurare" if not any_tenant and SETUP_OPEN else "/intra")
            return self.send_html(page_for("admin"))
        if path.startswith("/api/"):
            return self.api_get(path)
        return self.not_found()

    def route_post(self):
        path = self.path.split("?", 1)[0]
        role = self.site_role()
        if role != "admin":
            m = SLUG_PATH_RE.fullmatch(path)
            if not m:
                return self.not_found()
            return self.portal_post(m.group(1), m.group(2) or "", f"/{m.group(1)}", role)
        m = PORTAL_RE.fullmatch(path)
        if m:
            return self.portal_post(m.group(1), m.group(2) or "", f"/f/{m.group(1)}", "f")
        if path == "/api/intra":
            return self.login()
        if path == "/api/configurare":
            return self.setup_firm()
        if path == "/anaf":
            if not self.api_admin():
                return
            return self.anaf()
        if path in ("/api/tunnel/start", "/api/tunnel/stop"):  # în cloud linkul e mereu pornit
            if not self.api_admin():
                return
            return self.send_json(200, {"ok": True})
        return self.not_found()

    def route_put(self):
        path = self.path.split("?", 1)[0]
        if self.site_role() != "admin":
            return self.not_found()
        a = self.api_admin()
        if not a:
            return
        if path == "/api/data":
            return self.save(a)
        if path == "/api/file":
            return self.save_file(a)
        return self.not_found()

    # ---------- configurarea primei firme
    def setup_open(self):
        if not SETUP_OPEN:
            return False
        with db.tx() as c:
            return not c.one("SELECT 1 FROM tenants")

    def setup_firm(self):
        if self.headers.get("X-Cadru") != "1" or not self.setup_open():
            return self.not_found()
        try:
            req = self.json_body()
            firma, slug = str(req.get("firma", "")).strip()[:120], str(req.get("slug", "")).strip().lower()
            nume, email, pw = str(req.get("nume", "")).strip()[:120], str(req.get("email", "")).strip().lower(), str(req.get("parola", ""))
        except Exception:
            return self.send_json(400, {"error": "Cerere invalidă"})
        if not firma or not nume:
            return self.send_json(400, {"error": "Completează numele firmei și numele tău."})
        if not SLUG_RE.fullmatch(slug):
            return self.send_json(400, {"error": "Adresa firmei: 3–40 de litere mici, cifre sau cratimă."})
        if not EMAIL_RE.fullmatch(email):
            return self.send_json(400, {"error": "Emailul nu pare corect."})
        if len(pw) < PW_MIN:
            return self.send_json(400, {"error": f"Parola trebuie să aibă minimum {PW_MIN} caractere."})
        h = pw_hash(pw)
        with db.tx() as c:
            if c.one("SELECT 1 FROM tenants"):
                return self.not_found()
            tid, uid = str(uuid.uuid4()), str(uuid.uuid4())
            c.run("INSERT INTO tenants (id, slug, name, created) VALUES (?, ?, ?, ?)", (tid, slug, firma, now_s()))
            c.run("INSERT INTO users (id, tenant_id, email, name, pw, pw_v, role, created) VALUES (?, ?, ?, ?, ?, 1, 'owner', ?)",
                  (uid, tid, email, nume, h, now_s()))
            tok = sess_new(c, "admin", tid, uid, 1)
            audit(c, tid, email, "configurare", self.ip())
        return self.send_json(200, {"ok": True}, [self.set_cookie("ab_a", tok, SESSION_DAYS * 86400)])

    # ---------- login admin
    def login(self):
        ip = self.ip()
        if self.headers.get("X-Cadru") != "1":
            return self.send_json(403, {"error": "Cerere refuzată"})
        try:
            req = self.json_body(4096)
            email, pw = str(req.get("email", "")).strip().lower()[:254], str(req.get("parola", ""))[:1024]
        except Exception:
            return self.send_json(400, {"error": "Cerere invalidă"})
        if too_many_fails("ip:" + ip) or too_many_fails("em:" + email):
            return self.send_json(429, {"error": "Prea multe încercări. Mai încearcă peste 15 minute."})
        with db.tx() as c:
            u = c.one("SELECT id, tenant_id, pw, pw_v FROM users WHERE email = ?", (email,))
        ok = pw_check(u[2] if u else _DUMMY, pw) and bool(u) and bool(pw)
        if not ok:
            note_fail("ip:" + ip)
            note_fail("em:" + email)
            with db.tx() as c:
                audit(c, u[1] if u else "", email, "login-esuat", ip)
            time.sleep(0.4)
            return self.send_json(401, {"error": "Email sau parolă greșită."})
        with db.tx() as c:
            tok = sess_new(c, "admin", u[1], u[0], u[3])
            audit(c, u[1], email, "login", ip)
        return self.send_json(200, {"ok": True}, [self.set_cookie("ab_a", tok, SESSION_DAYS * 86400)])

    # ---------- API admin
    def api_get(self, path):
        a = self.api_admin()
        if not a:
            return
        tid = a["tid"]
        if path == "/api/ping":
            with db.tx() as c:
                has = bool(c.one("SELECT 1 FROM docs WHERE tenant_id = ? AND name = 'data'", (tid,)))
            return self.send_json(200, {"ok": True, "app": "allboard", "build": BUILD, "mode": "server", "cloud": True,
                                        "folder": a["name"], "user": a["email"], "hasData": has})
        if path == "/api/data":
            with db.tx() as c:
                d, _, ev = doc_get(c, tid, "data")
            if d is None:
                return self.send_json(404, {"error": "Nu există date încă"})
            return self.send_json(200, d, [("X-Versiune", str(ev))])
        if path == "/api/bookings":
            with db.tx() as c:
                log, _, _ = doc_get(c, tid, "bookings")
            return self.send_json(200, {"items": log or []})
        if path == "/api/disponibilitate":
            with db.tx() as c:
                d, _, _ = doc_get(c, tid, "data")
            return self.send_json(200, {"avail": (d or {}).get("avail") or {}})
        if path == "/api/status":
            url = f"{TEAM_URL}/{a['slug']}" if TEAM_URL else f"{self.origin()}/f/{a['slug']}"
            book = f"{BOOK_URL}/{a['slug']}" if BOOK_URL else url + "/rezerva"
            return self.send_json(200, {"tunnel": "on", "url": url, "bookUrl": book, "error": "", "local": url,
                                        "hasCloudflared": True, "cloud": True})
        return self.not_found()

    def save(self, a):
        tid = a["tid"]
        try:
            raw = self.body(MAX_BODY)
            data = json.loads(raw)
            if not isinstance(data, dict) or data.get("app") != "cadru":
                raise ValueError
        except Exception:
            return self.send_json(400, {"error": "Nu sunt date Allboard"})
        hv = self.headers.get("X-Versiune")
        # importul din Setări înlocuiește tot, inclusiv disponibilitatea: fișierul de pe laptop e sursa
        imp = self.headers.get("X-Import") == "1"
        with db.tx() as c:
            cur, ver, ev = doc_get(c, tid, "data")
            if cur is not None and (hv is None or not hv.isdigit() or int(hv) != ev):
                return self.send_json(409, {"error": "Altcineva din firmă a salvat între timp.", "conflict": True})
            log, _, _ = doc_get(c, tid, "bookings")
            changed = core.merge_for_save(data, None if imp else cur, log or [])
            backup_today(c, tid)
            if imp and cur is not None:
                # starea dinaintea importului rămâne copia zilei, ca să se poată reveni
                c.run("INSERT INTO backups (tenant_id, day, body) VALUES (?, ?, ?) "
                      "ON CONFLICT (tenant_id, day) DO UPDATE SET body = excluded.body",
                      (tid, dt.date.today().isoformat(), json.dumps(cur, ensure_ascii=False)))
            doc_put(c, tid, "data", json.dumps(data, ensure_ascii=False) if changed else raw.decode("utf-8"), ver, edit_bump=True)
            if cur is None or imp:
                audit(c, tid, a["email"], "import-date", self.ip())
        return self.send_json(200, {"ok": True, "ver": ev + 1}, [("X-Versiune", str(ev + 1))])

    def save_file(self, a):
        try:
            req = json.loads(self.body(MAX_BODY))
            parts = req.get("path") or []
            ok = (len(parts) == 2 and parts[0] in ("contracte", "facturi") and FILE_RE.fullmatch(parts[1]) and ".." not in parts[1])
        except Exception:
            ok = False
        if not ok:
            return self.send_json(400, {"error": "Cale nepermisă"})
        with db.tx() as c:
            c.run("INSERT INTO files (tenant_id, folder, name, body, updated) VALUES (?, ?, ?, ?, ?) "
                  "ON CONFLICT (tenant_id, folder, name) DO UPDATE SET body = excluded.body, updated = excluded.updated",
                  (a["tid"], parts[0], parts[1], str(req.get("content", "")), now_s()))
        return self.send_json(200, {"ok": True})

    def anaf(self):
        try:
            payload = json.loads(self.body(4096))
            assert isinstance(payload, list) and 0 < len(payload) <= 10
            clean = [{"cui": int(x["cui"]), "data": str(x["data"])[:10]} for x in payload]
        except Exception:
            return self.send_json(400, {"error": "Cerere invalidă"})
        try:
            data = core.ask_anaf(json.dumps(clean).encode())
            json.loads(data)
        except urllib.error.HTTPError as e:
            return self.send_json(502, {"error": f"ANAF a răspuns cu eroarea {e.code}"})
        except Exception:
            return self.send_json(502, {"error": "ANAF nu răspunde acum. Încearcă din nou."})
        return self.send_bytes(200, data, "application/json; charset=utf-8")

    # ---------- portalul echipei și rezervările, pe adresa firmei
    def tenant(self, slug):
        with db.tx() as c:
            t = tenant_by_slug(c, slug)
        return {"tid": t[0], "slug": t[1], "name": t[2]} if t else None

    def tenant_data(self, tid):
        with db.tx() as c:
            d, _, _ = doc_get(c, tid, "data")
        return d

    def member(self, t):
        """(date, colaborator) pentru sesiunea de portal, doar dacă sesiunea e a acestei firme."""
        with db.tx() as c:
            s = sess_get(c, "portal", self.cookie_val("ab_p"))
        if not s or s["tid"] != t["tid"]:
            return None, None
        d = self.tenant_data(t["tid"]) or {}
        m = next((x for x in d.get("team", []) if x.get("id") == s["subject"]), None)
        if not m or not m.get("auth") or str(m["auth"].get("v")) != s["v"]:
            return d, None
        return d, m

    def portal_cookie(self, base, tok, max_age):
        return self.set_cookie("ab_p", tok, max_age, path=base, same="Strict")

    @staticmethod
    def allowed(role, rest):
        """Pe team.* merge doar portalul, pe book.* doar rezervările; pe /f/<firma>/ amândouă."""
        if role == "f":
            return True
        is_portal = rest in PORTAL_RESTS[:3] or rest.startswith("/p/")
        if role == "team":
            return is_portal
        return not is_portal or rest in ("", "/")

    def portal_get(self, slug, rest, base, role):
        if not self.allowed(role, rest):
            return self.not_found()
        t = self.tenant(slug)
        if not t:
            return self.not_found()
        if role == "book" and rest in ("", "/"):
            return self.send_html(page_for("booking", base))
        if rest == "":
            return self.redirect(base + "/")
        if rest in ("/", "/portal"):
            return self.send_html(page_for("portal", base))
        if rest == "/rezerva":
            if role == "team":
                return self.not_found()
            return self.send_html(page_for("booking", base))
        if rest == "/b/api/config":
            return self.send_json(200, core.booking_public(self.tenant_data(t["tid"]) or {}))
        if rest == "/b/api/slots":
            q = urllib.parse.parse_qs(self.path.partition("?")[2])
            d = self.tenant_data(t["tid"]) or {}
            bt = core.book_type(d, (q.get("type") or [""])[0]) if (d.get("booking") or {}).get("enabled") else None
            if not bt:
                return self.send_json(404, {"error": "Tipul de programare nu e disponibil"})
            return self.send_json(200, {"days": core.book_slots(d, bt, (q.get("city") or [""])[0])})
        if rest == "/p/api/brand":
            d = self.tenant_data(t["tid"]) or {}
            b = d.get("brand") or {}
            return self.send_json(200, {"studio": {"nume": (d.get("studio") or {}).get("nume", "")},
                                        "brand": {k: b.get(k, "") for k in ("logo", "logoDark", "accent", "font")}})
        if rest == "/p/api/me":
            d, m = self.member(t)
            if not m:
                return self.send_json(401, {"error": "Nu ești logat"})
            return self.send_json(200, core.portal_view(d, m["id"]))
        mt = re.fullmatch(r"/p/ical/([A-Za-z0-9_-]{20,80})\.ics", rest)
        if mt:
            d = self.tenant_data(t["tid"]) or {}
            m = next((x for x in d.get("team", []) if x.get("icalToken") and hmac.compare_digest(x["icalToken"], mt.group(1)) and x.get("auth")), None)
            if not m:
                return self.not_found()
            return self.send_bytes(200, core.ical_for(d, m), "text/calendar; charset=utf-8")
        return self.not_found()

    def portal_post(self, slug, rest, base, role):
        if not self.allowed(role, rest):
            return self.not_found()
        t = self.tenant(slug)
        if not t:
            return self.not_found()
        if rest == "/b/api/rezerva":
            return self.book(t)
        if rest == "/p/api/login":
            ip = self.ip()
            if core.too_many_fails(ip):
                return self.send_json(429, {"error": "Prea multe încercări. Mai încearcă peste 15 minute."})
            try:
                req = json.loads(self.body(core.LOGIN_MAX_BODY))
                user, pw = str(req.get("user", "")).strip().lower(), str(req.get("pass", ""))
            except Exception:
                return self.send_json(400, {"error": "Cerere invalidă"})
            d = self.tenant_data(t["tid"]) or {}
            m = next((x for x in d.get("team", []) if (x.get("login") or "").lower() == user and x.get("auth")), None)
            if not m or not pw or not core.check_password(m, pw):
                core.note_fail(ip)
                time.sleep(0.6)
                return self.send_json(401, {"error": "Utilizator sau parolă greșită"})
            with db.tx() as c:
                tok = sess_new(c, "portal", t["tid"], m["id"], m["auth"].get("v"))
            return self.send_json(200, {"ok": True}, [self.portal_cookie(base, tok, SESSION_DAYS * 86400)])
        if rest == "/p/api/disponibilitate":
            _, m = self.member(t)
            if not m:
                return self.send_json(401, {"error": "Sesiunea a expirat. Intră din nou."})
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if (self.headers.get("Content-Type") or "").split(";")[0].strip() != "application/json":
                    return self.send_json(415, {"error": "Cerere invalidă"})
                if n <= 0 or n > core.AVAIL_MAX_BODY:
                    return self.send_json(413, {"error": "Cerere prea mare"})
                req = json.loads(self.rfile.read(n))
                core.avail_clean(req)

                def commit():
                    with db.tx() as c:
                        d, ver, _ = doc_get(c, t["tid"], "data")
                        if d is None:
                            raise core.BookError(503, "Studioul nu e disponibil acum")
                        mine = core.avail_apply(d, m["id"], req)
                        doc_put(c, t["tid"], "data", d, ver)
                        return mine
                return self.send_json(200, {"ok": True, "avail": with_retry(commit)})
            except core.BookError as e:
                return self.send_json(e.code, {"error": e.msg})
            except (ValueError, Conflict):
                return self.send_json(400, {"error": "Cerere invalidă"})
        if rest == "/p/api/logout":
            with db.tx() as c:
                sess_drop(c, self.cookie_val("ab_p"))
            return self.send_json(200, {"ok": True}, [self.portal_cookie(base, "", 0)])
        return self.not_found()

    def book(self, t):
        if core.book_too_many(self.ip()):
            return self.send_json(429, {"error": "Prea multe încercări. Mai încearcă peste o oră."})
        if (self.headers.get("Content-Type") or "").split(";")[0].strip() != "application/json":
            return self.send_json(415, {"error": "Cerere invalidă"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0 or n > core.BOOK_MAX_BODY:
                return self.send_json(413, {"error": "Cerere prea mare"})
            req = json.loads(self.rfile.read(n))
            if isinstance(req, dict) and req.get("website"):  # câmp ascuns: îl completează doar roboții
                return self.send_json(200, {"ok": True, "state": "confirmata"})
            prep = core.book_prepare(req)

            def commit():
                with db.tx() as c:
                    d, ver, _ = doc_get(c, t["tid"], "data")
                    if d is None:
                        raise core.BookError(503, "Rezervările nu sunt disponibile acum")
                    log, lver, _ = doc_get(c, t["tid"], "bookings")
                    log = log or []
                    reply, wrote = core.book_apply(d, log, req, prep, dt.datetime.now())
                    if wrote:
                        doc_put(c, t["tid"], "data", d, ver)
                        doc_put(c, t["tid"], "bookings", log, lver)
                    return reply
            return self.send_json(200, with_retry(commit))
        except core.BookError as e:
            return self.send_json(e.code, {"error": e.msg})
        except (ValueError, Conflict):
            return self.send_json(400, {"error": "Cerere invalidă"})


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def main():
    init_db()
    selftest()
    srv = Server((HOST, PORT), Handler)
    kind = "Postgres" if db.pg else "SQLite"
    print(f"Allboard cloud {BUILD}: http://{HOST}:{PORT}/ ({kind}{', configurare deschisă' if SETUP_OPEN else ''})", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
