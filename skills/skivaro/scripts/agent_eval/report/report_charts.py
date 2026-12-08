"""Hero, charts and design tokens of the HTML report: CSS and JavaScript strings spliced into ``report_js``.

Same rules as ``report_js``: DOM only through ``h()`` / ``sv()`` (``textContent`` / text nodes, never ``innerHTML``), every
visible string through ``T(key)``, numbers from the escaped payload ``D`` (``D.charts`` holds the pre-aggregated chart data).
Charts are hand-written inline SVG or CSS bars: no library, no network. Each chart has a data-driven caption, a legend and a
text alternative (visible list rows with labels, or an ``aria-label`` plus a collapsible data table). A chart without data is not drawn.
"""

CSS = r'''
/* ---- design tokens: type scale 12/13/14/16/20/24, 4px spacing scale, three radii */
:root{--fs-xs:12px;--fs-sm:13px;--fs-md:14px;--fs-base:16px;--fs-lg:20px;--fs-xl:24px;
--lh-tight:1.3;--lh-base:1.5;--lh-loose:1.65;
--s1:4px;--s2:8px;--s3:12px;--s4:16px;--s5:24px;--s6:32px;--s7:48px;
--r-sm:4px;--r-md:8px;--r-lg:12px;--measure:72ch;--ctl:32px;
--c-critical:var(--bad);--c-high:var(--obs);--c-medium:var(--warn-line);--c-low:var(--ink);--c-info:var(--faint)}
.wrap{gap:var(--s4)}
.hint,.pb>p,.drawer-section p,.empty p,.opt-foot p,.cap{max-width:var(--measure)}
.num,.t td.n,.t th.n,.tok,.list-count,.list-meta.r{font-variant-numeric:tabular-nums}
.list-head .r,.list-row .r{text-align:right;justify-self:end}
.list-meta.r{display:flex;flex-wrap:wrap;justify-content:flex-end;align-items:center;gap:var(--s1)}
.path{font-family:var(--mono);overflow-wrap:anywhere}
/* ---- hero */
.hero{border:1px solid var(--line-in);border-radius:var(--r-lg);background:var(--lift);overflow:hidden}
.hero-main{display:flex;flex-direction:column;align-items:flex-start;gap:var(--s3);padding:var(--s5) var(--s5) var(--s4)}
.hero h1{margin:0;max-width:34em;font:600 var(--fs-xl)/var(--lh-tight) var(--sans);letter-spacing:-.015em;overflow-wrap:anywhere}
.hero-sub{margin:0;max-width:var(--measure);font-size:var(--fs-base);line-height:var(--lh-base);color:var(--muted)}
.hero-act{display:flex;flex-wrap:wrap;align-items:center;gap:var(--s3) var(--s4)}
.hero-act .btn{height:36px;padding:0 var(--s4);font-size:var(--fs-md)}
.hero-next{display:flex;flex-wrap:wrap;align-items:center;gap:var(--s2);margin:0;font-size:var(--fs-sm);color:var(--muted)}
.kpis{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));border-top:1px solid var(--line)}
.kpi{min-width:0;padding:var(--s3) var(--s5);border-right:1px solid var(--line)}.kpi:last-child{border-right:0}
.kpi>span{display:block;font-size:var(--fs-xs);line-height:16px;color:var(--muted)}
.kpi>b{display:block;margin:2px 0;font:500 var(--fs-xl)/32px var(--mono);font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
.kpi>small{display:block;font-size:var(--fs-xs);line-height:16px;color:var(--muted);overflow-wrap:anywhere}
.howto{border:1px solid var(--line);border-radius:var(--r-md);background:var(--lift);font-size:var(--fs-sm)}
.howto>summary{cursor:pointer;padding:var(--s2) var(--s4);color:var(--muted);font-weight:500}
.howto[open]>summary{border-bottom:1px solid var(--line);color:var(--fg)}
.howto ul{margin:0;padding:var(--s3) var(--s4) var(--s3) var(--s6);display:grid;gap:var(--s2);max-width:calc(var(--measure) + 48px);line-height:var(--lh-base)}
.cp-note{font-size:var(--fs-xs);color:var(--ok)}
.cp{width:var(--ctl);height:var(--ctl)}.cp .ic{width:14px;height:14px}
.pathrow{display:flex;align-items:flex-start;gap:var(--s2)}.pathrow>p{flex:1;min-width:0}
/* ---- chart cards */
.charts{align-items:start;display:grid;grid-template-columns:repeat(auto-fit,minmax(min(420px,100%),1fr));gap:var(--s4)}
.chart .pb{display:flex;flex-direction:column;gap:var(--s3)}
.cap{margin:0;font-size:var(--fs-md);line-height:var(--lh-base);color:var(--fg)}
.lgd{display:flex;flex-wrap:wrap;gap:var(--s1) var(--s4);margin:0;padding:0;list-style:none;font-size:var(--fs-xs);color:var(--muted)}
.lgd li{display:inline-flex;align-items:center;gap:6px}
.lgd b{font-weight:600;color:var(--fg);font-variant-numeric:tabular-nums}
.sw{display:inline-block;width:12px;height:12px;border-radius:3px;flex:none}
.sw.dash{background:none;border:1px dashed var(--faint)}
svg.sw-l{width:26px;height:12px;flex:none;overflow:visible}
.chart-data{font-size:var(--fs-xs)}.chart-data>summary{cursor:pointer;color:var(--muted);width:max-content}
.chart-data .tw{margin-top:var(--s2);border:1px solid var(--line);border-radius:var(--r-md)}
.s-critical{background:var(--c-critical)}.s-high{background:var(--c-high)}.s-medium{background:var(--c-medium)}.s-low{background:var(--c-low)}.s-info{background:var(--c-info)}
.hatch{background:repeating-linear-gradient(135deg,color-mix(in srgb,var(--faint) 70%,transparent) 0 3px,transparent 3px 7px);box-shadow:inset 0 0 0 1px var(--faint)}
.dotted{background:radial-gradient(circle,var(--faint) 1px,transparent 1.5px) 0 0/5px 5px;box-shadow:inset 0 0 0 1px var(--line-in)}
.brows{display:grid;gap:2px;margin:0;padding:0;list-style:none}
.brow{display:grid;grid-template-columns:minmax(92px,200px) minmax(0,1fr) minmax(52px,auto);align-items:center;gap:var(--s3);padding:3px var(--s2);border-radius:var(--r-sm);min-height:28px}
.brow.hl,.brow:hover{background:var(--hover)}
.blabel{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:var(--fs-sm);line-height:20px;border-radius:var(--r-sm)}
button.blabel:hover{text-decoration:underline}
.bval{font:var(--fs-xs)/16px var(--mono);font-variant-numeric:tabular-nums;text-align:right;white-space:nowrap;color:var(--muted)}
.bval b{color:var(--fg);font-weight:500}
.btrack{display:flex;height:16px;min-width:0;border-radius:3px;background:var(--subtle)}
.bfill{display:flex;gap:1px;height:100%;min-width:3px;border-radius:3px;overflow:hidden;transform-origin:left center}
.sg{display:block;flex:1 1 0;min-width:3px;height:100%;padding:0;border-radius:0}
.sg:hover,.sg:focus-visible{filter:brightness(1.18)}
.sg:focus-visible{outline-offset:-2px}
.est{background:var(--ink-2);box-shadow:inset 0 0 0 1px var(--ink)}
.est.hatch{background:repeating-linear-gradient(135deg,var(--ink-2) 0 3px,transparent 3px 7px)}
.btrack.na{background:none;border:1px dashed var(--line-in)}
.brow.band .btrack{background:none}
.brow.band .bfill{width:100%}
.seg-track{display:flex;gap:2px;height:28px;margin:0;padding:0;list-style:none}
.seg-track li{min-width:3px;display:flex}
.sgm{display:block;flex:1;height:100%;border-radius:var(--r-sm);padding:0}
button.sgm:hover,button.sgm:focus-visible{filter:brightness(1.15)}
.c-verified{background:var(--ok)}.c-inconclusive{background:var(--warn-line)}.c-regression{background:var(--bad)}.c-proposed{background:var(--ink)}
.c-rejected{background:repeating-linear-gradient(135deg,var(--bad) 0 3px,transparent 3px 7px);box-shadow:inset 0 0 0 1px var(--bad)}
.c-sk-no_edit_needed{background:color-mix(in srgb,var(--faint) 45%,transparent)}
.c-sk-over_budget{background:repeating-linear-gradient(135deg,color-mix(in srgb,var(--faint) 70%,transparent) 0 3px,transparent 3px 7px);box-shadow:inset 0 0 0 1px var(--faint)}
.c-sk-no_evidence{background:radial-gradient(circle,var(--faint) 1px,transparent 1.5px) 0 0/5px 5px;box-shadow:inset 0 0 0 1px var(--faint)}
[class*=c-sk-]:not(.c-sk-no_edit_needed):not(.c-sk-over_budget):not(.c-sk-no_evidence){background:color-mix(in srgb,var(--faint) 25%,transparent);box-shadow:inset 0 0 0 1px var(--faint)}
.c-not_analysed{background:none;box-shadow:inset 0 0 0 1px var(--line-in);border:1px dashed var(--faint)}
/* ---- SVG charts */
svg.cv{display:block;width:100%;height:auto;overflow:visible}
.cv text{font:var(--fs-xs) var(--sans);fill:var(--muted)}
.cv .cl{fill:var(--fg);font-size:var(--fs-sm)}.cv .cs{font-size:var(--fs-xs)}.cv .cv-v{fill:var(--fg);font-family:var(--mono);font-variant-numeric:tabular-nums}
.cv .na{fill:var(--muted);font-style:italic}
.cv .gl{stroke:var(--line-in);stroke-width:1}
.cv .tk{fill:var(--subtle)}
.cv .gbar{fill:var(--ink-2);stroke:var(--ink);stroke-width:1}
.cv .g-orig{fill:color-mix(in srgb,var(--faint) 40%,transparent);stroke:var(--faint)}
.cv .g-edit{fill:var(--ink-2);stroke:var(--ink)}
.cv .v-baseline{fill:color-mix(in srgb,var(--faint) 40%,transparent);stroke:var(--faint)}
.cv .wb{stroke:var(--lift);stroke-width:4;stroke-linecap:round}
.cv .wk{stroke:var(--fg);stroke-width:1.5;stroke-linecap:round}
.cv .dv-less{fill:var(--ok-bg);stroke:var(--ok)}.cv .dv-more{fill:var(--warn-bg);stroke:var(--obs)}.cv .dv-zero{stroke:var(--fg);stroke-width:1}
.cv .ln{fill:none;stroke-width:2}
.cv .ln-at{stroke:var(--ink)}.cv .ln-hat{stroke:var(--obs)}.cv .ln.sim{stroke-dasharray:5 4}
.cv .mk-at{fill:var(--ink);stroke:var(--ink);stroke-width:2}.cv .mk-hat{fill:var(--obs);stroke:var(--obs);stroke-width:2}
.cv .mk.sim{fill:var(--lift)}
.cv-ax{fill:var(--muted)}
.t th.n{font-family:var(--sans)}
.sw-l .ln{fill:none;stroke-width:2}.sw-l .ln-at{stroke:var(--ink)}.sw-l .ln-hat{stroke:var(--obs)}.sw-l .ln.sim{stroke-dasharray:4 3}
.sw-l .mk-at{fill:var(--ink)}.sw-l .mk-hat{fill:var(--obs)}.sw-l .mk.sim{fill:var(--lift);stroke-width:2}.sw-l .mk-at.sim{stroke:var(--ink)}.sw-l .mk-hat.sim{stroke:var(--obs)}
.t-better{fill:var(--ok)}.t-tied{fill:var(--faint)}.t-worse{fill:var(--bad)}
.drawer-section .chart-box{display:flex;flex-direction:column;gap:var(--s2);margin:var(--s3) 0 var(--s4)}
.drawer-section .chart-box>h4{margin:0;font:600 var(--fs-sm)/var(--lh-base) var(--sans)}
.drawer-section .chart-box .cap{font-size:var(--fs-sm)}
.facts.kv{display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:var(--s3) var(--s4)}
.facts.kv>span{display:flex;flex-direction:column;gap:2px;font-size:var(--fs-xs);line-height:16px}
.facts.kv b{margin:0;font-size:var(--fs-sm);line-height:20px;overflow-wrap:anywhere}
.drawer-path{display:flex;align-items:flex-start;gap:var(--s2)}.drawer-path p{flex:1}
.filterchip{display:inline-flex;align-items:center;gap:var(--s2);height:28px;padding:0 var(--s3);border:1px solid var(--ink-2);border-radius:var(--r-md);background:var(--ink-3);font-size:var(--fs-sm)}
.list-row.hl{background:var(--hover)}
@media (prefers-reduced-motion:no-preference){
.bfill,.sgm,.btrack>.est{animation:grow .25s ease-out both}
.cv .gbar,.cv .dv-less,.cv .dv-more{transform-box:fill-box;transform-origin:0 50%;animation:grow .25s ease-out both}
.cv .ln,.cv .mk{animation:fade .25s ease-out both}
.hero,.chart{animation:fade .2s ease-out both}
@keyframes grow{from{transform:scaleX(0)}to{transform:scaleX(1)}}
@keyframes fade{from{opacity:0}to{opacity:1}}}
@media (max-width:780px){
.hero-main{padding:var(--s4)}.hero h1{font-size:var(--fs-lg)}
.kpi{padding:var(--s3) var(--s4)}.kpi>b{font-size:var(--fs-lg)}
.brow{grid-template-columns:minmax(110px,170px) minmax(0,1fr) auto;gap:var(--s2)}
.charts{grid-template-columns:minmax(0,1fr)}}
@media (max-width:560px){.kpis{grid-template-columns:minmax(0,1fr)}.kpi{border-right:0;border-bottom:1px solid var(--line)}.kpi:last-child{border-bottom:0}.brow{grid-template-columns:minmax(96px,1fr) minmax(0,1fr) auto}}
@media (forced-colors:active){.sg,.sgm,.bfill{forced-color-adjust:none}.cv .gbar{stroke:CanvasText}}
'''

