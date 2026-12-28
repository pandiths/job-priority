// Interview prep page. Content: prep/*.json, put into the page as #prepBank by tools/build_prep.py (edit this file, then run it).
// Progress lives in the study table through /api/study: "pb-<task>" = task done, "ps-<task>" = review again,
// "pd-<YYYY-MM-DD>-<round>" = that round's daily block was done on that day.
const BANK=(()=>{try{return JSON.parse($("#prepBank").textContent)}catch{return{v:"",rounds:{},companies:{companies:[]}}}})();
// The content is private (data/prep_bank.json, written by tools/build_prep.py) and comes from the server, not the page.
fetch("/api/prep_bank").then(r=>r.json()).then(d=>{if(d&&d.rounds){Object.assign(BANK,d);if(["prep","learn"].includes(view))render()}}).catch(()=>{});
const P_NAME={dsa:"DSA coding",aicode:"AI-assisted coding",sysdesign:"System design",mldesign:"ML / LLM design",mlconcepts:"ML concepts",behavioral:"Behavioral"};
const P_ORDER=Object.keys(P_NAME);
const P_DAILY=[["dsa",2,45],["mlconcepts",6,15],["behavioral",1,10]];   // every day: round, tasks, minutes
const P_ROTATE=["sysdesign","mldesign","aicode"];                        // one unit a day, in turn
const P_BLOCKS=P_DAILY.length+1;
let pTab=store.get("prepTab","today"),pOpen=new Set(),pCoQ="",pT={r:null,m:0,end:0,h:null};
const pRound=id=>BANK.rounds[id],pUnits=id=>pRound(id)?.units||[],pTasks=id=>pUnits(id).flatMap(u=>u.tasks);
const pDid=t=>done.has("pb-"+t.id),pDay=(d=new Date())=>`${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,"0")}-${String(d.getDate()).padStart(2,"0")}`;
const pMark=async(id,on)=>{on?done.add(id):done.delete(id);await post("/api/study",{id,done:on})};
const pFind=id=>{for(const r of P_ORDER)for(const u of pUnits(r))for(const t of u.tasks)if(t.id==id)return{r,u,t};return null};
const pIsCode=s=>/^\s*(def |import |from \w+ import |class \w+|for \w+ in |while |return |    \S)/m.test(s||"");

// Today's set is fixed the first time the page is opened that day, so ticking a task doesn't pull in the next one.
function pPlan(){const day=pDay();let p=null;try{p=JSON.parse(store.get("prepPlan","null"))}catch{}
 if(p&&p.day==day&&p.v==BANK.v)return p;
 const dayN=Math.floor(new Date(day+"T12:00").getTime()/864e5),blocks=[];
 for(const [r,n,m] of P_DAILY){const left=pTasks(r).filter(t=>!pDid(t));if(left.length)blocks.push({r,m,ids:left.slice(0,n).map(t=>t.id)})}
 for(let k=0;k<P_ROTATE.length;k++){const r=P_ROTATE[(dayN+k)%P_ROTATE.length],u=pUnits(r).find(u=>u.tasks.some(t=>!pDid(t)));if(u){blocks.push({r,m:u.minutes||40,ids:u.tasks.filter(t=>!pDid(t)).map(t=>t.id)});break}}
 p={day,v:BANK.v,blocks};store.set("prepPlan",JSON.stringify(p));return p}
const pBlocksOn=day=>[...done].filter(i=>i.startsWith("pd-"+day+"-")).length;
function pStreak(need){let n=0;const d=new Date();if(pBlocksOn(pDay(d))>=need)n++;for(;;){d.setDate(d.getDate()-1);if(pBlocksOn(pDay(d))>=P_BLOCKS)n++;else break}return n}

