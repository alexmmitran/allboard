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
import platform_rules as pr  # noqa: E402  (panoul platformei: banii și emailurile automate)
import google_mail as gm  # noqa: E402  (emailurile trimise direct din Gmail-ul firmei)

BUILD = "cloud-2026-12-18-1"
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
# emailurile automate ale platformei, pornite și scrise din /dashboard (cloud/platform_rules.py)
PLAT_MAIL = bool(MAIL_SENDS and PUBLIC_URL and PLATFORM_ADMINS)
PLAT_PER_DAY, PLAT_PER_ROUND = 40, 10  # din cele cam 100 pe zi ale Gmailului comun; o rundă nu ține pe loc noutățile clienților
PLAT_NOTICE_GAP = int(os.environ.get("ALLBOARD_PLAT_GAP") or 900)  # anunțurile către Alex se adună, ca să nu mănânce din limita zilei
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
# emailurile trimise direct din contul Gmail al firmei (cloud/google_mail.py, docs/integrare-gmail.md). Fără cele trei
# chei, funcția nu există: aplicația deschide emailul în Gmail, ca până acum. TEST_URL ține locul Google în teste
_google_env = {k: (os.environ.get("ALLBOARD_GOOGLE_" + k) or "").strip() for k in ("CLIENT_ID", "CLIENT_SECRET", "KEY", "TEST_URL")}
GOOGLE_KEY = _google_env["KEY"]
GOOGLE_ON = bool(_google_env["CLIENT_ID"] and _google_env["CLIENT_SECRET"] and len(GOOGLE_KEY) >= 32)
_google_test = _google_env["TEST_URL"] if re.fullmatch(r"http://127\.0\.0\.1:\d+", _google_env["TEST_URL"]) else ""
GOOGLE = (gm.Google(_google_env["CLIENT_ID"], _google_env["CLIENT_SECRET"], *((_google_test + "/auth", _google_test + "/token", _google_test + "/revoke", _google_test) if _google_test else ()))
          if GOOGLE_ON else None)
GMAIL_RULE = "scris"  # în plat_mail: emailurile scrise de Alex din /dashboard, trimise din Gmail; nu intră în limita automatelor
GMAIL_PER_HOUR = 100  # emailuri pe oră de la o firmă; Gmail are și el limitele lui pe zi
GMAIL_BODY = 25 * 1024 * 1024  # cererea cu atașamentele în base64
SITE_URL = (os.environ.get("ALLBOARD_SITE_URL") or "https://allboard.ro").rstrip("/")
PLANS = pr.PLANS
META_PLANS = ("echipa", "agentie")  # pachetele cu lead-uri din Facebook și Instagram; valabil și în beta
STATES = {"asteapta": "Așteaptă", "beta": "Beta gratuit", "platit": "Plătit", "expirat": "Expirat", "suspendat": "Suspendat"}
# adrese pe care nu le poate lua o firmă: se văd în linkuri sau sunt pagini ale aplicației
RESERVED_SLUGS = {"api", "app", "admin", "book", "team", "demo", "www", "mail", "intra", "iesi", "configurare",
                  "inregistrare", "platforma", "dashboard", "healthz", "static", "assets", "allboard", "rezerva", "portal", "suport",
                  "client", "clienti"}
# Allboard ca „firmă”: pagina lui de Facebook și setările panoului stau pe acest rând din tenants. Se face la prima nevoie,
# adresa nu poate fi deschisă de nimeni (SLUG_RE nu acceptă ~), iar listele de firme îl sar
PLATFORM = "platforma"
LEAD_STATES = {"nou": "Nou", "contactat": "Contactat", "invitat": "Invitat", "cont": "Cont creat", "pierdut": "Pierdut"}
LEAD_KEEP = 365 * 86400  # un lead care nu și-a făcut cont se șterge după un an de la ultimul formular (politica de confidențialitate)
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
    # lead-urile din reclamele Allboard (nu ale firmelor). at = când a completat primul formular, last_at = ultimul, got_at = când
    # am aflat noi (0 = adus la import, nu se anunță); src = formular, reclamă, campanie; token = linkul „Nu mai vreau emailuri”
    """CREATE TABLE IF NOT EXISTS plat_leads (
        id TEXT PRIMARY KEY, at BIGINT NOT NULL, last_at BIGINT NOT NULL, got_at BIGINT NOT NULL DEFAULT 0, name TEXT NOT NULL DEFAULT '',
        company TEXT NOT NULL DEFAULT '', email TEXT NOT NULL DEFAULT '', phone TEXT NOT NULL DEFAULT '', city TEXT NOT NULL DEFAULT '',
        answers TEXT NOT NULL DEFAULT '', src TEXT NOT NULL DEFAULT '{}', state TEXT NOT NULL DEFAULT 'nou', note TEXT NOT NULL DEFAULT '',
        tenant_id TEXT NOT NULL DEFAULT '', mail_off INTEGER NOT NULL DEFAULT 0, token TEXT UNIQUE NOT NULL, updated BIGINT NOT NULL)""",
    # emailurile automate: un rând pe email și destinatar, deci același email nu pleacă de două ori. id = regula:cheia;
    # ref = lead-ul sau firma; state = nou (se încearcă) | trimis | esuat | sarit (a trecut momentul lui)
    """CREATE TABLE IF NOT EXISTS plat_mail (
        id TEXT PRIMARY KEY, rule TEXT NOT NULL, ref TEXT NOT NULL, addr TEXT NOT NULL DEFAULT '', state TEXT NOT NULL DEFAULT 'nou',
        due BIGINT NOT NULL, tries INTEGER NOT NULL DEFAULT 0, at BIGINT NOT NULL)""",
    # abonamentul fiecărei firme, pe lângă accounts. price = prețul ei lunar în cenți de euro (-1 = cel din pachet), activated =
    # ultima dată când a primit acces. provider, customer_id și sub_id sunt pentru Stripe, nefolosite încă
    """CREATE TABLE IF NOT EXISTS billing (
        tenant_id TEXT PRIMARY KEY REFERENCES tenants(id), price BIGINT NOT NULL DEFAULT -1, activated BIGINT NOT NULL DEFAULT 0,
        provider TEXT NOT NULL DEFAULT '', customer_id TEXT NOT NULL DEFAULT '', sub_id TEXT NOT NULL DEFAULT '', updated BIGINT NOT NULL)""",
    # plățile primite. Sumele sunt în bani sau cenți; rate = cursul × 10.000; eur = suma în cenți de euro, cea din rapoarte;
    # status = platit | anulat | restituit. provider_id = factura din Stripe, unică: același webhook nu notează plata de două ori
    """CREATE TABLE IF NOT EXISTS payments (
        id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(id), day TEXT NOT NULL, amount BIGINT NOT NULL, currency TEXT NOT NULL,
        rate BIGINT NOT NULL DEFAULT 10000, eur BIGINT NOT NULL, plan TEXT NOT NULL DEFAULT '', p_from TEXT NOT NULL, p_to TEXT NOT NULL,
        method TEXT NOT NULL DEFAULT 'transfer', invoice TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'platit',
        provider TEXT NOT NULL DEFAULT '', provider_id TEXT NOT NULL DEFAULT '', created BIGINT NOT NULL, updated BIGINT NOT NULL)""",
    "CREATE UNIQUE INDEX IF NOT EXISTS payments_provider ON payments (provider, provider_id) WHERE provider_id <> ''",
    # contul Gmail conectat de fiecare firmă (și de Allboard, pe rândul platforma), din care pleacă emailurile scrise în
    # aplicație. token = tokenul de reîmprospătare, criptat (gol: Google a retras accesul, firma reconectează); err = de ce
    """CREATE TABLE IF NOT EXISTS gmail_links (
        tenant_id TEXT PRIMARY KEY REFERENCES tenants(id), email TEXT NOT NULL, sub TEXT NOT NULL DEFAULT '', token TEXT NOT NULL DEFAULT '',
        err TEXT NOT NULL DEFAULT '', by_email TEXT NOT NULL DEFAULT '', sent INTEGER NOT NULL DEFAULT 0, last_sent BIGINT NOT NULL DEFAULT 0,
        created BIGINT NOT NULL)""",
    # cheltuielile Allboard, trecute de mână; monthly = se repetă lunar până la stop (gol = încă merge)
    """CREATE TABLE IF NOT EXISTS expenses (
        id TEXT PRIMARY KEY, day TEXT NOT NULL, amount BIGINT NOT NULL, currency TEXT NOT NULL, rate BIGINT NOT NULL DEFAULT 10000, eur BIGINT NOT NULL,
        kind TEXT NOT NULL DEFAULT 'altele', what TEXT NOT NULL DEFAULT '', monthly INTEGER NOT NULL DEFAULT 0, stop TEXT NOT NULL DEFAULT '',
        created BIGINT NOT NULL, updated BIGINT NOT NULL)""",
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
            plat_selftest(c, tid)
            gmail_save(c, tid, "ă@x.ro", "1", "cutie", "eu")
            gmail_save(c, tid, "b@x.ro", "2", "cutie2", "eu")
            c.run("UPDATE gmail_links SET sent = sent + 1, last_sent = ? WHERE tenant_id = ? AND token = ?", (now_s(), tid, "cutie2"))
            assert gmail_link(c, tid)["email"] == "b@x.ro" and gmail_state(c, tid)["sent"] == 1
            c.run("DELETE FROM gmail_links WHERE tenant_id = ?", (tid,))
            for t in ("meta_pick", "meta_jobs", "meta_pages", "payments", "billing"):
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
        for fn in (mail_round, plat_round):
            try:
                fn()
            except Exception as e:
                print("Eroare la emailuri:", type(e).__name__, flush=True)


