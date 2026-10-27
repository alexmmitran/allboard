# Cum muți Allboard în Claude Code

1. **Despachetează** arhiva într-un folder permanent, de exemplu `Documente/Cod/allboard`.
   - Acesta e folderul de lucru pentru cod.
   - Folderul unde rulează Allboard la SpaceSheep, cu datele reale, rămâne separat și nu se schimbă.
2. **Deschide folderul în Claude Code**, din aplicația desktop Claude, secțiunea Code, alegând folderul `allboard`.
3. **Primul mesaj** pe care să i-l scrii:
   > Citește CLAUDE.md. Fă git init și un prim commit cu tot ce e aici. Apoi instalează Playwright și rulează tests/smoke.py.
4. **De acolo continui normal**, de exemplu: „adaugă X în modulul de echipamente”, „reconstruiește MVP-ul”, „fă pachetul pentru SpaceSheep”.

Fișierul `CLAUDE.md` e „memoria” proiectului: Claude Code îl citește singur la fiecare pornire. Dacă se schimbă ceva important, cere-i să-l actualizeze.

**Ce rămâne în conversația Claude (nu în Code):**
- pitch deck-ul;
- planul de afaceri;
- structura de pitch;
- formularul de studiu;
- publicarea MVP-ului la linkul pentru investitori. Pentru asta trimiți acolo fișierul `dist/allboard-mvp.html`.
