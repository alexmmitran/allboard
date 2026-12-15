# Site-ul de prezentare Allboard: instrucțiuni de implementare

**Pentru:** Claude Code. **Decizii luate de:** Alex.
**Ce construiești:** site-ul public al Allboard, cu 5 pagini, din designul aprobat în `site/design/`.
**Ce nu e:** aplicația Allboard. Site-ul e separat de `app/` și nu atinge nimic de acolo.


> **Decembrie 2026:** Alex a ales varianta închisă la culoare. Structura, paginile și regulile de accesibilitate de mai jos rămân valabile. Culorile, fonturile și layout-ul din secțiunile 1 și 3 și formularele din secțiunea 5 nu mai sunt actuale: sursa e `site/assets/css/site.css`, iar înscrierea se face în aplicație. Când se schimbă ecranele aplicației, se refac și capturile din `site/assets/img/app/`, doar cu firme inventate.

---

## 1. Sursa designului

În `site/design/` sunt cele 5 pagini aprobate, exportate de pe canvasul de design (direcția A):

| Fișier design | Pagina | URL final |
|---|---|---|
| `Main.dc.html` | Acasă | `/` |
| `Cum-functioneaza.dc.html` | Cum funcționează | `/cum-functioneaza/` |
| `Pentru-cine.dc.html` | Pentru cine e | `/pentru-cine/` |
| `Preturi.dc.html` | Prețuri | `/preturi/` |
| `Beta.dc.html` | Intră în beta | `/beta/` |

**Formatul fișierelor.** Sunt fișiere „Design Component”, adică HTML aproape normal, cu câteva elemente ale editorului de design. La conversie:
- **Scoți:**
  - `<script src="./support.js">`;
  - învelișul `<x-dc>`;
  - blocul `<helmet>`, din care păstrezi doar fonturile și stilurile de bază;
  - scriptul `<script type="text/x-dc" data-dc-script>` cu clasa `Component`.
- **`<sc-if value="{{...}}">`** sunt stări:
  - pe `Main`, `{{showPrices}}` e mereu adevărat, deci păstrezi conținutul;
  - pe `Beta`, `{{notSent}}` / `{{sent}}` sunt formularul și mesajul de mulțumire, pe care le comuți în JS (secțiunea 5).
- **Linkurile `*.dc.html`** devin URL-urile din tabel. Ancorele din pagină (`#lead`, `#oferta`…) rămân.
- **Stilurile inline** le muți într-un singur CSS, cu clase și variabile (secțiunea 3). Rezultatul trebuie să arate **identic** cu designul. Nu reinterpreta layout-ul, culorile sau textele.

Variantele B („Povestea din studio”) și C („Lista de așteptare”) de pe canvas **nu** intră în site.

---

## 2. Tehnologie și structură

- **Static:** HTML, un CSS, un JS mic, fără framework, fără npm, fără pas de build obligatoriu. Merge pe orice hosting: găzduire clasică cu cPanel, Cloudflare Pages, Netlify.
- **Header și footer:** sunt identice pe toate paginile. Ca să nu le copiezi de 5 ori, folosește un script mic, `scripts/build_site.py`, doar cu biblioteca standard Python, ca restul repo-ului. Scriptul asamblează paginile din `site/src/` și `site/src/_partials/` în `dist/site/`.

```
site/
  design/            designul aprobat (nu se modifică; e referința)
  src/
    _partials/       header.html, footer.html, head.html
    index.html
    cum-functioneaza/index.html
    pentru-cine/index.html
    preturi/index.html
    beta/index.html
    confidentialitate/index.html   ciornă, vezi secțiunea 7
    termeni/index.html             ciornă, vezi secțiunea 7
    404.html
  assets/
    css/site.css
    js/site.js
    fonts/           Outfit, DM Sans, DM Mono în woff2, găzduite local
    img/             logo.svg, favicon.svg, favicon.png, og-image.png (1200×630)
  robots.txt
  sitemap.xml
dist/site/           rezultatul de urcat pe hosting (ignorat de git)
```

