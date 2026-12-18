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
import hmac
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
import urllib.parse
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
    for k in [k for k in env if k.startswith(("ALLBOARD_META_", "ALLBOARD_GOOGLE_"))]:
        env.pop(k)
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
                card.locator(".b-beta").wait_for()
                check(True, "browser conturi: „Dă acces beta” schimbă starea pe loc")
                card.locator("button[data-a=luna]").click()
                form = card.locator(".pay form")
                check(form.locator("[name=amount]").input_value() == "40", "browser conturi: plata pe o lună vine cu prețul pachetului")
                form.locator("[name=currency]").select_option("RON")
                form.locator("[name=rate]").fill("5")
                check(form.locator("[name=amount]").input_value() == "200", "browser conturi: suma în lei se calculează din curs")
                check(pg.evaluate("document.documentElement.scrollWidth<=innerWidth"), f"browser conturi: plata fără scroll orizontal{sfx}")
                pg.screenshot(path=os.path.join(shots, f"cloud-plata-telefon{sfx}.png"), full_page=True)
                form.locator("button.pri").click()
                card.locator(".b-platit").wait_for()
                check("Plătit până pe" in card.inner_text(), "browser conturi: plata notată dă acces plătit")
                pg.click("button[data-f=platit]")
                n = 2 if dark else 1  # la a doua trecere, și firma din prima e plătită
                check(pg.locator("article.acc").count() == n, "browser conturi: filtrul „Plătite”")
                check(f"{40 * n} €" in pg.inner_text("#k"), "browser conturi: venitul lunar adună pachetele plătite")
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


class FakeMeta:
    """Ține locul Facebook: conectarea, paginile, formularele și lead-urile. `broken` = ce eroare dă la citirea unui lead."""
    APP, SECRET, VERIFY, KEY = "424242", "secretul-aplicatiei-meta", "cuvant-de-verificare-1", "cheie-de-criptare-pentru-teste-0123456789"

    def __init__(self):
        self.pages, self.code = {"101": "Pagina Alfa", "202": "Pagina Beta", "303": "Pagina Allboard"}, "cod-alfa"
        self.owners = {"cod-alfa": ("9001", ["101"]), "cod-beta": ("9002", ["202", "101"]), "cod-gol": ("9003", []), "cod-allboard": ("9001", ["303", "101"])}
        self.forms = {"501": ("101", "Ofertă nuntă"), "502": ("101", "Newsletter"), "601": ("202", "Cerere beta"), "701": ("303", "Cerere Allboard")}
        self.leads, self.subs, self.broken, self.revoked, self.calls, self.bad = {}, set(), {}, set(), [], []
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def out(self, code, j):
                b = json.dumps(j).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def handle_any(self):
                u = urllib.parse.urlsplit(self.path)
                n = int(self.headers.get("Content-Length") or 0)
                q = dict(urllib.parse.parse_qsl(u.query + "&" + self.rfile.read(n).decode() if n else u.query))
                ver, _, path = u.path.lstrip("/").partition("/")
                outer.calls.append((self.command, path, q))
                if path == "dialog/oauth":
                    self.send_response(302)
                    self.send_header("Location", q["redirect_uri"] + "?" + urllib.parse.urlencode({"code": outer.code, "state": q["state"]}))
                    self.send_header("Content-Length", "0")
                    return self.end_headers()
                self.out(*outer.answer(self.command, path, q))
            do_GET = do_POST = do_DELETE = handle_any

            def log_message(self, *a):
                pass
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_port}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def env(self, **k):
        return dict({"ALLBOARD_META_APP_ID": self.APP, "ALLBOARD_META_APP_SECRET": self.SECRET, "ALLBOARD_META_VERIFY_TOKEN": self.VERIFY, "ALLBOARD_META_KEY": self.KEY,
                     "ALLBOARD_META_TEST_URL": self.url, "ALLBOARD_META_TICK": "0.2", "ALLBOARD_META_BACKOFF": "1", "ALLBOARD_META_OPEN": "1"}, **k)

    def answer(self, method, path, q):
        err = lambda code, http=400: (http, {"error": {"code": code, "message": "SECRET-DIN-MESAJ " + q.get("access_token", "")}})
        if path == "oauth/access_token":
            if q.get("client_secret") != self.SECRET:
                return err(1)
            if q.get("grant_type") == "fb_exchange_token":
                return 200, {"access_token": q["fb_exchange_token"].replace("SCURT", "LUNG")}
            return (200, {"access_token": "TOKEN-SCURT-" + q["code"], "expires_in": 3600}) if q.get("code") in self.owners else err(100)
        tok = q.get("access_token", "")
        if q.get("appsecret_proof") != hmac.new(self.SECRET.encode(), tok.encode(), hashlib.sha256).hexdigest():
            self.bad.append(path)
            return err(100)
        if path in ("me", "me/accounts"):
            uid, pages = self.owners[tok.split("TOKEN-LUNG-")[1]]
            return (200, {"id": uid}) if path == "me" else (200, {"data": [{"id": p, "name": self.pages[p], "access_token": f"TOKEN-PAGINA-{p}-{uid}", "tasks": ["ADVERTISE"]} for p in pages]})
        if tok in self.revoked:
            return err(190)
        page = tok.split("-")[2]
        oid, _, edge = path.partition("/")
        if edge == "subscribed_apps":
            if method == "POST":
                self.subs.add(oid)
            elif method == "DELETE":
                self.subs.discard(oid)
            return 200, {"data": [{"id": self.APP, "subscribed_fields": ["leadgen"]}] if oid in self.subs else []}
        if edge == "leadgen_forms":
            return 200, {"data": [{"id": k, "name": v[1], "status": "ACTIVE"} for k, v in self.forms.items() if v[0] == oid]}
        if edge == "leads":
            since = json.loads(q["filtering"])[0]["value"]
            rows = [x for x in self.leads.values() if x["form_id"] == oid and dt.datetime.fromisoformat(x["created_time"]).timestamp() > since]
            i = int(q.get("after") or 0)  # câte două pe pagină, ca să se vadă și trecerea la pagina următoare
            return 200, {"data": rows[i:i + 2], "paging": {"cursors": {"after": str(i + 2)}, **({"next": "https://rau.example/"} if i + 2 < len(rows) else {})}}
        if oid in self.forms:
            return 200, {"id": oid, "name": self.forms[oid][1], "questions": [{"key": "buget?", "label": "Ce buget ai?", "options": [{"key": "sub_5000", "value": "Sub 5.000 lei"}]}, {"key": "email", "label": "Email"}]}
        if oid in self.broken:
            return err(self.broken[oid], 500)
        x = self.leads.get(oid)
        return (200, x) if x and self.forms[x["form_id"]][0] == page else err(100)

    def lead(self, lid, form="501", ago=0, ad="Reclama de vară", **f):
        at = dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=ago)
        self.leads[lid] = {"id": lid, "created_time": at.isoformat(timespec="seconds"), "form_id": form, "ad_id": "77", "ad_name": ad, "campaign_name": "Vara", "platform": "ig",
                           "field_data": [{"name": k, "values": [v]} for k, v in f.items()]}
        return {"object": "page", "entry": [{"id": self.forms[form][0], "time": 1, "changes": [{"field": "leadgen", "value": {"leadgen_id": lid, "page_id": self.forms[form][0], "form_id": form}}]}]}

    def hook(self, payload, secret=None, path="/integrations/meta/webhook"):
        raw = json.dumps(payload).encode()
        sig = "sha256=" + hmac.new((secret or self.SECRET).encode(), raw, hashlib.sha256).hexdigest()
        return Client().req(path, "POST", raw, {"X-Hub-Signature-256": sig, "Content-Type": "application/json"}, app=False)[0]

    def signed(self, uid, secret=None):
        b64 = lambda b: base64.urlsafe_b64encode(b).decode().rstrip("=")
        body = b64(json.dumps({"user_id": uid, "algorithm": "HMAC-SHA256"}).encode())
        return ("signed_request=" + b64(hmac.new((secret or self.SECRET).encode(), body.encode(), hashlib.sha256).digest()) + "." + body).encode()


def until(fn, secs=10):
    for _ in range(int(secs / 0.1)):
        if fn():
            return True
        time.sleep(0.1)
    return False


def test_meta_rules():
    """Regulile din meta_leads.py: criptarea, câmpurile, potrivirea cu o fișă deschisă, jurnalul."""
    sys.path[:0] = [os.path.join(ROOT, "app"), os.path.join(ROOT, "cloud")]
    import meta_leads as ml
    box = ml.seal("k" * 40, "token-ă", "firma:1")
    check("token" not in box and box != ml.seal("k" * 40, "token-ă", "firma:1") and ml.unseal("k" * 40, box, "firma:1") == "token-ă", "meta: tokenul se criptează și se citește înapoi")
    for what, key, b, aad in (("altă cheie", "x" * 40, box, "firma:1"), ("altă firmă", "k" * 40, box, "alta:1"), ("text umblat", "k" * 40, box[:-6] + "AAAAAA", "firma:1")):
        try:
            ml.unseal(key, b, aad)
            check(False, "meta: tokenul nu se deschide cu " + what)
        except ml.MetaError as e:
            check(e.kind == "token", "meta: tokenul nu se deschide cu " + what)
    check([ml.phone(x) for x in ("0722 111 222", "+40 722 111 222", "0040722111222", "+44 20 7946 0958", "abc")] == ["+40722111222"] * 3 + ["+442079460958", ""], "meta: telefoanele românești devin +40…")
    lead = lambda i, **f: {"id": str(i), "created_time": "2026-06-01T10:00:00+0000", "platform": "fb", "field_data": [{"name": k, "values": [v]} for k, v in f.items()]}
    en = ml.entry(lead(1, first_name="Ana", last_name="Pop", email="ANA@x.ro", oras_preferat="Iași", job_title="Director"), {}, 1, 0)["deal"]
    check(en["contact"] == "Ana Pop" and en["company"] == "Ana Pop" and en["email"] == "ana@x.ro" and "Oras preferat: Iași" in en["notes"] and "Funcție: Director" in en["notes"], "meta: numele se compune, întrebările proprii merg în Note")
    check(ml.entry(lead(2), {}, 1, 0)["deal"]["company"] == "Lead din Meta", "meta: un formular gol face totuși o fișă")
    d = {"deals": [{"id": "x", "company": "Firma", "email": "ana@x.ro", "stage": "oferta", "notes": "ale mele", "timeline": []}, {"id": "y", "company": "Veche", "phone": "0722111222", "stage": "pierdut"}]}
    log = {"n": 2, "cut": 0, "items": [ml.entry(lead(1, email="ana@x.ro", phone_number="0733", buget="mic"), {}, 1, 0), ml.entry(lead(2, phone_number="0722111222"), {}, 2, 0)]}
    check(ml.merge(d, log) and not ml.merge(d, log) and len(d["deals"]) == 3, "meta: un client pierdut care revine primește fișă nouă, unul în lucru nu")
    x = next(x for x in d["deals"] if x["id"] == "x")
    check(x["notes"].startswith("ale mele\n\n") and "mic" in x["notes"] and x["stage"] == "oferta" and x["meta"]["again"] and len(x["timeline"]) == 1, "meta: răspunsurile noi se adaugă la fișa existentă, fără să schimbe etapa")
    import allboard_server as core
    import client_portal as cp
    x["notes"], acc = "notă internă", {"id": "c1", "login": "ana@x.ro", "name": "Ana", "auth": "x", "dealIds": ["x"]}
    d.update(app="cadru", studio={}, team=[{"id": "p1", "name": "Dan", "payType": "proiect"}], clientAccounts=[acc], cportal={}, events=[], retainers=[],
             projects=[{"id": "pr", "name": "Film", "dealId": "x", "team": ["p1"], "phase": "montaj", "deliverables": [], "rev": {"used": 0, "max": 2}}])
    views = json.dumps([core.portal_view(d, "p1"), cp.client_view(d, acc)], ensure_ascii=False)
    check("Film" in views and not re.search(r"meta|Meta Lead|notă internă", views), "meta: nimic despre reclame în portalul echipei sau al clienților")
    ml.trim(log, 31 * 86400)
    check(log["items"] == [] and log["cut"] == 2 and ml.too_old({"metaN": 1}, log) and not ml.too_old({"metaN": 2}, log), "meta: jurnalul se curăță după 30 de zile, iar o copie mai veche e recunoscută")


