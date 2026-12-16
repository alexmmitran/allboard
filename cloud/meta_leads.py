"""Formularele din reclamele Facebook și Instagram (Meta Lead Ads), doar în cloud: regulile.

Fără bază de date și fără server HTTP: semnăturile Meta, criptarea tokenurilor, cererile către Graph API, cum devine un
răspuns din formular o fișă din CRM și cum intră fișa în datele firmei (D). Coada, conectarea și ecranele sunt în
allboard_cloud.py. Specificația: docs/integrare-meta-lead-ads.md.

  docs „metaleads”  jurnalul lead-urilor puse în CRM: {n: ultimul număr, cut: ultimul număr șters din jurnal, items: [...]}
  D.metaN           până la ce număr din jurnal sunt lead-urile puse în D. O copie veche, salvată de un tab deschis
                    demult, are un număr mai mic, deci serverul pune la loc ce-i lipsește (merge). O fișă ștearsă de firmă
                    nu revine: numărul ei e deja trecut.
  fișa.meta         de unde a venit: formular, reclamă, platformă, dacă a fost deschisă (seen)

Tokenurile Meta nu ajung niciodată în D, în browser, în portaluri sau în jurnalul serverului.
"""
import base64
import datetime as dt
import hashlib
import hmac
import json
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request

import allboard_server as core  # regulile de potrivire a telefonului, aceleași ca la rezervări

VERSION = "v27.0"  # Graph API; apărută pe 4 noiembrie 2026
GRAPH = "https://graph.facebook.com"
DIALOG = "https://www.facebook.com"
# leads_retrieval depinde de celelalte (developers.facebook.com/documentation/development/permissions);
# pages_manage_metadata e pentru abonarea paginii la webhook
SCOPES = ("leads_retrieval", "pages_manage_ads", "pages_manage_metadata", "pages_show_list", "pages_read_engagement",
          "ads_management", "ads_read", "business_management")
SOURCE = "Meta Lead Ads"
LEAD_FIELDS = "id,created_time,form_id,field_data,ad_id,ad_name,campaign_name,platform,is_organic"
LEAD_FIELDS_MIN = "id,created_time,form_id,field_data"
LOG_DAYS, LOG_MAX = 30, 2000
ID_RE = re.compile(r"[0-9]{1,30}")
FORMS_MAX = 500


# ================================================================ erori
class MetaError(Exception):
    """kind: temp (se reîncearcă) | token (accesul a fost retras) | acces (lipsește un drept) | lipsa (nu există sau nu e
    vizibil). Mesajul are doar coduri: textul Meta nu ajunge în jurnal."""

    def __init__(self, kind, code=0, sub=0):
        super().__init__(f"{kind} {code}/{sub}")
        self.kind, self.code, self.sub = kind, code, sub


def classify(code, sub, http):
    if code in (190, 102) or sub in (458, 459, 460, 463, 464, 467, 492):
        return "token"
    if code in (3, 10) or 200 <= code <= 299:
        return "acces"
    if code == 100:
        return "lipsa"
    return "temp"


# ================================================================ semnături și criptare
def sign_ok(secret, raw, header):
    """X-Hub-Signature-256: HMAC-SHA256 al corpului brut, cu App Secret."""
    want = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return hmac.compare_digest(want.encode(), str(header or "").strip().encode("utf-8", "replace"))


