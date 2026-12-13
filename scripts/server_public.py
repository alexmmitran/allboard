#!/usr/bin/env python3
"""Serverul public pentru Railway: site-ul de prezentare sau demo-ul MVP. Doar fișiere statice.

Pe Railway sunt două servicii din același repo, alese cu ALLBOARD_SERVICIU:

    site (implicit)   python3 scripts/build_site.py, apoi servește dist/site/ la /
    demo              python3 mvp/build_mvp.py, apoi servește dist/allboard-mvp-preview.html la /
                      (date fictive, noindex; /demo/ duce tot la /)

    PORT=8080 python3 scripts/server_public.py                          # site-ul
    ALLBOARD_SERVICIU=demo PORT=8081 python3 scripts/server_public.py   # demo-ul

/healthz răspunde „ok” la amândouă, pentru verificarea Railway.

Aici NU rulează aplicația reală (app/allboard_server.py) și nu există date reale.
Toate fișierele se încarcă în memorie la pornire, deci nu se poate citi nimic din afara lor.
Doar biblioteca standard Python, ca restul repo-ului.
"""
import gzip
import http.server
import mimetypes
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / 'dist'
SITE = DIST / 'site'
DEMO = DIST / 'allboard-mvp-preview.html'
SERVICIU = (os.environ.get('ALLBOARD_SERVICIU') or 'site').strip().lower()

COMPRIMABILE = ('text/', 'application/javascript', 'application/json', 'application/xml', 'image/svg+xml')
ANTETE_COMUNE = {
    'X-Content-Type-Options': 'nosniff',
    'Referrer-Policy': 'strict-origin-when-cross-origin',
    'X-Frame-Options': 'SAMEORIGIN',
    'Strict-Transport-Security': 'max-age=31536000',
}


def tip(path):
    t = mimetypes.guess_type(str(path))[0] or 'application/octet-stream'
    if t.startswith('text/') or t in ('application/javascript', 'application/json', 'application/xml', 'image/svg+xml'):
        t += '; charset=utf-8'
    return t


def intrare(path, extra=None):
    corp = path.read_bytes()
    t = tip(path)
    gz = gzip.compress(corp, 9) if t.startswith(COMPRIMABILE) and len(corp) > 1024 else None
    antete = {'Content-Type': t}
    # CSS/JS au ?v=<hash> în link, fonturile și imaginile se schimbă rar; paginile se reverifică mereu.
    if '/assets/' in path.as_posix():
        antete['Cache-Control'] = 'public, max-age=604800'
    else:
        antete['Cache-Control'] = 'no-cache'
    antete.update(extra or {})
    return {'corp': corp, 'gz': gz, 'antete': antete}


def incarca_demo():
    if not DEMO.exists():
        raise SystemExit('Lipsește demo-ul construit. Rulează întâi: python3 mvp/build_mvp.py')
    # Demo-ul nu se indexează în Google: e pentru linkul trimis investitorilor și butonul de pe site.
    return {'/': intrare(DEMO, {'X-Robots-Tag': 'noindex'})}, None


def incarca():
    if SERVICIU == 'demo':
        return incarca_demo()
    if SERVICIU != 'site':
        raise SystemExit(f'ALLBOARD_SERVICIU necunoscut: {SERVICIU!r} (merge „site” sau „demo”)')
    if not (SITE / 'index.html').exists():
        raise SystemExit('Lipsește site-ul construit. Rulează întâi: python3 scripts/build_site.py')
    fisiere = {}
    for f in SITE.rglob('*'):
        if f.is_file() and f.name != '.DS_Store':
            rel = '/' + f.relative_to(SITE).as_posix()
            fisiere[rel] = intrare(f)
            if f.name == 'index.html':
                fisiere[rel[:-len('index.html')]] = fisiere[rel]
    pagina_404 = fisiere.get('/404.html')
    return fisiere, pagina_404


FISIERE, PAGINA_404 = {}, None


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = 'Allboard'
    sys_version = ''

    def _trimite(self, cod, e, cu_corp):
        corp = e['corp']
        antete = dict(ANTETE_COMUNE, **e['antete'])
        if e['gz'] and 'gzip' in (self.headers.get('Accept-Encoding') or ''):
            corp = e['gz']
            antete['Content-Encoding'] = 'gzip'
        if e['gz']:
            antete['Vary'] = 'Accept-Encoding'
        self.send_response(cod)
        for k, v in antete.items():
            self.send_header(k, v)
        self.send_header('Content-Length', str(len(corp)))
        self.end_headers()
        if cu_corp:
            self.wfile.write(corp)

    def _redirect(self, catre):
        self.send_response(301)
        self.send_header('Location', catre)
        self.send_header('Content-Length', '0')
        self.end_headers()

    def _raspunde(self, cu_corp):
        cale = self.path.split('?', 1)[0].split('#', 1)[0]
        if cale == '/healthz':
            self._trimite(200, {'corp': b'ok', 'gz': None,
                                'antete': {'Content-Type': 'text/plain', 'Cache-Control': 'no-store'}}, cu_corp)
            return
        if SERVICIU == 'demo' and cale in ('/demo', '/demo/'):
            self._redirect('/')
            return
        e = FISIERE.get(cale)
        if e:
            self._trimite(200, e, cu_corp)
            return
        # /preturi → /preturi/ (paginile sunt foldere cu index.html)
        if not cale.endswith('/') and (cale + '/') in FISIERE:
            q = self.path[len(cale):]
            self._redirect(cale + '/' + q)
            return
        if PAGINA_404:
            self._trimite(404, PAGINA_404, cu_corp)
        else:
            self._trimite(404, {'corp': b'Pagina nu exista', 'gz': None,
                                'antete': {'Content-Type': 'text/plain'}}, cu_corp)

    def do_GET(self):
        self._raspunde(True)

    def do_HEAD(self):
        self._raspunde(False)

    def log_message(self, fmt, *args):
        # Railway păstrează jurnalul; fără IP-uri, doar cererea și codul.
        print(f'{self.command} {self.path.split("?", 1)[0]} {args[1] if len(args) > 1 else ""}', flush=True)


def main():
    global FISIERE, PAGINA_404
    FISIERE, PAGINA_404 = incarca()
    port = int(os.environ.get('PORT', '8080'))
    host = os.environ.get('HOST', '0.0.0.0')
    srv = http.server.ThreadingHTTPServer((host, port), Handler)
    print(f'Allboard public ({SERVICIU}): {len(FISIERE)} căi, pe http://{host}:{port}/', flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
