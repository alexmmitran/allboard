#!/usr/bin/env python3
"""Test pentru site-ul public Allboard: paginile, meniul de pe telefon și legăturile spre înscriere.

Rulează:  python3 tests/site_smoke.py
Cere:     pip install playwright && python3 -m playwright install chromium

Construiește site-ul cu scripts/build_site.py, îl servește local pe un port liber și îl verifică.
La final face capturi ale fiecărei pagini (1440 și 390 px) în dist/site-screenshots/,
ca să le poți privi pe toate deodată.
"""
import http.server
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from functools import partial
from urllib.parse import parse_qs, urlparse

from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "dist", "site")
SHOTS = os.path.join(ROOT, "dist", "site-screenshots")
PAGES = ["/", "/cum-functioneaza/", "/pentru-cine/", "/preturi/", "/beta/",
         "/confidentialitate/", "/termeni/", "/404.html"]
MAIN_PAGES = PAGES[:5]
FAKE_ENDPOINT = "https://script.google.com/macros/s/test/exec"
fails = []
NOPROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def check(ok, what):
    print(("OK   " if ok else "FAIL ") + what)
    if not ok:
        fails.append(what)


def status(url):
    try:
        with NOPROXY.open(url, timeout=5) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except (urllib.error.URLError, OSError):
        return 0


def serve():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

    handler = partial(Quiet, directory=OUT)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{port}"


def watch(page, errs, external, base):
    page.on("pageerror", lambda e: errs.append(str(e)))
    page.on("console", lambda m: m.type == "error" and errs.append(m.text))
    page.on("request", lambda r: not r.url.startswith((base, "data:")) and r.url != FAKE_ENDPOINT
            and external.append(r.url))


def test_pages(b, base):
    page_errs, external, broken, dc_links, meta_bad, h1_bad, scroll_bad = {}, [], set(), set(), [], [], []
    internal, left, img_bad = set(), [], set()
    for w in (1440, 1024, 390):
        for path in PAGES:
            pg = b.new_page(viewport={"width": w, "height": 900})
            errs = []
            watch(pg, errs, external, base)
            pg.goto(base + path)
            pg.evaluate("document.fonts.ready")
            if errs:
                page_errs[f"{path} @{w}"] = errs[:3]
            if w == 1440:
                info = pg.evaluate("""() => ({
                    h1: document.querySelectorAll('h1').length,
                    title: document.title,
                    desc: (document.querySelector('meta[name=description]')||{}).content || '',
                    canon: (document.querySelector('link[rel=canonical]')||{}).href || '',
                    links: [...document.querySelectorAll('a[href]')].map(a => a.getAttribute('href')),
                    ids: [...document.querySelectorAll('[id]')].map(e => e.id),
                })""")
                if info["h1"] != 1:
                    h1_bad.append(f"{path} are {info['h1']}")
                if not (info["title"] and info["desc"] and info["canon"]):
                    meta_bad.append(path)
                for href in info["links"]:
                    if ".dc.html" in href:
                        dc_links.add(f"{path} → {href}")
                    if href.startswith("#"):
                        if href != "#" and href[1:] not in info["ids"]:
                            broken.add(f"{path} → {href}")
                    elif href.startswith("/"):
                        internal.add(href.split("#")[0])
                if path in MAIN_PAGES:
                    text = pg.evaluate("document.body.innerText")
                    left += [f"{path} {x}" for x in re.findall(r"\[[^\[\]\n]{2,200}\]", text)]
            sw = pg.evaluate("document.documentElement.scrollWidth")
            if sw > w:
                scroll_bad.append(f"{path} ({sw}px la {w})")
            pg.evaluate("document.querySelectorAll('img').forEach(i => { i.loading = 'eager' })")
            pg.wait_for_load_state("networkidle")
            img_bad.update(pg.evaluate("[...document.images].filter(i => !i.naturalWidth || !i.alt).map(i => i.src)"))
            pg.close()
    for href in sorted(internal):
        if status(base + href) != 200:
            broken.add(href)

    check(not page_errs, "paginile se încarcă fără erori în consolă" + ("" if not page_errs else f": {page_errs}"))
    check(not h1_bad, "fiecare pagină are exact un <h1>" + ("" if not h1_bad else f": {h1_bad}"))
    check(not meta_bad, "fiecare pagină are title, meta description și canonical" + ("" if not meta_bad else f": {meta_bad}"))
    check(not scroll_bad, "fără scroll orizontal la 390, 1024 și 1440 px" + ("" if not scroll_bad else f": {scroll_bad}"))
    check(not broken, "toate linkurile interne duc la pagini existente" + ("" if not broken else f": {sorted(broken)}"))
    check(not left, "niciun text de completat [ … ] pe paginile principale" + ("" if not left else f": {left}"))
    check(not img_bad, "toate imaginile se încarcă și au descriere" + ("" if not img_bad else f": {sorted(img_bad)}"))
    check(not dc_links, "niciun link spre .dc.html" + ("" if not dc_links else f": {sorted(dc_links)}"))
    check(not external, "nu se încarcă nimic de pe servere externe" + ("" if not external else f": {sorted(set(external))[:5]}"))
    check(status(base + "/sitemap.xml") == 200 and status(base + "/robots.txt") == 200, "sitemap.xml și robots.txt există")
    html = open(os.path.join(OUT, "index.html"), encoding="utf-8").read()
    try:
        bloc = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
        date = {x["@type"]: x for x in json.loads(bloc.group(1))["@graph"]}
        oferte = [(o["name"], o["price"]) for o in date["SoftwareApplication"]["offers"]]
        preturi = open(os.path.join(OUT, "preturi", "index.html"), encoding="utf-8").read()
        afisate = re.findall(r'<div class="plan[^"]*"><h2>([^<]+)</h2>.*?<p class="p">(\d+) €', preturi)
        ok = "Organization" in date and "WebSite" in date and len(oferte) == 3 and oferte == afisate
    except (AttributeError, KeyError, ValueError):
        ok = False
    check(ok, "datele structurate de pe prima pagină sunt valide și au prețurile de pe /preturi/")
    check("[link demo]" not in html and "{{" not in html, "fără valori necompletate de tip {{…}} sau [link demo] în pagini")


