#!/usr/bin/env python3
"""Construiește site-ul public Allboard din site/ în dist/site/.

    python3 scripts/build_site.py            # construiește
    python3 scripts/build_site.py --serve    # construiește și îl deschide la http://127.0.0.1:8800

Paginile din site/src/ conțin doar conținutul. Scriptul adaugă head-ul, header-ul și footer-ul
din site/src/_partials/ (plus îndemnul de la final, dacă pagina are „final: …” în antet), pune datele firmei din constantele de mai jos și copiază fișierele
din site/assets/. La final scrie site/DE-COMPLETAT.md cu tot ce mai e de completat.

Doar biblioteca standard Python, ca restul repo-ului.
"""
import hashlib
import http.server
import json
import os
import re
import shutil
import sys
from functools import partial
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / 'site'
SRC = SITE / 'src'
OUT = ROOT / 'dist' / 'site'

# ---------- Date de completat (decizii pentru Alex) ----------
# Cât timp o valoare e între paranteze drepte, apare așa pe site și în site/DE-COMPLETAT.md.
# DOMENIU și DEMO_URL se pot schimba și din variabilele ALLBOARD_DOMENIU / ALLBOARD_DEMO_URL
# (le folosește Dockerfile-ul pentru Railway, vezi docs/deploy-railway.md).
DOMENIU = (os.environ.get('ALLBOARD_DOMENIU') or 'https://allboard.ro').rstrip('/')
# firma care răspunde de Allboard (datele din ANAF, 16 decembrie 2026); de schimbat când există SRL-ul Allboard
FIRMA = 'THE FILM CRU S.R.L.'
CUI = '38721900'
REGCOM = 'J2018000158357'
SEDIU = 'Str. Cerbului nr. 56, bl. A, ap. 2, cam. 1, sat Giroc, comuna Giroc, județul Timiș, 307220'
EMAIL = 'ro.allboard@gmail.com'
DEMO_URL = os.environ.get('ALLBOARD_DEMO_URL', '')   # gol = butonul „Încearcă demo-ul” e ascuns
# aplicația: butoanele de beta și de prețuri duc la înscrierea de acolo (contul așteaptă până îl activează Alex)
APP_URL = (os.environ.get('ALLBOARD_APP_URL') or 'https://app.allboard.ro').rstrip('/')

CONSTANTE = {'DOMENIU': DOMENIU, 'FIRMA': FIRMA, 'CUI': CUI, 'REGCOM': REGCOM, 'SEDIU': SEDIU, 'EMAIL': EMAIL,
             'DEMO_URL': DEMO_URL,
             'INSCRIERE': APP_URL + '/inregistrare', 'INTRA': APP_URL + '/intra'}

# Ce e Allboard, într-o frază. Aceeași peste tot: datele structurate, LinkedIn, directoare.
DEFINITIE = ('Allboard este un software românesc pentru studiouri video și foto, agenții de marketing, '
             'birouri de arhitectură și firme de evenimente. Leagă clienții, contractele, proiectele, '
             'echipa și facturile într-un singur loc.')

# Iconițele din carduri: {{ic:nume}} în pagini.
ICONITA = '<span class="ic"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="%s"></path></svg></span>'
ICONITE = {
    'timp': 'M12 7v5l3 2M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0',
    'document': 'M7 3h7l5 5v13H7zM14 3v5h5M10 13h6M10 17h4',
    'echipa': 'M9 11a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7M2.5 20c.5-4 3-6 6.5-6s6 2 6.5 6M16 4.5a3.5 3.5 0 0 1 0 6.5M18 14.5c2 .8 3.2 2.7 3.5 5.5',
    'bani': 'M3 6h18v12H3zM12 14.5a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5M6.5 9v0M17.5 15v0',
    'cutie': 'M4 8l8-4 8 4v8l-8 4-8-4zM4 8l8 4 8-4M12 12v8',
    'calendar': 'M4 6h16v14H4zM4 10h16M8 3v4M16 3v4',
    'mail': 'M3 6h18v12H3zM3 7l9 7 9-7',
}

PLACEHOLDER_RE = re.compile(r'\[([^\[\]<>{}\n]{2,200})\]')


