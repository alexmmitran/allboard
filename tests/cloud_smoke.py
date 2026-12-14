#!/usr/bin/env python3
"""Test pentru Allboard în cloud (cloud/allboard_cloud.py): login, separarea firmelor, salvare, portal,
rezervări și aplicația în browser.

Rulează:  python3 tests/cloud_smoke.py
Cere:     pip install playwright && python3 -m playwright install chromium

Serverul pornește pe portul 18790, cu o bază SQLite într-un folder temporar. Nu atinge nimic real.
"""
import base64
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid

from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 18790
BASE = f"http://127.0.0.1:{PORT}"
fails = []


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect)


def check(ok, what):
    print(("OK   " if ok else "FAIL ") + what)
    if not ok:
        fails.append(what)


class Client:
    """Un browser minimal: ține cookie-urile primite, ca să putem fi două firme deodată."""

    def __init__(self):
        self.cookies = {}

    def req(self, path, method="GET", body=None, headers=None, app=True):
        h = dict(headers or {})
        if app:
            h.setdefault("X-Cadru", "1")
        if body is not None and not isinstance(body, bytes):
            body = json.dumps(body).encode()
            h.setdefault("Content-Type", "application/json")
        if self.cookies:
            h["Cookie"] = "; ".join(f"{k}={v}" for k, v in self.cookies.items())
        r = urllib.request.Request(BASE + path, data=body, method=method, headers=h)
        try:
            resp = OPENER.open(r, timeout=10)
            code, hdrs, raw = resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as e:
            code, hdrs, raw = e.code, e.headers, e.read()
        for sc in hdrs.get_all("Set-Cookie") or []:
            k, _, rest = sc.partition("=")
            v = rest.split(";", 1)[0]
            if "Max-Age=0" in sc:
                self.cookies.pop(k, None)
            else:
                self.cookies[k] = v
        try:
            js = json.loads(raw)
        except Exception:
            js = None
        return code, js, hdrs


def start(db_path, setup=True, extra=None):
    env = dict(os.environ, PORT=str(PORT), HOST="127.0.0.1", DATABASE_URL="sqlite:///" + db_path)
    for k in ("ALLBOARD_PUBLIC_URL", "ALLBOARD_TEAM_URL", "ALLBOARD_BOOK_URL"):
        env.pop(k, None)
    env.update(extra or {})
    if setup:
        env["ALLBOARD_SETUP"] = "1"
    else:
        env.pop("ALLBOARD_SETUP", None)
    srv = subprocess.Popen([sys.executable, "-I", os.path.join(ROOT, "cloud", "allboard_cloud.py")], env=env,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    for _ in range(100):
        try:
            with OPENER.open(BASE + "/healthz", timeout=1) as r:
                if r.status == 200:
                    return srv
        except Exception:
            time.sleep(0.1)
    srv.kill()
    raise SystemExit("Serverul cloud nu a pornit:\n" + srv.stdout.read())


def stop(srv):
    srv.terminate()
    try:
        srv.wait(5)
    except subprocess.TimeoutExpired:
        srv.kill()
    return srv.stdout.read()


def add_tenant(db_path, slug, email, pw):
    """A doua firmă, pusă direct în bază (cum ar face o pagină de înscriere pentru beta)."""
    sys.path.insert(0, os.path.join(ROOT, "cloud"))
    import allboard_cloud as cl
    cl.init_db("sqlite:///" + db_path)
    with cl.db.tx() as c:
        tid = str(uuid.uuid4())
        c.run("INSERT INTO tenants (id, slug, name, created) VALUES (?, ?, ?, ?)", (tid, slug, slug.title(), cl.now_s()))
        c.run("INSERT INTO users (id, tenant_id, email, name, pw, pw_v, role, created) VALUES (?, ?, ?, ?, ?, 1, 'owner', ?)",
              (str(uuid.uuid4()), tid, email, "Test", cl.pw_hash(pw), cl.now_s()))
    cl.db.conn.close()


def member_auth(pw, salt=b"0123456789abcdef"):
    return {"salt": base64.b64encode(salt).decode(), "iter": 1000, "v": "1",
            "hash": base64.b64encode(hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, 1000, dklen=32)).decode()}