def test_meta(tmp):
    db_path = os.path.join(tmp, "meta.db")
    fm, login = FakeMeta(), {"email": "ana@alfa.ro", "parola": "parola-lunga-alfa"}
    logs = ""
    # fără chei: funcția nu există și nu strică nimic
    srv = start(db_path)
    try:
        a = Client()
        a.req("/api/configurare", "POST", {"firma": "Alfa", "slug": "alfa", "nume": "Ana", **login})
        check(a.req("/api/ping")[1]["meta"] is False and a.req("/api/meta")[0] == 404 and a.req("/api/meta", "POST", {"action": "start"})[0] == 404
              and a.req("/integrations/meta/webhook")[0] == 404 and fm.hook({"object": "page"}) == 404, "meta: fără chei, funcția e oprită")
    finally:
        logs += stop(srv)
    add_tenant(db_path, "beta", "bob@beta.ro", "parola-lunga-beta")
    srv = start(db_path, setup=False, extra=dict(fm.env(ALLBOARD_PLATFORM_ADMINS="ana@alfa.ro"), ALLBOARD_META_OPEN=""))
    try:
        a, b = Client(), Client()
        a.req("/api/intra", "POST", login)
        b.req("/api/intra", "POST", {"email": "bob@beta.ro", "parola": "parola-lunga-beta"})
        check(a.req("/api/ping")[1]["meta"] is True and b.req("/api/ping")[1]["meta"] is False and b.req("/api/meta")[0] == 404 and b.req("/api/meta", "POST", {"action": "start"})[0] == 404,
              "meta: până la aprobare, o vede doar adminul platformei")
    finally:
        logs += stop(srv)

    mail = FakeMail()
    env = fm.env(ALLBOARD_PLATFORM_ADMINS="ana@alfa.ro", ALLBOARD_MAIL_FROM="expeditor@test.ro", ALLBOARD_MAIL_URL=mail.url, ALLBOARD_MAIL_KEY="cheie", ALLBOARD_PUBLIC_URL=BASE)
    srv = start(db_path, setup=False, extra=env)
    try:
        a, b, anon = Client(), Client(), Client()
        a.req("/api/intra", "POST", login)
        b.req("/api/intra", "POST", {"email": "bob@beta.ro", "parola": "parola-lunga-beta"})
        base = {"app": "cadru", "studio": {"nume": "X"}, "deals": [], "projects": [], "events": [], "team": [], "metaN": 0}
        for c in (a, b):
            c.req("/api/data", "PUT", base)
        deals = lambda c: c.req("/api/data")[1]["deals"]
        page = lambda c, i=0: c.req("/api/meta")[1]["pages"][i]
        post = lambda c, **k: c.req("/api/meta", "POST", k)

        q = "/integrations/meta/webhook?hub.mode=subscribe&hub.challenge=12345&hub.verify_token="
        check(anon.req(q + fm.VERIFY, app=False)[:2] == (200, 12345) and anon.req(q + "gresit", app=False)[0] == 403, "meta: adresa webhook-ului se verifică doar cu cuvântul corect")
        check(anon.req("/api/meta")[0] == 401 and a.req("/api/meta", "POST", {"action": "start"}, app=False)[0] == 403, "meta: setările cer login și antetul aplicației")

        def connect(c, code, pid, st=None):
            url = post(c, action="start")[1]["url"]
            state = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["state"][0]
            loc = c.req(f"/integrations/meta/intoarcere?code={code}&state={state}", app=False)[2]["Location"]
            return loc, state, (post(c, action="conecteaza", page=pid) if pid else None)
        url = post(a, action="start")[1]["url"]
        qs = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        check(qs["redirect_uri"] == [BASE + "/integrations/meta/intoarcere"] and "leads_retrieval" in qs["scope"][0] and "pages_manage_metadata" in qs["scope"][0] and fm.SECRET not in url, "meta: conectarea pleacă spre Facebook cu permisiunile potrivite")
        back = lambda c, st, extra="&code=cod-alfa": c.req(f"/integrations/meta/intoarcere?state={st}{extra}", app=False)[2]["Location"]
        check(back(b, qs["state"][0]) == "/?meta=expirat" and back(anon, qs["state"][0]) == "/intra", "meta: întoarcerea de la Facebook merge doar în sesiunea care a pornit-o")
        check(back(a, qs["state"][0], "&error=access_denied") == "/?meta=refuzat" and back(a, qs["state"][0]) == "/?meta=expirat", "meta: refuzul e tratat, iar linkul de întoarcere merge o singură dată")
        check(connect(a, "cod-gresit", None)[0] == "/?meta=eroare" and connect(a, "cod-gol", None)[0] == "/?meta=fara-pagini", "meta: codul greșit sau lipsa paginilor dau un mesaj")
        check(post(a, action="conecteaza", page="101")[0] == 410, "meta: nu se poate conecta o pagină pe care Facebook nu a dat-o")
        fm.lead("999", email="vechi@x.ro", ago=5 * 86400)
        loc, _, r = connect(a, "cod-alfa", "101")
        check(loc == "/?meta=alege" and r[0] == 200 and r[1]["pages"][0]["on"] and r[1]["pages"][0]["all"] and "101" in fm.subs, "meta: pagina se conectează și se abonează la lead-uri")
        _, _, r = connect(b, "cod-beta", "101")
        check(r[0] == 409 and b.req("/api/meta")[1]["pages"] == [] and [p["taken"] for p in b.req("/api/meta")[1]["pick"]] == [False, True], "meta: o pagină aparține unei singure firme")
        check(post(b, action="conecteaza", page="202")[0] == 200, "meta: a doua firmă își conectează pagina ei")
        check(all(post(b, action=x, page="101")[0] == 404 for x in ("deconecteaza", "formulare", "sincronizeaza")) and post(b, action="alege", page="101", all=True, forms=[])[0] == 404, "meta: o firmă nu umblă la pagina alteia")

        # lead-ul ajunge, o singură dată, la firma lui
        ev = fm.lead("1001", full_name="Ioana Rus", email="Ioana@X.ro", phone_number="+40722111222", **{"buget?": "sub_5000"})
        ver = a.req("/api/data")[2]["X-Versiune"]
        check(fm.hook(ev, secret="alt-secret") == 401 and fm.hook(ev, secret=fm.SECRET + "x") == 401 and anon.req("/integrations/meta/webhook", "POST", ev, app=False)[0] == 401, "meta: un anunț cu semnătură greșită sau fără e refuzat")
        time.sleep(0.6)
        check(deals(a) == [], "meta: anunțul refuzat nu lasă nimic în CRM")
        check([fm.hook(ev) for _ in range(3)] == [200] * 3 and until(lambda: deals(a)), "meta: lead-ul intră în CRM")
        time.sleep(0.5)
        fm.hook(ev)
        time.sleep(0.5)
        da = deals(a)
        d = da[0]
        check(len(da) == 1 and deals(b) == [], "meta: anunțul repetat nu dublează fișa, iar cealaltă firmă nu vede nimic")
        check(d["company"] == "Ioana Rus" and d["email"] == "ioana@x.ro" and d["phone"] == "+40722111222" and d["source"] == "Meta Lead Ads" and d["stage"] == "lead" and "Ce buget ai? Sub 5.000 lei" in d["notes"]
              and d["meta"]["formName"] == "Ofertă nuntă" and d["meta"]["platform"] == "Instagram" and d["meta"]["adName"] == "Reclama de vară" and d["meta"]["seen"] is False, "meta: fișa are contactul, sursa și răspunsurile din formular")
        check(a.req("/api/data")[2]["X-Versiune"] == ver, "meta: un lead nou nu dă conflict adminului")
        code, _, h = a.req("/api/data", "PUT", dict(base, deals=[{"id": "m1", "company": "Scris de mine", "stage": "lead"}]), {"X-Versiune": ver})
        check(code == 200 and {x["id"] for x in deals(a)} == {"m1", "ml1001"}, "meta: salvarea dintr-un tab vechi nu pierde lead-ul și nici munca adminului")
        j = a.req("/api/meta/leaduri?dupa=0")[1]
        check([x["id"] for x in j["items"]] == ["1001"] and not j["vechi"] and a.req("/api/meta/leaduri?dupa=1")[1]["items"] == [] and b.req("/api/meta/leaduri?dupa=0")[1]["items"] == [], "meta: aplicația deschisă află doar ce e nou, doar pentru firma ei")
        cur, _, h = a.req("/api/data")[1], 0, a.req("/api/data")[2]
        cur["deals"] = [x for x in cur["deals"] if x["id"] != "ml1001"]
        a.req("/api/data", "PUT", cur, {"X-Versiune": h["X-Versiune"]})
        fm.hook(ev)
        post(a, action="sincronizeaza", page="101", days=30)
        check({x["id"] for x in deals(a)} == {"m1", "ml999"}, "meta: un client șters nu revine, iar importul aduce lead-urile mai vechi")
        check(next(x for x in deals(a) if x["id"] == "ml999")["meta"]["seen"] is True, "meta: lead-urile aduse la import nu se anunță ca noi")

        # un fișier importat cu un număr prea mare nu oprește lead-urile următoare
        _, cur, h = a.req("/api/data")
        a.req("/api/data", "PUT", dict(cur, metaN=5000), {"X-Versiune": h["X-Versiune"], "X-Import": "1"})
        fm.hook(fm.lead("1002", full_name="După import"))
        check(until(lambda: any(x["id"] == "ml1002" for x in deals(a))), "meta: după un import de date, lead-urile intră în continuare")

        # Facebook nu răspunde: se reîncearcă
        fm.broken["1003"] = 2
        fm.hook(fm.lead("1003", full_name="Cu întârziere"))
        until(lambda: sum(1 for m, p, _ in fm.calls if p == "1003") >= 2)
        check(page(a)["wait"] == 1 and not any(x["id"] == "ml1003" for x in deals(a)), "meta: dacă Facebook dă eroare, lead-ul rămâne la rând")
        fm.broken.clear()
        check(until(lambda: any(x["id"] == "ml1003" for x in deals(a))) and page(a)["wait"] == 0, "meta: la următoarea încercare, lead-ul intră")
        # anunțul nu a ajuns deloc: îl găsește verificarea
        fm.lead("1004", full_name="Fără anunț")
        fm.lead("1005", full_name="Fără anunț 2")
        fm.lead("1006", full_name="Fără anunț 3")
        r = post(a, action="sincronizeaza", page="101")
        check(r[0] == 200 and r[1]["nou"] == 3 and {"ml1004", "ml1005", "ml1006"} <= {x["id"] for x in deals(a)}, "meta: verificarea aduce lead-urile pierdute, din toate paginile listei")

        # doar formularele alese
        r = post(a, action="formulare", page="101")
        check([(f["id"], f["name"]) for f in r[1]["formulare"]] == [("501", "Ofertă nuntă"), ("502", "Newsletter")], "meta: firma vede formularele paginii ei")
        check(post(a, action="alege", page="101", all=False, forms=[])[0] == 400 and post(a, action="alege", page="101", all=False, forms=["501"])[0] == 200, "meta: firma alege formularele")
        fm.hook(fm.lead("1007", form="502", full_name="Abonat newsletter"))
        fm.hook(fm.lead("1008", full_name="Din formularul ales"))
        check(until(lambda: any(x["id"] == "ml1008" for x in deals(a))) and not any(x["id"] == "ml1007" for x in deals(a)), "meta: formularele nealese nu intră în CRM")
        post(a, action="alege", page="101", all=True, forms=[])
        post(a, action="sincronizeaza", page="101", days=30)
        check(any(x["id"] == "ml1007" for x in deals(a)), "meta: un formular bifat mai târziu își poate aduce lead-urile")

        # acces retras, apoi reconectare
        tok = "TOKEN-PAGINA-101-9001"
        fm.revoked.add(tok)
        fm.hook(fm.lead("1009", full_name="Cât era deconectat"))
        check(until(lambda: not page(a)["on"]) and "Conectează din nou" in page(a)["err"] and page(a)["wait"] == 1 and a.req("/api/meta/leaduri?dupa=0")[1]["probleme"][0]["off"] is True, "meta: accesul retras se vede, iar lead-ul așteaptă")
        mail.wait(1)
        check(len(mail.got) == 1 and mail.got[0]["to"] == "ana@alfa.ro" and "Pagina Alfa" in mail.got[0]["text"], "meta: firma primește un singur email când se oprește pagina")
        fm.lead("1010", full_name="Fără anunț, deconectat")
        fm.revoked.clear()
        connect(a, "cod-alfa", "101")
        check(until(lambda: {"ml1009", "ml1010"} <= {x["id"] for x in deals(a)}) and page(a)["on"] and not page(a)["err"], "meta: după reconectare intră tot ce s-a strâns")

        con = sqlite3.connect(db_path)
        rows = " ".join(str(r) for t in ("meta_pages", "meta_pick", "meta_jobs", "docs", "backups", "audit", "sessions") for r in con.execute(f"SELECT * FROM {t}"))
        con.close()
        check("v1." in rows and "TOKEN" not in rows and fm.SECRET not in rows, "meta: în bază, tokenurile sunt criptate")

        # ștergerea cerută din Facebook
        for path in ("deauthorize", "stergere"):
            check(anon.req("/integrations/meta/" + path, "POST", fm.signed("9001", "rau"), app=False)[0] == 400 and page(a)["on"], f"meta: {path} cere semnătura Meta")
        code, j, _ = anon.req("/integrations/meta/stergere", "POST", fm.signed("9001"), app=False)
        check(code == 200 and j["confirmation_code"] in j["url"] and not page(a)["on"] and page(b)["on"] and anon.req(j["url"][len(BASE):], app=False)[0] == 200, "meta: ștergerea datelor oprește doar paginile acelui om și dă un cod")
        check(len(deals(a)) >= 8, "meta: clienții primiți rămân ai firmei")

        # pachetele: pe Start funcția se oprește, iar la revenire intră și ce a venit între timp
        def plan(p, status="beta", until=""):
            con = sqlite3.connect(db_path, timeout=10)
            con.execute("UPDATE accounts SET plan = ?, status = ?, until = ? WHERE tenant_id = (SELECT id FROM tenants WHERE slug = 'beta')", (p, status, until))
            con.commit()
            con.close()
        plan("start")
        n0 = len(deals(b))
        st = b.req("/api/meta")[1]
        check(st["inclus"] is False and len(st["pages"]) == 1 and b.req("/api/ping")[1]["meta"] is True, "meta: pe Start, secțiunea spune că funcția e în alte pachete")
        check(all(post(b, **k)[0] == 403 for k in ({"action": "start"}, {"action": "conecteaza", "page": "202"}, {"action": "formulare", "page": "202"},
                                                   {"action": "alege", "page": "202", "all": True, "forms": []}, {"action": "sincronizeaza", "page": "202"})), "meta: pe Start, serverul refuză tot în afară de deconectare")
        fm.hook(fm.lead("1990", form="601", full_name="Venit pe Start"))
        time.sleep(1)
        check(len(deals(b)) == n0 and page(b)["wait"] == 1, "meta: pe Start, lead-urile noi nu intră în CRM")
        for p, status, want in (("echipa", "platit", True), ("agentie", "platit", True), ("start", "platit", False), ("start", "beta", False)):
            plan(p, status, "2099-01-01")
            r = b.req("/api/meta")
            check((r[0] == 200 and r[1]["inclus"]) is want, f"meta: pachet {p}, stare {status}: {'inclus' if want else 'nu e inclus'}")
        r = a.req("/api/dashboard/conturi")[1]["rows"]
        bid = next(x["id"] for x in r if x["slug"] == "beta")
        check(a.req("/api/dashboard/cont", "POST", {"id": bid, "action": "plan", "plan": "echipa"})[0] == 200 and until(lambda: len(deals(b)) == n0 + 1)
              and deals(b)[0]["contact"] == "Venit pe Start", "meta: la trecerea pe Echipă intră imediat și lead-ul care aștepta")
        plan("start")

        # deconectare
        r = post(b, action="deconecteaza", page="202")
        check(r[0] == 200 and r[1]["pages"] == [] and "202" not in fm.subs, "meta: deconectarea oprește abonarea la Facebook")
        fm.hook(fm.lead("2001", form="601", full_name="După deconectare"))
        time.sleep(0.8)
        check(len(deals(b)) == n0 + 1, "meta: pagina se poate deconecta și pe Start, iar după aceea nu mai intră nimic")

        # tokenurile nu ies de pe server
        seen = json.dumps([c.req(p)[1] for c in (a, b) for p in ("/api/data", "/api/meta", "/api/ping", "/api/meta/leaduri?dupa=0")])
        check("TOKEN" not in seen and "9001" not in seen, "meta: niciun token în date sau în răspunsurile către browser")
        check(not fm.bad, "meta: toate cererile cu token au dovada appsecret_proof")
    finally:
        logs += stop(srv)
        mail.srv.shutdown()
    check(not any(x in logs for x in ("TOKEN", "SECRET-DIN-MESAJ", fm.SECRET, fm.KEY, fm.VERIFY, "ioana@x.ro", "cod-alfa")), "meta: jurnalul serverului nu are tokenuri, chei sau date de contact")


