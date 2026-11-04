#!/usr/bin/env python3
"""Test rapid pentru Allboard: serverul, aplicația (ambele tipuri de business) și MVP-ul demo.

Rulează:  python3 tests/smoke.py
Cere:     pip install playwright && python3 -m playwright install chromium

Serverul de test pornește pe alte porturi (18787/18788), într-un folder temporar,
deci nu atinge Allboard-ul pornit pe laptop și nici datele reale.
"""
import base64
import datetime as dt
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ADMIN, PORTAL = 18787, 18788
VIEWS = ["azi", "crm", "proiecte", "calendar", "contracte", "email", "echipa", "echipamente", "financiar", "setari"]
STEPS_LUMEN = ["contract", "portal", "gear", "fin", "brand", "client"]
STEPS_PULSE = ["ev-cal", "ev-gear", "ev-contract", "ev-portal", "ev-client", "lumen"]
fails = []
NOPROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def check(ok, what):
    print(("OK   " if ok else "FAIL ") + what)
    if not ok:
        fails.append(what)


def status(url, headers=None):
    req = urllib.request.Request(url, headers=headers or {})
    try:
        with NOPROXY.open(req, timeout=5) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except (urllib.error.URLError, OSError):
        return 0


def watch(page, errs, tag):
    page.on("pageerror", lambda e: errs.append(f"{tag}: {e}"))
    page.on("console", lambda m: m.type == "error" and "Failed to load resource" not in m.text and errs.append(f"{tag} console: {m.text}"))


def start_server():
    tmp = tempfile.mkdtemp(prefix="allboard-test-")
    for f in ("Allboard.html", "allboard_server.py"):
        shutil.copy(os.path.join(ROOT, "app", f), tmp)
    env = dict(os.environ, ALLBOARD_ADMIN_PORT=str(ADMIN), ALLBOARD_PORTAL_PORT=str(PORTAL))
    # SMOKE_SERVER_PY: alt Python pentru server, ca să verificăm și versiunea de pe laptopul studioului (3.9)
    py = os.environ.get("SMOKE_SERVER_PY") or sys.executable
    srv = subprocess.Popen([py, "-I", os.path.join(tmp, "allboard_server.py"), "--no-browser"],
                           cwd=tmp, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    return tmp, srv


def test_server_and_app(pw):
    tmp, srv = start_server()
    try:
        for _ in range(50):
            if status(f"http://127.0.0.1:{ADMIN}/api/ping", {"X-Cadru": "1"}) == 200:
                break
            time.sleep(0.1)
        else:
            check(False, "serverul pornește")
            return
        check(status(f"http://127.0.0.1:{ADMIN}/api/data") == 403, "API-ul admin refuză cererile fără antetul X-Cadru")
        check(status(f"http://127.0.0.1:{ADMIN}/api/data", {"X-Cadru": "1", "Host": "evil.com"}) == 403, "API-ul admin refuză alt Host")
        check(status(f"http://127.0.0.1:{PORTAL}/api/data", {"X-Cadru": "1"}) != 200, "portalul nu expune API-ul admin")
        check(status(f"http://127.0.0.1:{PORTAL}/p/api/me") == 401, "portalul cere login")

        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1400, "height": 900})
        ctx.add_init_script("window.open=()=>({document:{write(){},close(){}},focus(){},print(){}});")
        pg = ctx.new_page()
        errs = []
        watch(pg, errs, "app")
        pg.goto(f"http://127.0.0.1:{ADMIN}/")
        pg.click("[data-a=server-fresh]")
        pg.wait_for_selector("#app:not([hidden])")
        for v in VIEWS:
            pg.evaluate(f"go('{v}')")
        check(os.path.exists(os.path.join(tmp, "allboard-date.json")), "datele se salvează în allboard-date.json")
        pg.evaluate("A['set-vertical']({v:'evenimente'})")
        check(pg.evaluate("vert()") == "evenimente", "comutarea pe Evenimente")
        for v in VIEWS:
            pg.evaluate(f"go('{v}')")
        check(not errs, "aplicația deschide toate ecranele fără erori" + ("" if not errs else ": " + " | ".join(errs[:5])))
        b.close()
    finally:
        srv.terminate()
        srv.wait(timeout=5)
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------- pagina publică de rezervări
_ip = [0]