def test_api(tmp):
    db_path = os.path.join(tmp, "cloud.db")
    srv = start(db_path)
    try:
        anon = Client()
        code, _, h = anon.req("/", app=False)
        check(code == 302 and h["Location"] == "/configurare", "configurare: fără firme, / duce la configurare")
        check(anon.req("/configurare", app=False)[0] == 200, "configurare: pagina e deschisă cât nu există firme")
        check(anon.req("/api/configurare", "POST", {"firma": "X"}, app=False)[0] == 404, "configurare: cere antetul aplicației")
        check(anon.req("/api/configurare", "POST", {"firma": "Alfa", "slug": "alfa", "nume": "A", "email": "a@alfa.ro", "parola": "scurta"})[0] == 400,
              "configurare: refuză o parolă scurtă")
        a = Client()
        code, _, _ = a.req("/api/configurare", "POST", {"firma": "Alfa Studio", "slug": "alfa", "nume": "Ana", "email": "Ana@Alfa.ro", "parola": "parola-lunga-alfa"})
        check(code == 200 and "ab_a" in a.cookies, "configurare: creează prima firmă și intră în cont")
        check(anon.req("/configurare", app=False)[0] == 404, "configurare: se închide după prima firmă")
        check(anon.req("/api/configurare", "POST", {"firma": "Rau", "slug": "rau", "nume": "R", "email": "r@r.ro", "parola": "parola-lunga-rau"})[0] == 404,
              "configurare: nu se mai poate crea o firmă după aceea")
    finally:
        stop(srv)

    add_tenant(db_path, "beta", "bob@beta.ro", "parola-lunga-beta")
    srv = start(db_path, setup=False)
    try:
        anon = Client()
        code, _, h = anon.req("/", app=False)
        check(code == 302 and h["Location"] == "/intra", "login: fără sesiune, / duce la /intra")
        check(anon.req("/api/ping")[0] == 401, "api: fără sesiune, refuză")
        check(anon.req("/api/data")[0] == 401, "api: datele cer login")

        bad = Client()
        check(bad.req("/api/intra", "POST", {"email": "ana@alfa.ro", "parola": "gresita"})[0] == 401, "login: parola greșită e refuzată")
        check(bad.req("/api/intra", "POST", {"email": "nimeni@x.ro", "parola": "orice-parola"})[0] == 401, "login: un email necunoscut primește același răspuns")
        check(bad.req("/api/intra", "POST", {"email": "ana@alfa.ro", "parola": "parola-lunga-alfa"}, app=False)[0] == 403, "login: cere antetul aplicației")

        a, b = Client(), Client()
        code, _, h = a.req("/api/intra", "POST", {"email": " ANA@alfa.ro ", "parola": "parola-lunga-alfa"})
        sc = h.get("Set-Cookie") or ""
        check(code == 200 and "HttpOnly" in sc and "SameSite=Lax" in sc, "login: cookie HttpOnly, SameSite")
        check(b.req("/api/intra", "POST", {"email": "bob@beta.ro", "parola": "parola-lunga-beta"})[0] == 200, "login: a doua firmă intră separat")
        check(a.req("/api/ping", app=False)[0] == 403, "api: chiar logat, cere antetul X-Cadru")

        code, ping, _ = a.req("/api/ping")
        check(code == 200 and ping["cloud"] and ping["folder"] == "Alfa Studio" and ping["hasData"] is False, "api: ping spune firma și că nu are date")
        check(a.req("/api/data")[0] == 404, "date: o firmă nouă nu are date")

        da = {"app": "cadru", "studio": {"nume": "Alfa Studio"}, "deals": [{"id": "d1", "company": "SECRET-ALFA SRL"}], "team": [], "events": []}
        code, r, h = a.req("/api/data", "PUT", da)
        check(code == 200 and h["X-Versiune"] == "1", "date: primul import se salvează (versiunea 1)")
        code, got, h = a.req("/api/data")
        check(code == 200 and got["deals"][0]["company"] == "SECRET-ALFA SRL" and h["X-Versiune"] == "1", "date: se citesc înapoi, cu versiunea")
        check(a.req("/api/data", "PUT", da)[0] == 409, "date: o salvare fără versiune e refuzată")
        check(a.req("/api/data", "PUT", da, {"X-Versiune": "0"})[0] == 409, "date: o salvare cu versiune veche e refuzată (conflict)")
        check(a.req("/api/data", "PUT", da, {"X-Versiune": "1"})[0] == 200, "date: salvarea cu versiunea corectă trece")
        check(a.req("/api/data", "PUT", {"app": "altceva"}, {"X-Versiune": "2"})[0] == 400, "date: refuză ce nu e Allboard")

        # separarea firmelor
        check(b.req("/api/data")[0] == 404, "firme: Beta nu vede datele lui Alfa")
        code, r, _ = b.req("/api/data", "PUT", {"app": "cadru", "studio": {"nume": "Beta"}, "deals": [], "team": []})
        _, got, _ = a.req("/api/data")
        check(code == 200 and got["studio"]["nume"] == "Alfa Studio", "firme: salvarea lui Beta nu atinge datele lui Alfa")
        check("SECRET-ALFA" not in json.dumps(b.req("/api/data")[1]), "firme: nicio urmă din Alfa la Beta")
        code, st, _ = a.req("/api/status")
        check(code == 200 and st["url"].endswith("/f/alfa") and st["tunnel"] == "on", "portal: linkul echipei e adresa firmei")

        # fișiere generate
        check(a.req("/api/file", "PUT", {"path": ["contracte", "C1 Client.html"], "content": "<p>x</p>"})[0] == 200, "fișiere: contractul se salvează")
        check(a.req("/api/file", "PUT", {"path": ["..", "x.html"], "content": "x"})[0] == 400, "fișiere: refuză căi în afara folderelor")

        # portalul echipei
        _, d, h = a.req("/api/data")
        ver = h["X-Versiune"]
        d["team"] = [{"id": "vlad", "name": "Vlad", "login": "vlad", "auth": member_auth("parola-vlad"), "icalToken": "T" * 32}]
        d["events"] = [{"id": "e1", "title": "Filmare Alfa", "type": "filmare", "date": dt.date.today().isoformat(), "start": "10:00", "end": "12:00",
                        "people": ["vlad"], "loc": "Timișoara", "dealId": "d1"}]
        check(a.req("/api/data", "PUT", d, {"X-Versiune": ver})[0] == 200, "portal: echipa se salvează")
        check(Client().req("/f/nimeni/", app=False)[0] == 404, "portal: o firmă inexistentă dă 404")
        code, _, h = Client().req("/f/alfa", app=False)
        check(code == 302 and h["Location"] == "/f/alfa/", "portal: /f/alfa duce la /f/alfa/")
        check(Client().req("/f/alfa/", app=False)[0] == 200, "portal: pagina se deschide")
        p = Client()
        check(p.req("/f/alfa/p/api/login", "POST", {"user": "vlad", "pass": "gresit"}, app=False)[0] == 401, "portal: parola greșită e refuzată")
        code, _, h = p.req("/f/alfa/p/api/login", "POST", {"user": "Vlad", "pass": "parola-vlad"}, app=False)
        check(code == 200 and "Path=/f/alfa" in (h.get("Set-Cookie") or ""), "portal: colaboratorul intră, cookie doar pe adresa firmei")
        code, me, _ = p.req("/f/alfa/p/api/me", app=False)
        check(code == 200 and me["me"] == "vlad" and len(me["events"]) == 1 and me["deals"] == [], "portal: vede doar programul lui, fără CRM")
        check("SECRET-ALFA" not in json.dumps(me) or me["events"][0]["client"] == "SECRET-ALFA SRL", "portal: clientul apare doar pe programarea lui")
        check(p.req("/f/beta/p/api/me", app=False)[0] == 401, "portal: sesiunea lui Alfa nu merge la Beta")
        check(p.req("/api/data")[0] == 401, "portal: colaboratorul nu poate citi datele firmei")
        check(Client().req("/f/alfa/p/ical/" + "T" * 32 + ".ics", app=False)[0] == 200, "portal: calendarul iCal merge cu tokenul")
        check(Client().req("/f/beta/p/ical/" + "T" * 32 + ".ics", app=False)[0] == 404, "portal: tokenul iCal nu merge la altă firmă")

        # disponibilitatea scrisă din portal nu dă conflict adminului și nu se pierde
        _, _, h = a.req("/api/data")
        ver_before = h["X-Versiune"]
        week = (dt.date.today() - dt.timedelta(days=dt.date.today().weekday())).isoformat()
        req = {"week": week, "days": [{"on": True, "start": "10:00", "end": "18:00"} for _ in range(7)], "note": ""}
        code, r, _ = p.req("/f/alfa/p/api/disponibilitate", "POST", req, app=False)
        check(code == 200 and week in r["avail"], "disponibilitate: colaboratorul o trimite din portal")
        stale = dict(d)
        stale.pop("avail", None)
        code, _, _ = a.req("/api/data", "PUT", stale, {"X-Versiune": ver_before})
        _, got, _ = a.req("/api/data")
        check(code == 200 and week in (got.get("avail") or {}).get("vlad", {}), "disponibilitate: adminul salvează fără conflict și n-o șterge")

        # rezervări publice
        _, d, h = a.req("/api/data")
        d["locations"] = ["Timișoara"]
        d["booking"] = {"enabled": True, "buffer": 0, "horizon": 30, "notice": 0,
                        "days": [{"on": True, "start": "10:00", "end": "18:00"} for _ in range(7)],
                        "types": [{"id": "call", "name": "Call", "dur": 30, "online": True, "auto": True, "on": True, "et": "intalnire", "people": ["vlad"]}]}
        check(a.req("/api/data", "PUT", d, {"X-Versiune": h["X-Versiune"]})[0] == 200, "rezervări: setările se salvează")
        day = (dt.date.today() + dt.timedelta(days=3)).isoformat()
        code, cfg, _ = Client().req("/f/alfa/b/api/config", app=False)
        check(code == 200 and cfg["enabled"] and "SECRET-ALFA" not in json.dumps(cfg), "rezervări: config-ul public nu arată date interne")
        check(Client().req("/f/beta/b/api/config", app=False)[1].get("enabled") is not True, "rezervări: Beta nu primește setările lui Alfa")
        bk = {"type": "call", "date": day, "start": "11:00", "name": "Client Nou", "email": "nou@client.ro", "rid": "r1"}
        code, r, _ = Client().req("/f/alfa/b/api/rezerva", "POST", bk, app=False)
        check(code == 200 and r.get("state") == "confirmata", "rezervări: o rezervare se confirmă")
        check(Client().req("/f/alfa/b/api/rezerva", "POST", dict(bk, rid="r2", email="altul@x.ro"), app=False)[0] == 409, "rezervări: același interval nu se ia de două ori")
        _, got, _ = a.req("/api/data")
        check(any((e.get("booking") or {}).get("email") == "nou@client.ro" for e in got["events"]), "rezervări: programarea apare la admin")
        code, items, _ = a.req("/api/bookings")
        check(code == 200 and len(items["items"]) == 1, "rezervări: jurnalul e la admin")
        check(b.req("/api/bookings")[1]["items"] == [], "rezervări: jurnalul lui Alfa nu e la Beta")

        # rezervări simultane: trece una singură
        results = []

        def one(i):
            results.append(Client().req("/f/alfa/b/api/rezerva", "POST", dict(bk, start="14:00", rid=f"s{i}", email=f"s{i}@x.ro"), app=False)[0])
        th = [threading.Thread(target=one, args=(i,)) for i in range(6)]
        [t.start() for t in th]
        [t.join() for t in th]
        check(results.count(200) == 1 and results.count(409) == 5, f"rezervări: din 6 simultane trece una ({results})")

        # importul din Setări: fișierul de pe laptop înlocuiește tot, inclusiv disponibilitatea
        _, _, h = a.req("/api/data")
        lap = {"app": "cadru", "studio": {"nume": "De pe laptop"}, "deals": [{"id": "L1", "company": "LAPTOP SRL"}],
               "events": [], "avail": {"vlad": {"2026-01-05": {"note": "de pe laptop"}}}}
        check(a.req("/api/data", "PUT", lap, {"X-Import": "1"})[0] == 409, "import: cere și el versiunea curentă")
        code, _, _ = a.req("/api/data", "PUT", lap, {"X-Versiune": h["X-Versiune"], "X-Import": "1"})
        _, got, _ = a.req("/api/data")
        check(code == 200 and got["studio"]["nume"] == "De pe laptop" and got["avail"] == lap["avail"],
              "import: înlocuiește datele, cu disponibilitatea din fișier")
        check(any((e.get("booking") or {}).get("email") == "nou@client.ro" for e in got["events"]),
              "import: rezervările primite deja în cloud nu se pierd")
        import sqlite3
        con = sqlite3.connect(db_path)
        snap = con.execute("SELECT b.body FROM backups b JOIN tenants t ON t.id = b.tenant_id WHERE t.slug = 'alfa' AND b.day = ?",
                           (dt.date.today().isoformat(),)).fetchone()
        con.close()
        check(snap and "SECRET-ALFA" in snap[0] and "LAPTOP SRL" not in snap[0], "import: starea dinainte rămâne în copia zilei")
        check("SECRET-ALFA" not in json.dumps(b.req("/api/data")[1]) and b.req("/api/data")[1]["studio"]["nume"] != "De pe laptop",
              "import: nu atinge altă firmă")

        # ieșirea din cont
        code, _, h = a.req("/iesi", app=False)
        check(code == 302 and "ab_a" not in a.cookies, "ieșire: sesiunea se șterge")
        check(a.req("/api/ping")[0] == 401, "ieșire: după ieșire, API-ul cere din nou login")

        # prea multe încercări
        codes = [Client().req("/api/intra", "POST", {"email": "bob@beta.ro", "parola": f"gresit{i}"})[0] for i in range(11)]
        check(codes[-1] == 429, "login: după 10 încercări greșite, blochează")
    finally:
        out = stop(srv)
    check("parola" not in out.lower() and "T" * 32 not in out, "jurnal: nu conține parole sau tokenuri")
    return db_path


