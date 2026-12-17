"""Panoul platformei (/dashboard, doar în cloud): regulile pentru banii Allboard și emailurile automate.

Fără bază de date și fără server HTTP: cât plătește o firmă, ce cifre apar la Financiar, când pleacă un email automat și ce
scrie în el. Tabelele, trimiterea și ecranele sunt în allboard_cloud.py și dashboard.html. Detalii: docs/versiune-cloud.md.

Sumele sunt numere întregi, în bani sau cenți. `eur` e suma în cenți de euro, la cursul trecut la plată: rapoartele adună doar eur.
"""
import calendar
import csv
import datetime as dt
import html
import io
import re

DAY = 86400
# ---------------------------------------------------------------- pachetele
PLANS = {"start": ("Start", 15), "echipa": ("Echipă", 25), "agentie": ("Agenție", 40)}  # €/lună, fără TVA
PLAN_PEOPLE = {"start": 3, "echipa": 10, "agentie": 25}
EXTRA_PERSON = 2  # €/lună pentru fiecare om peste 25, doar la Agenție
CURRENCIES = ("EUR", "RON", "USD")
METHODS = {"transfer": "Transfer bancar", "card": "Card", "numerar": "Numerar", "stripe": "Stripe"}
EXPENSE_KINDS = {"reclame": "Reclame", "gazduire": "Găzduire", "unelte": "Abonamente și unelte", "servicii": "Contabil, jurist, servicii", "altele": "Altele"}
GRACE = 14  # zile: o firmă care plătește puțin mai târziu nu se numără ca pierdută și apoi câștigată din nou
MONEY_MAX = 10 ** 9  # 10 milioane; peste, e sigur o greșeală de tastare


def price(plan, people=0, custom=-1):
    """Prețul lunar în cenți de euro. `custom` = prețul stabilit de Alex pentru firma asta (-1 = cel din pachet)."""
    if custom >= 0:
        return custom
    base = PLANS.get(plan, ("", 0))[1]
    extra = max(0, people - PLAN_PEOPLE["agentie"]) * EXTRA_PERSON if plan == "agentie" else 0
    return (base + extra) * 100


def people(d, users=1):
    """Câți oameni au cont în Allboard: adminii și colaboratorii cu acces în portal (definiția de pe pagina de prețuri)."""
    team = (d or {}).get("team")
    return users + sum(1 for m in (team if isinstance(team, list) else []) if isinstance(m, dict) and m.get("auth"))


def used(d):
    """Firma a pus ceva în aplicație? (pentru emailul „te ajutăm să pornești”)"""
    return any(isinstance((d or {}).get(k), list) and d[k] for k in ("deals", "projects", "retainers", "events"))


def money(v):
    """„1.250,50”, „1250.5” sau 1250.5 → 125050. None dacă nu e o sumă."""
    s = re.sub(r"[\s ]", "", str(v if v is not None else ""))
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"\d{1,3}(\.\d{3})+", s):
        s = s.replace(".", "")
    if not re.fullmatch(r"\d{1,9}(\.\d{1,2})?", s):
        return None
    whole, _, cents = s.partition(".")
    n = int(whole) * 100 + int((cents + "00")[:2])
    return n if n <= MONEY_MAX else None


def rate(v):
    """Cursul (câți lei sau dolari la un euro) × 10.000. None dacă nu e un curs."""
    s = str(v if v is not None else "").strip().replace(",", ".")
    if not re.fullmatch(r"\d{1,3}(\.\d{1,4})?", s):
        return None
    n = round(float(s) * 10000)
    return n if n > 0 else None


