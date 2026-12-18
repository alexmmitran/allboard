# Allboard

Allboard e software pentru firme mici de servicii care își trimit echipele la clienți. Începe cu studiourile creative, iar al doilea tip de business e firmele de evenimente. Totul e într-un singur flux: lead → ofertă → contract → proiect → producție → livrare → factură și plăți către colaboratori.

- **Fondator:** Alex, Managing Partner la SpaceSheep Studio (video și audio, Timișoara și București). Alex nu e programator, așa că explică-i deciziile pe înțelesul lui, în română.
- **Unde e acum produsul:**
  - un MVP funcțional pentru strângerea unei runde pre-seed;
  - o versiune locală pe care SpaceSheep o folosește zilnic, ca prim client.
- **Limba:** interfața, textele și mesajele sunt în română, cu diacritice corecte: ș și ț cu virgulă, nu cu sedilă.
- **Numele vechi:** produsul s-a numit înainte altfel. Numele vechi nu trebuie să apară nicăieri; folosește doar „Allboard”.

## Structura

```
app/                      aplicația livrată la SpaceSheep (sursa de adevăr)
  Allboard.html           toată aplicația: HTML + CSS + JS vanilla, un singur fișier, fără dependențe
  allboard_server.py      server local, doar biblioteca standard Python 3
  Pornește Allboard.command   lansator macOS (dublu-click)
  CITEȘTE-MĂ.txt          instrucțiuni de instalare pentru SpaceSheep
cloud/                    Allboard în cloud (Railway): login, firme, Postgres
  allboard_cloud.py       serverul cloud; refolosește regulile din app/allboard_server.py
  client_portal.py        portalul clienților: ce vede, ce trimite, noutățile (fără bază de date, fără HTTP)
  client_mail.py          emailurile cu noutăți pentru clienți: textul și trimiterea
  meta_leads.py           lead-urile din reclamele Facebook și Instagram: semnături, criptare, mapare (fără bază de date)
  google_mail.py          emailurile trimise direct din Gmail-ul firmei: conectarea Google, emailul MIME, erorile (fără bază de date)
  platform_rules.py       panoul /dashboard: prețuri, cifrele de la Financiar, emailurile automate (fără bază de date)
  dashboard.html          pagina /dashboard, cu cele patru secțiuni
  trimite_email.gs        Apps Script care trimite emailurile din ro.allboard@gmail.com
  requirements.txt        psycopg, doar pentru cloud
mvp/                      MVP-ul pentru investitori = app + strat demo
  build_mvp.py            construiește dist/allboard-mvp*.html din app/Allboard.html
  demo_lumen_body.js      DEMO=true, datele firmei demo Lumen Studio (creativ)
  demo_part2.js           firma demo Pulse Events (evenimente), portalViewJS, previzualizarea portalului de clienți, DEMO_A
  mvp_*.css               stiluri doar pentru demo (bara demo)
tests/smoke.py            test end-to-end cu Playwright (server, aplicație, MVP)
tests/cloud_smoke.py      test pentru cloud: login, separarea firmelor, portal, rezervări, conflicte
scripts/pachet_spacesheep.py  face dist/Allboard-SpaceSheep.zip pentru laptopul studioului
studiu/formular_studiu_LinkedIn.gs  Google Apps Script care creează formularul de studiu de piață
docs/                     specificații și pași:
  integrare-meta-lead-ads.md  formularele Meta Lead Ads direct în CRM (doar în cloud): cum merge și pașii lui Alex la Meta
  integrare-gmail.md      emailurile trimise direct din Gmail (doar în cloud): cum merge și pașii lui Alex în Google Cloud
  site-prezentare.md      instrucțiunile inițiale pentru site-ul public (5 pagini); aspectul s-a schimbat între timp
  deploy-railway.md       cum se publică site-ul și demo-ul pe Railway (două servicii)
  versiune-cloud.md       versiunea cloud: decizii, adrese, pașii pentru SpaceSheep online
site/                     site-ul public de prezentare (separat de app/)
  design/                 primul design, deschis la culoare (arhivă, nu se modifică); din decembrie 2026 site-ul e în varianta închisă, din assets/css/site.css
  src/                    paginile (doar conținutul) și _partials/ (head, header, footer, cta = îndemnul de la final)
  assets/                 site.css, site.js, fontul local (Outfit), logo și imagini; img/app/ = capturi din aplicație, doar cu firme inventate
  forms/inscriere_beta.gs vechiul Apps Script pentru înscrieri; nefolosit, înscrierea e în aplicație
  DE-COMPLETAT.md         generat la build: tot ce mai apare între [ ] pe site
scripts/build_site.py     construiește site-ul în dist/site/ (are constantele DOMENIU, FIRMA, CUI, EMAIL, DEMO_URL, APP_URL și iconițele `{{ic:nume}}`)
scripts/site_imagini.py   regenerează og-image.png și favicon-urile (Playwright)
scripts/site_capturi.py   reface capturile din aplicație de pe site, cu firme inventate; de rulat când se schimbă aspectul aplicației
tests/site_smoke.py       test Playwright pentru site
scripts/server_public.py  serverul de pe Railway, doar fișiere statice: ALLBOARD_SERVICIU=site (dist/site/) sau demo (demo-ul MVP la /); /healthz
railway.json                        setări comune ambelor servicii Railway (Dockerfile, /healthz, repornire)
Dockerfile                          serviciul Railway „site” (implicit)
Dockerfile.demo                     serviciul Railway „demo”, ales cu variabila RAILWAY_DOCKERFILE_PATH
Dockerfile.cloud                    serviciul Railway „app” (Allboard în cloud), la fel
.dockerignore                       ține datele reale departe de imagini
dist/                     rezultate construite (ignorat de git)
```