def http(url, method="GET", body=None, headers=None):
    """Răspunsul ca (cod, json). Fiecare cerere vine de la alt IP, ca să nu atingă limita pe IP."""
    _ip[0] += 1
    h = {"Cf-Connecting-Ip": f"10.0.{_ip[0] // 250}.{_ip[0] % 250}"}
    h.update(headers or {})
    data = None
    if body is not None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        h.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, method=method, headers=h)
    try:
        with NOPROXY.open(req, timeout=15) as r:
            code, raw = r.status, r.read()
    except urllib.error.HTTPError as e:
        code, raw = e.code, e.read()
    try:
        return code, json.loads(raw)
    except ValueError:
        return code, None


def pub(path):
    return f"http://127.0.0.1:{PORTAL}{path}"


def admin_get():
    return http(f"http://127.0.0.1:{ADMIN}/api/data", headers={"X-Cadru": "1"})[1]


def admin_put(d):
    return http(f"http://127.0.0.1:{ADMIN}/api/data", "PUT", d, {"X-Cadru": "1"})[0]


def book(**kw):
    return http(pub("/b/api/rezerva"), "POST", kw)


CANARIES = ("SECRET-CLIENT", "SECRET-PROIECT", "SECRET-NOTA", "SECRET-OM", "secret@client.ro", "0722111222", "RO99SECRET")


def clean_of_secrets(obj):
    txt = json.dumps(obj, ensure_ascii=False)
    return not any(c in txt for c in CANARIES)