- **Comenzi noi:**
  - `python3 scripts/build_site.py` → `dist/site/`;
  - `python3 tests/site_smoke.py` → testele din secțiunea 9.
- **Header:** în `_partials/header.html`, linkul paginii curente primește `aria-current="page"` și stilul activ: text închis, bold, subliniere albastră. Pe `/beta/` headerul e pe fundal închis, ca în design. Prevezi o variantă `header-dark`.

---

## 3. Sistemul vizual (din design)

```css
:root{
  --ink:#0E1B2C;      /* text principal, fundaluri închise */
  --blue:#2F5BEA;     /* accent, butoane principale */
  --blue-ink:#1D3FB8; /* text pe --blue-soft */
  --blue-soft:#DCE5FF;
  --orange:#FF6A3D;   /* doar forme și butoane pe fundal închis; NU text pe alb */
  --orange-ink:#B5401A; /* text portocaliu pe alb */
  --orange-soft:#FFF1EC;
  --ground:#EEF2F8;   /* secțiuni deschise */
  --surface-2:#F7F9FC;
  --muted:#4A5872;    /* text secundar */
  --subtle:#5A6B85;   /* etichete, note */
  --line:#D9E0EA; --line-2:#E1E6EF; --line-strong:#C3CCDB;
  --dark-2:#17263B; --dark-line:#24344D; --on-dark:#C9D2E0; --on-dark-2:#A9B6CC;
}
```

- **Fonturi:**
  - titluri: Outfit 600/700;
  - text: DM Sans 400/500/600;
  - etichete și cifre: DM Mono 500.
  - **Le găzduiești local** (woff2, `font-display: swap`), nu de la Google Fonts. Încărcarea de la Google trimite IP-ul vizitatorului către Google și e o problemă cunoscută de GDPR în UE.
- **Dimensiuni:**
  - container `max-width:1200px`, padding lateral 24px;
  - colțuri: 10–12px la butoane, 14–24px la carduri;
  - titlurile folosesc `clamp()` exact ca în design.
- **Logo:** simbolul SVG din header (trei cercuri peste o tablă albastră) plus cuvântul „allboard” cu litere mici, în Outfit 700 și `letter-spacing:-0.04em`. Îl extragi în `assets/img/logo.svg`. Faci favicon din simbol.

---

## 4. Responsive și accesibilitate

**Lățimi de verificat:** 390, 768, 1024, 1280 și 1440 px. La 390 px nu are voie să apară scroll orizontal.

**Meniul pe telefon:**
- sub 720px, meniul devine un buton „Meniu”, ca element `<button>` cu `aria-expanded` și `aria-controls`;
- deschide lista de linkuri;
- „Intră în beta” rămâne vizibil lângă buton.

**Tabelul de prețuri:** rămâne în cutia cu scroll orizontal, ca în design.

**Accesibilitate:**
- link „Sari la conținut” la începutul paginii;
- focus vizibil pe linkuri, butoane și câmpuri (contur albastru de 2px);
- contrast de minimum 4.5:1 pentru text. Paleta de mai sus respectă asta; nu folosi `--orange` ca text pe alb;
- un singur `<h1>` pe pagină, cu ierarhia `h2`/`h3` din design;
- `<details>`/`<summary>` rămân native, pentru întrebările frecvente;
- respecți `prefers-reduced-motion`, dacă adaugi animații. Designul nu are animații, deci nu adăuga.

---

## 5. Formularele

Sunt două formulare cu aceeași destinație:
- formularul scurt de pe Acasă: nume, email, firmă, domeniu;
- formularul complet de pe `/beta/`.

**Destinația, decizie pentru Alex.** Implementarea implicită, dacă nu spune altceva:
- un **Google Apps Script Web App** care scrie fiecare înscriere într-un Google Sheet, „Allboard · înscrieri beta”;
- trimite și un email de notificare la adresa Allboard.
- Scriptul îl pui în `site/forms/inscriere_beta.gs`, cu instrucțiuni de publicare pentru Alex. Alex a mai publicat Apps Script pentru formularul de studiu.
- Alternative, dacă hostingul are PHP: un `submit.php` care trimite email și scrie într-un CSV în afara folderului public. Mai târziu, în versiunea cloud, înscrierile intră direct în CRM-ul Allboard, ca lead-uri.

