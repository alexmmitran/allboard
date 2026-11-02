# Integrarea Meta Lead Ads → CRM-ul Allboard

**Stare:** decisă, pentru versiunea cloud (varianta 2). Nu se construiește în versiunea locală.
**Pe scurt:** fiecare firmă care folosește Allboard își conectează Pagina de Facebook. Formularele completate în reclamele de pe Facebook și Instagram intră instant în CRM, în etapa „Lead nou”, cu sursa reclamei marcată.

---

## 1. Ce trebuie făcut înainte de cod (Alex, nu Claude Code)

Aprobarea de la Meta durează săptămâni. Pașii de mai jos pot porni în paralel cu dezvoltarea versiunii cloud.

1. **SRL-ul Allboard înființat.** Aplicația Meta și verificarea se fac pe firma care deține produsul, nu pe SpaceSheep.
2. **Domeniul și site-ul online**, cu pagini publice pentru:
   - politica de confidențialitate, care menționează că Allboard primește date de contact din formularele Meta, în numele clienților;
   - termenii;
   - o pagină sau un URL pentru cererile de ștergere a datelor (Meta îl cere).
3. **Business Manager (Meta Business Suite) pe SRL**, apoi **verificarea firmei** (Business Verification), cu documentele SRL-ului.
4. **Aplicația în Meta for Developers**, de tip Business, legată de Business Manager-ul SRL-ului. Rămâne în modul Development până la aprobare.
5. **App Review pentru acces avansat** la permisiunile din secțiunea 3. Meta cere:
   - un video screencast cu fluxul de conectare din Allboard;
   - o explicație pentru fiecare permisiune.
   Se face după ce fluxul funcționează în modul Development (faza 2).
6. **Pentru testare:** Pagina SpaceSheep, cu Alex ca administrator, plus un formular de test.

---

## 2. Experiența în aplicație

**Setări → Integrări → Facebook și Instagram (Meta Lead Ads)**

1. **„Conectează Facebook”** deschide autorizarea Meta (Facebook Login for Business).
2. Utilizatorul **alege Pagina sau Paginile.** Allboard abonează fiecare Pagină la lead-uri.
3. **Alege formularele** de urmărit: toate sau doar unele. Vede numele formularului și numărul de lead-uri.
4. **Maparea câmpurilor**, cu previzualizare pe ultimul lead primit:
   - câmpurile standard (nume, email, telefon, firmă, oraș) se potrivesc automat;
   - întrebările proprii din formular merg în Notițe sau într-un câmp propriu (`customFields`).
5. **Setări pentru lead-urile noi:**
   - etapa (implicit „Lead nou”);
   - responsabilul;
   - orașul implicit;
   - emailul de răspuns automat, oprit implicit, din template-urile existente.
6. **Card de stare** pentru fiecare Pagină:
   - conectat sau deconectat;
   - ultimul lead primit;
   - erori, explicate pe înțeles;
   - butoanele „Sincronizează acum” și „Deconectează”.

**Ce vede utilizatorul când intră un lead:**
- **O fișă nouă în CRM:**
  - etapa „Lead nou”;
  - sursa „Meta Lead Ads”;
  - o etichetă cu formularul și reclama, de exemplu „Formular nunți 2027 · Reclama Toamnă”;
  - pe Instagram, eticheta arată „Instagram” în loc de „Facebook”.
- **O alertă în Azi:** „Lead nou din Meta: Maria Pavel, Formular nunți 2027”.
- **Fără dubluri:** dacă emailul sau telefonul aparține deja unei fișe deschise, nu se creează fișă nouă. Fișa existentă primește o intrare în istoric și noile răspunsuri în notițe.

**Pachetul:** decizie deschisă (Alex). Propunere: de la pachetul Echipă în sus.

---

## 3. Arhitectura tehnică (pentru Claude Code)

> Verifică fiecare detaliu de API în documentația Meta curentă înainte de implementare: versiunea Graph API, numele exacte ale permisiunilor și câmpurile disponibile. Documentația Meta scrie permisiunea uneori `leads_retrieval`, alteori `lead_retrieval`.
> Pornește de aici: https://developers.facebook.com/documentation/ads-commerce/marketing-api/guides/lead-ads/quickstart/webhooks-integration.md