def test_platform_rules():
    """Regulile panoului: sume, prețuri, cifrele de la Financiar, când pleacă fiecare email automat."""
    sys.path[:0] = [os.path.join(ROOT, "app"), os.path.join(ROOT, "cloud")]
    import platform_rules as pr
    check([pr.money(x) for x in ("1.250,50", "1250.5", "1.250", "40", "0", "-3", "abc", "1,2,3", "99999999999")] == [125050, 125050, 125000, 4000, 0, None, None, None, None], "panou, reguli: sumele se citesc corect")
    check([pr.price("start", 9), pr.price("agentie", 25), pr.price("agentie", 27), pr.price("agentie", 27, 0), pr.price("echipa", 3, 1999)] == [1500, 4000, 4400, 0, 1999],
          "panou, reguli: la Agenție se adaugă 2 € de om peste 25, iar prețul stabilit de admin are întâietate")
    check(pr.people({"team": [{"auth": {}}, {"auth": {"v": "1"}}, {"name": "fără cont"}]}, 1) == 2, "panou, reguli: se numără doar oamenii cu cont")
    check(pr.to_eur(20350, "RON", 50875) == 4000 and pr.add_months(dt.date(2027, 1, 31), 1) == dt.date(2027, 2, 28), "panou, reguli: cursul și lunile scurte")

    today = dt.date(2026, 12, 17)
    acc = lambda i, plan, state, until="", **k: dict({"id": i, "name": i.upper(), "plan": plan, "state": state, "status": "platit" if state in ("platit", "expirat") else state, "until": until, "people": 1, "custom": -1}, **k)
    pay = lambda t, day, a, b, eur, status="platit": {"tenant": t, "day": day, "from": a, "to": b, "eur": eur, "status": status}
    accs = [acc("a", "echipa", "platit", "2026-12-31"), acc("b", "agentie", "platit", "2027-11-30", people=26), acc("c", "start", "expirat", "2026-12-10"), acc("d", "echipa", "beta"), acc("e", "agentie", "beta", custom=0), acc("f", "start", "asteapta")]
    pays = [pay("a", "2026-11-01", "2026-11-01", "2026-11-30", 2500), pay("a", "2026-12-03", "2026-12-03", "2026-12-31", 2500), pay("b", "2026-12-01", "2026-12-01", "2027-11-30", 50400),
            pay("c", "2026-11-11", "2026-11-11", "2026-12-10", 1500), pay("c", "2026-12-01", "2026-12-11", "2027-01-10", 1500, "anulat"), pay("g", "2026-08-01", "2026-08-01", "2026-08-31", 1500)]
    exps = [{"day": "2026-10-31", "eur": 500, "kind": "gazduire", "monthly": 1, "stop": ""}, {"day": "2026-12-05", "eur": 3000, "kind": "reclame", "monthly": 0, "stop": ""}, {"day": "2026-09-10", "eur": 100, "kind": "altele", "monthly": 1, "stop": "2026-10-10"}]
    f = pr.finance(accs, pays, exps, [dt.date(2026, 12, 6), dt.date(2026, 12, 7), dt.date(2026, 11, 2)], today)
    m = {x["month"]: x for x in f["months"]}
    check(f["mrr"] == 2500 + 4200 and f["active"] == 2 and len(f["months"]) == 12 and list(m)[-1] == "2026-12", "panou, financiar: venitul lunar din abonamentele active")
    check(m["2026-12"]["in"] == 52900 and m["2026-12"]["out"] == 3000 and m["2026-11"]["out"] == 500 and m["2026-10"]["out"] == 600 and m["2026-09"]["out"] == 100,
          f"panou, financiar: încasările fără cele anulate, cheltuielile lunare până la oprire ({m['2026-12']}, {m['2026-10']})")
    check((m["2026-11"]["new"], m["2026-12"]["new"], m["2026-12"]["lost"], m["2026-08"]["new"], m["2026-09"]["lost"]) == (2, 1, 0, 1, 1), "panou, financiar: firmele câștigate și pierdute; o plată întârziată cu câteva zile nu e o pierdere")
    check([(x["id"], x["days"], x["eur"]) for x in f["late"]] == [("c", 7, 1500)] and [(x["month"], x["eur"]) for x in f["due"]] == [("2027-01", 2500), ("2027-02", 2500), ("2027-03", 2500)],
          f"panou, financiar: ce întârzie și ce urmează ({f['due']})")
    check(f["beta"] == {"n": 1, "eur": 2500} and f["ads"] == {"eur": 3000, "leads": 3, "new": 3, "perLead": 1000, "perNew": 1000}, f"panou, financiar: potențialul din beta, costul pe lead și pe client ({f['ads']})")
    csv = pr.payments_csv([dict(pays[0], name='=HYPERLINK("x")', plan="echipa", amount=12700, currency="RON", method="transfer", invoice="AB 1", note="-x")])
    check(csv.startswith("\ufeff") and "127,00;RON;25,00;Transfer bancar;AB 1" in csv and "'=HYPERLINK" in csv and ";=" not in csv and "'-x" in csv, "panou, financiar: lista pentru contabil nu poate rula formule din numele firmei")

    D, now = 86400, 1_800_000_000
    lead = lambda ago, **k: dict({"id": "x", "at": now - ago, "got": now - ago, "last": now - ago, "email": "a@b.ro", "off": 0, "state": "nou"}, **k)
    kinds = lambda xs: [x[0] for x in xs]
    check([kinds(pr.lead_mails(lead(a), now)) for a in (60, 2.5 * D, 3 * D, 6 * D, 7 * D, 30 * D)] == [["eu_lead", "lead_multumim"], [], ["lead_3"], [], ["lead_7"], []], "panou, emailuri: lead-ul primește mulțumirea, apoi după 3 și 7 zile")
    check(all(kinds(pr.lead_mails(lead(3 * D, **k), now)) == [] for k in ({"state": "cont"}, {"state": "pierdut"}, {"off": 1}, {"email": ""})), "panou, emailuri: cine are cont, e pierdut sau s-a dezabonat nu mai primește")
    firm = lambda **k: dict({"id": "t", "created": 1, "activated": 0, "ok": True, "state": "beta", "until": ""}, **k)
    fm = lambda used=False, **k: kinds(pr.firm_mails(firm(**k), now, today, lambda d: 0, lambda: used))
    check(fm(created=now - 60, ok=False, state="asteapta") == ["eu_cont", "cont_primit"] and fm(created=now - 60, activated=now - 60) == ["eu_cont"] and fm(activated=now - 60) == ["cont_activ"], "panou, emailuri: la înscriere și la activare; invitatul nu primește „cererea ta”")
    check(fm(activated=now - 3 * D) == ["cont_nefolosit"] and fm(used=True, activated=now - 3 * D) == [], "panou, emailuri: ajutorul de pornire pleacă doar dacă firma n-a pus nimic")
    day = lambda n: (today + dt.timedelta(days=n)).isoformat()
    check([fm(until=day(n)) for n in (8, 7, 2, 1, 0)] == [[], ["expira_7"], ["expira_7"], ["expira_1"], ["expira_1"]] and [fm(until=day(n), ok=False, state="expirat") for n in (-1, -4)] == [["expirat"], []]
          and fm(until=day(-1), ok=False, state="suspendat") == [], "panou, emailuri: înainte și după expirare, nu și la suspendare")
    check("{gresit}" in pr.check_text("cont_activ", "S", "Text {gresit}") and not pr.check_text("cont_activ", "S {firma}", "T") and all(not pr.check_text(k, v["subject"], v["text"]) for k, v in pr.MAILS.items() if v["who"] != "eu"), "panou, emailuri: un cuvânt între acolade greșit e refuzat")
    msg = pr.compose("cont_activ", "Salut {firma}", "<b>{firma}</b>", "Ana <i>", {"firma": "Eco {pachet}\r\nBcc: x <u>"}, "https://x.ro/")
    check("<u>" not in msg["html"] and "<b>E" not in msg["html"] and "\n" not in msg["subject"] and "\r" not in msg["subject"] and "{pachet}" in msg["subject"], "panou, emailuri: numele firmei nu poate strecura HTML sau antete")


