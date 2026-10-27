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
import urllib.request
import webbrowser

BUILD = "2026-10-26"
# porturile pot fi schimbate doar pentru teste (tests/smoke.py), ca să nu atingă Allboard-ul pornit pe laptop
ADMIN_PORT = int(os.environ.get("ALLBOARD_ADMIN_PORT", "8787"))
PORTAL_PORT = int(os.environ.get("ALLBOARD_PORTAL_PORT", "8788"))
ANAF = "https://webservicesp.anaf.ro/api/PlatitorTvaRest/v9/tva"
ROOT = os.path.dirname(os.path.abspath(__file__))
APP = next((os.path.join(ROOT, n) for n in ("Allboard.html", "Allboard.html") if os.path.exists(os.path.join(ROOT, n))), os.path.join(ROOT, "Allboard.html"))
DATA = os.path.join(ROOT, "allboard-date.json")
LEGACY_DATA = [os.path.join(ROOT, n) for n in ("cadru-date.json",)]
BACKUP = os.path.join(ROOT, "backup")
SESS_FILE = os.path.join(ROOT, ".cadru-sesiuni.json")
BIN_DIR = os.path.join(ROOT, ".cadru-bin")
SESSION_DAYS = 14
MAX_BODY = 30 * 1024 * 1024

_data_lock = threading.Lock()
_anaf_lock = threading.Lock()
_anaf_last = [0.0]


# ---------------------------------------------------------------- date
_cache = {"mtime": None, "data": None}


def load_data():
    with _data_lock:
        try:
            m = os.path.getmtime(DATA)
        except OSError:
            return None
        if _cache["mtime"] != m:
            with open(DATA, encoding="utf-8") as f:
                _cache["data"] = json.load(f)
            _cache["mtime"] = m
        return _cache["data"]


def save_data(raw: bytes):
    data = json.loads(raw)
    if not isinstance(data, dict) or data.get("app") != "cadru":
        raise ValueError("Nu sunt date Allboard")
    with _data_lock:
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


def check_password(member, pw):
    a = member.get("auth") or {}
    try:
        salt = base64.b64decode(a["salt"])
        want = base64.b64decode(a["hash"])
        it = int(a.get("iter", 150000))
    except Exception:
        return False
    got = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, it, dklen=len(want))
    return hmac.compare_digest(got, want)


_fails = {}


def too_many_fails(ip):
    now = time.time()
    lst = [t for t in _fails.get(ip, []) if now - t < 900]
    _fails[ip] = lst
    return len(lst) >= 10


def note_fail(ip):
    _fails.setdefault(ip, []).append(time.time())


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
        if pid in (e.get("people") or []):
            events.append({k: e.get(k, "") for k in ("id", "title", "type", "date", "start", "end", "loc", "notes", "shootType", "projectId")}
                          | {"people": e.get("people", []), "client": client_of(e), "ref": ref_of(e)})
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
        "brand": {k: (d.get("brand") or {}).get(k, "") for k in ("logo", "logoDark", "accent", "font")},
        "payouts": [{k: p.get(k, "") for k in ("id", "pid", "month", "date", "amount", "ref")} for p in d.get("payouts", []) if p.get("pid") == pid],
        "gear": list(gear_out.values()),
        "gearBookings": [{k: b.get(k, "") for k in ("id", "gid", "projectId", "from", "to", "state", "note", "who")} | {"ref": gref(b)} for b in my_books],
        "gearOnShoots": [{k: b.get(k, "") for k in ("id", "gid", "projectId", "from", "to", "state")} for b in shared_books + my_books],
    }


def ical_for(d, m):
    def esc(s):
        return str(s or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")
    names = {"filmare": "Filmare", "intalnire": "Întâlnire", "montaj": "Montaj", "livrare": "Livrare"}
    v = portal_view(d, m["id"])
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Allboard//SpaceSheep//RO", f"X-WR-CALNAME:{esc(v['studio']['nume'] or 'Allboard')} · {esc(m.get('name'))}",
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
    with _anaf_lock:
        wait = 1.05 - (time.time() - _anaf_last[0])
        if wait > 0:
            time.sleep(wait)
        _anaf_last[0] = time.time()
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

    def send_page(self, portal=False):
        try:
            with open(APP, "rb") as f:
                b = f.read()
        except OSError:
            return self.send_error(404, "Lipsește Allboard.html din folder")
        if portal:
            b = b.replace(b'<html lang="ro">', b'<html lang="ro" data-mode="portal">', 1)
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(b)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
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
            if not self.guard():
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
    """Portalul echipei: fiecare vede doar ce îl privește."""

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
        if path == "/p/api/login":
            ip = self.ip()
            if too_many_fails(ip):
                return self.send_json(429, {"error": "Prea multe încercări. Mai încearcă peste 15 minute."})
            try:
                req = json.loads(self.body()[:4096])
                user, pw = str(req.get("user", "")).strip().lower(), str(req.get("pass", ""))
            except Exception:
                return self.send_json(400, {"error": "Cerere invalidă"})
            d = load_data() or {}
            m = next((t for t in d.get("team", []) if (t.get("login") or "").lower() == user and t.get("auth")), None)
            if not m or not pw or not check_password(m, pw):
                note_fail(ip)
                time.sleep(0.6)
                return self.send_json(401, {"error": "Utilizator sau parolă greșită"})
            tok = sess_new(m["id"], m["auth"].get("v"))
            return self.send_json(200, {"ok": True}, self.cookie(tok, SESSION_DAYS * 86400))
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
