# Allboard în cloud

Versiunea online a aplicației: aceeași interfață ca pe laptop, dar datele stau pe un server în UE, cu login, și pot lucra mai multe firme în aceeași instalare. Prima firmă e SpaceSheep, cu datele mutate din versiunea locală.

## Decizii

| Ce | Decizia | De ce |
|---|---|---|
| Interfața | Același `app/Allboard.html`, cu un mod „cloud” activat de server | O singură aplicație de întreținut; versiunea locală rămâne neschimbată pentru SpaceSheep până când cloud-ul e stabil. |
| Serverul | `cloud/allboard_cloud.py`, Python, refolosește logica din `app/allboard_server.py` (portal, rezervări, disponibilitate, ANAF) | Regulile deja testate (mai ales `portal_view`, granița de securitate) nu se scriu de două ori. |
| Datele | Postgres pe Railway. Fiecare firmă are documentul ei de date (JSON), cu număr de versiune | Aceeași formă a datelor ca local, deci mutarea SpaceSheep e un import, nu o conversie. Versiunea oprește suprascrierea tăcută când doi oameni salvează în același timp. |
| Teste | SQLite local (din biblioteca standard), Postgres doar online | Testele rulează fără nimic instalat în plus; codul SQL e același. |
| Login admin | Email + parolă (PBKDF2, 310.000 iterații), sesiune în cookie `HttpOnly`, `Secure`, `SameSite=Strict`, 14 zile, blocare după 10 încercări greșite în 15 minute | Standardul minim pentru date reale. Autentificarea în doi pași e următorul pas (vezi mai jos). |
| Firme | Fiecare cerere e legată de firma utilizatorului logat; portalul și rezervările au adresa firmei: `/f/<firma>/` | O firmă nu poate ajunge niciodată la datele alteia: firma vine din sesiune, nu din cerere. |
| Portalul echipei | `https://<domeniu>/f/<firma>/` și rezervările la `/f/<firma>/rezerva` | Nu mai e nevoie de tunelul Cloudflare. Colaboratorii își păstrează parolele (sunt în datele firmei). |
| Regiunea | EU West (Amsterdam) pentru server și baza de date | GDPR: datele clienților rămân în UE. |
| Fișierele generate | Contractele și facturile salvate de aplicație intră în baza de date, pe firmă | Nu există disc permanent pe server. |
| Backup | Copie zilnică a datelor fiecărei firme, în baza de date, păstrată 30 de zile; plus „Descarcă o copie” din Setări | Recuperare rapidă după o greșeală. Backup-ul în afara Railway e un pas următor. |

## Ce face fiecare adresă

| Adresă | Cine | Ce |
|---|---|---|
| `/intra`, `/iesi` | oricine | Login și ieșire pentru admin. |
| `/` | admin logat | Aplicația. Fără sesiune, trimite la `/intra`. |
| `/api/...`, `/anaf` | admin logat, cu antetul `X-Cadru: 1` | Datele firmei lui, ANAF, rezervări, disponibilitate. |
| `/configurare` | doar cât timp `ALLBOARD_SETUP=1` și nu există nicio firmă | Creează prima firmă și contul ei de admin. Apoi se închide singură. |
| `/f/<firma>/` | colaboratorii firmei | Portalul echipei, cu login propriu. |
| `/f/<firma>/rezerva` | clienții firmei | Pagina publică de rezervări, dacă e pornită. |
| `/healthz` | Railway | Verificarea că serverul merge. |

## Pasul 1: totul în cloud (făcut în această etapă)

1. Serverul cloud, cu login, Postgres, firme separate, portal și rezervări pe adresa firmei.
2. Modul cloud în `Allboard.html`: ieșire din cont, mesaj „În cloud” la salvare, conflict de versiune, linkurile portalului.
3. Teste automate: `python3 tests/cloud_smoke.py` (login, separarea firmelor, portal, rezervări, conflict de salvare).
4. Serviciul Railway `app` + baza de date Postgres, în regiunea UE.

### Pe Railway

În același proiect cu site-ul și demo-ul:

1. **Postgres:** + Create → Database → PostgreSQL, în regiunea EU West.
2. **Serviciul `app`:** + Create → GitHub Repo → `allboard`, în regiunea EU West. Variabile:
   - `RAILWAY_DOCKERFILE_PATH` = `Dockerfile.cloud`
   - `DATABASE_URL` = referința `${{Postgres.DATABASE_URL}}` (Railway o completează singur; parola bazei nu trece prin nimeni)
   - `ALLBOARD_SETUP` = `1`, doar până se creează prima firmă
3. **Settings → Networking → Generate Domain**, port 8080.
4. `railway.json` aduce și aici verificarea `/healthz`. La pornire, serverul face `selftest()` pe bază; dacă pică, deploy-ul nu ajunge live.

## Pasul 2: SpaceSheep online

1. Pe Railway se pune temporar `ALLBOARD_SETUP=1`. Alex deschide `/configurare`, creează firma SpaceSheep și contul lui, **cu parola aleasă de el**.
2. Se scoate `ALLBOARD_SETUP` (configurarea se închide oricum după prima firmă).
3. La prima intrare, aplicația întreabă de unde vin datele: Alex alege `allboard-date.json` de pe laptopul studioului. Fișierul pleacă direct din browserul lui pe server; nu trece prin altă parte.
4. Verificări: proiectele, clienții, facturile și echipa sunt toate acolo; un colaborator intră în portal cu parola veche; o rezervare de test ajunge în calendar.
5. Versiunea locală rămâne pe laptop, ca rezervă, până decide Alex că cloud-ul e cel principal. **Nu se lucrează în paralel în ambele:** datele nu se sincronizează între ele.

## Ce urmează după (neconstruit încă)

- **Autentificare în doi pași** (cod din aplicația de pe telefon) pentru admin.
- **Mai mulți admini pe firmă** și invitații prin email; acum o firmă are un singur cont de admin.
- **Înscrierea firmelor noi pentru beta**, dintr-o pagină a lui Alex (acum doar prin `/configurare`).
- **Emailuri trimise din aplicație**, printr-un serviciu dedicat, cu domeniul Allboard.
- **Backup în afara Railway** (de ex. un export zilnic criptat).
- **Domeniul propriu:** gata, `app.allboard.ro` (vezi docs/deploy-railway.md).
- **RO e-Factura, semnătura electronică, Meta Lead Ads** (`docs/integrare-meta-lead-ads.md`), abonamentele plătite.
- **Juridic:** DPA cu fiecare firmă, termeni și politică de confidențialitate verificate de un jurist, înainte de prima firmă din afara SpaceSheep.
