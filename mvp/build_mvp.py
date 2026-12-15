#!/usr/bin/env python3
"""Construiește MVP-ul pentru investitori din app/Allboard.html.

Rulează:  python3 mvp/build_mvp.py
Rezultat: dist/allboard-mvp.html          (pentru publicare ca artifact: fără <html>/<head>)
          dist/allboard-mvp-preview.html  (același lucru, cu schelet, de deschis local în browser)

Scriptul face înlocuiri exacte de text în Allboard.html (funcția rep verifică numărul de apariții).
Dacă modifici în app una dintre liniile căutate aici, actualizează și înlocuirea de aici.
"""
import os
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SP=os.path.join(ROOT,'mvp')+os.sep
OUT=os.path.join(ROOT,'dist')
os.makedirs(OUT,exist_ok=True)
s=open(os.path.join(ROOT,'app','Allboard.html'),encoding='utf-8').read()
def rep(a,b,cnt=1):
    global s
    n=s.count(a)
    assert n==cnt,(a[:80],n)
    s=s.replace(a,b)

# ---- head / skeleton (the artifact host adds the document skeleton) ----
i=s.index('<title>Allboard</title>\n')
s='<title>Allboard MVP</title>\n<meta name="claude:viewport-fit-sides" content="cover">\n'+s[i+len('<title>Allboard</title>\n'):]
rep('</style>\n</head>\n<body>\n','</style>\n')
assert s.rstrip().endswith('</body>\n</html>')
s=s.rstrip()[:-len('</body>\n</html>')]+'\n'

# ---- dark theme also driven by data-theme ----
rep('@media (prefers-color-scheme: dark){:root{\n','@media (prefers-color-scheme: dark){:root:not([data-theme="light"]){\n')
rep('*{box-sizing:border-box}',open(SP+'mvp_dark_block.css',encoding='utf-8').read()+'*{box-sizing:border-box}')
rep('body{background:var(--bg);color:var(--fg);font:15px/1.5 var(--f-body);-webkit-font-smoothing:antialiased;padding:0 16px}',
    'body{background:var(--bg);color:var(--fg);font:15px/1.5 var(--f-body);-webkit-font-smoothing:antialiased;padding-left:max(16px,env(safe-area-inset-left,0px));padding-right:max(16px,env(safe-area-inset-right,0px))}')
rep('.side{position:sticky;top:0;height:100vh;','.side{position:sticky;top:env(safe-area-inset-top,0px);height:100vh;')
rep('@media (prefers-color-scheme: dark){.brand img.nodark{background:#FFFFFF;padding:4px 8px;border-radius:8px;box-sizing:content-box;height:30px}}',
    '@media (prefers-color-scheme: dark){:root:not([data-theme="light"]) .brand img.nodark{background:#FFFFFF;padding:4px 8px;border-radius:8px;box-sizing:content-box;height:30px}}\n:root[data-theme="dark"] .brand img.nodark{background:#FFFFFF;padding:4px 8px;border-radius:8px;box-sizing:content-box;height:30px}')
rep('@media (prefers-color-scheme: dark){:root{--c-plati:#3987e5;--c-chelt:#d95926;--c-ramas:#199e70;--c-abn:#9085e9;--c-proj:#d55181;--c-alt:#008300;--c-inc:#8B93A7}}',
    '@media (prefers-color-scheme: dark){:root:not([data-theme="light"]){--c-plati:#3987e5;--c-chelt:#d95926;--c-ramas:#199e70;--c-abn:#9085e9;--c-proj:#d55181;--c-alt:#008300;--c-inc:#8B93A7}}\n:root[data-theme="dark"]{--c-plati:#3987e5;--c-chelt:#d95926;--c-ramas:#199e70;--c-abn:#9085e9;--c-proj:#d55181;--c-alt:#008300;--c-inc:#8B93A7}')
rep("@media (prefers-color-scheme: dark){html:root{--accent:${t.Dk};--accent-fg:${t.fgD};--accent-soft:${t.softD};--meet:${t.Dk};--meet-soft:${t.softD}}}`}",
    "@media (prefers-color-scheme: dark){html:root:not([data-theme=\"light\"]){--accent:${t.Dk};--accent-fg:${t.fgD};--accent-soft:${t.softD};--meet:${t.Dk};--meet-soft:${t.softD}}}html:root[data-theme=\"dark\"]{--accent:${t.Dk};--accent-fg:${t.fgD};--accent-soft:${t.softD};--meet:${t.Dk};--meet-soft:${t.softD}}`}")