### 3.1 Aplicația Meta

- **Produse:**
  - Facebook Login for Business;
  - Webhooks: obiectul `page`, câmpul `leadgen`.
- **Permisiuni:**
  - `leads_retrieval`;
  - `pages_manage_metadata`, pentru abonarea Paginii;
  - `pages_show_list`;
  - `pages_read_engagement`;
  - `ads_management`, sau `ads_read` dacă ajunge, pentru numele reclamei și al campaniei. De verificat care e minimul necesar.
- **URL-uri obligatorii în aplicație:**
  - Deauthorize Callback;
  - Data Deletion Request Callback;
  - Privacy Policy.

### 3.2 Conectarea (OAuth, per firmă)

1. **Obținerea tokenurilor:**
   - Facebook Login → token de utilizator, schimbat pe server pe unul de lungă durată;
   - `GET /me/accounts` → Paginile și **tokenurile de Pagină**. Cele obținute dintr-un token de utilizator de lungă durată nu expiră, dar pot fi revocate.
2. **Abonarea fiecărei Pagini alese:** `POST /{page-id}/subscribed_apps?subscribed_fields=leadgen`, cu tokenul Paginii. Se verifică apoi cu `GET` pe același endpoint.
3. **Lista formularelor:** `GET /{page-id}/leadgen_forms`.
4. **Stocare:**
   - tokenurile de Pagină se stochează **criptat**, ca tokenurile ANAF. Cheia stă în managerul de secrete, niciodată în baza de date sau în cod;
   - legătura `page_id → tenant_id` e **unică**: o Pagină poate fi conectată la o singură firmă Allboard. A doua încercare primește un mesaj clar.

### 3.3 Webhook-ul

- **`GET /integrations/meta/webhook` (verificarea):** răspunde cu `hub.challenge` doar dacă `hub.verify_token` se potrivește cu secretul configurat.
- **`POST /integrations/meta/webhook` (notificările):**
  1. validează `X-Hub-Signature-256`: HMAC-SHA256 al corpului brut, cu App Secret, comparat în timp constant. Fără semnătură validă, răspunde 401 și nu salvează nimic;
  2. pentru fiecare `entry[].changes[]` cu `field == "leadgen"`, pune în coadă un job cu `leadgen_id`, `page_id`, `form_id`, `ad_id`, `adgroup_id` și `created_time`;
  3. răspunde **200 imediat**. Lead-ul se citește în job, nu în request.
- **Idempotență:** `leadgen_id` e unic în baza de date. Un webhook primit de două ori nu creează două fișe.

### 3.4 Jobul care citește lead-ul

1. **Firma:** caută tenantul după `page_id`. Dacă formularul nu e în lista urmărită de firmă, ignoră lead-ul și notează asta în jurnal.
2. **Citirea lead-ului:** `GET /{leadgen_id}`, cu tokenul Paginii. Câmpuri:
   - `created_time`, `field_data`, `form_id`;
   - `ad_id`, `ad_name`, `adset_name`, `campaign_name` (de verificat ce întoarce cu permisiunile aprobate);
   - `platform`, `is_organic`.
3. **Mapare și deduplicare** (secțiunea 4), apoi salvarea fișei, alerta și, opțional, emailul de răspuns.
4. **Erori:**
   - **Token invalid sau revocat** (eroare OAuth, cod 190): integrarea trece în „deconectat”. Apare o alertă în Azi și un email la administratorul firmei. Jobul nu se mai reîncearcă.
   - **Acces restricționat la lead-uri** (Leads Access Manager): mesaj cu pașii de rezolvare, adică adăugarea aplicației Allboard ca CRM în Business Manager-ul clientului.
   - **Limite de rată sau erori temporare:** reîncercare cu backoff exponențial, maximum 24 de ore, apoi alertă.

### 3.5 Reconcilierea (lead-urile pierdute)

- **Periodic, de exemplu la 30 de minute:** pentru fiecare formular urmărit, `GET /{form_id}/leads` cu filtrare pe `time_created` după ultima sincronizare reușită. Se creează doar lead-urile lipsă (idempotent după `leadgen_id`).
- **La conectare:** import opțional al lead-urilor recente, cu confirmarea utilizatorului. Meta păstrează lead-urile disponibile prin API un timp limitat (de verificat, în mod obișnuit 90 de zile).
- **„Sincronizează acum”** rulează reconcilierea pe loc.

