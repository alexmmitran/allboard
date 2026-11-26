/* Site-ul public Allboard: meniul de pe telefon și formularele de înscriere în beta.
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

  /* ---------- Formulare ---------- */
  var startedAt = Date.now();
  var EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/;

  function utm() {
    var q = new URLSearchParams(location.search), out = {};
    ['utm_source', 'utm_medium', 'utm_campaign'].forEach(function (k) {
      var v = q.get(k);
      if (v) out[k] = v.slice(0, 200);
    });
    return out;
  }

  function errorFor(input) {
    var id = 'eroare-' + input.form.getAttribute('data-form') + '-' + input.name;
    var el = document.getElementById(id);
    if (!el) {
      el = document.createElement('p');
      el.className = 'field-error';
      el.id = id;
      el.hidden = true;
      input.closest('label').insertAdjacentElement('afterend', el);
    }
    return el;
  }

  function isValid(input) {
    if (input.type === 'checkbox') return !input.required || input.checked;
    var v = input.value.trim();
    if (input.required && !v) return false;
    if (input.type === 'email' && v && !EMAIL_RE.test(v)) return false;
    return true;
  }

  function showError(input, ok) {
    var el = errorFor(input);
    var describedBy = (input.getAttribute('aria-describedby') || '').split(' ').filter(function (x) { return x && x !== el.id; });
    if (ok) {
      el.hidden = true;
      el.textContent = '';
      input.removeAttribute('aria-invalid');
    } else {
      el.textContent = input.getAttribute('data-msg') || 'Completează acest câmp.';
      el.hidden = false;
      input.setAttribute('aria-invalid', 'true');
      describedBy.push(el.id);
    }
    if (describedBy.length) input.setAttribute('aria-describedby', describedBy.join(' '));
    else input.removeAttribute('aria-describedby');
  }

  function validate(form) {
    var first = null;
    form.querySelectorAll('[data-msg]').forEach(function (input) {
      var ok = isValid(input);
      showError(input, ok);
      if (!ok && !first) first = input;
    });
    if (first) first.focus();
    return !first;
  }

  function collect(form) {
    var data = new URLSearchParams();
    var fd = new FormData(form);
    var multi = {};
    fd.forEach(function (value, key) {
      if (key === 'website') return;
      if (key === 'azi') { (multi[key] = multi[key] || []).push(value); return; }
      data.append(key, String(value).trim());
    });
    Object.keys(multi).forEach(function (k) { data.append(k, multi[k].join(', ')); });
    data.append('formular', form.getAttribute('data-form'));
    data.append('pagina', location.pathname);
    data.append('trimis_la', new Date().toISOString());
    data.append('durata_ms', String(Date.now() - startedAt));
    var u = utm();
    Object.keys(u).forEach(function (k) { data.append(k, u[k]); });
    return data;
  }

  function showThanks(form) {
    var card = form.parentElement;
    var thanks = card.querySelector('[data-form-thanks]');
    form.hidden = true;
    thanks.hidden = false;
    thanks.focus();
  }

  document.querySelectorAll('form[data-form]').forEach(function (form) {
    var button = form.querySelector('button[type="submit"]');
    var label = button.textContent;
    var alertBox = form.querySelector('[data-form-error]');

    // Eroarea dispare cât scrii, nu la ieșirea din câmp: altfel pagina se mută sub mouse exact la click.
    form.querySelectorAll('[data-msg]').forEach(function (input) {
      var ev = input.type === 'checkbox' ? 'change' : 'input';
      input.addEventListener(ev, function () {
        if (input.getAttribute('aria-invalid') === 'true') showError(input, isValid(input));
      });
    });

    form.addEventListener('submit', function (e) {
      e.preventDefault();
      alertBox.hidden = true;
      if (!validate(form)) return;

      // Capcana pentru roboți: câmpul ascuns e completat. Robotul vede „succes”, dar nu se trimite nimic.
      // Timpul minim de completare (durata_ms) îl verifică Apps Script-ul, pe server.
      var hp = form.querySelector('input[name="website"]');
      if (hp && hp.value) { showThanks(form); return; }

      var endpoint = form.getAttribute('data-endpoint');
      button.disabled = true;
      button.textContent = 'Se trimite…';

      var done = function (ok) {
        button.disabled = false;
        button.textContent = label;
        if (ok) { showThanks(form); return; }
        alertBox.hidden = false;
        alertBox.setAttribute('tabindex', '-1');
        alertBox.focus();
      };

      if (!endpoint) {
        console.warn('Allboard: formularul nu are încă adresa de trimitere (FORM_ENDPOINT din scripts/build_site.py).');
        done(false);
        return;
      }

      fetch(endpoint, { method: 'POST', body: collect(form) })
        .then(function (r) { return r.ok ? r.json() : { ok: false }; })
        .then(function (res) { done(!!(res && res.ok)); })
        .catch(function () { done(false); });
    });
  });
})();
