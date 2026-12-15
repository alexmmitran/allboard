/**
 * Înscrierile în beta de pe site-ul Allboard
 *
 * Primește formularele de pe site (Acasă și /beta/), scrie fiecare înscriere într-un Google Sheet
 * „Allboard · înscrieri beta” și trimite un email de notificare.
 *
 * Cum îl publici (o singură dată, 5 minute):
 *  1. Deschide https://script.google.com și apasă „Proiect nou”. Dă-i numele „Allboard · înscrieri beta”.
 *  2. Șterge tot ce e în editor și lipește acest fișier.
 *  3. Mai jos, la NOTIFICARE_EMAIL, scrie adresa la care vrei să primești notificările. Salvează (⌘S).
 *  4. Alege funcția „pregateste” din lista de sus și apasă „Rulează” (▶). Google îți cere o dată
 *     permisiunea să creeze sheet-ul și să trimită emailuri: acceptă. În „Jurnal de execuție” apare
 *     linkul sheet-ului; îl găsești și în Google Drive.
 *  5. Apasă „Implementare” (Deploy) → „Implementare nouă” → tipul „Aplicație web” (Web app):
 *       - Execută ca: Eu (contul tău)
 *       - Cine are acces: Oricine (Anyone)
 *     Apasă „Implementează” și copiază adresa care se termină în /exec.
 *  6. Dă adresa lui Claude Code sau pune-o în scripts/build_site.py, la FORM_ENDPOINT, apoi
 *     reconstruiește site-ul. De acum, înscrierile intră în sheet.
 *
 * Dacă modifici scriptul mai târziu: „Implementare” → „Gestionează implementările” → creionul →
 * „Versiune nouă”. Așa adresa /exec rămâne aceeași.
 */

const NOTIFICARE_EMAIL = 'ro.allboard@gmail.com';   // adresa care primește notificarea la fiecare înscriere
const NUME_SHEET = 'Allboard · înscrieri beta';
const DURATA_MINIMA_MS = 3000;        // sub 3 secunde de completare e aproape sigur un robot

const COLOANE = [
  ['primit_la', 'Primit la'],
  ['formular', 'Formular'],
  ['nume', 'Nume'],
  ['email', 'Email'],
  ['telefon', 'Telefon'],
  ['firma', 'Firma'],
  ['domeniu', 'Domeniul'],
  ['oameni', 'Oameni'],
  ['azi', 'Lucrează azi cu'],
  ['mesaj', 'Ce îl încurcă'],
  ['acord', 'Acord contact'],
  ['pagina', 'Pagina'],
  ['utm_source', 'utm_source'],
  ['utm_medium', 'utm_medium'],
  ['utm_campaign', 'utm_campaign'],
  ['trimis_la', 'Trimis la (browser)'],
];

/** Rulează o dată, din editor: creează sheet-ul și își ține minte unde e. */
function pregateste() {
  foaie_();
  Logger.log('Sheet-ul e gata: ' + SpreadsheetApp.openById(idSheet_()).getUrl());
}

/** Primește formularul de pe site. Răspunde mereu cu JSON: {ok: true} sau {ok: false}. */
function doPost(e) {
  const p = (e && e.parameter) || {};

  // Roboții primesc „ok”, ca să nu încerce altceva, dar nu se salvează nimic.
  if (p.website) return json_({ ok: true });
  if (Number(p.durata_ms || 0) < DURATA_MINIMA_MS) return json_({ ok: true });

  const email = curat_(p.email).toLowerCase();
  if (!curat_(p.nume) || !curat_(p.firma) || !/^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(email)) {
    return json_({ ok: false, eroare: 'date incomplete' });
  }

  // Același email trimis de mai multe ori într-un minut se salvează o singură dată.
  const cache = CacheService.getScriptCache();
  if (cache.get('trimis:' + email)) return json_({ ok: true });

  const lock = LockService.getScriptLock();
  lock.waitLock(10000);
  try {
    const rand = COLOANE.map(function (c) {
      if (c[0] === 'primit_la') return new Date();
      if (c[0] === 'email') return email;
      return faraFormule_(curat_(p[c[0]]));
    });
    foaie_().appendRow(rand);
    cache.put('trimis:' + email, '1', 60);
  } finally {
    lock.releaseLock();
  }

  notifica_(p, email);
  return json_({ ok: true });
}

function notifica_(p, email) {
  if (!NOTIFICARE_EMAIL || NOTIFICARE_EMAIL.indexOf('@') < 0) return;
  const linii = COLOANE
    .filter(function (c) { return c[0] !== 'primit_la'; })
    .map(function (c) { return c[1] + ': ' + (c[0] === 'email' ? email : curat_(p[c[0]]) || '—'); });
  MailApp.sendEmail({
    to: NOTIFICARE_EMAIL,
    subject: 'Înscriere nouă în beta: ' + curat_(p.firma),
    body: linii.join('\n') + '\n\nToate înscrierile: ' + SpreadsheetApp.openById(idSheet_()).getUrl(),
  });
}

function foaie_() {
  const props = PropertiesService.getScriptProperties();
  let id = props.getProperty('SHEET_ID');
  if (!id) {
    const ss = SpreadsheetApp.create(NUME_SHEET);
    const sh = ss.getSheets()[0];
    sh.setName('Înscrieri');
    sh.appendRow(COLOANE.map(function (c) { return c[1]; }));
    sh.setFrozenRows(1);
    sh.getRange(1, 1, 1, COLOANE.length).setFontWeight('bold');
    id = ss.getId();
    props.setProperty('SHEET_ID', id);
  }
  return SpreadsheetApp.openById(id).getSheets()[0];
}

function idSheet_() {
  foaie_();
  return PropertiesService.getScriptProperties().getProperty('SHEET_ID');
}

function curat_(v) {
  return String(v == null ? '' : v).trim().slice(0, 2000);
}

/** Un text care începe cu =, +, - sau @ ar fi interpretat de Sheets ca formulă. */
function faraFormule_(v) {
  return /^[=+\-@]/.test(v) ? "'" + v : v;
}

function json_(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(ContentService.MimeType.JSON);
}
