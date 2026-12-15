#!/usr/bin/env python3
"""Serverul Allboard pentru SpaceSheep, care rulează pe laptop.

Pornește două adrese:
  • http://127.0.0.1:8787  aplicația ta (doar de pe acest laptop). Datele se salvează în
    allboard-date.json, în același folder cu acest fișier, cu o copie zilnică în backup/.
  • http://127.0.0.1:8788  portalul echipei: fiecare colaborator se loghează și vede doar
    programul, montajele și suma lui. Poate fi deschis spre internet printr-un link securizat
    (Cloudflare), pe care îl activezi din Allboard → Echipă.

Închide fereastra Terminal ca să oprești totul.
"""
import base64
import datetime as dt
import hashlib
import hmac
import http.server
import json
import os
import platform
import re
import secrets
import shutil
import signal
import socketserver
import subprocess
import sys
import tarfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

BUILD = "2026-11-26-1"
# porturile pot fi schimbate doar pentru teste (tests/smoke.py), ca să nu atingă Allboard-ul pornit pe laptop
ADMIN_PORT = int(os.environ.get("ALLBOARD_ADMIN_PORT", "8787"))
PORTAL_PORT = int(os.environ.get("ALLBOARD_PORTAL_PORT", "8788"))
ANAF = "https://webservicesp.anaf.ro/api/PlatitorTvaRest/v9/tva"
ROOT = os.path.dirname(os.path.abspath(__file__))
APP = next((os.path.join(ROOT, n) for n in ("Allboard.html", "Allboard.html") if os.path.exists(os.path.join(ROOT, n))), os.path.join(ROOT, "Allboard.html"))
DATA = os.path.join(ROOT, "allboard-date.json")
LEGACY_DATA = [os.path.join(ROOT, n) for n in ("cadru-date.json",)]
BOOK_FILE = os.path.join(ROOT, "allboard-rezervari.json")
BACKUP = os.path.join(ROOT, "backup")
SESS_FILE = os.path.join(ROOT, ".cadru-sesiuni.json")
BIN_DIR = os.path.join(ROOT, ".cadru-bin")
SESSION_DAYS = 14
MAX_BODY = 30 * 1024 * 1024
LOGIN_MAX_BODY = 4096
# o conexiune care nu trimite nimic timp de atâtea secunde se închide, ca să nu țină serverul ocupat
CONN_TIMEOUT = 30

_data_lock = threading.Lock()
_anaf_lock = threading.Lock()
_anaf_last = [0.0]


# ---------------------------------------------------------------- date
_cache = {"mtime": None, "data": None}


def _read_locked():
    """Datele din fișier, cu cache. Se apelează doar cu _data_lock luat."""
    try:
        m = os.path.getmtime(DATA)
    except OSError:
        return None
    if _cache["mtime"] != m:
        with open(DATA, encoding="utf-8") as f:
            _cache["data"] = json.load(f)
        _cache["mtime"] = m
    return _cache["data"]


def load_data():
    with _data_lock:
        return _read_locked()


def _write_locked(raw: bytes):
    """Scrie fișierul de date. Se apelează doar cu _data_lock luat."""
    os.makedirs(BACKUP, exist_ok=True)
    day = dt.date.today().isoformat()
    bk = os.path.join(BACKUP, f"allboard-date-{day}.json")
    if os.path.exists(DATA) and not os.path.exists(bk):
        shutil.copy2(DATA, bk)
    tmp = DATA + ".tmp"
    with open(tmp, "wb") as f:
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, DATA)
    _cache["mtime"] = None


def merge_for_save(data, cur, book_log):
    """Ce păstrează serverul când aplicația trimite tot fișierul. Întoarce True dacă a schimbat ceva în data.
    Folosit și de serverul cloud (cloud/allboard_cloud.py)."""
    # o rezervare venită cât timp tab-ul avea date vechi nu are voie să se piardă
    changed = False
    for en in book_log:
        changed = book_merge(data, en) or changed
    # disponibilitatea o scriu doar colaboratorii, din portal, iar cportal doar portalul clienților (cloud):
    # aplicația nu are voie să le suprascrie cu o copie veche
    for k in ("avail", "cportal"):
        if isinstance(cur, dict) and k in cur and data.get(k) != cur[k]:
            data[k] = cur[k]
            changed = True
    return changed


def save_data(raw: bytes):
    data = json.loads(raw)
    if not isinstance(data, dict) or data.get("app") != "cadru":
        raise ValueError("Nu sunt date Allboard")
    with _data_lock:
        try:
            cur = _read_locked()
        except (OSError, ValueError):
            cur = None
        changed = merge_for_save(data, cur, _book_entries())
        _write_locked(json.dumps(data, ensure_ascii=False).encode() if changed else raw)


# ---------------------------------------------------------------- sesiuni
_sessions = {}
_sess_lock = threading.Lock()


def _sess_load():
    try:
        with open(SESS_FILE, encoding="utf-8") as f:
            _sessions.update(json.load(f))
    except Exception:
        pass


def _sess_save():
    tmp = SESS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(_sessions, f)
    os.replace(tmp, SESS_FILE)


def sess_new(pid, ver):
    tok = secrets.token_urlsafe(32)
    key = hashlib.sha256(tok.encode()).hexdigest()
    with _sess_lock:
        now = time.time()
        for k in [k for k, v in _sessions.items() if v["exp"] < now]:
            del _sessions[k]
        _sessions[key] = {"pid": pid, "v": ver, "exp": now + SESSION_DAYS * 86400}
        _sess_save()
    return tok


def sess_get(tok):
    if not tok:
        return None
    key = hashlib.sha256(tok.encode()).hexdigest()
    with _sess_lock:
        s = _sessions.get(key)
        if not s or s["exp"] < time.time():
            return None
        return s


def sess_drop(tok):
    if not tok:
        return
    key = hashlib.sha256(tok.encode()).hexdigest()
    with _sess_lock:
        if _sessions.pop(key, None):
            _sess_save()


def member_for_session(s):
    d = load_data()
    if not d or not s:
        return None, None
    m = next((t for t in d.get("team", []) if t.get("id") == s["pid"]), None)
    if not m or not m.get("auth") or m["auth"].get("v") != s["v"]:
        return d, None
    return d, m


PW_ITER_MIN, PW_ITER_MAX = 1_000, 1_000_000  # aplicația scrie 150.000; în cloud, datele le scrie firma: doar limita de sus contează


def check_password(member, pw):
    a = member.get("auth") or {}
    try:
        salt = base64.b64decode(a["salt"])
        want = base64.b64decode(a["hash"])
        it = int(a.get("iter", 150000))
    except Exception:
        return False
    # o valoare uriașă ar ține procesorul ocupat ore întregi la fiecare încercare de logare
    if not (PW_ITER_MIN <= it <= PW_ITER_MAX and len(want) == 32 and 8 <= len(salt) <= 64):
        return False
    got = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, it, dklen=len(want))
    return hmac.compare_digest(got, want)


# încercările de logare: pe IP, pe cont, pe colaborator. Totul sub un lacăt, ca cererile trimise deodată
# să nu treacă toate de verificare înainte să fie numărate.
_fails = {}
_fails_lock = threading.Lock()
FAIL_WINDOW = 900  # 15 minute


