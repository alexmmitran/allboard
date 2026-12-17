"""Noutățile pentru clienți, pe email (doar în cloud): ce scrie emailul și cum pleacă.

Emailul se compune DOAR din ce întoarce client_view() (granița de securitate din client_portal.py), deci nu poate
conține ceva ce clientul n-ar vedea în portal. Coada și momentul trimiterii sunt în allboard_cloud.py.

Trimiterea merge prin HTTPS, către scriptul Google din cloud/trimite_email.gs, care trimite din Gmailul Allboard
(Railway nu lasă SMTP pe planul Hobby).
"""
import datetime as dt
import hashlib
import html
import json
import re
import urllib.request

LINES = 12  # noutăți scrise într-un email; restul se văd în portal
# etapele și programările pe tip de business: perechea lui VERTICALS din Allboard.html (cloud_smoke le compară)
PHASES = {"creativ": ("Pre-producție", "Filmare", "Montaj", "Revizii", "Livrat"),
          "marketing": ("Brief și strategie", "Concept", "Producție", "Revizii", "Livrat"),
          "arhitectura": ("Temă și releveu", "Concept", "Avize și autorizare", "Proiect tehnic", "Predat"),
          "evenimente": ("Planificare", "Pregătire", "Eveniment", "Închidere", "Finalizat")}
PHASE_IDS = ("preproductie", "filmare", "montaj", "revizii", "livrat")
TYPES = {"creativ": {"filmare": "Filmare", "intalnire": "Întâlnire", "livrare": "Livrare"},
         "marketing": {"filmare": "Sesiune de conținut", "intalnire": "Întâlnire", "livrare": "Publicare"},
         "arhitectura": {"filmare": "Vizită pe teren", "intalnire": "Întâlnire", "livrare": "Predare"},
         "evenimente": {"filmare": "Eveniment", "intalnire": "Întâlnire", "livrare": "Transport", "montaj": "Montaj și demontaj"}}
MONTHS = ("ianuarie", "februarie", "martie", "aprilie", "mai", "iunie", "iulie", "august", "septembrie", "octombrie", "noiembrie", "decembrie")
DAYS = ("luni", "marți", "miercuri", "joi", "vineri", "sâmbătă", "duminică")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+'-]{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,24}")  # o singură adresă, fără virgule


class MailError(Exception):
    def __init__(self, msg, quota=False):
        super().__init__(msg)
        self.quota = quota


def _line(v, n=200):
    return re.sub(r"[\x00-\x1f\x7f  ]+", " ", str(v or "")).strip()[:n]


def _date(v, day=False):
    try:
        d = dt.date.fromisoformat(v)
    except (TypeError, ValueError):
        return ""
    return f"{DAYS[d.weekday()]}, {d.day} {MONTHS[d.month - 1]}" if day else f"{d.day} {MONTHS[d.month - 1]} {d.year}"


def describe(n, vertical, studio):
    """Textul unei noutăți, ca în portal (clNews din Allboard.html)."""
    vertical = vertical if vertical in PHASES else "creativ"
    k, v, t = n.get("k"), n.get("v"), _line(n.get("t"))
    if k == "phase":
        if v == "livrat":
            return "Proiectul e predat" if vertical == "arhitectura" else "Proiectul e livrat"
        return f"A trecut în etapa {PHASES[vertical][PHASE_IDS.index(v)]}" if v in PHASE_IDS else ""
    if k in ("ev", "evok", "evmove", "evdel"):
        kind = n.get("type")
        masc = kind == "livrare" and vertical == "evenimente" or kind == "filmare" and vertical == "evenimente" or kind == "montaj"
        word = {"ev": "în calendar", "evok": "confirmat", "evmove": "mutat", "evdel": "anulat"}[k] + ("" if masc or k == "ev" else "ă")
        return f"{TYPES[vertical].get(kind, 'Programare')} {word}: {_date(v, True)}" + (f", {n['start']}" if n.get("start") else "")
    return {"new": "Proiect nou în portal", "due": f"Termenul e acum {_date(v)}", "dueok": f"Termenul cerut de tine e confirmat: {_date(v)}",
            "dueno": f"Termenul de {_date(v)} nu se poate. Vezi mesajele din portal.", "deliv": f"Gata: {t}",
            "qty": f"{t}: {v} din {n.get('n')} gata", "mat": f"Material nou de văzut: {t}",
            "reply": f"Răspuns de la {studio}: „{t}{'…' if len(t) >= 140 else ''}”"}.get(k, "")


