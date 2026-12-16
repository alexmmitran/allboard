# Allboard în cloud

Versiunea online a aplicației: aceeași interfață ca pe laptop, dar datele stau pe un server în UE, cu login, și pot lucra mai multe firme în aceeași instalare. Prima firmă e SpaceSheep, cu datele mutate din versiunea locală.

## Decizii

| Ce | Decizia | De ce |
|---|---|---|
| Interfața | Același `app/Allboard.html`, cu un mod „cloud” activat de server | O singură aplicație de întreținut; versiunea locală rămâne neschimbată pentru SpaceSheep până când cloud-ul e stabil. |
| Serverul | `cloud/allboard_cloud.py`, Python, refolosește logica din `app/allboard_server.py` (portal, rezervări, disponibilitate, ANAF) | Regulile deja testate (mai ales `portal_view`, granița de securitate) nu se scriu de două ori. |
| Datele | Postgres pe Railway. Fiecare firmă are documentul ei de date (JSON), cu număr de versiune | Aceeași formă a datelor ca local, deci mutarea SpaceSheep e un import, nu o conversie. Versiunea oprește suprascrierea tăcută când doi oameni salvează în același timp. |
| Teste | SQLite local (din biblioteca standard), Postgres doar online | Testele rulează fără nimic instalat în plus; codul SQL e același. |
| Login admin | Email + parolă (PBKDF2, 310.000 iterații), sesiune în cookie `HttpOnly`, `Secure`, `SameSite=Lax` (cu `Strict`, un link din email ar deschide pagina de login), 14 zile; API-ul cere antetul `X-Cadru`; blocare după 10 încercări greșite în 15 minute | Standardul minim pentru date reale. Autentificarea în doi pași e următorul pas (vezi mai jos). |
| Firme | Fiecare cerere e legată de firma utilizatorului logat; portalul și rezervările au adresa firmei: `/f/<firma>/` | O firmă nu poate ajunge niciodată la datele alteia: firma vine din sesiune, nu din cerere. |
| Portalul echipei | `https://<domeniu>/f/<firma>/` și rezervările la `/f/<firma>/rezerva` | Nu mai e nevoie de tunelul Cloudflare. Colaboratorii își păstrează parolele (sunt în datele firmei). |
| Regiunea | EU West (Amsterdam) pentru server și baza de date | GDPR: datele clienților rămân în UE. |
| Fișierele generate | Contractele și facturile salvate de aplicație intră în baza de date, pe firmă | Nu există disc permanent pe server. |
| Acces | O firmă intră în aplicație doar cu cont activ: **beta gratuit** sau **plătit până la o dată**. Firmele noi se înscriu singure la `/inregistrare` și stau în „așteaptă” până le activează Alex din `/dashboard`. Alex poate și invita direct o firmă: linkul lui e aprobarea | Alex alege cine intră în beta. Plata e manuală deocamdată (factură, transfer); cardul (Stripe) vine mai târziu. |
| Backup | Copie zilnică a datelor fiecărei firme, în baza de date, păstrată 30 de zile; plus „Descarcă o copie” din Setări | Recuperare rapidă după o greșeală. Backup-ul în afara Railway e un pas următor. |

## Ce face fiecare adresă

| Adresă | Cine | Ce |
|---|---|---|
| `/intra`, `/iesi` | oricine | Login și ieșire pentru admin. |
| `/` | admin logat | Aplicația. Fără sesiune, trimite la `/intra`. |
| `/api/...`, `/anaf` | admin logat, cu antetul `X-Cadru: 1` | Datele firmei lui, ANAF, rezervări, disponibilitate. |
| `/inregistrare` | oricine | O firmă nouă își face contul: pachetul (Start, Echipă, Agenție), beta sau plătit, datele firmei și ale omului de contact. Contul intră în „așteaptă”. Limită: 5 conturi noi la 15 minute de pe aceeași rețea. Cu `?invitatie=<cod>`, contul primește direct acces beta. |
| `/dashboard` | doar emailurile din `ALLBOARD_PLATFORM_ADMINS` (pentru oricine altcineva e 404) | Panoul lui Alex: toate firmele, pachetul, starea, contactul, ce răspunsuri au dat; dă acces beta, marchează plătit până la o dată (+1 lună, +12 luni), schimbă pachetul, suspendă, notițe. Tot aici face invitații în beta. Fiecare acțiune intră în jurnal. |
| `/configurare` | doar cât timp `ALLBOARD_SETUP=1` și nu există nicio firmă | Creează prima firmă și contul ei de admin. Apoi se închide singură. |
| `/f/<firma>/` | colaboratorii firmei | Portalul echipei, cu login propriu. |
| `/f/<firma>/rezerva` | clienții firmei | Pagina publică de rezervări, dacă e pornită. |
| `/f/<firma>/client` | clienții cărora firma le-a dat acces | Portalul clienților; cu `ALLBOARD_CLIENT_URL` setat, e la `client.allboard.ro/<firma>`. |
| `/integrations/meta/...` | Meta | Anunțurile despre lead-uri noi, întoarcerea de la conectare și cererile de ștergere. Fără cheile Meta, 404. |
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
3. Alex aduce datele din Setări → Date → „Datele de pe laptop”, alegând `allboard-date.json` de pe laptopul studioului. Secțiunea o vede doar adminul platformei; firmele noi intră direct în aplicație, cu date goale. Fișierul pleacă direct din browserul lui pe server; nu trece prin altă parte.
4. Verificări: proiectele, clienții, facturile și echipa sunt toate acolo; un colaborator intră în portal cu parola veche; o rezervare de test ajunge în calendar.
5. Versiunea locală rămâne pe laptop, ca rezervă, până decide Alex că cloud-ul e cel principal. **Nu se lucrează în paralel în ambele:** datele nu se sincronizează între ele.