def _recent(key, now):
    lst = [t for t in _fails.get(key, []) if now - t < FAIL_WINDOW]
    if lst:
        _fails[key] = lst
    else:
        _fails.pop(key, None)
    if len(_fails) > 50000:  # memoria nu crește fără limită
        for k in [k for k, v in _fails.items() if not v or now - v[-1] >= FAIL_WINDOW]:
            del _fails[k]
    return lst


def too_many_fails(key, limit=10):
    with _fails_lock:
        return len(_recent(key, time.time())) >= limit


def note_fail(key):
    with _fails_lock:
        _fails.setdefault(key, []).append(time.time())


def take_attempt(limits):
    """limits = [(cheie, maxim)]. Dintr-o bucată: dacă vreo cheie e la limită, refuză; altfel numără încercarea
    pe toate cheile, ÎNAINTE de verificarea parolei. La reușită, give_back() o șterge."""
    now = time.time()
    with _fails_lock:
        if any(len(_recent(k, now)) >= n for k, n in limits):
            return False
        for k, _ in limits:
            _fails.setdefault(k, []).append(now)
        return True


def give_back(keys):
    with _fails_lock:
        for k in keys:
            lst = _fails.get(k)
            if lst:
                lst.pop()


# pentru un utilizator inexistent verificăm o parolă falsă, ca răspunsul să dureze la fel
_dummy_salt = secrets.token_bytes(16)
DUMMY_MEMBER = {"auth": {"salt": base64.b64encode(_dummy_salt).decode(), "iter": 150000,
                         "hash": base64.b64encode(hashlib.pbkdf2_hmac("sha256", secrets.token_bytes(16), _dummy_salt, 150000)).decode()}}
PORTAL_IP_TRIES, PORTAL_USER_TRIES = 10, 30  # încercări la 15 minute: de pe un IP / pe un colaborator, din toate IP-urile


def portal_check_login(d, user, pw, ip, scope="", people=None):
    """Logarea în portal: (colaboratorul, None) sau (None, (cod, mesaj)). Folosită de serverul local și de cloud.
    people = altă listă de conturi decât echipa (portalul clienților)."""
    keys = [("pip:" + ip, PORTAL_IP_TRIES), ("pu:" + scope + ":" + user[:80], PORTAL_USER_TRIES)]
    if not take_attempt(keys):
        return None, (429, "Prea multe încercări. Mai încearcă peste 15 minute.")
    m = next((t for t in (d.get("team", []) if people is None else people) if (t.get("login") or "").lower() == user and t.get("auth")), None)
    ok = check_password(m or DUMMY_MEMBER, pw)
    if not m or not pw or not ok:
        time.sleep(0.6)
        return None, (401, "Utilizator sau parolă greșită")
    give_back([k for k, _ in keys])
    return m, None


# ---------------------------------------------------------------- vederea colaboratorului
def portal_view(d, pid):
    """Doar ce are voie să vadă colaboratorul: programul lui, livrabilele lui, tarifele lui."""
    team = d.get("team", [])
    me = next(t for t in team if t["id"] == pid)
    deals = {x["id"]: x for x in d.get("deals", [])}
    projs = {x["id"]: x for x in d.get("projects", [])}
    rets = {x["id"]: x for x in d.get("retainers", [])}

    def client_of(e):
        if e.get("dealId") in deals:
            return deals[e["dealId"]].get("company", "")
        if e.get("projectId") in projs:
            return projs[e["projectId"]].get("client", "")
        if e.get("retainerId") in rets:
            return rets[e["retainerId"]].get("client", "")
        return ""

    def ref_of(e):
        p = projs.get(e.get("projectId"))
        if p:
            return f"{p.get('code', '')} · {p.get('name', '')}"
        r = rets.get(e.get("retainerId"))
        if r:
            return f"{r.get('code', '')} · abonament lunar"
        return ""

    events = []
    for e in d.get("events", []):
        if pid in (e.get("people") or []) and (e.get("booking") or {}).get("state") != "asteptare":
            ev = {k: e.get(k, "") for k in ("id", "title", "type", "date", "start", "end", "loc", "notes", "shootType", "projectId")}
            # ora și data ajung în portal doar în formatul lor (HH:MM, AAAA-LL-ZZ), nu ca text liber
            for k, rx in (("start", HHMM_RE), ("end", HHMM_RE), ("date", DATE_RE)):
                if not (isinstance(ev[k], str) and rx.fullmatch(ev[k])):
                    ev[k] = ""
            events.append(ev | {"people": e.get("people", []), "client": client_of(e), "ref": ref_of(e)})
    projects = []
    for p in d.get("projects", []):
        dl = [x for x in (p.get("deliverables") or []) if x.get("editor") == pid]
        if dl or pid in (p.get("team") or []):
            projects.append({k: p.get(k, "") for k in ("id", "code", "name", "client", "due", "phase", "loc")} | {"deliverables": dl, "team": p.get("team", [])})
    retainers = []
    for r in d.get("retainers", []):
        cycles = {}
        for k, c in (r.get("cycles") or {}).items():
            its = [i for i in c.get("items", []) if i.get("editor") == pid]
            if its:
                cycles[k] = {"items": its, "closed": c.get("closed", False)}
        if cycles or pid in (r.get("team") or []):
            retainers.append({k: r.get(k, "") for k in ("id", "code", "client", "name", "status", "loc")} | {"cycles": cycles, "team": r.get("team", [])})
    # echipamentul rezervat pe numele colaboratorului, fără valori sau note interne despre inventar
    gear_all = {g["id"]: g for g in d.get("gear", []) if g.get("id")}
    my_books = [b for b in d.get("gearBookings", []) if b.get("who") == pid and b.get("state") != "returnat" and b.get("gid") in gear_all]
    my_ev_projects = {e.get("projectId") for e in d.get("events", []) if pid in (e.get("people") or []) and e.get("projectId")}

    def gref(b):
        p = projs.get(b.get("projectId"))
        return f"{p.get('code', '')} · {p.get('client') or p.get('name', '')}" if p else "Fără proiect"
    shared_books = [b for b in d.get("gearBookings", []) if b.get("projectId") in my_ev_projects and b.get("state") != "returnat" and b.get("gid") in gear_all and b not in my_books]
    gear_out = {}
    for b in my_books + shared_books:
        g = gear_all[b["gid"]]
        gear_out[g["id"]] = {k: g.get(k, "") for k in ("id", "name", "cat", "serial")}
    s = d.get("studio", {})
    return {
        "app": "cadru", "portal": True, "me": pid, "vertical": d.get("vertical", "creativ"),
        "studio": {"nume": s.get("nume", ""), "email": s.get("email", ""), "telefon": s.get("telefon", "")},
        "team": [{"id": t["id"], "name": t.get("name", "")} | ({"role": t.get("role", ""), "loc": t.get("loc", ""), "payType": t.get("payType", "proiect"), "rate": t.get("rate", 0), "retFee": t.get("retFee", 0), "retHours": t.get("retHours", ""), "retVideos": t.get("retVideos", ""), "fixFee": t.get("fixFee", 0), "login": t.get("login", "")} if t["id"] == pid else {}) for t in team],
        "rates": d.get("rates", []), "shootRates": d.get("shootRates", []), "payHourly": d.get("payHourly", ["filmare"]),
        "locations": d.get("locations", []),
        "events": events, "projects": projects, "retainers": retainers, "deals": [], "contracts": [], "emails": [],
        "icalToken": me.get("icalToken", ""),
        "avail": (d.get("avail") or {}).get(pid) or {},
        "brand": {k: (d.get("brand") or {}).get(k, "") for k in ("logo", "logoDark", "accent", "font")},
        "payouts": [{k: p.get(k, "") for k in ("id", "pid", "month", "date", "amount", "ref")} for p in d.get("payouts", []) if p.get("pid") == pid],
        "gear": list(gear_out.values()),
        "gearBookings": [{k: b.get(k, "") for k in ("id", "gid", "projectId", "from", "to", "state", "note", "who")} | {"ref": gref(b)} for b in my_books],
        "gearOnShoots": [{k: b.get(k, "") for k in ("id", "gid", "projectId", "from", "to", "state")} for b in shared_books + my_books],
    }