def test_booking(pw):
    tmp, srv = start_server()
    b = pw.chromium.launch()
    try:
        for _ in range(50):
            if status(f"http://127.0.0.1:{ADMIN}/api/ping", {"X-Cadru": "1"}) == 200:
                break
            time.sleep(0.1)
        day = (dt.date.today() + dt.timedelta(days=3)).isoformat()
        day2 = (dt.date.today() + dt.timedelta(days=4)).isoformat()
        far = (dt.date.today() + dt.timedelta(days=60)).isoformat()

        ctx = b.new_context(viewport={"width": 1400, "height": 900})
        ctx.add_init_script("window.open=()=>({document:{write(){},close(){}},focus(){},print(){}});")
        adm = ctx.new_page()
        errs = []
        watch(adm, errs, "admin")
        adm.goto(f"http://127.0.0.1:{ADMIN}/")
        adm.click("[data-a=server-fresh]")
        adm.wait_for_selector("#app:not([hidden])")
        for _ in range(30):
            if admin_get():
                break
            time.sleep(0.1)
        d = admin_get()

        # migrare: un fișier vechi, fără câmpurile noi, primește setările implicite
        for k in ("booking", "bookingSeen"):
            d.pop(k, None)
        d["tplEmails"] = [t for t in d["tplEmails"] if t["id"] not in ("e8", "e9")]
        admin_put(d)
        adm.reload()
        adm.wait_for_selector("#app:not([hidden])")
        check(adm.evaluate("D.booking.types.length===2&&D.booking.enabled===false&&Array.isArray(D.bookingSeen)"), "booking: un fișier vechi primește setările implicite")
        check(adm.evaluate("D.tplEmails.some(t=>t.id==='e8')&&D.tplEmails.some(t=>t.id==='e9')"), "booking: un fișier vechi primește emailurile de confirmare și refuz")
        adm.evaluate("saveNow()")
        time.sleep(0.3)
        d = admin_get()

        # oprită: nimic nu e disponibil
        code, cfg = http(pub("/b/api/config"))
        check(code == 200 and cfg["enabled"] is False and "types" not in cfg, "booking: oprită, config-ul nu arată tipurile")
        check(http(pub("/b/api/slots?type=call"))[0] == 404, "booking: oprită, nu dă intervale")
        check(book(type="call", date=day, start="11:00", name="Test", email="a@b.ro")[0] == 403, "booking: oprită, refuză rezervările")

        # date de test: un client, un proiect și oameni pe care pagina publică nu are voie să-i arate
        pw_salt = b"0123456789abcdef"
        d["team"] = [
            {"id": "alex", "name": "SECRET-OM Alex", "role": "Regie", "loc": "Timișoara", "cap": 40, "rate": 123, "login": "alex"},
            {"id": "vlad", "name": "SECRET-OM Vlad", "role": "Video", "loc": "Timișoara", "cap": 40, "login": "vlad", "auth": {
                "salt": base64.b64encode(pw_salt).decode(), "hash": base64.b64encode(hashlib.pbkdf2_hmac("sha256", b"parola", pw_salt, 1000, dklen=32)).decode(), "iter": 1000, "v": "1"}},
            {"id": "bogdan", "name": "SECRET-OM Bogdan", "role": "Video", "loc": "București", "cap": 40, "login": "bogdan"},
        ]
        d["me"] = "alex"
        d["studio"]["iban"] = "RO99SECRET"
        d["deals"] = [{"id": "d1", "company": "SECRET-CLIENT SRL", "contact": "Ion", "email": "secret@client.ro", "phone": "0722111222", "stage": "negociere", "notes": "SECRET-NOTA", "timeline": [], "deliverables": [], "value": 5000}]
        d["events"] = [{"id": "e1", "title": "SECRET-PROIECT", "type": "filmare", "date": day, "start": "12:00", "end": "13:00", "people": ["alex"], "loc": "Timișoara", "notes": "SECRET-NOTA", "dealId": "d1"}]
        bk = d["booking"]
        bk.update(enabled=True, buffer=15, horizon=30, notice=0, days=[{"on": True, "start": "10:00", "end": "18:00"} for _ in range(7)])
        for t in bk["types"]:
            t["people"] = ["alex"] if t["id"] == "call" else ["vlad", "bogdan"]
        check(admin_put(d) == 200, "booking: setările se salvează")
        adm.reload()  # tab-ul lui Alex: deschis cu aceste date, înainte de orice rezervare
        adm.wait_for_selector("#app:not([hidden])")

        # ce pleacă spre public
        code, cfg = http(pub("/b/api/config"))
        check(code == 200 and cfg["enabled"] is True and {t["id"] for t in cfg["types"]} == {"call", "sesiune"}, "booking: config-ul public listează tipurile")
        check(clean_of_secrets(cfg) and set(cfg) == {"portal", "enabled", "vertical", "studio", "brand", "types"}, "booking: config-ul public nu conține date din calendar sau CRM")
        check(all(set(t) == {"id", "name", "dur", "online", "auto", "cities"} for t in cfg["types"]), "booking: tipurile publice nu spun cine e disponibil")
        ses = next(t for t in cfg["types"] if t["id"] == "sesiune")
        check(sorted(ses["cities"]) == ["București", "Timișoara"], "booking: orașele vin din oamenii aleși")

        code, sl = http(pub("/b/api/slots?type=call"))
        check(code == 200 and clean_of_secrets(sl) and all(set(x) == {"date", "times"} for x in sl["days"]), "booking: intervalele publice sunt doar zile și ore")
        times = next(x["times"] for x in sl["days"] if x["date"] == day)
        check("11:00" in times and "13:30" in times, "booking: orele libere apar")
        check("11:30" not in times and "12:00" not in times and "13:00" not in times, "booking: ora ocupată și timpul-tampon nu apar")
        check(all(x["date"] <= far for x in sl["days"]) and len(sl["days"]) <= 31, "booking: nu arată mai departe de limita setată")
        check(book(type="call", date=far, start="11:00", name="Test", email="a@b.ro")[0] == 409, "booking: refuză o zi peste limită")
        check(book(type="call", date=day, start="08:00", name="Test", email="a@b.ro")[0] == 409, "booking: refuză o oră în afara programului")
        check(book(type="call", date=day, start="12:00", name="Test", email="a@b.ro")[0] == 409, "booking: refuză o oră ocupată, chiar dacă cererea ocolește pagina")

        # validare și protecții
        check(book(type="call", date=day, start="11:00", name="Test")[0] == 400, "booking: cere email sau telefon")
        check(book(type="call", date=day, start="11:00", name="Test", email="nu-e-email")[0] == 400, "booking: refuză un email greșit")
        check(http(pub("/b/api/rezerva"), "POST", b"type=call", {"Content-Type": "application/x-www-form-urlencoded"})[0] == 415, "booking: refuză formularele trimise de pe alt site")
        check(http(pub("/b/api/rezerva"), "POST", b"{" + b" " * 9000 + b"}")[0] == 413, "booking: refuză cererile prea mari")
        n0 = len(admin_get()["events"])
        check(book(type="call", date=day, start="11:00", name="Robot", email="r@b.ro", website="spam")[0] == 200 and len(admin_get()["events"]) == n0, "booking: câmpul-capcană oprește roboții")
        hits = [http(pub("/b/api/rezerva"), "POST", {}, {"Cf-Connecting-Ip": "10.9.9.9"})[0] for _ in range(21)]
        check(hits[-1] == 429 and hits[0] == 400, "booking: limitează încercările de pe același IP")
        check(status(pub("/api/bookings"), {"X-Cadru": "1"}) != 200 and status(pub("/api/data"), {"X-Cadru": "1"}) != 200, "booking: portalul nu expune rezervările sau datele")
        check(status(f"http://127.0.0.1:{ADMIN}/api/bookings") == 403, "booking: jurnalul cere antetul aplicației")

        # rezervare: programare + lead nou
        code, r = book(type="call", date=day, start="11:00", name="Ana Pop", company="Firma Nouă", email="ana@firma.ro", phone="0744 000 111", message="Salut <b>", rid="r1")
        check(code == 200 and r["state"] == "confirmata" and r["end"] == "11:30" and clean_of_secrets(r), "booking: rezervarea se confirmă automat la call")
        d = admin_get()
        ev = next((e for e in d["events"] if e.get("booking", {}).get("email") == "ana@firma.ro"), None)
        lead = next((x for x in d["deals"] if x.get("email") == "ana@firma.ro"), None)
        check(ev and ev["people"] == ["alex"] and ev["type"] == "intalnire" and ev["loc"] == "Online", "booking: programarea intră în events")
        check(lead and lead["source"] == "Pagina de rezervări" and lead["stage"] == "lead" and ev and ev["dealId"] == lead["id"], "booking: se creează un lead nou, legat de programare")
        check(book(type="call", date=day, start="11:00", name="Ana Pop", email="ana@firma.ro", rid="r1")[0] == 200 and len(admin_get()["events"]) == len(d["events"]), "booking: același click trimis de două ori nu dublează")

        # dubla rezervare, pe rând și în același moment
        check(book(type="call", date=day, start="11:00", name="Altcineva", email="alt@x.ro")[0] == 409, "booking: al doilea client pe același interval e refuzat")
        results = []
        def race(i):
            results.append(book(type="call", date=day, start="15:00", name=f"Client {i}", email=f"c{i}@x.ro")[0])
        ths = [threading.Thread(target=race, args=(i,)) for i in range(8)]
        for th in ths:
            th.start()
        for th in ths:
            th.join()
        check(results.count(200) == 1 and results.count(409) == 7, f"booking: din 8 rezervări simultane trece una singură ({results})")

        # client existent: se recunoaște după telefon, în alt format
        n_deals = len(admin_get()["deals"])
        code, r = book(type="call", date=day2, start="10:00", name="Ion", phone="+40 722 111 222")
        d = admin_get()
        ev = next((e for e in d["events"] if e.get("booking", {}).get("phone") == "+40 722 111 222"), None)
        d1 = next(x for x in d["deals"] if x["id"] == "d1")
        check(code == 200 and len(d["deals"]) == n_deals and ev and ev["dealId"] == "d1" and len(d1["timeline"]) == 1, "booking: un client existent nu dublează lead-ul")

        # sesiune cu aprobare: ține locul, dar colaboratorul n-o vede încă
        code, r = book(type="sesiune", city="Timișoara", date=day2, start="10:00", name="Mihai", email="mihai@x.ro")
        d = admin_get()
        pend = next((e for e in d["events"] if e.get("booking", {}).get("email") == "mihai@x.ro"), None)
        check(code == 200 and r["state"] == "asteptare" and pend and pend["people"] == ["vlad"] and pend["type"] == "filmare" and pend["loc"] == "Timișoara", "booking: sesiunea așteaptă aprobare și merge la omul din oraș")
        check(http(pub("/b/api/slots?type=sesiune&city=Timi%C8%99oara"))[0] == 200, "booking: intervale pe oraș")
        check(book(type="sesiune", city="Timișoara", date=day2, start="10:00", name="Altul", email="altul@x.ro")[0] == 409, "booking: cererea neaprobată ține locul")
        code, _ = book(type="sesiune", city="Oradea", date=day2, start="10:00", name="Altul", email="altul@x.ro")
        check(code == 400, "booking: refuză un oraș necunoscut")
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor())
        opener.open(urllib.request.Request(pub("/p/api/login"), data=json.dumps({"user": "vlad", "pass": "parola"}).encode(), headers={"Content-Type": "application/json"}), timeout=5)
        me = json.load(opener.open(pub("/p/api/me"), timeout=5))
        check(not any(e["id"] == pend["id"] for e in me["events"]), "booking: colaboratorul nu vede o cerere neaprobată")
        txt = json.dumps(me["events"], ensure_ascii=False)
        check("booking" not in txt and "mihai@x.ro" not in txt, "booking: datele de contact nu ajung în portal")

        # tab-ul deschis are date vechi: o salvare a lui nu are voie să piardă rezervarea
        stale = adm.evaluate("JSON.parse(JSON.stringify(D))")
        check(not any(e.get("booking") for e in stale["events"]), "booking: tab-ul deschis nu știe încă de rezervări")
        check(admin_put(stale) == 200, "booking: tab-ul salvează date vechi")
        d = admin_get()
        check(any(e["id"] == pend["id"] for e in d["events"]) and any(x.get("email") == "ana@firma.ro" for x in d["deals"]), "booking: salvarea din tab nu pierde rezervările")
        check(book(type="call", date=day, start="11:00", name="Altcineva", email="alt2@x.ro")[0] == 409, "booking: intervalul rămâne ocupat după salvarea din tab")

        # aplicația primește rezervările singură
        adm.evaluate("bookingPoll()")
        adm.wait_for_function("D.events.some(e=>e.booking&&e.booking.email==='ana@firma.ro')")
        check(adm.evaluate("D.deals.some(x=>x.email==='ana@firma.ro')&&D.bookingSeen.length>=3"), "booking: aplicația deschisă preia rezervările")
        n_seen = adm.evaluate("D.events.filter(e=>e.booking).length")
        adm.evaluate("bookingPoll()")
        time.sleep(0.3)
        check(adm.evaluate("D.events.filter(e=>e.booking).length") == n_seen, "booking: a doua verificare nu dublează nimic")
        adm.evaluate("go('azi')")
        body = adm.inner_text("#main")
        check("De confirmat: " in body and "Rezervare nouă: " in body, "booking: alertele apar pe Azi")
        check(adm.locator("[data-a=bk-confirm]").count() >= 1 and adm.locator("[data-a=bk-refuse]").count() >= 1, "booking: alerta are Confirmă și Refuză")
        check(adm.evaluate("SOURCES.includes('Pagina de rezervări')"), "booking: sursa nouă e în SOURCES")

        # confirmare din alertă
        adm.click(f"[data-a=bk-confirm][data-id='{pend['id']}']")
        check(adm.evaluate(f"D.events.find(e=>e.id==='{pend['id']}').booking.state") == "confirmata", "booking: Confirmă schimbă starea")
        check(adm.locator("#modal .modal").count() == 1 and "mihai@x.ro" in adm.input_value("#em-to"), "booking: Confirmă pregătește emailul către client")
        adm.evaluate("closeModal();saveNow()")
        time.sleep(0.4)
        me = json.load(opener.open(pub("/p/api/me"), timeout=5))
        check(any(e["id"] == pend["id"] for e in me["events"]), "booking: după confirmare, colaboratorul o vede")

        # refuz: ora se eliberează și nu reapare
        code, r = book(type="sesiune", city="Timișoara", date=day, start="10:00", name="Refuzat", email="refuz@x.ro")
        check(code == 200, "booking: a doua sesiune merge pe altă zi")
        adm.evaluate("bookingPoll()")
        adm.wait_for_function("D.events.some(e=>e.booking&&e.booking.email==='refuz@x.ro')")
        rid = adm.evaluate("D.events.find(e=>e.booking&&e.booking.email==='refuz@x.ro').id")
        adm.evaluate("render()")
        btn = adm.locator(f"[data-a=bk-refuse][data-id='{rid}']")
        btn.click()
        check(adm.evaluate(f"D.events.some(e=>e.id==='{rid}')"), "booking: Refuză cere încă o apăsare")
        adm.locator(f"[data-a=bk-refuse][data-id='{rid}']").click()
        check(not adm.evaluate(f"D.events.some(e=>e.id==='{rid}')"), "booking: Refuză scoate programarea")
        adm.evaluate("closeModal();saveNow()")
        time.sleep(0.4)
        d = admin_get()
        check(not any(e["id"] == rid for e in d["events"]), "booking: programarea refuzată nu reapare la salvare")
        code, sl = http(pub("/b/api/slots?type=sesiune&city=Timi%C8%99oara"))
        check("10:00" in next(x["times"] for x in sl["days"] if x["date"] == day), "booking: ora refuzată e din nou liberă")

        # ecranele schimbate: fluxul de client în browser, pe telefon, în luminos și dark
        for scheme in ("light", "dark"):
            cm = b.new_context(viewport={"width": 390, "height": 844}, color_scheme=scheme)
            pg = cm.new_page()
            e2 = []
            watch(pg, e2, f"rezerva-{scheme}")
            pg.goto(pub("/rezerva"))
            pg.wait_for_selector(".bk-opt")
            wide = []

            def measure(tag):
                w = pg.evaluate("document.documentElement.scrollWidth")
                if w > 390:
                    wide.append(f"{tag}:{w}")
            measure("tipuri")
            pg.click("[data-a=bk-type][data-id=call]")
            pg.wait_for_selector(".bk-times button")
            measure("ore")
            check(clean_of_secrets(pg.inner_text("#portal")), f"booking {scheme}: pagina nu arată nume din calendar")
            pg.click("[data-a=bk-day] >> nth=5")
            pg.click(".bk-times button >> nth=1")
            pg.wait_for_selector("#bk-form")
            measure("formular")
            pg.click("#bk-go")
            check("Scrie-ți numele" in pg.inner_text("#bk-form-err"), f"booking {scheme}: formularul cere numele")
            pg.fill("#bk-name", f"Client {scheme}")
            pg.click("#bk-go")
            check("email" in pg.inner_text("#bk-form-err"), f"booking {scheme}: formularul cere un contact")
            pg.fill("#bk-email", f"{scheme}@client-nou.ro")
            pg.fill("#bk-message", "Vreau o discuție")
            pg.click("#bk-go")
            pg.wait_for_selector(".bk-done")
            measure("confirmare")
            check("Ne vedem atunci" in pg.inner_text("#portal"), f"booking {scheme}: pagina confirmă rezervarea")
            check(not wide, f"booking {scheme}: fără scroll orizontal la 390 px" + ("" if not wide else ": " + ", ".join(wide)))
            bg = pg.evaluate("getComputedStyle(document.body).backgroundColor")
            check((bg != "rgb(238, 242, 248)") == (scheme == "dark"), f"booking {scheme}: tema e corectă")
            check(not e2, f"booking {scheme}: fără erori în pagină" + ("" if not e2 else ": " + " | ".join(e2[:3])))
            cm.close()

            # setările și alertele, pe același telefon
            ca = b.new_context(viewport={"width": 390, "height": 844}, color_scheme=scheme)
            pa = ca.new_page()
            e3 = []
            watch(pa, e3, f"setari-{scheme}")
            pa.goto(f"http://127.0.0.1:{ADMIN}/")
            pa.wait_for_selector("#app:not([hidden])")
            pa.evaluate("UI.setTab='rezervari';go('setari')")
            pa.wait_for_selector(".bk-type")
            check(pa.evaluate("document.documentElement.scrollWidth") <= 390, f"booking {scheme}: setările fără scroll orizontal pe telefon")
            pa.evaluate("go('azi')")
            check(pa.evaluate("document.documentElement.scrollWidth") <= 390, f"booking {scheme}: Azi fără scroll orizontal pe telefon")
            pa.evaluate("UI.week=weekStart(today());go('calendar')")
            check(pa.evaluate("document.documentElement.scrollWidth") <= 390, f"booking {scheme}: calendarul fără scroll orizontal pe telefon")
            check(not e3, f"booking {scheme}: aplicația fără erori" + ("" if not e3 else ": " + " | ".join(e3[:3])))
            ca.close()

        # setări din interfață
        adm.reload()
        adm.wait_for_selector("#app:not([hidden])")
        adm.evaluate("UI.setTab='rezervari';go('setari')")
        adm.wait_for_selector(".bk-type")
        adm.select_option("#bk-buffer", "60")
        adm.select_option("#bk-horizon", "7")
        adm.evaluate("saveNow()")
        time.sleep(0.4)
        d = admin_get()
        check(d["booking"]["buffer"] == 60 and d["booking"]["horizon"] == 7, "booking: setările se schimbă din interfață")
        code, sl = http(pub("/b/api/slots?type=call"))
        check(all(x["date"] <= (dt.date.today() + dt.timedelta(days=7)).isoformat() for x in sl["days"]), "booking: limita nouă se aplică imediat")

        # firme de evenimente: cuvintele se schimbă
        adm.evaluate("A['set-vertical']({v:'evenimente'});saveNow()")
        time.sleep(0.4)
        code, cfg = http(pub("/b/api/config"))
        check(any(t["name"] == "Rezervare eveniment" for t in cfg["types"]) and cfg["vertical"] == "evenimente", "booking: la evenimente, tipul se numește altfel")
        ce = b.new_context(viewport={"width": 390, "height": 844})
        pe = ce.new_page()
        pe.goto(pub("/rezerva"))
        pe.wait_for_selector(".bk-opt")
        check("firmei" in pe.inner_text(".bk-intro") and "Rezervare eveniment" in pe.inner_text(".bk-opts"), "booking: pagina folosește cuvintele firmei de evenimente")
        ce.close()

        # dezactivată din interfață, pagina spune asta
        adm.evaluate("UI.setTab='rezervari';go('setari')")
        adm.click("[data-a=bk-toggle]")
        adm.evaluate("saveNow()")
        time.sleep(0.4)
        cx = b.new_context()
        px = cx.new_page()
        px.goto(pub("/rezerva"))
        px.wait_for_selector("h1")
        check("nu sunt active" in px.inner_text("#portal"), "booking: oprită, pagina spune clar asta")
        cx.close()
        check(os.path.exists(os.path.join(tmp, "allboard-rezervari.json")), "booking: jurnalul de rezervări există")
        check(not errs, "booking: aplicația fără erori pe tot fluxul" + ("" if not errs else ": " + " | ".join(errs[:5])))
    finally:
        b.close()
        srv.terminate()
        srv.wait(timeout=5)
        shutil.rmtree(tmp, ignore_errors=True)