**Comportament:**
- **La trimitere:**
  - trimiți cu `fetch` (POST), fără reîncărcarea paginii;
  - butonul se dezactivează și afișează „Se trimite…”.
- **Validare:** câmpurile obligatorii (`required`, email valid, bifa de acord) se verifică înainte de trimitere. Erorile apar lângă câmp, cu `aria-describedby`.
- **Succes:** pe `/beta/` se înlocuiește formularul cu mesajul de mulțumire din design, care primește focus și `role="status"`. Pe Acasă apare același mesaj, scurtat.
- **Eroare:** „Nu am putut trimite. Încearcă din nou sau scrie-ne la [email].” Datele rămân completate.
- **Antispam:** un câmp ascuns de tip honeypot, plus o verificare a timpului minim de completare, de 3 secunde, pe server sau în script.
- **Date trimise în plus:**
  - pagina de origine;
  - `utm_source`, `utm_medium` și `utm_campaign`, dacă există în URL;
  - data și ora.
  - Nimic personal nu apare în URL.
- **Fără date în browser:** nimic nu se salvează în `localStorage`.

---

## 6. SEO și distribuire

**Titluri și descrieri:**

| Pagina | `<title>` | `meta description` |
|---|---|---|
| Acasă | Allboard · Clienți, contracte, echipă și bani, într-un singur loc | Software pentru firmele mici de servicii care își trimit echipele la client. De la primul mesaj la bani încasați. Intră gratuit în beta. |
| Cum funcționează | Cum funcționează · Allboard | De la lead la factură: CRM cu date ANAF, contracte din template, calendar comun, portalul echipei și deconturi calculate singure. |
| Pentru cine e | Pentru cine e · Allboard | Pentru studiouri creative și firme de evenimente care lucrează pe proiecte, cu colaboratori și echipamente comune. |
| Prețuri | Prețuri · Allboard | Plătești per echipă, nu per om. Trei pachete, de la 29 € pe lună. În beta, Allboard e gratuit. |
| Intră în beta | Intră în beta · Allboard | Primim 5–10 echipe în primul val. Gratuit, cu ajutor la pornire și acces direct la cei care construiesc Allboard. |

**În `<head>`, pe fiecare pagină:**
- `lang="ro"`;
- `canonical`;
- Open Graph (`og:title`, `og:description`, `og:image` cu `og-image.png`, `og:locale=ro_RO`);
- `theme-color` `#0E1B2C`;
- favicon.

**Fișiere separate:**
- `sitemap.xml` cu cele 5 pagini;
- `robots.txt` care permite tot și indică sitemap-ul.

**Domeniul:** `[domeniul final]`, decizie pentru Alex: allboard.ro, plus .com sau .eu cu redirect.
- Toate URL-urile absolute (canonical, sitemap, Open Graph) folosesc o singură constantă din `build_site.py`.
- **Analytics:** niciunul implicit. Dacă Alex vrea, recomandarea e un instrument fără cookie-uri (Plausible sau Umami), care nu cere banner de cookie-uri. Google Analytics cere banner de consimțământ.

---

## 7. Conținut de completat (placeholder-ele din design)

Rămân vizibile ca `[...]` până le dă Alex. Faci și o listă a lor în `site/DE-COMPLETAT.md`, generată de `build_site.py`, care caută `[` urmat de text și `]` în paginile din `src/`.

- **Datele firmei și contactul:**
  - `[Allboard SRL]`, `[CUI]`, `[email]`: datele SRL-ului nou;
  - `[link demo]`: decizie deschisă. MVP-ul pentru investitori e privat. Până la decizie, butonul „Încearcă demo-ul” se ascunde.
- **Testimonialul SpaceSheep, de pe Acasă și Pentru cine e:**
  - citatul, numele și rolul persoanei, fotografia;
  - SpaceSheep apare **doar ca testimonial de client**, nu ca firmă-soră sau partener.