def test_platform(tmp):
    """Panoul platformei: lead-urile Allboard, emailurile automate și banii, doar pentru adminul platformei."""
    db_path, fm, box = os.path.join(tmp, "platforma.db"), FakeMeta(), FakeMail()
    stop(start(db_path, setup=False))
    add_tenant(db_path, "alfa", "ana@alfa.ro", "parola-lunga-alfa")
    add_tenant(db_path, "beta", "bob@beta.ro", "parola-lunga-beta")
    env = fm.env(ALLBOARD_PLATFORM_ADMINS="ana@alfa.ro", ALLBOARD_MAIL_FROM="expeditor@test.ro", ALLBOARD_MAIL_URL=box.url, ALLBOARD_MAIL_KEY="cheie", ALLBOARD_PUBLIC_URL=BASE,
                 ALLBOARD_MAIL_TICK="0.2", ALLBOARD_PLAT_GAP="0")
    con = sqlite3.connect(db_path, timeout=10)

    def sql(q, *p):
        con.execute(q, p)
        con.commit()
    today, day = dt.date.today(), lambda n: (dt.date.today() + dt.timedelta(days=n)).isoformat()
    srv, logs = start(db_path, setup=False, extra=env), ""
    try:
        a, b, anon = Client(), Client(), Client()
        a.req("/api/intra", "POST", {"email": "ana@alfa.ro", "parola": "parola-lunga-alfa"})
        b.req("/api/intra", "POST", {"email": "bob@beta.ro", "parola": "parola-lunga-beta"})
        gets = [f"/api/dashboard/{x}" for x in ("conturi", "leaduri", "emailuri", "financiar", "plati.csv")]
        posts = [f"/api/dashboard/{x}" for x in ("cont", "invitatie", "lead", "meta", "email", "plata", "cheltuiala")]
        check(all(c.req(p)[0] == 404 for c in (b, anon) for p in gets) and all(c.req(p, "POST", {"action": "x"})[0] == 404 for c in (b, anon) for p in posts), "panou: o firmă sau un străin nu vede nimic din secțiunile noi")
        check(all(a.req(p, app=False)[0] == 403 for p in gets) and all(a.req(p, "POST", {}, app=False)[0] == 403 for p in posts) and all(a.req(p)[0] == 200 for p in gets), "panou: rutele cer antetul aplicației")
        h = a.req("/dashboard", app=False)[2]
        check("script-src 'sha256-" in h["Content-Security-Policy"] and "frame-ancestors 'none'" in h["Content-Security-Policy"], "panou: pagina rulează doar scriptul ei")
        post = lambda path, /, **k: a.req("/api/dashboard/" + path, "POST", k)
        leads = lambda: a.req("/api/dashboard/leaduri")[1]["leads"]
        one = lambda email: next((x for x in leads() if x["email"] == email), {})

        # ---- pagina Allboard și lead-urile ei
        def connect(code, pid):
            st = urllib.parse.parse_qs(urllib.parse.urlsplit(post("meta", action="start")[1]["url"]).query)["state"][0]
            loc = lambda c: c.req(f"/integrations/meta/intoarcere?code={code}&state={st}", app=False)[2]["Location"]
            other = loc(b)
            return other, loc(a), post("meta", action="conecteaza", page=pid)
        other, loc, r = connect("cod-allboard", "303")
        check(other == "/?meta=expirat" and loc == "/dashboard?meta=alege" and r[0] == 200 and r[1]["pages"][0]["on"] and r[1]["pick"] == [] and "303" in fm.subs, "panou, lead-uri: pagina Allboard se conectează din dashboard")
        check(a.req("/api/meta")[1]["pages"] == [] and a.req("/api/meta", "POST", {"action": "deconecteaza", "page": "303"})[0] == 404 and len(a.req("/api/dashboard/conturi")[1]["rows"]) == 2, "panou, lead-uri: pagina Allboard nu e a niciunei firme, iar lista de firme nu se schimbă")
        st = urllib.parse.parse_qs(urllib.parse.urlsplit(a.req("/api/meta", "POST", {"action": "start"})[1]["url"]).query)["state"][0]
        a.req(f"/integrations/meta/intoarcere?code=cod-allboard&state={st}", app=False)
        check(a.req("/api/meta", "POST", {"action": "conecteaza", "page": "303"})[0] == 409, "panou, lead-uri: o firmă nu poate lua pagina Allboard")
        for n, fr in ((1, "alfa"), (2, "beta")):
            (a if n == 1 else b).req("/api/data", "PUT", {"app": "cadru", "studio": {}, "deals": [], "projects": [], "events": [], "team": [{"id": "p", "auth": {"v": "1"}}] * n, "metaN": 0})
        fm.hook(fm.lead("7001", form="701", full_name="Ioana <b>Rus", email="Ioana@X.ro", phone_number="0722111222", company_name="Rus Film", city="Iași", **{"buget?": "sub_5000"}))
        check(until(leads), "panou, lead-uri: lead-ul din reclama Allboard ajunge în dashboard")
        x = leads()[0]
        check(x["name"] == "Ioana <b>Rus" and x["company"] == "Rus Film" and x["phone"] == "+40722111222" and x["state"] == "nou" and "Sub 5.000 lei" in x["answers"] and x["src"]["form"] == "Cerere Allboard" and x["src"]["platform"] == "Instagram",
              "panou, lead-uri: are contactul, răspunsurile și reclama")
        check(a.req("/api/data")[1]["deals"] == [] and b.req("/api/data")[1]["deals"] == [] and a.req("/api/dashboard/conturi")[1]["newLeads"] == 1, "panou, lead-uri: nu intră în CRM-ul niciunei firme")
        fm.hook(fm.lead("7002", form="701", email="ioana@x.ro", phone_number="0733", mesaj="Revin"))
        fm.hook(fm.lead("7003", form="701", full_name="Bob", email="bob@beta.ro"))
        check(until(lambda: len(leads()) == 2 and "Revin" in one("ioana@x.ro")["answers"]) and "Sub 5.000" in one("ioana@x.ro")["answers"] and one("bob@beta.ro")["state"] == "cont", "panou, lead-uri: al doilea formular se adaugă la același om, iar cine are cont e recunoscut")
        lid = one("ioana@x.ro")["id"]
        check([post("lead", id=lid, action=k, **v)[0] for k, v in (("stare", {"state": "inventat"}), ("altceva", {}), ("stare", {"state": "pierdut"}), ("nota", {"note": "Sun luni"}))] == [400, 400, 200, 200]
              and post("lead", id="nu", action="nota")[0] == 404 and one("ioana@x.ro")["state"] == "pierdut" and one("ioana@x.ro")["note"] == "Sun luni", "panou, lead-uri: starea și nota se schimbă")
        fm.hook(fm.lead("7004", form="701", email="ioana@x.ro"))
        check(until(lambda: one("ioana@x.ro")["state"] == "nou"), "panou, lead-uri: un lead pierdut care revine e din nou „Nou”")
        check(not box.got, "panou, emailuri: cât sunt oprite, nu pleacă nimic")

        # ---- emailurile automate
        rules = lambda: {r["key"]: r for r in a.req("/api/dashboard/emailuri")[1]["rules"]}
        check(not any(r["on"] for r in rules().values()) and a.req("/api/dashboard/emailuri")[1]["to"] == "ana@alfa.ro", "panou, emailuri: toate sunt oprite la început")
        for k in rules():
            post("email", action="porneste", rule=k)
        time.sleep(1)
        check(all(r["on"] for r in rules().values()) and not box.got, "panou, emailuri: pornirea nu trimite nimic către cei vechi")
        time.sleep(1)
        fm.hook(fm.lead("7005", form="701", full_name="Dan Pop", email="dan@nou.ro"))
        check(box.wait(2) == 2, f"panou, emailuri: la un lead nou pleacă mulțumirea și anunțul ({len(box.got)})")
        m = {x["to"]: x for x in box.got}
        check(set(m) == {"dan@nou.ro", "ana@alfa.ro"} and "Bună, Dan!" in m["dan@nou.ro"]["text"] and f"{BASE}/inregistrare?mod=beta" in m["dan@nou.ro"]["text"] and "/email/stop?k=" in m["dan@nou.ro"]["html"] and "Dan Pop" in m["ana@alfa.ro"]["subject"],
              "panou, emailuri: fiecare are destinatarul și textul lui")
        time.sleep(0.8)
        check(len(box.got) == 2, "panou, emailuri: același email nu pleacă de două ori")
        # textul scris de admin
        check([post("email", action="salveaza", rule=r, subject=s, text=t)[0] for r, s, t in (("lead_3", "S", "Salut {nume}"), ("lead_3", "", "x"), ("eu_lead", "S", "T"), ("nu", "S", "T"))] == [400] * 4, "panou, emailuri: un text greșit nu se salvează")
        check(post("email", action="salveaza", rule="lead_3", subject="Subiectul meu", text="Textul meu <b>")[0] == 200 and rules()["lead_3"]["own"] and rules()["lead_3"]["on"], "panou, emailuri: textul se poate schimba")
        check("Studio Exemplu" in post("email", action="previzualizare", rule="cont_activ", subject="S", text="Firma {firma}")[1]["text"] and len(box.got) == 2, "panou, emailuri: previzualizarea nu trimite nimic")
        post("email", action="proba", rule="cont_activ", subject="S", text="Firma {firma}")
        check(box.got[-1]["to"] == "ana@alfa.ro" and box.got[-1]["subject"] == "Probă: S" and len(box.got) == 3, "panou, emailuri: proba ajunge doar la admin")
        # după 3 zile; apoi dezabonarea
        dan = one("dan@nou.ro")["id"]
        old = 1 + int(time.time()) - 3 * 86400
        cfg = json.loads(con.execute("SELECT body FROM docs WHERE tenant_id = 'platforma' AND name = 'emailuri'").fetchone()[0])
        for r in cfg["rules"].values():
            r["since"] = 1
        sql("UPDATE docs SET body = ? WHERE tenant_id = 'platforma' AND name = 'emailuri'", json.dumps(cfg))
        sql("UPDATE plat_leads SET at = 100, last_at = 100, got_at = 0 WHERE id <> ?", dan)
        sql("UPDATE tenants SET created = 1")
        n = len(box.got)
        sql("UPDATE plat_leads SET at = ? WHERE id = ?", old, dan)
        box.wait(n + 1)
        time.sleep(0.5)
        m = box.got[-1]
        check(len(box.got) == n + 1 and m["to"] == "dan@nou.ro" and m["subject"] == "Subiectul meu" and "Textul meu <b>" in m["text"] and "Textul meu <b>" not in m["html"], f"panou, emailuri: reamintirea de la 3 zile, cu textul schimbat ({len(box.got) - n})")
        key = re.search(r"/email/stop\?k=([\w-]+)", m["text"]).group(1)
        code = anon.req("/email/stop?k=" + key, app=False)[0]
        check(code == 200 and not one("dan@nou.ro")["off"], "panou, emailuri: deschiderea linkului de dezabonare doar întreabă")
        anon.req("/email/stop", "POST", f"k={key}".encode(), {"Content-Type": "application/x-www-form-urlencoded"}, app=False)
        check(one("dan@nou.ro")["off"] is True and anon.req("/email/stop?k=inventat", app=False)[0] == 200, "panou, emailuri: butonul oprește emailurile")
        sql("UPDATE plat_leads SET at = ? WHERE id = ?", old - 4 * 86400, dan)
        time.sleep(0.8)
        check(len(box.got) == n + 1, "panou, emailuri: după dezabonare nu mai pleacă nimic")
        # limita Gmail: se reîncearcă, fără să se piardă
        box.reply = {"ok": False, "error": "quota"}
        n = len(box.got)
        fm.hook(fm.lead("7006", form="701", full_name="Eva", email="eva@eco.ro"))
        box.wait(n + 1)
        time.sleep(0.6)
        st = dict(con.execute("SELECT rule, state FROM plat_mail WHERE ref = 'ml7006'").fetchall())
        check(set(st.values()) == {"nou"} and len(box.got) == n + 1, f"panou, emailuri: la limita zilei, emailul așteaptă ({st}, {len(box.got) - n})")
        box.reply = {"ok": True}
        sql("UPDATE plat_mail SET due = 1 WHERE state = 'nou'")
        check(until(lambda: {r[0] for r in con.execute("SELECT state FROM plat_mail WHERE ref = 'ml7006'")} == {"trimis"}), "panou, emailuri: apoi pleacă")
        # limita platformei: cel mult 40 pe zi
        for i in range(40):
            sql("INSERT INTO plat_mail (id, rule, ref, addr, state, due, at) VALUES (?, 'lead_7', 'x', ?, 'trimis', 0, ?)", f"plin{i}", f"p{i}@x.ro", int(time.time()))
        n = len(box.got)
        fm.hook(fm.lead("7007", form="701", full_name="Peste limită", email="limita@x.ro"))
        until(lambda: one("limita@x.ro"))
        time.sleep(0.8)
        check(len(box.got) == n, "panou, emailuri: cel mult 40 pe zi")
        sql("DELETE FROM plat_mail WHERE id LIKE 'plin%'")
        check(until(lambda: len(box.got) == n + 2), "panou, emailuri: când se eliberează locul, pleacă și restul")

        # ---- invitația din lead, contul și emailurile firmei
        eva = one("eva@eco.ro")["id"]
        j = post("invitatie", action="creeaza", plan="echipa", email="eva@eco.ro", firma="Eco", lead=eva)[1]
        check(one("eva@eco.ro")["state"] == "invitat", "panou, lead-uri: invitația trece lead-ul la „Invitat”")
        tok = j["invites"][0]["link"].split("invitatie=")[1]
        n = len(box.got)
        sql("UPDATE plat_leads SET at = ? WHERE id = ?", old, eva)
        box.wait(n + 1)
        check(tok in box.got[-1]["text"], "panou, emailuri: un lead invitat primește în reamintire linkul invitației")
        form = lambda slug, email, **k: dict({"pachet": "start", "mod": "beta", "firma": slug.title(), "slug": slug, "nume": "Om Nou", "email": email, "parola": "parola-lunga-firma", "acord": True, "website": ""}, **k)
        n = len(box.got)
        ev = Client()
        check(ev.req("/api/inregistrare", "POST", form("eco", "eva@eco.ro", invitatie=tok))[0] == 200 and one("eva@eco.ro")["state"] == "cont" and one("eva@eco.ro")["cont"] == "Eco", "panou, lead-uri: când își face cont, lead-ul trece singur la „Cont creat”")
        box.wait(n + 1)
        time.sleep(0.6)
        check([x["to"] for x in box.got[n:]] == ["ana@alfa.ro"], "panou, emailuri: un cont făcut cu invitație anunță doar adminul")
        n = len(box.got)
        g = Client()
        g.req("/api/inregistrare", "POST", form("gama", "gelu@gama.ro"), {"X-Real-IP": "10.1.1.1"})
        box.wait(n + 2)
        check({x["to"]: x["subject"] for x in box.got[n:]} == {"gelu@gama.ro": "Am primit cererea ta pentru Allboard", "ana@alfa.ro": "Firmă nouă: Gama"}, "panou, emailuri: la înscriere, firma și adminul primesc câte un email")
        gid = next(r["id"] for r in a.req("/api/dashboard/conturi")[1]["rows"] if r["slug"] == "gama")
        n = len(box.got)
        sql("UPDATE tenants SET created = created - 60 WHERE id = ?", gid)  # în viață, aprobarea nu vine în aceeași secundă cu înscrierea
        post("cont", id=gid, action="beta")
        box.wait(n + 1)
        check(box.got[-1]["to"] == "gelu@gama.ro" and "Gama" in box.got[-1]["text"] and "activ" in box.got[-1]["subject"], "panou, emailuri: la activare, firma află")
        n = len(box.got)
        post("cont", id=gid, action="beta", until=day(5))
        box.wait(n + 1)
        check(day(5).split("-")[2] + "." in box.got[-1]["subject"] and len(box.got) == n + 1, "panou, emailuri: înainte să expire accesul, cu data")
        sql("UPDATE accounts SET until = ? WHERE tenant_id = ?", day(-1), gid)
        check(until(lambda: "s-a încheiat" in box.got[-1]["subject"]), "panou, emailuri: după expirare")

        # ---- banii
        pay = lambda **k: post("plata", **dict({"action": "adauga", "firm": gid, "amount": "203,50", "currency": "RON", "rate": "5,0875", "day": day(0), "from": day(0), "to": day(29), "method": "transfer", "invoice": "AB 12"}, **k))
        bad = [pay(**k)[0] for k in ({"amount": "x"}, {"rate": ""}, {"currency": "GBP"}, {"day": day(1)}, {"from": day(5), "to": day(1)}, {"method": "aur"}, {"to": "maine"}, {"firm": "nu"}, {"firm": "platforma"}, {"action": "altceva"})]
        check(bad == [400] * 7 + [404, 404, 400], f"panou, plăți: datele greșite sunt refuzate ({bad})")
        r = pay()
        check(r[0] == 200 and r[1]["row"]["state"] == "platit" and r[1]["row"]["until"] == day(29) and g.req("/api/ping")[0] == 200, "panou, plăți: plata dă acces până la sfârșitul perioadei")
        check(pay()[0] == 409, "panou, plăți: aceeași perioadă nu se notează de două ori")
        money = lambda: a.req("/api/dashboard/financiar")[1]
        f = money()
        p = f["payments"][0]
        check(p["eur"] == 4000 and p["amount"] == 20350 and p["name"] == "Gama" and f["fin"]["mrr"] == 1500 and f["fin"]["months"][-1]["in"] == 4000 and f["rates"] == {"RON": 50875}, "panou, plăți: suma în euro, la cursul scris")
        check(pay(**{"from": "2020-01-01", "to": "2020-01-31", "day": "2020-01-01"})[1]["row"]["until"] == day(29), "panou, plăți: o plată veche nu schimbă accesul")
        check(post("plata", **dict({k: p[k] for k in ("id", "day", "from", "to", "method")}, action="modifica", amount="45", currency="EUR", invoice="AB 13"))[1]["payments"][0]["eur"] == 4500, "panou, plăți: o plată se poate corecta")
        raw = OPENER.open(urllib.request.Request(BASE + "/api/dashboard/plati.csv", headers={"X-Cadru": "1", "Cookie": "ab_a=" + a.cookies["ab_a"]})).read().decode("utf-8")
        check("AB 13" in raw and "Gama" in raw, "panou, plăți: lista pentru contabil")
        check(post("plata", action="anuleaza", id=p["id"])[1]["fin"]["months"][-1]["in"] == 0 and post("plata", action="anuleaza", id=p["id"])[0] == 404 and g.req("/api/ping")[0] == 200, "panou, plăți: anulată, nu se mai numără, iar accesul rămâne")
        check(post("cont", id=gid, action="pret", price="12,5")[1]["row"]["price"] == 1250 and money()["fin"]["mrr"] == 1250 and post("cont", id=gid, action="pret", price="x")[0] == 400 and post("cont", id=gid, action="pret", price="")[1]["row"]["price"] == 1500, "panou, plăți: prețul propriu al unei firme")
        row = next(r for r in a.req("/api/dashboard/conturi")[1]["rows"] if r["slug"] == "beta")
        check(row["people"] == 3 and row["maxPeople"] == 25, "panou, conturi: câți oameni au cont, din datele firmei")
        ex = lambda **k: post("cheltuiala", **dict({"action": "adauga", "day": day(0), "what": "Reclame", "kind": "reclame", "amount": "30", "currency": "EUR"}, **k))
        check([ex(**k)[0] for k in ({"day": day(1)}, {"what": ""}, {"kind": "x"}, {"amount": ""})] == [400] * 4, "panou, cheltuieli: datele greșite sunt refuzate")
        f = ex(monthly=True)[1]
        eid = f["expenses"][0]["id"]
        check(f["fin"]["months"][-1]["out"] == 3000 and f["fin"]["ads"]["perLead"] > 0, "panou, cheltuieli: intră în lună și în costul pe lead")
        check(ex(action="opreste", id=eid)[1]["expenses"][0]["stop"] == day(0) and ex(action="opreste", id=eid)[0] == 404 and ex(action="modifica", id=eid, amount="10")[1]["expenses"][0]["eur"] == 1000
              and ex(action="sterge", id=eid)[1]["expenses"] == [], "panou, cheltuieli: se opresc, se modifică, se șterg")

        # ---- plata anunțată de două ori (pregătirea pentru Stripe), direct prin funcția serverului
        out = subprocess.run([sys.executable, "-c", "import sys;sys.path.insert(0,sys.argv[1]);import allboard_cloud as cl\ncl.init_db('sqlite:///'+sys.argv[2])\n"
                              "p={'day':sys.argv[4],'amount':1500,'currency':'EUR','rate':10000,'eur':1500,'from':sys.argv[4],'to':'2098-01-01','method':'stripe','invoice':'','note':''}\n"
                              "with cl.db.tx() as c: print(bool(cl.payment_add(c,sys.argv[3],p,'stripe','in_1')),bool(cl.payment_add(c,sys.argv[3],p,'stripe','in_1')))",
                              os.path.join(ROOT, "cloud"), db_path, gid, day(0)], capture_output=True, text=True).stdout
        check(out.strip() == "True False", f"panou, plăți: o plată cu același număr Stripe se notează o singură dată ({out.strip()})")

        # ---- ștergerea și secretele
        check(post("lead", id=dan, action="sterge")[0] == 200 and not one("dan@nou.ro") and con.execute("SELECT COUNT(*) FROM plat_mail WHERE ref = ?", (dan,)).fetchone()[0] == 0, "panou, lead-uri: ștergerea ia și emailurile lui din listă")
        fm.hook(fm.lead("7005", form="701", full_name="Dan Pop", email="dan@nou.ro"))
        post("meta", action="sincronizeaza", page="303", days=30)
        check(not one("dan@nou.ro"), "panou, lead-uri: un lead șters nu revine")
        sql("UPDATE plat_leads SET last_at = 100 WHERE email = 'ioana@x.ro'")
        sql("UPDATE meta_pages SET next_sync = 1")
        check(until(lambda: not one("ioana@x.ro")) and one("eva@eco.ro"), "panou, lead-uri: după un an fără cont, lead-ul se șterge singur")
        seen = json.dumps([a.req(p)[1] for p in gets[:4]])
        tokens = [r[0] for r in con.execute("SELECT token FROM plat_leads")]
        check("TOKEN" not in seen and "9001" not in seen and "v1." not in seen and not any(t in seen for t in tokens), "panou: niciun token în răspunsuri")
        rows = " ".join(str(r) for t in ("meta_pages", "meta_pick", "audit") for r in con.execute(f"SELECT * FROM {t}"))
        check("TOKEN" not in rows and "dan@nou.ro" not in rows, "panou: tokenurile sunt criptate, iar jurnalul de acțiuni nu are contactele lead-urilor")
        # accesul retras de Facebook
        n = len(box.got)
        fm.revoked.add("TOKEN-PAGINA-303-9001")
        fm.hook(fm.lead("7010", form="701", full_name="Cât era oprită"))
        check(until(lambda: not a.req("/api/dashboard/leaduri")[1]["pages"][0]["on"]) and until(lambda: len(box.got) > n) and box.got[-1]["to"] == "ana@alfa.ro" and "/dashboard" in box.got[-1]["text"], "panou, lead-uri: dacă Facebook oprește pagina, adminul primește un email")
        fm.revoked.clear()
        connect("cod-allboard", "303")
        check(until(lambda: any(x["name"] == "Cât era oprită" for x in leads())), "panou, lead-uri: după reconectare intră și ce a venit între timp")
        check(post("meta", action="deconecteaza", page="303")[1]["pages"] == [] and "303" not in fm.subs and leads(), "panou, lead-uri: deconectarea păstrează lead-urile")
    finally:
        con.close()
        logs += stop(srv)
        box.srv.shutdown()
    check(not any(x in logs for x in ("TOKEN", "SECRET-DIN-MESAJ", fm.SECRET, "@x.ro", "@nou.ro", "@eco.ro", "@gama.ro", "Traceback", "Eroare")), "panou: jurnalul serverului nu are tokenuri, adrese sau erori")