# ---------------------------------------------------------------- disponibilitatea colaboratorilor
# D.avail = {pid: {"2026-11-23": {"days": [{"on": True, "start": "10:00", "end": "18:00"}, ... 7 zile], "note": "", "at": "..."}}}
# Cheia e lunea săptămânii. O scrie doar colaboratorul, din portal; serverul o păstrează la fiecare salvare a aplicației.
AVAIL_KEEP_WEEKS = 8
AVAIL_MAX_BODY = 4096


def week_of(date):
    return date - dt.timedelta(days=date.weekday())


def avail_weeks(today=None):
    """Săptămânile pe care le poate completa un colaborator: cea în curs și următoarea."""
    w = week_of(today or dt.date.today())
    return [w.isoformat(), (w + dt.timedelta(days=7)).isoformat()]


def avail_clean(req):
    if not isinstance(req, dict):
        raise BookError(400, "Cerere invalidă")
    week = str(req.get("week") or "")
    if week not in avail_weeks():
        raise BookError(400, "Poți completa doar săptămâna asta și pe următoarea")
    days = req.get("days")
    if not isinstance(days, list) or len(days) != 7:
        raise BookError(400, "Cerere invalidă")
    out = []
    for i, x in enumerate(days):
        if not isinstance(x, dict) or not x.get("on"):
            out.append({"on": False, "start": "", "end": ""})
            continue
        try:
            a, b = _min(x.get("start")), _min(x.get("end"))
        except (AttributeError, TypeError, ValueError):
            raise BookError(400, "Ora nu e corectă")
        if not (0 <= a < b <= 1440):
            raise BookError(400, f"{DOWL_RO[i]}: ora de final trebuie să fie după ora de început")
        out.append({"on": True, "start": _hhmm(a), "end": _hhmm(b)})
    note = re.sub(r"[\x00-\x09\x0b-\x1f\x7f]+", " ", str(req.get("note") or "")).strip()[:300]
    return week, {"days": out, "note": note, "at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")}


DOWL_RO = ["Luni", "Marți", "Miercuri", "Joi", "Vineri", "Sâmbătă", "Duminică"]


def avail_apply(d, pid, req):
    """Pune în d disponibilitatea trimisă de colaborator și o întoarce. Fără scriere pe disc (o folosește și cloud-ul)."""
    week, entry = avail_clean(req)
    oldest = (week_of(dt.date.today()) - dt.timedelta(weeks=AVAIL_KEEP_WEEKS)).isoformat()
    if not any(m.get("id") == pid for m in d.get("team", [])):
        raise BookError(401, "Nu ești logat")
    av = d.get("avail") if isinstance(d.get("avail"), dict) else {}
    mine = {k: v for k, v in (av.get(pid) or {}).items() if k >= oldest}
    mine[week] = entry
    av[pid] = mine
    d["avail"] = av
    return mine


def avail_commit(pid, req):
    avail_clean(req)  # o cerere invalidă e refuzată înainte să citim fișierul
    with _data_lock:
        try:
            with open(DATA, encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            raise BookError(503, "Studioul nu e disponibil acum")
        mine = avail_apply(d, pid, req)
        _write_locked(json.dumps(d, ensure_ascii=False).encode())
    return mine


def avail_window(d, pid, date):
    """None: omul nu și-a trecut disponibilitatea pe săptămâna asta (merge ca până acum).
    False: nu e disponibil în ziua asta. Altfel: (început, sfârșit) în minute."""
    w = ((d.get("avail") or {}).get(pid) or {}).get(week_of(date).isoformat())
    if not isinstance(w, dict) or not isinstance(w.get("days"), list) or len(w["days"]) != 7:
        return None
    day = w["days"][date.weekday()] or {}
    if not day.get("on"):
        return False
    try:
        return _min(day["start"]), _min(day["end"])
    except (KeyError, ValueError, AttributeError):
        return False


# ---------------------------------------------------------------- pagina publică de rezervări
# Clienții văd doar ore libere, niciodată ce e în calendar. Tot ce pleacă spre ei trece prin
# booking_public() și book_slots(): orice câmp nou din D rămâne ascuns dacă nu e adăugat explicit acolo.
#
# Fiecare rezervare se scrie în două locuri: în allboard-rezervari.json (jurnalul) și în allboard-date.json.
# Aplicația deschisă la Alex ține datele în memorie și salvează tot fișierul deodată, așa că poate trimite
# date de dinainte de rezervare. D.bookingSeen spune ce rezervări a văzut deja un fișier de date, iar
# save_data() adaugă din jurnal ce lipsește. Dacă Alex șterge programarea, ea rămâne ștearsă.
BOOK_SOURCE = "Pagina de rezervări"
BOOK_KEEP_DAYS = 120
BOOK_MAX_DAYS = 180
BOOK_MAX_BODY = 8192
BOOK_IP_PER_HOUR = 20
BOOK_IP_PER_DAY_FIRM = 8      # rezervări de pe un IP la aceeași firmă, într-o zi
BOOK_PER_CONTACT_DAY = 3      # rezervări cu același email sau telefon la aceeași firmă, într-o zi
BOOK_PER_DAY = 40
BOOK_MAX_PEOPLE = 40   # câți oameni dintr-un tip de programare intră în calculul orelor libere (calculul e pe 180 de zile)
HHMM_RE = re.compile(r"(?:[01]\d|2[0-3]):[0-5]\d|24:00")
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
# rezervările „de confirmat” țin locul până le refuzi; peste atâtea pe zi, pagina cere clientului să scrie direct
BOOK_PENDING_PER_DAY = 10
_book_log = {"loaded": False, "items": []}
_book_hits = {}
_book_hits_lock = threading.Lock()


def _book_entries():
    """Jurnalul de rezervări. Se apelează doar cu _data_lock luat."""
    if not _book_log["loaded"]:
        try:
            with open(BOOK_FILE, encoding="utf-8") as f:
                _book_log["items"] = json.load(f).get("items", [])
        except (OSError, ValueError):  # un jurnal stricat nu are voie să blocheze salvarea datelor
            pass
        _book_log["loaded"] = True
    return _book_log["items"]


def _book_write():
    tmp = BOOK_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"items": _book_log["items"]}, f, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, BOOK_FILE)


def norm_phone(s):
    n = re.sub(r"\D", "", str(s or ""))
    if n.startswith("0040"):
        return "0" + n[4:]
    if n.startswith("40") and len(n) == 11:
        return "0" + n[2:]
    return n


