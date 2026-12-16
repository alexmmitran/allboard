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
import http.server
import json
import os
import re
import sqlite3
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


def aspect(target, light):
    """Alege aspectul ca butonul cu soare/lună: ținut minte pe dispozitiv, nu după setarea sistemului.
    Merge pe un context nou (înainte de prima pagină) sau pe o pagină deja deschisă."""
    v = "luminos" if light else "inchis"
    if hasattr(target, "new_page"):
        target.add_init_script("try{localStorage.setItem('allboard-aspect','%s')}catch(e){}" % v)
    else:
        target.evaluate("l=>{if(l)document.documentElement.dataset.theme='light';else delete document.documentElement.dataset.theme}", light)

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
    for k in ("ALLBOARD_PUBLIC_URL", "ALLBOARD_TEAM_URL", "ALLBOARD_BOOK_URL", "ALLBOARD_CLIENT_URL",
              "ALLBOARD_MAIL_FROM", "ALLBOARD_MAIL_URL", "ALLBOARD_MAIL_KEY", "ALLBOARD_MAIL_WAIT", "ALLBOARD_MAIL_TICK"):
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
        c.run("INSERT INTO accounts (tenant_id, plan, status, created, updated) VALUES (?, 'agentie', 'beta', ?, ?)", (tid, cl.now_s(), cl.now_s()))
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

        # durată minimă și tarif: clientul cere mai mult, din oră în oră
        _, d, h = a.req("/api/data")
        d["booking"]["payNote"] = "Se plătește pe oră."
        d["booking"]["types"].append({"id": "pod", "name": "Podcast", "dur": 90, "flex": True, "price": "Doar studioul: 80 €/oră", "online": False,
                                      "auto": False, "on": True, "et": "filmare", "people": ["vlad"]})
        check(a.req("/api/data", "PUT", d, {"X-Versiune": h["X-Versiune"]})[0] == 200, "rezervări: durata minimă și tariful se salvează")
        cfg = Client().req("/f/alfa/b/api/config", app=False)[1]
        pod = next(x for x in cfg["types"] if x["id"] == "pod")
        check(pod["durs"] == [90, 150, 210, 270, 330, 390, 450] and "80" in pod["price"] and cfg["payNote"] == "Se plătește pe oră.", "rezervări: pagina primește duratele, tariful și mesajul de plată")
        check(next(x for x in cfg["types"] if x["id"] == "call")["durs"] == [30], "rezervări: un tip obișnuit are o singură durată")
        slots = lambda m: Client().req("/f/alfa/b/api/slots?type=pod&city=" + urllib.parse.quote("Timișoara") + m, app=False)  # noqa: E731
        far = (dt.date.today() + dt.timedelta(days=5)).isoformat()
        last = lambda r: next(x["times"][-1] for x in r["days"] if x["date"] == far)  # noqa: E731
        check(last(slots("")[1]) == "16:30" and last(slots("&dur=210")[1]) == "14:30", "rezervări: orele libere țin cont de durata cerută")
        check(slots("&dur=100")[0] == 400 and slots("&dur=abc")[0] == 400, "rezervări: o durată nepermisă e refuzată")
        pk = {"type": "pod", "city": "Timișoara", "date": far, "start": "11:00", "name": "Podcaster", "email": "pod@client.ro", "rid": "p1"}
        check(Client().req("/f/alfa/b/api/rezerva", "POST", dict(pk, dur=30), {"X-Real-IP": "10.7.7.7"}, app=False)[0] == 400, "rezervări: nu se poate sub minimum")
        code, r, _ = Client().req("/f/alfa/b/api/rezerva", "POST", dict(pk, dur=210), {"X-Real-IP": "10.7.7.7"}, app=False)
        check(code == 200 and r["start"] == "11:00" and r["end"] == "14:30", "rezervări: durata cerută ajunge în calendar")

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


def test_accounts(tmp):
    """Înscriere, blocarea firmelor fără acces, panoul platformei, expirare și suspendare."""
    db_path = os.path.join(tmp, "cloud.db")
    srv = start(db_path, setup=False, extra={"ALLBOARD_TEAM_URL": "https://team.test", "ALLBOARD_BOOK_URL": "https://book.test",
                                             "ALLBOARD_PLATFORM_ADMINS": "ana@alfa.ro"})
    team, book = {"Host": "team.test"}, {"Host": "book.test"}
    ok_form = {"pachet": "echipa", "mod": "platit", "firma": "Gama Studio", "slug": "gama", "nume": "Gelu", "telefon": "0711 111 111",
               "email": "gelu@gama.ro", "parola": "parola-lunga-gama", "domeniu": "Evenimente", "oameni": "4–10",
               "unelte": ["WhatsApp"], "problema": "Totul e pe WhatsApp", "acord": True, "website": ""}
    try:
        anon = Client()
        code, _, h = anon.req("/inregistrare", app=False)
        check(code == 200, "înscriere: pagina se deschide")
        bad = [("pachet", "gold"), ("slug", "api"), ("slug", "alfa"), ("email", "ana@alfa.ro"), ("parola", "scurta"), ("acord", False), ("website", "x")]
        res = {f"{k}={v}": anon.req("/api/inregistrare", "POST", dict(ok_form, **{k: v}))[0] for k, v in bad}
        check(res == {"pachet=gold": 400, "slug=api": 400, "slug=alfa": 409, "email=ana@alfa.ro": 409, "parola=scurta": 400,
                      "acord=False": 400, "website=x": 400}, f"înscriere: refuză datele greșite ({res})")
        check(anon.req("/api/inregistrare", "POST", ok_form, app=False)[0] == 403, "înscriere: cere antetul aplicației")
        g = Client()
        code, _, _ = g.req("/api/inregistrare", "POST", ok_form)
        check(code == 200 and "ab_a" in g.cookies, "înscriere: contul se creează și intră direct")
        code, _, h = g.req("/", app=False)
        page = urllib.request.urlopen  # doar pentru claritate: corpul îl citim mai jos
        r = urllib.request.Request(BASE + "/", headers={"Cookie": "; ".join(f"{k}={v}" for k, v in g.cookies.items())})
        body = OPENER.open(r).read().decode()
        check("Contul așteaptă activarea" in body and "data-cloud" not in body and "Gama Studio" in body,
              "înscriere: fără acces, vede pagina de așteptare, nu aplicația")
        blocked = {p: g.req(p, m, {} if m == "PUT" else None)[0] for p, m in (("/api/ping", "GET"), ("/api/data", "GET"), ("/api/data", "PUT"), ("/api/status", "GET"))}
        check(set(blocked.values()) == {402}, f"înscriere: API-ul răspunde 402 fără acces ({blocked})")
        check(Client().req("/gama/", app=False, headers=team)[0] == 404 and Client().req("/gama", app=False, headers=book)[0] == 404,
              "înscriere: fără acces nu există portal și pagină de rezervări")
        # panoul platformei: doar pentru adminul platformei
        check(anon.req("/dashboard", app=False)[1] is None and anon.req("/dashboard", app=False)[0] == 302, "panou: fără login duce la /intra")
        check(g.req("/dashboard", app=False)[0] == 404 and g.req("/api/dashboard/conturi")[0] == 404, "panou: o firmă oarecare nu-l vede")
        bob = Client()
        check(bob.req("/api/intra", "POST", {"email": "bob@beta.ro", "parola": "parola-lunga-beta"})[0] == 200, "panou: altă firmă activă intră")
        check(bob.req("/api/dashboard/conturi")[0] == 404 and bob.req("/api/dashboard/cont", "POST", {"id": "x", "action": "beta"})[0] == 404,
              "panou: nici o firmă activă nu-l vede")
        a = Client()
        check(a.req("/api/intra", "POST", {"email": "ana@alfa.ro", "parola": "parola-lunga-alfa"})[0] == 200, "panou: adminul platformei intră")
        check(a.req("/dashboard", app=False)[0] == 200, "panou: pagina se deschide pentru admin")
        code, _, h = a.req("/platforma", app=False)
        check(code == 302 and h["Location"] == "/dashboard", "panou: adresa veche /platforma duce la /dashboard")
        check(g.req("/platforma", app=False)[0] == 404, "panou: nici adresa veche nu se deschide pentru alții")
        check(a.req("/api/dashboard/conturi", app=False)[0] == 403, "panou: API-ul cere antetul aplicației")
        code, L, _ = a.req("/api/dashboard/conturi")
        rows = {r["slug"]: r for r in L["rows"]}
        gr = rows.get("gama", {})
        check(code == 200 and gr.get("state") == "asteapta" and gr.get("plan") == "echipa" and gr.get("email") == "gelu@gama.ro"
              and gr["info"].get("telefon") == "0711 111 111" and gr["info"].get("mod") == "platit" and "ip" not in gr["info"],
              "panou: vede firma nouă, pachetul, contactul și ce vrea")
        check(rows.get("alfa", {}).get("state") == "beta" and rows.get("beta", {}).get("state") == "beta",
              "panou: firmele deja active apar cu beta")
        check(gr.get("last") and not any("parola" in json.dumps(r) or "pw" in r for r in L["rows"]), "panou: fără parole în listă")
        gid = gr["id"]
        # acces beta
        code, j, _ = a.req("/api/dashboard/cont", "POST", {"id": gid, "action": "beta"})
        check(code == 200 and j["row"]["state"] == "beta", "panou: dă acces beta")
        check(g.req("/api/ping")[0] == 200, "beta: firma intră în aplicație")
        r = urllib.request.Request(BASE + "/", headers={"Cookie": "; ".join(f"{k}={v}" for k, v in g.cookies.items())})
        check('data-cloud="1"' in OPENER.open(r).read().decode(), "beta: / deschide aplicația")
        # plătit
        today = dt.date.today()
        check(a.req("/api/dashboard/cont", "POST", {"id": gid, "action": "platit", "until": (today - dt.timedelta(days=3)).isoformat()})[0] == 400,
              "panou: nu marchează plătit în trecut")
        check(a.req("/api/dashboard/cont", "POST", {"id": gid, "action": "platit", "until": "nu-e-data"})[0] == 400, "panou: refuză o dată greșită")
        code, j, _ = a.req("/api/dashboard/cont", "POST", {"id": gid, "action": "platit", "until": (today + dt.timedelta(days=30)).isoformat()})
        check(code == 200 and j["row"]["state"] == "platit" and j["row"]["until"] == (today + dt.timedelta(days=30)).isoformat(), "panou: marchează plătit")
        code, j, _ = a.req("/api/dashboard/cont", "POST", {"id": gid, "action": "plan", "plan": "agentie"})
        check(code == 200 and j["row"]["plan"] == "agentie", "panou: schimbă pachetul")
        code, j, _ = a.req("/api/dashboard/cont", "POST", {"id": gid, "action": "nota", "note": "Factura 12 trimisă"})
        check(code == 200 and j["row"]["note"] == "Factura 12 trimisă", "panou: salvează nota")
        check(a.req("/api/dashboard/cont", "POST", {"id": "nu-exista", "action": "beta"})[0] == 404, "panou: un cont inexistent dă 404")
        # portalul și rezervările merg cu acces activ
        _, d, h = g.req("/api/data")
        check(Client().req("/gama", app=False, headers=book)[0] == 200, "plătit: pagina de rezervări există")
        # expirat: data trece
        import sqlite3
        con = sqlite3.connect(db_path)
        con.execute("UPDATE accounts SET until = ? WHERE tenant_id = ?", ((today - dt.timedelta(days=2)).isoformat(), gid))
        con.commit()
        r = urllib.request.Request(BASE + "/", headers={"Cookie": "; ".join(f"{k}={v}" for k, v in g.cookies.items())})
        body = OPENER.open(r).read().decode()
        check("Accesul a expirat" in body and g.req("/api/data")[0] == 402 and Client().req("/gama", app=False, headers=book)[0] == 404,
              "expirat: după dată, firma nu mai intră nicăieri")
        code, L, _ = a.req("/api/dashboard/conturi")
        check(next(r for r in L["rows"] if r["id"] == gid)["state"] == "expirat", "expirat: panoul arată „expirat”")
        code, j, _ = a.req("/api/dashboard/cont", "POST", {"id": gid, "action": "suspenda"})
        check(code == 200 and j["row"]["state"] == "suspendat", "panou: suspendă")
        r = urllib.request.Request(BASE + "/", headers={"Cookie": "; ".join(f"{k}={v}" for k, v in g.cookies.items())})
        check("Accesul e suspendat" in OPENER.open(r).read().decode(), "suspendat: vede pagina de cont suspendat")
        acts = [x[0] for x in con.execute("SELECT action FROM audit WHERE tenant_id = ? AND who = 'ana@alfa.ro' ORDER BY ts", (gid,))]
        check("platforma:beta" in acts and "platforma:suspenda" in acts and any(x.startswith("platforma:platit:") for x in acts),
              f"panou: fiecare acțiune rămâne în jurnal ({acts})")
        con.close()
        # prea multe înscrieri de pe aceeași adresă
        codes = [Client().req("/api/inregistrare", "POST", dict(ok_form, slug=f"spam-{i}", email=f"s{i}@spam.ro"))[0] for i in range(6)]
        check(codes[0] == 200 and codes.count(200) <= 5 and codes[-1] == 429, f"înscriere: limită de conturi noi pe aceeași rețea ({codes})")
    finally:
        stop(srv)