def test_platform_browser(tmp):
    """Secțiunile noi în browser, pe telefon și pe desktop: conectare, lead, invitație, emailuri, plată, cheltuială, grafic."""
    db_path, fm, box, errs, shots = os.path.join(tmp, "platforma-browser.db"), FakeMeta(), FakeMail(), [], os.path.join(ROOT, "dist")
    os.makedirs(shots, exist_ok=True)
    stop(start(db_path, setup=False))
    for slug in ("allboard-hq", "lumina-film", "pulse-events"):
        add_tenant(db_path, slug, f"{slug}@test.ro", "parola-lunga-test")
    fm.code = "cod-allboard"
    srv = start(db_path, setup=False, extra=fm.env(ALLBOARD_PLATFORM_ADMINS="allboard-hq@test.ro", ALLBOARD_MAIL_FROM="expeditor@test.ro", ALLBOARD_MAIL_URL=box.url, ALLBOARD_MAIL_KEY="cheie", ALLBOARD_PUBLIC_URL=BASE))
    try:
        with sync_playwright() as pw:
            b = pw.chromium.launch()
            ctx = b.new_context(viewport={"width": 390, "height": 844})
            pg = ctx.new_page()
            pg.on("pageerror", lambda e: errs.append(str(e)))
            pg.on("console", lambda m: m.type == "error" and "Failed to load resource" not in m.text and errs.append(m.text))
            pg.on("dialog", lambda d: d.accept())
            fits = lambda: pg.evaluate("document.documentElement.scrollWidth<=innerWidth")
            shot = lambda name: pg.screenshot(path=os.path.join(shots, f"cloud-panou-{name}.png"), full_page=True)
            pg.goto(BASE + "/intra")
            pg.fill("#e", "allboard-hq@test.ro")
            pg.fill("#p", "parola-lunga-test")
            pg.click("#b")
            pg.wait_for_url(BASE + "/")
            pg.goto(BASE + "/dashboard#leaduri")
            pg.click("button[data-m=start]")
            pg.click("button[data-m=conecteaza][data-id='303']")
            pg.locator("#lm .b-on").wait_for()
            check("/dashboard#leaduri" in pg.url and fits(), "browser panou: pagina Allboard se conectează, pe telefon")
            fm.hook(fm.lead("8001", form="701", full_name="Ioana Rus <img src=x onerror=alert(1)>", email="ioana.rus.cu.o.adresa.foarte.lunga@studio-de-film-din-iasi.ro", phone_number="0722111222", company_name="Rus Film", city="Iași", **{"buget?": "sub_5000"}))
            fm.hook(fm.lead("8002", form="701", full_name="Dan Pop", email="dan@pop.ro"))

            def seen():
                pg.reload()
                pg.locator("#lk b").first.wait_for()
                return pg.locator("#ll .acc").count() == 2
            check(until(seen) and pg.inner_text("#nl") == "2" and pg.locator("#ll img").count() == 0 and fits(), "browser panou: lead-urile apar, cu numărul celor noi și cu textele curățate")
            shot("leaduri-telefon")
            c = pg.locator("#ll .acc", has_text="Dan Pop")
            c.locator("select").select_option("contactat")
            c.locator(".b-contactat").wait_for()
            check(pg.inner_text("#nl") == "1", "browser panou: starea se schimbă pe loc")
            c.locator("[data-l=invita]").click()
            pg.locator("#ie").wait_for()
            check(pg.input_value("#ie") == "dan@pop.ro" and pg.is_checked("#it"), "browser panou: „Invită în beta” completează invitația")
            pg.click("#ib")
            pg.locator(".ir", has_text="dan@pop.ro").wait_for()
            check(box.got[-1]["to"] == "dan@pop.ro", "browser panou: invitația pleacă pe email")
            # emailuri
            pg.click("#sec a[href='#emailuri']")
            r = pg.locator("[data-r=lead_multumim]").first
            r.locator("[data-e=porneste]").click()
            r.locator("[data-e=opreste]").wait_for()
            r.locator("summary").click()
            r.locator("[data-e=previzualizare]").click()
            r.locator(".mailprev").wait_for()
            check("Bună, Ana!" in r.locator(".mailprev").inner_text() and fits(), "browser panou: emailurile se pornesc și se văd înainte, fără scroll orizontal")
            r.locator("[name=t]").fill("Text {gresit}")
            r.locator("[data-e=salveaza]").click()
            pg.wait_for_timeout(300)
            check("gresit" in r.locator(".err").inner_text(), "browser panou: spune ce e greșit în text")
            shot("emailuri-telefon")
            # plată și cheltuială
            pg.click("#sec a[href='#conturi']")
            c = pg.locator("#list .acc", has_text="Lumina-Film")
            c.locator("[data-a=an]").click()
            check(c.locator("[name=amount]").input_value() == "480", "browser panou: plata pe 12 luni e de 12 ori prețul")
            c.locator(".pay .pri").click()
            c.locator(".b-platit").wait_for()
            pg.click("#sec a[href='#financiar']")
            pg.click("[data-c=adauga]")
            pg.fill("[name=what]", "Reclame Facebook")
            pg.fill("[name=amount]", "61,50")
            pg.click(".pay .pri")
            pg.locator(".ir", has_text="Reclame Facebook").wait_for()
            k = pg.inner_text("#s-financiar .kpis")
            check("480 €" in k and "418,50 €" in k and "30,75 €" in k and "40 €" in k and fits(), f"browser panou: venitul, profitul și costul pe lead, pe telefon ({k!r})")
            shot("financiar-telefon")
            pg.click("#s-financiar summary")
            check(fits(), "browser panou: tabelul pe luni nu lățește pagina")
            with pg.expect_download() as dl:
                pg.click("[data-p=csv]")
            check(dl.value.suggested_filename.startswith("plati-allboard-"), "browser panou: lista pentru contabil se descarcă")
            pg.set_viewport_size({"width": 1280, "height": 900})
            pg.locator(".col").last.hover()
            check("Încasat: 480 €" in pg.inner_text(".tip") and fits(), "browser panou: graficul arată cifrele lunii")
            for s in ("financiar", "leaduri", "emailuri", "conturi"):
                pg.click(f"#sec a[href='#{s}']")
                pg.wait_for_timeout(400)
                check(fits(), f"browser panou: {s} pe desktop")
                shot(s + "-desktop")
            b.close()
        check(not errs, f"browser panou: fără erori JavaScript ({errs[:3]})")
    finally:
        stop(srv)
        box.srv.shutdown()