## Ce urmează după (neconstruit încă)

- **Autentificare în doi pași** (cod din aplicația de pe telefon) pentru admin.
- **Mai mulți admini pe firmă**, invitați de firmă; acum o firmă are un singur cont de admin.
- **Plata cu cardul** (Stripe): acum Alex marchează manual „plătit până la…”, iar la data aceea accesul se oprește singur.
- **Email la înscriere** către Alex și către firmă; acum Alex vede înscrierile doar în `/dashboard`.
- **Limitele pachetelor** (câți oameni, ce funcții): acum pachetul e doar notat, toate firmele active au toate funcțiile. Excepția: lead-urile din Facebook și Instagram sunt doar în Echipă și Agenție, și în beta (`META_PLANS`).
- **Emailuri trimise din aplicație**, printr-un serviciu dedicat, cu domeniul Allboard.
- **Backup în afara Railway** (de ex. un export zilnic criptat).
- **Domeniul propriu:** gata, `app.allboard.ro` (vezi docs/deploy-railway.md).
- **RO e-Factura, semnătura electronică**, abonamentele plătite.
- **Meta Lead Ads:** codul e gata, mai trebuie aplicația Meta și aprobarea ei (`docs/integrare-meta-lead-ads.md`, secțiunea 1).
- **Juridic:** DPA cu fiecare firmă, termeni și politică de confidențialitate verificate de un jurist, înainte de prima firmă din afara SpaceSheep.

## Accesul firmelor (beta și abonamente)

- Tabelul `accounts` din baza de date ține, pentru fiecare firmă: pachetul (`start`, `echipa`, `agentie`), starea (`asteapta`, `beta`, `platit`, `suspendat`), data până la care are acces (`until`, gol = fără termen), răspunsurile de la înscriere și nota lui Alex.
- Starea „expirat” nu se scrie nicăieri: se calculează. O firmă `platit` cu data trecută (după ora României) e expirată; la fel o firmă `beta` cu termen trecut.
- Fără acces activ, adminul firmei vede o pagină cu starea contului în loc de aplicație, API-ul răspunde 402, iar portalul echipei și pagina de rezervări ale firmei dau 404. Datele firmei rămân neatinse; la reactivare totul e cum a fost.
- Firmele care existau înainte de abonamente (SpaceSheep) au primit automat „beta fără termen”, pachetul Agenție. S-a întâmplat o singură dată, cât tabelul `accounts` era gol; de atunci, o firmă fără rând în `accounts` așteaptă aprobarea.
- **Nimeni nu intră fără aprobarea lui Alex.** Sunt doar două căi: „Dă acces beta” / „Marchează plătit” pe un cont care așteaptă sau o invitație făcută de el.
- **Invitațiile** (`/dashboard` → „Invită o firmă în beta”, tabelul `invites`): Alex alege pachetul și, opțional, emailul, firma și data până la care are acces. Iese un link valabil 14 zile (`INVITE_DAYS`), care merge o singură dată. Cu email trecut, contul se poate face doar cu acel email; fără email, îl poate folosi oricine are linkul. Linkul se copiază sau pleacă pe email, dacă emailurile sunt pornite pe server (`ALLBOARD_MAIL_URL` și `ALLBOARD_MAIL_KEY`). Cât e deschisă, invitația se poate anula; după folosire, accesul se oprește cu „Suspendă”. Linkurile folosite, anulate sau expirate duc la o pagină care explică asta și nu dau acces.
- Cine vede `/dashboard`: variabila `ALLBOARD_PLATFORM_ADMINS` pe serviciul app de pe Railway, cu emailurile de login separate prin virgulă. Opțional, `ALLBOARD_CONTACT_EMAIL` apare pe pagina de așteptare, ca firma să știe unde să scrie.
- Site-ul trimite la înscriere: butoanele de pe Prețuri au `?pachet=start|echipa|agentie`, iar „Intră în beta” are `?mod=beta`. Adresa aplicației se schimbă în `scripts/build_site.py` (`ALLBOARD_APP_URL`).

