#!/usr/bin/env python3
"""Generează imaginile site-ului din logo, cu Playwright: og-image.png, favicon.png, apple-touch-icon.png.

    python3 scripts/site_imagini.py

Rulează-l doar când se schimbă logo-ul sau textul imaginii de distribuire.
Imaginile rezultate sunt în git, deci build-ul site-ului nu are nevoie de Playwright.
"""
import base64
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / 'site' / 'assets'
IMG = ASSETS / 'img'

SIMBOL = (IMG / 'favicon.svg').read_text(encoding='utf-8')
SIMBOL_PE_INCHIS = SIMBOL.replace('fill="#0E1B2C"', 'fill="#FFFFFF"')

def _font(nume):
    """Fontul ca data: URI, ca pagina generată să nu depindă de încărcarea unor fișiere locale."""
    return 'data:font/woff2;base64,' + base64.b64encode((ASSETS / 'fonts' / nume).read_bytes()).decode()


FONTURI = f'''
@font-face{{font-family:Outfit;font-weight:500 700;src:url({_font('outfit-latin.woff2')})}}
@font-face{{font-family:Outfit;font-weight:500 700;src:url({_font('outfit-latin-ext.woff2')});unicode-range:U+0100-02FF}}
@font-face{{font-family:'DM Mono';font-weight:500;src:url({_font('dmmono-500-latin.woff2')})}}
@font-face{{font-family:'DM Mono';font-weight:500;src:url({_font('dmmono-500-latin-ext.woff2')});unicode-range:U+0100-02FF}}
'''

OG = f'''<!doctype html><html><head><meta charset="utf-8"><style>{FONTURI}
body{{margin:0;width:1200px;height:630px;background:#0E1B2C;color:#fff;
  display:flex;flex-direction:column;justify-content:space-between;padding:72px 80px;box-sizing:border-box}}
.brand{{display:flex;align-items:center;gap:18px}}
.brand svg{{width:64px;height:64px}}
.brand span{{font-family:Outfit;font-weight:700;font-size:52px;letter-spacing:-.04em}}
.eyebrow{{font-family:'DM Mono';font-size:22px;letter-spacing:.12em;text-transform:uppercase;color:#8FA8FF;margin:0 0 20px}}
h1{{margin:0;font-family:Outfit;font-weight:700;font-size:68px;line-height:1.04;letter-spacing:-.03em;max-width:980px}}
.bar{{display:flex;gap:12px}}
.bar i{{display:block;height:10px;border-radius:5px;background:#2F5BEA;width:220px}}
.bar i:nth-child(2){{background:#FF6A3D;width:90px}}
</style></head><body>
<div class="brand">{SIMBOL_PE_INCHIS}<span>allboard</span></div>
<div><p class="eyebrow">Beta privat · studiouri creative și evenimente</p>
<h1>De la primul mesaj la bani încasați, într-un singur loc.</h1></div>
<div class="bar"><i></i><i></i></div>
</body></html>'''


def icon_html(size, pad, bg):
    return (f'<!doctype html><html><head><style>body{{margin:0;width:{size}px;height:{size}px;background:{bg};'
            f'display:flex;align-items:center;justify-content:center}}svg{{width:{size - 2 * pad}px;height:{size - 2 * pad}px}}'
            f'</style></head><body>{SIMBOL}</body></html>')


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        jobs = [
            ('og-image.png', OG, 1200, 630, False),
            ('favicon.png', icon_html(64, 0, 'transparent'), 64, 64, True),
            ('apple-touch-icon.png', icon_html(180, 22, '#FFFFFF'), 180, 180, False),
        ]
        for name, html, w, h, transparent in jobs:
            page = browser.new_page(viewport={'width': w, 'height': h})
            page.set_content(html)
            page.evaluate('document.fonts.ready')
            page.screenshot(path=str(IMG / name), omit_background=transparent)
            page.close()
            print('scris', (IMG / name).relative_to(ROOT))
        browser.close()


if __name__ == '__main__':
    main()
