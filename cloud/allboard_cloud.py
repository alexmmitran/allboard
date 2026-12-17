#!/usr/bin/env python3
"""Allboard în cloud: aceeași aplicație ca pe laptop, cu login, mai multe firme și baza de date Postgres.

Specificația și pașii de publicare: docs/versiune-cloud.md

    python3 cloud/allboard_cloud.py            # local, cu SQLite în cloud/allboard-cloud.db (doar pentru teste)
    DATABASE_URL=postgresql://... PORT=8080 python3 cloud/allboard_cloud.py   # pe Railway

Granița de securitate:
  • firma vine întotdeauna din sesiunea adminului sau din adresa /f/<firma>/, niciodată din corpul cererii;
  • colaboratorii văd doar ce le dă portal_view() din app/allboard_server.py (aceeași funcție ca pe laptop);
  • toate regulile de rezervări și disponibilitate sunt cele din app/allboard_server.py, refolosite, nu copiate;
  • o firmă intră în aplicație, în portal și pe pagina de rezervări doar cu acces activ (beta sau plătit),
    acordat din panoul platformei (/dashboard), pe care îl văd doar emailurile din ALLBOARD_PLATFORM_ADMINS.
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
sys.path.insert(0, HERE)
import client_portal as cp  # noqa: E402  (regulile portalului de clienți)
import client_mail as cm  # noqa: E402  (emailurile cu noutăți)
import meta_leads as ml  # noqa: E402  (lead-urile din reclamele Facebook și Instagram)

BUILD = "cloud-2026-12-16-3"
PORT = int(os.environ.get("PORT", "8080"))
HOST = os.environ.get("HOST", "0.0.0.0")
DB_URL = os.environ.get("DATABASE_URL") or ("sqlite:///" + os.path.join(HERE, "allboard-cloud.db"))
SETUP_OPEN = os.environ.get("ALLBOARD_SETUP") == "1"
PUBLIC_URL = (os.environ.get("ALLBOARD_PUBLIC_URL") or "").rstrip("/")
# portalul echipei și rezervările pot avea adresele lor (ex. https://team.allboard.ro/<firma>,
# https://book.allboard.ro/<firma>, https://client.allboard.ro/<firma>); pe acele adrese nu există nimic din partea de admin
TEAM_URL = (os.environ.get("ALLBOARD_TEAM_URL") or "").rstrip("/")
BOOK_URL = (os.environ.get("ALLBOARD_BOOK_URL") or "").rstrip("/")
CLIENT_URL = (os.environ.get("ALLBOARD_CLIENT_URL") or "").rstrip("/")


def _host_of(url):
    return (urllib.parse.urlsplit(url).hostname or "") if url else ""


TEAM_HOST, BOOK_HOST, CLIENT_HOST = _host_of(TEAM_URL), _host_of(BOOK_URL), _host_of(CLIENT_URL)
# cine vede panoul platformei (conturi, pachete, acces): emailuri de login, separate prin virgulă
PLATFORM_ADMINS = {e.strip().lower() for e in (os.environ.get("ALLBOARD_PLATFORM_ADMINS") or "").split(",") if e.strip()}
CONTACT_EMAIL = (os.environ.get("ALLBOARD_CONTACT_EMAIL") or "").strip()
# emailurile cu noutăți pentru clienți (cloud/trimite_email.gs). FROM pe ambele servicii: spune că există emailuri;
# URL și KEY doar la „app”, singurul care trimite
MAIL_FROM = (os.environ.get("ALLBOARD_MAIL_FROM") or "").strip()
MAIL_URL = (os.environ.get("ALLBOARD_MAIL_URL") or "").strip()
MAIL_KEY = (os.environ.get("ALLBOARD_MAIL_KEY") or "").strip()
MAIL_WAIT = int(os.environ.get("ALLBOARD_MAIL_WAIT") or 1800)  # liniște înainte de trimitere, ca schimbările să se adune
MAIL_TICK = float(os.environ.get("ALLBOARD_MAIL_TICK") or 60)
MAIL_MAX_WAIT, MAIL_TRIES = 3 * 3600, 6
MAIL_PER_FIRM = 40  # emailuri pe zi ale unei firme: Gmailul comun lasă cam 100 în total
MAIL_ON = bool(MAIL_FROM and (CLIENT_URL or PUBLIC_URL))
MAIL_SENDS = bool(MAIL_ON and MAIL_KEY and re.match(r"https://|http://127\.0\.0\.1[:/]", MAIL_URL))
# lead-urile din reclamele Meta (cloud/meta_leads.py, docs/integrare-meta-lead-ads.md). Doar la „app”. Fără cele patru
# chei, funcția nu există: nici în Setări, nici pe server
_meta_env = {k: (os.environ.get("ALLBOARD_META_" + k) or "").strip() for k in ("APP_ID", "APP_SECRET", "VERIFY_TOKEN", "KEY", "CONFIG_ID", "VERSION", "TEST_URL")}
META_KEY, META_VERIFY, META_CONFIG = _meta_env["KEY"], _meta_env["VERIFY_TOKEN"], _meta_env["CONFIG_ID"]
META_ON = bool(ml.ID_RE.fullmatch(_meta_env["APP_ID"]) and _meta_env["APP_SECRET"] and len(META_VERIFY) >= 16 and len(META_KEY) >= 32)
# până la aprobarea Meta (App Review) se pot conecta doar oamenii cu rol în aplicația Meta, deci ecranul îl vede doar
# adminul platformei; cu ALLBOARD_META_OPEN=1, toate firmele
META_OPEN = os.environ.get("ALLBOARD_META_OPEN") == "1"
META_TICK = float(os.environ.get("ALLBOARD_META_TICK") or 15)
META_SYNC = int(os.environ.get("ALLBOARD_META_SYNC") or 1800)  # la cât timp căutăm lead-uri pe care webhook-ul nu le-a adus
META_BACKOFF = int(os.environ.get("ALLBOARD_META_BACKOFF") or 60)
META_TRIES = 28  # 1, 2, 4… minute, apoi din oră în oră: cam o zi
META_BODY = 1024 * 1024  # Meta trimite cel mult 1.000 de anunțuri odată
_meta_test = _meta_env["TEST_URL"] if re.fullmatch(r"http://127\.0\.0\.1:\d+", _meta_env["TEST_URL"]) else ""
META = ml.Graph(_meta_env["APP_ID"], _meta_env["APP_SECRET"], _meta_env["VERSION"] if re.fullmatch(r"v\d+\.\d+", _meta_env["VERSION"]) else ml.VERSION,
                _meta_test or ml.GRAPH, _meta_test or ml.DIALOG) if META_ON else None
SITE_URL = (os.environ.get("ALLBOARD_SITE_URL") or "https://allboard.ro").rstrip("/")
PLANS = {"start": ("Start", 15), "echipa": ("Echipă", 25), "agentie": ("Agenție", 40)}
META_PLANS = ("echipa", "agentie")  # pachetele cu lead-uri din Facebook și Instagram; valabil și în beta
STATES = {"asteapta": "Așteaptă", "beta": "Beta gratuit", "platit": "Plătit", "expirat": "Expirat", "suspendat": "Suspendat"}
# adrese pe care nu le poate lua o firmă: se văd în linkuri sau sunt pagini ale aplicației
RESERVED_SLUGS = {"api", "app", "admin", "book", "team", "demo", "www", "mail", "intra", "iesi", "configurare",
                  "inregistrare", "platforma", "dashboard", "healthz", "static", "assets", "allboard", "rezerva", "portal", "suport",
                  "client", "clienti"}
SESSION_DAYS = 14
INVITE_DAYS = 14  # cât e valabil linkul unei invitații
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
    # accesul fiecărei firme: status asteapta | beta | platit | suspendat; until = ultima zi cu acces (gol = fără limită)
    """CREATE TABLE IF NOT EXISTS accounts (
        tenant_id TEXT PRIMARY KEY REFERENCES tenants(id), plan TEXT NOT NULL DEFAULT 'echipa',
        status TEXT NOT NULL DEFAULT 'asteapta', until TEXT NOT NULL DEFAULT '', info TEXT NOT NULL DEFAULT '{}',
        note TEXT NOT NULL DEFAULT '', created BIGINT NOT NULL, updated BIGINT NOT NULL)""",
    # coada emailurilor către clienți: due = când pleacă următorul (0 = nimic de trimis), first = prima noutate din el,
    # upto = până la ce noutate s-a trimis, token = cheia linkului „Nu mai vreau emailuri”
    """CREATE TABLE IF NOT EXISTS client_mail (
        tenant_id TEXT NOT NULL REFERENCES tenants(id), acc TEXT NOT NULL, due BIGINT NOT NULL DEFAULT 0,
        first BIGINT NOT NULL DEFAULT 0, upto TEXT NOT NULL DEFAULT '', tries INTEGER NOT NULL DEFAULT 0,
        token TEXT UNIQUE NOT NULL, PRIMARY KEY (tenant_id, acc))""",
    # invitațiile date din /dashboard: un link de o singură folosire, care dă direct acces beta. used/revoked/sent = momentul sau 0
    """CREATE TABLE IF NOT EXISTS invites (
        id TEXT PRIMARY KEY, token TEXT UNIQUE NOT NULL, email TEXT NOT NULL DEFAULT '', firma TEXT NOT NULL DEFAULT '',
        plan TEXT NOT NULL DEFAULT 'echipa', until TEXT NOT NULL DEFAULT '', created BIGINT NOT NULL, exp BIGINT NOT NULL,
        used BIGINT NOT NULL DEFAULT 0, tenant_id TEXT NOT NULL DEFAULT '', revoked BIGINT NOT NULL DEFAULT 0, sent BIGINT NOT NULL DEFAULT 0)""",
    # paginile de Facebook conectate. O pagină e a unei singure firme. token = criptat (gol: Facebook a retras accesul, firma
    # trebuie să reconecteze); all_forms/forms = ce formulare intră în CRM; synced = până când am verificat că nu lipsește nimic
    """CREATE TABLE IF NOT EXISTS meta_pages (
        page_id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(id), name TEXT NOT NULL DEFAULT '',
        token TEXT NOT NULL DEFAULT '', fb_user TEXT NOT NULL DEFAULT '', all_forms INTEGER NOT NULL DEFAULT 1, forms TEXT NOT NULL DEFAULT '[]',
        err TEXT NOT NULL DEFAULT '', err_at BIGINT NOT NULL DEFAULT 0, synced BIGINT NOT NULL DEFAULT 0,
        next_sync BIGINT NOT NULL DEFAULT 0, last_lead BIGINT NOT NULL DEFAULT 0, created BIGINT NOT NULL)""",
    # lead-urile anunțate de Meta, doar cu id-uri (fără date personale): nou | gata | ignorat (formular nebifat) | esuat.
    # Cheia e și garanția că un lead intră o singură dată
    """CREATE TABLE IF NOT EXISTS meta_jobs (
        tenant_id TEXT NOT NULL REFERENCES tenants(id), lead_id TEXT NOT NULL, page_id TEXT NOT NULL, form_id TEXT NOT NULL DEFAULT '',
        state TEXT NOT NULL DEFAULT 'nou', due BIGINT NOT NULL DEFAULT 0, tries INTEGER NOT NULL DEFAULT 0, err TEXT NOT NULL DEFAULT '',
        at BIGINT NOT NULL, PRIMARY KEY (tenant_id, lead_id))""",
    "CREATE INDEX IF NOT EXISTS meta_jobs_due ON meta_jobs (state, due)",
    # paginile din care alege firma, după ce s-a întors de la Facebook; criptate, cel mult o oră
    """CREATE TABLE IF NOT EXISTS meta_pick (
        tenant_id TEXT PRIMARY KEY REFERENCES tenants(id), fb_user TEXT NOT NULL DEFAULT '', body TEXT NOT NULL, exp BIGINT NOT NULL)""",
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
        # firmele de dinainte de abonamente (SpaceSheep) primesc beta, ca să nu rămână pe dinafară. Doar o dată, cât timp
        # nu există niciun cont: după aceea, o firmă fără rând în accounts așteaptă aprobarea, ca oricare alta
        if not c.one("SELECT 1 FROM accounts"):
            c.run("INSERT INTO accounts (tenant_id, plan, status, until, info, note, created, updated) "
                  "SELECT id, 'agentie', 'beta', '', '{}', 'Cont existent înainte de abonamente', created, ? FROM tenants "
                  "WHERE true ON CONFLICT (tenant_id) DO NOTHING", (now_s(),))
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


def today_ro():
    """Ziua de azi în România (accesul ține până la sfârșitul zilei din „until”)."""
    try:
        from zoneinfo import ZoneInfo
        return dt.datetime.now(ZoneInfo("Europe/Bucharest")).date()
    except Exception:
        return (dt.datetime.utcnow() + dt.timedelta(hours=2)).date()


def access_state(status, until):
    """(are acces, starea afișată). Beta fără dată nu expiră; plătit are mereu dată."""
    if status == "suspendat":
        return False, "suspendat"
    if status not in ("beta", "platit"):
        return False, "asteapta"
    if status == "platit" and not until:
        return False, "expirat"
    if until and until < today_ro().isoformat():
        return False, "expirat"
    return True, status


def account_get(c, tid):
    r = c.one("SELECT plan, status, until FROM accounts WHERE tenant_id = ?", (tid,))
    if not r:
        return {"plan": "", "status": "asteapta", "until": "", "ok": False, "state": "asteapta"}
    ok, state = access_state(r[1], r[2])
    return {"plan": r[0], "status": r[1], "until": r[2], "ok": ok, "state": state}


INVITE_COLS = "id, token, email, firma, plan, until, created, exp, used, tenant_id, revoked, sent"


def invite_row(r):
    """Invitația ca dicționar, cu starea ei: deschisa | folosita | anulata | expirata."""
    v = dict(zip(INVITE_COLS.split(", "), r))
    v["state"] = ("folosita" if v["used"] else "anulata" if v["revoked"] else
                  "expirata" if v["exp"] < now_s() or (v["until"] and v["until"] < today_ro().isoformat()) else "deschisa")
    return v


def invite_open(c, token):
    """Invitația de la acest link, doar dacă mai poate fi folosită."""
    r = c.one(f"SELECT {INVITE_COLS} FROM invites WHERE token = ?", (token,)) if token and len(token) <= 100 else None
    v = invite_row(r) if r else None
    return v if v and v["state"] == "deschisa" else None


def invite_claim(c, v, tid):
    """O folosește, o singură dată: False dacă altcineva a fost mai rapid sau a fost anulată între timp."""
    return c.run("UPDATE invites SET used = ?, tenant_id = ? WHERE id = ? AND used = 0 AND revoked = 0", (now_s(), tid, v["id"])).rowcount == 1


def valid_day(v):
    try:
        return dt.date.fromisoformat(v).isoformat() == v
    except Exception:
        return False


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
            n, total = c.one("SELECT COUNT(*), COALESCE(SUM(LENGTH(body)), 0) FROM files WHERE tenant_id = ? AND NOT (folder = ? AND name = ?)",
                             (tid, "x", "y"))
            assert int(n) >= 1 and int(total) >= 1
            tok = sess_new(c, "portal", tid, "p1", "1")
            assert sess_get(c, "portal", tok)["subject"] == "p1"
            c.run("INSERT INTO accounts (tenant_id, plan, status, until, info, note, created, updated) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                  (tid, "echipa", "asteapta", "", json.dumps({"x": "ă"}), "", now_s(), now_s()))
            c.run("UPDATE accounts SET status = ?, until = ?, updated = ? WHERE tenant_id = ?", ("platit", "2099-01-01", now_s(), tid))
            assert account_get(c, tid)["ok"] and json.loads(c.one("SELECT info FROM accounts WHERE tenant_id = ?", (tid,))[0])["x"] == "ă"
            c.run("INSERT INTO invites (id, token, email, firma, plan, until, created, exp) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                  (tid, tid, "", "ă", "echipa", "", now_s(), now_s() + 60))
            inv = invite_open(c, tid)
            assert inv["firma"] == "ă" and invite_claim(c, inv, tid) and not invite_claim(c, inv, tid) and not invite_open(c, tid)
            rows = c.all("SELECT t.id, a.status, (SELECT MAX(ts) FROM audit WHERE tenant_id = t.id) FROM tenants t "
                         "LEFT JOIN accounts a ON a.tenant_id = t.id WHERE t.id = ?", (tid,))
            assert rows[0][1] == "platit"
            now = dt.datetime.now(dt.timezone.utc)
            mail_queue(c, tid, {"clientAccounts": [{"id": "a"}], "cportal": {"a": {"feed": [{"at": cp.stamp(now)}]}}}, now)
            q = next(r for r in mail_due(c, now_s() + MAIL_WAIT + 5, 10000) if r[0] == tid)
            assert mail_claim(c, q, 99) and not mail_claim(c, q, 99)
            mail_done(c, q, 99, cp.stamp(now))
            assert c.one("SELECT due, upto FROM client_mail WHERE token = ?", (q[4],))[0] == 0
            c.run("DELETE FROM client_mail WHERE tenant_id = ?", (tid,))
            assert meta_save_page(c, tid, tid, "ă", "cutie", "1") and not meta_save_page(c, "alta", tid, "ă", "cutie", "1")
            meta_enqueue(c, tid, tid, "7", "8")
            meta_enqueue(c, tid, tid, "7", "8")
            j = next(x for x in meta_due(c, now_s() + 5, 10000) if x["tid"] == tid)
            assert meta_claim(c, j, now_s() + 60) and not meta_claim(c, j, now_s() + 60)
            assert meta_write(c, tid, tid, [({"id": "7", "field_data": [{"name": "full_name", "values": ["ă"]}]}, {}, False)] * 2) == 1
            assert doc_get(c, tid, "data")[0]["deals"][0]["contact"] == "ă" and doc_get(c, tid, "data")[2] == 2  # editările adminului nu cresc
            assert meta_state(c, tid)["pages"][0]["name"] == "ă"
            c.run("INSERT INTO meta_pick (tenant_id, fb_user, body, exp) VALUES (?, ?, ?, ?) ON CONFLICT (tenant_id) DO UPDATE SET "
                  "fb_user = excluded.fb_user, body = excluded.body, exp = excluded.exp", (tid, "1", "x", now_s()))
            for t in ("meta_pick", "meta_jobs", "meta_pages"):
                c.run(f"DELETE FROM {t} WHERE tenant_id = ?", (tid,))
            c.run("DELETE FROM accounts WHERE tenant_id = ?", (tid,))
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


def mod_on(d, key):
    """Modulul e bifat de firmă în Setări → Module? Lipsă = bifat."""
    mods = (d or {}).get("modules")
    return not (isinstance(mods, dict) and mods.get(key) is False)


def client_on(d):
    """Portalul clienților e un modul, și are nevoie de Clienți (de acolo vin conturile)."""
    return mod_on(d, "portalc") and mod_on(d, "crm")


# ---------------------------------------------------------------- emailurile cu noutăți către clienți
def mail_queue(c, tid, d, now):
    """După o schimbare a firmei: clienții cu noutăți scrise acum intră la rând. Emailul pleacă după MAIL_WAIT secunde
    de liniște, dar nu mai târziu de 3 ore de la prima noutate."""
    at, t = cp.stamp(now), int(now.timestamp())
    for acc in cp.accounts(d):
        if not any(n.get("at") == at for n in cp.box(d, acc["id"])["feed"]):
            continue
        before = cp.stamp(now - dt.timedelta(milliseconds=1))  # noutățile mai vechi decât prima înscriere nu se trimit
        c.run("INSERT INTO client_mail (tenant_id, acc, upto, token) VALUES (?, ?, ?, ?) ON CONFLICT (tenant_id, acc) DO NOTHING",
              (tid, acc["id"], before, secrets.token_urlsafe(32)))
        due, first = c.one("SELECT due, first FROM client_mail WHERE tenant_id = ? AND acc = ?", (tid, acc["id"]))
        first = int(first) if int(due) else t
        c.run("UPDATE client_mail SET due = ?, first = ? WHERE tenant_id = ? AND acc = ?",
              (max(1, min(t + MAIL_WAIT, first + MAIL_MAX_WAIT)), first, tid, acc["id"]))


def mail_due(c, t, limit=20):
    return c.all("SELECT tenant_id, acc, due, upto, token, tries FROM client_mail WHERE due > 0 AND due <= ? ORDER BY due LIMIT ?", (t, limit))


def mail_claim(c, q, until):
    """Un singur proces ia emailul; dacă pică la mijloc, se reîncearcă după `until`."""
    return c.run("UPDATE client_mail SET due = ?, tries = tries + 1 WHERE tenant_id = ? AND acc = ? AND due = ?",
                 (until, q[0], q[1], q[2])).rowcount == 1


def mail_done(c, q, claim, upto):
    """S-a trimis (sau nu era nimic de trimis). O noutate venită între timp rămâne la rând."""
    c.run("UPDATE client_mail SET upto = ?, tries = 0, due = CASE WHEN due = ? THEN 0 ELSE due END WHERE tenant_id = ? AND acc = ?",
          (upto, claim, q[0], q[1]))


def mail_base(slug):
    """(adresa portalului, adresa de dezabonare) pentru o firmă."""
    return (f"{CLIENT_URL}/{slug}", f"{CLIENT_URL}/{slug}/c/email") if CLIENT_URL else \
        (f"{PUBLIC_URL}/f/{slug}/client", f"{PUBLIC_URL}/f/{slug}/c/email")


def mail_wanted(d):
    """Firma trimite emailuri clienților? (Setări → Portalul clienților; lipsă = da)"""
    return client_on(d) and (d or {}).get("clientMail") is not False


def mail_build(c, q):
    """Emailul de trimis acum sau None: fără acces, oprit de firmă ori de client, sau totul e deja văzut în portal."""
    tid, aid, _, upto, token, _ = q
    t = c.one("SELECT slug FROM tenants WHERE id = ?", (tid,))
    if not t or not account_get(c, tid)["ok"]:
        return None
    d, _, _ = doc_get(c, tid, "data")
    acc = cp.account(d, aid)
    if not acc or not acc.get("auth") or not mail_wanted(d) or cp.box(d, aid)["mail"] == "off":
        return None
    to = str(acc.get("login") or "").strip()
    view = cp.client_view(d, acc, "", today_ro())
    news = cm.unseen(view, upto)
    if not news or not cm.EMAIL_RE.fullmatch(to):
        return None
    portal, off = mail_base(t[0])
    msg = cm.compose(view, news, portal, off + "?k=" + token)
    if not msg:
        return None
    reply = view["studio"].get("email", "").strip()
    return dict(msg, to=to, name=cm.sender_name(view), replyTo=reply if cm.EMAIL_RE.fullmatch(reply) else "",
                id=cm.message_id(tid, aid, upto, news[-1]["at"]))


def mail_round():
    """Trimite ce e la rând. Rețeaua se folosește în afara tranzacției, ca aplicația să nu aștepte după Google."""
    with db.tx() as c:
        rows = mail_due(c, now_s())
    for q in rows:
        claim = now_s() + 600 * 2 ** min(int(q[5]), 5)  # dacă nu merge: peste 10, 20, 40 de minute…
        with db.tx() as c:
            if not mail_claim(c, q, claim):
                continue
            read_at = cp.stamp()
            msg = mail_build(c, q)
            if not msg:
                mail_done(c, q, claim, read_at)
                continue
        later = 0
        if rate_hit("mail:" + q[0], MAIL_PER_FIRM, 86400):
            later = 3600
        else:
            try:
                cm.send(MAIL_URL, MAIL_KEY, msg)
                with db.tx() as c:
                    mail_done(c, q, claim, read_at)
                print("Email cu noutăți trimis, firma", q[0], flush=True)
                continue
            except Exception as e:  # adresa clientului nu ajunge în jurnal
                print("Email netrimis, firma", q[0], type(e).__name__, str(e)[:160] if isinstance(e, cm.MailError) else "", flush=True)
                if getattr(e, "quota", False):
                    later = 3 * 3600
        with db.tx() as c:
            if later:  # limita zilei: așteaptă, fără să se numere ca eșec
                c.run("UPDATE client_mail SET due = ?, tries = ? WHERE tenant_id = ? AND acc = ?", (now_s() + later, int(q[5]), q[0], q[1]))
            elif int(q[5]) + 1 >= MAIL_TRIES:  # renunță la acest email; noutățile rămân în portal
                mail_done(c, q, claim, read_at)


def mail_loop():
    while True:
        time.sleep(MAIL_TICK)
        try:
            mail_round()
        except Exception as e:
            print("Eroare la emailuri:", type(e).__name__, flush=True)


# ---------------------------------------------------------------- lead-urile din reclamele Meta
META_ERR = {"token": "Facebook a retras accesul Allboard la pagină. Conectează din nou Facebook; lead-urile venite între timp intră și ele.",
            "acces": "Facebook nu ne lasă să citim lead-urile. În Meta Business Suite → Setări → Integrări → Acces la lead-uri, adaugă Allboard la CRM-uri, "
                     "apoi apasă „Sincronizează acum”. Verifică și că omul care a conectat pagina are acces la reclame.",
            "lipsa": "Facebook nu găsește ce am cerut sau omul care a conectat pagina nu are acces.",
            "temp": "Facebook nu răspunde acum. Încearcă din nou peste câteva minute."}
META_PAGE_COLS = "page_id, tenant_id, name, token, fb_user, all_forms, forms, err, err_at, synced, next_sync, last_lead"
_meta_wake = threading.Event()


def meta_page(c, pid):
    r = c.one(f"SELECT {META_PAGE_COLS} FROM meta_pages WHERE page_id = ?", (pid,))
    return meta_page_row(r) if r else None


def meta_page_row(r):
    p = dict(zip(META_PAGE_COLS.split(", "), r))
    p["forms"] = [x for x in json.loads(p["forms"] or "[]") if isinstance(x, str)]
    return p


def meta_allowed(acc):
    """Firma are acces și pachetul ei include lead-urile din Meta."""
    return acc["ok"] and acc["plan"] in META_PLANS


def meta_resume(c, tid):
    """Firma a primit din nou funcția: ce a așteptat se citește acum, nu peste câteva ore."""
    c.run("UPDATE meta_jobs SET due = ? WHERE tenant_id = ? AND state = 'nou'", (now_s(), tid))
    c.run("UPDATE meta_pages SET next_sync = 1 WHERE tenant_id = ? AND token <> ''", (tid,))


def meta_aad(tid, pid):
    return f"{tid}:{pid}"


def meta_token(p):
    return ml.unseal(META_KEY, p["token"], meta_aad(p["tenant_id"], p["page_id"]))


def meta_save_page(c, tid, pid, name, box, fb_user):
    """Leagă pagina de firmă. False dacă e conectată la altă firmă. La reconectare, formularele alese și `synced` rămân,
    ca lead-urile venite cât a fost deconectată să fie recuperate."""
    p, t = meta_page(c, pid), now_s()
    if p and p["tenant_id"] != tid:
        if p["token"]:
            return False
        c.run("UPDATE meta_jobs SET state = 'esuat', err = 'token' WHERE tenant_id = ? AND page_id = ? AND state = 'nou'", (p["tenant_id"], pid))
        c.run("DELETE FROM meta_pages WHERE page_id = ?", (pid,))
        p = None
    if p:
        c.run("UPDATE meta_pages SET name = ?, token = ?, fb_user = ?, err = '', err_at = 0, next_sync = 1 WHERE page_id = ?", (name, box, fb_user, pid))
        c.run("UPDATE meta_jobs SET state = 'nou', due = ?, tries = 0 WHERE tenant_id = ? AND page_id = ? AND state IN ('nou', 'esuat')", (t, tid, pid))
    else:
        c.run("INSERT INTO meta_pages (page_id, tenant_id, name, token, fb_user, synced, next_sync, created) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
              (pid, tid, name, box, fb_user, t, t + META_SYNC, t))
    return True


def meta_enqueue(c, tid, pid, lid, form):
    c.run("INSERT INTO meta_jobs (tenant_id, lead_id, page_id, form_id, due, at) VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (tenant_id, lead_id) DO NOTHING",
          (tid, lid, pid, form, now_s(), now_s()))


def meta_due(c, t, limit=50):
    """Lead-urile de citit acum. Cele ale unei pagini fără acces așteaptă reconectarea."""
    return [dict(zip(("tid", "lead", "page", "form", "due", "tries"), r)) for r in
            c.all("SELECT j.tenant_id, j.lead_id, j.page_id, j.form_id, j.due, j.tries FROM meta_jobs j "
                  "JOIN meta_pages p ON p.page_id = j.page_id AND p.tenant_id = j.tenant_id "
                  "WHERE j.state = 'nou' AND j.due <= ? AND p.token <> '' ORDER BY j.due LIMIT ?", (t, limit))]


def meta_claim(c, j, until):
    """Un singur proces ia lead-ul; dacă pică la mijloc, se reîncearcă după `until`."""
    return c.run("UPDATE meta_jobs SET due = ?, tries = tries + 1 WHERE tenant_id = ? AND lead_id = ? AND due = ? AND tries = ? AND state = 'nou'",
                 (until, j["tid"], j["lead"], j["due"], j["tries"])).rowcount == 1


def meta_write(c, tid, pid, leads):
    """Pune lead-urile în CRM, o singură dată fiecare, și le marchează gata, totul în aceeași tranzacție. Crește doar version,
    ca la rezervări, deci adminul nu primește conflict. leads = [(lead, formular, vechi)]. Întoarce câte sunt noi."""
    d, ver, _ = doc_get(c, tid, "data")
    if d is None:
        raise ml.MetaError("temp")
    if not c.one("SELECT 1 FROM meta_pages WHERE page_id = ? AND tenant_id = ?", (pid, tid)):
        return 0  # deconectată între timp
    raw, lver, _ = doc_get(c, tid, "metaleads")
    log, n, last = ml.journal(raw), 0, 0
    ml.clamp(d, log)
    for lead, form, old in leads:
        lid = str(lead.get("id") or "")
        if not ml.ID_RE.fullmatch(lid):
            continue
        meta_enqueue(c, tid, pid, lid, str(lead.get("form_id") or "")[:30])
        if c.one("SELECT state FROM meta_jobs WHERE tenant_id = ? AND lead_id = ?", (tid, lid))[0] == "gata":
            continue
        log["n"] += 1
        log["items"].append(ml.entry(lead, form, log["n"], now_s(), old))
        c.run("UPDATE meta_jobs SET state = 'gata', err = '' WHERE tenant_id = ? AND lead_id = ?", (tid, lid))
        n, last = n + 1, max(last, int(ml.when(lead.get("created_time")).timestamp()))
    if n:
        ml.merge(d, log)
        ml.trim(log, now_s())
        doc_put(c, tid, "data", d, ver)
        doc_put(c, tid, "metaleads", log, lver)
        c.run("UPDATE meta_pages SET last_lead = CASE WHEN last_lead > ? THEN last_lead ELSE ? END WHERE page_id = ? AND tenant_id = ?", (last, last, pid, tid))
    return n


def meta_store(tid, pid, leads):
    def commit():
        with db.tx() as c:
            return meta_write(c, tid, pid, leads)
    return with_retry(commit) if leads else 0


def meta_fail(p, kind):
    """Ține minte problema paginii, ca firma s-o vadă. Fără acces (token), pagina se oprește și firma primește un email."""
    with db.tx() as c:
        if kind == "token":  # doar dacă între timp nu a fost reconectată cu alt token
            cur = c.run("UPDATE meta_pages SET token = '', err = 'token', err_at = ? WHERE page_id = ? AND tenant_id = ? AND token = ? AND token <> ''",
                        (now_s(), p["page_id"], p["tenant_id"], p["token"]))
            if cur.rowcount != 1:
                return
            c.run("DELETE FROM meta_pick WHERE tenant_id = ?", (p["tenant_id"],))  # lista paginilor are tokenuri la fel de vechi
            u = c.one("SELECT email FROM users WHERE tenant_id = ? ORDER BY created LIMIT 1", (p["tenant_id"],))
        else:
            c.run("UPDATE meta_pages SET err = ?, err_at = ? WHERE page_id = ? AND tenant_id = ? AND token <> ''", (kind, now_s(), p["page_id"], p["tenant_id"]))
            return
    print("Meta: acces retras, pagina", p["page_id"], flush=True)
    if u and MAIL_SENDS and PUBLIC_URL and cm.EMAIL_RE.fullmatch(u[0]) and not rate_hit("mail:" + p["tenant_id"], MAIL_PER_FIRM, 86400):
        msg = cm.meta_off(p["name"], PUBLIC_URL + "/?meta=setari")
        msg.update(to=u[0], name="Allboard", id=cm.message_id("meta", p["page_id"], str(now_s() // 3600)))
        try:
            cm.send(MAIL_URL, MAIL_KEY, msg)
        except Exception as e:
            print("Meta: email netrimis", type(e).__name__, flush=True)


def meta_follows(p, form):
    return bool(p["all_forms"]) or form in p["forms"]


def meta_round():
    """Citește lead-urile anunțate. Rețeaua se folosește în afara tranzacției, ca aplicația să nu aștepte după Facebook."""
    with db.tx() as c:
        jobs = meta_due(c, now_s())
    for j in jobs:
        wait = min(META_BACKOFF * 2 ** min(j["tries"], 6), META_BACKOFF * 60)
        with db.tx() as c:
            p, ok = meta_page(c, j["page"]), meta_allowed(account_get(c, j["tid"]))
            if not p or p["tenant_id"] != j["tid"] or not p["token"]:
                continue
            if not ok:  # firma nu are acces acum sau e pe Start: lead-ul o așteaptă, fără să se numere ca eșec
                c.run("UPDATE meta_jobs SET due = ? WHERE tenant_id = ? AND lead_id = ?", (now_s() + 6 * 3600, j["tid"], j["lead"]))
                continue
            if not meta_claim(c, j, now_s() + wait):
                continue
            if j["form"] and not meta_follows(p, j["form"]):
                c.run("UPDATE meta_jobs SET state = 'ignorat' WHERE tenant_id = ? AND lead_id = ?", (j["tid"], j["lead"]))
                continue
        try:
            tok = meta_token(p)
            lead = META.lead(j["lead"], tok)
            form = str(lead.get("form_id") or j["form"])
            if not meta_follows(p, form):
                with db.tx() as c:
                    c.run("UPDATE meta_jobs SET state = 'ignorat' WHERE tenant_id = ? AND lead_id = ?", (j["tid"], j["lead"]))
                continue
            meta_store(j["tid"], j["page"], [(dict(lead, id=j["lead"], form_id=form), META.form(form, tok) if ml.ID_RE.fullmatch(form) else {}, False)])
            if p["err"] == "acces":
                with db.tx() as c:
                    c.run("UPDATE meta_pages SET err = '', err_at = 0 WHERE page_id = ? AND err = 'acces'", (j["page"],))
            print("Meta: lead în CRM, firma", j["tid"], flush=True)
        except Exception as e:  # orice ar fi, lead-ul rămâne la rând
            kind = e.kind if isinstance(e, ml.MetaError) else "temp"
            print("Meta: lead necitit", j["lead"], type(e).__name__, e if isinstance(e, ml.MetaError) else "", flush=True)
            if kind in ("token", "acces"):
                meta_fail(p, kind)
            with db.tx() as c:
                if kind == "token":  # nu e vina lead-ului: așteaptă reconectarea
                    c.run("UPDATE meta_jobs SET tries = 0, err = 'token' WHERE tenant_id = ? AND lead_id = ? AND state = 'nou'", (j["tid"], j["lead"]))
                else:
                    c.run("UPDATE meta_jobs SET err = ?, state = ? WHERE tenant_id = ? AND lead_id = ? AND state = 'nou'",
                          (kind, "esuat" if j["tries"] + 1 >= META_TRIES else "nou", j["tid"], j["lead"]))


def meta_sync(p, since=None):
    """Ia lead-urile pe care webhook-ul nu le-a adus. Întoarce câte au fost noi. `since` = import de la acea dată."""
    start, tok, n = now_s(), meta_token(p), 0
    frm = since if since is not None else max(0, p["synced"] - 3600)
    for f in META.forms(p["page_id"], tok):
        if not meta_follows(p, f["id"]):
            continue
        rows = META.leads(f["id"], tok, frm)
        if not rows:
            continue
        info = META.form(f["id"], tok) or {"name": f["name"]}
        rows.sort(key=lambda x: ml.when(x.get("created_time")))
        for i in range(0, len(rows), 100):
            # ce era dinainte de conectare sau de ultima verificare și e cerut la import nu se anunță ca nou
            n += meta_store(p["tenant_id"], p["page_id"],
                            [(dict(x, form_id=f["id"]), info, since is not None and ml.when(x.get("created_time")).timestamp() < p["synced"] - 3600) for x in rows[i:i + 100]])
    with db.tx() as c:
        c.run("UPDATE meta_pages SET synced = ?, err = '', err_at = 0 WHERE page_id = ? AND tenant_id = ? AND token <> ''", (start, p["page_id"], p["tenant_id"]))
    return n


def meta_sync_round():
    with db.tx() as c:
        c.run("DELETE FROM meta_pick WHERE exp < ?", (now_s(),))
        rows = [meta_page_row(r) for r in c.all(f"SELECT {META_PAGE_COLS} FROM meta_pages WHERE token <> '' AND next_sync <= ? ORDER BY next_sync LIMIT 20", (now_s(),))]
    for p in rows:
        with db.tx() as c:
            if c.run("UPDATE meta_pages SET next_sync = ? WHERE page_id = ? AND next_sync = ?", (now_s() + META_SYNC, p["page_id"], p["next_sync"])).rowcount != 1:
                continue
            log, lver, _ = doc_get(c, p["tenant_id"], "metaleads")
            if log:  # datele de contact din jurnal nu stau mai mult decât trebuie, chiar dacă nu mai vin lead-uri
                log = ml.journal(log)
                cut = log["cut"]
                ml.trim(log, now_s())
                if log["cut"] != cut:
                    doc_put(c, p["tenant_id"], "metaleads", log, lver)
            if not meta_allowed(account_get(c, p["tenant_id"])):
                continue
        try:
            n = meta_sync(p)
            if n:
                print("Meta: lead-uri recuperate", n, "pagina", p["page_id"], flush=True)
        except Exception as e:
            print("Meta: verificare nereușită, pagina", p["page_id"], type(e).__name__, e if isinstance(e, ml.MetaError) else "", flush=True)
            if isinstance(e, ml.MetaError) and e.kind in ("token", "acces"):
                meta_fail(p, e.kind)


def meta_loop():
    while True:
        _meta_wake.wait(META_TICK)
        _meta_wake.clear()
        for fn in (meta_round, meta_sync_round):
            try:
                fn()
            except Exception as e:
                print("Eroare la Meta:", type(e).__name__, flush=True)


def meta_state(c, tid):
    """Ce vede firma în Setări. Fără tokenuri și fără id-ul omului de pe Facebook."""
    pages = []
    for r in c.all(f"SELECT {META_PAGE_COLS} FROM meta_pages WHERE tenant_id = ? ORDER BY created", (tid,)):
        p = meta_page_row(r)
        n = dict(c.all("SELECT state, COUNT(*) FROM meta_jobs WHERE tenant_id = ? AND page_id = ? AND (state <> 'esuat' OR at > ?) GROUP BY state",
                       (tid, p["page_id"], now_s() - 14 * 86400)))
        pages.append({"id": p["page_id"], "name": p["name"], "on": bool(p["token"]), "err": META_ERR.get(p["err"], ""), "all": bool(p["all_forms"]), "forms": p["forms"],
                      "lastLead": p["last_lead"], "synced": p["synced"], "got": n.get("gata", 0), "wait": n.get("nou", 0), "failed": n.get("esuat", 0)})
    return {"pages": pages}


def meta_picks(c, tid):
    """Paginile aduse de la Facebook, din care firma încă nu a ales; cu tokenuri, deci doar pentru server."""
    r = c.one("SELECT body, fb_user FROM meta_pick WHERE tenant_id = ? AND exp >= ?", (tid, now_s()))
    if not r:
        return [], ""
    try:
        return json.loads(ml.unseal(META_KEY, r[0], meta_aad(tid, "alege"))), r[1]
    except ml.MetaError:
        return [], ""


META_PAGE = """<!doctype html><html lang="ro"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex"><title>Ștergerea datelor · Allboard</title><style>""" + "__CSS__" + """</style></head><body><main class="card">__BODY__</main></body></html>"""