## Modulele fiecărei firme (beta)

- **Unde:** Setări → Module, doar în cloud. Fiecare firmă bifează ce folosește: Clienți, Proiecte, Calendar, Contracte, Email, Echipă, Echipamente, Financiar, Portalul clienților. Azi și Setări rămân mereu. La început toate sunt bifate.
- **Datele:** `D.modules`, unde `false` înseamnă debifat, iar lipsa cheii înseamnă bifat. Debifarea doar ascunde; nu șterge nimic. Alegerea e a firmei, nu a fiecărui utilizator.
- **Dependențe:** Contracte, Email și Portalul clienților au nevoie de Clienți (`MOD_NEEDS`); se opresc și revin odată cu el.
- **În aplicație:** `modOn(k)` spune dacă un modul e activ. Un buton nou care ține de un modul se trece în `MOD_ACTS`, iar o secțiune primește `data-mod="<modul>"`; `renderModCss()` le ascunde peste tot. Alertele trec prin `modAlerts()`.
- **Pe server (`mod_on`):** fără Calendar, pagina de rezervări e oprită; fără Echipă, nimeni nu intră în portal (nici sesiunile deschise, nici iCal).
- Nu e o limită de pachet: firma poate rebifa oricând.

## Portalul clienților (client.allboard.ro)

- **Cine intră:** clientul, cu email și parolă date de firmă din fișa lui (Clienți → fișa clientului → „Dă acces la portal”). Un cont poate vedea mai multe fișe ale aceluiași client, deci mai multe proiecte.
- **Ce face clientul:** vede etapa, livrabilele, termenul și programările; se uită la materialele din Drive direct în pagină; aprobă sau cere modificări, cu minutul din film; își pune proiectele în ordine; propune alt termen; scrie mesaje; „Cere o filmare” îl duce la pagina de rezervări, cu datele completate. Cu rezervările oprite, butonul deschide un mesaj.
- **Prioritatea** se aplică direct (e preferința clientului). **Termenul** e o cerere: se schimbă doar după „Acceptă termenul” din fișa proiectului.
- **Materialele** sunt linkuri Google Drive puse de firmă în fișa proiectului sau a abonamentului (`p.materials`, `r.materials`). În Drive, fișierul trebuie distribuit cu „Oricine are linkul”. Allboard nu urcă și nu copiază fișiere.
- **Noutățile** se scriu la salvarea firmei, din diferența dintre versiuni (`track()`): etapă, livrabil gata, material nou, termen, programări, răspunsuri. Ce se face și se desface în 30 de minute nu ajunge la client. Apar în portal și, dacă emailurile sunt pornite, pleacă și pe email.
- **Emailurile cu noutăți:**
  - Un singur email după 30 de minute de liniște (cel mult 3 ore de la prima noutate), doar cu ce clientul n-a văzut deja în portal. Coada e în tabelul `client_mail`; textul e în `cloud/client_mail.py` și se compune doar din `client_view()`.
  - Pleacă din `ro.allboard@gmail.com`, prin scriptul Google `cloud/trimite_email.gs` (pașii de publicare sunt la începutul lui). Railway nu lasă SMTP pe planul Hobby. Expeditorul se vede „<firma> prin Allboard”, iar răspunsul clientului ajunge la emailul firmei din Setări.
  - Gmail gratuit lasă cam 100 de emailuri pe zi, pentru toate firmele la un loc; o firmă are cel mult 40. La limită, emailul așteaptă. Când nu mai ajunge, se trece la un serviciu de trimitere cu domeniul allboard.ro: se schimbă doar `send()`.
  - Firma le oprește din Setări → Portalul clienților (`D.clientMail`), clientul din portal, la Noutăți, sau din linkul din email (`cportal[id].mail = "off"`).
  - Variabile: `ALLBOARD_MAIL_FROM` la app și book; `ALLBOARD_MAIL_URL` și `ALLBOARD_MAIL_KEY` doar la app, care e singurul ce trimite. Cheia o pune Alex, nu intră în repo.
