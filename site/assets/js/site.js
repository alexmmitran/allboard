/* Site-ul public Allboard: meniul de pe telefon și pașii din prima pagină.
   Fără biblioteci, fără cookie-uri, fără localStorage. */
(function () {
  'use strict';

  /* ---------- Meniul de pe telefon ---------- */
  var nav = document.querySelector('.nav');
  var toggle = nav && nav.querySelector('.nav-toggle');
  if (toggle) {
    var setOpen = function (open) {
      nav.classList.toggle('is-open', open);
      toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
    };
    toggle.addEventListener('click', function () {
      setOpen(toggle.getAttribute('aria-expanded') !== 'true');
    });
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' && nav.classList.contains('is-open')) { setOpen(false); toggle.focus(); }
    });
    document.addEventListener('click', function (e) {
      if (nav.classList.contains('is-open') && !nav.contains(e.target)) setOpen(false);
    });
    nav.querySelectorAll('.nav-links a').forEach(function (a) {
      a.addEventListener('click', function () { setOpen(false); });
    });
  }

  /* ---------- Pașii din prima pagină: fiecare arată ecranul lui din aplicație ---------- */
  var ecran = document.getElementById('ecran-pas');
  var pasi = document.querySelectorAll('.steps button');
  pasi.forEach(function (b) {
    // imaginea se încarcă dinainte, când mouse-ul sau tastatura ajunge la pas
    var incarca = function () { new Image().src = b.getAttribute('data-img'); };
    b.addEventListener('mouseenter', incarca);
    b.addEventListener('focus', incarca);
    b.addEventListener('click', function () {
      pasi.forEach(function (x) { x.setAttribute('aria-pressed', x === b ? 'true' : 'false'); });
      ecran.src = b.getAttribute('data-img');
      ecran.alt = b.getAttribute('data-alt');
    });
  });
})();
