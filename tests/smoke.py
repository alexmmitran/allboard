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
import re
import shutil
import socket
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


def test_verticals(pg):
    """Tipurile de business: presetările vin și pleacă singure, dar ce a scris sau folosit firma rămâne."""
    pg.evaluate("window.__keep=D")
    fresh = "D=migrate(freshFirm('Contur','Ana Pop'));D.locations=['Cluj-Napoca'];"
    same = pg.evaluate("""()=>{const k=Object.keys(VOCAB.creativ).sort().join();return Object.keys(VERTICALS).map(v=>[v,VERTICALS[v].phases.length,Object.keys(VERTICALS[v].et).sort().join(),
      v==='evenimente'||Object.keys(VOCAB[v]).sort().join()===k])}""")
    check([x[0] for x in same] == ["creativ", "marketing", "arhitectura", "evenimente"] and all(x[1] == 5 and x[2] == "filmare,intalnire,livrare,montaj" and x[3] for x in same),
          "tipuri: patru, fiecare cu 5 etape și toate cuvintele")
    for v, phase, main, month, item, words in (
            ("marketing", "Brief și strategie", "Contract de servicii de marketing", "Contract de marketing pe abonament lunar", "mk-postare", "Sesiune de conținut"),
            ("arhitectura", "Temă și releveu", "Contract de proiectare", "Contract de asistență lunară pe șantier", "ar-planuri", "Vizită pe teren")):
        r = pg.evaluate("v=>{" + fresh + """const a=setVertical(v);const n=JSON.stringify(D);setVertical(v);const bad=/film|montaj/i;
          const m=D.tplEmails.filter(t=>bad.test((t.name+t.when+t.subject+t.body).replace(/\\{\\{.*?\\}\\}/g,''))).map(t=>t.id);
          const un=D.tplContracts.filter(t=>V_TPL[v].some(x=>x.id===t.id)).flatMap(t=>missingVars(t.title+t.body)).filter(k=>varKind(k)==='unknown');
          return{phase:PHASES[0].name,et:ET.filmare.name,main:mainTpl().name,abn:mainTpl(true).name,rates:D.rates.map(x=>x.id),again:JSON.stringify(D)===n,m,un,
            g:guessVtype(v==='marketing'?'12 postări':'Set de planuri'),call:D.booking.types.map(t=>t.name),pay:D.payHourly}}""", v)
        check(r["phase"] == phase and r["et"] == words and r["main"] == main and r["abn"] == month, f"{v}: etapele, programările și contractele lui")
        check(r["g"] == item and item in r["rates"] and "aftermovie" not in r["rates"] and r["pay"] == ["filmare"], f"{v}: tarifele lui, fără cele de video")
        check(not r["m"] and not r["un"] and r["again"], f"{v}: emailuri fără filmare, câmpuri cunoscute, ales de două ori nu schimbă nimic ({r['m']}, {r['un']})")
        for view in VIEWS:
            pg.evaluate(f"go('{view}')")
        txt = pg.evaluate("['azi','crm','proiecte','calendar','echipa','echipamente','financiar'].map(v=>{go(v);return $('#main').innerText}).join(' ')")
        check(not re.search(r"film|montaj|studio", txt, re.I), f"{v}: niciun ecran nu vorbește despre filmări")
    back = pg.evaluate("()=>{" + fresh + """const a=JSON.stringify([D.shootRates,D.rates,D.tplEmails,D.payHourly,D.booking]);['arhitectura','evenimente','marketing','creativ'].forEach(setVertical);
      return a===JSON.stringify([D.shootRates,D.rates,D.tplEmails.filter(t=>t.id!=='e7'),D.payHourly,D.booking])&&mainTpl().id==='tc1'&&mainTpl(true).id==='tc5'}""")
    check(back, "tipuri: după ce le încerci pe toate, la creativ totul e ca la început")
    kept = pg.evaluate("()=>{" + fresh + """D.rates.find(x=>x.id==='reel').price=150;D.events.push({id:'z',title:'Z',type:'filmare',date:today(),start:'10:00',end:'11:00',people:[],shootType:'drona'});
      D.tplEmails.find(t=>t.id==='e5').body='Textul meu';D.customFields.push({key:'camp.x',label:'X',def:''});const n=D.tplContracts.length;setVertical('arhitectura');
      return D.rates.find(x=>x.id==='reel').price===150&&D.rates.some(x=>x.id==='aftermovie')&&D.rates.some(x=>x.id==='ar-randare')&&D.shootRates.some(x=>x.id==='drona')&&!D.shootRates.some(x=>x.id==='corporate')
        &&D.tplEmails.find(t=>t.id==='e5').body==='Textul meu'&&D.customFields[0].key==='camp.x'&&D.tplContracts.length===n+2}""")
    check(kept, "tipuri: tarifele puse, tipurile folosite și emailurile scrise de firmă rămân")
    rev = pg.evaluate("""()=>{const p=createProject({name:'P',client:'C',team:[D.me],budget:1,deliverables:[]});p.phase='filmare';A['rev-add']({id:p.id});const a=p.phase;setVertical('marketing');A['rev-add']({id:p.id});return[a,p.phase]}""")
    check(rev == ["filmare", "revizii"], "tipuri: runda de revizii nu sare etapa la arhitectură")
    pg.evaluate("UI.drawer=null;UI.gen.tpl='';D=window.__keep;applyVertical();render()")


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
        test_verticals(pg)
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
        check(clean_of_secrets(cfg) and set(cfg) == {"portal", "enabled", "vertical", "studio", "brand", "types", "payNote"}, "booking: config-ul public nu conține date din calendar sau CRM")
        check(all(set(t) == {"id", "name", "dur", "online", "auto", "cities", "durs", "price"} for t in cfg["types"]), "booking: tipurile publice nu spun cine e disponibil")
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
            aspect(cm, scheme == "light")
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
            check(bg == ("rgb(5, 7, 15)" if scheme == "dark" else "rgb(241, 244, 252)"), f"booking {scheme}: tema e corectă")
            pg.evaluate("localStorage.clear()")
            before = pg.evaluate("document.documentElement.dataset.theme||'dark'")
            pg.click("[data-a=tema]")
            after = pg.evaluate("[document.documentElement.dataset.theme||'dark',localStorage.getItem('allboard-aspect')]")
            check(before == scheme and after == (["light", "luminos"] if scheme == "dark" else ["dark", "inchis"]),
                  f"booking {scheme}: butonul schimbă aspectul și îl ține minte")
            check(not e2, f"booking {scheme}: fără erori în pagină" + ("" if not e2 else ": " + " | ".join(e2[:3])))
            cm.close()

            # setările și alertele, pe același telefon
            ca = b.new_context(viewport={"width": 390, "height": 844}, color_scheme=scheme)
            aspect(ca, scheme == "light")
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


