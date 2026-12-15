"""Portalul clienților (doar în cloud): ce vede un client, ce poate trimite și ce noutăți primește.

Fără bază de date și fără HTTP: funcții pe datele firmei (D), folosite de allboard_cloud.py.

  D.clientAccounts  conturile, scrise de firmă din aplicație:
                    [{id, name, company, login (email), auth, dealIds: [...], created}]
  p.materials / r.materials   linkurile puse de firmă: [{id, t, url, at}]
  D.cportal[contId] ce se întâmplă în portal. O scrie DOAR serverul; merge_for_save() o păstrează la salvare:
                    {msgs: [...], feed: [...], prio: [id...], due: {idProiect: {...}}, seenAt: "",
                     mail: "" | "off" (clientul nu vrea emailuri)}

Granița de securitate: client_view() alege câmp cu câmp ce pleacă spre client. Bugetul, echipa, notele, titlurile
programărilor și orice altceva din D nu ajung la client decât dacă sunt adăugate explicit aici.
"""
import collections
import datetime as dt
import re
import uuid

TEXT_MAX = 2000
MSGS_KEEP = 400      # mesaje păstrate pe cont
FEED_KEEP = 120      # noutăți păstrate pe cont
MERGE_SECONDS = 1800  # schimbările repetate în 30 de minute devin o singură noutate
URL_RE = re.compile(r"https://[^\s\"'<>\\]{4,900}")
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
TIME_RE = re.compile(r"[0-2]\d:[0-5]\d")
ID_RE = re.compile(r"[\w-]{1,60}", re.ASCII)  # id-urile ajung în atribute HTML, deci doar forma lor simplă
AT_RE = re.compile(r"\d{1,3}:[0-5]\d")


class ClientError(Exception):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code, self.msg = code, msg


def stamp(now=None):
    now = now or dt.datetime.now(dt.timezone.utc)
    return now.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _age(at, now):
    try:
        return (now - dt.datetime.fromisoformat(str(at).replace("Z", "+00:00"))).total_seconds()
    except Exception:
        return float("inf")


def _s(v, n=300):
    return str(v if v is not None else "")[:n]


def _line(v, n):
    return re.sub(r"[\x00-\x1f\x7f]+", " ", _s(v, n * 2)).strip()[:n]


def _text(v):
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f]+", "", _s(v, TEXT_MAX * 2)).strip()[:TEXT_MAX]


def _date(v):
    if isinstance(v, str) and DATE_RE.fullmatch(v):
        try:
            dt.date.fromisoformat(v)
            return v
        except ValueError:
            pass
    return ""


def _id(x):
    return isinstance(x.get("id"), str) and bool(ID_RE.fullmatch(x["id"]))


def _list(v):
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


# ---------------------------------------------------------------- conturile și ce e al lor
def accounts(d):
    return [a for a in _list((d or {}).get("clientAccounts")) if a.get("id")]


def account(d, aid):
    return next((a for a in accounts(d) if a["id"] == aid), None)


def box(d, aid):
    """Cutia contului din D.cportal, completată cu ce lipsește."""
    if not isinstance(d.get("cportal"), dict):
        d["cportal"] = {}
    b = d["cportal"].setdefault(aid, {})
    for k, v in (("msgs", []), ("feed", []), ("prio", []), ("due", {}), ("seenAt", ""), ("mail", "")):
        if not isinstance(b.get(k), type(v)):
            b[k] = v
    return b


def _mine(d, acc, key):
    ids = {x for x in (acc.get("dealIds") or []) if isinstance(x, str) and x}
    return {x["id"]: x for x in _list(d.get(key)) if _id(x) and x.get("dealId") in ids}


def _materials(x):
    return [{"id": m["id"], "t": _s(m.get("t"), 200), "url": m["url"], "at": _s(m.get("at"), 40)}
            for m in _list(x.get("materials")) if _id(m) and isinstance(m.get("url"), str) and URL_RE.fullmatch(m["url"])]


