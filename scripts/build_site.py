#!/usr/bin/env python3
"""Construiește site-ul public Allboard din site/ în dist/site/.

    python3 scripts/build_site.py            # construiește
    python3 scripts/build_site.py --serve    # construiește și îl deschide la http://127.0.0.1:8800

Paginile din site/src/ conțin doar conținutul. Scriptul adaugă head-ul, header-ul și footer-ul
din site/src/_partials/, pune datele firmei din constantele de mai jos și copiază fișierele
din site/assets/. La final scrie site/DE-COMPLETAT.md cu tot ce mai e de completat.

Doar biblioteca standard Python, ca restul repo-ului.
"""
import hashlib
import http.server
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
FIRMA = '[Allboard SRL]'
CUI = '[CUI]'
EMAIL = 'ro.allboard@gmail.com'
FORM_ENDPOINT = ''   # adresa /exec a Apps Script-ului din site/forms/inscriere_beta.gs
DEMO_URL = os.environ.get('ALLBOARD_DEMO_URL', '')   # gol = butonul „Încearcă demo-ul” e ascuns
# aplicația: butoanele de beta și de prețuri duc la înscrierea de acolo (contul așteaptă până îl activează Alex)
APP_URL = (os.environ.get('ALLBOARD_APP_URL') or 'https://app.allboard.ro').rstrip('/')

CONSTANTE = {'DOMENIU': DOMENIU, 'FIRMA': FIRMA, 'CUI': CUI, 'EMAIL': EMAIL,
             'FORM_ENDPOINT': FORM_ENDPOINT, 'DEMO_URL': DEMO_URL,
             'INSCRIERE': APP_URL + '/inregistrare', 'INTRA': APP_URL + '/intra'}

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


def construieste_pagina(meta, corp, partials, versiune):
    activ = meta.get('activ', '')
    valori = dict(CONSTANTE)
    valori.update({
        'titlu': meta['titlu'],
        'descriere': meta['descriere'],
        'url': DOMENIU + meta['cale'],
        'robots': '<meta name="robots" content="noindex">\n' if meta.get('indexare') == 'nu' else '',
        'versiune': versiune,
        'header_clasa': ' header-wrap--dark' if meta.get('header') == 'închis' else '',
        'footer_clasa': 'footer--border' if meta.get('footer') == 'bordură' else '',
        'logo_href': '#top' if meta.get('logo') == 'sus' else '/',
        'logo_eticheta': 'Allboard, începutul paginii' if meta.get('logo') == 'sus' else 'Allboard, pagina principală',
    })
    for cheie in ('cum-functioneaza', 'pentru-cine', 'preturi', 'beta'):
        valori['activ:' + cheie] = ' aria-current="page"' if cheie == activ else ''

    # Butonul de demo rămâne doar dacă există un link de demo.
    if DEMO_URL:
        corp = corp.replace('<!--demo-->', '').replace('<!--/demo-->', '')
    else:
        corp = re.sub(r'\s*<!--demo-->.*?<!--/demo-->', '', corp, flags=re.S)

    html = (partials['head'] + '<body>\n' + partials['header'] +
            '<main id="continut" tabindex="-1">\n' + corp.strip() + '\n</main>\n' +
            partials['footer'] + '</body>\n</html>\n')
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
    rows.append('- **Paginile legale** (`/confidentialitate/`, `/termeni/`): ciorne, marcate ca atare și '
                'ascunse de motoarele de căutare (`noindex`). Nu se publică fără verificarea unui jurist.')
    return '\n'.join(rows) + '\n'


def construieste():
    partials = {n: (SRC / '_partials' / f'{n}.html').read_text(encoding='utf-8')
                for n in ('head', 'header', 'footer')}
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