# ---------------------------------------------------------------- automatizări personalizabile
def test_automations(pw):
    tmp, srv = start_server()
    try:
        for _ in range(50):
            if status(f"http://127.0.0.1:{ADMIN}/api/ping", {"X-Cadru": "1"}) == 200:
                break
            time.sleep(0.1)
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1400, "height": 900})
        ctx.add_init_script("window.open=()=>({document:{write(){},close(){}},focus(){},print(){}});")
        pg = ctx.new_page()
        errs = []
        watch(pg, errs, "automatizări")
        pg.goto(f"http://127.0.0.1:{ADMIN}/")
        pg.click("[data-a=server-fresh]")
        pg.wait_for_selector("#app:not([hidden])")

        # un fișier vechi, fără câmpurile noi, rămâne cu comportamentul de până acum
        old = pg.evaluate("""()=>{const o=JSON.parse(JSON.stringify(D));delete o.ruleCfg;delete o.customRules;o.rules={a2:false};
          const P=x=>Object.assign({id:'p',code:'X',name:'V',client:'C',team:[],deliverables:[],rev:{used:0,max:2}},x);
          o.projects=[P({phase:'livrat',deliveredAt:'2025-01-02'}),P({phase:'montaj'})];
          const m=migrate(o);return{cfg:m.ruleCfg,custom:m.customRules,rules:m.rules,pa:m.projects[0].phaseAt,pb:m.projects[1].phaseAt}}""")
        check(old["cfg"]["a1"] == {"kickoff": True, "kickoffDays": 2, "tpl": ""} and old["cfg"]["a2"]["days"] == 3 and old["cfg"]["a3"]["days"] == 2, "migrare: pragurile implicite sunt cele de dinainte")
        check(old["custom"] == [] and old["rules"]["a2"] is False and old["rules"]["a1"] is True, "migrare: butoanele pornit/oprit se păstrează, fără reguli proprii")
        check(old["pa"] == "2025-01-02" and old["pb"] == "", "migrare: data intrării în fază vine din data livrării sau rămâne goală")

        alerts = "getAlerts().map(a=>a.title).join(' | ')"
        pg.evaluate("""()=>{const t=today(),X=(id,company,stage,n)=>({id,company,contact:'Ana',email:id+'@x.ro',stage,stageAt:addDays(t,n),deliverables:[],timeline:[],type:'proiect'});
          D.deals=[X('d1','Alfa','oferta',-3),X('d2','Beta','oferta',-2),X('d3','Gama','negociere',-5),X('d4','Delta','lead',-1)];
          const E=(id,title,dealId,n,type='filmare')=>({id,title,type,date:addDays(t,n),start:'10:00',end:'12:00',people:[],loc:'Online',projectId:'',retainerId:'',dealId,notes:''});
          D.events=[E('e1','Filmare doi','d1',2),E('e2','Filmare trei','d2',3)];go('azi')}""")
        txt = pg.evaluate(alerts)
        check("Alfa: ofertă" in txt and "Beta: ofertă" not in txt, "implicit: follow-up după 3 zile, nu după 2")
        check("Filmare doi" in txt and "Filmare trei" not in txt, "implicit: confirmarea vine cu 2 zile înainte, nu cu 3")
        check(pg.evaluate("getAlerts().find(a=>a.title.startsWith('Alfa')).tpl") == "e1", "implicit: follow-up-ul folosește template-ul e1")

        # pragurile se schimbă din ecran, fără să redeseneze ecranul
        pg.evaluate("UI.setTab='auto';go('setari')")
        check(pg.locator(".rule .switch").count() == 5 and pg.locator("[data-rcfg]").count() == 8, "Setări → Automatizări arată cele 5 reguli, cu 8 câmpuri reglabile")
        pg.fill("#rc-a2-days", "2")
        pg.press("#rc-a2-days", "Tab")
        check("Beta: ofertă" in pg.evaluate(alerts), "pragul de follow-up schimbat la 2 zile aduce oferta nouă pe Azi")
        check("stă 2 zile" in pg.inner_text("#rds-a2"), "descrierea regulii arată pragul nou")
        check(pg.evaluate("D.tplEmails.find(t=>t.id==='e1').when") == "La 2 zile după ofertă", "textul „când” al template-ului urmează pragul")
        pg.fill("#rc-a2-days", "999")
        pg.press("#rc-a2-days", "Tab")
        check(pg.input_value("#rc-a2-days") == "60", "un prag prea mare se oprește la limită")
        pg.fill("#rc-a2-days", "3")
        pg.press("#rc-a2-days", "Tab")
        check(pg.evaluate("D.tplEmails.find(t=>t.id==='e1').when") == "La 3 zile după ofertă", "pragul implicit readuce textul inițial")
        pg.fill("#rc-a3-days", "3")
        pg.press("#rc-a3-days", "Tab")
        check("Filmare trei" in pg.evaluate(alerts), "confirmarea poate veni cu 3 zile înainte")
        pg.fill("#rc-a3-days", "2")
        pg.press("#rc-a3-days", "Tab")

        pg.select_option("#rc-a2-tpl", "e5")
        check(pg.evaluate("getAlerts().find(a=>a.title.startsWith('Alfa')).tpl") == "e5", "follow-up-ul folosește template-ul ales")
        pg.select_option("#rc-a2-tpl", "e1")
        check(pg.evaluate("D.ruleCfg.a2.tpl") == "", "alegerea template-ului implicit nu rămâne salvată separat")
        pg.select_option("#rc-a3-tpl", "e4")
        pg.evaluate("A['confirm-event']({id:'e1'})")
        check(pg.evaluate("UI.modal.tpl") == "e4", "confirmarea deschide template-ul ales")
        pg.evaluate("closeModal()")
        pg.select_option("#rc-a3-tpl", "e3")

        # kickoff-ul: peste câte zile și dacă se programează
        pg.fill("#rc-a1-kickoffDays", "5")
        pg.press("#rc-a1-kickoffDays", "Tab")
        pg.evaluate("setStage(deal('d4'),'castigat')")
        r = pg.evaluate("(()=>{const k=D.events.find(e=>e.title==='Kickoff: Delta');return{k:!!k,ok:!!k&&k.date>=addWorkdays(today(),5),p:!!deal('d4').projectId}})()")
        check(r["k"] and r["ok"] and r["p"], "kickoff-ul se programează după numărul de zile ales")
        pg.evaluate("UI.setTab='auto';go('setari')")
        pg.uncheck("#rc-a1-kickoff")
        check(pg.is_disabled("#rc-a1-kickoffDays"), "fără kickoff, câmpul de zile se dezactivează")
        pg.evaluate("setStage(deal('d3'),'castigat')")
        r = pg.evaluate("({k:D.events.some(e=>e.title==='Kickoff: Gama'),p:!!deal('d3').projectId})")
        check(r["p"] and not r["k"], "cu kickoff-ul oprit, proiectul se creează fără programare")
        pg.evaluate("UI.setTab='auto';go('setari')")
        pg.check("#rc-a1-kickoff")
        pg.fill("#rc-a1-kickoffDays", "2")
        pg.press("#rc-a1-kickoffDays", "Tab")
        pg.click("[data-a=rule][data-id=a2]")
        check("Alfa: ofertă" not in pg.evaluate(alerts), "butonul de oprire merge în continuare")
        pg.click("[data-a=rule][data-id=a2]")

        # regulă proprie din formular: un client ajunge într-o etapă → email pregătit
        pg.evaluate("""()=>{const t=today(),X=(id,company,stage,n)=>({id,company,contact:'Ana',email:id+'@x.ro',stage,stageAt:addDays(t,n),deliverables:[],timeline:[],type:'proiect'});
          D.deals.push(X('d5','Omega','negociere',-4),X('d6','Sigma','lead',-1));render()}""")
        pg.click("[data-a=crule-new]")
        pg.fill("#rf-name", "<img src=x onerror=window.__x=1>Mulțumire")
        pg.select_option("#rf-target", "negociere")
        pg.select_option("#rf-tpl", "e4")
        check("„Negociere”" in pg.inner_text("#rule-prev") and "Livrare materiale" in pg.inner_text("#rule-prev"), "formularul arată regula în cuvinte, pe măsură ce o completezi")
        pg.click("[data-a=crule-save]")
        rid = pg.evaluate("D.customRules[0].id")
        check(pg.evaluate("D.customRules.length") == 1, "regula proprie se salvează")
        check(pg.locator(".rule img").count() == 0 and pg.evaluate("window.__x") is None, "numele regulii e afișat ca text, nu ca HTML")
        check("Omega" not in pg.evaluate(alerts), "regula nu se aplică pentru ce era deja în etapă")
        pg.evaluate("setStage(deal('d6'),'negociere')")
        check("Sigma" in pg.evaluate(alerts), "clientul ajuns în etapă apare pe Azi")
        check(pg.locator(".toast [data-a=crule-go]").count() == 1, "apare și o notificare cu emailul pregătit")
        pg.evaluate("go('azi')")
        pg.locator(".alert", has_text="Sigma").locator("[data-a=crule-go]").click()
        check(pg.evaluate("UI.modal.kind+':'+UI.modal.tpl+':'+UI.modal.dealId") == "email:e4:d6", "butonul deschide emailul, cu template-ul regulii și clientul corect")
        pg.fill("#em-from", "studio@gmail.test")
        pg.click("[data-a=send-email]")
        check("Sigma" not in pg.evaluate(alerts), "după trimitere, regula dispare de pe Azi")
        pg.evaluate("setStage(deal('d6'),'lead');setStage(deal('d6'),'negociere')")
        check("Sigma" not in pg.evaluate(alerts), "în aceeași zi nu se repetă")
        pg.evaluate("deal('d6').stage='lead';deal('d6').stageAt=addDays(today(),-1);setStage(deal('d6'),'negociere');const r=D.customRules[0];r.done={['d6|'+addDays(today(),-9)]:'x'}")
        check("Sigma" in pg.evaluate(alerts), "dacă revine în etapă în altă zi, regula se aplică din nou")

        # amintire după o fază, la N zile, cu „Gata”
        pg.evaluate("""()=>{const t=today();const p=createProject({name:'Video',client:'Alfa',dealId:'d1',phase:'montaj'});D.customRules=[{id:'rp',name:'Testimonial',on:true,since:addDays(t,-30),done:{},when:'phase',target:'livrat',days:7,action:'note',tpl:'',text:'Cere un testimonial'}];
          UI._p=p.id;setPhase(p,'livrat')}""")
        check(pg.evaluate("proj(UI._p).phaseAt===today()"), "faza nouă își ține minte data")
        check("Testimonial" not in pg.evaluate(alerts), "amintirea nu apare înainte de termen")
        pg.evaluate("proj(UI._p).phaseAt=addDays(today(),-7);go('azi')")
        row = pg.locator(".alert", has_text="Testimonial")
        check(row.count() == 1 and "Cere un testimonial" in row.inner_text(), "amintirea apare pe Azi, cu textul ales")
        row.locator("[data-a=crule-done]").click()
        check("Testimonial" not in pg.evaluate(alerts), "„Gata” scoate amintirea de pe Azi")
        pg.evaluate("const pp=createProject({name:'R',client:'B',phase:'preproductie'});UI._q=pp.id;A['rev-add']({id:pp.id})")
        check(pg.evaluate("proj(UI._q).phase==='revizii'&&proj(UI._q).phaseAt===today()"), "o rundă de revizii setează și data fazei")

        # programări: înainte și după, cu sau fără client, fără cereri neconfirmate
        pg.evaluate("""()=>{const t=today(),E=(id,title,dealId,n,type,x)=>Object.assign({id,title,type,date:addDays(t,n),start:'10:00',end:'12:00',people:[],loc:'Online',projectId:'',retainerId:'',dealId,notes:''},x||{});
          D.events.push(E('m1','Fără client','',1,'intalnire'),E('m2','Cu client','d1',1,'intalnire'),E('f1','Trecută','d1',-1,'filmare'),E('m3','Departe','d1',5,'intalnire'));
          const R=(id,when,target,days,action)=>({id,name:id,on:true,since:addDays(t,-30),done:{},when,target,days,action,tpl:action==='email'?'e4':'',text:''});
          D.customRules=[R('mail-inainte','ev-before','intalnire',1,'email'),R('nota-inainte','ev-before','intalnire',1,'note'),R('dupa','ev-after','filmare',1,'email')]}""")
        keys = pg.evaluate("Object.fromEntries(D.customRules.map(r=>[r.id,ruleDue(r).map(x=>x.e.id)]))")
        check(keys["mail-inainte"] == ["m2"], "emailul înainte de programare cere un client legat de ea")
        check(sorted(keys["nota-inainte"]) == ["m1", "m2"], "amintirea apare și fără client, doar în fereastra aleasă")
        check("f1" in keys["dupa"], "regula „după o programare” găsește programarea trecută")
        pg.evaluate("D.events.find(e=>e.id==='f1').booking={state:'asteptare',seen:true}")
        check("f1" not in pg.evaluate("ruleDue(D.customRules[2]).map(x=>x.e.id)"), "cererile de rezervare neconfirmate nu declanșează reguli")
        pg.evaluate("D.events.find(e=>e.id==='f1').booking=null")

        # template-ul folosit de o regulă nu se poate șterge
        pg.evaluate("""()=>{D.tplEmails.push({id:'te1',name:'Al meu',when:'',subject:'S',body:'B'});D.customRules=[{id:'rt',name:'Cu al meu',on:true,since:today(),done:{},when:'stage',target:'lead',days:0,action:'email',tpl:'te1',text:''}];UI.tplE='te1';UI.setTab='tple';go('setari')}""")
        check(pg.locator("[data-a=tple-del]").count() == 0 and "Cu al meu" in pg.inner_text("#main"), "un template folosit de o regulă nu se poate șterge")
        pg.evaluate("D.customRules=[];render()")
        check(pg.locator("[data-a=tple-del]").count() == 1, "fără regulă, template-ul se poate șterge")

        # editare, ștergere, salvare pe disc și la repornire
        pg.evaluate("""()=>{D.customRules=[{id:'re',name:'De editat',on:true,since:addDays(today(),-9),done:{},when:'stage',target:'oferta',days:0,action:'email',tpl:'e1',text:''}];UI.setTab='auto';go('setari')}""")
        pg.click("[data-a=crule-edit]")
        pg.select_option("#rf-when", "ev-after")
        check(pg.input_value("#rf-target") == "filmare", "schimbarea tipului de „când” schimbă lista de opțiuni")
        pg.select_option("#rf-action", "note")
        pg.fill("#rf-text", "Sună clientul")
        pg.fill("#rf-days", "2")
        pg.click("[data-a=crule-save]")
        r = pg.evaluate("D.customRules[0]")
        check(r["when"] == "ev-after" and r["days"] == 2 and r["text"] == "Sună clientul" and r["since"] == pg.evaluate("today()"), "editarea salvează regula și o aplică de azi înainte")
        pg.click("[data-a=crule][data-id=re]")
        check(pg.evaluate("D.customRules[0].on") is False, "regula proprie se poate opri")
        pg.fill("#rc-a2-days", "4")
        pg.press("#rc-a2-days", "Tab")
        time.sleep(1.2)
        pg.evaluate("saveNow()")
        time.sleep(0.4)
        with open(os.path.join(tmp, "allboard-date.json"), encoding="utf-8") as fh:
            disk = json.load(fh)
        check(disk["ruleCfg"]["a2"]["days"] == 4 and disk["customRules"][0]["id"] == "re", "pragurile și regulile se salvează în fișierul de date")
        pg.reload()
        pg.wait_for_selector("#app:not([hidden])")
        check(pg.evaluate("D.ruleCfg.a2.days===4&&D.customRules.length===1&&D.customRules[0].on===false"), "la repornire, automatizările rămân cum le-ai lăsat")
        pg.evaluate("UI.setTab='auto';go('setari')")
        pg.click("[data-a=crule-edit]")
        pg.click("[data-a=crule-del]")
        check(pg.evaluate("D.customRules.length") == 1, "ștergerea cere confirmare")
        pg.click("[data-a=crule-del]")
        check(pg.evaluate("D.customRules.length") == 0, "regula proprie se poate șterge")
        check(not errs, "automatizările merg fără erori în pagină" + ("" if not errs else ": " + " | ".join(errs[:5])))

        # telefon și mod dark: fără scroll orizontal, în Setări și în formular
        for scheme in ("light", "dark"):
            mctx = b.new_context(viewport={"width": 390, "height": 844}, color_scheme=scheme)
            aspect(mctx, scheme == "light")
            m = mctx.new_page()
            m.goto(f"http://127.0.0.1:{ADMIN}/")
            m.wait_for_selector("#app:not([hidden])")
            m.evaluate("UI.setTab='auto';go('setari');A['crule-new']()")
            ok1 = m.evaluate("document.documentElement.scrollWidth") <= 390
            ok2 = m.evaluate("(()=>{const x=document.querySelector('.modal');return x.scrollWidth<=x.clientWidth&&x.getBoundingClientRect().right<=390})()")
            m.evaluate("closeModal()")
            ok3 = m.evaluate("document.documentElement.scrollWidth") <= 390
            check(ok1 and ok2 and ok3, f"telefon, {scheme}: automatizările încap în 390 px")
            mctx.close()
        b.close()
    finally:
        srv.terminate()
        srv.wait(timeout=5)
        shutil.rmtree(tmp, ignore_errors=True)