def _events(d, acc, projs, rets):
    """Programările clientului: prin client, proiect sau abonament. Fără titlu, note sau oameni (sunt interne)."""
    ids = set(acc.get("dealIds") or [])
    kinds = {"filmare", "intalnire", "livrare"} | ({"montaj"} if d.get("vertical") == "evenimente" else set())
    out = {}
    for e in _list(d.get("events")):
        if e.get("type") not in kinds or not _id(e) or not _date(e.get("date")):
            continue
        ref = e.get("projectId") if e.get("projectId") in projs else e.get("retainerId") if e.get("retainerId") in rets else ""
        # o programare legată de alt proiect decât ale lui nu e a lui, chiar dacă firma a ales și clientul
        if not ref and (e.get("projectId") or e.get("retainerId") or not e.get("dealId") or e.get("dealId") not in ids):
            continue
        hhmm = lambda v: v if isinstance(v, str) and TIME_RE.fullmatch(v) else ""
        out[e["id"]] = {"id": e["id"], "type": e["type"], "date": e["date"], "start": hhmm(e.get("start")), "end": hhmm(e.get("end")),
                        "loc": _s(e.get("loc"), 120), "ref": ref, "wait": (e.get("booking") or {}).get("state") == "asteptare"}
    return out


# ---------------------------------------------------------------- ce vede clientul
def client_view(d, acc, book_url="", today=None):
    today = today or dt.date.today()
    projs, rets = _mine(d, acc, "projects"), _mine(d, acc, "retainers")
    b = box(d, acc["id"])
    deals = [x for x in _list(d.get("deals")) if x.get("id") in (acc.get("dealIds") or [])]
    month = today.isoformat()[:7]
    s, br = d.get("studio") or {}, d.get("brand") or {}
    ps = [{"id": p["id"], "code": _s(p.get("code"), 40), "name": _s(p.get("name"), 200), "phase": _s(p.get("phase"), 30),
           "due": _date(p.get("due")), "deliverables": [{"t": _s(x.get("t"), 200), "d": bool(x.get("d"))} for x in _list(p.get("deliverables"))],
           "materials": _materials(p)} for p in projs.values()]
    rs = []
    for r in rets.values():
        c = (r.get("cycles") or {}).get(month) or {}
        rs.append({"id": r["id"], "code": _s(r.get("code"), 40), "name": _s(r.get("name"), 200), "status": _s(r.get("status"), 20), "month": month,
                   "items": [{"t": _s(i.get("t"), 200), "qty": i.get("qty") or 0, "done": i.get("done") or 0} for i in _list(c.get("items"))],
                   "materials": _materials(r)})
    evs = [e for e in _events(d, acc, projs, rets).values() if e["date"] >= today.isoformat()]
    refs = set(projs) | set(rets)
    # mesajele și noutățile despre un proiect care nu mai e al lui nu se mai arată
    keep = lambda x: not x.get("ref") or x["ref"] in refs
    return {
        "app": "cadru", "portal": True, "client": True, "vertical": d.get("vertical", "creativ"),
        "studio": {k: _s(s.get(k), 200) for k in ("nume", "email", "telefon")},
        "brand": {k: br.get(k, "") for k in ("logo", "logoDark", "accent", "font")},
        "me": {"name": _s(acc.get("name"), 120), "company": _s(acc.get("company"), 160), "login": _s(acc.get("login"), 120),
               "email": next((_s(x["email"], 120) for x in deals if x.get("email")), _s(acc.get("login"), 120)),
               "phone": next((_s(x["phone"], 24) for x in deals if x.get("phone")), "")},
        "projects": ps, "retainers": rs, "events": sorted(evs, key=lambda e: (e["date"], e["start"]))[:30],
        "msgs": [{k: m.get(k, "") for k in ("id", "at", "from", "kind", "ref", "mat", "verdict", "min", "text", "date")}
                 for m in b["msgs"] if keep(m) and m.get("kind") != "prio"],
        "feed": [n for n in b["feed"] if keep(n)], "prio": [x for x in b["prio"] if x in refs],
        "due": {k: {x: v.get(x, "") for x in ("date", "note", "state", "at")} for k, v in b["due"].items() if k in projs and isinstance(v, dict)},
        "seenAt": b["seenAt"], "bookUrl": book_url,
    }