# ---------------------------------------------------------------- panoul platformei: firmele, abonamentele, plățile
_people = {}  # câți oameni cu cont are fiecare firmă, pe versiunea datelor: {firmă: (versiune, număr)}


def firm_exists(c, tid):
    return tid != PLATFORM and bool(c.one("SELECT 1 FROM tenants WHERE id = ?", (tid,)))


def firm_rows(c, tid=None):
    """Firmele, așa cum le vede Alex: pachetul, accesul, contactul și prețul. Din datele lor iese doar câți oameni au cont."""
    q = ("SELECT t.id, t.slug, t.name, t.created, a.plan, a.status, a.until, a.info, a.note, "
         "(SELECT u.name FROM users u WHERE u.tenant_id = t.id ORDER BY u.created LIMIT 1), "
         "(SELECT u.email FROM users u WHERE u.tenant_id = t.id ORDER BY u.created LIMIT 1), "
         "(SELECT MAX(ts) FROM audit WHERE tenant_id = t.id AND action IN ('login', 'inscriere', 'import-date', 'configurare')), "
         "(SELECT MAX(updated) FROM docs WHERE tenant_id = t.id), (SELECT COUNT(*) FROM users u WHERE u.tenant_id = t.id), "
         "(SELECT version FROM docs WHERE tenant_id = t.id AND name = 'data'), b.price, b.activated "
         "FROM tenants t LEFT JOIN accounts a ON a.tenant_id = t.id LEFT JOIN billing b ON b.tenant_id = t.id WHERE t.id <> ?")
    rows = c.all(q + (" AND t.id = ?" if tid else " ORDER BY t.created DESC"), (PLATFORM, tid) if tid else (PLATFORM,))
    out = []
    for r in rows:
        ok, state = access_state(r[5] or "asteapta", r[6] or "")
        try:
            info = json.loads(r[7] or "{}")
        except Exception:
            info = {}
        info.pop("ip", None)
        users, ver, plan, custom = int(r[13] or 0), r[14], r[4] or "echipa", -1 if r[15] is None else int(r[15])
        if ver is not None and _people.get(r[0], (None,))[0] != ver:
            _people[r[0]] = (ver, pr.people(doc_get(c, r[0], "data")[0], 0))
        n = users + (_people[r[0]][1] if ver is not None else 0)
        out.append({"id": r[0], "slug": r[1], "name": r[2], "created": r[3], "plan": plan, "status": r[5] or "asteapta",
                    "until": r[6] or "", "info": info, "note": r[8] or "", "owner": r[9] or "", "email": r[10] or "",
                    "last": max(r[11] or 0, r[12] or 0) or None, "ok": ok, "state": state, "people": n, "maxPeople": pr.PLAN_PEOPLE.get(plan, 0),
                    "custom": custom, "price": pr.price(plan, n, custom), "activated": int(r[16] or 0)})
    return out


def billing_set(c, tid, **sets):
    c.run("INSERT INTO billing (tenant_id, updated) VALUES (?, ?) ON CONFLICT (tenant_id) DO NOTHING", (tid, now_s()))
    c.run("UPDATE billing SET " + ", ".join(f"{k} = ?" for k in sets) + ", updated = ? WHERE tenant_id = ?", tuple(sets.values()) + (now_s(), tid))


def account_set(c, tid, sets):
    """Schimbă pachetul, starea sau termenul unei firme. Singurul loc din care o firmă existentă primește acces."""
    c.run("INSERT INTO accounts (tenant_id, plan, status, until, info, note, created, updated) VALUES (?, 'echipa', 'asteapta', '', '{}', '', ?, ?) "
          "ON CONFLICT (tenant_id) DO NOTHING", (tid, now_s(), now_s()))
    was = account_get(c, tid)
    c.run("UPDATE accounts SET " + ", ".join(f"{k} = ?" for k in sets) + ", updated = ? WHERE tenant_id = ?", tuple(sets.values()) + (now_s(), tid))
    now = account_get(c, tid)
    if now["ok"] and not was["ok"]:
        billing_set(c, tid, activated=now_s())
    if META_ON and meta_allowed(now) and not meta_allowed(was):
        meta_resume(c, tid)


PAY_COLS = "id, tenant_id, day, amount, currency, rate, eur, plan, p_from, p_to, method, invoice, note, status, provider, created"
EXP_COLS = "id, day, amount, currency, rate, eur, kind, what, monthly, stop, created"


def payment_add(c, tid, p, provider="", provider_id=""):
    """Notează o plată și prelungește accesul până la sfârșitul perioadei plătite. Pe aici trec plățile trecute de mână și, mai
    târziu, cele din Stripe: cu provider_id (factura Stripe), aceeași plată anunțată de două ori se notează o singură dată.
    Întoarce id-ul plății sau "" dacă era deja notată."""
    pid, t = str(uuid.uuid4()), now_s()
    if provider_id and c.one("SELECT 1 FROM payments WHERE provider = ? AND provider_id = ?", (provider, provider_id)):
        return ""
    acc = account_get(c, tid)
    c.run("INSERT INTO payments (id, tenant_id, day, amount, currency, rate, eur, plan, p_from, p_to, method, invoice, note, provider, provider_id, created, updated) "
          "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
          (pid, tid, p["day"], p["amount"], p["currency"], p["rate"], p["eur"], acc["plan"] or "echipa", p["from"], p["to"], p["method"], p["invoice"], p["note"],
           provider, provider_id, t, t))
    if p["to"] >= today_ro().isoformat():  # o plată veche, trecută pentru evidență, nu schimbă accesul
        account_set(c, tid, {"status": "platit", "until": max(p["to"], acc["until"] if acc["status"] == "platit" else "")})
    return pid


def payment_rows(c):
    names = dict(c.all("SELECT id, name FROM tenants"))
    out = []
    for r in c.all(f"SELECT {PAY_COLS} FROM payments ORDER BY day DESC, created DESC"):
        p = dict(zip(PAY_COLS.split(", "), r))
        p["tenant"], p["from"], p["to"] = p.pop("tenant_id"), p.pop("p_from"), p.pop("p_to")
        out.append(dict(p, name=names.get(p["tenant"], "")))
    return out


def expense_rows(c):
    return [dict(zip(EXP_COLS.split(", "), r)) for r in c.all(f"SELECT {EXP_COLS} FROM expenses ORDER BY day DESC, created DESC")]


def last_rates(c):
    """Ultimul curs scris pentru fiecare monedă, propus la următoarea plată."""
    rows = c.all("SELECT currency, rate, created FROM payments WHERE currency <> 'EUR'") + c.all("SELECT currency, rate, created FROM expenses WHERE currency <> 'EUR'")
    return {r[0]: r[1] for r in sorted(rows, key=lambda r: r[2])}


def day_ro(t):
    """Ziua din România a unui moment."""
    return ml._local(dt.datetime.fromtimestamp(t, dt.timezone.utc)).date()


def day_last(d):
    """Ultima secundă a unei zile din România."""
    try:
        from zoneinfo import ZoneInfo
        tz = ZoneInfo("Europe/Bucharest")
    except Exception:
        tz = None
    return int(dt.datetime(d.year, d.month, d.day, 23, 59, 59, tzinfo=tz).timestamp())


# ---------------------------------------------------------------- lead-urile din reclamele Allboard
LEAD_COLS = "id, at, last_at, got_at, name, company, email, phone, city, answers, src, state, note, tenant_id, mail_off, token"


def plat_tenant(c):
    c.run("INSERT INTO tenants (id, slug, name, created) VALUES (?, ?, 'Allboard', ?) ON CONFLICT (id) DO NOTHING", (PLATFORM, "~" + PLATFORM, now_s()))


def plat_leads(c, lid=None):
    out = []
    for r in c.all(f"SELECT {LEAD_COLS} FROM plat_leads " + ("WHERE id = ?" if lid else "ORDER BY last_at DESC LIMIT 2000"), (lid,) if lid else ()):
        x = dict(zip(LEAD_COLS.split(", "), r))
        x["src"] = json.loads(x["src"] or "{}")
        out.append(x)
    return out