def test_invites(tmp):
    """Nimeni nu intră fără aprobare; invitațiile din panou dau acces direct, o singură dată, doar cât sunt deschise."""
    db_path, box = os.path.join(tmp, "invitatii.db"), FakeMail()
    admin = {"ALLBOARD_PLATFORM_ADMINS": "ana@alfa.ro", "ALLBOARD_PUBLIC_URL": "https://app.test"}
    stop(start(db_path, setup=False))
    add_tenant(db_path, "alfa", "ana@alfa.ro", "parola-lunga-alfa")
    con = sqlite3.connect(db_path)
    con.execute("INSERT INTO tenants (id, slug, name, created) VALUES ('t-fara', 'fara-cont', 'Fără cont', 1)")
    con.commit()
    srv = start(db_path, setup=False, extra=dict(admin, ALLBOARD_MAIL_FROM="expeditor@test.ro", ALLBOARD_MAIL_URL=box.url, ALLBOARD_MAIL_KEY="cheie-test"))
    today = dt.date.today()
    n = [0]

    def ip():  # altă rețea la fiecare cerere: limita de conturi noi se testează în altă parte
        n[0] += 1
        return {"X-Real-IP": f"10.9.0.{n[0]}"}
    form = lambda slug, email, **k: dict({"pachet": "start", "mod": "platit", "firma": slug.title(), "slug": slug, "nume": "Om", "email": email,
                                          "parola": "parola-lunga-firma", "acord": True, "website": ""}, **k)
    join = lambda cl, f: cl.req("/api/inregistrare", "POST", f, ip())
    html = lambda path, cl=None: OPENER.open(urllib.request.Request(BASE + path, headers={"Cookie": "; ".join(f"{k}={v}" for k, v in (cl.cookies if cl else {}).items())})).read().decode()
    tok = lambda v: v["link"].split("invitatie=")[1]
    try:
        a = Client()
        a.req("/api/intra", "POST", {"email": "ana@alfa.ro", "parola": "parola-lunga-alfa"})
        do = lambda **b: a.req("/api/dashboard/invitatie", "POST", b)
        by = lambda j, i: next(x for x in j["invites"] if x["id"] == i)
        get = lambda i: by(a.req("/api/dashboard/conturi")[1], i)

        def new(**b):
            j = do(action="creeaza", **b)[1]
            return by(j, j["id"])
        rows = lambda: {r["slug"]: r for r in a.req("/api/dashboard/conturi")[1]["rows"]}
        check(rows()["fara-cont"]["state"] == "asteapta", "aprobare: o firmă fără acces dat nu primește beta singură la repornire")
        g = Client()
        check(join(g, form("gama", "gelu@gama.ro", status="beta", invitat=True, until="2099-01-01"))[0] == 200 and g.req("/api/data")[0] == 402
              and rows()["gama"]["state"] == "asteapta", "aprobare: fără invitație, contul nou așteaptă")
        # cine poate invita
        body = {"action": "creeaza", "plan": "echipa"}
        check([c.req("/api/dashboard/invitatie", "POST", body)[0] for c in (Client(), g)] == [404, 404]
              and a.req("/api/dashboard/invitatie", "POST", body, app=False)[0] == 403, "invitații: le dă doar adminul platformei")
        bad = [do(action="creeaza", plan="gold")[0], do(action="creeaza", plan="echipa", email="gresit")[0], do(action="creeaza", plan="echipa", until="2020-01-01")[0],
               do(action="creeaza", plan="echipa", trimite=True)[0], do(action="creeaza", plan="echipa", email="gelu@gama.ro")[0], do(action="altceva", id="x")[0], do(action="anuleaza", id="x")[0]]
        check(bad == [400, 400, 400, 400, 409, 400, 404], f"invitații: refuză datele greșite și emailurile care au deja cont ({bad})")
        # cu email: pachetul și termenul din invitație
        until = (today + dt.timedelta(days=60)).isoformat()
        code, j, _ = do(action="creeaza", plan="agentie", email="Dan@Delta.ro", firma="Delta </script><b>", until=until)
        v = by(j, j["id"])
        check(code == 200 and v["state"] == "deschisa" and v["email"] == "dan@delta.ro" and v["link"].startswith("https://app.test/inregistrare?invitatie=") and not box.got,
              "invitații: se creează cu link; fără bifă nu pleacă niciun email")
        check(do(action="creeaza", plan="echipa", email="dan@delta.ro")[0] == 409, "invitații: nu se dublează pentru același email")
        page = html("/inregistrare?invitatie=" + tok(v))
        check('"pachet": "Agenție"' in page and ".".join(reversed(until.split("-"))) in page and "Delta </script>" not in page and "dan@delta.ro" in page, "invitații: pagina de înscriere le recunoaște, cu textul curățat")
        check(join(Client(), form("delta", "altul@delta.ro", invitatie=tok(v)))[0] == 400, "invitații: merge doar cu emailul invitat")
        d = Client()
        check(join(d, form("delta", "dan@delta.ro", invitatie=tok(v)))[0] == 200 and d.req("/api/ping")[0] == 200, "invitații: firma invitată intră direct în aplicație")
        r = rows()["delta"]
        check(r["state"] == "beta" and r["plan"] == "agentie" and r["until"] == until and r["info"]["mod"] == "beta" and r["info"]["invitat"] is True,
              "invitații: pachetul și termenul sunt cele alese de admin")
        check(join(Client(), form("delta-2", "dan2@delta.ro", invitatie=tok(v)))[0] == 410 and "nu mai e valabilă" in html("/inregistrare?invitatie=" + tok(v))
              and "delta-2" not in rows(), "invitații: linkul merge o singură dată")
        v = get(v["id"])
        check(v["state"] == "folosita" and v["link"] == "" and v["cont"] == "Delta" and "token" not in v, "invitații: panoul arată cine a folosit-o")
        # fără email: oricine are linkul, dar două cereri deodată fac un singur cont
        v = new(plan="start")
        codes = []
        ths = [threading.Thread(target=lambda i=i: codes.append(join(Client(), form(f"cursa-{i}", f"c{i}@cursa.ro", invitatie=tok(v)))[0])) for i in range(4)]
        [t.start() for t in ths]
        [t.join() for t in ths]
        check(sorted(codes) == [200, 410, 410, 410] and sum(s.startswith("cursa-") for s in rows()) == 1, f"invitații: patru înscrieri deodată, un singur cont ({codes})")
        # un cont refuzat nu consumă invitația
        v = new(plan="start")
        check(join(Client(), form("gama", "nou@gama.ro", invitatie=tok(v)))[0] == 409 and get(v["id"])["state"] == "deschisa",
              "invitații: o înscriere refuzată nu consumă linkul")
        # anulată și expirată
        check(by(do(action="anuleaza", id=v["id"])[1], v["id"])["state"] == "anulata" and join(Client(), form("anulat", "x@anulat.ro", invitatie=tok(v)))[0] == 410,
              "invitații: anulată, nu mai merge")
        v = new(plan="start")
        con.execute("UPDATE invites SET exp = 1 WHERE id = ?", (v["id"],))
        con.commit()
        check(join(Client(), form("expirat", "x@expirat.ro", invitatie=tok(v)))[0] == 410 and do(action="trimite", id=v["id"])[0] == 409, "invitații: expirată, nu mai merge")
        check(join(Client(), form("inventat", "x@inventat.ro", invitatie="nu-exista"))[0] == 410, "invitații: un link inventat nu dă acces")
        # emailul
        code, j, _ = do(action="creeaza", plan="echipa", email="eva@eco.ro", firma="Eco <i>", trimite=True)
        v = by(j, j["id"])
        m = box.got[0] if box.got else {}
        check(code == 200 and not j["warn"] and v["sent"] and len(box.got) == 1 and m["to"] == "eva@eco.ro" and v["link"] in m["text"] and "Eco <i>" not in m["html"]
              and tok(v) in m["html"], "invitații: emailul pleacă la invitat, cu linkul lui")
        box.reply = {"ok": False, "error": "quota"}
        code, j, _ = do(action="creeaza", plan="echipa", email="fan@foto.ro", trimite=True)
        check(code == 200 and "nu a plecat" in j["warn"] and by(j, j["id"])["state"] == "deschisa" and not by(j, j["id"])["sent"],
              "invitații: dacă emailul nu pleacă, invitația rămâne și panoul o spune")
        acts = [x[0] for x in con.execute("SELECT action FROM audit WHERE action LIKE 'invitatie%'")]
        check(any(x.startswith("invitatie:creeaza:") for x in acts) and any(x.startswith("invitatie-folosita:") for x in acts), "invitații: rămân în jurnal")
    finally:
        con.close()
        log = stop(srv)
    check("invitatie=" not in log and "eva@eco.ro" not in log, "invitații: linkurile și adresele nu ajung în jurnalul serverului")