def test_hosts(tmp):
    """team.* are doar portalul, book.* doar rezervările; adresele vechi /f/<firma>/ duc acolo."""
    db_path = os.path.join(tmp, "cloud.db")
    srv = start(db_path, setup=False, extra={"ALLBOARD_TEAM_URL": "https://team.test", "ALLBOARD_BOOK_URL": "https://book.test"})
    team, book = {"Host": "team.test"}, {"Host": "book.test"}
    try:
        a = Client()
        check(a.req("/api/intra", "POST", {"email": "ana@alfa.ro", "parola": "parola-lunga-alfa"})[0] == 200, "adrese: adminul intră")
        _, d, h = a.req("/api/data")
        d["team"] = [{"id": "vlad", "name": "Vlad", "login": "vlad", "auth": member_auth("parola-vlad"), "icalToken": "T" * 32}]
        d["locations"] = ["Timișoara"]
        d["booking"] = {"enabled": True, "buffer": 0, "horizon": 30, "notice": 0,
                        "days": [{"on": True, "start": "10:00", "end": "18:00"} for _ in range(7)],
                        "types": [{"id": "call", "name": "Call", "dur": 30, "online": True, "auto": True, "on": True, "et": "intalnire", "people": ["vlad"]}]}
        check(a.req("/api/data", "PUT", d, {"X-Versiune": h["X-Versiune"]})[0] == 200, "adrese: datele de test se salvează")
        _, st, _ = a.req("/api/status")
        check(st["url"] == "https://team.test/alfa" and st["bookUrl"] == "https://book.test/alfa", "adrese: aplicația arată linkurile team și book")
        # portalul pe team.*
        x = Client()
        check(x.req("/alfa/", app=False, headers=team)[0] == 200, "team: portalul se deschide la /<firma>/")
        code, _, h2 = x.req("/alfa", app=False, headers=team)
        check(code == 302 and h2["Location"] == "/alfa/", "team: /<firma> duce la /<firma>/")
        code, _, h2 = x.req("/alfa/p/api/login", "POST", {"user": "vlad", "pass": "parola-vlad"}, app=False, headers=team)
        check(code == 200 and re.search(r"Path=/alfa(;|$)", h2.get("Set-Cookie") or ""), "team: colaboratorul intră, cookie pe /<firma>")
        code, me, _ = x.req("/alfa/p/api/me", app=False, headers=team)
        check(code == 200 and me["me"] == "vlad", "team: vede programul lui")
        check(x.req("/alfa/p/ical/" + "T" * 32 + ".ics", app=False, headers=team)[0] == 200, "team: calendarul iCal merge")
        check(x.req("/alfa/rezerva", app=False, headers=team)[0] == 404 and x.req("/alfa/b/api/config", app=False, headers=team)[0] == 404,
              "team: nu are pagina de rezervări")
        # rezervările pe book.*
        y = Client()
        code, _, h2 = y.req("/alfa", app=False, headers=book)
        check(code == 200 and "text/html" in h2.get("Content-Type", ""), "book: pagina de rezervări e la /<firma>")
        code, cfg, _ = y.req("/alfa/b/api/config", app=False, headers=book)
        check(code == 200 and cfg["enabled"], "book: setările publice se citesc")
        day = (dt.date.today() + dt.timedelta(days=4)).isoformat()
        bk = {"type": "call", "date": day, "start": "15:00", "name": "Client Book", "email": "book@client.ro", "rid": "hb1"}
        code, r, _ = y.req("/alfa/b/api/rezerva", "POST", bk, app=False, headers=book)
        check(code == 200 and r.get("state") == "confirmata", "book: o rezervare se confirmă")
        check(y.req("/alfa/p/api/login", "POST", {"user": "vlad", "pass": "parola-vlad"}, app=False, headers=book)[0] == 404,
              "book: nu are loginul portalului")
        # pe team.* și book.* nu există nimic din admin
        for hh, nm in ((team, "team"), (book, "book")):
            z = Client()
            bad = [p for p, m in (("/", "GET"), ("/intra", "GET"), ("/api/ping", "GET"), ("/api/data", "GET"), ("/configurare", "GET"),
                                  ("/api/intra", "POST"), ("/api/data", "PUT")) if z.req(p, m, {} if m != "GET" else None, headers=hh)[0] != 404]
            check(not bad, f"{nm}: fără admin, login sau date ({bad})")
            check(Client().req("/nimeni", app=False, headers=hh)[0] == 404, f"{nm}: o firmă inexistentă dă 404")
            check(Client().req("/healthz", app=False, headers=hh)[0] == 200, f"{nm}: /healthz merge")
        # adresele vechi
        code, _, h2 = Client().req("/f/alfa/", app=False)
        check(code == 302 and h2["Location"] == "https://team.test/alfa/", "vechi: /f/<firma>/ duce la team")
        code, _, h2 = Client().req("/f/alfa/rezerva", app=False)
        check(code == 302 and h2["Location"] == "https://book.test/alfa", "vechi: /f/<firma>/rezerva duce la book")
        check(Client().req("/f/alfa/p/ical/" + "T" * 32 + ".ics", app=False)[0] == 200, "vechi: calendarele abonate pe adresa veche merg în continuare")
    finally:
        stop(srv)