def find_lead(deals, email, phone):
    em, ph = str(email or "").strip().lower(), norm_phone(phone)
    for x in deals:
        if em and str(x.get("email") or "").strip().lower() == em:
            return x
        if len(ph) >= 6 and norm_phone(x.get("phone")) == ph:
            return x
    return None


def book_merge(d, en):
    """Pune o rezervare într-un set de date. A doua oară nu mai face nimic. Aceeași logică e și în bookingMerge din Allboard.html."""
    seen = d.setdefault("bookingSeen", [])
    if en["id"] in seen:
        return False
    seen.append(en["id"])
    deals = d.setdefault("deals", [])
    ev = dict(en["event"])
    x = find_lead(deals, en["deal"].get("email"), en["deal"].get("phone"))
    if x:
        ev["dealId"] = x.get("id", "")
        x.setdefault("timeline", []).insert(0, {"at": en["at"], "text": en["note"], "kind": "auto"})
    else:
        deals.insert(0, json.loads(json.dumps(en["deal"])))
    d.setdefault("events", []).append(ev)
    return True


def _min(t):
    h, m = str(t).split(":")
    return int(h) * 60 + int(m)


def _hhmm(n):
    return f"{n // 60:02d}:{n % 60:02d}"


def book_busy(d):
    """Pentru fiecare om, intervalele ocupate pe zile. Programările care așteaptă aprobare țin și ele locul."""
    busy = {}
    for e in d.get("events", []):
        try:
            span = (_min(e["start"]), _min(e["end"]))
        except (KeyError, ValueError):
            continue
        for p in e.get("people") or []:
            busy.setdefault(p, {}).setdefault(e.get("date"), []).append(span)
    return busy


def book_eligible(d, t, city):
    """Oamenii aleși pentru acest tip care lucrează în orașul cerut. Cine nu are oraș setat merge oriunde."""
    team = {m.get("id"): m for m in d.get("team", [])}
    out = []
    for pid in (t.get("people") or [])[:BOOK_MAX_PEOPLE]:
        m = team.get(pid)
        if m and (t.get("online") or not m.get("loc") or m.get("loc") == city):
            out.append(pid)
    return out


def book_need(t):
    try:
        return max(1, int(t.get("need") or 1))
    except (TypeError, ValueError):
        return 1


def book_type_ok(d, t):
    """Un tip apare pe pagină doar dacă are destui oameni și, dacă se ține fizic, un oraș."""
    if not t.get("on") or t.get("et") not in ("intalnire", "filmare"):
        return False
    need = book_need(t)
    if t.get("online"):
        return len(book_eligible(d, t, "")) >= need
    return any(len(book_eligible(d, t, c)) >= need for c in d.get("locations", []))


def book_day_window(cfg, date):
    days = cfg.get("days") or []
    if len(days) != 7:
        return None
    day = days[date.weekday()]
    if not day.get("on"):
        return None
    try:
        return _min(day["start"]), _min(day["end"])
    except (KeyError, ValueError):
        return None


def book_limits(cfg):
    def num(k, dflt):
        try:
            return max(0, int(cfg.get(k, dflt)))
        except (TypeError, ValueError):
            return dflt
    return num("buffer", 15), min(num("horizon", 30), BOOK_MAX_DAYS), num("notice", 24)


def book_free_people(cfg, busy, eligible, date, start, dur, d=None):
    """Cine e liber pe interval, ținând cont de timpul-tampon și de disponibilitatea trecută în portal.
    Primul pe listă e cel mai liber în acea zi."""
    buf = book_limits(cfg)[0]
    end = start + dur
    key = date.isoformat()
    free = []
    for pid in eligible:
        win = avail_window(d or {}, pid, date)
        if win is False or (win and not (win[0] <= start and end <= win[1])):
            continue
        spans = busy.get(pid, {}).get(key, [])
        if not any(start < b + buf and a < end + buf for a, b in spans):
            free.append((sum(b - a for a, b in spans), len(free), pid))
    return [x[2] for x in sorted(free)]


BOOK_MAX_DUR = 480  # cea mai lungă programare pe care o poate cere un client, în minute


