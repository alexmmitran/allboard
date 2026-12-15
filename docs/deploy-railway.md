# Allboard pe Railway

## Ce se publică

Un proiect Railway, cu două servicii din același repo GitHub:

| Serviciu | Ce servește | Configurație |
|---|---|---|
| **site** | Site-ul public, la `/`: cele 5 pagini, plus beta, termeni, confidențialitate și pagina 404. Se construiește cu `scripts/build_site.py` în `dist/site/`. | `Dockerfile` (implicit) |
| **demo** (opțional) | Demo-ul pentru investitori, la `/`: firmele demo Lumen Studio și Pulse Events, cu date fictive. Se construiește cu `mvp/build_mvp.py`. Nimic nu se salvează, iar Google nu îl indexează (`X-Robots-Tag: noindex`). | `Dockerfile.demo`, ales cu variabila `RAILWAY_DOCKERFILE_PATH` |

`railway.json` din rădăcina repo-ului se aplică automat **ambelor** servicii, de aceea are doar setările comune: build cu Dockerfile, verificarea `/healthz` și repornirea la eroare. Nu pune în el `dockerfilePath`, altfel și demo-ul ar construi site-ul. Railway a anunțat că fișierele de configurare (config-as-code) merg până la 1 ianuarie 2027; după aceea, aceleași setări se fac din Settings, la fiecare serviciu (Healthcheck Path = `/healthz`).

**Ce NU se publică:** aplicația reală (`app/allboard_server.py`) și datele SpaceSheep. Adminul n-are încă login: e protejat doar pentru că merge numai pe laptop. Ajunge în cloud abia odată cu versiunea cloud din roadmap. Imaginea „demo” ia doar `app/Allboard.html` (pagina, fără server) ca să construiască demo-ul.

## Cum funcționează

| Fișier | Ce face |
|---|---|
| `Dockerfile` | Serviciul „site”: rulează `scripts/build_site.py`, apoi pornește serverul cu `ALLBOARD_SERVICIU=site`. |
| `Dockerfile.demo` | Serviciul „demo”: rulează `mvp/build_mvp.py`, apoi pornește serverul cu `ALLBOARD_SERVICIU=demo`. |
| `scripts/server_public.py` | Server mic, doar cu biblioteca standard Python. Servește fișierele construite din memorie, comprimate, cu antete de securitate. `/healthz` răspunde „ok”. |
| `railway.json` | Setările comune: build cu Dockerfile, verificarea `/healthz` la deploy, repornire la eroare. |
| `.dockerignore` | Ține pe dinafară datele reale (`*.json`, `backup/`), `.git`, `dist/` și testele. |

**De verificat local, înainte de deploy:**

```bash
python3 scripts/build_site.py && python3 mvp/build_mvp.py
```

```bash
PORT=8080 python3 scripts/server_public.py
```

```bash
ALLBOARD_SERVICIU=demo PORT=8081 python3 scripts/server_public.py
```

Apoi deschizi http://127.0.0.1:8080 (site) și http://127.0.0.1:8081 (demo).

## Pașii, prima dată

### 1. Serviciul „site”