def test_mvp(pw):
    r = subprocess.run([sys.executable, os.path.join(ROOT, "mvp", "build_mvp.py")], capture_output=True, text=True)
    check(r.returncode == 0, "MVP-ul se construiește" + ("" if r.returncode == 0 else ": " + r.stderr[-400:]))
    if r.returncode:
        return
    url = "file://" + os.path.join(ROOT, "dist", "allboard-mvp-preview.html")
    b = pw.chromium.launch()
    errs = []
    pg = b.new_page(viewport={"width": 1400, "height": 900})
    watch(pg, errs, "mvp")

    def fresh():
        pg.goto(url)
        pg.wait_for_selector("#app:not([hidden])")

    for st in STEPS_LUMEN:
        fresh()
        pg.evaluate(f"A['demo-go']({{step:'{st}'}})")
        time.sleep(0.2)
    for st in STEPS_PULSE:
        fresh()
        pg.evaluate("A['demo-go']({step:'pulse'})")
        pg.evaluate(f"A['demo-go']({{step:'{st}'}})")
        time.sleep(0.2)
    fresh()
    for v in VIEWS:
        pg.evaluate(f"go('{v}')")
    pg.evaluate("UI.setTab='rezervari';go('setari')")
    check(pg.locator(".bk-type").count() == 2 and pg.locator(".ppl input:checked").count() > 0, "MVP: setările paginii de rezervări se deschid, cu echipa demo")
    check(not errs, "MVP: toți pașii demo fără erori" + ("" if not errs else ": " + " | ".join(errs[:5])))

    m = b.new_page(viewport={"width": 390, "height": 844})
    m.goto(url)
    m.wait_for_selector("#app:not([hidden])")
    check(m.evaluate("document.documentElement.scrollWidth") <= 390, "MVP: fără scroll orizontal pe telefon")
    b.close()


if __name__ == "__main__":
    with sync_playwright() as pw:
        test_server_and_app(pw)
        test_booking(pw)
        test_mvp(pw)
    print()
    print("Totul e în regulă." if not fails else f"{len(fails)} verificări au eșuat.")
    sys.exit(1 if fails else 0)