- **Pagina beta:**
  - `[Durata beta-ului.]`;
  - `[Unde sunt găzduite datele și cum sunt protejate.]`.
- **Paginile legale (`/confidentialitate/` și `/termeni/`):**
  - scrii **o ciornă clar marcată „Ciornă, de verificat de un jurist înainte de publicare”**;
  - pornești de la ce colectează formularele, scopul (contactare pentru beta), temeiul (consimțământ), durata de păstrare `[de stabilit]` și drepturile GDPR;
  - **nu publica site-ul cu ciorna fără confirmarea lui Alex.**
- **Fotografii:** o fotografie de la filmare, pentru testimonial. Până atunci rămâne cutia punctată din design.

**De corectat față de design, la cererea lui Alex:**
- **RO e-Factura:**
  - pe Acasă, la „RO e-Factura inclus”, textul spune că facturile se trimit direct în sistem. Până când integrarea există în produs, schimbi formularea în „vine în beta” sau „de la prima versiune online”;
  - pe `/cum-functioneaza/` formularea e deja „vor pleca direct”.
- **Pachetele de pe `/preturi/`:** sunt ipoteze. Ce funcții intră în fiecare pachet, mai ales e-Factura, e o decizie deschisă a lui Alex. Nu inventa funcții noi.

---

## 8. Publicarea

- **Unde se urcă:** `dist/site/` e tot ce se urcă pe hosting.
- **Instrucțiuni pentru Alex,** pe înțelesul lui, în `site/PUBLICARE.md`, după ce știi hostingul ales:
  - pentru găzduire cu cPanel: urcarea prin File Manager sau FTP în `public_html`;
  - pentru Cloudflare Pages sau Netlify: conectarea la repo, cu comanda de build `python3 scripts/build_site.py` și folderul `dist/site`.
- **De verificat la publicare:**
  - HTTPS activ;
  - redirect de la `www` la varianta fără `www`, sau invers, consecvent;
  - pagina 404 funcțională.

---

## 9. Teste (`tests/site_smoke.py`, Playwright)

- **Pregătire:** construiește site-ul și îl servește local pe un port liber.
- **Pentru fiecare pagină:**
  - se încarcă fără erori în consolă, ignorând erorile de rețea externe;
  - are exact un `<h1>`, plus `<title>`, `meta description` și `canonical`;
  - nu are scroll orizontal la 390 px;
  - toate linkurile interne duc la pagini existente;
  - nu apare niciun link spre `.dc.html`.
- **Meniul pe telefon:** se deschide și se închide, iar `aria-expanded` se schimbă.
- **Formularul de pe `/beta/`, cu destinația simulată prin interceptarea cererii în Playwright:**
  - trimis gol, afișează erorile;
  - completat corect, afișează mesajul de mulțumire;
  - cu destinația căzută, afișează mesajul de eroare și păstrează datele.
- **Ce nu verifică testul:** asemănarea vizuală cu designul. Pentru asta faci capturi ale fiecărei pagini la 1440 și 390 px în `dist/site-screenshots/`, ca să le compare Alex cu canvasul.

---

## 10. Gata înseamnă

- cele 5 pagini arată ca în `site/design/`, pe desktop și pe telefon;
- formularele funcționează cap-coadă, cu destinația aleasă de Alex;
- nu se încarcă nimic de pe servere externe (fonturile sunt locale, fără trackere);
- `tests/site_smoke.py` trece;
- `site/DE-COMPLETAT.md` listează tot ce mai trebuie completat;
- `site/PUBLICARE.md` explică pas cu pas urcarea pe hostingul ales.

---

## 11. Întrebări pentru Alex, înainte de pasul de publicare

1. Ce hosting ai luat? Are PHP?
2. Domeniul final și varianta principală, cu sau fără `www`?
3. Unde ajung înscrierile: Google Sheet (implicit) sau alt loc?
4. Butonul „Încearcă demo-ul”: ascuns până la lansare, sau un demo public?
5. Vrei statistici de trafic? Dacă da, Plausible sau Umami?
