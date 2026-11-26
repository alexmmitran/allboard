 D.vertical='creativ';D.verticalChosen=true;
 // ---------- echipamente ----------
 const g=(name,cat,serial,loc,value,o)=>{const x=Object.assign({id:uid(),name,cat,serial:serial||'',loc,value,bought:ago(120+(value%200)),status:'activ',notes:'',created:stamp(ago(200))},o||{});D.gear.push(x);return x};
 const fx1=g('Sony FX3 #1','Camere','FX3-4471','Cluj-Napoca',21500),fx2=g('Sony FX3 #2','Camere','FX3-5120','Cluj-Napoca',21500),a7=g('Sony A7 IV','Camere','A7M4-0932','București',12800);
 const l2470=g('Sony FE 24-70 mm GM II','Obiective','SEL2470-118','Cluj-Napoca',11500),l85=g('Sony FE 85 mm f/1.4 GM','Obiective','SEL85-342','Cluj-Napoca',7400);g('Sony FE 16-35 mm f/4','Obiective','SEL1635-211','București',5600);
 const drona=g('DJI Mavic 3 Pro','Dronă','M3P-88213','Cluj-Napoca',11900,{notes:'3 baterii, filtre ND'}),rs4=g('DJI RS 4 Pro','Stabilizare și grip','RS4-2219','Cluj-Napoca',5200);
 const ap=g('Aputure 300d II','Lumini','AP300-771','Cluj-Napoca',4300);g('Amaran 200x S','Lumini','AM200-145','București',1900);
 const rode=g('Rode Wireless PRO','Audio','RWP-3381','Cluj-Napoca',2100),zoom=g('Zoom F3 cu Rode NTG5','Audio','F3-0071','Cluj-Napoca',3300);
 const cards=[1,2,3].map(i=>g(`Card CFexpress 160 GB #${i}`,'Stocare și carduri','','Cluj-Napoca',650));
 g('Monitor Atomos Ninja V','Monitoare','NV-2290','Cluj-Napoca',3100,{status:'service',notes:'Ecran fisurat, la service până la sfârșitul lunii'});
 const bk=(x,o)=>D.gearBookings.push(Object.assign({id:uid(),gid:x.id,projectId:'',from:t,to:t,who:'',note:'',state:'rezervat',created:stamp(ago(3))},o));
 [fx1,fx2,l2470,drona,rs4,ap,rode].forEach(x=>bk(x,{projectId:p1.id,from:ago(12),to:ago(11),who:x===drona?'mihai':'radu',state:'returnat',backAt:stamp(ago(10))}));
 [fx1,fx2,l2470,l85,drona,rs4,zoom,...cards].forEach(x=>bk(x,{projectId:p3.id,from:addDays(t,2),to:addDays(t,3),who:x===drona||x===fx2?'mihai':'radu',note:x===drona?'cu 3 baterii':''}));
 bk(fx1,{projectId:p1.id,from:addDays(t,3),to:addDays(t,3),who:'radu',note:'cadre suplimentare la spa'});
 bk(a7,{projectId:p1.id,from:ago(1),to:addDays(t,1),who:'dana',state:'predat',note:'fotografii camere renovate'});
 // ---------- portalul clienților (previzualizare) ----------
 D.clientReqs=[
  {id:uid(),dealId:fit.id,kind:'cerere',sub:'Modificare de program',text:'Putem muta filmarea de săptămâna viitoare de joi pe vineri dimineață? Avem o clasă nouă de yoga.',at:stamp(ago(0)),status:'nou'},
  {id:uid(),dealId:brut.id,kind:'feedback',item:'Reels · luna trecută',stars:5,text:'Reel-ul cu cozonacul a adus cele mai multe comenzi de până acum!',at:stamp(ago(4)),status:'vazut'}];
 demoAvail();
 return D;
}
/* ---------- a doua firmă demo: evenimente ---------- */
function demoSeedEvents(){
 D=migrate(freshData());setVertical('evenimente');
 const t=today(),cm=curMonth(),mk=n=>addMonths(cm,n),day=(k,dd)=>`${k}-${pad(dd)}`,ago=n=>addDays(t,-n),stamp=s=>new Date(parseD(s).getTime()+10*3600e3).toISOString();
 Object.assign(D.studio,{nume:'Pulse Events',firma:'PULSE EVENTS SRL',cui:'DEMO 0002',regcom:'J00/000/2019',sediu:'Cluj-Napoca, Str. Fictivă nr. 40',reprezentant:'Andrei Mureșan',email:'salut@pulse.demo',telefon:'0700 000 200',gmail:'salut@pulse.demo',iban:'RO00 DEMO 0000 0000 0000 0002',banca:'Banca Demo',prefixContract:'PE-C',prefixProiect:'PE',serieFactura:'PE',platitorTva:false,termenPlata:'10',avans:'40%'});
 D.locations=['Cluj-Napoca','Oradea'];D.me='andrei';
 D.team=[{id:'andrei',name:'Andrei Mureșan',role:'Fondator și coordonator evenimente',loc:'Cluj-Napoca',cap:45,payType:'fix',rate:0},
  {id:'sorin',name:'Sorin Pop',role:'Tehnician sunet',loc:'Cluj-Napoca',cap:40,payType:'proiect',rate:0},
  {id:'elena',name:'Elena Dobre',role:'Tehniciană lumini',loc:'Cluj-Napoca',cap:40,payType:'proiect',rate:0},
  {id:'tudor',name:'Tudor Rus',role:'DJ și MC',loc:'Oradea',cap:30,payType:'proiect',rate:0},
  {id:'irina',name:'Irina Vlad',role:'Event planner',loc:'Cluj-Napoca',cap:40,payType:'fix',fixFee:4500}];
 D.team.forEach(m=>{m.login=slugLogin(m.name,D.team,m.id)});
 const sp={'ev-nunta':700,'ev-corporate':600,'ev-conferinta':90,'ev-concert':110,'ev-privat':450,'ev-montaj':70,'ev-altele':80};D.shootRates.forEach(r=>{if(sp[r.id]!=null)r.price=sp[r.id]});
 const rp={'ev-album':400,'ev-highlights':500,'ev-grafica':300,'ev-raport':150,'altele':100};D.rates.forEach(r=>{if(rp[r.id]!=null)r.price=rp[r.id]});
 const mkDeal=o=>{const d=Object.assign({id:uid(),company:'',cui:'',regcom:'',address:'',contact:'',email:'',phone:'',city:'Cluj-Napoca',value:0,service:'',deliverables:[],deadline:'',source:'Recomandare',notes:'',stage:'lead',stageAt:t,timeline:[],created:stamp(ago(30)),type:'proiect'},o);d.timeline.unshift({at:d.created,text:'Client adăugat',kind:''});D.deals.push(d);return d};
 const nunta=mkDeal({company:'Maria și Andrei Pavel',contact:'Maria Pavel',email:'maria@pavel.demo',phone:'0700 000 301',value:9800,service:'Sonorizare, lumini și DJ pentru nuntă',deliverables:['Sistem de sunet și lumini pentru 180 de invitați','DJ și MC, 17:00–23:30','Raport după eveniment'],deadline:addDays(t,5),stage:'castigat',stageAt:ago(45),created:stamp(ago(70)),source:'Instagram'});
 const summit=mkDeal({company:'Nordic Tech Summit',cui:'DEMO 2002',regcom:'J00/202/2018',address:'Cluj-Napoca, Bd. Exemplu 9',contact:'Raluca Ionescu',email:'raluca@nordictech.demo',value:24000,service:'Producție tehnică conferință de două zile',deliverables:['Scenă, ecran LED și sunet pentru 400 de participanți','Grafică pentru ecranul LED','Raport după eveniment'],deadline:addDays(t,12),stage:'castigat',stageAt:ago(20),created:stamp(ago(40)),source:'LinkedIn'});
 const gala=mkDeal({company:'Gala Antreprenorilor Cluj',cui:'DEMO 2003',regcom:'J00/203/2015',contact:'Victor Lazăr',email:'victor@gala.demo',value:14500,service:'Sunet, lumini și ecran pentru gală',deliverables:['Sunet și lumini','Ecran LED','Raport după eveniment'],deadline:ago(20),stage:'castigat',stageAt:ago(60),created:stamp(ago(80))});
 const tb=mkDeal({company:'Fabrica de Bere Someș',cui:'DEMO 2004',regcom:'J00/204/2012',contact:'Paul Mircea',email:'paul@somes.demo',value:6200,service:'Team building de vară',deliverables:['Sonorizare exterior','DJ'],deadline:ago(41),stage:'castigat',stageAt:ago(70),created:stamp(ago(90))});
 const party=mkDeal({company:'Ioana Sava · aniversare 40',contact:'Ioana Sava',email:'ioana@sava.demo',value:3900,service:'DJ și foto-booth pentru aniversare',deliverables:['DJ 4 ore','Foto-booth 360'],deadline:ago(3),stage:'castigat',stageAt:ago(30),created:stamp(ago(40))});
 const hotel=mkDeal({type:'abonament',company:'Grand Hotel Napoca',cui:'DEMO 2006',regcom:'J00/206/2010',address:'Cluj-Napoca, Piața Exemplu 2',contact:'Laura Cozma',email:'laura@grandnapoca.demo',fee:5500,months:12,startDate:day(mk(-3),'01'),service:'Producție tehnică pentru evenimentele hotelului',deliverables:['2 × Eveniment corporate','2 × Raport după eveniment'],stage:'castigat',stageAt:ago(100),created:stamp(ago(110))});
 const jazz=mkDeal({company:'Festivalul Jazz în Grădină',cui:'DEMO 2007',address:'Cluj-Napoca, Parcul Exemplu 1',contact:'Mihnea Ardelean',email:'mihnea@jazz.demo',value:19000,service:'Scenă, sunet și lumini pentru festival de 3 zile',deliverables:['Scenă 8 × 6 m','Sunet și lumini pentru 3 seri','Raport după eveniment'],deadline:addDays(t,40),stage:'negociere',stageAt:ago(2),created:stamp(ago(14))});
 mkDeal({company:'Hotel Belvedere',contact:'Oana Mitrea',email:'oana@belvedere.demo',value:11000,service:'Revelion: sunet, lumini și DJ',stage:'oferta',stageAt:ago(4),created:stamp(ago(8)),source:'Site'});
 mkDeal({company:'Liga Studenților',contact:'Radu Cimpoeșu',email:'radu@liga.demo',value:4200,service:'Balul bobocilor',stage:'lead',stageAt:t,created:stamp(t),source:'Formular site'});
 const proj=(d,o)=>{const p=createProject(Object.assign({name:d.service,client:d.company,dealId:d.id,budget:d.value,loc:'Cluj-Napoca',due:d.deadline},o));d.projectId=p.id;return p};
 const pN=proj(nunta,{phase:'filmare',team:['andrei','sorin','elena','tudor','irina'],deliverables:[{t:'Playlist și program aprobate',d:true,doneAt:ago(3),editor:'tudor',vtype:'altele'},{t:'Plan tehnic al sălii',d:true,doneAt:ago(2),editor:'sorin',vtype:'altele'},{t:'Raport după eveniment',d:false,editor:'irina',vtype:'ev-raport'}],notes:'Primul dans la 21:30. Sala are curent trifazic lângă scenă.'});
 const pS=proj(summit,{phase:'preproductie',team:['andrei','sorin','elena','irina'],deliverables:[{t:'Plan tehnic al scenei',d:false,editor:'sorin',vtype:'altele'},{t:'Grafică pentru ecranul LED',d:false,editor:'irina',vtype:'ev-grafica'},{t:'Raport după eveniment',d:false,editor:'irina',vtype:'ev-raport'}]});
 const pG=proj(gala,{phase:'livrat',deliveredAt:ago(18),team:['andrei','sorin','elena'],deliverables:[{t:'Grafică pentru ecran',d:true,doneAt:ago(22),editor:'irina',vtype:'ev-grafica'},{t:'Raport după eveniment',d:true,doneAt:ago(18),editor:'irina',vtype:'ev-raport'}]});
 const pT=proj(tb,{phase:'livrat',deliveredAt:ago(40),team:['andrei','sorin','tudor'],deliverables:[{t:'Raport după eveniment',d:true,doneAt:ago(40),editor:'irina',vtype:'ev-raport'}]});
 const pP=proj(party,{phase:'livrat',deliveredAt:ago(2),team:['andrei','tudor'],deliverables:[{t:'Galerie foto-booth trimisă',d:true,doneAt:ago(2),editor:'tudor',vtype:'altele'}]});
 const rH=createRetainer(hotel,{team:['andrei','sorin','elena','irina'],loc:'Cluj-Napoca',items:[{t:'Eveniment corporate',qty:2,editor:'',vtype:''},{t:'Raport după eveniment',qty:2,editor:'irina',vtype:'ev-raport'}]});hotel.retainerId=rH.id;
 ensureCycles(rH);Object.entries(rH.cycles).forEach(([k,c])=>{const past=k<cm;c.items.forEach(it=>{const n=past?it.qty:1;it.done=n;it.doneLog=Array.from({length:n},(_,i)=>{let ds=day(k,pad(10+i*10));if(ds>t)ds=t;return ds})});c.closed=past});
 const ev=o=>{const e=Object.assign({id:uid(),title:'',type:'filmare',date:t,start:'10:00',end:'12:00',people:[],loc:'Cluj-Napoca',projectId:'',retainerId:'',dealId:'',notes:'',shootType:''},o);D.events.push(e);return e};
 ev({title:'Montaj · nunta Maria și Andrei',type:'montaj',date:addDays(t,5),start:'12:00',end:'16:00',people:['sorin','elena'],projectId:pN.id,dealId:nunta.id,shootType:'ev-montaj',loc:'Cluj-Napoca'});
 ev({title:'Nunta Maria și Andrei',date:addDays(t,5),start:'17:00',end:'23:30',people:['sorin','elena','tudor'],projectId:pN.id,dealId:nunta.id,shootType:'ev-nunta',notes:'Restaurant Panoramic, salonul mare. Contact în sală: Maria, 0700 000 301.'});
 ev({title:'Cină corporate · Grand Hotel',date:addDays(t,5),start:'19:00',end:'23:00',people:['andrei'],retainerId:rH.id,dealId:hotel.id,shootType:'ev-corporate'});
 ev({title:'Vizită tehnică · Nordic Tech Summit',type:'intalnire',date:addDays(t,2),start:'11:00',end:'12:30',people:['andrei','sorin'],projectId:pS.id,dealId:summit.id});
 ev({title:'Montaj scenă · Nordic Tech Summit',type:'montaj',date:addDays(t,11),start:'09:00',end:'18:00',people:['sorin','elena'],projectId:pS.id,dealId:summit.id,shootType:'ev-montaj'});
 ev({title:'Nordic Tech Summit · ziua 1',date:addDays(t,12),start:'08:00',end:'18:00',people:['sorin','elena'],projectId:pS.id,dealId:summit.id,shootType:'ev-conferinta'});
 ev({title:'Nordic Tech Summit · ziua 2',date:addDays(t,13),start:'08:00',end:'17:00',people:['sorin','elena'],projectId:pS.id,dealId:summit.id,shootType:'ev-conferinta'});
 ev({title:'Întâlnire ofertă · Festivalul Jazz',type:'intalnire',date:t,start:'15:00',end:'16:00',people:['andrei','irina'],loc:'Online',dealId:jazz.id});
 ev({title:'Gala Antreprenorilor Cluj',date:ago(20),start:'18:00',end:'23:59',people:['sorin','elena'],projectId:pG.id,dealId:gala.id,shootType:'ev-corporate'});
 ev({title:'Team building Fabrica de Bere Someș',date:ago(41),start:'14:00',end:'22:00',people:['sorin','tudor'],projectId:pT.id,dealId:tb.id,shootType:'ev-corporate'});
 ev({title:'Aniversare Ioana Sava',date:ago(3),start:'20:00',end:'23:59',people:['tudor'],projectId:pP.id,dealId:party.id,shootType:'ev-privat'});
 for(let n=-3;n<=-1;n++){const k=mk(n);ev({title:'Eveniment corporate · Grand Hotel',date:day(k,'10'),start:'18:00',end:'23:00',people:['sorin','elena'],retainerId:rH.id,dealId:hotel.id,shootType:'ev-corporate'});ev({title:'Eveniment corporate · Grand Hotel',date:day(k,'20'),start:'18:00',end:'23:00',people:['sorin'],retainerId:rH.id,dealId:hotel.id,shootType:'ev-corporate'})}
 // echipamente
 const g=(name,cat,serial,value,o)=>{const x=Object.assign({id:uid(),name,cat,serial:serial||'',loc:'Cluj-Napoca',value,bought:ago(200),status:'activ',notes:'',created:stamp(ago(200))},o||{});D.gear.push(x);return x};
 const line=g('Sistem line array (4 boxe + 2 subwoofere)','Sunet','LA-0412',38000),mix=g('Mixer digital 48 canale','Sunet','MX-2290',14500),mic=g('Microfoane wireless (set de 4)','Sunet','WL-7731',6800),mon=g('Monitoare de scenă (set de 4)','Sunet','MS-1102',5200);
 const mh=g('Moving head Beam (set de 8)','Lumini','MH-8800',16000),par=g('Proiectoare LED PAR (set de 12)','Lumini','PAR-1212',4800),haze=g('Mașină de fum','Lumini','HZ-021',1400);
 const led=g('Ecran LED 4 × 2,5 m','Video și proiecție','LED-4025',62000),proi=g('Videoproiector 7.000 lm','Video și proiecție','PJ-7000',9800);
 const truss=g('Truss 2 × 6 m cu stâlpi','Scenă și truss','TR-0612',7600),scena=g('Scenă modulară 6 × 4 m','Scenă și truss','SC-0604',12500);
 const dj=g('Controller DJ și laptop','Sunet','DJ-3300',7200),booth=g('Foto-booth 360','Foto și foto-booth','FB-360',9900),gen=g('Generator 6 kVA','Cabluri și curent','GEN-6000',5400),van=g('Dubă de transport','Transport','CJ 00 PLS',85000,{notes:'ITP valabil până în martie'});
 g('Cabluri XLR și curent (lada 1)','Cabluri și curent','',2200,{status:'service',notes:'De verificat după gală'});
 const bk=(x,o)=>D.gearBookings.push(Object.assign({id:uid(),gid:x.id,projectId:'',from:t,to:t,who:'',note:'',state:'rezervat',created:stamp(ago(5))},o));
 [line,mix,mic,mon,mh,par,haze,dj,van].forEach(x=>bk(x,{projectId:pN.id,from:addDays(t,5),to:addDays(t,6),who:x===dj?'tudor':x===mh||x===par||x===haze?'elena':'sorin',note:x===van?'încărcare la depozit la 10:00':''}));
 [line,mic].forEach(x=>bk(x,{projectId:'',from:addDays(t,5),to:addDays(t,5),who:'andrei',note:'Cină corporate Grand Hotel',ref:'Grand Hotel Napoca · abonament lunar'}));
 [led,proi,truss,scena,mix,mic,mon,mh,gen,van].forEach(x=>bk(x,{projectId:pS.id,from:addDays(t,11),to:addDays(t,13),who:x===led||x===proi||x===mh?'elena':'sorin'}));
 [line,mix,mh,led].forEach(x=>bk(x,{projectId:pG.id,from:ago(20),to:ago(19),who:'sorin',state:'returnat',backAt:stamp(ago(19))}));
 bk(booth,{projectId:pP.id,from:ago(3),to:ago(2),who:'tudor',state:'predat',note:'cu fundalul auriu'});
 // contracte
 const tp=D.tplContracts.find(x=>x.id==='tc-ev1');
 const contract=(d,status,date,extra)=>{const number=nextContractNo();D.seq.contract++;const f=fields(d,Object.assign({'contract.numar':number,'contract.data':fmtDot(date)},extra));const c={id:uid(),number,tplId:tp.id,tplName:tp.name,main:true,dealId:d.id,status,date,sentAt:date,signedAt:status==='semnat'?addDays(date,2):'',title:fillText(tp.title,f),text:fillText(tp.body,f)};D.contracts.push(c);d.timeline.unshift({at:stamp(date),text:`Contractul ${number} creat`,kind:''});return c};
 contract(tb,'semnat',ago(72),{'camp.locatia_evenimentului':'Grădina Fabricii, Cluj-Napoca','camp.ora_de_inceput':'14:00','camp.numarul_de_invitati':'120'});
 contract(gala,'semnat',ago(62),{'camp.locatia_evenimentului':'Sala Polivalentă, Cluj-Napoca','camp.ora_de_inceput':'18:00','camp.numarul_de_invitati':'350'});
 contract(nunta,'semnat',ago(47),{'camp.locatia_evenimentului':'Restaurant Panoramic, Cluj-Napoca','camp.ora_de_inceput':'17:00','camp.numarul_de_invitati':'180'});
 contract(party,'semnat',ago(32),{'camp.locatia_evenimentului':'Vila Lac, Florești','camp.ora_de_inceput':'20:00','camp.numarul_de_invitati':'60'});
 contract(summit,'semnat',ago(22),{'camp.locatia_evenimentului':'Centrul de Congrese, Cluj-Napoca','camp.ora_de_inceput':'08:00','camp.numarul_de_invitati':'400'});
 const mail=(d,subject,tplName,date)=>D.emails.unshift({id:uid(),dealId:d.id,to:d.email,toName:d.contact,subject,tplName,at:stamp(date)});
 mail(summit,'Bun venit la bord, Nordic Tech Summit!','Bun venit la bord',ago(20));mail(jazz,'Oferta pentru Festivalul Jazz în Grădină','Ofertă',ago(6));
 // financiar
 const inv=(d,o,pays)=>{const i=Object.assign({id:uid(),series:'PE',number:0,status:'emisa',payments:[],spv:true,created:new Date().toISOString(),dealId:d.id,client:clientSnap(d),vatRate:0,notes:''},o);i.due=i.due||addDays(i.date,10);(pays||[]).forEach(([amt,dt])=>i.payments.push({id:uid(),date:dt,amount:amt==='all'?invTotals(i).total:amt,method:'transfer',note:''}));D.invoices.push(i);return i};
 const pinv=(p,d,date,pct,label,paid)=>inv(d,{date,kind:'proiect',source:{type:'project',id:p.id,month:''},lines:[{desc:`${p.name} · ${label}`,qty:1,price:Math.round(p.budget*pct)}]},paid?[['all',addDays(date,5)>t?t:addDays(date,5)]]:[]);
 pinv(pT,tb,ago(71),.4,'avans 40%',true);pinv(pT,tb,ago(40),.6,'diferență',true);
 pinv(pG,gala,ago(61),.4,'avans 40%',true);pinv(pG,gala,ago(19),.6,'diferență',true);
 pinv(pN,nunta,ago(46),.4,'avans 40%',true);pinv(pN,nunta,ago(1),.6,'diferență înainte de eveniment',false);
 pinv(pP,party,ago(31),.4,'avans 40%',true);pinv(pP,party,ago(5),.6,'diferență',true);
 pinv(pS,summit,ago(21),.4,'avans 40%',true);
 for(let n=-3;n<=0;n++){const k=mk(n);const date=day(k,'02')>t?t:day(k,'02');inv(hotel,{date,kind:'abonament',source:{type:'retainer',id:rH.id,month:k},lines:[{desc:`${rH.name} · ${monthLabel(k)}`,qty:1,price:rH.fee}]},[['all',addDays(date,9)>t?t:addDays(date,9)]])}
 D.invoices.sort((a,b)=>a.date.localeCompare(b.date)).forEach((i,n)=>{i.number=n+1;if(i.date>=ago(4))i.spv=false});D.seq.invoice=D.invoices.length+1;
 for(let n=-3;n<=-1;n++){const k=mk(n);D.team.filter(m=>m.id!==D.me).forEach((m,idx)=>{const due=payoutDue(m,k);if(due>0)D.payouts.push({id:uid(),pid:m.id,month:k,date:addDays(day(mk(n+1),'05'),idx),amount:due,ref:`${m.name.split(' ').map(w=>w[0]).join('')} ${pad(12+n)}`,method:'transfer',note:''})})}
 for(let n=-3;n<=0;n++){const k=mk(n);[['Chirie și utilități','Chirie depozit',1800,'05'],['Transport și deplasări','Combustibil dubă',950,'15'],['Contabilitate și juridic','Contabilitate',500,'10'],['Echipament','Consumabile: baterii, bandă, gel lumini',380,'18']].forEach(([category,supplier,amount,dd])=>{const date=day(k,dd);if(date<=t)D.expenses.push({id:uid(),date,category,supplier,amount,note:''})})}
 D.clientReqs=[{id:uid(),dealId:nunta.id,kind:'cerere',sub:'Întrebare',text:'Putem adăuga o melodie surpriză pentru intrarea mirilor? V-am trimis linkul pe email.',at:stamp(t),status:'nou'},
  {id:uid(),dealId:gala.id,kind:'feedback',item:'Gala Antreprenorilor Cluj',stars:5,text:'Sunetul a fost impecabil, iar ecranul a arătat superb.',at:stamp(ago(17)),status:'vazut'}];
 demoAvail();
 return D;
}
/* disponibilitatea trecută de colaboratori în portal: toți, mai puțin ultimul, ca să se vadă și cazul „netrecută” */
function demoAvail(){
 const ws=weekStart(today()),pat=[['09:00','18:00'],['10:00','19:00'],['08:30','16:00']];
 D.avail={};D.team.filter(m=>m.id!==D.me).slice(0,-1).forEach((m,k)=>{const[a,b]=pat[k%pat.length];
  D.avail[m.id]={[ws]:{days:Array.from({length:7},(_,i)=>i===(2+k)%5||i===6?{on:false,start:'',end:''}:{on:true,start:i===5?'10:00':a,end:i===5?'14:00':b}),note:k===0?'Vineri după 16 pot doar montaj de acasă.':'',at:new Date(Date.now()-(k+1)*36e5*20).toISOString()}}});
}
/* portalul unui colaborator, calculat în browser (în aplicația reală îl dă serverul de pe laptop) */
function portalViewJS(src,pid){
 const projs=Object.fromEntries(src.projects.map(p=>[p.id,p])),rets=Object.fromEntries((src.retainers||[]).map(r=>[r.id,r]));
 const refOf=e=>{const p=projs[e.projectId];if(p)return`${p.code} · ${p.name}`;const r=rets[e.retainerId];return r?`${r.code} · abonament lunar`:''};
 const gAll=Object.fromEntries((src.gear||[]).map(x=>[x.id,x]));
 const mine=(src.gearBookings||[]).filter(b=>b.who===pid&&b.state!=='returnat'&&gAll[b.gid]);
 const evP=new Set(src.events.filter(e=>(e.people||[]).includes(pid)&&e.projectId).map(e=>e.projectId));
 const shared=(src.gearBookings||[]).filter(b=>evP.has(b.projectId)&&b.state!=='returnat'&&gAll[b.gid]&&!mine.includes(b));
 return{app:'cadru',portal:true,me:pid,vertical:src.vertical,studio:{nume:src.studio.nume,email:src.studio.email,telefon:src.studio.telefon},
  team:src.team.map(t=>t.id===pid?Object.assign({},t,{auth:undefined}):{id:t.id,name:t.name}),
  rates:src.rates,shootRates:src.shootRates,payHourly:src.payHourly,locations:src.locations,
  events:src.events.filter(e=>(e.people||[]).includes(pid)&&!bkPending(e)).map(e=>Object.assign({},e,{client:clientOfEvent(e),ref:refOf(e)})),
  projects:src.projects.filter(p=>p.deliverables.some(x=>x.editor===pid)||p.team.includes(pid)).map(p=>Object.assign({},p,{deliverables:p.deliverables.filter(x=>x.editor===pid)})),
  retainers:(src.retainers||[]).map(r=>{const cycles={};Object.entries(r.cycles||{}).forEach(([k,c])=>{const its=c.items.filter(i=>i.editor===pid);if(its.length)cycles[k]={items:its,closed:c.closed}});return Object.keys(cycles).length||r.team.includes(pid)?Object.assign({},r,{cycles}):null}).filter(Boolean),
  gear:[...new Set([...mine,...shared].map(b=>b.gid))].map(id=>({id,name:gAll[id].name,cat:gAll[id].cat,serial:gAll[id].serial})),
  gearBookings:mine.map(b=>Object.assign({},b,{ref:bookRef(b)})),gearOnShoots:[...shared,...mine],
  deals:[],contracts:[],emails:[],icalToken:'',avail:(src.avail||{})[pid]||{},brand:src.brand,payouts:(src.payouts||[]).filter(p=>p.pid===pid)};
}
function demoDocModal(html,title){UI.modal={kind:'doc',html,title:title||'Document'};renderModal()}
function mDoc(m){return`<div class="modal-h"><div><p class="eyebrow">Previzualizare</p><h2>${esc(m.title)}</h2></div><button class="icon-btn" data-a="close-modal" aria-label="Închide">${ic('x')}</button></div><div class="modal-b"><div id="docHost" style="background:#fff;border-radius:8px;color:#111"></div></div><div class="modal-f"><span class="note">În aplicația de pe laptop, documentul se deschide gata de printat sau salvat ca PDF.</span><span></span></div>`}
function demoAnaf(cui){return{found:[{date_generale:{cui:Number(cui),denumire:'FIRMA EXEMPLU SRL',nrRegCom:'J00/999/2020',telefon:'',stare_inregistrare:'INREGISTRAT din data 01.03.2020',cod_CAEN:'7311',statusRO_e_Factura:true},adresa_sediu_social:{sdenumire_Judet:'CLUJ',sdenumire_Localitate:'Mun. Cluj-Napoca',sdenumire_Strada:'Str. Exemplu',snumar_Strada:'10',sdetalii_Adresa:''},inregistrare_scop_Tva:{scpTVA:true},stare_inactiv:{statusInactivi:false}}]}}
function demoIntroHTML(){
 if(UI.demoHide)return'';
 const step=(k,t,s)=>`<button class="demo-step" data-a="demo-go" data-step="${k}"><b>${t}</b><span>${s}</span></button>`;
 if(isEv())return`<section class="panel demo-intro"><div class="panel-h"><h2>Demo Allboard · Pulse Events</h2><button class="btn ghost sm" data-a="demo-hide">Ascunde</button></div>
 <p class="muted small">Același Allboard, setat pentru o firmă fictivă de evenimente: sonorizare, lumini, DJ și producție tehnică. Etapele, programările, contractul și echipamentele sunt ale domeniului.</p>
 <div class="demo-steps">
  ${step('ev-cal','1. Calendarul de evenimente','Montaj, eveniment și demontaj pentru toată echipa, cu alertă la suprapuneri.')}
  ${step('ev-gear','2. Echipamente','Line array-ul e cerut sâmbătă la nuntă și la Grand Hotel. Allboard te anunță.')}
  ${step('ev-contract','3. Contractul de eveniment','Cu locație, oră, invitați, anulare și amânare, completat din fișa clientului.')}
  ${step('ev-portal','4. Portalul unui tehnician','Ce vede Sorin: evenimentele lui, echipamentul de luat și suma pe eveniment.')}
  ${step('ev-client','5. Portalul clienților','Previzualizare: mirii cer o programare și trimit o cerere direct din portal.')}
  ${step('lumen','← Înapoi la Lumen Studio','Firma creativă, cu filmări, montaj și livrabile video.')}
 </div></section>`;
 return`<section class="panel demo-intro"><div class="panel-h"><h2>Demo Allboard · Lumen Studio</h2><button class="btn ghost sm" data-a="demo-hide">Ascunde</button></div>
 <p class="muted small">O firmă creativă fictivă, cu 5 oameni, clienți pe proiect și pe abonament lunar. Toate datele sunt inventate. Poți apăsa pe orice.</p>
 <div class="demo-steps">
  ${step('contract','1. De la client la proiect','Contractul pentru Clinica Zâmbet+, apoi semnătura. Proiectul și kickoff-ul se creează singure.')}
  ${step('portal','2. Portalul unui colaborator','Ce vede Radu: filmările lui, echipamentul și suma pe care o facturează.')}
  ${step('gear','3. Echipamente','Inventarul, rezervat pe proiecte. FX3 #1 e cerut în două locuri în aceeași zi.')}
  ${step('fin','4. Financiar','Facturi, încasări, plăți către colaboratori și cheltuieli, pe 6 luni.')}
  ${step('brand','5. Brandul firmei','Fiecare firmă își pune logo-ul și culoarea. Se schimbă tot pe loc.')}
  ${step('pulse','6. Același motor: evenimente','Comută pe o firmă de evenimente, cu etapele, contractul și echipamentele ei.')}
  ${step('client','7. Portalul clienților','Previzualizare: clientul cere o programare, trimite o cerere, lasă feedback.')}
 </div></section>`;
}
/* ---------- portalul clienților: previzualizare a unei funcții în dezvoltare ---------- */
let CP=null;
function cpDeals(){return D.deals.filter(d=>d.stage==='castigat'&&(d.projectId&&proj(d.projectId)&&proj(d.projectId).phase!=='livrat'||d.retainerId&&ret(d.retainerId)))}
function cpTeam(d){const p=d.projectId&&proj(d.projectId),r=d.retainerId&&ret(d.retainerId);const tm=(p?p.team:r?r.team:[D.me]).filter(x=>x!==D.me);return tm.length?tm.slice(0,2):[D.me]}
function cpSlots(d,type){const out=[];let from=addWorkdays(today(),1);const dur=type==='intalnire'?60:180;
 for(let i=0;i<12&&out.length<4;i++){const s=findSlot(cpTeam(d),from,dur,type==='intalnire'?600:540,1080,14);if(!s)break;out.push(s);from=addWorkdays(s.date,1)}return out}
