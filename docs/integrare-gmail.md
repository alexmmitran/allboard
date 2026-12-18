# Emailuri trimise direct din Gmail (doar în cloud)

**Stare (18 decembrie 2026):** codul e gata și testat cu un Google de probă. Partea din Google Cloud e făcută (pașii 1–5 și 7 de mai jos): proiectul `allboard-518109`, deținut de ro.allboard@gmail.com, cu Gmail API pornit, ecranul de acord „Allboard”, cele trei permisiuni, clientul „Allboard cloud” și aplicația „In production”, încă neverificată. Logo-ul nu e pus: cu logo, Google cere verificarea înainte să-l arate. Mai trebuie: cheile în Railway (pasul 6; sunt în `chei-google-allboard.txt`, în folderul `allboard` de pe Desktop, în afara codului), codul publicat și proba (pasul 8). Fără cele trei chei din Railway, funcția nu apare nicăieri: aplicația deschide emailul în Gmail, gata scris, ca până acum. Versiunea locală (SpaceSheep pe laptop) și MVP-ul nu o au.

**Pe scurt:** fiecare firmă își conectează o dată contul Gmail, din Setări → Gmail. De atunci, butonul din fereastra de email e „Trimite”: emailul pleacă direct din contul firmei, cu atașamente, apare în Trimise în Gmail, iar răspunsurile vin în Gmail, ca de obicei. În /dashboard, Alex conectează ro.allboard@gmail.com și scrie lead-urilor, firmelor și celor invitați direct de acolo.

Codul: `cloud/google_mail.py` (regulile: conectarea, emailul, erorile), zona „Gmail” din `cloud/allboard_cloud.py` (tabelul `gmail_links`, adresele, trimiterea), zona „Gmail conectat” din `app/Allboard.html` (ecranele, prefixul `gm`) și `compose()` din `cloud/dashboard.html`.

---

## 1. Ce are de făcut Alex

Totul se face o singură dată, logat cu ro.allboard@gmail.com (sau cu contul care va deține aplicația Google).

1. **Proiectul Google Cloud.** Pe console.cloud.google.com → selectorul de proiecte → New project, cu numele „Allboard”.
2. **Gmail API.** APIs & Services → Library → caută „Gmail API” → Enable.
3. **Ecranul de acord** (Google Auth Platform → Branding, fost „OAuth consent screen”):
   - User type: **External**;
   - App name: **Allboard**, emailul de suport ro.allboard@gmail.com, logo-ul Allboard (120×120);
   - App home page: `https://allboard.ro`, Privacy policy: `https://allboard.ro/confidentialitate/`, Terms: `https://allboard.ro/termeni/`;
   - Authorized domains: `allboard.ro`.
4. **Permisiunile** (Data Access → Add or remove scopes): bifează doar `openid`, `.../auth/userinfo.email` și `.../auth/gmail.send`. Nimic altceva: cu mai multe, verificarea Google e mult mai grea.
5. **Clientul OAuth** (Clients → Create client):
   - tip: **Web application**, nume: „Allboard cloud”;
   - Authorized redirect URIs: `https://app.allboard.ro/integrations/google/intoarcere`
   - copiezi **Client ID** și **Client secret**.
6. **Cheile în Railway**, la serviciul `app` (nu la `site` sau `demo`):

   | Variabilă | Ce pui |
   |---|---|
   | `ALLBOARD_GOOGLE_CLIENT_ID` | Client ID de la pasul 5 |
   | `ALLBOARD_GOOGLE_CLIENT_SECRET` | Client secret de la pasul 5 |
   | `ALLBOARD_GOOGLE_KEY` | cheia cu care criptăm accesul la conturi, minimum 32 de caractere. O faci cu `python3 -c "import secrets;print(secrets.token_urlsafe(48))"` și o păstrezi și în managerul de parole. Dacă se pierde sau se schimbă, toate firmele reconectează Gmail |

   Cheile nu se trimit pe chat sau pe email.
7. **Publicarea aplicației Google** (Audience → Publish app → „In production”). Important: cât aplicația e „Testing”, Google taie accesul după 7 zile și fiecare firmă ar trebui să reconecteze săptămânal.
8. **Proba:** în Allboard, Setări → Gmail → Conectează Gmail, alegi contul SpaceSheep, apoi trimiți un email de probă către tine din fișa unui client.

### Verificarea Google (pentru celelalte firme)

`gmail.send` e o permisiune „sensibilă”. Până la verificare:

- Google arată un ecran „Google hasn't verified this app”; se trece de el cu Advanced → Go to Allboard. E în regulă pentru SpaceSheep și pentru primele echipe din beta, dacă le spui dinainte;
- pot conecta cel mult 100 de conturi în total.

