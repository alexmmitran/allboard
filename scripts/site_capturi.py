#!/usr/bin/env python3
"""Reface capturile din aplicație folosite pe site (site/assets/img/app/), doar cu firme inventate.

    python3 mvp/build_mvp.py && python3 scripts/site_capturi.py

Rulează-l când se schimbă aspectul aplicației. Capturile sunt în git, deci build-ul site-ului nu are nevoie de Playwright.
- din demo-ul MVP (Lumen Studio, Pulse Events): ecranele aplicației și portalul echipei;
- dintr-un server cloud de test, într-un folder temporar: portalul clienților, marketing și arhitectură.
La final scrie înălțimea capturilor lungi; dacă s-a schimbat, actualizează `height` în site/src/.
"""
import os
import sys
import tempfile

sys.dont_write_bytecode = True
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tests"))
import cloud_smoke as t  # noqa: E402  (pornirea serverului de test)
from playwright.sync_api import sync_playwright  # noqa: E402

O = os.path.join(ROOT, "site", "assets", "img", "app", "")
DEMO = "file://" + os.path.join(ROOT, "dist", "allboard-mvp-preview.html")
JPG = dict(type="jpeg", quality=80)
FARA = "#saveBox,.toast,#toasts{visibility:hidden!important}.demo-intro{display:none!important}"

PLAN='''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 360" style="width:100vw;height:100vh;background:#f4f1ea"><g fill="none" stroke="#1b2233" stroke-width="7"><path d="M90 50H550V310H90Z"/><path d="M300 50V150M300 200V310M90 190H210M250 190H300M300 170H400M450 170H550" /></g><g fill="none" stroke="#1b2233" stroke-width="1.6"><path d="M210 190A40 40 0 0 1 250 230V190M400 170A50 50 0 0 1 450 120V170"/><path d="M120 80h70v45h-70zM205 85h24v34h-24M340 215h90v50h-90zM352 200h20v12h-20zM398 200h20v12h-20zM352 268h20v12h-20zM398 268h20v12h-20zM470 70h60v60h-60zM110 225h55v65h-55zM185 250h40v40h-40z"/><path d="M90 30H550M90 24v12M550 24v12M570 50V310M564 50h12M564 310h12" stroke="#c2481c"/></g><g font-family="Helvetica" font-size="14" fill="#1b2233"><text x="215" y="150">Living</text><text x="470" y="290">Dining</text><text x="345" y="90">Dormitor</text><text x="235" y="300">Baie</text><g fill="#c2481c" font-size="12"><text x="300" y="22">11,50 m</text><text x="580" y="185">6,50 m</text></g></g></svg>'''
REEL='''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 360" style="width:100vw;height:100vh;background:#14100d"><defs><linearGradient id="g" x2="0" y2="1"><stop stop-color="#e8a064"/><stop offset="1" stop-color="#5a2a17"/></linearGradient></defs><rect width="640" height="360" fill="url(#g)"/><circle cx="500" cy="80" r="70" fill="#ffd9a3" opacity=".55"/><path d="M0 255H640V360H0Z" fill="#33170c"/><path d="M215 150h170q0 110-85 110t-85-110z" fill="#fff6ea"/><path d="M382 170q55-5 45 35t-65 25" fill="none" stroke="#fff6ea" stroke-width="15"/><ellipse cx="300" cy="150" rx="85" ry="17" fill="#6b3a1e"/><ellipse cx="300" cy="268" rx="120" ry="13" fill="#f2dfc8"/><g fill="none" stroke="#fff" stroke-width="5" stroke-linecap="round" opacity=".6"><path d="M270 118q-14-20 0-38t0-36M310 118q-14-20 0-38t0-36"/></g><rect x="24" y="334" width="592" height="6" rx="3" fill="#fff" opacity=".35"/><rect x="24" y="334" width="190" height="6" rx="3" fill="#fff"/><circle cx="214" cy="337" r="9" fill="#fff"/></svg>'''
COM="""const t=today();D.locations=['Cluj-Napoca'];
 const dl=(id,company,contact,email,service)=>D.deals.push({id,company,contact,email,phone:'0700000000',city:'Cluj-Napoca',value:9000,service,deliverables:[],deadline:'',source:'',notes:'',stage:'castigat',stageAt:t,timeline:[]});
 const ev=(id,type,n,start,end,projectId)=>D.events.push({id,title:'x',type,date:addDays(t,n),start,end,people:[D.me],loc:'Cluj-Napoca',projectId,dealId:'d1',notes:''});
 const pr=(id,name,n,del,phase)=>{const p=createProject({name,client:deal('d1').company,dealId:'d1',due:addDays(t,n),team:[D.me],budget:5000,deliverables:del.map(([t,d])=>({t,d,editor:'',vtype:''}))});p.id=id;p.phase=phase;return p};"""
