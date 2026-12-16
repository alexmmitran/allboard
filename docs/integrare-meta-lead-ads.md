# Integrarea Meta Lead Ads → CRM-ul Allboard

**Stare (16 decembrie 2026):** pornită pe pagina SpaceSheep. Partea A e făcută: aplicația Meta „Allboard” (App ID 1997946901184382, în portofoliul The Film Cru) e publicată, iar un lead de test a ajuns singur în Clienți. Ecranul îl vede doar Alex; pentru celelalte firme urmează partea B. Fără cheile din Railway, funcția nu apare nicăieri. Versiunea locală nu o are.
**Pe scurt:** fiecare firmă își conectează Pagina de Facebook din Setări → Facebook și Instagram. Răspunsurile din formularele reclamelor intră singure în Clienți, în etapa „Lead nou”, cu sursa „Meta Lead Ads”.

Codul: `cloud/meta_leads.py` (regulile), zona „lead-urile din reclamele Meta” din `cloud/allboard_cloud.py` (coada, adresele, conectarea), zona cu același nume din `app/Allboard.html` (ecranele).

---

## 1. Ce are de făcut Alex

### Partea A: pornirea pe pagina SpaceSheep (fără aprobarea Meta)

Până la aprobarea Meta, pot conecta pagini doar oamenii cu rol în aplicație (Alex). Cât aplicația e nepublicată, Meta nu trimite prin webhook niciun lead real, nici pe ale administratorilor, deci aplicația se publică înainte de probă. Publicarea cere doar politica de confidențialitate; nu deschide funcția pentru celelalte firme.

1. **Aplicația Meta.** Pe developers.facebook.com → My Apps → Create App, alegi cazul de utilizare „Capture & manage ad leads with Marketing API”. Meta adaugă singur Facebook Login for Business și Webhooks. La permisiunile cazului, adaugi și `pages_manage_metadata`.
2. **Cheile în Railway**, la serviciul `app` (nu și la `book`):

   | Variabilă | Ce pui |
   |---|---|
   | `ALLBOARD_META_APP_ID` | App ID, din App settings → Basic |
   | `ALLBOARD_META_APP_SECRET` | App Secret, din același loc |
   | `ALLBOARD_META_VERIFY_TOKEN` | o parolă inventată, de minimum 16 caractere |
   | `ALLBOARD_META_KEY` | cheia cu care criptăm accesul la pagini, minimum 32 de caractere. Păstreaz-o și în managerul de parole: dacă se pierde sau se schimbă, toate firmele trebuie să reconecteze |
   | `ALLBOARD_META_CONFIG_ID` | numărul configurației de la pasul 3 |

   O valoare bună pentru cele două inventate iese cu: `python3 -c "import secrets;print(secrets.token_urlsafe(48))"`. Cheile nu se trimit pe chat sau email.
3. **Facebook Login for Business.**
   - Settings → Valid OAuth Redirect URIs: `https://app.allboard.ro/integrations/meta/intoarcere`
   - Configurations → Create: tip „User access token”, cu permisiunile din secțiunea 3.1. Copiezi Configuration ID în Railway.
4. **Webhooks** (după ce codul e publicat și cheile sunt în Railway): obiectul **Page**, Callback URL `https://app.allboard.ro/integrations/meta/webhook`, Verify token = cel din Railway. Apoi Subscribe la câmpul **leadgen**.
5. **App settings:**
   - Deauthorize callback: `https://app.allboard.ro/integrations/meta/deauthorize`
   - Data deletion request URL: `https://app.allboard.ro/integrations/meta/stergere`
   - Privacy Policy URL: `https://allboard.ro/confidentialitate/`
6. **Publicarea:** în aplicația Meta, Publish → Publish.
7. **Proba:** în Allboard, Setări → Facebook și Instagram → Conectează Facebook, alegi pagina SpaceSheep. Apoi, pe developers.facebook.com/tools/lead-ads-testing, alegi pagina și un formular → Create lead. „Track status” arată dacă Meta a livrat lead-ul, iar fișa apare în Clienți. Lead-ul fals ajunge și la celelalte aplicații legate de pagină (la SpaceSheep, Brevo).