def test_availability(pw):
    """Disponibilitatea: colaboratorul o trece în portal, Alex o vede, iar pagina de rezervări o respectă."""
    tmp, srv = start_server()
    b = pw.chromium.launch()
    try:
        for _ in range(50):
            if status(f"http://127.0.0.1:{ADMIN}/api/ping", {"X-Cadru": "1"}) == 200:
                break
            time.sleep(0.1)
        ctx = b.new_context(viewport={"width": 1400, "height": 900})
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

        # migrare: un fișier fără disponibilitate primește un obiect gol
        d.pop("avail", None)
        admin_put(d)
        adm.reload()
        adm.wait_for_selector("#app:not([hidden])")
        check(adm.evaluate("D.avail&&typeof D.avail==='object'&&!Array.isArray(D.avail)"), "disponibilitate: un fișier vechi primește D.avail")

        salt = b"0123456789abcdef"
        auth = {"salt": base64.b64encode(salt).decode(), "hash": base64.b64encode(hashlib.pbkdf2_hmac("sha256", b"parola", salt, 1000, dklen=32)).decode(), "iter": 1000, "v": "1"}
        d = admin_get()
        d["me"] = "alex"
        d["team"] = [{"id": "alex", "name": "Alex", "loc": "Timișoara", "cap": 40, "login": "alex"},
                     {"id": "vlad", "name": "Vlad", "loc": "Timișoara", "cap": 40, "login": "vlad", "auth": auth},
                     {"id": "bogdan", "name": "Bogdan", "loc": "Timișoara", "cap": 40, "login": "bogdan", "auth": dict(auth, v="2")}]
        d["booking"].update(enabled=True, buffer=0, horizon=30, notice=0, days=[{"on": True, "start": "09:00", "end": "18:00"} for _ in range(7)])
        for t in d["booking"]["types"]:
            t["people"] = ["vlad"]
        d["events"] = []
        admin_put(d)
        adm.reload()
        adm.wait_for_selector("#app:not([hidden])")

        target = dt.date.today() + dt.timedelta(days=3)
        wk = (target - dt.timedelta(days=target.weekday())).isoformat()
        week_now = (dt.date.today() - dt.timedelta(days=dt.date.today().weekday())).isoformat()
        days = [{"on": False} for _ in range(7)]
        days[target.weekday()] = {"on": True, "start": "14:00", "end": "16:00"}

        def opener_for(user):
            op = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor())
            op.open(urllib.request.Request(pub("/p/api/login"), data=json.dumps({"user": user, "pass": "parola"}).encode(), headers={"Content-Type": "application/json"}), timeout=5)
            return op

        def post(op, body, ctype="application/json"):
            req = urllib.request.Request(pub("/p/api/disponibilitate"), data=json.dumps(body).encode(), headers={"Content-Type": ctype}, method="POST")
            try:
                with op.open(req, timeout=5) as r:
                    return r.status, json.load(r)
            except urllib.error.HTTPError as e:
                return e.code, None

        anon = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        check(post(anon, {"week": wk, "days": days})[0] == 401, "disponibilitate: fără login nu se poate trimite")
        vlad = opener_for("vlad")
        check(post(vlad, {"week": wk, "days": days}, "text/plain")[0] == 415, "disponibilitate: refuză formularele de pe alt site")
        check(post(vlad, {"week": "2020-01-06", "days": days})[0] == 400, "disponibilitate: doar săptămâna asta și următoarea")
        bad = [dict(x) for x in days]
        bad[target.weekday()] = {"on": True, "start": "16:00", "end": "14:00"}
        check(post(vlad, {"week": wk, "days": bad})[0] == 400, "disponibilitate: ora de final după cea de început")
        code, r = post(vlad, {"week": wk, "days": days, "note": "doar <b>online</b>"})
        check(code == 200 and r["avail"][wk]["days"][target.weekday()] == {"on": True, "start": "14:00", "end": "16:00"}, "disponibilitate: colaboratorul își trimite săptămâna")

        me = json.load(vlad.open(pub("/p/api/me"), timeout=5))
        check(set(me["avail"]) == {wk}, "disponibilitate: portalul îi arată doar disponibilitatea lui")
        bogdan = opener_for("bogdan")
        me_b = json.load(bogdan.open(pub("/p/api/me"), timeout=5))
        check(me_b["avail"] == {}, "disponibilitate: alt colaborator nu vede disponibilitatea lui Vlad")
        check(status(f"http://127.0.0.1:{ADMIN}/api/disponibilitate") == 403, "disponibilitate: API-ul admin cere antetul aplicației")
        check(status(pub("/api/disponibilitate"), {"X-Cadru": "1"}) != 200, "disponibilitate: portalul nu expune disponibilitatea tuturor")

        # pagina de rezervări respectă intervalul
        code, sl = http(pub("/b/api/slots?type=call"))
        times = next((x["times"] for x in sl["days"] if x["date"] == target.isoformat()), [])
        check(times and times[0] == "14:00" and times[-1] == "15:30", f"disponibilitate: în ziua trecută apar doar orele 14–16 ({times[:3]}…)")
        other = [x for x in sl["days"] if wk <= x["date"] <= (dt.date.fromisoformat(wk) + dt.timedelta(days=6)).isoformat() and x["date"] != target.isoformat()]
        check(not other, "disponibilitate: zilele bifate ca indisponibile nu apar pe pagina de rezervări")
        check(book(type="call", date=target.isoformat(), start="10:00", name="Ana", email="ana@x.ro")[0] == 409, "disponibilitate: o rezervare în afara intervalului e refuzată")
        check(book(type="call", date=target.isoformat(), start="14:30", name="Ana", email="ana@x.ro")[0] == 200, "disponibilitate: o rezervare în interval trece")

        # tab-ul lui Alex are o copie veche: salvarea lui nu șterge disponibilitatea
        stale = adm.evaluate("JSON.parse(JSON.stringify(D))")
        stale["avail"] = {}
        admin_put(stale)
        check(admin_get().get("avail", {}).get("vlad", {}).get(wk), "disponibilitate: o salvare din aplicație nu o șterge")

        # Alex o vede în aplicație: pe cardul din Echipă și la programare
        adm.evaluate("availPoll()")
        adm.wait_for_function("D.avail&&D.avail.vlad")
        if wk == week_now:
            adm.evaluate("go('echipa')")
            check(adm.locator(".avwk").count() == 1 and "Disponibilitate" in adm.inner_text(".team"), "disponibilitate: apare pe cardul lui Vlad în Echipă")
        ok_in = adm.evaluate(f"availMiss('vlad',{{date:'{target.isoformat()}',start:'14:00',end:'15:00'}})")
        ko = adm.evaluate(f"availMiss('vlad',{{date:'{target.isoformat()}',start:'10:00',end:'11:00'}})")
        check(ok_in == "" and "14:00–16:00" in ko, "disponibilitate: programarea în afara intervalului e semnalată")
        adm.evaluate(f"openEvent({{title:'Test',type:'intalnire',date:'{target.isoformat()}',start:'10:00',end:'11:00',loc:'Online',people:['vlad']}})")
        check("În afara disponibilității" in adm.inner_text("#conflict") and adm.inner_text("#ev-save").strip() == "Salvează oricum", "disponibilitate: fereastra de programare avertizează")
        adm.evaluate("closeModal()")
        check(not errs, "disponibilitate: aplicația fără erori" + ("" if not errs else ": " + " | ".join(errs[:5])))

        # portalul, pe telefon, în ambele teme
        for scheme in ("light", "dark"):
            pc = b.new_context(viewport={"width": 390, "height": 844}, color_scheme=scheme)
            aspect(pc, scheme == "light")
            pg = pc.new_page()
            perr = []
            watch(pg, perr, "portal")
            pg.goto(pub("/"))
            for _ in range(3):  # formularul de login poate apărea înainte să fie gata pagina
                pg.fill("#p-user", "bogdan")
                pg.fill("#p-pass", "parola")
                pg.click("#p-go")
                try:
                    pg.wait_for_selector("#portal:not([hidden]) .tabs", timeout=5000)
                    break
                except Exception:
                    pass
            check(pg.locator(".avnudge").count() == 1, f"portal {scheme}: îl roagă să-și treacă disponibilitatea")
            pg.click("[data-a=p-tab][data-tab=disp]")
            pg.wait_for_selector(".avform")
            check(pg.locator(".avrow").count() == 7, f"portal {scheme}: șapte zile de completat")
            check(pg.evaluate("document.documentElement.scrollWidth") <= 390, f"portal {scheme}: fără scroll orizontal pe telefon")
            pg.click("[data-a=p-avw][data-n='1']")
            nxt = (dt.date.fromisoformat(week_now) + dt.timedelta(days=7)).isoformat()
            check(pg.evaluate("PT.avw") == nxt, f"portal {scheme}: trece la săptămâna viitoare")
            pg.locator(".avrow").nth(6).locator("input[type=checkbox]").check()
            pg.fill("#av-note", "test")
            pg.click("[data-a=p-av-save]")
            pg.wait_for_function(f"D.avail&&D.avail['{nxt}']")
            saved = admin_get()["avail"]["bogdan"][nxt]
            check(saved["days"][6]["on"] is True and saved["days"][0]["on"] is True and saved["note"] == "test", f"portal {scheme}: disponibilitatea ajunge în datele studioului")
            check(not perr, f"portal {scheme}: fără erori" + ("" if not perr else ": " + " | ".join(perr[:5])))
            pc.close()
        for scheme in ("light", "dark"):
            mc = b.new_context(viewport={"width": 390, "height": 844}, color_scheme=scheme)
            aspect(mc, scheme == "light")
            mp = mc.new_page()
            mp.goto(f"http://127.0.0.1:{ADMIN}/")
            mp.wait_for_selector("#app:not([hidden])")
            mp.evaluate("availPoll().then(()=>go('echipa'))")
            time.sleep(0.4)
            check(mp.evaluate("document.documentElement.scrollWidth") <= 390, f"Echipă {scheme}: fără scroll orizontal pe telefon")
            mc.close()
        b.close()
    finally:
        srv.terminate()
        srv.wait(timeout=5)
        shutil.rmtree(tmp, ignore_errors=True)


