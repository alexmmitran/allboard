/**
 * Trimite emailurile Allboard din contul Gmail al produsului (noutățile pentru clienții firmelor).
 *
 * Aplicația (Railway) trimite aici, prin HTTPS, emailul gata scris și cheia secretă. Scriptul îl trimite
 * din contul Google în care e creat. Gmail gratuit lasă cam 100 de destinatari pe zi.
 *
 * Cum îl publici (o singură dată, 5 minute), LOGAT CU ro.allboard@gmail.com:
 *  1. Deschide https://script.google.com și apasă „Proiect nou”. Dă-i numele „Allboard · emailuri”.
 *  2. Șterge tot ce e în editor, lipește acest fișier și salvează (⌘S).
 *  3. Alege funcția „pregateste” din lista de sus și apasă „Rulează” (▶). Google cere o dată permisiunea să
 *     trimită emailuri: acceptă. Primești un email de probă, iar în „Jurnal de execuție” apare CHEIA.
 *  4. „Implementare” (Deploy) → „Implementare nouă” → tipul „Aplicație web”:
 *       - Execută ca: Eu
 *       - Cine are acces: Oricine (cheia ține străinii afară)
 *     Copiază adresa care se termină în /exec.
 *  5. În Railway, la serviciul „app” → Variables, pune tu:
 *       ALLBOARD_MAIL_URL = adresa /exec
 *       ALLBOARD_MAIL_KEY = cheia din jurnal
 *
 * Cheia nu se pune în cod și nu se trimite nimănui. Dacă a ajuns la altcineva, rulează „cheie_noua” și schimb-o în Railway.
 */

/** Rulează o dată, din editor: face cheia și trimite un email de probă către tine. */
function pregateste() {
  const props = PropertiesService.getScriptProperties();
  if (!props.getProperty('CHEIE')) cheie_noua();
  else Logger.log('Cheia există deja: ' + props.getProperty('CHEIE'));
  MailApp.sendEmail({
    to: Session.getEffectiveUser().getEmail(),
    subject: 'Allboard poate trimite emailuri',
    body: 'Proba a mers. Emailuri rămase pentru azi: ' + MailApp.getRemainingDailyQuota(),
  });
}

/** Face altă cheie. Cea veche nu mai merge. */
function cheie_noua() {
  const cheie = (Utilities.getUuid() + Utilities.getUuid()).replace(/-/g, '');
  PropertiesService.getScriptProperties().setProperty('CHEIE', cheie);
  Logger.log('ALLBOARD_MAIL_KEY = ' + cheie);
}

function doPost(e) {
  let m;
  try {
    m = JSON.parse(e.postData.contents);
  } catch (err) {
    return json_({ ok: false, error: 'cerere invalida' });
  }
  const cheie = PropertiesService.getScriptProperties().getProperty('CHEIE');
  if (!cheie || !m || m.key !== cheie) return json_({ ok: false, error: 'cheie gresita' });
  // o singură adresă pe email, fără virgule
  if (!/^[^\s@,;<>]+@[^\s@,;<>]+\.[^\s@,;<>]{2,}$/.test(String(m.to || '')) || !m.subject || !m.text) {
    return json_({ ok: false, error: 'date incomplete' });
  }

  const lock = LockService.getScriptLock();
  lock.waitLock(20000);
  try {
    // serverul reîncearcă dacă nu primește răspuns: același id nu pleacă de două ori
    const cache = CacheService.getScriptCache();
    const id = 'trimis:' + String(m.id || '').slice(0, 80);
    if (m.id && cache.get(id)) return json_({ ok: true });
    if (MailApp.getRemainingDailyQuota() < 1) return json_({ ok: false, error: 'quota' });
    const o = {
      to: String(m.to),
      subject: String(m.subject).slice(0, 200),
      body: String(m.text),
      name: String(m.name || 'Allboard').slice(0, 100),
    };
    if (m.html) o.htmlBody = String(m.html);
    if (m.replyTo) o.replyTo = String(m.replyTo);
    MailApp.sendEmail(o);
    if (m.id) cache.put(id, '1', 21600);
    return json_({ ok: true });
  } catch (err) {
    return json_({ ok: false, error: String(err).slice(0, 100) });
  } finally {
    lock.releaseLock();
  }
}

function json_(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(ContentService.MimeType.JSON);
}