Ca să dispară ecranul, Verification Center → Submit for verification. Google cere:
- politica de confidențialitate cu secțiunea despre Gmail (e pe site, la `#gmail`, cu fraza despre Limited Use);
- domeniul allboard.ro verificat în Google Search Console, cu același cont;
- un film scurt (YouTube, nelistat) în care se vede: ecranul de acord cu numele Allboard și adresa clientului OAuth, conectarea din Setări → Gmail și un email trimis din Allboard care apare în Trimise;
- o explicație de ce e nevoie de `gmail.send`: „Allboard lets small service businesses send offers, contracts and confirmations to their own clients from their own Gmail account, with one click from the CRM. We only send messages the user writes and sends; we never read the mailbox.”

Pentru `gmail.send` nu e nevoie de evaluarea de securitate plătită (CASA): aceea e doar pentru permisiunile care citesc emailuri.

---

## 2. Cum merge

### Conectarea

1. Setări → Gmail → „Conectează Gmail” (`POST /api/gmail {action:"start"}`). Serverul face o sesiune `gmail` de 30 de minute, legată de firmă și de omul logat, și trimite browserul la Google cu `access_type=offline` și `prompt=consent`, ca să primim mereu tokenul de reîmprospătare.
2. Google întoarce la `/integrations/google/intoarcere?code=…&state=…`. Adresa merge doar în sesiunea care a pornit conectarea, o singură dată. Fără `gmail.send` bifat, conectarea e refuzată (`?gmail=drept`).
3. Serverul schimbă codul pe tokenuri, ia adresa din `id_token` și păstrează în `gmail_links` adresa și tokenul de reîmprospătare, criptat cu `ALLBOARD_GOOGLE_KEY` (`seal` din `meta_leads.py`, legat de firmă). Tokenul de acces stă doar în memoria serverului, cel mult o oră.
4. Un cont pe firmă. Dacă se conectează alt cont Google, accesul celui vechi e retras la Google.

Din /dashboard, aceiași pași, pentru rândul `platforma` din `tenants` (contul Allboard), prin `/api/dashboard/gmail`, care cere adminul platformei.

### Trimiterea

`POST /api/gmail {action:"trimite", to, cc, subject, body, name, files:[{name, type, data}]}`:
- `to`/`cc`: cel mult 10 adrese în total; `files`: cel mult 10, cu totul 17 MB (în MIME cresc cu o treime, iar Gmail primește cel mult 25 MB);
- emailul e construit pe server (`gm.build`): text UTF-8, expeditorul e adresa conectată, cu numele firmei; antetele nu pot avea rânduri noi, deci nu se pot strecura destinatari;
- pleacă prin `upload/gmail/v1/users/me/messages/send` (`message/rfc822`). Dacă tokenul de acces a expirat, se cere unul nou și se încearcă o dată;
- cel mult 100 de emailuri pe oră de la o firmă; Gmail are și el limite pe zi (în jur de 500 pentru Gmail gratuit, 2.000 pentru Google Workspace);
- serverul nu păstrează emailul. Aplicația îl trece în istoric (`D.emails`, cronologia clientului), ca și până acum.

În /dashboard, un email scris unui lead sau unei firme se notează în `plat_mail` cu regula `scris` (apare la „Ultimele emailuri” și la lead, ca „Scris de tine”), iar un lead „Nou” devine „Contactat”. Nu intră în limita zilnică a emailurilor automate, care pleacă în continuare prin `trimite_email.gs`.

### Erorile

| Ce spune Google | Ce face Allboard |
|---|---|
| `invalid_grant` (acces retras, parolă schimbată, cont șters) | șterge tokenul, firma vede „Conectează-l din nou” în Setări și în fereastra de email |
| lipsește `gmail.send` | la fel, cu mesajul despre permisiune |
| limita zilnică (429) | emailul nu pleacă, contul rămâne conectat |
| adresă sau email refuzat (400) | emailul nu pleacă, mesaj despre adrese și atașamente |
| altceva, rețea | „încearcă din nou peste un minut” |

Când emailul nu pleacă, fereastra rămâne deschisă cu tot textul, iar butonul „Deschide în Gmail” revine dacă accesul a fost retras.

### Unde mai apare

- Fereastra de email (`mEmail`): „De la” arată contul conectat, apar „Atașamente” și butonul „Trimite”. Fără Gmail conectat: vechiul „Deschide în Gmail”, plus îndemnul să conectezi.
- Mesajele de acces la portalul echipei și al clienților (`mAccess`, `mClAccess`): „Trimite pe email” deschide emailul cu mesajul gata scris; „Înapoi” revine la mesaj, ca parola să nu se piardă.
- Anunțul pentru un material nou (`cl-tell`): „Trimite anunțul clientului”.
- /dashboard: „Scrie email” la fiecare lead, firmă și invitație deschisă (cu linkul invitației gata pus).

### Testele

`test_gmail_rules` și `test_gmail` din `tests/cloud_smoke.py`, cu `FakeGoogle` în locul Google (`ALLBOARD_GOOGLE_TEST_URL`): conectarea, separarea firmelor, criptarea, atașamentele și diacriticele, tokenul expirat, accesul retras, deconectarea, dashboard-ul și jurnalul fără tokenuri.
