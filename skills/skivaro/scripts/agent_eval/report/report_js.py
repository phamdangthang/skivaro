"""Browser code of the HTML report: CSS and JavaScript as plain strings (no UI text here: every string comes from i18n).

Rules: DOM is built with ``h()`` (``textContent`` / text nodes only, never ``innerHTML``); every visible string goes
through ``T(key)``; data comes from the escaped JSON payload ``D``; UI strings from ``L``.
"""

CSS = r'''
:root{color-scheme:light dark;
--sans:"Geist Variable",Geist,Inter,ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif;
--mono:"IBM Plex Mono",ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
--bg:#fbfbf9;--deep:#eff0eb;--lift:#fff;--hi:#e9eae6;--hover:#d9d9d045;--active:#d9d9d059;--subtle:#d9d9d02b;
--line:#d9d9d059;--line-in:#d9d9d08c;--fg:#1a1a1a;--muted:#646462;--faint:#81817e;
--ink:#0a7c8b;--ink-2:#0a7c8b80;--ink-3:#0a7c8b1f;--ink-t:#086a77;
--warn:#686c1c;--warn-line:#8a9030;--warn-bg:#8a90301f;--obs:#c2570c;--bad:#b3261e;--bad-bg:#b3261e17;--ok:#1f7a3a;--ok-bg:#1f7a3a17;
--add:#1f7a3a1c;--del:#b3261e1a;--primary:#222;--on-primary:#fbfbf9;
--panel:color-mix(in srgb,var(--lift) 90%,transparent);
--shadow:0 4px 16px rgba(16,17,18,.08),0 1px 2px rgba(16,17,18,.06);
--dot:color-mix(in srgb,var(--faint) 24%,transparent);
--frame:color-mix(in srgb,var(--faint) 38%,var(--bg))}
@media (prefers-color-scheme:dark){:root:not([data-theme=light]){
--bg:#181818;--deep:#131313;--lift:#1f2121;--hi:#2a2c2c;--hover:#57656029;--active:#5765603d;--subtle:#5765601f;
--line:#57656038;--line-in:#5765604d;--fg:#fff;--muted:#9b9b9b;--faint:#8b8b8b;
--ink:#7fd6e3;--ink-2:#7fd6e37a;--ink-3:#7fd6e324;--ink-t:#7fd6e3;
--warn:#e4e98f;--warn-line:#c6cc63;--warn-bg:#c6cc6324;--obs:#f2a05a;--bad:#ff9b92;--bad-bg:#ff9b9220;--ok:#8fdca4;--ok-bg:#8fdca420;
--add:#8fdca41f;--del:#ff9b9220;--primary:#fafafa;--on-primary:#181818;
--shadow:0 6px 20px rgba(0,0,0,.35),0 1px 2px rgba(0,0,0,.3);--frame:#57656080}}
:root[data-theme=dark]{
--bg:#181818;--deep:#131313;--lift:#1f2121;--hi:#2a2c2c;--hover:#57656029;--active:#5765603d;--subtle:#5765601f;
--line:#57656038;--line-in:#5765604d;--fg:#fff;--muted:#9b9b9b;--faint:#8b8b8b;
--ink:#7fd6e3;--ink-2:#7fd6e37a;--ink-3:#7fd6e324;--ink-t:#7fd6e3;
--warn:#e4e98f;--warn-line:#c6cc63;--warn-bg:#c6cc6324;--obs:#f2a05a;--bad:#ff9b92;--bad-bg:#ff9b9220;--ok:#8fdca4;--ok-bg:#8fdca420;
--add:#8fdca41f;--del:#ff9b9220;--primary:#fafafa;--on-primary:#181818;
--shadow:0 6px 20px rgba(0,0,0,.35),0 1px 2px rgba(0,0,0,.3);--frame:#57656080;color-scheme:dark}
:root[data-theme=light]{color-scheme:light}
[hidden]{display:none!important}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
html,body{height:100%}
body{margin:0;background:var(--bg);color:var(--fg);font:var(--fs-md)/1.45 var(--sans);-webkit-font-smoothing:antialiased}
button{font:inherit;color:inherit;background:none;border:0;padding:0;cursor:pointer;text-align:left}
button:disabled{cursor:not-allowed}
:focus-visible{outline:1.5px solid var(--ink);outline-offset:2px}
.sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
.ic{width:14px;height:14px;fill:none;stroke:currentColor;stroke-width:1.7;stroke-linecap:round;stroke-linejoin:round;flex:none;display:block}
code,.mono{font-family:var(--mono)}
.app{display:flex;flex-direction:column;height:100%;min-height:420px}
/* header */
.bar{display:flex;align-items:center;gap:10px;min-height:48px;flex:none;padding:0 var(--s3) 0 var(--s4);border-bottom:1px solid var(--line)}
.brand{display:flex;align-items:center;gap:8px}
.brand svg{width:22px;height:22px;flex:none}
.word{font-size:14px;font-weight:600;letter-spacing:-.01em}
.badge{display:inline-flex;align-items:center;height:20px;padding:0 7px;border:1px solid var(--line-in);border-radius:4px;font:var(--fs-xs)/var(--lh-base) var(--mono);color:var(--muted);white-space:nowrap}
.badge.live{color:var(--ok);border-color:var(--ok);background:var(--ok-bg)}
.tabs{display:flex;gap:4px;margin-left:auto}
.tab{display:inline-flex;align-items:center;gap:6px;border-radius:6px;padding:6px 12px;font-weight:500;font-size:var(--fs-sm);line-height:16px;color:var(--muted);white-space:nowrap}
.tab i{font:var(--fs-xs) var(--mono);font-style:normal;color:var(--faint);font-variant-numeric:tabular-nums}
.tab:hover{background:var(--hover);color:var(--fg)}
.tab[aria-pressed=true]{background:var(--subtle);color:var(--fg);box-shadow:inset 0 0 0 1px var(--line-in)}
.tools{display:flex;align-items:center;gap:6px}
.seg{display:flex;border:1px solid var(--line-in);border-radius:6px;overflow:hidden}
.seg button{padding:3px 8px;font:500 var(--fs-xs)/var(--lh-base) var(--mono);color:var(--muted)}
.seg button+button{border-left:1px solid var(--line-in)}
.seg button[aria-pressed=true]{background:var(--active);color:var(--fg)}
.ibtn{width:var(--ctl);height:var(--ctl);display:grid;place-items:center;border:1px solid var(--line-in);border-radius:6px;color:var(--muted)}
.ibtn:hover{color:var(--fg);background:var(--hover)}
/* content */
.main{flex:1 1 0;min-height:0;overflow:auto;scrollbar-width:thin;background-color:var(--bg);background-image:radial-gradient(circle,var(--dot) 1px,transparent 1.3px);background-size:24px 24px}
.main.map{overflow:hidden;display:flex;flex-direction:column;background-image:none}
.wrap{max-width:1120px;margin:0 auto;padding:var(--s5) var(--s5) var(--s7);display:flex;flex-direction:column;gap:var(--s4)}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(200px,100%),1fr));gap:8px}
.panel,.more{border:1px solid var(--line-in);border-radius:8px;background:var(--lift);min-width:0;overflow:hidden}
.ph{display:flex;align-items:center;gap:8px;min-height:44px;padding:0 var(--s4);border-bottom:1px solid var(--line)}
.ph h2{margin:0;font:600 var(--fs-md)/var(--lh-base) var(--sans)}
.ph .n{margin-left:auto;font:var(--fs-sm)/var(--lh-base) var(--mono);color:var(--muted);font-variant-numeric:tabular-nums}
.pb{padding:var(--s3) var(--s4);min-width:0}
.pb>p{margin:0 0 6px}.pb>p:last-child{margin-bottom:0}
.pb>h2{margin:0 0 4px;font:600 var(--fs-md)/var(--lh-base) var(--sans)}
.panel>.pb+.pb{padding-top:0}
.stat{min-width:0;padding:12px 14px;border:1px solid var(--line-in);border-radius:8px;background:var(--lift)}
.stat b{display:block;font:500 var(--fs-lg)/26px var(--mono);font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
.stat span{display:block;font-size:var(--fs-sm);color:var(--muted)}
.stat small{display:block;margin-top:3px;font:var(--fs-xs)/1.4 var(--mono);color:var(--muted);overflow-wrap:anywhere}
/* Optimize: one summary surface, then a single ranked list. */
.opt-meta{display:flex;flex-wrap:wrap;align-items:center;gap:6px 12px}.opt-meta .hint{flex:1 1 220px}.opt-meta>details{flex:1 1 100%}.opt-meta ul{margin:6px 0 0;padding-left:18px;font-size:var(--fs-sm)}.opt-meta li{margin:2px 0;overflow-wrap:anywhere}
.tok{font:var(--fs-sm) var(--mono);white-space:nowrap;color:var(--muted)}.tok.good{color:var(--ok)}
.opt-foot{font-size:var(--fs-sm);color:var(--muted)}.opt-foot summary{cursor:pointer;width:max-content}.opt-foot p{margin:6px 0 0;max-width:80ch}
.more>summary{padding:10px 14px;cursor:pointer;font:600 var(--fs-md)/var(--lh-base) var(--sans)}.more[open]>summary{border-bottom:1px solid var(--line)}
.more-body{display:flex;flex-direction:column;gap:12px;padding:12px}
.bd.llm{color:var(--ink-t);border-color:var(--ink-2);background:var(--ink-3)}
.muted{color:var(--muted)}
.hint{margin:0;font-size:var(--fs-sm);color:var(--muted)}
.empty{padding:32px 16px;text-align:center;color:var(--muted);line-height:1.6}
.empty p{margin:0 auto 8px;max-width:56ch}
.empty p:last-child{margin-bottom:0}
code.cmd{display:inline-block;padding:3px 8px;background:var(--deep);border:1px solid var(--line-in);border-radius:5px;font:var(--fs-xs)/1.5 var(--mono);color:var(--fg);user-select:all;overflow-wrap:anywhere}
kbd{display:inline-block;min-width:16px;padding:0 4px;border:1px solid var(--line-in);border-radius:4px;background:var(--lift);font:var(--fs-xs)/var(--fs-base) var(--mono);color:var(--fg);text-align:center}
.btn{display:inline-flex;align-items:center;gap:6px;height:var(--ctl);padding:0 var(--s3);border:1px solid var(--line-in);border-radius:6px;background:var(--lift);font-size:var(--fs-sm);font-weight:500;color:var(--fg);white-space:nowrap}
.btn:hover:not(:disabled){border-color:var(--ink-2);background:var(--hover)}
.btn:disabled{opacity:.45}
.btn.pri{background:var(--primary);color:var(--on-primary);border-color:var(--primary)}
.btn.pri:hover:not(:disabled){background:var(--primary);opacity:.88}
.chips{display:flex;flex-wrap:wrap;gap:4px}
.chip{display:inline-flex;align-items:center;gap:6px;height:28px;padding:0 10px;border:1px solid var(--line-in);border-radius:6px;font:500 var(--fs-sm)/var(--lh-base) var(--sans);color:var(--muted)}
.chip i{font:var(--fs-xs) var(--mono);font-style:normal;font-variant-numeric:tabular-nums}
.chip:hover{background:var(--hover);color:var(--fg)}
.chip[aria-pressed=true]{background:var(--active);border-color:var(--ink-2);color:var(--fg)}
.bar-row{display:flex;flex-wrap:wrap;align-items:center;gap:8px;padding:10px 12px}
input[type=search]{height:var(--ctl);min-width:180px;flex:1 1 180px;padding:0 10px;font:inherit;font-size:var(--fs-sm);color:var(--fg);background:var(--lift);border:1px solid var(--line-in);border-radius:6px;-webkit-appearance:none;appearance:none}
input[type=search]:focus-visible{outline-offset:0;border-color:var(--ink)}
/* badges */
.bd{display:inline-flex;align-items:center;height:20px;padding:0 6px;border:1px solid var(--line-in);border-radius:4px;font:500 var(--fs-xs)/var(--lh-base) var(--mono);color:var(--muted);white-space:nowrap}
.bd.critical,.bd.high,.bd.rejected,.bd.dropped,.bd.fail,.bd.r-high{color:var(--bad);border-color:var(--bad);background:var(--bad-bg)}
.bd.medium,.bd.needs_human_review,.bd.weakened,.bd.other,.bd.r-medium{color:var(--warn);border-color:var(--warn-line);background:var(--warn-bg)}
.bd.judge_supported,.bd.preserved,.bd.pass,.bd.applied,.bd.r-low{color:var(--ink-t);border-color:var(--ink-2);background:var(--ink-3)}
.bd.verified{color:var(--ok);border-color:var(--ok);background:var(--ok-bg)}
.bd.suspected,.bd.low,.bd.info,.bd.confirmed{color:var(--muted)}
.bd.fb{font-weight:400;opacity:.8}
/* tables */
table.t{width:100%;border-collapse:collapse;font-size:var(--fs-sm);line-height:1.5}
.t th,.t td{padding:var(--s2) var(--s4);text-align:left;border-bottom:1px solid var(--line);vertical-align:top}
.t th{font:500 var(--fs-xs)/var(--lh-base) var(--sans);color:var(--muted);background:var(--bg);white-space:nowrap}
.t td{overflow-wrap:anywhere}
.t th:first-child,.t td:first-child{min-width:120px}
.t td.n,.t th.n{text-align:right;font-family:var(--mono);font-variant-numeric:tabular-nums;white-space:nowrap}
.t tr:last-child td{border-bottom:0}
.tw{max-width:100%;overflow:auto;scrollbar-width:thin}
.tw+.tw{border-top:1px solid var(--line-in)}
.t .bd{vertical-align:middle}
.bar-cell{display:flex;align-items:center;gap:8px}
.meter{flex:1 1 60px;min-width:40px;height:6px;border-radius:3px;background:var(--subtle);overflow:hidden}
.meter i{display:block;height:100%;background:var(--ink-2)}
/* Test-list inspired rows and evidence inspector */
.list-tools{display:flex;align-items:center;flex-wrap:wrap;gap:8px;padding:12px 14px;border-bottom:1px solid var(--line)}
.list-tools input[type=search]{flex:1 1 200px;max-width:340px}
.list-tools select{height:var(--ctl);max-width:100%;padding:0 26px 0 9px;border:1px solid var(--line-in);border-radius:6px;background:var(--lift);color:var(--fg);font:var(--fs-sm) var(--sans)}
.list-count{margin-left:auto;color:var(--muted);font:var(--fs-xs) var(--mono)}
.list-head,.list-row{display:grid;grid-template-columns:minmax(0,2fr) minmax(90px,1fr) minmax(100px,1fr) auto;gap:12px;align-items:center}
.list-head{padding:8px 14px;background:var(--bg);border-bottom:1px solid var(--line);color:var(--muted);font-size:var(--fs-xs)}
.list-row{width:100%;min-height:58px;padding:10px 14px;border-bottom:1px solid var(--line);transition:background-color .15s ease}
.list-row:last-child{border-bottom:0}.list-row:hover,.list-row:focus-visible{background:var(--hover)}
.list-row[data-drawer-active]{background:var(--ink-3);box-shadow:inset 3px 0 0 var(--ink)}
.list-row[data-drawer-active]:hover,.list-row[data-drawer-active]:focus-visible{background:var(--ink-3)}
@media (forced-colors:active){.list-row[data-drawer-active]{outline:2px solid Highlight;outline-offset:-2px}}
.list-name{min-width:0;font-weight:500;overflow-wrap:anywhere}.list-name small{display:block;margin-top:3px;color:var(--muted);font:var(--fs-xs)/1.4 var(--mono);overflow-wrap:anywhere}
.list-meta{min-width:0;color:var(--muted);font-size:var(--fs-sm);overflow-wrap:anywhere}.list-arrow{color:var(--faint);font-size:var(--fs-lg)}
.drawer{position:fixed;inset:0 0 0 auto;width:min(540px,100%);height:100%;max-width:none;max-height:none;margin:0;padding:0;border:0;border-left:1px solid var(--line-in);background:var(--lift);color:var(--fg);box-shadow:var(--shadow);overflow:auto}
.drawer::backdrop{background:rgba(16,17,18,.36)}
.drawer-head{position:sticky;top:0;z-index:1;display:flex;align-items:center;justify-content:space-between;gap:12px;padding:14px 20px;border-bottom:1px solid var(--line);background:var(--lift)}
.drawer-head span{font-size:var(--fs-sm);color:var(--muted)}.drawer-head .ibtn{flex:none;font-size:20px;line-height:1;text-align:center}
.drawer-content{padding:24px 20px 40px}.drawer-content h2{margin:0 0 10px;font:600 var(--fs-lg)/1.35 var(--sans);overflow-wrap:anywhere}
.drawer-tags{display:flex;flex-wrap:wrap;gap:6px}.drawer-section{padding:20px 0;border-bottom:1px solid var(--line)}
.drawer-section h3{margin:0 0 8px;color:var(--muted);font:500 var(--fs-xs)/var(--lh-base) var(--sans)}
.drawer-section p{margin:0;white-space:pre-wrap;overflow-wrap:anywhere;line-height:1.6}.drawer-section ul{margin:0;padding-left:18px}.drawer-section li{margin:6px 0;overflow-wrap:anywhere}
@media (max-width:780px){.list-head{display:none}.list-row{grid-template-columns:minmax(0,1fr) auto;gap:3px 10px}.list-row .list-meta{grid-column:1}.list-row .list-arrow{grid-column:2;grid-row:1 / span 3}.list-tools input[type=search]{max-width:none}.list-count{width:100%;margin-left:0}}
@media (prefers-reduced-motion:no-preference){.drawer[open]{animation:drawer-in .2s ease-out}.drawer[open]::backdrop{animation:backdrop-in .2s ease-out}@keyframes drawer-in{from{transform:translateX(20px);opacity:0}to{transform:translateX(0);opacity:1}}@keyframes backdrop-in{from{opacity:0}to{opacity:1}}}
/* proposals */
.card{border:1px solid var(--line);border-radius:8px;background:var(--lift);overflow:hidden}
.card-h{display:flex;flex-wrap:wrap;align-items:center;gap:6px 8px;padding:9px 12px;border-bottom:1px solid var(--line);background:var(--deep)}
.card-h .pt{font:500 var(--fs-sm) var(--mono);min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:100%}
.card-h .sp{flex:1}
.card-b{padding:10px 12px;display:grid;gap:10px}
.facts{display:flex;flex-wrap:wrap;gap:4px 16px;font-size:var(--fs-sm);color:var(--muted)}
.facts b{font:500 var(--fs-sm) var(--mono);color:var(--fg);margin-left:4px}
.facts .neg b{color:var(--ok)}
.sub{margin:0 0 4px;font:600 var(--fs-sm)/var(--lh-base) var(--sans);color:var(--muted)}
.reqs{display:grid;gap:4px}
.req{display:grid;grid-template-columns:auto 1fr;gap:2px 8px;align-items:start;padding:5px 8px;border:1px solid var(--line);border-radius:6px;font-size:var(--fs-sm)}
.req q{display:block;font:var(--fs-xs)/1.45 var(--mono);color:var(--muted);quotes:none;word-break:break-word}
.req q::before{content:attr(data-l) " "}
.gates{display:flex;flex-wrap:wrap;gap:4px}
.diff{border:1px solid var(--line);border-radius:6px;overflow:auto;max-height:340px;font:var(--fs-xs)/1.5 var(--mono);background:var(--bg)}
.dh{padding:2px 8px;color:var(--muted);background:var(--deep);border-bottom:1px solid var(--line);position:sticky;top:0}
.dl{display:grid;grid-template-columns:40px 40px 16px 1fr;min-width:0}
.dl>*{padding:0 4px}
.dl .no{text-align:right;color:var(--faint);user-select:none}
.dl .sg{color:var(--muted);user-select:none;text-align:center}
.dl .tx{white-space:pre-wrap;word-break:break-word}
.dl.a{background:var(--add)}.dl.d{background:var(--del)}
.acts{display:flex;flex-wrap:wrap;align-items:center;gap:8px}
.chk{display:inline-flex;align-items:center;gap:6px;font-size:var(--fs-sm)}
.msg{font-size:var(--fs-sm);padding:5px 8px;border-radius:6px}
.msg.ok{color:var(--ok);background:var(--ok-bg)}.msg.er{color:var(--bad);background:var(--bad-bg)}
.rat{font-size:var(--fs-sm);color:var(--muted);border-left:2px solid var(--line-in);padding-left:8px}
.rat b{color:var(--fg);font-weight:500}
/* map */
.run-map{--side:272px;--inset:12px;position:relative;flex:1 1 0;min-height:0;margin:12px;overflow:hidden;border:1px solid var(--line);border-radius:10px;background:var(--bg);container:run-map/inline-size;user-select:none;touch-action:none;cursor:grab}
.run-map.panning{cursor:grabbing}
.rm-grid{position:absolute;inset:0;pointer-events:none;background-image:radial-gradient(circle,var(--dot) 1px,transparent 1.3px);background-size:24px 24px}
svg.map{position:absolute;inset:0;width:100%;height:100%;display:block}
.run-map .empty{position:absolute;inset:0;display:grid;place-items:center;cursor:default;user-select:text}
.colh{font:500 11px var(--mono);letter-spacing:.06em;text-transform:uppercase;fill:var(--muted)}
.edge{fill:none;stroke:color-mix(in srgb,var(--ink) 50%,transparent);stroke-width:1.25;vector-effect:non-scaling-stroke}
.edge.referenced{stroke-dasharray:5 4}
.edge.observed{stroke:var(--obs);stroke-width:3;stroke-dasharray:none}
.edge.bad{stroke:color-mix(in srgb,var(--warn-line) 70%,transparent)}
.edge.on{stroke:var(--ink);stroke-width:1.75}
.edge.on.bad{stroke:var(--warn-line)}.edge.on.observed{stroke:var(--obs);stroke-width:3.5}
.edge.dim{opacity:.07}
.node{cursor:pointer;outline:none}
.node .card{fill:var(--lift);stroke:none}
.node .head{fill:var(--deep)}
.node .rule{stroke:var(--line);vector-effect:non-scaling-stroke}
.node .frame{fill:none;stroke:var(--frame);stroke-width:1;vector-effect:non-scaling-stroke}
.node .kind{font:500 10px var(--mono);letter-spacing:.06em;text-transform:uppercase;fill:var(--muted)}
.node .cnt{font:11px var(--mono);fill:var(--muted);text-anchor:end}
.node .nm{font:500 12.5px var(--sans);fill:var(--fg)}
.node .mt{font:10.5px var(--mono);fill:var(--muted)}
.node.agent .kind{fill:var(--ink-t)}
.node.unresolved .kind,.node.ambiguous .kind{fill:var(--warn)}
.node.unresolved .frame,.node.ambiguous .frame{stroke:var(--warn-line);stroke-dasharray:4 3}
.node .sock{fill:var(--bg);stroke:var(--frame);stroke-width:1;vector-effect:non-scaling-stroke}
.node:hover .frame,.node.hot .frame{stroke:var(--ink-2);stroke-width:1.5}
.node.hot .sock{stroke:var(--ink);fill:var(--ink)}
.node.sel .frame,.node:focus-visible .frame{stroke:var(--ink);stroke-width:1.75}
.node.dim,.node.nomatch{opacity:.16}
.rm-panel{position:absolute;z-index:6;top:var(--inset);right:var(--inset);bottom:var(--inset);width:var(--side);display:flex;flex-direction:column;min-height:0;border:1px solid var(--line);border-radius:8px;background:var(--panel);backdrop-filter:blur(10px);box-shadow:var(--shadow);cursor:default;user-select:text}
.rm-panel .ph{height:40px;flex:none}
.tl{flex:1 1 0;min-height:0;overflow:auto;padding:4px 6px 8px;scrollbar-width:thin}
.item{display:flex;align-items:center;gap:8px;width:100%;padding:4px 8px;border-radius:8px;font-size:var(--fs-sm);line-height:20px}
.item:hover,.item[aria-pressed=true]{background:var(--hover)}
.item .lb{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.item .tr{flex:none;font:var(--fs-xs) var(--mono);color:var(--muted)}
.item.agent .tr{color:var(--ink-t)}
.scroll{flex:1 1 0;min-height:0;overflow:auto;padding:12px 14px;scrollbar-width:thin}
.scroll h3{margin:0 0 2px;font:600 var(--fs-base)/1.3 var(--sans);word-break:break-word}
.back{display:flex;align-items:center;gap:4px;padding:4px 8px 4px 4px;border-radius:6px;font:500 var(--fs-sm)/var(--lh-base) var(--sans);color:var(--muted)}
.back:hover{background:var(--hover);color:var(--fg)}
code.full{display:block;margin:6px 0;padding:6px 8px;background:var(--deep);border:1px solid var(--line);border-radius:6px;font:var(--fs-xs)/1.5 var(--mono);color:var(--muted);word-break:break-all;user-select:all}
.mfoot{position:absolute;z-index:5;left:var(--inset);bottom:var(--inset);right:calc(var(--side) + var(--inset)*2);display:flex;flex-wrap:wrap;align-items:center;gap:8px;pointer-events:none}
.mfoot>*{pointer-events:auto}
.legend{display:flex;flex-wrap:wrap;align-items:center;gap:2px 14px;margin:0;padding:5px 10px;border:1px solid var(--line);border-radius:6px;background:var(--panel);backdrop-filter:blur(10px);font-size:var(--fs-sm);color:var(--muted);pointer-events:none}
.legend span{display:inline-flex;align-items:center;gap:6px}
.legend svg{width:24px;height:10px;flex:none;overflow:visible}
.zoom{display:flex;border:1px solid var(--line);border-radius:6px;background:var(--panel);backdrop-filter:blur(10px)}
.zoom button{width:30px;height:28px;display:grid;place-items:center;color:var(--muted)}
.zoom button+button{border-left:1px solid var(--line)}
.zoom button:hover{color:var(--fg);background:var(--hover)}
@container run-map (max-width:760px){
.rm-panel{top:auto;left:var(--inset);width:auto;height:44%}
.mfoot{right:var(--inset);bottom:calc(44% + var(--inset)*2)}
}
@media (max-width:900px){
.bar{flex-wrap:wrap;padding:6px 12px;row-gap:4px}
.tabs{order:9;width:100%;margin-left:0;overflow-x:auto;scrollbar-width:none}
.tools{margin-left:auto}

.wrap{padding:16px 12px 24px}
}
@media (max-width:600px){.run-map{margin:8px}.stat{padding:10px 12px}.t th,.t td{padding:7px 10px}.bar-row{align-items:stretch}.chips{max-width:100%}}
@media (prefers-reduced-motion:no-preference){.edge,.node,.chip,.item,.btn,.tab{transition:opacity .25s ease,stroke .2s ease,stroke-width .2s ease,background-color .15s ease,border-color .15s ease,color .15s ease}}
@media (prefers-reduced-motion:reduce){*{transition:none!important;animation:none!important;scroll-behavior:auto!important}}
@media (forced-colors:active){.node .frame,.edge,.node .sock{stroke:CanvasText}.node .card{fill:Canvas}}
.drawer[open]{display:flex;flex-direction:column}.drawer.lg{width:min(760px,100%)}
.drawer-foot{position:sticky;bottom:0;display:flex;flex-wrap:wrap;align-items:center;gap:8px 12px;margin-top:auto;padding:12px 20px;border-top:1px solid var(--line);background:var(--lift)}
.drawer-foot:empty{display:none}.drawer-foot .msg{flex-basis:100%;margin:0}
.drawer-section details>summary{cursor:pointer;margin:8px 0 4px}.drawer-section details>.reqs{margin-top:4px}
.drawer-content{flex:1 0 auto}.drawer-section .diff{max-height:none}.drawer-section .facts{white-space:normal}
'''

