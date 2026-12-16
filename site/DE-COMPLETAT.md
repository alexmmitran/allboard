# De completat pe site

Fișier generat de `scripts/build_site.py`. Nu-l edita de mână: completează valorile în pagini sau în constantele din scriptul de build, apoi reconstruiește site-ul.

## Text care apare încă între paranteze drepte

- `[data publicării]`: /termeni/

## Decizii din `scripts/build_site.py`

- **Domeniul** (`DOMENIU`): acum `https://allboard.ro`. Se folosește în canonical, sitemap și imaginea de distribuire.
- **Unde ajung înscrierile** (`APP_URL`): în aplicație, la `https://app.allboard.ro/inregistrare`. Le vezi și le activezi în panoul `/dashboard`.
- **Butonul „Încearcă demo-ul”** (`DEMO_URL`): **ascuns**, până decizi dacă demo-ul devine public.
- **Paginile legale** (`/confidentialitate/`, `/termeni/`): de verificat de un jurist. Până atunci sunt ascunse de motoarele de căutare (`noindex`), iar termenii sunt marcați drept ciornă.