def to_eur(amount, currency, rate4):
    return amount if currency == "EUR" else (amount * 10000 + rate4 // 2) // rate4


# ---------------------------------------------------------------- zile și luni
def day(v):
    return dt.date.fromisoformat(v)


def add_months(d, n):
    y, m = divmod(d.year * 12 + d.month - 1 + n, 12)
    return dt.date(y, m + 1, min(d.day, calendar.monthrange(y, m + 1)[1]))


def month_end(d):
    return add_months(d.replace(day=1), 1) - dt.timedelta(days=1)


def months_in(a, b):
    """Câte luni acoperă o plată de la a până la b inclusiv (minimum una)."""
    return max(1, round(((day(b) - day(a)).days + 1) / 30.44))


def spread(expenses, upto):
    """Cheltuielile desfăcute pe zile: cele lunare apar o dată pe lună, până azi sau până când au fost oprite."""
    for x in expenses:
        first = day(x["day"])
        if not x["monthly"]:
            if first <= upto:
                yield first, x
            continue
        last, k = min(upto, day(x["stop"])) if x["stop"] else upto, 0
        while k < 600 and add_months(first, k) <= last:
            yield add_months(first, k), x
            k += 1


# ---------------------------------------------------------------- cifrele de la Financiar
def finance(accounts, payments, expenses, leads, today):
    """Tot ce arată ecranul Financiar.
    accounts: [{id, name, plan, state, status, until, people, custom}]; payments, expenses: rândurile din bază;
    leads: zilele în care au venit lead-urile Allboard."""
    ok = [p for p in payments if p["status"] == "platit" and p["eur"] > 0]  # anulate, restituite și gratuite: nu sunt venit
    cost = list(spread(expenses, today))
    cover = [(p["tenant"], day(p["from"]), day(p["to"]), p["eur"] / months_in(p["from"], p["to"])) for p in ok if p["from"] and p["to"]]

    def paying(d):
        return {t for t, a, b, _ in cover if a <= d <= b + dt.timedelta(days=GRACE)}
    months, first = [], add_months(today.replace(day=1), -11)
    for k in range(12):
        a = add_months(first, k)
        b = min(month_end(a), today)
        was, now, inm = paying(a - dt.timedelta(days=1)), paying(b), lambda d, a=a, b=b: a <= d <= b
        got, spent = sum(p["eur"] for p in ok if inm(day(p["day"]))), sum(x["eur"] for d, x in cost if inm(d))
        n, ads = sum(1 for d in leads if inm(d)), sum(x["eur"] for d, x in cost if inm(d) and x["kind"] == "reclame")
        months.append({"month": a.isoformat()[:7], "in": got, "out": spent, "new": len(now - was), "lost": len(was - now), "paying": len(now),
                       "leads": n, "perLead": ads // n if ads and n else None})

    cents = lambda a: price(a["plan"], a["people"], a["custom"])
    last = {}
    for p in sorted(ok, key=lambda p: p["to"]):
        last[p["tenant"]] = p
    cycle = lambda a: 12 if a["id"] in last and months_in(last[a["id"]]["from"], last[a["id"]]["to"]) >= 11 else 1
    active = [a for a in accounts if a["state"] == "platit"]
    late = [{"id": a["id"], "name": a["name"], "until": a["until"], "days": (today - day(a["until"])).days, "eur": cents(a) * cycle(a)}
            for a in accounts if a["state"] == "expirat" and a["status"] == "platit" and a["until"]]
    horizon, due = add_months(today, 3), {}
    for a in active:
        d, n, k = day(a["until"]) + dt.timedelta(days=1), cycle(a), 0
        while add_months(d, k) < horizon and k < 12:
            x = due.setdefault(add_months(d, k).isoformat()[:7], {"eur": 0, "firms": set()})
            x["eur"] += cents(a) * n
            x["firms"].add(a["id"])
            k += n
    beta = [a for a in accounts if a["state"] == "beta" and cents(a)]
    since = today - dt.timedelta(days=89)
    ads = sum(x["eur"] for d, x in cost if d >= since and x["kind"] == "reclame")
    n_leads = sum(1 for d in leads if since <= d <= today)
    start = {}
    for t, a, _, _ in cover:
        start[t] = min(a, start.get(t, a))
    n_new = sum(1 for d in start.values() if since <= d <= today)
    plans = {}
    for a in active:
        x = plans.setdefault(a["plan"], {"n": 0, "eur": 0})
        x["n"] += 1
        x["eur"] += cents(a)
    return {"mrr": sum(map(cents, active)), "active": len(active), "plans": plans, "months": months,
            "late": sorted(late, key=lambda x: x["until"]), "due": [{"month": m, "eur": x["eur"], "firms": len(x["firms"])} for m, x in sorted(due.items())],
            "beta": {"n": len(beta), "eur": sum(map(cents, beta))}, "everPaid": len(start), "ever": sum(1 for a in accounts if a["state"] != "asteapta"),
            "ads": {"eur": ads, "leads": n_leads, "new": n_new, "perLead": ads // n_leads if ads and n_leads else None, "perNew": ads // n_new if ads and n_new else None}}


def csv_cell(v):
    """Numele firmei îl scrie firma: un text care începe cu = + - @ ar rula ca formulă în Excel."""
    s = str(v if v is not None else "")
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s


def payments_csv(payments):
    """Lista de plăți pentru contabil: cu „;” și BOM, ca Excel în română s-o deschidă corect."""
    f, dec = io.StringIO(), lambda n: f"{n // 100},{n % 100:02d}"
    w = csv.writer(f, delimiter=";", lineterminator="\r\n")
    w.writerow(["Data", "Firma", "Pachet", "De la", "Până la", "Suma", "Moneda", "Echivalent EUR", "Metoda", "Factura", "Stare", "Notă"])
    for p in payments:
        w.writerow([p["day"], csv_cell(p["name"]), PLANS.get(p["plan"], (p["plan"], 0))[0], p["from"], p["to"], dec(p["amount"]), p["currency"], dec(p["eur"]),
                    METHODS.get(p["method"], p["method"]), csv_cell(p["invoice"]), {"platit": "Plătită", "anulat": "Anulată", "restituit": "Restituită"}.get(p["status"], p["status"]), csv_cell(p["note"])])
    return "﻿" + f.getvalue()


# ================================================================ emailurile automate
# Cheile, în ordinea în care pleacă atunci când limita zilei e aproape. `text` gol = emailul către Alex, scris de server.
# `vars` = ce se poate scrie între acolade; linkul e mereu butonul de sub text.
FOR_LEAD, FOR_FIRM, FOR_ME = "lead", "firma", "eu"
_FIRM = ("firma", "pachet")
MAILS = {
    "cont_activ": {"who": FOR_FIRM, "name": "Cont activat", "when": "când îi dai acces", "vars": _FIRM, "button": "Intră în Allboard",
                   "subject": "Contul tău Allboard e activ",
                   "text": "Accesul firmei {firma} e pornit. Intră cu emailul și parola alese la înscriere.\n\n"
                           "Începe cu un client și un proiect adevărat: așa vezi cel mai repede cum se leagă oferta, contractul, programările și factura.\n\n"
                           "Dacă te încurcă ceva, răspunde la acest email."},
    "expira_1": {"who": FOR_FIRM, "name": "Accesul expiră mâine", "when": "cu o zi înainte", "vars": _FIRM + ("data",), "button": "Deschide Allboard",
                 "subject": "Accesul la Allboard se încheie pe {data}",
                 "text": "Accesul firmei {firma} e valabil până pe {data}. Ca să lucrați mai departe fără întrerupere, răspunde la acest email.\n\n"
                         "Dacă accesul se oprește, datele rămân păstrate și le găsești la loc când revii."},
    "expirat": {"who": FOR_FIRM, "name": "Accesul a expirat", "when": "în ziua următoare", "vars": _FIRM + ("data",), "button": "Vezi contul",
                "subject": "Accesul la Allboard s-a încheiat",
                "text": "Accesul firmei {firma} s-a încheiat pe {data}. Datele rămân păstrate exact cum le-ai lăsat.\n\n"
                        "Dacă vrei să continui, răspunde la acest email și îl pornim la loc."},
    "lead_multumim": {"who": FOR_LEAD, "name": "Mulțumire", "when": "imediat ce completează formularul", "vars": (), "button": "Creează contul",
                      "subject": "Ți-am primit mesajul despre Allboard",
                      "text": "Mulțumim că ne-ai scris. Ți-am primit răspunsurile și te contactăm în curând.\n\n"
                              "Dacă vrei, îți poți face contul de pe acum. Îl activăm după o discuție scurtă, iar în beta Allboard e gratuit.\n\n"
                              "Ai o întrebare? Răspunde la acest email."},
    "cont_primit": {"who": FOR_FIRM, "name": "Cerere primită", "when": "la înscriere, dacă nu are invitație", "vars": _FIRM, "button": "Vezi contul",
                    "subject": "Am primit cererea ta pentru Allboard",
                    "text": "Contul firmei {firma} e creat, cu pachetul {pachet}. Te contactăm ca să stabilim o discuție scurtă, apoi activăm accesul.\n\n"
                            "Dacă vrei să ne spui ceva până atunci, răspunde la acest email."},
    "eu_lead": {"who": FOR_ME, "name": "Lead nou", "when": "la fiecare lead", "vars": (), "button": "Deschide lead-urile", "subject": "", "text": ""},
    "eu_cont": {"who": FOR_ME, "name": "Firmă nouă", "when": "la fiecare înscriere", "vars": (), "button": "Deschide conturile", "subject": "", "text": ""},
    "expira_7": {"who": FOR_FIRM, "name": "Accesul expiră în 7 zile", "when": "cu 7 zile înainte", "vars": _FIRM + ("data",), "button": "Deschide Allboard",
                 "subject": "Accesul la Allboard e valabil până pe {data}",
                 "text": "Accesul firmei {firma}, pachetul {pachet}, e valabil până pe {data}.\n\n"
                         "Ca să continui fără întrerupere, răspunde la acest email și îți spunem pașii."},
    "cont_nefolosit": {"who": FOR_FIRM, "name": "Nu a început", "when": "la 3 zile după activare, dacă n-a pus nimic în aplicație", "vars": _FIRM, "button": "Intră în Allboard",
                       "subject": "Te ajutăm să pornești cu Allboard?",
                       "text": "Contul firmei {firma} e activ de câteva zile, dar încă nu are niciun client, proiect sau programare.\n\n"
                               "Dacă nu știi de unde să începi, răspunde la acest email și îl pornim împreună. De obicei ajung 15 minute."},
    "lead_3": {"who": FOR_LEAD, "name": "Reamintire", "when": "după 3 zile, dacă nu și-a făcut cont", "vars": (), "button": "Creează contul",
               "subject": "Mai ești interesat de Allboard?",
               "text": "Acum câteva zile ne-ai cerut detalii despre Allboard, locul în care ții clienții, contractele, proiectele, echipa și facturile firmei.\n\n"
                       "Cel mai ușor îți dai seama dacă vi se potrivește încercându-l cu un proiect adevărat. În beta e gratuit și nu cerem card."},
    "lead_7": {"who": FOR_LEAD, "name": "Ultimul mesaj", "when": "după 7 zile, dacă nu și-a făcut cont", "vars": (), "button": "Creează contul",
               "subject": "Ultimul mesaj despre Allboard",
               "text": "Nu vrem să te deranjăm, așa că acesta e ultimul nostru mesaj.\n\n"
                       "Dacă vrei să vezi Allboard mai târziu, linkul de mai jos rămâne valabil. Iar dacă ai o întrebare, răspunde la acest email."},
}
ORDER = {k: i for i, k in enumerate(MAILS)}
LATE = 2 * DAY  # un email care nu a putut pleca în două zile nu mai pleacă: ar fi ciudat
SUBJECT_MAX, TEXT_MAX = 150, 3000


def lead_mails(x, now):
    """Ce emailuri i se cuvin acum unui lead: [(regula, cheia, momentul care le-a pornit)]. Ce a plecat deja știe baza."""
    out = []
    if 0 <= now - x["got"] < LATE:
        out.append(("eu_lead", f"{x['id']}:{x['last']}", x["got"]))
    if x["email"] and not x["off"] and x["state"] not in ("cont", "pierdut"):
        for rule, wait in (("lead_multumim", 0), ("lead_3", 3 * DAY), ("lead_7", 7 * DAY)):
            if 0 <= now - x["at"] - wait < LATE:
                out.append((rule, x["id"], x["at"]))
    return out


def firm_mails(a, now, today, day_ts, is_used):
    """La fel, pentru o firmă. day_ts(zi) = ultima secundă a zilei, ora României; is_used() se cheamă doar dacă e nevoie."""
    out, fresh = [], lambda t: t and 0 <= now - t < LATE
    if fresh(a["created"]):
        out.append(("eu_cont", a["id"], a["created"]))
        if a["state"] == "asteapta":
            out.append(("cont_primit", a["id"], a["created"]))
    if a["ok"] and a["activated"]:
        if fresh(a["activated"]) and a["activated"] > a["created"]:  # firma invitată intră direct la înscriere, nu are ce afla
            out.append(("cont_activ", f"{a['id']}:{a['activated']}", a["activated"]))
        if fresh(a["activated"] + 3 * DAY) and not is_used():
            out.append(("cont_nefolosit", f"{a['id']}:{a['activated']}", a["activated"]))
    if a["until"]:
        left = (day(a["until"]) - today).days
        rule, off = (("expira_7", -7) if a["ok"] and 2 <= left <= 7 else ("expira_1", -1) if a["ok"] and 0 <= left <= 1 else
                     ("expirat", 1) if a["state"] == "expirat" and -3 <= left <= -1 else ("", 0))
        if rule:
            out.append((rule, f"{a['id']}:{a['until']}", day_ts(day(a["until"]) + dt.timedelta(days=off))))
    return out


def check_text(key, subject, text):
    """Ce e greșit la un text scris de Alex, sau ""."""
    if not subject or not text:
        return "Scrie subiectul și textul."
    if len(subject) > SUBJECT_MAX or len(text) > TEXT_MAX:
        return f"Subiectul are cel mult {SUBJECT_MAX} de caractere, iar textul {TEXT_MAX}."
    ok = MAILS[key]["vars"]
    bad = [v for v in re.findall(r"\{([^{}]*)\}", subject + text) if v not in ok]
    if bad:
        return f"Nu știu ce să pun în loc de {{{bad[0][:40]}}}. " + (f"Merg: {', '.join('{' + v + '}' for v in ok)}." if ok else "Emailul acesta nu are cuvinte de completat.")
    return ""


def fill(text, values):
    return re.sub(r"\{(\w+)\}", lambda m: str(values.get(m.group(1), m.group(0))), text)


def _line(v, n=200):
    return re.sub(r"[\x00-\x1f\x7f  ]+", " ", str(v or "")).strip()[:n]


def ro_date(v):
    return ".".join(reversed(v.split("-"))) if v else ""


def first_name(name):
    w = re.sub(r"^(Dr\.|Ing\.)\s*", "", _line(name, 60)).split(" ")[0]
    return w if re.fullmatch(r"[^\W\d_][\w'’-]{1,30}", w) else ""


def build(hello, subject, text, button, link, foot, off_url="", policy=""):
    """Emailul gata de trimis: subiect, text simplu și HTML. Textele vin de la oameni, deci totul trece prin escape."""
    e = lambda v: html.escape(v, quote=True)
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    plain = [hello, ""] + [x for p in paras for x in (p, "")] + [f"{button}: {link}", "", "--", foot]
    tail = e(foot)
    if off_url:
        plain.append(f"Nu mai vrei emailuri? {off_url}")
        tail += f'<br><a href="{e(off_url)}" style="color:#5b6478">Nu mai vreau emailuri</a>'
    if policy:
        plain.append(f"Cum folosim datele: {policy}")
        tail += f'{" · " if off_url else "<br>"}<a href="{e(policy)}" style="color:#5b6478">Cum folosim datele</a>'
    body = "".join(f'<p style="margin:12px 0 0">{e(p).replace(chr(10), "<br>")}</p>' for p in paras)
    page = (
        '<!doctype html><html lang="ro"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head>'
        '<body style="margin:0;padding:24px 12px;background:#eef1f8;font:16px/1.5 -apple-system,BlinkMacSystemFont,\'Segoe UI\',Roboto,Arial,sans-serif;color:#101a2e">'
        '<div style="max-width:520px;margin:0 auto;background:#ffffff;border:1px solid #dbe1ee;border-radius:14px;padding:28px 24px">'
        f'<p style="margin:0 0 14px;font-size:14px;color:#5b6478">Allboard</p><p style="margin:0;font-size:20px;font-weight:700">{e(hello)}</p>{body}'
        f'<p style="margin:24px 0 0"><a href="{e(link)}" style="display:inline-block;background:#2b59ea;color:#ffffff;text-decoration:none;font-weight:600;padding:12px 20px;border-radius:10px">{e(button)}</a></p></div>'
        f'<p style="max-width:520px;margin:16px auto 0;font-size:12px;color:#5b6478;text-align:center">{tail}</p></body></html>')
    return {"subject": _line(subject, 180), "text": "\n".join(plain), "html": page}


FOOT = {FOR_LEAD: "Ai primit acest email pentru că ai completat un formular Allboard pe Facebook sau Instagram.",
        FOR_FIRM: "Ai primit acest email pentru că firma ta are cont în Allboard.", FOR_ME: "Trimis automat din dashboard-ul Allboard."}


def compose(key, subject, text, name, values, link, off_url="", policy=""):
    """Un email către un lead sau o firmă, din textul regulii."""
    who, f = MAILS[key]["who"], first_name(name)
    vals = {k: _line(v, 120) for k, v in values.items()}
    return build(f"Bună{', ' + f if f else ''}!", fill(subject, vals), fill(text, vals), MAILS[key]["button"], link, FOOT[who], off_url, policy)


def notice(key, items, link):
    """Emailul către Alex: toate lead-urile sau firmele noi de la ultimul, unul singur. items = [(titlu, [rânduri])]."""
    n, one = len(items), key == "eu_lead"
    what = ("Lead nou" if one else "Firmă nouă") if n == 1 else (f"{n} lead-uri noi" if one else f"{n} firme noi")
    text = "\n\n".join("\n".join([_line(t, 120)] + [_line(r, 300) for r in rows if r]) for t, rows in items[:20])
    if n > 20:
        text += f"\n\nÎncă {n - 20} sunt în dashboard."
    return build("Bună!", f"{what}: {items[0][0]}" if n == 1 else what, text, MAILS[key]["button"], link, FOOT[FOR_ME])