def _b64d(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def signed_request(secret, raw):
    """user_id dintr-o cerere semnată de Meta (retragerea accesului, ștergerea datelor) sau None."""
    try:
        sig, _, payload = raw.partition(".")
        if not hmac.compare_digest(_b64d(sig), hmac.new(secret.encode(), payload.encode("ascii"), hashlib.sha256).digest()):
            return None
        uid = str(json.loads(_b64d(payload)).get("user_id") or "")
        return uid if ID_RE.fullmatch(uid) else None
    except Exception:
        return None


def _keys(key):
    return tuple(hmac.new(key.encode(), what, hashlib.sha256).digest() for what in (b"allboard-meta-cifru", b"allboard-meta-semn"))


def _stream(k, nonce, n):
    return b"".join(hmac.new(k, nonce + i.to_bytes(4, "big"), hashlib.sha256).digest() for i in range(n // 32 + 1))[:n]


def _tag(k, nonce, aad, ct):
    a = aad.encode()
    return hmac.new(k, nonce + len(a).to_bytes(4, "big") + a + ct, hashlib.sha256).digest()


def seal(key, text, aad):
    """Criptează un token pentru baza de date. Biblioteca standard nu are AES, deci: HMAC-SHA256 în mod contor, apoi
    semnat (encrypt-then-MAC). `aad` leagă textul de rândul lui: mutat la altă firmă sau pagină, nu se mai deschide."""
    ke, km = _keys(key)
    nonce, raw = secrets.token_bytes(16), text.encode()
    ct = bytes(a ^ b for a, b in zip(raw, _stream(ke, nonce, len(raw))))
    return "v1." + base64.urlsafe_b64encode(nonce + _tag(km, nonce, aad, ct) + ct).decode()


def unseal(key, box, aad):
    """Tokenul în clar. Dacă cheia s-a schimbat sau rândul a fost umblat, firma trebuie să reconecteze pagina."""
    try:
        if not box.startswith("v1."):
            raise ValueError
        ke, km = _keys(key)
        b = base64.urlsafe_b64decode(box[3:])
        nonce, tag, ct = b[:16], b[16:48], b[48:]
        if not hmac.compare_digest(tag, _tag(km, nonce, aad, ct)):
            raise ValueError
        return bytes(a ^ b for a, b in zip(ct, _stream(ke, nonce, len(ct)))).decode()
    except Exception:
        raise MetaError("token") from None


# ================================================================ Graph API
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):  # adresa are tokenul în ea; nu pleacă în altă parte
        return None


_opener = urllib.request.build_opener(_NoRedirect)


class Graph:
    def __init__(self, app_id, secret, version=VERSION, base=GRAPH, dialog=DIALOG, timeout=15):
        self.app_id, self.secret, self.version, self.base, self.dialog, self.timeout = app_id, secret, version, base, dialog, timeout
        self._forms = {}

    def call(self, path, token="", method="GET", **params):
        if token:
            params.update(access_token=token, appsecret_proof=hmac.new(self.secret.encode(), token.encode(), hashlib.sha256).hexdigest())
        q = urllib.parse.urlencode(params)
        url = f"{self.base}/{self.version}/{path}"
        req = urllib.request.Request(url if method == "POST" else url + "?" + q, method=method, data=q.encode() if method == "POST" else None)
        try:
            with _opener.open(req, timeout=self.timeout) as r:
                j, http = json.loads(r.read(8 * 1024 * 1024)), r.status
        except urllib.error.HTTPError as e:
            http = e.code
            try:
                j = json.loads(e.read(65536))
            except Exception:
                j = {}
        except Exception:  # rețea, timeout, răspuns tăiat; fără detalii, că adresa are tokenul
            raise MetaError("temp") from None
        err = j.get("error") if isinstance(j, dict) else None
        if isinstance(err, dict):
            code, sub = (v if isinstance(v, int) else 0 for v in (err.get("code"), err.get("error_subcode")))
            raise MetaError(classify(code, sub, http), code, sub)
        if http >= 400 or not isinstance(j, dict):
            raise MetaError("temp", http)
        return j

    def pages(self, path, token, limit, **params):
        """Toate rezultatele unei liste. Se merge după cursor, nu după adresa gata făcută de Meta."""
        n, after = 0, ""
        while True:
            j = self.call(path, token, limit="100", **params, **({"after": after} if after else {}))
            for x in j.get("data") or []:
                if isinstance(x, dict):
                    yield x
                    n += 1
            pg = j.get("paging") or {}
            after = str((pg.get("cursors") or {}).get("after") or "") if pg.get("next") else ""
            if not after or n >= limit:
                return

    # ---------- conectarea
    def login_url(self, redirect, state, config_id=""):
        p = {"client_id": self.app_id, "redirect_uri": redirect, "state": state, "response_type": "code"}
        p.update({"config_id": config_id, "override_default_response_type": "true"} if config_id else
                 {"scope": ",".join(SCOPES), "auth_type": "rerequest"})
        return f"{self.dialog}/{self.version}/dialog/oauth?" + urllib.parse.urlencode(p)

    def login(self, code, redirect):
        """Codul de la Facebook → (id-ul omului, paginile lui cu tokenurile lor). Tokenul de om trăiește doar aici."""
        who = {"client_id": self.app_id, "client_secret": self.secret}
        j = self.call("oauth/access_token", redirect_uri=redirect, code=code, **who)
        tok = str(j.get("access_token") or "")
        if j.get("expires_in"):  # token scurt de om: schimbat pe unul lung, din care tokenurile de pagină nu expiră
            j = self.call("oauth/access_token", grant_type="fb_exchange_token", fb_exchange_token=tok, **who)
            tok = str(j.get("access_token") or "")
        if not tok:
            raise MetaError("token")
        uid = str(self.call("me", tok, fields="id").get("id") or "")
        out = []
        for p in self.pages("me/accounts", tok, 200, fields="id,name,access_token,tasks"):
            if ID_RE.fullmatch(str(p.get("id"))) and p.get("access_token"):
                tasks = p.get("tasks")
                out.append({"id": str(p["id"]), "name": line(p.get("name"), 120) or "Pagină fără nume", "token": str(p["access_token"]),
                            "ok": not isinstance(tasks, list) or bool({"ADVERTISE", "MANAGE"} & set(map(str, tasks)))})
        return uid, out

    def subscribe(self, page, token):
        """Pagina începe să ne anunțe la fiecare lead. Se verifică, nu doar se cere."""
        self.call(f"{page}/subscribed_apps", token, "POST", subscribed_fields="leadgen")
        for a in self.pages(f"{page}/subscribed_apps", token, 200):
            if str(a.get("id")) == self.app_id and "leadgen" in (a.get("subscribed_fields") or []):
                return
        raise MetaError("acces")

    def unsubscribe(self, page, token):
        self.call(f"{page}/subscribed_apps", token, "DELETE")

    # ---------- formulare și lead-uri
    def forms(self, page, token):
        return [{"id": str(f["id"]), "name": line(f.get("name"), 160) or "Formular fără nume", "on": f.get("status") in (None, "ACTIVE")}
                for f in self.pages(f"{page}/leadgen_forms", token, FORMS_MAX, fields="id,name,status") if ID_RE.fullmatch(str(f.get("id")))]

    def form(self, fid, token):
        """Numele formularului și textul întrebărilor; ținut minte o oră. Fără ele, lead-ul intră oricum."""
        old = self._forms.get(fid)
        if old and time.time() - old[0] < 3600:
            return old[1]
        try:
            j = self.call(fid, token, fields="id,name,questions")
        except MetaError:
            return old[1] if old else {}
        qs = {}
        for q in j.get("questions") or []:
            if isinstance(q, dict) and q.get("key"):
                opts = {str(o.get("key")): str(o.get("value")) for o in q.get("options") or [] if isinstance(o, dict) and o.get("key") and o.get("value")}
                qs[str(q["key"])] = (line(q.get("label"), 300), opts)
        if len(self._forms) > 2000:
            self._forms.clear()
        self._forms[fid] = (time.time(), {"name": line(j.get("name"), 160), "q": qs})
        return self._forms[fid][1]

    def _lead_fields(self, get):
        """Numele reclamei cere un drept pe contul de reclame, pe care omul poate nu-l are. Atunci luăm lead-ul fără el."""
        try:
            return get(LEAD_FIELDS)
        except MetaError as e:
            if e.kind not in ("acces", "lipsa"):
                raise
            return get(LEAD_FIELDS_MIN)

    def lead(self, lid, token):
        return self._lead_fields(lambda f: self.call(lid, token, fields=f))

    def leads(self, fid, token, since):
        flt = json.dumps([{"field": "time_created", "operator": "GREATER_THAN", "value": int(since)}])
        return self._lead_fields(lambda f: list(self.pages(f"{fid}/leads", token, 20000, fields=f, filtering=flt)))


# ================================================================ notificările
def events(payload):
    """Lead-urile anunțate într-un webhook: [(pagina, lead-ul, formularul)]. Orice altceva se ignoră."""
    out = []
    if not isinstance(payload, dict) or payload.get("object") != "page":
        return out
    for en in payload.get("entry") or []:
        for ch in (en.get("changes") or []) if isinstance(en, dict) else []:
            v = ch.get("value") if isinstance(ch, dict) and ch.get("field") == "leadgen" else None
            if isinstance(v, dict):
                page, lid, form = (str(v.get(k) or "") for k in ("page_id", "leadgen_id", "form_id"))
                page = page or str(en.get("id") or "")
                if ID_RE.fullmatch(page) and ID_RE.fullmatch(lid):
                    out.append((page, lid, form if ID_RE.fullmatch(form) else ""))
    return out


# ================================================================ lead → fișă în CRM
def line(v, n=200):
    return re.sub(r"[\x00-\x1f\x7f  ]+", " ", str(v if v is not None else "")).strip()[:n]


# întrebările standard ale Meta care nu au câmp în fișă; numele lor pentru Note
STD = {"job_title": "Funcție", "work_email": "Email de serviciu", "work_phone_number": "Telefon de serviciu", "street_address": "Adresă",
       "state": "Județ", "province": "Județ", "country": "Țară", "post_code": "Cod poștal", "zip_code": "Cod poștal", "date_of_birth": "Data nașterii",
       "gender": "Gen", "marital_status": "Stare civilă", "relationship_status": "Stare civilă", "military_status": "Serviciu militar", "website": "Site"}


def human(k):
    """„ce_tip_de_eveniment?” → „Ce tip de eveniment?”, când Meta nu ne dă textul întrebării."""
    s = line(k, 300)
    if " " not in s:
        s = s.replace("_", " ").strip()
    return s[:1].upper() + s[1:]


def phone(v):
    """Numerele românești devin +40…; celelalte rămân cum sunt."""
    s = re.sub(r"[^\d+]", "", line(v, 60))
    n = core.norm_phone(s)
    if re.fullmatch(r"0[237]\d{8}", n):
        return "+40" + n[1:]
    return s if len(n) >= 6 else ""


def when(v):
    try:
        t = dt.datetime.fromisoformat(re.sub(r"([+-]\d\d)(\d\d)$", r"\1:\2", str(v)))
        return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return dt.datetime.now(dt.timezone.utc)


def _local(t):
    try:
        from zoneinfo import ZoneInfo
        return t.astimezone(ZoneInfo("Europe/Bucharest"))
    except Exception:
        return t.astimezone()


def fields(lead, form):
    """Răspunsurile din formular, împărțite: ce are câmp în fișă și ce merge în Note, ca [(întrebare, răspuns)]."""
    f, rest = {}, []
    qs = (form or {}).get("q") or {}
    for x in lead.get("field_data") or []:
        if not isinstance(x, dict) or not x.get("name"):
            continue
        k, vals = str(x["name"]), x.get("values")
        vals = [line(v, 1000) for v in (vals if isinstance(vals, list) else [vals])]
        val = ", ".join(v for v in vals if v)
        if not val:
            continue
        if k in ("full_name", "first_name", "last_name", "company_name", "city") and k not in f:
            f[k] = val[:200]
        elif k == "email" and k not in f and re.fullmatch(r"[^@\s]{1,64}@[^@\s]{1,190}", val.strip()):
            f[k] = val.strip().lower()
        elif k == "phone_number" and k not in f and phone(val):
            f[k] = phone(val)
        else:
            label, opts = qs.get(k) or ("", {})
            shown = ", ".join(opts.get(v) or (human(v) if label and opts else v) for v in vals if v)
            rest.append((STD.get(k) or {"email": "Email", "phone_number": "Telefon"}.get(k) or label or human(k), shown))
    return f, rest


def entry(lead, form, n, now, old=False):
    """Fișa gata de pus în date, cu id fix (din id-ul lead-ului), ca să iasă la fel oriunde e pusă. `old`: adus la import,
    deci nu mai anunțăm că e nou."""
    lid, created = str(lead["id"]), when(lead.get("created_time"))
    f, rest = fields(lead, form)
    at = created.astimezone(dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    fname, ad = (form or {}).get("name") or "", line(lead.get("ad_name"), 160)
    name = f.get("full_name") or " ".join(x for x in (f.get("first_name"), f.get("last_name")) if x)
    plat = {"fb": "Facebook", "facebook": "Facebook", "ig": "Instagram", "instagram": "Instagram"}.get(str(lead.get("platform") or "").lower(), "Meta")
    day = _local(created)
    notes = ""
    if rest:
        notes = f"Răspunsuri din formular{' „' + fname + '”' if fname else ''}, {day.strftime('%d.%m.%Y')}:\n" + "\n".join(f"{q}{'' if q[-1:] in '?:!.' else ':'} {a}" for q, a in rest)
    deal = {"id": "ml" + lid, "company": f.get("company_name") or name or f.get("email") or f.get("phone_number") or "Lead din Meta", "cui": "",
            "contact": name, "email": f.get("email", ""), "phone": f.get("phone_number", ""), "city": f.get("city", ""), "value": 0, "service": "",
            "deliverables": [], "deadline": "", "source": SOURCE, "notes": notes[:8000], "stage": "lead", "stageAt": day.date().isoformat(), "created": at,
            "meta": {"lead": lid, "form": str(lead.get("form_id") or ""), "formName": fname, "ad": str(lead.get("ad_id") or ""), "adName": ad,
                     "campaign": line(lead.get("campaign_name"), 160), "platform": plat, "at": at, "seen": bool(old)}}
    note = "Lead primit din " + " · ".join(x for x in (plat, f"Formular: {fname}" if fname else "", f"Reclama: {ad}" if ad else "") if x)
    deal["timeline"] = [{"at": at, "text": note, "kind": "auto"}]
    return {"n": n, "id": lid, "at": now, "deal": deal, "note": note}


# ================================================================ jurnalul și datele firmei
def journal(v):
    v = v if isinstance(v, dict) else {}
    return {"n": int(v.get("n") or 0), "cut": int(v.get("cut") or 0), "items": list(v.get("items") or [])}


def trim(log, now):
    """Jurnalul are date de contact, deci nu se ține la nesfârșit: atât cât poate rămâne deschis un tab vechi."""
    keep = [x for x in log["items"] if x["at"] > now - LOG_DAYS * 86400][-LOG_MAX:]
    if len(keep) < len(log["items"]):
        log["cut"] = keep[0]["n"] - 1 if keep else log["n"]
        log["items"] = keep


def mark(d):
    n = (d or {}).get("metaN")
    return n if isinstance(n, int) and not isinstance(n, bool) and n >= 0 else 0


def clamp(d, log):
    """Un fișier importat de la altă firmă poate avea un număr mai mare decât jurnalul de aici; lead-urile următoare ar
    părea deja puse. Întoarce True dacă l-a corectat."""
    if mark(d) <= log["n"]:
        return False
    d["metaN"] = log["n"]
    return True


def put(d, en):
    """Pune un lead în datele firmei. Aceeași logică e și în metaPut din Allboard.html."""
    if not isinstance(d.get("deals"), list):
        d["deals"] = []
    deals, new = d["deals"], json.loads(json.dumps(en["deal"]))
    if any(isinstance(x, dict) and x.get("id") == new["id"] for x in deals):
        return
    # același om, cu o fișă deschisă: răspunsurile noi intră acolo, fără o a doua fișă
    x = core.find_lead([x for x in deals if isinstance(x, dict) and x.get("stage") != "pierdut"], new["email"], new["phone"])
    if not x:
        deals.insert(0, new)
        return
    for k in ("contact", "email", "phone", "city"):
        if not x.get(k):
            x[k] = new[k]
    if not isinstance(x.get("timeline"), list):
        x["timeline"] = []
    x["timeline"].insert(0, new["timeline"][0])
    if new["notes"]:
        x["notes"] = (str(x.get("notes") or "").rstrip() + "\n\n" + new["notes"]).strip()
    x["meta"] = dict(new["meta"], again=True)


def merge(d, log):
    """Pune în d lead-urile pe care nu le are încă. Întoarce True dacă a schimbat ceva."""
    last = mark(d)
    if last >= log["n"]:
        return False
    for en in log["items"]:
        if en["n"] > last:
            put(d, en)
    d["metaN"] = log["n"]
    return True


def too_old(d, log):
    """Copia e mai veche decât jurnalul: nu mai știm ce-i lipsește, deci salvarea ar pierde lead-uri."""
    return mark(d) < log["cut"]