def plat_lead_put(c, deal, old=False):
    """Un lead nou sau încă un formular de la același om (după email sau telefon): atunci răspunsurile noi se adaugă la el.
    `deal` e fișa făcută de ml.entry(), ca la firme. `old` = adus la import, deci nu se anunță."""
    m, t = deal["meta"], now_s()
    at, got = int(ml.when(m["at"]).timestamp()), 0 if old else t
    src = json.dumps({"form": m["formName"], "ad": m["adName"], "campaign": m["campaign"], "platform": m["platform"]}, ensure_ascii=False)
    firm = deal["company"] if deal["company"] not in (deal["contact"], deal["email"], deal["phone"], "Lead din Meta") else ""
    has = c.one("SELECT tenant_id FROM users WHERE email = ?", (deal["email"],)) if deal["email"] else None
    x = c.one("SELECT id, name, company, email, phone, city, answers, state, at, last_at FROM plat_leads "
              "WHERE (email <> '' AND email = ?) OR (phone <> '' AND phone = ?) ORDER BY last_at DESC LIMIT 1", (deal["email"], deal["phone"]))
    if x:
        keep = [x[i] or v for i, v in ((1, deal["contact"]), (2, firm), (3, deal["email"]), (4, deal["phone"]), (5, deal["city"]))]
        state = "cont" if has else "nou" if x[7] == "pierdut" and not old else x[7]
        c.run("UPDATE plat_leads SET name = ?, company = ?, email = ?, phone = ?, city = ?, answers = ?, src = ?, state = ?, at = ?, last_at = ?, "
              "got_at = CASE WHEN got_at > ? THEN got_at ELSE ? END, updated = ? WHERE id = ?",
              (*keep, "\n\n".join(v for v in (deal["notes"], x[6]) if v)[:8000], src, state, min(int(x[8]), at), max(int(x[9]), at), got, got, t, x[0]))
        return
    c.run("INSERT INTO plat_leads (id, at, last_at, got_at, name, company, email, phone, city, answers, src, state, tenant_id, token, updated) "
          "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
          (deal["id"], at, at, got, deal["contact"], firm, deal["email"], deal["phone"], deal["city"], deal["notes"], src, "cont" if has else "nou",
           has[0] if has else "", secrets.token_urlsafe(32), t))


def plat_lead_write(c, pid, leads):
    """Perechea lui meta_write pentru pagina Allboard: lead-urile intră în plat_leads, o singură dată fiecare."""
    if not c.one("SELECT 1 FROM meta_pages WHERE page_id = ? AND tenant_id = ?", (pid, PLATFORM)):
        return 0  # deconectată între timp
    n = 0
    for lead, form, old in leads:
        lid = str(lead.get("id") or "")
        if not ml.ID_RE.fullmatch(lid):
            continue
        meta_enqueue(c, PLATFORM, pid, lid, str(lead.get("form_id") or "")[:30])
        if c.one("SELECT state FROM meta_jobs WHERE tenant_id = ? AND lead_id = ?", (PLATFORM, lid))[0] == "gata":
            continue
        plat_lead_put(c, ml.entry(lead, form, 0, now_s(), old)["deal"], old)
        c.run("UPDATE meta_jobs SET state = 'gata', err = '' WHERE tenant_id = ? AND lead_id = ?", (PLATFORM, lid))
        last, n = int(ml.when(lead.get("created_time")).timestamp()), n + 1
        c.run("UPDATE meta_pages SET last_lead = CASE WHEN last_lead > ? THEN last_lead ELSE ? END WHERE page_id = ? AND tenant_id = ?", (last, last, pid, PLATFORM))
    return n


def plat_lead_drop(c, lid):
    """Șterge lead-ul și emailurile lui din listă. Rămâne doar id-ul lui Meta în meta_jobs, ca să nu fie adus din nou."""
    c.run("DELETE FROM plat_mail WHERE ref = ?", (lid,))
    return c.run("DELETE FROM plat_leads WHERE id = ?", (lid,)).rowcount == 1


def plat_lead_trim(c):
    for (lid,) in c.all("SELECT id FROM plat_leads WHERE last_at < ? AND state <> 'cont' LIMIT 200", (now_s() - LEAD_KEEP,)):
        plat_lead_drop(c, lid)


def lead_joined(c, email, tid):
    """Cineva și-a făcut cont: dacă era lead, apare cu „Cont creat” și nu mai primește emailuri de reamintire."""
    c.run("UPDATE plat_leads SET state = 'cont', tenant_id = ?, updated = ? WHERE email = ?", (tid, now_s(), email))


# ---------------------------------------------------------------- emailurile automate ale platformei
def plat_cfg(c):
    """Setările din /dashboard → Emailuri: {to, rules: {regula: {on, since, subject, text}}} și versiunea lor."""
    d, ver, _ = doc_get(c, PLATFORM, "emailuri")
    d = d or {}
    return {"to": d.get("to") or "", "rules": d.get("rules") or {}}, ver


def plat_to(cfg):
    """Unde ajung anunțurile pentru Alex."""
    return cfg["to"] or min(PLATFORM_ADMINS, default="")


def plat_text(cfg, rule):
    """(subiect, text): cele scrise de Alex sau cele standard."""
    r = cfg["rules"].get(rule) or {}
    return r.get("subject") or pr.MAILS[rule]["subject"], r.get("text") or pr.MAILS[rule]["text"]


def plat_sent_today(c):
    """Câte emailuri au plecat în ultimele 24 de ore. Un anunț către Alex despre mai multe lead-uri e un singur email."""
    return int(c.one("SELECT COUNT(*) FROM (SELECT DISTINCT rule, addr, at FROM plat_mail WHERE state = 'trimis' AND at > ? AND rule <> ?) x",
                     (now_s() - 86400, GMAIL_RULE))[0])


def plat_claim(c, mid, rule, ref):
    """Rezervă emailul înainte de trimitere, ca două procese (la un deploy) să nu-l trimită amândouă. Întoarce a câta
    încercare e, sau 0 dacă a plecat deja ori nu i-a venit rândul."""
    t = now_s()
    r = c.one("SELECT state, due, tries FROM plat_mail WHERE id = ?", (mid,))
    if not r:
        return c.run("INSERT INTO plat_mail (id, rule, ref, state, due, tries, at) VALUES (?, ?, ?, 'nou', ?, 1, ?) ON CONFLICT (id) DO NOTHING",
                     (mid, rule, ref, t + 600, t)).rowcount
    if r[0] != "nou" or int(r[1]) > t:
        return 0
    n = int(r[2]) + 1
    return n if c.run("UPDATE plat_mail SET due = ?, tries = ? WHERE id = ? AND due = ? AND state = 'nou'",
                      (t + 600 * 2 ** min(n - 1, 5), n, mid, int(r[1]))).rowcount == 1 else 0


def plat_wanted(c, on):
    """Emailurile care ar trebui trimise acum: [(id, regula, lead sau firmă)], cele mai importante întâi. `on` = regulile
    pornite, cu momentul pornirii: ce s-a întâmplat înainte de el nu trimite nimic."""
    now, today, out = now_s(), today_ro(), []
    for x in plat_leads(c) if any(pr.MAILS[r]["who"] == pr.FOR_LEAD for r in on) or "eu_lead" in on else []:
        v = {"id": x["id"], "at": x["at"], "got": x["got_at"], "last": x["last_at"], "email": x["email"], "off": x["mail_off"], "state": x["state"]}
        out += [(rule, key, t, x) for rule, key, t in pr.lead_mails(v, now)]
    for a in firm_rows(c) if any(pr.MAILS[r]["who"] == pr.FOR_FIRM for r in on) or "eu_cont" in on else []:
        out += [(rule, key, t, a) for rule, key, t in pr.firm_mails(a, now, today, day_last, lambda a=a: pr.used(doc_get(c, a["id"], "data")[0]))]
    out = [(f"{rule}:{key}", rule, x) for rule, key, t, x in out if rule in on and t > on[rule]]
    return sorted(out, key=lambda w: pr.ORDER[w[1]])


def plat_build(c, cfg, rule, x):
    """Emailul către un lead sau o firmă. None dacă adresa nu e bună."""
    if not cm.EMAIL_RE.fullmatch(x["email"]):
        return None
    subject, text = plat_text(cfg, rule)
    if pr.MAILS[rule]["who"] == pr.FOR_LEAD:
        inv = next((v for v in map(invite_row, c.all(f"SELECT {INVITE_COLS} FROM invites WHERE email = ?", (x["email"],))) if v["state"] == "deschisa"), None)
        link = PUBLIC_URL + "/inregistrare" + (f"?invitatie={inv['token']}" if inv else "?mod=beta")
        msg = pr.compose(rule, subject, text, x["name"], {}, link, f"{PUBLIC_URL}/email/stop?k={x['token']}", SITE_URL + "/confidentialitate/")
    else:
        vals = {"firma": x["name"], "pachet": PLANS.get(x["plan"], ("",))[0], "data": pr.ro_date(x["until"])}
        msg = pr.compose(rule, subject, text, x["owner"], vals, PUBLIC_URL + "/")
    return dict(msg, to=x["email"], name="Allboard", replyTo=CONTACT_EMAIL or MAIL_FROM)


def plat_notice(rule, xs, to):
    """Un singur email către Alex, cu toate lead-urile sau firmele noi."""
    if rule == "eu_lead":
        items = [(x["name"] or x["company"] or x["email"] or x["phone"] or "Lead", [x["company"], x["email"], x["phone"], x["city"], *x["answers"].split("\n\n")[0].split("\n")[1:7]]) for x in xs]
    else:
        items = [(x["name"], [f"Pachet {PLANS[x['plan']][0]}" if x["plan"] in PLANS else "", x["owner"], x["email"], x["info"].get("telefon"),
                              "A intrat cu invitație" if x["info"].get("invitat") else "Așteaptă să-i dai acces"]) for x in xs]
    return dict(pr.notice(rule, items, PUBLIC_URL + "/dashboard#" + ("leaduri" if rule == "eu_lead" else "conturi")), to=to, name="Allboard", replyTo="")