# ---------------------------------------------------------------- ce trimite clientul
def _push_msg(b, m):
    b["msgs"].append(m)
    if len(b["msgs"]) > MSGS_KEEP:  # întâi pleacă cele mai vechi deja văzute, apoi cele mai vechi
        i = next((i for i, x in enumerate(b["msgs"]) if x.get("seen")), 0)
        del b["msgs"][i]


def _msg(sender, kind, ref, text, now, **extra):
    return dict({"id": uuid.uuid4().hex[:16], "at": stamp(now), "from": sender, "kind": kind, "ref": ref, "mat": "",
                 "text": text, "verdict": "", "min": "", "seen": sender == "firm"}, **extra)


def _target(d, acc, req):
    """(ref, mat) din cerere, doar dacă sunt ale acestui client."""
    ref, mat = _s(req.get("ref"), 60), _s(req.get("mat"), 60)
    own = {**_mine(d, acc, "projects"), **_mine(d, acc, "retainers")}
    if ref and ref not in own:
        raise ClientError(404, "Proiectul nu mai e disponibil. Reîncarcă pagina.")
    if mat and (not ref or mat not in [m["id"] for m in _materials(own[ref])]):
        raise ClientError(404, "Materialul nu mai e disponibil. Reîncarcă pagina.")
    return ref, mat


def client_send(d, acc, req, now):
    """O cerere sau un feedback, de la client."""
    if not isinstance(req, dict):
        raise ClientError(400, "Cerere invalidă")
    ref, mat = _target(d, acc, req)
    verdict = req.get("verdict") if mat and req.get("verdict") in ("ok", "modif") else ""
    text = _text(req.get("text"))
    if not text and verdict != "ok":
        raise ClientError(400, "Scrie mesajul.")
    at = req.get("min") if mat and isinstance(req.get("min"), str) and AT_RE.fullmatch(req["min"]) else ""
    _push_msg(box(d, acc["id"]), _msg("client", "feedback" if mat else "cerere", ref, text, now, mat=mat, verdict=verdict, min=at))


def client_plan(d, acc, req, now, today=None):
    """Ordinea priorităților (se aplică direct) sau un termen dorit (îl confirmă firma)."""
    if not isinstance(req, dict):
        raise ClientError(400, "Cerere invalidă")
    today = today or dt.date.today()
    b, projs = box(d, acc["id"]), _mine(d, acc, "projects")
    if "prio" in req:
        own = {k for k, p in projs.items() if p.get("phase") != "livrat"}
        own |= {k for k, r in _mine(d, acc, "retainers").items() if r.get("status") != "incheiat"}
        want = req["prio"] if isinstance(req["prio"], list) else []
        want = list(dict.fromkeys(x for x in want if isinstance(x, str) and x in own))
        if not want:
            raise ClientError(400, "Cerere invalidă")
        if want == b["prio"]:
            return
        b["prio"] = want
        # firma vede o singură alertă cu ultima ordine, nu câte una la fiecare apăsare
        b["msgs"] = [m for m in b["msgs"] if not (m.get("kind") == "prio" and not m.get("seen"))]
        _push_msg(b, _msg("client", "prio", "", "", now))
        return
    ref = _s(req.get("ref"), 60)
    p = projs.get(ref)
    if not p or p.get("phase") == "livrat":
        raise ClientError(404, "Proiectul nu mai e disponibil. Reîncarcă pagina.")
    waiting = lambda m: m.get("kind") == "termen" and m.get("ref") == ref and not m.get("seen")
    if req.get("cancel") is True:
        if (b["due"].get(ref) or {}).get("state") == "cerut":
            del b["due"][ref]
            b["msgs"] = [m for m in b["msgs"] if not waiting(m)]
        return
    date = _date(req.get("date"))
    if not date or date < today.isoformat() or date > (today + dt.timedelta(days=1100)).isoformat():
        raise ClientError(400, "Alege o dată de azi încolo.")
    if date == p.get("due"):
        raise ClientError(400, "Acesta e deja termenul proiectului.")
    note = _text(req.get("note"))
    b["due"][ref] = {"date": date, "note": note, "state": "cerut", "at": stamp(now)}
    b["msgs"] = [m for m in b["msgs"] if not waiting(m)]
    _push_msg(b, _msg("client", "termen", ref, note, now, date=date))