def citeste_pagina(path):
    """Separă antetul (comentariul de la început, cu „cheie: valoare”) de conținut."""
    text = path.read_text(encoding='utf-8')
    m = re.match(r'\s*<!--(.*?)-->\s*', text, re.S)
    if not m:
        raise SystemExit(f'{path}: lipsește antetul <!-- titlu: … -->')
    meta = {}
    for line in m.group(1).strip().splitlines():
        if ':' in line:
            k, v = line.split(':', 1)
            meta[k.strip()] = v.strip()
    for cheie in ('titlu', 'descriere', 'cale'):
        if not meta.get(cheie):
            raise SystemExit(f'{path}: lipsește „{cheie}” din antet')
    return meta, text[m.end():]


def inlocuieste(text, valori):
    return re.sub(r'\{\{([\w:-]+)\}\}', lambda m: valori.get(m.group(1), m.group(0)), text)


def date_structurate(corp):
    """JSON-LD pentru prima pagină: cine e Allboard și ce vinde. Prețurile se iau din pachetele afișate."""
    pachete = re.findall(r'<div class="plan[^"]*"><h3>([^<]+)</h3>.*?<p class="p">(\d+) €', corp)
    if not pachete:
        raise SystemExit('Prima pagină: nu găsesc pachetele cu prețuri pentru datele structurate')
    firma = {'@id': DOMENIU + '/#organization'}
    date = {'@context': 'https://schema.org', '@graph': [
        {'@type': 'Organization', **firma, 'name': 'Allboard', 'url': DOMENIU + '/',
         'logo': DOMENIU + '/assets/img/apple-touch-icon.png', 'email': EMAIL, 'description': DEFINITIE},
        {'@type': 'WebSite', '@id': DOMENIU + '/#website', 'name': 'Allboard', 'url': DOMENIU + '/',
         'inLanguage': 'ro', 'publisher': firma},
        {'@type': 'SoftwareApplication', '@id': DOMENIU + '/#software', 'name': 'Allboard', 'url': DOMENIU + '/',
         'applicationCategory': 'BusinessApplication', 'operatingSystem': 'Web', 'inLanguage': 'ro',
         'description': DEFINITIE, 'publisher': firma,
         'offers': [{'@type': 'Offer', 'name': nume, 'price': pret, 'priceCurrency': 'EUR',
                     'url': DOMENIU + '/preturi/'} for nume, pret in pachete]},
    ]}
    text = json.dumps(date, ensure_ascii=False).replace('<', '\\u003c')
    return '<script type="application/ld+json">' + text + '</script>\n'


def construieste_pagina(meta, corp, partials, versiune):
    activ = meta.get('activ', '')
    valori = dict(CONSTANTE)
    valori.update({
        'titlu': meta['titlu'],
        'descriere': meta['descriere'],
        'url': DOMENIU + meta['cale'],
        'robots': '<meta name="robots" content="noindex">\n' if meta.get('indexare') == 'nu' else '',
        'versiune': versiune,
        'cta_titlu': meta.get('final', ''),
    })
    valori.update({'ic:' + nume: ICONITA % linii for nume, linii in ICONITE.items()})
    for cheie in ('cum-functioneaza', 'pentru-cine', 'preturi', 'beta'):
        valori['activ:' + cheie] = ' aria-current="page"' if cheie == activ else ''

    # Butonul de demo rămâne doar dacă există un link de demo.
    if DEMO_URL:
        corp = corp.replace('<!--demo-->', '').replace('<!--/demo-->', '')
    else:
        corp = re.sub(r'\s*<!--demo-->.*?<!--/demo-->', '', corp, flags=re.S)

    head = partials['head']
    if meta['cale'] == '/':
        head = head.replace('</head>', date_structurate(corp) + '</head>')
    html = (head + '<body>\n' + partials['header'] +
            '<main id="continut" tabindex="-1">\n' + corp.strip() + '\n</main>\n' +
            partials['footer'].replace('{{cta}}', partials['cta'] if meta.get('final') else '') + '</body>\n</html>\n')
    html = inlocuieste(html, valori)
    ramase = re.findall(r'\{\{[^}]*\}\}', html)
    if ramase:
        raise SystemExit(f'{meta["cale"]}: valori necompletate {sorted(set(ramase))}')
    return html


def cale_iesire(meta):
    cale = meta['cale']
    if cale.endswith('/'):
        return OUT / cale.lstrip('/') / 'index.html'
    return OUT / cale.lstrip('/')