def test_browser_accounts(tmp):
    """Înscrierea și panoul platformei în browser, pe telefon (390 px) și în modul dark."""
    db_path = os.path.join(tmp, "browser-conturi.db")
    srv = start(db_path, extra={"ALLBOARD_PLATFORM_ADMINS": "admin@allboard.test"})
    errs = []
    shots = os.path.join(ROOT, "dist")
    os.makedirs(shots, exist_ok=True)
    try:
        a = Client()
        check(a.req("/api/configurare", "POST", {"firma": "Allboard", "slug": "allboard-hq", "nume": "Admin", "email": "admin@allboard.test",
                                                 "parola": "parola-lunga-admin"})[0] == 200, "browser conturi: prima firmă (adminul platformei)")
        with sync_playwright() as pw:
            b = pw.chromium.launch()
            for dark in (False, True):
                ctx = b.new_context(viewport={"width": 390, "height": 844}, color_scheme="dark" if dark else "light")
                pg = ctx.new_page()
                pg.on("pageerror", lambda e: errs.append(str(e)))
                pg.on("console", lambda m: m.type == "error" and "Failed to load resource" not in m.text and errs.append(m.text))
                sfx = "-dark" if dark else ""
                pg.goto(BASE + "/inregistrare?pachet=agentie")
                check(pg.is_checked("input[name=pachet][value=agentie]"), "browser conturi: pachetul vine din link")
                check(pg.evaluate("document.documentElement.scrollWidth<=innerWidth"), f"browser conturi: înscrierea fără scroll orizontal{sfx}")
                pg.screenshot(path=os.path.join(shots, f"cloud-inscriere-telefon{sfx}.png"), full_page=True)
                pg.click("#b")
                check("Completează numele firmei" in pg.inner_text("#x"), "browser conturi: spune ce lipsește")
                slug = "delta-events" + ("-d" if dark else "")
                pg.fill("#n", "Delta Events" + (" D" if dark else ""))
                check(pg.input_value("#s") == slug, "browser conturi: adresa se completează din nume")
                pg.fill("#u", "Dana")
                pg.fill("#e", f"dana{sfx}@delta.ro")
                pg.fill("#p", "parola-lunga-delta")
                pg.fill("#q", "parola-lunga-delta")
                pg.select_option("#d", "Evenimente")
                pg.check("#tools input[value=WhatsApp]")
                pg.click("#b")
                check("bifează acordul" in pg.inner_text("#x"), "browser conturi: cere acordul")
                pg.check("#a")
                pg.click("#b")
                pg.wait_for_url(BASE + "/")
                check("Contul așteaptă activarea" in pg.inner_text("body"), "browser conturi: după înscriere, pagina de așteptare")
                check(pg.evaluate("document.documentElement.scrollWidth<=innerWidth"), f"browser conturi: așteptarea fără scroll orizontal{sfx}")
                pg.screenshot(path=os.path.join(shots, f"cloud-asteptare-telefon{sfx}.png"))
                pg.goto(BASE + "/iesi")
                # panoul
                pg.goto(BASE + "/intra")
                pg.fill("#e", "admin@allboard.test")
                pg.fill("#p", "parola-lunga-admin")
                pg.click("#b")
                pg.wait_for_url(BASE + "/")
                pg.goto(BASE + "/dashboard")
                card = pg.locator(f"article.acc:has(.slug:text-is('{slug}'))")
                card.wait_for()
                check("Așteaptă" in card.inner_text() and "Agenție" in card.inner_text() and "WhatsApp" in card.inner_text(),
                      "browser conturi: panoul arată firma, pachetul și răspunsurile")
                check(pg.evaluate("document.documentElement.scrollWidth<=innerWidth"), f"browser conturi: panoul fără scroll orizontal{sfx}")
                pg.screenshot(path=os.path.join(shots, f"cloud-panou-telefon{sfx}.png"), full_page=True)
                # o invitație, de la panou până în aplicație
                pg.fill("#in", "Zeta Foto" + sfx)
                pg.fill("#ie", f"zoe{sfx}@zeta.ro")
                check(pg.is_hidden("#itl"), "browser invitații: fără emailuri pornite, rămâne doar linkul")
                pg.click("#ib")
                row = pg.locator(f".ir:has-text('zoe{sfx}@zeta.ro')")
                row.wait_for()
                link = row.locator("input").input_value()
                check(pg.input_value("#ie") == "" and pg.evaluate("document.documentElement.scrollWidth<=innerWidth"), f"browser invitații: apare în listă, fără scroll orizontal{sfx}")
                pg.screenshot(path=os.path.join(shots, f"cloud-invitatii-telefon{sfx}.png"), full_page=True)
                gx = b.new_context(viewport={"width": 390, "height": 844})
                gp = gx.new_page()
                gp.on("pageerror", lambda e: errs.append(str(e)))
                gp.goto(link)
                check("Accesul e deja aprobat" in gp.inner_text("#i") and gp.is_hidden("#fp") and gp.is_hidden("#fm") and gp.input_value("#e") == f"zoe{sfx}@zeta.ro"
                      and gp.input_value("#s") == "zeta-foto" + sfx and gp.evaluate("document.documentElement.scrollWidth<=innerWidth"),
                      "browser invitații: pagina de înscriere e completată din invitație")
                gp.screenshot(path=os.path.join(shots, f"cloud-invitat-telefon{sfx}.png"), full_page=True)
                gp.fill("#u", "Zoe")
                gp.fill("#p", "parola-lunga-zeta")
                gp.fill("#q", "parola-lunga-zeta")
                gp.check("#a")
                gp.click("#b")
                gp.wait_for_url(BASE + "/")
                gp.wait_for_selector("#app:not([hidden])")
                gp.wait_for_function("FS.status==='saved'")
                check("Zoe" in gp.inner_text("#main h1") and "laptop" not in gp.inner_text("body").lower() and gp.evaluate("document.documentElement.scrollWidth<=innerWidth"),
                      "browser invitații: invitatul ajunge direct în aplicație, fără întrebări despre laptop")
                gp.screenshot(path=os.path.join(shots, f"cloud-prima-intrare-telefon{sfx}.png"))
                gp.evaluate("D.studio.telefon='0722';saveNow()")
                gp.wait_for_function("FS.status==='saved'")
                gp.reload()
                gp.wait_for_selector("#app:not([hidden])")
                check(gp.evaluate("D.studio.telefon") == "0722" and gp.evaluate("D.studio.nume").startswith("Zeta Foto"), "browser invitații: la a doua intrare, datele sunt la loc")
                gp.evaluate("UI.setTab='date';go('setari')")
                check(gp.locator("[data-a=export-json]").count() == 1 and gp.locator("[data-a=cloud-replace]").count() == 0 and "laptop" not in gp.inner_text("#main").lower(),
                      "browser invitații: nici în Setări → Date nu apare importul de pe laptop")
                gx.close()
                card.locator("button[data-a=beta]").click()
                pg.wait_for_function(f"[...document.querySelectorAll('article.acc')].some(a=>a.querySelector('.slug').textContent==='{slug}'&&a.querySelector('.b-beta'))")
                check(True, "browser conturi: „Dă acces beta” schimbă starea pe loc")
                card.locator("button[data-a=luna]").click()
                pg.wait_for_function(f"[...document.querySelectorAll('article.acc')].some(a=>a.querySelector('.slug').textContent==='{slug}'&&a.querySelector('.b-platit'))")
                check("Plătit până pe" in card.inner_text(), "browser conturi: „+1 lună” marchează plătit")
                pg.click("button[data-f=platit]")
                n = 2 if dark else 1  # la a doua trecere, și firma din prima e plătită
                check(pg.locator("article.acc").count() == n, "browser conturi: filtrul „Plătite”")
                check(f"{119 * n} €" in pg.inner_text("#k"), "browser conturi: venitul lunar adună pachetele plătite")
                ctx.close()
            pgd = b.new_page(viewport={"width": 1280, "height": 860})
            pgd.goto(BASE + "/intra")
            pgd.fill("#e", "admin@allboard.test")
            pgd.fill("#p", "parola-lunga-admin")
            pgd.click("#b")
            pgd.wait_for_url(BASE + "/")
            pgd.goto(BASE + "/dashboard")
            pgd.wait_for_selector("article.acc")
            pgd.fill("#in", "Omega Film")
            pgd.click("#ib")
            pgd.wait_for_selector(".ir:has-text('Omega Film')")
            pgd.screenshot(path=os.path.join(shots, "cloud-panou-desktop.png"), full_page=True)
            b.close()
        check(not errs, f"browser conturi: fără erori JavaScript ({errs[:3]})")
    finally:
        stop(srv)


def test_security(tmp):
    """Reparațiile din auditul de securitate: portalul, logarea, parolele echipei, înscrierea, fișierele, orele libere."""
    db_path = os.path.join(tmp, "cloud.db")  # firmele alfa și beta din test_api
    srv = start(db_path, setup=False, extra={"ALLBOARD_PLATFORM_ADMINS": "ana@alfa.ro,alex@allboard.test"})
    errs = []
    try:
        a = Client()
        check(a.req("/api/intra", "POST", {"email": "ana@alfa.ro", "parola": "parola-lunga-alfa"})[0] == 200, "securitate: adminul Alfa intră")
        _, d, h = a.req("/api/data")
        evil_auth = dict(member_auth("parola-evil"), iter=2_000_000_000)
        d["team"] = [m for m in d["team"] if m["id"] != "evil"] + [{"id": "evil", "name": "Evil", "login": "evil", "auth": evil_auth}]
        today = dt.date.today().isoformat()
        d["events"] = [{"id": "x1", "title": "Filmare XSS", "type": "filmare", "date": today, "start": "<img src=x onerror=window.__xss=1>",
                        "end": "12:00", "people": ["vlad"], "loc": "Timișoara"},
                       {"id": "x2", "title": "Filmare normală", "type": "filmare", "date": today, "start": "14:00", "end": "24:00", "people": ["vlad"], "loc": "Arad"}]
        check(a.req("/api/data", "PUT", d, {"X-Versiune": h["X-Versiune"]})[0] == 200, "securitate: datele de test se salvează")

        # 2. logarea în portal primește doar JSON (un formular de pe alt site nu poate loga pe nimeni)
        raw = json.dumps({"user": "vlad", "pass": "parola-vlad"}).encode()
        f = Client()
        check(f.req("/f/alfa/p/api/login", "POST", raw, {"Content-Type": "text/plain"}, app=False)[0] == 415 and "ab_p" not in f.cookies,
              "securitate: logarea în portal refuză formularele text/plain")
        check(f.req("/f/alfa/p/api/login", "POST", raw, {"Content-Type": "application/x-www-form-urlencoded"}, app=False)[0] == 415,
              "securitate: logarea în portal refuză formularele clasice")

        # 1. orele ajung în portal doar ca HH:MM; pagina are politica de conținut
        p = Client()
        check(p.req("/f/alfa/p/api/login", "POST", {"user": "vlad", "pass": "parola-vlad"}, app=False)[0] == 200, "securitate: colaboratorul intră cu JSON")
        _, me, _ = p.req("/f/alfa/p/api/me", app=False)
        evs = {e["id"]: e for e in me["events"]}
        check(evs["x1"]["start"] == "" and evs["x1"]["end"] == "12:00" and evs["x2"]["start"] == "14:00" and evs["x2"]["end"] == "24:00",
              "securitate: portalul primește orele doar în format HH:MM")
        for path in ("/f/alfa/", "/f/alfa/rezerva"):
            code, _, h = Client().req(path, app=False)
            csp = h.get("Content-Security-Policy") or ""
            check(code == 200 and "script-src 'sha256-" in csp and "unsafe-inline' https://fonts" in csp and "frame-ancestors 'none'" in csp,
                  f"securitate: {path} are politica de conținut strictă")
        code, _, h = a.req("/", app=False)
        check(code == 200 and "data-cloud" in OPENER.open(urllib.request.Request(BASE + "/", headers={"Cookie": "ab_a=" + a.cookies["ab_a"]})).read().decode(),
              "securitate: aplicația adminului se deschide ca înainte")

        # 3. o parolă de echipă cu un număr uriaș de iterații nu ține serverul ocupat
        t0 = time.time()
        code = Client().req("/f/alfa/p/api/login", "POST", {"user": "evil", "pass": "parola-evil"}, app=False)[0]
        check(code == 401 and time.time() - t0 < 3, f"securitate: iterațiile uriașe sunt refuzate pe loc ({time.time() - t0:.1f} s)")
        sys.path.insert(0, os.path.join(ROOT, "app"))
        import allboard_server as core
        ok_auth = member_auth("abc")
        check(core.check_password({"auth": ok_auth}, "abc") and not core.check_password({"auth": dict(ok_auth, hash=base64.b64encode(b"x" * 4096).decode())}, "abc"),
              "securitate: hash-urile de altă lungime decât 32 de octeți sunt refuzate")

        # 4. emailurile adminilor platformei nu se pot folosi la înscriere
        form = {"pachet": "echipa", "mod": "beta", "firma": "Impostor", "slug": "impostor", "nume": "I", "email": "alex@allboard.test",
                "parola": "parola-impostor-1", "acord": True, "website": ""}
        code, r, _ = Client().req("/api/inregistrare", "POST", form)
        check(code == 409, "securitate: înscrierea cu emailul adminului platformei e refuzată")
        check(Client().req("/api/intra", "POST", {"email": "alex@allboard.test", "parola": "parola-impostor-1"})[0] == 401,
              "securitate: contul impostor nu există")

        # 5. fișierele au o limită de mărime
        check(a.req("/api/file", "PUT", {"path": ["contracte", "Mare.html"], "content": "x" * (5 * 1024 * 1024 + 1)})[0] == 413,
              "securitate: un fișier de peste 5 MB e refuzat")
        check(a.req("/api/file", "PUT", {"path": ["contracte", "Normal.html"], "content": "<p>ok</p>"})[0] == 200, "securitate: un fișier normal trece")

        # browser: portalul merge sub politica de conținut și scriptul injectat nu rulează
        with sync_playwright() as pw:
            b = pw.chromium.launch()
            pg = b.new_page(viewport={"width": 390, "height": 844})
            pg.on("pageerror", lambda e: errs.append(str(e)))
            pg.on("console", lambda m: m.type == "error" and "Failed to load resource" not in m.text and errs.append(m.text))
            pg.goto(BASE + "/f/alfa/")
            pg.fill("#p-user", "vlad")
            pg.fill("#p-pass", "parola-vlad")
            pg.click("#p-go")
            pg.wait_for_selector("text=Filmare normală")
            check(pg.evaluate("window.__xss") is None and "Filmare XSS" in pg.inner_text("#portal"), "securitate (browser): portalul merge, scriptul injectat nu")
            pg.goto(BASE + "/f/alfa/rezerva")
            pg.wait_for_selector("text=Call")
            check(True, "securitate (browser): pagina de rezervări merge sub politica de conținut")
            b.close()
        check(not errs, f"securitate (browser): fără erori, nici de politica de conținut ({errs[:3]})")

        # 6. orele libere au o limită de cereri pe IP
        codes = [Client().req("/f/alfa/b/api/slots?type=call", app=False)[0] for _ in range(121)]
        check(codes[0] == 200 and codes[-1] == 429, f"securitate: orele libere au limită de cereri ({codes[0]}, {codes[-1]})")
    finally:
        stop(srv)