def test_menu(b, base):
    pg = b.new_page(viewport={"width": 390, "height": 844})
    pg.goto(base + "/preturi/")
    t = pg.locator(".nav-toggle")
    links = pg.locator("#meniu-principal")
    ok = t.is_visible() and pg.locator(".nav-cta").is_visible() and not links.is_visible()
    t.click()
    ok = ok and t.get_attribute("aria-expanded") == "true" and links.is_visible()
    ok = ok and pg.locator('#meniu-principal a[aria-current="page"]').inner_text() == "Prețuri"
    pg.keyboard.press("Escape")
    ok = ok and t.get_attribute("aria-expanded") == "false" and not links.is_visible()
    t.click()
    pg.locator("#meniu-principal a", has_text="Cum funcționează").click()
    pg.wait_for_url("**/cum-functioneaza/")
    check(ok, "meniul de pe telefon se deschide și se închide, cu aria-expanded corect")
    pg.close()

    pg = b.new_page(viewport={"width": 1280, "height": 800})
    pg.goto(base + "/")
    check(not pg.locator(".nav-toggle").is_visible() and pg.locator("#meniu-principal").is_visible(),
          "pe desktop meniul e afișat întreg, fără butonul „Meniu”")
    pg.close()


def test_signup_links(b, base):
    """Butoanele de beta și de pachete duc la înscrierea din aplicație (app.allboard.ro/inregistrare)."""
    pg = b.new_page(viewport={"width": 1280, "height": 900})
    app = "https://app.allboard.ro"
    pg.goto(base + "/preturi/")
    hrefs = pg.eval_on_selector_all("a.btn--card", "els => els.map(e => e.getAttribute('href'))")
    check(hrefs == [f"{app}/inregistrare?pachet={p}" for p in ("start", "echipa", "agentie")],
          f"prețuri: fiecare pachet duce la înscriere cu pachetul ales ({hrefs})")
    for path in ("/", "/beta/"):
        pg.goto(base + path)
        check(pg.locator("form[data-form]").count() == 0, f"{path}: fără formularul vechi (înscrierea e în aplicație)")
        check(pg.locator(f'a[href="{app}/inregistrare?mod=beta"]').count() >= 1, f"{path}: butonul „Creează contul” duce la înscriere")
    check(pg.locator(f'header a[href="{app}/intra"]').count() == 1, "meniul are „Intră în cont”")
    left = []
    for path in MAIN_PAGES + ["/404.html"]:
        pg.goto(base + path)
        left += [path + " " + h for h in pg.eval_on_selector_all("a", "els => els.map(e => e.getAttribute('href'))")
                 if h and ("script.google" in h)]
    check(not left, f"nicio legătură spre formularul vechi ({left})")
    pg.close()


def test_steps(b, base):
    """Pașii din prima pagină: apeși pe unul și apare ecranul lui."""
    pg = b.new_page(viewport={"width": 1280, "height": 900})
    pg.goto(base + "/")
    pg.locator(".steps button", has_text="Bani").click()
    pg.wait_for_function("document.getElementById('ecran-pas').complete")
    on = pg.locator('.steps button[aria-pressed="true"]')
    ok = on.count() == 1 and "Bani" in on.inner_text()
    ok = ok and pg.locator("#ecran-pas").get_attribute("src").endswith("/financiar.jpg")
    ok = ok and pg.evaluate("document.getElementById('ecran-pas').naturalWidth > 0")
    check(ok, "prima pagină: pasul apăsat arată ecranul lui")
    pg.close()


def screenshots(b, base):
    if os.path.exists(SHOTS):
        shutil.rmtree(SHOTS)
    os.makedirs(SHOTS)
    for w in (1440, 390):
        pg = b.new_page(viewport={"width": w, "height": 900})
        for path in MAIN_PAGES:
            pg.goto(base + path)
            pg.evaluate("document.fonts.ready")
            pg.evaluate("document.querySelectorAll('img').forEach(i => { i.loading = 'eager' })")
            pg.wait_for_load_state("networkidle")
            name = (path.strip("/") or "acasa") + f"-{w}.png"
            pg.screenshot(path=os.path.join(SHOTS, name), full_page=True)
        pg.close()
    print(f"     capturi în {os.path.relpath(SHOTS, ROOT)}/")


if __name__ == "__main__":
    r = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "build_site.py")], capture_output=True, text=True)
    check(r.returncode == 0, "site-ul se construiește" + ("" if r.returncode == 0 else ": " + r.stderr[-400:]))
    if r.returncode == 0:
        srv, base = serve()
        try:
            with sync_playwright() as pw:
                b = pw.chromium.launch()
                test_pages(b, base)
                test_menu(b, base)
                test_signup_links(b, base)
                test_steps(b, base)
                screenshots(b, base)
                b.close()
        finally:
            srv.shutdown()
    print()
    print("Totul e în regulă." if not fails else f"{len(fails)} verificări au eșuat.")
    sys.exit(1 if fails else 0)