MAIL_PAGE = """<!doctype html><html lang="ro"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex"><title>Emailuri cu noutăți</title><style>""" + "__CSS__" + """</style></head><body><main class="card">__BODY__</main></body></html>"""

CLIENT_OFF = "Portalul pentru clienți e oprit acum. Scrie-ne direct, te rog."
PORTAL_OFF = "Portalul echipei e oprit de firmă. Vorbește cu ei dacă ai nevoie de acces."


# încercările de logare și înscriere: aceleași funcții ca serverul local (numărate sub lacăt, înainte de parolă)
too_many_fails, note_fail, take_attempt, give_back = core.too_many_fails, core.note_fail, core.take_attempt, core.give_back
ADMIN_IP_TRIES, ADMIN_EMAIL_TRIES = 10, 50  # la 15 minute; un cont se blochează doar după încercări din mai multe rețele


# ================================================================ pagini
def app_html():
    with open(core.APP, "rb") as f:
        return f.read()


def page_csp(body, frames=""):
    """Politica de conținut pentru portal și rezervări: rulează doar scriptul aplicației (după amprenta lui),
    nimic injectat. Toate firmele au portalul pe aceeași adresă, deci un script străin n-are voie să pornească."""
    a = body.find(b"<script>")
    b = body.find(b"</script>", a)
    digest = base64.b64encode(hashlib.sha256(body[a + 8:b]).digest()).decode()
    return ("default-src 'self'; script-src 'sha256-" + digest + "'; "
            "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com data:; "
            "img-src 'self' data: blob: https:; connect-src 'self'; object-src 'none'; base-uri 'none'; "
            "form-action 'self'; frame-ancestors 'none'" + (f"; frame-src {frames}" if frames else ""))