def test_meta_browser(tmp):
    """Cap-coadă, în browser: conectare, alegerea formularelor, lead nou pe ecranul deschis, deconectare."""
    db_path, fm, errs, shots = os.path.join(tmp, "meta-browser.db"), FakeMeta(), [], os.path.join(ROOT, "dist")
    os.makedirs(shots, exist_ok=True)
    srv = start(db_path, extra=fm.env())
    try:
        login = {"email": "mia@meta.ro", "parola": "parola-lunga-meta"}
        Client().req("/api/configurare", "POST", {"firma": "Lumina Film", "slug": "lumina", "nume": "Mia Pop", **login})
        with sync_playwright() as pw:
            b = pw.chromium.launch()
            ctx = b.new_context(viewport={"width": 1280, "height": 900})
            pg = ctx.new_page()
            pg.on("pageerror", lambda e: errs.append(str(e)))
            pg.on("console", lambda m: m.type == "error" and "Failed to load" not in m.text and errs.append(m.text))
            pg.goto(BASE + "/intra")
            pg.fill("#e", login["email"])
            pg.fill("#p", login["parola"])
            pg.click("#b")
            pg.wait_for_selector("#app:not([hidden])")
            pg.wait_for_function("FS.status==='saved'")
            pg.evaluate("go('setari')")
            pg.click("[data-a=set-tab][data-tab=meta]")
            pg.click("[data-a=meta-start]")
            pg.wait_for_selector("[data-a=meta-connect]")
            check(pg.url == BASE + "/" and "Pagina Alfa" in pg.inner_text("#main"), "meta, browser: după Facebook, firma alege pagina")

            def fit(p, name):
                for light in (False, True):
                    aspect(p, light)
                    p.wait_for_timeout(150)
                    p.screenshot(path=os.path.join(shots, f"meta-{name}-{'luminos' if light else 'inchis'}.png"), full_page=True)
                check(p.evaluate("document.documentElement.scrollWidth<=window.innerWidth+1"), f"meta, browser: {name} fără scroll orizontal")
                aspect(p, False)
            fit(pg, "alege-desktop")
            pg.click("[data-a=meta-connect]")
            pg.wait_for_selector("[data-a=meta-forms]")
            fm.hook(fm.lead("3001", full_name="Ioana Rus cu un nume foarte lung de tot", email="ioana@x.ro", phone_number="0722111222", **{"buget?": "sub_5000", "link": "https://exemplu.ro/" + "a" * 90}))
            until(lambda: pg.evaluate("api('/api/meta/leaduri?dupa=0').then(j=>j.items.length)") == 1)
            ver = pg.evaluate("FS.ver")
            pg.evaluate("go('azi');metaPoll()")
            pg.wait_for_selector(".alert [data-a=deal]")
            check("Lead nou: Ioana Rus" in pg.inner_text("#main") and "Lead nou" in pg.inner_text("#toasts") and pg.evaluate("D.metaN") == 1, "meta, browser: lead-ul apare singur pe Azi")
            time.sleep(0.8)
            check(pg.evaluate("FS.ver") == ver, "meta, browser: primirea unui lead nu salvează nimic din browser")
            same = pg.evaluate("api('/api/data').then(d=>JSON.stringify(d.deals)===JSON.stringify(D.deals))")
            check(same, "meta, browser: fișa din aplicație e aceeași cu cea de pe server")
            pg.evaluate("go('crm')")
            check("Nou" in pg.inner_text("article.card"), "meta, browser: cardul are eticheta „Nou”")
            pg.click("article.card")
            pg.wait_for_selector(".drawer-b")
            t = pg.inner_text(".drawer-b")
            check("Ofertă nuntă" in t and "Sub 5.000 lei" in t and "Meta Lead Ads" in t and pg.evaluate("D.deals[0].meta.seen") is True, "meta, browser: fișa arată reclama și răspunsurile, iar lead-ul nu mai e nou")
            pg.wait_for_function("FS.status==='saved'")
            pg.evaluate("UI.modal=null;A['edit-deal']({id:'ml3001'})")
            pg.wait_for_selector("#f-source")
            check(pg.input_value("#f-source") == "Meta Lead Ads", "meta, browser: editarea fișei păstrează sursa")
            pg.click("[data-a=save-deal]")
            pg.wait_for_function("FS.status==='saved'")
            # același om completează din nou: aplicația și serverul fac același lucru
            fm.hook(fm.lead("3002", full_name="Ioana Rus", email="ioana@x.ro", oras="Iași"))
            until(lambda: pg.evaluate("api('/api/meta/leaduri?dupa=1').then(j=>j.items.length)") == 1)
            pg.evaluate("UI.drawer=null;render();metaPoll()")
            pg.wait_for_function("D.metaN===2")
            check(pg.evaluate("D.deals.length===1&&D.deals[0].meta.again") and pg.evaluate("api('/api/data').then(d=>JSON.stringify(d.deals)===JSON.stringify(D.deals))"), "meta, browser: același om nu primește a doua fișă, la fel ca pe server")

            for i in range(4):
                fm.hook(fm.lead(str(3100 + i), full_name=f"Persoana {i}"))
            until(lambda: pg.evaluate("api('/api/meta/leaduri?dupa=2').then(j=>j.items.length)") == 4)
            m = b.new_context(viewport={"width": 390, "height": 844}, storage_state=ctx.storage_state())
            mp = m.new_page()
            mp.on("pageerror", lambda e: errs.append(str(e)))
            mp.goto(BASE + "/?meta=setari")
            mp.wait_for_selector("[data-a=meta-forms]")
            check(mp.url == BASE + "/", "meta, browser: linkul din email deschide direct setările")
            fit(mp, "setari-telefon")
            mp.click("[data-a=meta-forms]")
            mp.wait_for_selector("#meta-all")
            mp.uncheck("#meta-all")
            mp.check("#meta-f-501")
            fit(mp, "formulare-telefon")
            mp.click("[data-a=meta-forms-save]")
            mp.wait_for_selector("[data-a=meta-sync]")
            check("1 formular ales" in mp.inner_text("#main"), "meta, browser: formularele alese se salvează")
            mp.click("[data-a=meta-sync]")
            mp.wait_for_function("document.querySelector('#toasts').innerText.includes('Nu lipsea')")
            mp.evaluate("go('azi')")
            check("5 lead-uri noi din reclame" in mp.inner_text("#main"), "meta, browser: multe lead-uri noi se adună într-o singură notificare")
            mp.evaluate("document.querySelector('#toasts').innerHTML=''")
            fit(mp, "azi-telefon")
            mp.evaluate("go('crm')")
            fit(mp, "clienti-telefon")
            mp.evaluate("A.deal({id:'ml3001'})")
            mp.wait_for_selector(".drawer-b")
            mp.wait_for_timeout(400)
            fit(mp, "fisa-telefon")
            check(mp.evaluate("(()=>{const e=document.querySelector('.drawer-b');return e.scrollWidth<=e.clientWidth+1})()"), "meta, browser: fișa încape pe telefon, și cu un răspuns lung")
            mp.evaluate("UI.drawer=null;render()")
            fm.revoked.add("TOKEN-PAGINA-101-9001")
            fm.hook(fm.lead("3200", full_name="Oprit"))
            until(lambda: mp.evaluate("api('/api/meta/leaduri?dupa=99').then(j=>j.probleme.length)") == 1)
            mp.evaluate("go('azi');metaPoll()")
            mp.wait_for_selector(".alert.crit [data-a=meta-set]")
            mp.click(".alert.crit [data-a=meta-set]")
            mp.wait_for_function("document.querySelector('#main').innerText.includes('Reconectează Facebook')")
            check("1 lead așteaptă reconectarea" in mp.inner_text("#main"), "meta, browser: pagina oprită se vede pe Azi și în Setări")
            fit(mp, "oprit-telefon")

            def plan(v):
                con = sqlite3.connect(db_path, timeout=10)
                con.execute("UPDATE accounts SET plan = ?", (v,))
                con.commit()
                con.close()
                mp.evaluate("metaLoad()")
            plan("start")
            mp.wait_for_function("document.querySelector('#main').innerText.includes('pachetele Echipă și Agenție')")
            check(mp.locator("[data-a=meta-start]").count() == 0 and mp.locator("[data-a=meta-off]").count() == 1 and mp.evaluate("UI.metaPb.length") == 0, "meta, browser: pe Start vede doar explicația și deconectarea, fără alerte")
            fit(mp, "start-telefon")
            plan("echipa")
            mp.wait_for_selector("[data-a=meta-start]")
            mp.click("[data-a=meta-off]")
            mp.click("[data-a=meta-off]")
            mp.wait_for_function("document.querySelector('#main').innerText.includes('Conectează Facebook')")
            check(mp.evaluate("D.deals.length") == 5, "meta, browser: după deconectare, clienții rămân")
            mp.evaluate("D.modules={crm:false};render()")
            check(mp.locator("[data-tab=meta]").count() == 0, "meta, browser: fără modulul Clienți, setarea dispare")
            b.close()
    finally:
        stop(srv)
    check(not errs, "meta, browser: fără erori JavaScript" + (f" ({errs[:3]})" if errs else ""))