JS = r'''
// ------------------------------------------------------------------ hero, charts, copy
ICONS.copy=['M9 9h10v10H9z','M5 15V5h10'];
const SEVS=['critical','high','medium','low','info'];
const mid=(s,max)=>{s=String(s||'');max=max||40;if(s.length<=max)return s;const a=Math.ceil((max-1)*.4);return s.slice(0,a)+'\u2026'+s.slice(s.length-(max-1-a))};
const fit=(p,max)=>{const s=String(p||'').split(/[\\/]/).filter(Boolean);let out=s.length?s[s.length-1]:'';for(let i=s.length-2;i>=0;i--){const n=s[i]+'/'+out;if(n.length+2>max)break;out=n}return out===s.join('/')?(String(p).startsWith('/')?'/':'')+out:'\u2026/'+mid(out,max-2)};
const tail2=p=>{const s=String(p||'').split(/[\\/]/).filter(Boolean);return s.slice(-2).join('/')};
const fkey=t=>t?'f:'+encodeURIComponent(t):null;
function hl(scope,keys,on){const sel=scope+keys.filter(Boolean).map(k=>'[data-link~="'+k+'"]').join('');for(const e of document.querySelectorAll(sel))e.classList.toggle('hl',on)}
function linked(el,keys,fn){el.setAttribute('data-link',keys.filter(Boolean).join(' '));for(const [a,b] of [['mouseenter','mouseleave'],['focusin','focusout']]){el.addEventListener(a,()=>fn(true));el.addEventListener(b,()=>fn(false))}return el}
function toList(set,id,uset){Object.assign(fo,set);if(uset)Object.assign(uf,uset);uf.shown=15;render();const l=$(id||'opt-list');if(l){l.focus({preventScroll:true});l.scrollIntoView({block:'start',behavior:matchMedia('(prefers-reduced-motion:reduce)').matches?'auto':'smooth'})}}
function copyBtn(text){const note=h('span',{class:'cp-note','aria-live':'polite'}),b=h('button',{type:'button',class:'ibtn cp',title:T('copy.label'),'aria-label':T('copy.label')},ic('copy'));
b.addEventListener('click',async()=>{let ok=false;try{await navigator.clipboard.writeText(text);ok=true}catch(e){const t=h('textarea',{'aria-hidden':'true',style:'position:fixed;opacity:0'},text);document.body.append(t);t.select();try{ok=document.execCommand('copy')}catch(e2){}t.remove()}
note.textContent=T(ok?'copy.done':'copy.failed');setTimeout(()=>{note.textContent=''},1800)});
return h('span',{class:'pathrow'},b,note)}
function cmdCopy(k){return h('span',{class:'pathrow'},cmd(k),copyBtn(T(k)))}
const openItem=(it,trigger)=>openDrawer(rowFor(it.key)||trigger,it.key,it.p?proposalView(it.p):findingView(it),!!it.p);
function openTarget(t,trigger){const its=optItems().filter(i=>i.target===t||i.file===t),it=its.find(i=>i.p)||its.find(i=>i.tokens>0)||its[0];if(it)openItem(it,trigger)}
function openSkill(name,trigger){const U=D.usage,r=U&&usageSkills(U).find(x=>x.skill===name);if(r)openDrawer(trigger,'u:'+name,skillView(r,U))}
function itemName(it){if(it.p)return T('opt.edit',{kind:Tk('pkind.',it.p.kind)})+' \u2013 '+mid(tail2(it.p.path),40);
const t=ruleText(it.f,'t').s,s=it.target&&t.length<44?t+' ('+mid(short(it.target),32)+')':t;return s.length>100?s.slice(0,99)+'\u2026':s}
const legendOf=items=>h('ul',{class:'lgd'},items.map(([cls,text,n])=>h('li',{},h('i',{class:'sw '+cls}),text,n!=null?[' ',h('b',{},num(n))]:null)));
function chartCard(id,title,cap,body,legend,data){return h('section',{class:'panel chart','aria-labelledby':'ch-'+id},h('div',{class:'ph'},h('h2',{id:'ch-'+id},title)),h('div',{class:'pb'},h('p',{class:'cap'},cap),body,legend,data))}
function chartRow(list){const c=list.filter(Boolean);return c.length?h('div',{class:'charts'},c):null}
const dataTable=(cols,rows)=>h('details',{class:'chart-data'},h('summary',{},T('chart.data')),table(cols,rows));
// ---- hero: one sentence from the data, one next step, three tiles
function howTo(){return h('details',{class:'howto'},h('summary',{},T('how.title')),h('ul',{},...['claims','numbers','charts'].map(k=>h('li',{},h('b',{},T('how.'+k+'_h')),' ',T('how.'+k)))))}
function nextStep(n){const P=D.proposals;if(!n)return{};if(!P.length)return{nk:'cmd.improve',why:'hero.n_improve'};if(!P.some(p=>p.verify))return{nk:'cmd.verify',why:'hero.n_verify'};return served()?{why:'hero.n_apply'}:{nk:'cmd.serve',why:'hero.n_serve'}}
function heroView(all){const act=all.filter(i=>!i.minor),n=act.length,o=D.overview,A=D.charts.usage,minor=all.length-n,sv_=saving();
const SC=D.charts.savings,sr=SC&&SC.rows.find(r=>r.tokens),sit=sr&&optItems().find(i=>!i.minor&&(i.target===sr.target||i.file===sr.target)),
pb_=act.filter(i=>i.p&&i.tokens>0).sort((a,b)=>b.tokens-a.tokens)[0],
big=pb_?{name:itemName(pb_),tokens:pb_.tokens,it:pb_}:sr?{name:mid(tail2(sr.target),44),tokens:sr.tokens,it:sit}:null,lead=(big&&big.it)||act[0];
const head=!n?T('hero.none',{s:num(o.skills),a:num(o.agents)}):T(n===1?'hero.found_one':'hero.found',{n:num(n)})+' '+(big?T('hero.biggest',{x:big.name,t:num(big.tokens)}):T('hero.top',{x:itemName(lead)}));
const sub=[];if(A&&A.unused)sub.push(T('hero.unused',{k:num(A.unused),m:num(A.total)}));
if(n&&!sv_)sub.push(T('hero.no_estimate'));
if(n&&D.proposals.length&&!served()&&nextStep(n).nk!=='cmd.serve')sub.push(T('hero.static'));
const {nk,why}=nextStep(n);
const tile=(v,l,s,t)=>h('div',{class:'kpi',title:t||null},h('span',{},l),h('b',{},v),h('small',{},s));
return h('section',{class:'hero','aria-labelledby':'hero-h'},h('div',{class:'hero-main'},h('h1',{id:'hero-h'},head),sub.length?h('p',{class:'hero-sub'},sub.join(' ')):null,
h('div',{class:'hero-act'},lead?h('button',{type:'button',class:'btn pri',onclick:e=>openItem(lead,e.currentTarget)},T('hero.open')):null,
why?h('p',{class:'hero-next'},T(why),nk?cmdCopy(nk):null):null)),
h('div',{class:'kpis'},tile(num(n),T('opt.count'),T('opt.breakdown',{p:num(act.filter(i=>i.grp==='proposal').length),l:num(act.filter(i=>i.grp==='llm').length),h:num(act.filter(i=>i.grp==='heur').length)})+(minor?' \u00b7 '+T('opt.minor',{n:num(minor)}):'')),
tile(sv_?'\u2248 '+num(sv_):T('na'),T('opt.save'),sv_?T('opt.save_sub',{n:num(D.savings.total)}):T('opt.save_none'),T('est.label')),
tile(num(o.skills+o.agents),T('hero.scanned'),[num(o.skills)+' '+T('st.skills'),num(o.agents)+' '+T('st.agents'),o.sessions!=null?num(o.sessions)+' '+T('st.sessions'):null].filter(Boolean).join(' \u00b7 '))))}
// ---- a) findings by topic x severity: stacked bars, click filters the list
function chartSev(){const C=D.charts.sev_topic;if(!C)return null;const max=Math.max(...C.rows.map(r=>r.total));
const rows=C.rows.map(r=>{const segs=SEVS.filter(s=>r.sev[s]).map(s=>h('button',{type:'button',class:'sg s-'+s,style:'flex-grow:'+r.sev[s],title:Tk('topic.',r.topic)+' \u00b7 '+Tk('sev.',s)+': '+num(r.sev[s]),'aria-label':Tk('topic.',r.topic)+', '+Tk('sev.',s)+': '+num(r.sev[s])+'. '+T('chart.filter'),
onclick:()=>toList({topic:r.topic,sev:s,tier:'all',q:'',shown:100}),onmouseenter:()=>hl('.list-row',['t:'+r.topic,'s:'+s],true),onmouseleave:()=>hl('.list-row',['t:'+r.topic,'s:'+s],false)}));
const li=h('li',{class:'brow'},h('button',{type:'button',class:'blabel',title:T('chart.filter'),onclick:()=>toList({topic:r.topic,sev:'',tier:'all',q:'',shown:100})},Tk('topic.',r.topic)),h('span',{class:'btrack'},h('span',{class:'bfill',style:'width:'+(100*r.total/max)+'%'},segs)),h('span',{class:'bval'},h('b',{},num(r.total))));
return linked(li,['t:'+r.topic],on=>hl('.list-row',['t:'+r.topic],on))});
const top=C.rows[0],hi=C.totals.critical+C.totals.high;
const cap=T('chart.sev_cap',{n:num(C.total),t:num(C.rows.length),x:Tk('topic.',top.topic),m:num(top.total),h:num(hi)});
return chartCard('sev',T('chart.sev'),cap,h('ul',{class:'brows','aria-label':T('chart.sev')},rows),legendOf(SEVS.filter(s=>C.totals[s]).map(s=>['s-'+s,Tk('sev.',s),C.totals[s]])))}
// ---- b) estimated saving per file (top 10); unknown estimates are N/A
function chartSave(){const C=D.charts.savings;if(!C)return null;const max=Math.max(1,...C.rows.map(r=>r.tokens||0));
const rows=C.rows.map(r=>{const na=!r.tokens,kinds=r.kinds.map(k=>T('sav.k_'+k)).join(', ');
const li=h('li',{class:'brow'},h('button',{type:'button',class:'blabel',title:r.target+' \u00b7 '+kinds,'aria-label':r.target+': '+(na?T('na'):num(r.tokens)+' '+T('unit.tok')+', '+T('est.label'))+'. '+kinds,onclick:e=>openTarget(r.target,e.currentTarget)},mid(tail2(r.target),30)),
h('span',{class:'btrack'+(na?' na':'')},na?null:h('span',{class:'bfill est',style:'width:'+(100*r.tokens/max)+'%'})),h('span',{class:'bval'},na?T('na'):h('b',{},'\u2212'+num(r.tokens))));
return linked(li,[fkey(r.target)],on=>hl('.list-row',[fkey(r.target)],on))});
const shown=C.rows.filter(r=>r.tokens).reduce((a,r)=>a+r.tokens,0);
const cap=C.known?T('chart.save_cap',{k:num(C.rows.length),t:num(shown),n:num(C.files)}):T('chart.save_none',{n:num(C.files)});
return chartCard('save',T('chart.save'),cap,h('ul',{class:'brows','aria-label':T('chart.save')},rows),legendOf([['est',T('chart.save_leg')],...(C.unknown?[['dash',T('chart.save_na',{n:num(C.unknown)})]]:[])]))}
// ---- d) campaign coverage: one segmented bar
function chartCamp(){const C=D.charts.campaign;if(!C)return null;const segs=C.segments,id=s=>s.id==='skipped'?'sk-'+s.reason:s.id,lab=s=>s.id==='skipped'?Tk('camp.r_',s.reason):Tk('camp.s_',s.id),prop=['verified','inconclusive','regression','proposed','rejected'];
const track=h('ul',{class:'seg-track','aria-label':T('chart.camp')},segs.map(s=>{const t=lab(s)+': '+num(s.n),el=prop.includes(s.id)?h('button',{type:'button',class:'sgm c-'+id(s),title:t,'aria-label':t+'. '+T('chart.filter'),onclick:()=>toList({tier:'proposal',topic:'all',sev:'',q:''})}):h('span',{class:'sgm c-'+id(s),title:t,role:'img','aria-label':t});return h('li',{style:'flex-grow:'+s.n},el)}));
const v=(segs.find(s=>s.id==='verified')||{n:0}).n;
const cap=T('chart.camp_cap',{a:num(C.analysed==null?0:C.analysed),b:num(C.total),p:num(C.proposals),v:num(v),s:num(C.skipped)});
return chartCard('camp',T('chart.camp'),cap,track,legendOf(segs.map(s=>['c-'+id(s),lab(s),s.n])))}
// ---- c) usage: reads per skill with the never-read band, and description tokens per skill
function chartReads(){const A=D.charts.usage;if(!A||!(A.reads.length||A.unused))return null;const max=Math.max(1,...A.reads.map(r=>r.reads));
const rows=A.reads.map(r=>h('li',{class:'brow'},h('button',{type:'button',class:'blabel',title:r.skill,'aria-label':r.skill+': '+num(r.reads)+' '+T('use.reads')+(r.failed?', '+T('use.failed',{n:num(r.failed)}):''),onclick:e=>openSkill(r.skill,e.currentTarget)},r.skill),
h('span',{class:'btrack'},h('span',{class:'bfill est',style:'width:'+(100*r.reads/max)+'%'})),h('span',{class:'bval'},h('b',{},num(r.reads)),r.failed?' \u00b7 '+T('use.failed',{n:num(r.failed)}):'')));
if(A.unused)rows.push(h('li',{class:'brow band'},h('button',{type:'button',class:'blabel',title:T('use.unused_note'),onclick:()=>toList({},'use-list',{f:'unused',q:''})},T('chart.unused_band',{n:num(A.unused)})),h('span',{class:'btrack'},h('span',{class:'bfill hatch'})),h('span',{class:'bval'},h('b',{},num(A.unused)))));
const top3=A.reads.slice(0,3).reduce((a,r)=>a+r.reads,0),share=A.reads_total?Math.round(100*top3/A.reads_total):0;
const cap=T('chart.reads_cap',{r:num(A.read),t:num(A.total),x:num(Math.min(3,A.reads.length)),p:num(share),u:num(A.unused)});
return chartCard('reads',T('chart.reads'),cap,h('ul',{class:'brows','aria-label':T('chart.reads')},rows),legendOf([['est',T('chart.reads_leg')],...(A.unused?[['hatch',T('use.unused_note')]]:[])]))}
function chartCtx(){const A=D.charts.usage;if(!A||!A.context.length)return null;const max=Math.max(1,...A.context.map(r=>r.tokens));
const rows=A.context.map(r=>h('li',{class:'brow'},h('button',{type:'button',class:'blabel',title:r.skill,'aria-label':r.skill+': '+num(r.tokens)+' '+T('unit.tok')+', '+T('est.label')+(r.used?'':', '+T('use.unused')),onclick:e=>openSkill(r.skill,e.currentTarget)},r.skill),
h('span',{class:'btrack'},h('span',{class:'bfill est'+(r.used?'':' hatch'),style:'width:'+(100*r.tokens/max)+'%'})),h('span',{class:'bval'},h('b',{},num(r.tokens)))));
const idle=A.context.filter(r=>!r.used).length;
const cap=T('chart.ctx_cap',{n:num(A.context_skills),t:num(A.context_tokens),u:num(idle),k:num(A.context.length)});
return chartCard('ctx',T('chart.ctx'),cap,h('ul',{class:'brows','aria-label':T('chart.ctx')},rows),legendOf([['est',T('chart.ctx_leg')],...(idle?[['est hatch',T('chart.ctx_idle')]]:[])]))}
// ---- svg helpers
function svgOf(w,hh,alt){const e=sv('svg',{viewBox:'0 0 '+w+' '+hh,class:'cv',role:'img','aria-label':alt});e.style.maxWidth=w+'px';return e}
const swLine=(cls,sim,mark)=>{const s=sv('svg',{viewBox:'0 0 26 12',class:'sw-l','aria-hidden':'true'});s.append(sv('path',{class:'ln '+cls+(sim?' sim':''),d:'M1 6H25'}),mark==='sq'?sv('rect',{class:'mk '+cls.replace('ln','mk')+(sim?' sim':''),x:9,y:2,width:8,height:8}):sv('circle',{class:'mk '+cls.replace('ln','mk')+(sim?' sim':''),cx:13,cy:6,r:4}));return s};
// rows: [{l,s,r(0..1|null),ci,txt,cls,alt,na}] -> horizontal bars with optional interval whiskers on a 0-100% axis
function rateBars(rows,alt){const LH=rows.some(r=>r.s)?40:32,TOP=4,X0=150,TW=180,W=480,H=TOP+rows.length*LH+22,svg=svgOf(W,H,alt);
for(const f of [0,.5,1])svg.append(sv('line',{class:'gl',x1:X0+f*TW,x2:X0+f*TW,y1:TOP,y2:H-22}),sv('text',{class:'cv-ax',x:X0+f*TW,y:H-6,'text-anchor':'middle'},Math.round(f*100)+'%'));
rows.forEach((r,i)=>{const cy=TOP+i*LH+LH/2,g=sv('g');g.append(sv('title',{},r.alt||r.l),sv('text',{class:'cl',x:0,y:r.s?cy-3:cy+4},r.l));if(r.s)g.append(sv('text',{class:'cs',x:0,y:cy+12},r.s));
g.append(sv('rect',{class:'tk',x:X0,y:cy-8,width:TW,height:16,rx:3}));
if(r.r==null)g.append(sv('text',{class:'na',x:X0+8,y:cy+4},r.na||T('na')));
else{g.append(sv('rect',{class:'gbar '+(r.cls||''),x:X0,y:cy-8,width:Math.max(1,r.r*TW),height:16,rx:3}));
if(r.ci&&r.ci[0]!=null&&r.ci[1]!=null){const a=X0+r.ci[0]*TW,b=X0+r.ci[1]*TW;for(const c of ['wb','wk'])g.append(sv('line',{class:c,x1:a,x2:b,y1:cy,y2:cy}),sv('line',{class:c,x1:a,x2:a,y1:cy-5,y2:cy+5}),sv('line',{class:c,x1:b,x2:b,y1:cy-5,y2:cy+5}))}}
g.append(sv('text',{class:'cv-v',x:X0+TW+12,y:cy+4},r.txt||''));svg.append(g)});return svg}
const ciTxt=(r,ci)=>ci&&ci[0]!=null&&ci[1]!=null?pcf(r)+' ('+pcf(ci[0]).replace('%','')+'\u2013'+pcf(ci[1])+')':pcf(r);
// ---- e) verification evidence (drawer)
function taskStrip(t){const b=t.wins||0,s=t.ties||0,w=t.losses||0,n=b+s+w;if(!n)return null;const C=18,G=6,PER=Math.min(n,20),rowsN=Math.ceil(n/PER),W=PER*(C+G),H=rowsN*(C+G),
alt=T('chart.tasks_alt',{n:num(n),b:num(b),s:num(s),w:num(w)}),svg=svgOf(W,H,alt);svg.style.maxWidth=Math.max(W,160)+'px';
const kinds=[...Array(b).fill('better'),...Array(s).fill('tied'),...Array(w).fill('worse')];
kinds.forEach((k,i)=>{const x=(i%PER)*(C+G),y=Math.floor(i/PER)*(C+G),cls='t-'+k,tt=sv('title',{},T('chart.t_'+k)+(k==='worse'&&t.loss_cases&&t.loss_cases[i-b-s]?': '+t.loss_cases[i-b-s]:''));
const e=k==='better'?sv('polygon',{class:cls,points:x+','+(y+C)+' '+(x+C)+','+(y+C)+' '+(x+C/2)+','+y}):k==='worse'?sv('polygon',{class:cls,points:x+','+y+' '+(x+C)+','+y+' '+(x+C/2)+','+(y+C)}):sv('rect',{class:cls,x,y:y+2,width:C,height:C-4,rx:2});e.append(tt);svg.append(e)});return svg}
const shapeSw=(k)=>{const s=sv('svg',{viewBox:'0 0 14 14',width:'14',height:'14','aria-hidden':'true',class:'sw-s'});s.append(k==='better'?sv('polygon',{class:'t-better',points:'0,13 14,13 7,1'}):k==='worse'?sv('polygon',{class:'t-worse',points:'0,1 14,1 7,13'}):sv('rect',{class:'t-tied',x:0,y:3,width:14,height:8,rx:2}));return s};
function deltaBars(v){const o=v.orig,e=v.edit,d=v.delta||{},rows=[];
const add=(label,ov,ev,pc,fmt)=>{if(pc==null)return;rows.push({l:label,s:ov!=null&&ev!=null?fmt(ov)+' \u2192 '+fmt(ev):null,p:pc,t:(pc>0?'\u25b2 ':pc<0?'\u25bc ':'')+spp(pc,'%')})};
const rel=(a,b)=>a!=null&&b!=null&&a>0?(b-a)/a*100:null;
add(T('v.tokens'),o&&o.tokens,e&&e.tokens,d.tokens_pct!=null?d.tokens_pct:rel(o&&o.tokens,e&&e.tokens),x=>num(Math.round(x)));
add(T('v.latency'),o&&o.latency,e&&e.latency,rel(o&&o.latency,e&&e.latency),x=>num(Math.round(x*100)/100)+' s');
add(T('v.cost'),o&&o.cost,e&&e.cost,rel(o&&o.cost,e&&e.cost),usd);
if(!rows.length)return null;
const LH=40,X0=150,TW=180,C=X0+TW/2,M=Math.max(10,...rows.map(r=>Math.abs(r.p))),H=rows.length*LH+26,svg=svgOf(480,H,T('chart.delta_alt')+': '+rows.map(r=>r.l+' '+r.t+(r.s?' ('+r.s+')':'')).join('; '));
svg.append(sv('text',{class:'cv-ax',x:X0,y:H-6,'text-anchor':'start'},'\u2212'+num(Math.round(M))+'% \u00b7 '+T('chart.less')),sv('text',{class:'cv-ax',x:X0+TW,y:H-6,'text-anchor':'end'},T('chart.more')+' \u00b7 +'+num(Math.round(M))+'%'));
rows.forEach((r,i)=>{const cy=i*LH+LH/2,w=Math.abs(r.p)/M*(TW/2);svg.append(sv('text',{class:'cl',x:0,y:r.s?cy-3:cy+4},r.l),...(r.s?[sv('text',{class:'cs',x:0,y:cy+12},r.s)]:[]),sv('rect',{class:'tk',x:X0,y:cy-8,width:TW,height:16,rx:3}),sv('rect',{class:r.p<0?'dv-less':'dv-more',x:r.p<0?C-w:C,y:cy-8,width:Math.max(1,w),height:16}),sv('line',{class:'dv-zero',x1:C,x2:C,y1:cy-11,y2:cy+11}),sv('text',{class:'cv-v',x:X0+TW+12,y:cy+4},r.t))});return{svg,rows}}
const chartBox=(title,cap,svg,legend)=>h('div',{class:'chart-box'},h('h4',{},title),h('p',{class:'cap'},cap),svg,legend);
function vCharts(v){const out=[],o=v.orig,e=v.edit;
const pr=[];for(const [a,k,cls] of [[o,'original','g-orig'],[e,'edited','g-edit']])if(a&&a.graded&&a.rate!=null)pr.push({l:T('v.arm_'+k),r:a.rate,np:num(a.passed)+'/'+num(a.graded),ci:a.ci,txt:ciTxt(a.rate,a.ci),cls,alt:T('v.arm_'+k)+': '+pcf(a.rate)+' ('+num(a.passed)+'/'+num(a.graded)+')'+(a.ci?', 95% '+pcf(a.ci[0])+'\u2013'+pcf(a.ci[1]):'')});
if(pr.length===2){const cols=[{k:'l',label:T('v.arm')},{k:'n',label:T('bench.passed'),n:1,fmt:x=>x},{k:'r',label:T('bench.success'),n:1,fmt:pcf},{k:'ci',label:T('bench.ci95'),n:1}];
const tr=pr.map(r=>({l:r.l,n:r.np,r:r.r,ci:r.ci?pcf(r.ci[0])+' \u2013 '+pcf(r.ci[1]):T('na')}));
out.push(chartBox(T('chart.pass'),T('chart.pass_cap',{a:pcf(pr[0].r),b:pcf(pr[1].r)}),rateBars(pr,T('chart.pass')+': '+pr.map(r=>r.alt).join('; ')),h('ul',{class:'lgd'},h('li',{},h('i',{class:'sw hatch'}),T('v.arm_original')),h('li',{},h('i',{class:'sw est'}),T('v.arm_edited')),h('li',{},T('chart.whisker')))),dataTable(cols,tr))}
const ts=v.tasks&&taskStrip(v.tasks);
if(ts)out.push(chartBox(T('chart.tasks'),T('chart.tasks_cap',{n:num(v.tasks.n_tasks),b:num(v.tasks.wins),s:num(v.tasks.ties),w:num(v.tasks.losses)}),ts,h('ul',{class:'lgd'},...['better','tied','worse'].map(k=>h('li',{},shapeSw(k),T('chart.t_'+k),' ',h('b',{},num(({better:v.tasks.wins,tied:v.tasks.ties,worse:v.tasks.losses})[k]))))),h('p',{class:'hint'},T('chart.tasks_note'))));
const dl=deltaBars(v);
if(dl)out.push(chartBox(T('chart.delta'),T('chart.delta_cap',{x:dl.rows.map(r=>r.l+' '+spp(r.p,'%')).join(', ')}),dl.svg,h('p',{class:'hint'},T('chart.delta_note'))));
return out}
// ---- f) benchmark charts
function curve(r,alt){const ks=[...r.observed.map(x=>x.k),...(r.sim?r.sim.rows.map(x=>x.k):[])],k0=Math.min(...ks),k1=Math.max(...ks),W=560,H=230,PL=44,PR=24,PT=12,PB=36,PW=W-PL-PR,PH=H-PT-PB,
X=k=>PL+(k1===k0?PW/2:(k-k0)/(k1-k0)*PW),Y=p=>PT+(1-p)*PH,svg=svgOf(W,H,alt);
for(const f of [0,.25,.5,.75,1])svg.append(sv('line',{class:'gl',x1:PL,x2:W-PR,y1:Y(f),y2:Y(f)}),sv('text',{class:'cv-ax',x:PL-8,y:Y(f)+4,'text-anchor':'end'},Math.round(f*100)+'%'));
for(const k of [...new Set(ks)].sort((a,b)=>a-b))svg.append(sv('text',{class:'cv-ax',x:X(k),y:H-PB+18,'text-anchor':'middle'},'k='+k));
const series=[[r.observed,'at',false],[r.observed,'hat',false],...(r.sim?[[r.sim.rows,'at',true],[r.sim.rows,'hat',true]]:[])];
for(const [rows,key,sim] of series){const cls=key==='at'?'ln-at':'ln-hat',pts=rows.filter(x=>x[key]!=null).map(x=>[X(x.k),Y(x[key])]);
if(pts.length>1)svg.append(sv('path',{class:'ln '+cls+(sim?' sim':''),d:'M'+pts.map(p=>p[0].toFixed(1)+' '+p[1].toFixed(1)).join('L')}));
for(const [x,y] of pts)svg.append(key==='at'?sv('circle',{class:'mk '+cls.replace('ln','mk')+(sim?' sim':''),cx:x,cy:y,r:4}):sv('rect',{class:'mk '+cls.replace('ln','mk')+(sim?' sim':''),x:x-4,y:y-4,width:8,height:8}))}
return svg}
function chartCurve(v,r){if(!r.observed.length)return null;const last=r.observed[r.observed.length-1],alt=T('chart.curve_alt')+': '+r.observed.map(x=>'k='+x.k+' pass@k '+pct(x.at)+', pass^k '+pct(x.hat)).join('; ');
const leg=[h('li',{},swLine('ln-at',false,'ci'),'pass@k',' ',T('chart.observed')),h('li',{},swLine('ln-hat',false,'sq'),'pass^k',' ',T('chart.observed'))];
if(r.sim)leg.push(h('li',{},swLine('ln-at',true,'ci'),'pass@k ',T('chart.simulated')),h('li',{},swLine('ln-hat',true,'sq'),'pass^k ',T('chart.simulated')));
return chartCard('cv-'+v,T('chart.curve')+' \u00b7 '+Tk('variant.',v),T('chart.curve_cap',{k:last.k,a:pct(last.at),b:pct(last.hat)}),curve(r,alt),h('ul',{class:'lgd'},leg),r.sim?h('p',{class:'hint'},T('chart.curve_sim',{p:num(r.sim.p)})):null)}
function benchCharts(B){const out=[];
const st=B.variants.filter(v=>B.stats[v]&&B.stats[v].n);
if(st.length){const rows=st.map(v=>{const s=B.stats[v],has=s.rate!=null;return{l:Tk('variant.',v),r:has?s.rate/100:null,ci:has&&s.ci_low!=null&&s.ci_high!=null?[s.ci_low/100,s.ci_high/100]:null,txt:has?num(s.rate)+'% ('+num(s.ci_low)+'\u2013'+num(s.ci_high)+')':T('na'),cls:v==='baseline'?'v-baseline':'',alt:Tk('variant.',v)+': '+(has?num(s.rate)+'% , '+num(s.k)+'/'+num(s.n):T('na'))}});
const best=rows.filter(r=>r.r!=null).sort((a,b)=>b.r-a.r)[0];
out.push(chartCard('succ',T('chart.succ'),best?T('chart.succ_cap',{x:best.l,r:num(Math.round(best.r*1000)/10)}):T('chart.succ_none'),rateBars(rows,T('chart.succ')+': '+rows.map(r=>r.alt).join('; ')),h('ul',{class:'lgd'},h('li',{},h('i',{class:'sw est'}),T('bench.success')),h('li',{},T('chart.whisker_ci')))))}
const tr=B.trigger;
if(tr&&tr.by_class&&tr.by_class.length){const rows=tr.by_class.map(c=>({l:Tk('tclass.',c.class),s:T(c.expect?'chart.should':'chart.shouldnot'),r:c.too_small?null:c.rate,ci:c.ci,txt:c.too_small?'':ciTxt(c.rate,c.ci),na:T('bench.too_small'),cls:c.expect?'':'g-orig',alt:Tk('tclass.',c.class)+' ('+T(c.expect?'chart.should':'chart.shouldnot')+'): '+(c.too_small?T('bench.too_small'):pcf(c.rate))}));
const ok=rows.filter(r=>r.r!=null),hit=tr.by_class.filter(c=>!c.too_small&&c.rate!=null),good=hit.filter(c=>c.expect?c.rate>=.5:c.rate<.5).length;
out.push(chartCard('cls',T('chart.cls'),ok.length?T('chart.cls_cap',{a:num(good),b:num(hit.length)}):T('chart.cls_none'),rateBars(rows,T('chart.cls')+': '+rows.map(r=>r.alt).join('; ')),h('ul',{class:'lgd'},h('li',{},h('i',{class:'sw est'}),T('chart.should')),h('li',{},h('i',{class:'sw hatch'}),T('chart.shouldnot')),h('li',{},T('chart.whisker_ci'))),h('p',{class:'hint'},T('bench.class_basis'))))}
if(tr&&tr.status==='calculated'&&(tr.precision!=null||tr.recall!=null)){const rows=['precision','recall'].map(k=>({l:Tk('trigger.',k),r:tr[k],txt:pcf(tr[k]),cls:'',alt:Tk('trigger.',k)+': '+pcf(tr[k])}));
out.push(chartCard('pr',T('chart.pr'),T('chart.pr_cap',{p:pcf(tr.precision),r:pcf(tr.recall),n:num(tr.n)}),rateBars(rows,T('chart.pr')+': '+rows.map(r=>r.alt).join('; ')),h('ul',{class:'lgd'},h('li',{},h('i',{class:'sw est'}),T('chart.pr_leg'))),h('p',{class:'hint'},T('chart.pr_note'))))}
for(const v of B.variants)if(B.reliability[v]){const c=chartCurve(v,B.reliability[v]);if(c)out.push(c)}
return chartRow(out)}
const relNone=()=>pb(h('p',{class:'hint'},T('bench.rel_none')))
'''