def plat_round():
    """Trimite emailurile automate care se cuvin acum. Rețeaua se folosește în afara tranzacției."""
    if not PLAT_MAIL:
        return
    batch = []
    with db.tx() as c:
        cfg, _ = plat_cfg(c)
        on = {k: int(v.get("since") or 0) for k, v in cfg["rules"].items() if k in pr.MAILS and v.get("on")}
        want = plat_wanted(c, on) if on else []
        ids = {w[0] for w in want}
        for (mid,) in c.all("SELECT id FROM plat_mail WHERE state = 'nou' AND due <= ?", (now_s(),)):
            if mid not in ids:  # regula e oprită, omul și-a făcut cont sau a trecut prea mult
                c.run("UPDATE plat_mail SET state = 'sarit' WHERE id = ? AND state = 'nou'", (mid,))
        left = min(PLAT_PER_ROUND, PLAT_PER_DAY - plat_sent_today(c))
        for rule in ("eu_lead", "eu_cont"):
            xs = [w for w in want if w[1] == rule]
            want = [w for w in want if w[1] != rule]
            if xs and not c.one("SELECT 1 FROM plat_mail WHERE rule = ? AND state = 'trimis' AND at > ?", (rule, now_s() - PLAT_NOTICE_GAP)):
                want.append(("", rule, xs))
        want.sort(key=lambda w: pr.ORDER[w[1]])
        for mid, rule, x in want:
            if len(batch) >= left:
                break
            if not mid:
                got = [(w, n) for w in x if (n := plat_claim(c, w[0], rule, w[2]["id"]))]
                if got:
                    batch.append(([w[0] for w, _ in got], max(n for _, n in got), plat_notice(rule, [w[2] for w, _ in got], plat_to(cfg))))
                continue
            n = plat_claim(c, mid, rule, x["id"])
            if n:
                msg = plat_build(c, cfg, rule, x)
                if msg:
                    batch.append(([mid], n, msg))
                else:
                    c.run("UPDATE plat_mail SET state = 'esuat' WHERE id = ?", (mid,))
    full = False
    for ids, n, msg in batch:
        state, due = "trimis", 0
        if not full:
            try:
                cm.send(MAIL_URL, MAIL_KEY, dict(msg, id=cm.message_id("platforma", *ids)))
            except Exception as e:  # adresa nu ajunge în jurnal
                print("Email automat netrimis:", ids[0].split(":")[0], type(e).__name__, str(e)[:160] if isinstance(e, cm.MailError) else "", flush=True)
                full = getattr(e, "quota", False)
                state = "nou" if full or n < MAIL_TRIES else "esuat"
        t = now_s()
        with db.tx() as c:
            for mid in ids:
                if full:  # limita zilei de la Google: așteaptă, fără să se numere ca eșec
                    c.run("UPDATE plat_mail SET due = ?, tries = ? WHERE id = ?", (t + 3 * 3600, n - 1, mid))
                elif state != "nou":
                    c.run("UPDATE plat_mail SET state = ?, addr = ?, at = ? WHERE id = ?", (state, msg["to"], t, mid))
        if state == "trimis" and not full:
            print("Email automat trimis:", ids[0].split(":")[0], flush=True)


def plat_selftest(c, tid):
    """Operațiile panoului pe bază, din selftest(): totul se anulează la sfârșit."""
    plat_tenant(c)
    plat_tenant(c)
    t, deal = now_s(), ml.entry({"id": "7", "field_data": [{"name": "email", "values": ["verificare@allboard.test"]}]}, {}, 0, 0)["deal"]
    deal["id"] = tid
    plat_lead_put(c, deal)
    plat_lead_put(c, dict(deal, contact="ă", notes="ă"))
    x = plat_leads(c, tid)[0]
    assert x["name"] == "ă" and x["answers"] == "ă" and x["state"] == "nou" and len([y for y in plat_leads(c) if y["id"] == tid]) == 1
    lead_joined(c, "verificare@allboard.test", tid)
    assert plat_leads(c, tid)[0]["tenant_id"] == tid
    assert plat_claim(c, tid, "lead_3", tid) == 1 and plat_claim(c, tid, "lead_3", tid) == 0
    c.run("UPDATE plat_mail SET due = ? WHERE id = ?", (t, tid))
    assert plat_claim(c, tid, "lead_3", tid) == 2
    n = plat_sent_today(c)
    c.run("UPDATE plat_mail SET state = 'trimis', addr = ?, at = ? WHERE id = ?", ("ă", t, tid))
    assert plat_sent_today(c) == n + 1
    cfg, ver = plat_cfg(c)
    doc_put(c, PLATFORM, "emailuri", cfg, ver)
    plat_wanted(c, {k: 0 for k in pr.MAILS})
    day = today_ro().isoformat()
    p = {"day": day, "amount": 4000, "currency": "EUR", "rate": 10000, "eur": 4000, "from": day, "to": "2099-01-01", "method": "transfer", "invoice": "ă", "note": ""}
    assert payment_add(c, tid, p, "verificare", tid) and not payment_add(c, tid, p, "verificare", tid)
    r = firm_rows(c, tid)[0]
    assert r["state"] == "platit" and r["until"] == "2099-01-01" and isinstance(r["price"], int)
    billing_set(c, tid, price=1234)
    assert firm_rows(c, tid)[0]["price"] == 1234
    c.run("INSERT INTO expenses (id, day, amount, currency, eur, kind, what, created, updated) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", (tid, day, 1, "EUR", 1, "altele", "ă", t, t))
    json.dumps([payment_rows(c), expense_rows(c), firm_rows(c)])
    assert plat_lead_drop(c, tid) and not plat_leads(c, tid)
    c.run("DELETE FROM expenses WHERE id = ?", (tid,))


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


def meta_reads(c, tid):
    """Se citesc acum lead-urile paginilor acestei firme? Pagina Allboard nu ține de niciun pachet."""
    return tid == PLATFORM or meta_allowed(account_get(c, tid))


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
    if tid == PLATFORM:
        return plat_lead_write(c, pid, leads)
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
            own = p["tenant_id"] == PLATFORM
            u = (plat_to(plat_cfg(c)[0]),) if own else c.one("SELECT email FROM users WHERE tenant_id = ? ORDER BY created LIMIT 1", (p["tenant_id"],))
        else:
            c.run("UPDATE meta_pages SET err = ?, err_at = ? WHERE page_id = ? AND tenant_id = ? AND token <> ''", (kind, now_s(), p["page_id"], p["tenant_id"]))
            return
    print("Meta: acces retras, pagina", p["page_id"], flush=True)
    if u and MAIL_SENDS and PUBLIC_URL and cm.EMAIL_RE.fullmatch(u[0]) and not rate_hit("mail:" + p["tenant_id"], MAIL_PER_FIRM, 86400):
        msg = cm.meta_off(p["name"], PUBLIC_URL + "/dashboard#leaduri", "dashboard", "dashboard") if own else cm.meta_off(p["name"], PUBLIC_URL + "/?meta=setari")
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
            p, ok = meta_page(c, j["page"]), meta_reads(c, j["tid"])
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
        plat_lead_trim(c)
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
            if not meta_reads(c, p["tenant_id"]):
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


def meta_view(c, tid):
    """meta_state, plus paginile din care se poate alege acum, fără tokenurile lor."""
    st, pick = meta_state(c, tid), []
    mine = {p["id"]: p for p in st["pages"]}
    for p in meta_picks(c, tid)[0]:
        o = meta_page(c, p["id"])
        pick.append({"id": p["id"], "name": p["name"], "ok": p["ok"], "taken": bool(o and o["token"] and o["tenant_id"] != tid),
                     "mine": bool(mine.get(p["id"], {}).get("on"))})
    return dict(st, pick=pick)


# ---------------------------------------------------------------- Gmail (regulile sunt în google_mail.py)
GMAIL_COLS = "tenant_id, email, sub, token, err, by_email, sent, last_sent, created"
_gm_access, _gm_lock = {}, threading.Lock()  # firma → (tokenul criptat, tokenul de acces, până când): doar în memorie


def gmail_link(c, tid):
    r = c.one(f"SELECT {GMAIL_COLS} FROM gmail_links WHERE tenant_id = ?", (tid,))
    return dict(zip(GMAIL_COLS.split(", "), r)) if r else None


def gmail_state(c, tid):
    """Ce vede aplicația: adresa conectată, dacă merge și de ce nu. Fără tokenuri."""
    g = gmail_link(c, tid)
    if not g:
        return {"on": GOOGLE_ON, "email": "", "ok": False, "err": "", "sent": 0, "lastSent": 0}
    return {"on": GOOGLE_ON, "email": g["email"], "ok": bool(g["token"]) and not g["err"], "err": gm.text(g["err"]) if g["err"] else "",
            "sent": int(g["sent"]), "lastSent": int(g["last_sent"])}