function pFold(key,label,text,cls){const d=el("details","pf"+(cls?" "+cls:"")),s=el("summary",null,label);d.open=pOpen.has(key);d.ontoggle=()=>{d.open?pOpen.add(key):pOpen.delete(key)};d.append(s,el(pIsCode(text)?"pre":"p",null,text));return d}
function pLink(text,url){if(!/^https?:\/\//.test(url||""))return el("span",null,text);const a=el("a",null,text);a.href=url;a.target="_blank";a.rel="noopener";return a}
function pTaskRow(t,blk){const r=el("div","pt"+(pDid(t)?" done":"")),cb=el("input"),bx=el("div","tx"),hd=el("div","th"),rv=done.has("ps-"+t.id);cb.type="checkbox";cb.checked=pDid(t);cb.setAttribute("aria-label","Done: "+t.text);
 cb.onchange=async()=>{await pMark("pb-"+t.id,cb.checked);if(blk&&cb.checked&&blk.ids.every(i=>done.has("pb-"+i)))await pMark("pd-"+pDay()+"-"+blk.r,true);render()};
 hd.append(pLink(t.text,t.url));if(t.level)hd.append(el("span","lv "+t.level,t.level));bx.append(hd);
 if(t.hint)bx.append(pFold("h-"+t.id,"Hint",t.hint));if(t.answer)bx.append(pFold("a-"+t.id,"Answer",t.answer));
 const st=el("button","star"+(rv?" on":""),rv?"★ Review again":"☆ Review again");st.title="Keep this on your review list";st.onclick=async()=>{await pMark("ps-"+t.id,!rv);render()};
 r.append(cb,bx,st);return r}
const pTimerLabel=(r,m)=>{if(pT.r!=r)return`Start ${m}-min timer`;const s=Math.max(0,Math.round((pT.end-Date.now())/1000));return s?`${Math.floor(s/60)}:${String(s%60).padStart(2,"0")} left · stop`:"Time is up · reset"};
function pTimerBtn(r,m){const b=el("button",null,pTimerLabel(r,m));b.dataset.timer=r;b.onclick=()=>{clearInterval(pT.h);pT=pT.r==r?{r:null,m:0,end:0,h:null}:{r,m,end:Date.now()+m*6e4,h:setInterval(()=>{const x=document.querySelector(`[data-timer="${pT.r}"]`);if(x)x.textContent=pTimerLabel(pT.r,pT.m);if(Date.now()>=pT.end)clearInterval(pT.h)},1000)};render()};return b}

function pToday(b){const plan=pPlan(),day=plan.day,need=Math.min(P_BLOCKS,plan.blocks.length)||P_BLOCKS,doneN=plan.blocks.filter(k=>done.has("pd-"+day+"-"+k.r)).length,all=P_ORDER.flatMap(pTasks),kp=el("div","kp");
 for(const [v,l] of [[pStreak(need)+(pStreak(need)==1?" day":" days"),"streak (all blocks done)"],[`${doneN} / ${plan.blocks.length}`,"blocks done today"],[`${plan.blocks.reduce((n,k)=>n+k.m,0)} min`,"today's plan"],[`${all.filter(pDid).length} / ${all.length}`,"all tasks done"]]){const d=el("div");d.append(el("b",null,String(v)),el("span",null,l));kp.append(d)}
 const strip=el("div","strip");strip.setAttribute("aria-label","Last 14 days");for(let i=13;i>=0;i--){const d=new Date();d.setDate(d.getDate()-i);const n=pBlocksOn(pDay(d)),c=el("div","d"+(n>=P_BLOCKS?" full":n?" part":"")+(i==0?" now":""));c.title=`${d.toLocaleDateString(undefined,{weekday:"short",month:"short",day:"numeric"})}: ${n} of ${P_BLOCKS} blocks`;c.textContent=d.getDate();strip.append(c)}
 b.append(kp,strip,el("div","rule","The rule for every block: timer on, talk out loud, no hint for the first third of the time. Tick each task when you finish it. A day counts when all blocks are ticked."));
 if(!plan.blocks.length)b.append(el("div","empty","No prep content is loaded yet, or everything is done."));
 for(const k of plan.blocks){const R=pRound(k.r),ok=done.has("pd-"+day+"-"+k.r),s=el("section","blk"+(ok?" ok":"")),h=el("div","bh"),tl=el("div"),items=k.ids.map(pFind).filter(Boolean),u=items[0]?.u;
  tl.append(el("h3",null,`${P_NAME[k.r]} · ${k.m} min`),el("div","sub",u?(P_DAILY.some(x=>x[0]==k.r)?`From: ${u.title}`:`Unit: ${u.title}`):""));
  const db=el("button",ok?"primary":"",ok?"✓ Done today":"Mark block done");db.onclick=async()=>{await pMark("pd-"+day+"-"+k.r,!ok);render()};
  const go=el("button",null,"Open round");go.onclick=()=>{pTab=k.r;store.set("prepTab",k.r);if(u)pOpen.add("u-"+u.id);render()};h.append(tl,pTimerBtn(k.r,k.m),go,db);s.append(h);
  if(R?.framework?.length)s.append(pFold("fw-"+k.r,"Routine for this round",R.framework.map(f=>`${f.step}${f.minutes?` (${f.minutes} min)`:""}: ${f.detail}`).join("\n")));
  if(u?.learn)s.append(pFold("l-"+u.id,"Read first: "+u.title,u.learn+(u.code?"\n\n"+u.code:"")));
  for(const x of items)s.append(pTaskRow(x.t,k));b.append(s)}
 const rev=[...done].filter(i=>i.startsWith("ps-")).map(i=>pFind(i.slice(3))).filter(Boolean);
 if(rev.length){const s=el("section","blk");s.append(el("h3",null,`Review again (${rev.length})`),el("div","sub","Tasks you starred. Redo one when a block finishes early; unstar it once it feels easy."));for(const x of rev)s.append(pTaskRow(x.t));b.append(s)}}

function pRoundPage(b,id){const R=pRound(id);if(!R){b.append(el("div","empty","Content for this round is not loaded yet."));return}
 const ts=pTasks(id),n=ts.filter(pDid).length,pr=el("div","prog"),f=el("div");f.style.width=(ts.length?100*n/ts.length:0)+"%";pr.append(f);b.append(el("div","sub",`${n} of ${ts.length} tasks done · ${R.units.length} units`),pr);
 const F=R.format||{},fc=el("section","blk");fc.append(el("h3",null,"The round today"),el("p","tx",F.what||""));if(F.length)fc.append(el("div","sub","Length: "+F.length));
 for(const [k,l] of [["scored_on","You are scored on"],["changed_2026","What changed in 2025-2026"]])if(F[k]?.length){fc.append(el("h4",null,l));const ul=el("ul");for(const x of F[k])ul.append(el("li",null,x));fc.append(ul)}b.append(fc);
 if(R.framework?.length){const s=el("section","blk"),ol=el("ol","fw");s.append(el("h3",null,"Routine: do it this way every time"));for(const x of R.framework){const li=el("li");li.append(el("b",null,x.step+(x.minutes?` · ${x.minutes} min`:"")),el("span",null,x.detail));ol.append(li)}s.append(ol);b.append(s)}
 if(R.cheats?.length){const s=el("section","blk");s.append(el("h3",null,"Quick cards"));for(const [i,c] of R.cheats.entries())s.append(pFold(`c-${id}-${i}`,c.title,c.body));b.append(s)}
 const us=el("section","blk");us.append(el("h3",null,"Units, in study order"));
 for(const u of R.units){const d=el("details","unit"),sm=el("summary"),m=u.tasks.filter(pDid).length;sm.append(el("span",null,u.title),el("span","ct"+(m==u.tasks.length?" all":""),`${m} / ${u.tasks.length}${u.minutes?` · ${u.minutes} min`:""}`));d.open=pOpen.has("u-"+u.id);d.ontoggle=()=>{d.open?pOpen.add("u-"+u.id):pOpen.delete("u-"+u.id)};d.append(sm);
  if(u.learn)d.append(el("p","tx",u.learn));if(u.code)d.append(el("pre",null,u.code));for(const t of u.tasks)d.append(pTaskRow(t));us.append(d)}b.append(us);
 if(R.mistakes?.length){const s=el("section","blk"),ul=el("ul");s.append(el("h3",null,"How people fail this round"));for(const x of R.mistakes)ul.append(el("li",null,x));s.append(ul);b.append(s)}
 if(R.sources?.length){const d=el("details","pf"),ul=el("ul");d.append(el("summary",null,`Sources (${R.sources.length})`));for(const x of R.sources){const li=el("li");li.append(pLink(x.title||x.url,x.url));ul.append(li)}d.append(ul);b.append(d)}}

function pCompanies(b){const cs=BANK.companies?.companies||[],s=el("input"),box=el("div");s.placeholder="Search company";s.setAttribute("aria-label","Search company");s.value=pCoQ;s.className="cosearch";
 const draw=()=>{const lq=pCoQ.toLowerCase(),a=cs.filter(c=>!lq||c.company.toLowerCase().includes(lq));box.replaceChildren(...(a.length?a.map(c=>{const d=el("details","unit"),sm=el("summary");sm.append(el("span",null,c.company),el("span","ct conf-"+c.confidence,(c.confidence||"low")+" confidence"));d.open=pOpen.has("co-"+c.company)||a.length==1;d.ontoggle=()=>{d.open?pOpen.add("co-"+c.company):pOpen.delete("co-"+c.company)};d.append(sm);
   if(c.stages?.length){const ol=el("ol","fw");for(const x of c.stages){const li=el("li");li.append(el("b",null,x.name),el("span",null,x.detail));ol.append(li)}d.append(ol)}
   for(const [k,l] of [["ml_difference","ML / AI engineer loop"],["ai_tools","AI tools in coding rounds"],["in_person","In person"]])if(c[k]){const p=el("p","tx");p.append(el("b",null,l+": "),document.createTextNode(c[k]));d.append(p)}
   for(const [k,l] of [["distinctive","What is distinctive"],["prepare_first","Prepare these first"]])if(c[k]?.length){d.append(el("h4",null,l));const ul=el("ul");for(const x of c[k])ul.append(el("li",null,x));d.append(ul)}
   if(c.confidence_why)d.append(el("div","sub","How sure: "+c.confidence_why));if(c.sources?.length){const p=el("div","sub srcs");p.append("Sources: ");c.sources.forEach((x,i)=>{if(i)p.append(" · ");p.append(pLink(x.title||x.url,x.url))});d.append(p)}return d}):[el("div","empty",cs.length?"No company matches.":"Company loops are not loaded yet.")]))};
 s.oninput=()=>{pCoQ=s.value;draw()};b.append(el("div","sub","Reported interview loops. Formats change and differ by team, so confirm with your recruiter. Low confidence means only anonymous candidate reports were found."),s,box);draw()}

function prep(){const w=el("div","prep pp"),b=el("div","pwrap");w.append(b);b.append(el("h2",null,"Interview prep"));
 const sw=el("div","switch");sw.setAttribute("role","group");sw.setAttribute("aria-label","Section");
 for(const [k,l] of [["today","Today"],...P_ORDER.map(r=>[r,P_NAME[r]]),["companies","Company loops"]]){const ts=P_NAME[k]?pTasks(k):null,x=el("button",pTab==k?"on":"",l+(ts&&ts.length?` ${ts.filter(pDid).length}/${ts.length}`:""));x.setAttribute("aria-pressed",pTab==k);x.onclick=()=>{pTab=k;store.set("prepTab",k);render()};sw.append(x)}b.append(sw);
 if(pTab=="today")pToday(b);else if(pTab=="companies")pCompanies(b);else pRoundPage(b,pTab);return w}