### Partea B: deschiderea pentru toate firmele

1. **SRL-ul Allboard**, cu datele lui pe site. Verificarea se face pe firma care deține produsul.
2. **Politica de confidențialitate și termenii**, verificate de jurist. Politica trebuie să spună că Allboard primește date din formularele Meta (propunere mai jos).
3. **Business Verification** în Meta Business Suite, cu documentele SRL-ului.
4. **App Review** (Advanced Access) pentru toate permisiunile din 3.1. Înainte, în panoul aplicației, „Become a Tech Provider”. Meta cere: icon de 1024×1024, câte o explicație și o filmare a ecranului pentru fiecare permisiune (minimum 1080p, cu subtitrări în engleză, pentru că interfața e în română) și cel puțin un apel reușit pe fiecare permisiune în ultimele 30 de zile. Apelurile se fac singure la proba din partea A.
5. După aprobare, în Railway pui `ALLBOARD_META_OPEN` = `1`. Se deschide singură pentru toate firmele de pe Echipă și Agenție. Apoi scoate „în lucru” de pe pagina de prețuri a site-ului. Până atunci, ecranul îl vede doar contul din `ALLBOARD_PLATFORM_ADMINS`.

**Politica de confidențialitate** are din 16 decembrie 2026 partea despre Facebook și Instagram (`site/src/confidentialitate/index.html`), cu THE FILM CRU S.R.L. ca operator până există SRL-ul Allboard. Mai trebuie văzută de jurist.

---

## 2. Ce vede firma

**Setări → Facebook și Instagram** (apare dacă modulul Clienți e bifat):

1. „Conectează Facebook” → autorizarea Meta → alege pagina. O pagină aparține unei singure firme din Allboard.
2. Formularele: toate (implicit, și cele viitoare) sau doar cele alese.
3. Pentru fiecare pagină: starea, câte lead-uri au venit, ultimul, câte sunt pe drum și eventuala problemă, pe înțeles. Butoane: „Sincronizează acum”, „Adu ultimele 30 de zile”, „Deconectează”.

**Când vine un lead:**
- fișă nouă în Clienți, cu eticheta „Nou”, și o alertă pe Azi până când e deschisă sau mutată din etapă (peste 3 lead-uri, o singură alertă);
- dacă emailul sau telefonul e deja într-o fișă care nu e la „Pierdut”, nu se face alta: fișa primește răspunsurile noi în Note și o intrare în istoric;
- întrebările proprii din formular merg în Note, cu textul lor;
- dacă Facebook retrage accesul, apare o alertă roșie pe Azi și pleacă un email la firmă. După reconectare intră și lead-urile venite între timp.

**Nu s-a construit** din specificația inițială: potrivirea manuală a câmpurilor, responsabilul (fișa de client nu are așa ceva), etapa și orașul implicite, răspunsul automat pe email. **Pachetul:** decizia lui Alex din 16 decembrie 2026: Echipă și Agenție, nu și Start, inclusiv în beta. Regula e pe server (`META_PLANS`, `meta_allowed`). Pe Start, firma vede doar că funcția e în alte pachete și poate deconecta o pagină rămasă; lead-urile venite între timp așteaptă și intră la trecerea pe Echipă sau Agenție.

---

## 3. Arhitectura tehnică

### 3.0 Ce diferă de specificația inițială (documentația Meta verificată în decembrie 2026)

- Versiunea curentă e **Graph API v27.0** (4 noiembrie 2026). Se poate schimba din `ALLBOARD_META_VERSION`.
- Permisiunea se numește `leads_retrieval` și **depinde de mai multe decât știam**: pe lângă cele din specificație, `pages_manage_ads`, `business_management`, `ads_read` și `ads_management`. `ads_read` singur nu ajunge.
- Aplicația se creează pe **caz de utilizare**, nu pe tip „Business”.
- Facebook Login for Business folosește o **configurație** (`config_id`).
- **Access Verification** pentru furnizorii de servicii a fost retrasă pe 9 octombrie 2026, deci e un pas mai puțin. Business Verification și App Review rămân.
- Lead Ads Testing Tool a mers cu aplicația **publicată** (16 decembrie 2026); în modul Development nu am încercat-o.
- Limita de 90 de zile pentru lead-urile din API nu am găsit-o în documentația oficială, doar pe bloguri. De aceea importul oferit e de 30 de zile.
- Cererea de ștergere de la Meta e pentru **omul care a conectat pagina**, nu pentru cel care a completat formularul.

