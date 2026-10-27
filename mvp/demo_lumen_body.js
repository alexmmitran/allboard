/* =========================================================
   Demo pentru investitori: Lumen Studio, o firmă fictivă.
   Toate datele sunt inventate și se generează relativ la ziua de azi.
   ========================================================= */
const DEMO=true;let DEMO_ADMIN=null;
function demoSeed(){
 D=migrate(freshData());
 const t=today(),cm=curMonth(),mk=n=>addMonths(cm,n),day=(k,dd)=>`${k}-${pad(dd)}`;
 Object.assign(D.studio,{nume:'Lumen Studio',firma:'LUMEN CREATIVE STUDIO SRL',cui:'DEMO 0001',regcom:'J00/000/2021',sediu:'Cluj-Napoca, Str. Fictivă nr. 12',reprezentant:'Ana Ilie',email:'hello@lumen.demo',telefon:'0700 000 000',gmail:'hello@lumen.demo',iban:'RO00 DEMO 0000 0000 0000 0000',banca:'Banca Demo',prefixContract:'LS-C',prefixProiect:'LS',serieFactura:'LS',platitorTva:true,cotaTva:21,termenPlata:'15'});
 D.locations=['Cluj-Napoca','București'];
 D.me='ana';
 D.team=[
  {id:'ana',name:'Ana Ilie',role:'Fondatoare și producătoare',loc:'Cluj-Napoca',cap:40,payType:'fix',rate:0},
  {id:'radu',name:'Radu Pop',role:'Videograf și editor',loc:'Cluj-Napoca',cap:40,payType:'proiect',rate:0},
  {id:'ioana',name:'Ioana Marin',role:'Editor video',loc:'București',cap:40,payType:'retainer',retFee:4000,retHours:'',retVideos:22},
  {id:'mihai',name:'Mihai Toma',role:'Videograf și pilot de dronă',loc:'Cluj-Napoca',cap:30,payType:'proiect',rate:0},
  {id:'dana',name:'Dana Cristea',role:'Fotografă',loc:'București',cap:20,payType:'fix',fixFee:3500}];
 D.team.forEach(m=>{m.login=slugLogin(m.name,D.team,m.id)});
 const price={reel:150,scurt:400,prezentare:1500,aftermovie:1200,interviu:350,foto:600,altele:300};D.rates.forEach(r=>{if(price[r.id]!=null)r.price=price[r.id]});
 const sp={eveniment:180,corporate:150,produs:140,social:120,drona:250,altele:120};D.shootRates.forEach(r=>{if(sp[r.id]!=null)r.price=sp[r.id]});
 const ago=n=>addDays(t,-n),stamp=s=>new Date(parseD(s).getTime()+10*3600e3).toISOString();
 const mkDeal=o=>{const d=Object.assign({id:uid(),company:'',cui:'',regcom:'',address:'',contact:'',email:'',phone:'',city:'Cluj-Napoca',value:0,service:'',deliverables:[],deadline:'',source:'Recomandare',notes:'',stage:'lead',stageAt:t,timeline:[],created:stamp(ago(30)),type:'proiect'},o);d.timeline.unshift({at:d.created,text:'Client adăugat',kind:''});D.deals.push(d);return d};
 // ---------- clienți ----------
 const zambet=mkDeal({company:'Clinica Zâmbet+',cui:'DEMO 1001',regcom:'J00/101/2018',address:'Cluj-Napoca, Bd. Exemplu 4',contact:'Dr. Irina Muntean',email:'irina@zambet.demo',phone:'0700 000 101',value:12500,service:'Film de prezentare și 6 reels pentru clinică',deliverables:['Film de prezentare 2 min','6 reels pentru social media','Set de fotografii cu echipa'],deadline:addDays(t,35),stage:'negociere',stageAt:ago(2),created:stamp(ago(12)),source:'Instagram',notes:'Vor să lanseze materialele la deschiderea noii săli de tratament.'});
 const carpatia=mkDeal({company:'Hotel Carpatia',cui:'DEMO 1002',regcom:'J00/102/2015',address:'Brașov, Str. Exemplu 8',contact:'Mihaela Rusu',email:'mihaela@carpatia.demo',city:'Cluj-Napoca',value:14000,service:'Film de prezentare hotel',deliverables:['Film de prezentare 3 min','Teaser 30 s','Reel Instagram','Set de fotografii camere'],stage:'castigat',stageAt:ago(40),created:stamp(ago(60))});
 const technova=mkDeal({company:'TechNova Solutions',cui:'DEMO 1003',regcom:'J00/103/2019',address:'București, Calea Exemplu 21',contact:'Andrei Vasile',email:'andrei@technova.demo',city:'București',value:9800,service:'Interviuri employer branding',deliverables:['3 interviuri montate','Film de prezentare employer branding'],stage:'castigat',stageAt:ago(75),created:stamp(ago(95))});
 const ecou=mkDeal({company:'Festivalul Ecou',cui:'DEMO 1004',regcom:'J00/104/2017',address:'Cluj-Napoca, Piața Exemplu 1',contact:'Victor Neagu',email:'victor@ecou.demo',value:18000,service:'Aftermovie Festivalul Ecou 2026',deliverables:['Aftermovie 3 min','4 reels de la festival'],stage:'castigat',stageAt:ago(20),created:stamp(ago(35)),source:'Recomandare'});
 const club=mkDeal({company:'Clubul Antreprenorilor Nord',cui:'DEMO 1005',regcom:'J00/105/2016',address:'Cluj-Napoca, Str. Exemplu 30',contact:'Sorina Lupu',email:'sorina@clubnord.demo',value:9000,service:'Aftermovie gala anuală',deliverables:['Aftermovie gala','Set de fotografii eveniment'],stage:'castigat',stageAt:ago(110),created:stamp(ago(130))});
 const brut=mkDeal({type:'abonament',company:'Brutăria Veche',cui:'DEMO 1006',regcom:'J00/106/2012',address:'Cluj-Napoca, Str. Exemplu 7',contact:'Paul Avram',email:'paul@brutaria.demo',fee:6000,months:12,startDate:day(mk(-5),'01'),service:'Conținut social media lunar',deliverables:['8 × Reels','1 × Zi de filmare','1 × Set de fotografii de produs'],stage:'castigat',stageAt:ago(160),created:stamp(ago(170))});
 const fit=mkDeal({type:'abonament',company:'FitZone',cui:'DEMO 1007',regcom:'J00/107/2020',address:'București, Str. Exemplu 15',contact:'Cristi Barbu',email:'cristi@fitzone.demo',city:'București',fee:4800,months:6,startDate:day(mk(-3),'01'),service:'Reels și video scurte lunare',deliverables:['6 × Reels','2 × Video scurt'],stage:'castigat',stageAt:ago(100),created:stamp(ago(110))});
 const casa=mkDeal({type:'abonament',company:'Casa Bună Imobiliare',cui:'DEMO 1008',regcom:'J00/108/2014',address:'Cluj-Napoca, Str. Exemplu 44',contact:'Laura Ene',email:'laura@casabuna.demo',fee:4200,months:6,startDate:day(mk(-1),'01'),service:'Video de prezentare pentru proprietăți',deliverables:['4 × Video prezentare proprietate','4 × Reels'],stage:'castigat',stageAt:ago(40),created:stamp(ago(50))});
 const teatru=mkDeal({company:'Teatrul Mic Studio',cui:'DEMO 1009',regcom:'J00/109/2011',address:'Cluj-Napoca, Str. Exemplu 3',contact:'Radu Matei',email:'radu@teatrumic.demo',value:16000,service:'Trailere pentru stagiunea nouă',deliverables:['3 trailere de spectacol','Spot de stagiune 60 s'],stage:'castigat',stageAt:ago(150),created:stamp(ago(165))});
 const vino=mkDeal({company:'Vinoteca Dealu Mare',contact:'George Stoica',email:'george@vinoteca.demo',city:'București',value:7600,service:'Spot de prezentare și fotografii de produs',stage:'oferta',stageAt:ago(5),created:stamp(ago(9))});
 mkDeal({company:'Editura Pagina',contact:'Oana Pavel',email:'oana@pagina.demo',value:5200,service:'Trailere pentru 4 cărți noi',stage:'oferta',stageAt:ago(1),created:stamp(ago(6)),source:'Site'});
 mkDeal({company:'Atelier Lemnaria',contact:'Bogdan Iancu',email:'bogdan@lemnaria.demo',value:6000,service:'Video de brand pentru atelierul de mobilă',stage:'lead',stageAt:ago(2),created:stamp(ago(2)),source:'LinkedIn'});
 mkDeal({type:'abonament',company:'Cafeneaua Boabe',contact:'Sara Dinu',email:'sara@boabe.demo',fee:1800,months:6,service:'Reels lunare',stage:'pierdut',stageAt:ago(25),created:stamp(ago(45)),notes:'Au ales să facă intern, revenim în primăvară.'});
 mkDeal({company:'Asociația Verde Urban',contact:'Matei Popa',email:'matei@verdeurban.demo',value:4500,service:'Documentar scurt despre grădini urbane',stage:'lead',stageAt:t,created:stamp(t),source:'Formular site'});
 // ---------- proiecte ----------
 const proj=(d,o)=>{const p=createProject(Object.assign({name:d.service,client:d.company,dealId:d.id,budget:d.value,loc:d.city==='București'?'București':'Cluj-Napoca'},o));d.projectId=p.id;return p};
 const p5=proj(teatru,{phase:'livrat',team:['ana','radu','mihai'],due:ago(118),deliveredAt:ago(120),deliverables:[{t:'Trailer spectacol 1',d:true,doneAt:ago(132),editor:'radu',vtype:'scurt'},{t:'Trailer spectacol 2',d:true,doneAt:ago(128),editor:'radu',vtype:'scurt'},{t:'Trailer spectacol 3',d:true,doneAt:ago(125),editor:'radu',vtype:'scurt'},{t:'Spot de stagiune 60 s',d:true,doneAt:ago(121),editor:'radu',vtype:'scurt'}],rev:{used:1,max:2}});
 const p4=proj(club,{phase:'livrat',team:['ana','radu','dana'],due:ago(80),deliveredAt:ago(82),deliverables:[{t:'Aftermovie gala',d:true,doneAt:ago(83),editor:'radu',vtype:'aftermovie'},{t:'Set de fotografii eveniment',d:true,doneAt:ago(86),editor:'dana',vtype:'foto'}],rev:{used:1,max:2}});
 const p2=proj(technova,{phase:'livrat',team:['ana','radu','mihai'],due:ago(35),deliveredAt:ago(36),deliverables:[{t:'Interviu CTO',d:true,doneAt:ago(44),editor:'radu',vtype:'interviu'},{t:'Interviu HR',d:true,doneAt:ago(43),editor:'radu',vtype:'interviu'},{t:'Interviu echipa de produs',d:true,doneAt:ago(41),editor:'radu',vtype:'interviu'},{t:'Film de prezentare employer branding',d:true,doneAt:ago(37),editor:'radu',vtype:'prezentare'}],rev:{used:2,max:2}});
 const p1=proj(carpatia,{phase:'montaj',team:['ana','radu','mihai','dana'],due:addDays(t,9),deliverables:[{t:'Film de prezentare 3 min',d:false,editor:'radu',vtype:'prezentare'},{t:'Teaser 30 s',d:false,editor:'radu',vtype:'scurt'},{t:'Reel Instagram',d:true,doneAt:ago(2),editor:'ioana',vtype:'reel'},{t:'Set de fotografii camere',d:true,doneAt:ago(6),editor:'dana',vtype:'foto'}],rev:{used:0,max:2},notes:'Clientul vrea accent pe spa și pe priveliștea din camere.'});
 const p3=proj(ecou,{phase:'filmare',team:['ana','radu','mihai','ioana'],due:addDays(t,24),deliverables:[{t:'Aftermovie 3 min',d:false,editor:'radu',vtype:'aftermovie'},{t:'Reel festival · ziua 1',d:false,editor:'ioana',vtype:'reel'},{t:'Reel festival · ziua 2',d:false,editor:'ioana',vtype:'reel'},{t:'Reel festival · artiști',d:false,editor:'ioana',vtype:'reel'},{t:'Reel festival · public',d:false,editor:'ioana',vtype:'reel'}],rev:{used:0,max:2}});
 // ---------- abonamente lunare ----------
 const retain=(d,o)=>{const r=createRetainer(d,o);d.retainerId=r.id;return r};
 const r1=retain(brut,{team:['ana','ioana','mihai','dana'],loc:'Cluj-Napoca',items:[{t:'Reels',qty:8,editor:'ioana',vtype:'reel'},{t:'Zi de filmare',qty:1,editor:'',vtype:''},{t:'Set de fotografii de produs',qty:1,editor:'dana',vtype:'foto'}]});
 const r2=retain(fit,{team:['ana','ioana','radu'],loc:'București',items:[{t:'Reels',qty:6,editor:'ioana',vtype:'reel'},{t:'Video scurt',qty:2,editor:'radu',vtype:'scurt'}]});
 const r3=retain(casa,{team:['ana','radu','ioana'],loc:'Cluj-Napoca',items:[{t:'Video prezentare proprietate',qty:4,editor:'radu',vtype:'scurt'},{t:'Reels',qty:4,editor:'ioana',vtype:'reel'}]});
 [r1,r2,r3].forEach(r=>{ensureCycles(r);Object.entries(r.cycles).forEach(([k,c])=>{const past=k<cm;const lastDay=+lastDayOfMonth(k).slice(8);
  c.items.forEach((it,j)=>{const n=past?it.qty:Math.floor(it.qty*(r===r1?.6:r===r2?.5:.3));it.done=n;it.doneLog=Array.from({length:n},(_,i)=>{let dd=Math.min(lastDay,3+Math.round((i+1)*(lastDay-6)/(it.qty+1))+j);let ds=day(k,dd);if(ds>t)ds=t;return ds})});c.closed=past})});
 // ---------- calendar ----------
 const ev=(o)=>{const e=Object.assign({id:uid(),title:'',type:'filmare',date:t,start:'10:00',end:'12:00',people:[],loc:'Cluj-Napoca',projectId:'',retainerId:'',dealId:'',notes:'',shootType:''},o);D.events.push(e);return e};
 for(let n=-5;n<=0;n++){const k=mk(n);
  if(k>=monthKey(brut.startDate)){const dd=day(k,'09');if(dd<t||n<0)ev({title:'Zi de filmare · Brutăria Veche',date:dd,start:'08:00',end:'14:00',people:['mihai','ioana'],retainerId:r1.id,dealId:brut.id,shootType:'social'})}
  if(k>=monthKey(fit.startDate)){const dd=day(k,'14');if(dd<t)ev({title:'Filmare FitZone · antrenamente',date:dd,start:'07:00',end:'11:00',people:['radu'],loc:'București',retainerId:r2.id,dealId:fit.id,shootType:'social'})}
  if(k>=monthKey(casa.startDate)){const dd=day(k,'06');if(dd<t)ev({title:'Filmare proprietăți · Casa Bună',date:dd,start:'09:00',end:'15:00',people:['radu','mihai'],retainerId:r3.id,dealId:casa.id,shootType:'produs'})}}
 ev({title:'Filmare repetiții · Teatrul Mic',date:ago(140),start:'18:00',end:'22:00',people:['radu','mihai'],projectId:p5.id,dealId:teatru.id,shootType:'eveniment'});
 ev({title:'Filmare gala · Clubul Antreprenorilor',date:ago(95),start:'17:00',end:'23:00',people:['radu','mihai'],projectId:p4.id,dealId:club.id,shootType:'eveniment'});
 ev({title:'Interviuri TechNova · ziua 1',date:ago(55),start:'09:00',end:'16:00',people:['radu','mihai'],loc:'București',projectId:p2.id,dealId:technova.id,shootType:'corporate'});
 ev({title:'Filmare Hotel Carpatia',date:ago(12),start:'07:00',end:'17:00',people:['radu','mihai'],projectId:p1.id,dealId:carpatia.id,shootType:'corporate'});
 ev({title:'Cadre aeriene Hotel Carpatia',date:ago(11),start:'07:00',end:'09:00',people:['mihai'],projectId:p1.id,dealId:carpatia.id,shootType:'drona'});
 ev({title:'Filmare Brutăria Veche · produse noi',date:t,start:'09:00',end:'13:00',people:['mihai','ioana'],retainerId:r1.id,dealId:brut.id,shootType:'social'});
 ev({title:'Întâlnire ofertă · Vinoteca Dealu Mare',type:'intalnire',date:t,start:'15:00',end:'16:00',people:['ana'],loc:'Online',dealId:vino.id});
 ev({title:'Montaj film de prezentare · Carpatia',type:'montaj',date:addDays(t,1),start:'10:00',end:'18:00',people:['radu'],projectId:p1.id});
 ev({title:'Filmare Festivalul Ecou · ziua 1',date:addDays(t,2),start:'14:00',end:'23:00',people:['radu','mihai'],projectId:p3.id,dealId:ecou.id,shootType:'eveniment',notes:'Acces backstage de la ora 13:00. Ecusoanele se ridică de la intrarea B.'});
 ev({title:'Cadre aeriene Festivalul Ecou',date:addDays(t,2),start:'19:00',end:'21:00',people:['mihai'],projectId:p3.id,dealId:ecou.id,shootType:'drona'});
 ev({title:'Filmare Festivalul Ecou · ziua 2',date:addDays(t,3),start:'14:00',end:'23:00',people:['radu','mihai'],projectId:p3.id,dealId:ecou.id,shootType:'eveniment'});
 ev({title:'Ședință foto echipa · Clinica Zâmbet+',type:'intalnire',date:addDays(t,4),start:'11:00',end:'12:00',people:['ana','dana'],dealId:zambet.id,notes:'Discuție despre ofertă și calendar.'});
 ev({title:'Filmare FitZone · clase de grup',date:addDays(t,5),start:'07:00',end:'11:00',people:['radu'],loc:'București',retainerId:r2.id,dealId:fit.id,shootType:'social'});
 ev({title:'Livrare Hotel Carpatia',type:'livrare',date:addDays(t,8),start:'12:00',end:'13:00',people:['ana'],projectId:p1.id});
 ev({title:'Montaj reels · Brutăria Veche',type:'montaj',date:addDays(t,1),start:'09:00',end:'13:00',people:['ioana'],loc:'București',retainerId:r1.id});
 // ---------- contracte ----------
 const tpl=id=>D.tplContracts.find(x=>x.id===id)||D.tplContracts[0];
 const contract=(d,tid,status,date)=>{const tp=tpl(tid);const number=nextContractNo();D.seq.contract++;const f=fields(d,{'contract.numar':number,'contract.data':fmtDot(date)});
  const c={id:uid(),number,tplId:tp.id,tplName:tp.name,main:!!tp.main,dealId:d.id,status,date,sentAt:date,signedAt:status==='semnat'?addDays(date,2):'',title:fillText(tp.title,f),text:fillText(tp.body,f)};D.contracts.push(c);d.timeline.unshift({at:stamp(date),text:`Contractul ${number} creat`,kind:''});return c};
 contract(teatru,'tc1','semnat',ago(152));contract(club,'tc1','semnat',ago(112));contract(brut,'tc5','semnat',ago(158));contract(technova,'tc1','semnat',ago(77));contract(fit,'tc5','semnat',ago(98));contract(carpatia,'tc1','semnat',ago(42));contract(casa,'tc5','semnat',ago(38));contract(ecou,'tc1','semnat',ago(22));contract(ecou,'tc3','semnat',ago(22));
 // ---------- emailuri ----------
 const mail=(d,subject,tplName,date)=>D.emails.unshift({id:uid(),dealId:d.id,to:d.email,toName:d.contact,subject,tplName,at:stamp(date)});
 mail(carpatia,'Bun venit la bord, Hotel Carpatia!','Bun venit la bord',ago(40));mail(ecou,'Bun venit la bord, Festivalul Ecou!','Bun venit la bord',ago(20));mail(vino,'Oferta pentru spotul Vinoteca Dealu Mare','Ofertă',ago(5));mail(technova,'Materialele pentru Interviuri employer branding sunt gata','Livrare materiale',ago(36));
 // ---------- financiar ----------
 const inv=(d,o,pays)=>{const i=Object.assign({id:uid(),series:'LS',number:0,status:'emisa',payments:[],spv:true,created:new Date().toISOString(),dealId:d.id,client:clientSnap(d),vatRate:21,notes:''},o);i.due=i.due||addDays(i.date,15);(pays||[]).forEach(([amt,dt])=>i.payments.push({id:uid(),date:dt,amount:amt==='all'?invTotals(i).total:amt,method:'transfer',note:''}));D.invoices.push(i);return i};
 const rets=[[r1,brut],[r2,fit],[r3,casa]];
 for(let n=-5;n<=0;n++){const k=mk(n);rets.forEach(([r,d])=>{if(k<monthKey(r.start))return;const date=day(k,'02')>t?t:day(k,'02');const pay=n<0?(r===r2&&n===-1?[]:[['all',addDays(date,8+(n%3))]]):(r!==r3&&date<=ago(3)?[['all',addDays(date,6)>t?t:addDays(date,6)]]:[]);
  inv(d,{date,due:addDays(date,r===r3?30:15),kind:'abonament',source:{type:'retainer',id:r.id,month:k},lines:[{desc:`${r.name} · ${monthLabel(k)}`,qty:1,price:r.fee}]},pay)})}
 const projInv=(p,d,date,pct,label,paid)=>inv(d,{date,kind:'proiect',source:{type:'project',id:p.id,month:''},lines:[{desc:`${p.name} · ${label}`,qty:1,price:r2s(p.budget*pct)}]},paid?[['all',addDays(date,7)]]:[]);
 const r2s=v=>Math.round(v*100)/100;
 projInv(p5,teatru,ago(148),.5,'avans 50%',true);projInv(p5,teatru,ago(119),.5,'diferență la livrare',true);
 projInv(p4,club,ago(112),.5,'avans 50%',true);projInv(p4,club,ago(80),.5,'diferență la livrare',true);
 projInv(p2,technova,ago(76),.5,'avans 50%',true);projInv(p2,technova,ago(35),.5,'diferență la livrare',true);
 projInv(p1,carpatia,ago(41),.5,'avans 50%',true);
 projInv(p3,ecou,ago(21),.5,'avans 50%',true);
 D.invoices.sort((a,b)=>a.date.localeCompare(b.date)||a.client.company.localeCompare(b.client.company)).forEach((i,n)=>{i.number=n+1;if(i.date>=ago(4))i.spv=false});
 D.seq.invoice=D.invoices.length+1;
 // plăți către colaboratori: pentru lunile încheiate, exact cât arată decontul
 for(let n=-5;n<=-1;n++){const k=mk(n);D.team.filter(m=>m.id!==D.me).forEach((m,idx)=>{const due=payoutDue(m,k);if(due>0)D.payouts.push({id:uid(),pid:m.id,month:k,date:addDays(day(mk(n+1),'05'),idx),amount:due,ref:`${m.name.split(' ').map(w=>w[0]).join('')} ${pad(12+n)}`,method:'transfer',note:''})})}
 // cheltuieli
 for(let n=-5;n<=0;n++){const k=mk(n);[['Software și abonamente','Adobe Creative Cloud',380,'03'],['Chirie și utilități','Chirie studio Cluj',2500,'05'],['Contabilitate și juridic','Contabilitate',600,'10'],['Software și abonamente','Frame.io',150,'12'],['Transport și deplasări','Combustibil',420,'20']].forEach(([category,supplier,amount,dd])=>{const date=day(k,dd);if(date<=t)D.expenses.push({id:uid(),date,category,supplier,amount,note:''})})}
 D.expenses.push({id:uid(),date:day(mk(-2),'17'),category:'Echipament',supplier:'Lentilă 24-70 mm',amount:6800,note:'pentru filmările de eveniment'});
 D.expenses.push({id:uid(),date:day(mk(-1),'08'),category:'Marketing',supplier:'Reclame Meta',amount:800,note:''});
 // câmp propriu în contracte
 D.customFields=[{key:'camp.locatia_filmarii',label:'Locația filmării',def:''}];