def test_limits(tmp):
    """Problemele mici din audit: limitele de încercări, ieșirea din cont, rezervările, ANAF."""
    db_path = os.path.join(tmp, "cloud.db")  # firmele alfa și beta din test_api, cu rezervările pornite
    srv = start(db_path, setup=False)
    ip = lambda n: {"X-Real-IP": f"10.9.0.{n}"}
    try:
        # logarea adminului: o rețea care greșește parola nu blochează contul pentru ceilalți
        codes = [Client().req("/api/intra", "POST", {"email": "ana@alfa.ro", "parola": "gresita"}, ip(1))[0] for _ in range(11)]
        check(codes[:10] == [401] * 10 and codes[-1] == 429, f"limite: rețeaua care ghicește parole e oprită ({codes[-3:]})")
        a = Client()
        check(a.req("/api/intra", "POST", {"email": "ana@alfa.ro", "parola": "parola-lunga-alfa"}, ip(2))[0] == 200,
              "limite: Ana intră de pe altă rețea (contul nu se blochează de la un străin)")

        # înscrierea: și încercările refuzate se numără (nimeni nu poate verifica emailuri la nesfârșit)
        form = {"pachet": "echipa", "mod": "beta", "firma": "Alfa 2", "slug": "alfa", "nume": "X", "email": "ana@alfa.ro",
                "parola": "parola-lunga-x1", "acord": True, "website": ""}
        codes = [Client().req("/api/inregistrare", "POST", dict(form, slug=f"x-{i}"), ip(3))[0] for i in range(11)]
        check(codes[:10] == [409] * 10 and codes[-1] == 429, f"limite: înscrierile refuzate se numără ({codes[-3:]})")
        _, r, _ = Client().req("/api/inregistrare", "POST", dict(form, slug="slug-nou-liber"), ip(4))
        check("emailul" in (r.get("error") or "") and "Adresa firmei" in (r.get("error") or ""),
              "limite: mesajul nu spune dacă emailul sau adresa e luată")

        # portalul: limită pe IP, iar colaboratorul intră în continuare de pe rețeaua lui
        codes = [Client().req("/f/alfa/p/api/login", "POST", {"user": "vlad", "pass": "gresit"}, ip(5), app=False)[0] for _ in range(11)]
        check(codes[:10] == [401] * 10 and codes[-1] == 429, "limite: portalul oprește rețeaua care ghicește")
        check(Client().req("/f/alfa/p/api/login", "POST", {"user": "vlad", "pass": "parola-vlad"}, ip(6), app=False)[0] == 200,
              "limite: colaboratorul intră de pe rețeaua lui")
        codes = [Client().req("/f/alfa/p/api/login", "POST", {"user": "vlad", "pass": "gresit"}, ip(10 + i // 9), app=False)[0] for i in range(31)]
        check(codes[-1] == 429, "limite: un colaborator are și o limită a lui, din toate rețelele")
        check(Client().req("/f/beta/p/api/login", "POST", {"user": "vlad", "pass": "x"}, ip(20), app=False)[0] == 401,
              "limite: limita colaboratorului e doar la firma lui")
        sys.path.insert(0, os.path.join(ROOT, "app"))
        import allboard_server as core
        import threading
        got = []
        ths = [threading.Thread(target=lambda: got.append(core.take_attempt([("test:concurent", 10)]))) for _ in range(60)]
        [t.start() for t in ths]
        [t.join() for t in ths]
        check(got.count(True) == 10, f"limite: cererile trimise deodată nu trec peste limită ({got.count(True)})")
        check(core.DUMMY_MEMBER["auth"]["iter"] == 150000 and not core.check_password(core.DUMMY_MEMBER, "x"), "limite: utilizatorul inexistent primește o verificare de parolă la fel de lungă")

        # ieșirea din cont: doar din Allboard
        code, _, h = a.req("/iesi", headers={"Sec-Fetch-Site": "cross-site"}, app=False)
        check(code == 302 and a.req("/api/data")[0] == 200, "limite: un link de pe alt site nu te scoate din cont")
        code, _, h = a.req("/iesi", headers={"Sec-Fetch-Site": "same-origin"}, app=False)
        check(code == 302 and a.req("/api/data")[0] == 401, "limite: butonul de ieșire din Allboard merge")
        check(a.req("/api/intra", "POST", {"email": "ana@alfa.ro", "parola": "parola-lunga-alfa"}, ip(2))[0] == 200, "limite: Ana intră din nou")

        # rezervări: un om nu ia singur toate rezervările zilei
        day = (dt.date.today() + dt.timedelta(days=4)).isoformat()
        bk = lambda i, **kw: dict({"type": "call", "date": day, "start": f"{12 + i // 2}:{'30' if i % 2 else '00'}", "name": "Om", "email": "acelasi@client.ro",
                                   "rid": f"lim{i}"}, **kw)
        codes = [Client().req("/f/alfa/b/api/rezerva", "POST", bk(i), ip(30 + i), app=False)[0] for i in range(4)]
        check(codes == [200, 200, 200, 429], f"limite: cel mult 3 rezervări pe zi cu același email ({codes})")
        codes = [Client().req("/f/alfa/b/api/rezerva", "POST", bk(4 + i, email=f"om{i}@client.ro"), ip(40), app=False)[0] for i in range(9)]
        check(codes[-1] == 429 and codes.count(429) <= 2, f"limite: o rețea are un plafon zilnic de rezervări la o firmă ({codes})")

        # ANAF: o firmă nu ocupă căutările tuturor (cereri invalide: nu ajung la ANAF)
        codes = [a.req("/anaf", "POST", [])[0] for _ in range(31)]
        check(codes[:30] == [400] * 30 and codes[-1] == 429, "limite: căutările ANAF au o limită pe firmă")
    finally:
        stop(srv)


def test_modules(tmp):
    """Setări → Module: firma bifează ce folosește; debifarea ascunde, nu șterge, și oprește portalul / rezervările."""
    db_path = os.path.join(tmp, "module.db")
    srv = start(db_path)
    errs = []
    shots = os.path.join(ROOT, "dist")
    os.makedirs(shots, exist_ok=True)
    today = dt.date.today()
    try:
        a = Client()
        login = {"email": "mia@modul.ro", "parola": "parola-lunga-modul"}
        check(a.req("/api/configurare", "POST", {"firma": "Modul Studio", "slug": "modul", "nume": "Mia", **login})[0] == 200, "module: firma de test")
        with sync_playwright() as pw:
            b = pw.chromium.launch()
            ctx = b.new_context(viewport={"width": 1280, "height": 900})
            pg = ctx.new_page()
            pg.on("pageerror", lambda e: errs.append(str(e)))
            pg.on("console", lambda m: m.type == "error" and "Failed to load resource" not in m.text and errs.append(m.text))
            pg.goto(BASE + "/intra")
            pg.fill("#e", login["email"])
            pg.fill("#p", login["parola"])
            pg.click("#b")
            pg.wait_for_selector("#app:not([hidden])")
            pg.evaluate("""(auth)=>{const t=today();
              D.locations=['Timișoara'];D.team.push({id:'vlad',name:'Vlad',role:'',loc:'Timișoara',cap:40});D=migrate(D);
              D.team[1].login='vlad';D.team[1].auth=auth;D.team[1].icalToken='M'.repeat(32);
              D.deals.push({id:'d1',company:'Client Mare',contact:'Ion',email:'ion@client.ro',phone:'',city:'Timișoara',value:5000,service:'Film',deliverables:['Film'],deadline:addDays(t,5),source:'Altele',notes:'',stage:'oferta',stageAt:addDays(t,-9),timeline:[],created:new Date().toISOString()});
              const p=createProject({name:'Film Mare',client:'Client Mare',dealId:'d1',due:addDays(t,-1),team:[D.me,'vlad'],budget:5000});p.id='p1';
              D.events.push({id:'e1',title:'Filmare Mare',type:'filmare',date:t,start:'10:00',end:'12:00',people:['vlad'],loc:'Timișoara',projectId:'p1',dealId:'d1',notes:''});
              D.contracts.push({id:'c1',number:'C-1',dealId:'d1',status:'trimis',date:addDays(t,-8),sentAt:addDays(t,-8),title:'C',text:'x',tplName:'Contract'});
              D.gear.push({id:'g1',name:'Camera A',cat:'Camere',status:'activ'});
              D.gearBookings.push({id:'b1',gid:'g1',projectId:'p1',from:addDays(t,-3),to:addDays(t,-1),state:'predat'});
              D.booking.enabled=true;D.booking.types.forEach(x=>{x.on=true;x.people=['vlad']});save();render()}""", member_auth("parola-vlad"))
            pg.wait_for_function("FS.status==='saved'")
            nav = lambda: pg.eval_on_selector_all("#nav button", "b=>b.map(x=>x.dataset.view)")
            full = nav()
            check(pg.evaluate("D.studio.nume==='Modul Studio'&&D.team[0].name==='Mia'&&D.me===D.team[0].id"), "firmă nouă: are numele ei și omul care s-a înscris")
            check(len(full) == 10, "module: la început toate sunt bifate")
            portal = lambda: Client().req("/f/modul/p/api/login", "POST", {"user": "vlad", "pass": "parola-vlad"}, app=False)
            member = Client()
            member.req("/f/modul/p/api/login", "POST", {"user": "vlad", "pass": "parola-vlad"}, app=False)
            check(member.req("/f/modul/p/api/me", app=False)[0] == 200, "module: portalul merge cât Echipă e bifat")
            check(Client().req("/f/modul/b/api/config", app=False)[1]["enabled"] is True, "module: rezervările merg cât Calendar e bifat")
            bk_type = Client().req("/f/modul/b/api/config", app=False)[1]["types"][0]["id"]

            pg.click("#nav button[data-view=setari]")
            pg.click("[data-a=set-tab][data-tab=module]")
            check(pg.locator("[data-modk]").count() == 9, "module: Setări → Module arată cele 9 module")

            def toggle(k):
                pg.click(f"label.mod:has(#mod-{k})")
                pg.wait_for_function("FS.status==='saved'")

            toggle("crm")
            check(nav() == [v for v in full if v not in ("crm", "contracte", "email")], "module: fără Clienți dispar și Contracte și Email")
            check(pg.is_disabled("#mod-email") and "Are nevoie de modulul Clienți" in pg.inner_text("label.mod:has(#mod-email)"), "module: spune de ce Email nu se poate bifa")
            toggle("crm")
            check(nav() == full, "module: Contracte și Email revin odată cu Clienți")

            for k in ("email", "financiar", "echipamente", "calendar", "echipa"):
                toggle(k)
            check(nav() == ["azi", "crm", "proiecte", "contracte", "setari"], f"module: meniul are doar ce e bifat ({nav()})")
            tabs = pg.eval_on_selector_all("[data-a=set-tab]", "b=>b.map(x=>x.dataset.tab)")
            check(not {"tple", "plati", "rezervari"} & set(tabs) and "tplc" in tabs and "module" in tabs, "module: și Setările ascund filele modulelor debifate")
            hidden = lambda sel: pg.eval_on_selector_all(sel, "x=>x.every(e=>!e.offsetParent)")
            pg.evaluate("A.project({id:'p1'})")
            txt = pg.inner_text("#drawer")
            check("LIVRABILE" in txt.upper() and "FACTURARE" not in txt.upper() and "ECHIPAMENTE" not in txt.upper() and "ÎN CALENDAR" not in txt.upper(), f"module: fișa proiectului nu mai arată facturi, echipamente, calendar ({txt!r})")
            pg.evaluate("A.deal({id:'d1'})")
            check(hidden("#drawer [data-a=email-deal],#drawer [data-a=meet-deal]") and pg.is_visible("#drawer [data-a=gen-contract]"), "module: fișa clientului păstrează doar butoanele bifate")
            pg.evaluate("go('azi')")
            main = pg.inner_text("#main")
            check(pg.is_hidden("#main [data-a=new-event]") and "Ore programate" not in main and "Filmare Mare" not in main and "Client Mare: ofertă" in main, "module: Azi arată doar ce ține de modulele bifate")
            n = pg.evaluate("getAlerts().length")
            check(n == pg.locator("#main .alert").count() and pg.evaluate("getAlerts().every(a=>actOn(a.a,a.view))"), f"module: fiecare alertă duce la un modul bifat ({n})")
            pg.evaluate("go('calendar')")
            check(pg.evaluate("UI.view") == "azi", "module: o pagină debifată nu se poate deschide")
            pg.evaluate("setStage(deal('d1'),'negociere');D.deals.push(Object.assign({},deal('d1'),{id:'d2',company:'Al Doilea',projectId:'',timeline:[]}));setStage(deal('d2'),'castigat')")
            pg.wait_for_function("FS.status==='saved'")
            check(pg.evaluate("!!deal('d2').projectId&&!D.events.some(e=>e.dealId==='d2')"), "module: fără Calendar, contractul semnat face proiectul, dar nu și kickoff-ul")

            # serverul: portalul și rezervările
            code, j, _ = portal()
            check(code == 403 and "oprit" in j["error"], "module: cu Echipă debifat, nimeni nu mai intră în portal")
            check(member.req("/f/modul/p/api/me", app=False)[0] == 401, "module: nici cine era deja logat în portal")
            check(Client().req("/f/modul/p/ical/" + "M" * 32 + ".ics", app=False)[0] == 404, "module: nici calendarul iCal al colaboratorului")
            check(Client().req("/f/modul/b/api/config", app=False)[1]["enabled"] is False, "module: cu Calendar debifat, rezervările sunt oprite")
            check(Client().req(f"/f/modul/b/api/slots?type={bk_type}", app=False)[0] == 404, "module: nu mai arată ore libere")
            day = today + dt.timedelta(days=7 - today.weekday())
            bk = {"type": bk_type, "date": day.isoformat(), "start": "11:00", "name": "Om Test", "email": "om@test.ro", "rid": "m1"}
            code, j, _ = Client().req("/f/modul/b/api/rezerva", "POST", bk, app=False)
            check(code == 403, f"module: nici o rezervare trimisă direct nu intră ({code} {j})")

            # datele rămân și revin, inclusiv după reîncărcare
            pg.reload()
            pg.wait_for_selector("#app:not([hidden])")
            check(nav() == ["azi", "crm", "proiecte", "contracte", "setari"], "module: alegerea rămâne după reîncărcare")
            pg.evaluate("A['go-set']({tab:'module'})")
            pg.screenshot(path=os.path.join(shots, "cloud-module-desktop.png"), full_page=True)
            for dark in (False, True):
                sfx = "-dark" if dark else ""
                pg.set_viewport_size({"width": 390, "height": 844})
                aspect(pg, not dark)
                for view in ("setari", "azi"):
                    pg.evaluate(f"go('{view}')")
                    check(pg.evaluate("document.documentElement.scrollWidth<=innerWidth"), f"module: {view} fără scroll orizontal pe telefon{sfx}")
                    pg.screenshot(path=os.path.join(shots, f"cloud-module-{view}-telefon{sfx}.png"), full_page=True)
            pg.evaluate("go('setari')")
            for k in ("email", "financiar", "echipamente", "calendar", "echipa"):
                toggle(k)
            check(nav() == full and pg.evaluate("D.events.length>=1&&D.gear.length===1&&D.team.some(m=>m.auth)&&D.booking.enabled"), "module: la rebifare totul revine, cu datele neatinse")
            check(portal()[0] == 200 and Client().req("/f/modul/b/api/config", app=False)[1]["enabled"] is True, "module: portalul și rezervările pornesc la loc")
            b.close()
        check(not errs, f"module: fără erori JavaScript ({errs[:3]})")
    finally:
        stop(srv)


def test_client_api(tmp):
    """Portalul clienților: ce vede, ce poate trimite, cine nu are voie și ce noutăți primește."""
    db_path = os.path.join(tmp, "client.db")
    hosts = {"ALLBOARD_TEAM_URL": "https://team.test", "ALLBOARD_BOOK_URL": "https://book.test", "ALLBOARD_CLIENT_URL": "https://client.test"}
    stop(start(db_path, setup=False))
    add_tenant(db_path, "gama", "gama@gama.ro", "parola-lunga-gama")
    add_tenant(db_path, "delta", "delta@delta.ro", "parola-lunga-delta")
    srv = start(db_path, setup=False, extra=hosts)
    H = {"Host": "client.test"}
    day = lambda n: (dt.date.today() + dt.timedelta(days=n)).isoformat()
    try:
        def seed(slug, secret):
            a = Client()
            check(a.req("/api/intra", "POST", {"email": f"{slug}@{slug}.ro", "parola": f"parola-lunga-{slug}"})[0] == 200, f"client: adminul {slug} intră")
            mk = lambda i, deal, name, **k: dict({"id": i, "code": i.upper(), "name": name, "client": "X", "dealId": deal, "phase": "filmare", "team": ["om"], "due": day(20),
                                                  "budget": 98765, "notes": secret + "-nota", "rev": {"used": 0, "max": 2}, "loc": "Arad",
                                                  "deliverables": [{"t": "Reel", "d": False, "editor": "om", "vtype": "reel"}]}, **k)
            d = {"app": "cadru", "vertical": "creativ", "me": "om", "studio": {"nume": slug.title(), "email": "s@s.ro", "telefon": "07", "iban": secret + "-iban"},
                 "team": [{"id": "om", "name": secret + "-om", "login": "om", "auth": member_auth("parola-om")}], "locations": ["Arad"],
                 "booking": {"enabled": True, "types": [], "days": []},
                 "deals": [{"id": "d1", "company": "Unu SRL", "contact": "Ion", "email": "ion@unu.ro", "phone": "0722", "value": 98765, "notes": secret + "-deal"},
                           {"id": "d2", "company": "Doi SRL", "contact": "Dan", "email": "dan@doi.ro"}],
                 "projects": [mk("p1", "d1", "Film Unu"), mk("p2", "d1", "Spot Unu"), mk("p3", "d2", secret + "-alt-client")],
                 "retainers": [], "invoices": [{"id": "i1", "dealId": "d1", "x": secret + "-factura"}],
                 "events": [{"id": "e1", "title": secret + "-titlu", "type": "filmare", "date": day(3), "start": "10:00", "end": "12:00", "people": ["om"], "loc": "Arad", "projectId": "p1", "notes": secret + "-note"},
                            {"id": "e2", "title": "x", "type": "filmare", "date": day(4), "start": "10:00", "end": "12:00", "people": ["om"], "loc": secret + "-loc2", "projectId": "p3", "dealId": "d1"}],
                 "clientAccounts": [{"id": "c1", "name": "Ion Unu", "company": "Unu SRL", "login": "ion@unu.ro", "auth": member_auth("parola-ion"), "dealIds": ["d1"]},
                                    {"id": "c2", "name": "Dan Doi", "company": "Doi SRL", "login": "dan@doi.ro", "auth": member_auth("parola-dan"), "dealIds": ["d2"]}]}
            d["projects"][0]["materials"] = [{"id": "m1", "t": "Film v1", "url": "https://drive.google.com/file/d/1234567890abcdef/view", "at": "2026-01-01T10:00:00.000Z"},
                                             {"id": "m2", "t": "Rău", "url": "javascript:alert(1)", "at": ""}, {"id": '"><b>', "t": "Rău", "url": "https://x.ro/aaaaaa", "at": ""}]
            check(a.req("/api/data", "PUT", d)[0] == 200, f"client: datele firmei {slug}")
            return a
        a, b = seed("gama", "SECRETG"), seed("delta", "SECRETD")

        def edit(fn, who=a):
            _, d, h = who.req("/api/data")
            fn(d)
            return who.req("/api/data", "PUT", d, {"X-Versiune": h["X-Versiune"]})[0]
        check(a.req("/api/status")[1]["clientUrl"] == "https://client.test/gama", "client: aplicația arată adresa portalului")
        code, _, h = Client().req("/gama", app=False, headers=H)
        check(code == 200 and "frame-src https://drive.google.com https://docs.google.com" in h["Content-Security-Policy"], "client: pagina se deschide și poate arăta doar previzualizări din Drive")
        code, _, h = Client().req("/f/gama/client", app=False)
        check(code == 302 and h["Location"] == "https://client.test/gama", "client: adresa veche duce la client.*")
        check("frame-src" not in Client().req("/gama/", app=False, headers={"Host": "team.test"})[2]["Content-Security-Policy"], "client: portalul echipei rămâne fără ferestre din afară")

        def login(slug, user, pw, hh=H):
            c = Client()
            return c, c.req(f"/{slug}/c/api/login", "POST", {"user": user, "pass": pw}, app=False, headers=hh)
        c, (code, _, h) = login("gama", "Ion@Unu.ro", "parola-ion")
        ck = h.get("Set-Cookie") or ""
        check(code == 200 and "HttpOnly" in ck and "SameSite=Strict" in ck and re.search(r"Path=/gama(;|$)", ck), "client: intră cu email și parolă, cookie doar pe firma lui")
        check(login("gama", "ion@unu.ro", "gresita")[1][0] == 401, "client: parola greșită nu merge")
        check(login("delta", "om", "parola-om")[1][0] == 401, "client: un colaborator nu intră în portalul clienților")
        code, me, _ = c.req("/gama/c/api/me", app=False, headers=H)
        raw = json.dumps(me)
        check(code == 200 and [p["id"] for p in me["projects"]] == ["p1", "p2"], "client: vede doar proiectele lui")
        check("SECRET" not in raw and "98765" not in raw and "auth" not in raw and "budget" not in raw, "client: fără bugete, echipă, note, titluri interne sau alți clienți")
        check([m["id"] for m in me["projects"][0]["materials"]] == ["m1"], "client: un link care nu e https sau un id ciudat nu ajunge în pagină")
        check([e["id"] for e in me["events"]] == ["e1"] and me["bookUrl"] == "https://book.test/gama", "client: programările lui și linkul de rezervări")
        check(c.req("/delta/c/api/me", app=False, headers=H)[0] == 401, "client: sesiunea nu merge la altă firmă")
        for hh in ("team.test", "book.test"):
            check(c.req("/gama/c/api/me", app=False, headers={"Host": hh})[0] == 404, f"client: {hh} nu răspunde pentru clienți")
        check(all(Client().req(p, m, {} if m != "GET" else None, headers=H)[0] == 404 for p, m in
                  (("/", "GET"), ("/intra", "GET"), ("/api/data", "GET"), ("/dashboard", "GET"), ("/api/clienti", "POST"), ("/gama/p/api/me", "GET"), ("/gama/rezerva", "GET"), ("/gama/b/api/config", "GET"))),
              "client: pe client.* nu există admin, portalul echipei sau rezervări")
        check(Client().req("/gama/p/api/me", app=False, headers=dict({"Host": "team.test"}, Cookie="ab_p=" + c.cookies["ab_c"]))[0] == 401, "client: sesiunea de client nu deschide portalul echipei")
        check(Client().req("/api/data", headers={"Cookie": "ab_a=" + c.cookies["ab_c"]})[0] == 401, "client: sesiunea de client nu deschide adminul")

        post = lambda what, body, who=c, **k: who.req(f"/gama/c/api/{what}", "POST", body, app=False, headers=dict(H, **k))
        check(post("mesaj", {"text": "x"}, Client())[0] == 401, "client: fără login nu poate scrie")
        check(c.req("/gama/c/api/mesaj", "POST", b"text=x", {"Host": "client.test", "Content-Type": "application/x-www-form-urlencoded"}, app=False)[0] == 415, "client: un formular de pe alt site nu poate scrie")
        check(post("mesaj", {"ref": "p3", "text": "x"})[0] == 404 and post("mesaj", {"ref": "p2", "mat": "m1", "text": "x"})[0] == 404, "client: nu poate scrie la proiectul altuia")
        code, me, _ = post("mesaj", {"ref": "p1", "mat": "m1", "text": "Schimbă muzica", "verdict": "modif", "min": "0:45"})
        check(code == 200 and me["msgs"][-1]["verdict"] == "modif" and me["msgs"][-1]["min"] == "0:45", "client: feedback pe material")
        check(post("plan", {"prio": ["p2", "p1", "p3"]})[1]["prio"] == ["p2", "p1"], "client: prioritățile iau doar proiectele lui")
        check(post("plan", {"ref": "p1", "date": day(-1)})[0] == 400 and post("plan", {"ref": "p3", "date": day(9)})[0] == 404, "client: termenul trebuie să fie în viitor și la proiectul lui")
        code, me, _ = post("plan", {"ref": "p1", "date": day(9), "note": "lansare"})
        check(code == 200 and me["due"]["p1"]["state"] == "cerut" and me["projects"][0]["due"] == day(20), "client: termenul cerut așteaptă firma, nu se schimbă singur")

        # firma: vede, răspunde, iar salvarea cu date vechi nu șterge nimic
        _, stale, h0 = a.req("/api/data")
        check(post("mesaj", {"ref": "", "text": "Mesaj între timp"})[0] == 200, "client: mesaj general")
        check(a.req("/api/data", "PUT", dict(stale, cportal={}), {"X-Versiune": h0["X-Versiune"]})[0] == 200, "client: mesajul clientului nu-i dă conflict firmei")
        cp_ = a.req("/api/clienti")[1]["cportal"]["c1"]
        check([m["kind"] for m in cp_["msgs"]] == ["feedback", "prio", "termen", "cerere"], "client: salvarea firmei nu pierde mesajele")
        check(a.req("/api/clienti", "POST", {"acc": "c1", "action": "reply", "ref": "p1", "mat": "m1", "text": "O schimbăm"})[0] == 200, "firmă: răspunde la material")
        check(b.req("/api/clienti", "POST", {"acc": "zz", "action": "reply", "text": "x"})[0] == 404 and "O schimb" not in json.dumps(b.req("/api/clienti")[1]), "firmă: altă firmă nu vede și nu scrie aici")
        check(a.req("/api/clienti", "POST", {"acc": "c1", "action": "due", "ref": "p1", "date": day(8), "ok": True})[0] == 409, "firmă: nu confirmă alt termen decât cel cerut")
        check(a.req("/api/clienti", "POST", {"acc": "c1", "action": "due", "ref": "p1", "date": day(9), "ok": True})[0] == 200 and edit(lambda d: d["projects"][0].update(due=day(9))) == 200, "firmă: acceptă termenul")
        me = c.req("/gama/c/api/me", app=False, headers=H)[1]
        check([n["k"] for n in me["feed"]] == ["reply", "dueok"] and me["projects"][0]["due"] == day(9), "client: află o singură dată că termenul e confirmat")

        # noutățile
        def step(d):
            p = d["projects"][0]
            p["phase"], p["deliverables"][0]["d"] = "montaj", True
            p["materials"].insert(0, {"id": "m3", "t": "Film v2", "url": "https://drive.google.com/file/d/abcdef1234567890/view", "at": ""})
            d["events"][0]["start"] = "11:00"
            d["events"].append({"id": "e3", "title": "SECRETG", "type": "intalnire", "date": day(5), "start": "09:00", "end": "10:00", "people": [], "loc": "Online", "projectId": "p2"})
            d["projects"][2]["phase"] = "livrat"
        check(edit(step) == 200, "noutăți: firma lucrează")
        me = c.req("/gama/c/api/me", app=False, headers=H)[1]
        check([n["k"] for n in me["feed"][2:]] == ["phase", "deliv", "mat", "evmove", "ev"] and "SECRET" not in json.dumps(me), f"noutăți: etapă, livrabil, material, programări ({[n['k'] for n in me['feed']]})")
        check([n["k"] for n in a.req("/api/clienti")[1]["cportal"]["c2"]["feed"]] == ["phase"], "noutăți: celălalt client primește doar ce e al lui")

        def back(d):
            p = d["projects"][0]
            p["phase"], p["deliverables"][0]["d"] = "filmare", False
            p["materials"] = [m for m in p["materials"] if m["id"] != "m3"]
            d["events"] = [e for e in d["events"] if e["id"] != "e3"]
        edit(back)
        me = c.req("/gama/c/api/me", app=False, headers=H)[1]
        check([n["k"] for n in me["feed"]] == ["reply", "dueok", "evmove"], "noutăți: ce se desface imediat dispare")
        check(post("vazut", {})[1]["seenAt"] >= me["feed"][-1]["at"], "noutăți: se marchează ca văzute")

        # oprirea accesului și modulul
        edit(lambda d: d.update(modules={"portalc": False}))
        check(c.req("/gama/c/api/me", app=False, headers=H)[0] == 401 and login("gama", "ion@unu.ro", "parola-ion")[1][0] == 403, "client: cu modulul debifat nu mai intră nimeni")
        edit(lambda d: d.update(modules={}))
        check(c.req("/gama/c/api/me", app=False, headers=H)[0] == 200, "client: modulul rebifat pornește portalul la loc")
        edit(lambda d: d["clientAccounts"][0].pop("auth"))
        check(c.req("/gama/c/api/me", app=False, headers=H)[0] == 401 and post("mesaj", {"text": "x"})[0] == 401, "client: accesul oprit închide și sesiunile deschise")
        edit(lambda d: d.update(clientAccounts=d["clientAccounts"][1:]))
        check("c1" not in a.req("/api/clienti")[1]["cportal"], "client: contul șters își ia și mesajele")
        check([login("gama", "ion@unu.ro", "x")[1][0] for _ in range(10)][-1] == 429, "client: încercările de parolă sunt limitate")
    finally:
        stop(srv)


class FakeMail:
    """Ține locul scriptului Google: primește emailurile și răspunde ca el (inclusiv redirectul)."""

    def __init__(self):
        self.got, self.reply = [], {"ok": True}
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                outer.got.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(302)
                self.send_header("Location", "/echo")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_GET(self):
                b = json.dumps(outer.reply).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def log_message(self, *a):
                pass
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_port}/exec"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def wait(self, n, secs=6):
        for _ in range(int(secs / 0.05)):
            if len(self.got) >= n:
                break
            time.sleep(0.05)
        return len(self.got)


def test_vertical_names():
    """Etapele și programările din emailuri și din calendarul telefonului sunt aceleași ca în aplicație."""
    with open(os.path.join(ROOT, "app", "Allboard.html"), encoding="utf-8") as f:
        src = f.read()
    src = src[src.index("const VERTICALS={"):src.index("const VOCAB={")]
    app = {}
    for v, ph, et in re.findall(r"\n (\w+):\{name:.*\n  phases:\[(.*?)\],et:\{(.*?)\}", src):
        app[v] = (tuple(re.findall(r"'(.*?)'", ph)), dict(re.findall(r"(\w+):'(.*?)'", et)))
    sys.path[:0] = [os.path.join(ROOT, "app"), os.path.join(ROOT, "cloud")]
    import allboard_server as core
    import client_mail as cm
    check(len(app) == 4 and {v: x[0] for v, x in app.items()} == cm.PHASES, "tipuri: etapele din emailuri sunt cele din aplicație")
    check({v: x[1] for v, x in app.items()} == core.EVENT_NAMES and set(cm.TYPES) == set(app)
          and all(app[v][1][k] == n for v, t in cm.TYPES.items() for k, n in t.items()), "tipuri: programările se numesc la fel în emailuri, în calendar și în aplicație")
    say = lambda tip, **n: cm.describe(n, tip, "X")
    check(say("arhitectura", k="phase", v="montaj") == "A trecut în etapa Avize și autorizare" and say("arhitectura", k="phase", v="livrat") == "Proiectul e predat"
          and say("marketing", k="evok", type="filmare", v="2026-12-17", start="10:00") == "Sesiune de conținut confirmată: joi, 17 decembrie, 10:00"
          and core.event_names({"vertical": ["x"]})["filmare"] == "Filmare", "tipuri: emailurile folosesc cuvintele firmei")


def test_client_mail(tmp):
    """Noutățile pe email: un singur email, doar cu ce vede clientul, cu dezabonare; oprit de firmă sau de client, nu pleacă nimic."""
    db_path, box = os.path.join(tmp, "mail.db"), FakeMail()
    stop(start(db_path, setup=False))
    add_tenant(db_path, "gama", "gama@gama.ro", "parola-lunga-gama")
    env = {"ALLBOARD_CLIENT_URL": "https://client.test", "ALLBOARD_MAIL_FROM": "expeditor@test.ro"}
    sends = dict(env, ALLBOARD_MAIL_URL=box.url, ALLBOARD_MAIL_KEY="cheie-test", ALLBOARD_MAIL_WAIT="2", ALLBOARD_MAIL_TICK="0.2")
    H, log = {"Host": "client.test"}, ""
    day = lambda n: (dt.date.today() + dt.timedelta(days=n)).isoformat()
    srv = start(db_path, setup=False, extra=sends)
    try:
        a = Client()
        a.req("/api/intra", "POST", {"email": "gama@gama.ro", "parola": "parola-lunga-gama"})
        mk = lambda i, deal, name: {"id": i, "code": i, "name": name, "dealId": deal, "phase": "filmare", "due": day(20), "budget": 98765, "notes": "SECRET",
                                    "deliverables": [{"t": "Reel", "d": False}], "materials": []}
        acc = lambda i, name, login, deal: {"id": i, "name": name, "company": name, "login": login, "auth": member_auth("parola-" + i), "dealIds": [deal]}
        a.req("/api/data", "PUT", {"app": "cadru", "vertical": "creativ", "studio": {"nume": 'Gama <b>"Film"</b>', "email": "contact@gama.ro"}, "team": [], "events": [],
                                   "booking": {}, "deals": [{"id": "d1", "company": "Unu"}, {"id": "d2", "company": "Doi"}], "retainers": [],
                                   "projects": [mk("p1", "d1", "Film <i>Unu</i>"), mk("p2", "d2", "SECRET-alt")],
                                   "clientAccounts": [acc("c1", "Ion Unu", "ion@unu.ro", "d1"), acc("c2", "Dan Doi", "dan@doi.ro,altul@x.ro", "d2")]})
        check(a.req("/api/status")[1]["mailFrom"] == "expeditor@test.ro", "email: aplicația știe că emailurile sunt pornite")

        def edit(fn):
            _, d, h = a.req("/api/data")
            fn(d)
            return a.req("/api/data", "PUT", d, {"X-Versiune": h["X-Versiune"]})[0]
        edit(lambda d: d["projects"][0].update(phase="montaj"))
        edit(lambda d: (d["projects"][0]["deliverables"][0].update(d=True), d["projects"][1].update(phase="livrat"),
                        d["projects"][0]["materials"].append({"id": "m1", "t": "Film <v1>", "url": "https://drive.google.com/file/d/1234567890abcdef/view"})))
        check(not box.got, "email: nu pleacă imediat, așteaptă să se adune schimbările")
        box.wait(1)
        time.sleep(1)
        check(len(box.got) == 1, f"email: toate schimbările într-un singur email; o adresă greșită nu primește nimic ({len(box.got)})")
        m = box.got[0]
        raw = json.dumps(m, ensure_ascii=False)
        check(m["to"] == "ion@unu.ro" and m["key"] == "cheie-test" and m["replyTo"] == "contact@gama.ro" and m["name"].endswith("prin Allboard") and not set('<>"') & set(m["name"]),
              "email: ajunge la client, cu numele firmei, iar răspunsul merge la firmă")
        check(all(x in m["text"] for x in ("Montaj", "Gata: Reel", "Material nou de văzut: Film <v1>", "https://client.test/gama")), "email: spune ce s-a schimbat și are linkul portalului")
        check("SECRET" not in raw and "98765" not in raw and "parola" not in raw, "email: fără bugete, note sau alți clienți")
        check("<i>Unu" not in m["html"] and "&lt;v1&gt;" in m["html"], "email: textele firmei nu pot strecura HTML")

        # ce a văzut deja în portal nu mai vine pe email
        c = Client()
        check(c.req("/gama/c/api/login", "POST", {"user": "ion@unu.ro", "pass": "parola-c1"}, app=False, headers=H)[0] == 200, "email: clientul intră")
        post = lambda what, body: c.req("/gama/c/api/" + what, "POST", body, app=False, headers=H)
        edit(lambda d: d["projects"][0].update(due=day(25)))
        post("vazut", {})
        time.sleep(3)
        check(len(box.got) == 1, "email: noutatea văzută în portal nu mai pleacă")

        # răspunsul firmei; o încercare eșuată se reia, nu se pierde
        box.reply = {"ok": False, "error": "quota"}
        a.req("/api/clienti", "POST", {"acc": "c1", "action": "reply", "ref": "p1", "text": "Îl trimitem mâine"})
        check(box.wait(2) == 2 and "Îl trimitem mâine" in box.got[1]["text"] and box.got[1]["id"] != m["id"], "email: și răspunsul firmei ajunge pe email")
        time.sleep(0.6)
        con = sqlite3.connect(db_path)
        due, tries = con.execute("SELECT due, tries FROM client_mail WHERE acc = 'c1'").fetchone()
        check(due > time.time() + 3600 and tries == 0, "email: la limita zilnică așteaptă, nu renunță")
        box.reply = {"ok": True}
        con.execute("UPDATE client_mail SET due = 1 WHERE acc = 'c1'")
        con.commit()
        con.close()
        check(box.wait(3) == 3 and box.got[2]["id"] == box.got[1]["id"], "email: reîncercarea are același id, deci nu ajunge de două ori")

        # dezabonarea din email
        off = re.search(r"https://client\.test(/gama/c/email\?k=([\w-]+))", m["text"])
        check(c.req("/gama/c/api/me", app=False, headers=H)[1]["mail"] is True, "email: portalul arată că emailurile sunt pornite")
        check(Client().req(off.group(1), app=False, headers=H)[0] == 200 and c.req("/gama/c/api/me", app=False, headers=H)[1]["mail"] is True, "email: deschiderea linkului nu dezabonează singură")
        form = lambda k: Client().req("/gama/c/email", "POST", f"k={k}".encode(), dict(H, **{"Content-Type": "application/x-www-form-urlencoded"}), app=False)[0]
        form("x" * 43)
        check(c.req("/gama/c/api/me", app=False, headers=H)[1]["mail"] is True, "email: un cod greșit nu oprește nimic")
        check(form(off.group(2)) == 200 and c.req("/gama/c/api/me", app=False, headers=H)[1]["mail"] is False, "email: butonul din pagină le oprește")
        edit(lambda d: d["projects"][0].update(phase="revizii"))
        time.sleep(3)
        check(len(box.got) == 3, "email: după dezabonare nu mai pleacă nimic")
        check(post("email", {"on": "da"})[0] == 400 and post("email", {"on": True})[1]["mail"] is True, "email: clientul le pornește la loc din portal")
        edit(lambda d: d.update(clientMail=False))
        edit(lambda d: d["projects"][0].update(phase="livrat"))
        time.sleep(3)
        check(len(box.got) == 3 and "mail" not in c.req("/gama/c/api/me", app=False, headers=H)[1], "email: oprite de firmă, nu pleacă și nu mai apar în portal")
        edit(lambda d: d.update(clientMail=True))
        time.sleep(1)
        check(len(box.got) == 3, "email: la repornire nu se trimit noutățile vechi")
    finally:
        log = stop(srv)
    check("ion@unu.ro" not in log and off.group(2) not in log, "email: adresa clientului și codul de dezabonare nu ajung în jurnal")
    srv = start(db_path, setup=False, extra=env)
    try:
        a = Client()
        a.req("/api/intra", "POST", {"email": "gama@gama.ro", "parola": "parola-lunga-gama"})
        check(a.req("/api/status")[1]["mailFrom"] == "", "email: fără cheie, aplicația nu promite emailuri")
    finally:
        stop(srv)
        box.srv.shutdown()


def test_client_browser(tmp):
    """Cap-coadă, în browser: firma dă acces și pune un material; clientul se uită, dă feedback, cere termen; firma vede."""
    db_path = os.path.join(tmp, "client-browser.db")
    # emailurile pornite, dar cu o așteptare mai lungă decât testul: se verifică doar ecranele
    srv = start(db_path, extra={"ALLBOARD_PUBLIC_URL": BASE, "ALLBOARD_MAIL_FROM": "expeditor@test.ro", "ALLBOARD_MAIL_URL": "http://127.0.0.1:1/x", "ALLBOARD_MAIL_KEY": "x"})
    errs, shots = [], os.path.join(ROOT, "dist")
    try:
        login = {"email": "mia@portal.ro", "parola": "parola-lunga-portal"}
        Client().req("/api/configurare", "POST", {"firma": "Lumina Film", "slug": "lumina", "nume": "Mia Pop", **login})
        with sync_playwright() as pw:
            b = pw.chromium.launch()

            def page(**k):
                p = b.new_context(**k).new_page()
                p.on("pageerror", lambda e: errs.append(str(e)))
                p.on("console", lambda m: m.type == "error" and "Failed to load" not in m.text and errs.append(m.text))
                p.route("https://drive.google.com/**", lambda r: r.fulfill(status=200, content_type="text/html", body="<body style='margin:0;background:#333;color:#fff'>Previzualizare</body>"))
                return p
            pg = page(viewport={"width": 1280, "height": 900})
            pg.goto(BASE + "/intra")
            pg.fill("#e", login["email"])
            pg.fill("#p", login["parola"])
            pg.click("#b")
            pg.wait_for_selector("#app:not([hidden])")
            pg.evaluate("""()=>{const t=today();D.locations=['Cluj-Napoca'];
              D.deals.push({id:'d1',company:'Cafea Bună',contact:'Ioana Rus',email:'ioana@cafea.ro',phone:'0722111222',city:'Cluj-Napoca',value:9000,service:'Film',deliverables:[],deadline:'',source:'',notes:'',stage:'castigat',stageAt:t,timeline:[]});
              [['p1','Film de prezentare',30],['p2','Reels de primăvară',12]].forEach(([id,name,n])=>{const p=createProject({name,client:'Cafea Bună',dealId:'d1',due:addDays(t,n),team:[D.me],budget:5000,deliverables:[{t:'Montaj final',d:false,editor:'',vtype:''},{t:'Scenariu',d:true,editor:'',vtype:''}]});p.id=id});
              deal('d1').projectId='p1';
              D.events.push({id:'e1',title:'Intern',type:'filmare',date:addDays(t,3),start:'10:00',end:'13:00',people:[D.me],loc:'Cluj-Napoca',projectId:'p1',dealId:'d1',notes:''});
              D.booking.enabled=true;D.booking.types.forEach(x=>{x.on=true;x.people=[D.me]});save();render()}""")
            saved = lambda: pg.wait_for_function("FS.status==='saved'")
            saved()
            pg.evaluate("A.deal({id:'d1'})")
            pg.click("#drawer [data-a=cl-access]")
            pg.wait_for_selector("#cl-login")
            check(pg.input_value("#cl-login") == "ioana@cafea.ro" and pg.input_value("#cl-name") == "Ioana Rus", "portal: fereastra de acces e completată din fișă")
            pg.fill("#cl-pass", "parola-ioana")
            pg.click("[data-a=cl-acc-save]")
            pg.wait_for_selector("#cl-msg")
            check("/f/lumina/client" in pg.input_value("#cl-msg") and "parola-ioana" in pg.input_value("#cl-msg"), "portal: mesajul pentru client are adresa, emailul și parola")
            pg.evaluate("closeModal()")
            saved()
            pg.evaluate("A.project({id:'p1'})")
            pg.fill("#cl-mat-u", "nu e link")
            pg.click("[data-a=cl-mat-add]")
            check(pg.evaluate("(proj('p1').materials||[]).length") == 0, "portal: un link greșit nu se adaugă")
            pg.fill("#cl-mat-t", "Film v1")
            pg.fill("#cl-mat-u", "https://drive.google.com/file/d/1AbCdEfGhIjKlMnOp/view?usp=sharing")
            pg.click("[data-a=cl-mat-add]")
            saved()
            check(pg.evaluate("""JSON.stringify(['https://drive.google.com/drive/u/0/folders/1AbCdEfGhIj?usp=x','https://docs.google.com/document/d/1AbCdEfGhIj/edit','https://drive.google.com/open?id=1AbCdEfGhIj','https://vimeo.com/1','http://drive.google.com/file/d/1AbCdEfGhIj','javascript:alert(1)'].map(u=>{const l=clLink(u);return l&&l.src}))""")
                  == '["https://drive.google.com/embeddedfolderview?id=1AbCdEfGhIj#grid","https://docs.google.com/document/d/1AbCdEfGhIj/preview","https://drive.google.com/file/d/1AbCdEfGhIj/preview","",null,null]', "portal: recunoaște linkurile din Drive")

            # clientul, pe telefon
            cl = page(viewport={"width": 390, "height": 844})

            def until(js):  # wait_for_function folosește eval, pe care politica paginii îl oprește
                for _ in range(100):
                    if cl.evaluate(js):
                        return
                    time.sleep(0.05)
                raise AssertionError("portal: nu s-a întâmplat: " + js)
            cl.goto(BASE + "/f/lumina/client")
            cl.wait_for_selector("#cl-user")
            fit = lambda what: check(cl.evaluate("document.documentElement.scrollWidth<=innerWidth"), f"portal: {what} fără scroll orizontal pe telefon")
            fit("login")
            cl.fill("#cl-user", "ioana@cafea.ro")
            cl.fill("#cl-pw", "parola-ioana")
            cl.click("#cl-go")
            cl.wait_for_selector("#cl-tabs")
            txt = cl.inner_text("#portal")
            check("Bună, Ioana" in txt and "Film de prezentare" in txt and "Reels de primăvară" in txt and "Material nou de văzut: Film v1" in txt and "5.000" not in txt and "Intern" not in txt, "portal: clientul vede proiectele și noutatea")
            check("(1)" in cl.title(), "portal: titlul filei arată câte noutăți sunt")
            for scheme in ("light", "dark"):
                aspect(cl, scheme == "light")
                for tab in ("proiecte", "materiale", "noutati", "mesaje"):
                    if scheme == "light" and tab == "noutati":
                        continue
                    cl.click(f"#cl-tabs [data-tab={tab}]")
                    if tab == "materiale":
                        cl.click("[data-a=cl-prev]")
                        cl.wait_for_selector("iframe.clp-fr")
                    fit(f"{tab} ({scheme})")
                    cl.wait_for_timeout(150)
                    cl.screenshot(path=os.path.join(shots, f"client-{tab}-{scheme}.png"), full_page=True)
            aspect(cl, False)
            cl.click("#cl-tabs [data-tab=materiale]")
            cl.click("[data-a=cl-prev]")
            check(cl.get_attribute("iframe.clp-fr", "src") == "https://drive.google.com/file/d/1AbCdEfGhIjKlMnOp/preview", "portal: previzualizarea din Drive se deschide în pagină")
            cl.evaluate("document.querySelector('iframe.clp-fr').dataset.same='da'")
            mid = cl.evaluate("CL.open")
            cl.click("[data-a=cl-fb][data-v=modif]")
            check(cl.evaluate("D.msgs.length") == 0, "portal: „Cer modificări” are nevoie de text")
            cl.fill(f"#cl-fb-{mid}", "Logo mai mare <b>aici</b>")
            cl.fill(f"#cl-at-{mid}", "0:45")
            cl.click("[data-a=cl-fb][data-v=modif]")
            cl.wait_for_selector(".clp-m.me")
            check("Logo mai mare <b>aici</b>" in cl.inner_text(".clp-m.me") and cl.get_attribute("iframe.clp-fr", "data-same") == "da", "portal: feedback trimis fără să oprească filmul")
            cl.click("#cl-tabs [data-tab=proiecte]")
            check(cl.evaluate("clItems()[0].id") == "p2", "portal: la început ordinea e după termen")
            cl.click("[data-a=cl-prio][data-id=p1][data-n='-1']")
            until("D.prio[0]==='p1'")
            new_due = (dt.date.today() + dt.timedelta(days=21)).isoformat()
            cl.click("[data-a=cl-due-open][data-id=p1]")
            cl.fill("#cl-due-d", new_due)
            cl.fill("#cl-due-n", "Lansăm mai repede")
            cl.click("[data-a=cl-due-go]")
            until("(D.due.p1||{}).state==='cerut'")
            check("Așteaptă confirmarea" in cl.inner_text("#portal"), "portal: termenul cerut așteaptă confirmarea")

            # firma
            pg.evaluate("UI.drawer=null;go('azi');clPoll()")
            pg.wait_for_function("getAlerts().filter(a=>a.a==='cl-open').length===3")
            main = pg.inner_text("#main")
            check("cere modificări la „Film v1”" in main and "cere alt termen" in main and "a schimbat prioritățile" in main, "firmă: Azi arată feedback-ul, termenul și prioritățile")
            pg.screenshot(path=os.path.join(shots, "client-firma-azi.png"), full_page=True)
            pg.click("#main .alert:has-text('cere alt termen') [data-a=cl-open]")
            check("prioritatea 1 din 2" in pg.inner_text("#drawer"), "firmă: fișa proiectului arată prioritatea clientului")
            pg.locator("#drawer [data-a=cl-due][data-ok='1']").scroll_into_view_if_needed()
            pg.screenshot(path=os.path.join(shots, "client-firma-proiect.png"))
            pg.click("#drawer [data-a=cl-due][data-ok='1']")
            pg.wait_for_function(f"proj('p1').due==='{new_due}'")
            saved()
            pg.click("#drawer [data-a=cl-to]")
            pg.fill("#cl-reply-in", "Îl mărim azi")
            pg.click("#drawer [data-a=cl-reply]")
            pg.wait_for_function("clBox(D.clientAccounts[0]).msgs.some(m=>m.from==='firm')")
            pg.evaluate("UI.drawer=null;A['go-set']({tab:'portalc'})")
            check("ioana@cafea.ro" in pg.inner_text("#main"), "firmă: Setări arată clienții cu acces")
            check(pg.is_checked("#cl-mail") and "expeditor@test.ro" in pg.inner_text("#main"), "firmă: Setări arată emailurile către clienți")
            pg.click("#cl-mail")
            saved()
            check(pg.evaluate("D.clientMail") is False, "firmă: emailurile se pot opri")
            pg.click("#cl-mail")
            saved()
            pg.evaluate("document.querySelector('#toasts').innerHTML=''")
            for scheme in ("light", "dark"):
                pg.set_viewport_size({"width": 390, "height": 844})
                aspect(pg, scheme == "light")
                check(pg.evaluate("document.documentElement.scrollWidth<=innerWidth"), f"firmă: Setări fără scroll orizontal ({scheme})")
                pg.screenshot(path=os.path.join(shots, f"client-firma-setari-{scheme}.png"), full_page=True)
                pg.evaluate("A.project({id:'p1'})")
                check(pg.evaluate("(x=>x.scrollWidth<=x.clientWidth)(document.querySelector('.drawer-b'))"), f"firmă: fișa proiectului fără scroll orizontal ({scheme})")
                pg.evaluate("document.querySelector('#toasts').innerHTML='';document.querySelector('#cl-mat-t').scrollIntoView({block:'center'})")
                pg.wait_for_timeout(400)
                pg.screenshot(path=os.path.join(shots, f"client-firma-telefon-{scheme}.png"))
                pg.evaluate("UI.drawer=null;renderDrawer()")

            # clientul primește răspunsul, apoi cere o filmare
            cl.evaluate("clRefresh()")
            until("D.feed.some(n=>n.k==='reply')&&D.feed.some(n=>n.k==='dueok')")
            cl.click("#cl-tabs [data-tab=noutati]")
            check("Îl mărim azi" in cl.inner_text("#portal") and "Termenul cerut de tine e confirmat" in cl.inner_text("#portal"), "portal: clientul vede răspunsul și confirmarea")
            until("clUnseen()===0")
            check(cl.is_checked("#cl-mail-me") and "ioana@cafea.ro" in cl.inner_text("#portal"), "portal: clientul vede că primește și emailuri")
            cl.click("#cl-mail-me")
            until("D.mail===false")
            cl.click("#cl-tabs [data-tab=proiecte]")
            cl.click(".clp-cta a")
            cl.wait_for_selector(".bk-opt")
            check(cl.evaluate("location.pathname==='/f/lumina/rezerva'&&!location.hash&&BK.form.email==='ioana@cafea.ro'"), "portal: „Cere o filmare” duce la rezervări, cu datele completate")
            cl.evaluate("""async()=>{await bkPick(D.types[0]);if(!BK.days&&D.types[0].cities.length){BK.city=D.types[0].cities[0];await bkLoad()}BK.day=BK.days[0].date;BK.time=BK.days[0].times[0];bkRender();await bkSubmit()}""")
            cl.wait_for_selector(".bk-done")
            cl.goto(BASE + "/f/lumina/client")
            cl.wait_for_selector("#cl-tabs")
            check("Programările tale" in cl.inner_text("#portal"), "portal: rezervarea făcută apare la programările clientului")
            cl.click("[data-a=cl-logout]")
            cl.wait_for_selector("#cl-user")
            check(cl.evaluate("fetch(PFX+'/c/api/me').then(r=>r.status)") == 401, "portal: ieșirea închide sesiunea")
            b.close()
        check(not errs, f"portal: fără erori JavaScript ({errs[:3]})")
    finally:
        stop(srv)


def test_browser(tmp):
    db_path = os.path.join(tmp, "browser.db")
    srv = start(db_path, extra={"ALLBOARD_PLATFORM_ADMINS": "ana@test.ro"})  # doar adminul platformei vede importul de pe laptop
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
            pg.wait_for_selector("#app:not([hidden])")
            check(pg.locator("[data-a=server-import],[data-a=server-fresh]").count() == 0, "browser: prima intrare deschide direct aplicația, fără fișierul de pe laptop")
            pg.wait_for_function("FS.status==='saved'")
            fresh = pg.evaluate("D")
            check(not re.search(r"spacesheep|vlad|bogdan|mădălin", json.dumps(fresh, ensure_ascii=False), re.I), "firmă nouă: nimic din datele SpaceSheep")
            check(fresh["studio"]["nume"] == "Studio Test" and [m["name"] for m in fresh["team"]] == ["Ana Test"] and fresh["me"] == fresh["team"][0]["id"],
                  "firmă nouă: pornește cu numele ei și cu persoana care și-a făcut contul")
            check([fresh["studio"][k] for k in ("prefixProiect", "prefixContract", "serieFactura")] == ["ST", "ST-C", "ST"] and fresh["locations"] == [] and not fresh["studio"]["reprezentant"],
                  "firmă nouă: prefixele vin din numele ei, iar orașele și reprezentantul sunt de completat")
            check(pg.evaluate("[firmCode('Delta Events SRL'),firmCode('Lumen'),firmCode('Știri & Țintă S.R.L.'),firmCode('SpaceSheep Studio'),firmCode('')].join()") == "DE,LUM,ST,SS,A",
                  "firmă nouă: codul din nume")
            check("Ana" in pg.inner_text("#main h1") and "1 om" in pg.inner_text("#studioBox"), "firmă nouă: salutul și meniul folosesc datele ei")
            for v in ("crm", "proiecte", "calendar", "contracte", "email", "echipa", "echipamente", "financiar", "setari", "azi"):
                pg.evaluate(f"go('{v}')")
                check("spacesheep" not in pg.content().split("<script")[0].lower() and "spacesheep" not in pg.inner_html("#app").lower(), f"firmă nouă: {v} nu pomenește SpaceSheep")
            pg.evaluate("UI.modal={kind:'deal'};renderModal();closeModal();openEvent({people:[D.me]});closeModal()")
            pg.set_viewport_size({"width": 390, "height": 844})
            for scheme in ("light", "dark"):
                aspect(pg, scheme == "light")
                check(pg.evaluate("document.documentElement.scrollWidth<=innerWidth"), f"firmă nouă: Azi fără scroll orizontal pe telefon ({scheme})")
                pg.screenshot(path=os.path.join(ROOT, "dist", f"cloud-firma-noua-{scheme}.png"), full_page=True)
            aspect(pg, False)
            pg.set_viewport_size({"width": 1280, "height": 860})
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
        test_accounts(tmp)
        test_invites(tmp)
        test_security(tmp)
        test_limits(tmp)
        test_modules(tmp)
        test_client_api(tmp)
        test_vertical_names()
        test_client_mail(tmp)
        test_client_browser(tmp)
        test_browser_accounts(tmp)
        test_browser(tmp)
    print()
    if fails:
        print(f"{len(fails)} verificări au eșuat.")
        sys.exit(1)
    print("Totul e în regulă.")


if __name__ == "__main__":
    main()
