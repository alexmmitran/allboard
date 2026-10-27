/**
 * Formular pentru studiul de pe LinkedIn
 *
 * Creează în contul tău Google un formular Google Forms complet, cu toate întrebările,
 * și un Google Sheet în care intră automat răspunsurile.
 *
 * Cum îl rulezi (o singură dată, 2 minute):
 *  1. Deschide https://script.google.com și apasă „Proiect nou”.
 *  2. Șterge tot ce e în editor și lipește acest fișier.
 *  3. Apasă „Rulează” (▶). Google îți cere o dată permisiunea să creeze formularul și sheet-ul: acceptă.
 *  4. Deschide „Jurnal de execuție” (Execution log): acolo sunt link-ul public pentru LinkedIn
 *     și link-ul de editare. Formularul apare și în Google Drive.
 *
 * Formularul are ramuri: cine alege „Evenimente” primește și câteva întrebări despre echipament
 * și evenimente; ceilalți trec direct mai departe.
 */
function creeazaFormular() {
  const form = FormApp.create('Cum îți conduci firma de servicii? · Studiu');
  form.setDescription(
    'Construim o platformă pentru firmele mici de servicii care lucrează pe proiecte, cu echipe trimise la client: ' +
    'studiouri video și foto, agenții, firme de evenimente, sonorizare și lumini, arhitecți, designeri și alții. ' +
    'Leagă clienții, contractele, programul echipei, echipamentele, plata colaboratorilor și facturile, cu RO e-Factura.\n\n' +
    'Vrem să aflăm cum lucrezi azi, ce te ajută cu adevărat și ce lipsește. Durează aproximativ 6 minute. ' +
    'Răspunsurile sunt anonime, dacă nu alegi tu să ne lași o adresă de email la final.\n\n' +
    'Alex'
  );
  form.setProgressBar(true);
  form.setCollectEmail(false);
  form.setAllowResponseEdits(false);
  form.setConfirmationMessage(
    'Mulțumim! Răspunsurile tale decid ce construim mai departe. ' +
    'Dacă ne-ai lăsat adresa de email, îți scriem când pornește beta-ul.'
  );

  // ---------- 1. Despre tine ----------
  form.addPageBreakItem().setTitle('Despre tine').setHelpText('Ca să știm cui îi folosește fiecare funcție.');

  const tip = form.addMultipleChoiceItem()
    .setTitle('În ce domeniu lucrezi?')
    .setRequired(true);

  form.addMultipleChoiceItem()
    .setTitle('Câți oameni lucrează constant cu tine, inclusiv colaboratorii?')
    .setChoiceValues(['Doar eu', '2–3', '4–10', '11–25', 'Peste 25'])
    .setRequired(true);

  form.addCheckboxItem()
    .setTitle('Cu cine lucrezi la proiecte?')
    .setHelpText('Poți bifa mai multe.')
    .setChoiceValues([
      'Angajați',
      'Colaboratori PFA sau freelanceri',
      'Alte firme, ca subcontractori',
      'Lucrez singur'
    ])
    .setRequired(true);

  form.addCheckboxItem()
    .setTitle('Cum plătești colaboratorii?')
    .setHelpText('Poți bifa mai multe.')
    .setChoiceValues([
      'Pe oră',
      'Pe zi sau pe eveniment',
      'Pe livrabil (un video, un album, o pagină)',
      'Sumă fixă lunară',
      'Nu am colaboratori'
    ])
    .setRequired(true);

  form.addMultipleChoiceItem()
    .setTitle('Ce fel de clienți ai mai des?')
    .setChoiceValues([
      'Proiecte sau evenimente punctuale',
      'Contracte lunare (abonament sau retainer)',
      'Cam la fel din ambele'
    ])
    .setRequired(true);

  form.addMultipleChoiceItem()
    .setTitle('Clienții tăi sunt mai ales:')
    .setChoiceValues(['Firme', 'Persoane fizice', 'Ambele'])
    .setRequired(true);

  form.addMultipleChoiceItem()
    .setTitle('Unde are sediul firma ta?')
    .setChoiceValues(['România', 'Alt stat din Uniunea Europeană', 'În afara Uniunii Europene'])
    .setRequired(true);

  // ---------- 1b. Doar pentru evenimente ----------
  const pagEvenimente = form.addPageBreakItem()
    .setTitle('Despre evenimentele tale')
    .setHelpText('Câteva întrebări doar pentru firmele de evenimente.');

  form.addCheckboxItem()
    .setTitle('Ce servicii oferi la evenimente?')
    .setChoiceValues([
      'Organizare și coordonare',
      'Sonorizare',
      'Lumini și scenă',
      'Ecrane LED și proiecție',
      'DJ sau MC',
      'Foto-video de eveniment',
      'Foto-booth',
      'Decor și mobilier'
    ])
    .showOtherOption(true)
    .setRequired(true);

  form.addMultipleChoiceItem()
    .setTitle('Câte evenimente faci, în medie, pe lună?')
    .setChoiceValues(['Sub 4', '4–10', '11–20', 'Peste 20'])
    .setRequired(true);

  form.addCheckboxItem()
    .setTitle('Ți s-a întâmplat în ultimul an?')
    .setHelpText('Poți bifa mai multe.')
    .setChoiceValues([
      'Același echipament promis la două evenimente în aceeași zi',
      'Echipament uitat, lipsă sau nereturnat după eveniment',
      'Un tehnician programat în două locuri',
      'O schimbare de program aflată prea târziu',
      'Niciuna'
    ])
    .setRequired(true);

  // ---------- 2. Cum lucrezi azi ----------
  const pagAzi = form.addPageBreakItem().setTitle('Cum lucrezi azi');

  form.addCheckboxGridItem()
    .setTitle('Cu ce ții evidența pentru fiecare dintre acestea?')
    .setHelpText('Poți bifa mai multe pe un rând.')
    .setRows([
      'Clienți și oferte',
      'Contracte',
      'Programul echipei',
      'Echipamente și rezervări',
      'Plata colaboratorilor',
      'Facturi și încasări',
      'Cereri și feedback de la clienți'
    ])
    .setColumns([
      'Excel sau Google Sheets',
      'WhatsApp sau email',
      'Un program dedicat',
      'Hârtie sau din memorie',
      'Nu e cazul'
    ]);

  form.addTextItem()
    .setTitle('Dacă folosești un program dedicat, care e?')
    .setHelpText('De exemplu SmartBill, HoneyBook, Notion, Trello. Opțional.');

  const dureri = form.addCheckboxItem()
    .setTitle('Care sunt cele mai mari bătăi de cap în partea de administrare?')
    .setHelpText('Alege cel mult 3.')
    .setChoiceValues([
      'Oferte rămase fără follow-up',
      'Contracte scrise de la zero sau copiate de mână',
      'Nu știu sigur cine e liber și cine lucrează la ce',
      'Suprapuneri în calendarul echipei',
      'Echipament rezervat de două ori sau nereturnat',
      'Calculul sumelor datorate colaboratorilor',
      'Urmărirea contractelor lunare și a reînnoirilor',
      'Facturarea și încărcarea în RO e-Factura',
      'Încasări întârziate',
      'Cererile și programările clienților, pierdute pe WhatsApp',
      'Revizii și feedback de la clienți'
    ])
    .showOtherOption(true)
    .setRequired(true);
  dureri.setValidation(FormApp.createCheckboxValidation().requireSelectAtMost(3).build());

  form.addMultipleChoiceItem()
    .setTitle('Cât timp pe săptămână îți ia administrarea (oferte, contracte, programări, plăți, facturi)?')
    .setChoiceValues(['Sub 2 ore', '2–5 ore', '5–10 ore', 'Peste 10 ore'])
    .setRequired(true);

  form.addCheckboxItem()
    .setTitle('Cum îți trimit clienții cererile, programările și feedback-ul?')
    .setHelpText('Poți bifa mai multe.')
    .setChoiceValues(['WhatsApp', 'Email', 'Telefon', 'Un formular sau o platformă', 'Întâlniri față în față'])
    .showOtherOption(true)
    .setRequired(true);

  // ---------- 3. Ce face platforma azi ----------
  const deja = [
    'Fișă de client cu datele firmei preluate de la ANAF după CUI',
    'Contracte completate automat din fișa clientului, din template-urile tale',
    'Proiect creat singur la semnarea contractului, cu echipa și kickoff-ul în calendar',
    'Calendar comun al echipei, cu alertă când cineva e programat de două ori',
    'Contracte lunare: livrabilele fiecărei luni și alertă la reînnoire',
    'Inventar de echipamente, rezervat pe proiecte, cu alertă la rezervare dublă sau nereturnare',
    'Cont pentru fiecare colaborator: programul lui, echipamentul de luat și suma de facturat, calculată automat',
    'Facturi, încasări, plăți către colaboratori și cheltuieli într-un singur loc',
    'Emailuri din template, trimise din Gmail-ul firmei',
    'Etape, contracte și termeni potriviți domeniului tău (de exemplu pentru evenimente)'
  ];
  form.addPageBreakItem()
    .setTitle('Ce face platforma azi')
    .setHelpText('Acestea funcționează deja și le folosim zilnic într-un studio de producție video. Spune-ne cât de utile ar fi pentru tine.');

  form.addGridItem()
    .setTitle('Cât de des ai folosi fiecare?')
    .setRows(deja)
    .setColumns(['Nu am nevoie', 'Din când în când', 'Săptămânal', 'Zilnic'])
    .setRequired(true);

  form.addMultipleChoiceItem()
    .setTitle('Dacă ar fi să alegi una singură, care te-ar convinge să încerci platforma?')
    .setChoiceValues(deja.concat(['Niciuna dintre ele']))
    .setRequired(true);

  // ---------- 4. Ce urmează ----------
  const urmeaza = [
    'Trimiterea automată a facturilor în RO e-Factura (din prima versiune)',
    'Semnarea electronică a contractelor',
    'Portal pentru clienții tăi: programări din calendarul echipei, cereri și feedback, fără WhatsApp',
    'Versiunea în cloud, folosită de pe orice laptop sau telefon'
  ];
  form.addPageBreakItem()
    .setTitle('Ce construim acum')
    .setHelpText('Acestea sunt în lucru. Ne ajută să știm cât de mult contează pentru tine.');

  form.addGridItem()
    .setTitle('Cât de important ar fi fiecare pentru tine?')
    .setRows(urmeaza)
    .setColumns(['Deloc', 'Puțin', 'Important', 'Esențial'])
    .setRequired(true);

  form.addMultipleChoiceItem()
    .setTitle('Clienții tăi ar folosi un portal în care să facă programări, să trimită cereri și să lase feedback?')
    .setChoiceValues([
      'Da, majoritatea',
      'Unii da, alții ar rămâne pe WhatsApp sau telefon',
      'Puțini',
      'Nu știu'
    ])
    .setRequired(true);

  // ---------- 5. Ce lipsește ----------
  form.addPageBreakItem().setTitle('Ce lipsește');

  form.addCheckboxItem()
    .setTitle('Ce altceva ți-ar fi util?')
    .setHelpText('Poți bifa oricâte.')
    .setChoiceValues([
      'Aplicație de mobil',
      'Oferte cu pachete și prețuri, acceptate online de client',
      'Plata facturilor online, cu cardul',
      'Pontaj: cât timp merge pe fiecare proiect',
      'Profitul pe fiecare proiect',
      'Stoc de materiale și consumabile',
      'Liste de verificare pentru fiecare eveniment sau lucrare',
      'Sincronizare cu Google Calendar',
      'Livrarea materialelor prin Google Drive, Dropbox sau Frame.io',
      'Asistent AI care scrie oferte și emailuri',
      'Mai multe limbi și monede'
    ])
    .showOtherOption(true);

  form.addParagraphTextItem()
    .setTitle('Dacă ai putea cere o singură funcție, care ar fi și ce problemă ți-ar rezolva?');

  form.addCheckboxItem()
    .setTitle('Ce te-ar face să nu folosești o platformă ca asta?')
    .setChoiceValues([
      'Prețul',
      'Timpul necesar ca să-mi mut datele',
      'Echipa nu ar folosi-o',
      'Grija pentru siguranța datelor',
      'Folosesc deja ceva care merge bine',
      'Nimic, aș încerca-o'
    ])
    .showOtherOption(true);

  // ---------- 6. Preț ----------
  form.addPageBreakItem()
    .setTitle('Preț')
    .setHelpText('Prețurile sunt pe lună, pentru toată echipa, nu pe utilizator. Sunt ipoteze pe care le testăm.');

  form.addMultipleChoiceItem()
    .setTitle('Care pachet ți s-ar potrivi?')
    .setChoiceValues([
      'Start · 29 € pe lună · până la 3 oameni: clienți, contracte, email, calendar',
      'Echipă · 59 € pe lună · până la 10 oameni: plus proiecte, abonamente lunare, echipamente, automatizări',
      'Agenție · 119 € pe lună · echipe mari: plus portal colaboratori, plăți colaboratori, RO e-Factura, rapoarte',
      'Niciunul, e prea scump pentru ce primesc',
      'Aș folosi-o doar gratuit'
    ])
    .setRequired(true);

  form.addMultipleChoiceItem()
    .setTitle('Cât de mult contează ca RO e-Factura să fie inclusă în pachetul tău?')
    .setChoiceValues([
      'Esențial, altfel nu aș lua platforma',
      'Aș plăti în plus pentru ea',
      'Nu contează, facturez din alt program',
      'Nu e cazul'
    ])
    .setRequired(true);

  form.addMultipleChoiceItem()
    .setTitle('Ce fel de preț preferi?')
    .setChoiceValues([
      'Un preț fix pentru toată echipa',
      'Un preț pentru fiecare utilizator',
      'Nu contează'
    ]);

  // ---------- 7. Beta ----------
  form.addPageBreakItem()
    .setTitle('Testează platforma')
    .setHelpText('Căutăm 5–10 echipe, din producția creativă și din evenimente, care să folosească platforma gratuit în beta și să ne spună sincer ce merge și ce nu.');

  form.addMultipleChoiceItem()
    .setTitle('Te interesează să testezi platforma gratuit în beta?')
    .setChoiceValues(['Da', 'Poate, aș vrea mai multe detalii', 'Nu acum'])
    .setRequired(true);

  form.addTextItem()
    .setTitle('Adresa ta de email')
    .setHelpText('Opțional. O folosim doar ca să te contactăm despre beta și o ștergem la cerere.')
    .setValidation(FormApp.createTextValidation().requireTextIsEmail().build());

  form.addParagraphTextItem()
    .setTitle('Mai vrei să ne spui ceva?')
    .setHelpText('Opțional.');

  // ---------- Ramificarea: doar firmele de evenimente văd pagina despre evenimente ----------
  const sari = pagAzi;
  tip.setChoices([
    tip.createChoice('Studio de producție video sau foto', sari),
    tip.createChoice('Agenție de publicitate, marketing sau social media', sari),
    tip.createChoice('Videograf sau fotograf independent', sari),
    tip.createChoice('Studio de design sau branding', sari),
    tip.createChoice('Evenimente: organizare, sonorizare, lumini, DJ, foto-booth', pagEvenimente),
    tip.createChoice('Arhitectură sau design interior', sari),
    tip.createChoice('Traduceri', sari),
    tip.createChoice('Curățenie sau facility management', sari),
    tip.createChoice('Instalații: electrice, sanitare, fotovoltaice', sari),
    tip.createChoice('Contabilitate sau consultanță', sari),
    tip.createChoice('Alt domeniu de servicii', sari)
  ]);

  // ---------- Răspunsurile intră într-un Google Sheet ----------
  const sheet = SpreadsheetApp.create('Răspunsuri · Studiu firme de servicii');
  form.setDestination(FormApp.DestinationType.SPREADSHEET, sheet.getId());

  const publicUrl = form.getPublishedUrl();
  let shortUrl = publicUrl;
  try { shortUrl = form.shortenFormUrl(publicUrl); } catch (e) {}

  Logger.log('Link pentru LinkedIn: ' + shortUrl);
  Logger.log('Editezi formularul aici: ' + form.getEditUrl());
  Logger.log('Răspunsurile apar aici: ' + sheet.getUrl());
}
