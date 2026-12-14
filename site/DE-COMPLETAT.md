# De completat pe site

Fișier generat de `scripts/build_site.py`. Nu-l edita de mână: completează valorile în pagini sau în constantele din scriptul de build, apoi reconstruiește site-ul.

## Text care apare încă între paranteze drepte

- `[Allboard SRL]`: /404.html, /beta/, /confidentialitate/, /cum-functioneaza/, /, /pentru-cine/, /preturi/, /termeni/
- `[CUI]`: /404.html, /beta/, /confidentialitate/, /cum-functioneaza/, /, /pentru-cine/, /preturi/, /termeni/
- `[email]`: /404.html, /beta/, /confidentialitate/, /cum-functioneaza/, /, /pentru-cine/, /preturi/, /termeni/
- `[Citat de la SpaceSheep Studio: ce s-a schimbat de când lucrează în Allboard.]`: /, /pentru-cine/
- `[Fotografie de la SpaceSheep Studio, la filmare]`: /, /pentru-cine/
- `[Nume, rol]`: /, /pentru-cine/
- `[adresa sediului]`: /confidentialitate/, /termeni/
- `[data publicării]`: /confidentialitate/, /termeni/
- `[De confirmat cu juristul: contractul de prelucrare cu Railway.]`: /confidentialitate/
- `[De confirmat cu juristul: pentru conturile active, temeiul poate fi contractul, art. 6 alin. (1) lit. b.]`: /confidentialitate/
- `[De stabilit.]`: /confidentialitate/
- `[Durata beta-ului.]`: /beta/
- `[Unde sunt găzduite datele și cum sunt protejate.]`: /beta/

## Decizii din `scripts/build_site.py`

- **Domeniul** (`DOMENIU`): acum `https://allboard.ro`. Se folosește în canonical, sitemap și imaginea de distribuire.
- **Unde ajung înscrierile** (`APP_URL`): în aplicație, la `https://app.allboard.ro/inregistrare`. Le vezi și le activezi în panoul `/platforma`.
- **Butonul „Încearcă demo-ul”** (`DEMO_URL`): **ascuns**, până decizi dacă demo-ul devine public.
- **Paginile legale** (`/confidentialitate/`, `/termeni/`): ciorne, marcate ca atare și ascunse de motoarele de căutare (`noindex`). Nu se publică fără verificarea unui jurist.