CSS=open(SP+'mvp_demo_block.css',encoding='utf-8').read()+""".cp-slots{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,160px),1fr));gap:8px}
.cp-slot{display:grid;gap:2px;text-align:left;border:1px solid var(--line-strong);background:var(--surface);border-radius:10px;padding:10px 12px;cursor:pointer;color:var(--fg);font:inherit}
.cp-slot b{font:600 14px var(--f-display)}.cp-slot span{font:500 13px var(--f-mono);color:var(--muted)}
.cp-slot:hover{border-color:var(--accent);background:var(--surface-2)}
.cp-fb{display:grid;gap:8px;padding:12px 0;border-top:1px solid var(--line)}.rows>.cp-fb:first-child{border-top:0}
.cp-fb .chip{justify-self:start}
.cp-stars{display:flex;gap:2px}.cp-stars button{border:0;background:none;font-size:24px;line-height:1;cursor:pointer;color:var(--ab-buoy);padding:2px 3px}
.cp-stars button[disabled]{cursor:default}
.demo-bar select{max-width:230px;padding:5px 8px;border-radius:8px;font-size:13px}
.demo-bar .actions{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
"""
rep('@media (prefers-reduced-motion:reduce)',CSS+'@media (prefers-reduced-motion:reduce)')

# ---- demo code at the top of the script ----
demo=open(SP+'demo_lumen_body.js',encoding='utf-8').read()+open(SP+'demo_part2.js',encoding='utf-8').read()
rep("<script>\n'use strict';\n","<script>\n'use strict';\n"+demo+"\n")

# ---- app hooks ----
rep("function printDoc(html){const w=window.open","function printDoc(html){if(DEMO){const m=String(html).match(/<title>([^<]*)<\\/title>/);demoDocModal(html,m?m[1].replace(/&amp;/g,'&'):'Document');return}const w=window.open")
rep("async function anafLookup(cui){\n","async function anafLookup(cui){\n if(DEMO){await new Promise(r=>setTimeout(r,600));toast('În demo, datele ANAF sunt simulate',['În aplicație vin direct de la ANAF, după CUI']);return demoAnaf(cui)}\n")
rep("function save(){if(!FS.dir","function save(){if(DEMO){renderSave();return}if(!FS.dir")
rep(" const el=$('#saveBox');if(!el)return;\n"," const el=$('#saveBox');if(!el)return;\n if(DEMO){el.innerHTML=`<span class=\"st\"><span class=\"dot\" style=\"background:var(--ab-buoy)\"></span>Demo · date fictive</span><span class=\"sub2\">Ce modifici rămâne până reîncarci pagina. <button class=\"btn sm\" data-a=\"demo-reset\">Resetează demo-ul</button></span>`;return}\n")
rep("function download(name,content,type='application/json'){","function download(name,content,type='application/json'){if(DEMO){toast('În demo nu se descarcă fișiere',['În aplicație, fișierul se salvează pe laptop']);return}")
rep(" const el=$('#boot');\n"," const el=$('#boot');\n if(DEMO){demoSeed();FS.status='demo';startApp();return}\n")
rep("Client nou</button></div></header>\n","Client nou</button></div></header>\n ${demoIntroHTML()}\n")
rep("function portalPanel(){\n","function portalPanel(){\n if(DEMO)return`<section class=\"panel\"><div class=\"panel-h\"><h2>Portalul echipei</h2><span class=\"chip ship\">În demo</span></div><p class=\"muted small\">Fiecare colaborator intră cu utilizatorul lui, de pe telefon sau laptop, și vede doar ce îl privește. Alege pe cineva ca să vezi portalul prin ochii lui.</p><div class=\"actions\">${D.team.filter(m=>m.id!==D.me).map(m=>`<button class=\"btn sm\" data-a=\"demo-portal\" data-id=\"${m.id}\">${av(m.id,'sm')}Vezi ca ${esc(m.name.split(' ')[0])}</button>`).join('')}</div></section>`;\n")
rep("function bookingLinkPanel(){\n","function bookingLinkPanel(){\n if(DEMO)return`<section class=\"panel\"><div class=\"panel-h\"><h2>Pagina de rezervări</h2><span class=\"chip ship\">În demo</span></div><p class=\"muted small\">Clienții și lead-urile aleg singuri o oră liberă, calculată din calendarul echipei. Rezervarea intră în calendar, iar lead-ul intră în CRM. În demo, setările de mai jos se pot încerca, dar pagina publică merge doar în aplicația instalată.</p></section>`;\n")
rep("m.kind==='gear'?mGear(m):m.kind==='gearbook'?mGearBook(m):mDeal(m);","m.kind==='gear'?mGear(m):m.kind==='gearbook'?mGearBook(m):m.kind==='doc'?mDoc(m):mDeal(m);")
rep("el.innerHTML=`<div class=\"modal-scrim\" data-a=\"close-modal\"></div><div class=\"modal${m.kind==='invoice'?' wide':''}\" role=\"dialog\" aria-modal=\"true\">${h}</div>`;",
    "el.innerHTML=`<div class=\"modal-scrim\" data-a=\"close-modal\"></div><div class=\"modal${m.kind==='invoice'||m.kind==='doc'?' wide':''}\" role=\"dialog\" aria-modal=\"true\">${h}</div>`;\n if(m.kind==='doc'){const host=$('#docHost');if(host&&!host.shadowRoot)host.attachShadow({mode:'open'}).innerHTML=m.html}")