class FakeGoogle:
    """Ține locul Google: conectarea (OAuth), tokenurile și trimiterea prin Gmail API. `sent` = emailurile primite (MIME)."""
    CLIENT, SECRET, KEY = "client-de-test.apps.googleusercontent.com", "secretul-clientului-google", "cheie-gmail-pentru-teste-0123456789abcdef"

    def __init__(self):
        self.accounts = {"cod-alfa": ("alfa@gmail.com", "111"), "cod-alt": ("alt@gmail.com", "222"), "cod-allboard": ("ro.allboard@gmail.com", "333")}
        self.scope = "openid https://www.googleapis.com/auth/userinfo.email https://www.googleapis.com/auth/gmail.send"
        self.sent, self.revoked, self.bad_access, self.refreshes, self.calls = [], set(), set(), 0, []
        self.reply = None  # (cod, corp) pentru următoarea trimitere
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def out(self, code, j):
                b = json.dumps(j).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_GET(self):
                u = urllib.parse.urlsplit(self.path)
                q = dict(urllib.parse.parse_qsl(u.query))
                outer.calls.append(("GET", u.path, q))
                if u.path == "/auth":
                    self.send_response(302)
                    self.send_header("Location", q["redirect_uri"] + "?" + urllib.parse.urlencode({"code": "cod-alfa", "state": q["state"]}))
                    self.send_header("Content-Length", "0")
                    return self.end_headers()
                self.out(404, {})

            def do_POST(self):
                u = urllib.parse.urlsplit(self.path)
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                if u.path == "/upload/gmail/v1/users/me/messages/send":
                    tok = (self.headers.get("Authorization") or "").removeprefix("Bearer ")
                    outer.calls.append(("POST", u.path, {"uploadType": u.query, "type": self.headers.get("Content-Type")}))
                    if not tok.startswith("ACCES-") or tok in outer.bad_access:
                        return self.out(401, {"error": {"code": 401, "status": "UNAUTHENTICATED"}})
                    if outer.reply:
                        r, outer.reply = outer.reply, None
                        return self.out(*r)
                    outer.sent.append((tok, raw))
                    return self.out(200, {"id": f"msg{len(outer.sent)}", "threadId": "t1", "labelIds": ["SENT"]})
                q = dict(urllib.parse.parse_qsl(raw.decode()))
                outer.calls.append(("POST", u.path, q))
                if u.path == "/revoke":
                    outer.revoked.add(q.get("token"))
                    return self.out(200, {})
                if u.path != "/token" or q.get("client_secret") != outer.SECRET or q.get("client_id") != outer.CLIENT:
                    return self.out(401, {"error": "invalid_client"})
                if q.get("grant_type") == "authorization_code":
                    if q.get("code") not in outer.accounts:
                        return self.out(400, {"error": "invalid_grant"})
                    email, sub = outer.accounts[q["code"]]
                    b64 = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")
                    return self.out(200, {"access_token": f"ACCES-{sub}-0", "refresh_token": f"REFRESH-{sub}-{len(outer.calls)}", "expires_in": 3599,
                                          "scope": outer.scope, "token_type": "Bearer", "id_token": "x." + b64({"email": email, "email_verified": True, "sub": sub}) + ".semn"})
                if q.get("grant_type") == "refresh_token":
                    if q.get("refresh_token") in outer.revoked:
                        return self.out(400, {"error": "invalid_grant"})
                    outer.refreshes += 1
                    return self.out(200, {"access_token": "ACCES-" + q["refresh_token"].split("-")[1] + f"-{outer.refreshes}", "expires_in": 3599})
                self.out(400, {"error": "unsupported_grant_type"})

            def log_message(self, *a):
                pass
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_port}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def env(self, **k):
        return dict({"ALLBOARD_GOOGLE_CLIENT_ID": self.CLIENT, "ALLBOARD_GOOGLE_CLIENT_SECRET": self.SECRET, "ALLBOARD_GOOGLE_KEY": self.KEY,
                     "ALLBOARD_GOOGLE_TEST_URL": self.url}, **k)

    def mail(self, i=-1):
        import email
        from email import policy
        return email.message_from_bytes(self.sent[i][1], policy=policy.default)


def gmail_connect(c, path="/api/gmail", code="cod-alfa"):
    """Pornește conectarea, ia `state` din adresa spre Google și se întoarce cu codul. Întoarce (Location, state, adresa spre Google)."""
    url = c.req(path, "POST", {"action": "start"})[1]["url"]
    state = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["state"][0]
    return c.req(f"/integrations/google/intoarcere?code={code}&state={state}", app=False)[2]["Location"], state, url


def test_gmail_rules():
    """Regulile din google_mail.py: adresele, atașamentele, emailul MIME fără antete strecurate."""
    sys.path[:0] = [os.path.join(ROOT, "app"), os.path.join(ROOT, "cloud")]
    import google_mail as gm
    import email
    from email import policy
    check(gm.addresses("A@x.ro, Ana <b@y.ro>; a@x.ro") == ["a@x.ro", "b@y.ro"] and gm.addresses("") == [] and gm.addresses("nu-e@adresa") is None
          and gm.addresses("a@x.ro\nBcc: c@z.ro") is None, "gmail: adresele se citesc, dublurile și cele greșite nu trec")
    raw = gm.build("alfa@gmail.com", "Studio Ță\nBcc: x@y.ro", ["c@x.ro"], "Ofertă ș ț\r\nBcc: spion@rau.ro", "Bună ziua,\n\nîți trimit oferta.", ["d@x.ro"],
                   gm.files([{"name": "../ofertă.pdf", "type": "application/pdf", "data": base64.b64encode(b"%PDF-1").decode()}]))
    m = email.message_from_bytes(raw, policy=policy.default)
    att = list(m.iter_attachments())
    check(m["Subject"] == "Ofertă ș ț Bcc: spion@rau.ro" and "Bcc" not in m and m["From"].addresses[0].addr_spec == "alfa@gmail.com"
          and m["From"].addresses[0].display_name.startswith("Studio Ță") and m["Cc"] == "d@x.ro", "gmail: antetele rămân pe un rând, cu diacritice")
    check(m.get_body(("plain",)).get_content().startswith("Bună ziua,") and len(att) == 1 and att[0].get_filename() == "ofertă.pdf" and att[0].get_content() == b"%PDF-1",
          "gmail: textul și atașamentul ajung întregi")
    for bad, what in (([{"name": "a", "data": "!!"}], "base64 stricat"), ([{"name": "a", "data": "QQ=="}] * 11, "prea multe"),
                      ([{"name": "a", "data": base64.b64encode(b"x" * (gm.MAX_BYTES + 1)).decode()}], "prea mare")):
        try:
            gm.files(bad)
            check(False, "gmail: atașament refuzat: " + what)
        except ValueError:
            check(True, "gmail: atașament refuzat: " + what)
    box = gm.seal("k" * 40, "REFRESH-1", "firma")
    try:
        gm.unseal("k" * 40, box, "alta")
        check(False, "gmail: tokenul nu se deschide pentru altă firmă")
    except gm.GmailError as e:
        check(e.kind == "token" and gm.unseal("k" * 40, box, "firma") == "REFRESH-1", "gmail: tokenul nu se deschide pentru altă firmă")