## Comenzi

- **Pornește aplicația local:** `python3 app/allboard_server.py`. Se deschide la http://127.0.0.1:8787, iar portalul echipei e la :8788. Datele merg în `app/allboard-date.json`, care e ignorat de git.
- **Testează:** `python3 tests/smoke.py`.
  - Cere Playwright: `pip install playwright && python3 -m playwright install chromium`.
  - Pornește serverul pe 18787/18788, într-un folder temporar, deci nu atinge Allboard-ul real al lui Alex.
  - Rulează-l după orice modificare.
- **Testează versiunea cloud:** `python3 tests/cloud_smoke.py` (SQLite într-un folder temporar). Rulează-l după orice modificare în `app/` sau `cloud/`.
- **Cloud local, de încercat:** `ALLBOARD_SETUP=1 python3 cloud/allboard_cloud.py` (SQLite în `cloud/allboard-cloud.db`, ignorat de git).
- **Construiește MVP-ul:** `python3 mvp/build_mvp.py`.
- **Fă pachetul pentru SpaceSheep:** `python3 scripts/pachet_spacesheep.py`.
- **Construiește site-ul:** `python3 scripts/build_site.py` (cu `--serve`, îl deschide la http://127.0.0.1:8800).
- **Testează site-ul:** `python3 tests/site_smoke.py`. Face și capturi în `dist/site-screenshots/`.
- **Site + demo ca pe Railway, local:** după cele două build-uri, `PORT=8080 python3 scripts/server_public.py` (site) și `ALLBOARD_SERVICIU=demo PORT=8081 python3 scripts/server_public.py` (demo). Pașii de deploy sunt în `docs/deploy-railway.md`. Pe Railway nu rulează niciodată `app/allboard_server.py`: adminul n-are login.

## Arhitectura aplicației (app/Allboard.html)

### Starea și randarea

- **Stare globală:**
  - `D`: toate datele firmei, salvate ca un singur JSON;
  - `UI`: starea interfeței, care nu se salvează;
  - `A`: acțiunile.
- **Acțiunile:** butoanele au `data-a="nume-actiune"` plus `data-*`, iar un singur listener apelează `A[nume](dataset, buton)`. Acțiunile pe module sunt în `FIN_A`, `GEAR_A` și `VERT_A`, unite în `A` prin `Object.assign`.
- **Randarea:**
  - `render()` redesenează ecranul curent din `VIEWS` (azi, crm, proiecte, calendar, contracte, email, echipa, echipamente, financiar, setari);
  - `go(view)` schimbă ecranul;
  - șabloanele sunt template strings, iar orice text de la utilizator trece prin `esc()`.
- **Salvarea:** după fiecare modificare, `save()` salvează cu debounce. Sunt trei moduri, alese în `boot()`:
  1. server: `/api/data`, modul folosit la SpaceSheep;
  2. File System Access API, într-un folder ales în Chrome;
  3. doar în memorie.
- **Schema datelor:**
  - `freshData()` dă structura goală;
  - `migrate(d)` aduce orice fișier vechi la zi.
  - **Orice câmp nou primește o migrare în `migrate()`.** SpaceSheep are date reale, care nu au voie să se strice.

### Aspectul (culori și font)

- **Aceleași ca pe site:** paleta din `site/assets/css/site.css` e în `:root` din `Allboard.html`, iar pentru login, înscriere și dashboard în `TEMA_CSS` din `cloud/allboard_cloud.py`. Când schimbi una, schimbă-le pe toate trei.
- **Închis implicit**, indiferent de setarea sistemului. Cel luminos e în `:root[data-theme="light"]` și se alege din butonul cu soare (`temaBtn()`, acțiunea `tema`); se ține minte pe dispozitiv (`localStorage`, `allboard-aspect`). Nu folosi `prefers-color-scheme`. Paginile de login, înscriere și dashboard sunt doar închise.
- **Fontul Outfit** e în fișier (data URI); serverul cloud îl ia tot de acolo (`font_css()`). De la Google vin doar fontul contractelor (`docFont()`) și seturile alese la Brand.
- **Culori cu rol:** `--cta` și `--cta-fg` = butonul principal, `--mark` = secțiunea curentă, `--accent` = linkuri și selecții. Culoarea aleasă de firmă la Brand le înlocuiește pe toate (`applyBrand`).

### Module

- **CRM:** `deals`, cu completare din ANAF după CUI (`anafLookup`, prin serverul local).
- **Proiecte:** proiecte, abonamente lunare (`retainers`) și etape (`PHASES`).
- **Calendar:** programări în `events`, pe orașe și oameni.
- **Contracte:** template-uri cu câmpuri proprii (`customFields`).
- **Email:** template-uri și automatizări (`rules`).
- **Echipă:** colaboratori pe PFA, tarife și portalul echipei.
- **Disponibilitate:** `D.avail[pid][luniSăptămânii]`, trecută de colaborator în portal (săptămâna în curs și următoarea). O scrie doar serverul (`avail_commit`); `save_data()` păstrează mereu varianta din fișier, ca aplicația să n-o suprascrie. Pagina de rezervări o respectă (`avail_window`), iar aplicația avertizează la programare (`availMiss`).
- **Rezervări publice:** tipurile din `D.booking.types`. Cu `flex`, durata e minimul, iar clientul cere mai mult din oră în oră (`book_durs`, `book_with_dur` pe server verifică durata). `price` (câte un tarif pe rând) și `D.booking.payNote` sunt doar text pe pagină, nu intră în calcule.
- **Echipamente:** `gear` și `gearBookings`, cu rezervare per proiect, stări rezervat/predat/returnat, conflicte în `gearAlerts()` și import CSV.
- **Financiar:**
  - facturi, încasări, plăți către colaboratori, cheltuieli;
  - deconturile pe colaborator vin din `statement()`.
  - SpaceSheep nu e plătitoare de TVA (`studio.platitorTva=false`).
- **Setări:** datele firmei, brand (logo, culoare), tipul de business.
- **Azi:** alertele din `getAlerts()` și KPI-urile.

### Tipuri de business (verticale)

- **Tipurile de acum:** `creativ` (producție video și foto), `marketing` (agenții), `arhitectura` (arhitectură și design interior), `evenimente`.
- **Configurare:** `VERTICALS` definește tipurile, iar `VOCAB` și `W(cheie)` dau cuvântul potrivit pentru tipul curent: proiect/eveniment, filmare/programare etc. Funcții ajutătoare: `vert()` și `isEv()`.
- **La schimbarea tipului:**
  - `applyVertical()` schimbă etapele, tipurile de programări și grupurile de variabile;
  - `setVertical(v)` adaugă presetările lipsă (tarife, contracte din `V_TPL`, câmpuri, emailuri). Tipurile de tarif presetate, fără preț și nefolosite, și emailurile standard nemodificate se înlocuiesc cu cele ale tipului ales; tot ce a scris, a tarifat sau a folosit firma rămâne;
  - `mainTpl(abn)` alege contractul propus din start, fără presetările altor tipuri.
- **Id-urile etapelor și ale programărilor** (`preproductie`, `filmare`, `montaj`, `revizii`, `livrat`; `filmare`, `intalnire`, `montaj`, `livrare`) sunt aceleași la toate tipurile; se schimbă doar numele.
- **Când adaugi sau redenumești un tip:** actualizează și `PHASES` și `TYPES` din `cloud/client_mail.py`, și `EVENT_NAMES` din `app/allboard_server.py`. `test_vertical_names` din `cloud_smoke.py` le compară.
- **Când adaugi text în interfață:** dacă depinde de tipul de business, folosește `W()`, nu un cuvânt fix.

### Serverul (allboard_server.py)

- **Admin, pe 127.0.0.1:8787:**
  - răspunde doar pentru Host 127.0.0.1 sau localhost și respinge orice vine prin tunel;
  - API-ul cere antetul `X-Cadru: 1`.
- **Portalul, pe :8788:**
  - login per colaborator, cu sesiuni în `.cadru-sesiuni.json`;
  - `portal_view(d, pid)` filtrează datele, ca fiecare colaborator să vadă doar ce îl privește. **Asta e granița de securitate.** Orice câmp nou din `D` nu ajunge în portal decât dacă e adăugat explicit aici.
- **Link public pentru echipă:** opțional, prin tunel Cloudflare (`cloudflared`, descărcat în `.cadru-bin/`).
- **La pornire:** oprește singur versiunile vechi ale serverului rămase deschise.
- **Teste:** porturile se pot schimba prin `ALLBOARD_ADMIN_PORT` și `ALLBOARD_PORTAL_PORT`, folosite doar de teste.
- **`BUILD`:** se schimbă la fiecare versiune livrată, ca serverul nou să-l oprească pe cel vechi.

### Nume interne vechi (nu le redenumi fără migrare)

Câteva nume interne au rămas de la numele intern „cadru”:
- `app:'cadru'` în fișierul de date;
- antetul `X-Cadru`;
- `.cadru-sesiuni.json` și `.cadru-bin/`;
- `LEGACY_FILES` și `LEGACY_DATA` (`cadru-date.json`).

Utilizatorul nu le vede, dar datele și sesiunile existente depind de ele. Dacă le schimbi, adaugă compatibilitate cu vechile valori.

## Versiunea cloud (cloud/allboard_cloud.py)

- **Ce e:** aceeași `Allboard.html`, servită cu `data-cloud="1"`; serverul cloud înlocuiește fișierul de date cu Postgres (SQLite în teste). Detalii: `docs/versiune-cloud.md`.
- **Refolosește din `app/allboard_server.py`:** `portal_view`, `merge_for_save`, `avail_apply`, `book_prepare`/`book_apply`, `check_password`, `ical_for`, `ask_anaf`. Când schimbi o regulă acolo, se schimbă și în cloud; rulează ambele teste.
- **Firme:** `tenant_id` vine doar din sesiunea adminului sau din adresa firmei. Portalul și rezervările sunt la `/f/<firma>/`; cu `ALLBOARD_TEAM_URL` / `ALLBOARD_BOOK_URL` setate, portalul e la `team.allboard.ro/<firma>/` și rezervările la `book.allboard.ro/<firma>` (serverul alege după antetul Host, iar pe acele adrese nu există nimic din admin). În aplicație, `PFX` (din `data-base`) prefixează aceste fetch-uri.
- **Salvare:** `docs.edit_ver` e versiunea adminului (antet `X-Versiune`, 409 la conflict); rezervările și disponibilitatea cresc doar `version`, deci nu dau conflict adminului.
- **Acces:** tabelul `accounts` (pachet, stare, `until`); `access_state()` decide dacă firma intră. Fără acces: pagina `wait_page`, API-ul 402, portal și rezervări 404. Firmele noi vin din `/inregistrare` (stare `asteapta`), iar Alex le activează din `/dashboard`, vizibil doar pentru emailurile din `ALLBOARD_PLATFORM_ADMINS`. Tot de acolo face invitații (tabelul `invites`): link de o singură folosire care dă direct beta. Nicio altă cale nu dă acces fără aprobarea lui.
- **Module (beta):** fiecare firmă bifează în Setări → Module ce folosește (`D.modules`, doar în cloud). Buton nou al unui modul → `MOD_ACTS`; secțiune nouă → `data-mod`. Pe server, `mod_on()` oprește rezervările fără Calendar și portalul fără Echipă. Detalii în `docs/versiune-cloud.md`.
- **Portalul clienților** (`client.allboard.ro/<firma>` sau `/f/<firma>/client`, doar în cloud): regulile sunt în `cloud/client_portal.py`, iar `client_view()` e **granița de securitate** pentru clienți, ca `portal_view` pentru echipă. În aplicație, codul are prefixul `cl`/`CL`. `D.clientAccounts` îl scrie firma, `D.cportal` doar serverul. Noutățile pleacă și pe email (`cloud/client_mail.py`, coada `client_mail`), compuse doar din `client_view()`; textele din `describe()` sunt perechea lui `clNews` din aplicație. Detalii în `docs/versiune-cloud.md`.
- **Lead-urile din Meta** (`ALLBOARD_META_*`, doar la serviciul `app`; fără chei, funcția nu există; doar pachetele Echipă și Agenție, și în beta: `META_PLANS`): regulile sunt în `cloud/meta_leads.py`, în aplicație codul are prefixul `meta`. `put()` din Python și `metaPut()` din aplicație sunt perechi. `D.metaN` și jurnalul `metaleads` fac ca un tab vechi să nu piardă lead-uri; nu le scoate din `save()`. Tokenurile stau criptate în `meta_pages` și nu au voie în `D`, în răspunsuri sau în jurnale. Detalii în `docs/integrare-meta-lead-ads.md`.
- **Emailuri direct din Gmail** (`ALLBOARD_GOOGLE_*`, doar la serviciul `app`; fără chei, funcția nu există și emailul se deschide în Gmail, ca local): fiecare firmă își conectează contul din Setări → Gmail, Allboard cere doar `gmail.send`. Regulile sunt în `cloud/google_mail.py`, în aplicație codul are prefixul `gm`. Tokenul stă criptat în `gmail_links` și nu are voie în `D`, în răspunsuri sau în jurnale. Contul Allboard din /dashboard e pe rândul `platforma`. Detalii în `docs/integrare-gmail.md`.
- **Panoul platformei** (`/dashboard`): secțiunile Conturi, Lead-uri (din reclamele Allboard, tabelul `plat_leads`), Emailuri (automatizări, `MAILS`) și Financiar (`payments`, `expenses`, `billing`). Rutele stau în `PLAT_GET`/`PLAT_POST`, ca să treacă toate prin `platform_admin()`. Pagina Allboard de Facebook e legată de rândul special `platforma` din `tenants`: orice listă de firme trebuie să-l sară, ca `firm_rows()`. Accesul se schimbă doar prin `account_set()`, iar plățile se scriu doar prin `payment_add()`, pregătită și pentru Stripe. Un fișier nou în `cloud/` se adaugă și în `Dockerfile.cloud`. Detalii în `docs/versiune-cloud.md`.
- **La pornire,** `selftest()` încearcă toate operațiile pe bază și le anulează; dacă ceva nu merge în Postgres, deploy-ul pică înainte de date reale.

## MVP-ul pentru investitori

- **Cum se construiește:**
  - `build_mvp.py` ia `app/Allboard.html` și face înlocuiri exacte de text prin `rep(a, b, cnt)`, care verifică numărul de apariții.
  - Codul demo se pune la începutul scriptului: `DEMO=true`, date fictive, nimic salvat, ANAF simulat, documentele deschise într-un modal.
  - **Dacă modifici în app o linie pe care o caută `build_mvp.py`, build-ul se oprește cu `AssertionError`.** Atunci actualizează înlocuirea respectivă.
- **Firmele demo:**
  - Lumen Studio, cu `demoSeed()`;
  - Pulse Events, cu `demoSeedEvents()`.
  - Panoul demo de pe ecranul Azi are pașii ghidați din `A['demo-go']`.
- **Portalul echipei în demo:** `portalViewJS` din `demo_part2.js` e copia în JS a lui `portal_view` din server. Când schimbi una, schimb-o și pe cealaltă.
- **Portalul pentru clienți:**
  - în demo e o previzualizare separată, mai veche (`CP`, `openClientPortal`, `cpRender`, `D.clientReqs`): programări, cereri și feedback, ca alternativă la WhatsApp;
  - portalul real e doar în cloud (vezi Versiunea cloud).
- **Publicarea:** `dist/allboard-mvp.html` (fără `<html>`/`<head>`) e varianta publicată ca artifact Claude la linkul pentru investitori. Publicarea se face din conversația Claude a lui Alex, nu de aici. `dist/allboard-mvp-preview.html` e aceeași pagină, de deschis local.

## Ce urmează (din roadmap)

- **Beta privat, lunile 1–6:**
  - versiune în cloud;
  - RO e-Factura integrată de la început (acum aplicația doar amintește termenul de 5 zile lucrătoare);
  - semnătură electronică;
  - 5–10 echipe gratuit.
  - Până la cloud, beta-ul rulează local, la fiecare tester, din motive de siguranță a datelor.
- **Integrarea Meta Lead Ads:** pornită în cloud pe pagina SpaceSheep; pentru celelalte firme mai trebuie verificarea firmei și App Review (`docs/integrare-meta-lead-ads.md`). Nu se construiește în versiunea locală.
- **Lansare, lunile 7–12:** marketing și editor de automatizări.
- **Pachete:**
  - trei pachete, cu prețul per echipă, nu per utilizator;
  - Start, 15 €/lună, până la 3 oameni;
  - Echipă, 25 €/lună, până la 10 oameni, e standardul;
  - Agenție, 40 €/lună, până la 25 de oameni, apoi 2 €/lună de om în plus;
  - portalul echipei și portalul clienților sunt în toate pachetele, limitate la Start (tabelul complet e în `site/src/preturi/index.html`). În beta, toate echipele au tot, în afară de lead-urile din Facebook și Instagram: doar Echipă și Agenție.
- **Tipuri de business următoare:**
  - gata: studiouri creative (CAEN 5911, 8230), agenții de marketing (7311), arhitectură (7111), evenimente;
  - apoi curățenie (8121), traduceri (7430).

## Ce nu e aici

Pitch deck-ul, planul de afaceri, structura de pitch și publicarea MVP-ului sunt artifacte în contul Claude al lui Alex. Se lucrează pe ele în conversația Claude, nu în acest repo.

## Reguli de lucru

- Păstrează aplicația într-un singur fișier, fără biblioteci externe și fără pas de build. SpaceSheep o rulează cu dublu-click.
- **Verifică orice ecran schimbat:**
  - pe telefon (390 px lățime, fără scroll orizontal);
  - pe ambele aspecte, închis și luminos.
- Nu atinge `allboard-date.json`, `backup/` sau alte date reale. Pentru teste există `tests/smoke.py`, care lucrează într-un folder temporar.
- **Când livrezi o versiune la SpaceSheep:**
  1. schimbă `BUILD` în server;
  2. rulează testele;
  3. fă pachetul cu `scripts/pachet_spacesheep.py`.