### 3.1 Permisiunile

`leads_retrieval`, `pages_manage_ads`, `pages_manage_metadata`, `pages_show_list`, `pages_read_engagement`, `ads_management`, `ads_read`, `business_management`.

### 3.2 Adresele (doar pe `app.allboard.ro`)

| Adresă | Ce |
|---|---|
| `GET /integrations/meta/webhook` | verificarea făcută de Meta |
| `POST /integrations/meta/webhook` | anunțurile; semnătura `X-Hub-Signature-256` greșită = 401 |
| `GET /integrations/meta/intoarcere` | întoarcerea de la Facebook, legată de sesiunea care a pornit-o, o singură folosire |
| `POST /integrations/meta/deauthorize`, `/stergere` | cereri semnate de Meta: se șterg tokenurile omului respectiv |
| `GET`/`POST /api/meta` | starea și acțiunile din Setări, doar pentru firma logată |
| `GET /api/meta/leaduri?dupa=<n>` | ce a intrat de la ultimul număr știut, pentru aplicația deschisă |

### 3.3 Drumul unui lead

1. Webhook-ul scrie doar id-urile în `meta_jobs` (cheia: firmă + lead, deci un anunț repetat nu schimbă nimic) și răspunde 200.
2. Un fir din server citește lead-ul de la Meta. La eroare reîncearcă după 1, 2, 4… minute, apoi din oră în oră, cam o zi. Pagina fără acces așteaptă reconectarea, fără să se consume încercări.
3. Lead-ul se scrie în datele firmei și în jurnal, în aceeași tranzacție. Crește doar `version`, nu și `edit_ver`, deci adminul nu primește conflict.
4. La 30 de minute, o verificare caută lead-urile pe care webhook-ul nu le-a adus, cu o oră suprapunere.

**De ce nu se pierde nimic la salvare:** fiecare lead pus în CRM are un număr în jurnal (`docs`, numele `metaleads`), iar `D.metaN` spune până la ce număr e la zi o copie. La salvarea unui tab vechi, serverul pune la loc lead-urile care îi lipsesc. O fișă ștearsă de firmă nu revine, pentru că numărul ei e deja trecut. Jurnalul ține 30 de zile; un tab și mai vechi primește conflict și reîncarcă datele.

`put()` din `meta_leads.py` și `metaPut()` din `Allboard.html` fac același lucru; când schimbi una, schimb-o și pe cealaltă.

---

## 4. Maparea pe fișa din CRM

Fișa de client (`deal`) are acum câmpurile: `company`, `cui`, `contact`, `email`, `phone`, `city`, `service`, `value`, `deadline`, `source`, `deliverables`, `notes`, `stage`, `stageAt`, `timeline`, `created`.

| Câmp din formularul Meta | Câmp Allboard | Observații |
|---|---|---|
| `full_name` (sau `first_name` + `last_name`) | `contact` | |
| `email` | `email` | litere mici, fără spații |
| `phone_number` | `phone` | normalizat la +40… când e număr românesc |
| `company_name` | `company` | dacă lipsește: numele contactului (persoană fizică, de exemplu un cuplu pentru o nuntă) |
| `city` | `city` | dacă lipsește, rămâne gol |
| întrebări proprii | `notes` (Întrebare: Răspuns) | cu textul întrebării și al variantei alese |
| — | `source` | `"Meta Lead Ads"` (nu e în `SOURCES`: se păstrează la editare, dar nu se alege de mână) |
| — | `stage` / `stageAt` | `lead` / ziua în care a fost completat formularul |
| — | `timeline` | intrare „Lead primit din Instagram · Formular: … · Reclama: …” |
| de unde a venit | `meta` (câmp nou) | `{lead, form, formName, ad, adName, campaign, platform, at, seen, again}` |