def client_seen(d, acc, now):
    box(d, acc["id"])["seenAt"] = stamp(now)


def client_mail(d, acc, req, now=None):
    """Clientul pornește sau oprește emailurile cu noutăți."""
    if not isinstance(req, dict) or not isinstance(req.get("on"), bool):
        raise ClientError(400, "Cerere invalidă")
    box(d, acc["id"])["mail"] = "" if req["on"] else "off"


# ---------------------------------------------------------------- ce face firma
def firm_act(d, req, now):
    acc = account(d, _s(req.get("acc"), 60)) if isinstance(req, dict) else None
    if not acc:
        raise ClientError(404, "Clientul nu are acces la portal.")
    b, act = box(d, acc["id"]), req.get("action")
    ref, mat = _s(req.get("ref"), 60), _s(req.get("mat"), 60)
    if act == "seen":
        for m in b["msgs"]:
            if m.get("ref", "") == ref and m.get("mat", "") == mat:
                m["seen"] = True
        return
    if act == "reply":
        text = _text(req.get("text"))
        if not text:
            raise ClientError(400, "Scrie răspunsul.")
        ref, mat = _target(d, acc, req)
        for m in b["msgs"]:  # răspunsul înseamnă că firma a citit discuția; un termen cerut rămâne de confirmat
            if m.get("ref", "") == ref and m.get("mat", "") == mat and m.get("kind") != "termen":
                m["seen"] = True
        _push_msg(b, _msg("firm", "raspuns", ref, text, now, mat=mat))
        push_news(b, {"k": "reply", "ref": ref, "mat": mat, "t": text[:140]}, now)
        return
    if act == "due":
        x = b["due"].get(ref)
        if not isinstance(x, dict) or x.get("state") != "cerut" or x.get("date") != req.get("date"):
            raise ClientError(409, "Clientul a schimbat între timp termenul cerut. Reîncarcă pagina.")
        x["state"] = "acceptat" if req.get("ok") is True else "refuzat"
        for m in b["msgs"]:
            if m.get("kind") == "termen" and m.get("ref") == ref:
                m["seen"] = True
        push_news(b, {"k": "dueok" if req.get("ok") is True else "dueno", "ref": ref, "v": x["date"]}, now)
        return
    raise ClientError(400, "Acțiune necunoscută.")


# ---------------------------------------------------------------- noutățile: ce s-a schimbat între două salvări
def push_news(b, n, now):
    """Adaugă o noutate. O schimbare făcută și desfăcută imediat nu mai ajunge la client."""
    feed = b["feed"]
    fresh = [x for x in feed if _age(x.get("at"), now) < MERGE_SECONDS]
    same = lambda x, *keys: all(x.get(k) == n.get(k) for k in keys)
    k = n["k"]
    if k == "-mat":  # linkul a fost scos: noutatea nu mai duce nicăieri
        b["feed"] = [x for x in feed if not (x.get("k") == "mat" and same(x, "ref", "mat"))]
        return len(b["feed"]) != len(feed)
    if k == "-deliv":
        old = next((x for x in fresh if x.get("k") == "deliv" and same(x, "ref", "t")), None)
        if old:
            feed.remove(old)
        return bool(old)
    if k in ("phase", "due", "qty"):
        old = next((x for x in fresh if x.get("k") == k and same(x, "ref", "t", "m")), None)
        if old:
            feed.remove(old)
            n["from"] = old.get("from")
            if n["from"] == n["v"]:
                return True
        elif k == "qty" and n["v"] < n["from"]:  # o corectură în jos nu e o noutate
            return False
    if k in ("evmove", "evdel"):
        old = next((x for x in fresh if x.get("k") == "ev" and same(x, "eid")), None)
        if old:
            feed.remove(old)
            if k == "evdel":
                return True
            n["k"] = "ev"
        elif k == "evmove":
            feed[:] = [x for x in feed if not (x in fresh and x.get("k") == "evmove" and same(x, "eid"))]
    feed.append(dict(n, id=uuid.uuid4().hex[:16], at=stamp(now)))
    del feed[:-FEED_KEEP]
    return True