def gmail_save(c, tid, email, sub, box, who):
    c.run("INSERT INTO gmail_links (tenant_id, email, sub, token, err, by_email, created) VALUES (?, ?, ?, ?, '', ?, ?) ON CONFLICT (tenant_id) DO UPDATE SET "
          "email = excluded.email, sub = excluded.sub, token = excluded.token, err = '', by_email = excluded.by_email, created = excluded.created",
          (tid, email, sub, box, who, now_s()))
    with _gm_lock:
        _gm_access.pop(tid, None)


def gmail_fail(tid, box, kind):
    """Google a refuzat accesul (token, drept): tokenul se șterge și firma reconectează. Doar dacă e tot cel încercat."""
    with _gm_lock:
        _gm_access.pop(tid, None)
    if kind in ("token", "drept"):
        with db.tx() as c:
            c.run("UPDATE gmail_links SET token = '', err = ? WHERE tenant_id = ? AND token = ?", (kind, tid, box))


def gmail_send(tid, name, to, cc, subject, body, attach):
    """Trimite din contul conectat al firmei. (adresa expeditorului, id-ul din Gmail), altfel GmailError."""
    with db.tx() as c:
        g = gmail_link(c, tid)
    if not GOOGLE_ON or not g or not g["token"]:
        raise gm.GmailError(g["err"] if g and g["err"] else "token")
    box, raw = g["token"], gm.build(g["email"], name, to, subject, body, cc, attach)
    for fresh in (False, True):
        with _gm_lock:
            hit = _gm_access.get(tid)
        if fresh or not hit or hit[0] != box or hit[2] < time.time() + 60:
            try:
                tok, life = GOOGLE.access(gm.unseal(GOOGLE_KEY, box, tid))
            except gm.GmailError as e:
                gmail_fail(tid, box, e.kind)
                raise
            hit = (box, tok, time.time() + life)
            with _gm_lock:
                _gm_access[tid] = hit
        try:
            mid = GOOGLE.send(hit[1], raw)
            break
        except gm.GmailError as e:
            if e.kind == "token" and not fresh:  # tokenul de acces a expirat mai devreme: încă o dată, cu unul nou
                continue
            gmail_fail(tid, box, e.kind)
            raise
    with db.tx() as c:
        c.run("UPDATE gmail_links SET sent = sent + 1, last_sent = ? WHERE tenant_id = ? AND token = ?", (now_s(), tid, box))
    return g["email"], mid


META_PAGE = """<!doctype html><html lang="ro"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex"><title>Ștergerea datelor · Allboard</title><style>""" + "__CSS__" + """</style></head><body><main class="card">__BODY__</main></body></html>"""


MAIL_PAGE = """<!doctype html><html lang="ro"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex"><title>Emailuri cu noutăți</title><style>""" + "__CSS__" + """</style></head><body><main class="card">__BODY__</main></body></html>"""

ASK_CSP = "default-src 'none'; style-src 'unsafe-inline'; font-src data:; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"  # paginile cu un singur buton, din emailuri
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