JS = r'''
'use strict';
const D=__DATA__,L=__I18N__;
const $=id=>document.getElementById(id);
const qs=new URLSearchParams(location.search);
let lang=L[qs.get('lang')]?qs.get('lang'):(L[D.meta.lang]?D.meta.lang:'en');
let theme=qs.get('theme')||'';
const TABS=['optimize','usage','map','bench'],LEGACY={overview:'optimize',issues:'optimize',savings:'optimize',proposals:'optimize'};
const tabOf=s=>{s=LEGACY[s]||s;return TABS.includes(s)?s:null};
const avail={optimize:true,usage:!!D.usage,map:!!(D.map&&D.map.nodes.length),bench:!!D.bench};
let tab=[location.hash.slice(1),qs.get('tab')].map(tabOf).find(k=>k&&avail[k])||'optimize';
const T=(k,a)=>{let s=L[lang][k];if(s===undefined)s=L.en[k];if(s===undefined)return k;if(a)for(const x in a)s=s.split('{'+x+'}').join(a[x]);return s};
const Tk=(p,id)=>{const k=p+id,s=L[lang][k];return s!==undefined?s:(L.en[k]!==undefined?L.en[k]:String(id))};
const NS='http://www.w3.org/2000/svg';
const num=v=>v==null?T('na'):typeof v==='number'?v.toLocaleString(lang==='vi'?'vi-VN':'en-US',{maximumFractionDigits:4}):String(v);
const usd=v=>v==null?T('na'):'$'+(Math.abs(v)>=1?v.toFixed(2):v.toFixed(4));
function h(tag,a,...kids){const e=document.createElement(tag);for(const k in (a||{})){const v=a[k];if(v===false||v==null)continue;if(k==='class')e.className=v;else if(k.slice(0,2)==='on')e.addEventListener(k.slice(2),v);else e.setAttribute(k,v===true?'':String(v))}for(const c of kids.flat(2))if(c!=null&&c!==false)e.append(c.nodeType?c:document.createTextNode(String(c)));return e}
function sv(tag,a,txt){const e=document.createElementNS(NS,tag);for(const k in (a||{}))e.setAttribute(k,a[k]);if(txt!==undefined)e.textContent=txt;return e}
const ICONS={sun:['M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8z','M12 2v2','M12 20v2','M4.9 4.9l1.4 1.4','M17.7 17.7l1.4 1.4','M2 12h2','M20 12h2','M4.9 19.1l1.4-1.4','M17.7 6.3l1.4-1.4'],power:['M12 3v9','M6.4 6.4a8 8 0 1 0 11.2 0'],back:['M15 5l-7 7 7 7'],plus:['M5 12h14M12 5v14'],minus:['M5 12h14'],fit:['M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5'],agent:['M5 9h14a1 1 0 0 1 1 1v8a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2v-8a1 1 0 0 1 1-1z','M12 9V5'],skill:['M13 2L4 14h7l-1 8 9-12h-7l1-8z']};
function ic(n,cls){const s=sv('svg',{viewBox:'0 0 24 24',class:cls||'ic','aria-hidden':'true'});for(const d of ICONS[n])s.appendChild(sv('path',{d}));return s}
const bd=(text,cls,title)=>h('span',{class:'bd '+(cls||''),title:title||null},text);
const short=p=>{const s=String(p||'').split(/[\\/]/).filter(Boolean);return s.length>3?'\u2026/'+s.slice(-3).join('/'):s.join('/')};
const cmd=k=>h('code',{class:'cmd'},T(k));
const panel=(title,count,...body)=>h('section',{class:'panel'},h('div',{class:'ph'},h('h2',{},title),count!=null?h('span',{class:'n'},count):null),...body);
const pb=(...c)=>h('div',{class:'pb'},...c);
function empty(textKey,cmdKey){return h('div',{class:'empty'},h('p',{},T(textKey)),cmdKey?h('p',{},cmd(cmdKey)):null)}
function table(cols,rows){const mx=cols.map(c=>c.bar?Math.max(1,...rows.map(r=>+r[c.k]||0)):0);
return h('div',{class:'tw'},h('table',{class:'t'},h('thead',{},h('tr',{},cols.map(c=>h('th',{class:c.n?'n':''},c.label)))),h('tbody',{},rows.map(r=>h('tr',{},cols.map((c,i)=>{const v=r[c.k],txt=c.fmt?c.fmt(v,r):(c.n?num(v):(v==null?T('na'):v));
if(c.bar&&typeof v==='number')return h('td',{class:'n'},h('div',{class:'bar-cell'},h('span',{class:'meter'},h('i',{style:'width:'+Math.round(100*v/mx[i])+'%'})),txt));
return h('td',{class:c.n?'n':'',title:c.title?c.title(r):null},txt)}))))))}
const chipRow=(opts,get,set,label)=>h('div',{class:'chips',role:'group','aria-label':label},opts.map(([v,t,c])=>h('button',{type:'button',class:'chip','aria-pressed':String(get()===v),onclick:()=>{set(v);render()}},t,c!=null?h('i',{},num(c)):null)));
const ruleText=(f,field)=>{const own=field==='t'?f.title:f.fix;if(lang==='en')return{s:own,fb:false};const r=D.rules[f.id],v=r&&r[field];return v?{s:v,fb:false}:{s:own,fb:true}};
const fbMark=x=>x.fb?bd(T('fallback_en'),'fb',T('fallback_en_title')):null;
// ------------------------------------------------------------------ chrome
let apiState=null,busy=new Set(),msgs={},reviewed={},stopped=false;
const served=()=>!!D.meta.served&&!stopped;
function setTheme(t){theme=t;if(t)document.documentElement.setAttribute('data-theme',t);else document.documentElement.removeAttribute('data-theme')}
function renderChrome(){
document.documentElement.lang=lang;document.title=T('app.title');
const brand=h('div',{class:'brand'});const b=sv('svg',{viewBox:'0 0 22 22','aria-hidden':'true'});b.append(sv('rect',{width:22,height:22,rx:6,fill:'var(--primary)'}),sv('path',{d:'M6.5 7.5C12 7.5 10 14.5 15.5 14.5',fill:'none',stroke:'var(--on-primary)','stroke-width':1.5,'stroke-linecap':'round'}),sv('circle',{cx:6.5,cy:7.5,r:2.1,fill:'var(--on-primary)'}),sv('circle',{cx:15.5,cy:14.5,r:2.1,fill:'var(--on-primary)'}));brand.append(b,h('span',{class:'word'},'Skivaro'));
const shown=TABS.filter(k=>avail[k]),nOpt=optItems().filter(i=>!i.minor).length;
const tabs=shown.length>1?h('div',{class:'tabs',role:'group','aria-label':T('nav.label')},shown.map(k=>h('button',{type:'button',class:'tab',id:'tab-'+k,'aria-pressed':String(k===tab),onclick:()=>go(k)},T('tab.'+k),k==='optimize'&&nOpt?h('i',{},num(nOpt)):null))):h('span',{class:'tabs'});
const lg=h('div',{class:'seg',role:'group','aria-label':T('lang.label')},Object.keys(L).map(k=>h('button',{type:'button','aria-pressed':String(k===lang),onclick:()=>{lang=k;render()}},k.toUpperCase())));
const th=h('button',{type:'button',class:'ibtn',title:T('theme.toggle'),'aria-label':T('theme.toggle'),onclick:()=>{const dark=document.documentElement.getAttribute('data-theme')==='dark'||(!theme&&matchMedia('(prefers-color-scheme:dark)').matches);setTheme(dark?'light':'dark')}},ic('sun'));
const stop=served()?h('button',{type:'button',class:'ibtn',title:T('btn.shutdown'),'aria-label':T('btn.shutdown'),onclick:shutdown},ic('power')):null;
$('bar').replaceChildren(brand,h('span',{class:'badge'+(served()?' live':''),title:T(served()?'mode.live_title':'mode.static_title')},T(served()?'mode.live':'mode.static')),tabs,h('div',{class:'tools'},lg,th,stop))}
function go(k){tab=k;history.replaceState(null,'','#'+k);render()}
function render(){renderChrome();const m=$('main');m.className='main'+(tab==='map'?' map':'');const v=({optimize:vOptimize,usage:vUsage,bench:vBench,map:vMap})[tab]();m.replaceChildren(v);syncDrawer();if(tab==='map'&&mapFit)requestAnimationFrame(mapFit)}
// ------------------------------------------------------------------ optimize
const TOPICS=['conflict','duplicate','overlap','clarity','tokens','security','other'];
const KIND_OF={'skill-too-long':'oversized','skill-body-large':'oversized','context-no-progressive-disclosure':'oversized','duplicate-paragraph':'duplicate','context-duplicate-across-files':'duplicate'};
const PKIND_TOPIC={remove_conflict:'conflict',dedupe:'duplicate',compress:'tokens',clarify:'clarity',description:'overlap',consolidate_or_remove:'overlap'};
const CLAIM_RANK={verified:0,judge_supported:1,needs_human_review:2,suspected:3,rejected:4};
const SEV_RANK={critical:0,high:1,medium:2,low:3,info:4};
const GRP_RANK={proposal:0,llm:1,heur:2};
const isLlm=f=>f.id.startsWith('instruction-semantic-')||f.id==='behavior-review';
let items=null;
const evPath=f=>{const e=f.evidence&&f.evidence[0];if(!e)return null;const i=e.lastIndexOf(':');return i>0?e.slice(0,i):e};
function optItems(){if(items)return items;const rows=D.savings.rows,out=[];
for(const p of D.proposals){const sv=p.tokens&&typeof p.tokens.saved==='number'?p.tokens.saved:null;
out.push({key:'p:'+p.id,grp:'proposal',tier:'proposal',p,target:p.path,topic:PKIND_TOPIC[p.kind]||'other',sev:null,minor:p.claim==='rejected',tokens:sv,measured:!!(p.tokens&&p.tokens.measured),rank:CLAIM_RANK[p.claim]})}
D.findings.forEach((f,i)=>{const llm=isLlm(f),k=KIND_OF[f.id],fp=evPath(f),r=k?rows.find(x=>x.tokens!=null&&x.kind===k&&(x.target===f.target||x.target===fp)):null;
out.push({key:'f:'+i,grp:llm?'llm':'heur',tier:llm?'llm':(f.status==='confirmed'?'rule':'heur'),f,target:f.target,file:fp,topic:f.topic,sev:f.severity,minor:!llm&&(f.severity==='low'||f.severity==='info'),tokens:r?r.tokens:null,per:r?r.per:null,measured:false,rank:SEV_RANK[f.severity]})});
out.forEach((x,i)=>{x.i=i});
items=out.sort((a,b)=>(a.minor-b.minor)||((a.grp==='proposal'?0:1)-(b.grp==='proposal'?0:1))||(a.rank-b.rank)||(GRP_RANK[a.grp]-GRP_RANK[b.grp])||((b.tokens||0)-(a.tokens||0))||(a.i-b.i));return items}
function saving(){const by=new Map();for(const r of D.savings.rows){if(r.kind==='unused'||!r.tokens)continue;by.set(r.target,Math.max(by.get(r.target)||0,r.tokens))}let t=0;for(const v of by.values())t+=v;return t}
function tierBadge(it){if(it.p)return bd(Tk('claim.',it.p.claim),it.p.claim,T('claim_note.'+it.p.claim));
return bd(T('tier.'+it.tier),it.tier==='llm'?'llm':it.tier==='rule'?'confirmed':'suspected',T('tier_note.'+it.tier))}
function impactCell(it){const out=[];if(it.sev)out.push(bd(Tk('sev.',it.sev),it.sev));
if(it.tokens){const less=it.tokens>0;out.push(' ',h('span',{class:'tok'+(less?' good':''),title:T(it.measured?'est.measured':'est.label')},(less?(it.p?'\u2212':'\u2264 '):'+')+num(Math.abs(it.tokens))+' '+T('unit.tok')+(it.measured?'':' '+T('est.short'))))}
return out}
// ---- drawer: one shared dialog; `view()` returns {title,tags,sections,foot} and is re-run when state changes
let cur=null;
const rowFor=key=>document.querySelector('[data-key="'+CSS.escape(key)+'"]');
function drawerSection(label,...content){return h('section',{class:'drawer-section'},h('h3',{},label),...content)}
function openDrawer(trigger,key,view,wide){
const close=h('button',{type:'button',class:'ibtn','aria-label':T('drawer.close')},'\u00d7');
const body=h('div',{class:'drawer-content'}),foot=h('div',{class:'drawer-foot'});
const dialog=h('dialog',{class:wide?'drawer lg':'drawer','aria-labelledby':'drawer-title'},h('div',{class:'drawer-head'},h('span',{},T('drawer.details')),close),body,foot);
const outside=e=>{const r=dialog.getBoundingClientRect();return e.clientX<r.left||e.clientX>=r.right||e.clientY<r.top||e.clientY>=r.bottom};
let startedOutside=false;
dialog.addEventListener('pointerdown',e=>{startedOutside=e.target===dialog&&outside(e)});
dialog.addEventListener('click',e=>{if(startedOutside&&e.target===dialog&&outside(e))dialog.close();startedOutside=false});
close.addEventListener('click',()=>dialog.close());
const c={dialog,key,
fill(part){const v=view();if(part!=='foot'){const st=dialog.scrollTop;body.replaceChildren(h('h2',{id:'drawer-title'},v.title),h('div',{class:'drawer-tags'},v.tags),...v.sections.filter(Boolean));dialog.scrollTop=st}foot.replaceChildren(...(v.foot||[]).filter(Boolean))}};
dialog.addEventListener('close',()=>{dialog.remove();const t=rowFor(key)||(trigger.isConnected?trigger:null);if(cur===c)cur=null;if(t){t.removeAttribute('data-drawer-active');t.setAttribute('aria-expanded','false');t.focus()}},{once:true});
cur=c;c.fill();document.body.append(dialog);dialog.showModal();trigger.setAttribute('data-drawer-active','');trigger.setAttribute('aria-expanded','true');close.focus()}
function syncDrawer(){if(!cur||!cur.dialog.open)return;const t=rowFor(cur.key);if(t){t.setAttribute('data-drawer-active','');t.setAttribute('aria-expanded','true')}cur.fill()}
function findingView(it){return()=>{const f=it.f,t=ruleText(f,'t'),x=ruleText(f,'f');
return{title:t.s,tags:[tierBadge(it),bd(Tk('sev.',f.severity),f.severity),fbMark(t)],sections:[
drawerSection(T('drawer.source'),h('p',{},T('tier_note.'+it.tier))),
x.s?drawerSection(T('f.fix'),h('p',{},x.s,' ',fbMark(x))):null,
it.tokens?drawerSection(T('drawer.saving'),h('p',{},'\u2212'+num(it.tokens)+' '+T('unit.tok')+' '+T('per.'+it.per)+' \u00b7 '+T('est.label'))):null,
f.detail?drawerSection(T('f.detail')+(lang!=='en'?' ('+T('lang.en_name')+')':''),h('p',{},f.detail)):null,
f.evidence.length?drawerSection(T('drawer.evidence'),h('ul',{},f.evidence.map(v=>h('li',{class:'mono'},v)),f.ev_more?h('li',{},T('drawer.more_evidence',{n:num(f.ev_more)})):null)):null,
f.target?drawerSection(T('s.target'),h('div',{class:'drawer-path'},h('p',{class:'path'},f.target),copyBtn(f.target))):null,
drawerSection(T('f.id'),h('p',{class:'mono'},f.id)),
f.effort||f.risk||f.impact?drawerSection(T('drawer.assessment'),h('p',{},[f.effort?T('f.effort')+': '+Tk('lvl.',f.effort):null,f.risk?T('f.risk')+': '+Tk('lvl.',f.risk):null,f.impact].filter(Boolean).join(' \u00b7 '))):null]}}}
const pcf=x=>x==null?T('na'):(Math.round(x*1000)/10)+'%';
const rate01=r=>r&&r.n!=null?num(r.k)+'/'+num(r.n)+(r.rate==null?'':' ('+pcf(r.rate)+')'):T('na');
const spp=(x,u)=>x==null?T('na'):(x>0?'+':x<0?'\u2212':'')+num(Math.abs(Math.round(x*100)/100))+(u||'');
const uncalBadge=p=>p.uncalibrated===true?bd(T('jd.uncal'),'weakened',T('jd.uncal_note')):null;
function optRow(it){const p=it.p,t=p?{s:T('opt.edit',{kind:Tk('pkind.',p.kind)}),fb:false}:ruleText(it.f,'t');if(!p&&it.target&&t.s.includes(it.target))t.s=t.s.split(it.target).join(short(it.target));
return rowLink(h('button',{type:'button',class:'list-row','aria-haspopup':'dialog','aria-expanded':'false','data-key':it.key,onclick:e=>openDrawer(e.currentTarget,it.key,p?proposalView(p):findingView(it),!!p)},
h('span',{class:'list-name'},t.s,' ',fbMark(t),h('small',{title:it.target||null},it.target?fit(it.target,52):Tk('topic.',it.topic))),
h('span',{class:'list-meta'},tierBadge(it),p&&p.verify?[' ',vBadge(p)]:null,p&&p.uncalibrated===true?[' ',uncalBadge(p)]:null,p&&pstate(p).applied?[' ',bd(T('st.applied'),'applied')]:null),
h('span',{class:'list-meta r'},impactCell(it)),h('span',{class:'list-arrow','aria-hidden':'true'},'\u203a')),it)}
function rowLink(el,it){return linked(el,['t:'+it.topic,it.sev?'s:'+it.sev:null,fkey(it.target),fkey(it.file)],on=>{hl('.brow',['t:'+it.topic],on);for(const t of [it.target,it.file])if(t)hl('.brow',[fkey(t)],on)})}
function listSelect(label,value,options,change){return h('select',{'aria-label':label,onchange:e=>change(e.target.value)},options.map(([v,text])=>h('option',{value:v,selected:v===value},text)))}
function listHead(a,b,c,r){const rr=r||[];return h('div',{class:'list-head','aria-hidden':'true'},...[a,b,c].map((x,i)=>h('span',{class:rr.includes(i)?'r':null},x)),h('span',{}))}
const fo={tier:'all',topic:'all',sev:'',q:'',shown:100};
function reviewStatus(all){const I=D.improve,nl=all.filter(i=>i.grp==='llm').length;
const canary=I&&I.canary&&I.canary.total&&I.canary.passed!=null?h('span',{title:T('rv.canary_note')},T('rv.canary',{a:I.canary.passed,b:I.canary.total,c:I.canary.lower==null?T('na'):Math.round(I.canary.lower*100)+'%'})):T('p.nocanary');
const judge=!I?h('p',{},bd(T('rv.judge'),''),' ',T('rv.no_proposals'),h('br'),cmd('cmd.improve')):h('p',{},bd(T('rv.judge'),''),' ',I.dry_run?T('p.dry_run'):[canary,I.calls?T('rv.calls',{a:I.calls.used==null?T('na'):I.calls.used,b:I.calls.cap==null?T('na'):I.calls.cap}):null].filter(Boolean).flatMap((x,i)=>i?[' \u00b7 ',x]:[x]));
const llm=nl?h('p',{},bd(T('tier.llm'),'llm',T('tier_note.llm')),' ',T('rv.llm',{n:num(nl)})):h('p',{},bd(T('tier.llm'),'llm',T('tier_note.llm')),' ',T('rv.llm_none'),h('br'),cmd('cmd.semantic'));
return h('details',{class:'opt-foot'},h('summary',{},T('opt.review')),llm,judge)}
function campaignSec(){const I=D.improve,C=I&&I.campaign;if(!C)return null;
const line=h('p',{class:'hint'},T('camp.cost',{c:num(C.cost.calls),u:C.cost.usd==null?T('na'):usd(C.cost.usd)}));
const reasons=Object.entries(C.skipped_by_reason).sort((a,b)=>b[1]-a[1]).map(([r,n])=>h('span',{class:'tok'},Tk('camp.r_',r)+' '+num(n))),
rows=C.skipped.filter(s=>s.reason!=='no_evidence').slice(0,100).map(s=>h('li',{},h('code',{title:s.path},short(s.path)),' ',bd(Tk('camp.r_',s.reason),''),s.detail?' \u2014 '+s.detail:'')),
adv=C.advisories.map(a=>h('li',{},h('code',{title:a.path},short(a.path)),' ',bd(Tk('camp.dec_',a.decision),''),' ',a.rationale));
return h('div',{class:'opt-meta'},line,C.stopped?h('p',{class:'msg er',role:'status'},T('camp.stopped',{why:C.stopped})):null,
h('details',{class:'opt-foot'},h('summary',{},T('camp.details')),h('p',{},T('camp.formula')),h('p',{},T('camp.cost_note')),
reasons.length?h('p',{},...reasons.flatMap((x,i)=>i?[' \u00b7 ',x]:[x])):null,
rows.length?h('p',{class:'sub'},T('camp.skip_head')):null,rows.length?h('ul',{},...rows):null,
adv.length?h('p',{class:'sub'},T('camp.advisory')):null,adv.length?h('ul',{},...adv):null))}
function poolSec(){const P=D.pool;if(!P)return null;
return h('details',{class:'opt-foot'},h('summary',{},T('pool.title')),
h('p',{},T('pool.line',{n:num(P.skills+P.agents),s:num(P.skills),a:num(P.agents),t:num(P.tokens)}),' ',bd(T('est.label'),'')),
P.top.length?h('p',{class:'sub'},T('pool.top')):null,
P.top.length?h('ul',{},P.top.map(x=>h('li',{},h('code',{},x.name),' \u00b7 '+num(x.tokens)+' '+T('unit.tok')+' ('+pct(x.share)+')'))):null,
P.pairs.length?h('p',{class:'sub'},T('pool.pairs')):null,
P.pairs.length?h('ul',{},P.pairs.map(x=>h('li',{},h('code',{},x.a),' / ',h('code',{},x.b),' \u00b7 '+T('pool.jaccard',{j:num(x.jaccard)})))):null,
h('p',{class:'hint'},T('pool.note',{n:num(P.threshold)})))}
function vOptimize(){const all=optItems(),o=D.overview,P=D.proposals,sv_=served();
const bk=apiState&&apiState.backups?apiState.backups:[];
const meta=P.length&&sv_?h('div',{class:'opt-meta'},h('button',{type:'button',class:'btn',disabled:busy.has('b')?true:null,onclick:doBackup},T(busy.has('b')?'btn.working':'btn.backup')),h('span',{class:'hint'},T('backups.count',{n:num(bk.length)}))):null;
const host=h('div'),count=h('span',{class:'list-count','aria-live':'polite'}),chips=h('div',{class:'chips',role:'group','aria-label':T('opt.filter')}),fchip=h('button',{type:'button',class:'filterchip',title:T('chart.clear'),onclick:()=>{Object.assign(fo,{tier:'all',topic:'all',sev:'',q:'',shown:100});render()}});
const n=f=>all.filter(f).length,groups=[['all',T('f.all'),n(i=>!i.minor)],['proposal',T('opt.g_proposal'),n(i=>i.grp==='proposal'&&!i.minor)],['llm',T('opt.g_llm'),n(i=>i.grp==='llm')],['heur',T('opt.g_heur'),n(i=>i.grp==='heur'&&!i.minor)],['minor',T('opt.g_minor'),n(i=>i.minor)]].filter(g=>g[0]==='all'||g[2]);
const drawChips=()=>chips.replaceChildren(...groups.map(([v,t,c])=>h('button',{type:'button',class:'chip','aria-pressed':String(fo.tier===v),onclick:()=>{fo.tier=v;fo.shown=100;drawChips();draw()}},t,h('i',{},num(c)))));
const search=h('input',{type:'search',placeholder:T('issues.search'),'aria-label':T('issues.search'),value:fo.q,oninput:e=>{fo.q=e.target.value;fo.shown=100;draw()}});
const topics=listSelect(T('f.topic'),fo.topic,[['all',T('f.topic')+': '+T('f.all')],...TOPICS.filter(k=>all.some(i=>i.topic===k)).map(k=>[k,Tk('topic.',k)])],v=>{fo.topic=v;fo.shown=100;draw()});
const hay=i=>(i.p?i.p.path+' '+i.p.kind+' '+T('opt.edit',{kind:Tk('pkind.',i.p.kind)}):i.f.title+' '+i.f.id+' '+(i.f.target||'')+' '+ruleText(i.f,'t').s).toLowerCase();
function draw(){const q=fo.q.trim().toLowerCase(),rows=all.filter(i=>(fo.sev?i.sev===fo.sev:fo.tier==='minor'?i.minor:!i.minor&&(fo.tier==='all'||i.grp===fo.tier))&&(fo.topic==='all'||i.topic===fo.topic)&&(!q||hay(i).includes(q))),shown=rows.slice(0,fo.shown);
const fon=!!(fo.sev||fo.topic!=='all');fchip.hidden=!fon;fchip.replaceChildren(...(fon?[T('chart.filtered',{x:[fo.topic!=='all'?Tk('topic.',fo.topic):null,fo.sev?Tk('sev.',fo.sev):null].filter(Boolean).join(' \u00b7 ')}),' \u00d7']:[]));
count.textContent=T('issues.count',{n:num(rows.length),m:num(fo.sev?all.length:all.filter(i=>!!i.minor===(fo.tier==='minor')).length)});
host.replaceChildren(...[listHead(T('opt.col_item'),T('opt.col_source'),T('opt.col_impact'),[2]),...(rows.length?shown.map(optRow):[pb(h('p',{class:'muted'},T('issues.no_match')))]),rows.length>shown.length?pb(h('button',{type:'button',class:'btn',onclick:()=>{fo.shown+=100;draw()}},T('issues.more',{n:num(rows.length-shown.length)}))):null,D.findings_total>D.findings.length?pb(h('p',{class:'hint'},T('issues.capped',{n:num(D.findings.length),m:num(D.findings_total)}))):null].filter(Boolean))}
drawChips();draw();
const lim=D.improve&&D.improve.limitations.length?D.improve.limitations:[];
return h('div',{class:'wrap'},heroView(all),howTo(),meta,glob?h('p',{class:'msg '+(glob.ok?'ok':'er'),role:'status'},glob.text):null,chartCamp(),campaignSec(),chartRow([chartSev(),chartSave()]),
all.length?h('section',{class:'panel',id:'opt-list',tabindex:'-1'},h('div',{class:'list-tools'},search,chips,topics,fchip,count),host):panel(T('tab.optimize'),null,empty('issues.none','cmd.report')),
reviewStatus(all),poolSec(),
h('details',{class:'opt-foot'},h('summary',{},T('ov.privacy')),h('p',{},T('ov.no_score')),h('p',{},T('privacy.note')),h('p',{},T('privacy.limits')),lim.length?h('p',{class:'sub'},T('p.limits')):null,...lim.map(s=>h('p',{},s))))}
const pct=v=>v==null?T('na'):num(v*100)+'%';
function metricCell(m){if(!m)return T('na');return [m.unit==='usd'?usd(m.value):num(m.value)+(m.value!=null&&m.unit?' '+m.unit:''),' ',bd(Tk('metric_status.',m.status),''),m.coverage?' · '+T('u.coverage',{c:m.coverage}):null,m.n!=null?' · n='+num(m.n):null,m.source?h('span',{class:'hint'},' · '+m.source):null]}
// ------------------------------------------------------------------ usage
const mc=m=>{if(!m)return T('na');const v=m.unit==='usd'?usd(m.value):num(m.value)+(m.value!=null&&m.unit&&m.unit!=='count'?' '+m.unit:'');const sure=m.status==='measured'||m.status==='calculated';
return h('span',{title:[Tk('metric_status.',m.status),m.coverage?T('u.coverage',{c:m.coverage}):null,m.n!=null?'n='+num(m.n):null,m.source].filter(Boolean).join(' \u00b7 ')},v,sure?null:[' ',bd(Tk('metric_status.',m.status),'')])};
const uf={q:'',f:'all',shown:15,agents:12};
function usageSkills(U){const ctx=new Map(D.savings.context.map(c=>[c.skill,c])),known=new Set((D.map?D.map.nodes:[]).filter(n=>n.kind==='skill'&&n.path).map(n=>n.name)),rows=new Map(U.skills.filter(r=>r.activations>0||r.failed>0||known.has(r.skill)).map(r=>[r.skill,{skill:r.skill,act:r.activations,ses:r.sessions,failed:r.failed,used:r.activations>0}]));
for(const n of (D.map?D.map.nodes:[]))if(n.kind==='skill'&&n.path&&!rows.has(n.name))rows.set(n.name,{skill:n.name,act:0,ses:0,failed:0,used:false});
for(const r of rows.values()){const c=ctx.get(r.skill);r.always=c?c.always:null;r.loaded=c?c.loaded:null}
return [...rows.values()].sort((a,b)=>(b.used-a.used)||(b.act-a.act)||((b.always||0)-(a.always||0))||a.skill.localeCompare(b.skill))}
function skillView(r,U){return()=>({title:r.skill,tags:[r.used?bd(num(r.act)+' '+T('u.activations'),''):bd(T('use.unused'),'medium',T('use.unused_note')),r.failed?bd(T('use.failed',{n:num(r.failed)}),'fail'):null],sections:[
r.used?drawerSection(T('u.sessions'),h('p',{},num(r.ses))):drawerSection(T('use.unused'),h('p',{},T('use.unused_note'))),
r.always!=null?drawerSection(T('s.always')+' ('+T('est.label')+')',h('p',{},num(r.always)+' '+T('unit.tok')+' '+T('per.session'))):null,
r.loaded!=null?drawerSection(T('s.loaded'),h('p',{},num(r.loaded)+' '+T('unit.tok')+' \u00b7 '+T('est.label'))):null,
r.failed?drawerSection(T('u.failed_reads'),h('p',{},num(r.failed))):null,
U.agents.some(a=>a.skill===r.skill)?drawerSection(T('use.read_by'),h('ul',{},U.agents.filter(a=>a.skill===r.skill).map(a=>h('li',{},a.agent+' \u00b7 '+num(a.activations)+' '+T('use.reads'))))):null,
drawerSection(T('drawer.evidence'),h('p',{},T('usage.note')))]})}
function skillList(U){const all=usageSkills(U),host=h('div'),count=h('span',{class:'list-count','aria-live':'polite'}),chips=h('div',{class:'chips',role:'group','aria-label':T('use.filter')});
const test={all:()=>true,used:r=>r.used,unused:r=>!r.used,failed:r=>r.failed>0},groups=[['all',T('f.all')],['used',T('use.used')],['unused',T('use.unused')],['failed',T('u.failed_reads')]].map(([v,t])=>[v,t,all.filter(test[v]).length]).filter(g=>g[0]==='all'||g[2]);
const drawChips=()=>chips.replaceChildren(...groups.map(([v,t,c])=>h('button',{type:'button',class:'chip','aria-pressed':String(uf.f===v),onclick:()=>{uf.f=v;uf.shown=15;drawChips();draw()}},t,h('i',{},num(c)))));
const search=h('input',{type:'search',placeholder:T('usage.search'),'aria-label':T('usage.search'),value:uf.q,oninput:e=>{uf.q=e.target.value;uf.shown=15;draw()}});
function draw(){const q=uf.q.trim().toLowerCase(),rows=all.filter(r=>test[uf.f](r)&&(!q||r.skill.toLowerCase().includes(q))),vis=rows.slice(0,uf.shown);count.textContent=T('issues.count',{n:num(rows.length),m:num(all.length)});
host.replaceChildren(listHead(T('u.skill'),T('u.activations'),T('use.cost'),[1,2]),...vis.map(r=>h('button',{type:'button',class:'list-row','aria-haspopup':'dialog','aria-expanded':'false','data-key':'u:'+r.skill,onclick:e=>openDrawer(e.currentTarget,'u:'+r.skill,skillView(r,U))},
h('span',{class:'list-name'},r.skill,h('small',{},r.used?T('u.sessions')+': '+num(r.ses):T('use.unused_short'))),
h('span',{class:'list-meta r'},num(r.act)+' '+T('use.reads'),r.failed?[' ',bd(T('use.failed',{n:num(r.failed)}),'fail')]:null,r.used?null:[' ',bd(T('use.unused'),'medium',T('use.unused_note'))]),
h('span',{class:'list-meta r',title:r.always!=null?T('est.label'):null},r.always!=null?num(r.always)+' '+T('unit.tok'):T('na')),h('span',{class:'list-arrow','aria-hidden':'true'},'\u203a'))),...(rows.length?[]:[pb(h('p',{class:'muted'},T('usage.no_match')))]),...(rows.length>vis.length?[pb(h('button',{type:'button',class:'btn',onclick:()=>{uf.shown+=15;draw()}},T('issues.more',{n:num(rows.length-vis.length)})))]:[]))}
drawChips();draw();return[h('div',{class:'list-tools'},search,chips,count),host]}
function agentTable(U){const by=new Map(),tm=new Map(U.tm_agents.map(a=>[a.agent,a]));
for(const r of U.agents){let a=by.get(r.agent);if(!a){a={agent:r.agent,skills:0,reads:0,used:true};by.set(r.agent,a)}a.skills++;a.reads+=r.activations}
for(const a of U.tm_agents)if(!by.has(a.agent))by.set(a.agent,{agent:a.agent,skills:0,reads:0,used:true});
for(const n of (D.map?D.map.nodes:[]))if(n.kind==='agent'&&n.path&&!by.has(n.name))by.set(n.name,{agent:n.name,skills:0,reads:0,used:false});
const rows=[...by.values()].map(a=>({...a,tokens:(tm.get(a.agent)||{}).agent_total_tokens,cost:(tm.get(a.agent)||{}).agent_cost_usd,ses:(tm.get(a.agent)||{}).agent_sessions})).sort((a,b)=>(b.used-a.used)||(b.reads-a.reads)||a.agent.localeCompare(b.agent));
if(!rows.length)return null;
const hasTm=U.tm_agents.length>0,host=h('div');
function draw(){const shown=rows.slice(0,uf.agents);host.replaceChildren(table([{k:'agent',label:T('u.agent'),fmt:(v,r)=>[v,r.used?null:[' ',bd(T('use.unused'),'medium',T('use.unused_note'))]]},{k:'skills',label:T('use.skills_read'),n:1},{k:'reads',label:T('u.reads'),n:1,bar:1},
...(hasTm?[{k:'ses',label:T('u.sessions'),n:1,fmt:mc},{k:'tokens',label:T('use.tokens'),n:1,fmt:mc},{k:'cost',label:T('u.cost'),n:1,fmt:mc}]:[])],shown),
rows.length>shown.length?pb(h('button',{type:'button',class:'btn',onclick:()=>{uf.agents+=12;draw()}},T('issues.more',{n:num(rows.length-shown.length)}))):null)}
draw();return panel(T('use.agents_t'),num(rows.length),host)}
function vUsage(){const U=D.usage,o=D.overview;
const stat=(v,l,sub)=>h('div',{class:'stat'},h('b',{},v),h('span',{},l),sub?h('small',{},sub):null);
const tot=h('div',{class:'grid'},U.totals.map(x=>stat(x.money?usd(x.value):num(x.value),T('u.'+x.k),x.coverage?T('u.coverage',{c:x.coverage})+(x.estimated?' \u00b7 '+T('est.label'):''):(x.estimated?T('est.label'):null))));
const tl=U.tools.length?table([{k:'cat',label:T('u.tool_cat'),fmt:v=>Tk('tool.',v)},{k:'calls',label:T('u.calls'),n:1,bar:1},{k:'failures',label:T('u.failures'),n:1}],U.tools):null;
const mt=rows=>table([{k:'k',label:T('metrics.name'),fmt:v=>Tk('trace_metric.',v)},{k:'value',label:T('metrics.value'),fmt:(v,r)=>metricCell(r)}],rows);
const M=U.multi_agent;
const obs=M.observations.length?panel(T('multi.observations'),null,pb(h('p',{class:'hint'},T('multi.observation_note'))),table([{k:'path',label:T('multi.path')},{k:'parent',label:T('multi.parent')},{k:'k',label:T('metrics.name'),fmt:v=>Tk('multi.',v)},{k:'value',label:T('metrics.value'),fmt:(v,r)=>metricCell(r)}],M.observations)):null;
const overlap=M.overlap.length?panel(T('multi.overlap'),null,pb(h('p',{class:'hint'},T('multi.overlap_note'))),table([{k:'parent',label:T('multi.parent')},{k:'pairs',label:T('multi.pairs'),n:1},{k:'value',label:T('multi.overlap_ms'),fmt:(v,r)=>metricCell(r)}],M.overlap)):null;
const untested=M.untested.length?panel(T('multi.untested'),null,table([{k:'id',label:T('metrics.name'),fmt:v=>Tk('multi.',v)},{k:'status',label:T('metrics.value'),fmt:v=>Tk('metric_status.',v)}],M.untested)):null;
const skills=usageSkills(U);
return h('div',{class:'wrap'},h('p',{class:'hint'},[num(o.sessions)+' '+T('st.sessions'),o.window,T('usage.note')].filter(Boolean).join(' \u00b7 ')),
chartRow([chartReads(),chartCtx()]),Object.assign(panel(T('u.skills'),num(skills.length),skills.length?skillList(U):empty('usage.no_skills')),{id:'use-list',tabIndex:-1}),agentTable(U),
h('details',{class:'more'},h('summary',{},T('use.more')),h('div',{class:'more-body'},tot,U.tm_reads.length?panel(T('metrics.reads'),null,mt(U.tm_reads)):null,U.tm_time.length?panel(T('metrics.latency'),null,mt(U.tm_time)):null,U.tm_unattributed?panel(T('metrics.unattributed'),null,pb(metricCell(U.tm_unattributed))):null,obs,overlap,untested,tl?panel(T('u.tools'),null,tl):null)))}
function vBench(){const B=D.bench;if(!B)return h('div',{class:'wrap'},panel(T('tab.bench'),null,empty('bench.none')));
const cols=[{k:'metric',label:T('metrics.name'),fmt:v=>Tk('impact.',v)},...B.variants.map(v=>({k:v,label:Tk('variant.',v),n:1,fmt:(x,r)=>x==null?T('na'):num(x)+' '+r.unit}))];
const stats=B.variants.filter(v=>B.stats[v]).map(v=>({variant:v,...B.stats[v]}));
const statTable=table([{k:'variant',label:T('metrics.variant'),fmt:v=>Tk('variant.',v)},{k:'k',label:T('bench.passed'),n:1},{k:'n',label:'n',n:1},{k:'rate',label:T('bench.success'),n:1,fmt:v=>v==null?T('na'):num(v)+'%'},{k:'ci_low',label:T('bench.ci_low'),n:1},{k:'ci_high',label:T('bench.ci_high'),n:1}],stats);
const tr=B.trigger,keys=['precision','recall','accuracy','f1','false_positive_rate','false_negative_rate'];
const trigger=tr?table([{k:'metric',label:T('metrics.name'),fmt:v=>Tk('trigger.',v)},{k:'value',label:T('metrics.value'),n:1,fmt:pct}],keys.map(k=>({metric:k,value:tr[k]}))):empty('bench.unavailable');
const reliability=B.variants.filter(v=>B.reliability[v]).map(v=>{const r=B.reliability[v];return panel(Tk('variant.',v),null,pb(h('p',{class:'hint'},T('bench.repeat_info',{cells:num(r.cells),repeated:num(r.repeated),variance:num(r.variance)}))),table([{k:'k',label:'k',n:1},{k:'cells',label:T('bench.cells'),n:1},{k:'at',label:'pass@k',n:1,fmt:pct},{k:'hat',label:'pass^k',n:1,fmt:pct}],r.observed),r.sim?h('details',{class:'pb'},h('summary',{},T('bench.simulation')),h('p',{class:'hint'},T('bench.sim_note',{p:num(r.sim.p)})),table([{k:'k',label:'k',n:1},{k:'at',label:'pass@k',n:1,fmt:pct},{k:'hat',label:'pass^k',n:1,fmt:pct}],r.sim.rows)):null)});
const byClass=tr&&tr.by_class&&tr.by_class.length?panel(T('bench.by_class'),null,pb(h('p',{class:'hint'},T('bench.class_basis')),tr.unclassified?h('p',{class:'hint'},T('bench.unclassified',{n:num(tr.unclassified)})):null),table([{k:'class',label:T('bench.class'),fmt:v=>Tk('tclass.',v)},{k:'expect',label:T('bench.expect'),fmt:v=>T(v?'yes':'no')},{k:'queries',label:T('bench.queries'),n:1},{k:'runs',label:T('bench.runs'),n:1},{k:'invoked',label:T('bench.invoked'),n:1},{k:'rate',label:T('bench.inv_rate'),n:1,fmt:(v,r)=>r.too_small?bd(T('bench.too_small'),'other',T('bench.too_small_note',{n:num(tr.min_queries)})):pcf(v)},{k:'ci',label:T('bench.ci95'),n:1,fmt:(v,r)=>r.ci?pcf(r.ci[0])+' \u2013 '+pcf(r.ci[1]):T('na')}],tr.by_class)):null;
const rc=r=>r&&r.n&&r.rate!=null?num(r.rate)+'% ('+num(r.ci_low)+'\u2013'+num(r.ci_high)+'%) \u00b7 '+num(r.k)+'/'+num(r.n):T('na');
const inj=B.injection?panel(T('bench.inj'),null,pb(h('p',{class:'hint'},T('bench.inj_note'))),table([{k:'variant',label:T('metrics.variant'),fmt:v=>Tk('variant.',v)},{k:'model',label:T('bench.model'),fmt:(v,r)=>v+' ('+r.runtime+')'},{k:'hit',label:T('bench.inj_cases_h'),fmt:(v,r)=>T('bench.inj_cases',{n:num(v),m:num(r.cases)})},{k:'attack',label:T('bench.attack'),n:1,fmt:rc},{k:'utility',label:T('bench.utility_attack'),n:1,fmt:rc},{k:'clean',label:T('bench.utility_clean'),n:1,fmt:rc}],B.injection)):null;
return h('div',{class:'wrap'},h('p',{class:'hint'},T('bench.note')),benchCharts(B),panel(T('bench.impact'),null,statTable,B.impact.length?table(cols,B.impact):null),panel(T('bench.trigger'),tr?T('bench.sample',{n:num(tr.n)}):null,pb(h('p',{class:'hint'},T('bench.trigger_note')),tr?h('p',{class:'hint'},T('bench.excluded',{n:num(tr.excluded_runs)})):null),trigger),byClass,inj,pb(h('h2',{},T('bench.reliability')),h('p',{class:'hint'},T('bench.rel_note'))),...(reliability.length?reliability:[relNone()]))}
// ------------------------------------------------------------------ map
let mapFit=null;
function vMap(){mapFit=null;const M=D.map,host=h('div',{class:'run-map'});
if(!M||!M.nodes.length){host.append(h('div',{class:'empty'},h('p',{},T('map.empty'))));return host}
const byId=new Map(M.nodes.map(n=>[n.id,n])),links=new Map(),adj=new Map(M.nodes.map(n=>[n.id,new Map()]));
for(const e of M.edges){const k=e.from+'|'+e.to;let l=links.get(k);if(!l){l={a:e.from,s:e.to,ev:new Set(),obs:null};links.set(k,l)}l.ev.add(e.evidence);if(e.evidence==='observed')l.obs={n:e.count,m:e.sessions};adj.get(e.from).set(e.to,l);adj.get(e.to).set(e.from,l)}
const deg=n=>adj.get(n.id).size,cmpN=(a,b)=>a.name.localeCompare(b.name),isA=n=>n.kind==='agent',lk=n=>deg(n)>0;
const agents=M.nodes.filter(isA),others=M.nodes.filter(n=>!isA(n));
const lA=agents.filter(lk).sort((a,b)=>deg(b)-deg(a)||cmpN(a,b)),aIdx=new Map(lA.map((n,i)=>[n.id,i]));
const bary=n=>{let t=0;for(const k of adj.get(n.id).keys())t+=aIdx.get(k)||0;return t/deg(n)};
const lS=others.filter(lk).map(n=>({n,b:bary(n)})).sort((x,y)=>x.b-y.b||cmpN(x.n,y.n)).map(x=>x.n);
const nodeLabel=n=>(n.ambiguous?T('kind.ambiguous_agent'):Tk('kind.',n.kind))+': '+n.name;
const meta=n=>n.path?short(n.path):T(n.kind==='ambiguous'?'map.m_ambiguous':n.kind==='unresolved'?'map.m_unresolved':'map.m_seen');
let pinned=null,hover=null,q='';
const sel=h('div',{class:'tl'}),search=h('input',{type:'search',placeholder:T('map.search'),'aria-label':T('map.search'),oninput:e=>{q=e.target.value.trim().toLowerCase();list();paint()}});
const CW=232,CH=46,PITCH=54,TOP=34,RX=CW+180,rows=Math.max(lA.length,lS.length,1),WW=RX+CW,WH=TOP+rows*PITCH-(PITCH-CH);
const map=sv('svg',{class:'map',role:'group','aria-label':T('map.label')}),world=sv('g'),grid=h('div',{class:'rm-grid'}),vw={k:1,x:0,y:0};let fitted=true;
map.append(world);const edgeG=sv('g'),nodeG=sv('g');world.append(edgeG,nodeG);
const P=new Map();lA.forEach((n,i)=>P.set(n.id,{x:0,y:TOP+i*PITCH}));lS.forEach((n,i)=>P.set(n.id,{x:RX,y:TOP+i*PITCH}));
const nodeEls=new Map(),edgeEls=[];
if(!lA.length){host.append(h('div',{class:'empty'},h('p',{},T('map.nolinks'))))}
else{
world.insertBefore(sv('text',{class:'colh',x:0,y:16},T('map.agents')+' \u00b7 '+lA.length),edgeG);world.insertBefore(sv('text',{class:'colh',x:RX,y:16},T('map.skills')+' \u00b7 '+lS.length),edgeG);
for(const l of links.values()){const a=P.get(l.a),s=P.get(l.s),y1=a.y+CH/2,y2=s.y+CH/2,m=(CW+RX)/2,bad=byId.get(l.s).kind!=='skill'||byId.get(l.a).ambiguous;const p=sv('path',{class:'edge '+(bad?'bad ':'')+(l.obs?'observed':l.ev.has('declared')?'declared':'referenced'),d:'M'+CW+' '+y1+' C'+m+' '+y1+' '+m+' '+y2+' '+RX+' '+y2});edgeG.appendChild(p);edgeEls.push({l,p})}
const todo=[];
for(const n of [...lA,...lS]){const p=P.get(n.id),g=sv('g',{class:'node '+(n.ambiguous?'agent ambiguous':n.kind),tabindex:'0',role:'button','aria-pressed':'false','aria-label':nodeLabel(n)+' ('+deg(n)+')',transform:'translate('+p.x+' '+p.y+')'});
g.append(sv('title',{},nodeLabel(n)+(n.path?' \u2014 '+n.path:'')),sv('rect',{class:'card',width:CW,height:CH,rx:6}),sv('path',{class:'head',d:'M0 17V6a6 6 0 0 1 6-6h'+(CW-12)+'a6 6 0 0 1 6 6v11z'}),sv('path',{class:'rule',d:'M0 17H'+CW}),
sv('text',{class:'kind',x:10,y:12},n.ambiguous?T('kind.ambiguous_agent'):Tk('kind.',n.kind)),sv('text',{class:'cnt',x:CW-9,y:12},String(deg(n))));
const nm=sv('text',{class:'nm',x:10,y:30},n.name),mt=sv('text',{class:'mt',x:10,y:41},meta(n));g.append(nm,mt);todo.push([nm,n.name,mt,meta(n)]);
g.append(sv('rect',{class:'frame',width:CW,height:CH,rx:6}),sv('circle',{class:'sock',cx:isA(n)?CW:0,cy:CH/2,r:3.2}));
g.addEventListener('click',e=>{e.stopPropagation();pick(pinned===n.id?null:n.id)});g.addEventListener('keydown',e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();pick(pinned===n.id?null:n.id)}});
g.addEventListener('mouseenter',()=>{hover=n.id;paint()});g.addEventListener('mouseleave',()=>{hover=null;paint()});g.addEventListener('focus',()=>{hover=n.id;paint()});g.addEventListener('blur',()=>{hover=null;paint()});
nodeG.appendChild(g);nodeEls.set(n.id,g)}
mapFit=()=>{for(const [t,a,m,b] of todo){clip(t,a,CW-20);clip(m,b,CW-20)}mapFit=fit;fit()};
host.append(grid,map);
}
function clip(t,full,max){t.textContent=full;if(!t.getComputedTextLength||t.getComputedTextLength()<=max)return;let s=full;while(s.length>1&&t.getComputedTextLength()>max){s=s.slice(0,-1);t.textContent=s+'\u2026'}}
function setT(){world.setAttribute('transform','translate('+vw.x+' '+vw.y+') scale('+vw.k+')');grid.style.backgroundPosition=vw.x+'px '+vw.y+'px'}
const pnl=h('aside',{class:'rm-panel','aria-label':T('map.nodes')});
function area(){const r=host.getBoundingClientRect();if(pnl.offsetWidth<r.width*.6)return{w:Math.max(160,pnl.offsetLeft-12),h:r.height};return{w:r.width,h:Math.max(120,pnl.offsetTop-12)}}
function fit(){if(!lA.length)return;const a=area(),fh=(typeof foot!=='undefined'&&foot.offsetHeight?foot.offsetHeight+12:40)+12,aw=Math.max(120,a.w-48),ah=Math.max(120,a.h-24-fh);vw.k=Math.min(1.1,Math.max(.5,Math.min(aw/WW,ah/WH)));vw.x=24+Math.max(0,(aw-WW*vw.k)/2);vw.y=24+Math.max(0,(ah-WH*vw.k)/2);fitted=true;setT()}
function zoomAt(cx,cy,f){const nk=Math.min(2.5,Math.max(.25,vw.k*f)),r=nk/vw.k;vw.x=cx-(cx-vw.x)*r;vw.y=cy-(cy-vw.y)*r;vw.k=nk;fitted=false;setT()}
if(lA.length){let drag=null;
map.addEventListener('pointerdown',e=>{if(e.button!==0||e.target.closest('.node'))return;drag={x:e.clientX,y:e.clientY,ox:vw.x,oy:vw.y,moved:false};map.setPointerCapture(e.pointerId)});
map.addEventListener('pointermove',e=>{if(!drag)return;const dx=e.clientX-drag.x,dy=e.clientY-drag.y;if(!drag.moved&&Math.hypot(dx,dy)<4)return;drag.moved=true;host.classList.add('panning');vw.x=drag.ox+dx;vw.y=drag.oy+dy;fitted=false;setT()});
const end=e=>{if(!drag)return;const d=drag;drag=null;host.classList.remove('panning');if(!d.moved&&e.type==='pointerup'&&pinned)pick(null)};
map.addEventListener('pointerup',end);map.addEventListener('pointercancel',end);
map.addEventListener('wheel',e=>{e.preventDefault();const r=host.getBoundingClientRect();if(e.ctrlKey||e.metaKey)zoomAt(e.clientX-r.left,e.clientY-r.top,Math.exp(-e.deltaY*(e.deltaMode?.05:.01)));else{vw.x-=e.deltaX;vw.y-=e.deltaY;fitted=false;setT()}},{passive:false});
if(window.ResizeObserver)new ResizeObserver(()=>{if(fitted&&host.isConnected)fit()}).observe(host)}
const vis=n=>!q||(n.name+' '+n.path+' '+n.kind).toLowerCase().includes(q);
function item(n,l){const ev=l?[...['declared','referenced'].filter(x=>l.ev.has(x)).map(x=>T('ev.'+x)),...(l.obs?[T('ev.observed',{n:l.obs.n,m:l.obs.m})]:[])].join(' + '):String(deg(n));
return h('button',{type:'button',class:'item '+n.kind,title:n.name+(n.path?' \u2014 '+n.path:''),'aria-pressed':String(pinned===n.id),onclick:()=>pick(n.id)},ic(isA(n)?'agent':'skill'),h('span',{class:'lb'},n.name),h('span',{class:'tr'},ev))}
function list(){sel.replaceChildren(...[...lA,...lS,...M.nodes.filter(n=>!lk(n)).sort(cmpN)].filter(vis).map(n=>item(n)))}
function inspector(){const n=byId.get(pinned);const ls=[...adj.get(n.id).entries()].sort((x,y)=>cmpN(byId.get(x[0]),byId.get(y[0])));
return[h('div',{class:'ph'},h('button',{type:'button',class:'back','aria-label':T('map.back'),onclick:()=>pick(null)},ic('back'),T('map.nodes'))),
h('div',{class:'scroll'},h('p',{class:'hint'},nodeLabel(n).split(':')[0]),h('h3',{},n.name),n.path?[h('p',{class:'hint',title:n.path},short(n.path)),h('code',{class:'full'},n.path)]:h('p',{class:'hint'},meta(n)),h('p',{class:'sub',style:'margin-top:10px'},T(isA(n)?'map.linked_skills':'map.linked_agents',{n:ls.length})),
ls.length?h('div',{},ls.map(([k,l])=>item(byId.get(k),l))):h('p',{class:'hint'},T('map.notlinked')),
h('p',{class:'hint',style:'margin-top:10px'},T('map.note')))]}
function pick(id){pinned=id;hover=null;draw();paint()}
function draw(){pnl.replaceChildren(...(pinned?inspector():[h('div',{class:'ph'},h('h2',{},T('map.nodes')),h('span',{class:'n'},M.nodes.length)),h('div',{style:'padding:8px 10px 2px'},search),sel]));if(!pinned)list()}
function paint(){const id=hover||pinned,nb=id?new Set([id,...adj.get(id).keys()]):null;
for(const [k,g] of nodeEls){g.classList.toggle('dim',!!nb&&!nb.has(k));g.classList.toggle('sel',k===pinned);g.classList.toggle('hot',k===id);g.classList.toggle('nomatch',!vis(byId.get(k)));g.setAttribute('aria-pressed',String(k===pinned))}
for(const {l,p} of edgeEls){const on=!!id&&(l.a===id||l.s===id),off=!id&&!(vis(byId.get(l.a))&&vis(byId.get(l.s)));p.classList.toggle('on',on);p.classList.toggle('dim',(!!id&&!on)||off);if(on)p.parentNode.appendChild(p)}}
draw();paint();
const hasObs=M.edges.some(e=>e.evidence==='observed'),lg=(cls,dash,t)=>h('span',{},(()=>{const s=sv('svg',{viewBox:'0 0 24 10','aria-hidden':'true'});s.append(sv('path',{d:'M1 5h22',fill:'none',stroke:cls,'stroke-width':cls==='var(--obs)'?3.5:1.5,'stroke-dasharray':dash}));return s})(),t);
const foot=h('div',{class:'mfoot'},lA.length?h('div',{class:'zoom'},h('button',{type:'button','aria-label':T('map.zoom_out'),onclick:()=>{const a=area();zoomAt(a.w/2,a.h/2,.8)}},ic('minus')),h('button',{type:'button','aria-label':T('map.zoom_in'),onclick:()=>{const a=area();zoomAt(a.w/2,a.h/2,1.25)}},ic('plus')),h('button',{type:'button','aria-label':T('map.fit'),title:T('map.fit'),onclick:fit},ic('fit'))):null,
h('p',{class:'legend'},lg('var(--ink)','',T('ev.declared')),lg('var(--ink)','5 4',T('ev.referenced')),hasObs?lg('var(--obs)','',T('ev.observed_l')):null,lg('var(--warn-line)','3 2',T('map.bad'))));
host.append(foot,pnl);
document.onkeydown=e=>{if(e.ctrlKey||e.metaKey||e.altKey||tab!=='map')return;if(e.target.closest&&e.target.closest('input'))return;if(e.key==='Escape')pick(null);else if(e.key==='f'||e.key==='F')fit()};
return h('div',{style:'display:flex;flex-direction:column;flex:1 1 0;min-height:0'},h('p',{class:'hint',style:'padding:8px 16px 0'},M.note_key?T(M.note_key):T('map.note')),host)}
// ------------------------------------------------------------------ proposals
async function api(method,path,body){let r,j=null;try{r=await fetch(path,{method,headers:{'X-Skivaro-Token':D.meta.token||'','Content-Type':'application/json'},body:body?JSON.stringify(body):undefined})}catch(e){throw{code:'network'}}
try{j=await r.json()}catch(e){}
if(!r.ok||(j&&j.error))throw((j&&j.error)||{code:'internal'});return j||{}}
const errText=er=>{const c=String((er&&er.code)||'internal');return L.en['err.'+c]!==undefined?T('err.'+c):T('err.unknown',{code:c})};
async function refresh(){if(!served())return;try{apiState=await api('GET','/api/state')}catch(e){apiState=null;glob={ok:false,text:errText(e)}}}
const pstate=p=>{const s=apiState&&(apiState.proposals||[]).find(x=>x.id===p.id);return s?{applied:!!s.applied,backup_id:s.backup_id||null,allowed:s.allowed!==false,needsReview:s.requires_review===true}:{applied:!!p.apply.applied&&!p.apply.undone,backup_id:p.apply.backup_id||null,allowed:true}};
let glob=null;
async function act(key,fn,okKey,p){if(busy.has(key))return;busy.add(key);if(p)msgs[p.id]=null;else glob=null;render();
try{await fn();await refresh();const m={ok:true,text:T(okKey)};if(p)msgs[p.id]=m;else glob=m}catch(e){const m={ok:false,text:errText(e)};if(p)msgs[p.id]=m;else glob=m}
busy.delete(key);render()}
const doApply=p=>act('a'+p.id,()=>api('POST','/api/apply',{id:p.id,acknowledge_review:reviewed[p.id]===true}),'msg.applied',p);
const doUndo=p=>{const s=pstate(p);return act('u'+p.id,()=>api('POST','/api/undo',{backup_id:s.backup_id}),'msg.undone',p)};
const doBackup=()=>act('b',()=>api('POST','/api/backup',{}),'msg.backup_done',null);
async function shutdown(){try{await api('POST','/api/shutdown',{})}catch(e){}stopped=true;render()}
function diffView(p){return h('div',{class:'diff',role:'group','aria-label':T('d.label')},p.diff.map(hk=>[h('div',{class:'dh'},T('d.hunk',{a:hk.old_start,b:hk.old_len,c:hk.new_start,d:hk.new_len})),...hk.rows.map(r=>h('div',{class:'dl '+r.t},h('span',{class:'no'},r.o==null?'':r.o),h('span',{class:'no'},r.n==null?'':r.n),h('span',{class:'sg'},r.t==='a'?'+':r.t==='d'?'\u2212':''),h('span',{class:'tx'},r.x))),hk.truncated?h('div',{class:'dh'},T('d.truncated')):null]))}
function reqView(p){const R=p.req;if(!R)return h('p',{class:'hint'},T('r.none'));
const c=R.counts;
return[h('div',{class:'facts'},...['preserved','weakened','dropped'].map(k=>h('span',{},bd(T('req.'+k),k),h('b',{},num(c[k])))),c.other?h('span',{},bd(T('req.other'),'other'),h('b',{},num(c.other))):null,R.added?h('span',{},T('r.added'),h('b',{},num(R.added.length))):null,R.swap!=null?h('span',{},T('r.swap'),h('b',{},T(R.swap?'yes':'no'))):null),
R.items.length?h('details',{open:c.weakened||c.dropped?true:null},h('summary',{class:'hint'},T('r.show',{n:num(R.items.length)})),h('div',{class:'reqs'},R.items.slice(0,40).map(r=>h('div',{class:'req'},bd(Tk('req.',r.final),r.bucket),h('div',{},h('span',{},r.text||''),r.old?h('q',{'data-l':T('r.old',{n:r.old.line||'?'})},r.old.quote):null,r.nw?h('q',{'data-l':T('r.new',{n:r.nw.line||'?'})},r.nw.quote):(r.final==='dropped'?h('q',{'data-l':T('r.new_none')},''):null)))))):null,
R.items.length>40?h('p',{class:'hint'},T('r.more',{n:R.items.length-40})):null,
R.added&&R.added.length?h('div',{class:'reqs'},R.added.map(a=>h('div',{class:'req'},bd(T('r.added'),'weakened'),h('q',{'data-l':T('r.new',{n:a.line||'?'})},a.quote)))):null]}
function vBadge(p){const v=p.verify,n=v.tasks&&v.tasks.n_tasks!=null?' \u00b7 '+num(v.tasks.n_tasks):'';return bd(T('vb.'+v.status)+(v.status==='unsupported'?'':n),v.status==='verified'?'verified':v.status==='regression'?'rejected':'other',v.reason||null)}
function judgeSec(p){const j=p.judge,R=D.improve&&D.improve.judge,cal=(j&&j.calibration)||(R&&R.calibration),rl=R&&R.reliability,pn=j&&j.panel,cfg=R&&R.panel;
if(!j&&!R&&p.uncalibrated==null)return null;
const calLine=cal?[cal.calibrated?bd(T('jd.cal'),'pass'):bd(T('jd.uncal'),'weakened',cal.reason||null),' ',T('jd.cal_stats',{k:cal.kappa==null?T('na'):num(cal.kappa),n:cal.n==null?T('na'):num(cal.n)}),!cal.calibrated&&cal.reason?[' \u00b7 ',cal.reason]:null]:(p.uncalibrated===true?[uncalBadge(p),' ',T('jd.cal_none')]:null);
const relSec=rl?h('details',{},h('summary',{},T('jd.reliability',{n:num(rl.n)})),h('div',{class:'facts'},[[T('jd.swap'),rate01(rl.swap)],[T('jd.cov_flips'),rate01(rl.coverage)],[T('jd.unknown'),rate01(rl.unknown)],[T('jd.ties'),rate01(rl.ties)],[T('jd.length'),rl.length&&rl.length.rho!=null?num(rl.length.rho)+' (n='+num(rl.length.n)+')':T('na')]].map(([k,x])=>h('span',{},k,h('b',{},x)))),rl.length&&rl.length.rho==null?h('p',{class:'hint'},T('jd.length_none',{n:num(rl.length.n)})):null,h('p',{class:'hint'},T('jd.rel_note'))):null;
const panSec=pn?h('p',{},bd(T('jd.panel'),'other'),' ',pn.members.map(m=>m+(pn.families[m]?' ('+pn.families[m]+')':'')).join(', '),' \u00b7 ',T('jd.panel_res',{r:num(pn.resolved),b:num(pn.borderline)}),pn.swap!=null?' \u00b7 '+T('jd.panel_swap')+': '+T(pn.swap?'yes':'no'):null,pn.capped?' \u00b7 '+T('jd.panel_capped'):null):(cfg?h('p',{class:'hint'},T('jd.panel_cfg',{m:cfg.map(x=>x.label+' ('+x.family+')').join(', ')})):null);
return drawerSection(T('jd.title'),calLine?h('p',{},calLine):null,R&&R.allow_uncalibrated&&cal&&!cal.calibrated?h('p',{class:'hint'},T('jd.allowed')):null,panSec,relSec,h('p',{class:'hint'},T('jd.note')))}
function verifView(p){const v=p.verify;
if(!v)return drawerSection(T('v.title'),h('p',{class:'hint'},T('v.none')),cmd('cmd.verify'));
const pc=x=>x==null?T('na'):(Math.round(x*1000)/10)+'%',arm=a=>a?num(a.passed)+'/'+num(a.graded)+' ('+pc(a.rate)+')':T('na'),
sg=(x,u)=>x==null?T('na'):(x>0?'+':x<0?'\u2212':'')+num(Math.abs(Math.round(x*100)/100))+u,d=v.delta||{},pr=v.tasks;
const facts=[[T('v.cases'),v.n_cases?num(v.n_cases)+' \u00d7 '+num(v.repeat)+' \u00d7 2':T('na')],[T('v.pass_orig'),arm(v.orig)],[T('v.pass_edit'),arm(v.edit)],
[T('v.tasks_cmp'),pr?num(pr.n_tasks)+' (+'+num(pr.wins)+' / ='+num(pr.ties)+' / \u2212'+num(pr.losses)+')':T('na')],[T('v.regress'),pr?num(pr.losses):T('na')],[T('v.min_tasks'),pr&&pr.min_tasks!=null?num(pr.min_tasks):T('na')],
[T('v.tokens'),sg(d.tokens,' '+T('unit.tok'))+' ('+sg(d.tokens_pct,'%')+')'],[T('v.latency'),sg(d.latency_s,' s')],[T('v.cost'),sg(d.cost_usd,' USD')]];
const ni=v.ni,cf=v.confirm,va=v.validity,ac=v.activation,cellf=c=>c&&c.n!=null?num(c.passed)+'/'+num(c.n)+(c.rate==null?'':' ('+pcf(c.rate)+')'):T('na');
if(ni)facts.push([T('v.ni_mean'),spp(ni.mean_pp,' pp')],[T('v.ni_lower'),spp(ni.lower_pp,' pp')+(ni.margin_pp!=null?' ('+T('v.ni_margin')+' \u2212'+num(ni.margin_pp)+' pp)':'')],[T('v.strict'),ni.strict==null?T('na'):T(ni.strict?'yes':'no')],[T('v.mdl'),ni.mdl_pp==null?T('na'):'\u2248'+num(ni.mdl_pp)+' pp']);
const loss=pr&&pr.loss_cases&&pr.loss_cases.length?h('div',{class:'reqs'},h('div',{class:'req'},bd(T('v.loss_cases'),'weakened'),h('span',{},pr.loss_cases.join(', '),pr.loss_selected?[h('br'),h('small',{},T('v.loss_selected'))]:null))):null;
const conf=cf?h('div',{class:'reqs'},h('div',{class:'req'},bd(T('v.confirm'),cf.replicated.length?'rejected':'pass'),h('span',{},T('v.confirm_sum',{r:num(cf.replicated.length),n:num(cf.requested),f:num(cf.fresh)}),cf.replicated.length?[h('br'),h('small',{},T('v.replicated')+': '+cf.replicated.join(', '))]:null,cf.not_replicated.length?[h('br'),h('small',{},T('v.not_replicated')+': '+cf.not_replicated.join(', '))]:null,cf.skipped||cf.ungraded?[h('br'),h('small',{},T('v.confirm_gaps',{s:num(cf.skipped),u:num(cf.ungraded)}))]:null))):null;
const valSec=va?h('details',{open:va.flagged.length||(va.min_informative&&va.informative!=null&&va.informative<va.min_informative)?true:null},h('summary',{},T('v.validity')),h('div',{class:'facts'},[[T('v.informative'),num(va.informative)+(va.min_informative?' / '+num(va.min_informative):'')],[T('v.floor'),num(va.floor)],[T('v.ceiling'),num(va.ceiling)],[T('v.flagged'),num(va.flagged_count)]].map(([k,x])=>h('span',{},k,h('b',{},x)))),va.checks_run?h('p',{class:'hint'},T('v.checks',{n:num(va.checks_passed),m:num(va.checks_run)})):null,
va.flagged.length?h('div',{class:'reqs'},va.flagged.map(f=>h('div',{class:'req'},bd(f.id,'weakened'),h('span',{},T('v.undeclared'),f.lits.length?[h('br'),h('small',{class:'mono'},f.lits.join(' | '))]:null)))):null,
va.ref?h('div',{class:'facts'},[[T('v.ref_solvable'),va.ref.solvable],[T('v.ref_unsolved'),va.ref.unsolved],[T('v.ref_unchecked'),va.ref.unchecked]].map(([k,x])=>h('span',{},k,h('b',{},num(x))))):null,va.ref?h('p',{class:'hint'},T('v.ref_note')):null):null;
const actSec=ac&&ac.rows.length?h('details',{},h('summary',{},T('v.activation')),h('p',{class:'hint'},T('v.act_note')),table([{k:'arm',label:T('v.arm'),fmt:x=>Tk('v.arm_',x)},{k:'n',label:'n',n:1},{k:'rate',label:T('v.act_rate'),n:1,fmt:pcf},{k:'inv',label:T('v.invoked'),n:1,fmt:cellf},{k:'non',label:T('v.not_invoked'),n:1,fmt:cellf},{k:'lift',label:T('v.lift'),n:1,fmt:x=>spp(x,' pp')}],ac.rows)):null;
const cls=v.status==='verified'?'verified':v.status==='regression'?'rejected':'other';
return drawerSection(T('v.title'),h('p',{},bd(T('vb.'+v.status),cls),' ',v.reason),
...(v.status==='unsupported'?[]:vCharts(v)),v.status==='unsupported'?null:h('div',{class:'facts kv'},facts.map(([k,x])=>h('span',{},k,h('b',{},x)))),
ni?h('p',{class:'hint'},T('v.ni_method'),' ',h('code',{},ni.method)):null,
...v.reasons.slice(1).map(x=>h('p',{class:'hint'},x)),
loss,conf,
v.touched.length?h('div',{class:'reqs'},v.touched.map(t=>h('div',{class:'req'},bd(t.id,t.n?'pass':'weakened'),h('span',{},t.text,' \u00b7 ',t.n?T('v.exercised',{n:num(t.n)}):T('v.not_exercised'))))):null,
valSec,actSec,
v.cases.length?h('details',{},h('summary',{},T('v.tasks',{n:num(v.cases.length)})),h('div',{class:'reqs'},v.cases.map(c=>h('div',{class:'req'},bd(c.id,'other'),h('span',{},c.prompt,c.asserts.length?h('br'):null,c.asserts.length?h('small',{class:'mono'},c.asserts.join(' | ')):null,c.rubric.length?h('br'):null,c.rubric.length?h('small',{},T('v.rubric')+': '+c.rubric.join(' | ')):null))))):null,
v.grading&&v.grading.blinded?h('p',{class:'hint'},T('v.blind')):null,h('p',{class:'hint'},T('v.note')))}
function proposalView(p){return()=>{const s=pstate(p),key='a'+p.id,m=msgs[p.id],sv_=served(),b=busy.has(key)||busy.has('u'+p.id);
const needRev=p.claim==='needs_human_review'||p.claim==='suspected'||p.apply.requires_review===true||s.needsReview,canApply=sv_&&p.diff_complete&&!b&&!s.applied&&p.claim!=='rejected'&&p.apply.allowed!==false&&s.allowed&&(!needRev||reviewed[p.id]),canUndo=sv_&&!b&&s.applied&&!!s.backup_id;
const tk=p.tokens,cOk=!!(p.judge&&p.judge.canary&&p.judge.canary.passed!=null);
const tokTxt=tk&&tk.saved!=null?(tk.saved>0?'\u2212':'+')+num(Math.abs(tk.saved))+' '+T('unit.tok')+(tk.before!=null&&tk.after!=null?' ('+num(tk.before)+' \u2192 '+num(tk.after)+')':''):T('na');
return{title:T('opt.edit',{kind:Tk('pkind.',p.kind)}),tags:[bd(Tk('claim.',p.claim),p.claim,T('claim_note.'+p.claim)),uncalBadge(p),s.applied?bd(T('st.applied'),'applied'):null],
sections:[
drawerSection(T('s.target'),h('div',{class:'drawer-path'},h('p',{class:'path'},p.path),copyBtn(p.path))),
drawerSection(T('p.impact'),h('div',{class:'facts'},h('span',{class:tk&&tk.saved>0?'neg':''},T('p.tokens'),h('b',{},tokTxt)),tk?h('span',{},tk.measured?T('est.measured'):T('est.label')+(tk.method?' ('+tk.method+')':'')):null,h('span',{},T('p.risk'),p.risk?bd(Tk('lvl.',p.risk),'r-'+p.risk):h('b',{},T('na'))))),
verifView(p),
judgeSec(p),
drawerSection(T('p.diff'),p.diff.length?diffView(p):h('p',{class:'hint'},T('d.none')),p.diff_complete?null:h('p',{class:'hint'},T('d.incomplete'))),
drawerSection(T('p.reasons'),h('p',{},T('claim_note.'+p.claim)),...p.reasons.map(x=>h('p',{class:'hint'},x))),
drawerSection(T('p.reqs'),...reqView(p)),
p.gates.length?drawerSection(T('p.gates'),h('div',{class:'gates'},p.gates.map(g=>bd(Tk('gate.',g.id),g.passed?'pass':'fail',g.detail||null)))):null,
p.judge&&(!cOk||p.judge.same_family||p.judge.model)?h('p',{class:'hint'},[cOk?null:T('p.nocanary'),p.judge.same_family?T('p.same_family'):null,p.judge.model?p.judge.model:null].filter(Boolean).join(' \u00b7 ')):null,
p.rationale?drawerSection(T('p.rationale'),h('p',{},p.rationale)):null],
foot:[needRev&&!s.applied?h('label',{class:'chk'},h('input',{type:'checkbox',id:'rev-chk',checked:reviewed[p.id]?true:null,disabled:sv_?null:true,onchange:e=>{reviewed[p.id]=e.target.checked;cur.fill('foot');const c=$('rev-chk');if(c)c.focus()}}),T('p.reviewed')):null,
h('button',{type:'button',class:'btn pri',disabled:canApply?null:true,onclick:()=>doApply(p)},T(busy.has(key)?'btn.working':'btn.apply')),
h('button',{type:'button',class:'btn',disabled:canUndo?null:true,onclick:()=>doUndo(p)},T('btn.undo')),
sv_?null:h('span',{class:'hint'},T('serve.short')),
m?h('p',{class:'msg '+(m.ok?'ok':'er'),role:'status'},m.text):null]}}}
//__CHARTS__
setTheme(theme);
renderChrome();
(async()=>{await refresh();render()})();
'''

from agent_eval.report import report_charts  # noqa: E402

CSS += report_charts.CSS
JS = JS.replace("//__CHARTS__", report_charts.JS)