FIRMS=[dict(key='mk',vt='marketing',firma='Agenția Mozaic',nume='Mara Pop',client='Ioana Rus',mail='ioana@cafeabuna.demo',svg=REEL,seed="""()=>{%s
 dl('d1','Cafea Bună','Ioana Rus','ioana@cafeabuna.demo','Campanie');
 pr('p1','Campanie de primăvară',18,[['Concept și mesaj',true],['3 reels pentru Instagram',true],['Vizualuri pentru reclame',false],['Raport de campanie',false]],'revizii');
 const r=createRetainer(null,{id:'r1',dealId:'d1',client:'Cafea Bună',name:'Social media, lunar',fee:4500,start:t.slice(0,8)+'01',months:12,items:parseItems(['8 × Reels','12 × Postări','1 × Raport lunar'])});
 const c=r.cycles[curMonth()];c.items[0].done=5;c.items[1].done=7;
 [['Librăria Filă','Conținut video, lunar',3800,['4 × Reels','8 × Postări'],[4,5]],['Clinica Aurora','Social media și reclame',6200,['6 × Reels','10 × Postări','4 × Reclame'],[2,6,3]],['Pensiunea Lunca','Fotografii și postări',2900,['12 × Postări','1 × Ședință foto'],[12,1]]].forEach(([c,n,f,i,dn],k)=>{const q=createRetainer(null,{id:'q'+k,client:c,name:n,fee:f,start:t.slice(0,8)+'01',months:12,items:parseItems(i)});q.cycles[curMonth()].items.forEach((x,j)=>x.done=dn[j])});
 ev('e1','intalnire',2,'11:00','12:00','p1');save();render()}"""%COM,mats=[('p1','Reel 1, lansare','1AbCdEfGhIjKlMnOp')],fb='Îmi place ritmul. Logoul poate să apară puțin mai devreme?',at='0:12',v='modif'),
 dict(key='ar',vt='arhitectura',firma='Atelier Contur',nume='Andrei Pop',client='Radu Ene',mail='radu@casapelinului.demo',svg=PLAN,seed="""()=>{%s
 dl('d1','Casa din Livadă','Radu Ene','radu@casapelinului.demo','Casă unifamilială');
 pr('p1','Casă unifamilială, parter',40,[['Releveu și temă de proiectare',true],['Planuri parter',true],['Randări exterioare',false],['Documentație pentru autorizație',false]],'montaj');
 ev('e1','filmare',3,'10:00','11:30','p1');save();render()}"""%COM,mats=[('p1','Plan parter, varianta 2','1AbCdEfGhIjKlMnOq')],fb='E bună varianta asta. Mergem mai departe cu ea.',at='',v='ok')]


def demo(b):
    def desk(setup, views):
        g = b.new_page(viewport={"width": 1280, "height": 800}, device_scale_factor=1.5)
        g.goto(DEMO)
        g.wait_for_timeout(1000)
        g.add_style_tag(content=FARA)
        if setup:
            g.evaluate(setup)
            g.wait_for_timeout(400)
        for n, js in views.items():
            g.evaluate(js)
            g.wait_for_timeout(600)
            g.screenshot(path=O + n + ".jpg", **JPG)
        g.close()
    desk(None, {"azi": "go('azi')", "clienti": "go('crm')", "email": "go('email')", "proiecte": "go('proiecte')",
                "calendar": "go('calendar')", "echipa": "go('echipa')", "financiar": "go('financiar')",
                "contracte": "A['demo-go']({step:'contract'})"})
    desk("A['demo-go']({step:'pulse'})", {"evenimente-azi": "go('azi')"})
    g = b.new_page(viewport={"width": 390, "height": 960}, device_scale_factor=2)
    g.goto(DEMO)
    g.wait_for_timeout(1000)
    g.evaluate("A['demo-portal']({id:'radu'})")
    g.wait_for_timeout(400)
    for n, tab in (("program", "program"), ("livrabile", "montaj"), ("decont", "bani")):
        g.evaluate("t=>{PT.tab=t;portalRender();scrollTo(0,0)}", tab)
        g.wait_for_timeout(300)
        top = g.evaluate("Math.max(0,Math.round(document.querySelector('.pt-h').getBoundingClientRect().top)-16)")
        g.screenshot(path=f"{O}portal-{n}.jpg", clip={"x": 0, "y": top, "width": 390, "height": 800}, **JPG)
    g.close()