def test_security(pw):
    """Reparațiile din auditul de securitate: ANAF, cereri stricate la login, cereri neconfirmate, link iCal."""
    tmp, srv = start_server()
    b = pw.chromium.launch()
    try:
        for _ in range(50):
            if status(f"http://127.0.0.1:{ADMIN}/api/ping", {"X-Cadru": "1"}) == 200:
                break
            time.sleep(0.1)
        # /anaf: o pagină de pe alt site nu poate trimite antetul aplicației
        check(http(f"http://127.0.0.1:{ADMIN}/anaf", "POST", b"x", {"Content-Type": "text/plain"})[0] == 403, "securitate: /anaf cere antetul X-Cadru")
        check(http(f"http://127.0.0.1:{ADMIN}/anaf", "POST", b"x", {"X-Cadru": "1"})[0] == 400, "securitate: /anaf merge cu antetul aplicației")

        # login: lungime negativă sau corp prea mare, refuzate imediat
        s = socket.create_connection(("127.0.0.1", PORTAL), timeout=5)
        s.sendall(b"POST /p/api/login HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\nContent-Length: -1\r\n\r\n{")
        try:
            first = s.recv(40)
        except socket.timeout:
            first = b""
        s.close()
        check(first.startswith(b"HTTP/1.0 400"), "securitate: login refuză o lungime negativă, fără să aștepte")
        check(http(pub("/p/api/login"), "POST", b"{" + b" " * 5000 + b"}")[0] == 400, "securitate: login refuză un corp mai mare de 4 KB")

        ctx = b.new_context(viewport={"width": 1400, "height": 900})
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
        d["me"] = "alex"
        d["team"] = [{"id": "alex", "name": "Alex", "loc": "Timișoara", "cap": 40, "login": "alex"},
                     {"id": "vlad", "name": "Vlad Pop", "loc": "Timișoara", "cap": 40}]
        d["booking"].update(enabled=True, buffer=0, horizon=30, notice=0, days=[{"on": True, "start": "08:00", "end": "20:00"} for _ in range(7)])
        for t in d["booking"]["types"]:
            t["people"] = ["alex"] if t["id"] == "call" else ["vlad"]
        d["events"] = []
        admin_put(d)
        adm.reload()
        adm.wait_for_selector("#app:not([hidden])")

        # ANAF din aplicație: cererea către serverul local are antetul
        seen = []
        adm.route("**/anaf", lambda r: (seen.append(r.request.headers.get("x-cadru")), r.fulfill(status=200, content_type="application/json", body='{"found":[],"notFound":[1]}')))
        adm.evaluate("anafLookup('14399840').catch(()=>{})")
        adm.wait_for_timeout(300)
        check(seen == ["1"], f"securitate: aplicația trimite X-Cadru la /anaf ({seen})")

        # cererile „de confirmat” au plafon pe zi; cele confirmate automat merg în continuare
        codes = []
        for i in range(12):
            day = (dt.date.today() + dt.timedelta(days=1 + i)).isoformat()
            codes.append(book(type="sesiune", city="Timișoara", date=day, start="10:00", name="Spam", email=f"s{i}@x.ro")[0])
        check(codes[:10] == [200] * 10 and codes[10:] == [429, 429], f"securitate: maximum 10 cereri neconfirmate pe zi ({codes})")
        day = (dt.date.today() + dt.timedelta(days=2)).isoformat()
        check(book(type="call", date=day, start="15:00", name="Client", email="real@x.ro")[0] == 200, "securitate: o rezervare confirmată automat trece și după plafon")

        # iCal: linkul se schimbă la fiecare parolă nouă, iar cel vechi nu mai merge
        def set_access():
            adm.evaluate("A.access({id:'vlad'})")
            adm.fill("#acc-user", "vlad")
            adm.fill("#acc-pass", "parola-lunga-1")
            adm.click("[data-a=acc-save]")
            adm.wait_for_function("UI.modal&&UI.modal.done")
            msg = adm.input_value("#acc-msg")
            adm.evaluate("closeModal();saveNow()")
            time.sleep(0.4)
            return next(t for t in admin_get()["team"] if t["id"] == "vlad")["icalToken"], msg
        tok1, msg1 = set_access()
        check(status(pub(f"/p/ical/{tok1}.ics")) == 200, "securitate: linkul iCal merge după acordarea accesului")
        tok2, msg2 = set_access()
        check(tok1 != tok2 and status(pub(f"/p/ical/{tok1}.ics")) == 404 and status(pub(f"/p/ical/{tok2}.ics")) == 200, "securitate: parola nouă face un link iCal nou și îl oprește pe cel vechi")
        check("linkul vechi nu mai merge" in msg2 and "linkul vechi" not in msg1, "securitate: mesajul pentru colaborator spune că trebuie să se reaboneze")
        check(not errs, "securitate: aplicația fără erori" + ("" if not errs else ": " + " | ".join(errs[:3])))
        b.close()
    finally:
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
    pg.evaluate("UI.setTab='auto';go('setari');A['crule-new']()")
    check(pg.locator(".rule .switch").count() == 5 and pg.locator("#rf-when").count() == 1, "MVP: automatizările se pot personaliza și în demo")
    pg.evaluate("closeModal()")
    pg.evaluate("go('echipa')")
    check(pg.locator(".avwk").count() >= 1, "MVP: disponibilitatea apare în Echipă")
    pg.evaluate("A['demo-portal']({id:'radu'});A['p-tab']({tab:'disp'})")
    pg.click("[data-a=p-av-save]")
    pg.wait_for_function("DEMO_ADMIN.avail.radu")
    pg.evaluate("A['demo-portal-exit']()")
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
        test_automations(pw)
        test_availability(pw)
        test_security(pw)
        test_mvp(pw)
    print()
    print("Totul e în regulă." if not fails else f"{len(fails)} verificări au eșuat.")
    sys.exit(1 if fails else 0)