def unseen(view, upto):
    """Noutățile de după ultimul email pe care clientul nu le-a văzut deja în portal."""
    return [n for n in view["feed"] if n.get("at", "") > upto and n.get("at", "") > (view.get("seenAt") or "")]


def compose(view, news, portal_url, off_url):
    """Subiectul, textul și HTML-ul. Întoarce None dacă nu e nimic de spus."""
    studio = _line(view["studio"].get("nume"), 80) or "Echipa ta"
    names = {x["id"]: _line(x.get("name") or x.get("code"), 120) for x in view["projects"] + view["retainers"]}
    items = [(names.get(n.get("ref"), ""), describe(n, view.get("vertical"), studio)) for n in news]
    items = [x for x in items if x[1]]
    if not items:
        return None
    refs = list(dict.fromkeys(p for p, _ in items))
    if len(items) == 1:
        subject = (f"{items[0][0]}: " if items[0][0] else "") + items[0][1]
    elif len(refs) == 1 and refs[0]:
        subject = f"{refs[0]}: {len(items)} noutăți"
    else:
        subject = f"{len(items)} noutăți de la {studio}"
    first = re.sub(r"^(Dr\.|Ing\.)\s*", "", _line(view["me"].get("name"), 60)).split(" ")[0]
    hello = f"Bună{', ' + first if first else ''}!"
    shown, more = items[-LINES:], len(items) - LINES
    groups = {}
    for p, t in shown:
        groups.setdefault(p, []).append(t)
    e = lambda v: html.escape(v, quote=True)
    foot = f"Primești acest email pentru că {studio} ți-a dat acces la portalul proiectelor tale."
    text = [hello, "", f"Ce e nou de la {studio}:", ""]
    body = ""
    for p, ts in groups.items():
        text += ([p] if p else []) + [f"- {t}" for t in ts] + [""]
        body += (f'<p style="margin:18px 0 4px;font-weight:700">{e(p)}</p>' if p else "") + \
            '<ul style="margin:6px 0 0;padding-left:20px">' + "".join(f'<li style="margin:4px 0">{e(t)}</li>' for t in ts) + "</ul>"
    if more > 0:
        rest = "Încă o noutate e în portal." if more == 1 else f"Încă {more}{' de' if more % 100 == 0 or more % 100 > 19 else ''} noutăți sunt în portal."
        text += [rest, ""]
        body += f'<p style="margin:14px 0 0;color:#5b6478">{rest}</p>'
    text += [f"Vezi în portal: {portal_url}", "", "--", foot, f"Nu mai vrei emailuri? {off_url}"]
    page = (
        '<!doctype html><html lang="ro"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head>'
        '<body style="margin:0;padding:24px 12px;background:#eef1f8;font:16px/1.5 -apple-system,BlinkMacSystemFont,\'Segoe UI\',Roboto,Arial,sans-serif;color:#101a2e">'
        '<div style="max-width:520px;margin:0 auto;background:#ffffff;border:1px solid #dbe1ee;border-radius:14px;padding:28px 24px">'
        f'<p style="margin:0 0 14px;font-size:14px;color:#5b6478">{e(studio)}</p><p style="margin:0;font-size:20px;font-weight:700">{e(hello)}</p>'
        f'<p style="margin:6px 0 0">Iată ce e nou în proiectele tale.</p>{body}'
        f'<p style="margin:26px 0 0"><a href="{e(portal_url)}" style="display:inline-block;background:#2b59ea;color:#ffffff;text-decoration:none;font-weight:600;padding:12px 20px;border-radius:10px">Vezi în portal</a></p></div>'
        f'<p style="max-width:520px;margin:16px auto 0;font-size:12px;color:#5b6478;text-align:center">{e(foot)}<br><a href="{e(off_url)}" style="color:#5b6478">Nu mai vreau emailuri</a></p></body></html>')
    return {"subject": _line(subject, 180), "text": "\n".join(text), "html": page}