---

## 4. Maparea pe fișa din CRM

Fișa de client (`deal`) are acum câmpurile: `company`, `cui`, `contact`, `email`, `phone`, `city`, `service`, `value`, `deadline`, `source`, `deliverables`, `notes`, `stage`, `stageAt`, `timeline`, `created`.

| Câmp din formularul Meta | Câmp Allboard | Observații |
|---|---|---|
| `full_name` (sau `first_name` + `last_name`) | `contact` | |
| `email` | `email` | litere mici, fără spații |
| `phone_number` | `phone` | normalizat la +40… când e număr românesc |
| `company_name` | `company` | dacă lipsește: numele contactului (persoană fizică, de exemplu un cuplu pentru o nuntă) |
| `city` | `city` | altfel, orașul implicit din setări |
| întrebări proprii | `notes` (Întrebare: Răspuns) sau `customFields` | după maparea aleasă |
| — | `source` | `"Meta Lead Ads"` (adăugat în `SOURCES`) |
| — | `stage` / `stageAt` | din setări, implicit `lead` / data de azi |
| — | `timeline` | intrare „Lead primit din Meta · {formular} · {reclamă}” |
| tot lead-ul | `meta` (câmp nou) | `{leadgenId, pageId, formId, formName, adId, adName, campaignName, platform, createdTime, fieldData}` |

- **Câmpul nou `meta`:**
  - îl adaugi în `migrate()`, după regula din CLAUDE.md;
  - **nu ajunge în portalul echipei:** nu îl adaugi în `portal_view`.
- **Deduplicare:**
  - cheia e emailul normalizat sau telefonul normalizat, căutate în fișele cu etapa diferită de `pierdut`;
  - la potrivire, completezi câmpurile goale, adaugi o intrare în `timeline` și pui răspunsurile noi în `notes`. Nu se creează fișă nouă.
- **Alerte:** un tip nou în `getAlerts()`, „Lead nou din Meta”, activ până când fișa e deschisă sau mutată din etapa inițială.

---

## 5. Securitate și GDPR

- **Tokenuri și secrete:**
  - tokenurile de Pagină, criptate la nivel de câmp;
  - App Secret și verify token, doar în managerul de secrete.
- **Jurnale:** fără date personale. Se scriu doar ID-uri (`leadgen_id`, `page_id`), nu nume, emailuri sau telefoane.
- **Deconectare (Deauthorize):** marchezi integrarea ca deconectată și ștergi tokenurile. Lead-urile deja importate rămân, pentru că sunt datele clientului.
- **Cerere de ștergere de la Meta:**
  - ștergi datele persoanei respective, așa cum cere documentația Meta pentru Data Deletion Callback;
  - răspunzi cu URL-ul de stare și codul de confirmare.
- **Rolurile:** firma care folosește Allboard e operatorul datelor, iar Allboard e persoana împuternicită. Asta se scrie în termeni și în acordul de prelucrare a datelor (DPA).

---

## 6. Fazele

| Fază | Ce | Când |
|---|---|---|
| 0 | Pașii din secțiunea 1 (SRL, site, verificarea firmei, aplicația Meta) | acum, în paralel |
| 1 | Webhook, job, mapare, reconciliere, ecranul de setări. Mod Development, doar Pagina SpaceSheep | după ce există versiunea cloud cu autentificare multi-firmă |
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
- **De integrare:** cu Lead Ads Testing Tool de la Meta, pe Pagina de test. Lead-ul trimis apare în CRM în mai puțin de un minut.
- **Reconciliere:** oprești webhook-ul, trimiți un lead de test și verifici că intră la următoarea reconciliere.

**Criterii de acceptare:**
- conectezi o Pagină și alegi un formular în mai puțin de 2 minute, fără ajutor tehnic;
- niciun lead nu se pierde și niciunul nu e dublat, nici la webhook-uri repetate, nici la căderi;
- tokenurile nu apar niciodată în clar în baza de date, în jurnale sau în răspunsurile API;
- un token revocat produce o alertă clară, nu erori tăcute.