- **Datele:** conturile sunt în `D.clientAccounts` (le scrie firma). Mesajele, noutățile, prioritățile și termenele cerute sunt în `D.cportal[idCont]`, scris doar de server; `merge_for_save()` îl păstrează, ca la disponibilitate. Contul șters își ia și mesajele.
- **Granița de securitate:** `client_view()` din `cloud/client_portal.py`. Orice câmp nou ajunge la client doar dacă e adăugat acolo. Bugetul, echipa, notele și titlurile programărilor nu pleacă.
- **Protecții:** cookie separat (`ab_c`), doar cereri JSON, aceleași limite de parolă ca la portalul echipei, 120 de acțiuni pe oră pe client, CSP strict cu ferestre doar din drive.google.com și docs.google.com.
- **În demo** a rămas previzualizarea veche a portalului (`CP` din `mvp/demo_part2.js`), separată de cel real.

## Lead-urile din Facebook și Instagram

- **Unde:** Setări → Facebook și Instagram, doar dacă modulul Clienți e bifat. Detaliile și pașii lui Alex sunt în `docs/integrare-meta-lead-ads.md`.
- **Variabile, doar la `app`:** `ALLBOARD_META_APP_ID`, `ALLBOARD_META_APP_SECRET`, `ALLBOARD_META_VERIFY_TOKEN`, `ALLBOARD_META_KEY` (toate patru; altfel funcția e oprită), `ALLBOARD_META_CONFIG_ID`, opțional `ALLBOARD_META_VERSION`. `ALLBOARD_META_OPEN=1` o arată tuturor firmelor; fără ea, doar adminului platformei.
- **Datele:** tabelele `meta_pages` (tokenuri criptate), `meta_jobs` (doar id-uri), `meta_pick` (cel mult o oră) și documentul `metaleads` (jurnalul, 30 de zile). În `D` sunt doar fișele, cu `meta`, și `D.metaN`.
- **Nimic din `meta` nu ajunge în portaluri:** `portal_view()` și `client_view()` nu îl au și nu trebuie adăugat.

## Protecții după auditul de securitate (14 decembrie 2026)

- **Portalul și rezervările** au o politică de conținut (CSP) strictă: rulează doar scriptul aplicației, recunoscut după amprenta lui (`page_csp`). Toate firmele au portalul pe aceeași adresă (team.allboard.ro), deci un script injectat de o firmă n-are voie să pornească.
- **`portal_view`** trimite orele și datele programărilor doar în format `HH:MM` și `AAAA-LL-ZZ`; în aplicație, portalul le trece și prin `esc()`.
- **Logarea în portal** primește doar cereri JSON (`415` altfel), ca un formular de pe alt site să nu poată loga pe cineva.
- **Parolele echipei** (`check_password`) se verifică doar cu 1.000–1.000.000 de iterații și o cheie de 32 de octeți. Datele le scrie firma, deci o valoare uriașă nu mai poate ține serverul ocupat.
- **Înscrierea** refuză emailurile din `ALLBOARD_PLATFORM_ADMINS`: panoul se dă după email, deci nimeni nu-și poate face cont nou cu ele.
- **Fișierele salvate** (contracte, facturi): maximum 5 MB pe fișier, 5.000 de fișiere și 300 MB pe firmă.
- **Orele libere** de pe pagina de rezervări: 120 de cereri pe IP la 10 minute, și cel mult 40 de oameni pe tip de programare în calcul.
- **Încercările de logare** se numără înainte de verificarea parolei, sub un lacăt (cererile trimise deodată nu trec peste limită). Admin: 10 pe rețea și 50 pe cont la 15 minute, ca un străin să nu poată bloca singur contul cuiva. Portal: 10 pe rețea și 30 pe colaborator, iar un utilizator inexistent durează la fel de mult ca unul real.
- **Înscrierea** numără și încercările refuzate; mesajul nu spune dacă emailul sau adresa firmei e cea luată.
- **Ieșirea din cont** (`/iesi`) nu merge dintr-un link de pe alt site (`Sec-Fetch-Site: cross-site`).
- **Rezervările:** cel mult 3 pe zi cu același email sau telefon și 8 pe zi de pe aceeași rețea, la aceeași firmă, ca un singur om să nu ocupe plafonul zilnic.
- **ANAF:** 30 de căutări la 10 minute pe firmă; o căutare renunță după 8 secunde la rând, în loc să țină serverul.
- **IP-ul vizitatorului** se ia din `X-Real-IP`, pe care Railway îl rescrie la fiecare cerere. Railway nu garantează asta în scris, de aceea limitele pe cont și pe colaborator rămân plasa de siguranță.
- Raportul complet al auditului nu e în repo (are detaliile atacurilor).
