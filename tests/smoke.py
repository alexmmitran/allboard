#!/usr/bin/env python3
"""Test rapid pentru Allboard: serverul, aplicația (ambele tipuri de business) și MVP-ul demo.

Rulează:  python3 tests/smoke.py
Cere:     pip install playwright && python3 -m playwright install chromium

Serverul de test pornește pe alte porturi (18787/18788), într-un folder temporar,
deci nu atinge Allboard-ul pornit pe laptop și nici datele reale.
"""
import os
import shutil
import subprocess
import sys
import tempfile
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


def test_server_and_app(pw):
    tmp = tempfile.mkdtemp(prefix="allboard-test-")
    for f in ("Allboard.html", "allboard_server.py"):
        shutil.copy(os.path.join(ROOT, "app", f), tmp)
    env = dict(os.environ, ALLBOARD_ADMIN_PORT=str(ADMIN), ALLBOARD_PORTAL_PORT=str(PORTAL))
    srv = subprocess.Popen([sys.executable, "-I", os.path.join(tmp, "allboard_server.py"), "--no-browser"],
                           cwd=tmp, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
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
    check(not errs, "MVP: toți pașii demo fără erori" + ("" if not errs else ": " + " | ".join(errs[:5])))

    m = b.new_page(viewport={"width": 390, "height": 844})
    m.goto(url)
    m.wait_for_selector("#app:not([hidden])")
    check(m.evaluate("document.documentElement.scrollWidth") <= 390, "MVP: fără scroll orizontal pe telefon")
    b.close()


if __name__ == "__main__":
    with sync_playwright() as pw:
        test_server_and_app(pw)
        test_mvp(pw)
    print()
    print("Totul e în regulă." if not fails else f"{len(fails)} verificări au eșuat.")
    sys.exit(1 if fails else 0)