function openClientPortal(dealId){const list=cpDeals();const d=deal(dealId)||list[0];if(!d){toast('Niciun client activ în demo');return}
 CP={dealId:d.id,tab:'proiect',type:'filmare',stars:{}};UI.drawer=null;renderDrawer();portalShell();cpRender();window.scrollTo(0,0)}
function cpRender(){
 const d=deal(CP.dealId);if(!d)return;const p=d.projectId&&proj(d.projectId),r=d.retainerId&&ret(d.retainerId),t=today();
 const first=String(d.contact||d.company).replace(/^(Dr\.|Ing\.)\s*/,'').split(' ')[0];
 const mine=(D.clientReqs||[]).filter(x=>x.dealId===d.id).sort((a,b)=>String(b.at).localeCompare(String(a.at)));
 const stLbl={nou:['Trimisă','warn'],confirmat:['Confirmată','ship'],rezolvat:['Rezolvată','ship'],vazut:['Primit','ship']};
 const reqList=kinds=>{const l=mine.filter(x=>kinds.includes(x.kind));return l.length?`<section class="panel"><h2>Ce ai trimis</h2><div class="rows">${l.map(x=>`<div class="row"><div class="grow"><div class="ti">${x.kind==='programare'?`${esc(ET[x.type]?ET[x.type].name:'Programare')} · ${esc(fmtDay(x.slot.date))}, ${x.slot.start}`:x.kind==='feedback'?`${'★'.repeat(x.stars)}${'☆'.repeat(5-x.stars)} · ${esc(x.item)}`:esc(x.sub)}</div><div class="meta">${esc(x.text||'')}</div></div><span class="chip ${stLbl[x.status][1]}">${stLbl[x.status][0]}</span></div>`).join('')}</div></section>`:''};
 const evs=D.events.filter(e=>(p&&e.projectId===p.id||r&&e.retainerId===r.id)&&e.date>=t).sort(byStart).slice(0,4);
 const invs=(D.invoices||[]).filter(i=>i.dealId===d.id&&invStatus(i)!=='anulata').sort((a,b)=>b.date.localeCompare(a.date)).slice(0,4);
 let body='';
 if(CP.tab==='proiect'){
  const items=p?p.deliverables.map(x=>({t:x.t,done:x.d})):r?(()=>{const c=(r.cycles||{})[curMonth()];return c?c.items.map(it=>({t:`${it.t} · ${it.done} din ${it.qty}`,done:it.done>=it.qty})):[]})():[];
  body=`<section class="panel"><div class="panel-h"><h2>${esc(p?p.name:r.name)}</h2>${p?`<span class="chip edit">${esc(PHASES[phaseIdx(p.phase)].name)}</span>`:'<span class="chip ship">Abonament activ</span>'}</div>
   ${p?track5(p.phase):''}<p class="muted small">${p&&p.due?`${esc(W('dueL'))}: ${esc(fmtLong(p.due))}`:r?`Luna ${esc(monthLabel(curMonth()))}`:''}</p>
   <div class="checks">${items.map(x=>`<div class="check ${x.done?'done':''}" style="cursor:default"><span class="box">${ic('check')}</span><span>${esc(x.t)}</span></div>`).join('')||'<p class="muted small">Fără livrabile încă.</p>'}</div></section>
   <section class="panel"><h2>Urmează</h2>${evs.length?`<div class="rows">${evs.map(e=>`<div class="row"><span class="t">${fmtDate(e.date)} ${e.start}</span><span class="grow ti">${esc(e.title)}</span><span class="chip ${ET[e.type].c}">${esc(ET[e.type].name)}</span></div>`).join('')}</div>`:'<p class="muted small">Nimic programat încă. Poți cere o programare.</p>'}</section>
   ${invs.length?`<section class="panel"><h2>Facturi</h2><div class="rows">${invs.map(i=>`<div class="row"><span class="t">${esc(invCode(i))}</span><span class="grow small muted">${fmtDate(i.date)}</span><span class="money">${fmtMoney(invTotals(i).total)}</span>${invChip(i)}</div>`).join('')}</div></section>`:''}`;
 }
 if(CP.tab==='prog'){
  const types=[['filmare',ET.filmare.name],['intalnire',ET.intalnire.name]];const slots=cpSlots(d,CP.type);
  body=`<section class="panel"><h2>Cere o programare</h2><p class="muted small">Intervalele libere vin direct din calendarul echipei ${esc(D.studio.nume)}. Alegi unul și cererea ajunge la ei imediat.</p>
   <div class="seg" role="group" aria-label="Tip">${types.map(([k,n])=>`<button data-a="cp-type" data-v="${k}" aria-pressed="${CP.type===k}">${esc(n)}</button>`).join('')}</div>
   <div class="cp-slots">${slots.map(s=>`<button class="cp-slot" data-a="cp-slot" data-date="${s.date}" data-start="${s.start}" data-end="${s.end}"><b>${esc(fmtDay(s.date))}</b><span>${s.start}–${s.end}</span></button>`).join('')||'<p class="muted small">Niciun interval liber în următoarele două săptămâni.</p>'}</div>
   <div class="field"><label for="cp-note">Detalii, dacă e nevoie</label><input type="text" id="cp-note" placeholder="ex. vrem și cadre afară, dacă e soare"></div></section>${reqList(['programare'])}`;
 }
 if(CP.tab==='cereri'){
  body=`<section class="panel"><h2>Trimite o cerere</h2><p class="muted small">În loc de WhatsApp: cererea ajunge la proiectul tău, cu tot istoricul.</p>
   <div class="field"><label for="cp-sub">Despre ce e</label><select id="cp-sub">${(isEv()?['Întrebare','Modificare de program','Echipament sau serviciu în plus','Altceva']:['Material nou','Modificare la un livrabil','Modificare de program','Întrebare']).map(x=>`<option>${esc(x)}</option>`).join('')}</select></div>
   <div class="field"><label for="cp-text" class="req">Mesajul</label><textarea id="cp-text" style="min-height:90px" placeholder="Scrie aici ce ai nevoie"></textarea></div>
   <div class="actions"><button class="btn primary" data-a="cp-req">${ic('send')}Trimite cererea</button></div></section>${reqList(['cerere'])}`;
 }
 if(CP.tab==='feedback'){
  const done=p?p.deliverables.filter(x=>x.d).map(x=>x.t):r?(()=>{const c=(r.cycles||{})[curMonth()];return c?c.items.filter(it=>it.done>0).map(it=>it.t):[]})():[];
  const keys=[...done,p?`Proiectul ${p.name}`:`Luna ${monthLabel(curMonth())}`];
  body=`<section class="panel"><h2>Cum a ieșit?</h2><p class="muted small">O notă pe fiecare livrabil și pe tot proiectul. ${esc(D.studio.nume)} vede feedback-ul imediat.</p>
   <div class="rows">${keys.map((k,i)=>{const sent=mine.find(x=>x.kind==='feedback'&&x.item===k);const s=sent?sent.stars:(CP.stars[i]||0);return`<div class="cp-fb"><div class="ti">${esc(k)}</div><div class="cp-stars" role="group" aria-label="Nota pentru ${esc(k)}">${[1,2,3,4,5].map(n=>`<button data-a="cp-star" data-i="${i}" data-n="${n}" aria-pressed="${n<=s}" aria-label="${n} din 5" ${sent?'disabled':''}>${n<=s?'★':'☆'}</button>`).join('')}</div>${sent?`<span class="chip ship">Trimis</span>`:`<div class="notebox"><input type="text" id="cp-c-${i}" placeholder="Un comentariu, opțional" aria-label="Comentariu pentru ${esc(k)}"><button class="btn sm" data-a="cp-fb" data-i="${i}" data-k="${esc(k)}">Trimite</button></div>`}</div>`}).join('')}</div></section>`;
 }
 const tabs=[['proiect','Proiectul meu'],['prog','Programări'],['cereri','Cereri'],['feedback','Feedback']];
 $('#portal').innerHTML=`<div class="demo-bar"><span>Previzualizare: <b>portalul clienților</b>, o funcție în dezvoltare</span><span class="actions"><select id="cp-who" aria-label="Vezi ca">${cpDeals().map(x=>`<option value="${x.id}" ${x.id===d.id?'selected':''}>Vezi ca ${esc(x.company)}</option>`).join('')}</select><button class="btn sm" data-a="cp-exit">Înapoi la aplicație</button></span></div>
 <header class="pt-h"><div class="brand">${brandOf(D).logo?brandLogoHTML(D):`<span style="font:700 21px/1.1 var(--f-display);letter-spacing:-.02em">${esc(D.studio.nume)}</span>`}</div><div class="pt-user"><span class="av sm" style="background:var(--ab-buoy)">${esc(initials(d.company))}</span><span>${esc(d.company)}</span></div></header>
 <div><p class="eyebrow">${esc(D.studio.nume)} · portalul clienților</p><h1>Bună, ${esc(first)}</h1><p class="sub">Tot ce ține de colaborarea cu ${esc(D.studio.nume)}, într-un singur loc: proiectul, programările, cererile și feedback-ul.</p></div>
 <div class="tabs" role="tablist">${tabs.map(([k,n])=>`<button role="tab" aria-selected="${CP.tab===k}" data-a="cp-tab" data-tab="${k}">${n}</button>`).join('')}</div>
 <div style="display:grid;gap:16px">${body}</div><footer style="display:flex;justify-content:center;padding:8px 0 24px">${poweredHTML()}</footer>`;
}
function cpAdd(o){const d=deal(CP.dealId);D.clientReqs=D.clientReqs||[];const x=Object.assign({id:uid(),dealId:d.id,at:new Date().toISOString(),status:'nou'},o);D.clientReqs.push(x);
 addTimeline(d,`Din portalul clienților: ${o.kind==='programare'?`cerere de programare pe ${fmtDay(o.slot.date)}, ${o.slot.start}`:o.kind==='feedback'?`feedback ${o.stars}/5 pentru ${o.item}`:o.sub}`);return x}