def page_for(mode, base=""):
    b = app_html()
    attrs = {"admin": b' data-cloud="1"', "portal": b' data-mode="portal"', "booking": b' data-mode="booking"',
             "client": b' data-mode="client"'}[mode]
    if base:
        attrs += b' data-base="' + base.encode() + b'"'
    return b.replace(b'<html lang="ro">', b'<html lang="ro"' + attrs + b'>', 1)


def font_css():
    """Fontul aplicației (Outfit), luat din Allboard.html: paginile de aici nu cer nimic de la alt server."""
    faces = re.findall(r"@font-face\{font-family:'Outfit'[^}]*\}", app_html().decode("utf-8"))
    if len(faces) != 2:
        raise SystemExit("Fontul Outfit lipsește din app/Allboard.html")
    return "".join(faces)


# Culorile site-ului (site/assets/css/site.css), aceleași ca în Allboard.html.
TEMA_CSS = font_css() + """:root{color-scheme:dark;--bg:#05070f;--sf:#0a0f1f;--sf2:#111933;--line:#1d2540;--line2:#33406e;--fg:#fff;--mut:#aab4cf;--sky:#8ba6ff;--cor:#ff6a3d;--cor2:#ff9a73;--cta:linear-gradient(180deg,#ff7c50,#ffa27e);--pe-cta:#240b02;--rau:#ff9aa2}
*{box-sizing:border-box}html{background:var(--bg)}body{margin:0;min-height:100vh;color:var(--fg);font:400 16px/1.5 Outfit,system-ui,-apple-system,"Segoe UI",sans-serif;-webkit-font-smoothing:antialiased;background:radial-gradient(760px 420px at 88% -60px,rgba(47,91,234,.36),transparent 70%),radial-gradient(520px 320px at 4% -40px,rgba(255,106,61,.18),transparent 70%),var(--bg);background-repeat:no-repeat}
a{color:var(--sky)}:focus-visible{outline:2px solid var(--cor2);outline-offset:2px}
.brand{display:flex;align-items:center;gap:9px;font-weight:700;font-size:24px;letter-spacing:-.04em}.brand svg{width:32px;height:32px;flex:none}
input,select,textarea{font:inherit;color:inherit;background:var(--bg);border:1px solid var(--line2);border-radius:10px}::placeholder{color:#8490b2}input[type=radio],input[type=checkbox]{accent-color:var(--cor)}"""
MARCA = ('<svg viewBox="0 0 64 64" aria-hidden="true"><circle cx="18" cy="16" r="7" fill="#fff"/><circle cx="32" cy="16" r="7" fill="#FF6A3D"/>'
         '<circle cx="46" cy="16" r="7" fill="#fff"/><rect x="5" y="27" width="54" height="32" rx="9" fill="#2F5BEA"/>'
         '<rect x="14" y="37" width="36" height="3.5" rx="1.75" fill="#fff" fill-opacity=".8"/><rect x="14" y="46" width="22" height="3.5" rx="1.75" fill="#fff" fill-opacity=".8"/></svg>allboard')

FORM_CSS = TEMA_CSS + """
body{display:grid;place-items:center;padding:24px 0}.card{width:min(440px,calc(100vw - 32px));background:var(--sf);border:1px solid var(--line);border-radius:20px;padding:30px;box-shadow:0 24px 70px rgba(0,0,0,.5)}
h1{font-size:26px;line-height:1.2;font-weight:600;letter-spacing:-.02em;margin:0 0 6px}p{margin:0 0 18px;color:var(--mut);font-size:15px}label{display:block;font-size:14px;font-weight:500;margin:14px 0 5px}
input,select,textarea{width:100%;padding:11px 12px}
button{margin-top:20px;width:100%;font:inherit;font-weight:600;min-height:48px;padding:11px;border:0;border-radius:99px;background:var(--cta);color:var(--pe-cta);cursor:pointer}button:hover{filter:brightness(1.06)}
button:disabled{opacity:.6}.err{color:var(--rau);font-size:14px;min-height:1.5em;margin-top:10px}.brand{margin-bottom:22px}
.hint{font-size:13px;color:var(--mut);margin-top:5px}.alt{margin:16px 0 0;text-align:center}"""

LOGIN_PAGE = """<!doctype html><html lang="ro"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex"><title>Intră în Allboard</title><style>""" + FORM_CSS + """</style></head><body>
<form class="card" id="f"><div class="brand">""" + MARCA + """</div><h1>Intră în cont</h1><p>Contul firmei tale în Allboard.</p>
<label for="e">Email</label><input id="e" type="email" autocomplete="username" required>
<label for="p">Parolă</label><input id="p" type="password" autocomplete="current-password" required>
<button id="b">Intră</button><div class="err" id="x" role="alert"></div>
<p class="alt">Nu ai cont? <a href="/inregistrare">Creează contul firmei</a></p></form>
<script>
document.getElementById('f').addEventListener('submit',async ev=>{ev.preventDefault();const b=document.getElementById('b'),x=document.getElementById('x');b.disabled=true;x.textContent='';
try{const r=await fetch('/api/intra',{method:'POST',headers:{'Content-Type':'application/json','X-Cadru':'1'},body:JSON.stringify({email:document.getElementById('e').value,parola:document.getElementById('p').value})});
const j=await r.json().catch(()=>({}));if(r.ok){location.replace('/');return}x.textContent=j.error||'Nu am putut intra.'}catch(e){x.textContent='Nu există conexiune. Încearcă din nou.'}b.disabled=false});
</script></body></html>"""