def test_gmail(tmp):
    db_path = os.path.join(tmp, "gmail.db")
    fg, login = FakeGoogle(), {"email": "ana@alfa.ro", "parola": "parola-lunga-alfa"}
    logs = ""
    srv = start(db_path)
    try:
        a = Client()
        a.req("/api/configurare", "POST", {"firma": "Alfa", "slug": "alfa", "nume": "Ana", **login})
        check(a.req("/api/ping")[1]["gmail"] is False and a.req("/api/gmail")[0] == 404 and a.req("/api/gmail", "POST", {"action": "start"})[0] == 404,
              "gmail: fără chei, funcția e oprită")
    finally:
        logs += stop(srv)
    add_tenant(db_path, "beta", "bob@beta.ro", "parola-lunga-beta")
    srv = start(db_path, setup=False, extra=fg.env(ALLBOARD_PLATFORM_ADMINS="ana@alfa.ro", ALLBOARD_PUBLIC_URL=BASE))
    try:
        a, b, anon = Client(), Client(), Client()
        a.req("/api/intra", "POST", login)
        b.req("/api/intra", "POST", {"email": "bob@beta.ro", "parola": "parola-lunga-beta"})
        st = a.req("/api/gmail")[1]
        check(a.req("/api/ping")[1]["gmail"] is True and st["on"] and not st["email"] and not st["ok"], "gmail: cu chei, firma vede că poate conecta Gmail")
        check(anon.req("/api/gmail")[0] == 401 and a.req("/api/gmail", "POST", {"action": "start"}, app=False)[0] == 403, "gmail: setările cer login și antetul aplicației")
        send = lambda c, **k: c.req("/api/gmail", "POST", dict({"action": "trimite", "to": "client@firma.ro", "subject": "Oferta", "body": "Bună ziua"}, **k))
        check(send(a)[0] == 409 and not fg.sent, "gmail: fără cont conectat, nu pleacă nimic")

        url = a.req("/api/gmail", "POST", {"action": "start"})[1]["url"]
        qs = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        check(url.startswith(fg.url + "/auth?") and qs["redirect_uri"] == [BASE + "/integrations/google/intoarcere"] and "https://www.googleapis.com/auth/gmail.send" in qs["scope"][0].split()
              and "gmail.readonly" not in url and qs["access_type"] == ["offline"] and fg.SECRET not in url, "gmail: conectarea cere doar dreptul de trimitere")
        state = qs["state"][0]
        check(b.req(f"/integrations/google/intoarcere?code=cod-alt&state={state}", app=False)[2]["Location"] == "/?gmail=expirat", "gmail: altă firmă nu poate folosi conectarea pornită de prima")
        check(a.req(f"/integrations/google/intoarcere?state={state}&error=access_denied", app=False)[2]["Location"] == "/?gmail=refuzat", "gmail: dacă refuzi la Google, nu se conectează nimic")
        check(a.req(f"/integrations/google/intoarcere?code=cod-alfa&state={state}", app=False)[2]["Location"] == "/?gmail=expirat", "gmail: un link de întoarcere merge o singură dată")
        loc, _, _ = gmail_connect(a)
        st = a.req("/api/gmail")[1]
        check(loc == "/?gmail=conectat" and st["email"] == "alfa@gmail.com" and st["ok"] and "REFRESH" not in json.dumps(st) and "ACCES" not in json.dumps(st),
              "gmail: contul se conectează, iar aplicația vede doar adresa")
        con = sqlite3.connect(db_path)
        box = con.execute("SELECT token FROM gmail_links").fetchone()[0]
        con.close()
        check(box.startswith("v1.") and "REFRESH" not in box, "gmail: tokenul stă criptat în bază")
        check(not b.req("/api/gmail")[1]["email"] and send(b)[0] == 409 and not fg.sent, "gmail: celelalte firme nu văd și nu folosesc contul primei firme")

        pdf = base64.b64encode(b"%PDF-1.4 contract").decode()
        code, j, _ = send(a, to="Client <Client@Firma.ro>, contabil@firma.ro", cc="sef@firma.ro", subject="Contractul SS-C-12 ș ț", body="Bună ziua,\n\nVă trimit contractul.",
                          name="Alfa Studio", files=[{"name": "SS-C-12.pdf", "type": "application/pdf", "data": pdf}])
        m = fg.mail()
        check(code == 200 and j["trimis"] is True and j["sentFrom"] == "alfa@gmail.com" and j["to"] == ["client@firma.ro", "contabil@firma.ro", "sef@firma.ro"] and j["sent"] == 1,
              "gmail: emailul pleacă direct din contul firmei")
        check(m["From"].addresses[0].addr_spec == "alfa@gmail.com" and m["From"].addresses[0].display_name == "Alfa Studio" and m["Subject"] == "Contractul SS-C-12 ș ț"
              and m["Cc"] == "sef@firma.ro" and [x.get_filename() for x in m.iter_attachments()] == ["SS-C-12.pdf"]
              and next(m.iter_attachments()).get_content() == b"%PDF-1.4 contract", "gmail: Gmail primește expeditorul, subiectul cu diacritice și atașamentul")
        check(fg.calls[-1][2] == {"uploadType": "uploadType=media", "type": "message/rfc822"}, "gmail: se trimite prin încărcarea MIME, care primește și atașamente mari")
        check(send(a, to="nu-e-adresa")[0] == 400 and send(a, subject=" ")[0] == 400 and send(a, files=[{"name": "x", "data": "!!"}])[0] == 400
              and send(a, to=",".join(f"x{i}@a.ro" for i in range(11)))[0] == 400 and len(fg.sent) == 1, "gmail: adresa, subiectul și atașamentele se verifică înainte")
        n = fg.refreshes
        fg.bad_access.add(fg.sent[-1][0])
        check(send(a)[0] == 200 and fg.refreshes == n + 1 and len(fg.sent) == 2, "gmail: tokenul de acces expirat se înnoiește singur")
        fg.reply = (429, {"error": {"code": 429, "errors": [{"reason": "rateLimitExceeded"}]}})
        code, j, _ = send(a)
        check(code == 429 and "limita" in j["error"] and a.req("/api/gmail")[1]["ok"], "gmail: la limita zilnică, emailul nu pleacă, dar contul rămâne conectat")

        fg.revoked.add(next(c[2]["refresh_token"] for c in reversed(fg.calls) if c[1] == "/token" and c[2].get("refresh_token")))
        fg.bad_access.update(t for t, _ in fg.sent)
        code, j, _ = send(a)
        st = a.req("/api/gmail")[1]
        check(code == 409 and "Conectează-l din nou" in j["error"] and not st["ok"] and st["email"] == "alfa@gmail.com" and st["err"], "gmail: accesul retras din Google se vede, cu pasul de reconectare")
        loc, _, _ = gmail_connect(a)
        check(loc == "/?gmail=conectat" and a.req("/api/gmail")[1]["ok"] and send(a)[0] == 200, "gmail: după reconectare merge din nou")
        with sync_playwright() as p:
            br = p.chromium.launch()
            ctx = br.new_context(viewport={"width": 390, "height": 844})
            ctx.add_cookies([{"name": "ab_a", "value": a.cookies["ab_a"], "url": BASE}])
            pg, errs = ctx.new_page(), []
            pg.on("pageerror", lambda e: errs.append(str(e)))
            pg.goto(BASE + "/?gmail=conectat")
            pg.wait_for_selector("text=Gmail e conectat")
            pg.evaluate("D.deals.unshift({id:'d1',company:'Client Test',contact:'Ion Pop',email:'ion@client.ro',deliverables:[],timeline:[],stage:'lead'});openEmail({tpl:'e1',dealId:'d1'})")
            pg.set_input_files("#em-files", [{"name": "Ofertă.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-1.4 oferta"}])
            pg.wait_for_selector("text=Ofertă.pdf")
            n = len(fg.sent)
            pg.click("[data-a=send-email]")
            pg.wait_for_selector("text=Emailul a plecat")
            m = fg.mail()
            check(len(fg.sent) == n + 1 and m["To"] == "ion@client.ro" and [x.get_filename() for x in m.iter_attachments()] == ["Ofertă.pdf"]
                  and pg.evaluate("D.emails[0].to") == "ion@client.ro" and pg.evaluate("deal('d1').stage") == "oferta" and not pg.locator(".modal").count(),
                  "gmail în browser: „Trimite” pleacă direct, cu atașament, și intră în istoricul clientului")
            check(pg.evaluate("Math.max(document.documentElement.scrollWidth,document.body.scrollWidth)") <= 390 and not errs, "gmail în browser: pe telefon, fără scroll orizontal și fără erori JavaScript")
            br.close()
        n = len(fg.revoked)
        st = a.req("/api/gmail", "POST", {"action": "deconecteaza"})[1]
        check(not st["email"] and len(fg.revoked) == n + 1 and send(a)[0] == 409, "gmail: deconectarea retrage accesul și la Google")

        # dashboard: contul Allboard, separat de al firmei lui Alex
        check(b.req("/api/dashboard/gmail")[0] == 404 and b.req("/api/dashboard/gmail", "POST", {"action": "start"})[0] == 404, "gmail: dashboard-ul nu există pentru alte firme")
        loc, _, _ = gmail_connect(a, "/api/dashboard/gmail", "cod-allboard")
        check(loc == "/dashboard?gmail=conectat#emailuri" and a.req("/api/dashboard/gmail")[1]["email"] == "ro.allboard@gmail.com" and not a.req("/api/gmail")[1]["email"],
              "gmail: dashboard-ul își conectează contul Allboard, separat de al firmei")
        con = sqlite3.connect(db_path)
        con.execute("INSERT INTO plat_leads (id, at, last_at, name, email, token, updated) VALUES ('L1', 1, 1, 'Ion Pop', 'ion@pop.ro', 'tok-l1', 1)")
        con.commit()
        con.close()
        code, j, _ = a.req("/api/dashboard/gmail", "POST", {"action": "trimite", "to": "ion@pop.ro", "subject": "Allboard", "body": "Salut, Ion!", "lead": "L1"})
        lead = next(x for x in a.req("/api/dashboard/leaduri")[1]["leads"] if x["id"] == "L1")
        m = fg.mail()
        check(code == 200 and m["From"].addresses[0].addr_spec == "ro.allboard@gmail.com" and m["From"].addresses[0].display_name == "Allboard"
              and lead["state"] == "contactat" and lead["mails"][0]["name"] == "Scris de tine", "gmail: emailul către un lead pleacă din contul Allboard și se notează la lead")
        log = a.req("/api/dashboard/emailuri")[1]
        check(log["log"][0]["rule"] == "scris" and log["log"][0]["who"] == "Ion Pop" and log["today"] == 0, "gmail: apare în ultimele emailuri, fără să intre în limita celor automate")
    finally:
        logs += stop(srv)
    check(not re.search(r"REFRESH-|ACCES-|" + re.escape(fg.SECRET), logs), "gmail: jurnalul serverului nu are tokenuri")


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
        test_meta_rules()
        test_meta(tmp)
        test_meta_browser(tmp)
        test_gmail_rules()
        test_gmail(tmp)
        test_platform_rules()
        test_platform(tmp)
        test_platform_browser(tmp)
        test_browser_accounts(tmp)
        test_browser(tmp)
    print()
    if fails:
        print(f"{len(fails)} verificări au eșuat.")
        sys.exit(1)
    print("Totul e în regulă.")


if __name__ == "__main__":
    main()