1. Pe [railway.com](https://railway.com): **New Project → Deploy from GitHub repo** → alegi repo-ul privat `allboard`.
2. Railway găsește singur `railway.json` și `Dockerfile`. Primul build durează cam un minut. Redenumește serviciul în **site** (Settings → Service Name).
3. **Settings → Networking → Generate Domain.** Primești un link `….up.railway.app`.
4. **Variables:** adaugi `ALLBOARD_DOMENIU` = linkul de mai sus, sau domeniul tău. De aici se fac canonical-ul, sitemap-ul și imaginea de distribuire. Apoi **Redeploy**.

### 2. Serviciul „demo” (opțional)

1. În același proiect: **+ Create → GitHub Repo** → același repo. Redenumește serviciul în **demo**.
2. **Variables:** adaugi `RAILWAY_DOCKERFILE_PATH` = `Dockerfile.demo`. Așa construiește demo-ul în loc de site.
3. **Settings → Networking → Generate Domain.**
4. Dacă vrei butonul „Încearcă demo-ul” pe site: în serviciul **site**, la **Variables**, pui `ALLBOARD_DEMO_URL` = linkul demo-ului și dai **Redeploy**. Fără variabila asta, butonul e ascuns, iar demo-ul merge doar cu link direct.

La fiecare push pe GitHub, Railway reconstruiește ambele servicii.

## Domeniul propriu: allboard.ro

Domeniul e cumpărat la Romarg; DNS-ul e la Cloudflare (planul gratuit), cu nameserverele `martha.ns.cloudflare.com` și `troy.ns.cloudflare.com` setate la Romarg.

| Adresa | Serviciul Railway | În Cloudflare |
|---|---|---|
| `allboard.ro` | site | CNAME `@` → ținta dată de Railway, **DNS only** (nor gri) |
| `app.allboard.ro` | app (Allboard în cloud) | CNAME `app` → ținta dată de Railway, DNS only |
| `demo.allboard.ro` | demo | CNAME `demo` → ținta dată de Railway, DNS only |
| `team.allboard.ro` | app (al doilea domeniu al serviciului) | CNAME `team` → ținta dată de Railway, DNS only |
| `book.allboard.ro` | book (același cod ca app) | CNAME `book` → ținta dată de Railway, DNS only |
| `client.allboard.ro` | book (al doilea domeniu al serviciului) | CNAME `client` → ținta dată de Railway, DNS only |
| `www.allboard.ro` | — | CNAME `www` → `allboard.ro`, **Proxied** (nor portocaliu) + regula „Redirect from WWW to root” |

- Fiecare domeniu are și un TXT `_railway-verify…`, cerut de Railway. Valorile sunt în Railway, la **Settings → Networking** din serviciul respectiv.
- Contul Railway e pe planul Hobby: cel mult 2 domenii proprii pe serviciu. www e rezolvat în Cloudflare, nu în Railway.
- Certificatele HTTPS le face Railway, singur. Nu pune proxy-ul Cloudflare pe înregistrările Railway: certificatul nu s-ar mai putea reînnoi.
- **team.allboard.ro** e al doilea domeniu al serviciului app (planul Hobby permite 2 domenii pe serviciu). **book** e un serviciu separat, cu același cod ca app (`RAILWAY_DOCKERFILE_PATH=Dockerfile.cloud`, `DATABASE_URL=${{Postgres.DATABASE_URL}}`, regiunea EU West). Serverul se uită la adresa cererii: pe team.allboard.ro răspunde doar portalul echipei, pe book.allboard.ro doar rezervările, fără nimic din partea de admin.
- Variabile după mutare: la site `ALLBOARD_DOMENIU=https://allboard.ro` și `ALLBOARD_DEMO_URL=https://demo.allboard.ro`; la app și book: `ALLBOARD_PUBLIC_URL=https://app.allboard.ro`, `ALLBOARD_TEAM_URL=https://team.allboard.ro`, `ALLBOARD_BOOK_URL=https://book.allboard.ro`, `ALLBOARD_CLIENT_URL=https://client.allboard.ro` (portalul clienților; se pune la amândouă abia după ce domeniul merge), `ALLBOARD_MAIL_FROM=ro.allboard@gmail.com`. Doar la app, pentru emailuri: `ALLBOARD_MAIL_URL` și `ALLBOARD_MAIL_KEY` (pașii sunt în `cloud/trimite_email.gs`). Doar la app: `ALLBOARD_PLATFORM_ADMINS` = emailul (sau emailurile, separate prin virgulă) care vede panoul `/dashboard`; opțional `ALLBOARD_CONTACT_EMAIL`. Portalul unei firme e la `team.allboard.ro/<firma>/`, rezervările la `book.allboard.ro/<firma>`; adresele vechi `/f/<firma>/` duc acolo.

## Variabile (serviciul „site” → Variables)

| Variabilă | Implicit | Ce face |
|---|---|---|
| `ALLBOARD_DOMENIU` | `https://allboard.ro` | Domeniul folosit în canonical, sitemap și og:image. |
| `ALLBOARD_DEMO_URL` | gol | Unde duce butonul „Încearcă demo-ul”. Gol = butonul e ascuns. |

`PORT` îl dă Railway singur; nu-l seta. `ALLBOARD_SERVICIU` e fixat în fiecare Dockerfile. Serviciul „demo” are o singură variabilă: `RAILWAY_DOCKERFILE_PATH=Dockerfile.demo`.

## Înainte să-l faci public

Vezi `site/DE-COMPLETAT.md`. Pe scurt:

- **Formularul de beta:** cât timp `FORM_ENDPOINT` e gol în `scripts/build_site.py`, înscrierile nu ajung nicăieri, iar formularul arată un mesaj de eroare. Publici întâi Apps Script-ul din `site/forms/inscriere_beta.gs`.
- **Datele firmei:** `FIRMA`, `CUI` și `EMAIL` apar încă între paranteze drepte.
- **Paginile legale** sunt ciorne și trebuie verificate de un jurist.