SETUP_PAGE = """<!doctype html><html lang="ro"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex"><title>Configurare Allboard</title><style>""" + FORM_CSS + """</style></head><body>
<form class="card" id="f"><div class="brand">""" + MARCA + """</div><h1>Prima firmă</h1><p>Creezi firma și contul tău de administrator. Pagina se închide după asta.</p>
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


SIGNUP_CSS = FORM_CSS + """
body{place-items:start center;padding:32px 0}.card.wide{width:min(580px,calc(100vw - 24px))}
textarea{min-height:76px;resize:vertical}fieldset{border:0;padding:0;margin:16px 0 0;min-width:0}legend{font-size:14px;font-weight:500;margin-bottom:6px;padding:0}
.plans{display:grid;grid-template-columns:repeat(3,1fr);gap:8px}.plan{position:relative;margin:0;border:1px solid var(--line2);border-radius:14px;padding:12px;cursor:pointer;font-weight:400;background:var(--bg)}
.plan input{position:absolute;opacity:0;pointer-events:none}.plan b{display:block;font-size:16px;font-weight:600}.plan span{font-size:13px;color:var(--mut)}.plan:has(input:checked){border-color:var(--cor);box-shadow:0 0 0 1px var(--cor) inset;background:#1d1012}
.plan:has(input:focus-visible){outline:2px solid var(--cor2);outline-offset:2px}
.row{display:grid;grid-template-columns:1fr 1fr;gap:0 12px}.chk{display:flex;gap:8px;align-items:flex-start;font-weight:400;font-size:15px;margin:6px 0}.chk input{width:auto;flex:none;margin-top:4px}
.opts{display:flex;flex-wrap:wrap;gap:4px 16px}.hp{position:absolute;left:-5000px;width:1px;height:1px;overflow:hidden}
.note{background:var(--sf2);border-radius:10px;padding:10px 12px;font-size:14px;color:var(--mut);margin-top:14px}
@media (max-width:480px){.card{padding:24px 20px}.plans{grid-template-columns:1fr}.row{grid-template-columns:1fr}}"""

SIGNUP_PAGE = """<!doctype html><html lang="ro"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex"><title>Creează contul · Allboard</title><style>""" + SIGNUP_CSS + """</style></head><body>
<form class="card wide" id="f" novalidate><div class="brand">""" + MARCA + """</div><h1 id="h">Creează contul firmei</h1>
<p id="i">Alegi pachetul și ne spui câteva lucruri despre firmă. Fiecare cont e aprobat personal de noi, după o discuție scurtă; până atunci, aplicația nu se deschide.</p>
<fieldset id="fp"><legend>Pachetul</legend><div class="plans">
<label class="plan"><input type="radio" name="pachet" value="start"><b>Start</b><span>15 € / lună · până la 3 oameni</span></label>
<label class="plan"><input type="radio" name="pachet" value="echipa" checked><b>Echipă</b><span>25 € / lună · până la 10 oameni</span></label>
<label class="plan"><input type="radio" name="pachet" value="agentie"><b>Agenție</b><span>40 € / lună · până la 25 de oameni, apoi 2 € de om</span></label>
</div><div class="hint">Prețuri pe lună, fără TVA. Poți schimba pachetul oricând.</div></fieldset>
<fieldset id="fm"><legend>Cum vrei să începi</legend><div class="opts">
<label class="chk"><input type="radio" name="mod" value="beta" checked> În beta, gratuit (locuri limitate)</label>
<label class="chk"><input type="radio" name="mod" value="platit"> Cu abonament plătit, de acum</label></div></fieldset>
<label for="n">Numele firmei</label><input id="n" required maxlength="120" autocomplete="organization">
<label for="s">Adresa firmei în Allboard</label><input id="s" required maxlength="40" autocapitalize="off" spellcheck="false">
<div class="hint">Litere mici, cifre și cratimă. Apare în linkurile echipei: team.allboard.ro/<b id="sv">firma</b>/</div>
<div class="row"><div><label for="u">Numele tău</label><input id="u" required maxlength="120" autocomplete="name"></div>
<div><label for="t">Telefon (opțional)</label><input id="t" type="tel" maxlength="40" autocomplete="tel"></div></div>
<label for="e">Email de serviciu</label><input id="e" type="email" required maxlength="254" autocomplete="username">
<div class="row"><div><label for="p">Parolă</label><input id="p" type="password" required minlength="12" autocomplete="new-password"><div class="hint">Minimum 12 caractere.</div></div>
<div><label for="q">Parola, încă o dată</label><input id="q" type="password" required minlength="12" autocomplete="new-password"></div></div>
<div class="row"><div><label for="d">Domeniul</label><select id="d"><option value="">Alege</option><option>Studio creativ (video, foto, audio)</option><option>Agenție de marketing sau publicitate</option><option>Design și branding</option><option>Arhitectură și design interior</option><option>Evenimente</option><option>Altceva</option></select></div>
<div><label for="o">Câți oameni lucrează cu voi</label><select id="o"><option value="">Alege</option><option>1–3</option><option>4–10</option><option>Peste 10</option></select></div></div>
<fieldset><legend>Cu ce lucrezi azi?</legend><div class="opts" id="tools">
<label class="chk"><input type="checkbox" value="WhatsApp"> WhatsApp</label><label class="chk"><input type="checkbox" value="Excel sau Google Sheets"> Excel sau Google Sheets</label>
<label class="chk"><input type="checkbox" value="Program de facturare"> Program de facturare</label><label class="chk"><input type="checkbox" value="Un CRM sau alt soft"> Un CRM sau alt soft</label></div></fieldset>
<label for="m">Ce te încurcă cel mai tare acum? (opțional)</label><textarea id="m" maxlength="2000"></textarea>
<div class="hp" aria-hidden="true"><label for="w">Nu completa acest câmp</label><input id="w" tabindex="-1" autocomplete="off"></div>
<label class="chk"><input type="checkbox" id="a" required> <span>Sunt de acord cu <a href="__SITE__/termeni/" target="_blank" rel="noopener">termenii</a> și cu <a href="__SITE__/confidentialitate/" target="_blank" rel="noopener">politica de confidențialitate</a>.</span></label>
<button id="b">Creează contul</button><div class="err" id="x" role="alert"></div>
<p class="alt">Ai deja cont? <a href="/intra">Intră</a></p></form>
<script>
const $=i=>document.getElementById(i);let touched=false;
const slug=v=>v.normalize('NFD').replace(/[\\u0300-\\u036f]/g,'').toLowerCase().replace(/[^a-z0-9]+/g,'-').replace(/^-+|-+$/g,'').slice(0,40);
const INV=__INV__;const pk=new URLSearchParams(location.search).get('pachet');const pr=document.querySelector(`input[name=pachet][value="${pk}"]`);if(pr)pr.checked=true;
if(new URLSearchParams(location.search).get('mod')==='platit')document.querySelector('input[name=mod][value=platit]').checked=true;
$('n').addEventListener('input',()=>{if(!touched){$('s').value=slug($('n').value);$('sv').textContent=$('s').value||'firma'}});
$('s').addEventListener('input',()=>{touched=true;$('s').value=$('s').value.toLowerCase();$('sv').textContent=$('s').value||'firma'});
if(INV){$('h').textContent='Ai o invitație în beta Allboard';
$('i').textContent=`Accesul e deja aprobat: îți faci contul și intri direct în aplicație. Beta-ul e gratuit, fără card. Pachetul tău: ${INV.pachet}${INV.until?`, cu acces până pe ${INV.until}`:''}.`;
$('fp').hidden=$('fm').hidden=true;if(INV.email){$('e').value=INV.email;$('e').readOnly=true}
if(INV.firma){$('n').value=INV.firma;$('n').dispatchEvent(new Event('input'))}}
$('f').addEventListener('submit',async ev=>{ev.preventDefault();const x=$('x');x.textContent='';
const miss=[['n','numele firmei'],['s','adresa firmei'],['u','numele tău'],['e','emailul'],['p','parola']].find(([i])=>!$(i).value.trim());
if(miss){x.textContent='Completează '+miss[1]+'.';$(miss[0]).focus();return}
if($('p').value.length<12){x.textContent='Parola trebuie să aibă minimum 12 caractere.';$('p').focus();return}
if($('p').value!==$('q').value){x.textContent='Parolele nu sunt la fel.';$('q').focus();return}
if(!$('a').checked){x.textContent='Ca să creezi contul, bifează acordul cu termenii.';return}
$('b').disabled=true;try{const r=await fetch('/api/inregistrare',{method:'POST',headers:{'Content-Type':'application/json','X-Cadru':'1'},body:JSON.stringify({
pachet:document.querySelector('input[name=pachet]:checked').value,mod:document.querySelector('input[name=mod]:checked').value,
firma:$('n').value,slug:$('s').value,nume:$('u').value,telefon:$('t').value,email:$('e').value,parola:$('p').value,
domeniu:$('d').value,oameni:$('o').value,unelte:[...document.querySelectorAll('#tools input:checked')].map(i=>i.value),problema:$('m').value,acord:$('a').checked,website:$('w').value,invitatie:INV?INV.token:''})});
const j=await r.json().catch(()=>({}));if(r.ok){location.replace('/');return}x.textContent=j.error||'Nu am putut crea contul.'}catch(e){x.textContent='Nu există conexiune. Încearcă din nou.'}$('b').disabled=false});
</script></body></html>"""


def signup_page(inv=None):
    """Pagina de înscriere; cu o invitație valabilă, pachetul și emailul vin din ea."""
    v = {"token": inv["token"], "email": inv["email"], "firma": inv["firma"], "pachet": PLANS[inv["plan"]][0],
         "until": ".".join(reversed(inv["until"].split("-")))} if inv else None
    return SIGNUP_PAGE.replace("__SITE__", SITE_URL).replace("__INV__", json.dumps(v, ensure_ascii=False).replace("<", "\\u003c"))


INVITE_OFF_PAGE = """<!doctype html><html lang="ro"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex"><title>Invitația nu mai e valabilă · Allboard</title><style>""" + FORM_CSS + """</style></head><body>
<main class="card"><div class="brand">""" + MARCA + """</div><h1>Invitația nu mai e valabilă</h1>
<p>Linkul a fost deja folosit, a expirat sau a fost anulat. Dacă ți-ai făcut contul cu el, <a href="/intra">intră în cont</a>.</p>
<p>Altfel, cere-ne o invitație nouă sau <a href="/inregistrare">trimite o cerere de acces</a>.</p></main></body></html>"""


def wait_page(a):
    """Ce vede o firmă fără acces activ, în loc de aplicație."""
    e = lambda v: html_esc(str(v))
    st, until, plan = a["state"], a["until"], PLANS.get(a["plan"], ("", 0))[0]
    zi = (dt.date.fromisoformat(until).strftime("%d.%m.%Y") if until and valid_day(until) else "")
    contact = f' Scrie-ne la <a href="mailto:{e(CONTACT_EMAIL)}">{e(CONTACT_EMAIL)}</a>.' if CONTACT_EMAIL else ""
    if st == "asteapta":
        h, t = "Contul așteaptă activarea", (f"Mulțumim! Contul firmei <b>{e(a['name'])}</b> e creat"
             + (f", cu pachetul {e(plan)}" if plan else "") + f". Îți scriem pe <b>{e(a['email'])}</b> ca să stabilim o discuție scurtă, apoi activăm accesul.")
    elif st == "expirat":
        h, t = "Accesul a expirat", (f"Accesul firmei <b>{e(a['name'])}</b> s-a încheiat" + (f" pe {zi}" if zi else "")
             + ". Datele rămân păstrate exact cum le-ai lăsat; după plata abonamentului, le găsești la loc.")
    else:
        h, t = "Accesul e suspendat", f"Accesul firmei <b>{e(a['name'])}</b> e oprit acum. Datele rămân păstrate."
    return ("""<!doctype html><html lang="ro"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex"><title>""" + h + """ · Allboard</title><style>""" + FORM_CSS + """.btns{display:flex;gap:8px;margin-top:6px}.btns a{flex:1;text-align:center;padding:12px;border-radius:99px;font-weight:600;text-decoration:none;border:1px solid var(--line2);color:inherit}.btns a.pri{background:var(--cta) border-box;border-color:transparent;color:var(--pe-cta)}</style></head><body>
<main class="card"><div class="brand">""" + MARCA + """</div><h1>""" + h + """</h1><p>""" + t + contact + """</p>
<div class="btns"><a class="pri" href="/">Verifică din nou</a><a href="/iesi">Ieși din cont</a></div></main></body></html>""")


def html_esc(v):
    return v.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;").replace("'", "&#39;")


PLATFORM_PAGE = r"""<!doctype html><html lang="ro"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex"><title>Dashboard · Allboard</title><style>
__TEMA__
body{font-size:15px}
header{display:flex;align-items:center;gap:12px;padding:12px 20px;background:rgba(5,7,15,.82);backdrop-filter:blur(14px);border-bottom:1px solid var(--line);position:sticky;top:0;z-index:2}
header span{color:var(--mut)}header nav{margin-left:auto;display:flex;gap:18px}header nav a{color:var(--fg);text-decoration:none;padding:8px 0}header nav a:hover{color:var(--cor2)}
main{max-width:1140px;margin:0 auto;padding:24px 20px 60px}
.kpis{display:grid;grid-template-columns:repeat(6,1fr);gap:10px}.kpi{background:var(--sf);border:1px solid var(--line);border-radius:16px;padding:14px 16px}
.kpi small{display:block;color:var(--mut);font-size:13px}.kpi b{font-size:28px;line-height:1.25;font-weight:600;letter-spacing:-.02em}
.bar{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:20px 0 14px}.tabs{display:flex;flex-wrap:wrap;gap:6px}
.tabs button{font:inherit;font-size:14px;padding:7px 14px;border-radius:99px;border:1px solid var(--line2);background:var(--sf);color:var(--mut);cursor:pointer}.tabs button:hover{color:var(--fg)}
.tabs button[aria-pressed=true]{background:var(--fg);color:#0b1020;border-color:var(--fg);font-weight:500}
#q{margin-left:auto;padding:9px 14px;min-width:240px;background:var(--sf)}
.list{display:grid;gap:12px}.acc{background:var(--sf);border:1px solid var(--line);border-radius:18px;padding:18px 20px}
.top{display:flex;flex-wrap:wrap;gap:6px 12px;align-items:center}.top h2{font-size:20px;font-weight:600;letter-spacing:-.01em;margin:0}.top .slug{color:var(--mut);font-size:14px}
.badge{font-size:13px;font-weight:500;padding:2px 10px;border-radius:99px;background:var(--sf2);color:var(--mut)}
.b-asteapta{background:#33250f;color:#f0b45a}.b-beta{background:#17265e;color:#a9bdff}.b-platit{background:#0e2d22;color:#6ed092}.b-expirat{background:#38141f;color:#ff9aa2}.b-suspendat{background:#1d2540;color:#aab4cf}
.meta{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px 16px;margin:14px 0 0}.meta div{min-width:0;overflow-wrap:anywhere}.meta small{display:block;color:var(--mut);font-size:13px}
.more{margin-top:12px;color:var(--mut);overflow-wrap:anywhere}.acts{display:flex;flex-wrap:wrap;gap:8px 14px;align-items:center;margin-top:16px;padding-top:16px;border-top:1px solid var(--line)}
.acts button,.acts select,.acts input{font-size:14px;padding:8px 13px;min-height:38px}.acts button{font-family:inherit;border-radius:99px;border:1px solid var(--line2);background:var(--sf2);color:var(--fg);cursor:pointer;font-weight:500}.acts button:hover{border-color:var(--fg)}
.acts .pri{background:var(--cta) border-box;border-color:transparent;color:var(--pe-cta);font-weight:600}.acts .ok{background:#5bc27f;border-color:#5bc27f;color:#04140b;font-weight:600}.acts .warn{color:var(--rau)}
.acts .grp{display:flex;gap:6px;align-items:center;flex-wrap:wrap}.note{width:100%;margin-top:4px;display:flex;gap:6px}.note input{flex:1;min-width:0}
.inv{background:var(--sf);border:1px solid var(--line);border-radius:18px;padding:18px 20px;margin-top:20px}.inv h2{font-size:20px;font-weight:600;letter-spacing:-.01em;margin:0}.inv>p{margin:4px 0 0;color:var(--mut)}
.inv form{display:grid;grid-template-columns:1.4fr 1.2fr .8fr 1fr;gap:10px 12px;margin-top:14px}.inv label{font-size:14px;min-width:0}.inv form input:not([type=checkbox]),.inv form select{display:block;width:100%;margin-top:4px;padding:9px 12px;min-height:42px}
.inv .foot{grid-column:1/-1;display:flex;flex-wrap:wrap;gap:10px 18px;align-items:center}.inv .foot label{display:flex;gap:8px;align-items:center}.inv [hidden]{display:none!important}.inv .acts{border:0;padding:0;margin:0}
.ir{border-top:1px solid var(--line);padding:14px 0}.ir:last-child{padding-bottom:0}#io{margin-top:16px}.ir .more{margin:4px 0 0}.ir .lnk{display:flex;flex-wrap:wrap;gap:8px;margin-top:10px}.ir .lnk input{flex:1 1 220px;min-width:0;font-size:14px;padding:8px 12px;color:var(--mut)}
.inv details{margin-top:14px}.inv summary{cursor:pointer;color:var(--mut)}.b-deschisa{background:#17265e;color:#a9bdff}.b-folosita{background:#0e2d22;color:#6ed092}
.empty{padding:40px;text-align:center;color:var(--mut)}.err{color:var(--rau);margin:10px 0}.err:empty{margin:0}.toast{position:fixed;bottom:16px;left:50%;transform:translateX(-50%);background:var(--fg);color:#0b1020;padding:10px 18px;border-radius:99px;font-size:15px;opacity:0;transition:opacity .2s;pointer-events:none}.toast.on{opacity:1}
@media (max-width:900px){.kpis{grid-template-columns:repeat(3,1fr)}.inv form{grid-template-columns:1fr 1fr}.meta{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media (max-width:520px){main{padding:14px 12px 40px}header{padding:10px 14px}header>span{display:none}.kpis{grid-template-columns:repeat(2,1fr)}#q{margin-left:0;width:100%;min-width:0}.acc,.inv{padding:16px}.inv form{grid-template-columns:1fr}}
</style></head><body>
<header><div class="brand">__MARCA__</div><span>Dashboard</span><nav><a href="/">Aplicația</a><a href="/iesi">Ieși</a></nav></header>
<main><div class="kpis" id="k"></div>
<section class="inv" aria-labelledby="ih"><h2 id="ih">Invită o firmă în beta</h2><p>Cine primește linkul își face contul și intră direct, fără cerere și fără să mai aprobi. Linkul merge o singură dată<span id="iz"></span>.</p>
<form id="if" novalidate><label>Email (opțional)<input id="ie" type="email" maxlength="254" autocomplete="off" placeholder="nume@firma.ro"></label>
<label>Firma (opțional)<input id="in" maxlength="120" autocomplete="off"></label><label>Pachet<select id="ip"></select></label>
<label>Acces până pe (opțional)<input id="iu" type="date"></label>
<div class="foot acts"><label id="itl" hidden><input type="checkbox" id="it"> Trimite-i și pe email</label><button class="pri" id="ib">Creează invitația</button></div></form>
<div class="err" id="ix" role="alert"></div><div id="io"></div></section>
<div class="bar"><div class="tabs" id="tabs"></div><input id="q" type="search" placeholder="Caută firmă, nume, email" aria-label="Caută"></div>
<div class="err" id="err" role="alert"></div><div class="list" id="list"><div class="empty">Se încarcă…</div></div></main>
<div class="toast" id="toast" role="status"></div>
<script>
const $=i=>document.getElementById(i),esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let S={rows:[],plans:{},states:{},today:'',f:'toate',q:''};
const TABS=[['toate','Toate'],['asteapta','Așteaptă'],['beta','Beta'],['platit','Plătite'],['curand','Expiră în 7 zile'],['expirat','Expirate'],['suspendat','Suspendate']];
const day=s=>s?s.split('-').reverse().join('.'):'—',ts=t=>t?new Date(t*1000).toLocaleDateString('ro-RO',{day:'2-digit',month:'2-digit',year:'numeric'}):'—';
const plus=(n,unit)=>{const d=new Date(S.today+'T12:00:00');unit==='m'?d.setMonth(d.getMonth()+n):d.setDate(d.getDate()+n);d.setDate(d.getDate()-(unit==='m'?1:0));return d.toISOString().slice(0,10)};
const soon=r=>r.ok&&r.until&&r.until<=plus(7,'d');
function toast(t){const e=$('toast');e.textContent=t;e.classList.add('on');clearTimeout(e._t);e._t=setTimeout(()=>e.classList.remove('on'),2200)}
async function load(){try{const r=await fetch('/api/dashboard/conturi',{headers:{'X-Cadru':'1'},cache:'no-store'});if(r.status===401||r.status===404){location.href='/intra';return}
const j=await r.json();Object.assign(S,j);$('err').textContent='';
$('ip').innerHTML=Object.entries(S.plans).map(([k,v])=>`<option value="${k}" ${k==='echipa'?'selected':''}>${esc(v[0])}</option>`).join('');
$('iu').min=S.today;$('itl').hidden=!S.mail;$('iz').textContent=` și e valabil ${S.inviteDays} zile`;invites();render()}catch(e){$('err').textContent='Nu am putut încărca lista. Reîncarcă pagina.'}}
function render(){const R=S.rows,cnt=f=>R.filter(f).length,mrr=R.filter(r=>r.state==='platit').reduce((a,r)=>a+(S.plans[r.plan]?.[1]||0),0);
$('k').innerHTML=[['Conturi',R.length],['Așteaptă',cnt(r=>r.state==='asteapta')],['Beta',cnt(r=>r.state==='beta')],['Plătite',cnt(r=>r.state==='platit')],['Expiră în 7 zile',cnt(soon)],['Venit lunar',mrr+' €']]
.map(([a,b])=>`<div class="kpi"><small>${a}</small><b>${b}</b></div>`).join('');
$('tabs').innerHTML=TABS.map(([k,l])=>`<button data-f="${k}" aria-pressed="${S.f===k}">${l}</button>`).join('');
const q=S.q.trim().toLowerCase();let rows=R.filter(r=>S.f==='toate'||(S.f==='curand'?soon(r):r.state===S.f));
if(q)rows=rows.filter(r=>[r.name,r.slug,r.owner,r.email,r.phone].join(' ').toLowerCase().includes(q));
$('list').innerHTML=rows.length?rows.map(card).join(''):'<div class="empty">Niciun cont aici.</div>'}
function card(r){const i=r.info||{},pl=S.plans[r.plan]||['—',0],tools=(i.unelte||[]).join(', ');
const until=r.until?(r.state==='beta'?'Beta până pe ':r.state==='expirat'?'A expirat pe ':'Plătit până pe ')+day(r.until):(r.status==='beta'?'Beta fără termen':'');
return `<article class="acc" data-id="${esc(r.id)}"><div class="top"><h2>${esc(r.name)}</h2><span class="slug">${esc(r.slug)}</span>
<span class="badge b-${r.state}">${esc(S.states[r.state]||r.state)}</span>${soon(r)?'<span class="badge b-asteapta">Expiră curând</span>':''}</div>
<div class="meta"><div><small>Pachet</small>${esc(pl[0])} · ${pl[1]} €/lună</div><div><small>Vrea să înceapă</small>${i.invitat?'Invitat de tine în beta':i.mod==='platit'?'Cu abonament plătit':i.mod==='beta'?'În beta, gratuit':'—'}</div>
<div><small>Acces</small>${esc(until||'—')}</div><div><small>Înscris</small>${ts(r.created)}</div>
<div><small>Contact</small>${esc(r.owner||'—')}</div><div><small>Email</small>${r.email?`<a href="mailto:${esc(r.email)}">${esc(r.email)}</a>`:'—'}</div>
<div><small>Telefon</small>${i.telefon?`<a href="tel:${esc(i.telefon)}">${esc(i.telefon)}</a>`:'—'}</div><div><small>Ultima activitate</small>${ts(r.last)}</div></div>
${i.domeniu||i.oameni||tools||i.problema?`<div class="more">${[i.domeniu,i.oameni&&('Oameni: '+i.oameni),tools&&('Lucrează cu: '+tools)].filter(Boolean).map(esc).join(' · ')}${i.problema?`<br>„${esc(i.problema)}”`:''}</div>`:''}
<div class="acts">${r.status==='beta'&&!r.until&&r.state==='beta'?'':`<div class="grp"><button class="ok" data-a="beta">Dă acces beta</button></div>`}
<div class="grp"><label for="u-${esc(r.id)}" style="font-size:13px">Plătit până pe</label><input type="date" id="u-${esc(r.id)}" value="${r.status==='platit'&&r.until?r.until:plus(1,'m')}">
<button class="pri" data-a="platit">Marchează plătit</button><button data-a="luna">+1 lună</button><button data-a="an">+12 luni</button></div>
<div class="grp"><select data-a="plan" aria-label="Pachet">${Object.entries(S.plans).map(([k,v])=>`<option value="${k}" ${k===r.plan?'selected':''}>${esc(v[0])}</option>`).join('')}</select>
${r.status==='suspendat'?'':'<button class="warn" data-a="suspenda">Suspendă</button>'}</div>
<div class="note"><input value="${esc(r.note)}" maxlength="2000" placeholder="Notă (doar pentru tine)" aria-label="Notă"><button data-a="nota">Salvează nota</button></div></div></article>`}
const IST={deschisa:'Deschisă',folosita:'Folosită',anulata:'Anulată',expirata:'Expirată'};
function invite(v){const open=v.state==='deschisa';
const d=[S.plans[v.plan]?.[0],v.until?'acces până pe '+day(v.until):'acces fără termen','creată pe '+ts(v.created),open&&'link valabil până pe '+ts(v.exp),v.sent&&'trimisă pe email pe '+ts(v.sent),v.cont&&'cont: '+v.cont].filter(Boolean);
return `<div class="ir" data-id="${esc(v.id)}"><div class="top"><b>${esc(v.firma||v.email||'Oricine are linkul')}</b>${v.firma&&v.email?`<span class="slug">${esc(v.email)}</span>`:''}<span class="badge b-${v.state}">${IST[v.state]}</span></div>
<div class="more">${d.map(esc).join(' · ')}</div>${open?`<div class="lnk acts"><input readonly value="${esc(v.link)}" aria-label="Linkul invitației"><button class="pri" data-i="copiaza">Copiază linkul</button>
${S.mail&&v.email?`<button data-i="trimite">${v.sent?'Trimite din nou':'Trimite pe email'}</button>`:''}<button class="warn" data-i="anuleaza">Anulează</button></div>`:''}</div>`}
function invites(){const L=S.invites||[],o=L.filter(v=>v.state==='deschisa'),x=L.filter(v=>v.state!=='deschisa'),was=$('io').querySelector('details')?.open;
$('io').innerHTML=o.map(invite).join('')+(x.length?`<details ${was?'open':''}><summary>Invitații încheiate (${x.length})</summary>${x.map(invite).join('')}</details>`:'')}
async function inv(body,msg){$('ix').textContent='';try{const r=await fetch('/api/dashboard/invitatie',{method:'POST',headers:{'Content-Type':'application/json','X-Cadru':'1'},body:JSON.stringify(body)});
const j=await r.json().catch(()=>({}));if(!r.ok){$('ix').textContent=j.error||'Nu a mers.';return false}S.invites=j.invites;invites();$('ix').textContent=j.warn||'';if(!j.warn)toast(msg);return true}catch(e){$('ix').textContent='Nu există conexiune. Încearcă din nou.';return false}}
$('if').addEventListener('submit',async ev=>{ev.preventDefault();const b=$('ib'),send=S.mail&&$('it').checked;b.disabled=true;
if(await inv({action:'creeaza',email:$('ie').value,firma:$('in').value,plan:$('ip').value,until:$('iu').value,trimite:send},send?'Invitație trimisă':'Invitație creată')){$('ie').value=$('in').value=$('iu').value='';$('it').checked=false}b.disabled=false});
$('io').addEventListener('click',async ev=>{const b=ev.target.closest('button[data-i]');if(!b)return;const w=b.closest('.ir'),id=w.dataset.id,f=w.querySelector('input');
if(b.dataset.i==='copiaza'){try{await navigator.clipboard.writeText(f.value);toast('Link copiat')}catch(e){f.focus();f.select();toast('Linkul e selectat: copiază-l')}return}
if(b.dataset.i==='anuleaza'&&!confirm('Anulezi invitația? Linkul nu va mai merge.'))return;
b.disabled=true;await inv({action:b.dataset.i,id},b.dataset.i==='trimite'?'Invitație trimisă':'Invitație anulată');b.disabled=false});
async function act(id,body,msg){try{const r=await fetch('/api/dashboard/cont',{method:'POST',headers:{'Content-Type':'application/json','X-Cadru':'1'},body:JSON.stringify(Object.assign({id},body))});
const j=await r.json().catch(()=>({}));if(!r.ok){toast(j.error||'Nu a mers.');return}const i=S.rows.findIndex(x=>x.id===id);if(i>=0)S.rows[i]=j.row;render();toast(msg)}catch(e){toast('Nu există conexiune.')}}
document.addEventListener('click',ev=>{const t=ev.target.closest('[data-f]');if(t){S.f=t.dataset.f;render();return}
const b=ev.target.closest('button[data-a]');if(!b)return;const a=b.closest('.acc'),id=a.dataset.id,r=S.rows.find(x=>x.id===id),inp=a.querySelector('input[type=date]');
const base=r.status==='platit'&&r.until&&r.until>=S.today?r.until:S.today,ext=(n)=>{const d=new Date(base+'T12:00:00');d.setMonth(d.getMonth()+n);if(base===S.today)d.setDate(d.getDate()-1);return d.toISOString().slice(0,10)};
switch(b.dataset.a){case'beta':act(id,{action:'beta'},'Acces beta acordat');break;
case'platit':if(!inp.value){toast('Alege data');return}act(id,{action:'platit',until:inp.value},'Marcat plătit până pe '+day(inp.value));break;
case'luna':act(id,{action:'platit',until:ext(1)},'Prelungit cu o lună');break;case'an':act(id,{action:'platit',until:ext(12)},'Prelungit cu 12 luni');break;
case'suspenda':if(confirm(`Suspenzi accesul pentru ${r.name}? Datele rămân, dar firma nu mai intră în aplicație, portal și rezervări.`))act(id,{action:'suspenda'},'Acces suspendat');break;
case'nota':act(id,{action:'nota',note:a.querySelector('.note input').value},'Notă salvată');break}});
document.addEventListener('change',ev=>{const s=ev.target.closest('select[data-a=plan]');if(s)act(s.closest('.acc').dataset.id,{action:'plan',plan:s.value},'Pachet schimbat')});
$('q').addEventListener('input',()=>{S.q=$('q').value;render()});load();
</script></body></html>""".replace("__TEMA__", TEMA_CSS).replace("__MARCA__", MARCA)


# ================================================================ HTTP
FILE_MAX = 5 * 1024 * 1024        # un contract sau o factură salvată (HTML); cele reale au zeci sau sute de KB
FILES_MAX_COUNT = 5000            # fișiere salvate pe firmă
FILES_MAX_TOTAL = 300 * 1024 * 1024  # spațiu pe firmă pentru fișiere, în baza comună tuturor firmelor
SLOTS_PER_WINDOW, SLOTS_WINDOW = 120, 600  # cereri de ore libere pe IP în 10 minute (calculul e greu: 180 de zile)
ANAF_PER_WINDOW, ANAF_WINDOW = 30, 600     # căutări ANAF pe firmă în 10 minute (ANAF e comun tuturor firmelor)
_hits = {}
_hits_lock = threading.Lock()


def rate_hit(key, limit, window):
    """True dacă cheia a atins limita în fereastră; altfel numără cererea."""
    now = time.time()
    with _hits_lock:
        if len(_hits) > 20000:  # memoria nu crește fără limită
            for k in [k for k, v in _hits.items() if not v or now - v[-1] > 86400]:
                del _hits[k]
        lst = [t for t in _hits.get(key, []) if now - t < window]
        if len(lst) >= limit:
            _hits[key] = lst
            return True
        _hits[key] = lst + [now]
        return False


CLIENT_POSTS = 120  # acțiuni pe oră ale unui client în portal (mesaje, priorități, „am văzut”)


def slots_too_many(ip):
    return rate_hit("slots:" + ip, SLOTS_PER_WINDOW, SLOTS_WINDOW)


FILE_RE = re.compile(r"[\w .,()&+-]{1,120}\.html", re.UNICODE)
PORTAL_RE = re.compile(r"/f/([a-z0-9-]{3,40})(/.*)?")
SLUG_PATH_RE = re.compile(r"/([a-z0-9-]{3,40})(/.*)?")
DRIVE_FRAMES = "https://drive.google.com https://docs.google.com"  # singurele pagini care se pot deschide în portalul clienților


def rest_kind(rest):
    """Cui îi aparține o cale de sub /<firma>: team, client sau book. Rădăcina e a tuturor."""
    if rest in ("", "/"):
        return "root"
    if rest == "/portal" or rest.startswith("/p/"):
        return "team"
    if rest == "/client" or rest.startswith("/c/"):  # /c/email: dezabonarea din email, fără login
        return "client"
    return "book"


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
        # Railway rescrie X-Real-IP la fiecare cerere publică (un client nu-l poate falsifica); ultimul element din
        # X-Forwarded-For poate fi un server intern Railway, comun tuturor vizitatorilor
        real = (self.headers.get("X-Real-IP") or "").strip()
        if real:
            return real[:64]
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
        """Pe ce adresă a venit cererea: team (portal), book (rezervări), client (portalul clienților) sau admin."""
        h = self.host()
        if TEAM_HOST and h == TEAM_HOST:
            return "team"
        if BOOK_HOST and h == BOOK_HOST:
            return "book"
        if CLIENT_HOST and h == CLIENT_HOST:
            return "client"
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

    def send_public(self, body, frames=""):
        """Portalurile și pagina de rezervări: aceeași pagină, cu politica de conținut strictă."""
        return self.send_html(body, [("Content-Security-Policy", page_csp(body, frames))])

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
            u = c.one("SELECT u.id, u.email, u.pw_v, t.id, t.name, t.slug, u.name FROM users u JOIN tenants t ON t.id = u.tenant_id "
                      "WHERE u.id = ?", (s["subject"],))
            if not u or str(u[2]) != s["v"] or u[3] != s["tid"]:
                return None
            acc = account_get(c, u[3])
        return {"tid": u[3], "name": u[4], "slug": u[5], "uid": u[0], "email": u[1], "person": u[6], "ok": acc["ok"], "state": acc["state"],
                "until": acc["until"], "plan": acc["plan"], "platform": u[1].lower() in PLATFORM_ADMINS}

    def api_admin(self):
        """Adminul logat, doar pentru cereri făcute de aplicație (antetul X-Cadru nu poate fi trimis de alt site)."""
        if self.headers.get("X-Cadru") != "1":
            self.send_json(403, {"error": "Cerere refuzată"})
            return None
        a = self.admin()
        if not a:
            self.send_json(401, {"error": "Sesiunea a expirat. Intră din nou."})
            return None
        if not a["ok"]:  # fără acces activ (așteaptă, expirat, suspendat): nicio dată nu iese și nu intră
            self.send_json(402, {"error": "Contul firmei nu e activ acum.", "cont": a["state"]})
            return None
        return a

    def platform_admin(self):
        """Adminul platformei (emailul e în ALLBOARD_PLATFORM_ADMINS). Pentru oricine altcineva, pagina nu există."""
        if self.headers.get("X-Cadru") != "1":
            self.send_json(403, {"error": "Cerere refuzată"})
            return None
        a = self.admin()
        if not a or not a["platform"]:
            self.not_found()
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
            if CLIENT_URL and rest == "/client":
                return self.redirect(f"{CLIENT_URL}/{m.group(1)}")
            return self.portal_get(m.group(1), rest, f"/f/{m.group(1)}", "f")
        if path.startswith("/integrations/meta/"):
            return self.meta_public_get(path)
        if path == "/intra":
            if self.admin():
                return self.redirect("/")
            return self.send_html(LOGIN_PAGE)
        if path == "/iesi":
            # un link de pe alt site nu te poate scoate din cont (browserul spune de unde vine cererea)
            if (self.headers.get("Sec-Fetch-Site") or "") == "cross-site":
                return self.redirect("/")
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
        if path == "/inregistrare":
            tok = (urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get("invitatie") or [""])[0]
            if tok:
                with db.tx() as c:
                    inv = invite_open(c, tok)
                if inv:
                    return self.send_html(signup_page(inv))
            if self.admin():
                return self.redirect("/")
            return self.send_html(INVITE_OFF_PAGE if tok else signup_page())
        if path in ("/dashboard", "/platforma"):  # /platforma: adresa veche, duce la cea nouă
            a = self.admin()
            if not a:
                return self.redirect("/intra")
            if not a["platform"]:
                return self.not_found()
            if path == "/platforma":
                return self.redirect("/dashboard")
            return self.send_html(PLATFORM_PAGE)
        if path == "/api/dashboard/conturi":
            if not self.platform_admin():
                return
            return self.platform_list()
        if path in ("/", "/Allboard.html"):
            a = self.admin()
            if not a:
                with db.tx() as c:
                    any_tenant = c.one("SELECT 1 FROM tenants")
                return self.redirect("/configurare" if not any_tenant and SETUP_OPEN else "/intra")
            if not a["ok"]:
                return self.send_html(wait_page(a))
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
        if path.startswith("/integrations/meta/"):
            return self.meta_public_post(path)
        if path == "/api/intra":
            return self.login()
        if path == "/api/configurare":
            return self.setup_firm()
        if path == "/api/inregistrare":
            return self.signup()
        if path == "/api/dashboard/cont":
            a = self.platform_admin()
            if not a:
                return
            return self.platform_update(a)
        if path == "/api/dashboard/invitatie":
            a = self.platform_admin()
            if not a:
                return
            return self.invite_update(a)
        if path == "/anaf":
            a = self.api_admin()
            if not a:
                return
            return self.anaf(a)
        if path == "/api/clienti":
            a = self.api_admin()
            if not a:
                return
            return self.client_firm(a)
        if path == "/api/meta":
            a = self.api_admin()
            if not a:
                return
            return self.meta_firm(a)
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
            c.run("INSERT INTO accounts (tenant_id, plan, status, until, info, note, created, updated) VALUES (?, 'agentie', 'beta', '', '{}', ?, ?, ?)",
                  (tid, "Prima firmă, din configurare", now_s(), now_s()))
            tok = sess_new(c, "admin", tid, uid, 1)
            audit(c, tid, email, "configurare", self.ip())
        return self.send_json(200, {"ok": True}, [self.set_cookie("ab_a", tok, SESSION_DAYS * 86400)])

    # ---------- înscrierea unei firme noi (contul așteaptă până îi dai acces din panou)
    def signup(self):
        ip = self.ip()
        if self.headers.get("X-Cadru") != "1":
            return self.send_json(403, {"error": "Cerere refuzată"})
        try:
            req = self.json_body()
            g = lambda k, n=120: str(req.get(k) or "").strip()[:n]
            firma, slug, nume, tel = g("firma"), g("slug", 40).lower(), g("nume"), g("telefon", 40)
            email, pw = g("email", 254).lower(), str(req.get("parola") or "")[:1024]
            plan, mod, tok = g("pachet", 20), g("mod", 20), g("invitatie", 101)
            unelte = [str(x)[:60] for x in (req.get("unelte") or [])][:8] if isinstance(req.get("unelte"), list) else []
            info = {"mod": mod if mod in ("beta", "platit") else "beta", "telefon": tel, "domeniu": g("domeniu", 80),
                    "oameni": g("oameni", 20), "unelte": unelte, "problema": g("problema", 2000), "acord": now_s(), "ip": ip}
        except Exception:
            return self.send_json(400, {"error": "Cerere invalidă"})
        if req.get("website"):  # câmp ascuns: îl completează doar roboții
            time.sleep(0.4)
            return self.send_json(400, {"error": "Nu am putut crea contul."})
        if too_many_fails("signup:" + ip):
            return self.send_json(429, {"error": "Prea multe conturi noi de pe această rețea. Mai încearcă peste 15 minute."})
        inv = None
        if tok:  # invitat de Alex din panou: accesul e deja aprobat, cu pachetul din invitație
            with db.tx() as c:
                inv = invite_open(c, tok)
            if not inv:
                note_fail("signup:" + ip)
                return self.send_json(410, {"error": "Invitația nu mai e valabilă. Cere-ne una nouă."})
            if inv["email"] and email != inv["email"]:
                return self.send_json(400, {"error": f"Invitația e pentru {inv['email']}. Folosește acest email."})
            plan, info["mod"], info["invitat"] = inv["plan"], "beta", True
        if plan not in PLANS:
            return self.send_json(400, {"error": "Alege un pachet."})
        if not firma or not nume:
            return self.send_json(400, {"error": "Completează numele firmei și numele tău."})
        if not SLUG_RE.fullmatch(slug) or slug in RESERVED_SLUGS:
            return self.send_json(400, {"error": "Adresa firmei: 3–40 de litere mici, cifre sau cratimă (și nu poate fi un cuvânt rezervat)."})
        if not EMAIL_RE.fullmatch(email):
            return self.send_json(400, {"error": "Emailul nu pare corect."})
        if email in PLATFORM_ADMINS:  # panoul platformei se dă după email: nimeni nu-și face cont nou cu el
            note_fail("signup:" + ip)
            time.sleep(0.4)
            return self.send_json(409, {"error": "Adresa firmei sau emailul sunt deja folosite. Dacă ai cont, intră în cont."})
        if len(pw) < PW_MIN:
            return self.send_json(400, {"error": f"Parola trebuie să aibă minimum {PW_MIN} caractere."})
        if req.get("acord") is not True:
            return self.send_json(400, {"error": "Ca să creezi contul, bifează acordul cu termenii."})
        # de aici, orice încercare se numără (și cele refuzate), ca nimeni să nu poată verifica emailuri la nesfârșit
        if not take_attempt([("signup:" + ip, 10)]):
            return self.send_json(429, {"error": "Prea multe conturi noi de pe această rețea. Mai încearcă peste 15 minute."})
        with db.tx() as c:  # verificare rapidă înainte de calculul greu al parolei; cea sigură e mai jos, în tranzacție
            if c.one("SELECT 1 FROM tenants WHERE slug = ?", (slug,)) or c.one("SELECT 1 FROM users WHERE email = ?", (email,)):
                return self.send_json(409, {"error": "Adresa firmei sau emailul sunt deja folosite. Dacă ai cont, intră în cont."})
        h = pw_hash(pw)
        try:
            with db.tx() as c:
                if c.one("SELECT 1 FROM tenants WHERE slug = ?", (slug,)) or c.one("SELECT 1 FROM users WHERE email = ?", (email,)):
                    return self.send_json(409, {"error": "Adresa firmei sau emailul sunt deja folosite. Dacă ai cont, intră în cont."})
                tid, uid = str(uuid.uuid4()), str(uuid.uuid4())
                if inv and not invite_claim(c, inv, tid):
                    return self.send_json(410, {"error": "Invitația nu mai e valabilă. Cere-ne una nouă."})
                c.run("INSERT INTO tenants (id, slug, name, created) VALUES (?, ?, ?, ?)", (tid, slug, firma, now_s()))
                c.run("INSERT INTO users (id, tenant_id, email, name, pw, pw_v, role, created) VALUES (?, ?, ?, ?, ?, 1, 'owner', ?)",
                      (uid, tid, email, nume, h, now_s()))
                c.run("INSERT INTO accounts (tenant_id, plan, status, until, info, note, created, updated) VALUES (?, ?, ?, ?, ?, '', ?, ?)",
                      (tid, plan, "beta" if inv else "asteapta", inv["until"] if inv else "", json.dumps(info, ensure_ascii=False), now_s(), now_s()))
                tok = sess_new(c, "admin", tid, uid, 1)
                audit(c, tid, email, "inscriere", ip)
                if inv:
                    audit(c, tid, email, "invitatie-folosita:" + inv["id"], ip)
        except Exception as e:  # două înscrieri simultane cu aceeași adresă sau același email
            if "unique" in str(e).lower() or "duplicate" in str(e).lower():
                return self.send_json(409, {"error": "Adresa sau emailul sunt deja folosite."})
            raise
        note_fail("signup:" + ip)  # încă o dată la reușită: 5 conturi noi la 15 minute de pe aceeași adresă IP
        return self.send_json(200, {"ok": True}, [self.set_cookie("ab_a", tok, SESSION_DAYS * 86400)])

    # ---------- panoul platformei: toate firmele, pachetul, accesul
    def platform_rows(self, c, tid=None):
        q = ("SELECT t.id, t.slug, t.name, t.created, a.plan, a.status, a.until, a.info, a.note, "
             "(SELECT u.name FROM users u WHERE u.tenant_id = t.id ORDER BY u.created LIMIT 1), "
             "(SELECT u.email FROM users u WHERE u.tenant_id = t.id ORDER BY u.created LIMIT 1), "
             "(SELECT MAX(ts) FROM audit WHERE tenant_id = t.id AND action IN ('login', 'inscriere', 'import-date', 'configurare')), "
             "(SELECT MAX(updated) FROM docs WHERE tenant_id = t.id) "
             "FROM tenants t LEFT JOIN accounts a ON a.tenant_id = t.id")
        rows = c.all(q + (" WHERE t.id = ?" if tid else " ORDER BY t.created DESC"), (tid,) if tid else ())
        out = []
        for r in rows:
            ok, state = access_state(r[5] or "asteapta", r[6] or "")
            try:
                info = json.loads(r[7] or "{}")
            except Exception:
                info = {}
            info.pop("ip", None)
            out.append({"id": r[0], "slug": r[1], "name": r[2], "created": r[3], "plan": r[4] or "echipa", "status": r[5] or "asteapta",
                        "until": r[6] or "", "info": info, "note": r[8] or "", "owner": r[9] or "", "email": r[10] or "",
                        "last": max(r[11] or 0, r[12] or 0) or None, "ok": ok, "state": state})
        return out

    def platform_list(self):
        with db.tx() as c:
            rows, inv = self.platform_rows(c), self.invite_rows(c)
        return self.send_json(200, {"rows": rows, "plans": PLANS, "states": STATES, "today": today_ro().isoformat(),
                                    "invites": inv, "mail": MAIL_SENDS, "inviteDays": INVITE_DAYS})

    # ---------- invitațiile: acces beta dat din panou, fără cerere
    def invite_rows(self, c):
        names = dict(c.all("SELECT id, name FROM tenants WHERE id IN (SELECT tenant_id FROM invites)"))
        out = []
        for r in c.all(f"SELECT {INVITE_COLS} FROM invites ORDER BY created DESC LIMIT 200"):
            v = invite_row(r)
            tok, v["cont"] = v.pop("token"), names.get(v.pop("tenant_id"), "")
            v["link"] = self.invite_link(tok) if v["state"] == "deschisa" else ""
            out.append(v)
        return out

    def invite_link(self, tok):
        return f"{self.origin()}/inregistrare?invitatie={tok}"

    def invite_update(self, a):
        try:
            req = self.json_body()
            g = lambda k, n: str(req.get(k) or "").strip()[:n]
            action, iid = g("action", 20), g("id", 60)
            email, firma, plan, until = g("email", 254).lower(), g("firma", 120), g("plan", 20), g("until", 10)
        except Exception:
            return self.send_json(400, {"error": "Cerere invalidă"})
        send = action == "trimite" or (action == "creeaza" and req.get("trimite") is True)
        if send and not MAIL_SENDS:
            return self.send_json(400, {"error": "Emailurile nu sunt pornite. Copiază linkul și trimite-l tu."})
        if action == "creeaza":
            if email and not EMAIL_RE.fullmatch(email):
                return self.send_json(400, {"error": "Emailul nu pare corect."})
            if send and not email:
                return self.send_json(400, {"error": "Scrie emailul la care trimitem invitația."})
            if plan not in PLANS:
                return self.send_json(400, {"error": "Alege un pachet."})
            if until and (not valid_day(until) or until < today_ro().isoformat()):
                return self.send_json(400, {"error": "Data până la care are acces nu e corectă sau e în trecut."})
        with db.tx() as c:
            if action == "creeaza":
                if email and (email in PLATFORM_ADMINS or c.one("SELECT 1 FROM users WHERE email = ?", (email,))):
                    return self.send_json(409, {"error": "Există deja un cont cu acest email. Îi dai acces din lista de conturi."})
                if email and any(invite_row(r)["state"] == "deschisa" for r in c.all(f"SELECT {INVITE_COLS} FROM invites WHERE email = ?", (email,))):
                    return self.send_json(409, {"error": "Ai deja o invitație deschisă pentru acest email. O găsești în listă."})
                iid = str(uuid.uuid4())
                c.run("INSERT INTO invites (id, token, email, firma, plan, until, created, exp) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                      (iid, secrets.token_urlsafe(32), email, firma, plan, until, now_s(), now_s() + INVITE_DAYS * 86400))
            elif action not in ("trimite", "anuleaza"):
                return self.send_json(400, {"error": "Acțiune necunoscută."})
            r = c.one(f"SELECT {INVITE_COLS} FROM invites WHERE id = ?", (iid,))
            v = invite_row(r) if r else None
            if not v:
                return self.send_json(404, {"error": "Invitația nu există."})
            if v["state"] != "deschisa":
                return self.send_json(409, {"error": "Invitația nu mai e deschisă. Reîncarcă pagina."})
            if action == "trimite" and not v["email"]:
                return self.send_json(400, {"error": "Invitația nu are email. Copiază linkul și trimite-l tu."})
            if action == "anuleaza":
                c.run("UPDATE invites SET revoked = ? WHERE id = ? AND used = 0", (now_s(), iid))
            audit(c, "", a["email"], f"invitatie:{action}:{iid}", self.ip())
        warn = self.invite_mail(v) if send else ""  # în afara tranzacției: ceilalți nu așteaptă după Google
        with db.tx() as c:
            if send and not warn:
                c.run("UPDATE invites SET sent = ? WHERE id = ?", (now_s(), iid))
            inv = self.invite_rows(c)
        return self.send_json(200, {"ok": True, "id": iid, "invites": inv, "warn": warn})

    def invite_mail(self, v):
        """Trimite invitația pe email. Întoarce "" dacă a plecat, altfel ce să vadă Alex."""
        if rate_hit("mail:invitatii", MAIL_PER_FIRM, 86400):
            return "S-a atins limita de emailuri pe azi. Copiază linkul și trimite-l tu."
        ro = lambda d: d.strftime("%d.%m.%Y")
        last = today_ro() + dt.timedelta(days=max(0, (v["exp"] - now_s()) // 86400))
        until = dt.date.fromisoformat(v["until"]) if v["until"] else None
        msg = cm.invite(self.invite_link(v["token"]), v["firma"], ro(min(last, until) if until else last), ro(until) if until else "")
        msg.update(to=v["email"], name="Allboard", id=cm.message_id("invitatie", v["id"], str(now_s() // 60)))
        if CONTACT_EMAIL:
            msg["replyTo"] = CONTACT_EMAIL
        try:
            cm.send(MAIL_URL, MAIL_KEY, msg)
            return ""
        except Exception as e:  # adresa nu ajunge în jurnal
            print("Invitație netrimisă:", type(e).__name__, str(e)[:160] if isinstance(e, cm.MailError) else "", flush=True)
            return "Emailul nu a plecat, dar invitația e valabilă. Copiază linkul și trimite-l tu."

    def platform_update(self, a):
        try:
            req = self.json_body()
            tid, action = str(req.get("id") or ""), str(req.get("action") or "")
        except Exception:
            return self.send_json(400, {"error": "Cerere invalidă"})
        sets = {}
        if action == "beta":
            until = str(req.get("until") or "")
            if until and not valid_day(until):
                return self.send_json(400, {"error": "Data nu e corectă."})
            sets = {"status": "beta", "until": until}
        elif action == "platit":
            until = str(req.get("until") or "")
            if not valid_day(until):
                return self.send_json(400, {"error": "Alege până când e plătit."})
            if until < today_ro().isoformat():
                return self.send_json(400, {"error": "Data e în trecut."})
            sets = {"status": "platit", "until": until}
        elif action == "suspenda":
            sets = {"status": "suspendat"}
        elif action == "plan":
            if req.get("plan") not in PLANS:
                return self.send_json(400, {"error": "Pachet necunoscut."})
            sets = {"plan": req["plan"]}
        elif action == "nota":
            sets = {"note": str(req.get("note") or "")[:2000]}
        else:
            return self.send_json(400, {"error": "Acțiune necunoscută."})
        with db.tx() as c:
            if not c.one("SELECT 1 FROM tenants WHERE id = ?", (tid,)):
                return self.send_json(404, {"error": "Contul nu există."})
            c.run("INSERT INTO accounts (tenant_id, plan, status, until, info, note, created, updated) VALUES (?, 'echipa', 'asteapta', '', '{}', '', ?, ?) "
                  "ON CONFLICT (tenant_id) DO NOTHING", (tid, now_s(), now_s()))
            had = meta_allowed(account_get(c, tid))
            c.run("UPDATE accounts SET " + ", ".join(f"{k} = ?" for k in sets) + ", updated = ? WHERE tenant_id = ?",
                  tuple(sets.values()) + (now_s(), tid))
            audit(c, tid, a["email"], "platforma:" + action + (":" + sets["until"] if sets.get("until") else ""), self.ip())
            if META_ON and not had and meta_allowed(account_get(c, tid)):
                meta_resume(c, tid)
            row = self.platform_rows(c, tid)[0]
        if META_ON:
            _meta_wake.set()
        return self.send_json(200, {"ok": True, "row": row})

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
        keys = [("ip:" + ip, ADMIN_IP_TRIES), ("em:" + email, ADMIN_EMAIL_TRIES)]
        if not take_attempt(keys):
            return self.send_json(429, {"error": "Prea multe încercări. Mai încearcă peste 15 minute."})
        with db.tx() as c:
            u = c.one("SELECT id, tenant_id, pw, pw_v FROM users WHERE email = ?", (email,))
        ok = pw_check(u[2] if u else _DUMMY, pw) and bool(u) and bool(pw)
        if ok:
            give_back([k for k, _ in keys])
        if not ok:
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
                                        "folder": a["name"], "user": a["email"], "person": a["person"], "platform": a["platform"], "hasData": has, "meta": self.meta_for(a)})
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
        if path == "/api/clienti":
            with db.tx() as c:
                d, _, _ = doc_get(c, tid, "data")
            return self.send_json(200, {"cportal": (d or {}).get("cportal") or {}})
        if path == "/api/meta":
            return self.meta_reply(a) if self.meta_for(a) else self.not_found()
        if path == "/api/meta/leaduri":  # ce a intrat de la numărul `dupa` încoace, ca aplicația deschisă să le arate
            after = (urllib.parse.parse_qs(self.path.partition("?")[2]).get("dupa") or ["0"])[0]
            with db.tx() as c:
                log = ml.journal(doc_get(c, tid, "metaleads")[0])
                bad = c.all("SELECT name, err FROM meta_pages WHERE tenant_id = ? AND err <> '' ORDER BY created", (tid,)) if self.meta_can(a) else []
            after = int(after) if re.fullmatch(r"\d{1,12}", after) else 0
            return self.send_json(200, {"items": [x for x in log["items"] if x["n"] > after], "vechi": after < log["cut"],
                                        "probleme": [{"name": r[0], "off": r[1] == "token", "text": META_ERR.get(r[1], "")} for r in bad]})
        if path == "/api/status":
            url = f"{TEAM_URL}/{a['slug']}" if TEAM_URL else f"{self.origin()}/f/{a['slug']}"
            return self.send_json(200, {"tunnel": "on", "url": url, "bookUrl": self.book_url(a["slug"]),
                                        "clientUrl": f"{CLIENT_URL}/{a['slug']}" if CLIENT_URL else f"{self.origin()}/f/{a['slug']}/client", "error": "", "local": url, "mailFrom": MAIL_FROM if MAIL_SENDS else "",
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
            # lead-urile din Meta venite cât timp tab-ul avea date vechi; regula e a cloud-ului, nu și a versiunii locale
            leads = ml.journal(doc_get(c, tid, "metaleads")[0])
            fixed = ml.clamp(data, leads)
            if cur is not None and not imp and ml.too_old(data, leads):
                return self.send_json(409, {"error": "Datele din acest tab sunt prea vechi.", "conflict": True})
            changed, news_at = core.merge_for_save(data, None if imp else cur, log or []), None
            changed = ml.merge(data, leads) or fixed or changed
            if cur is not None and not imp:
                try:  # noutățile pentru clienți nu au voie să oprească salvarea firmei
                    news_at = dt.datetime.now(dt.timezone.utc)
                    changed = cp.track(cur, data, news_at, today_ro()) or changed
                except Exception as e:
                    print("Eroare la noutăți:", type(e).__name__, e, flush=True)
            backup_today(c, tid)
            if imp and cur is not None:
                # starea dinaintea importului rămâne copia zilei, ca să se poată reveni
                c.run("INSERT INTO backups (tenant_id, day, body) VALUES (?, ?, ?) "
                      "ON CONFLICT (tenant_id, day) DO UPDATE SET body = excluded.body",
                      (tid, dt.date.today().isoformat(), json.dumps(cur, ensure_ascii=False)))
            doc_put(c, tid, "data", json.dumps(data, ensure_ascii=False) if changed else raw.decode("utf-8"), ver, edit_bump=True)
            if news_at and MAIL_ON:
                mail_queue(c, tid, data, news_at)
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
        content = str(req.get("content", ""))
        if len(content) > FILE_MAX:
            return self.send_json(413, {"error": "Fișierul e prea mare."})
        with db.tx() as c:
            n, total = c.one("SELECT COUNT(*), COALESCE(SUM(LENGTH(body)), 0) FROM files WHERE tenant_id = ? AND NOT (folder = ? AND name = ?)",
                             (a["tid"], parts[0], parts[1]))
            if n >= FILES_MAX_COUNT or total + len(content) > FILES_MAX_TOTAL:
                return self.send_json(507, {"error": "Spațiul pentru fișiere al firmei e plin. Scrie-ne și îl mărim."})
            c.run("INSERT INTO files (tenant_id, folder, name, body, updated) VALUES (?, ?, ?, ?, ?) "
                  "ON CONFLICT (tenant_id, folder, name) DO UPDATE SET body = excluded.body, updated = excluded.updated",
                  (a["tid"], parts[0], parts[1], content, now_s()))
        return self.send_json(200, {"ok": True})

    def anaf(self, a):
        if rate_hit("anaf:" + a["tid"], ANAF_PER_WINDOW, ANAF_WINDOW):
            return self.send_json(429, {"error": "Prea multe căutări ANAF. Mai încearcă peste câteva minute."})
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
        """Firma de la adresa dată, doar dacă are acces activ: fără acces, portalul și rezervările nu există."""
        with db.tx() as c:
            t = tenant_by_slug(c, slug)
            if not t or not account_get(c, t[0])["ok"]:
                return None
        return {"tid": t[0], "slug": t[1], "name": t[2]}

    def tenant_data(self, tid):
        with db.tx() as c:
            d, _, _ = doc_get(c, tid, "data")
        return d

    def booking_data(self, tid):
        """Datele pentru pagina de rezervări; cu modulul Calendar debifat, pagina e oprită."""
        d = self.tenant_data(tid) or {}
        return d if mod_on(d, "calendar") else dict(d, booking=dict(d.get("booking") or {}, enabled=False))

    def member(self, t):
        """(date, colaborator) pentru sesiunea de portal, doar dacă sesiunea e a acestei firme."""
        with db.tx() as c:
            s = sess_get(c, "portal", self.cookie_val("ab_p"))
        if not s or s["tid"] != t["tid"]:
            return None, None
        d = self.tenant_data(t["tid"]) or {}
        m = next((x for x in d.get("team", []) if x.get("id") == s["subject"]), None)
        if not m or not m.get("auth") or str(m["auth"].get("v")) != s["v"] or not mod_on(d, "echipa"):
            return d, None
        return d, m

    def portal_cookie(self, base, tok, max_age):
        return self.set_cookie("ab_p", tok, max_age, path=base, same="Strict")

    @staticmethod
    def allowed(role, rest):
        """Pe team.* merge doar portalul echipei, pe book.* doar rezervările, pe client.* doar portalul clienților;
        pe /f/<firma>/ toate."""
        return role == "f" or rest_kind(rest) in ("root", role)

    def portal_get(self, slug, rest, base, role):
        if not self.allowed(role, rest):
            return self.not_found()
        t = self.tenant(slug)
        if not t:
            return self.not_found()
        if role == "book" and rest in ("", "/"):
            return self.send_public(page_for("booking", base))
        if rest == "/client" or (role == "client" and rest in ("", "/")):
            if role == "client" and rest == "/client":
                return self.redirect(base)
            return self.send_public(page_for("client", base), DRIVE_FRAMES)
        if rest == "":
            return self.redirect(base + "/")
        if rest in ("/", "/portal"):
            return self.send_public(page_for("portal", base))
        if rest == "/rezerva":
            if role == "team":
                return self.not_found()
            return self.send_public(page_for("booking", base))
        if rest == "/b/api/config":
            return self.send_json(200, core.booking_public(self.booking_data(t["tid"])))
        if rest == "/b/api/slots":
            if slots_too_many(self.ip()):
                return self.send_json(429, {"error": "Prea multe cereri. Mai încearcă peste câteva minute."})
            q = urllib.parse.parse_qs(self.path.partition("?")[2])
            d = self.booking_data(t["tid"])
            bt = core.book_type(d, (q.get("type") or [""])[0]) if (d.get("booking") or {}).get("enabled") else None
            if not bt:
                return self.send_json(404, {"error": "Tipul de programare nu e disponibil"})
            try:
                bt = core.book_with_dur(bt, (q.get("dur") or [""])[0])
            except core.BookError as e:
                return self.send_json(e.code, {"error": e.msg})
            return self.send_json(200, {"days": core.book_slots(d, bt, (q.get("city") or [""])[0])})
        if rest in ("/p/api/brand", "/c/api/brand"):
            d = self.tenant_data(t["tid"]) or {}
            b = d.get("brand") or {}
            return self.send_json(200, {"studio": {"nume": (d.get("studio") or {}).get("nume", "")},
                                        "brand": {k: b.get(k, "") for k in ("logo", "logoDark", "accent", "font")}})
        if rest == "/p/api/me":
            d, m = self.member(t)
            if not m:
                return self.send_json(401, {"error": "Nu ești logat"})
            return self.send_json(200, core.portal_view(d, m["id"]))
        if rest == "/c/email":
            return self.mail_off(t, base, (urllib.parse.parse_qs(self.path.partition("?")[2]).get("k") or [""])[0], False)
        if rest == "/c/api/me":
            d, acc = self.client_acc(t)
            if not acc:
                return self.send_json(401, {"error": "Nu ești logat"})
            return self.send_json(200, self.client_json(d, acc, t))
        mt = re.fullmatch(r"/p/ical/([A-Za-z0-9_-]{20,80})\.ics", rest)
        if mt:
            d = self.tenant_data(t["tid"]) or {}
            m = next((x for x in d.get("team", []) if x.get("icalToken") and hmac.compare_digest(x["icalToken"], mt.group(1)) and x.get("auth")), None)
            if not m or not mod_on(d, "echipa"):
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
        if rest == "/c/email":
            try:
                k = (urllib.parse.parse_qs(self.body(2048).decode("ascii", "ignore")).get("k") or [""])[0]
            except ValueError:
                k = ""
            return self.mail_off(t, base, k, True)
        if rest.startswith("/c/api/"):
            return self.client_post(t, rest[len("/c/api/"):], base)
        if rest == "/p/api/login":
            # doar cereri JSON trimise de aplicație: un formular de pe alt site nu poate loga pe cineva în portal
            if (self.headers.get("Content-Type") or "").split(";")[0].strip() != "application/json":
                return self.send_json(415, {"error": "Cerere invalidă"})
            ip = self.ip()
            if too_many_fails("pip:" + ip, core.PORTAL_IP_TRIES):
                return self.send_json(429, {"error": "Prea multe încercări. Mai încearcă peste 15 minute."})
            try:
                req = json.loads(self.body(core.LOGIN_MAX_BODY))
                user, pw = str(req.get("user", "")).strip().lower(), str(req.get("pass", ""))
            except Exception:
                return self.send_json(400, {"error": "Cerere invalidă"})
            d = self.tenant_data(t["tid"]) or {}
            if not mod_on(d, "echipa"):
                return self.send_json(403, {"error": PORTAL_OFF})
            m, err = core.portal_check_login(d, user, pw, ip, t["tid"])
            if err:
                return self.send_json(err[0], {"error": err[1]})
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

    # ---------- portalul clienților (regulile sunt în client_portal.py)
    def book_url(self, slug):
        return f"{BOOK_URL}/{slug}" if BOOK_URL else f"{self.origin()}/f/{slug}/rezerva"

    def client_acc(self, t):
        """(date, cont de client) pentru sesiunea din cookie, doar dacă e a acestei firme și contul are încă acces."""
        with db.tx() as c:
            s = sess_get(c, "client", self.cookie_val("ab_c"))
        if not s or s["tid"] != t["tid"]:
            return None, None
        d = self.tenant_data(t["tid"]) or {}
        acc = cp.account(d, s["subject"])
        if not acc or not acc.get("auth") or str(acc["auth"].get("v")) != s["v"] or not client_on(d):
            return d, None
        return d, acc

    def client_json(self, d, acc, t):
        on = (d.get("booking") or {}).get("enabled") and mod_on(d, "calendar")
        view = cp.client_view(d, acc, self.book_url(t["slug"]) if on else "", today_ro())
        if MAIL_ON and mail_wanted(d):
            view["mail"] = cp.box(d, acc["id"])["mail"] != "off"
        return view

    def client_cookie(self, base, tok, max_age):
        return self.set_cookie("ab_c", tok, max_age, path=base, same="Strict")

    def client_post(self, t, what, base):
        # doar cereri JSON trimise de pagină: un formular de pe alt site nu poate face nimic în numele clientului
        if (self.headers.get("Content-Type") or "").split(";")[0].strip() != "application/json":
            return self.send_json(415, {"error": "Cerere invalidă"})
        if what == "login":
            ip = self.ip()
            if too_many_fails("pip:" + ip, core.PORTAL_IP_TRIES):
                return self.send_json(429, {"error": "Prea multe încercări. Mai încearcă peste 15 minute."})
            try:
                req = self.json_body(core.LOGIN_MAX_BODY)
                user, pw = str(req.get("user", "")).strip().lower(), str(req.get("pass", ""))
            except Exception:
                return self.send_json(400, {"error": "Cerere invalidă"})
            d = self.tenant_data(t["tid"]) or {}
            if not client_on(d):
                return self.send_json(403, {"error": CLIENT_OFF})
            acc, err = core.portal_check_login(d, user, pw, ip, "c:" + t["tid"], cp.accounts(d))
            if err:
                return self.send_json(err[0], {"error": "Email sau parolă greșită" if err[0] == 401 else err[1]})
            with db.tx() as c:
                tok = sess_new(c, "client", t["tid"], acc["id"], acc["auth"].get("v"))
            return self.send_json(200, {"ok": True}, [self.client_cookie(base, tok, SESSION_DAYS * 86400)])
        if what == "logout":
            with db.tx() as c:
                sess_drop(c, self.cookie_val("ab_c"))
            return self.send_json(200, {"ok": True}, [self.client_cookie(base, "", 0)])
        fn = {"mesaj": cp.client_send, "plan": lambda d, acc, req, now: cp.client_plan(d, acc, req, now, today_ro()),
              "email": cp.client_mail, "vazut": lambda d, acc, req, now: cp.client_seen(d, acc, now)}.get(what)
        if not fn:
            return self.not_found()
        _, acc = self.client_acc(t)
        if not acc:
            return self.send_json(401, {"error": "Sesiunea a expirat. Intră din nou."})
        if rate_hit(f"client:{t['tid']}:{acc['id']}", CLIENT_POSTS, 3600):
            return self.send_json(429, {"error": "Prea multe mesaje într-o oră. Mai încearcă puțin mai târziu."})
        return self.client_write(t["tid"], lambda d: self.client_apply(d, acc, fn), lambda d: self.client_json(d, cp.account(d, acc["id"]), t))

    def client_apply(self, d, acc, fn):
        now_acc = cp.account(d, acc["id"])  # firma putea să-i oprească accesul între timp
        if not now_acc or (now_acc.get("auth") or {}).get("v") != acc["auth"].get("v"):
            raise cp.ClientError(401, "Sesiunea a expirat. Intră din nou.")
        fn(d, now_acc, self._req, dt.datetime.now(dt.timezone.utc))

    def client_write(self, tid, change, reply, queue_at=None):
        """Scrie în datele firmei fără să-i dea conflict adminului (crește doar version, ca la disponibilitate)."""
        try:
            self._req = self.json_body(16384)

            def commit():
                with db.tx() as c:
                    d, ver, _ = doc_get(c, tid, "data")
                    if d is None:
                        raise cp.ClientError(503, "Datele nu sunt disponibile acum")
                    change(d)
                    doc_put(c, tid, "data", d, ver)
                    if queue_at and MAIL_ON:
                        mail_queue(c, tid, d, queue_at)
                    return d
            return self.send_json(200, reply(with_retry(commit)))
        except cp.ClientError as e:
            return self.send_json(e.code, {"error": e.msg})
        except (ValueError, Conflict):
            return self.send_json(400, {"error": "Cerere invalidă"})

    def client_firm(self, a):
        """Răspunsurile firmei și „am văzut”, din aplicație."""
        now = dt.datetime.now(dt.timezone.utc)
        return self.client_write(a["tid"], lambda d: cp.firm_act(d, self._req, now), lambda d: {"cportal": d.get("cportal") or {}}, now)

    # ---------- lead-urile din reclamele Meta (regulile sunt în meta_leads.py)
    def meta_for(self, a):
        """Firma vede secțiunea. Pe Start vede doar că funcția e în alte pachete și poate deconecta o pagină rămasă."""
        return META_ON and (META_OPEN or a["platform"])

    def meta_can(self, a):
        return self.meta_for(a) and meta_allowed(a)

    def meta_redirect_uri(self):
        return self.origin() + "/integrations/meta/intoarcere"

    def meta_public_get(self, path):
        if not META_ON:
            return self.not_found()
        q = {k: v[0] for k, v in urllib.parse.parse_qs(self.path.partition("?")[2]).items()}
        if path == "/integrations/meta/webhook":  # verificarea făcută de Meta când se scrie adresa în panoul lor
            ch = q.get("hub.challenge", "")
            if q.get("hub.mode") == "subscribe" and hmac.compare_digest(q.get("hub.verify_token", "").encode(), META_VERIFY.encode()) and re.fullmatch(r"[\w-]{1,200}", ch, re.ASCII):
                return self.send_bytes(200, ch.encode(), "text/plain")
            return self.send_json(403, {"error": "Cerere refuzată"})
        if path == "/integrations/meta/intoarcere":
            return self.meta_back(q)
        if path == "/integrations/meta/stergere":
            code = q.get("cod", "")
            with db.tx() as c:
                r = c.one("SELECT ts FROM audit WHERE action = ?", ("meta-stergere:" + code,)) if re.fullmatch(r"[0-9a-f]{16}", code) else None
            body = (f"<h1>Datele au fost șterse</h1><p>Pe {dt.datetime.fromtimestamp(r[0]).strftime('%d.%m.%Y')} am șters accesul la Facebook și legătura cu contul tău. Cod de confirmare: {code}.</p>"
                    "<p>Your Facebook access tokens and account link have been deleted from Allboard.</p>" if r else
                    "<h1>Ștergerea datelor</h1><p>Ca să ștergem accesul Allboard la contul tău de Facebook, scoate aplicația din Facebook → Setări → Integrări pentru firme sau apasă „Deconectează” în Allboard → Setări.</p>")
            return self.send_html(META_PAGE.replace("__CSS__", FORM_CSS).replace("__BODY__", body))
        return self.not_found()

    def meta_public_post(self, path):
        if not META_ON:
            return self.not_found()
        try:
            raw = self.body(META_BODY)
        except ValueError:
            return self.send_json(413, {"error": "Cerere prea mare"})
        if path == "/integrations/meta/webhook":
            if not ml.sign_ok(_meta_env["APP_SECRET"], raw, self.headers.get("X-Hub-Signature-256")):
                return self.send_json(401, {"error": "Semnătură greșită"})
            try:
                got = ml.events(json.loads(raw))
            except Exception:
                got = []
            # răspunsul pleacă după ce anunțul e scris în bază: dacă scrierea pică, Meta îl retrimite (până la 36 de ore)
            with db.tx() as c:
                for pid, lid, form in got:
                    r = c.one("SELECT tenant_id FROM meta_pages WHERE page_id = ?", (pid,))
                    if r:
                        meta_enqueue(c, r[0], pid, lid, form)
                    else:
                        print("Meta: lead pentru o pagină neconectată", pid, flush=True)
            if got:
                _meta_wake.set()
            return self.send_bytes(200, b"EVENT_RECEIVED", "text/plain")
        if path in ("/integrations/meta/deauthorize", "/integrations/meta/stergere"):
            uid = ml.signed_request(_meta_env["APP_SECRET"], (urllib.parse.parse_qs(raw.decode("ascii", "ignore")).get("signed_request") or [""])[0])
            if not uid:
                return self.send_json(400, {"error": "Cerere invalidă"})
            delete = path.endswith("stergere")
            with db.tx() as c:
                pages = [meta_page_row(r) for r in c.all(f"SELECT {META_PAGE_COLS} FROM meta_pages WHERE fb_user = ?", (uid,))]
            for p in pages:
                meta_fail(p, "token")
            code = secrets.token_hex(8)
            with db.tx() as c:
                c.run("DELETE FROM meta_pick WHERE fb_user = ?", (uid,))
                if delete:
                    c.run("UPDATE meta_pages SET fb_user = '' WHERE fb_user = ?", (uid,))
                    audit(c, "", "", "meta-stergere:" + code)
            return self.send_json(200, {"url": f"{self.origin()}/integrations/meta/stergere?cod={code}", "confirmation_code": code} if delete else {"ok": True})
        return self.not_found()

    def meta_back(self, q):
        """Întoarcerea de la Facebook. Merge doar în sesiunea care a pornit conectarea, o singură dată."""
        a = self.admin()
        if not a:
            return self.redirect("/intra")
        with db.tx() as c:
            s = sess_get(c, "meta", q.get("state", ""))
            if s and s["tid"] == a["tid"] and s["subject"] == a["uid"]:
                sess_drop(c, q["state"])
            else:
                s = None
        if not s or not self.meta_can(a):
            return self.redirect("/?meta=expirat")
        if not q.get("code"):
            return self.redirect("/?meta=refuzat")
        try:
            uid, pages = META.login(q["code"][:2000], self.meta_redirect_uri())
        except ml.MetaError as e:
            print("Meta: conectare nereușită, firma", a["tid"], e, flush=True)
            return self.redirect("/?meta=eroare")
        if not pages:
            return self.redirect("/?meta=fara-pagini")
        with db.tx() as c:
            c.run("INSERT INTO meta_pick (tenant_id, fb_user, body, exp) VALUES (?, ?, ?, ?) ON CONFLICT (tenant_id) DO UPDATE SET "
                  "fb_user = excluded.fb_user, body = excluded.body, exp = excluded.exp",
                  (a["tid"], uid, ml.seal(META_KEY, json.dumps(pages), meta_aad(a["tid"], "alege")), now_s() + 3600))
        return self.redirect("/?meta=alege")

    def meta_reply(self, a, **extra):
        with db.tx() as c:
            st = meta_state(c, a["tid"])
            mine = {p["id"]: p for p in st["pages"]}
            pick = []
            for p in meta_picks(c, a["tid"])[0]:
                o = meta_page(c, p["id"])
                pick.append({"id": p["id"], "name": p["name"], "ok": p["ok"], "taken": bool(o and o["token"] and o["tenant_id"] != a["tid"]),
                             "mine": bool(mine.get(p["id"], {}).get("on"))})
        return self.send_json(200, dict(st, pick=pick, open=META_OPEN, inclus=self.meta_can(a), contact=CONTACT_EMAIL, **extra))

    def meta_firm(self, a):
        """Acțiunile din Setări → Facebook și Instagram. Pagina trebuie să fie a firmei logate."""
        if not self.meta_for(a):
            return self.not_found()
        tid = a["tid"]
        try:
            req = self.json_body(65536)
            action, pid = str(req.get("action") or ""), str(req.get("page") or "")
        except Exception:
            return self.send_json(400, {"error": "Cerere invalidă"})
        if action != "deconecteaza" and not self.meta_can(a):
            return self.send_json(403, {"error": "Lead-urile din Facebook și Instagram sunt în pachetele Echipă și Agenție."})
        if action == "start":
            with db.tx() as c:
                tok = sess_new(c, "meta", tid, a["uid"], "")
                c.run("UPDATE sessions SET exp = ? WHERE key = ?", (now_s() + 1800, sess_key(tok)))
            return self.send_json(200, {"url": META.login_url(self.meta_redirect_uri(), tok, META_CONFIG)})
        if action == "renunta":
            with db.tx() as c:
                c.run("DELETE FROM meta_pick WHERE tenant_id = ?", (tid,))
            return self.meta_reply(a)
        if action not in ("conecteaza", "formulare", "alege", "sincronizeaza", "deconecteaza") or not ml.ID_RE.fullmatch(pid):
            return self.send_json(400, {"error": "Cerere invalidă"})
        if rate_hit("meta:" + tid, 60, 600):
            return self.send_json(429, {"error": "Prea multe cereri. Mai încearcă peste câteva minute."})
        with db.tx() as c:
            p = meta_page(c, pid)
            picks, fb_user = meta_picks(c, tid)
        taken = "Pagina e conectată deja la altă firmă din Allboard. Trebuie deconectată de acolo întâi."
        try:
            if action == "conecteaza":
                new = next((x for x in picks if x["id"] == pid), None)
                if not new:
                    return self.send_json(410, {"error": "A trecut prea mult timp. Apasă din nou „Conectează Facebook”."})
                if p and p["token"] and p["tenant_id"] != tid:
                    return self.send_json(409, {"error": taken})
                META.subscribe(pid, new["token"])
                with db.tx() as c:
                    if not meta_save_page(c, tid, pid, new["name"], ml.seal(META_KEY, new["token"], meta_aad(tid, pid)), fb_user):
                        return self.send_json(409, {"error": taken})
                    audit(c, tid, a["email"], "meta:conectare:" + pid, self.ip())
                _meta_wake.set()
                return self.meta_reply(a)
            if not p or p["tenant_id"] != tid:
                return self.send_json(404, {"error": "Pagina nu e conectată."})
            if action == "deconecteaza":
                if p["token"]:
                    try:
                        META.unsubscribe(pid, meta_token(p))
                    except ml.MetaError as e:  # tokenul îl ștergem oricum, deci nu mai putem citi nimic
                        print("Meta: dezabonare nereușită, pagina", pid, e, flush=True)
                with db.tx() as c:
                    c.run("DELETE FROM meta_jobs WHERE tenant_id = ? AND page_id = ? AND state IN ('nou', 'esuat')", (tid, pid))
                    c.run("DELETE FROM meta_pages WHERE page_id = ? AND tenant_id = ?", (pid, tid))
                    c.run("DELETE FROM meta_pick WHERE tenant_id = ?", (tid,))
                    audit(c, tid, a["email"], "meta:deconectare:" + pid, self.ip())
                return self.meta_reply(a)
            if action == "alege":
                forms = req.get("forms")
                if not isinstance(forms, list) or len(forms) > ml.FORMS_MAX or not all(isinstance(x, str) and ml.ID_RE.fullmatch(x) for x in forms):
                    return self.send_json(400, {"error": "Cerere invalidă"})
                if req.get("all") is not True and not forms:
                    return self.send_json(400, {"error": "Alege cel puțin un formular sau deconectează pagina."})
                with db.tx() as c:
                    c.run("UPDATE meta_pages SET all_forms = ?, forms = ? WHERE page_id = ? AND tenant_id = ?", (1 if req.get("all") is True else 0, json.dumps(forms), pid, tid))
                return self.meta_reply(a)
            if not p["token"]:
                return self.send_json(409, {"error": META_ERR["token"]})
            if action == "formulare":
                return self.meta_reply(a, formulare=META.forms(pid, meta_token(p)))
            days = req.get("days")  # sincronizeaza; cu days, aduce și lead-urile mai vechi
            if days not in (None, 30, 90):
                return self.send_json(400, {"error": "Cerere invalidă"})
            n = meta_sync(p, now_s() - days * 86400 if days else None)
            with db.tx() as c:  # cele care nu s-au putut citi mai au o șansă
                c.run("UPDATE meta_jobs SET state = 'nou', due = ?, tries = 0 WHERE tenant_id = ? AND page_id = ? AND state IN ('nou', 'esuat')", (now_s(), tid, pid))
            _meta_wake.set()
            return self.meta_reply(a, nou=n)
        except ml.MetaError as e:
            print("Meta:", action, "nereușit, pagina", pid, e, flush=True)
            if e.kind in ("token", "acces") and action != "conecteaza" and p:
                meta_fail(p, e.kind)
            return self.send_json(502, {"error": META_ERR[e.kind]})
        except Conflict:
            return self.send_json(503, {"error": "Datele se salvează chiar acum. Încearcă din nou."})

    def mail_off(self, t, base, key, do):
        """„Nu mai vreau emailuri”, din email. Deschiderea linkului doar întreabă (unele programe de email deschid singure
        linkurile); oprirea se face la apăsarea butonului."""
        with db.tx() as c:
            r = c.one("SELECT acc FROM client_mail WHERE token = ? AND tenant_id = ?", (key, t["tid"])) if re.fullmatch(r"[\w-]{20,80}", key, re.ASCII) else None
        d = self.tenant_data(t["tid"]) or {}
        acc = cp.account(d, r[0]) if r else None
        firm = html_esc(str((d.get("studio") or {}).get("nume") or t["name"]))
        if not acc:
            body = "<h1>Linkul nu mai e valabil</h1><p>Poți opri emailurile din portal, la Noutăți.</p>"
        elif do:
            def commit():
                with db.tx() as c:
                    d, ver, _ = doc_get(c, t["tid"], "data")
                    cp.box(d, acc["id"])["mail"] = "off"
                    doc_put(c, t["tid"], "data", d, ver)
            with_retry(commit)
            body = f"<h1>Gata, nu mai primești emailuri</h1><p>Noutățile de la {firm} rămân în portal. De acolo le poți porni la loc, la Noutăți.</p>"
        else:
            body = (f'<h1>Oprești emailurile?</h1><p>Nu vei mai primi pe email noutățile de la {firm}. În portal le vezi în continuare.</p>'
                    f'<form method="post" action="{base}/c/email"><input type="hidden" name="k" value="{key}"><button>Oprește emailurile</button></form>')
        return self.send_html(MAIL_PAGE.replace("__CSS__", FORM_CSS).replace("__BODY__", body),
                              [("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; font-src data:; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")])

    def book(self, t):
        if core.book_too_many(self.ip(), t["tid"]):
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
                    if not mod_on(d, "calendar"):
                        raise core.BookError(403, "Rezervările online nu sunt active")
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
    if MAIL_SENDS:
        threading.Thread(target=mail_loop, daemon=True).start()
    if META_ON:
        threading.Thread(target=meta_loop, daemon=True).start()
    kind = "Postgres" if db.pg else "SQLite"
    print(f"Allboard cloud {BUILD}: http://{HOST}:{PORT}/ ({kind}{', configurare deschisă' if SETUP_OPEN else ''}{', trimite emailuri' if MAIL_SENDS else ''}{', Meta Lead Ads' if META_ON else ''})", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