rep("'print-contract':ds=>{const c=D.contracts.find(x=>x.id===ds.id);const w=window.open","'print-contract':ds=>{const c=D.contracts.find(x=>x.id===ds.id);if(DEMO){printDoc(contractDoc(c));return}const w=window.open")
rep("  const w=window.open(url,'_blank');","  const w=DEMO?{}:window.open(url,'_blank');")
rep("$('#portal').innerHTML=`<header class=\"pt-h\">","$('#portal').innerHTML=`${DEMO_ADMIN?`<div class=\"demo-bar\"><span>Vezi portalul așa cum îl vede <b>${esc(me.name)}</b>, pe telefon</span><button class=\"btn sm\" data-a=\"demo-portal-exit\">Înapoi la aplicație</button></div>`:''}<header class=\"pt-h\">")
rep("'p-logout':async()=>{try{","'p-logout':async()=>{if(DEMO_ADMIN)return A['demo-portal-exit']();try{")
# disponibilitatea trimisă din portalul demo ajunge în datele demo, nu la un server
rep("async function pAvailPost(body){\n","async function pAvailPost(body){\n if(DEMO_ADMIN){const av=DEMO_ADMIN.avail=DEMO_ADMIN.avail||{};const mine=Object.assign({},av[D.me]);mine[body.week]={days:JSON.parse(JSON.stringify(body.days)),note:body.note,at:new Date().toISOString()};av[D.me]=mine;return{status:200,ok:true,j:{avail:mine}}}\n")
rep("out.push(...gearAlerts());","out.push(...gearAlerts());if(DEMO)out.push(...demoClientAlerts());")
DEMO_ACTIONS=r""" 'demo-hide':()=>{UI.demoHide=true;render()},
 'demo-reset':(ds,b)=>{if(!armBtn(b,'Apasă din nou ca să readuci demo-ul la început'))return;UI.view='azi';UI.drawer=null;UI.modal=null;UI.demoHide=false;CP=null;demoSeed();FS.status='demo';applyBrand();renderModal();render();toast('Demo-ul a fost resetat')},
 'demo-go':ds=>{
  const st=ds.step;
  if(st==='contract'){const z=D.deals.find(d=>d.company==='Clinica Zâmbet+');if(!z)return;UI.gen.deal=z.id;UI.gen.tpl=(D.tplContracts.find(t=>t.main&&!t.abn&&t.id!=='tc-ev1')||D.tplContracts[0]).id;UI.openContract=null;go('contracte');toast('Contractul se completează singur din fișa clientului',['Apasă „Salvează contractul”, apoi „Marchează semnat”','Allboard creează proiectul, echipa și kickoff-ul'],'Demo',12000)}
  if(st==='portal')A['demo-portal']({id:'radu'});
  if(st==='fin'){UI.finTab='sumar';UI.finMonth=curMonth();go('financiar')}
  if(st==='brand'){UI.setTab='brand';go('setari');toast('Alege o culoare sau încarcă un logo',['Aplicația, portalul și documentele se schimbă pe loc'],'Demo',9000)}
  if(st==='gear'||st==='ev-gear'){UI.gearF='toate';UI.gearQ='';go('echipamente');toast(st==='gear'?'Un echipament e cerut în două proiecte în aceeași zi':'Line array-ul e cerut sâmbătă în două locuri',['Alerta apare și în Azi. Rezervările se fac din fiecare proiect.'],'Demo',9000)}
  if(st==='pulse'||st==='lumen'){CP=null;UI.drawer=null;UI.modal=null;UI.demoHide=false;UI.gen={tpl:'tc1',deal:''};UI.openContract=null;UI.setTab='studio';UI.week=weekStart(today());if(st==='pulse')demoSeedEvents();else demoSeed();FS.status='demo';applyBrand();renderModal();go('azi');
   toast(st==='pulse'?'Acum vezi Pulse Events, o firmă de evenimente':'Înapoi la Lumen Studio',st==='pulse'?['Același Allboard, setat din Setări → Tipul de business','Etape, programări, contract și echipamente pentru evenimente']:['Firma creativă, cu filmări și montaj'],'Demo',8000)}
  if(st==='client')openClientPortal((D.deals.find(d=>d.company==='Hotel Carpatia')||{}).id);
  if(st==='ev-cal'){UI.week=weekStart(addDays(today(),5));go('calendar');toast('Sâmbătă: montaj, nunta și cina de la Grand Hotel',['Fiecare programare are tipul ei de eveniment și tariful echipei'],'Demo',8000)}
  if(st==='ev-contract'){const j=D.deals.find(d=>d.company==='Festivalul Jazz în Grădină');if(!j)return;UI.gen.deal=j.id;UI.gen.tpl='tc-ev1';UI.openContract=null;go('contracte');toast('Contractul de eveniment se completează din fișa clientului',['Mai ai de scris locația, ora și numărul de invitați'],'Demo',10000)}
  if(st==='ev-portal')A['demo-portal']({id:'sorin'});
  if(st==='ev-client')openClientPortal((D.deals.find(d=>d.company==='Maria și Andrei Pavel')||{}).id)},
 'demo-portal':ds=>{if(!person(ds.id))return;DEMO_ADMIN=D;D=portalViewJS(DEMO_ADMIN,ds.id);UI.drawer=null;renderDrawer&&renderDrawer();PT.tab='program';PT.k=curMonth();portalShell();portalRender();window.scrollTo(0,0)},
 'demo-portal-exit':()=>{if(!DEMO_ADMIN)return;D=DEMO_ADMIN;DEMO_ADMIN=null;applyBrand();$('#portal').hidden=true;$('#app').hidden=false;render();window.scrollTo(0,0)},
"""
rep(" 'set-tab':ds=>{UI.setTab=ds.tab;render()},\n"," 'set-tab':ds=>{UI.setTab=ds.tab;render()},\n"+DEMO_ACTIONS)
rep("Object.assign(A,FIN_A,GEAR_A,VERT_A);","Object.assign(A,FIN_A,GEAR_A,VERT_A,DEMO_A);\nif(DEMO){const setV=A['set-vertical'];A['set-vertical']=ds=>{if(ds.v!=='evenimente'&&ds.v!=='creativ')return setV(ds);if(ds.v===vert()){toast(`Demo-ul e deja pe ${VERTICALS[ds.v].name}`);return}A['demo-go']({step:ds.v==='evenimente'?'pulse':'lumen'})}};")
# CP portal tab button exists only in demo; the Clienți page gets an entry too
rep("<div class=\"actions\"><button class=\"btn\" data-a=\"gear-csv\">Importă din CSV</button>","<div class=\"actions\"><button class=\"btn\" data-a=\"gear-csv\">Importă din CSV</button>",1)
open(os.path.join(OUT,'allboard-mvp.html'),'w',encoding='utf-8').write(s)
PRE='<!doctype html><html lang="ro"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover"></head><body>'
open(os.path.join(OUT,'allboard-mvp-preview.html'),'w',encoding='utf-8').write(PRE+s+'</body></html>')
print('MVP construit:',len(s),'caractere → dist/allboard-mvp.html și dist/allboard-mvp-preview.html')