def _diff(cur, old_acc, new, acc, today):
    op, np = _mine(cur, old_acc, "projects"), _mine(new, acc, "projects")
    orr, nr = _mine(cur, old_acc, "retainers"), _mine(new, acc, "retainers")
    due = ((new.get("cportal") or {}).get(acc["id"]) or {}).get("due") or {}
    out = []

    def mats(o, n, ref):
        was, now_ = {m["id"]: m for m in _materials(o)}, {m["id"]: m for m in _materials(n)}
        out.extend({"k": "mat", "ref": ref, "mat": i, "t": m["t"]} for i, m in now_.items() if i not in was)
        out.extend({"k": "-mat", "ref": ref, "mat": i} for i in was if i not in now_)

    for pid, p in np.items():
        o = op.get(pid)
        if not o:
            out.append({"k": "new", "ref": pid})
            continue
        if p.get("phase") != o.get("phase"):
            out.append({"k": "phase", "ref": pid, "v": _s(p.get("phase"), 30), "from": _s(o.get("phase"), 30)})
        was, is_ = _date(o.get("due")), _date(p.get("due"))
        ask = due.get(pid) or {}
        if is_ and is_ != was and not (ask.get("state") == "acceptat" and ask.get("date") == is_):
            out.append({"k": "due", "ref": pid, "v": is_, "from": was})
        done = lambda x: collections.Counter(_s(i.get("t"), 200) for i in _list(x.get("deliverables")) if i.get("d"))
        if p.get("phase") != "livrat":
            out.extend({"k": "deliv", "ref": pid, "t": t} for t in (done(p) - done(o)))
        out.extend({"k": "-deliv", "ref": pid, "t": t} for t in (done(o) - done(p)))
        mats(o, p, pid)
    for rid, r in nr.items():
        o = orr.get(rid)
        if not o:
            out.append({"k": "new", "ref": rid})
            continue
        for m, c in (r.get("cycles") or {}).items():
            was = {_s(i.get("t"), 200): i.get("done") or 0 for i in _list(((o.get("cycles") or {}).get(m) or {}).get("items"))}
            for i in _list((c or {}).get("items")):
                t, n = _s(i.get("t"), 200), i.get("done") or 0
                if t in was and n != was[t]:
                    out.append({"k": "qty", "ref": rid, "t": t, "m": m, "v": n, "n": i.get("qty") or 0, "from": was[t]})
        mats(o, r, rid)

    oe, ne = _events(cur, old_acc, op, orr), _events(new, acc, np, nr)
    before, after = {e.get("id") for e in _list(cur.get("events"))}, {e.get("id") for e in _list(new.get("events"))}
    day = today.isoformat()
    for i, e in ne.items():
        o, what = oe.get(i), None
        if e["date"] < day or e["wait"]:
            continue
        if not o:
            what = None if i in before else "ev"
        elif o["wait"]:
            what = "evok"
        elif (o["date"], o["start"]) != (e["date"], e["start"]):
            what = "evmove"
        if what:
            out.append({"k": what, "ref": e["ref"], "eid": i, "type": e["type"], "v": e["date"], "start": e["start"]})
    for i, e in oe.items():
        if i not in after and e["date"] >= day:
            out.append({"k": "evdel", "ref": e["ref"], "eid": i, "type": e["type"], "v": e["date"], "start": e["start"]})
    return out


def track(cur, data, now, today=None):
    """La salvarea firmei: scrie noutățile pentru fiecare client și șterge cutiile conturilor șterse.
    Modifică data pe loc; întoarce True dacă a schimbat ceva."""
    accs, changed = accounts(data), False
    boxes = data.get("cportal") if isinstance(data.get("cportal"), dict) else {}
    for k in [k for k in boxes if k not in {a["id"] for a in accs}]:
        del boxes[k]
        changed = True
    for acc in accs:
        old = account(cur, acc["id"])
        if not old:  # cont abia făcut: nu-i povestim ce s-a întâmplat înainte
            continue
        news = _diff(cur, old, data, acc, today or dt.date.today())
        if news:
            b = box(data, acc["id"])
            for n in news:
                changed = push_news(b, n, now) or changed
    return changed