def book_slots(d, t, city, now=None):
    """Zilele și orele libere pentru un tip. Rezultatul nu spune cine e liber și nici ce ocupă restul orelor."""
    cfg = d.get("booking") or {}
    now = now or dt.datetime.now()
    _, horizon, notice = book_limits(cfg)
    earliest = now + dt.timedelta(hours=notice)
    eligible = book_eligible(d, t, city)
    need, dur = book_need(t), int(t.get("dur") or 0)
    out = []
    if len(eligible) < need or dur <= 0 or (not t.get("online") and city not in d.get("locations", [])):
        return out
    busy = book_busy(d)
    for i in range(horizon + 1):
        date = now.date() + dt.timedelta(days=i)
        win = book_day_window(cfg, date)
        if not win:
            continue
        times = []
        for s in range(win[0], win[1] - dur + 1, 30):
            if dt.datetime.combine(date, dt.time(s // 60, s % 60)) < earliest:
                continue
            if len(book_free_people(cfg, busy, eligible, date, s, dur, d)) >= need:
                times.append(_hhmm(s))
        if times:
            out.append({"date": date.isoformat(), "times": times})
    return out


def book_durs(t):
    """Duratele pe care le poate cere clientul: cea din setări sau, la tipurile „minim”, din oră în oră peste ea."""
    try:
        base = int(t.get("dur") or 0)
    except (TypeError, ValueError):
        return []
    if base <= 0:
        return []
    return list(range(base, BOOK_MAX_DUR + 1, 60)) or [base] if t.get("flex") else [base]


def book_with_dur(t, want):
    """Tipul, cu durata cerută de client. Fără durată cerută rămâne cea din setări; alta decât cele permise e refuzată."""
    if want in (None, ""):
        return t
    try:
        want = int(str(want))
    except ValueError:
        want = -1
    if want not in book_durs(t):
        raise BookError(400, "Durata aleasă nu e disponibilă")
    return dict(t, dur=want)


def booking_public(d):
    """Singurul lucru pe care îl vede cineva nelogat despre firmă și despre tipurile de programare."""
    s, b, cfg = d.get("studio") or {}, d.get("brand") or {}, d.get("booking") or {}
    out = {
        "portal": True, "enabled": bool(cfg.get("enabled")), "vertical": d.get("vertical", "creativ"),
        "studio": {k: s.get(k, "") for k in ("nume", "email", "telefon")},
        "brand": {k: b.get(k, "") for k in ("logo", "logoDark", "accent", "font")},
    }
    if not out["enabled"]:
        return out
    types = []
    for t in cfg.get("types") or []:
        if book_type_ok(d, t):
            cities = [] if t.get("online") else [c for c in d.get("locations", []) if len(book_eligible(d, t, c)) >= book_need(t)]
            types.append({"id": t.get("id", ""), "name": t.get("name", ""), "dur": t.get("dur", 0), "online": bool(t.get("online")),
                          "auto": bool(t.get("auto")), "cities": cities,
                          "durs": book_durs(t), "price": str(t.get("price") or "")[:400]})
    out["types"] = types
    out["payNote"] = str(cfg.get("payNote") or "")[:300]
    return out


def book_type(d, type_id):
    for t in (d.get("booking") or {}).get("types") or []:
        if t.get("id") == type_id and book_type_ok(d, t):
            return t
    return None


class BookError(Exception):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code, self.msg = code, msg


def _clean(v, n):
    return re.sub(r"[\x00-\x1f\x7f]+", " ", str(v or "")).strip()[:n]


def book_validate(req):
    """Datele de contact, curățate. Orice text de aici ajunge ulterior în aplicație, unde trece prin esc()."""
    if not isinstance(req, dict):
        raise BookError(400, "Cerere invalidă")
    name, company = _clean(req.get("name"), 80), _clean(req.get("company"), 120)
    email, phone = _clean(req.get("email"), 120).lower(), _clean(req.get("phone"), 24)
    message = re.sub(r"[\x00-\x09\x0b-\x1f\x7f]+", " ", str(req.get("message") or "")).strip()[:1000]
    if len(name) < 2:
        raise BookError(400, "Scrie-ți numele")
    if not email and not phone:
        raise BookError(400, "Lasă un email sau un număr de telefon")
    if email and not re.fullmatch(r"[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}", email):
        raise BookError(400, "Adresa de email nu pare corectă")
    if phone and not (re.fullmatch(r"[+0-9 ().\-/]{6,24}", phone) and len(norm_phone(phone)) >= 6):
        raise BookError(400, "Numărul de telefon nu pare corect")
    return {"name": name, "company": company, "email": email, "phone": phone, "message": message}


def book_entry(t, city, date, start, people, who, state):
    """Rezervarea gata de pus în date: programarea și fișa de lead, cu id-uri fixe, ca să iasă la fel oriunde e pusă."""
    bid = secrets.token_hex(8)
    at = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    dur = int(t.get("dur") or 0)
    client = who["company"] or who["name"]
    name = t.get("name") or "Programare"
    end = _hhmm(start + dur)
    loc = "Online" if t.get("online") else city
    deal_id = "bkd" + bid
    day = date.isoformat()
    note = f"Rezervare din pagina publică: {name}, {date.strftime('%d.%m.%Y')}, {_hhmm(start)}" + (" (de confirmat)" if state == "asteptare" else "")
    event = {"id": "bk" + bid, "title": f"{name}: {client}", "type": t.get("et"), "date": day, "start": _hhmm(start), "end": end,
             "people": people, "loc": loc, "projectId": "", "retainerId": "", "dealId": deal_id, "notes": who["message"], "created": at,
             "booking": {"id": bid, "state": state, "seen": False, "type": name, "at": at,
                         "name": who["name"], "company": who["company"], "email": who["email"], "phone": who["phone"]}}
    deal = {"id": deal_id, "company": client, "cui": "", "contact": who["name"], "email": who["email"], "phone": who["phone"],
            "city": "" if t.get("online") else city, "value": 0, "service": name, "deliverables": [], "deadline": "", "source": BOOK_SOURCE,
            "notes": who["message"], "stage": "lead", "stageAt": dt.date.today().isoformat(), "created": at,
            "timeline": [{"at": at, "text": note, "kind": "auto"}]}
    return {"id": bid, "rid": who.get("rid", ""), "at": at, "event": event, "deal": deal, "note": note}


def book_reply(en, t):
    e = en["event"]
    return {"ok": True, "state": e["booking"]["state"], "date": e["date"], "start": e["start"], "end": e["end"], "type": t.get("name", ""), "loc": e["loc"]}


def book_prepare(req):
    """Verifică cererea înainte de orice citire a datelor. Întoarce (who, date, start)."""
    who = book_validate(req)
    who["rid"] = _clean(req.get("rid"), 40)
    try:
        date = dt.date.fromisoformat(str(req.get("date")))
        start = _min(req.get("start"))
    except (TypeError, ValueError):
        raise BookError(400, "Alege o zi și o oră")
    return who, date, start


def book_commit(req, now=None):
    """Salvează o rezervare. Tot ce e aici rulează sub același lacăt, deci două cereri simultane nu pot lua același loc."""
    prep = book_prepare(req)
    now = now or dt.datetime.now()
    with _data_lock:
        try:
            with open(DATA, encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            raise BookError(503, "Rezervările nu sunt disponibile acum")
        log = _book_entries()
        reply, wrote = book_apply(d, log, req, prep, now)
        if wrote:
            _book_write()
            _write_locked(json.dumps(d, ensure_ascii=False).encode())
    return reply


def book_apply(d, log, req, prep, now):
    """Miezul rezervării, fără disc: modifică d și log pe loc. Întoarce (răspuns, dacă trebuie salvate).
    Apelantul ține lacătul și scrie (serverul local în fișiere, cloud-ul în baza de date)."""
    who, date, start = prep
    cfg = d.get("booking") or {}
    if not cfg.get("enabled"):
        raise BookError(403, "Rezervările online nu sunt active")
    t = book_type(d, _clean(req.get("type"), 40))
    if not t:
        raise BookError(400, "Tipul de programare nu mai e disponibil")
    t = book_with_dur(t, req.get("dur"))
    city = "" if t.get("online") else _clean(req.get("city"), 80)
    if not t.get("online") and city not in d.get("locations", []):
        raise BookError(400, "Alege orașul")
    if who["rid"]:
        same = next((x for x in log if x.get("rid") == who["rid"]), None)
        if same:  # același click trimis de două ori
            return book_reply(same, t), False
    today_iso = dt.datetime.now(dt.timezone.utc).date().isoformat()
    if sum(1 for x in log if str(x.get("at", "")).startswith(today_iso)) >= BOOK_PER_DAY:
        raise BookError(429, "Prea multe rezervări azi. Scrie-ne direct, te rog.")
    # un singur om (același email sau telefon) nu poate ocupa singur plafonul zilnic al firmei
    mail, tel = (who.get("email") or "").lower(), re.sub(r"\D", "", who.get("phone") or "")

    def same_contact(x):
        bk = (x.get("event") or {}).get("booking") or {}
        return (mail and (bk.get("email") or "").lower() == mail) or (len(tel) >= 6 and re.sub(r"\D", "", bk.get("phone") or "") == tel)
    if sum(1 for x in log if str(x.get("at", "")).startswith(today_iso) and same_contact(x)) >= BOOK_PER_CONTACT_DAY:
        raise BookError(429, "Ai deja câteva programări azi. Pentru altele, scrie-ne direct, te rog.")
    if not t.get("auto") and sum(1 for x in log if str(x.get("at", "")).startswith(today_iso)
                                 and ((x.get("event") or {}).get("booking") or {}).get("state") == "asteptare") >= BOOK_PENDING_PER_DAY:
        raise BookError(429, "Am primit multe cereri azi. Scrie-ne direct, te rog.")
    for x in log:  # dacă serverul s-a oprit între cele două scrieri, recuperăm aici
        book_merge(d, x)
    _, horizon, notice = book_limits(cfg)
    dur = int(t.get("dur") or 0)
    win = book_day_window(cfg, date)
    when = dt.datetime.combine(date, dt.time(start // 60, start % 60)) if 0 <= start < 1440 else None
    taken = BookError(409, "Intervalul tocmai s-a ocupat. Alege altă oră, te rog.")
    if not win or when is None or dur <= 0 or start < win[0] or start + dur > win[1] or (start - win[0]) % 30:
        raise taken
    if when < now + dt.timedelta(hours=notice) or date > now.date() + dt.timedelta(days=horizon):
        raise taken
    free = book_free_people(cfg, book_busy(d), book_eligible(d, t, city), date, start, dur, d)
    need = book_need(t)
    if len(free) < need:
        raise taken
    en = book_entry(t, city, date, start, free[:need], who, "confirmata" if t.get("auto") else "asteptare")
    cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=BOOK_KEEP_DAYS)).isoformat()
    log[:] = [x for x in log if str(x.get("at", "")) >= cutoff[:19]]
    log.append(en)
    book_merge(d, en)
    return book_reply(en, t), True


def book_too_many(ip, scope=""):
    """Limita de rezervări de pe un IP: pe oră, oriunde, și pe zi, la aceeași firmă (scope)."""
    now = time.time()
    day_key = "zi:" + scope + ":" + ip
    with _book_hits_lock:
        for k in [k for k, v in _book_hits.items() if not v or now - v[-1] > 86400]:
            del _book_hits[k]
        hits = [x for x in _book_hits.get(ip, []) if now - x < 3600]
        day = [x for x in _book_hits.get(day_key, []) if now - x < 86400]
        if len(hits) >= BOOK_IP_PER_HOUR or len(day) >= BOOK_IP_PER_DAY_FIRM:
            _book_hits[ip], _book_hits[day_key] = hits, day
            return True
        _book_hits[ip], _book_hits[day_key] = hits + [now], day + [now]
        return False


# cum se numesc programările în fiecare tip de business; la fel ca `et` din VERTICALS, în Allboard.html
EVENT_NAMES = {
    "creativ": {"filmare": "Filmare", "intalnire": "Întâlnire", "montaj": "Montaj", "livrare": "Livrare"},
    "marketing": {"filmare": "Sesiune de conținut", "intalnire": "Întâlnire", "montaj": "Lucru la materiale", "livrare": "Publicare"},
    "arhitectura": {"filmare": "Vizită pe teren", "intalnire": "Întâlnire", "montaj": "Lucru la proiect", "livrare": "Predare"},
    "evenimente": {"filmare": "Eveniment", "intalnire": "Întâlnire", "montaj": "Montaj și demontaj", "livrare": "Transport"},
}


def event_names(d):
    v = d.get("vertical")
    return EVENT_NAMES.get(v if isinstance(v, str) else "", EVENT_NAMES["creativ"])


def ical_for(d, m):
    def esc(s):
        return str(s or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")
    names = event_names(d)
    v = portal_view(d, m["id"])
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Allboard//Calendar//RO", f"X-WR-CALNAME:{esc(v['studio']['nume'] or 'Allboard')} · {esc(m.get('name'))}",
           "X-WR-TIMEZONE:Europe/Bucharest", "CALSCALE:GREGORIAN"]
    for e in v["events"]:
        try:
            ds = e["date"].replace("-", "")
            out += ["BEGIN:VEVENT", f"UID:{e['id']}@cadru", f"DTSTAMP:{stamp}",
                    f"DTSTART;TZID=Europe/Bucharest:{ds}T{e['start'].replace(':', '')}00",
                    f"DTEND;TZID=Europe/Bucharest:{ds}T{e['end'].replace(':', '')}00",
                    f"SUMMARY:{esc(names.get(e['type'], ''))}: {esc(e['title'])}",
                    f"LOCATION:{esc(e['loc'])}",
                    f"DESCRIPTION:{esc(' · '.join(x for x in (e['client'], e['ref'], e['notes']) if x))}", "END:VEVENT"]
        except Exception:
            continue
    out.append("END:VCALENDAR")
    return "\r\n".join(out).encode()


# ---------------------------------------------------------------- ANAF
def ask_anaf(payload: bytes) -> bytes:
    # ANAF primește o cerere pe secundă; dacă așteptarea la rând ar fi lungă, renunțăm în loc să blocăm pe toată lumea
    if not _anaf_lock.acquire(timeout=8):
        raise RuntimeError("ANAF e ocupat")
    try:
        wait = 1.05 - (time.time() - _anaf_last[0])
        if wait > 0:
            time.sleep(wait)
        _anaf_last[0] = time.time()
    finally:
        _anaf_lock.release()
    req = urllib.request.Request(ANAF, data=payload, headers={"Content-Type": "application/json", "User-Agent": "Allboard/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.read()
    except urllib.error.HTTPError:
        raise
    except Exception:
        out = subprocess.run(["curl", "-sS", "--fail", "-m", "15", "-X", "POST", ANAF, "-H", "Content-Type: application/json", "--data-binary", "@-"],
                             input=payload, capture_output=True)
        if out.returncode != 0:
            raise RuntimeError("curl a eșuat")
        return out.stdout


# ---------------------------------------------------------------- link securizat (Cloudflare)
tunnel = {"state": "off", "url": "", "error": "", "proc": None}


def find_cloudflared():
    for p in [os.path.join(BIN_DIR, "cloudflared"), shutil.which("cloudflared") or "", "/opt/homebrew/bin/cloudflared", "/usr/local/bin/cloudflared"]:
        if p and os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    return None


def download_cloudflared():
    sysname, mach = platform.system(), platform.machine().lower()
    arch = "arm64" if mach in ("arm64", "aarch64") else "amd64"
    if sysname == "Darwin":
        url = f"https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-darwin-{arch}.tgz"
    elif sysname == "Linux":
        url = f"https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-{arch}"
    else:
        raise RuntimeError("Descarcă manual cloudflared de pe site-ul Cloudflare pentru acest sistem")
    os.makedirs(BIN_DIR, exist_ok=True)
    dest = os.path.join(BIN_DIR, "cloudflared")
    tmp = dest + ".download"
    with urllib.request.urlopen(url, timeout=120) as r, open(tmp, "wb") as f:
        shutil.copyfileobj(r, f)
    if url.endswith(".tgz"):
        with tarfile.open(tmp) as t:
            member = next(m for m in t.getmembers() if m.name.endswith("cloudflared") and m.isfile())
            with t.extractfile(member) as src, open(dest, "wb") as out:
                shutil.copyfileobj(src, out)
        os.remove(tmp)
    else:
        os.replace(tmp, dest)
    os.chmod(dest, 0o755)
    return dest


def start_tunnel():
    if tunnel["state"] in ("starting", "on"):
        return
    tunnel.update(state="starting", url="", error="")

    def run():
        try:
            exe = find_cloudflared() or download_cloudflared()
            p = subprocess.Popen([exe, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{PORTAL_PORT}"],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
            tunnel["proc"] = p
            for line in p.stderr:
                m = re.search(r"https://(?!api\.)[a-z0-9-]+\.trycloudflare\.com", line)
                if m and not tunnel["url"]:
                    tunnel.update(state="on", url=m.group(0))
                    print("Link pentru echipă:", m.group(0))
            code = p.wait()
            if tunnel["state"] == "off":  # oprit de Alex
                return
            had = tunnel["state"] == "on"
            tunnel.update(state="error", url="", error=("Link-ul s-a oprit. Pornește-l din nou." if had else
                          f"Link-ul nu a putut fi creat (cod {code}). Verifică internetul și încearcă din nou."))
        except Exception as e:
            tunnel.update(state="error", error=str(e) or "Nu am putut porni link-ul", url="")

    threading.Thread(target=run, daemon=True).start()


def stop_tunnel():
    p = tunnel.get("proc")
    tunnel.update(state="off", url="", error="", proc=None)
    if p and p.poll() is None:
        p.terminate()


# ---------------------------------------------------------------- HTTP
class Base(http.server.BaseHTTPRequestHandler):
    server_version = "Allboard"
    sys_version = ""
    timeout = CONN_TIMEOUT

    def log_message(self, *a):
        pass

    def send_json(self, code, obj, headers=None):
        b = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(b)

    def send_page(self, portal=False, booking=False):
        try:
            with open(APP, "rb") as f:
                b = f.read()
        except OSError:
            return self.send_error(404, "Lipsește Allboard.html din folder")
        if portal:
            b = b.replace(b'<html lang="ro">', b'<html lang="ro" data-mode="portal">', 1)
        if booking:
            b = b.replace(b'<html lang="ro">', b'<html lang="ro" data-mode="booking">', 1)
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        if booking:
            self.send_header("X-Robots-Tag", "noindex")
        self.end_headers()
        self.wfile.write(b)

    def body(self, limit=MAX_BODY):
        n = int(self.headers.get("Content-Length") or 0)
        if n < 0 or n > limit:
            raise ValueError("Prea mare")
        return self.rfile.read(n)


class Admin(Base):
    """Aplicația lui Alex: răspunde doar pe acest laptop."""

    def guard(self):
        host = (self.headers.get("Host") or "").split(":")[0]
        if host not in ("127.0.0.1", "localhost") or self.headers.get("Cf-Ray") or self.headers.get("X-Forwarded-For"):
            self.send_error(403)
            return False
        return True

    def api_guard(self):
        if not self.guard():
            return False
        if self.headers.get("X-Cadru") != "1":
            self.send_error(403)
            return False
        return True

    def do_GET(self):
        if not self.guard():
            return
        path = self.path.split("?")[0]
        if path in ("/", "/Allboard.html", "/Cadru.html"):
            return self.send_page()
        if path == "/api/ping":
            return self.send_json(200, {"ok": True, "app": "allboard", "build": BUILD, "mode": "server", "folder": os.path.basename(ROOT), "hasData": os.path.exists(DATA)}) if self.headers.get("X-Cadru") == "1" else self.send_error(403)
        if path == "/api/data":
            if not self.api_guard():
                return
            d = load_data()
            return self.send_json(200, d) if d is not None else self.send_json(404, {"error": "Nu există date încă"})
        if path == "/api/bookings":
            if not self.api_guard():
                return
            with _data_lock:
                return self.send_json(200, {"items": list(_book_entries())})
        if path == "/api/disponibilitate":
            if not self.api_guard():
                return
            return self.send_json(200, {"avail": (load_data() or {}).get("avail") or {}})
        if path == "/api/status":
            if not self.api_guard():
                return
            return self.send_json(200, {"tunnel": tunnel["state"], "url": tunnel["url"], "error": tunnel["error"],
                                        "local": f"http://127.0.0.1:{PORTAL_PORT}", "hasCloudflared": bool(find_cloudflared())})
        self.send_error(404)

    def do_PUT(self):
        if not self.api_guard():
            return
        path = self.path.split("?")[0]
        try:
            raw = self.body()
            if path == "/api/data":
                save_data(raw)
                return self.send_json(200, {"ok": True})
            if path == "/api/file":
                req = json.loads(raw)
                parts = req.get("path") or []
                ok = (len(parts) == 2 and parts[0] in ("contracte", "facturi") and re.fullmatch(r"[\w .,()&+-]{1,120}\.html", parts[1], re.UNICODE) and ".." not in parts[1])
                if not ok:
                    return self.send_json(400, {"error": "Cale nepermisă"})
                os.makedirs(os.path.join(ROOT, parts[0]), exist_ok=True)
                with open(os.path.join(ROOT, parts[0], parts[1]), "w", encoding="utf-8") as f:
                    f.write(str(req.get("content", "")))
                return self.send_json(200, {"ok": True})
        except Exception as e:
            return self.send_json(400, {"error": str(e)})
        self.send_error(404)

    def do_POST(self):
        path = self.path.split("?")[0]
        if path == "/anaf":
            if not self.api_guard():
                return
            try:
                payload = json.loads(self.body())
                assert isinstance(payload, list) and 0 < len(payload) <= 10
                clean = [{"cui": int(x["cui"]), "data": str(x["data"])[:10]} for x in payload]
            except Exception:
                return self.send_json(400, {"error": "Cerere invalidă"})
            try:
                data = ask_anaf(json.dumps(clean).encode())
                json.loads(data)
            except urllib.error.HTTPError as e:
                return self.send_json(502, {"error": f"ANAF a răspuns cu eroarea {e.code}"})
            except Exception:
                return self.send_json(502, {"error": "ANAF nu răspunde. Verifică conexiunea la internet"})
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            return self.wfile.write(data)
        if not self.api_guard():
            return
        if path == "/api/tunnel/start":
            start_tunnel()
            return self.send_json(200, {"ok": True})
        if path == "/api/tunnel/stop":
            stop_tunnel()
            return self.send_json(200, {"ok": True})
        self.send_error(404)


class Portal(Base):
    """Portalul echipei: fiecare vede doar ce îl privește. Tot aici e și pagina publică de rezervări."""

    def book_post(self):
        if book_too_many(self.ip()):
            return self.send_json(429, {"error": "Prea multe încercări. Mai încearcă peste o oră."})
        # JSON obligatoriu: un formular de pe alt site nu poate trimite așa ceva fără permisiunea noastră
        if (self.headers.get("Content-Type") or "").split(";")[0].strip() != "application/json":
            return self.send_json(415, {"error": "Cerere invalidă"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0 or n > BOOK_MAX_BODY:
                return self.send_json(413, {"error": "Cerere prea mare"})
            req = json.loads(self.rfile.read(n))
            if isinstance(req, dict) and req.get("website"):  # câmp ascuns: îl completează doar roboții
                return self.send_json(200, {"ok": True, "state": "confirmata"})
            return self.send_json(200, book_commit(req))
        except BookError as e:
            return self.send_json(e.code, {"error": e.msg})
        except ValueError:
            return self.send_json(400, {"error": "Cerere invalidă"})

    def ip(self):
        return self.headers.get("Cf-Connecting-Ip") or self.client_address[0]

    def https(self):
        return "https" in (self.headers.get("Cf-Visitor") or "") or self.headers.get("X-Forwarded-Proto") == "https"

    def token(self):
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == "cadru_s":
                return v
        return ""

    def cookie(self, value, max_age):
        flags = "; HttpOnly; SameSite=Strict; Path=/" + ("; Secure" if self.https() else "")
        return {"Set-Cookie": f"cadru_s={value}; Max-Age={max_age}{flags}"}

    def do_GET(self):
        path = self.path.split("?")[0]
        if path in ("/", "/portal"):
            return self.send_page(portal=True)
        if path == "/rezerva":
            return self.send_page(booking=True)
        if path == "/b/api/config":
            return self.send_json(200, booking_public(load_data() or {}))
        if path == "/b/api/slots":
            q = urllib.parse.parse_qs(self.path.partition("?")[2])
            d = load_data() or {}
            t = book_type(d, (q.get("type") or [""])[0]) if (d.get("booking") or {}).get("enabled") else None
            if not t:
                return self.send_json(404, {"error": "Tipul de programare nu e disponibil"})
            try:
                t = book_with_dur(t, (q.get("dur") or [""])[0])
            except BookError as e:
                return self.send_json(e.code, {"error": e.msg})
            return self.send_json(200, {"days": book_slots(d, t, (q.get("city") or [""])[0])})
        if path == "/p/api/brand":
            d = load_data() or {}
            b = d.get("brand") or {}
            return self.send_json(200, {"studio": {"nume": (d.get("studio") or {}).get("nume", "")}, "brand": {k: b.get(k, "") for k in ("logo", "logoDark", "accent", "font")}})
        if path == "/p/api/me":
            d, m = member_for_session(sess_get(self.token()))
            if not m:
                return self.send_json(401, {"error": "Nu ești logat"})
            return self.send_json(200, portal_view(d, m["id"]))
        mt = re.fullmatch(r"/p/ical/([A-Za-z0-9_-]{20,80})\.ics", path)
        if mt:
            d = load_data() or {}
            m = next((t for t in d.get("team", []) if t.get("icalToken") and hmac.compare_digest(t["icalToken"], mt.group(1)) and t.get("auth")), None)
            if not m:
                return self.send_error(404)
            b = ical_for(d, m)
            self.send_response(200)
            self.send_header("Content-Type", "text/calendar; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            return self.wfile.write(b)
        self.send_error(404)

    def do_POST(self):
        path = self.path.split("?")[0]
        if path == "/b/api/rezerva":
            return self.book_post()
        if path == "/p/api/login":
            ip = self.ip()
            if too_many_fails("pip:" + ip, PORTAL_IP_TRIES):
                return self.send_json(429, {"error": "Prea multe încercări. Mai încearcă peste 15 minute."})
            try:
                req = json.loads(self.body(LOGIN_MAX_BODY))
                user, pw = str(req.get("user", "")).strip().lower(), str(req.get("pass", ""))
            except Exception:
                return self.send_json(400, {"error": "Cerere invalidă"})
            m, err = portal_check_login(load_data() or {}, user, pw, ip)
            if err:
                return self.send_json(err[0], {"error": err[1]})
            tok = sess_new(m["id"], m["auth"].get("v"))
            return self.send_json(200, {"ok": True}, self.cookie(tok, SESSION_DAYS * 86400))
        if path == "/p/api/disponibilitate":
            d, m = member_for_session(sess_get(self.token()))
            if not m:
                return self.send_json(401, {"error": "Sesiunea a expirat. Intră din nou."})
            if (self.headers.get("Content-Type") or "").split(";")[0].strip() != "application/json":
                return self.send_json(415, {"error": "Cerere invalidă"})
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if n <= 0 or n > AVAIL_MAX_BODY:
                    return self.send_json(413, {"error": "Cerere prea mare"})
                return self.send_json(200, {"ok": True, "avail": avail_commit(m["id"], json.loads(self.rfile.read(n)))})
            except BookError as e:
                return self.send_json(e.code, {"error": e.msg})
            except ValueError:
                return self.send_json(400, {"error": "Cerere invalidă"})
        if path == "/p/api/logout":
            sess_drop(self.token())
            return self.send_json(200, {"ok": True}, self.cookie("", 0))
        self.send_error(404)


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def open_browser(url):
    if sys.platform == "darwin" and subprocess.run(["open", "-a", "Google Chrome", url]).returncode == 0:
        return
    webbrowser.open(url)


# doar procese Python care rulează serverul (sau cloudflared-ul lui), niciodată un editor sau un terminal
OLD_PROC = re.compile(r"^\S*[Pp]ython[0-9.]*(\s+-\S+)*\s+\S*(cadru|allboard)_server\.py(\s|$)|^\S*\.cadru-bin/cloudflared(\s|$)")


def running_app():
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{ADMIN_PORT}/api/ping", headers={"X-Cadru": "1"})
        with urllib.request.urlopen(req, timeout=2) as r:
            return json.load(r)
    except Exception:
        return None


def stop_old_servers():
    """Oprește versiunile vechi care țin ocupate porturile, plus link-ul lor Cloudflare."""
    pids = set()
    for port in (ADMIN_PORT, PORTAL_PORT):
        try:
            out = subprocess.run(["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-t"], capture_output=True, text=True, timeout=5).stdout
            pids.update(int(x) for x in out.split() if x.isdigit())
        except Exception:
            pass
    try:
        out = subprocess.run(["ps", "-axo", "pid=,command="], capture_output=True, text=True, timeout=5).stdout
        for line in out.splitlines():
            pid, _, cmd = line.strip().partition(" ")
            if pid.isdigit() and OLD_PROC.match(cmd):
                pids.add(int(pid))
    except Exception:
        pass
    pids.discard(os.getpid())
    stopped = []
    for pid in pids:
        try:
            cmd = subprocess.run(["ps", "-p", str(pid), "-o", "command="], capture_output=True, text=True, timeout=5).stdout
        except Exception:
            cmd = ""
        if OLD_PROC.match(cmd.strip()):
            try:
                os.kill(pid, signal.SIGTERM)
                stopped.append(pid)
            except Exception:
                pass
    if stopped:
        time.sleep(1.5)
    return stopped


def bind_servers():
    admin = Server(("127.0.0.1", ADMIN_PORT), Admin)
    try:
        portal = Server(("127.0.0.1", PORTAL_PORT), Portal)
    except OSError:
        admin.server_close()
        raise
    return admin, portal


def main():
    url = f"http://127.0.0.1:{ADMIN_PORT}/"
    try:
        admin, portal = bind_servers()
    except OSError:
        info = running_app()
        if info and info.get("app") == "allboard" and info.get("build") == BUILD:
            print("Allboard rulează deja. Îl deschid în browser.")
            open_browser(url)
            return
        print("Pe laptop rulează încă o versiune veche. O opresc...")
        stopped = stop_old_servers()
        try:
            admin, portal = bind_servers()
        except OSError:
            print(f"Nu pot porni Allboard: porturile {ADMIN_PORT} și {PORTAL_PORT} sunt ocupate de alt program.")
            print("Repornește laptopul și apoi pornește din nou „Pornește Allboard”.")
            return
        print(f"Am oprit versiunea veche ({len(stopped)} procese).")
    if not os.path.exists(DATA):
        for old in LEGACY_DATA:
            if os.path.exists(old):
                os.replace(old, DATA)
                print(f"Am redenumit {os.path.basename(old)} în allboard-date.json.")
                break
    _sess_load()
    threading.Thread(target=portal.serve_forever, daemon=True).start()
    print("Allboard rulează.")
    print("  Aplicația ta:      ", url)
    print("  Portalul echipei:  ", f"http://127.0.0.1:{PORTAL_PORT}/  (link-ul pentru internet îl pornești din Allboard → Echipă)")
    print("  Datele:            ", DATA)
    print("Lasă fereastra deschisă cât lucrezi. Închide-o ca să oprești.")
    if "--no-browser" not in sys.argv:
        threading.Timer(0.6, open_browser, args=(url,)).start()
    try:
        admin.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop_tunnel()


if __name__ == "__main__":
    main()