def invite(link, firma, last_day, until=""):
    """Invitația în beta, trimisă din panoul platformei: subiectul și textul, simplu și HTML."""
    e = lambda v: html.escape(v, quote=True)
    firma = _line(firma, 120)
    what = ("Te invităm în beta-ul Allboard" + (f", pentru {firma}" if firma else "") +
            ". Allboard leagă clienții, contractele, proiectele, echipa și facturile firmei într-un singur loc.")
    how = ("Accesul e deja aprobat: îți faci contul din linkul de mai jos și intri direct. E gratuit, fără card" +
           (f", până pe {until}" if until else ", pe toată durata beta-ului") + ".")
    valid = f"Linkul merge o singură dată și e valabil până pe {last_day}."
    foot = "Ai primit acest email pentru că echipa Allboard te-a invitat. Dacă nu îl așteptai, îl poți ignora."
    text = "\n".join(["Bună!", "", what, "", how, "", f"Creează contul: {link}", "", valid, "", "--", foot])
    page = (
        '<!doctype html><html lang="ro"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head>'
        '<body style="margin:0;padding:24px 12px;background:#eef1f8;font:16px/1.5 -apple-system,BlinkMacSystemFont,\'Segoe UI\',Roboto,Arial,sans-serif;color:#101a2e">'
        '<div style="max-width:520px;margin:0 auto;background:#ffffff;border:1px solid #dbe1ee;border-radius:14px;padding:28px 24px">'
        '<p style="margin:0 0 14px;font-size:14px;color:#5b6478">Allboard</p><p style="margin:0;font-size:20px;font-weight:700">Ai o invitație în beta</p>'
        f'<p style="margin:12px 0 0">{e(what)}</p><p style="margin:12px 0 0">{e(how)}</p>'
        f'<p style="margin:24px 0 0"><a href="{e(link)}" style="display:inline-block;background:#2b59ea;color:#ffffff;text-decoration:none;font-weight:600;padding:12px 20px;border-radius:10px">Creează contul</a></p>'
        f'<p style="margin:18px 0 0;font-size:14px;color:#5b6478">{e(valid)}</p></div>'
        f'<p style="max-width:520px;margin:16px auto 0;font-size:12px;color:#5b6478;text-align:center">{e(foot)}</p></body></html>')
    return {"subject": "Invitație în beta Allboard", "text": text, "html": page}


def meta_off(page, link, dest="CRM", where="Setări"):
    """Către firmă (sau Alex, pentru pagina Allboard): Facebook ne-a retras accesul la o pagină, deci lead-urile din reclame nu mai intră."""
    e = lambda v: html.escape(v, quote=True)
    page = _line(page, 120)
    what = f"Facebook a oprit legătura dintre pagina „{page}” și Allboard, deci răspunsurile din formularele reclamelor nu mai intră în {dest}."
    how = f"Se întâmplă, de exemplu, după schimbarea parolei de Facebook. Reconectează pagina din {where}, iar lead-urile venite între timp intră și ele."
    text = "\n".join(["Bună!", "", what, "", how, "", f"Reconectează: {link}"])
    page_html = (
        '<!doctype html><html lang="ro"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head>'
        '<body style="margin:0;padding:24px 12px;background:#eef1f8;font:16px/1.5 -apple-system,BlinkMacSystemFont,\'Segoe UI\',Roboto,Arial,sans-serif;color:#101a2e">'
        '<div style="max-width:520px;margin:0 auto;background:#ffffff;border:1px solid #dbe1ee;border-radius:14px;padding:28px 24px">'
        '<p style="margin:0 0 14px;font-size:14px;color:#5b6478">Allboard</p><p style="margin:0;font-size:20px;font-weight:700">Lead-urile din Facebook s-au oprit</p>'
        f'<p style="margin:12px 0 0">{e(what)}</p><p style="margin:12px 0 0">{e(how)}</p>'
        f'<p style="margin:24px 0 0"><a href="{e(link)}" style="display:inline-block;background:#2b59ea;color:#ffffff;text-decoration:none;font-weight:600;padding:12px 20px;border-radius:10px">Reconectează pagina</a></p></div></body></html>')
    return {"subject": "Lead-urile din Facebook nu mai intră în Allboard", "text": text, "html": page_html}


def sender_name(view):
    """Numele expeditorului: firma, cu „prin Allboard”, ca să fie clar cine trimite."""
    n = re.sub(r"[<>\",;:\\@\[\]()]+", " ", _line(view["studio"].get("nume"), 60))
    return (re.sub(r"\s+", " ", n).strip() + " prin Allboard").strip()


def message_id(*parts):
    """Același email reîncercat are același id, ca scriptul să nu-l trimită de două ori."""
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:40]


def send(url, key, msg, timeout=40):
    """Trimite prin scriptul Google. Orice alt răspuns decât {ok: true} e o eroare."""
    req = urllib.request.Request(url, data=json.dumps(dict(msg, key=key)).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read(20000)
    try:
        j = json.loads(raw)
    except ValueError:
        raise MailError("răspuns neașteptat; verifică implementarea scriptului (acces: Oricine)")
    if not isinstance(j, dict) or j.get("ok") is not True:
        err = _line(j.get("error") if isinstance(j, dict) else "", 120)
        raise MailError(err or "refuzat", quota=err == "quota")