with open(os.path.join(HERE, "dashboard.html"), encoding="utf-8") as _f:
    PLATFORM_PAGE = _f.read().replace("__TEMA__", TEMA_CSS).replace("__MARCA__", MARCA).encode()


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
        if path == "/integrations/google/intoarcere":
            return self.gmail_back({k: v[0] for k, v in urllib.parse.parse_qs(self.path.partition("?")[2]).items()})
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
            return self.send_html(PLATFORM_PAGE, [("Content-Security-Policy", page_csp(PLATFORM_PAGE))])
        if path == "/email/stop":
            return self.lead_off((urllib.parse.parse_qs(self.path.partition("?")[2]).get("k") or [""])[0], False)
        if path in self.PLAT_GET:
            if not self.platform_admin():
                return
            return getattr(self, self.PLAT_GET[path])()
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
        if path == "/email/stop":
            try:
                raw = self.body(SMALL_BODY).decode("ascii", "ignore")
            except ValueError:
                return self.send_json(413, {"error": "Cerere prea mare"})
            return self.lead_off((urllib.parse.parse_qs(raw).get("k") or [""])[0], True)
        if path in self.PLAT_POST:
            a = self.platform_admin()
            if not a:
                return
            return getattr(self, self.PLAT_POST[path])(a)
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
        if path == "/api/gmail":
            a = self.api_admin()
            if not a:
                return
            return self.gmail_act(a)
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
                tid, uid, t = str(uuid.uuid4()), str(uuid.uuid4()), now_s()
                if inv and not invite_claim(c, inv, tid):
                    return self.send_json(410, {"error": "Invitația nu mai e valabilă. Cere-ne una nouă."})
                c.run("INSERT INTO tenants (id, slug, name, created) VALUES (?, ?, ?, ?)", (tid, slug, firma, t))
                c.run("INSERT INTO users (id, tenant_id, email, name, pw, pw_v, role, created) VALUES (?, ?, ?, ?, ?, 1, 'owner', ?)",
                      (uid, tid, email, nume, h, now_s()))
                c.run("INSERT INTO accounts (tenant_id, plan, status, until, info, note, created, updated) VALUES (?, ?, ?, ?, ?, '', ?, ?)",
                      (tid, plan, "beta" if inv else "asteapta", inv["until"] if inv else "", json.dumps(info, ensure_ascii=False), now_s(), now_s()))
                lead_joined(c, email, tid)
                if inv:
                    billing_set(c, tid, activated=t)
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
    def platform_list(self):
        with db.tx() as c:
            rows, inv = firm_rows(c), self.invite_rows(c)
            new, rates = c.one("SELECT COUNT(*) FROM plat_leads WHERE state = 'nou'")[0], last_rates(c)
        return self.send_json(200, {"rows": rows, "plans": PLANS, "states": STATES, "today": today_ro().isoformat(),
                                    "invites": inv, "mail": MAIL_SENDS, "inviteDays": INVITE_DAYS, "newLeads": int(new), "rates": rates,
                                    "methods": {k: v for k, v in pr.METHODS.items() if k != "stripe"}, "currencies": pr.CURRENCIES})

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
            email, firma, plan, until, lead = g("email", 254).lower(), g("firma", 120), g("plan", 20), g("until", 10), g("lead", 60)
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
                if lead:
                    c.run("UPDATE plat_leads SET state = 'invitat', updated = ? WHERE id = ? AND state <> 'cont'", (now_s(), lead))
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
        elif action == "pret":  # prețul lunar al firmei; gol = cel din pachet
            cents = pr.money(req.get("price")) if str(req.get("price") or "").strip() else -1
            if cents is None:
                return self.send_json(400, {"error": "Prețul nu e corect."})
        else:
            return self.send_json(400, {"error": "Acțiune necunoscută."})
        with db.tx() as c:
            if not firm_exists(c, tid):
                return self.send_json(404, {"error": "Contul nu există."})
            if action == "pret":
                billing_set(c, tid, price=cents)
            else:
                account_set(c, tid, sets)
            audit(c, tid, a["email"], "platforma:" + action + (":" + sets["until"] if sets.get("until") else ""), self.ip())
            row = firm_rows(c, tid)[0]
        if META_ON:
            _meta_wake.set()
        return self.send_json(200, {"ok": True, "row": row})

    # ---------- panoul platformei: lead-urile Allboard, emailurile automate, banii. Rutele cer platform_admin()
    PLAT_GET = {"/api/dashboard/conturi": "platform_list", "/api/dashboard/leaduri": "plat_leads_get", "/api/dashboard/emailuri": "plat_mail_get",
                "/api/dashboard/financiar": "plat_money_get", "/api/dashboard/plati.csv": "plat_csv",
                "/api/dashboard/gmail": "plat_gmail_get"}
    PLAT_POST = {"/api/dashboard/cont": "platform_update", "/api/dashboard/invitatie": "invite_update", "/api/dashboard/lead": "plat_lead_act",
                 "/api/dashboard/meta": "plat_meta", "/api/dashboard/email": "plat_mail_act", "/api/dashboard/plata": "plat_pay", "/api/dashboard/cheltuiala": "plat_expense",
                 "/api/dashboard/gmail": "plat_gmail"}

    def plat_req(self):
        """Corpul cererii, ca dicționar, sau None (răspunsul a plecat deja)."""
        try:
            req = self.json_body(16384)
            if isinstance(req, dict):
                return req
        except Exception:
            pass
        self.send_json(400, {"error": "Cerere invalidă"})
        return None

    def plat_meta(self, a):
        return self.meta_firm(a, PLATFORM)

    def plat_leads_get(self, **extra):
        with db.tx() as c:
            names, rows = dict(c.all("SELECT id, name FROM tenants")), plat_leads(c)
            sent = {}
            for ref, rule, at in c.all("SELECT ref, rule, at FROM plat_mail WHERE state = 'trimis' ORDER BY at"):
                if rule in pr.MAILS and pr.MAILS[rule]["who"] == pr.FOR_LEAD:
                    sent.setdefault(ref, []).append({"name": pr.MAILS[rule]["name"], "at": at})
                elif rule == GMAIL_RULE:
                    sent.setdefault(ref, []).append({"name": "Scris de tine", "at": at})
            meta = meta_view(c, PLATFORM) if META_ON else {"pages": [], "pick": []}
        for x in rows:
            x.pop("token"), x.pop("got_at")
            x["cont"], x["mails"], x["off"] = names.get(x.pop("tenant_id"), ""), sent.get(x["id"], []), bool(x.pop("mail_off"))
        return self.send_json(200, {"leads": rows, "leadStates": LEAD_STATES, "metaOn": META_ON, **meta, **extra})

    def plat_lead_act(self, a):
        req = self.plat_req()
        if req is None:
            return
        lid, action = str(req.get("id") or "")[:60], str(req.get("action") or "")
        if action == "stare" and req.get("state") in LEAD_STATES:
            sets = {"state": req["state"]}
        elif action == "nota":
            sets = {"note": str(req.get("note") or "")[:2000]}
        elif action == "sterge":
            sets = None
        else:
            return self.send_json(400, {"error": "Acțiune necunoscută."})
        with db.tx() as c:
            ok = plat_lead_drop(c, lid) if sets is None else \
                c.run("UPDATE plat_leads SET " + ", ".join(f"{k} = ?" for k in sets) + ", updated = ? WHERE id = ?", (*sets.values(), now_s(), lid)).rowcount == 1
            if ok and action != "nota":
                audit(c, "", a["email"], f"lead:{action}:{lid}", self.ip())
        return self.plat_leads_get(ok=True) if ok else self.send_json(404, {"error": "Lead-ul nu mai există. Reîncarcă pagina."})

    def lead_off(self, key, do):
        """„Nu mai vreau emailuri”, din emailurile către lead-uri. Ca la mail_off: linkul întreabă, butonul oprește."""
        with db.tx() as c:
            x = c.one("SELECT id FROM plat_leads WHERE token = ?", (key,)) if re.fullmatch(r"[\w-]{20,80}", key, re.ASCII) else None
            if x and do:
                c.run("UPDATE plat_leads SET mail_off = 1, updated = ? WHERE id = ?", (now_s(), x[0]))
        if not x:
            body = "<h1>Linkul nu mai e valabil</h1><p>Nu îți mai trimitem emailuri automate la această adresă.</p>"
        elif do:
            body = "<h1>Gata, nu mai primești emailuri</h1><p>Dacă vrei să vezi Allboard mai târziu, ne găsești pe allboard.ro.</p>"
        else:
            body = ('<h1>Oprești emailurile?</h1><p>Nu îți mai scriem despre Allboard.</p>'
                    f'<form method="post" action="/email/stop"><input type="hidden" name="k" value="{key}"><button>Oprește emailurile</button></form>')
        return self.send_html(MAIL_PAGE.replace("__CSS__", FORM_CSS).replace("__BODY__", body), [("Content-Security-Policy", ASK_CSP)])

    # ---------- emailurile automate
    def plat_mail_get(self, **extra):
        with db.tx() as c:
            cfg, _ = plat_cfg(c)
            counts = dict(c.all("SELECT rule, COUNT(*) FROM plat_mail WHERE state = 'trimis' AND at > ? GROUP BY rule", (now_s() - 30 * 86400,)))
            today = plat_sent_today(c)
            names = dict(c.all("SELECT id, name FROM tenants"))
            names.update({r[0]: r[1] or r[2] or r[3] for r in c.all("SELECT id, name, company, email FROM plat_leads")})
            log = [{"rule": r[0], "who": names.get(r[1], ""), "addr": r[2], "state": r[3], "at": r[4]} for r in
                   c.all("SELECT rule, ref, addr, state, at FROM plat_mail ORDER BY at DESC LIMIT 60")]
        rules = []
        for k, m in pr.MAILS.items():
            r, (subject, text) = cfg["rules"].get(k) or {}, plat_text(cfg, k)
            rules.append({"key": k, "who": m["who"], "name": m["name"], "when": m["when"], "vars": m["vars"], "button": m["button"], "subject": subject, "text": text,
                          "on": bool(r.get("on")), "since": r.get("since") or 0, "own": bool(r.get("subject") or r.get("text")), "sent": int(counts.get(k, 0))})
        return self.send_json(200, {"rules": rules, "to": plat_to(cfg), "mailOn": PLAT_MAIL, "today": today, "cap": PLAT_PER_DAY, "log": log, **extra})

    def plat_mail_act(self, a):
        req = self.plat_req()
        if req is None:
            return
        g = lambda k, n: str(req.get(k) or "").replace("\r\n", "\n").strip()[:n]
        action, rule, subject, text, to = g("action", 20), g("rule", 30), g("subject", 1000), g("text", 10000), g("to", 254).lower()
        known = rule in pr.MAILS
        mine = known and pr.MAILS[rule]["who"] == pr.FOR_ME
        if action == "catre":
            if not cm.EMAIL_RE.fullmatch(to):
                return self.send_json(400, {"error": "Emailul nu pare corect."})
        elif action not in ("porneste", "opreste", "salveaza", "standard", "previzualizare", "proba") or not known or (mine and action not in ("porneste", "opreste")):
            return self.send_json(400, {"error": "Acțiune necunoscută."})
        if action in ("porneste", "proba") and not PLAT_MAIL:
            return self.send_json(400, {"error": "Emailurile nu sunt pornite pe server."})
        if action in ("salveaza", "previzualizare", "proba"):
            bad = pr.check_text(rule, subject, text)
            if bad:
                return self.send_json(400, {"error": bad})
        if action in ("previzualizare", "proba"):  # cu date inventate, ca să se vadă cum arată
            base = PUBLIC_URL or self.origin()
            lead = pr.MAILS[rule]["who"] == pr.FOR_LEAD
            msg = pr.compose(rule, subject, text, "Ana Exemplu", {"firma": "Studio Exemplu", "pachet": "Echipă", "data": pr.ro_date((today_ro() + dt.timedelta(days=7)).isoformat())},
                             base + ("/inregistrare?mod=beta" if lead else "/"), base + "/email/stop" if lead else "", SITE_URL + "/confidentialitate/" if lead else "")
            if action == "previzualizare":
                return self.send_json(200, {"subject": msg["subject"], "text": msg["text"]})
            with db.tx() as c:
                to = plat_to(plat_cfg(c)[0])
            if rate_hit("mail:probe", 10, 86400):
                return self.send_json(429, {"error": "Ai trimis deja 10 probe azi. Mai încearcă mâine."})
            try:
                cm.send(MAIL_URL, MAIL_KEY, dict(msg, subject="Probă: " + msg["subject"], to=to, name="Allboard", replyTo="", id=secrets.token_hex(16)))
            except Exception as e:
                print("Probă netrimisă:", type(e).__name__, str(e)[:160] if isinstance(e, cm.MailError) else "", flush=True)
                return self.send_json(502, {"error": "Emailul nu a plecat. " + ("Limita Gmail pe azi e atinsă." if getattr(e, "quota", False) else "Încearcă din nou peste câteva minute.")})
            return self.send_json(200, {"ok": True, "to": to})

        def commit():
            with db.tx() as c:
                plat_tenant(c)
                cfg, ver = plat_cfg(c)
                r = dict(cfg["rules"].get(rule) or {}) if known else {}
                if action == "catre":
                    cfg["to"] = to
                elif action == "porneste":
                    if not r.get("on"):
                        r.update(on=True, since=now_s())
                elif action == "opreste":
                    r["on"] = False
                elif action == "salveaza":  # textul standard nu se ține minte, ca o îmbunătățire viitoare să ajungă și aici
                    m = pr.MAILS[rule]
                    r.update(subject="" if subject == m["subject"] else subject, text="" if text == m["text"] else text)
                else:
                    r.update(subject="", text="")
                if known:
                    cfg["rules"][rule] = r
                doc_put(c, PLATFORM, "emailuri", cfg, ver)
                audit(c, "", a["email"], f"email:{action}:{rule}", self.ip())
        with_retry(commit)
        return self.plat_mail_get(ok=True)

    # ---------- financiar
    def plat_money_get(self, **extra):
        today = today_ro()
        with db.tx() as c:
            firms, pays, exps = firm_rows(c), payment_rows(c), expense_rows(c)
            leads, rates = [day_ro(r[0]) for r in c.all("SELECT at FROM plat_leads")], last_rates(c)
        return self.send_json(200, {"fin": pr.finance(firms, pays, exps, leads, today), "payments": pays, "expenses": exps, "rates": rates, "kinds": pr.EXPENSE_KINDS,
                                    "methodNames": pr.METHODS, "today": today.isoformat(), **extra})

    def plat_csv(self):
        with db.tx() as c:
            rows = payment_rows(c)
        return self.send_bytes(200, pr.payments_csv(rows).encode("utf-8"), "text/csv; charset=utf-8",
                               [("Content-Disposition", f'attachment; filename="plati-allboard-{today_ro().isoformat()}.csv"')])

    def plat_sum(self, req):
        """(suma, moneda, curs, euro) din cerere sau None, cu răspunsul deja trimis."""
        amount, cur = pr.money(req.get("amount")), str(req.get("currency") or "EUR")
        if amount is None or cur not in pr.CURRENCIES:
            self.send_json(400, {"error": "Suma nu e corectă."})
            return None
        rate = 10000 if cur == "EUR" else pr.rate(req.get("rate"))
        if not rate:
            self.send_json(400, {"error": f"Scrie cursul: câți {'lei' if cur == 'RON' else 'dolari'} la un euro."})
            return None
        return {"amount": amount, "currency": cur, "rate": rate, "eur": pr.to_eur(amount, cur, rate)}

    def plat_pay(self, a):
        req = self.plat_req()
        if req is None:
            return
        g = lambda k, n: str(req.get(k) or "").strip()[:n]
        action, pid, tid = g("action", 20), g("id", 60), g("firm", 60)
        if action == "anuleaza":
            with db.tx() as c:
                if c.run("UPDATE payments SET status = 'anulat', updated = ? WHERE id = ? AND status = 'platit'", (now_s(), pid)).rowcount != 1:
                    return self.send_json(404, {"error": "Plata nu există sau e deja anulată."})
                audit(c, "", a["email"], "plata:anuleaza:" + pid, self.ip())
            return self.plat_money_get(ok=True)
        if action not in ("adauga", "modifica"):
            return self.send_json(400, {"error": "Acțiune necunoscută."})
        p = {"day": g("day", 10), "from": g("from", 10), "to": g("to", 10), "method": g("method", 20) or "transfer", "invoice": g("invoice", 60), "note": g("note", 500)}
        if not all(valid_day(p[k]) for k in ("day", "from", "to")):
            return self.send_json(400, {"error": "Completează data plății și perioada."})
        if p["day"] > today_ro().isoformat():
            return self.send_json(400, {"error": "Data plății e în viitor."})
        if p["to"] < p["from"] or (dt.date.fromisoformat(p["to"]) - dt.date.fromisoformat(p["from"])).days > 1100:
            return self.send_json(400, {"error": "Perioada plătită nu e corectă."})
        if p["method"] not in pr.METHODS:
            return self.send_json(400, {"error": "Alege cum s-a plătit."})
        money = self.plat_sum(req)
        if not money:
            return
        p.update(money)
        with db.tx() as c:
            if action == "adauga":
                if not firm_exists(c, tid):
                    return self.send_json(404, {"error": "Contul nu există."})
                if c.one("SELECT 1 FROM payments WHERE tenant_id = ? AND p_from = ? AND p_to = ? AND status = 'platit'", (tid, p["from"], p["to"])):
                    return self.send_json(409, {"error": "Ai notat deja o plată pentru aceeași perioadă. O poți modifica din Financiar."})
                pid = payment_add(c, tid, p)
                row = firm_rows(c, tid)[0]
            else:
                r = c.one("SELECT tenant_id FROM payments WHERE id = ? AND status = 'platit'", (pid,))
                if not r:
                    return self.send_json(404, {"error": "Plata nu există sau e anulată."})
                tid = r[0]
                c.run("UPDATE payments SET day = ?, amount = ?, currency = ?, rate = ?, eur = ?, p_from = ?, p_to = ?, method = ?, invoice = ?, note = ?, updated = ? WHERE id = ?",
                      (p["day"], p["amount"], p["currency"], p["rate"], p["eur"], p["from"], p["to"], p["method"], p["invoice"], p["note"], now_s(), pid))
            audit(c, tid, a["email"], f"plata:{action}:{pid}", self.ip())
        if action == "modifica":
            return self.plat_money_get(ok=True)
        if META_ON:
            _meta_wake.set()
        return self.send_json(200, {"ok": True, "row": row})

    def plat_expense(self, a):
        req = self.plat_req()
        if req is None:
            return
        g = lambda k, n: str(req.get(k) or "").strip()[:n]
        action, eid, today = g("action", 20), g("id", 60), today_ro().isoformat()
        if action in ("sterge", "opreste"):
            with db.tx() as c:
                cur = c.run("DELETE FROM expenses WHERE id = ?", (eid,)) if action == "sterge" else \
                    c.run("UPDATE expenses SET stop = ?, updated = ? WHERE id = ? AND monthly = 1 AND stop = ''", (today, now_s(), eid))
                if cur.rowcount != 1:
                    return self.send_json(404, {"error": "Cheltuiala nu mai există. Reîncarcă pagina."})
                audit(c, "", a["email"], f"cheltuiala:{action}:{eid}", self.ip())
            return self.plat_money_get(ok=True)
        if action not in ("adauga", "modifica"):
            return self.send_json(400, {"error": "Acțiune necunoscută."})
        day, kind, what, monthly = g("day", 10), g("kind", 20), g("what", 120), 1 if req.get("monthly") is True else 0
        if not valid_day(day) or day < "2020-01-01" or day > today:
            return self.send_json(400, {"error": "Data nu e corectă sau e în viitor."})
        if kind not in pr.EXPENSE_KINDS or not what:
            return self.send_json(400, {"error": "Scrie ce ai plătit și alege categoria."})
        m = self.plat_sum(req)
        if not m:
            return
        vals = (day, m["amount"], m["currency"], m["rate"], m["eur"], kind, what, monthly)
        with db.tx() as c:
            if action == "adauga":
                eid = str(uuid.uuid4())
                c.run("INSERT INTO expenses (day, amount, currency, rate, eur, kind, what, monthly, id, created, updated) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                      (*vals, eid, now_s(), now_s()))
            elif c.run("UPDATE expenses SET day = ?, amount = ?, currency = ?, rate = ?, eur = ?, kind = ?, what = ?, monthly = ?, updated = ? WHERE id = ?",
                       (*vals, now_s(), eid)).rowcount != 1:
                return self.send_json(404, {"error": "Cheltuiala nu mai există. Reîncarcă pagina."})
            audit(c, "", a["email"], f"cheltuiala:{action}:{eid}", self.ip())
        return self.plat_money_get(ok=True)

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
                                        "folder": a["name"], "user": a["email"], "person": a["person"], "platform": a["platform"], "hasData": has, "meta": self.meta_for(a),
                                        "gmail": GOOGLE_ON})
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
        if path == "/api/gmail":
            return self.gmail_reply(tid) if GOOGLE_ON else self.not_found()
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

    # ---------- Gmail (regulile sunt în google_mail.py, tabelul și trimiterea mai sus)
    def gmail_redirect_uri(self):
        return self.origin() + "/integrations/google/intoarcere"

    def gmail_reply(self, tid, code=200, **extra):
        with db.tx() as c:
            st = gmail_state(c, tid)
        return self.send_json(code, dict(st, **extra))

    def gmail_act(self, a, tid=None, sent=None):
        """Setări → Gmail din aplicație. Cu tid = PLATFORM, contul Allboard din /dashboard (ruta cere adminul platformei);
        `sent(c, adrese, req)` notează acolo cui i s-a scris."""
        own = tid == PLATFORM
        tid = tid or a["tid"]
        if not GOOGLE_ON:
            return self.not_found()
        try:
            req = self.json_body(GMAIL_BODY)
            action = str(req.get("action") or "")
        except Exception:
            return self.send_json(400, {"error": "Cerere invalidă"})
        if action == "start":
            with db.tx() as c:
                if own:
                    plat_tenant(c)
                tok = sess_new(c, "gmail", tid, a["uid"], "")
                c.run("UPDATE sessions SET exp = ? WHERE key = ?", (now_s() + 1800, sess_key(tok)))
                g = gmail_link(c, tid)
            return self.send_json(200, {"url": GOOGLE.login_url(self.gmail_redirect_uri(), tok, g["email"] if g else "")})
        if action == "deconecteaza":
            with db.tx() as c:
                g = gmail_link(c, tid)
                c.run("DELETE FROM gmail_links WHERE tenant_id = ?", (tid,))
                if g:
                    audit(c, tid, a["email"], "gmail:deconectare", self.ip())
            with _gm_lock:
                _gm_access.pop(tid, None)
            if g and g["token"]:
                try:
                    GOOGLE.revoke(gm.unseal(GOOGLE_KEY, g["token"], tid))
                except gm.GmailError:
                    pass
            return self.gmail_reply(tid)
        if action != "trimite":
            return self.send_json(400, {"error": "Acțiune necunoscută."})
        to, cc = gm.addresses(req.get("to")), gm.addresses(req.get("cc"))
        subject, body = gm.line(req.get("subject"), 300), req.get("body")
        if not to or cc is None:
            return self.send_json(400, {"error": "Verifică adresa destinatarului."})
        if len(to) + len(cc) > gm.MAX_TO:
            return self.send_json(400, {"error": f"Cel mult {gm.MAX_TO} destinatari pe email."})
        if not subject:
            return self.send_json(400, {"error": "Scrie subiectul emailului."})
        if not isinstance(body, str) or len(body) > gm.MAX_TEXT:
            return self.send_json(400, {"error": "Mesajul e prea lung." if isinstance(body, str) else "Cerere invalidă"})
        try:
            files = gm.files(req.get("files"))
        except ValueError as e:
            return self.send_json(400, {"error": str(e)})
        if rate_hit("gmail:" + tid, GMAIL_PER_HOUR, 3600):
            return self.send_json(429, {"error": "Ai trimis multe emailuri în ultima oră. Mai încearcă puțin mai târziu."})
        name = "Allboard" if own else gm.line(req.get("name"), 100) or a["name"]
        try:
            frm, mid = gmail_send(tid, name, to, cc, subject, body, files)
        except gm.GmailError as e:
            print("Gmail: emailul nu a plecat, firma", tid, e, flush=True)
            return self.gmail_reply(tid, {"limita": 429, "refuz": 400, "temp": 503}.get(e.kind, 409), error=gm.text(e.kind))
        if sent:
            with db.tx() as c:
                sent(c, to + cc, req)
        return self.gmail_reply(tid, trimis=True, id=mid, sentFrom=frm, to=to + cc)

    def gmail_back(self, q):
        """Întoarcerea de la Google. Merge doar în sesiunea care a pornit conectarea, o singură dată."""
        a = self.admin()
        if not a:
            return self.redirect("/intra")
        st = q.get("state", "")
        with db.tx() as c:
            s = sess_get(c, "gmail", st)
            if s and s["tid"] in (a["tid"], PLATFORM) and s["subject"] == a["uid"]:
                sess_drop(c, st)
            else:
                s = None
        own = bool(s) and s["tid"] == PLATFORM  # conectarea pornită din /dashboard, pentru contul Allboard
        if not GOOGLE_ON or not s or not (a["platform"] if own else a["ok"]):
            return self.redirect("/?gmail=expirat")
        tid, home = s["tid"], "/dashboard" if own else "/"
        if not q.get("code"):
            return self.redirect(home + "?gmail=refuzat")
        try:
            email, sub, refresh, access, life = GOOGLE.login(q["code"][:2000], self.gmail_redirect_uri())
        except gm.GmailError as e:
            print("Gmail: conectare nereușită, firma", tid, e, flush=True)
            return self.redirect(home + ("?gmail=drept" if e.kind == "drept" else "?gmail=eroare"))
        box = gm.seal(GOOGLE_KEY, refresh, tid)
        with db.tx() as c:
            old = gmail_link(c, tid)
            gmail_save(c, tid, email, sub, box, a["email"])
            audit(c, tid, a["email"], "gmail:conectare", self.ip())
        with _gm_lock:
            _gm_access[tid] = (box, access, time.time() + life)
        if old and old["token"] and old["sub"] != sub:  # alt cont Google: cel vechi nu mai are de ce să ne dea acces
            try:
                GOOGLE.revoke(gm.unseal(GOOGLE_KEY, old["token"], tid))
            except gm.GmailError:
                pass
        return self.redirect(home + "?gmail=conectat" + ("#emailuri" if own else ""))

    def plat_gmail_get(self):
        return self.gmail_reply(PLATFORM) if GOOGLE_ON else self.send_json(200, {"on": False})

    def plat_gmail(self, a):
        """Contul Gmail al lui Allboard: conectarea și emailurile scrise din dashboard către un lead sau o firmă."""
        def sent(c, to, req):
            lid, firm = str(req.get("lead") or "")[:60], str(req.get("firma") or "")[:60]
            ref = lid if lid and c.one("SELECT 1 FROM plat_leads WHERE id = ?", (lid,)) else firm if firm and firm != PLATFORM and c.one("SELECT 1 FROM tenants WHERE id = ?", (firm,)) else ""
            if not ref:
                return
            c.run("INSERT INTO plat_mail (id, rule, ref, addr, state, due, tries, at) VALUES (?, ?, ?, ?, 'trimis', 0, 1, ?)",
                  (GMAIL_RULE + ":" + secrets.token_hex(8), GMAIL_RULE, ref, to[0], now_s()))
            if ref == lid:
                c.run("UPDATE plat_leads SET state = 'contactat', updated = ? WHERE id = ? AND state = 'nou'", (now_s(), lid))
        return self.gmail_act(a, PLATFORM, sent)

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
            if s and s["tid"] in (a["tid"], PLATFORM) and s["subject"] == a["uid"]:
                sess_drop(c, q["state"])
            else:
                s = None
        own = bool(s) and s["tid"] == PLATFORM  # conectarea pornită din /dashboard, pentru pagina Allboard
        if not s or not (a["platform"] if own else self.meta_can(a)):
            return self.redirect("/?meta=expirat")
        tid, home = s["tid"], "/dashboard" if own else "/"
        if not q.get("code"):
            return self.redirect(home + "?meta=refuzat")
        try:
            uid, pages = META.login(q["code"][:2000], self.meta_redirect_uri())
        except ml.MetaError as e:
            print("Meta: conectare nereușită, firma", a["tid"], e, flush=True)
            return self.redirect(home + "?meta=eroare")
        if not pages:
            return self.redirect(home + "?meta=fara-pagini")
        with db.tx() as c:
            c.run("INSERT INTO meta_pick (tenant_id, fb_user, body, exp) VALUES (?, ?, ?, ?) ON CONFLICT (tenant_id) DO UPDATE SET "
                  "fb_user = excluded.fb_user, body = excluded.body, exp = excluded.exp",
                  (tid, uid, ml.seal(META_KEY, json.dumps(pages), meta_aad(tid, "alege")), now_s() + 3600))
        return self.redirect(home + "?meta=alege")

    def meta_reply(self, a, tid=None, **extra):
        tid = tid or a["tid"]
        with db.tx() as c:
            st = meta_view(c, tid)
        if tid == PLATFORM:
            return self.send_json(200, dict(st, **extra))
        return self.send_json(200, dict(st, open=META_OPEN, inclus=self.meta_can(a), contact=CONTACT_EMAIL, **extra))

    def meta_firm(self, a, tid=None):
        """Acțiunile din Setări → Facebook și Instagram. Pagina trebuie să fie a firmei logate. Cu tid = PLATFORM, aceleași
        acțiuni pentru pagina Allboard, din /dashboard (ruta cere adminul platformei)."""
        own = tid == PLATFORM
        if not META_ON or not (own or self.meta_for(a)):
            return self.not_found()
        tid = tid or a["tid"]
        try:
            req = self.json_body(65536)
            action, pid = str(req.get("action") or ""), str(req.get("page") or "")
        except Exception:
            return self.send_json(400, {"error": "Cerere invalidă"})
        if action != "deconecteaza" and not own and not self.meta_can(a):
            return self.send_json(403, {"error": "Lead-urile din Facebook și Instagram sunt în pachetele Echipă și Agenție."})
        if action == "start":
            with db.tx() as c:
                if own:
                    plat_tenant(c)
                tok = sess_new(c, "meta", tid, a["uid"], "")
                c.run("UPDATE sessions SET exp = ? WHERE key = ?", (now_s() + 1800, sess_key(tok)))
            return self.send_json(200, {"url": META.login_url(self.meta_redirect_uri(), tok, META_CONFIG)})
        if action == "renunta":
            with db.tx() as c:
                c.run("DELETE FROM meta_pick WHERE tenant_id = ?", (tid,))
            return self.meta_reply(a, tid)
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
                    if own:  # Allboard are o singură pagină; celelalte din listă sunt ale firmelor și nu mai trebuie oferite
                        c.run("DELETE FROM meta_pick WHERE tenant_id = ?", (tid,))
                    audit(c, tid, a["email"], "meta:conectare:" + pid, self.ip())
                _meta_wake.set()
                return self.meta_reply(a, tid)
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
                return self.meta_reply(a, tid)
            if action == "alege":
                forms = req.get("forms")
                if not isinstance(forms, list) or len(forms) > ml.FORMS_MAX or not all(isinstance(x, str) and ml.ID_RE.fullmatch(x) for x in forms):
                    return self.send_json(400, {"error": "Cerere invalidă"})
                if req.get("all") is not True and not forms:
                    return self.send_json(400, {"error": "Alege cel puțin un formular sau deconectează pagina."})
                with db.tx() as c:
                    c.run("UPDATE meta_pages SET all_forms = ?, forms = ? WHERE page_id = ? AND tenant_id = ?", (1 if req.get("all") is True else 0, json.dumps(forms), pid, tid))
                return self.meta_reply(a, tid)
            if not p["token"]:
                return self.send_json(409, {"error": META_ERR["token"]})
            if action == "formulare":
                return self.meta_reply(a, tid, formulare=META.forms(pid, meta_token(p)))
            days = req.get("days")  # sincronizeaza; cu days, aduce și lead-urile mai vechi
            if days not in (None, 30, 90):
                return self.send_json(400, {"error": "Cerere invalidă"})
            n = meta_sync(p, now_s() - days * 86400 if days else None)
            with db.tx() as c:  # cele care nu s-au putut citi mai au o șansă
                c.run("UPDATE meta_jobs SET state = 'nou', due = ?, tries = 0 WHERE tenant_id = ? AND page_id = ? AND state IN ('nou', 'esuat')", (now_s(), tid, pid))
            _meta_wake.set()
            return self.meta_reply(a, tid, nou=n)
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
                              [("Content-Security-Policy", ASK_CSP)])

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
    print(f"Allboard cloud {BUILD}: http://{HOST}:{PORT}/ ({kind}{', configurare deschisă' if SETUP_OPEN else ''}{', trimite emailuri' if MAIL_SENDS else ''}{', Meta Lead Ads' if META_ON else ''}{', Gmail' if GOOGLE_ON else ''})", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