function demoClientAlerts(){return(D.clientReqs||[]).filter(x=>x.status==='nou'&&deal(x.dealId)).map(x=>{const d=deal(x.dealId);
 if(x.kind==='programare')return{sev:'info',title:`${d.company} cere ${x.type==='intalnire'?'o întâlnire':isEv()?'un eveniment':'o filmare'}: ${fmtDay(x.slot.date).toLowerCase()}, ${x.slot.start}`,text:`Din portalul clienților${x.text?` · ${x.text}`:''}`,btn:'Confirmă',a:'creq-ok',id:x.id};
 if(x.kind==='feedback')return{sev:'info',title:`${d.company}: ${x.stars}/5 pentru ${x.item}`,text:x.text||'Fără comentariu',btn:'Am văzut',a:'creq-ok',id:x.id};
 return{sev:'warn',title:`Cerere de la ${d.company}: ${x.sub}`,text:x.text,btn:'Rezolvat',a:'creq-ok',id:x.id}})}
const DEMO_A={
 'cp-tab':ds=>{CP.tab=ds.tab;cpRender()},
 'cp-type':ds=>{CP.type=ds.v;cpRender()},
 'cp-exit':()=>{CP=null;$('#portal').hidden=true;$('#app').hidden=false;render();window.scrollTo(0,0)},
 'cp-slot':ds=>{const n=($('#cp-note')||{}).value||'';cpAdd({kind:'programare',type:CP.type,slot:{date:ds.date,start:ds.start,end:ds.end},text:n.trim()});cpRender();toast(`Cererea a ajuns la ${D.studio.nume}`,['O vezi în aplicație, în Azi, cu butonul Confirmă'],'Demo',6000)},
 'cp-req':()=>{const tx=($('#cp-text').value||'').trim();if(!tx){toast('Scrie mesajul');$('#cp-text').focus();return}cpAdd({kind:'cerere',sub:$('#cp-sub').value,text:tx});cpRender();toast(`Cererea a ajuns la ${D.studio.nume}`,['Apare în Azi și în istoricul clientului'],'Demo',6000)},
 'cp-star':ds=>{CP.stars[ds.i]=+ds.n;cpRender()},
 'cp-fb':ds=>{const s=CP.stars[ds.i]||0;if(!s){toast('Alege o notă de la 1 la 5');return}const c=(($('#cp-c-'+ds.i)||{}).value||'').trim();cpAdd({kind:'feedback',item:ds.k,stars:s,text:c});cpRender();toast('Mulțumim pentru feedback!',[`${D.studio.nume} îl vede imediat`],'Demo',5000)},
 'creq-ok':ds=>{const x=(D.clientReqs||[]).find(r=>r.id===ds.id);if(!x)return;const d=deal(x.dealId);
  if(x.kind==='programare'){const pj=d.projectId&&proj(d.projectId),rt=d.retainerId&&ret(d.retainerId);D.events.push({id:uid(),title:`${ET[x.type].name}: ${d.company}`,type:x.type,date:x.slot.date,start:x.slot.start,end:x.slot.end,people:cpTeam(d),loc:x.type==='intalnire'?'Online':(pj?pj.loc:rt?rt.loc:D.locations[0]),projectId:pj?pj.id:'',retainerId:rt?rt.id:'',dealId:d.id,notes:x.text?`Din portalul clienților: ${x.text}`:'Cerută din portalul clienților.',shootType:'',isNew:true});x.status='confirmat';UI.flash=true;toast('Programarea e în calendar',[`${fmtDay(x.slot.date)}, ${x.slot.start} · clientul vede confirmarea în portal`])}
  else{x.status=x.kind==='feedback'?'vazut':'rezolvat';toast(x.kind==='feedback'?'Feedback marcat ca văzut':'Cerere rezolvată',['Clientul vede starea în portal'])}
  render()}
};
document.addEventListener('change',e=>{if(e.target&&e.target.id==='cp-who'&&CP){CP.dealId=e.target.value;CP.tab='proiect';CP.stars={};cpRender()}});