def de_completat(pagini):
    """Lista placeholder-elor [ … ] rămase pe site, pe pagini, plus deciziile din constante."""
    gasite = {}
    for cale, html in pagini:
        vizibil = re.sub(r'<(script|style)\b.*?</\1>', '', html, flags=re.S)
        for m in PLACEHOLDER_RE.finditer(vizibil):
            gasite.setdefault('[' + m.group(1) + ']', [])
            if cale not in gasite['[' + m.group(1) + ']']:
                gasite['[' + m.group(1) + ']'].append(cale)

    rows = ['# De completat pe site', '',
            'Fișier generat de `scripts/build_site.py`. Nu-l edita de mână: completează valorile '
            'în pagini sau în constantele din scriptul de build, apoi reconstruiește site-ul.', '',
            '## Text care apare încă între paranteze drepte', '']
    if gasite:
        for ph, cai in sorted(gasite.items(), key=lambda x: (-len(x[1]), x[0])):
            rows.append(f'- `{ph}`: {", ".join(cai)}')
    else:
        rows.append('Nimic. Toate textele sunt completate.')

    rows += ['', '## Decizii din `scripts/build_site.py`', '']
    rows.append(f'- **Domeniul** (`DOMENIU`): acum `{DOMENIU}`. Se folosește în canonical, '
                'sitemap și imaginea de distribuire.')
    rows.append(f'- **Unde ajung înscrierile** (`APP_URL`): în aplicație, la `{APP_URL}/inregistrare`. '
                'Le vezi și le activezi în panoul `/dashboard`.')
    rows.append('- **Butonul „Încearcă demo-ul”** (`DEMO_URL`): ' +
                (f'`{DEMO_URL}`.' if DEMO_URL else '**ascuns**, până decizi dacă demo-ul devine public.'))
    rows.append('- **Paginile legale** (`/confidentialitate/`, `/termeni/`): de verificat de un jurist. Până atunci sunt '
                'ascunse de motoarele de căutare (`noindex`), iar termenii sunt marcați drept ciornă.')
    return '\n'.join(rows) + '\n'


def construieste():
    partials = {n: (SRC / '_partials' / f'{n}.html').read_text(encoding='utf-8')
                for n in ('head', 'header', 'footer', 'cta')}
    assets = SITE / 'assets'
    h = hashlib.sha1()
    for f in (assets / 'css' / 'site.css', assets / 'js' / 'site.js'):
        h.update(f.read_bytes())
    versiune = h.hexdigest()[:8]

    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)
    shutil.copytree(assets, OUT / 'assets', ignore=shutil.ignore_patterns('.DS_Store', 'LICENTA.txt'))
    for nume in ('robots.txt', 'sitemap.xml'):
        (OUT / nume).write_text(inlocuieste((SITE / nume).read_text(encoding='utf-8'), CONSTANTE), encoding='utf-8')

    pagini = []
    for path in sorted(SRC.rglob('*.html')):
        if '_partials' in path.parts:
            continue
        meta, corp = citeste_pagina(path)
        html = construieste_pagina(meta, corp, partials, versiune)
        dest = cale_iesire(meta)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(html, encoding='utf-8')
        pagini.append((meta['cale'], html))

    (SITE / 'DE-COMPLETAT.md').write_text(de_completat(pagini), encoding='utf-8')
    print(f'Site construit în {OUT.relative_to(ROOT)}/: {len(pagini)} pagini.')
    print('Lista cu ce mai e de completat: site/DE-COMPLETAT.md')


class _Handler(http.server.SimpleHTTPRequestHandler):
    def send_error(self, code, message=None, explain=None):
        if code == 404 and (OUT / '404.html').exists():
            body = (OUT / '404.html').read_bytes()
            self.send_response(404)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        super().send_error(code, message, explain)

    def log_message(self, *args):
        pass


def serveste(port=8800):
    handler = partial(_Handler, directory=str(OUT))
    with http.server.ThreadingHTTPServer(('127.0.0.1', port), handler) as srv:
        print(f'Site-ul e la http://127.0.0.1:{port}/ (Ctrl+C ca să oprești)')
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    construieste()
    if '--serve' in sys.argv:
        serveste()