def cloud(b, F):
    with tempfile.TemporaryDirectory() as d:
        srv = t.start(os.path.join(d, "x.db"))
        try:
            login = {"email": "a@b.ro", "parola": "parola-lunga-portal"}
            t.Client().req("/api/configurare", "POST", {"firma": F["firma"], "slug": "firma", "nume": F["nume"], **login})

            def page(**k):
                p = b.new_context(**k).new_page()
                p.route("https://drive.google.com/**", lambda r: r.fulfill(
                    status=200, content_type="text/html; charset=utf-8",
                    body="<body style='margin:0;overflow:hidden'>" + F["svg"]))
                return p
            pg = page(viewport={"width": 1280, "height": 800}, device_scale_factor=1.5)
            saved = lambda: pg.wait_for_function("FS.status==='saved'")  # noqa: E731
            pg.goto(t.BASE + "/intra")
            pg.fill("#e", login["email"])
            pg.fill("#p", login["parola"])
            pg.click("#b")
            pg.click("[data-a=server-fresh]")
            pg.wait_for_selector("#app:not([hidden])")
            pg.evaluate("v=>{setVertical(v);save();render()}", F["vt"])
            saved()
            pg.evaluate(F["seed"])
            saved()
            pg.evaluate("A.deal({id:'d1'})")
            pg.click("#drawer [data-a=cl-access]")
            pg.wait_for_selector("#cl-login")
            pg.fill("#cl-pass", "parola-client")
            pg.click("[data-a=cl-acc-save]")
            pg.wait_for_selector("#cl-msg")
            pg.evaluate("closeModal()")
            saved()
            for pid, n, i in F["mats"]:
                pg.evaluate("id=>A.project({id})", pid)
                pg.fill("#cl-mat-t", n)
                pg.fill("#cl-mat-u", f"https://drive.google.com/file/d/{i}/view")
                pg.click("[data-a=cl-mat-add]")
                saved()
            if F["key"] == "mk":
                pg.evaluate("UI.drawer=null;renderDrawer();UI.projTab='abonamente';go('proiecte')")
                pg.add_style_tag(content=FARA)
                pg.wait_for_timeout(500)
                pg.screenshot(path=O + "marketing-abonamente.jpg", **JPG)
            cl = page(viewport={"width": 390, "height": 800}, device_scale_factor=2)
            cl.goto(t.BASE + "/f/firma/client")
            cl.wait_for_selector("#cl-user")
            cl.fill("#cl-user", F["mail"])
            cl.fill("#cl-pw", "parola-client")
            cl.click("#cl-go")
            cl.wait_for_selector("#cl-tabs")
            cl.wait_for_timeout(400)
            if F["key"] == "mk":
                cl.screenshot(path=O + "client-proiecte.jpg", full_page=True, **JPG)
            cl.click("#cl-tabs [data-tab=materiale]")
            cl.click("[data-a=cl-prev]")
            cl.wait_for_selector("iframe.clp-fr")
            cl.wait_for_timeout(500)
            m = cl.evaluate("CL.open")
            cl.fill(f"#cl-fb-{m}", F["fb"])
            if F["at"]:
                cl.fill(f"#cl-at-{m}", F["at"])
            cl.click(f"[data-a=cl-fb][data-v={F['v']}]")
            cl.wait_for_selector(".clp-m.me")
            cl.wait_for_timeout(2500)
            cl.evaluate("document.querySelectorAll('.toast').forEach(x=>x.remove());scrollTo(0,0)")
            if F["key"] == "mk":
                cl.screenshot(path=O + "client-materiale.jpg", full_page=True, **JPG)
                for n in ("client-proiecte", "client-materiale"):
                    h = cl.evaluate("u=>new Promise(k=>{const i=new Image();i.onload=()=>k(i.naturalHeight);i.src=u})",
                                    "data:image/jpeg;base64," + __import__("base64").b64encode(open(O + n + ".jpg", "rb").read()).decode())
                    print(f"{n}.jpg: 780 × {h}")
            else:
                cl.set_viewport_size({"width": 1120, "height": 760})
                cl.wait_for_timeout(400)
                cl.screenshot(path=O + "arhitectura-plan.jpg", **JPG)
        finally:
            srv.terminate()
            srv.wait()


if __name__ == "__main__":
    with sync_playwright() as pw:
        br = pw.chromium.launch()
        demo(br)
        for firma in FIRMS:
            cloud(br, firma)
        br.close()
    print("Capturile sunt în site/assets/img/app/")