def test_browser(tmp):
    db_path = os.path.join(tmp, "browser.db")
    srv = start(db_path)
    errs = []
    try:
        with sync_playwright() as pw:
            b = pw.chromium.launch()
            ctx = b.new_context(viewport={"width": 1280, "height": 860})
            pg = ctx.new_page()
            pg.on("pageerror", lambda e: errs.append(str(e)))
            pg.on("console", lambda m: m.type == "error" and "Failed to load resource" not in m.text and errs.append(m.text))
            pg.goto(BASE + "/")
            check(pg.url.endswith("/configurare"), "browser: prima vizită duce la configurare")
            pg.fill("#n", "Studio Test")
            check(pg.input_value("#s") == "studio-test", "browser: adresa firmei se completează din nume")
            pg.fill("#u", "Ana Test")
            pg.fill("#e", "ana@test.ro")
            pg.fill("#p", "parola-de-test-1")
            pg.fill("#q", "parola-de-test-1")
            pg.click("#b")
            pg.wait_for_selector("[data-a=server-fresh]")
            check("Bun venit în Allboard" in pg.inner_text("#boot"), "browser: prima intrare propune importul din laptop")
            pg.click("[data-a=server-fresh]")
            pg.wait_for_selector("#app:not([hidden])")
            pg.wait_for_function("FS.status==='saved'")
            check("În cloud" in pg.inner_text("#saveBox") and "Ieși din cont" in pg.inner_text("#saveBox"), "browser: salvarea arată „În cloud” și ieșirea")
            pg.evaluate("go('echipa')")
            pg.wait_for_function("document.body.innerText.includes('/f/studio-test')")
            check(pg.locator("[data-a=tunnel-stop]").count() == 0, "browser: în cloud nu există „Oprește link-ul”")
            # o modificare se salvează, iar o salvare din alt tab dă conflict, nu suprascrie
            pg.evaluate("D.studio.nume='Studio Modificat';save()")
            pg.wait_for_function("FS.status==='saved'")
            pg2 = ctx.new_page()
            pg2.goto(BASE + "/")
            pg2.wait_for_selector("#app:not([hidden])")
            check(pg2.evaluate("D.studio.nume") == "Studio Modificat", "browser: modificarea e salvată în cloud")
            pg2.evaluate("D.studio.nume='Din tabul 2';saveNow()")
            pg2.wait_for_function("FS.status==='saved'")
            pg.evaluate("D.studio.telefon='0700';saveNow()")
            pg.wait_for_function("FS.status==='saved' && D.studio.nume==='Din tabul 2'")
            check(pg.evaluate("D.studio.nume") == "Din tabul 2", "browser: conflictul ia datele salvate de celălalt tab")
            pg2.close()
            # importul din Setări → Date: confirmare, apoi fișierul înlocuiește tot
            pg.evaluate("UI.setTab='date';go('setari')")
            pg.wait_for_selector("[data-a=cloud-replace]")
            check("Lucrezi fără folder" not in pg.inner_text("main"), "browser: Setări → Date nu mai zice „fără folder” în cloud")
            pg.click("[data-a=cloud-replace]")
            check("Confirmă" in pg.inner_text("[data-a=cloud-replace]"), "browser: importul cere confirmare")
            lap = {"app": "cadru", "studio": {"nume": "Firma de pe laptop"}, "deals": [{"id": "L1", "company": "LAPTOP SRL", "stage": "lead"}]}
            with pg.expect_file_chooser() as fc:
                pg.click("[data-a=cloud-replace]")
            fc.value.set_files({"name": "allboard-date.json", "mimeType": "application/json", "buffer": json.dumps(lap).encode()})
            pg.wait_for_function("D.studio.nume==='Firma de pe laptop' && FS.status==='saved'")
            pg3 = ctx.new_page()
            pg3.goto(BASE + "/")
            pg3.wait_for_selector("#app:not([hidden])")
            check(pg3.evaluate("D.studio.nume") == "Firma de pe laptop" and pg3.evaluate("D.deals.length") == 1, "browser: importul din Setări ajunge în cloud")
            pg3.close()
            # telefon, fără scroll orizontal; și modul dark
            for path in ("/", "/f/studio-test/"):
                m = b.new_context(viewport={"width": 390, "height": 844}, color_scheme="dark", storage_state=ctx.storage_state())
                mp = m.new_page()
                mp.on("pageerror", lambda e: errs.append(str(e)))
                mp.goto(BASE + path)
                mp.wait_for_timeout(800)
                check(mp.evaluate("document.documentElement.scrollWidth<=window.innerWidth+1"), f"browser: {path} fără scroll orizontal pe telefon")
                if path == "/":
                    mp.evaluate("UI.setTab='date';go('setari')")
                    mp.wait_for_selector("[data-a=cloud-replace]")
                    mp.wait_for_timeout(300)
                    check(mp.evaluate("document.documentElement.scrollWidth<=window.innerWidth+1"), "browser: Setări → Date fără scroll orizontal pe telefon")
                    mp.locator("[data-a=cloud-replace]").scroll_into_view_if_needed()
                    mp.screenshot(path=os.path.join(ROOT, "dist", "cloud-setari-date-telefon-dark.png"))
                m.close()
            m = b.new_context(viewport={"width": 390, "height": 844}, color_scheme="dark")
            mp = m.new_page()
            mp.goto(BASE + "/intra")
            check(mp.evaluate("document.documentElement.scrollWidth<=window.innerWidth+1"), "browser: /intra fără scroll orizontal pe telefon")
            check(mp.evaluate("getComputedStyle(document.body).backgroundColor") != "rgb(244, 243, 248)", "browser: /intra are mod dark")
            os.makedirs(os.path.join(ROOT, "dist"), exist_ok=True)
            mp.screenshot(path=os.path.join(ROOT, "dist", "cloud-intra-telefon-dark.png"))
            mp.fill("#e", "ana@test.ro")
            mp.fill("#p", "parola-de-test-1")
            mp.click("#b")
            mp.wait_for_selector("#app:not([hidden])")
            check(True, "browser: login din pagina /intra")
            m.close()
            pg.click("text=Ieși din cont")
            pg.wait_for_url("**/intra")
            check(pg.url.endswith("/intra"), "browser: „Ieși din cont” duce la /intra")
            b.close()
    finally:
        stop(srv)
    check(not errs, "browser: fără erori JavaScript" + (f" ({errs[:3]})" if errs else ""))


def main():
    with tempfile.TemporaryDirectory(prefix="allboard-cloud-") as tmp:
        test_api(tmp)
        test_hosts(tmp)
        test_browser(tmp)
    print()
    if fails:
        print(f"{len(fails)} verificări au eșuat.")
        sys.exit(1)
    print("Totul e în regulă.")


if __name__ == "__main__":
    main()