- **Câmpul nou `meta`:**
  - lipsește la fișele obișnuite; în `migrate()` e doar `metaN`;
  - **nu ajunge în portalul echipei:** nu îl adaugi în `portal_view`.
- **Deduplicare:**
  - cheia e emailul normalizat sau telefonul normalizat, căutate în fișele cu etapa diferită de `pierdut`;
  - la potrivire, completezi câmpurile goale, adaugi o intrare în `timeline` și pui răspunsurile noi în `notes`. Nu se creează fișă nouă.
- **Alerte:** `metaAlerts()`, „Lead nou: …”, activ până când fișa e deschisă sau mutată din etapa inițială.

---

## 5. Securitate și GDPR

- **Tokenuri și secrete:**
  - tokenurile de Pagină sunt criptate în baza de date, cu o cheie care stă doar în Railway. Biblioteca standard Python nu are AES, așa că folosim HMAC-SHA256 în mod contor, plus semnătură (`seal()`); textul e legat de firmă și de pagină;
  - App Secret și verify token stau doar în variabilele din Railway;
  - tokenul omului care conectează nu se păstrează, iar lista paginilor lui stă criptată cel mult o oră.
- **Jurnale:** fără date personale. Se scriu doar ID-uri (`leadgen_id`, `page_id`), nu nume, emailuri sau telefoane.
- **Deconectare (Deauthorize):** marchezi integrarea ca deconectată și ștergi tokenurile. Lead-urile deja importate rămân, pentru că sunt datele clientului.
- **Cerere de ștergere de la Meta:**
  - se șterg tokenurile și legătura cu contul de Facebook care a conectat paginile;
  - răspunsul are adresa de stare și codul de confirmare.
- **Cine cere firmei să-i șteargă datele:** firma șterge fișa din Clienți. O copie mai rămâne cel mult 30 de zile în jurnal și în copiile zilnice.
- **Rolurile:** firma care folosește Allboard e operatorul datelor, iar Allboard e persoana împuternicită. Asta se scrie în termeni și în acordul de prelucrare a datelor (DPA).

---

## 6. Fazele

| Fază | Ce | Când |
|---|---|---|
| 0 | Pașii din secțiunea 1 (SRL, site, verificarea firmei, aplicația Meta) | acum, în paralel |
| 1 | Webhook, job, mapare, reconciliere, ecranul de setări. Mod Development, doar Pagina SpaceSheep | codul e gata; urmează partea A din secțiunea 1 |
| 2 | Screencast și App Review pentru acces avansat | când faza 1 merge cap-coadă |
| 3 | Deschis pentru toate echipele din beta | după aprobare |
| Mai târziu | Pas demo în MVP („Un lead intră din Facebook”), reguli de alocare automată, raport pe campanii (lead → contract semnat → bani) | după lansare |

---

## 7. Teste și criterii de acceptare

**Teste:**
- **Unitare:**
  - validarea semnăturii, inclusiv o semnătură greșită respinsă;
  - maparea câmpurilor, cu formular cu și fără firmă și cu întrebări proprii;
  - normalizarea telefonului;
  - deduplicarea;
  - idempotența la același `leadgen_id` primit de două ori.
- **De integrare** (încă nefăcut): cu un formular real, completat de cineva cu rol în aplicația Meta. Lead-ul trimis apare în CRM în mai puțin de un minut.
- **Reconciliere:** oprești webhook-ul, trimiți un lead de test și verifici că intră la următoarea reconciliere.

**Criterii de acceptare:**
- conectezi o Pagină și alegi un formular în mai puțin de 2 minute, fără ajutor tehnic;
- niciun lead nu se pierde și niciunul nu e dublat, nici la webhook-uri repetate, nici la căderi;
- tokenurile nu apar niciodată în clar în baza de date, în jurnale sau în răspunsurile API;
- un token revocat produce o alertă clară, nu erori tăcute.
